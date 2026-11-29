# -*- coding: utf-8 -*-
"""报告用的两张示意图：架构图与版本向量时间线图。

用法（在 cart-demo 目录下）：python diagrams.py
输出：
  evidence/fig_arch_<时间戳>.png          三副本购物车存储架构
  evidence/fig_vv_timeline_<时间戳>.png   乱序到达时的版本向量判定

为什么单独写脚本而不是手画：报告里两张图要能跟着代码改动重新生成，
也方便直接引用同一套配色与字体，和九张证据图风格一致。
"""

import datetime
import os

from PIL import Image, ImageDraw, ImageFont

BASE = os.path.dirname(os.path.abspath(__file__))
OUT_DIR = os.path.join(BASE, "evidence")

BG = "#FFFFFF"
PANEL = "#F7F9FC"
PANEL2 = "#EFF3F8"
BORDER = "#D6DEE9"
TEXT = "#1F2937"
MUTED = "#6B7280"
ACCENT = "#1F4E79"
GOOD = "#0F6E56"
BAD = "#A32D2D"
WARN = "#9A6700"


def font(size, bold=False):
    paths = ([r"C:\Windows\Fonts\msyhbd.ttc", r"C:\Windows\Fonts\msyh.ttc"]
             if bold else [r"C:\Windows\Fonts\msyh.ttc", r"C:\Windows\Fonts\simhei.ttf"])
    for p in paths:
        if os.path.exists(p):
            try:
                return ImageFont.truetype(p, size)
            except Exception:
                continue
    return ImageFont.load_default()


def mono(size):
    for p in (r"C:\Windows\Fonts\consola.ttf", r"C:\Windows\Fonts\cour.ttf"):
        if os.path.exists(p):
            return ImageFont.truetype(p, size)
    return font(size)


class Canvas:
    def __init__(self, w, h):
        self.w, self.h = w, h
        self.img = Image.new("RGB", (w, h), BG)
        self.d = ImageDraw.Draw(self.img)

    def box(self, x1, y1, x2, y2, fill=PANEL, border=BORDER, r=10, width=2):
        self.d.rounded_rectangle([x1, y1, x2, y2], radius=r, fill=fill,
                                 outline=border, width=width)

    def t(self, x, y, s, size=17, bold=False, fill=TEXT, anchor="la", m=False):
        f = mono(size) if m else font(size, bold)
        self.d.text((x, y), s, font=f, fill=fill, anchor=anchor)

    def line(self, x1, y1, x2, y2, color=BORDER, width=2, dash=False):
        if not dash:
            self.d.line([x1, y1, x2, y2], fill=color, width=width)
            return
        n = max(2, int(((x2 - x1) ** 2 + (y2 - y1) ** 2) ** 0.5 / 12))
        for i in range(n):
            if i % 2:
                continue
            a, b = i / n, (i + 1) / n
            self.d.line([x1 + (x2 - x1) * a, y1 + (y2 - y1) * a,
                         x1 + (x2 - x1) * b, y1 + (y2 - y1) * b],
                        fill=color, width=width)

    def arrow(self, x1, y1, x2, y2, color=ACCENT, width=3, both=False, head=13):
        self.d.line([x1, y1, x2, y2], fill=color, width=width)
        self._head(x1, y1, x2, y2, color, head)
        if both:
            self._head(x2, y2, x1, y1, color, head)

    def _head(self, x1, y1, x2, y2, color, size):
        import math
        ang = math.atan2(y2 - y1, x2 - x1)
        for s in (0.42, -0.42):
            self.d.line([x2, y2,
                         x2 - size * math.cos(ang - s), y2 - size * math.sin(ang - s)],
                        fill=color, width=3)

    def dot(self, x, y, r=8, fill=ACCENT, outline=None):
        self.d.ellipse([x - r, y - r, x + r, y + r], fill=fill,
                       outline=outline or fill, width=2)

    def save(self, name):
        path = os.path.join(OUT_DIR, name)
        self.img.save(path, "PNG")
        print("OK", path, "%.1f KB" % (os.path.getsize(path) / 1024.0))
        return path


def draw_arch():
    c = Canvas(1600, 1000)
    c.t(800, 34, "三副本购物车存储的读写路径", 42, True, TEXT, "ma")
    c.t(800, 92, "N=3　W=2　R=2　　每个节点独立持有内存状态、预写日志与去重表", 18, False, MUTED, "ma")

    # 客户端
    cx1, cy1, cx2, cy2 = 40, 392, 220, 512
    c.box(cx1, cy1, cx2, cy2, "#EEF4FB", "#BBD0E6")
    c.t((cx1 + cx2) / 2, cy1 + 30, "客户端", 24, True, TEXT, "ma")
    c.t((cx1 + cx2) / 2, cy1 + 68, "CartClient", 15, False, MUTED, "ma")
    c.t((cx1 + cx2) / 2, cy1 + 90, "复用 msg_id 重试", 14, False, MUTED, "ma")

    # 指向 n1
    c.arrow(cx2 + 8, 452, 372, 452, ACCENT, 3)
    c.t(300, 410, "写入与读取", 15, False, ACCENT, "ma")
    c.t(300, 486, "CAS 转交归属副本", 13, False, MUTED, "ma")

    nodes = [("n1", "8001", 380), ("n2", "8002", 750), ("n3", "8003", 1120)]
    NW = 300
    NY1, NY2 = 176, 620

    for name, port, nx in nodes:
        c.box(nx, NY1, nx + NW, NY2, PANEL, BORDER)
        # 标题条
        c.d.rounded_rectangle([nx, NY1, nx + NW, NY1 + 52], radius=10, fill=PANEL2)
        c.d.rectangle([nx, NY1 + 40, nx + NW, NY1 + 52], fill=PANEL2)
        c.t(nx + 22, NY1 + 12, name, 24, True, TEXT)
        c.t(nx + NW - 20, NY1 + 18, ":" + port, 15, False, MUTED, "ra")

        # 内存
        c.t(nx + 22, NY1 + 72, "内存状态", 18, True, TEXT)
        c.t(nx + 22, NY1 + 104, "商品 i001 数量 1", 15, False, TEXT)
        c.t(nx + 22, NY1 + 132, "版本向量 {n1:1}", 15, False, TEXT)
        c.t(nx + 22, NY1 + 160, "计数器 [n1:1]", 15, False, TEXT)
        c.t(nx + NW - 20, NY1 + 188, "model.py", 13, False, MUTED, "ra")

        # WAL
        c.line(nx + 18, NY1 + 214, nx + NW - 18, NY1 + 214, BORDER, 1)
        c.t(nx + 22, NY1 + 228, "预写日志 WAL", 18, True, TEXT)
        c.t(nx + 22, NY1 + 260, "追加写后返回", 15, False, TEXT)
        c.t(nx + 22, NY1 + 288, "启动时重放", 15, False, TEXT)
        c.t(nx + NW - 20, NY1 + 288, "state.py", 13, False, MUTED, "ra")

        # 去重
        c.line(nx + 18, NY1 + 320, nx + NW - 18, NY1 + 320, BORDER, 1)
        c.t(nx + 22, NY1 + 334, "去重表", 18, True, TEXT)
        c.t(nx + 22, NY1 + 366, "msg_id 最近 5000 条", 15, False, TEXT)
        c.t(nx + NW - 20, NY1 + 394, "dedupe.py", 13, False, MUTED, "ra")

    # 节点间复制
    for i in range(2):
        ax = 380 + i * 370 + NW
        bx = 380 + (i + 1) * 370
        y = 300
        c.arrow(ax + 6, y, bx - 6, y, ACCENT, 3, both=True)
        c.t((ax + bx) / 2, y - 40, "复制", 14, False, ACCENT, "ma")
        c.t((ax + bx) / 2, y + 22, "读修复", 14, False, ACCENT, "ma")

    # 判定层
    c.box(380, 700, 1420, 812, "#F4F8F4", "#C6DCCB", r=10)
    c.t(402, 716, "写入判定", 18, True, GOOD)
    c.t(520, 718, "主副本向其余两份推送，确认数达到 W=2 才返回 200，否则返回 503", 17, False, TEXT)
    c.t(402, 756, "读取判定", 18, True, GOOD)
    c.t(520, 758, "向三份取数并凑齐 R=2，合并版本向量，落后的副本就地补齐", 17, False, TEXT)
    c.t(1398, 780, "quorum.py", 13, False, MUTED, "ra")

    c.t(800, 840, "新旧判定只比较版本向量；物理时钟仅写入 WAL 的时间戳，不参与裁决", 18, False, TEXT, "ma")
    c.t(800, 874, "vv.py 提供包含关系比较与合并；api_internal.py 在接收侧做三段判定", 15, False, MUTED, "ma")
    return c.save("fig_arch_%s.png" % datetime.datetime.now().strftime("%Y%m%d_%H%M%S"))


def draw_timeline():
    c = Canvas(1600, 940)
    c.t(800, 34, "乱序到达时版本向量的判定过程", 42, True, TEXT, "ma")
    c.t(800, 92, "对应实验三　　先发的消息被延迟 10 秒　　后发的消息已经写入三副本", 18, False, MUTED, "ma")

    X0, X1 = 300, 1520
    TMAX = 12.5

    def X(t):
        return X0 + (t / TMAX) * (X1 - X0)

    rows = [("n1", 280), ("n2", 450), ("n3", 620)]

    # 时间刻度
    c.line(X0, 200, X1, 200, BORDER, 2)
    for t in (0, 2, 2.5, 10.5):
        c.line(X(t), 190, X(t), 660, BORDER, 1, dash=True)
        c.t(X(t), 158, "%gs" % t, 15, False, MUTED, "ma")
    c.t(X1, 158, "时间", 15, False, MUTED, "ra")

    for name, y in rows:
        c.t(40, y - 14, name, 22, True, TEXT)
        c.line(X0, y, X1, y, "#E8ECF1", 2)

    # 事件一：写 A 在 t=0 到达 n1，进入延迟
    xa = X(0)
    c.dot(xa, 280, 8, "#FFFFFF", ACCENT)
    c.t(xa + 16, 252, "写 A 到达 vv={n1:1}", 15, False, TEXT)
    c.t(xa + 16, 314, "接收侧延迟 10 秒", 14, False, WARN)

    # 事件二：客户端超时（标注放竖线左侧，避免与写 B 的标注叠字）
    c.line(X(2), 250, X(2), 656, BAD, 2, dash=True)
    c.t(X(2) - 14, 216, "客户端 2 秒超时　返回 503", 15, False, BAD, "ra")

    # 事件三：写 B 到达三副本
    xb = X(2.5)
    for name, y in rows:
        c.dot(xb, y, 8, ACCENT)
    c.arrow(xb, 176, xb, 660, ACCENT, 2)
    c.t(xb + 14, 186, "写 B 到达 vv={n1:2}　数量 2", 15, False, ACCENT)

    # 等待区间说明
    c.t((X(2.5) + X(10.5)) / 2, 404, "写 A 在延迟队列中等待 8 秒，三副本维持 2 件", 15, False, MUTED, "ma")

    # 事件四：写 A 迟到
    xc = X(10.5)
    for name, y in rows:
        c.dot(xc, y, 9, BAD)
    c.t(xc + 16, 246, "写 A 迟到 vv={n1:1}", 15, False, BAD)
    c.t(xc + 16, 300, "比较结果早于 vv={n1:2}", 14, False, TEXT)
    c.t(xc + 16, 326, "判定过期　丢弃", 14, True, BAD)
    c.t(xc + 16, 478, "同样到达，同样判为过期", 14, False, BAD)

    # 说明区
    c.box(300, 700, 1520, 812, "#FDF7F2", "#E8D5C4", r=10)
    c.t(322, 716, "若改用物理时间戳判定", 18, True, WARN)
    c.t(322, 754, "写 A 的发送时间晚于写 B，A 会被判为更新并覆盖 B，购物车从 2 件回退到 1 件", 17, False, TEXT)
    c.t(322, 786, "对照脚本 lww_vs_vv.py 在时钟完全正常的情况下已经复现这一错误", 15, False, MUTED)

    c.t(800, 850, "最终三副本均为 2 件", 22, True, GOOD, "ma")
    c.t(800, 890, "版本向量只回答谁见过谁，不回答谁先到达，因此迟到不等于覆盖", 16, False, MUTED, "ma")
    return c.save("fig_vv_timeline_%s.png" % datetime.datetime.now().strftime("%Y%m%d_%H%M%S"))


if __name__ == "__main__":
    draw_arch()
    draw_timeline()
