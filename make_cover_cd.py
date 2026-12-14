#!/usr/bin/env python3
"""clipdump 封面 900x383 — 对话钩子形态（自研线：不晒星数，晒三层痕迹/判决/自测硬指标）"""
from PIL import Image, ImageDraw, ImageFont
import os

W, H = 900, 383
BG_TOP, BG_BOT = (11, 14, 26), (18, 15, 46)
GOLD = "#f0b429"
WHITE = "#f0f6fc"
GREY = "#8b949e"
GREEN = "#3fb950"
RED = "#f85149"

img = Image.new("RGB", (W, H), BG_TOP)
d = ImageDraw.Draw(img)
for y in range(H):
    c = (int(BG_TOP[0] + (BG_BOT[0] - BG_TOP[0]) * y / H),
         int(BG_TOP[1] + (BG_BOT[1] - BG_TOP[1]) * y / H),
         int(BG_TOP[2] + (BG_BOT[2] - BG_TOP[2]) * y / H))
    d.line([(0, y), (W, y)], fill=c)

HEI = "/System/Library/Fonts/STHeiti Medium.ttc"
MONO = "/System/Library/Fonts/Menlo.ttc"


def fcjk(sz):
    return ImageFont.truetype(HEI, sz)


def fmono(sz):
    return ImageFont.truetype(MONO, sz)


d.rectangle([28, 60, 34, 300], fill=GOLD)
label = "自研工具 · 剪贴板考古镜"
x = 52
for ch in label:
    d.text((x, 62), ch, font=fcjk(15), fill=GOLD)
    x += d.textlength(ch, font=fcjk(15)) + 3

d.text((52, 96), "「你剪贴板里没秘密。」", font=fcjk(38), fill=WHITE)
d.text((52, 150), "「——日志记了 11603 行。」", font=fcjk(34), fill=GOLD)

d.text((52, 232), "3 层痕迹 · 16 类判决 · 64 项自测全绿", font=fcjk(20), fill=GREEN)
d.text((52, 276), "只读元数据 · 不读内容 · 零联网 · 单文件零依赖", font=fcjk(16), fill=GREY)

d.text((632, 92), "11603", font=fmono(46), fill=RED)
d.text((648, 156), "24h 剪贴板日志行数", font=fcjk(20), fill=GREY)
d.rectangle([634, 210, 872, 212], fill="#30363d")
d.text((641, 226), "11 次", font=fcjk(30), fill=GOLD)
d.text((731, 234), "读板进程翻车", font=fcjk(18), fill=GREY)

d.rectangle([0, 344, W, H], fill="#010409")
d.text((52, 352), "clipdump v1.0.0 · Cmd+C 一下,系统侧埋了三层账,终于有人翻给你看", font=fcjk(17), fill=WHITE)

out = os.path.expanduser("~/Desktop/clipdump_cover.png")
img.save(out)
print("saved", out)
