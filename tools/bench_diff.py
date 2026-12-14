# -*- coding: utf-8 -*-
"""把变声结果和「同句真实女声」的长期平均谱摆在一起，量一下音色差多少。

做法
----
1. 两边都做 STFT，只在浊音帧上累加功率谱（避开静音和清音，减少数据污染）。
2. 按倍频程带（125/250/500/1k/2k/4k Hz 中心）汇总成带内平均能量，归一化到总能量。
3. 输出两边各带的能量占比差（dB）以及整体 RMS 差 —— 差得越小，音色越接近。

注意
----
不同说话人的时长、语义停顿都不一样，这里只比「整段音色的形状」，
不比逐帧细节，所以结论只用于挑参数，不作严格客观指标。
"""
import os
import sys

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(BASE, "src"))
sys.path.insert(0, os.path.join(BASE, "pylibs"))

import numpy as np  # noqa: E402
import audioio  # noqa: E402
import dsp  # noqa: E402
from pitch import yin_f0  # noqa: E402

SR = 16000
NFFT = 512
HOP = 160
BANDS = [(90, 180), (180, 355), (355, 710), (710, 1420), (1420, 2840),
         (2840, 5000), (5000, 8000)]


def ltas(x, sr=SR):
    X, _win = dsp.stft(x, NFFT, HOP)
    if X.shape[0] != NFFT // 2 + 1 and X.shape[1] == NFFT // 2 + 1:
        X = X.T                       # dsp.stft 返回的是 (帧数, 频点)
    f0, _cm, _c = yin_f0(x, sr, fmin=60, fmax=600, frame_ms=40.0, hop_ms=10.0)
    n = min(X.shape[1], len(f0))
    mag = np.abs(X[:, :n]) ** 2
    voiced = f0[:n] > 0
    if voiced.sum() < 5:
        voiced = np.ones(n, dtype=bool)
    ps = mag[:, voiced].mean(axis=1)
    freqs = np.fft.rfftfreq(NFFT, 1.0 / sr)
    out = []
    for lo, hi in BANDS:
        m = (freqs >= lo) & (freqs < hi)
        out.append(ps[m].sum() if m.any() else 1e-12)
    out = np.asarray(out)
    return out / out.sum()


def main():
    ref_path = os.path.join(BASE, "audio", "raw", "女声甲_s2.wav")
    ref, _ = audioio.load(ref_path, SR)
    r = ltas(ref)

    bench = os.path.join(BASE, "audio", "bench")
    files = sorted(f for f in os.listdir(bench) if f.endswith(".mp3"))
    hdr = ["band"] + [f"{lo}-{hi}" for lo, hi in BANDS]
    print(f"{'文件':34s} " + "  ".join(f"{h:>10s}" for h in hdr[1:]) + "   RMS差dB")
    print(f"{'参考女声 女声甲_s2':30s} " + "  ".join(f"{10 * np.log10(v):10.1f}" for v in r))
    for f in files:
        x, _ = audioio.load(os.path.join(bench, f), SR)
        # 只取中间那段（变声结果），跳过原声和参考女声
        f0, _cm, _c = yin_f0(x, SR, fmin=60, fmax=600)
        # 简单按时间三等分，中间那段是变声结果
        third = len(x) // 3
        seg = x[third:2 * third]
        c = ltas(seg)
        diff = 10 * np.log10(np.maximum(c, 1e-12)) - 10 * np.log10(np.maximum(r, 1e-12))
        rms = float(np.sqrt((diff ** 2).mean()))
        name = f.replace("对标_", "").replace(".mp3", "")
        print(f"{name:34s} " + "  ".join(f"{10 * np.log10(v):10.1f}" for v in c) + f"   {rms:6.2f}")


if __name__ == "__main__":
    main()
