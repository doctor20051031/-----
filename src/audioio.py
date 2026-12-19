# -*- coding: utf-8 -*-
"""音频读写小封装（soundfile + ffmpeg 兜底）。

统一约定：内部一律用 float64、单声道、24000 Hz。

为什么是 24k 而不是 16k：人声的清辅音（s / sh / f）能量主要落在 4–10 kHz。
16 kHz 采样只有 8 kHz 带宽，切掉这一截之后齿音、气声全没了，听感就是「糊、
发闷」——实测同一句话 16k 变声后 4 kHz 以上能量只占 5.4%，24k 能到 7.8%，
而且 8–12 kHz 是真的有内容。代价是 WORLD 分析大约慢 25%（RTF 0.23 → 0.29），
离线转换完全够用；麦克风实时变声仍然用 16k（见 realtime.PSR），保延迟。
"""
import os
import shutil
import subprocess
import wave

import numpy as np

try:
    import soundfile as sf
except Exception:                                     # pragma: no cover
    sf = None

SR_DEFAULT = 24000
FFMPEG = r"D:\大肥鱼\工具\ffmpeg\ffmpeg.exe"


def _find_ffmpeg() -> str:
    """按「环境变量 → PATH → 历史路径 → 常见安装位置」找 ffmpeg。

    网页版需要把结果另存为 MP3，也可能要解码浏览器录出的音频；找不到时
    保留历史路径作为提示，to_mp3 / load_any 会按「不可用」处理。
    """
    candidates = [os.environ.get("FFMPEG_BINARY", ""), shutil.which("ffmpeg") or "",
                  FFMPEG, r"C:\Program Files\ffmpeg\bin\ffmpeg.exe",
                  r"C:\ffmpeg\bin\ffmpeg.exe", "/usr/local/bin/ffmpeg",
                  "/usr/bin/ffmpeg", "/opt/homebrew/bin/ffmpeg"]
    for path in candidates:
        if path and os.path.isfile(path):
            return path
    return FFMPEG


FFMPEG = _find_ffmpeg()


def _read_wav_stdlib(path: str):
    with wave.open(path, "rb") as w:
        nch = w.getnchannels()
        sw = w.getsampwidth()
        sr = w.getframerate()
        raw = w.readframes(w.getnframes())
    if sw == 2:
        x = np.frombuffer(raw, dtype="<i2").astype(np.float64) / 32768.0
    elif sw == 1:
        x = (np.frombuffer(raw, dtype=np.uint8).astype(np.float64) - 128.0) / 128.0
    elif sw == 4:
        x = np.frombuffer(raw, dtype="<i4").astype(np.float64) / 2147483648.0
    else:
        raise ValueError(f"不支持的位深: {sw*8} bit")
    if nch > 1:
        x = x.reshape(-1, nch).mean(axis=1)
    return x, sr


def load(path: str, sr: int | None = SR_DEFAULT):
    """读音频 → (x, sr)。sr 给定时自动重采样到该采样率。"""
    if sf is not None:
        try:
            x, fs = sf.read(path, dtype="float64", always_2d=False)
        except Exception:
            x, fs = _read_wav_stdlib(path)
    else:
        x, fs = _read_wav_stdlib(path)
    if x.ndim > 1:
        x = x.mean(axis=1)
    x = np.asarray(x, dtype=np.float64)
    if sr is not None and int(fs) != int(sr):
        x = resample_to(x, fs, sr)
        fs = sr
    return x, int(fs)


def resample_to(x: np.ndarray, sr_in: int, sr_out: int) -> np.ndarray:
    """有理数倍重采样（scipy 可用时走多相滤波，否则线性插值）。"""
    if int(sr_in) == int(sr_out):
        return np.asarray(x, dtype=np.float64)
    try:
        from math import gcd
        from scipy.signal import resample_poly
        g = gcd(int(sr_in), int(sr_out))
        return resample_poly(x, int(sr_out) // g, int(sr_in) // g)
    except Exception:
        n_out = int(round(len(x) * sr_out / sr_in))
        t = np.linspace(0, len(x) - 1, n_out)
        return np.interp(t, np.arange(len(x)), x)


def save(path: str, x: np.ndarray, sr: int = SR_DEFAULT, subtype: str = "PCM_16") -> None:
    """写 WAV。超过 1.0 的样本先削平，避免爆音。"""
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    x = np.clip(np.asarray(x, dtype=np.float64), -1.0, 1.0)
    if sf is not None:
        sf.write(path, x, sr, subtype=subtype)
        return
    pcm = (x * 32767.0).astype("<i2").tobytes()
    with wave.open(path, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(sr)
        w.writeframes(pcm)


def to_mp3(wav_path: str, mp3_path: str, bitrate: str = "192k") -> bool:
    """调 ffmpeg 转 MP3（作业要求「保存为常见格式」，wav 和 mp3 都给）。"""
    exe = _find_ffmpeg()
    if not os.path.exists(exe):
        return False
    cmd = [exe, "-y", "-loglevel", "error", "-i", wav_path,
           "-codec:a", "libmp3lame", "-b:a", bitrate, mp3_path]
    try:
        subprocess.run(cmd, check=True,
                       creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        return True
    except Exception:
        return False


def duration(x: np.ndarray, sr: int) -> float:
    return len(x) / float(sr)


def load_any(path: str, sr: int | None = SR_DEFAULT):
    """读任意常见格式（wav/flac/ogg/mp3/m4a…）。

    先试 soundfile；libsndfile 不支持 mp3 解码时，退到 ffmpeg 解成临时 wav。
    """
    path = os.path.abspath(path)
    try:
        return load(path, sr=sr)
    except Exception:
        pass
    exe = _find_ffmpeg()
    if not os.path.exists(exe):
        raise RuntimeError(f"读不了这个文件，而且找不到 ffmpeg：{path}")
    tmp = os.path.join(os.path.dirname(path), "_decode_tmp.wav")
    cmd = [exe, "-y", "-loglevel", "error", "-i", path,
           "-ac", "1", "-ar", str(sr or SR_DEFAULT), tmp]
    subprocess.run(cmd, check=True,
                   creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    try:
        return load(tmp, sr=sr)
    finally:
        try:
            os.remove(tmp)
        except OSError:
            pass

