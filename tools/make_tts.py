# -*- coding: utf-8 -*-
"""生成开发/测试用的语音素材（微软 Edge 在线神经语音）。

为什么要这一步：
    算法还没写完的时候，手里没有录音就没法测。先用 TTS 造几段「已知性别」的
    语音，就能立刻验证「男转女之后基频是不是真的上去了」。
    最终报告里的测试要用自己录的真实人声（tools/record.py），TTS 只当开发的
    脚手架，不进最终数据。

用法：
    python tools/make_tts.py
"""
import asyncio
import os
import subprocess
import sys

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(BASE, "pylibs"))

import edge_tts  # noqa: E402

FFMPEG = r"D:\大肥鱼\工具\ffmpeg\ffmpeg.exe"
RAW = os.path.join(BASE, "audio", "raw")

TEXTS = {
    "s1": "今天天气很好，我们一起去公园散步吧。",
    "s2": "电子电路设计这门课主要讲放大器和滤波器。",
    "s3": "请注意，列车即将进站，请站在安全线以内。",
}

VOICES = {
    "男声甲": "zh-CN-YunxiNeural",
    "男声乙": "zh-CN-YunjianNeural",
    "女声甲": "zh-CN-XiaoxiaoNeural",
    "女声乙": "zh-CN-XiaoyiNeural",
}


def mp3_to_wav(mp3: str, wav: str, sr: int = 24000) -> None:
    cmd = [FFMPEG, "-y", "-loglevel", "error", "-i", mp3,
           "-ac", "1", "-ar", str(sr), "-acodec", "pcm_s16le", wav]
    subprocess.run(cmd, check=True)


async def synth(text: str, voice: str, path: str) -> None:
    await edge_tts.Communicate(text, voice).save(path)


def main() -> None:
    os.makedirs(RAW, exist_ok=True)
    for tag, text in TEXTS.items():
        for vname, vcode in VOICES.items():
            mp3 = os.path.join(RAW, f"_tmp_{vname}_{tag}.mp3")
            wav = os.path.join(RAW, f"{vname}_{tag}.wav")
            if os.path.exists(wav):
                print("skip", os.path.basename(wav))
                continue
            asyncio.run(synth(text, vcode, mp3))
            mp3_to_wav(mp3, wav)
            os.remove(mp3)
            print("ok  ", os.path.basename(wav))


if __name__ == "__main__":
    main()
