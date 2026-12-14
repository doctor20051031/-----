# -*- coding: utf-8 -*-
"""LPC 共振峰估计：用来客观验证「音色」到底改了多少。

原理
    一段浊音可以建模成「声道全极点滤波器」1/A(z) 激励出来的信号，
    A(z) = 1 + a1 z^-1 + ... + ap z^-p。
    对加窗后的帧先求自相关，再用 Levinson-Durbin 递推解出 a，
    求 A(z) 的根：每一对共轭复根 z = r*exp(±jθ) 对应一个共振峰
        F = θ * sr / (2π)          带宽 B = -ln(r) * sr / π
    只保留 90Hz < F < sr/2 的根（再高就超出语音共振峰范围）。

为什么用 LPC 而不是看频谱最高点
    频谱最高点是「谐波」的位置，男声 120Hz 一根谐波，直接取峰值会把
    F1=300Hz 读成 240Hz 或 360Hz。LPC 把谱包络平滑出来，读的是包络峰，
    才是真正的共振峰。
"""
import numpy as np

from dsp import frame_signal, hann


def _levinson(r: np.ndarray, order: int) -> np.ndarray:
    """Levinson-Durbin 递推，返回 (order+1,) 的 A(z) 系数，a[0]=1。"""
    a = np.zeros(order + 1)
    a[0] = 1.0
    e = float(r[0])
    if e <= 0:
        return a
    for i in range(1, order + 1):
        acc = r[i] + np.dot(a[1:i], r[i - 1:0:-1])
        k = -acc / e
        a_new = a.copy()
        for j in range(1, i):
            a_new[j] = a[j] + k * a[i - j]
        a_new[i] = k
        a = a_new
        e *= (1.0 - k * k)
        if e <= 1e-12:
            break
    return a


def _autocorr(frame: np.ndarray, order: int) -> np.ndarray:
    n = len(frame)
    nfft = 1 << int(np.ceil(np.log2(2 * n)))
    sp = np.fft.rfft(frame, nfft)
    ac = np.fft.irfft(np.abs(sp) ** 2, nfft)[:order + 1]
    return ac


def lpc_formants_frame(frame: np.ndarray, sr: int, order: int | None = None):
    """单帧的共振峰列表 [(F, B), ...]，按频率升序。"""
    if order is None:
        order = int(2 + sr / 1000.0)          # 16kHz -> 18
    frame = frame - np.mean(frame)
    if np.max(np.abs(frame)) < 1e-6:
        return []
    r = _autocorr(frame, order)
    if r[0] <= 0:
        return []
    r = r / r[0]
    a = _levinson(r, order)
    roots = np.roots(a)
    roots = roots[np.imag(roots) > 0.0]        # 只看上半平面
    out = []
    nyq = sr / 2.0
    for z in roots:
        if np.abs(z) < 0.2 or np.abs(z) > 1.0:
            continue
        f = float(np.angle(z) * sr / (2.0 * np.pi))
        bw = float(-np.log(max(np.abs(z), 1e-12)) * sr / np.pi)
        if 90.0 < f < nyq - 100.0 and bw < 800.0:
            out.append((f, bw))
    out.sort(key=lambda t: t[0])
    return out


def lpc_formants(x: np.ndarray, sr: int, f0: np.ndarray | None = None,
                 hop_ms: float = 10.0, frame_ms: float = 32.0,
                 order: int | None = None, n_formants: int = 3):
    """逐帧估计前 n 个共振峰，返回 (F, B) 两个 (nframes, n_formants) 数组。

    只保留 f0>0 的浊音帧（清音段 LPC 不稳定，读出来没有意义）。
    帧中心与 pitch.yin_f0 对齐在第 i*hop 个采样点。
    """
    x = np.asarray(x, dtype=np.float64)
    hop = max(1, int(round(sr * hop_ms / 1000.0)))
    flen = max(hop * 2, int(round(sr * frame_ms / 1000.0)))
    frames = frame_signal(x, flen, hop, pad=True)
    centers = np.arange(len(frames)) * hop
    win = hann(flen, periodic=False)

    F = np.full((len(frames), n_formants), np.nan)
    B = np.full((len(frames), n_formants), np.nan)
    for i, fr in enumerate(frames):
        if f0 is not None:
            k = min(int(round(centers[i] / hop)), len(f0) - 1)
            if f0[max(k, 0)] <= 0:
                continue
        fm = lpc_formants_frame(fr * win, sr, order)
        for j in range(min(n_formants, len(fm))):
            F[i, j], B[i, j] = fm[j]
    return F, B


def formant_stats(x: np.ndarray, sr: int, f0: np.ndarray | None = None,
                  n_formants: int = 3) -> dict:
    """共振峰的稳健统计量（中位数），用于报告里的对照表。"""
    F, _ = lpc_formants(x, sr, f0=f0, n_formants=n_formants)
    out = {}
    for j in range(n_formants):
        col = F[:, j]
        col = col[np.isfinite(col)]
        out[f"F{j + 1}"] = float(np.median(col)) if len(col) else float("nan")
    out["n_frames"] = int(np.isfinite(F[:, 0]).sum())
    return out
