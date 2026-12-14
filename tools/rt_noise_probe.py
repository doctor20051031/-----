# -*- coding: utf-8 -*-
"""量一下实时路径把底噪放大了多少（不开声卡，纯离线跑同一条流水线）。

用法
    python tools/rt_noise_probe.py

做什么
    1. 拿一段干净 TTS 语音，按「真实麦克风」的样子加料：
       50 Hz 工频 + 120 Hz 二次谐波 + 粉红噪声（约 20 dB SNR）
    2. 用实时引擎同一套分块 + 重叠叠加逻辑跑一遍（16 kHz 内部采样率）
    3. 分别量「纯噪声」和「语音段」的输出电平变化
       —— 噪声被放大了多少 dB，就是听感上「噪音多」的直接来源
"""
import os
import sys

import numpy as np

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(HERE, "src"))

import audioio                                    # noqa: E402
import realtime                                   # noqa: E402
from dsp import hann                              # noqa: E402

SR = 16000
CHUNK_S = 0.30


def db(x):
    return 20.0 * np.log10(max(float(x), 1e-12))


def rms(x):
    return float(np.sqrt(np.mean(np.square(x)))) if len(x) else 0.0


def pink(n, seed=7):
    rng = np.random.default_rng(seed)
    w = rng.standard_normal(n)
    # 简单的 1/f 近似：频域按 1/sqrt(f) 加权
    spec = np.fft.rfft(w)
    f = np.arange(len(spec))
    f[0] = 1
    spec /= np.sqrt(f)
    y = np.fft.irfft(spec, n)
    return y / (np.max(np.abs(y)) + 1e-12)


def add_mic_noise(x, ref_rms, snr_db=20.0, hum=0.02, seed=7):
    n = len(x)
    t = np.arange(n) / SR
    p = pink(n, seed)
    noise_rms = ref_rms / (10 ** (snr_db / 20.0))
    p = p / (rms(p) + 1e-12) * noise_rms
    h = hum * (np.sin(2 * np.pi * 50 * t) +
               0.6 * np.sin(2 * np.pi * 120 * t))
    return x + p + h


def run_blocks(eng, x):
    """复刻 Engine._worker 的分块 + 50% 汉宁重叠叠加。"""
    chunk = int(SR * CHUNK_S)
    hop = chunk // 2
    win = hann(chunk, periodic=True)
    acc = np.zeros(2 * chunk)
    out = np.zeros(len(x) + chunk)
    pos = 0
    while pos + chunk <= len(x):
        y = eng._process(x[pos:pos + chunk])
        acc[:chunk] += y * win
        out[pos:pos + hop] = acc[:hop]
        acc = np.concatenate([acc[hop:], np.zeros(hop)])
        pos += hop
    return out[:len(x)]


def hf_ratio(x, lo=3000.0, hi=7000.0):
    """3~7 kHz 能量占总能量的比例——嘶声/沙沙声基本都在这段。"""
    if len(x) < 1024:
        return 0.0
    spec = np.abs(np.fft.rfft(x * np.hanning(len(x)))) ** 2
    f = np.fft.rfftfreq(len(x), 1.0 / SR)
    band = spec[(f >= lo) & (f <= hi)].sum()
    return float(band / (spec.sum() + 1e-12))


def speech_level(x, frac=0.3):
    """只统计最响的那 30% 帧——把词间停顿排除掉，才是真正的「说话电平」。"""
    win = 256
    n = len(x) // win
    if n < 4:
        return 0.0
    e = np.sqrt(np.mean(x[:n * win].reshape(n, win) ** 2, axis=1))
    k = max(1, int(n * frac))
    idx = np.argsort(e)[-k:]
    return db(np.sqrt(np.mean(e[idx] ** 2)))


def main():
    raw = os.path.join(HERE, "audio", "raw", "男声甲_s1.wav")
    x, sr0 = audioio.load(raw, sr=SR)

    # 静音 + 语音 + 静音的测试序列，方便分区统计
    gap = np.zeros(int(1.0 * SR))
    noise_only = np.zeros(int(3.0 * SR))
    speech = x[:int(4.0 * SR)]
    seq = np.concatenate([gap, speech, gap])
    ref = rms(speech)
    noisy = add_mic_noise(seq, ref)
    noisy_only = add_mic_noise(noise_only, ref)
    clean_in = seq

    outdir = os.path.join(HERE, "audio", "rt")
    os.makedirs(outdir, exist_ok=True)
    audioio.save(os.path.join(outdir, "0_输入_带噪.wav"), noisy, SR)

    print(f"素材 {os.path.basename(raw)}  {len(x)/SR:.2f}s  "
          f"说话段电平 {db(ref):.1f} dBFS")
    print(f"{'':<22}{'输入':>12}{'输出':>12}{'变化':>10}")

    for tag, denoise, fname in (("旧（无降噪前级）", False, "1_旧_无降噪.wav"),
                                ("新（高通+谱减+闸门）", True, "2_新_降噪.wav")):
        eng = realtime.Engine(sr=SR, mode="m2f", denoise=denoise)

        y_noise = run_blocks(eng, noisy_only)
        eng2 = realtime.Engine(sr=SR, mode="m2f", denoise=denoise)
        y_seq = run_blocks(eng2, noisy)
        audioio.save(os.path.join(outdir, fname), y_seq, SR)

        quiet = np.concatenate([y_seq[:int(0.8 * SR)],
                                y_seq[int(5.2 * SR):int(5.8 * SR)]])
        body = slice(int(1.3 * SR), int(4.6 * SR))

        n_in = db(rms(noisy_only[int(1.8 * SR):int(2.8 * SR)]))
        n_out = db(rms(y_noise[int(1.8 * SR):int(2.8 * SR)]))
        s_in = speech_level(noisy[body])
        s_out = speech_level(y_seq[body])
        q_in = db(rms(noisy[:int(0.8 * SR)]))
        q_out = db(rms(quiet))

        print(f"\n[{tag}]")
        print(f"{'纯噪声段':<20}{n_in:>11.1f} {n_out:>11.1f} "
              f"{n_out - n_in:>+9.1f}")
        print(f"{'说话帧电平(前30%)':<17}{s_in:>11.1f} {s_out:>11.1f} "
              f"{s_out - s_in:>+9.1f}")
        print(f"{'包络静音段':<20}{q_in:>11.1f} {q_out:>11.1f} "
              f"{q_out - q_in:>+9.1f}")
        print(f"{'纯噪声 3-7kHz 占比':<18}"
              f"{hf_ratio(noisy_only):>11.1%} {hf_ratio(y_noise):>11.1%}")
        print(f"{'信噪比(说话/噪声)':<18}"
              f"{s_in - n_in:>11.1f} {s_out - n_out:>11.1f}")

    print(f"\n试听文件已存到 {outdir}")


if __name__ == "__main__":
    main()
