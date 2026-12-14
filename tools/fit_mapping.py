# -*- coding: utf-8 -*-
"""用平行语料标定「目标音色对齐」映射。

背景
----
生理标定只给出一个粗倍数（声道 17cm→15cm 所以包络 ×1.13），但真实男女声的差别
不只体现在「整体缩放」上：男性的低次谐波更重、2~5kHz 的「明亮度」更少、高频滚降更陡。
这些细节用固定倍数补不出来，听感上就是「音调像了，但还是一股男声底子 / 捂着」。

做法
----
同一个句子分别有男声版和女声版（平行语料），于是可以「量」出两边的长期平均谱差：

1. 各算浊音帧上的平均功率谱 LTAS（linear），转成对数；
2. 在 100–5000 Hz 内归一化能量，只比形状；
3. 先网格搜索一个全局包络缩放 γ*，让两边形状最接近（这一步替代拍脑袋的 1.13）；
4. 剩下的残差按倍频程带汇总成一条修正曲线 c(f)（dB），限幅 ±9 dB。

合成时把 c(f) 当成静态均衡加在包络上。这份映射是从数据里学来的，不是手调的，
报告里可以写成「以平行语料最小化对数谱距离，标定声道缩放系数与残差补偿曲线」。

用法：
    python tools/fit_mapping.py
输出：
    models/m2f_map.npz, models/f2m_map.npz
"""
import os
import sys

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(BASE, "src"))
sys.path.insert(0, os.path.join(BASE, "pylibs"))

import numpy as np  # noqa: E402
import audioio  # noqa: E402
import world_vc  # noqa: E402

RAW = os.path.join(BASE, "audio", "raw")
MODELS = os.path.join(BASE, "models")
SR = 16000

SENTS = ["s1", "s2", "s3"]
# 训练对：(源说话人, 目标说话人)
PAIRS = {
    "m2f": ([("男声乙", "女声甲"), ("男声甲", "女声甲")], (1.00, 1.45)),
    "f2m": ([("女声甲", "男声乙"), ("女声乙", "男声乙")], (0.60, 1.00)),
}

BAND_LO, BAND_HI = 100.0, 5000.0
ANCHORS = [100, 150, 220, 320, 470, 680, 1000, 1500, 2200, 3200, 4700, 6000]


def ltas(path):
    """浊音帧上的平均功率谱。返回 (log_ltas, freqs)。"""
    x, _ = audioio.load(path, SR)
    f0, _t, sp, _ap = world_vc.analyze(x, SR)
    v = f0 > 0
    if v.sum() < 5:
        v = np.ones(len(f0), dtype=bool)
    ps = sp[v].mean(axis=0)
    n_bins = len(ps)
    freqs = np.arange(n_bins) * SR / ((n_bins - 1) * 2)
    return np.log(np.maximum(ps, 1e-20)), freqs


def shape_normalize(log_sp, freqs):
    """把 100–5000 Hz 内的总能量归零（只比形状，不比绝对响度）。"""
    m = (freqs >= BAND_LO) & (freqs <= BAND_HI)
    edge = freqs[1]
    w = np.zeros_like(freqs)
    w[m] = np.gradient(freqs)[m]
    w[freqs < edge] = 0.0
    num = float((log_sp[m] * w[m]).sum())
    return log_sp - num / max(w[m].sum(), 1e-12)


def search_gamma(log_src, log_tgt, freqs, lo, hi):
    """网格搜索包络缩放 γ，使 log 谱形状最接近目标。"""
    best = (None, 1e9)
    m = (freqs >= BAND_LO) & (freqs <= BAND_HI)
    for g in np.arange(lo, hi + 1e-9, 0.01):
        pos = freqs / g
        warped = np.interp(pos, freqs, log_src, left=log_src[0],
                           right=log_src[-1] - 60.0)
        warped = shape_normalize(warped, freqs)
        d = float(np.sqrt(np.mean((warped[m] - log_tgt[m]) ** 2)))
        if d < best[1]:
            best = (float(g), d)
    return best


def residual_curve(log_src, log_tgt, freqs, gamma):
    """在给定 γ 下，按倍频程带汇总「目标 - 源」的 dB 差。"""
    pos = freqs / gamma
    warped = np.interp(pos, freqs, log_src, left=log_src[0],
                       right=log_src[-1] - 60.0)
    warped = shape_normalize(warped, freqs)
    diff_db = (log_tgt - warped) * 10.0 / np.log(10.0)
    out = []
    for a in ANCHORS:
        lo, hi = a / 2 ** (1 / 6), a * 2 ** (1 / 6)
        m = (freqs >= lo) & (freqs <= hi)
        out.append(float(diff_db[m].mean()) if m.any() else 0.0)
    out = np.asarray(out)
    out -= out.mean()
    return np.clip(out, -9.0, 9.0)


def main():
    os.makedirs(MODELS, exist_ok=True)
    for mode, (pairs, (lo, hi)) in PAIRS.items():
        src_logs, tgt_logs, freqs = [], [], None
        for src_spk, tgt_spk in pairs:
            for s in SENTS:
                ls, freqs = ltas(os.path.join(RAW, f"{src_spk}_{s}.wav"))
                lt, _ = ltas(os.path.join(RAW, f"{tgt_spk}_{s}.wav"))
                src_logs.append(shape_normalize(ls, freqs))
                tgt_logs.append(shape_normalize(lt, freqs))
        src = np.mean(src_logs, axis=0)
        tgt = np.mean(tgt_logs, axis=0)
        src = shape_normalize(src, freqs)
        tgt = shape_normalize(tgt, freqs)

        # 未做任何处理的基线距离
        m = (freqs >= BAND_LO) & (freqs <= BAND_HI)
        base = float(np.sqrt(np.mean((src[m] - tgt[m]) ** 2)))

        gamma, lsd = search_gamma(src, tgt, freqs, lo, hi)
        resid = residual_curve(src, tgt, freqs, gamma)

        # 加上残差曲线后的距离
        pos = freqs / gamma
        warped = np.interp(pos, freqs, src, left=src[0], right=src[-1] - 60.0)
        warped = shape_normalize(warped, freqs)
        gain_ln = np.interp(np.log2(np.maximum(freqs, 1.0)),
                            np.log2(ANCHORS), resid) * np.log(10.0) / 10.0
        fixed = shape_normalize(warped + gain_ln, freqs)
        after = float(np.sqrt(np.mean((fixed[m] - tgt[m]) ** 2)))

        out = os.path.join(MODELS, f"{mode}_map.npz")
        np.savez(out, gamma=gamma, anchors=np.asarray(ANCHORS, dtype=np.float64),
                 resid_db=resid, sr=SR, band=(BAND_LO, BAND_HI))
        print(f"[{mode}] 训练对 {len(src_logs)} 条  "
              f"γ*={gamma:.2f}  LSD_before={base:.3f}  LSD_after={after:.3f}  "
              f"改善 {100 * (1 - after / base):.1f}%  -> {out}")
        print("      残差曲线(dB) @ " +
              ", ".join(f"{a}Hz:{v:+.1f}" for a, v in zip(ANCHORS, resid)))


if __name__ == "__main__":
    main()
