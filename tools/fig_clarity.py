# -*- coding: utf-8 -*-
"""对比图：16 kHz 管线 vs 24 kHz 管线（同一句话、同一套参数）。"""
import os
import sys

import numpy as np

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, "pylibs"))
sys.path.insert(0, os.path.join(HERE, "src"))

import audioio  # noqa: E402
import dsp  # noqa: E402
import voice  # noqa: E402

os.environ.setdefault("MPLCONFIGDIR", os.path.join(HERE, ".mplcache"))
import matplotlib  # noqa: E402
matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402

plt.rcParams["font.sans-serif"] = ["Microsoft YaHei", "SimHei", "DejaVu Sans"]
plt.rcParams["axes.unicode_minus"] = False
plt.rcParams["font.size"] = 8


def spec(sig, sr, n_fft=1024):
    hop = n_fft // 8
    X, _ = dsp.stft(sig, n_fft, hop)
    S = 20.0 * np.log10(np.abs(X) + 1e-8)
    return S.T, n_fft, hop


def share(sig, sr, lo, hi, n_fft=1024):
    hop = n_fft // 8
    X, _ = dsp.stft(sig, n_fft, hop)
    m = np.abs(X) ** 2
    f = np.arange(m.shape[1]) * sr / n_fft
    return float(np.sum(m[:, (f >= lo) & (f < hi)]) / (np.sum(m) + 1e-20))


def main():
    x24, sr24 = audioio.load(os.path.join(HERE, "audio", "raw", "男声甲_s2.wav"))
    y16, sr16 = audioio.load(os.path.join(HERE, "audio", "clarity",
                                          "sr16k_男声甲_s2.wav"), sr=None)
    y24, info = voice.convert(x24, sr24, mode="m2f", return_info=True)

    print(f"原声     4k+ {share(x24, sr24, 4000, 12000)*100:5.2f}%   "
          f"8k+ {share(x24, sr24, 8000, 12000)*100:5.2f}%")
    print(f"16k管线  4k+ {share(y16, sr16, 4000, 8000)*100:5.2f}%   "
          f"8k+ 0（带宽只到 8k）")
    print(f"24k管线  4k+ {share(y24, sr24, 4000, 12000)*100:5.2f}%   "
          f"8k+ {share(y24, sr24, 8000, 12000)*100:5.2f}%")

    fig, axes = plt.subplots(3, 1, figsize=(10.5, 8.0), sharex=True)
    items = [("原声 24 kHz", x24, sr24), ("变声（16 kHz 管线）", y16, sr16),
             ("变声（24 kHz 管线）", y24, sr24)]
    for ax, (name, sig, sr) in zip(axes, items):
        S, n_fft, hop = spec(sig, sr)
        ax.imshow(S, origin="lower", aspect="auto", cmap="magma",
                  vmax=np.percentile(S, 99.5), vmin=np.percentile(S, 45),
                  extent=[0, S.shape[1] * hop / sr, 0, sr / 2])
        ax.set_ylim(0, 12000)
        ax.set_ylabel("频率 / Hz")
        ax.set_title(name, loc="left")
    axes[-1].set_xlabel("时间 / s")
    fig.tight_layout(pad=0.7)
    out = os.path.join(HERE, "figs", "clarity_16k_vs_24k.png")
    fig.savefig(out, dpi=140)
    print("SAVED", out)


if __name__ == "__main__":
    main()
