# -*- coding: utf-8 -*-
"""网页版后端的常量：模式预设、参数范围、示例音频目录。"""
import os
import wave
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
STATIC_DIR = Path(__file__).resolve().parent / "static"
AUDIO_RAW_DIR = BASE_DIR / "audio" / "raw"
TMP_DIR = BASE_DIR / "_tmp" / "web"

SR = 24000               # 与桌面版一致：保住 4–12 kHz 清辅音
APP_VERSION = "1.1.0-web"

# 与 gui.py / voice.py 保持一致的默认值与滑块范围（桌面版 k1: .40–2.20, k2: .70–1.40）
MODES = {
    "m2f": {
        "label": "男声 → 女声",
        "short": "男 → 女",
        "pitch_ratio": 1.75,
        "formant_ratio": 1.13,
        "range_gain": 1.25,
        "target_f0": 195.0,
        "hint": "声带变短：音高约 ×1.75；声道变短：共振峰约 ×1.13",
    },
    "f2m": {
        "label": "女声 → 男声",
        "short": "女 → 男",
        "pitch_ratio": 0.57,
        "formant_ratio": 0.88,
        "range_gain": 0.85,
        "target_f0": 120.0,
        "hint": "声带变长：音高约 ×0.57；声道变长：共振峰约 ×0.88",
    },
}

LIMITS = {
    "pitch_ratio": {"min": 0.40, "max": 2.20, "step": 0.01},
    "formant_ratio": {"min": 0.70, "max": 1.40, "step": 0.01},
    "tilt": {"min": -6.0, "max": 6.0, "step": 0.5},
    "breath": {"min": -0.5, "max": 0.8, "step": 0.05},
    "range_gain": {"min": 0.5, "max": 2.0, "step": 0.05},
    "eq_strength": {"min": 0.0, "max": 1.0, "step": 0.05},
    "upload_mb": 40,
    "max_upload_bytes": 40 * 1024 * 1024,
    "min_duration_s": 0.3,
    "max_duration_s": 120.0,
    "max_results": 16,
    "result_ttl_s": 3600,
    "memory_seconds_budget": 600.0,
}

ALLOWED_EXTENSIONS = {".wav", ".mp3", ".flac", ".ogg", ".m4a", ".aac", ".opus", ".webm"}

# 预置示例：每类挑一句作为「推荐示例」，其余仍可通过 API 使用
SAMPLE_FEATURED = ("男声甲_s2", "男声乙_s2", "女声甲_s2", "女声乙_s2")

REALTIME = {
    "default_sample_rate": 48000,
    "min_sample_rate": 8000,
    "max_sample_rate": 96000,
    "chunk_ms": 300,
    "hop_ms": 150,
    "output_buffer_ms": 60,
    "max_frame_bytes": 1024 * 1024,
    "binary_format": "pcm_s16le",
}


def _wav_duration(path: Path):
    try:
        with wave.open(str(path), "rb") as w:
            return round(w.getnframes() / float(w.getframerate()), 2)
    except Exception:
        return None


def _sample_label(stem: str) -> str:
    """男声甲_s2 → 男声甲 · 第 2 句。"""
    parts = stem.split("_")
    if len(parts) == 2 and parts[1].startswith("s") and parts[1][1:].isdigit():
        return f"{parts[0]} · 第 {parts[1][1:]} 句"
    return stem


def list_samples() -> list[dict]:
    """扫描 audio/raw 下的示例 wav；文件按推荐在前、其余在后排序。"""
    if not AUDIO_RAW_DIR.is_dir():
        return []
    files = sorted(AUDIO_RAW_DIR.glob("*.wav"), key=lambda p: p.name)
    by_stem = {p.stem: p for p in files}
    order = [s for s in SAMPLE_FEATURED if s in by_stem] + [
        p.stem for p in files if p.stem not in SAMPLE_FEATURED
    ]
    out = []
    for stem in order:
        path = by_stem[stem]
        suggested = "f2m" if "女" in stem else "m2f"
        out.append({
            "id": stem,
            "name": path.name,
            "label": _sample_label(stem),
            "suggested_mode": suggested,
            "featured": stem in SAMPLE_FEATURED,
            "duration": _wav_duration(path),
        })
    return out


def get_sample(sample_id: str) -> Path | None:
    """按 id 查示例文件；只返回目录内真实存在的 wav，杜绝路径穿越。"""
    for s in list_samples():
        if s["id"] == sample_id:
            p = (AUDIO_RAW_DIR / s["name"]).resolve()
            try:
                p.relative_to(AUDIO_RAW_DIR.resolve())
            except ValueError:
                return None
            return p if p.is_file() else None
    return None
