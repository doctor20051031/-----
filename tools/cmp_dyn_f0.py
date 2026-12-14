# -*- coding: utf-8 -*-
"""动态变调（软限幅）对比：模拟一个「激动起来音高往上跑」的男声。

做法：拿 男声甲_s2（约 149 Hz），用 psola 把它整体抬高到约 250–280 Hz，
当作「情绪激动、音高自己顶上去了」的输入。然后：
  固定倍率 k1=1.75  → 输出会被顶到 440–490 Hz（尖、刺、容易破）
  动态倍率（本脚本）→ 输出被软限幅压在 350 Hz 以内
"""
import os
import sys

import numpy as np

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, "pylibs"))
sys.path.insert(0, os.path.join(HERE, "src"))

import audioio
import realtime
from pitch import f0_stats, yin_f0
from psola import pitch_shift

SR = 44100


def excited_input():
    """把男声抬高到「激动」的音高，并按块返回 44.1k 信号。"""
    x, sr = audioio.load(os.path.join(HERE, "audio", "raw", "男声甲_s2.wav"),
                         sr=realtime.PSR)
    x = x / (np.max(np.abs(x)) + 1e-9) * 0.5
    up = pitch_shift(x, realtime.PSR, 1.80)          # 149 Hz × 1.8 ≈ 268 Hz
    up44 = audioio.resample_to(up, realtime.PSR, SR)
    return up, up44


def run(eng, up44):
    """按 1024 样点喂进去，收集 _process 的输出。"""
    blk = 1024
    outs = []
    for i in range(0, len(up44) - eng.chunk, blk):
        seg = up44[i:i + eng.chunk]
        if len(seg) < eng.chunk:
            break
        outs.append(eng._process(seg)[:blk])
    return np.concatenate(outs) if outs else np.zeros(0)


def med_f0(y16, mode="m2f"):
    f0, _, _ = yin_f0(y16, realtime.PSR,
                      fmin=80.0 if mode == "m2f" else 55.0,
                      fmax=560.0 if mode == "m2f" else 320.0)
    return f0_stats(f0)["median"]


def main():
    up16, up44 = excited_input()
    print("模拟输入（激动态）基频中位数 %.1f Hz" % med_f0(up16))

    res = []
    for dyn in (False, True):
        eng = realtime.Engine(sr=SR, mode="m2f", denoise=False, dyn_f0=dyn)
        eng._k_eff = eng.k1
        y44 = run(eng, up44)
        y16 = audioio.resample_to(y44, SR, realtime.PSR)
        f = med_f0(y16)
        print("dyn_f0=%-5s 输出基频中位数 %.1f Hz（k_eff≈%.2f）"
              % (dyn, f, eng._k_eff))
        res.append(y16)

    gap = np.zeros(int(0.4 * realtime.PSR), dtype=np.float32)
    out = np.concatenate([up16, gap, res[0], gap, res[1]])
    wav = os.path.join(HERE, "audio", "ab", "动态变调_固定vs软限幅.wav")
    mp3 = os.path.join(HERE, "audio", "ab", "动态变调_固定vs软限幅.mp3")
    audioio.save(wav, out, realtime.PSR)
    audioio.to_mp3(wav, mp3)
    print("SAVED", mp3)


if __name__ == "__main__":
    main()
