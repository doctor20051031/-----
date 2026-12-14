# -*- coding: utf-8 -*-
"""男女声互转 · 桌面演示程序。

界面结构（一屏一条线，从上到下就是把声音处理一遍的顺序）：
    左栏  01 音频 → 02 转换参数 → 03 执行
    右栏  转换结果：大读数、参数明细、试听、保存
    波形与语谱按需在单独窗口打开，主界面只留读数与操作

配色约定见 ui_kit：青 = 原声，琥珀 = 变声结果，颜色只用于区分「谁是谁」。
"""
import os
import sys
import threading
import time

BASE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(BASE, "pylibs"))
sys.path.insert(0, os.path.join(BASE, "src"))

import numpy as np  # noqa: E402
import tkinter as tk  # noqa: E402
from tkinter import filedialog, messagebox  # noqa: E402

import audioio  # noqa: E402

SR = audioio.SR_DEFAULT
REC_SR = 44100                # 录音用声卡常见采样率，录完再降到 SR

from ui_kit import (BG, PANEL, PANEL2, LINE, TEXT, SUB, CYAN, AMBER,
                    CYAN_DIM, AMBER_DIM, DANGER, FONT_UI, FONT_UI_S,
                    FONT_TITLE, FONT_MONO, FONT_HERO, FONT_MONO_S, _font,
                    FlatButton, SegSwitch, Slider, Switch)


def _play(arr: np.ndarray, sr: int):
    """播放一段音频；设备不支持 16k 时自动重采样到 44.1k 再播。"""
    import sounddevice as sd
    try:
        sd.play(arr, sr)
    except Exception:
        y = audioio.resample_to(arr, sr, 44100)
        sd.play(y, 44100)


def _db(v):
    return 20.0 * np.log10(max(float(v), 1e-6))


class LevelMeter(tk.Canvas):
    """录音电平条：只回答一个问题——现在音量够不够。"""

    SEG = 30

    def __init__(self, master, height=8):
        super().__init__(master, height=height, bg=PANEL,
                         highlightthickness=0, bd=0)
        self._v = 0.0
        self.bind("<Configure>", lambda e: self._redraw())

    def set(self, v):
        v = float(max(0.0, min(1.0, v)))
        if abs(v - self._v) < 0.012:
            return
        self._v = v
        self._redraw()

    def _redraw(self):
        self.delete("all")
        w, h = self.winfo_width(), self.winfo_height()
        if w < 20:
            return
        gap = 3
        seg_w = max(2.0, (w - gap * (self.SEG - 1)) / self.SEG)
        lit = int(round(self._v * self.SEG))
        hot = self._v > 0.86
        for i in range(self.SEG):
            x0 = i * (seg_w + gap)
            color = (DANGER if hot else CYAN) if i < lit else LINE
            self.create_rectangle(x0, 1, x0 + seg_w, h - 1,
                                  fill=color, outline="")


# --------------------------------------------------------------- 主程序
class VoiceApp:
    def __init__(self, root: tk.Tk):
        self.root = root
        self.root.title("男女声互转 · 电子电路设计基础大作业")
        self.root.geometry("1120x720")
        self.root.minsize(980, 640)
        self.root.configure(bg=BG)

        self.x = None            # 原声
        self.y = None            # 变声结果
        self.sr = SR
        self.path = ""
        self.info = {}
        self._sync = False

        # 录音状态
        self._rec = None
        self._rec_chunks = []
        self._rec_t0 = 0.0
        self._rec_level = 0.0

        self.plot_win = None

        self._build()
        self._warm_up()

    # ------------------------------------------------------------ 预热
    def _warm_up(self, on_done=None):
        """后台预热：把 scipy 多相滤波等一次性开销挪到启动时。"""
        def job():
            t0 = time.perf_counter()
            try:
                from voice import convert as _conv
                n = SR // 2
                tt = np.arange(n) / SR
                dummy = sum(np.sin(2 * np.pi * 130 * k * tt) / k
                            for k in range(1, 9))
                dummy = (0.2 * dummy / np.max(np.abs(dummy))).astype(np.float32)
                _conv(dummy, SR, "m2f", 1.3, 1.05)
            except Exception as e:
                print(f"[warm-up] 失败（不影响使用）：{e}", flush=True)
            print(f"[warm-up] {time.perf_counter() - t0:.2f}s", flush=True)
            if on_done is not None:
                self.root.after(0, on_done)

        threading.Thread(target=job, daemon=True).start()

    # ------------------------------------------------------------ 界面
    def _build(self):
        self._build_header()

        body = tk.Frame(self.root, bg=BG)
        body.pack(fill="both", expand=True)

        left = tk.Frame(body, bg=PANEL, width=320)
        left.pack(side="left", fill="y")
        left.pack_propagate(False)
        self._build_left(left)

        tk.Frame(body, bg=LINE, width=1).pack(side="left", fill="y")

        right = tk.Frame(body, bg=BG)
        right.pack(side="left", fill="both", expand=True)
        self._build_right(right)

        self._build_status()

    def _build_header(self):
        head = tk.Frame(self.root, bg=PANEL, height=58)
        head.pack(fill="x")
        head.pack_propagate(False)

        box = tk.Frame(head, bg=PANEL)
        box.pack(side="left", padx=(20, 0))
        tk.Label(box, text="男女声互转", bg=PANEL, fg=TEXT,
                 font=_font(["Microsoft YaHei UI", "Microsoft YaHei"], 14, "bold")
                 ).pack(anchor="w")
        tk.Label(box, text="电子电路设计基础 · 基频与共振峰的分离调节",
                 bg=PANEL, fg=SUB, font=FONT_UI_S).pack(anchor="w")

        FlatButton(head, "麦克风实时变声", command=self.on_realtime,
                   accent=AMBER, height=32, padx=16
                   ).pack(side="right", padx=20)

        tk.Frame(self.root, bg=LINE, height=1).pack(fill="x")

    def _section(self, parent, index, title):
        """一段 = 一行序号 + 标题 + 上面一条细线。"""
        tk.Frame(parent, bg=LINE, height=1).pack(fill="x", pady=(16, 0))
        bar = tk.Frame(parent, bg=PANEL)
        bar.pack(fill="x", pady=(9, 10))
        tk.Label(bar, text=index, bg=PANEL, fg=DANGER if False else SUB,
                 font=FONT_MONO_S).pack(side="left")
        tk.Label(bar, text="  " + title, bg=PANEL, fg=TEXT,
                 font=FONT_UI_S).pack(side="left")
        box = tk.Frame(parent, bg=PANEL)
        box.pack(fill="x")
        return box

    def _build_left(self, left):
        pad = tk.Frame(left, bg=PANEL)
        pad.pack(fill="both", expand=True, padx=20, pady=(2, 16))

        # ---- 01 音频
        box = self._section(pad, "01", "音频来源")
        row = tk.Frame(box, bg=PANEL)
        row.pack(fill="x")
        FlatButton(row, "打开音频", command=self.on_open, accent=CYAN,
                   height=34, width=136).pack(side="left")
        self.btn_rec = FlatButton(row, "●  录音", command=self.on_record,
                                  accent=CYAN, height=34, width=136)
        self.btn_rec.pack(side="left", padx=(8, 0))

        self.lbl_rec = tk.Label(box, text="点「录音」开始，再点一次结束",
                                bg=PANEL, fg=SUB, font=FONT_UI_S, anchor="w")
        self.lbl_rec.pack(fill="x", pady=(9, 0))
        # 电平条平时不占位，开始录音才出现（常显会变成一条虚线，看着像分隔线）
        self.meter = LevelMeter(box, height=8)

        self.lbl_file = tk.Label(box, text="尚未载入音频", bg=PANEL, fg=SUB,
                                 font=FONT_UI_S, anchor="w", justify="left",
                                 wraplength=270)
        self.lbl_file.pack(fill="x", pady=(9, 0))

        # ---- 02 转换
        box = self._section(pad, "02", "转换参数")
        self.seg = SegSwitch(box, [("m2f", "男声 → 女声"), ("f2m", "女声 → 男声")],
                             value="m2f", command=self.on_mode)
        self.seg.pack(fill="x", pady=(0, 12))

        self.sw_auto = Switch(box, "自动匹配说话人音高", value=True,
                              command=lambda _v: self.on_auto())
        self.sw_auto.pack(anchor="w", pady=(0, 14))

        self.sl_k1 = Slider(box, "音高比 k1", 0.40, 2.20, 1.75,
                            accent="#A7B0BD", on_change=self._on_slider)
        self.sl_k1.pack(fill="x", pady=(0, 12))
        self.sl_k2 = Slider(box, "共振峰比 k2", 0.70, 1.40, 1.13,
                            accent="#A7B0BD", on_change=self._on_slider)
        self.sl_k2.pack(fill="x")

        # ---- 03 执行
        box = self._section(pad, "03", "执行")
        self.btn_convert = FlatButton(box, "开始转换", command=self.on_convert,
                                      accent=AMBER, primary=True, height=40)
        self.btn_convert.pack(fill="x")

    def _build_right(self, right):
        pad = tk.Frame(right, bg=BG, padx=28, pady=22)
        pad.pack(fill="both", expand=True)

        tk.Label(pad, text="转换结果", bg=BG, fg=SUB, font=FONT_UI_S
                 ).pack(anchor="w")

        # 唯一的大号视觉重点：基频从多少变成多少
        hero = tk.Frame(pad, bg=BG)
        hero.pack(anchor="w", fill="x", pady=(6, 0))
        f_huge = _font(["Cascadia Mono", "Consolas"], 42)
        self.hero_nums = tk.Frame(hero, bg=BG)
        self.lbl_f0_in = tk.Label(self.hero_nums, text="—", bg=BG, fg=CYAN,
                                  font=f_huge)
        self.lbl_f0_in.pack(side="left")
        tk.Label(self.hero_nums, text="→", bg=BG, fg=SUB,
                 font=_font(["Cascadia Mono", "Consolas"], 24)
                 ).pack(side="left", padx=12)
        self.lbl_f0_out = tk.Label(self.hero_nums, text="—", bg=BG, fg=AMBER,
                                   font=f_huge)
        self.lbl_f0_out.pack(side="left")
        tk.Label(self.hero_nums, text="Hz", bg=BG, fg=SUB, font=FONT_UI_S
                 ).pack(side="left", padx=(10, 0), pady=(22, 0))

        # 空状态：不要留两个孤零零的破折号，那看着像坏掉的符号
        self.lbl_hero_empty = tk.Label(
            hero, text="还没有结果", bg=BG, fg=SUB,
            font=_font(["Microsoft YaHei UI", "Microsoft YaHei"], 20))
        self.lbl_hero_empty.pack(side="left", pady=(14, 0))

        self.lbl_hint = tk.Label(pad, text="载入或录一段音频后会自动转换",
                                 bg=BG, fg=SUB, font=FONT_UI_S, anchor="w")
        self.lbl_hint.pack(fill="x", pady=(2, 0))

        tk.Frame(pad, bg=LINE, height=1).pack(fill="x", pady=(18, 0))

        # 参数明细：键列固定宽度，值列等宽数字，整段对齐
        grid = tk.Frame(pad, bg=BG)
        grid.pack(fill="x", pady=(14, 0))
        grid.columnconfigure(0, minsize=104)
        grid.columnconfigure(1, weight=1)
        self.kv = {}
        rows = [("pitch", "音高比 k1"), ("formant", "共振峰比 k2"),
                ("band", "基频区间"), ("dur", "时长"),
                ("n", "采样点"), ("cost", "处理耗时")]
        for i, (key, name) in enumerate(rows):
            tk.Label(grid, text=name, bg=BG, fg=SUB, font=FONT_UI_S,
                     anchor="w").grid(row=i, column=0, sticky="w", pady=3)
            v = tk.Label(grid, text="—", bg=BG, fg=TEXT, font=FONT_MONO_S,
                         anchor="w")
            v.grid(row=i, column=1, sticky="w", pady=3)
            self.kv[key] = v

        tk.Frame(pad, bg=LINE, height=1).pack(fill="x", pady=(16, 0))

        # 试听
        row = tk.Frame(pad, bg=BG)
        row.pack(fill="x", pady=(14, 0))
        FlatButton(row, "▶  原声", command=lambda: self.on_play("src"),
                   accent=CYAN, height=34, width=120, bar=True
                   ).pack(side="left")
        FlatButton(row, "▶  变声", command=lambda: self.on_play("out"),
                   accent=AMBER, height=34, width=120, bar=True
                   ).pack(side="left", padx=(10, 0))
        FlatButton(row, "■  停止", command=self.on_stop, accent=SUB,
                   height=34, width=110).pack(side="left", padx=(10, 0))

        # 查看图像 + 保存
        row = tk.Frame(pad, bg=BG)
        row.pack(fill="x", pady=(10, 0))
        FlatButton(row, "查看波形与语谱…", command=self.on_show_plots,
                   accent=CYAN, height=34, width=180).pack(side="left")
        FlatButton(row, "保存 WAV", command=self.on_save_wav, accent=CYAN,
                   height=34, width=110).pack(side="left", padx=(10, 0))
        FlatButton(row, "保存 MP3", command=self.on_save_mp3, accent=CYAN,
                   height=34, width=110).pack(side="left", padx=(10, 0))

        # 贴底一行注脚：只留最需要的一句话（两只旋钮各管什么）
        foot = tk.Frame(pad, bg=BG)
        foot.pack(side="bottom", fill="x", pady=(12, 0))
        tk.Frame(foot, bg=LINE, height=1).pack(fill="x", pady=(0, 8))
        tk.Label(foot, anchor="w", bg=BG, fg=SUB, font=FONT_UI_S,
                 text="k1 改音高、k2 改音色；变调不变速，转换前后逐点对齐、"
                      "时长不变。").pack(fill="x")

    def _build_status(self):
        tk.Frame(self.root, bg=LINE, height=1).pack(fill="x", side="bottom")
        bar = tk.Frame(self.root, bg=PANEL, height=28)
        bar.pack(fill="x", side="bottom")
        bar.pack_propagate(False)
        self.lbl_status = tk.Label(bar, text="请先打开一段录音，或点「● 录音」自己录",
                                   bg=PANEL, fg=SUB, font=FONT_UI_S, anchor="w")
        self.lbl_status.pack(side="left", padx=20)

    def _set_status(self, text, color=SUB):
        self.lbl_status.configure(text=text, fg=color)

    # ------------------------------------------------------------ 图像窗口
    def on_show_plots(self):
        from plotwin import PlotWindow
        if self.plot_win is not None and self.plot_win.winfo_exists():
            self.plot_win.lift()
            self.plot_win.focus_force()
        else:
            self.plot_win = PlotWindow(self.root, sr=self.sr)
            self.plot_win.protocol("WM_DELETE_WINDOW", self._close_plots)
        self.plot_win.set_data(self.x, self.y, self.sr)

    def _close_plots(self):
        if self.plot_win is not None:
            self.plot_win.destroy()
        self.plot_win = None

    def _refresh_plots(self):
        if self.plot_win is not None and self.plot_win.winfo_exists():
            self.plot_win.set_data(self.x, self.y, self.sr)

    # ------------------------------------------------------------ 事件
    def _on_slider(self, _value=None):
        if self._sync:
            return
        if self.sw_auto.get():
            self.sw_auto.set(False)
            self._set_status("已改为手动参数", SUB)

    def on_auto(self):
        if self.sw_auto.get() and self.x is not None:
            self.on_convert()

    def on_mode(self):
        if self.seg.get() == "m2f":
            self.sl_k1.set(1.75)
            self.sl_k2.set(1.13)
        else:
            self.sl_k1.set(0.57)
            self.sl_k2.set(0.88)
        self.sw_auto.set(True)
        if self.x is not None:
            self.on_convert()

    # ------------------------------------------------------------ 录音
    def on_record(self):
        if self._rec is not None:
            self._stop_record()
            return
        import sounddevice as sd
        self._rec_chunks = []
        self._rec_level = 0.0
        try:
            self._rec = sd.InputStream(samplerate=REC_SR, channels=1,
                                       dtype="float32", callback=self._rec_cb)
            self._rec.start()
        except Exception as e:
            self._rec = None
            messagebox.showerror("录音打不开", f"{e}\n\n可以改用「打开音频」。")
            self._set_status("录音失败：麦克风打不开", DANGER)
            return
        self._rec_t0 = time.time()
        self.meter.pack(fill="x", pady=(8, 0), after=self.lbl_rec)
        self.lbl_file.configure(text="录音中…说话就会实时显示电平")
        self.btn_rec.set_text("■  停止")
        self.btn_rec.set_accent(DANGER)
        self._set_status("正在录音…… 说完再点一次「■ 停止」", DANGER)
        self._tick_rec()

    def _rec_cb(self, indata, frames, time_info, status):
        self._rec_chunks.append(indata.copy())
        r = float(np.sqrt(np.mean(np.square(indata))))
        self._rec_level = max(r, self._rec_level * 0.88)

    def _tick_rec(self):
        if self._rec is None:
            return
        t = time.time() - self._rec_t0
        self.lbl_rec.configure(text=f"● 录音中   {int(t) // 60}:{t % 60:04.1f}",
                               fg=DANGER)
        self.meter.set(np.clip((_db(self._rec_level) + 60.0) / 50.0, 0.0, 1.0))
        self.root.after(80, self._tick_rec)

    def _stop_record(self):
        try:
            self._rec.stop()
            self._rec.close()
        except Exception:
            pass
        self._rec = None
        self.btn_rec.set_text("●  录音")
        self.btn_rec.set_accent(CYAN)
        self.meter.set(0.0)
        self.meter.pack_forget()

        if not self._rec_chunks:
            self.lbl_rec.configure(text="没录到声音", fg=DANGER)
            return
        x = np.concatenate(self._rec_chunks).reshape(-1).astype(np.float64)
        dur = len(x) / REC_SR
        if dur < 0.4:
            self.lbl_rec.configure(text=f"只录到 {dur:.1f} s，太短了", fg=DANGER)
            self._set_status("录音太短，请重录", DANGER)
            return
        peak = float(np.max(np.abs(x))) or 1.0
        x = x / peak * 0.9                     # 峰值归一，远离削波
        x = audioio.resample_to(x, REC_SR, SR)
        self.x, self.sr, self.path = x, SR, ""
        self.y, self.info = None, {}
        self.lbl_rec.configure(text=f"已录制 {dur:.1f} s", fg=SUB)
        self.lbl_file.configure(text=f"麦克风录音  ·  {dur:.2f} s  ·  {SR} Hz")
        self._set_status(f"录音完成 {dur:.2f} s，开始转换", TEXT)
        self._refresh_plots()
        self.on_convert()

    # ------------------------------------------------------------ 载入 / 转换
    def on_open(self):
        path = filedialog.askopenfilename(
            title="选择一段录音",
            filetypes=[("音频", "*.wav *.mp3 *.flac *.ogg *.m4a"), ("全部", "*.*")])
        if not path:
            return
        try:
            x, sr = audioio.load_any(path, sr=SR)
        except Exception as e:
            messagebox.showerror("打不开", f"{e}")
            return
        self.x, self.sr, self.path = x, sr, path
        self.y, self.info = None, {}
        self.lbl_file.configure(
            text=f"{os.path.basename(path)}\n{len(x) / sr:.2f} s  ·  {sr} Hz")
        self.lbl_rec.configure(text="点「录音」开始，再点一次结束", fg=SUB)
        self._set_status(f"已载入 {os.path.basename(path)}  "
                         f"{len(x) / sr:.2f} s  {sr} Hz", TEXT)
        self._refresh_plots()
        self.on_convert()

    def on_convert(self):
        if self.x is None:
            messagebox.showinfo("还没音频", "先打开一段录音，或点「● 录音」。")
            return
        self._clear_result()
        self._set_status("转换中……", AMBER)
        threading.Thread(target=self._convert_worker, daemon=True).start()

    def _clear_result(self):
        self.hero_nums.pack_forget()
        self.lbl_hero_empty.pack(side="left", pady=(10, 0))
        for v in self.kv.values():
            v.configure(text="—", fg=SUB)

    def _convert_worker(self):
        from voice import convert
        t0 = time.time()
        try:
            kw = {}
            if not self.sw_auto.get():
                kw = {"pitch_ratio": float(self.sl_k1.get()),
                      "formant_ratio": float(self.sl_k2.get())}
            y, info = convert(self.x, self.sr, mode=self.seg.get(),
                              return_info=True, **kw)
        except Exception as e:
            self.root.after(0, lambda: messagebox.showerror("转换失败", f"{e}"))
            self.root.after(0, lambda: self._set_status("转换失败", DANGER))
            return
        dt = time.time() - t0
        self.y, self.info = y, info
        self.root.after(0, lambda: self._after_convert(dt))

    def _after_convert(self, dt):
        info = self.info
        a, b = info["f0_in"], info["f0_out"]
        self.lbl_hero_empty.pack_forget()
        self.hero_nums.pack(side="left")
        self.lbl_f0_in.configure(text=f"{a['median']:.0f}")
        self.lbl_f0_out.configure(text=f"{b['median']:.0f}")
        dur = len(self.x) / self.sr
        self.lbl_hint.configure(
            text="男声 → 女声" if self.seg.get() == "m2f" else "女声 → 男声")
        self.kv["pitch"].configure(text=f"×{info['pitch_ratio']:.2f}")
        self.kv["formant"].configure(text=f"×{info['formant_ratio']:.2f}")
        self.kv["band"].configure(
            text=f"{a['p5']:.0f}–{a['p95']:.0f} → {b['p5']:.0f}–{b['p95']:.0f} Hz")
        self.kv["dur"].configure(text=f"{dur:.2f} s（不变）")
        self.kv["n"].configure(text=f"{len(self.x)} → {len(self.y)}")
        self.kv["cost"].configure(
            text=f"{dt:.2f} s · RTF {dt / max(dur, 1e-6):.2f}")
        for v in self.kv.values():
            v.configure(fg=TEXT)
        self._set_status(f"转换完成    {dur:.2f}s    耗时 {dt:.2f}s    "
                         f"采样点 {len(self.x)} → {len(self.y)}"
                         f"（差 {len(self.y) - len(self.x)}）", TEXT)
        self._sync = True
        self.sl_k1.set(info["pitch_ratio"])
        self.sl_k2.set(info["formant_ratio"])
        self._sync = False
        self._refresh_plots()

    # ------------------------------------------------------------ 播放 / 保存
    def on_play(self, which):
        arr = self.x if which == "src" else self.y
        if arr is None:
            self._set_status("还没有" + ("原声" if which == "src" else "变声结果"),
                             DANGER)
            return
        _play(arr, self.sr)
        self._set_status("正在播放" + ("原声" if which == "src" else "变声结果"),
                         CYAN if which == "src" else AMBER)

    def on_stop(self):
        import sounddevice as sd
        sd.stop()
        self._set_status("已停止")

    def _save(self, ext):
        if self.y is None:
            messagebox.showinfo("还没有结果", "先点「开始转换」。")
            return
        stem = os.path.splitext(os.path.basename(self.path))[0] or "录音"
        path = filedialog.asksaveasfilename(
            defaultextension=ext, initialfile=f"{stem}_{self.seg.get()}{ext}",
            filetypes=[(ext.upper().strip("."), "*" + ext)])
        if not path:
            return
        if ext == ".wav":
            audioio.save(path, self.y, self.sr)
        else:
            tmp = path[:-4] + "_tmp.wav"
            audioio.save(tmp, self.y, self.sr)
            ok = audioio.to_mp3(tmp, path)
            try:
                os.remove(tmp)
            except OSError:
                pass
            if not ok:
                messagebox.showerror("转 MP3 失败", "找不到 ffmpeg，请改存 WAV。")
                self._set_status("保存 MP3 失败", DANGER)
                return
        self._set_status(f"已保存：{path}", TEXT)

    def on_save_wav(self):
        self._save(".wav")

    def on_save_mp3(self):
        self._save(".mp3")

    def on_realtime(self):
        try:
            from realtime import RealtimeWindow
            RealtimeWindow(self.root, mode=self.seg.get())
        except Exception as e:
            messagebox.showerror("实时变声打不开", f"{e}")


def main():
    root = tk.Tk()
    app = VoiceApp(root)

    def load_demo():
        demo = os.path.join(BASE, "audio", "raw", "男声甲_s2.wav")
        if os.path.exists(demo):
            app.x, app.sr = audioio.load(demo)
            app.path = demo
            app.lbl_file.configure(
                text=f"{os.path.basename(demo)}\n"
                     f"{len(app.x) / app.sr:.2f} s  ·  {app.sr} Hz")
            app._refresh_plots()
            app.on_convert()

    if "--demo" in sys.argv:
        def kick():
            app._warm_up(on_done=load_demo)

        root.after(300, kick)

    if "--plots" in sys.argv:
        root.after(3000, app.on_show_plots)

    if "--smoke" in sys.argv:
        def run():
            load_demo()
            root.after(6000, finish)

        def finish():
            ok = app.y is not None and len(app.y) == len(app.x)
            print("SMOKE_OK" if ok else "SMOKE_FAIL")
            if ok:
                print("F0", app.info["f0_in"]["median"], "->",
                      app.info["f0_out"]["median"])
            root.destroy()

        root.after(800, run)
    root.mainloop()


if __name__ == "__main__":
    main()
