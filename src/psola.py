# -*- coding: utf-8 -*-
"""变调不变速：WSOLA 时间伸缩 + 重采样。

为什么是这个组合
    变调不变速的老办法是直接改「颗粒的叠接间隔」——也就是经典的 TD-PSOLA。
    实测（本目录 tools/exp_psola.py 的记录）发现：|log2 k| 一大，相邻颗粒
    之间会错开非整数个周期，两个颗粒在重叠区相干相消/相加，输出里会同时
    出现「新周期」和「旧周期」两条脉冲串，测出来音高只移动了一半
    （k=0.57 期望 84Hz、实测 135Hz）。PSOLA 在 ±半个八度内没问题，
    但男女互转往往要 1.7~1.8 倍，正好落在它的失效区。

    于是改成两段式：
        1. WSOLA 时间伸缩：时长 L -> alpha*L，音高、共振峰都不动
           （波形相似叠加：每一帧在分析轴上 ±delta 内找一段和「上一帧自然
             延续」最相似的波形贴上去，所以重叠区永远同相，不会相干相消）
        2. 重采样回原采样点数：L*alpha -> L，相当于放快 alpha 倍
           基频 F0 -> k*F0（k=alpha），共振峰也一起乘以 k，时长严格不变
    共振峰被多改的那一份，由 dsp.formant_shift 按 k2/k 修回来。
"""
import numpy as np

from dsp import hann, resample_to_length


def _hann_periodic(n: int) -> np.ndarray:
    return hann(n, periodic=True)


def wsola_tsm(x: np.ndarray, sr: int, alpha: float,
              win_ms: float = 32.0, hop_ms: float = 8.0,
              search_ms: float = 10.0) -> np.ndarray:
    """WSOLA 时间伸缩：时长变成 alpha 倍，音高和共振峰保持不变。

    x       输入单声道信号
    alpha   伸缩比（>1 变慢变长，<1 变快变短）
    win_ms  分析帧长（ms），默认 32ms —— 覆盖 2~3 个基音周期
    hop_ms  合成帧移（ms），默认 8ms，即 75% 重叠
    search_ms 相似度搜索半径（ms）
    """
    x = np.asarray(x, dtype=np.float64)
    L = len(x)
    if L == 0:
        return x.copy()
    if abs(alpha - 1.0) < 1e-6:
        return x.copy()

    N = max(64, int(round(sr * win_ms / 1000.0)))
    N += N % 2                        # 偶数长度，汉宁窗对称好看
    Hs = max(1, int(round(sr * hop_ms / 1000.0)))
    delta = max(0, int(round(sr * search_ms / 1000.0)))

    out_len = max(1, int(round(L * alpha)))
    w = _hann_periodic(N)
    buf = np.zeros(out_len + N)
    wsum = np.zeros(out_len + N)

    if L < N:                          # 太短的信号直接线性插值
        return resample_to_length(x, out_len)

    n_frames = int(np.ceil(out_len / Hs))
    a_prev = 0
    view = np.lib.stride_tricks.sliding_window_view(x, N)   # 形状 (L-N+1, N)

    for i in range(n_frames):
        o = i * Hs
        a_ideal = int(round(o / alpha))
        a_ideal = min(max(a_ideal, 0), L - N)

        if i == 0 or delta == 0:
            a = a_ideal
        else:
            # 「自然延续」：上一帧被选中的片段再往后挪一个合成帧移
            t0 = a_prev + Hs
            if t0 + N <= L:
                target = x[t0:t0 + N]
                lo = max(0, a_ideal - delta)
                hi = min(L - N, a_ideal + delta)
                if hi > lo:
                    cands = view[lo:hi + 1]
                    num = cands @ target
                    den = np.sqrt(np.einsum("ij,ij->i", cands, cands)) * np.linalg.norm(target) + 1e-12
                    a = lo + int(np.argmax(num / den))
                else:
                    a = a_ideal
            else:
                a = a_ideal

        seg = x[a:a + N]
        end = min(o + N, len(buf))
        buf[o:end] += seg[:end - o] * w[:end - o]
        wsum[o:end] += w[:end - o]
        a_prev = a

    buf = buf[:out_len]
    wsum = wsum[:out_len]
    gain = np.where(wsum > 1e-4, 1.0 / np.maximum(wsum, 1e-9), 0.0)
    return buf * gain


def pitch_shift(x: np.ndarray, sr: int, k: float,
                win_ms: float = 32.0, hop_ms: float = 8.0,
                search_ms: float = 10.0) -> np.ndarray:
    """变调不变速：基频乘以 k，采样点数严格不变（共振峰也 ×k）。

    实现 = WSOLA 时间伸缩 alpha=k + 重采样回原长。
    """
    x = np.asarray(x, dtype=np.float64)
    n = len(x)
    if n == 0 or abs(k - 1.0) < 1e-6:
        return x.copy()
    stretched = wsola_tsm(x, sr, alpha=k, win_ms=win_ms, hop_ms=hop_ms, search_ms=search_ms)
    return resample_to_length(stretched, n)


def naive_resample_pitch(x: np.ndarray, sr: int, k: float) -> np.ndarray:
    """朴素做法（对照组）：直接把信号重采样 k 倍。

    基频变成 k 倍，但**共振峰也跟着变成 k 倍**，而且**时长变成 1/k**。
    这就是花栗鼠 / 唐老鸭效果的来源，报告里拿它当反例。
    """
    n_out = max(1, int(round(len(x) / k)))
    return resample_to_length(x, n_out)
