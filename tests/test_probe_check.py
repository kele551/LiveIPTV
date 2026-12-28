# -*- coding: utf-8 -*-
"""tools/probe_check.py 的单测：清单解析、类型识别、探测汇总（桩网络，不联网）。

跑法：python tests/test_probe_check.py
"""
import io
import json
import os
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(REPO, "tools"))
import probe_check  # noqa: E402

fails = []


def check(name, got, exp):
    ok = got == exp
    print("  [%s] %-38s got=%r" % ("通过" if ok else "失败", name, got))
    if not ok:
        fails.append(name)


class _StubMod:
    """桩：good* 可达且可播；bad* 不可达；boom* probe_stream 抛异常。"""

    @staticmethod
    def probe_reach(e, timeout):
        u = e["url"]
        if "bad" in u:
            return False, 0, "不可达"
        return True, 88, ""

    @staticmethod
    def probe_stream(e, timeout, budget=1.5, max_bytes=2621440, want_res=True):
        u = e["url"]
        if "boom" in u:
            raise RuntimeError("boom")
        if not want_res:
            return True, 88, "", 4.2, 0, 30.0
        return True, 88, "", 4.2, 1080, 30.0


def main():
    print("---- classify_url")
    check("m3u8(HLS)", probe_check.classify_url("http://h/a/index.m3u8?k=1"), "HLS")
    check("flv", probe_check.classify_url("https://h/live/1.flv"), "FLV")
    check("ts", probe_check.classify_url("http://h/1.ts"), "TS")
    check("mp4", probe_check.classify_url("http://h/a.mp4"), "MP4")
    check("http 无后缀", probe_check.classify_url("http://h/live/stream"), "HTTP")
    check("rtmp 非HTTP", probe_check.classify_url("rtmp://h/live/x"), "非HTTP")
    check("非 URL", probe_check.classify_url("hello"), "无效")

    print("---- parse_list")
    m3u = (
        "#EXTM3U\n"
        '#EXTINF:-1 tvg-id="x",CCTV-1 综合\n'
        "http://h/1.m3u8\n"
        "#EXTINF:-1,湖南卫视\n"
        "http://h/2.m3u8\n"
        "\n"
        "# 注释行\n"
        "not-a-url\n"
    )
    check("M3U 两条", probe_check.parse_list(m3u),
          [("CCTV-1 综合", "http://h/1.m3u8"), ("湖南卫视", "http://h/2.m3u8")])
    check("纯 URL 列表", probe_check.parse_list("http://a/1.m3u8\n\nhttps://b/2.flv\n"),
          [("", "http://a/1.m3u8"), ("", "https://b/2.flv")])
    check("空文本", probe_check.parse_list(""), [])

    print("---- probe_entries（桩网络）")
    entries = [("好", "http://h/good.m3u8"), ("坏", "http://h/bad.m3u8"), ("炸", "http://h/boom.m3u8")]
    rows = probe_check.probe_entries(entries, mod=_StubMod, jobs=2)
    by = {r["url"]: r for r in rows}
    g = by["http://h/good.m3u8"]
    check("好: ok", (g["ok"], g["mbps"], g["res_h"], g["type"]), (True, 4.2, 1080, "HLS"))
    b = by["http://h/bad.m3u8"]
    check("坏: 不可达不调 stream", (b["ok"], b["reach_ok"], b["note"]), (False, False, "不可达"))
    m = by["http://h/boom.m3u8"]
    check("炸: 异常被记进 note", (m["ok"], "RuntimeError" in m["note"]), (False, True))
    check("顺序稳定", [r["url"] for r in rows], [u for _, u in entries])

    rows2 = probe_check.probe_entries(entries[:1], mod=_StubMod, opts={"want_res": False}, jobs=1)
    check("want_res=False 不解析分辨率", rows2[0]["res_h"], 0)

    print("---- load_entries_from_channel")
    tmp = tempfile.mkdtemp(prefix="live_pc_")
    cpath = os.path.join(tmp, "charts.json")
    data = {"channels": {"cctv1": {"name": "CCTV-1 综合", "sources": [
        {"url": "http://h/a.m3u8", "live": True},
        {"url": "http://h/b.m3u8", "live": False},
    ]}}}
    io.open(cpath, "w", encoding="utf-8").write(json.dumps(data, ensure_ascii=False))
    check("默认只取 live", probe_check.load_entries_from_channel("cctv1", cpath),
          [("CCTV-1 综合", "http://h/a.m3u8")])
    check("--all 取全部", probe_check.load_entries_from_channel("cctv1", cpath, all_sources=True),
          [("CCTV-1 综合", "http://h/a.m3u8"), ("CCTV-1 综合", "http://h/b.m3u8")])

    print()
    if fails:
        print("有失败  失败 %d 条: %s" % (len(fails), fails))
        return 1
    print("全部通过  失败 0 条")
    return 0


if __name__ == "__main__":
    sys.exit(main())
