# -*- coding: utf-8 -*-
"""生成「原声 → 静音 0.4s → 变声」的 A/B 对比片段，方便一条音频里听出区别。

用法：
    python tools/make_ab.py             # 每个音色取 s2 那一句
"""
import os
import sys

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(BASE, "pylibs"))
sys.path.insert(0, os.path.join(BASE, "src"))

import numpy as np  # noqa: E402

import audioio  # noqa: E402

RAW = os.path.join(BASE, "audio", "raw")
OUT = os.path.join(BASE, "audio", "out")
AB = os.path.join(BASE, "audio", "ab")


def main():
    os.makedirs(AB, exist_ok=True)
    gap = np.zeros(int(16000 * 0.4))
    made = []
    for stem in ("男声甲_s2", "男声乙_s2", "女声甲_s2", "女声乙_s2"):
        src = os.path.join(RAW, stem + ".wav")
        mode = "m2f" if stem.startswith("男") else "f2m"
        conv = os.path.join(OUT, f"{stem}_{mode}.wav")
        if not (os.path.exists(src) and os.path.exists(conv)):
            print(f"跳过 {stem}（缺文件）")
            continue
        a, sr = audioio.load(src)
        b, _ = audioio.load(conv)
        n = max(len(a), len(b))
        a = np.pad(a, (0, n - len(a))) if len(a) < n else a[:n]
        b = np.pad(b, (0, n - len(b))) if len(b) < n else b[:n]
        y = np.concatenate([a, gap, b, gap])
        dst = os.path.join(AB, f"AB_{stem}_{mode}.wav")
        audioio.save(dst, y, sr)
        mp3 = os.path.splitext(dst)[0] + ".mp3"
        audioio.to_mp3(dst, mp3)
        made.append(dst)
        print(f"生成 {os.path.basename(dst)}  ({len(y) / sr:.1f}s)")
    print(f"\n目录：{AB}")


if __name__ == "__main__":
    main()
