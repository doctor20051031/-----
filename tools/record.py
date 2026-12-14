# -*- coding: utf-8 -*-
"""录音小工具：用麦克风录一段语音，存成 16 kHz 单声道 wav。

用法（在本项目根目录下）：
    python tools/record.py                 # 默认录 6 秒
    python tools/record.py 10              # 录 10 秒
    python tools/record.py 8 我的声音      # 录 8 秒，文件名用「我的声音」

录音结束后会自动播放一遍，方便确认有没有录进去。

读句子建议（题目要求「至少一段不同内容的录音」）：
    1. 今天天气很好，我们一起去公园散步吧。
    2. 电子电路设计这门课主要讲放大器和滤波器。
    3. 请注意，列车即将进站，请站在安全线以内。
男生读 1、2，女生读 3，各一句，就可以拼出「男女各一段」的测试材料。
"""
import os
import sys
import time

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(BASE, "src"))
sys.path.insert(0, os.path.join(BASE, "pylibs"))

import numpy as np  # noqa: E402
import sounddevice as sd  # noqa: E402
import audioio  # noqa: E402

RAW = os.path.join(BASE, "audio", "raw")
REC_SR = 44100          # 先按 44.1k 录，再降到 16k，兼容性最好


def main():
    args = [a for a in sys.argv[1:]]
    secs = 6.0
    name = ""
    if args and args[0].replace(".", "", 1).isdigit():
        secs = float(args.pop(0))
    if args:
        name = args[0]

    os.makedirs(RAW, exist_ok=True)
    audioio.resample_to  # noqa: B018  确保模块已导入
    print(f"采样率 {REC_SR} Hz，时长 {secs:.1f} 秒，3 秒后开始——")
    for i in (3, 2, 1):
        print(f"  {i}…", end="", flush=True)
        time.sleep(1)
    print(" 开始说话！", flush=True)

    rec = sd.rec(int(secs * REC_SR), samplerate=REC_SR, channels=1,
                 dtype="float32")
    sd.wait()
    print("录音结束。")

    x = rec[:, 0]
    peak = float(np.max(np.abs(x)))
    if peak < 1e-4:
        print("⚠ 几乎没录到声音，检查一下麦克风权限或输入设备。")
        return
    x = x / max(peak, 1e-6) * 0.9                 # 峰值归一，避免削顶
    x16 = audioio.resample_to(x, REC_SR, audioio.SR_DEFAULT)

    if not name:
        name = time.strftime("我的录音_%H%M%S")
    out = os.path.join(RAW, name + ".wav")
    audioio.save(out, x16, audioio.SR_DEFAULT)
    print(f"已保存：{out}  （{len(x16) / audioio.SR_DEFAULT:.2f} 秒）")
    print("回放中……")
    try:
        sd.play(x, REC_SR)
        sd.wait()
    except Exception as e:
        print("回放失败（不影响文件）：", e)


if __name__ == "__main__":
    main()
