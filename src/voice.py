# -*- coding: utf-8 -*-
"""男女声互转主流程。

两个引擎
--------
world（默认）：WORLD 声码器。把语音分解成 F0(t)、谱包络 sp(t,f)、非周期成分 ap(t,f)，
               再让 F0 乘 k1、包络在频率轴上乘 k2，三者天然正交。
wsola       ：自研对照实现。WSOLA 伸缩 + 重采样做变调，再用倒谱包络搬移修共振峰。
               不需要额外依赖，报告里用来和 WORLD 对比。

为什么主算法换成 WORLD
----------------------
「像不像异性」主要取决于三件事：基频、共振峰位置、气声。WSOLA 那条链路改共振峰
的做法是「给已有谐波重新配权重」——谐波位置不动，只是把谱包络挪一挪，效果有限，
拉伸比一大会发闷、带金属味。WORLD 直接重建包络，谐波由新的 F0 重新生成，
所以共振峰能真正搬过去。

参数
----
k1  F0 比     ：男→女 ~1.4–1.8，女→男 ~0.4–0.75
k2  包络比    ：男女声道长度比 17cm : 14cm ≈ 1.21，所以 m2f 取 ~1.16–1.25
tilt 亮度     ：dB/倍频程，正 = 高频更亮（女声化），负 = 更闷（男声化）
breath 气声   ：正 = 更气声（女声化），负 = 更实（男声化）
"""
import os

import numpy as np

import world_vc
from dsp import formant_shift, rms_normalize
from pitch import smooth_f0, f0_stats, yin_f0
from psola import pitch_shift

# ------------------------------------------------- 「目标音色对齐」映射
# tools/fit_mapping.py 用平行语料（同句的男声版/女声版）学出一条残差 EQ 曲线，
# 存成 models/<mode>_map.npz。它的作用是补上「整体缩放」补不出来的部分：
# 低次谐波的厚重感、1kHz 附近的明亮度等。没有文件就自动跳过。
MODEL_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                         "models")
_MAP_CACHE = {}


def load_map(mode: str):
    """返回 (anchors, resid_db)，没有标定文件时返回 None。"""
    if mode in _MAP_CACHE:
        return _MAP_CACHE[mode]
    path = os.path.join(MODEL_DIR, f"{mode}_map.npz")
    val = None
    if os.path.exists(path):
        try:
            d = np.load(path)
            val = (d["anchors"], d["resid_db"])
        except Exception:
            val = None
    _MAP_CACHE[mode] = val
    return val

# ---------------------------------------------------------------- 生理标定
# 下面这组数不是拍脑袋来的，是「生理结构 -> 声学参数」推出来的：
#
#   声带长度   男 ~16 mm  女 ~10 mm   （长 1.6 倍）      -> F0 比 ~1.6
#   声带厚度   男是女的 1.2~1.3 倍                       -> 进一步压低男声 F0
#   声门闭合   女性闭合更松、缝隙更大（漏气）            -> 气声更多、H1-H2 更大
#   声道长度   男 ~17 cm   女 ~15 cm                     -> 共振峰比 17/15 ≈ 1.13
#
# 「只提音高不改音色」的结果就是所谓太监音：基频进了女声区间，共振峰还停在
# 男声位置，听感上像同一个人被强行吊起来。所以 k1 和 k2 必须各归各的物理量。

# 典型基频中位数（Hz）。文献与本次 B 站公开课给的数：男 ~130，女 ~200，
# 听感上「跨进女声」的门槛大约 175 Hz。这里把女声目标放在 195，留一点余量，
# 免得 210 以上听起来像假声/童声。
TARGET_F0_FEMALE = 195.0
TARGET_F0_MALE = 120.0

# 声道长度比：17 cm : 15 cm
VTL_RATIO = 17.0 / 15.0                    # 1.133
K2_M2F = VTL_RATIO                         # 共振峰整体上移 13%
K2_F2M = 1.0 / VTL_RATIO                   # 0.883

# 各模式的默认音色微调（可在 GUI 里改）
DEFAULT_TILT = {"m2f": 0.0, "f2m": 0.0}       # dB/oct
# 亮度和气声默认关掉。原来 m2f 给 +1 dB/oct、0.15 气声，是想「更像女声」，
# 但实测：+1 dB/oct 把 6 kHz 以上能量占比从 1.36% 抬到 4.68%（真实女声甲只有
# 1.76%），气声又是把非周期成分往上推 —— 两样都在加「沙」。留着当滑块，不用作默认。
DEFAULT_BREATH = {"m2f": 0.0, "f2m": 0.0}     # 气声
DEFAULT_RANGE = {"m2f": 1.25, "f2m": 0.85}     # 语调起伏增益

K1_RANGE = {"m2f": (1.15, 1.85), "f2m": (0.40, 0.88)}


def dc_remove(x: np.ndarray) -> np.ndarray:
    return np.asarray(x, dtype=np.float64) - float(np.mean(x))


def analyze_voice(x: np.ndarray, sr: int) -> dict:
    """测一段语音的基频特征，用于自动选参数、也用于报告里的对照表。"""
    x = dc_remove(x)
    f0, conf, _ = yin_f0(x, sr, fmin=60.0, fmax=500.0)
    f0s = smooth_f0(f0)
    st = f0_stats(f0s)
    st["voiced_ratio"] = float(np.mean(f0s > 0))
    return {"f0": f0s, "stats": st, "conf": conf}


def auto_ratios(x: np.ndarray, sr: int, mode: str, f0=None):
    """按说话人的实际基频自动定 k1、k2。

    固定倍数的问题是：男生也有 100Hz 的低音，女生也有 330Hz 的高音，
    一刀切会把结果弄得过高或过低。所以先测中位基频，再除以目标基频得到 k1。
    """
    if f0 is None:
        f0 = smooth_f0(yin_f0(dc_remove(x), sr, fmin=60.0, fmax=500.0)[0])
    st = f0_stats(f0)
    if st["n"] == 0:
        raise ValueError("没有检测到浊音，无法自动定参数；请改用固定倍数")
    med = st["median"]
    if mode == "m2f":
        k1 = TARGET_F0_FEMALE / med
    elif mode == "f2m":
        k1 = TARGET_F0_MALE / med
    else:
        raise ValueError("mode 只能是 'm2f' 或 'f2m'")
    lo, hi = K1_RANGE[mode]
    k1 = float(np.clip(k1, lo, hi))
    k2 = K2_M2F if mode == "m2f" else K2_F2M
    return k1, k2


def _f0_after(y: np.ndarray, sr: int, mode: str = "m2f") -> dict:
    """变声后的 F0 统计。

    搜索范围按目标基频收窄，避免升/降调后出现倍频、半频误判——这是测
    「变调比是否达标」时最容易踩的坑。m2f 目标 ~210Hz 所以上限给 560Hz，
    f2m 目标 ~120Hz 所以上限给 320Hz。
    """
    lo, hi = (80.0, 560.0) if mode == "m2f" else (55.0, 320.0)
    return f0_stats(smooth_f0(yin_f0(y, sr, fmin=lo, fmax=hi)[0]))


def convert(x: np.ndarray, sr: int, mode: str = "m2f",
            pitch_ratio: float | None = None,
            formant_ratio: float | None = None,
            tilt: float | None = None,
            breath: float | None = None,
            range_gain: float | None = None,
            eq_strength: float = 0.7,
            engine: str = "world",
            match_loudness: bool = True,
            return_info: bool = False):
    """男女声互转主函数。

    engine 'world'（默认）或 'wsola'（自研对照实现）
    tilt / breath / range_gain 为 None 时按 mode 取默认值；engine='wsola' 时前两个无效
    """
    x = dc_remove(np.asarray(x, dtype=np.float64))
    sr = int(sr)

    f0 = smooth_f0(yin_f0(x, sr, fmin=60.0, fmax=500.0)[0])

    if pitch_ratio is None:
        k1, k2_auto = auto_ratios(x, sr, mode, f0=f0)
    else:
        k1 = float(pitch_ratio)
        k2_auto = K2_M2F if mode == "m2f" else K2_F2M
    k2 = k2_auto if formant_ratio is None else float(formant_ratio)
    tilt_db = (DEFAULT_TILT.get(mode, 0.0) if tilt is None else float(tilt))
    br = (DEFAULT_BREATH.get(mode, 0.0) if breath is None else float(breath))
    rg = (DEFAULT_RANGE.get(mode, 1.0) if range_gain is None else float(range_gain))

    used_engine = engine
    eq_used = None
    if engine == "world" and world_vc.available():
        eq_used = load_map(mode) if eq_strength > 0 else None
        y = world_vc.convert(x, sr, k1, k2, tilt=tilt_db, breath=br,
                             range_gain=rg, eq=eq_used, eq_strength=eq_strength)
    else:
        used_engine = "wsola"
        tilt_db = 0.0
        br = 0.0
        rg = 1.0
        y = pitch_shift(x, sr, k1)            # 变调不变速，共振峰被动 ×k1
        y = formant_shift(y, k2 / k1, sr)     # 把共振峰从 ×k1 修正到 ×k2

    if match_loudness:
        in_rms = float(np.sqrt(np.mean(x ** 2) + 1e-20))
        tgt_db = 20.0 * np.log10(in_rms + 1e-20) - 1.0   # 比原声略低 1dB，防削顶
        y = rms_normalize(y, tgt_db)

    y = np.clip(y, -1.0, 1.0)

    if return_info:
        return y, {
            "mode": mode,
            "engine": used_engine,
            "pitch_ratio": k1,
            "formant_ratio": k2,
            "formant_gamma": k2 / k1,
            "tilt": tilt_db,
            "breath": br,
            "range_gain": rg,
            "eq_strength": eq_strength if eq_used is not None else 0.0,
            "f0_in": f0_stats(f0),
            "f0_out": _f0_after(y, sr, mode),
        }
    return y


def convert_with_reference(x: np.ndarray, sr: int, mode: str = "m2f",
                           pitch_ratio: float | None = None,
                           formant_ratio: float | None = None):
    """给 GUI 用：返回 (结果, 参数说明字符串)。"""
    y, info = convert(x, sr, mode=mode, pitch_ratio=pitch_ratio,
                      formant_ratio=formant_ratio, return_info=True)
    a, b = info["f0_in"], info["f0_out"]
    txt = (f"{info['engine']}  k1={info['pitch_ratio']:.3f}  "
           f"k2={info['formant_ratio']:.3f}  |  "
           f"F0 {a['median']:.1f}Hz → {b['median']:.1f}Hz")
    return y, txt
