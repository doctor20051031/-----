# -*- coding: utf-8 -*-
"""做「三方对照」试听文件：男声原声 -> 变声结果 -> 真实女声（同句）。

为什么要这么拼
--------------
只听「原声 + 变声」，判断标准是自己的想象；把同句的真实女声放在最后，
中间那段和最后那段差多少，耳朵一下就听出来了，调参方向也明确得多。

用法：
    python tools/make_bench.py
输出：
    audio/bench/对标_*.mp3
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
BENCH = os.path.join(BASE, "audio", "bench")
SR = 16000

# (男声源, 同句真实女声, 方案名, k1 倍数, k2, tilt, breath, range_gain)
CASES = [
    ("男声乙_s2", "女声甲_s2", "A_生理标定", 1.00, 1.133, 0.0, 0.30, 1.25),
    ("男声乙_s2", "女声甲_s2", "B_气声加强", 1.00, 1.133, 0.0, 0.55, 1.25),
    ("男声乙_s2", "女声甲_s2", "C_共振峰加强", 1.00, 1.200, 1.0, 0.35, 1.25),
    ("男声甲_s2", "女声甲_s2", "A_生理标定", 1.00, 1.133, 0.0, 0.30, 1.25),
]


def pack(parts, gap=0.4):
    g = np.zeros(int(gap * SR), dtype=np.float32)
    out = []
    for i, p in enumerate(parts):
        if i:
            out.append(g)
        out.append(p.astype(np.float32))
    return np.concatenate(out)


def main():
    os.makedirs(BENCH, exist_ok=True)
    for male, female, tag, mul, k2, tilt, breath, rg in CASES:
        x, sr = audioio.load(os.path.join(RAW, male + ".wav"), SR)
        ref, _ = audioio.load(os.path.join(RAW, female + ".wav"), SR)
        k1a, _ = voice.auto_ratios(x, sr, "m2f")
        k1 = float(np.clip(k1a * mul, *voice.K1_RANGE["m2f"]))
        y, info = voice.convert(x, sr, mode="m2f", pitch_ratio=k1,
                                formant_ratio=k2, tilt=tilt, breath=breath,
                                range_gain=rg, return_info=True)
        path = os.path.join(BENCH, f"对标_{male}_{tag}.wav")
        audioio.save(path, pack([x, y, ref]), SR)
        audioio.to_mp3(path, path[:-4] + ".mp3")
        print(f"{os.path.basename(path):34s} k1={k1:.3f} k2={k2:.3f} "
              f"F0 {info['f0_in']['median']:.0f}->{info['f0_out']['median']:.0f} "
              f"(参考女声 {ref.shape[0] / SR:.2f}s)")
        try:
            os.remove(path)
        except OSError:
            pass


if __name__ == "__main__":
    main()
