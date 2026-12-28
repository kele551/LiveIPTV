# -*- coding: utf-8 -*-
"""LIVE直播源 · 源自检（给定清单 → 每条源的类型 / 耗时 / 是否可用）。

为什么有它（2026-12-28 设计缺陷整改）：
  「开机播放不了 / 卡顿」过去只能靠"清缓存、重开、猜哪条线坏了"。源可用性判断与播放器
  耦合在同一个进程里，自检没有可复现入口。这个工具把探测单独拿出来、做成只读命令：
  给一份清单（M3U / 每行一个 URL / channels.json 里的某个频道），逐条调用程序自己的
  probe_reach + probe_stream，输出「可达 / 首包 / 是否真流 / 分辨率 / 码率 / 吞吐」。

用法:
    python tools/probe_check.py --list urls.txt
    python tools/probe_check.py --channel cctv1
    python tools/probe_check.py --channel cctv1 --json out.json
    python tools/probe_check.py --list urls.txt --jobs 4 --timeout 6

说明:
  * 只读：加载主程序时把 LIVE_DATA 指到系统临时目录，不在仓库/用户数据目录落任何文件。
  * 调用的是主程序自己的 probe_reach / probe_stream，口径与程序内一致（不另写一套）。
"""
import argparse
import importlib.util
import json
import os
import re
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

_HERE = Path(__file__).resolve().parent
REPO = _HERE.parent
SRC = REPO / "LIVE直播源.py"
CHANNELS = REPO / "channels.json"

_DEFAULT_OPTS = {"timeout": 6.0, "budget": 1.5, "max_bytes": 2621440, "want_res": True}
_HEADER = "%-3s %-7s %-4s %-4s %-6s %-5s %-6s %-7s %s" % (
    "#", "类型", "可达", "可用", "首包ms", "分辨", "码率", "耗时ms", "说明 / 地址")
_URL_RE = re.compile(r"^[a-zA-Z][a-zA-Z0-9+.-]*://")


def classify_url(url):
    """把地址粗分成 HLS / FLV / TS / MP4 / HTTP / 非HTTP（类型判断只看后缀，不联网）。"""
    u = (url or "").strip().lower()
    if not _URL_RE.match(u):
        return "无效"
    if not u.startswith(("http://", "https://")):
        return "非HTTP"
    path = u.split("?", 1)[0].split("#", 1)[0]
    for ext, kind in ((".m3u8", "HLS"), (".flv", "FLV"), (".ts", "TS"), (".mp4", "MP4")):
        if path.endswith(ext):
            return kind
    return "HTTP"


def parse_list(text):
    """解析清单文本：M3U（#EXTINF 名称 + 下一行 URL）或纯 URL 列表（每行一个）。

    返回 [(名称, URL), ...]；空行与 # 注释忽略；不以协议开头的行跳过。
    """
    items = []
    name = ""
    for raw in (text or "").splitlines():
        s = raw.strip()
        if not s:
            continue
        if s.startswith("#EXTINF"):
            m = re.search(r",\s*(.+)$", s)
            name = m.group(1).strip() if m else ""
            continue
        if s.startswith("#"):
            continue
        if _URL_RE.match(s):
            items.append((name, s))
            name = ""
    return items


def load_entries_from_list(path):
    p = Path(path)
    txt = p.read_text(encoding="utf-8-sig", errors="replace")
    return parse_list(txt)


def load_entries_from_channel(key, channels_path=None, all_sources=False):
    """从 channels.json 取某频道的源。默认只取当前 live 的源；all_sources=True 取全部。"""
    cp = Path(channels_path) if channels_path else CHANNELS
    d = json.loads(cp.read_text(encoding="utf-8-sig"))
    chs = d.get("channels") if isinstance(d, dict) else {}
    ch = (chs or {}).get(key)
    if not ch:
        raise SystemExit("channels.json 里没有频道 %r（可先用 --list 看键名）" % key)
    cname = ch.get("name") or key
    return [(cname, s.get("url", "")) for s in ch.get("sources") or []
            if all_sources or s.get("live")]


def _load_main():
    """加载主程序模块（延迟 + 隔离数据目录，避免在仓库里落日志/缓存）。"""
    if not SRC.is_file():
        raise SystemExit("找不到主程序: %s" % SRC)
    tmp = tempfile.mkdtemp(prefix="live_probe_")
    os.environ["LIVE_DATA"] = tmp
    spec = importlib.util.spec_from_file_location("live_probe_main", str(SRC))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _probe_one(item, mod, opts):
    """测一条源：先 probe_reach 再 probe_stream，异常也收成结论而不是中断整轮。"""
    name, url = item
    e = {"url": url}
    rec = {"name": name, "url": url, "type": classify_url(url), "reach_ok": False,
           "ttfb_ms": 0, "reach_note": "", "ok": False, "note": "", "res_h": 0,
           "mbps": 0.0, "speed": 0.0, "elapsed_ms": 0}
    t0 = time.monotonic()
    try:
        r_ok, r_ttfb, r_note = mod.probe_reach(e, opts["timeout"])
        rec["reach_ok"], rec["ttfb_ms"], rec["reach_note"] = bool(r_ok), int(r_ttfb or 0), r_note or ""
        if r_ok:
            p_ok, _ttfb, p_note, mbps, res_h, speed = mod.probe_stream(
                e, opts["timeout"], budget=opts["budget"], max_bytes=opts["max_bytes"],
                want_res=opts["want_res"])
            rec["ok"], rec["note"] = bool(p_ok), p_note or ""
            rec["mbps"], rec["res_h"], rec["speed"] = float(mbps or 0), int(res_h or 0), float(speed or 0)
        else:
            rec["note"] = rec["reach_note"] or "不可达"
    except Exception as exc:  # noqa: BLE001 - 自检要对每条源都给出结论
        rec["note"] = "%s: %s" % (type(exc).__name__, exc)
    rec["elapsed_ms"] = int((time.monotonic() - t0) * 1000)
    return rec


def probe_entries(entries, mod=None, opts=None, jobs=4):
    """逐条探测；返回与 entries 同序的结果列表。mod 可注入桩用于单测。"""
    if mod is None:
        mod = _load_main()
    o = dict(_DEFAULT_OPTS)
    if opts:
        o.update(opts)
    if jobs and jobs > 1 and len(entries) > 1:
        with ThreadPoolExecutor(max_workers=int(jobs)) as ex:
            return list(ex.map(lambda it: _probe_one(it, mod, o), entries))
    return [_probe_one(it, mod, o) for it in entries]


def _row_line(i, r):
    note = r.get("note") or r.get("reach_note") or ""
    if len(note) > 26:
        note = note[:26] + "…"
    return "%-3d %-7s %-4s %-4s %-6d %-5s %-6s %-7d %s %s" % (
        i, r["type"], "是" if r["reach_ok"] else "否", "是" if r["ok"] else "否",
        r["ttfb_ms"], (str(r["res_h"]) if r["res_h"] else "-"),
        ("%.2f" % r["mbps"]) if r["mbps"] else "-", r["elapsed_ms"], note, r["url"][:70])


def _summary_line(rows):
    kinds = sorted({r["type"] for r in rows})
    stat = ", ".join("%s×%d" % (k, sum(1 for r in rows if r["type"] == k)) for k in kinds) or "-"
    ok_n = sum(1 for r in rows if r["ok"])
    return "合计 %d 条：可用 %d / 不可用 %d（类型统计: %s）" % (
        len(rows), ok_n, len(rows) - ok_n, stat)


def _fmt_table(rows):
    lines = [_HEADER]
    lines.extend(_row_line(i, r) for i, r in enumerate(rows, 1))
    lines.extend(["", _summary_line(rows)])
    return "\n".join(lines)


def _build_parser():
    ap = argparse.ArgumentParser(description="LIVE直播源 · 源自检（给定清单→类型/耗时/是否可用）")
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--list", help="清单文件：M3U 或每行一个 URL")
    g.add_argument("--channel", help="channels.json 里的频道键（如 cctv1）")
    ap.add_argument("--all", action="store_true", help="--channel 时连非 live 的源也测")
    ap.add_argument("--channels-json", default=None, help="channels.json 路径（默认仓库内）")
    ap.add_argument("--timeout", type=float, default=_DEFAULT_OPTS["timeout"])
    ap.add_argument("--budget", type=float, default=_DEFAULT_OPTS["budget"])
    ap.add_argument("--max-bytes", type=int, default=_DEFAULT_OPTS["max_bytes"])
    ap.add_argument("--no-res", action="store_true", help="不解析分辨率（更快）")
    ap.add_argument("--jobs", type=int, default=4)
    ap.add_argument("--json", dest="json_out", default=None, help="把结果写到 JSON 文件（- 表示 stdout）")
    return ap


def _run(a):
    if a.list:
        entries = load_entries_from_list(a.list)
    else:
        entries = load_entries_from_channel(a.channel, a.channels_json, a.all)
    if not entries:
        print("清单为空，没有可测的源")
        return 2
    opts = {"timeout": a.timeout, "budget": a.budget, "max_bytes": a.max_bytes,
            "want_res": not a.no_res}
    rows = probe_entries(entries, opts=opts, jobs=a.jobs)
    if not a.json_out:
        print(_fmt_table(rows))
    elif a.json_out == "-":
        print(json.dumps(rows, ensure_ascii=False, indent=2))
    else:
        Path(a.json_out).write_text(json.dumps(rows, ensure_ascii=False, indent=2), encoding="utf-8")
    return 0 if any(r["ok"] for r in rows) else 1


def main(argv=None):
    return _run(_build_parser().parse_args(argv))


if __name__ == "__main__":
    sys.exit(main())
