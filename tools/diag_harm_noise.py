# -*- coding: utf-8 -*-
"""量「杂音」：谐波之间有多少噪声。

思路很直接——浊音帧的能量应该几乎全落在谐波上（F0 的整数倍附近）。
谐波之间（off-harmonic）的能量就是沙沙的噪声/毛刺。
指标 har_noise = 10log10(谐波带能量 / 谐波之间能量)，越高越干净。
"""
import os
import sys

import numpy as np

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, "pylibs"))
sys.path.insert(0, os.path.join(HERE, "src"))

import audioio
import voice
from pitch import yin_f0

SR = 24000
N_FFT = 2048
HOP = 240


def har_noise(x, sr=SR, band=(200.0, 6000.0), half=0.30):
    f0, _, _ = yin_f0(x, sr, fmin=60.0, fmax=600.0,
                      frame_ms=50.0, hop_ms=10.0)
    win = np.hanning(N_FFT)
    freqs = np.arange(N_FFT // 2 + 1) * sr / N_FFT
    vals = []
    for i in range(0, max(0, len(x) - N_FFT), HOP):
        k = i // HOP
        if k >= len(f0) or f0[k] <= 0:
            continue
        fr = x[i:i + N_FFT] * win
        if np.sqrt(np.mean(fr ** 2)) < 1e-4:
            continue
        p = np.abs(np.fft.rfft(fr)) ** 2
        m = (freqs >= band[0]) & (freqs <= band[1])
        if not m.any():
            continue
        f = f0[k]
        # 谐波带掩码：以 n*f0 为中心，±half*f0 宽
        phase = np.abs(((freqs - f * 0.5) % f) / f - 0.5) * 2.0   # 0 在谐波上
        harm = m & (phase > 1.0 - 2.0 * half)
        resid = m & ~harm
        ph, pr = p[harm].sum(), p[resid].sum()
        if ph > 0 and pr > 0:
            vals.append(10 * np.log10(ph / pr))
    return float(np.median(vals)) if vals else float("nan")


def main():
    src = os.path.join(HERE, "audio", "raw", "男声甲_s2.wav")
    x, sr = audioio.load(src, sr=SR)

    cases = [
        ("原声", x.copy(), None),
        ("声码器往返", x.copy(), {"breath": 0.0, "tilt": 0.0, "eq_strength": 0.0,
                                  "formant_ratio": 1.0, "pitch_ratio": 1.0}),
        ("当前默认", x.copy(), {}),
        ("tilt=0 breath=0", x.copy(), {"tilt": 0.0, "breath": 0.0}),
        ("tilt=0 breath=0 eq=0", x.copy(), {"tilt": 0.0, "breath": 0.0,
                                            "eq_strength": 0.0}),
        ("WSOLA 同参数", x.copy(), {"tilt": 0.0, "breath": 0.0,
                                    "eq_strength": 0.0, "engine": "wsola"}),
    ]
    print("%-22s %s" % ("配置", "谐波/谐波间 (dB，越高越干净)"))
    for name, sig, kw in cases:
        y = sig if kw is None else voice.convert(sig, sr, "m2f", **kw)
        print("%-22s %8.2f" % (name, har_noise(y)))


if __name__ == "__main__":
    main()
