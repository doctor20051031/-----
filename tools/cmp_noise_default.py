# -*- coding: utf-8 -*-
"""「杂音」对比：原声 → 旧默认（+1 dB/oct 亮度 + 0.15 气声） → 新默认（都关掉）。

顺带把两条实时链路的谐波间噪声并排打出来，说明为什么要换 WORLD。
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
import psola
import voice
import world_vc
from diag_harm_noise import har_noise

SR = 24000


def main():
    src = os.path.join(HERE, "audio", "raw", "男声乙_s2.wav")
    x, sr = audioio.load(src, sr=SR)

    old, _ = voice.convert(x.copy(), sr, "m2f", tilt=1.0, breath=0.15,
                           return_info=True)
    new, info = voice.convert(x.copy(), sr, "m2f", return_info=True)

    print("原声     谐波/谐波间 %.2f dB" % har_noise(x))
    print("旧默认   谐波/谐波间 %.2f dB" % har_noise(old))
    print("新默认   谐波/谐波间 %.2f dB  (k1=%.3f k2=%.3f, F0 %.1f -> %.1f)"
          % (har_noise(new), info["pitch_ratio"], info["formant_ratio"],
             info["f0_in"]["median"], info["f0_out"]["median"]))

    # 实时链路两条：同一段语音乘同样的倍数
    x16 = audioio.resample_to(x, sr, 16000)
    x16 = x16 / (np.max(np.abs(x16)) + 1e-9) * 0.5
    w = world_vc.convert(x16, 16000, 1.75, 1.16)
    s = psola.pitch_shift(x16, 16000, 1.75)
    print("实时 WSOLA 谐波/谐波间 %.2f dB   实时 WORLD %.2f dB   原声(16k) %.2f dB"
          % (har_noise(s, 16000), har_noise(w, 16000), har_noise(x16, 16000)))

    gap = np.zeros(int(0.4 * sr), dtype=np.float32)
    out = np.concatenate([x, gap, old, gap, new])
    wav = os.path.join(HERE, "audio", "ab", "杂音_旧默认vs新默认.wav")
    mp3 = os.path.join(HERE, "audio", "ab", "杂音_旧默认vs新默认.mp3")
    audioio.save(wav, out, sr)
    audioio.to_mp3(wav, mp3)
    print("SAVED", mp3)


if __name__ == "__main__":
    main()
