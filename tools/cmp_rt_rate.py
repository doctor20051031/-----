# -*- coding: utf-8 -*-
"""麦克风链路 16 kHz vs 24 kHz 内部采样率对比。

同一条语音按 1024 样点分块喂进 Engine._process，收集输出，拼成
「原声 → 16 kHz 内部处理 → 24 kHz 内部处理」三段，并打印各自的高频能量。
"""
import os
import sys

import numpy as np

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, "pylibs"))
sys.path.insert(0, os.path.join(HERE, "src"))
sys.path.insert(0, os.path.join(HERE, "tools"))

import audioio
import realtime

SR = 44100
SRC = os.path.join(HERE, "audio", "raw", "男声乙_s2.wav")


def band_ratio(y, sr, lo=4000.0):
    n = 2048
    X = np.fft.rfft(y[:len(y) // n * n].reshape(-1, n) * np.hanning(n), axis=1)
    p = np.abs(X) ** 2
    f = np.arange(n // 2 + 1) * sr / n
    return float(p[:, f >= lo].sum() / (p.sum() + 1e-20))


def run_at(psr, x44):
    realtime.PSR = psr
    eng = realtime.Engine(sr=SR, mode="m2f", denoise=True)
    blk = 1024
    outs = []
    for i in range(0, len(x44) - eng.chunk, blk):
        seg = x44[i:i + eng.chunk]
        if len(seg) < eng.chunk:
            break
        outs.append(eng._process(seg)[:blk])
    return np.concatenate(outs) if outs else np.zeros(0)


def main():
    x, sr = audioio.load(SRC, sr=SR)
    x = x / (np.max(np.abs(x)) + 1e-9) * 0.5
    y16 = run_at(16000, x)
    y24 = run_at(24000, x)      # 恢复默认

    for name, y in (("原声", x), ("16k 内部", y16), ("24k 内部", y24)):
        print("%-9s 4 kHz 以上占比 %5.2f%%   8 kHz 以上 %5.2f%%"
              % (name, band_ratio(y, SR) * 100,
                 band_ratio(y, SR, 8000.0) * 100))

    gap = np.zeros(int(0.4 * SR), dtype=np.float32)
    out = np.concatenate([x, gap, y16, gap, y24])
    wav = os.path.join(HERE, "audio", "ab", "麦克风_16k对24k.wav")
    mp3 = os.path.join(HERE, "audio", "ab", "麦克风_16k对24k.mp3")
    audioio.save(wav, out, SR)
    audioio.to_mp3(wav, mp3)
    print("SAVED", mp3)


if __name__ == "__main__":
    main()
