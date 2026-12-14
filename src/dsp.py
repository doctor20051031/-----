# -*- coding: utf-8 -*-
"""基础 DSP 模块：分帧、STFT/ISTFT、倒谱谱包络、包络频率轴搬移。

这里全部用 numpy 手写、不调 scipy —— 好处是每个公式都能直接抄进报告，
答辩时被问到「这一步怎么算的」可以指着代码讲。

单位约定：
    g = 25ms 帧长、10ms 帧移（语音处理的常规值，16000Hz 下 = 400/160 点）
    q = 2.5ms 倒谱提升（lifter）窗长，决定谱包络的平滑程度
"""
import numpy as np


# ---------------------------------------------------------------- 窗与分帧

def hann(n: int, periodic: bool = True) -> np.ndarray:
    """汉宁窗。periodic=True 时 w[n]=0.5-0.5cos(2πn/N)，用于 STFT 分析。"""
    if n <= 0:
        return np.zeros(0)
    if n == 1:
        return np.ones(1)
    if periodic:
        t = np.arange(n) / n
    else:
        t = np.arange(n) / (n - 1)
    return 0.5 - 0.5 * np.cos(2.0 * np.pi * t)


def frame_signal(x: np.ndarray, frame_len: int, hop: int,
                 pad: bool = True) -> np.ndarray:
    """把一维信号切成分帧矩阵，返回 (帧数, frame_len)。两端补零避免边界丢失。"""
    x = np.asarray(x, dtype=np.float64)
    if pad:
        x = np.concatenate([np.zeros(frame_len // 2),
                            x,
                            np.zeros(frame_len // 2 + hop)])
    if len(x) < frame_len:
        x = np.pad(x, (0, frame_len - len(x)))
    n = 1 + (len(x) - frame_len) // hop
    idx = np.arange(frame_len)[None, :] + hop * np.arange(n)[:, None]
    return x[idx]


# ---------------------------------------------------------------- STFT / ISTFT

def stft(x: np.ndarray, n_fft: int, hop: int):
    """短时傅里叶变换。返回 (复数谱, 窗函数)，复数谱形状 (帧数, n_fft//2+1)。"""
    win = hann(n_fft)
    frames = frame_signal(x, n_fft, hop) * win[None, :]
    return np.fft.rfft(frames, axis=1), win


def istft(X: np.ndarray, n_fft: int, hop: int, length: int, win: np.ndarray):
    """重叠相加（WOLA）逆变换。length 指定输出采样点数，保证长度精确。"""
    frames = np.fft.irfft(X, n=n_fft, axis=1)
    n_frames = frames.shape[0]
    total = n_fft + hop * (n_frames - 1)
    y = np.zeros(total)
    wsum = np.zeros(total)
    for i in range(n_frames):
        s = i * hop
        y[s:s + n_fft] += frames[i] * win
        wsum[s:s + n_fft] += win ** 2
    wsum[wsum < 1e-8] = 1.0
    y = y / wsum
    start = n_fft // 2
    y = y[start:start + length]
    if len(y) < length:
        y = np.pad(y, (0, length - len(y)))
    return y


# ---------------------------------------------------------------- 谱包络

def spectral_envelope(mag: np.ndarray, n_fft: int, sr: int,
                      q_ms: float = 2.5) -> np.ndarray:
    """倒谱法求谱包络（每个 STFT 帧一条）。

    原理：对 log|X| 做 IFFT 得到实倒谱 c[q]，q 是「倒频率」（单位：采样点）。
    声道传递函数的倒谱能量集中在低倒频率区（q < 2~3ms），
    而声带激励（基频及其谐波）对应高倒频率的尖峰。
    因此把 q 大于 q0 的部分清零（lifter），再做 FFT 回来，就得到平滑的声道包络。
    """
    log_mag = np.log(np.maximum(mag, 1e-10))
    cep = np.fft.irfft(log_mag, n=n_fft, axis=-1)

    q0 = int(sr * q_ms / 1000.0)
    q0 = max(2, min(q0, n_fft // 2 - 2))

    cep_l = np.zeros_like(cep)
    cep_l[..., :q0 + 1] = cep[..., :q0 + 1]
    cep_l[..., -q0:] = cep[..., -q0:]

    env = np.exp(np.fft.rfft(cep_l, axis=-1).real)
    return env


def warp_envelope(env: np.ndarray, gamma: float, sr: int,
                  n_fft: int) -> np.ndarray:
    """把谱包络在频率轴上缩放 gamma 倍：E'(f) = E(f / gamma)。

    gamma > 1 → 包络被拉伸 → 共振峰整体上移（声道变短，女声化）
    gamma < 1 → 包络被压缩 → 共振峰整体下移（声道变长，男声化）
    用逐点线性插值实现，越界处取边缘值。
    """
    if abs(gamma - 1.0) < 1e-6:
        return env
    n_bins = env.shape[-1]
    df = sr / n_fft
    f = np.arange(n_bins) * df
    src_bin = (f / gamma) / df           # 该频率在源包络里对应的 bin 位置
    i0 = np.floor(src_bin).astype(int)
    frac = src_bin - i0
    i0 = np.clip(i0, 0, n_bins - 2)
    i1 = i0 + 1
    frac = np.clip(frac, 0.0, 1.0)
    return env[..., i0] * (1.0 - frac) + env[..., i1] * frac


def formant_shift(x: np.ndarray, gamma: float, sr: int,
                  frame_ms: float = 32.0, hop_ratio: float = 0.25,
                  q_ms: float = 2.5, max_db: float = 12.0,
                  band=(80.0, 6000.0)) -> np.ndarray:
    """共振峰（音色）搬移，时长与基频都不变。

    做法：STFT → 求谱包络 E → 得到展平激励 D = |X|/E
          → 包络搬移 E' = warp(E, gamma)
          → 新谱 X' = X · (E'/E)      ← 只改幅度、不动相位，所以几乎没有伪影
          → ISTFT

    这一步改的是「声道长度」，听感上是音色变了，音高一点没动。

    关于 max_db / band（这版是修「偶尔的毛刺」时加的）
    --------------------------------------------------
    直接照抄 E'/E 会有严重的数值问题：γ=0.65 时在高频端 E(f/γ) 取到的是
    1.5 倍频处的值，那里包络已经很弱，比值能到 −77~+62 dB（实测干净语音上
    有 4.4% 的频点超过 ±26 dB）。这些点就是听感上「呲啦」一下的来源。
    现在做三件事：
      1. 比值取对数后限幅到 ±max_db（默认 12 dB，对 13% 的搬移绰绰有余）；
      2. 在 band 之外用升余弦把修正量收到 0 dB——语音带外没有共振峰可搬；
      3. 沿频率做 5 点中值平滑，去掉个别 bin 的尖刺。
    """
    n_fft = int(2 ** round(np.log2(sr * frame_ms / 1000.0)))
    n_fft = max(256, min(n_fft, 8192))
    hop = max(64, int(n_fft * hop_ratio))

    X, win = stft(x, n_fft, hop)
    mag = np.abs(X)
    env = spectral_envelope(mag, n_fft, sr, q_ms=q_ms)
    env_w = warp_envelope(env, gamma, sr, n_fft)

    ratio_db = 20.0 * np.log10(np.maximum(env_w, 1e-12)
                               / np.maximum(env, 1e-12))
    ratio_db = np.clip(ratio_db, -max_db, max_db)

    freqs = np.arange(n_fft // 2 + 1) * sr / n_fft
    lo, hi = band
    taper = np.ones_like(freqs)
    edge = max(1.0, 0.25 * lo)                   # 低频侧渐入带宽 = 20 Hz
    taper[freqs < lo] = np.clip((freqs[freqs < lo] - (lo - edge)) / edge, 0.0, 1.0)
    taper[freqs > hi] = np.clip(1.0 - (freqs[freqs > hi] - hi) / max(hi * 0.5, 1.0),
                                0.0, 1.0)
    taper = 0.5 - 0.5 * np.cos(np.pi * taper)    # 升余弦，避免出现折点
    ratio_db = ratio_db * taper[None, :]

    # 频率方向 5 点中值：干掉单 bin 的尖刺，不动整体形状
    if ratio_db.shape[1] >= 5:
        win5 = np.lib.stride_tricks.sliding_window_view(ratio_db, 5, axis=1)
        core = np.median(win5, axis=-1)
        ratio_db[:, 2:-2] = core

    gain = np.power(10.0, ratio_db / 20.0)
    y = istft(X * gain, n_fft, hop, len(x), win)
    return y


# ---------------------------------------------------------------- 重采样

def resample_to_length(x: np.ndarray, n_out: int) -> np.ndarray:
    """把信号重采样到指定采样点数（用于变调后的长度还原）。

    优先用 scipy 多相滤波（自带抗镜像低通，降采样时不会混叠）；没有 scipy
    才退回线性插值。最后统一裁/补到精确的 n_out 个采样点。
    """
    x = np.asarray(x, dtype=np.float64)
    n_in = len(x)
    if n_out <= 0:
        return np.zeros(0)
    if n_in == n_out:
        return x.copy()
    if n_in <= 1:
        return np.full(n_out, x[0] if n_in else 0.0)
    y = resample_poly(x, n_out / n_in)
    if len(y) > n_out:
        y = y[:n_out]
    elif len(y) < n_out:
        y = np.pad(y, (0, n_out - len(y)))
    return y


def resample_poly(x: np.ndarray, ratio: float) -> np.ndarray:
    """有理数倍重采样。ratio = 输出长度/输入长度。

    ratio 用连分数逼近成整数比 up/down，再调用 scipy 的多相滤波器
    （比线性插值干净得多，避免变调后的高频镜像）。
    """
    from fractions import Fraction
    if abs(ratio - 1.0) < 1e-9:
        return np.asarray(x, dtype=np.float64).copy()
    frac = Fraction(ratio).limit_denominator(2000)
    up, down = frac.numerator, frac.denominator
    try:
        from scipy.signal import resample_poly as _rp
        return _rp(np.asarray(x, dtype=np.float64), up, down)
    except Exception:
        n_out = max(1, int(round(len(x) * ratio)))
        t_out = np.arange(n_out) * (len(x) - 1) / max(n_out - 1, 1)
        return np.interp(t_out, np.arange(len(x)), np.asarray(x, dtype=np.float64))


# ---------------------------------------------------------------- 小工具

def preemphasis(x: np.ndarray, coef: float = 0.97) -> np.ndarray:
    return np.append(x[0], x[1:] - coef * x[:-1])


def deemphasis(x: np.ndarray, coef: float = 0.97) -> np.ndarray:
    y = np.empty_like(x)
    y[0] = x[0]
    for i in range(1, len(x)):
        y[i] = x[i] + coef * y[i - 1]
    return y


def rms_normalize(x: np.ndarray, target_db: float = -20.0) -> np.ndarray:
    """按 RMS 归一化到目标 dBFS，防止变调后音量暴涨/暴跌。"""
    rms = float(np.sqrt(np.mean(np.square(x)) + 1e-20))
    target = 10.0 ** (target_db / 20.0)
    return x * (target / rms)


def frame_rms(x: np.ndarray, frame_len: int, hop: int) -> np.ndarray:
    fr = frame_signal(x, frame_len, hop)
    return np.sqrt(np.mean(fr ** 2, axis=1) + 1e-20)
