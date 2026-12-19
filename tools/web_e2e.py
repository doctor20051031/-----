# -*- coding: utf-8 -*-
"""网页版端到端自检：HTTP 接口 + 音频下载 + WebSocket 实时流。

用法：
    python tools/web_e2e.py [base_url]
默认 base_url = http://127.0.0.1:8000
"""
import io
import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
import wave

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "pylibs"))
sys.path.insert(0, ROOT)

BASE = (sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8000").rstrip("/")
FAILED = []


def check(name, cond, extra=""):
    print(("  [PASS] " if cond else "  [FAIL] ") + name + ((" | " + str(extra)) if extra else ""))
    if not cond:
        FAILED.append(name)


def get(path, raw=False):
    req = urllib.request.Request(BASE + path)
    with urllib.request.urlopen(req, timeout=120) as r:
        data = r.read()
        return (r, data) if raw else json.loads(data.decode("utf-8"))


def post_json(path, payload):
    req = urllib.request.Request(
        BASE + path,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=30) as r:
        return r.status, json.loads(r.read().decode("utf-8"))


def post_convert(fields, file_tuple=None):
    boundary = "----wb" + uuid.uuid4().hex
    body = io.BytesIO()

    def w(s):
        body.write(s.encode("utf-8"))

    for k, v in fields.items():
        w("--%s\r\n" % boundary)
        w('Content-Disposition: form-data; name="%s"\r\n\r\n' % k)
        w(str(v) + "\r\n")
    if file_tuple:
        fname, content, ctype = file_tuple
        w("--%s\r\n" % boundary)
        w('Content-Disposition: form-data; name="file"; filename="%s"\r\n' % fname)
        w("Content-Type: %s\r\n\r\n" % ctype)
        body.write(content)
        w("\r\n")
    w("--%s--\r\n" % boundary)
    req = urllib.request.Request(
        BASE + "/api/convert",
        data=body.getvalue(),
        headers={"Content-Type": "multipart/form-data; boundary=" + boundary},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=120) as r:
            return r.status, json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        try:
            return e.code, json.loads(e.read().decode("utf-8"))
        except Exception:
            return e.code, {"raw": "non-json error"}


def wav_info(data):
    with wave.open(io.BytesIO(data), "rb") as w:
        return w.getnchannels(), w.getsampwidth(), w.getframerate(), w.getnframes()


def http_tests():
    print("== HTTP ==")
    r, health_raw = get("/api/health", raw=True)
    health = json.loads(health_raw.decode("utf-8"))
    check("GET /api/health 200", r.status == 200)
    check("health.ok", health.get("ok") is True, health)
    check("world 引擎可用", health.get("engines", {}).get("world") is True)
    check("X-Content-Type-Options", r.headers.get("X-Content-Type-Options") == "nosniff")

    r, html = get("/", raw=True)
    text = html.decode("utf-8", "replace")
    check("GET / 返回页面", r.status == 200 and "转换工作台" in text and "实时麦克风" in text)

    for asset in ("/static/styles.css", "/static/js/app.js", "/static/js/pcm-worklet.js", "/static/favicon.svg"):
        try:
            ra, da = get(asset, raw=True)
            check("静态资源 " + asset, ra.status == 200 and len(da) > 100, len(da))
        except Exception as e:
            check("静态资源 " + asset, False, e)

    meta = get("/api/meta")
    check("meta.modes 两项", [m["id"] for m in meta.get("modes", [])] == ["m2f", "f2m"])
    samples = meta.get("samples", [])
    check("meta.samples 非空", len(samples) > 0, len(samples))
    sample = samples[0]
    sid = sample["id"]
    print("  使用示例：", sid, sample.get("name"))

    # 1) 自动匹配转换示例
    st, data = post_convert({"sample": sid, "mode": "m2f", "auto": "true"})
    check("示例自动转换 200", st == 200, data if st != 200 else "")
    payload = data.get("data", data) if isinstance(data, dict) else {}
    if "id" in payload:
        res = payload
    else:
        res = data
    rid = res.get("id") or res.get("result_id")
    check("返回 result id", bool(rid), list(res.keys())[:12])
    f0 = res.get("f0", {})
    check("F0 转为女声区间", f0.get("out", {}).get("median") and 150 <= f0["out"]["median"] <= 280, f0.get("out"))
    params = res.get("params", {})
    check("自动 k1 生效 (~1.3)", 1.0 < (params.get("pitch_ratio") or 0) < 1.8, params.get("pitch_ratio"))
    check("含分析数据", "analysis" in res and "spectrogram" in res["analysis"])

    # 2) 下载 WAV / MP3
    if rid:
        r, wav = get("/api/results/%s/audio/out?format=wav" % rid, raw=True)
        ch, sw, sr, n = wav_info(wav)
        check("下载输出 WAV", r.status == 200 and sr == 24000 and n > 2400, (ch, sw, sr, n))
        r, mp3 = get("/api/results/%s/audio/out?format=mp3&download=1" % rid, raw=True)
        check("下载输出 MP3", r.status == 200 and len(mp3) > 2000 and b"ID3" in mp3[:10] or mp3[:2] == b"\xff\xfb", len(mp3))
        cd = r.headers.get("Content-Disposition", "")
        check("download=1 带 attachment", "attachment" in cd, cd)
        r, srcwav = get("/api/results/%s/audio/src?format=wav" % rid, raw=True)
        check("下载原声 WAV", r.status == 200 and len(srcwav) > 2000, len(srcwav))

    # 3) 文件上传 + 手动参数（f2m）
    with open(os.path.join(ROOT, "audio", "raw", sid if sid.endswith(".wav") else sid + ".wav"), "rb") as fp:
        raw = fp.read()
    st, data = post_convert(
        {"mode": "f2m", "auto": "false", "pitch_ratio": "0.62", "formant_ratio": "0.9", "engine": "world"},
        ("测试 男声.wav", raw, "audio/wav"),
    )
    body = data.get("data", data) if isinstance(data, dict) else {}
    check("文件上传转换 200", st == 200, data.get("detail") if st != 200 else "")
    rid2 = body.get("id") or body.get("result_id")
    check("手动参数生效 k1=0.62", abs(float(body.get("params", {}).get("pitch_ratio") or 0) - 0.62) < 1e-6, body.get("params"))

    # 4) WSOLA 对照
    st, data = post_convert({"sample": sid, "mode": "m2f", "auto": "true", "engine": "wsola"})
    body = data.get("data", data) if isinstance(data, dict) else {}
    check("WSOLA 对照转换 200", st == 200 and body.get("params", {}).get("engine") in ("wsola", "world", None),
          body.get("params"))

    # 5) 错误处理
    st, data = post_convert({"sample": "../gui.py", "mode": "m2f", "auto": "true"})
    check("路径穿越样本被拒绝", st in (400, 404, 422), (st, data.get("detail")))
    st, data = post_convert({"sample": "不存在", "mode": "m2f", "auto": "true"})
    check("不存在样本返回 404/400", st in (400, 404, 422), st)
    st, data = post_convert({"sample": sid, "mode": "xx", "auto": "true"})
    check("非法模式被拒绝", st in (400, 422), st)
    st, data = post_convert({"sample": sid, "mode": "m2f", "auto": "false", "pitch_ratio": "9.9", "formant_ratio": "1.0"})
    check("越界 k1 被拒绝", st in (400, 422), st)
    st, data = post_convert({"mode": "m2f", "auto": "true"}, ("a.txt", b"hello", "text/plain"))
    check("非音频文件被拒绝", st in (400, 415, 422), st)
    st, data = post_convert({"mode": "m2f", "auto": "true"}, ("empty.wav", b"", "audio/wav"))
    check("空文件被拒绝", st in (400, 415, 422), st)

    # 6) 不存在的缓存
    try:
        get("/api/results/nope/audio/out?format=wav", raw=True)
        check("未知结果返回 404", False)
    except urllib.error.HTTPError as e:
        check("未知结果返回 404", e.code == 404, e.code)
    check("meta 200", get("/api/meta").get("ok") is True)


def ws_tests():
    print("== WebSocket 实时流 ==")
    try:
        from websockets.sync.client import connect
    except Exception as e:  # pragma: no cover
        check("导入 websockets", False, e)
        return
    ws_url = BASE.replace("http://", "ws://").replace("https://", "wss://") + "/ws/realtime"
    import numpy as np

    sr = 48000
    t = np.arange(sr * 3) / sr
    # 3 秒 150Hz 谐波叠加，模拟男声
    sig = 0.3 * np.sin(2 * np.pi * 150 * t) + 0.15 * np.sin(2 * np.pi * 450 * t) + 0.08 * np.sin(2 * np.pi * 750 * t)
    pcm = (sig * 32767).astype("<i2").tobytes()
    frame = 1920 * 2  # 40 ms 输入帧

    with connect(ws_url, max_size=None, open_timeout=10) as ws:
        ws.send(json.dumps({"type": "start", "sample_rate": sr, "mode": "m2f", "pitch_ratio": 1.5, "formant_ratio": 1.1,
                            "denoise": True, "dyn_f0": True, "engine": "world"}))
        ready = None
        t0 = time.time()
        while time.time() - t0 < 15:
            msg = json.loads(ws.recv(timeout=10))
            if msg.get("type") == "ready":
                ready = msg
                break
            if msg.get("type") == "error":
                check("start 返回 ready", False, msg)
                break
        check("收到 ready", bool(ready), ready.get("data") if ready else None)
        out_bytes = 0
        out_frames = 0
        got_bin = 0
        stats = None
        # 发送 3 秒音频
        total = 0
        deadline = time.time() + 20
        for off in range(0, len(pcm), frame):
            ws.send(pcm[off:off + frame])
            total += len(pcm[off:off + frame])
            # 读取当前已到达的消息
            while True:
                try:
                    m = ws.recv(timeout=0.002)
                except TimeoutError:
                    break
                if isinstance(m, bytes):
                    got_bin += 1
                    out_bytes += len(m)
                else:
                    j = json.loads(m)
                    if j.get("type") == "error":
                        check("实时处理无错误", False, j)
                    if j.get("type") == "stats":
                        stats = j
            if time.time() > deadline:
                break
        # 等待尾部输出
        t_end = time.time() + 2.5
        while time.time() < t_end:
            try:
                m = ws.recv(timeout=0.05)
            except TimeoutError:
                continue
            if isinstance(m, bytes):
                got_bin += 1
                out_bytes += len(m)
            else:
                j = json.loads(m)
                if j.get("type") == "stats":
                    stats = j
        print("  输入 %.2fs，输出 %.2fs（%d 个二进制块）" % (total / 2 / sr, out_bytes / 2 / sr, got_bin))
        check("实时输出非空", out_bytes > sr * 2 * 2.2, out_bytes)
        # 末尾未凑满下一个 150ms 帧移的尾部会留在引擎里，因此输出总长 ≈ 输入 - 0.15s
        check("流式输出长度合理（尾部差 0.1–0.5s）", 0.10 <= (total - out_bytes) / (2 * sr) <= 0.5,
              round((total - out_bytes) / (2 * sr), 3))

        # 运行中修改配置（与前端 config 消息字段一致）
        ws.send(json.dumps({"type": "config", "mode": "f2m", "pitch_ratio": 0.7, "formant_ratio": 0.9, "denoise": False}))
        ack = None
        t1 = time.time()
        while time.time() - t1 < 3:
            m = ws.recv(timeout=1)
            if isinstance(m, str):
                j = json.loads(m)
                if j.get("type") == "config":
                    ack = j
                    break
        check("config 运行中生效", bool(ack) and ack.get("pitch_ratio") == 0.7 and ack.get("mode") == "f2m"
              and ack.get("denoise") is False, ack)

        # ping/pong
        ws.send(json.dumps({"type": "ping"}))
        pong = False
        t1 = time.time()
        while time.time() - t1 < 2:
            try:
                m = ws.recv(timeout=0.5)
            except TimeoutError:
                continue
            if isinstance(m, str) and json.loads(m).get("type") == "pong":
                pong = True
                break
        check("ping -> pong", pong)

        ws.send(json.dumps({"type": "stop"}))
        stopped = False
        t1 = time.time()
        while time.time() - t1 < 2:
            try:
                m = ws.recv(timeout=0.5)
            except Exception:
                break
            if isinstance(m, str) and json.loads(m).get("type") == "stopped":
                stopped = True
                break
        check("stop -> stopped", stopped)

    # 非法 start 应返回 error 而不是崩溃
    with connect(ws_url, max_size=None, open_timeout=10) as ws:
        ws.send(json.dumps({"type": "start", "sample_rate": 1000, "mode": "m2f"}))
        err = None
        try:
            m = ws.recv(timeout=5)
            err = json.loads(m)
        except Exception as e:
            err = {"exc": str(e)}
        check("非法采样率返回 error", err.get("type") == "error", err)


if __name__ == "__main__":
    print("目标服务：", BASE)
    http_tests()
    ws_tests()
    print("\n结果：", "全部通过" if not FAILED else ("失败 %d 项: %s" % (len(FAILED), FAILED)))
    sys.exit(1 if FAILED else 0)
