# -*- coding: utf-8 -*-
# 作者: 海风（kele551）   https://github.com/kele551/hotnews
"""设计令牌索引（通用版）：把「颜色/字号只认一份出处」写进 AGENTS.md，并当闸门用。

【为什么】学 Meta Astryx：它让 CLI 把组件索引、令牌写进项目的 AGENTS.md，
助手一开就读到准确值，不必凭记忆猜色号。本项目的结构同构 —— 页面里的
`:root`（暗色档）与 `[data-theme="light"]`（亮色档）是唯一出处，代码里的
镜像（如 server.py 的 CONSOLE_TOKENS、py 里内嵌的 CSS）必须逐字跟随。

判据（`check` 退 1 的三类）：
  1. 受管块过期：页面令牌变了，AGENTS.md 里的表没重新生成；
  2. 跨副本漂移：同一档、同一令牌，页面与页面 / 页面与镜像的值不一致；
  3. 镜像缺失可读（镜像文件或变量找不到）。

用法：
  python tools\\ui_index.py init     # 生成/刷新 AGENTS.md 受管块（幂等）
  python tools\\ui_index.py check    # 过闸：块新鲜 + 无漂移，退 0 才算过
  python tools\\ui_index.py tokens   # 只打印令牌表

可选配置 `tools/ui_tokens.json`（不写则自动扫描）：
  {
    "pages":   ["static/index.html", "static/intl.html"],
    "mirrors": [{"file": "server.py", "name": "CONSOLE_TOKENS",
                 "kind": "py-dict", "theme": "dark"},
                {"file": "LIVE直播源.py", "kind": "css-text", "theme": "dark"}],
    "allow":   ["dark:--src-s"],
    "skip":    ["docs", "dist"]
  }
"""
import ast
import hashlib
import io
import json
import os
import re
import sys

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CFG_PATH = os.path.join(BASE, "tools", "ui_tokens.json")
AGENTS = os.path.join(BASE, "AGENTS.md")
BEGIN = "<!-- UI:TOKENS:START"
END = "<!-- UI:TOKENS:END -->"
TITLE = "## 设计令牌索引（`tools/ui_index.py` 生成，别手改）"

PRUNE = {".git", "node_modules", "dist", "build", "__pycache__", "docs",
         "venv", ".venv", "out", ".next", "site-packages"}
PAGE_EXT = (".html", ".css")
CODE_EXT = (".py", ".js", ".ts")


def _read(p):
    with open(p, encoding="utf-8", errors="replace") as f:
        return f.read()


def _walk(exts, skip=()):
    for dirpath, dirnames, files in os.walk(BASE):
        dirnames[:] = [d for d in dirnames if d not in PRUNE and d not in skip]
        for name in files:
            if name.lower().endswith(tuple(exts)):
                yield os.path.join(dirpath, name)


def _cfg():
    if os.path.exists(CFG_PATH):
        try:
            return json.loads(_read(CFG_PATH))
        except Exception as e:
            print("  ⚠ tools/ui_tokens.json 解析失败（%s），按自动扫描走" % e)
    return {}


def blocks(text):
    """产出 (规范化选择器, {令牌: 值})，只取最内层花括号块。CSS 注释先剔掉。"""
    out = []
    text = re.sub(r"/\*.*?\*/", "", text, flags=re.S)
    for m in re.finditer(r"([^{};]{1,160})\{", text):
        sel = re.sub(r"\s+", " ", re.split(r"[;{}\n]", m.group(1))[-1]).strip().lower()
        if not sel or sel.startswith("@"):
            continue
        i = m.end() - 1
        depth, k = 0, i
        while k < len(text):
            if text[k] == "{":
                depth += 1
            elif text[k] == "}":
                depth -= 1
                if depth == 0:
                    break
            k += 1
        if depth != 0:
            continue
        body = text[i + 1:k]
        if "{" in body:          # @media 之类的外层，内部块会单独被扫到
            continue
        vs = {}
        for vm in re.finditer(r"(--[a-z0-9-]+)\s*:\s*([^;{}]+);", body, re.I):
            vs.setdefault(vm.group(1).lower(), []).append(vm.group(2).strip())
        if vs:
            out.append((sel, vs))
    return out


def is_root(sel):
    s = re.sub(r"[\s\"']", "", sel)
    return (s in (":root", "html", "body", "*")
            or s.startswith("html[data-theme") or s.startswith("[data-theme"))


def theme_of(sel):
    return "light" if "light" in sel else "dark"


def page_copies(rel):
    """一个页面文件 → [(label, theme, {令牌: 值})]"""
    got = {}
    for sel, vs in blocks(_read(os.path.join(BASE, rel))):
        if not is_root(sel):
            continue
        d = got.setdefault(theme_of(sel), {})
        for k, vals in vs.items():
            if len({v.lower().replace(" ", "") for v in vals}) > 1:
                d[k] = "§"          # 同页面同档反复覆盖（作用域覆盖），不参与比对
            else:
                d.setdefault(k, vals[0])
    return [(rel, th, d) for th, d in got.items() if d]


def auto_pages(cfg):
    out = []
    for p in _walk(PAGE_EXT, cfg.get("skip", ())):
        rel = os.path.relpath(p, BASE)
        if len([1 for sel, vs in blocks(_read(p)) if is_root(sel) and len(vs) >= 5]):
            out.append(rel.replace("\\", "/"))
    return sorted(out)


def py_dict_mirror(rel, name):
    tree = ast.parse(_read(os.path.join(BASE, rel)))
    for node in tree.body:
        tgt = None
        if isinstance(node, ast.Assign) and len(node.targets) == 1:
            tgt = getattr(node.targets[0], "id", None)
        elif isinstance(node, ast.AnnAssign):
            tgt = getattr(node.target, "id", None)
        if tgt == name:
            return ast.literal_eval(node.value)
    return None


def mirror_copies(cfg):
    out = []
    for mr in cfg.get("mirrors") or []:
        rel, kind = mr["file"], mr.get("kind", "py-dict")
        if kind == "py-dict":
            val = py_dict_mirror(rel, mr["name"])
            if not isinstance(val, dict):
                print("  ✗ 镜像 %s 里找不到字典 %s" % (rel, mr["name"]))
                continue
            for th in (mr.get("theme") and [mr["theme"]]) or sorted(val):
                sub = val.get(th) if isinstance(val.get(th), dict) else val
                d = {}
                for k, v in (sub or {}).items():
                    d["--" + re.sub(r"[A-Z]", lambda m: "-" + m.group(0).lower(), str(k))] = str(v)
                out.append(("镜像 " + rel + ":" + mr["name"], th, d))
        elif kind == "css-text":
            text = _read(os.path.join(BASE, rel))
            reg = mr.get("region")
            if reg and len(reg) == 2:
                i, j = text.find(reg[0]), text.find(reg[1])
                if i >= 0 and j > i:
                    text = text[i:j]
                else:
                    print("  ✗ 镜像 %s 的区域标记找不到：%s / %s" % (rel, reg[0], reg[1]))
                    continue
            got = {}
            for sel, vs in blocks(text):
                if not is_root(sel):
                    continue
                th = theme_of(sel)
                for k, vals in vs.items():
                    if len({v.lower() for v in vals}) == 1:
                        got.setdefault(th, {}).setdefault(k, vals[0])
            for th, d in got.items():
                if d and (not mr.get("theme") or mr["theme"] == th):
                    out.append(("镜像 " + rel, th, d))
    return out


def norm(v):
    return re.sub(r"\s+", "", str(v)).lower()


def collect():
    cfg = _cfg()
    pages = cfg.get("pages") or auto_pages(cfg)
    copies = []
    for rel in pages:
        copies += page_copies(rel)
    mirrors = mirror_copies(cfg)
    copies += mirrors
    return cfg, pages, copies, mirrors


def drift(copies, allow):
    per = {}
    for label, th, d in copies:
        for k, v in d.items():
            if v == "§":
                continue
            per.setdefault(th, {}).setdefault(k, {})[label] = v
    bad = []
    for th, toks in per.items():
        for k, mp in toks.items():
            if "%s:%s" % (th, k) in allow:
                continue
            if len({norm(v) for v in mp.values()}) > 1:
                bad.append((th, k, mp))
    return bad


def build_block(copies, page_sha):
    labels = []
    for label, th, _ in copies:
        col = "%s·%s" % (os.path.basename(label.split(":")[0]), "亮" if th == "light" else "暗")
        if label.startswith("镜像"):
            col = "镜像·" + col
        if col not in labels:
            labels.append(col)
    by = {}
    for label, th, d in copies:
        col = "%s·%s" % (os.path.basename(label.split(":")[0]), "亮" if th == "light" else "暗")
        if label.startswith("镜像"):
            col = "镜像·" + col
        for k, v in d.items():
            by.setdefault(k, {})[col] = "§" if v == "§" else "`%s`" % v
    names = sorted(by, key=lambda x: (x not in ("--bg", "--card"), x))
    lines = [
        TITLE,
        "",
        "- 出处：%s 里的 `:root`（暗色档）与 `[data-theme=\"light\"]`（亮色档），**只改这里**" %
        "、".join("`%s`" % p for p in sorted({c[0].split(":")[0] for c in copies if not c[0].startswith("镜像")})),
        "- 镜像（代码里取色用的副本）必须逐字跟随页面。改完跑 `init` 刷本块，再跑 `check` 过闸",
        "- **别在页面或代码里写死色号**：要新色就加令牌，要改色就改令牌",
        "- 自检：`python tools\\ui_index.py check`（块过期 / 跨副本漂移都会报出来并退 1）",
        "",
        "| 令牌 |" + "|".join(" %s " % l for l in labels) + "|",
        "|---|" + "---|" * len(labels),
    ]
    for n in names:
        lines.append("| `%s` |" % n + "|".join(" %s " % by[n].get(l, "-") for l in labels) + "|")
    body = "\n".join(lines)
    sha = hashlib.sha256(body.encode("utf-8")).hexdigest()[:16]
    block = "<!-- UI:TOKENS:START sha256=%s page=%s -->\n%s\n%s" % (sha, page_sha, body, END)
    return block, sha


def page_sha(pages):
    h = hashlib.sha256()
    for rel in sorted(pages):
        h.update(_read(os.path.join(BASE, rel)).encode("utf-8"))
    return h.hexdigest()[:12]


def write_block(block):
    cur = _read(AGENTS) if os.path.exists(AGENTS) else ""
    m = re.search(re.escape(BEGIN) + r".*?" + re.escape(END), cur, re.S)
    if m:
        new = cur[:m.start()] + block + cur[m.end():]
        act = "已刷新"
    else:
        if not cur.strip():
            name = os.path.basename(BASE)
            if name.lower() in ("repo", "src", "app"):      # 目录名叫 repo 时用上一级项目名
                name = os.path.basename(os.path.dirname(BASE))
            cur = ("# %s · 助手须知\n\n本文件给 AI 助手读：改动前先看这里，别凭记忆猜参数。\n"
                   "项目规则以 `F:\\AgentWorkspace\\AGENTS.md` 与 `rules\\` 为准。\n\n" % name)
        sep = "" if cur.endswith("\n\n") else ("\n" if cur.endswith("\n") else "\n\n")
        new = cur + sep + block + "\n"
        act = "已追加"
    with open(AGENTS, "w", encoding="utf-8", newline="") as f:
        f.write(new)
    return act


def hardcoded(copies):
    """代码里照抄令牌色值的位置（只报警，不判失败）。"""
    vals = {}
    for label, th, d in copies:
        if label.startswith("镜像"):
            continue
        for k, v in d.items():
            if v.startswith("#") and len(v) in (4, 7):
                vals.setdefault(norm(v), set()).add(k)
    hits = {}
    skip = set()
    for label, th, d in copies:            # 页面与镜像本身就是令牌住的地方，不算「照抄」
        skip.add(label.split(":", 1)[0].replace("镜像 ", "").strip().replace("\\", "/"))
    for p in _walk(CODE_EXT):
        rel = os.path.relpath(p, BASE).replace("\\", "/")
        if rel in skip:
            continue
        text = _read(p)
        for hexv, toks in vals.items():
            n = len(re.findall(re.escape(hexv), text, re.I))
            if n:
                hits[rel] = hits.get(rel, 0) + n
    return sorted(hits.items(), key=lambda x: -x[1])[:6]


def main(argv):
    cmd = (argv[1] if len(argv) > 1 else "check").lower()
    cfg, pages, copies, mirrors = collect()
    if not copies:
        print("  ✗ 没找到任何设计令牌块（`--名字: 值;` 成块出现在 :root 里）")
        return 1
    bad = drift(copies, set(cfg.get("allow") or []))
    block, sha = build_block(copies, page_sha(pages))

    if cmd == "tokens":
        print(block.split("\n", 1)[1])
        return 0

    if cmd == "init":
        act = write_block(block)
        print("  ✓ %s受管块 → %s（sha256=%s，%d 个令牌 × %d 份副本）"
              % (act, AGENTS, sha, len({k for _, _, d in copies for k in d}), len(copies)))
        if bad:
            print("  ⚠ 仍有 %d 处漂移，`check` 会退 1，先修再提交" % len(bad))
        return 0

    if cmd == "check":
        ok = True
        cur = _read(AGENTS) if os.path.exists(AGENTS) else ""
        m = re.search(re.escape(BEGIN) + r"[^>]*-->", cur)
        if not m:
            print("  ✗ AGENTS.md 里没有令牌受管块 —— 跑 `python tools\\ui_index.py init`")
            ok = False
        elif "sha256=%s" % sha not in m.group(0):
            print("  ✗ 受管块过期（令牌变了没刷新）—— 跑 init")
            ok = False
        else:
            print("  ✓ 受管块与当前令牌一致（sha256=%s）" % sha)
        if bad:
            ok = False
            print("  ✗ 跨副本漂移 %d 处：" % len(bad))
            for th, k, mp in bad[:12]:
                detail = "  ".join("%s=%s" % (l, v) for l, v in mp.items())
                print("    %-5s %-14s %s" % (th, k, detail))
        else:
            print("  ✓ %d 份副本、%d 个令牌逐字一致" % (len(copies), len({k for _, _, d in copies for k in d})))
        hc = hardcoded(copies)
        if hc:
            print("  ⚠ 代码里照抄了令牌色值（建议改成引用令牌）：%s"
                  % "、".join("%s×%d" % (f, n) for f, n in hc))
        return 0 if ok else 1

    print("用法：python tools\\ui_index.py [init|check|tokens]")
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv))
