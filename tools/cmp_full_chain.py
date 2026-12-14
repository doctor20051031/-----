# -*- coding: utf-8 -*-
"""同一条语音走完整 m2f 管线，只换 formant_shift 的新旧实现，拼成一条对比音频。

顺序：原声 → 0.4 s 静音 → 旧版（±26 dB 硬裁剪） → 0.4 s 静音 → 新版（±12 dB + 频带外收平 + 中值）
"""
import os
import sys

import numpy as np

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, "pylibs"))
sys.path.insert(0, os.path.join(HERE, "src"))

import audioio
import dsp
import voice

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


def convert_with(fn, x, sr, mode="m2f"):
    """把 voice.convert 里的 formant_shift 换成 fn 跑一遍。"""
    orig = dsp.formant_shift
    dsp.formant_shift = fn
    try:
        y, info = voice.convert(x, sr, mode, return_info=True)
    finally:
        dsp.formant_shift = orig
    return y, info


def main():
    src = os.path.join(HERE, "audio", "raw", "男声乙_s2.wav")
    x, sr = audioio.load(src, sr=SR)
    y_old, _ = convert_with(old_formant_shift, x.copy(), sr)
    y_new, info = convert_with(dsp.formant_shift, x.copy(), sr)

    gap = np.zeros(int(0.4 * sr), dtype=np.float32)
    out = np.concatenate([x, gap, y_old, gap, y_new])
    tag = "旧_硬裁剪__新_限幅"
    wav = os.path.join(HERE, "audio", "ab", "毛刺对比_完整链路.wav")
    mp3 = os.path.join(HERE, "audio", "ab", "毛刺对比_完整链路.mp3")
    audioio.save(wav, out, sr)
    audioio.to_mp3(wav, mp3)

    print("k1=%.3f k2=%.3f  gamma=%.3f  F0 %.1f -> %.1f"
          % (info["pitch_ratio"], info["formant_ratio"], info["formant_gamma"],
             info["f0_in"]["median"], info["f0_out"]["median"]))
    print("SAVED", mp3)


if __name__ == "__main__":
    main()
