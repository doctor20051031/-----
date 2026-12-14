# -*- coding: utf-8 -*-
"""批量把 audio/raw 里的录音做男女互转，结果写到 audio/out，并打印指标表。

用法：
    python tools/make_demo.py              # 全部处理
    python tools/make_demo.py 男声甲_s2    # 只处理文件名里含该字串的
"""
import os
import sys
import time

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(BASE, "pylibs"))
sys.path.insert(0, os.path.join(BASE, "src"))

import numpy as np  # noqa: E402

import audioio  # noqa: E402
from pitch import f0_stats, smooth_f0, yin_f0  # noqa: E402
from voice import convert  # noqa: E402

RAW = os.path.join(BASE, "audio", "raw")
OUT = os.path.join(BASE, "audio", "out")


def is_male(name: str) -> bool:
    return name.startswith("男")


def main():
    pat = sys.argv[1] if len(sys.argv) > 1 else ""
    os.makedirs(OUT, exist_ok=True)
    files = sorted(f for f in os.listdir(RAW) if f.lower().endswith(".wav") and pat in f)
    if not files:
        print("没有匹配的录音")
        return

    print(f"{'文件':<16}{'模式':<6}{'k1':>6}{'k2':>6}{'F0进':>8}{'F0出':>8}"
          f"{'实测比':>7}{'时长':>8}{'耗时':>7}")
    for fn in files:
        x, sr = audioio.load(os.path.join(RAW, fn))
        mode = "m2f" if is_male(fn) else "f2m"
        t0 = time.time()
        y, info = convert(x, sr, mode=mode, return_info=True)
        dt = time.time() - t0

        # F0 直接用 convert 内部的统计结果：它跟变调时用的是同一条 YIN，
        # 搜索范围按目标基频收窄，避免倍频/半频误判。自己另测一遍很容易
        # 量出「实测比 2.00 而 k1 只有 1.78」这种假象。
        f0_in = info["f0_in"]["median"]
        f0_out = info["f0_out"]["median"]
        ratio = f0_out / f0_in if f0_in > 0 else 0.0

        stem = os.path.splitext(fn)[0]
        dst = os.path.join(OUT, f"{stem}_{mode}.wav")
        audioio.save(dst, y, sr)

        print(f"{stem:<16}{mode:<6}{info['pitch_ratio']:>6.2f}{info['formant_ratio']:>6.2f}"
              f"{f0_in:>8.1f}{f0_out:>8.1f}{ratio:>7.2f}"
              f"{len(y) / sr:>7.2f}s{dt:>6.2f}s")

    print(f"\n输出目录：{OUT}")


if __name__ == "__main__":
    main()
