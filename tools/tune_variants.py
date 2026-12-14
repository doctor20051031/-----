# -*- coding: utf-8 -*-
"""生成几组不同参数的变声方案，做成「原声 + 0.4s 静音 + 变声」的试听文件。

用途：让主人用耳朵选一套参数，再把它固化成默认值。

参数不是随便扫的——每一组都对应一句能讲清楚的话：
  A 生理标定：k2 = 17/15 = 1.13（声道长度比），气声 0.30
  B 气声加强：声门闭合差、漏气多 → ap 明显加大
  C 共振峰加强：把声道再缩短一点（14.5cm 量级），高频更亮
  D 柔和高音：目标基频压到 185 左右，避开「假声/童声」区间

用法：
    python tools/tune_variants.py
输出：
    audio/ab/方案_*.mp3
"""
import os
import sys

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(BASE, "src"))
sys.path.insert(0, os.path.join(BASE, "pylibs"))

import numpy as np  # noqa: E402
import audioio  # noqa: E402
import voice  # noqa: E402

RAW = os.path.join(BASE, "audio", "raw")
AB = os.path.join(BASE, "audio", "ab")
SR = 16000

# (源文件, 模式, 方案名, k1 倍数, k2, tilt dB/oct, breath, range_gain)
CASES = [
    ("男声乙_s2", "m2f", "A_生理标定", 1.00, 1.133, 0.0, 0.30, 1.25),
    ("男声乙_s2", "m2f", "B_气声加强", 1.00, 1.133, 0.0, 0.55, 1.25),
    ("男声乙_s2", "m2f", "C_共振峰加强", 1.00, 1.200, 1.0, 0.35, 1.25),
    ("男声乙_s2", "m2f", "D_柔和高音", 0.94, 1.133, -1.0, 0.45, 1.30),
    ("女声甲_s2", "f2m", "A_生理标定", 1.00, 0.883, 0.0, -0.20, 0.85),
    ("女声甲_s2", "f2m", "B_更低沉", 0.92, 0.870, -2.0, -0.30, 0.80),
]


def ab_pack(src, out, gap=0.4):
    gap_arr = np.zeros(int(gap * SR), dtype=np.float32)
    return np.concatenate([src, gap_arr, out])


def main():
    os.makedirs(AB, exist_ok=True)
    for fn, mode, tag, mul, k2, tilt, breath, rg in CASES:
        x, sr = audioio.load(os.path.join(RAW, fn + ".wav"), SR)
        k1a, _k2a = voice.auto_ratios(x, sr, mode)
        k1 = float(np.clip(k1a * mul, *voice.K1_RANGE[mode]))
        y, info = voice.convert(x, sr, mode=mode, pitch_ratio=k1,
                                formant_ratio=k2, tilt=tilt, breath=breath,
                                range_gain=rg, return_info=True)
        name = f"方案_{fn}_{mode}_{tag}.wav"
        path = os.path.join(AB, name)
        audioio.save(path, ab_pack(x, y), SR)
        audioio.to_mp3(path, path[:-4] + ".mp3")
        print(f"{name:36s} k1={k1:.3f} k2={k2:.3f} tilt={tilt:+.1f} "
              f"breath={breath:+.2f} rg={rg:.2f} "
              f"F0 {info['f0_in']['median']:.1f}->{info['f0_out']['median']:.1f}")
        try:
            os.remove(path)
        except OSError:
            pass


if __name__ == "__main__":
    main()
