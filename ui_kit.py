# -*- coding: utf-8 -*-
"""界面素材库：配色、字体、自绘控件。

单独放一个文件，是为了让主界面（gui.py）和「麦克风实时变声」小窗口（realtime.py）
用同一套颜色和同一种按钮，不至于一个深色一个浅色。

配色约定：界面里只有两个强调色，它们只表示「谁是谁」——
    青 #49B6C9  = 原声
    琥珀 #E0A458 = 变声结果
参数滑杆因此用中性灰，不占用这两个颜色。
"""
import tkinter as tk

import numpy as np


# --------------------------------------------------------------- 配色
BG = "#101216"          # 窗口底
PANEL = "#171A1F"       # 面板
PANEL2 = "#1E2229"      # 浮起块 / 悬停
LINE = "#272C34"        # 1px 细线
TEXT = "#E8EBF0"
SUB = "#878F9C"
CYAN = "#49B6C9"        # 原声
AMBER = "#E0A458"       # 变声
CYAN_DIM = "#16333A"
AMBER_DIM = "#3A2C1B"
DANGER = "#D9635A"

FONT_UI = ("Microsoft YaHei UI", 10)
FONT_UI_S = ("Microsoft YaHei UI", 9)
FONT_TITLE = ("Microsoft YaHei UI", 13, "bold")
FONT_MONO = ("Cascadia Mono", 10)
FONT_HERO = ("Cascadia Mono", 26)
FONT_MONO_S = ("Cascadia Mono", 9)


def _font(name, size, weight="normal"):
    """优先用更好看的字体，没有就退回系统自带的。"""
    import tkinter.font as tkfont
    fams = set(tkfont.families())
    for f in name:
        if f in fams:
            return (f, size, weight)
    return ("TkDefaultFont", size, weight)


class FlatButton(tk.Canvas):
    """直角面板按钮：细边框 + 文字，悬停时边框和文字换成强调色。

    主按钮（primary=True）反过来：实心填充 + 深色文字。
    """

    def __init__(self, master, text, command=None, accent=CYAN,
                 primary=False, height=34, width=None, font=None, padx=16,
                 bar=False):
        self.font = font or _font(["Microsoft YaHei UI", "Microsoft YaHei"], 10)
        self._text = text
        self._cmd = command
        self._accent = accent
        self._primary = primary
        self._bar = bar
        self._hover = False
        self._enabled = True
        self._pad = padx
        self._fixed_w = width is not None      # 指定了宽度就不跟着文字变
        w = width or (self._measure(text) + 2 * padx)
        super().__init__(master, width=w, height=height, bg=PANEL,
                         highlightthickness=0, bd=0, takefocus=1)
        self._redraw()
        self.bind("<Configure>", lambda e: self._redraw())
        self.bind("<Enter>", self._on_enter)
        self.bind("<Leave>", self._on_leave)
        self.bind("<Button-1>", self._on_press)
        self.bind("<ButtonRelease-1>", self._on_release)
        self.bind("<Key-Return>", lambda e: self._fire())
        self.bind("<Key-space>", lambda e: self._fire())

    def _measure(self, text):
        import tkinter.font as tkfont
        return tkfont.Font(font=self.font).measure(text)

    # -- 状态
    def set_text(self, text):
        if text == self._text:
            return
        self._text = text
        if not self._fixed_w:
            self.configure(width=self._measure(text) + 2 * self._pad)
        self._redraw()

    def set_accent(self, color):
        """换强调色（录音按钮在录制中会从青换成红）。"""
        self._accent = color
        self._redraw()

    def set_enabled(self, on):
        self._enabled = bool(on)
        self._redraw()

    # -- 绘制
    def _redraw(self):
        self.delete("all")
        # 用实际尺寸而不是请求宽度：pack(fill="x") 会把控件拉宽，
        # 但 self["width"] 还是创建时的值，照那个画就会「只填一半」。
        w = self.winfo_width() or int(self["width"])
        h = self.winfo_height() or int(self["height"])
        if not self._enabled:
            border, fg, fill = LINE, SUB, PANEL
        elif self._primary:
            border = fg = BG if self._hover else None
            fill = "#F0B368" if self._hover else self._accent
            border = fill
        elif self._hover:
            border, fg, fill = self._accent, self._accent, PANEL2
        else:
            border, fg, fill = LINE, TEXT, PANEL

        self.create_rectangle(0, 0, w - 1, h - 1, fill=fill,
                              outline=border or fill)
        if self._bar and not self._primary:
            # 常驻的 2px 色条：只用来标「这段是原声还是变声」，不做装饰
            self.create_rectangle(0, 0, 2, h - 1,
                                  fill=self._accent if self._enabled else LINE,
                                  outline="")
        elif not self._primary and self._enabled and self._hover:
            self.create_rectangle(0, 0, 2, h - 1, fill=self._accent, outline="")
        self.create_text(w // 2, h // 2, text=self._text, fill=fg,
                         font=self.font)

    # -- 事件
    def _on_enter(self, _e):
        self._hover = True
        self.configure(cursor="hand2")
        self._redraw()

    def _on_leave(self, _e):
        self._hover = False
        self.configure(cursor="")
        self._redraw()

    def _on_press(self, _e):
        self.focus_set()
        if self._enabled:
            self.create_rectangle(0, 0, int(self["width"]) - 1,
                                  int(self["height"]) - 1, fill=PANEL2,
                                  outline=LINE)

    def _on_release(self, _e):
        self._redraw()
        self._fire()

    def _fire(self):
        if self._enabled and self._cmd:
            self._cmd()


class SegSwitch(tk.Canvas):
    """两段式切换（男→女 / 女→男）。选中段用青色底，未选中只留细线。"""

    def __init__(self, master, items, value, command=None, height=34):
        self.items = items                      # [(值, 文字), ...]
        self._value = value
        self._cmd = command
        self._hover_idx = -1
        self.font = _font(["Microsoft YaHei UI", "Microsoft YaHei"], 10)
        super().__init__(master, height=height, bg=PANEL,
                         highlightthickness=0, bd=0, takefocus=0)
        self.bind("<Configure>", lambda e: self._redraw())
        self.bind("<Motion>", self._on_motion)
        self.bind("<Leave>", lambda e: self._set_hover(-1))
        self.bind("<Button-1>", self._on_click)

    def get(self):
        return self._value

    def set(self, value, fire=False):
        self._value = value
        self._redraw()
        if fire and self._cmd:
            self._cmd()

    def _seg_w(self):
        return max(int(self.winfo_width()) // max(len(self.items), 1), 1)

    def _redraw(self):
        self.delete("all")
        w = max(int(self.winfo_width()), 1)
        h = int(self["height"])
        seg = self._seg_w()
        for i, (_val, text) in enumerate(self.items):
            x0 = i * seg
            x1 = w - 1 if i == len(self.items) - 1 else (i + 1) * seg - 1
            active = _val == self._value
            if active:
                fill, fg, outline = CYAN_DIM, CYAN, CYAN
            elif i == self._hover_idx:
                fill, fg, outline = PANEL2, TEXT, LINE
            else:
                fill, fg, outline = PANEL, SUB, LINE
            self.create_rectangle(x0, 0, x1, h - 1, fill=fill, outline=outline)
            self.create_text((x0 + x1) // 2, h // 2, text=text, fill=fg,
                             font=self.font)

    def _set_hover(self, idx):
        if idx != self._hover_idx:
            self._hover_idx = idx
            self.configure(cursor="hand2" if idx >= 0 else "")
            self._redraw()

    def _on_motion(self, e):
        self._set_hover(min(int(e.x) // max(self._seg_w(), 1),
                            len(self.items) - 1))

    def _on_click(self, e):
        idx = min(int(e.x) // max(self._seg_w(), 1), len(self.items) - 1)
        new = self.items[idx][0]
        if new != self._value:
            self._value = new
            self._redraw()
            if self._cmd:
                self._cmd()


class Slider(tk.Frame):
    """带数值显示的滑杆。轨道是 2px 细线，把手是 8×18 的直角块。"""

    def __init__(self, master, name, lo, hi, value, fmt="{:.2f}",
                 accent=CYAN, on_change=None):
        super().__init__(master, bg=PANEL)
        self.lo, self.hi = float(lo), float(hi)
        self.value = float(value)
        self.fmt = fmt
        self.accent = accent
        self.on_change = on_change
        self._silent = False

        head = tk.Frame(self, bg=PANEL)
        head.pack(fill="x")
        tk.Label(head, text=name, bg=PANEL, fg=SUB,
                 font=FONT_UI_S).pack(side="left")
        self.val_lbl = tk.Label(head, text=fmt.format(self.value), bg=PANEL,
                                fg=accent, font=_font(["Cascadia Mono", "Consolas"], 10))
        self.val_lbl.pack(side="right")

        self.canvas = tk.Canvas(self, height=24, bg=PANEL, highlightthickness=0,
                                bd=0, cursor="hand2")
        self.canvas.pack(fill="x", pady=(4, 0))
        self.canvas.bind("<Configure>", lambda e: self._redraw())
        self.canvas.bind("<Button-1>", self._on_drag)
        self.canvas.bind("<B1-Motion>", self._on_drag)

    # -- 取值
    def get(self):
        return self.value

    def set(self, value, fire=False):
        self.value = float(np.clip(value, self.lo, self.hi))
        self.val_lbl.configure(text=self.fmt.format(self.value))
        self._redraw()
        if fire and self.on_change:
            self.on_change(self.value)

    def _set_silent(self, value):
        self._silent = True
        self.set(value, fire=False)
        self._silent = False

    # -- 绘制
    def _redraw(self):
        c = self.canvas
        c.delete("all")
        w = max(int(c.winfo_width()), 1)
        h = int(c.winfo_height()) or 24
        mid = h // 2
        pad = 4
        c.create_rectangle(pad, mid - 1, w - pad, mid, fill=LINE, outline="")
        frac = (self.value - self.lo) / max(self.hi - self.lo, 1e-9)
        px = pad + frac * (w - 2 * pad)
        c.create_rectangle(pad, mid - 1, px, mid, fill=self.accent, outline="")
        c.create_rectangle(px - 4, mid - 9, px + 4, mid + 8,
                           fill=self.accent, outline="")

    def _on_drag(self, e):
        w = max(int(self.canvas.winfo_width()), 1)
        pad = 4
        frac = (e.x - pad) / max(w - 2 * pad, 1)
        frac = min(max(frac, 0.0), 1.0)
        self.value = self.lo + frac * (self.hi - self.lo)
        self.val_lbl.configure(text=self.fmt.format(self.value))
        self._redraw()
        if self.on_change:
            self.on_change(self.value)


class Switch(tk.Frame):
    """小开关。打开时把手在右边、底色转青。"""

    def __init__(self, master, text, value=True, command=None, bg=None):
        bg = bg or PANEL
        super().__init__(master, bg=bg)
        self._on = bool(value)
        self._cmd = command
        self.canvas = tk.Canvas(self, width=34, height=18, bg=bg,
                                highlightthickness=0, bd=0, cursor="hand2")
        self.canvas.pack(side="left")
        self.lbl = tk.Label(self, text=text, bg=bg, fg=SUB, font=FONT_UI_S,
                            cursor="hand2")
        self.lbl.pack(side="left", padx=(8, 0))
        for w in (self.canvas, self.lbl):
            w.bind("<Button-1>", lambda e: self.toggle())
        self._redraw()

    def get(self):
        return self._on

    def set(self, on, fire=False):
        self._on = bool(on)
        self._redraw()
        if fire and self._cmd:
            self._cmd(self._on)

    def toggle(self):
        self._on = not self._on
        self._redraw()
        if self._cmd:
            self._cmd(self._on)

    def _redraw(self):
        c = self.canvas
        c.delete("all")
        if self._on:
            c.create_rectangle(0, 2, 33, 16, fill=CYAN_DIM, outline=CYAN)
            c.create_rectangle(18, 4, 31, 14, fill=CYAN, outline="")
            self.lbl.configure(fg=TEXT)
        else:
            c.create_rectangle(0, 2, 33, 16, fill=PANEL, outline=LINE)
            c.create_rectangle(2, 4, 15, 14, fill=SUB, outline="")
            self.lbl.configure(fg=SUB)
