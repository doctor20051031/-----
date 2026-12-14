# -*- coding: utf-8 -*-
"""查「转换后有杂音、不清晰」到底是哪一步带进来的。

做的事：同一条干净语音，把变声链路的每个开关逐个关掉，量三个指标
  1. HNR（谐噪比）：浊音帧里谐波能量 / 非谐波能量，越高越「干净」
  2. 静音段噪声：取最安静 15% 的帧，看它们相对语音电平有多响
  3. 6–10 kHz 占比：嘶声（气声/毛刺）主要落在这个区间

三者任意一个明显变差，就是那一步的锅。
"""
import os
import sys

import numpy as np

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, "pylibs"))
sys.path.insert(0, os.path.join(HERE, "src"))

import audioio
import world_vc
import voice
from pitch import yin_f0

SR = 24000
N_FFT = 1024
HOP = 240


def frames_of(x):
    n = 1 + max(0, (len(x) - N_FFT) // HOP)
    idx = np.arange(N_FFT)[None, :] + HOP * np.arange(n)[:, None]
    idx = idx[idx[:, -1] < len(x)]
    return x[idx]


def frame_levels(x):
    f = frames_of(x)
    return np.sqrt(np.mean(f ** 2, axis=1) + 1e-20)


def hnr_db(x, sr=SR):
    """在浊音帧上用自相关峰算 HNR。"""
    f0, _, _ = yin_f0(x, sr, fmin=60.0, fmax=600.0, frame_ms=40.0, hop_ms=10.0)
    f = frames_of(x)
    lv = np.sqrt(np.mean(f ** 2, axis=1) + 1e-20)
    vals = []
    for i, fr in enumerate(f):
        if i >= len(f0) or f0[i] <= 0 or lv[i] < 0.02 * np.max(lv):
            continue
        fr = fr - fr.mean()
        ac = np.correlate(fr, fr, mode="full")[len(fr) - 1:]
        ac0 = ac[0] + 1e-12
        ac = ac / ac0
        # 在 [-2, +2] 个周期附近找峰（避免找到长时包络的峰）
        lo = max(2, int(sr / f0[i] * 0.9))
        hi = min(len(ac) - 2, int(sr / f0[i] * 1.1))
        if hi <= lo:
            continue
        pk = float(np.max(ac[lo:hi]))
        pk = min(max(pk, 1e-6), 0.999)
        vals.append(10 * np.log10(pk / (1 - pk)))
    return float(np.median(vals)) if vals else float("nan")


def quiet_floor_db(x):
    lv = frame_levels(x)
    sp = np.percentile(lv, 70)
    quiet = np.percentile(lv, 15)
    return 20 * np.log10((quiet + 1e-12) / (sp + 1e-12))


def hf_ratio(x, sr=SR, lo=6000.0):
    X = np.fft.rfft(frames_of(x) * np.hanning(N_FFT)[None, :], axis=1)
    p = np.abs(X) ** 2
    f = np.arange(N_FFT // 2 + 1) * sr / N_FFT
    return float(p[:, f >= lo].sum() / (p.sum() + 1e-20))


def main():
    src = os.path.join(HERE, "audio", "raw", "男声甲_s2.wav")
    x, sr = audioio.load(src, sr=SR)

    cases = [
        ("原声（参照）", x.copy(), None),
        ("当前默认", x.copy(), {}),
        ("关气声 breath=0", x.copy(), {"breath": 0.0}),
        ("关亮度 tilt=0", x.copy(), {"tilt": 0.0}),
        ("关气声+关亮度", x.copy(), {"breath": 0.0, "tilt": 0.0}),
        ("关 EQ 拟合", x.copy(), {"eq_strength": 0.0}),
        ("再关共振峰 k2=1", x.copy(), {"breath": 0.0, "tilt": 0.0,
                                       "eq_strength": 0.0, "formant_ratio": 1.0}),
        ("纯声码器往返", x.copy(), {"breath": 0.0, "tilt": 0.0,
                                    "eq_strength": 0.0, "formant_ratio": 1.0,
                                    "pitch_ratio": 1.0}),
        ("WSOLA 链路同上", x.copy(), {"breath": 0.0, "tilt": 0.0,
                                      "eq_strength": 0.0, "formant_ratio": 1.0,
                                      "pitch_ratio": 1.0, "engine": "wsola"}),
    ]

    print("%-18s %8s %10s %10s %8s" % ("配置", "HNR dB", "静音底噪", "6k+ 占比", "RMS"))
    for name, sig, kw in cases:
        if kw is None:
            y = sig
        else:
            y, info = voice.convert(sig, sr, "m2f", return_info=True, **kw)
        print("%-18s %8.2f %9.1f dB %9.2f%% %8.4f"
              % (name, hnr_db(y), quiet_floor_db(y), hf_ratio(y) * 100,
                 float(np.sqrt(np.mean(y ** 2)))))
        audioio.save(os.path.join(HERE, "audio", "ab",
                                  "诊断_%s.wav" % name.replace(" ", "")), y, sr)


if __name__ == "__main__":
    main()
