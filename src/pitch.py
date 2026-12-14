# -*- coding: utf-8 -*-
"""基频（F0 / 音高）估计：YIN 算法。

为什么不用自相关、也不用 FFT 找峰值：
    自相关在 1 个周期、2 个周期、3 个周期处都有峰，直接取最大值会挑到
    「二倍周期」上，于是低八度错误（男生常被估成 60Hz）。
    YIN 的改进有两步：
      1. 用差分函数 d(tau) 代替自相关 —— 谷值比峰值更尖锐，更好定位；
      2. 做累积均值归一化 CMNDF d'(tau) = d(tau) / [(1/tau) * sum d(k)]，
         让「第一个低于阈值的谷」成为答案，天然抑制倍周期错误。
    这两步就是 YIN 论文（de Cheveigné & Kawahara, 2002）的全部核心。

单位约定：tau 是「延时」的采样点数，周期 T0 = tau * sr，F0 = sr / tau。
"""
import numpy as np

from dsp import frame_signal


def _next_pow2(n: int) -> int:
    return 1 << (int(n) - 1).bit_length()


def yin_f0(x: np.ndarray, sr: int,
           fmin: float = 60.0, fmax: float = 500.0,
           frame_ms: float = 50.0, hop_ms: float = 10.0,
           threshold: float = 0.12,
           energy_db: float = -45.0):
    """逐帧估计 F0。

    返回 (f0, cmndf_min, frame_centers)：
        f0           每个 STFT 帧一个基频值，清音/静音处为 0
        cmndf_min    该帧的最小累积均值归一化差分值，越小越「像周期信号」
        frame_centers 每帧中心在原信号上的采样点位置
    """
    x = np.asarray(x, dtype=np.float64)
    if x.ndim != 1:
        raise ValueError("yin_f0 只接受一维单声道信号")
    if len(x) < int(sr * frame_ms / 1000.0):
        raise ValueError("信号太短，不足一帧")
    x = x - np.mean(x)

    frame_len = int(round(sr * frame_ms / 1000.0))
    hop = int(round(sr * hop_ms / 1000.0))
    tau_min = max(2, int(np.floor(sr / fmax)))
    tau_max = int(np.ceil(sr / fmin))

    # 差分函数需要 W + tau_max 个点，所以真正做差分的窗长 W = frame_len - tau_max
    W = frame_len - tau_max
    if W < int(sr * 0.015):
        raise ValueError("帧长太短：请增大 frame_ms 或提高 fmin")

    frames = frame_signal(x, frame_len, hop)          # (帧数, frame_len)
    n_frames = frames.shape[0]
    frame_centers = np.arange(n_frames) * hop + frame_len // 2 - frame_len // 2

    # ---- 差分函数 d(tau) = sum_{j<W} (x[j] - x[j+tau])^2
    #      展开成：sum x[j]^2 + sum x[j+tau]^2 - 2*sum x[j]x[j+tau]
    #      第三项用 FFT 求自相关，把 O(W*tau_max) 降到 O(L log L)
    n_fft = _next_pow2(2 * frame_len)
    spec = np.fft.rfft(frames, n=n_fft, axis=1)
    acf = np.fft.irfft(np.abs(spec) ** 2, n=n_fft, axis=1)[:, :tau_max + 2]

    sq = np.zeros((n_frames, frame_len + 1))
    np.cumsum(frames ** 2, axis=1, out=sq[:, 1:])
    e_head = sq[:, W]                                  # sum_{j<W} x[j]^2
    taus = np.arange(tau_min, tau_max + 1)
    e_tail = sq[:, taus + W] - sq[:, taus]             # sum_{j=tau}^{tau+W-1} x[j]^2

    d = e_head[:, None] + e_tail - 2.0 * acf[:, taus]
    d[:, 1:] = np.maximum(d[:, 1:], 0.0)

    # ---- 累积均值归一化差分
    cum = np.cumsum(d, axis=1)
    cmndf = np.ones_like(d)
    denom = cum[:, :-1] / np.arange(1, d.shape[1])
    valid = denom > 1e-12
    cmndf[:, 1:] = np.where(valid, d[:, 1:] / np.where(valid, denom, 1.0), 1.0)
    cmndf[:, 0] = 1.0

    # ---- 取第一个低于阈值的谷；都不低于阈值就取全局最小
    below = cmndf <= threshold
    first = np.argmax(below, axis=1)
    has = below.any(axis=1)
    global_argmin = np.argmin(cmndf, axis=1)
    idx = np.where(has, first, global_argmin)

    rows = np.arange(n_frames)
    tau_est = taus[np.clip(idx, 0, len(taus) - 1)].astype(np.float64)

    # ---- 抛物线插值，把 tau 从整数细化到小数
    i = np.clip(idx, 1, d.shape[1] - 2)
    y0 = cmndf[rows, i - 1]
    y1 = cmndf[rows, i]
    y2 = cmndf[rows, i + 1]
    den = (y0 - 2.0 * y1 + y2)
    shift = np.where(np.abs(den) > 1e-12, 0.5 * (y0 - y2) / np.where(np.abs(den) > 1e-12, den, 1.0), 0.0)
    shift = np.clip(shift, -1.0, 1.0)
    tau_est = tau_est + shift

    f0 = sr / np.maximum(tau_est, 1e-6)
    conf = cmndf[rows, i]

    # ---- 清音 / 静音判定
    rms = np.sqrt(np.mean(frames ** 2, axis=1) + 1e-20)
    db = 20.0 * np.log10(rms + 1e-20)
    voiced = (conf < 0.45) & (db > energy_db) & (f0 >= fmin) & (f0 <= fmax)
    f0 = np.where(voiced, f0, 0.0)

    return f0, conf, frame_centers


def median_smooth(v: np.ndarray, k: int = 5) -> np.ndarray:
    """中值滤波，去掉个别跳点（清浊切换处 F0 常常乱跳一个八度）。"""
    if k < 3 or len(v) < k:
        return v.copy()
    pad = k // 2
    p = np.pad(v, (pad, pad), mode="edge")
    out = np.empty_like(v)
    for i in range(len(v)):
        out[i] = np.median(p[i:i + k])
    return out


def smooth_f0(f0: np.ndarray, k: int = 5) -> np.ndarray:
    """只对浊音帧做中值平滑，清音位置仍然是 0。"""
    f0 = np.asarray(f0, dtype=np.float64)
    voiced = f0 > 0
    if voiced.sum() < 3:
        return f0.copy()
    idx = np.where(voiced)[0]
    vals = median_smooth(f0[idx], k)
    out = np.zeros_like(f0)
    out[idx] = vals
    return out


def f0_stats(f0: np.ndarray) -> dict:
    """F0 统计量：中位数、5%/95% 分位、浊音占比。报告里要用的就是这几个数。"""
    v = f0[f0 > 0]
    if len(v) == 0:
        return {"n": 0, "median": 0.0, "p5": 0.0, "p95": 0.0, "mean": 0.0}
    return {
        "n": int(len(v)),
        "median": float(np.median(v)),
        "mean": float(np.mean(v)),
        "p5": float(np.percentile(v, 5)),
        "p95": float(np.percentile(v, 95)),
    }
