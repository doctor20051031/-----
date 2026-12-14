# -*- coding: utf-8 -*-
"""对比 formant_shift 新旧两版在真实语音上的毛刺与尖峰。

旧版：gain = env_w/env 直接裁剪到 [0.05, 20]（±26 dB）
新版：±12 dB 限幅 + 频带外升余弦收平 + 频率方向 5 点中值

指标：
  clicks  邻域中值 15 倍以上的孤立跳变（5 ms 内去重）
  spike   二阶差分（斜率变化）的 p99.9，反映「呲啦」那种尖锐感
  flat    局部谱平坦度均值，越高越像噪声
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
    gain = env_w / np.maximum(env, 1e-10)
    gain = np.clip(gain, 0.05, 20.0)
    return dsp.istft(X * gain, n_fft, hop, len(x), win)


def spike(y):
    d2 = np.abs(np.diff(y, n=2))
    return float(np.percentile(d2, 99.9)), float(d2.max())


def main():
    x24, _ = audioio.load(os.path.join(HERE, "audio", "raw", "男声甲_s2.wav"),
                          sr=SR)
    x = x24 / (np.max(np.abs(x24)) + 1e-9) * 0.5
    gamma = 1.133 / 1.75          # m2f 实际用的共振峰修正系数

    y_old = old_formant_shift(x, gamma, SR)
    y_new = dsp.formant_shift(x, gamma, SR)

    for name, y in (("原始", x), ("旧版", y_old), ("新版", y_new)):
        s95, smax = spike(y)
        print("%-4s 毛刺 %2d 个  二阶差分 p99.9 %.4f  max %.4f  峰值 %.3f"
              % (name, len(clicks(y, SR)), s95, smax, np.abs(y).max()))

    np.save(os.path.join(HERE, "_tmp", "_y_old.npy"), y_old)
    np.save(os.path.join(HERE, "_tmp", "_y_new.npy"), y_new)
    audioio.save(os.path.join(HERE, "audio", "ab", "毛刺对比_旧版.wav"), y_old, SR)
    audioio.save(os.path.join(HERE, "audio", "ab", "毛刺对比_新版.wav"), y_new, SR)
    print("SAVED audio\\ab\\毛刺对比_旧版.wav / 毛刺对比_新版.wav")


if __name__ == "__main__":
    main()
