# -*- coding: utf-8 -*-
"""热点新闻 · 热更通道（2026-12-02）

为什么有它：小修一次就打包发版，用户等、发版慢、手上版本还各不相同。
这里只做一件事 —— **把签过名的代码补丁放到程序目录，下次启动生效**；
不碰 exe、不换版本号、不碰用户数据（config / 日志 / 缓存都不在补丁清单里）。

安全边界（照 TUF / Velopack / Sparkle 的成熟做法）：
  · 清单 patch.json 必须 Ed25519 验签，验不过直接丢弃，不给"忽略"选项；
  · 清单带单调递增 seq，已装过的不再装（防重放、防回滚到有洞的旧版）；
  · zip 解开后逐文件比 sha256，任何一个不符就整包丢弃；
  · 只允许写清单里的相对路径，且必须落在程序目录内（拒绝 .. 越界）；
  · 覆盖前把旧文件备份到 .hotpatch/backup/<旧seq>/；
  · 装完写 pending.json，**下次启动自证健康后才清掉**；起不来就自动回滚。

对外只暴露四个函数：boot() / start_watchdog(port) / installed_seq() / status()
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import sys
import threading
import time
import urllib.error
import urllib.request
import zipfile
from pathlib import Path

APP_NAME = "live"
PUBKEY_HEX = "a264516f96cffd7f79c9013fac0e480a8a6469ef5e8d1def71b6ec8df286619a"
RAW_BASE = "https://raw.githubusercontent.com/kele551/LiveIPTV/main/patches"
PAGES_BASE = "https://kele551.github.io/LiveIPTV/patches"
# 2026-12-15 修：原来写 "@main"，而 jsDelivr 只认 "库/路径" 或 "@<tag>"，@分支名一律 404 ——
# 这条备用从上线起就没成功过。改成不带版本（取最新 tag；内容可能落后，seq 比自己小就自然跳过）。
JSD_BASE = "https://cdn.jsdelivr.net/gh/kele551/LiveIPTV/patches"
# raw 整段不可用时的独立兜底：前缀代理直取 raw（清单与 .sig 实测都通）。
PROXY_BASES = ("https://gh-proxy.com/" + RAW_BASE, "https://ghfast.top/" + RAW_BASE)
MAX_ZIP_BYTES = 20 * 1024 * 1024
STATE = ".hotpatch-live"   # 与热点新闻同装在一个目录时必须分开
CHECK_INTERVAL_S = 6 * 3600
FIRST_CHECK_DELAY_S = 20
_HEALTH_TIMEOUT_S = 40
APP_VERSION = ""      # 由启动壳注入（如 "1.5.0"），用于 min_launcher 判定


def _app_dir() -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent


def _state_dir() -> Path:
    return _app_dir() / STATE


def _log(msg: str) -> None:
    try:
        p = _app_dir() / "hotpatch-live.log"
        if p.exists() and p.stat().st_size > 256 * 1024:
            p.replace(_app_dir() / "hotpatch-live.log.1")
        line = time.strftime("%Y-%m-%d %H:%M:%S") + "  " + msg + "\n"
        with p.open("a", encoding="utf-8") as f:
            f.write(line)
    except Exception:
        pass


def _read_json(p: Path) -> dict:
    try:
        return json.loads(p.read_bytes().decode("utf-8"))
    except Exception:
        return {}


def _write_json(p: Path, obj: dict) -> None:
    tmp = p.with_suffix(p.suffix + ".new")
    tmp.write_bytes(json.dumps(obj, ensure_ascii=False, indent=2).encode("utf-8"))
    os.replace(tmp, p)


def _sha256(p: Path) -> str:
    h = hashlib.sha256()
    with p.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _bases() -> list[str]:
    env = (os.environ.get("LIVE_PATCH_BASE") or "").strip().rstrip("/")
    if env:
        return [env]
    # raw 优先，两个前缀代理紧跟其后（raw 在国内会整段不可用），Pages 与 jsDelivr 最后兜底。
    return [RAW_BASE, PROXY_BASES[0], PROXY_BASES[1], PAGES_BASE, JSD_BASE]


def installed_seq() -> int:
    return int(_read_json(_state_dir() / "current.json").get("seq") or 0)


def status() -> dict:
    st = _read_json(_state_dir() / "current.json")
    pend = _read_json(_state_dir() / "pending.json")
    return {"seq": int(st.get("seq") or 0), "at": st.get("at") or "",
            "pending": int(pend.get("seq") or 0)}


# ── 启动自证 / 自动回滚 ────────────────────────────────────────────────
def _restore_backup(backup: Path, cur_files: list[str]) -> int:
    restored = 0
    prev_files: set[str] = set()
    for f in backup.rglob("*"):
        if f.is_file():
            rel = str(f.relative_to(backup)).replace("\\", "/")
            prev_files.add(rel)
            dst = _app_dir() / rel
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(f, dst)
            restored += 1
    for rel in cur_files:
        if rel not in prev_files:
            p = _app_dir() / rel
            if p.exists():
                try:
                    p.unlink()
                except Exception:
                    pass
    return restored


def _rollback_pending(reason: str) -> bool:
    sd = _state_dir()
    pend = _read_json(sd / "pending.json")
    if not pend:
        return False
    seq = int(pend.get("seq") or 0)
    frm = int(pend.get("from_seq") or 0)
    backup = sd / "backup" / str(frm)
    _log(f"补丁 seq={seq} 上次启动未自证（{reason}），开始回滚到 seq={frm}")
    if backup.exists():
        n = _restore_backup(backup, list(pend.get("files") or []))
        _write_json(sd / "current.json", {"seq": frm, "files": sorted(
            str(x.relative_to(backup)).replace("\\", "/") for x in backup.rglob("*") if x.is_file()),
            "at": time.strftime("%Y-%m-%d %H:%M:%S")})
        _log(f"回滚完成，恢复 {n} 个文件")
    elif frm == 0:
        # 首补丁没有旧文件可备份：这些文件本来就是补丁带来的，直接清掉即可
        for rel in pend.get("files") or []:
            p = _app_dir() / rel
            if p.exists():
                try:
                    p.unlink()
                except Exception:
                    pass
        _write_json(sd / "current.json", {"seq": 0, "files": [], "at": time.strftime("%Y-%m-%d %H:%M:%S")})
        _log("首补丁回滚完成：已删除补丁带入的文件，回到原版")
    else:
        _log("回滚失败：备份目录不在了，保留现状（请手动发整包）")
    try:
        (sd / "pending.json").unlink()
    except Exception:
        pass
    return True


def boot() -> None:
    """在 import server 之前调用：补丁第一次启动先放行，第二次还没自证才回滚。"""
    try:
        sd = _state_dir()
        pend = _read_json(sd / "pending.json")
        if pend:
            if int(pend.get("attempts") or 0) >= 1:
                _rollback_pending("连续两次启动都没自证")
            else:
                pend["attempts"] = 1
                _write_json(sd / "pending.json", pend)
                _log(f"补丁 seq={pend.get('seq')} 首次启动，等自证结果")
        s = installed_seq()
        if s:
            _log(f"启动：当前补丁 seq={s}")
    except Exception as e:
        _log(f"启动检查异常（忽略，不影响使用）: {e}")


def mark_healthy() -> None:
    sd = _state_dir()
    pend = _read_json(sd / "pending.json")
    if pend:
        try:
            (sd / "pending.json").unlink()
        except Exception:
            pass
        _log(f"启动自证通过，补丁 seq={pend.get('seq')} 生效")


# ── 拉取 / 校验 / 落盘 ─────────────────────────────────────────────────
def _http_get(url: str, limit: int, timeout: float = 12.0) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": "hotnews-patcher"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        data = r.read(limit + 1)
    if len(data) > limit:
        raise ValueError(f"超过大小上限 {limit}")
    return data


def _safe_extract(zf: zipfile.ZipFile, dest: Path) -> None:
    root = dest.resolve()
    for info in zf.infolist():
        rel = info.filename.replace("\\", "/")
        if rel.startswith("/") or ".." in rel.split("/"):
            raise ValueError(f"非法路径：{info.filename}")
        target = (root / rel).resolve()
        if not str(target).startswith(str(root)):
            raise ValueError(f"越界路径：{info.filename}")
    zf.extractall(root)


def _vtuple(s: str) -> tuple:
    out = []
    for x in str(s).replace("-", ".").split("."):
        out.append(int(x) if x.isdigit() else 0)
    while len(out) < 3:
        out.append(0)
    return tuple(out[:3])


def _verify(manifest_raw: bytes, sig_hex: str) -> bool:
    try:
        sys.path.insert(0, str(_app_dir()))
        import _ed25519  # noqa: WPS433
        return bool(_ed25519.checkvalid(bytes.fromhex(sig_hex.strip()),
                                        manifest_raw,
                                        bytes.fromhex(PUBKEY_HEX)))
    except Exception as e:
        _log(f"验签异常: {e}")
        return False


def check_once() -> str:
    from_version = installed_seq()
    last = "没有可用的补丁源"
    for base in _bases():
        try:
            mraw = _http_get(f"{base}/patch.json", 256 * 1024)
            sig = _http_get(f"{base}/patch.sig", 4 * 1024).decode("ascii", "ignore")
            if not _verify(mraw, sig):
                _log(f"补丁清单验签未通过，已丢弃（{base}）")
                last = "清单验签未通过"
                continue
            man = json.loads(mraw.decode("utf-8"))
            if str(man.get("app")) != APP_NAME:
                last = "清单不属于本程序"
                continue
            seq = int(man.get("seq") or 0)
            if seq <= from_version:
                # 2026-12-18：某个源落后 ≠ 全网最新。raw / jsDelivr 对 patch.json 都有 CDN 缓存，
                # 新补丁推上去后几十分钟内第一个源还在返回老 seq。以前这里直接 return「已是最新」，
                # 补丁就永远到不了用户手里。现在换下一个源继续问，全部问完才认「已是最新」。
                last = f"已是最新（seq={from_version}）"
                continue
            need = str(man.get("min_launcher") or "")
            ver = _app_version()          # 2026-12-02: 必须在调用时取，模块级常量那时还是 0
            if need and _vtuple(ver) < _vtuple(need):
                _log(f"补丁 seq={seq} 需要外壳 {need}，本机 {ver}，先不装")
                return "需要新外壳"
            zname = f"{APP_NAME}-patch-{seq}.zip"
            zbytes = _http_get(f"{base}/{zname}", MAX_ZIP_BYTES, timeout=30)
            sd = _state_dir()
            sd.mkdir(parents=True, exist_ok=True)
            stage = sd / "stage"
            shutil.rmtree(stage, ignore_errors=True)
            stage.mkdir(parents=True)
            zpath = sd / zname
            zpath.write_bytes(zbytes)
            with zipfile.ZipFile(zpath) as zf:
                _safe_extract(zf, stage)
            files = man.get("files") or {}
            if not files:
                last = "清单没有文件"
                continue
            for rel, want in files.items():
                got = _sha256(stage / rel)
                if got.lower() != str(want).lower():
                    _log(f"补丁 seq={seq} 的 {rel} 校验和不符，整包丢弃")
                    return "补丁校验和不符"
            backup = sd / "backup" / str(from_version)
            for rel in files:
                dst = _app_dir() / rel
                if dst.exists():
                    bak = backup / rel
                    bak.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(dst, bak)
            _write_json(sd / "pending.json",
                        {"seq": seq, "from_seq": from_version, "files": sorted(files)})
            for rel in files:
                dst = _app_dir() / rel
                dst.parent.mkdir(parents=True, exist_ok=True)
                tmp = dst.with_suffix(dst.suffix + ".new")
                shutil.copy2(stage / rel, tmp)
                os.replace(tmp, dst)
            _write_json(sd / "current.json", {"seq": seq, "app": APP_NAME,
                                             "files": sorted(files),
                                             "at": time.strftime("%Y-%m-%d %H:%M:%S")})
            shutil.rmtree(stage, ignore_errors=True)
            try:
                zpath.unlink()
            except Exception:
                pass
            _log(f"补丁 seq={seq} 已落盘（{len(files)} 个文件），下次启动生效")
            return f"已下载 seq={seq}，下次启动生效"
        except Exception as e:
            # 清单还没发时是 404：这是常态，不当故障刷日志
            if isinstance(e, urllib.error.HTTPError) and e.code == 404:
                last = "暂无补丁（清单还没发）"
                continue
            last = f"{base} 不可用：{e}"
            continue
    return last


def set_app_version(v: str) -> None:
    global APP_VERSION
    APP_VERSION = str(v or "")


def _watchdog(port: int, health_path: str = "/api/version") -> None:
    deadline = time.time() + _HEALTH_TIMEOUT_S
    healthy = False
    while time.time() < deadline:
        try:
            url = f"http://127.0.0.1:{port}{health_path}"
            with urllib.request.urlopen(url, timeout=1.5) as r:
                if r.status == 200 and b"version" in r.read(4096):
                    healthy = True
                    break
        except Exception:
            pass
        time.sleep(1.0)
    if healthy:
        mark_healthy()
    else:
        _log("服务 40 秒内没起来，补丁保持待确认（下次启动会自动回滚）")
    time.sleep(FIRST_CHECK_DELAY_S)
    while True:
        try:
            msg = check_once()
            _log("补丁检查：" + msg)
        except Exception as e:
            _log(f"补丁检查异常: {e}")
        time.sleep(CHECK_INTERVAL_S)


def start_watchdog(port: int, health_path: str = "/api/version") -> None:
    threading.Thread(target=_watchdog, args=(int(port), health_path), daemon=True,
                     name="hotpatch").start()


def _app_version() -> str:
    if APP_VERSION:
        return APP_VERSION
    cands = []
    mei = getattr(sys, "_MEIPASS", None)
    if mei:
        cands.append(Path(mei) / "version.json")   # 打包态：以包内为准（与 server._res 同序）
    cands.append(_app_dir() / "version.json")
    for p in cands:
        v = str(_read_json(p).get("version") or "")
        if v:
            return v
    return "0"


APP_VER = _app_version()
