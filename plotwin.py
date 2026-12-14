# -*- coding: utf-8 -*-
"""波形与语谱窗口。

主界面不放图了：四张图一旦常驻，界面上就没有「重点」可言，而且必须先把窗口
拉得很大才能看清。改成按需打开一个独立窗口，主界面只留读数与操作。

两张图共用一套坐标（左原声、右变声），颜色沿用全局约定：
    青 = 原声，琥珀 = 变声结果。
"""
import os
import numpy as np
import tkinter as tk

from ui_kit import (BG, PANEL, LINE, TEXT, SUB, CYAN, AMBER,
                    FONT_UI_S, FlatButton, _font)

# matplotlib 默认把字体缓存写到 ~/.matplotlib，沙箱里没写权限，指到项目内
_mpldir = os.path.join(os.path.dirname(os.path.abspath(__file__)), ".mplcache")
try:
    os.makedirs(_mpldir, exist_ok=True)
    os.environ.setdefault("MPLCONFIGDIR", _mpldir)
except Exception:
    pass

import matplotlib
matplotlib.use("TkAgg")
from matplotlib.backends.backend_tkagg import FigureCanvasTkAgg  # noqa: E402
from matplotlib.figure import Figure  # noqa: E402

matplotlib.rcParams["font.sans-serif"] = ["Microsoft YaHei", "SimHei",
                                          "DejaVu Sans"]
matplotlib.rcParams["axes.unicode_minus"] = False


class PlotWindow(tk.Toplevel):
    def __init__(self, master, sr=16000):
        super().__init__(master)
        self.title("波形与语谱 · 男女声互转")
        self.configure(bg=BG)
        self.geometry("1020x740")
        self.minsize(820, 600)
        self.sr = sr
        self.x = None
        self.y = None

        self._build()
        self._build_figure()

    # ------------------------------------------------------------ 界面
    def _build(self):
        head = tk.Frame(self, bg=BG, height=56)
        head.pack(fill="x")
        head.pack_propagate(False)

        box = tk.Frame(head, bg=BG)
        box.pack(side="left", padx=22)
        tk.Label(box, text="波形与语谱", bg=BG, fg=TEXT,
                 font=_font(["Microsoft YaHei UI", "Microsoft YaHei"], 12,
                            "bold")).pack(anchor="w")
        self.lbl_sub = tk.Label(box, text="原声与变声逐帧对照", bg=BG, fg=SUB,
                                font=FONT_UI_S)
        self.lbl_sub.pack(anchor="w")

        FlatButton(head, "关闭", command=self.destroy, accent=SUB,
                   height=30, padx=14).pack(side="right", padx=22)

        tk.Frame(self, bg=LINE, height=1).pack(fill="x")

        self.body = tk.Frame(self, bg=BG, padx=16, pady=12)
        self.body.pack(fill="both", expand=True)

    def _build_figure(self):
        self.fig = Figure(figsize=(9.6, 6.4), dpi=100, facecolor=BG)
        self.canvas = FigureCanvasTkAgg(self.fig, master=self.body)
        self.canvas.get_tk_widget().configure(bg=BG, highlightthickness=0)
        self.canvas.get_tk_widget().pack(fill="both", expand=True)
        self._draw()

    # ------------------------------------------------------------ 绘图
    def _style_axes(self, ax, title, accent):
        ax.set_facecolor(PANEL)
        ax.set_title(title, fontsize=10, color=accent, loc="left", pad=8)
        ax.tick_params(labelsize=8, colors=SUB, length=2, width=0.6)
        for s in ax.spines.values():
            s.set_color(LINE)
            s.set_linewidth(0.8)
        ax.grid(color=LINE, alpha=0.55, linewidth=0.6)
        ax.set_axisbelow(True)

    def _placeholder(self, ax, text):
        ax.set_xticks([])
        ax.set_yticks([])
        ax.text(0.5, 0.5, text, ha="center", va="center", color=SUB,
                fontsize=10, transform=ax.transAxes)

    def set_data(self, x, y, sr=None):
        self.x, self.y = x, y
        if sr:
            self.sr = sr
        self._refresh_geometry_hint()
        self._draw()

    def _refresh_geometry_hint(self):
        if self.x is not None:
            self.lbl_sub.configure(
                text=f"{len(self.x) / self.sr:.2f} s · {self.sr} Hz · "
                     f"左列原声，右列变声")

    def _draw(self):
        self.fig.clear()
        self.fig.set_facecolor(BG)
        axes = self.fig.subplots(2, 2)
        wave_src, wave_out = axes[0]
        spec_src, spec_out = axes[1]
        self.fig.subplots_adjust(left=0.088, right=0.985, top=0.93, bottom=0.085,
                                 hspace=0.44, wspace=0.22)

        if self.x is not None:
            self._plot_wave(wave_src, self.x, "原声 波形", CYAN)
            self._plot_spec(spec_src, self.x, "原声 语谱", CYAN)
        else:
            self._style_axes(wave_src, "原声 波形", SUB)
            self._style_axes(spec_src, "原声 语谱", SUB)
            self._placeholder(wave_src, "还没有载入音频")
            self._placeholder(spec_src, "")

        if self.y is not None:
            self._plot_wave(wave_out, self.y, "变声 波形", AMBER)
            self._plot_spec(spec_out, self.y, "变声 语谱", AMBER)
        else:
            self._style_axes(wave_out, "变声 波形", SUB)
            self._style_axes(spec_out, "变声 语谱", SUB)
            self._placeholder(wave_out, "转换后显示")
            self._placeholder(spec_out, "")

        self.canvas.draw_idle()

    def _plot_wave(self, ax, x, title, color):
        ax.clear()
        self._style_axes(ax, f"{title}   {len(x) / self.sr:.2f} s", color)
        t = np.arange(len(x)) / self.sr
        ax.plot(t, x, lw=0.45, color=color, solid_capstyle="butt")
        ax.set_xlim(0, max(t[-1] if len(t) else 0, 1e-3))
        ax.set_xlabel("时间 / s", fontsize=8, color=SUB)
        ax.margins(y=0.18)

    def _plot_spec(self, ax, x, title, color):
        ax.clear()
        nfft, hop = 512, 128
        n = 1 + (max(len(x) - nfft, 0)) // hop
        S = np.zeros((nfft // 2 + 1, max(n, 1)))
        win = np.hanning(nfft)
        for i in range(max(n, 1)):
            seg = x[i * hop:i * hop + nfft]
            if len(seg) < nfft:
                seg = np.pad(seg, (0, nfft - len(seg)))
            S[:, i] = np.abs(np.fft.rfft(seg * win))
        S = 20 * np.log10(S + 1e-8)
        ax.imshow(S, origin="lower", aspect="auto", cmap="magma",
                  extent=[0, len(x) / self.sr, 0, self.sr / 2],
                  vmin=S.max() - 70, vmax=S.max())
        self._style_axes(ax, title, color)
        ax.grid(False)
        ax.set_xlabel("时间 / s", fontsize=8, color=SUB)
        ax.set_ylabel("频率 / Hz", fontsize=8, color=SUB)
