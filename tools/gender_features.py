# -*- coding: utf-8 -*-
"""把一段语音的「性别相关声学特征」提成一组数，用来做客观标定。

为什么要这个
------------
听感上说「像不像女生」，本质上是几个物理量在起作用。这组特征把主观感受
翻译成可以量、可以对比、可以写进报告的数字：

    f0_med     基频中位数 (Hz)          —— 声带振动快慢（声带长度 16mm vs 10mm）
    f0_iqr_st  基频四分位距 (半音)      —— 语调起伏（女声通常更宽）
    voiced     浊音帧占比
    F1/F2/F3   共振峰 (Hz)              —— 声道长度 17cm vs 15cm
    slope      长时平均谱斜率 dB/oct    —— 整体亮度（胸腔共鸣 vs 头腔共鸣）
    alpha      Alpha 比 (dB)            —— 低频/高频能量比，男声更「厚」
    hnr        谐噪比 (dB)              —— 气声程度（女声声门闭合差 → 漏气 → 更低）
    band_*     各频带能量占比

用法
----
    python tools/gender_features.py audio/raw            # 目录下所有 wav
    python tools/gender_features.py audio/raw/x.wav      # 单个文件
"""
import os
import sys

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(BASE, "pylibs"))
sys.path.insert(0, os.path.join(BASE, "src"))

import numpy as np  # noqa: E402

import audioio  # noqa: E402
import dsp  # noqa: E402
from pitch import median_smooth, smooth_f0, yin_f0  # noqa: E402

N_FFT = 512
HOP = 160


def _envelope_peaks(env, sr, n_fft, n_peaks=3, fmin=180.0, fmax=4000.0, min_gap_hz=140.0):
    """在一条谱包络上找共振峰峰点，返回升序的频率列表。"""
    df = sr / n_fft
    e = np.log(np.maximum(env, 1e-12))
    lo = max(1, int(fmin / df))
    hi = min(len(e) - 2, int(fmax / df))
    if hi <= lo + 2:
        return []
    seg = e[lo:hi + 1]
    peaks = []
    for i in range(1, len(seg) - 1):
        if seg[i] > seg[i - 1] and seg[i] >= seg[i + 1]:
            # 抛物线插值细化峰位置
            a, b, c = seg[i - 1], seg[i], seg[i + 1]
            denom = (a - 2 * b + c)
            delta = 0.5 * (a - c) / denom if abs(denom) > 1e-12 else 0.0
            peaks.append(((lo + i + delta) * df, seg[i]))
    if not peaks:
        return []
    peaks.sort(key=lambda p: -p[1])
    out = []
    for f, _v in peaks:
        if all(abs(f - g) > min_gap_hz for g in out):
            out.append(f)
        if len(out) >= n_peaks:
            break
    return sorted(out)


def features(x, sr):
    x = np.asarray(x, dtype=np.float64)
    x = x - x.mean()

    # ---------- 基频 ----------
    f0, _conf, centers = yin_f0(x, sr, fmin=60.0, fmax=500.0, frame_ms=50.0, hop_ms=10.0)
    f0s = smooth_f0(f0)
    voiced = f0s > 0
    if voiced.sum() < 5:
        return None
    f0_med = float(np.median(f0s[voiced]))
    st = 12.0 * np.log2(f0s[voiced] / f0_med)
    f0_iqr_st = float(np.percentile(st, 75) - np.percentile(st, 25))

    # ---------- STFT / 谱包络 ----------
    X, win = dsp.stft(x, N_FFT, HOP)
    mag = np.abs(X)
    env = dsp.spectral_envelope(mag, N_FFT, sr, q_ms=2.5)
    power = mag ** 2
    centers_s = np.arange(mag.shape[0]) * HOP
    # 帧对齐：yin 帧中心 = i*160，stft 帧中心也是 i*160
    n = min(len(f0s), mag.shape[0])
    vmask = f0s[:n] > 0
    if vmask.sum() < 5:
        return None

    # ---------- 共振峰 ----------
    fl = []
    for i in np.where(vmask)[0]:
        pk = _envelope_peaks(env[i], sr, N_FFT)
        if len(pk) >= 2:
            fl.append(pk[:3])
    if not fl:
        return None
    m = min(len(p) for p in fl)
    F = np.median(np.array([p[:m] for p in fl]), axis=0)
    F1, F2, F3 = (float(F[0]), float(F[1]), float(F[2]) if m >= 3 else float("nan"))

    # ---------- 长时平均谱斜率 ----------
    ltas = power[vmask[:power.shape[0]]].mean(axis=0)
    df = sr / N_FFT
    freqs = np.arange(len(ltas)) * df
    band = (freqs >= 100) & (freqs <= 4000)
    lf = np.log2(freqs[band])
    ld = 10.0 * np.log10(np.maximum(ltas[band], 1e-20))
    slope = float(np.polyfit(lf, ld, 1)[0])          # dB / 倍频程

    # ---------- Alpha 比 ----------
    lo = power[:, (freqs >= 50) & (freqs < 1000)].sum()
    hi = power[:, (freqs >= 1000) & (freqs < 5000)].sum()
    alpha = float(10.0 * np.log10(max(lo, 1e-20) / max(hi, 1e-20)))

    # ---------- 谐噪比 ----------
    hf = []
    for i in np.where(vmask)[0]:
        if i * HOP - 400 < 0 or i * HOP + 400 > len(x):
            continue
        p = sr / f0s[i]
        lags = np.arange(max(16, int(p * 0.8)), int(p * 1.2) + 2)
        lags = lags[lags < 400]
        if lags.size < 2:
            continue
        seg = x[i * HOP - 400:i * HOP + 400]
        seg = seg - seg.mean()
        den = float(np.dot(seg, seg)) + 1e-20
        r = max(float(np.dot(seg[:-l], seg[l:])) / den for l in lags)
        r = min(max(r, 0.02), 0.999)
        hf.append(10.0 * np.log10(r / (1.0 - r)))
    hnr = float(np.median(hf)) if hf else float("nan")

    # ---------- 频带能量 ----------
    tot = float(power.sum()) + 1e-20
    bands = {}
    for name, (a, b) in {"b0_4": (0, 400), "b4_8": (400, 800),
                         "b8_20": (800, 2000), "b20p": (2000, 8000)}.items():
        sel = (freqs >= a) & (freqs < b)
        bands[name] = round(100.0 * float(power[:, sel].sum()) / tot, 1)

    return {
        "f0_med": round(f0_med, 1),
        "f0_iqr_st": round(f0_iqr_st, 2),
        "voiced": round(float(voiced.mean()), 2),
        "F1": round(F1, 0),
        "F2": round(F2, 0),
        "F3": round(F3, 0) if not np.isnan(F3) else None,
        "slope": round(slope, 2),
        "alpha": round(alpha, 1),
        "hnr": round(hnr, 1) if not np.isnan(hnr) else None,
        **bands,
    }


COLS = ["f0_med", "f0_iqr_st", "F1", "F2", "slope", "alpha", "hnr",
        "b0_4", "b4_8", "b8_20", "b20p"]


def main():
    target = sys.argv[1] if len(sys.argv) > 1 else os.path.join(BASE, "audio", "raw")
    if os.path.isdir(target):
        files = [os.path.join(target, f) for f in sorted(os.listdir(target))
                 if f.lower().endswith(".wav")]
    else:
        files = [target]

    head = f"{'文件':<26}" + "".join(f"{c:>9}" for c in COLS)
    print(head)
    print("-" * (26 + 9 * len(COLS)))
    for fp in files:
        x, sr = audioio.load(fp, sr=16000)
        f = features(x, sr)
        name = os.path.splitext(os.path.basename(fp))[0]
        if f is None:
            print(f"{name:<26}  无浊音")
            continue
        row = ""
        for c in COLS:
            v = f[c]
            row += f"{v if v is None else round(v, 1):>9}" if isinstance(v, (int, float)) else f"{'-':>9}"
        print(f"{name:<26}{row}")


if __name__ == "__main__":
    main()
