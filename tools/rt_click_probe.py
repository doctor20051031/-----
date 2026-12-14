# -*- coding: utf-8 -*-
"""离线复刻实时链路，找「偶尔的毛刺」。

做法：把一段干净录音按 1024 样点一包喂进 Engine.in_q，跑真实的 _worker，
把 out_q 拼起来。不开声卡，所以结果可重复。

然后测两类毛刺：
  click    孤立的大跳变（比邻域典型斜率大很多倍）
  boundary 每个 0.15 s 块接缝处的跳变，和正常位置比
"""
import os
import sys
import threading
import time

import numpy as np

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, "pylibs"))
sys.path.insert(0, os.path.join(HERE, "src"))

import audioio  # noqa: E402
import realtime  # noqa: E402


def run_engine(x, sr, mode="m2f", denoise=True):
    eng = realtime.Engine(sr=sr, mode=mode, denoise=denoise)
    eng._process(np.zeros(eng.chunk, dtype=np.float32))     # 预热（照 start 的做法）
    eng.running = True
    eng._thread = None
    pkt = 1024
    for i in range(0, len(x), pkt):
        eng.in_q.put(x[i:i + pkt].copy())
    t = threading.Thread(target=eng._worker, daemon=True)
    t.start()
    deadline = time.time() + 60
    while time.time() < deadline:
        if eng.in_q.empty() and eng._acc.size < eng.chunk and \
                abs(eng._acc.size) < eng.chunk:
            time.sleep(0.4)
            if eng.in_q.empty() and eng._acc.size < eng.chunk:
                break
        time.sleep(0.05)
    eng.running = False
    t.join(timeout=5)
    out = []
    while True:
        try:
            out.append(eng.out_q.get_nowait())
        except Exception:
            break
    y = np.concatenate(out) if out else np.zeros(0)
    return y, eng


def clicks(y, sr, win_ms=20.0, ratio=15.0, floor=0.01):
    """孤立大跳变计数。"""
    d = np.abs(np.diff(y))
    w = max(3, int(sr * win_ms / 1000.0))
    # 邻域中值（用滑动窗口分块做，够快）
    pad = w // 2
    ext = np.pad(d, pad, mode="edge")
    sw = np.lib.stride_tricks.sliding_window_view(ext, w)
    med = np.median(sw, axis=1)[:len(d)]
    thr = np.maximum(ratio * med, floor)
    hit = d > thr
    # 去重：相邻命中算一个
    idx = np.where(hit)[0]
    if idx.size == 0:
        return 0, idx
    keep = [idx[0]]
    for i in idx[1:]:
        if i - keep[-1] > sr * 0.005:
            keep.append(i)
    return len(keep), np.array(keep)


def boundary_jumps(y, hop):
    n = len(y) // hop
    vals = []
    for k in range(1, n):
        i = k * hop
        if i + 1 < len(y):
            vals.append(abs(y[i] - y[i - 1]))
    return np.array(vals)


def main():
    src = os.path.join(HERE, "audio", "raw", "男声甲_s2.wav")
    x24, _ = audioio.load(src, sr=24000)
    x = audioio.resample_to(x24, 24000, 44100)              # 模拟 44.1k 麦克风
    x = x / (np.max(np.abs(x)) + 1e-9) * 0.5

    for denoise in (False, True):
        y, eng = run_engine(x, 44100, denoise=denoise)
        if len(y) == 0:
            print("没拿到输出")
            continue
        n, idx = clicks(y, 44100)
        b = boundary_jumps(y, eng.hop)
        d = np.abs(np.diff(y))
        print(f"denoise={denoise}  输出 {len(y)/44100:.2f}s  "
              f"毛刺 {n} 个  "
              f"块接缝跳变 中位 {np.median(b):.4f} 最大 {b.max():.4f}  "
              f"全局斜率 p99 {np.percentile(d, 99):.4f} 最大 {d.max():.4f}")
        tag = "dn" if denoise else "raw"
        audioio.save(os.path.join(HERE, "audio", "rt", f"sim_{tag}.wav"), y, 44100)


if __name__ == "__main__":
    main()
