#!/usr/bin/env python3
"""clipdump 证据图生成器：capture/*.txt → shots/*.png（macOS 窗框 + One Dark）。
铁律：数字+中文混排整串黑体；画布越界守卫；内容 100% 来自真实运行输出。"""
from PIL import Image, ImageDraw, ImageFont
import os

HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(HERE, "shots")
CAP = os.path.join(HERE, "capture")
os.makedirs(OUT, exist_ok=True)

W, H = 1200, 675
BG, BAR, LINE = "#1b1d23", "#2a2d35", "#0d1117"
GREEN, WHITE, GREY, RED, GOLD, BLUE = "#98c379", "#e6edf3", "#8b949e", "#e06c75", "#e5c07b", "#61afef"
HEI = "/System/Library/Fonts/STHeiti Medium.ttc"
MONO = "/System/Library/Fonts/Menlo.ttc"

_fc = {}


def F(size, mono):
    key = (size, mono)
    if key not in _fc:
        _fc[key] = ImageFont.truetype(MONO if mono else HEI, size)
    return _fc[key]


def has_cjk(t):
    return any('\u2e80' <= ch <= '\u9fff' for ch in t)


def shot(name, lines, title="clipdump — zsh"):
    img = Image.new("RGB", (W, H), BG)
    d = ImageDraw.Draw(img)
    d.rectangle([0, 0, W, 44], fill=BAR)
    d.ellipse([24, 15, 36, 27], fill="#ff5f57")
    d.ellipse([44, 15, 56, 27], fill="#febc2e")
    d.ellipse([64, 15, 76, 27], fill="#28c840")
    tw = d.textlength(title, font=F(16, False))
    d.text(((W - tw) / 2, 13), title, font=F(16, False), fill="#8b90a0")
    d.rectangle([0, 44, W, 46], fill=LINE)
    y = 74
    for text, color, size, mono in lines:
        if text:
            font = F(size, mono and not has_cjk(text))
            d.text((52, y), text, font=font, fill=color)
        y += int(size * 1.72)
    if lines:
        bottom = y - int(lines[-1][2] * 1.72) + lines[-1][2]
        assert bottom <= 665, name + " overflow bottom=%d" % bottom
    img.save(os.path.join(OUT, name + ".png"))
    print("shot", name, "OK", len(lines), "lines, bottom y=", y)


def cap(fn):
    return open(os.path.join(CAP, fn + ".txt"), encoding="utf-8").read().rstrip().splitlines()


def color_rule(s):
    t = s.strip()
    if t.startswith("═") or t.startswith("clipdump") or t.startswith("判决"):
        return GOLD
    if "FAIL" in t or "!!!" in t:
        return RED
    if "PASS" in t or "passed" in t:
        return GREEN
    if t.startswith("$") or t.startswith("#") or t.startswith("python3"):
        return BLUE
    if "[T2]" in t or "漂移" in t or "clipdump 漂移对比" in t:
        return GOLD
    if "[T1]" in t or "挂" in t:
        return WHITE
    return GREY


def cap_lines(lines, size):
    return [(ln, color_rule(ln), size, True) for ln in lines]


# 1. 沙箱演示（fixture 驱动，9 类判决全触发）
demo = cap("cd_demo")
shot("01_demo", cap_lines(demo, 14), "python3 clipdump.py --demo · 沙箱夹具 · 不碰真机")

# 2. 真机全量扫描（11603 行日志 / 11 次读板翻车 / Spotlight 盯梢）
live = cap("cd_live")
shot("02_live", cap_lines(live, 15), "python3 clipdump.py · 真机 · 三层只读盘点 · 106 秒")

# 3. JSON 机器可读
js = cap("cd_json")
body = [("$ python3 clipdump.py --json   # 每层证据独立成键，直接喂给脚本", BLUE, 16, True)]
body += cap_lines(js[:16], 15)
shot("03_json", body, "clipdump --json · 机器可读输出（节选）")

# 4. 基线漂移对账
cmp_lines = cap("cd_compare")
body = [("$ python3 clipdump.py --dump-dir out        # 存基线（进程名已脱敏）", BLUE, 16, True),
        ("$ python3 clipdump.py --baseline out/baseline.json --compare now.json", BLUE, 16, True)]
body += cap_lines(cmp_lines, 17)
shot("04_compare", body, "基线漂移对账 · 交接前后剪贴板行为 diff")

# 5. 自测全绿（64 项）
st = cap("cd_selftest")
body = [("$ python3 clipdump.py --selftest   # 64 项不变量一次跑全", BLUE, 18, True)]
body += cap_lines(st[-6:], 16)
shot("05_selftest", body, "clipdump --selftest · fixture 驱动零真机依赖")

# 6. 只读保证（隐私姿态，来自 README 实文）
priv = [
    ("只读三层，内容一个字节都不取：", WHITE, 20, False),
    ("", None, 8, True),
    ("clipboard info      → 类型名 + 字节数（不碰数据）", GREY, 18, True),
    ("JXA 元数据          → changeCount / 条目数 / 类型清单", GREY, 18, True),
    ("log show            → 更新账本 + 读板允许/拒绝记录", GREY, 18, True),
    ("", None, 8, True),
    ("不调 pbcopy / pbpaste，不碰 NSPasteboard 写 API", GREEN, 18, True),
    ("--dump-dir 导出物进程名/URL/路径全部脱敏", GREEN, 18, True),
    ("判决是情报不是清理指令：危不危由你判断", GOLD, 18, True),
]
shot("06_privacy", priv, "clipdump 只读保证 · 隐私姿态三不原则")

print("ALL SHOTS ->", OUT)
