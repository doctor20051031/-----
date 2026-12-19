# -*- coding: utf-8 -*-
"""网页版实时变声会话：把浏览器 WebSocket 送来的 PCM 接进现有实时引擎。

数据格式（与前端 static/js 保持一致）：
    浏览器 → 后端   二进制帧 = 单声道 PCM，16-bit 小端有符号（pcm_s16le）
    后端 → 浏览器   二进制帧 = 同一采样率、同样的 pcm_s16le 变声结果
    文本帧（JSON）  start / config / stop / ping  →  ready / config / stopped / error / stats

采样率跟着浏览器 AudioContext 走（通常 48 kHz 或 44.1 kHz），内部仍由
realtime.Engine 重采样到 24 kHz 处理，再回到原采样率输出。算法延迟约
0.30 s（分析块）+ 输出缓冲 ≈ 0.36 s，实际端到端还会加声卡与网络缓冲。
"""
from __future__ import annotations

import time
import uuid

import numpy as np

import realtime
from realtime import Engine, world_ok
from .config import LIMITS, MODES, REALTIME
from .service import ApiError, validate_engine, validate_limits, validate_mode


def _as_bool(value, default=False) -> bool:
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return bool(value)
    if isinstance(value, str):
        v = value.strip().lower()
        if v in ("1", "true", "yes", "on"):
            return True
        if v in ("0", "false", "no", "off", ""):
            return False
    return bool(value)


class RealtimeSession:
    """一条 WebSocket 连接对应一个会话；同一时刻只应由一个线程调用 feed()。"""

    def __init__(self, cfg: dict):
        if not isinstance(cfg, dict):
            raise ApiError(400, "start 配置必须是 JSON 对象", "bad_config")
        sr_raw = cfg.get("sample_rate", REALTIME["default_sample_rate"])
        try:
            sr = int(round(float(sr_raw)))
        except (TypeError, ValueError):
            raise ApiError(400, "sample_rate 必须是数字", "bad_config")
        if not (REALTIME["min_sample_rate"] <= sr <= REALTIME["max_sample_rate"]):
            raise ApiError(
                400,
                f"sample_rate 需在 {REALTIME['min_sample_rate']}–{REALTIME['max_sample_rate']} Hz 之间",
                "bad_config",
            )

        self.session_id = uuid.uuid4().hex[:12]
        self.sr = sr
        self.mode = validate_mode(cfg.get("mode", "m2f"))
        self.engine_name = validate_engine(cfg.get("engine", "world"))
        self.denoise = _as_bool(cfg.get("denoise", True), True)
        self.dyn_f0 = _as_bool(cfg.get("dyn_f0", True), True)
        preset = MODES[self.mode]
        self.k1 = validate_limits(
            "pitch_ratio",
            cfg.get("pitch_ratio") if cfg.get("pitch_ratio") is not None else preset["pitch_ratio"],
        )
        self.k2 = validate_limits(
            "formant_ratio",
            cfg.get("formant_ratio") if cfg.get("formant_ratio") is not None else preset["formant_ratio"],
        )

        # Engine 构造时按实时模式默认值给 k1/k2，这里覆盖成网页端的明确取值
        self.engine = Engine(
            sr=self.sr, mode=self.mode, denoise=self.denoise,
            dyn_f0=self.dyn_f0, engine=self.engine_name,
        )
        self.engine.k1 = float(self.k1)
        self.engine.k2 = float(self.k2)
        self.engine.prepare_stream()

        self.samples_in = 0
        self.samples_out = 0
        self.blocks = 0
        self.created_at = time.time()

    # ------------------------------------------------------------ 配置
    def describe(self) -> dict:
        world_avail = world_ok()
        return {
            "session_id": self.session_id,
            "mode": self.mode,
            "mode_label": MODES[self.mode]["label"],
            "pitch_ratio": round(float(self.k1), 4),
            "formant_ratio": round(float(self.k2), 4),
            "k_eff": round(float(getattr(self.engine, "_k_eff", self.k1)), 4),
            "denoise": bool(self.denoise),
            "engine": self.engine_name,
            "engine_effective": "world" if (self.engine_name == "world" and world_avail) else "wsola",
            "dyn_f0": bool(self.dyn_f0),
            "sample_rate": self.sr,
            "chunk_ms": round(1000.0 * self.engine.chunk / self.sr, 1),
            "hop_ms": round(1000.0 * self.engine.hop / self.sr, 1),
            "latency_ms": round(1000.0 * self.engine.chunk / self.sr, 1),
        }

    def update(self, cfg: dict) -> dict:
        if not isinstance(cfg, dict):
            raise ApiError(400, "config 必须是 JSON 对象", "bad_config")
        mode = validate_mode(cfg.get("mode", self.mode))
        if mode != self.mode:
            self.mode = mode
            self.k1 = float(MODES[mode]["pitch_ratio"])
            self.k2 = float(MODES[mode]["formant_ratio"])
        if cfg.get("pitch_ratio") is not None:
            self.k1 = float(validate_limits("pitch_ratio", cfg["pitch_ratio"]))
        if cfg.get("formant_ratio") is not None:
            self.k2 = float(validate_limits("formant_ratio", cfg["formant_ratio"]))
        if cfg.get("engine") is not None:
            self.engine_name = validate_engine(cfg["engine"])
            self.engine.engine = self.engine_name
        if cfg.get("denoise") is not None:
            on = _as_bool(cfg["denoise"], self.denoise)
            if on != self.denoise:
                self.denoise = on
                self.engine.set_denoise(on)
        if cfg.get("dyn_f0") is not None:
            self.dyn_f0 = _as_bool(cfg["dyn_f0"], self.dyn_f0)
            self.engine.dyn_f0 = self.dyn_f0
        self.engine.k1 = float(self.k1)
        self.engine.k2 = float(self.k2)
        return self.describe()

    # ------------------------------------------------------------ 流处理
    def feed(self, data: bytes) -> list[bytes]:
        """喂入一段 pcm_s16le 字节；返回这段输入触发的所有输出块（可能为空）。"""
        if not isinstance(data, (bytes, bytearray, memoryview)):
            raise ApiError(400, "只接受二进制 PCM 帧", "bad_frame")
        if len(data) == 0:
            return []
        if len(data) > REALTIME["max_frame_bytes"]:
            raise ApiError(413, "单帧 PCM 过大", "frame_too_large")
        if len(data) % 2 != 0:
            raise ApiError(400, "PCM 帧长度必须是 2 字节（16-bit）的整数倍", "bad_frame")

        pcm = np.frombuffer(data, dtype="<i2").astype(np.float64) / 32768.0
        self.samples_in += int(len(pcm))
        outs = self.engine.feed(pcm)
        self.blocks += len(outs)
        frames: list[bytes] = []
        for y in outs:
            # 引擎输出经过限幅器，仍再夹一次防止极端情况下溢出
            pcm16 = np.rint(np.clip(y, -1.0, 1.0) * 32767.0).astype("<i2")
            self.samples_out += int(len(pcm16))
            frames.append(pcm16.tobytes())
        return frames

    # ------------------------------------------------------------ 统计
    def stats(self) -> dict:
        d = self.describe()
        d.update({
            "samples_in": self.samples_in,
            "samples_out": self.samples_out,
            "input_seconds": round(self.samples_in / float(self.sr), 3),
            "output_seconds": round(self.samples_out / float(self.sr), 3),
            "blocks": self.blocks,
            "errors": int(getattr(self.engine, "errors", 0)),
        })
        return d
