# -*- coding: utf-8 -*-
"""附加项：麦克风实时变声。

架构（三段式，避免在音频回调里做重活）
    输入流（sounddevice.InputStream）
        → 输入队列
        → 工作线程：攒够一个「分析块」(0.30s)，重采样到 16k，
          调 voice.convert 的同一条链路（WSOLA 变调 + 包络搬移），
          再重采样回设备采样率
        → 汉宁窗 50% 重叠叠加（WOLA），保证块与块之间听不出接缝
        → 输出队列 → 输出流（OutputStream）

延迟
    = 分析块长度 0.30s + 队列 + 声卡缓冲 ≈ 0.4s。
    这是「块处理」方案的固有代价：块越长越稳，但延迟越大。
    要做到 <100ms 必须把 WSOLA 改成逐帧流式实现，课程作业里没有必要。

质量
    单块内是完整算法；块边界处靠 50% 汉宁重叠叠加，所以不会有咔哒声，
    但快速变化的辅音会略微糊——这一点在报告里如实说明。
"""
import queue
import threading
import time

import tkinter as tk

import numpy as np

import audioio
from denoise import FrontEnd
from dsp import formant_shift, hann
from pitch import yin_f0
from psola import pitch_shift


def world_ok():
    """pyworld 装没装（没装就退回 WSOLA，程序不能因为缺库就打不开）。"""
    try:
        from world_vc import available
        return available()
    except Exception:
        return False


def _world_mod():
    import world_vc
    return world_vc

try:
    from ui_kit import (BG, PANEL, LINE, TEXT, SUB, CYAN, AMBER, DANGER,
                        FONT_UI, FONT_UI_S, FONT_TITLE,
                        FlatButton, SegSwitch, Switch)
except ImportError:                     # 直接跑 src/realtime.py 时
    import os as _os
    import sys as _sys
    _sys.path.insert(0, _os.path.dirname(_os.path.dirname(
        _os.path.abspath(__file__))))
    from ui_kit import (BG, PANEL, LINE, TEXT, SUB, CYAN, AMBER, DANGER,
                        FONT_UI, FONT_UI_S, FONT_TITLE,
                        FlatButton, SegSwitch, Switch)

PSR = 24000                     # 内部处理采样率
# 为什么不是 16 kHz：16 kHz 的奈奎斯特只有 8 kHz，而清辅音（s / sh / f / t）
# 的能量主要在 4–10 kHz，正好被切掉一半以上 —— 听感就是「闷、糊、不清晰」。
# 同一句素材实测：4 kHz 以上能量占比 16k 是 5.36%、24k 是 7.74%，8 kHz 以上
# 16k 直接是 0、24k 是 2.32%。离线管线早就搬到 24 kHz 了，实时这里还留在
# 16 kHz，是麦克风听起来比文件转换差一截的直接原因。
CHUNK_S = 0.30                  # 分析块长度
MODES = {"m2f": (1.75, 1.16), "f2m": (0.57, 0.86)}
GATE_FLOOR = 0.12               # 不说话时整体压低多少（约 -18 dB）
MAKEUP = 2.52                   # 整体补约 +8 dB：变声把人声能量搬到低频段，
                                # 笔记本小喇叭上听会明显偏小，这里补回来


def list_devices(kind="output"):
    """列出可用的输入/输出设备。返回 [(index, 名字, 采样率, 宿主 API), ...]。

    Windows 上同一个物理设备会以 MME / DirectSound / WASAPI / WDM-KS 出现四次，
    这里按「名字 + API」去重，并把 WASAPI 排前面 —— 虚拟声卡（VB-CABLE 之类）
    基本都要走 WASAPI 才能稳定开流。
    """
    import sounddevice as sd
    key = "max_output_channels" if kind == "output" else "max_input_channels"
    rank = {"Windows WASAPI": 0, "MME": 1, "Windows DirectSound": 2,
            "Windows WDM-KS": 3}
    out = []
    try:
        for i, d in enumerate(sd.query_devices()):
            if d[key] <= 0:
                continue
            api = sd.query_hostapis(d["hostapi"])["name"]
            if api not in rank:          # 未知 API 一律不要，避免列表太长
                continue
            out.append((i, d["name"], int(d["default_samplerate"]), api))
    except Exception:
        return []
    out.sort(key=lambda t: (rank[t[3]], t[1]))
    return out


def device_sr(dev, fallback=44100):
    """查某个设备的默认采样率；查不到就用 44.1 kHz。"""
    if dev is None:
        return fallback
    try:
        import sounddevice as sd
        sr = int(sd.query_devices(dev)["default_samplerate"])
        return sr if 8000 <= sr <= 96000 else fallback
    except Exception:
        return fallback



class Engine:
    def __init__(self, sr=None, mode="m2f", denoise=True, dyn_f0=True,
                 engine="world", in_device=None, out_device=None):
        # 采样率跟着输出设备走：虚拟声卡（VB-CABLE / VoiceMeeter）通常是
        # 48 kHz，硬按 44.1 kHz 开流会直接打不开。sr=None 表示「问设备要」。
        self.in_device = in_device
        self.out_device = out_device
        self.sr = int(sr) if sr else device_sr(out_device)
        self.k1, self.k2 = MODES.get(mode, MODES["m2f"])
        self.chunk = int(self.sr * CHUNK_S)
        self.hop = self.chunk // 2

        # 动态变调：人激动时基频自己就往上跑，固定倍率会把输出顶出女声音域。
        # 超过 knee_hz 后用指数软限幅压向 f0_max，块内按实际音高换算倍数。
        self.dyn_f0 = bool(dyn_f0)
        self.f0_max = 350.0
        self.knee_hz = 290.0
        self._k_eff = self.k1
        # 变声引擎：world 更干净（谐波间噪声接近原声），wsola 是纯时域拼接、快但糙。
        self.engine = engine

        # 前级：高通 + 谱减。麦克风底噪不先压一下，变声后会被放大成明显的嘶声。
        self.fe = FrontEnd(PSR) if denoise else None

        self.in_q = queue.Queue()
        self.out_q = queue.Queue()
        self.running = False
        self._thread = None
        self._acc = np.zeros(0)
        self._out_acc = np.zeros(2 * self.chunk)
        self._win = hann(self.chunk, periodic=True)
        self._drop = 0          # 统计
        self.underrun = 0       # 输出欠载次数（块不够用）
        self._agc = 1.0         # 变调/共振峰会掉电平，按块补回来（慢速平滑）
        self._lim = 1.0         # 输出限幅器的当前增益
        self._peak_raw = 0.0    # 前级之前的电平峰值（判断「这块像不像在说话」）
        self._gate = 1.0        # 静音闸门的当前增益
        self._speaking = False  # 上一块里有没有人说话（由前级判断）
        self._g_prev = None     # 上一块实际用的总增益（用于逐样点过渡，防台阶）
        self._last_frame = None # 上一帧输出（欠载时用来续上，不硬切到 0）
        self.errors = 0         # 处理失败的块数（在界面上能看到）

    # -------------------------------------------------- 输入/输出回调
    def in_cb(self, indata, frames, time_info, status):
        self.in_q.put(indata[:, 0].copy())

    def out_cb(self, outdata, frames, time_info, status):
        out = np.zeros(frames)
        got = 0
        while got < frames:
            try:
                blk = self.out_q.get_nowait()
            except queue.Empty:
                break
            take = min(len(blk), frames - got)
            out[got:got + take] = blk[:take]
            if take < len(blk):
                self.out_q.put(blk[take:])
            got += take
        if got < frames:
            # 欠载：进程被系统卡了一下，输出队列空了。
            # 直接补零会是一个硬台阶 —— 听感上就是「咔」的一声毛刺。
            # 改成把刚输出的最后一段拿来按余弦淡出，再接上，听不出来但也不会断。
            self.underrun += 1
            lack = frames - got
            if got > 0:
                tail = out[max(0, got - 480):got]
                rep = np.resize(tail, lack)
                fade = 0.5 - 0.5 * np.cos(np.linspace(0.0, np.pi, lack))
                out[got:] = rep * fade
            elif self._last_frame is not None and len(self._last_frame) >= frames:
                out[:] = self._last_frame[:frames] * 0.5
        self._last_frame = out.copy()
        outdata[:] = out.reshape(-1, 1)

    # -------------------------------------------------- 工作线程
    def set_denoise(self, on):
        """运行中切换降噪：直接换一个新的前级（顺手清掉旧的噪声估计）。"""
        self.fe = FrontEnd(PSR) if on else None
        self._gate = 1.0
        self._speaking = True

    def _track_ratio(self, x16: np.ndarray) -> float:
        """按当前这块的实际音高，算出该用多大的变调倍数。

        固定倍率的问题在参考视频里被点得很准：人一激动基频自己就往上跑，
        固定的 ×1.75 会把 260 Hz 顶到 455 Hz ——超过女声常用音域，
        听起来就是「尖叫 / 破音」。而按比例搬的共振峰此时还停在原地，
        音高和音色差得越远，齿音和气声就越刺。

        这里做两件事：
          1. 用整块的实际基频乘名义倍数，得到「本来会到多高」；
          2. 超过 290 Hz 开始用指数软限幅压向 350 Hz（不是硬卡，硬卡会让
             音高曲线出现折点，听感更糟），再把结果换算回这一块实际用的倍数。
        倍数按块做一阶平滑（≈0.3 s），避免块与块之间跳。
        """
        if not self.dyn_f0:
            return self.k1
        try:
            f0, _, _ = yin_f0(x16, PSR, fmin=60.0, fmax=500.0,
                              frame_ms=50.0, hop_ms=10.0)
        except Exception:
            return self._k_eff
        v = f0[f0 > 0]
        if len(v) < 3:
            return self._k_eff                      # 整块没浊音：沿用上一块
        f_med = float(np.median(v))
        target = f_med * self.k1
        # 上限两层夹：全局不超过 350 Hz（女声常用音域），且不超过这个说话人
        # 自己音高的 2.5 倍（低音男声不该被推成假女高音）。290 Hz 起软压缩，
        # 指数压缩而不是硬卡——硬卡会让音高曲线出现折点，听感更糟。
        cap = min(self.f0_max, float(np.clip(2.5 * f_med, 280.0, 420.0)))
        knee = min(self.knee_hz, cap - 60.0)
        if target > knee:
            span = max(cap - knee, 1.0)
            capped = knee + span * (1.0 - np.exp(-(target - knee) / span))
        else:
            capped = target
        k_raw = float(np.clip(capped / max(f_med, 1e-6), 0.30, 2.20))
        self._k_eff = 0.6 * self._k_eff + 0.4 * k_raw
        return self._k_eff

    def _process(self, seg: np.ndarray) -> np.ndarray:
        x16 = audioio.resample_to(seg, self.sr, PSR)
        r_raw = float(np.sqrt(np.mean(np.square(x16))))     # 前级之前的电平
        if self.fe is not None:
            x16 = self.fe.process(x16)
        k = self._track_ratio(x16)
        if self.engine == "world" and world_ok():
            # WORLD 声码器：先分解成 F0 / 谱包络 / 非周期成分，改完再合成。
            # 实测同一段语音乘 1.75，谐波之间的噪声是 2.00 dB（原声 2.26），
            # 而 WSOLA 只有 0.88 —— 差 1.1 dB 就是能听出来的「沙沙」。
            # 代价是每 300 ms 块 43 ms（RTF 0.14），完全跑得动。
            y16 = _world_mod().convert(x16, PSR, k, self.k2)
        else:
            y16 = pitch_shift(x16, PSR, k)
            # 变调做了多少，共振峰就按多少补回来，保证最终共振峰落在 k2 上。
            # 用动态的 k 而不是名义 k1，否则音高被压住时音色会偏。
            y16 = formant_shift(y16, self.k2 / k, PSR)

        # 降噪 + 变调 + 共振峰搬移合起来会掉十几 dB（能量被搬到了更低频段，
        # 噪声也被有意压掉）。这里按「前级之前的语音电平」把音量补回原样，
        # 只在像说话的块上更新，静音块不参与，否则等于把底噪放大回去。
        self._peak_raw = max(r_raw, self._peak_raw * 0.9995)
        # 迟滞判断：进说话门限 0.60、退出 0.50。谱减在噪声块上把平均增益压到
        # 0.3~0.45 之间，原来的 0.33/0.45 正好落在噪声区间里，闸门会卡住不关。
        lg = 1.0 if self.fe is None else getattr(self.fe, "last_gain", 1.0)
        if lg > 0.60:
            self._speaking = True
        elif lg < 0.50:
            self._speaking = False
        speaking = self._speaking
        if speaking and r_raw > 1e-4 and r_raw > 0.10 * self._peak_raw:
            r_out = float(np.sqrt(np.mean(np.square(y16)))) + 1e-12
            self._agc = 0.85 * self._agc + 0.15 * float(
                np.clip(r_raw / r_out, 0.4, 8.0))
        y16 = y16 * MAKEUP

        y = audioio.resample_to(y16, PSR, self.sr)
        if len(y) < self.chunk:
            y = np.pad(y, (0, self.chunk - len(y)))
        return y[:self.chunk]

    def _process_hop(self, seg: np.ndarray):
        """处理一个 hop：算法 → 50% 汉宁窗叠加 → 自动增益 / 静音闸门 / 限幅。

        返回要写出的 hop 长度块；单块算法失败时返回 None 并累加 errors。
        桌面声卡线程和网页版 WebSocket 的同步 feed 共用这一份，保证两条
        路径的听感、延迟和容错行为一致。
        """
        try:
            y = self._process(seg)
        except Exception:
            # 处理失败就跳过这一块：输出会空一块，接缝处只能靠限幅器兜。
            # 计数留在这里，界面上能看到，总比悄悄吞掉强。
            self.errors += 1
            return None
        # 50% 汉宁重叠叠加
        self._out_acc[:self.chunk] += y * self._win
        emit = self._out_acc[:self.hop]
        self._out_acc = np.concatenate(
            [self._out_acc[self.hop:], np.zeros(self.hop)])
        # 限幅器：冲上去立刻压、回落慢慢放，避免逐块改增益造成的「抖」
        g_base = self._agc * self._gate
        peak = float(np.max(np.abs(emit))) * g_base + 1e-9
        want = 1.0 if peak <= 0.95 else 0.95 / peak
        if want < self._lim:
            self._lim = want
        else:
            self._lim = 0.9 * self._lim + 0.1 * want
        # 静音闸门：谱减之后还会有残留底噪，不说话时再整体压下去一档，
        # 否则安静的时候能听见「沙——」的一条底噪，比噪音本身还烦。
        target = 1.0 if self._speaking else GATE_FLOOR
        rate = 0.8 if target > self._gate else 0.10
        self._gate += (target - self._gate) * rate
        # 三个增益在同一块里会各自跳变，直接乘上去就是接缝处的台阶
        # （听感「咔」）。这里在整块内做线性过渡，块与块之间连续。
        g_t = self._agc * self._gate * self._lim
        if self._g_prev is None:
            self._g_prev = g_t
        ramp = np.linspace(self._g_prev, g_t, len(emit))
        self._g_prev = g_t
        return emit * ramp

    def _worker(self):
        while self.running:
            try:
                blk = self.in_q.get(timeout=0.2)
            except queue.Empty:
                continue
            self._acc = np.concatenate([self._acc, blk])
            while len(self._acc) >= self.chunk and self.running:
                seg = self._acc[:self.chunk]
                self._acc = self._acc[self.hop:]
                emit = self._process_hop(seg)
                if emit is not None:
                    self.out_q.put(emit)

    # -------------------------------------------------- 流式入口（无 sounddevice）
    def _reset_runtime(self):
        self._acc = np.zeros(0)
        self._out_acc = np.zeros(2 * self.chunk)
        self._agc = 1.0
        self._lim = 1.0
        self._gate = 1.0
        self._peak_raw = 0.0
        self._k_eff = self.k1
        self._g_prev = None
        self._last_frame = None
        self.underrun = 0
        self.errors = 0
        self._speaking = False
        if self.fe is not None:
            self.fe.reset()

    def prepare_stream(self):
        """为同步 feed 初始化：一次预热 + 清空所有跨块状态，不打开声卡。"""
        try:
            self._process(np.zeros(self.chunk, dtype=np.float32))
        except Exception:
            pass
        self._reset_runtime()

    def feed(self, pcm: np.ndarray):
        """喂入任意长度的单声道采样，返回本次能产出的 hop 块列表。

        网页版 WebSocket 用这个入口把浏览器采集的 PCM 逐帧送进同一条
        「0.30 s 分析块 + 50% 重叠」流水线；调用方应保证同一时刻只有一个线程
        调用本方法。输出块长度固定为 hop，采样率等于构造 Engine 时的 sr。
        """
        pcm = np.asarray(pcm, dtype=np.float64).reshape(-1)
        if pcm.size == 0:
            return []
        self._acc = np.concatenate([self._acc, pcm])
        out = []
        while len(self._acc) >= self.chunk:
            seg = self._acc[:self.chunk]
            self._acc = self._acc[self.hop:]
            emit = self._process_hop(seg)
            if emit is not None:
                out.append(emit)
        return out

    # -------------------------------------------------- 开关
    def start(self):
        import sounddevice as sd
        # 预热：首次调用会触发 scipy 导入与滤波器核构造（约 1~3 s），
        # 必须放在开流之前，否则第一块处理会把输入队列堵死。
        try:
            self._process(np.zeros(self.chunk, dtype=np.float32))
        except Exception:
            pass
        self.running = True
        self.in_q = queue.Queue()
        self.out_q = queue.Queue()
        self._reset_runtime()
        self._thread = threading.Thread(target=self._worker, daemon=True)
        self._thread.start()
        self.in_stream = sd.InputStream(samplerate=self.sr, channels=1,
                                        blocksize=1024, dtype="float32",
                                        device=self.in_device,
                                        callback=self.in_cb)
        self.out_stream = sd.OutputStream(samplerate=self.sr, channels=1,
                                          blocksize=1024, dtype="float32",
                                          device=self.out_device,
                                          callback=self.out_cb)
        self.in_stream.start()
        self.out_stream.start()

    def stop(self):
        self.running = False
        for s in (getattr(self, "in_stream", None), getattr(self, "out_stream", None)):
            if s is not None:
                try:
                    s.stop()
                    s.close()
                except Exception:
                    pass


def run_headless(seconds=3.0, mode="m2f"):
    """不开界面，直接跑实时变声（自检用）。"""
    import sounddevice as sd
    eng = Engine(sr=44100, mode=mode)
    t0 = time.perf_counter()
    eng.start()
    print(f"开流完成，预热耗时 {time.perf_counter() - t0:.2f}s")
    marks = []
    n = max(1, int(seconds * 2))
    for _ in range(n):
        sd.sleep(500)
        marks.append(eng.in_q.qsize())
    eng.stop()
    print("队列深度采样（每 0.5s）：", marks)
    print(f"实时变声 {seconds:.1f}s 结束，剩余输入块 {eng.in_q.qsize()}"
          f"，欠载块 {eng.underrun}")


class _DevicePicker(tk.Frame):
    """一行设备选择：左边小标题，右边按钮，点开是设备列表。

    只列真正能用的设备；`None` 表示「系统默认」。
    """

    def __init__(self, master, label, kind, value, on_change):
        super().__init__(master, bg=BG)
        self.kind = kind
        self.on_change = on_change
        self.devices = list_devices(kind)
        self.value = value
        tk.Label(self, text=label, bg=BG, fg=SUB, font=FONT_UI_S,
                 width=4, anchor="w").pack(side="left")
        self.btn = FlatButton(self, self._label_text(), command=self._popup,
                              accent=CYAN, height=30, padx=10, font=FONT_UI_S)
        self.btn.pack(side="left", fill="x", expand=True)

    def _current_name(self):
        if self.value is None:
            return "系统默认"
        for i, name, sr, api in self.devices:
            if i == self.value:
                short = "WASAPI" if "WASAPI" in api else api.replace("Windows ", "")
                return "%s · %s" % (name, short)
        return "系统默认"

    def _label_text(self):
        text = self._current_name()
        return text if len(text) <= 40 else text[:39] + "…"

    def _popup(self):
        m = tk.Menu(self, tearoff=0, bg=PANEL, fg=TEXT, bd=0,
                    activebackground=LINE, activeforeground=TEXT,
                    font=FONT_UI_S)
        m.add_radiobutton(label="系统默认", command=lambda: self._pick(None))
        if self.devices:
            m.add_separator()
        for i, name, sr, api in self.devices:
            short = "WASAPI" if "WASAPI" in api else api.replace("Windows ", "")
            m.add_radiobutton(
                label="%s  ·  %s" % (name[:46], short),
                command=lambda idx=i: self._pick(idx))
        try:
            x = self.btn.winfo_rootx()
            y = self.btn.winfo_rooty() + self.btn.winfo_height()
            m.tk_popup(x, y)
        finally:
            m.grab_release()

    def _pick(self, idx):
        if idx == self.value:
            return
        self.value = idx
        self.btn.set_text(self._label_text())
        self.on_change()


class RealtimeWindow:
    """界面上点「麦克风变声」弹出来的小窗口。"""

    def __init__(self, master, mode="m2f"):
        import tkinter as tk
        self.tk = tk
        self.win = tk.Toplevel(master)
        self.win.title("麦克风实时变声")
        self.win.configure(bg=BG)
        self.win.geometry("452x376")
        self.win.resizable(False, False)
        self.eng = None

        tk.Label(self.win, text="麦克风实时变声", bg=BG, fg=TEXT,
                 font=FONT_TITLE, anchor="w").pack(fill="x", padx=20, pady=(18, 0))
        tk.Label(self.win, text="边说话边输出，戴耳机听", bg=BG, fg=SUB,
                 font=FONT_UI_S, anchor="w").pack(fill="x", padx=20, pady=(2, 14))

        tk.Label(self.win, text="转换模式", bg=BG, fg=SUB, font=FONT_UI_S,
                 anchor="w").pack(fill="x", padx=20, pady=(0, 6))
        self.seg = SegSwitch(self.win, [("m2f", "男声 → 女声"),
                                        ("f2m", "女声 → 男声")],
                             mode, height=36)
        self.seg.pack(fill="x", padx=20)

        self.sw_denoise = Switch(self.win, "降噪（切掉 80 Hz 以下 + 压底噪）",
                                 value=True, command=self.on_denoise, bg=BG)
        self.sw_denoise.pack(fill="x", padx=20, pady=(12, 0))

        self.pick_in = _DevicePicker(self.win, "输入", "input", None,
                                     self.on_device_change)
        self.pick_in.pack(fill="x", padx=20, pady=(12, 0))
        self.pick_out = _DevicePicker(self.win, "输出", "output", None,
                                      self.on_device_change)
        self.pick_out.pack(fill="x", padx=20, pady=(6, 0))

        self.lbl_state = tk.Label(self.win, text="未开始", bg=BG, fg=SUB,
                                  font=FONT_UI_S, anchor="w")
        self.lbl_state.pack(fill="x", padx=20, pady=(14, 0))
        self.lbl_note = tk.Label(self.win, text="", bg=BG, fg=DANGER,
                                 font=FONT_UI_S, anchor="w", wraplength=404,
                                 justify="left")
        self._note_shown = False

        row = tk.Frame(self.win, bg=BG)
        row.pack(fill="x", padx=20, pady=(14, 0))
        self.btn_start = FlatButton(row, "开始", command=self.on_start,
                                    primary=True, accent=AMBER,
                                    height=36, width=104)
        self.btn_start.pack(side="left")
        self.btn_stop = FlatButton(row, "停止", command=self.on_stop,
                                   accent=CYAN, height=36, width=104)
        self.btn_stop.pack(side="left", padx=(10, 0))

        tk.Frame(self.win, bg=LINE, height=1).pack(fill="x", padx=20,
                                                   pady=(18, 0))
        tk.Label(self.win, text="延迟约 0.5 s；不戴耳机容易啸叫\n"
                               "接进 QQ / 微信：输出选 CABLE Input，\n"
                               "再把聊天软件的麦克风设成 CABLE Output",
                 bg=BG, fg=SUB, font=FONT_UI_S, anchor="w", justify="left",
                 wraplength=420
                 ).pack(fill="x", padx=20, pady=(10, 0))
        self.win.protocol("WM_DELETE_WINDOW", self.on_close)
        # 让 Tk 自己算需要多高，避免最后一行被裁（固定 452 宽，内容高不固定）
        self.win.update_idletasks()
        self.win.geometry("452x%d" % (self.win.winfo_reqheight() + 4))

    def _set_state(self, text, color=None):
        self.lbl_state.configure(text=text,
                                 fg=color or SUB)

    def _set_note(self, text):
        self.lbl_note.configure(text=text)
        if text and not self._note_shown:      # 有内容才占位，平时不留空行
            self.lbl_note.pack(fill="x", padx=20, after=self.lbl_state)
            self._note_shown = True
        elif not text and self._note_shown:
            self.lbl_note.pack_forget()
            self._note_shown = False

    def on_denoise(self, on):
        if self.eng is not None:
            self.eng.set_denoise(on)
        self._set_state("降噪已" + ("打开" if on else "关闭"), SUB)

    def on_device_change(self):
        """换设备：正在跑就先停，再按新设备重开（采样率也跟着换）。"""
        if self.eng is not None:
            self.on_stop()
            self.on_start()
        else:
            self._set_state("设备已切换，点「开始」生效", SUB)

    def on_start(self):
        if self.eng is not None:
            return
        self._set_state("正在打开音频设备……", CYAN)
        self.win.update_idletasks()
        self._set_note("")
        try:
            self.eng = Engine(mode=self.seg.get(),
                              denoise=self.sw_denoise.get(),
                              in_device=self.pick_in.value,
                              out_device=self.pick_out.value)
            self.eng.start()
        except Exception as e:
            self.eng = None
            self._set_state("打开音频设备失败", DANGER)
            self._set_note(str(e))
            return
        self._set_state("运行中 · %d Hz —— 对着麦克风说话" % self.eng.sr, CYAN)

    def on_stop(self):
        if self.eng is not None:
            self.eng.stop()
            self.eng = None
        self._set_state("已停止", SUB)

    def on_close(self):
        self.on_stop()
        self.win.destroy()
