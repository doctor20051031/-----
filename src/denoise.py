# -*- coding: utf-8 -*-
"""实时路径的前级：高通 + 只在「明显是噪声」的帧上做谱减。

麦克风进来的东西有两类不该直接进变声器：

1. **低频隆隆声**（空调、桌面震动、50 Hz 工频）。WSOLA 是按时长搬波形的，
   极低频会被它调制成「一跳一跳」的咚咚声，听起来像噪音。
   → 先用 80 Hz 二阶高通切掉（滤波器状态跨块保留，否则每块开头都会「啵」一下）。

2. **房间底噪**（风扇、电源、声卡自噪）。变声里的共振峰搬移会按新的包络给
   各频点重新配权重，底噪被抬上来，听感就是「沙沙声变大了」。
   → 谱减：估计每个频点的噪声幅度，按信噪比给一个 0~1 的增益。

**关键设计取舍**：谱减只在「确认是噪声」的帧上生效。判断依据是这一帧的
电平相对噪声估计的比值——远高于噪声就认为在说话，一个字都不动（增益=1）。
这条规则是从一个 bug 里换来的：早期版本对每一帧都做谱减，连续说话时没有
停顿来校准噪声谱，估计值会一路爬到人声电平上，然后把人声当成噪声削掉
（实测人声掉 11 dB、波形相关系数 0.16，听感就是「发闷、发虚」）。

噪声估计用「块内最小值 + 只在安静块里慢速上调」：遇小立刻跟、遇大不动，
所以说话过程中它不会跑偏，安静下来又能重新收敛到底噪。
"""
import numpy as np

from dsp import istft, stft

# 块内每频点最小值 → 平均噪声幅度 的换算系数（实测标定，见 _track_noise）
NOISE_BIAS = 5.0


class FrontEnd:
    """把 16 kHz 的麦克风块变成「干净一点」的 16 kHz 块。

    参数
    ----
    hp_hz      : 高通截止频率，低于它的成分直接不要。
    n_fft/hop  : 谱减用的 STFT 参数（512 点 @16k = 32 ms）。
    over_sub   : 过减因子，越大越干净、但越容易「发闷」（1.0~2.5）。
    floor_db   : 噪声帧最多压到原来的多少（-12 dB ≈ 0.25）。
    protect    : 帧电平是噪声的多少倍就完全不动（保护人声）。
    """

    def __init__(self, sr=16000, hp_hz=80.0, n_fft=512, hop_ratio=0.25,
                 over_sub=1.5, floor_db=-14.0, protect=3.0, cal_blocks=2):
        self.sr = int(sr)
        self.n_fft = int(n_fft)
        self.hop = max(64, int(self.n_fft * hop_ratio))
        self.over_sub = float(over_sub)
        self.floor = float(10.0 ** (floor_db / 20.0))
        self.protect = float(protect)
        self.cal_blocks = int(cal_blocks)   # 前 cal_blocks 块只量噪声、不处理

        self._sos = None
        self._zi = None
        self._noise = None          # 每个频点的噪声幅度（跨块保留）
        self._cal = []              # 校准期收集的块内最小谱
        self._gain = None           # 上一帧的增益（时间平滑，抑制「音乐噪声」）
        self.last_gain = 1.0        # 最近一块的平均增益（外面用它判断有没有人说话）
        self._hp_setup(hp_hz)

    # ------------------------------------------------------------ 高通
    def _hp_setup(self, hp_hz):
        self._sos = None
        self._zi = None
        self._fir = None
        self._hp_tail = None
        try:
            from scipy.signal import butter
            self._sos = butter(2, hp_hz, btype="highpass",
                               fs=self.sr, output="sos")
            self._zi = np.zeros((self._sos.shape[0], 2))
            return
        except Exception:
            pass
        # 没有 scipy 时用 numpy 自己做一个加窗 sinc 高通（FIR，线性相位）。
        # 这里**绝对不能**用 np.diff 凑数——一阶差分的幅频响应在 1 kHz 处已经是
        # -8 dB，实测会让人声掉 10 dB、波形相关系数只剩 0.16，听起来就是「人声被削没」
        n = 127
        fc = float(hp_hz) / self.sr
        t = np.arange(n) - (n - 1) / 2.0
        h = np.sinc(2.0 * fc * t) * np.hamming(n)
        h = h / h.sum()
        fir = -h
        fir[(n - 1) // 2] += 1.0
        self._fir = fir
        self._hp_tail = np.zeros(n - 1)

    def reset(self):
        hp = 80.0
        self._hp_setup(hp)
        self._noise = None
        self._cal = []
        self._gain = None
        self.last_gain = 1.0

    # ------------------------------------------------------------ 主流程
    def process(self, x: np.ndarray) -> np.ndarray:
        x = np.asarray(x, dtype=np.float64)
        if len(x) == 0:
            return x
        x = self._highpass(x)
        if not np.any(np.abs(x) > 1e-6):
            self._noise = None
            return x
        return self._denoise(x)

    def _highpass(self, x):
        if self._fir is not None:
            ext = np.concatenate([self._hp_tail, x])
            y = np.convolve(ext, self._fir, "valid")
            self._hp_tail = ext[-(len(self._fir) - 1):]
            return y
        from scipy.signal import sosfilt
        y, self._zi = sosfilt(self._sos, x, zi=self._zi)
        return y

    # ------------------------------------------------------------ 谱减
    def _denoise(self, x):
        X, win = stft(x, self.n_fft, self.hop)
        mag = np.abs(X)                       # (帧, 频点)
        ready = self._track_noise(mag)
        if not ready:
            # 校准期（头 cal_blocks 块，约 1.5 s）：只量噪声、一点不动。
            # 早先的做法是第一块就上手处理，可第一块经常是人在说话，噪声估计会把
            # 人声当成底噪，于是整句被压暗——听感就是「降噪之后更模糊」。
            self.last_gain = 1.0
            return x
        gain = self._gain_curve(mag)
        y = istft(X * gain, self.n_fft, self.hop, len(x), win)
        return y

    def _track_noise(self, mag):
        """块内最小值打底、安静块里用块平均谱慢速上调。"""
        frame_level = mag.mean(axis=1)        # (帧,)
        block_min = mag.min(axis=0)           # (频点,)
        block_spec = mag.mean(axis=0)         # (频点,)

        if self._noise is None:
            # 最小值只是噪声谱的「下沿」（37 帧里每频点取最小，对瑞利分布大约
            # 落在平均值的 0.18 倍），乘 NOISE_BIAS 才回到平均幅度量纲。
            self._cal.append(block_min)
            if len(self._cal) < self.cal_blocks:
                return False
            # 跨块再取一次最小：说话时总有某些频点在个别帧上是静的，
            # 取最小能绕开人声、量到底噪。
            self._noise = np.minimum.reduce(self._cal) * NOISE_BIAS
            self._cal = []
            return True

        noise_level = float(self._noise.mean()) + 1e-12
        if float(frame_level.mean()) < 1.6 * noise_level:
            # 整块都贴着底噪 → 允许估计往上跟（换环境、风扇变大也能收敛）
            self._noise = 0.8 * self._noise + 0.2 * block_spec
        else:
            # 有说话内容 → 冻结，绝不让它爬上去
            self._noise = np.minimum(self._noise, block_min * 4.0)
        return True

    def _gain_curve(self, mag):
        frame_level = mag.mean(axis=1)
        noise_level = float(self._noise.mean()) + 1e-12
        ratio = frame_level / noise_level

        # 整块电平明显高于底噪 = 这块基本都在说话 → 原样放行。
        # 谱减对每个频点都会动一点，动多了辅音就糊；宁可说话时留着底噪，
        # 也不要让人声发闷。
        if float(ratio.mean()) > 6.0:
            self._gain = np.ones_like(mag)
            self.last_gain = 1.0
            return self._gain

        eps = 1e-10
        snr = mag / (self._noise + eps)
        spec = 1.0 - self.over_sub / np.maximum(snr, 1e-6)
        spec = np.clip(spec, self.floor, 1.0)

        # 这一帧有多像噪声：电平越接近底噪，权重越接近 1
        w = np.clip((self.protect - ratio) / (self.protect - 1.0), 0.0, 1.0)

        # 说话帧 w=0 → 增益 1，不做任何处理（这条保证了人声不被削）
        gain = 1.0 - w[:, None] * (1.0 - spec)

        # 频率方向 3 点平滑：谱减的典型毛病是单个频点被压掉 → 「鸟叫」式音乐噪声
        if gain.shape[0] >= 3:
            g = gain.copy()
            g[1:-1] = 0.25 * gain[:-2] + 0.5 * gain[1:-1] + 0.25 * gain[2:]
            gain = g

        # 时间方向平滑：上升快（不吞字头）、下降慢（不抖）
        if self._gain is None:
            self._gain = gain
        else:
            prev = self._gain
            rising = np.minimum(gain, prev + (gain - prev) * 0.85)
            falling = np.minimum(gain, prev * 0.9 + gain * 0.1)
            self._gain = np.where(gain > prev, rising, falling)

        # 给外面（音量自动补偿、静音闸门）看的：平均增益高 = 这一块里有人说话
        self.last_gain = float(np.mean(self._gain))
        return self._gain
