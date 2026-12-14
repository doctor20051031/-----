# -*- coding: utf-8 -*-
"""生成「清晰度对比」试听：原声 → 旧(16k) → 新(24k)，同一句话。"""
import os
import sys

import numpy as np

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, "pylibs"))
sys.path.insert(0, os.path.join(HERE, "src"))

import audioio  # noqa: E402
import voice  # noqa: E402

OUT_SR = 24000


def main():
    src = os.path.join(HERE, "audio", "raw", "男声甲_s2.wav")
    x, sr = audioio.load(src, sr=OUT_SR)

    y_new, info = voice.convert(x, sr, mode="m2f", return_info=True)

    old_path = os.path.join(HERE, "audio", "clarity", "sr16k_男声甲_s2.wav")
    y_old, sr_old = audioio.load(old_path, sr=OUT_SR)

    gap = np.zeros(int(0.45 * OUT_SR))
    seq = np.concatenate([x, gap, y_old, gap, y_new])
    outdir = os.path.join(HERE, "audio", "ab")
    os.makedirs(outdir, exist_ok=True)
    wav = os.path.join(outdir, "清晰度对比_男声甲_s2.wav")
    audioio.save(wav, seq, OUT_SR)
    mp3 = wav.replace(".wav", ".mp3")
    ok = audioio.to_mp3(wav, mp3)
    print("SAVED", wav, "mp3" if ok else "no-mp3")
    print(f"顺序：原声 / 旧 16k 管线（4k+ {info['pitch_ratio']:.2f}） / 新 24k 管线")
    print(f"F0 {info['f0_in']['median']:.1f} -> {info['f0_out']['median']:.1f} Hz")


if __name__ == "__main__":
    main()
