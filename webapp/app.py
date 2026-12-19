# -*- coding: utf-8 -*-
"""FastAPI 应用：页面托管、文件转换接口、结果音频下载、WebSocket 实时变声。"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import time
from contextlib import asynccontextmanager
from urllib.parse import quote

import numpy as np
from fastapi import FastAPI, File, Form, Query, UploadFile, WebSocket, WebSocketDisconnect
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles

from . import __version__
from .config import (
    APP_VERSION,
    LIMITS,
    MODES,
    REALTIME,
    SR,
    STATIC_DIR,
    list_samples,
)
from .service import (
    STORE,
    ApiError,
    build_payload,
    create_result,
    get_mp3,
    get_wav,
    load_sample_audio,
    load_upload_bytes,
    samples_meta,
)
from .stream import RealtimeSession

logger = logging.getLogger("webapp")
if not logger.handlers:
    logging.basicConfig(level=logging.INFO, format="[%(asctime)s] %(levelname)s %(name)s: %(message)s")


# ------------------------------------------------------------------ 预热
def _warm_up() -> None:
    """启动时预热 scipy 滤波核 / WORLD / 音色映射，避免第一次转换卡 2–3 秒。"""
    t0 = time.perf_counter()
    try:
        import voice

        n = SR // 3
        tt = np.arange(n, dtype=np.float64) / SR
        dummy = sum(np.sin(2.0 * np.pi * 130.0 * k * tt) / k for k in range(1, 9))
        dummy = (0.2 * dummy / np.max(np.abs(dummy))).astype(np.float64)
        voice.convert(dummy, SR, "m2f", 1.75, 1.13, return_info=True)
        # 实时引擎第一次 prepare_stream 会初始化 FrontEnd + WORLD，单独预热一次
        from realtime import Engine
        eng = Engine(sr=48000, mode="m2f", denoise=True, engine="world")
        eng.prepare_stream()
        logger.info("算法与实时引擎预热完成 %.2fs", time.perf_counter() - t0)
    except Exception as e:  # pragma: no cover - 预热失败不影响接口，首次调用再重试
        logger.warning("算法预热失败（不影响使用）：%s", e)


@asynccontextmanager
async def lifespan(app: FastAPI):
    await asyncio.to_thread(_warm_up)
    yield


def create_app() -> FastAPI:
    app = FastAPI(
        title="男女声互转 · 网页版 API",
        description=(
            "基于 WORLD 声码器 / WSOLA 的男声女声互转服务，复用桌面版同一条算法链路。\n\n"
            "- 文件转换：`POST /api/convert`（multipart：上传文件或指定示例音频）\n"
            "- 结果音频：`GET /api/results/{id}/audio/{src|out}?format=wav|mp3`\n"
            "- 实时变声：`WS /ws/realtime`（JSON 握手 + 二进制 pcm_s16le 帧）"
        ),
        version=APP_VERSION,
        lifespan=lifespan,
    )

    # ---------------------------------------------------------------- 通用响应头与错误
    @app.middleware("http")
    async def _common_headers(request, call_next):
        resp = await call_next(request)
        resp.headers.setdefault("X-Content-Type-Options", "nosniff")
        resp.headers.setdefault("Referrer-Policy", "no-referrer")
        if request.url.path.startswith("/api/"):
            resp.headers.setdefault("Cache-Control", "no-store")
        return resp

    def _error(status: int, code: str, message: str) -> JSONResponse:
        return JSONResponse(status_code=status, content={
            "ok": False, "error": {"code": code, "message": message},
        })

    @app.exception_handler(ApiError)
    async def _api_error_handler(request, exc: ApiError):
        return _error(exc.status_code, exc.code, exc.message)

    @app.exception_handler(RequestValidationError)
    async def _validation_handler(request, exc: RequestValidationError):
        errs = exc.errors() or []
        first = errs[0] if errs else {}
        loc = ".".join(str(x) for x in first.get("loc", []) if x not in ("body", "query", "path"))
        msg = first.get("msg", "参数不合法")
        text = f"请求参数不合法：{loc} {msg}".strip() if loc else f"请求参数不合法：{msg}"
        return _error(422, "validation_error", text)

    @app.exception_handler(Exception)
    async def _unhandled_handler(request, exc: Exception):
        logger.exception("未处理的异常：%s %s", request.method, request.url.path)
        return _error(500, "internal_error", "服务器内部错误，请查看后端日志")

    # ---------------------------------------------------------------- 页面与静态资源
    if STATIC_DIR.is_dir():
        app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")

    @app.get("/", include_in_schema=False)
    async def index():
        return FileResponse(str(STATIC_DIR / "index.html"), media_type="text/html; charset=utf-8")

    @app.get("/favicon.ico", include_in_schema=False)
    async def favicon():
        icon = STATIC_DIR / "favicon.svg"
        if icon.is_file():
            return FileResponse(str(icon), media_type="image/svg+xml")
        return Response(status_code=204)

    # ---------------------------------------------------------------- 元数据与健康检查
    @app.get("/api/health", summary="健康检查")
    async def health():
        try:
            from world_vc import available as world_available
            world_ok_ = bool(world_available())
        except Exception:
            world_ok_ = False
        ffmpeg_path = None
        try:
            import audioio
            exe = audioio._find_ffmpeg()
            ffmpeg_path = exe if exe and os.path.exists(exe) else None
        except Exception:
            pass
        return {
            "ok": True,
            "status": "ok",
            "version": APP_VERSION,
            "sr": SR,
            "engines": {"world": world_ok_, "wsola": True},
            "ffmpeg": bool(ffmpeg_path),
            "cached_results": len(STORE),
        }

    @app.get("/api/meta", summary="模式预设、参数范围、示例列表与实时参数")
    async def meta():
        try:
            from world_vc import available as world_available
            world_ok_ = bool(world_available())
        except Exception:
            world_ok_ = False
        engines = [
            {"id": "world", "label": "WORLD 声码器（推荐）", "available": world_ok_,
             "hint": "显式分解 F0 / 谱包络 / 非周期成分，共振峰真正搬移，干净"},
            {"id": "wsola", "label": "WSOLA 对照链路", "available": True,
             "hint": "纯时域拼接，速度快、金属味更重，作为对照"},
        ]
        return {
            "ok": True,
            "version": APP_VERSION,
            "modes": [{"id": k, **v} for k, v in MODES.items()],
            "limits": LIMITS,
            "engines": engines,
            "defaults": {
                "engine": "world",
                "tilt": 0.0,
                "breath": 0.0,
                "range_gain": None,
                "eq_strength": 0.7,
            },
            "samples": samples_meta(),
            "realtime": {k: v for k, v in REALTIME.items() if k != "max_frame_bytes"},
        }

    @app.get("/api/samples", summary="示例音频列表")
    async def samples():
        return {"ok": True, "samples": list_samples()}

    # ---------------------------------------------------------------- 文件 / 示例转换
    @app.post("/api/convert", summary="上传音频或指定示例并转换")
    async def convert(
        file: UploadFile | None = File(default=None, description="wav/mp3/flac/ogg/m4a 音频"),
        sample: str | None = Form(default=None, description="示例 id（与 file 二选一）"),
        mode: str = Form(default="m2f", description="m2f 男→女 / f2m 女→男"),
        auto: bool = Form(default=True, description="自动按说话人音高中位数匹配 k1"),
        pitch_ratio: float | None = Form(default=None, description="音高比 k1；auto=false 时必填"),
        formant_ratio: float | None = Form(default=None, description="共振峰比 k2；auto=false 时必填"),
        tilt: float | None = Form(default=None, description="亮度 dB/oct，默认 0"),
        breath: float | None = Form(default=None, description="气声量，默认 0"),
        range_gain: float | None = Form(default=None, description="语调起伏增益，默认按模式"),
        engine: str = Form(default="world", description="world / wsola"),
        eq_strength: float = Form(default=0.7, description="目标音色对齐强度 0–1"),
    ):
        if file is not None and file.filename:
            content = await file.read(LIMITS["max_upload_bytes"] + 1)
            x, sr, name = await asyncio.to_thread(
                load_upload_bytes, file.filename, content
            )
            kind = "upload"
        elif sample:
            x, sr, name = await asyncio.to_thread(load_sample_audio, sample)
            kind = "sample"
        else:
            raise ApiError(400, "请上传一个音频文件，或指定一个示例音频", "no_audio")

        entry = await asyncio.to_thread(
            create_result, x, sr, name, kind,
            mode=mode, auto=auto, pitch_ratio=pitch_ratio,
            formant_ratio=formant_ratio, tilt=tilt, breath=breath,
            range_gain=range_gain, engine=engine, eq_strength=eq_strength,
        )
        payload = build_payload(entry)
        logger.info(
            "convert id=%s src=%s mode=%s dur=%.2fs cost=%.2fs ratios=(%.2f,%.2f) engine=%s",
            entry.id, name, entry.mode, len(entry.src) / entry.sr,
            entry.elapsed, entry.info["pitch_ratio"], entry.info["formant_ratio"],
            entry.info.get("engine"),
        )
        return payload

    @app.get("/api/results/{result_id}/audio/{kind}", summary="试听或下载结果音频")
    async def result_audio(
        result_id: str,
        kind: str,
        fmt: str = Query(default="wav", alias="format", pattern="^(wav|mp3)$"),
        download: bool = Query(default=False),
    ):
        entry = STORE.get(result_id)
        if kind not in ("src", "out"):
            raise ApiError(404, "音频类型只能是 src（原声）或 out（变声）", "bad_audio_kind")

        if fmt == "mp3":
            data = await asyncio.to_thread(get_mp3, entry, kind)
            media_type = "audio/mpeg"
        else:
            data = await asyncio.to_thread(get_wav, entry, kind)
            media_type = "audio/wav"

        headers = {"Cache-Control": "private, max-age=3600"}
        if download:
            stem = os.path.splitext(os.path.basename(entry.source_name))[0] or "audio"
            for ch in '\\/:*?"<>|\r\n\t':
                stem = stem.replace(ch, "_")
            tag = "原声" if kind == "src" else entry.mode
            fname = f"{stem[:50]}_{tag}.{fmt}"
            ascii_fallback = f"voice_{kind}_{entry.mode}.{fmt}"
            headers["Content-Disposition"] = (
                f"attachment; filename=\"{ascii_fallback}\"; "
                f"filename*=UTF-8''{quote(fname)}"
            )
        else:
            headers["Content-Disposition"] = "inline"
        return Response(content=data, media_type=media_type, headers=headers)

    # ---------------------------------------------------------------- 实时变声 WebSocket
    @app.websocket("/ws/realtime")
    async def realtime_ws(ws: WebSocket):
        await ws.accept()
        session: RealtimeSession | None = None
        last_stats = 0.0
        stats_interval = 0.8

        async def send_error(code: str, message: str):
            try:
                await ws.send_json({"type": "error", "code": code, "message": message})
            except Exception:
                pass

        try:
            while True:
                msg = await ws.receive()
                mtype = msg.get("type")
                if mtype == "websocket.disconnect":
                    break
                text = msg.get("text")
                data = msg.get("bytes")

                if text is not None:
                    try:
                        payload = json.loads(text)
                    except Exception:
                        await send_error("bad_json", "控制消息不是合法 JSON")
                        continue
                    if not isinstance(payload, dict):
                        await send_error("bad_json", "控制消息必须是 JSON 对象")
                        continue
                    action = payload.get("type")

                    if action == "ping":
                        await ws.send_json({"type": "pong", "t": payload.get("t"),
                                            "server_time": time.time()})
                    elif action == "start":
                        try:
                            session = await asyncio.to_thread(RealtimeSession, payload)
                        except ApiError as e:
                            session = None
                            await send_error(e.code, e.message)
                            continue
                        except Exception as e:
                            session = None
                            logger.exception("创建实时会话失败")
                            await send_error("start_failed", f"无法启动实时处理：{e}")
                            continue
                        d = session.describe()
                        await ws.send_json({
                            "type": "ready",
                            **d,
                            "binary_format": REALTIME["binary_format"],
                            "output_buffer_ms": REALTIME["output_buffer_ms"],
                        })
                        logger.info(
                            "realtime start session=%s sr=%s mode=%s k=(%.2f,%.2f) engine=%s",
                            d["session_id"], d["sample_rate"], d["mode"],
                            d["pitch_ratio"], d["formant_ratio"], d["engine_effective"],
                        )
                        last_stats = time.monotonic()
                    elif action == "config":
                        if session is None:
                            await send_error("not_started", "还没开始实时会话，请先发送 start")
                            continue
                        try:
                            d = await asyncio.to_thread(session.update, payload)
                        except ApiError as e:
                            await send_error(e.code, e.message)
                            continue
                        await ws.send_json({"type": "config", **d})
                    elif action == "stop":
                        session = None
                        await ws.send_json({"type": "stopped"})
                        break
                    else:
                        await send_error("unknown_action", f"未知控制消息：{action!r}")

                elif data is not None:
                    if session is None:
                        await send_error("not_started", "还没开始实时会话，请先发送 start")
                        continue
                    try:
                        frames = await asyncio.to_thread(session.feed, data)
                    except ApiError as e:
                        await send_error(e.code, e.message)
                        continue
                    except Exception as e:
                        logger.exception("实时处理异常")
                        await send_error("processing_failed", f"实时处理失败：{e}")
                        continue
                    for fr in frames:
                        await ws.send_bytes(fr)
                    now = time.monotonic()
                    if now - last_stats >= stats_interval:
                        last_stats = now
                        await ws.send_json({"type": "stats", **session.stats()})
        except WebSocketDisconnect:
            pass
        except Exception:
            logger.exception("WebSocket 会话异常")
            await send_error("internal_error", "实时会话异常中断")
        finally:
            try:
                await ws.close()
            except Exception:
                pass

    return app


app = create_app()
