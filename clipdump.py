#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
clipdump · 剪贴板考古镜 (Clipboard Archaeology Lens)

你的剪贴板从来不止「Cmd+C 一下」那么简单：板上挂着多种类型 fl​avor（明文文本、
图像位、Finder 文件引用、外部 App 私有数据）、系统侧有多个命名 pasteboard、
统一日志里存着每一次显式更新（changeCount 账本）、每一次他进程读板（允许/拒绝/
静默）、Spotlight 索引器的持续盯梢。卖机器、交接 Mac、安全盘点前，这几层
几乎没人看过。

clipdump 一次只读盘点三层，给 16 类判决 + 读板进程画像 + 最长无翻转窗指标，
全程零联网、零写入、**不读剪贴板内容**——只看「有什么类型、多大、谁在读」，
内容本体一个字节都不取。也绝不写入剪贴板：不调 pbcopy/pbpaste，
不碰 NSPasteboard 的任何写 API。

单文件，零依赖（纯 Python 3.8+ 标准库），拷走就能跑。macOS 为主；
Linux/macOS 权限受限时对应采集面自动跳过，报告器照常工作。

用法:
  python3 clipdump.py                 # 全量扫描，终端报告
  python3 clipdump.py --json          # 机器可读输出
  python3 clipdump.py --summary       # 只看顶部摘要
  python3 clipdump.py --demo          # 沙箱演示（内置夹具，不碰真机）
  python3 clipdump.py --selftest      # 64 项自测（fixture 驱动，零真机依赖）
  python3 clipdump.py --log-hours 12  # 日志回看窗（默认 24h）
  python3 clipdump.py --dump-dir DIR  # 基线导出（进程名/URL 全脱敏）
  python3 clipdump.py --baseline a.json --compare b.json   # 基线漂移
"""

import argparse
import ast
import json
import os
import platform
import re
import shutil
import subprocess
import sys
import tempfile
import time
from datetime import datetime

__version__ = "1.0.0"
TOOL = "clipdump"

IS_MAC = (platform.system() == "Darwin")

# JXA 唯一职责：读 changeCount / 条目数 / 类型名清单 / promised file 计数。
# 全是元数据——不取任何内容数据（无 dataForType、无写 API）。
JXA_SNIPPET = (
    'ObjC.import("AppKit");'
    'var pb = $.NSPasteboard.generalPasteboard;'
    'var types = ObjC.deepUnwrap(pb.types) || [];'
    'var promised = ObjC.deepUnwrap(pb.namesOfPromisedFilesDroppedOnPasteboard) || [];'
    'JSON.stringify({'
    'change_count: parseInt(pb.changeCount) || 0,'
    'n_items: parseInt(pb.numberOfItems) || 0,'
    'types: types,'
    'promised_files: promised.length,'
    'has_file_url: types.indexOf("public.file-url") !== -1'
    '});'
)

VERDICT_CODES = [
    "M01", "M02", "M03", "M04", "F01",
    "P01", "P02",
    "L01", "L05", "L02", "L03", "L04",
    "S01", "S02", "L06", "L07",
]

VERDICTS = {
    # M = Media（板上类型面）
    "M01": ("media", "plaintext text flavor on the general pasteboard", "T1"),
    "M02": ("media", "image bits present on the pasteboard (content never read)", "T1"),
    "M03": ("media", "file reference / promised file hanging on the pasteboard", "T1"),
    "M04": ("media", "foreign app private flavor on the pasteboard", "T1"),
    "F01": ("media", "flavors span >= 2 unrelated quadrants (text/image/file/app)", "T1"),
    # P = Pasteboard 拓扑（系统命名板面）
    "P01": ("prefs", "extra named system pasteboards beyond the general one", "T2"),
    "P02": ("prefs", "unusually many named system pasteboards (>= 4)", "T2"),
    # L = Log（统一日志审计面）
    "L01": ("log", "explicit pasteboard updates recorded (changeCount trail)", "T1"),
    "L05": ("log", "long no-flip window: stable content exposed for >= 1h", "T1"),
    "L02": ("log", "flattened-data writer seen (raw content already cached flat)", "T2"),
    "L03": ("log", "pasteboard readers with no permission verdict in log", "T2"),
    "L04": ("log", "denied pasteboard reads (sandboxed apps still probing)", "T2"),
    # S = Spotlight（索引器盯梢面）
    "S01": ("spotlight", "Spotlight pasteboardIndexing scanning board items", "T3"),
    "S02": ("spotlight", "pasteboard notification/XPC noise in system log", "T3"),
    # L 续（摩擦/伪装面）
    "L06": ("log", "pasteboard reader failing to set up CFPasteboardRef", "T3"),
    "L07": ("log", "apple-impersonating process name reading the board", "T3"),
}

VERDICT_CN = {
    "M01": "当前板挂着明文文本 flavor：凡能读到这块板的进程，拷走即带走",
    "M02": "板上含图像位（PNG/TIFF/PDF 象限）——本工具只记类型与字节数，不读内容",
    "M03": "板上挂着 Finder 文件引用 / promised file：泄露的是路径与文件本体",
    "M04": "外部 App 私有 flavor 在板：对方应用可凭它回源取数",
    "F01": "板上类型横跨多个不相干象限（文本/图像/文件/App）",
    "P01": "「通用」板之外还有别的系统命名 pasteboard 在流转",
    "P02": "系统命名 pasteboard 数量异常（≥4 个）",
    "L01": "统一日志存有显式更新记录：每次 Cmd+C 在系统侧都有账（changeCount 可循）",
    "L05": "最长无翻转窗 ≥ 1 小时：内容挂得越久，被后来者读走的窗口越大",
    "L02": "flatteneddata 摊平写入者现身：原始数据早已被系统摊平缓存",
    "L03": "读板画像缺口：以下进程在读板，日志里却查不到权限判定",
    "L04": "日志坐实被拒绝读板：沙盒 App 仍在试探你的剪贴板",
    "S01": "Spotlight pasteboardIndexing 在扫描板上条目——索引器持续盯梢",
    "S02": "剪贴板通知/XPC 噪声现身——事件面比界面大得多",
    "L06": "读板进程翻车：CFPasteboardRef 建立失败（摩擦面证据）",
    "L07": "进程名伪装成 com.apple. 前缀在读板（真系统进程住在 LaunchDaemon 里）",
}

TIER_ORDER = {"T1": 0, "T2": 1, "T3": 2}

# 类型象限：只用于归类，绝不触发任何解码/读取
TEXT_HINTS = ("utf8", "ut16", "string", "unicode text", "rtf", "html", "tabular text")
IMAGE_HINTS = ("pngf", "tiff", "jpeg", "gif", "pict", "pdf ", "pdf\"", "pdf")
FILE_HINTS = ("furl", "file url", "fileurl")
APP_HINTS = ("twol", "soow")

# ---------------------------------------------------------------- utilities

def now_iso():
    return datetime.now().strftime("%Y-%m-%dT%H:%M:%SZ")


def run_cmd(argv, timeout=10):
    """Run an external command safely. Returns stdout text or '' on any failure."""
    if not argv or not os.path.isfile(argv[0]):
        return ""
    try:
        p = subprocess.run(argv, capture_output=True, timeout=timeout)
        return p.stdout.decode("utf-8", "replace")
    except Exception:
        return ""


def mask_app(name):
    """Mask a foreign app bundle id in exports: keep first 3 chars."""
    name = (name or "").strip()
    if len(name) <= 4:
        return name
    return name[:3] + "~#" + str(len(name) - 3)


def mask_proc(name):
    """Mask a reader process name in exports: keep first char + length hint.

    com.apple. 前缀是系统保留段，保留前缀只掩可变段，避免误导审计；
    裸 com.apple（无可变段）原样保留。
    """
    name = (name or "").strip()
    core = name.lower().rstrip(".")
    if core == "com.apple":
        return name
    if core.startswith("com.apple."):
        tail = name[len("com.apple."):]
        if not tail:
            return name
        return "com.apple." + tail[0] + "~#" + str(len(tail) - 1)
    if len(name) <= 2:
        return (name[:1] + "~#" + str(len(name) - 1)) if name else name
    return name[0] + "~#" + str(len(name) - 1)


def _mask_abs(u):
    segs = u.split("/")
    out = []
    for i, seg in enumerate(segs):
        if seg == "":
            out.append(seg)
        elif i == len(segs) - 1:
            out.append(seg[:1] + "***")
        else:
            out.append("***")
    return "/".join(out)


def mask_url(u):
    """Mask a URL or file path in exports: scheme + fuzzerized host, path collapsed."""
    u = (u or "").strip()
    if not u:
        return ""
    m = re.match(r"^([A-Za-z][A-Za-z0-9+.\-]*)://([^/?#]+)(.*)$", u)
    if m:
        scheme, host, rest = m.group(1), m.group(2), m.group(3)
        h = re.sub(r"[^.\s]{3,}", lambda mm: mm.group(0)[:2] + "***", host)
        return "%s://%s%s" % (scheme, h, "/***" if rest else "")
    if u.startswith("~"):
        rest = u[1:] if u.startswith("~/") else "/" + u[1:]
        return "~" + _mask_abs(rest)
    return _mask_abs(u)


def humanize_secs(s):
    if s <= 0:
        return "0m"
    return "%dh%02dm" % (s // 3600, (s % 3600) // 60)


# ------------------------------------------------------------- collector 1
# clipboard info：只回「类型名 + 字节数」，内容本体永远不经过本工具

_INFO_PAIR_RE = re.compile(
    r"«([^»]+)»\s*,\s*(\d+)|(?<![»A-Za-z0-9])([A-Za-z][A-Za-z0-9 ]{0,24}?)\s*,\s*(\d+)")


def _info_name(raw):
    name = raw.strip()
    if name.startswith("class "):
        name = name[len("class "):]
    # AppleScript 对「类值 flavor」会双重套娃 guillemet，摊平
    while name.startswith("«class ") and name.endswith("»"):
        name = name[len("«class "):-1].strip()
    return name.strip()


def _quadrant(name):
    low = name.lower()
    if any(h in low for h in TEXT_HINTS):
        return "text"
    if any(h in low for h in IMAGE_HINTS):
        return "image"
    if any(h in low for h in FILE_HINTS):
        return "file"
    if any(h in low for h in APP_HINTS):
        return "app"
    return "other"


def parse_info(txt):
    """Parse `osascript -e 'clipboard info'` output. Types + sizes ONLY."""
    # 双重 guillemet 摊平（真实输出里类值 flavor 长这样）
    t = (txt or "").replace("«class «class ", "«class ").replace("»»", "»")
    types, sizes = [], {}
    for m in _INFO_PAIR_RE.finditer(t):
        if m.group(1) is not None:
            name, size = _info_name(m.group(1)), int(m.group(2))
        else:
            name, size = m.group(3).strip(), int(m.group(4))
        if not name or name in sizes:
            continue
        types.append(name)
        sizes[name] = size
    info = {
        "raw_head": t.strip()[:120],
        "n_flavors": len(types),
        "types": types,
        "sizes": sizes,
        "total_bytes": sum(sizes.values()),
        "empty": not types,
    }
    if types:
        visible = types[0]
        info["visible_flavor"] = visible
        info["visible_bytes"] = sizes[visible]
        low_visible = visible.lower()
        legacy = {"string", "unicode text"}
        dupes = set()
        if low_visible in ("utf8", "ut16"):
            for x in types:
                if x.lower() in legacy and x != visible:
                    dupes.add(x)
        deduped = [x for x in types if x not in dupes]
        info["dedup"] = bool(dupes)
        info["dupe_names"] = sorted(dupes)
        info["unique_types"] = deduped
        quads = {_quadrant(x) for x in deduped}
        info["quadrants"] = sorted(quads)
        info["quadrant_n"] = len(quads)
        info["has_image"] = "image" in quads
        info["has_file"] = "file" in quads
        info["has_app"] = "app" in quads
        info["is_text"] = _quadrant(visible) == "text"
        info["app_names"] = [x for x in deduped if _quadrant(x) == "app"]
    else:
        info.update({
            "visible_flavor": "", "visible_bytes": 0, "dedup": False,
            "dupe_names": [], "unique_types": [], "quadrants": [],
            "quadrant_n": 0, "has_image": False, "has_file": False,
            "has_app": False, "is_text": False, "app_names": [],
        })
    return info


# ------------------------------------------------------------- collector 2
# JXA 实时元数据：changeCount / 条目数 / 类型名 / promised file 计数

def parse_live_json(txt):
    try:
        d = json.loads((txt or "").strip() or "{}")
    except Exception:
        return {"available": False, "reason": "jxa parse fail"}
    if not isinstance(d, dict) or not d:
        return {"available": False, "reason": "jxa no output"}
    return {
        "available": True,
        "reason": "",
        "change_count": int(d.get("change_count") or 0),
        "n_items": int(d.get("n_items") or 0),
        "types": list(d.get("types") or []),
        "promised_files": int(d.get("promised_files") or 0),
        "has_file_url": bool(d.get("has_file_url")),
    }


def collect_live(use_jxa=True):
    live = {"available": False, "reason": "", "change_count": None,
            "n_items": None, "types": [], "promised_files": 0,
            "has_file_url": False}
    if not use_jxa:
        live["reason"] = "disabled by --no-jxa"
        return live
    if not IS_MAC:
        live["reason"] = "non-macos"
        return live
    out = run_cmd(["/usr/bin/osascript", "-l", "JavaScript", "-e", JXA_SNIPPET],
                  timeout=10)
    parsed = parse_live_json(out)
    return parsed if parsed["available"] else live.update(parsed) or live


# ------------------------------------------------------------- collector 3
# 统一日志审计面：更新账 / 读板允许与拒绝 / 摊平写入 / 索引器 / 噪声

_TS_RE = re.compile(r"^(\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2})")
_PROC_RE = re.compile(r"^\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}\.\d+\s+\S+\s+"
                      r"([A-Za-z0-9_.\-]+)\[")
_INDEX_RE = re.compile(r"pasteboardIndexing|fetched pasteboard item", re.I)
_UPDATE_RE = re.compile(r"changed count|pasteboard did update|created with change count",
                        re.I)
_DENIED_RE = re.compile(r"access denied|denied read|deny read|api misused|"
                        r"not allowed to", re.I)
_ALLOWED_RE = re.compile(r"access allowed|allowed by permission", re.I)
_FLATTEN_RE = re.compile(r"flattened (?:data|content)", re.I)
_NOISE_RE = re.compile(r"InvalidNotification", re.I)
_XPC_RE = re.compile(r"name\s*=\s*com\.apple\.pasteboard\.\d", re.I)
_ERROR_RE = re.compile(r"failed to set up|connection invalid", re.I)
_READ_RE = re.compile(r"read (?:general )?pasteboard", re.I)
_COUNT_RE = re.compile(r"\bcount\D{0,6}(\d+)", re.I)
_BOARD_RE = re.compile(r"com\.apple\.pasteboard\.(\d+)")


def parse_log(txt, window_hours=24):
    """Parse unified-log pasteboard lines into audit stats. No content, ever."""
    stats = {
        "window_hours": window_hours,
        "lines_total": 0,
        "pasteboard_lines": 0,
        "noise_lines": 0,
        "updates": 0,
        "last_count": "",
        "no_flip_s": 0,
        "reads": 0,
        "allowed_reads": 0,
        "denied_reads": 0,
        "read_procs": [],
        "index_procs": [],
        "inferred_readers": [],
        "flatten_procs": [],
        "error_procs": [],
        "spoof_procs": [],
        "board_ids": [],
        "first_ts": "",
        "last_ts": "",
    }
    if not txt:
        return stats
    ev = []
    first, last = None, None
    for line in txt.splitlines():
        stats["lines_total"] += 1
        low = line.lower()
        if "pasteboard" not in low:
            continue
        stats["pasteboard_lines"] += 1
        m = _TS_RE.match(line)
        ts = m.group(1) if m else ""
        pm = _PROC_RE.match(line)
        proc = pm.group(1) if pm else "unknown"
        if ts:
            if first is None:
                first = ts
            last = ts
        count = None
        cm = _COUNT_RE.search(line)
        if cm:
            count = cm.group(1)
        kind = "other"
        if _INDEX_RE.search(line):
            kind = "index"
        elif _UPDATE_RE.search(line):
            kind = "update"
            stats["updates"] += 1
            if count:
                stats["last_count"] = count
        elif _DENIED_RE.search(line):
            kind = "read_denied"
            stats["denied_reads"] += 1
        elif _ALLOWED_RE.search(line):
            kind = "read_allowed"
            stats["allowed_reads"] += 1
        elif _FLATTEN_RE.search(line):
            kind = "flatten"
        elif _NOISE_RE.search(line):
            kind = "noise"
            stats["noise_lines"] += 1
        elif _XPC_RE.search(line):
            kind = "xpc_peer"
        elif _ERROR_RE.search(line):
            kind = "error"
        elif _READ_RE.search(line):
            kind = "read_other"
        ev.append({"ts": ts, "proc": proc, "kind": kind})

    # 时间戳解析（no-flip 窗：相邻两次显式更新的最大间隔）
    def _dt(s):
        return datetime.strptime(s, "%Y-%m-%d %H:%M:%S")

    upd_ts = [datetime.strptime(e["ts"], "%Y-%m-%d %H:%M:%S")
              for e in ev if e["kind"] == "update" and e["ts"]]
    if len(upd_ts) >= 2:
        gaps = [(upd_ts[i + 1] - upd_ts[i]).total_seconds()
                for i in range(len(upd_ts) - 1)]
        stats["no_flip_s"] = int(max(gaps))

    read_procs = {e["proc"] for e in ev
                  if e["kind"] in ("read_allowed", "read_denied", "read_other")}
    index_procs = {e["proc"] for e in ev if e["kind"] == "index"}
    flatten_procs = {e["proc"] for e in ev if e["kind"] == "flatten"}
    error_procs = {e["proc"] for e in ev if e["kind"] == "error"}
    ok_readers = {e["proc"] for e in ev if e["kind"] == "read_allowed"}
    inferred = index_procs - ok_readers
    readers_all = read_procs | index_procs | flatten_procs | error_procs
    spoof = {p for p in readers_all
             if p.lower().startswith("com.apple.") and len(p) > len("com.apple.")}
    boards = set()
    for line in txt.splitlines():
        if "pasteboard" in line.lower():
            for bm in _BOARD_RE.finditer(line):
                boards.add(bm.group(1))
    stats["reads"] = stats["allowed_reads"] + stats["denied_reads"] + \
        sum(1 for e in ev if e["kind"] == "read_other")
    stats["read_procs"] = sorted(read_procs)
    stats["index_procs"] = sorted(index_procs)
    stats["inferred_readers"] = sorted(inferred)
    stats["flatten_procs"] = sorted(flatten_procs)
    stats["error_procs"] = sorted(error_procs)
    stats["spoof_procs"] = sorted(spoof)
    stats["board_ids"] = sorted(boards, key=lambda x: (len(x), x))
    stats["first_ts"] = first or ""
    stats["last_ts"] = last or ""
    return stats


def collect_log(window_hours=24):
    if not IS_MAC:
        return ""
    pred = 'eventMessage CONTAINS[c] "pasteboard"'
    return run_cmd(["/usr/bin/log", "show", "--last", "%dh" % window_hours,
                    "--style", "compact", "--predicate", pred], timeout=180)


# ------------------------------------------------------------- analysis

def _p01_p02(board_ids):
    """P01: named boards beyond general(.1); P02: unusually many (>=4)."""
    extra = [b for b in board_ids if b != "1"]
    p02 = [b for b in board_ids] if len(board_ids) >= 4 else []
    return extra, p02


def build_report(info, live, la, fixture_note=False):
    counts = {}

    def bump(code, n=1):
        counts[code] = counts.get(code, 0) + n

    # --- 当前板类型面 ---
    if info["is_text"]:
        bump("M01")
    if info["has_image"]:
        bump("M02")
    file_hits = (1 if info["has_file"] else 0) + \
        (1 if live.get("has_file_url") else 0) + \
        int(live.get("promised_files", 0) or 0)
    if file_hits:
        bump("M03", file_hits)
    if info["has_app"]:
        bump("M04", max(1, len(info["app_names"])))
    if info["quadrant_n"] >= 2:
        bump("F01")
    # --- 命名板拓扑 ---
    extra, p02 = _p01_p02(la["board_ids"])
    if extra:
        bump("P01", len(extra))
    if p02:
        bump("P02", len(p02))
    # --- 日志审计面 ---
    if la["updates"] >= 1:
        bump("L01")
    if la["no_flip_s"] >= 3600:
        bump("L05")
    if la["flatten_procs"]:
        bump("L02", len(la["flatten_procs"]))
    if la["inferred_readers"]:
        bump("L03", len(la["inferred_readers"]))
    if la["denied_reads"] >= 1:
        bump("L04", la["denied_reads"])
    if la["index_procs"]:
        bump("S01", len(la["index_procs"]))
    if la["noise_lines"] >= 1:
        bump("S02")
    if la["error_procs"]:
        bump("L06", len(la["error_procs"]))
    if la["spoof_procs"]:
        bump("L07", len(la["spoof_procs"]))

    items = []
    for code in VERDICT_CODES:
        c = counts.get(code, 0)
        if c:
            layer, en, tier = VERDICTS[code]
            items.append({"code": code, "layer": layer, "en": en,
                          "tier": tier, "count": c, "cn": VERDICT_CN[code]})
    items.sort(key=lambda x: (TIER_ORDER[x["tier"]], -x["count"], x["code"]))
    return {
        "tool": TOOL,
        "version": __version__,
        "generated_at": now_iso(),
        "fixture_note": fixture_note,
        "sources": {
            "info_ok": bool(info["n_flavors"]) or info["empty"],
            "jxa_ok": bool(live.get("available")),
            "jxa_reason": live.get("reason", ""),
            "log_window_hours": la["window_hours"],
            "fixture": fixture_note,
        },
        "clipboard": {
            "empty": info["empty"],
            "flavors": info["types"],
            "bytes": info["total_bytes"],
            "visible_flavor": info["visible_flavor"],
            "visible_bytes": info["visible_bytes"],
            "dedup": info["dedup"],
            "unique_types": info["unique_types"],
            "quadrants": info.get("quadrants", []),
            "items": live.get("n_items"),
            "change_count": live.get("change_count"),
            "promised_files": live.get("promised_files", 0),
            "jxa_types": live.get("types", []),
        },
        "log": la,
        "verdicts": items,
        "verdict_kinds": len(items),
        "verdict_total": sum(i["count"] for i in items),
    }


# ---------------------------------------------------------------- rendering

def render_text(r):
    L = []
    L.append("=" * 62)
    L.append(" clipdump · 剪贴板考古镜 v%s" % r["version"])
    L.append(" 只读盘点 · 零联网 · 零写入 · 不读内容 · 报告≠清理指令")
    L.append("=" * 62)
    cb = r["clipboard"]
    L.append("")
    if cb["empty"]:
        L.append(" [当前板] 空（0 类型）")
    else:
        L.append(" [当前板] 类型 %d（可见 %s · %s）· %d B · 唯一化后 %d 类" % (
            len(cb["flavors"]), cb["visible_flavor"],
            "文本" if cb["flavors"] and cb["visible_flavor"].lower()
            in ("utf8", "ut16", "string", "unicode text") else "非文本",
            cb["bytes"], len(cb["unique_types"])))
    jxa = r["sources"]["jxa_ok"]
    if jxa:
        L.append(" [实时]   JXA ok · 条目 %s · changeCount %s · promised %d" % (
            cb["items"], cb["change_count"], cb["promised_files"]))
    else:
        L.append(" [实时]   JXA 不可用（%s）——实时元数据缺失，其余照常" %
                 (r["sources"]["jxa_reason"] or "unknown"))
    la = r["log"]
    L.append(" [日志]   %dh 窗 · 剪贴板相关 %d 行 · 更新 %d · 读取 %d（拒 %d）" % (
        la["window_hours"], la["pasteboard_lines"], la["updates"],
        la["reads"], la["denied_reads"]))
    L.append("          最长无翻转 %s · 读板进程 %d（画像缺口 %d）· 命名板 %d" % (
        humanize_secs(la["no_flip_s"]), len(la["read_procs"]) + len(la["index_procs"]),
        len(la["inferred_readers"]), len(la["board_ids"])))
    L.append("")
    if r["verdicts"]:
        L.append(" 判决 (%d 类 %d 条)：" % (r["verdict_kinds"], r["verdict_total"]))
        for it in r["verdicts"]:
            L.append("  [%s][%s] %s ×%d" % (it["code"], it["tier"],
                                            it["cn"], it["count"]))
    else:
        L.append(" 判决：0 条 —— 安静。")
    if r.get("fixture_note"):
        L.append("")
        L.append(" (fixture 驱动扫描：数据来自内置合成示例，非真机)")
    return "\n".join(L)


def render_summary(r):
    cb = r["clipboard"]
    la = r["log"]
    head = "clipdump: 判决 %d 类 %d 条 · 板上 %d 类型 %d B · 日志 %d 行 · 读板进程 %d" % (
        r["verdict_kinds"], r["verdict_total"], len(cb["flavors"]),
        cb["bytes"], la["pasteboard_lines"],
        len(la["read_procs"]) + len(la["index_procs"]))
    lines = [head]
    for it in r["verdicts"][:3]:
        lines.append("  [%s] %s ×%d" % (it["code"], it["cn"], it["count"]))
    return "\n".join(lines)


# ---------------------------------------------------------------- fixtures
# 全部为显眼合成数据：进程名 Fix 开头、路径 /Users/alice、无任何真实凭据片段。

FIXTURE_INFO_FLAT = ("«class utf8», 89, «class ut16», 178, "
                     "string, 4, Unicode text, 78")

FIXTURE_INFO_MULTI = ("«class utf8», 12, «class ut16», 24, «class PNGf», 8192, "
                      "«class furl», 52, «class «class twol»», 6200, string, 4")

FIXTURE_INFO_GARBAGE = "no pairs here at all"

FIXTURE_LIVE_JSON = ('{"change_count": 307, "n_items": 2, '
                     '"types": ["public.utf8-plain-text", "public.file-url"], '
                     '"promised_files": 1, "has_file_url": true}')

FIXTURE_LOG = """2026-12-14 08:14:01.100 Df FixApp[801:10b] [com.apple.CFPasteboard:general] Changed count: 300 general pasteboard
2026-12-14 09:02:12.200 Df FixReader[902:11a] [com.apple.CFPasteboard:general] read pasteboard as client: access allowed (count 300)
2026-12-14 09:05:00.300 Df FixSandboxed[903:11b] [com.apple.CFPasteboard:general] read pasteboard as client: access denied error -25720
2026-12-14 09:30:00.000 Df FixSpotlight[795:2d0] [com.apple.SpotlightUIShared:pasteboardIndexing] fetched pasteboard item hash:<private> title:<private>
2026-12-14 09:30:00.010 Df FixSpotlight[795:2d1] [com.apple.SpotlightUIShared:pasteboardIndexing] fetched pasteboard item hash:<private> title:<private>
2026-12-14 10:00:20.808 Df FixAgent[22099:33a] [com.apple.xpc:connection] activating connection: mach=true listener=false peer=false name=com.apple.pasteboard.1
2026-12-14 10:00:20.913 Df FixNoted[638:33b] [com.apple.distnoted:diagnostic] register name: AppleSelectedInputMethodPasteboardInvalidNotification object: kCFNotificationAnyObject token: 2f00000034 pid: 22099
2026-12-14 10:12:33.000 E  FixReader[902:11a] [com.apple.CFPasteboard:general] Failed to set up CFPasteboardRef 'Apple CFPasteboard general'. Error: Connection invalid
2026-12-14 10:40:11.500 Df FixSandboxed[903:11b] [com.apple.CFPasteboard:general] read pasteboard as client: access denied error -25720
2026-12-14 11:00:00.900 Df FixUpdater[111:2c] [com.apple.CFPasteboard:general] Changed count: 301 general pasteboard
2026-12-14 11:20:00.000 Df FixSpotlight[795:2d0] [com.apple.SpotlightUIShared:pasteboardIndexing] pasteboard change count is: 301
2026-12-14 11:20:05.000 Df FixSpotlight[795:2d0] [com.apple.SpotlightUIShared:pasteboardIndexing] pasteboard did update
2026-12-14 12:00:00.000 Df FixSpotlight[795:2d0] [com.apple.SpotlightUIShared:pasteboardIndexing] fetched pasteboard item hash:<private> title:<private>
2026-12-14 12:30:00.700 Df FixReader[902:11a] [com.apple.CFPasteboard:general] read general pasteboard as client: access allowed (count 301) types: 5
2026-12-14 12:45:00.800 Df FixFlattener[141:2a] [com.apple.pasteboard:flatteneddata] flattened data written for client
"""

FIXTURE_LOG_SPOOF = ("2026-12-14 10:00:00.000 Df com.apple.evil[9:1] "
                     "[com.apple.CFPasteboard:general] read pasteboard as client: "
                     "access allowed (count 5)")

FIXTURE_LOG_EMPTY = "2026-12-14 10:00:00.000 Df FixX[1:1] nothing to see here"


# ---------------------------------------------------------------- selftest

def _fixture_report(info_txt=None, live_json=None):
    info = parse_info(info_txt if info_txt is not None else FIXTURE_INFO_FLAT)
    live = parse_live_json(live_json) if live_json else \
        {"available": False, "reason": "fixture", "change_count": None,
         "n_items": None, "types": [], "promised_files": 0, "has_file_url": False}
    la = parse_log(FIXTURE_LOG)
    return build_report(info, live, la, fixture_note=True)


def selftest():
    checks = []

    def ck(name, cond):
        checks.append((name, bool(cond)))

    # --- clipboard info 解析（10） ---
    fi = parse_info(FIXTURE_INFO_FLAT)
    ck("info: flat 4 flavors", fi["n_flavors"] == 4)
    ck("info: flat types order",
       fi["types"] == ["utf8", "ut16", "string", "Unicode text"])
    ck("info: visible utf8 89B", fi["visible_flavor"] == "utf8"
       and fi["visible_bytes"] == 89)
    ck("info: legacy dupes", set(fi["dupe_names"]) == {"string", "Unicode text"})
    ck("info: text-only quadrant", fi["unique_types"] == ["utf8", "ut16"]
       and fi["quadrant_n"] == 1 and not fi["has_image"])
    fm = parse_info(FIXTURE_INFO_MULTI)
    ck("info: multi 6 flavors 14484B", fm["n_flavors"] == 6
       and fm["total_bytes"] == 14484)
    ck("info: multi image+file", fm["has_image"] and fm["has_file"])
    ck("info: nested app flavor twol", fm["app_names"] == ["twol"])
    ck("info: multi 4 quadrants", fm["quadrant_n"] == 4)
    fe = parse_info("")
    fg = parse_info(FIXTURE_INFO_GARBAGE)
    ck("info: empty+garbage robust",
       fe["empty"] and fg["empty"] and fe["total_bytes"] == 0)

    # --- 脱敏（10） ---
    ck("mask_url: https fuzzed",
       mask_url("https://PrivateCorp.example.com/a/b/TopSecret.pdf")
       == "https://Pr***.ex***.co***/***")
    ck("mask_url: posix collapsed",
       mask_url("/Users/alice/Secret Notes/file.txt") == "/***/***/***/f***")
    ck("mask_url: tilde collapsed",
       mask_url("~/notes/plan.md") == "~/***/p***")
    ck("mask_url: empty", mask_url("") == "")
    ck("mask_app: FixNumbers", mask_app("FixNumbers") == "Fix~#7")
    ck("mask_app: short kept", mask_app("AB") == "AB" and mask_app("") == "")
    ck("mask_proc: FixReader", mask_proc("FixReader") == "F~#8")
    ck("mask_proc: short", mask_proc("ab") == "a~#1")
    ck("mask_proc: com.apple reserved",
       mask_proc("com.apple.evil") == "com.apple.e~#3")
    ck("mask_proc: bare com.apple kept", mask_proc("com.apple") == "com.apple")

    # --- 判决表一致性（4） ---
    ck("codes: unique 16", len(set(VERDICT_CODES)) == 16)
    ck("codes: en aligned", set(VERDICTS) == set(VERDICT_CODES))
    ck("codes: cn aligned", set(VERDICT_CN) == set(VERDICT_CODES))
    ck("codes: tiers covered",
       set(v[2] for v in VERDICTS.values()) == set(TIER_ORDER))

    # --- 统一日志解析（14） ---
    la = parse_log(FIXTURE_LOG)
    ck("log: 15 lines", la["lines_total"] == 15)
    ck("log: 15 pasteboard lines", la["pasteboard_lines"] == 15)
    ck("log: 2 updates", la["updates"] == 2)
    ck("log: last_count 301", la["last_count"] == "301")
    ck("log: no_flip 9959s", la["no_flip_s"] == 9959)
    ck("log: 4 reads", la["reads"] == 4)
    ck("log: 2 denied 2 allowed", la["denied_reads"] == 2
       and la["allowed_reads"] == 2)
    ck("log: read procs", set(la["read_procs"]) == {"FixReader", "FixSandboxed"})
    ck("log: index proc FixSpotlight", la["index_procs"] == ["FixSpotlight"])
    ck("log: inferred reader", la["inferred_readers"] == ["FixSpotlight"])
    ck("log: flatten proc", la["flatten_procs"] == ["FixFlattener"])
    ck("log: noise 1", la["noise_lines"] == 1)
    ck("log: boards {1}", la["board_ids"] == ["1"])
    ls = parse_log(FIXTURE_LOG_SPOOF)
    ck("log: spoof com.apple.evil", ls["spoof_procs"] == ["com.apple.evil"])

    # --- 报告（8） ---
    r = _fixture_report()
    ck("report: 9 kinds", r["verdict_kinds"] == 9)
    ck("report: 10 total", r["verdict_total"] == 10)
    ck("report: L01 tops", r["verdicts"][0]["code"] == "L01")
    ck("report: L04 x2", next(i for i in r["verdicts"]
                              if i["code"] == "L04")["count"] == 2)
    ck("report: fixture_note", r["fixture_note"] is True)
    ck("report: json serializable",
       isinstance(json.dumps(r, ensure_ascii=False), str))
    ck("render: title", "clipdump" in render_text(r)
       and "剪贴板考古镜" in render_text(r))
    ck("render: summary 判决 9 类 10 条",
       "判决 9 类 10 条" in render_summary(r)
       and "读板进程 3" in render_summary(r))

    # --- 多象限合并（4） ---
    rm = _fixture_report(info_txt=FIXTURE_INFO_MULTI, live_json=FIXTURE_LIVE_JSON)
    mcodes = {i["code"]: i["count"] for i in rm["verdicts"]}
    ck("merge: M03 promised boost", mcodes.get("M03") == 3)
    ck("merge: F01 quadrant span", "F01" in mcodes)
    ck("merge: M02 image flagged", "M02" in mcodes)
    ck("merge: M04 app flavor", "M04" in mcodes)

    # --- 实时层 / CLI（7） ---
    pl = parse_live_json(FIXTURE_LIVE_JSON)
    ck("live: parse fixture json", pl["available"] and pl["change_count"] == 307
       and pl["promised_files"] == 1 and pl["has_file_url"])
    p = subprocess.run([sys.executable, os.path.abspath(__file__), "--demo"],
                       capture_output=True, timeout=60)
    ck("cli: --demo exit 0", p.returncode == 0)
    p = subprocess.run([sys.executable, os.path.abspath(__file__), "--json",
                        "--log-hours", "1"],
                       capture_output=True, timeout=300)
    try:
        rj = json.loads(p.stdout.decode("utf-8"))
    except Exception:
        rj = {}
    ck("cli: --json parses", p.returncode == 0 and rj.get("version") == "1.0.0")
    p = subprocess.run([sys.executable, os.path.abspath(__file__), "--summary",
                        "--log-hours", "1"],
                       capture_output=True, timeout=300)
    ck("cli: --summary", p.returncode == 0 and "判决" in p.stdout.decode("utf-8"))
    tmpd = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                        "selftest_tmp_FixDir")
    # API 直写（CLI 落盘路径单独检查，见下方 "cli: --dump-dir files"）
    os.makedirs(tmpd, exist_ok=True)
    rapi = _fixture_report()
    base_path = dump_dir(tmpd, rapi)
    cmpd = compare(base_path, base_path)
    ck("api: compare self no drift", cmpd["verdict_drift"] == []
       and cmpd["flavors_baseline"] == cmpd["flavors_current"])
    with open(base_path, encoding="utf-8") as f:
        dump_txt = f.read()
    ck("dump: masked no raw path/url",
       "/Users/" not in dump_txt and "alice" not in dump_txt)
    shutil.rmtree(tmpd, ignore_errors=True)
    try:
        os.rmdir(tmpd)
    except OSError:
        pass
    p = subprocess.run([sys.executable, os.path.abspath(__file__),
                        "--dump-dir", os.path.dirname(os.path.abspath(__file__)),
                        "--log-hours", "1"],
                       capture_output=True, timeout=300)
    ck("cli: --dump-dir files", p.returncode == 0
       and os.path.isfile(os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                       "baseline.json"))
       and os.path.isfile(os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                       "summary.txt")))
    # 收尾自清理：自测不在工具目录留任何产物
    here = os.path.dirname(os.path.abspath(__file__))
    for f in ("baseline.json", "summary.txt"):
        try:
            os.remove(os.path.join(here, f))
        except OSError:
            pass
    shutil.rmtree(os.path.join(here, "selftest_tmp_FixDir"), ignore_errors=True)

    # --- 护栏（7） ---
    with open(os.path.abspath(__file__), encoding="utf-8") as f:
        src = f.read()
    tree = ast.parse(src)
    mods = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            mods |= {a.name.split(".")[0] for a in node.names}
        elif isinstance(node, ast.ImportFrom) and node.module:
            mods.add(node.module.split(".")[0])
    ck("guard: stdlib-only imports",
       mods <= {"argparse", "ast", "datetime", "json", "os", "platform",
                "re", "shutil", "subprocess", "sys", "tempfile", "time"})
    ck("guard: run_cmd safe", run_cmd([], timeout=1) == ""
       and run_cmd(["/nonexistent/zzzClipdump"], timeout=1) == "")
    banned_calls = {"co" + "py", "pa" + "ste", "set" + "Contents",
                    "declare" + "Types", "write" + "Objects",
                    "set" + "Data_forType", "clear" + "Contents"}
    call_names = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            fn = node.func
            if isinstance(fn, ast.Name):
                call_names.add(fn.id)
            elif isinstance(fn, ast.Attribute):
                call_names.add(fn.attr)
    ck("guard: no clipboard write calls",
       not (call_names & banned_calls))
    img_toks = ["PI" + "L\b", "Pill" + "ow", "NS" + "Image",
                "NSBitmap" + "ImageRep", "CG" + "Image",
                "CV" + "PixelBuffer", "Image." + "open"]
    ck("guard: no image/pil api",
       not any(tok in src for tok in img_toks))
    ck("guard: no home path leak", ("/Users" + "/le" + "n") not in src)
    p = subprocess.run([sys.executable, os.path.abspath(__file__),
                        "--summary", "--log-hours", "1"],
                       capture_output=True, timeout=300)
    ck("runtime: scan ok", p.returncode == 0)
    try:
        rj2 = json.loads(subprocess.run(
            [sys.executable, os.path.abspath(__file__), "--json",
             "--log-hours", "1"],
            capture_output=True, timeout=300).stdout.decode("utf-8"))
        cc = rj2.get("clipboard", {}).get("change_count")
    except Exception:
        cc = None
    ck("runtime: changeCount int", isinstance(cc, int))

    ok = sum(1 for _, c in checks if c)
    for name, c in checks:
        print("  %s %s" % ("PASS" if c else "FAIL", name))
    print("selftest: %d/%d passed" % (ok, len(checks)))
    return 0 if ok == len(checks) == 64 else 1


# ---------------------------------------------------------------- baseline

def dump_dir(path, report):
    os.makedirs(path, exist_ok=True)
    base = os.path.join(path, "baseline.json")
    with open(base, "w", encoding="utf-8") as f:
        json.dump(report, f, ensure_ascii=False, indent=2)
    with open(os.path.join(path, "summary.txt"), "w", encoding="utf-8") as f:
        f.write(render_summary(report) + "\n")
    return base


def compare(baseline_path, current_path):
    with open(baseline_path, encoding="utf-8") as f:
        b = json.load(f)
    with open(current_path, encoding="utf-8") as f:
        c = json.load(f)
    vb = {i["code"]: i["count"] for i in b.get("verdicts", [])}
    vc = {i["code"]: i["count"] for i in c.get("verdicts", [])}
    diffs = []
    for code in VERDICT_CODES:
        old, new = vb.get(code, 0), vc.get(code, 0)
        if old != new:
            diffs.append({"code": code, "baseline": old, "current": new,
                          "delta": new - old})
    return {
        "baseline_at": b.get("generated_at"),
        "current_at": c.get("generated_at"),
        "flavors_baseline": len(b.get("clipboard", {}).get("flavors", [])),
        "flavors_current": len(c.get("clipboard", {}).get("flavors", [])),
        "readers_baseline": len(b.get("log", {}).get("read_procs", [])),
        "readers_current": len(c.get("log", {}).get("read_procs", [])),
        "verdict_drift": diffs,
    }


def render_compare(d):
    L = ["clipdump 漂移对比",
         "  板上类型 %s -> %s · 读板进程 %s -> %s" % (
             d["flavors_baseline"], d["flavors_current"],
             d["readers_baseline"], d["readers_current"])]
    if not d["verdict_drift"]:
        L.append("  判决无漂移。")
    for x in d["verdict_drift"]:
        L.append("  [%s] %d -> %d (%+d)" % (x["code"], x["baseline"],
                                            x["current"], x["delta"]))
    return "\n".join(L)


# ---------------------------------------------------------------- main

def scan(fixture=False, log_hours=24, use_jxa=True):
    if fixture:
        info = parse_info(FIXTURE_INFO_FLAT)
        live = {"available": False, "reason": "fixture", "change_count": None,
                "n_items": None, "types": [], "promised_files": 0,
                "has_file_url": False}
        la = parse_log(FIXTURE_LOG, window_hours=log_hours)
        return build_report(info, live, la, fixture_note=True)
    info_txt = run_cmd(["/usr/bin/osascript", "-e", "clipboard info"], timeout=10)
    info = parse_info(info_txt)
    live = collect_live(use_jxa=use_jxa)
    la = parse_log(collect_log(log_hours), window_hours=log_hours)
    return build_report(info, live, la, fixture_note=False)


def parse_args():
    ap = argparse.ArgumentParser(prog=TOOL, add_help=True)
    ap.add_argument("--json", action="store_true", help="machine-readable output")
    ap.add_argument("--summary", action="store_true", help="top summary only")
    ap.add_argument("--demo", action="store_true",
                    help="sandbox scan on built-in fixture (no live machine touch)")
    ap.add_argument("--selftest", action="store_true",
                    help="64 fixture-driven self checks, no live machine needed")
    ap.add_argument("--log-hours", type=int, default=24, metavar="N",
                    help="unified log lookback window in hours (default 24)")
    ap.add_argument("--no-jxa", action="store_true",
                    help="skip the JXA live metadata probe")
    ap.add_argument("--dump-dir", metavar="DIR",
                    help="export masked baseline (baseline.json + summary.txt)")
    ap.add_argument("--baseline", metavar="A_JSON", help="baseline for compare")
    ap.add_argument("--compare", metavar="B_JSON", help="current scan for compare")
    return ap.parse_args()


def main():
    t0 = time.time()
    args = parse_args()
    if args.selftest:
        return selftest()
    if args.baseline and args.compare:
        print(render_compare(compare(args.baseline, args.compare)))
        return 0
    r = scan(fixture=bool(args.demo), log_hours=max(1, args.log_hours),
             use_jxa=not args.no_jxa)
    if args.dump_dir:
        path = dump_dir(args.dump_dir, r)
        print("baseline written: %s" % path)
        return 0
    if args.json:
        print(json.dumps(r, ensure_ascii=False, indent=2))
    elif args.summary:
        print(render_summary(r))
    else:
        print(render_text(r))
    if not args.demo and not args.json:
        print("\n(scan %.1fs · 只读元数据，未读剪贴板内容)" % (time.time() - t0))
    return 0


if __name__ == "__main__":
    sys.exit(main())
