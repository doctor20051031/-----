# -*- coding: utf-8 -*-
"""开发自检：跑一遍素材 → 估 F0 → 变声 → 再估 F0，看数字对不对。

这不是最终评测，只是「代码有没有写错」的快速验证。
最终评测见 tools/run_eval.py。
"""
import os
import sys
import time

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(BASE, "pylibs"))
sys.path.insert(0, os.path.join(BASE, "src"))

import numpy as np  # noqa: E402

import audioio  # noqa: E402
from pitch import yin_f0, smooth_f0, f0_stats  # noqa: E402
from voice import convert  # noqa: E402

RAW = os.path.join(BASE, "audio", "raw")
OUT = os.path.join(BASE, "audio", "out")


def f0_of(x, sr):
    return f0_stats(smooth_f0(yin_f0(x, sr, 60.0, 500.0)[0]))


def main():
    os.makedirs(OUT, exist_ok=True)
    files = sorted(f for f in os.listdir(RAW) if f.endswith(".wav") and not f.startswith("_"))
    if not files:
        print("没有素材，先跑 tools/make_tts.py")
        return

    print("=" * 78)
    print("第一步：素材基频体检（确认男声/女声素材真的是男声/女声）")
    print("=" * 78)
    for f in files:
        x, sr = audioio.load(os.path.join(RAW, f))
        s = f0_of(x, sr)
        print(f"{f:<16} 时长 {len(x)/sr:5.2f}s  F0中位数 {s['median']:6.1f}Hz  "
              f"P5–P95 {s['p5']:5.1f}–{s['p95']:5.1f}Hz  浊音帧 {s['n']}")

    print()
    print("=" * 78)
    print("第二步：变声（男声甲_s1 → 女声，女声甲_s1 → 男声）")
    print("=" * 78)
    cases = [("男声甲_s1.wav", "m2f"), ("女声甲_s1.wav", "f2m")]
    for fname, mode in cases:
        src = os.path.join(RAW, fname)
        if not os.path.exists(src):
            print("跳过（缺素材）", fname)
            continue
        x, sr = audioio.load(src)
        t0 = time.perf_counter()
        y, info = convert(x, sr, mode=mode, return_info=True)
        dt = time.perf_counter() - t0

        a, b = info["f0_in"], info["f0_out"]
        print(f"[{mode}] {fname}")
        print(f"     k1={info['pitch_ratio']:.3f}  k2={info['formant_ratio']:.3f}  耗时 {dt:.2f}s "
              f"(RTF {dt/(len(x)/sr):.2f})")
        print(f"     F0  {a['median']:6.1f}Hz → {b['median']:6.1f}Hz   "
              f"(目标比 {info['pitch_ratio']:.2f}，实际比 {b['median']/max(a['median'],1e-9):.2f})")
        print(f"     时长 {len(x)/sr:.2f}s → {len(y)/sr:.2f}s  "
              f"（差值 {abs(len(x)-len(y))} 个采样点）")
        out = os.path.join(OUT, f"selftest_{mode}_{fname}")
        audioio.save(out, y, sr)
        print(f"     → {out}")

    print()
    print("完成。")


if __name__ == "__main__":
    main()
