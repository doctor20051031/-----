# -*- coding: utf-8 -*-
"""实时链路（WSOLA + formant_shift）新旧共振峰实现的客观对比。

实时麦克风链路走的是 pitch_shift + formant_shift，m2f 时
gamma = k2/k1 = 1.16/1.75 = 0.663，正好是老版增益最容易爆的档位。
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
import dsp
import psola
from rt_click_probe import clicks

SR = 24000


def old_formant_shift(x, gamma, sr, frame_ms=32.0, hop_ratio=0.25, q_ms=2.5):
    n_fft = int(2 ** round(np.log2(sr * frame_ms / 1000.0)))
    n_fft = max(256, min(n_fft, 8192))
    hop = max(64, int(n_fft * hop_ratio))
    X, win = dsp.stft(x, n_fft, hop)
    mag = np.abs(X)
    env = dsp.spectral_envelope(mag, n_fft, sr, q_ms=q_ms)
    env_w = dsp.warp_envelope(env, gamma, sr, n_fft)
    gain = np.clip(env_w / np.maximum(env, 1e-10), 0.05, 20.0)
    return dsp.istft(X * gain, n_fft, hop, len(x), win)


def hf_ratio(y, sr, lo=8000.0):
    n_fft, hop = 1024, 256
    X, _ = dsp.stft(y, n_fft, hop)
    p = np.abs(X) ** 2
    f = np.arange(n_fft // 2 + 1) * sr / n_fft
    band = p[:, f >= lo].sum()
    return float(band / (p.sum() + 1e-20))


def run(x, fn, k1=1.75, k2=1.16):
    orig = dsp.formant_shift
    dsp.formant_shift = fn
    try:
        y = psola.pitch_shift(x, SR, k1)
        y = dsp.formant_shift(y, k2 / k1, SR)
    finally:
        dsp.formant_shift = orig
    return y


def main():
    x24, _ = audioio.load(os.path.join(HERE, "audio", "raw", "男声乙_s2.wav"),
                          sr=SR)
    x = x24 / (np.max(np.abs(x24)) + 1e-9) * 0.5

    rows = [("原声", x)]
    rows.append(("旧版 硬裁剪±26dB", run(x, old_formant_shift)))
    rows.append(("新版 限幅±12dB", run(x, dsp.formant_shift)))

    for name, y in rows:
        d2 = np.abs(np.diff(y, n=2))
        print("%-18s 毛刺 %2d  二阶差分 p99.9 %.4f  8k+ 能量占比 %.3f%%  峰值 %.3f"
              % (name, len(clicks(y, SR)), np.percentile(d2, 99.9),
                 hf_ratio(y, SR) * 100, np.abs(y).max()))

    gap = np.zeros(int(0.4 * SR), dtype=np.float32)
    out = np.concatenate([rows[0][1], gap, rows[1][1], gap, rows[2][1]])
    wav = os.path.join(HERE, "audio", "ab", "麦克风链路_新旧对比.wav")
    mp3 = os.path.join(HERE, "audio", "ab", "麦克风链路_新旧对比.mp3")
    audioio.save(wav, out, SR)
    audioio.to_mp3(wav, mp3)
    print("SAVED", mp3)


if __name__ == "__main__":
    main()
