# -*- coding: utf-8 -*-
"""转换服务层：音频载入、男女声转换、波形/语谱/基频分析、结果临时存储。

这一层不依赖 FastAPI，可单独在脚本或测试里调用。
"""
from __future__ import annotations

import io
import math
import os
import threading
import time
import uuid
import wave
from collections import OrderedDict
from dataclasses import dataclass, field

import numpy as np

import audioio
import voice
from pitch import smooth_f0, yin_f0
from .config import (
    ALLOWED_EXTENSIONS,
    LIMITS,
    MODES,
    SR,
    TMP_DIR,
    get_sample,
    list_samples,
)


class ApiError(Exception):
    """带 HTTP 状态码与中文提示的业务错误，由 API 层统一转成 JSON。"""

    def __init__(self, status_code: int, message: str, code: str = "error"):
        super().__init__(message)
        self.status_code = int(status_code)
        self.message = str(message)
        self.code = code


# ------------------------------------------------------------------ 校验
def validate_mode(mode: str) -> str:
    if mode not in MODES:
        raise ApiError(400, "mode 只能是 m2f（男声→女声）或 f2m（女声→男声）", "bad_mode")
    return mode


def validate_engine(engine: str) -> str:
    if engine not in ("world", "wsola"):
        raise ApiError(400, "engine 只能是 world 或 wsola", "bad_engine")
    return engine


def validate_limits(name: str, value, required: bool = False) -> float | None:
    """按 LIMITS 检查参数范围；None 表示使用算法默认值。"""
    if value is None:
        if required:
            raise ApiError(400, f"缺少参数 {name}", "bad_param")
        return None
    try:
        v = float(value)
    except (TypeError, ValueError):
        raise ApiError(400, f"参数 {name} 必须是数字", "bad_param")
    if not math.isfinite(v):
        raise ApiError(400, f"参数 {name} 不是有效数字", "bad_param")
    lim = LIMITS[name]
    lo, hi = lim["min"], lim["max"]
    if v < lo - 1e-9 or v > hi + 1e-9:
        raise ApiError(400, f"参数 {name}={v:g} 超出范围 [{lo:g}, {hi:g}]", "bad_param")
    return float(min(hi, max(lo, v)))


# ------------------------------------------------------------------ 载入
def load_sample_audio(sample_id: str):
    path = get_sample(sample_id)
    if path is None:
        raise ApiError(404, f"找不到示例音频：{sample_id}", "sample_not_found")
    try:
        x, sr = audioio.load(str(path), sr=SR)
    except Exception as e:
        raise ApiError(500, f"示例音频读取失败：{e}", "load_failed")
    return x, sr, path.name


def load_upload_bytes(filename: str, content: bytes):
    name = os.path.basename(filename or "上传音频").strip() or "上传音频"
    ext = os.path.splitext(name)[1].lower()
    if len(content) == 0:
        raise ApiError(400, "上传的文件是空的", "empty_file")
    if len(content) > LIMITS["max_upload_bytes"]:
        raise ApiError(413, f"文件超过 {LIMITS['upload_mb']} MB 上限，请截短后再试", "too_large")
    if ext not in ALLOWED_EXTENSIONS:
        allowed = " / ".join(sorted(e.lstrip(".") for e in ALLOWED_EXTENSIONS))
        raise ApiError(415, f"不支持的文件类型 {ext or '（无扩展名）'}；支持 {allowed}", "bad_type")

    TMP_DIR.mkdir(parents=True, exist_ok=True)
    tmp_path = TMP_DIR / f"upload_{uuid.uuid4().hex}{ext}"
    try:
        tmp_path.write_bytes(content)
        x, sr = audioio.load_any(str(tmp_path), sr=SR)
    except ApiError:
        raise
    except Exception as e:
        raise ApiError(422, f"无法解码这个音频文件：{e}", "decode_failed")
    finally:
        try:
            tmp_path.unlink(missing_ok=True)
        except OSError:
            pass
    return x, sr, name


def check_duration(x: np.ndarray, sr: int) -> float:
    dur = len(x) / float(sr)
    if dur < LIMITS["min_duration_s"]:
        raise ApiError(422, f"音频太短（{dur:.2f} s），至少需要 {LIMITS['min_duration_s']:.1f} 秒", "too_short")
    if dur > LIMITS["max_duration_s"]:
        raise ApiError(413, f"音频太长（{dur:.1f} s），当前上限 {LIMITS['max_duration_s']:.0f} 秒", "too_long")
    if not np.all(np.isfinite(x)):
        raise ApiError(422, "音频中包含无效采样，无法处理", "bad_audio")
    return dur


# ------------------------------------------------------------------ 分析数据
def waveform_envelope(x: np.ndarray, bins: int = 640) -> list[list[float]]:
    """把长波形压成固定 bins 个 [最小值, 最大值]，供前端 canvas 画波形。"""
    x = np.asarray(x, dtype=np.float64)
    n = len(x)
    bins = max(1, int(bins))
    if n == 0:
        return [[0.0, 0.0] for _ in range(bins)]
    edges = np.linspace(0, n, bins + 1).astype(np.int64)
    out = []
    for a, b in zip(edges[:-1], edges[1:]):
        if b <= a:
            v = float(x[min(int(a), n - 1)])
            lo = hi = v
        else:
            seg = x[a:b]
            lo = float(seg.min())
            hi = float(seg.max())
        out.append([round(max(-1.0, min(1.0, lo)), 4),
                    round(max(-1.0, min(1.0, hi)), 4)])
    return out


def spectrogram_data(x: np.ndarray, sr: int,
                     time_bins: int = 320, freq_bins: int = 64,
                     nfft: int = 512, db_range: float = 70.0) -> dict:
    """STFT 语谱，压缩成 0–99 的矩阵（行 = 低频→高频，列 = 时间）。"""
    x = np.asarray(x, dtype=np.float64)
    n = len(x)
    if n == 0:
        return {"width": 1, "height": freq_bins, "freq_max": sr / 2.0,
                "db_range": db_range, "data": [0] * freq_bins}
    x = x - float(np.mean(x))
    nfft = int(nfft)
    # 长音频自动加大 hop，把原始帧数压在 ~2600 以内，避免占用过多内存
    hop = max(64, int(math.ceil(max(n - nfft, 1) / 2600.0)))
    hop = max(hop, nfft // 4)
    if n < nfft:
        xp = np.pad(x, (0, nfft - n))
    else:
        xp = x
    frames = np.lib.stride_tricks.sliding_window_view(xp, nfft)[::hop]
    win = np.hanning(nfft)
    n_bins = nfft // 2 + 1
    S = np.empty((n_bins, len(frames)), dtype=np.float32)
    step = 512
    for i in range(0, len(frames), step):
        chunk = frames[i:i + step] * win
        S[:, i:i + len(chunk)] = np.abs(np.fft.rfft(chunk, axis=1)).T
    db = 20.0 * np.log10(S + 1e-8)
    top = float(db.max())
    norm = np.clip((db - (top - db_range)) / db_range, 0.0, 1.0)

    # 频率方向聚合到 freq_bins 个频带（每带取平均）
    f_edges = np.linspace(0, n_bins, freq_bins + 1).astype(np.int64)
    rows = np.empty((freq_bins, norm.shape[1]), dtype=np.float32)
    for r in range(freq_bins):
        a = int(f_edges[r])
        b = int(f_edges[r + 1])
        rows[r] = norm[a:max(a + 1, b)].mean(axis=0)

    # 时间方向聚合到 time_bins 列
    cols = rows.shape[1]
    if cols > time_bins:
        t_edges = np.linspace(0, cols, time_bins + 1).astype(np.int64)
        out = np.empty((freq_bins, time_bins), dtype=np.float32)
        for c in range(time_bins):
            a, b = int(t_edges[c]), int(t_edges[c + 1])
            out[:, c] = rows[:, a:max(a + 1, b)].mean(axis=1)
        rows = out
    quant = np.rint(rows * 99.0).astype(np.uint8)
    return {
        "width": int(quant.shape[1]),
        "height": int(freq_bins),
        "freq_max": float(sr / 2.0),
        "db_range": float(db_range),
        "data": quant.reshape(-1).tolist(),
    }


def f0_track(x: np.ndarray, sr: int, bins: int = 220):
    """提取降采样后的 F0 轨迹（未发声处为 None），供前端画基频曲线。"""
    x = np.asarray(x, dtype=np.float64)
    if len(x) < int(sr * 0.06):
        return [None] * bins
    try:
        f0, _, _ = yin_f0(x - float(np.mean(x)), sr, fmin=60.0, fmax=520.0)
        f0 = smooth_f0(f0)
    except Exception:
        return [None] * bins
    edges = np.linspace(0, len(f0), bins + 1).astype(np.int64)
    out = []
    for a, b in zip(edges[:-1], edges[1:]):
        seg = f0[a:b]
        v = seg[seg > 0]
        out.append(round(float(np.median(v)), 1) if len(v) else None)
    return out


def analyze_pair(src: np.ndarray, out: np.ndarray, sr: int) -> dict:
    """一次算齐前端需要的三张图：时域包络、语谱、F0 轨迹。"""
    times = [round((i + 0.5) * (len(src) / sr) / 220.0, 3) for i in range(220)]
    return {
        "waveform": {
            "src": waveform_envelope(src, 640),
            "out": waveform_envelope(out, 640),
        },
        "spectrogram": {
            "src": spectrogram_data(src, sr),
            "out": spectrogram_data(out, sr),
        },
        "f0": {
            "times": times,
            "src": f0_track(src, sr, 220),
            "out": f0_track(out, sr, 220),
        },
    }


# ------------------------------------------------------------------ 结果条目与存储
@dataclass
class ResultEntry:
    id: str
    created_at: float
    last_access: float
    source_name: str
    source_kind: str            # "upload" / "sample"
    mode: str
    sr: int
    auto: bool
    params: dict
    src: np.ndarray
    out: np.ndarray
    info: dict
    elapsed: float
    analysis: dict
    wav_cache: dict = field(default_factory=dict)
    mp3_cache: dict = field(default_factory=dict)
    io_lock: threading.RLock = field(default_factory=threading.RLock)


class ResultStore:
    """进程内有界缓存：TTL + 条数 + 总时长预算，超限时淘汰最旧结果。"""

    def __init__(self, max_items: int | None = None, ttl_s: float | None = None,
                 seconds_budget: float | None = None):
        self.max_items = int(max_items or LIMITS["max_results"])
        self.ttl_s = float(ttl_s or LIMITS["result_ttl_s"])
        self.seconds_budget = float(seconds_budget or LIMITS["memory_seconds_budget"])
        self._items: "OrderedDict[str, ResultEntry]" = OrderedDict()
        self._lock = threading.RLock()

    def _weight(self, e: ResultEntry) -> float:
        return len(e.src) / float(e.sr)

    def _cleanup_locked(self, now: float | None = None):
        now = time.time() if now is None else now
        for rid in [k for k, v in self._items.items() if now - v.last_access > self.ttl_s]:
            self._items.pop(rid, None)

    def add(self, entry: ResultEntry) -> None:
        with self._lock:
            now = time.time()
            self._cleanup_locked(now)
            self._items[entry.id] = entry
            self._items.move_to_end(entry.id)
            while len(self._items) > self.max_items:
                self._items.popitem(last=False)
            total = sum(self._weight(e) for e in self._items.values())
            while total > self.seconds_budget and len(self._items) > 1:
                _, old = self._items.popitem(last=False)
                total -= self._weight(old)

    def get(self, result_id: str) -> ResultEntry:
        with self._lock:
            self._cleanup_locked()
            entry = self._items.get(result_id)
            if entry is None:
                raise ApiError(404, "转换结果不存在或已过期，请重新转换", "result_expired")
            entry.last_access = time.time()
            self._items.move_to_end(result_id)
            return entry

    def __len__(self) -> int:
        with self._lock:
            self._cleanup_locked()
            return len(self._items)


STORE = ResultStore()


# ------------------------------------------------------------------ 转换主流程
def convert_arrays(x: np.ndarray, sr: int, *, mode: str = "m2f",
                   auto: bool = True, pitch_ratio: float | None = None,
                   formant_ratio: float | None = None,
                   tilt: float | None = None, breath: float | None = None,
                   range_gain: float | None = None,
                   engine: str = "world", eq_strength: float = 0.7):
    """统一的参数校验 + 算法调用。返回 (y, info, used_params, elapsed)。"""
    mode = validate_mode(mode)
    engine = validate_engine(engine)
    eq_strength = validate_limits("eq_strength", eq_strength)
    tilt = validate_limits("tilt", tilt)
    breath = validate_limits("breath", breath)
    range_gain = validate_limits("range_gain", range_gain)

    if auto:
        k1 = k2 = None
    else:
        k1 = validate_limits("pitch_ratio", pitch_ratio, required=True)
        k2 = validate_limits("formant_ratio", formant_ratio, required=True)

    t0 = time.perf_counter()
    try:
        y, info = voice.convert(
            x, sr, mode=mode,
            pitch_ratio=k1, formant_ratio=k2,
            tilt=tilt, breath=breath, range_gain=range_gain,
            eq_strength=eq_strength, engine=engine, return_info=True,
        )
    except ValueError as e:
        raise ApiError(422, str(e), "convert_failed")
    except Exception as e:
        raise ApiError(500, f"转换失败：{e}", "convert_failed")
    elapsed = time.perf_counter() - t0
    y = np.asarray(y, dtype=np.float64)
    used = {
        "pitch_ratio": float(info["pitch_ratio"]),
        "formant_ratio": float(info["formant_ratio"]),
        "range_gain": float(info["range_gain"]),
        "tilt": float(info["tilt"]),
        "breath": float(info["breath"]),
        "engine": info["engine"],
    }
    return y, info, used, elapsed


def create_result(x: np.ndarray, sr: int, source_name: str, source_kind: str,
                  *, mode: str = "m2f", auto: bool = True, **kwargs) -> ResultEntry:
    """从已解码的单声道音频生成一条结果并放进缓存。"""
    x = np.asarray(x, dtype=np.float64).reshape(-1)
    check_duration(x, sr)
    y, info, used, elapsed = convert_arrays(x, sr, mode=mode, auto=auto, **kwargs)
    out = np.asarray(y, dtype=np.float64).reshape(-1)
    analysis = analyze_pair(x, out, sr)
    now = time.time()
    entry = ResultEntry(
        id=uuid.uuid4().hex[:16],
        created_at=now,
        last_access=now,
        source_name=source_name,
        source_kind=source_kind,
        mode=mode,
        sr=int(sr),
        auto=bool(auto),
        params=used,
        src=x.astype(np.float32),
        out=out.astype(np.float32),
        info=info,
        elapsed=float(elapsed),
        analysis=analysis,
    )
    STORE.add(entry)
    return entry


# ------------------------------------------------------------------ 音频导出
def encode_wav(x: np.ndarray, sr: int) -> bytes:
    """16-bit PCM WAV（与桌面版保存格式一致）。"""
    pcm = np.rint(np.clip(np.asarray(x, dtype=np.float64), -1.0, 1.0) * 32767.0).astype("<i2")
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(int(sr))
        w.writeframes(pcm.tobytes())
    return buf.getvalue()


def _array_for(entry: ResultEntry, kind: str) -> np.ndarray:
    if kind == "src":
        return entry.src
    if kind == "out":
        return entry.out
    raise ApiError(404, "音频类型只能是 src（原声）或 out（变声）", "bad_audio_kind")


def get_wav(entry: ResultEntry, kind: str) -> bytes:
    _array_for(entry, kind)
    with entry.io_lock:
        cached = entry.wav_cache.get(kind)
        if cached is None:
            cached = encode_wav(_array_for(entry, kind), entry.sr)
            entry.wav_cache[kind] = cached
        return cached


def get_mp3(entry: ResultEntry, kind: str) -> bytes:
    """按需调 ffmpeg 编码 MP3 并缓存；找不到 ffmpeg 时给出可操作提示。"""
    _array_for(entry, kind)
    with entry.io_lock:
        cached = entry.mp3_cache.get(kind)
        if cached is not None:
            return cached
        wav = get_wav(entry, kind)
        TMP_DIR.mkdir(parents=True, exist_ok=True)
        token = uuid.uuid4().hex
        wav_path = TMP_DIR / f"mp3_{token}.wav"
        mp3_path = TMP_DIR / f"mp3_{token}.mp3"
        try:
            wav_path.write_bytes(wav)
            ok = audioio.to_mp3(str(wav_path), str(mp3_path))
            if not ok or not mp3_path.exists():
                exe = audioio._find_ffmpeg()
                if not exe or not os.path.exists(exe):
                    msg = "当前环境找不到可用的 ffmpeg，无法导出 MP3；请先下载 WAV"
                else:
                    msg = "ffmpeg 转码失败，暂时无法导出 MP3；请先下载 WAV"
                raise ApiError(503, msg, "ffmpeg_failed")
            cached = mp3_path.read_bytes()
            entry.mp3_cache[kind] = cached
            return cached
        finally:
            for p in (wav_path, mp3_path):
                try:
                    p.unlink(missing_ok=True)
                except OSError:
                    pass


# ------------------------------------------------------------------ 响应组装
def _safe_stem(name: str) -> str:
    stem = os.path.splitext(os.path.basename(name))[0].strip() or "audio"
    for ch in '\\/:*?"<>|\r\n\t':
        stem = stem.replace(ch, "_")
    return stem[:60]


def build_payload(entry: ResultEntry) -> dict:
    info = entry.info
    a = info["f0_in"]
    b = info["f0_out"]
    dur = len(entry.src) / float(entry.sr)
    mode_meta = MODES[entry.mode]
    base = f"/api/results/{entry.id}"
    stem = _safe_stem(entry.source_name)
    return {
        "ok": True,
        "id": entry.id,
        "source": {
            "name": entry.source_name,
            "kind": entry.source_kind,
            "duration": round(dur, 3),
            "sample_rate": entry.sr,
            "samples": int(len(entry.src)),
            "samples_out": int(len(entry.out)),
        },
        "mode": entry.mode,
        "mode_label": mode_meta["label"],
        "auto": bool(entry.auto),
        "params": {
            "pitch_ratio": round(float(entry.params["pitch_ratio"]), 4),
            "formant_ratio": round(float(entry.params["formant_ratio"]), 4),
            "formant_gamma": round(float(info.get("formant_gamma", 1.0)), 4),
            "range_gain": round(float(entry.params["range_gain"]), 4),
            "tilt": round(float(entry.params["tilt"]), 3),
            "breath": round(float(entry.params["breath"]), 3),
            "engine": entry.params["engine"],
            "eq_strength": round(float(info.get("eq_strength", 0.0)), 3),
        },
        "f0": {
            "in": {
                "median": round(float(a["median"]), 1),
                "p5": round(float(a["p5"]), 1),
                "p95": round(float(a["p95"]), 1),
                "n": int(a["n"]),
            },
            "out": {
                "median": round(float(b["median"]), 1),
                "p5": round(float(b["p5"]), 1),
                "p95": round(float(b["p95"]), 1),
                "n": int(b["n"]),
            },
        },
        "timing": {
            "elapsed": round(float(entry.elapsed), 3),
            "rtf": round(float(entry.elapsed) / max(dur, 1e-6), 3),
        },
        "analysis": entry.analysis,
        "audio": {
            "src_wav": f"{base}/audio/src?format=wav",
            "out_wav": f"{base}/audio/out?format=wav",
            "out_wav_download": f"{base}/audio/out?format=wav&download=1",
            "out_mp3_download": f"{base}/audio/out?format=mp3&download=1",
            "download_stem": f"{stem}_{entry.mode}",
        },
    }


def samples_meta() -> list[dict]:
    return list_samples()
