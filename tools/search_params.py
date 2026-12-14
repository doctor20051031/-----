# -*- coding: utf-8 -*-
"""用平行语料客观搜参数：让变声结果的谱轨迹尽量贴近同句真实女声。

思路
----
我们有同一个人说的同一句话的「男声版」和「女声版」。把男声版变声后，用 DTW
和真实女声版对齐（时长不同，DTW 负责找对应关系），再量两者对数的梅尔谱差。
差得越小，说明「音色搬过去」搬得越像。

这不是主观听感的替代品（DTW 谱距离对相位、气声不敏感），但比拍脑袋选参数强，
而且报告里可以写成「参数由平行语料上的 DTW 谱距离最小化确定」。

用法：
    python tools/search_params.py
"""
import os
import sys

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(BASE, "src"))
sys.path.insert(0, os.path.join(BASE, "pylibs"))

import numpy as np  # noqa: E402
import audioio  # noqa: E402
import dsp  # noqa: E402
import voice  # noqa: E402
from pitch import yin_f0, smooth_f0, f0_stats  # noqa: E402

RAW = os.path.join(BASE, "audio", "raw")
SR = 16000
NFFT = 512
HOP = 160
N_MEL = 24
FMIN, FMAX = 80.0, 7600.0


def _mel_filterbank(n_mel=N_MEL, n_fft=NFFT, sr=SR, fmin=FMIN, fmax=FMAX):
    def hz2mel(f):
        return 2595.0 * np.log10(1.0 + f / 700.0)

    def mel2hz(m):
        return 700.0 * (10.0 ** (m / 2595.0) - 1.0)
    mels = np.linspace(hz2mel(fmin), hz2mel(fmax), n_mel + 2)
    freqs = np.fft.rfftfreq(n_fft, 1.0 / sr)
    fb = np.zeros((n_mel, len(freqs)))
    for i in range(n_mel):
        lo, ce, hi = mel2hz(mels[i]), mel2hz(mels[i + 1]), mel2hz(mels[i + 2])
        for j, f in enumerate(freqs):
            if lo <= f < ce:
                fb[i, j] = (f - lo) / max(ce - lo, 1e-9)
            elif ce <= f <= hi:
                fb[i, j] = (hi - f) / max(hi - ce, 1e-9)
        s = fb[i].sum()
        if s > 0:
            fb[i] /= s
    return fb


FB = _mel_filterbank()


def feat(x):
    """对数梅尔谱 + 倒谱均值归一（去掉整体音量和说话人偏置）。"""
    X, _w = dsp.stft(x, NFFT, HOP)
    if X.shape[0] != NFFT // 2 + 1 and X.shape[1] == NFFT // 2 + 1:
        X = X.T
    mag = np.abs(X)
    m = FB @ mag
    lg = np.log(np.maximum(m, 1e-10))
    return lg - lg.mean(axis=1, keepdims=True)


def dtw_dist(a, b):
    """平均对角线代价（欧氏），带上 Sakoe-Chiba 带宽限制。"""
    na, nb = a.shape[1], b.shape[1]
    band = max(40, int(abs(na - nb) * 1.5) + 40)
    D = np.full((na + 1, nb + 1), np.inf)
    D[0, 0] = 0.0
    for i in range(1, na + 1):
        lo = max(1, i - band)
        hi = min(nb, i + band)
        ai = a[:, i - 1]
        for j in range(lo, hi + 1):
            c = float(np.sqrt(np.mean((ai - b[:, j - 1]) ** 2)))
            D[i, j] = c + min(D[i - 1, j], D[i, j - 1], D[i - 1, j - 1])
    return float(D[na, nb] / max(na, nb))


def main():
    male, female = "男声乙_s2", "女声甲_s2"
    x, _ = audioio.load(os.path.join(RAW, male + ".wav"), SR)
    ref, _ = audioio.load(os.path.join(RAW, female + ".wav"), SR)
    F = feat(ref)
    med = f0_stats(smooth_f0(yin_f0(x, SR, fmin=60, fmax=500)[0]))["median"]

    print(f"源 {male} 中位基频 {med:.1f} Hz；目标 {female}")
    results = []
    for tf0 in (195, 205, 215, 225, 235):
        for k2 in (1.10, 1.15, 1.20, 1.25, 1.30):
            k1 = tf0 / med
            y = voice.convert(x, SR, mode="m2f", pitch_ratio=k1, formant_ratio=k2,
                              tilt=0.0, breath=0.0, range_gain=1.0, eq_strength=0.0)
            d = dtw_dist(feat(y), F)
            results.append((d, tf0, k2, k1))
            print(f"  F0目标={tf0:3d} k2={k2:.2f} k1={k1:.3f}  DTW距离={d:.4f}")
    results.sort()
    print("\n第一轮前 5 名：")
    for d, tf0, k2, k1 in results[:5]:
        print(f"  DTW={d:.4f}  F0目标={tf0}  k2={k2:.2f}")

    best = results[0]
    print("\n第二轮（固定 F0/k2，扫 tilt × breath）：")
    second = []
    for tilt in (-2.0, -1.0, 0.0, 1.0, 2.0):
        for br in (0.0, 0.2, 0.4):
            y = voice.convert(x, SR, mode="m2f", pitch_ratio=best[3],
                              formant_ratio=best[2], tilt=tilt, breath=br,
                              range_gain=1.0, eq_strength=0.0)
            d = dtw_dist(feat(y), F)
            second.append((d, tilt, br))
            print(f"  tilt={tilt:+.1f} breath={br:.1f}  DTW={d:.4f}")
    second.sort()
    print("\n第二轮前 3 名：")
    for d, tilt, br in second[:3]:
        print(f"  DTW={d:.4f}  tilt={tilt:+.1f}  breath={br:.1f}")


if __name__ == "__main__":
    main()
