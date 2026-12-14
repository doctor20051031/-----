# -*- coding: utf-8 -*-
"""基于 WORLD 声码器的男女声转换（主算法）。

为什么用 WORLD
-------------
男女声的差别可以拆成三件「可以独立调节」的事：

    1. 基频 F0        —— 声带振动快慢，男 ~120 Hz，女 ~210 Hz
    2. 谱包络（共振峰）—— 声道长度，男声道 17 cm，女 14 cm，比值 ~1.2
    3. 非周期成分     —— 气声/沙哑程度，女声高频通常更「透」

WORLD 把语音显式分解成 F0(t)、谱包络 sp(t,f)、非周期成分 ap(t,f) 三张表，
于是「变性」就变成：F0 乘 k1、包络在频率轴上乘 k2、ap 原样保留。
三者互不干扰，这就是它比「PSOLA 变调 + 倒谱补包络」干净的地方——
后者改的只是已有谐波的幅度，谐波位置不动，拉伸包络本质上是在给谐波
重新配权重，听着就容易发闷、发金属味。

参数（都在 voice.py 里给默认值，GUI 可调）
    k1 = F0 比   ：男→女 ~1.4–1.8，女→男 ~0.45–0.75
    k2 = 包络比  ：男→女 ~1.15–1.25，女→男 ~0.82–0.88
                   （声道长度比，男女典型 17:14 ≈ 1.21）
"""
import numpy as np

try:
    import pyworld as pw
except Exception:                                    # pragma: no cover
    pw = None

F0_FLOOR = 60.0
F0_CEIL = 520.0
FRAME_PERIOD = 5.0          # ms


def available():
    return pw is not None


# ----------------------------------------------------------------- 基础操作
def analyze(x, sr):
    """返回 (f0, t, sp, ap)。x 需为 float64、-1~1。"""
    x = np.ascontiguousarray(np.asarray(x, dtype=np.float64))
    f0, t = pw.harvest(x, sr, f0_floor=F0_FLOOR, f0_ceil=F0_CEIL,
                       frame_period=FRAME_PERIOD)
    f0 = pw.stonemask(x, f0, t, sr)                  # 用谐波精修一次
    sp = pw.cheaptrick(x, f0, t, sr)
    ap = pw.d4c(x, f0, t, sr)
    return f0, t, sp, ap


def smooth_f0_track(f0, width=3, max_jump_st=2.0):
    """压掉 stonemask 的帧间抖动。

    stonemask 是逐帧独立精修的，实测帧间跳变 p95 有 3 个半音、最大 5 个以上。
    这种抖动直接送进合成会听成「毛刺」「发虚」——听感上的不清晰有一半来自它。
    这里对每个连续浊音段做两件事：中值滤波去孤立的错点；相邻帧限制在
    max_jump_st 半音以内（正常语音每 5 ms 不会跳这么多）。
    """
    out = np.asarray(f0, dtype=np.float64).copy()
    idx = np.where(out > 0)[0]
    if idx.size < 3:
        return out
    runs = np.split(idx, np.where(np.diff(idx) != 1)[0] + 1)
    for run in runs:
        if run.size < 3:
            continue
        seg = out[run]
        if width > 1 and seg.size >= width:
            pad = width // 2
            ext = np.pad(seg, pad, mode="edge")
            win = np.lib.stride_tricks.sliding_window_view(ext, width)
            seg = np.median(win, axis=1)
        st = 12.0 * np.log2(seg / np.median(seg))
        for i in range(1, st.size):
            d = st[i] - st[i - 1]
            if abs(d) > max_jump_st:
                st[i] = st[i - 1] + np.sign(d) * max_jump_st
        out[run] = np.median(seg) * np.power(2.0, st / 12.0)
    return out


def warp_envelope(sp, gamma, sr=None):
    """把谱包络在频率轴上伸缩 gamma 倍：sp'(f) = sp(f/gamma)。

    gamma > 1 包络整体上移（共鸣腔变短，像女性/儿童）；
    gamma < 1 下移（像男性）。
    """
    if abs(gamma - 1.0) < 1e-4:
        return sp
    n_bins = sp.shape[1]
    pos = np.arange(n_bins, dtype=np.float64) / gamma
    i0 = np.floor(pos).astype(np.int64)
    frac = (pos - i0)[None, :]
    i0 = np.clip(i0, 0, n_bins - 1)
    i1 = np.clip(i0 + 1, 0, n_bins - 1)
    out = sp[:, i0] * (1.0 - frac) + sp[:, i1] * frac
    # 超出原带宽的部分不能硬切：直接置成极小值会在尾部留下一个 -20dB 的台阶，
    # 听感上是「沙沙的边」。改成从最后一个有效 bin 起按 -48 dB/oct 继续滚降。
    beyond = np.where(pos > n_bins - 1)[0]
    if beyond.size:
        if sr:
            fft_size = (n_bins - 1) * 2
            over_hz = (pos[beyond] - (n_bins - 1)) * (sr / fft_size)
            k = np.maximum(over_hz, 1e-9) / max(sr / 2.0, 1e-9)
        else:
            k = np.maximum(pos[beyond] - (n_bins - 1), 1e-9) / max(n_bins - 1, 1)
        att = np.power(10.0, (-48.0 * np.log2(1.0 + k)) / 10.0)
        out[:, beyond] = sp[:, -1:] * att[None, :]
    return out


def spectral_tilt(sp, sr, slope_db_per_oct=0.0, pivot_hz=1000.0, max_db=None):
    """以 pivot_hz 为轴给包络加斜率（dB/倍频程），用于微调「亮/闷」。

    正值 = 高频更亮（女声化常用 +2~+4 dB/oct）；
    负值 = 更闷（男声化常用 -2~-4 dB/oct）。
    """
    if abs(slope_db_per_oct) < 1e-6:
        return sp
    n_bins = sp.shape[1]
    fft_size = (n_bins - 1) * 2
    freqs = np.arange(n_bins, dtype=np.float64) * sr / fft_size
    freqs[0] = 1.0
    db = slope_db_per_oct * np.log2(freqs / pivot_hz)
    if max_db is not None:
        db = np.clip(db, -max_db, max_db)
    gain = np.power(10.0, db / 10.0)                 # sp 是功率谱
    return sp * gain[None, :]


def spectral_eq(sp, sr, anchors, resid_db, strength=1.0, max_hz=4000.0):
    """按「平行语料学到的残差曲线」给包络做静态均衡。

    anchors / resid_db 来自 tools/fit_mapping.py：在若干倍频程锚点上，
    目标说话人的包络比源说话人高/低多少 dB。curve 在 log2(f) 上线性插值，
    max_hz 以上不加（高频滚降差异通常来自录音而非声道，硬搬会失真）。
    """
    if strength <= 0:
        return sp
    n_bins = sp.shape[1]
    fft_size = (n_bins - 1) * 2
    freqs = np.arange(n_bins, dtype=np.float64) * sr / fft_size
    freqs[0] = 1.0
    curve = np.interp(np.log2(np.maximum(freqs, 1.0)),
                      np.log2(np.asarray(anchors, dtype=np.float64)),
                      np.asarray(resid_db, dtype=np.float64))
    curve[freqs > max_hz] = 0.0
    gain = np.power(10.0, curve * strength / 10.0)
    return sp * gain[None, :]


def breath_transform(ap, strength=0.0):
    """调节非周期成分（0 = 不变，>0 更气声）。ap ∈ [0,1]。"""
    if abs(strength) < 1e-6:
        return ap
    if strength > 0:
        return np.clip(ap ** (1.0 / (1.0 + strength)), 0.0, 1.0)
    return np.clip(ap ** (1.0 - strength), 0.0, 1.0)


def shape_f0(f0, range_gain=1.0):
    """调整语调起伏：把各浊音帧的基频偏离去均值放大/缩小 range_gain 倍。

    为什么需要这一步：只把中位基频搬过去，语调还是原说话人的。男声普遍平，
    女声普遍起伏大（一句话里能飘 5–7 个半音），所以男声化女声时把半音空间里
    的偏离开方放大 1.2–1.4 倍，听感上会「活」很多。
    """
    if abs(range_gain - 1.0) < 1e-6:
        return f0
    out = np.asarray(f0, dtype=np.float64).copy()
    v = out > 0
    if v.sum() < 5:
        return out
    med = float(np.median(out[v]))
    st = 12.0 * np.log2(out[v] / med)
    out[v] = med * np.power(2.0, st * range_gain / 12.0)
    return out


def synthesize(f0, sp, ap, sr):
    f0 = np.ascontiguousarray(f0, dtype=np.float64)
    sp = np.ascontiguousarray(sp, dtype=np.float64)
    ap = np.ascontiguousarray(ap, dtype=np.float64)
    return pw.synthesize(f0, sp, ap, sr, frame_period=FRAME_PERIOD)


# ----------------------------------------------------------------- 主入口
def convert(x, sr, k1, k2, tilt=0.0, breath=0.0, range_gain=1.0,
            eq=None, eq_strength=1.0):
    """k1: F0 比；k2: 包络比；tilt: dB/oct；breath: 气声量；range_gain: 语调起伏增益。

    eq 给 (anchors, resid_db) 时，在包络上再叠一层数据学到的音色对齐曲线。
    """
    if not available():
        raise RuntimeError("未安装 pyworld，无法使用 WORLD 引擎")
    x = np.asarray(x, dtype=np.float64)
    peak = float(np.max(np.abs(x))) or 1.0
    xn = x / max(peak, 1e-9) * 0.7                   # WORLD 喜欢 -3 dB 左右
    f0, t, sp, ap = analyze(xn, sr)
    f0 = smooth_f0_track(f0)
    f0 = f0 * k1
    f0 = shape_f0(f0, range_gain)
    f0[f0 < F0_FLOOR] = 0.0                          # 清音保持 0
    sp = warp_envelope(sp, k2, sr)
    if eq is not None:
        sp = spectral_eq(sp, sr, eq[0], eq[1], strength=eq_strength)
    sp = spectral_tilt(sp, sr, tilt)
    ap = breath_transform(ap, breath)
    y = synthesize(f0, sp, ap, sr)
    y = y / max(np.max(np.abs(y)), 1e-9) * peak      # 还原响度
    n = len(x)
    if len(y) < n:
        y = np.pad(y, (0, n - len(y)))
    return y[:n]
