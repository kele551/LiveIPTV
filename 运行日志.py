# -*- coding: utf-8 -*-
"""统一运行日志（结构化 + 摘要 + 崩溃转储）—— 给智能体一读就能定位错误。

2026-11-29 用户原话：「这个日志，不是单纯记录，你可以看看开源项目」。
照 loguru / structlog 的主流做法（结构化 JSON 行、按大小轮转、线程安全、异常带调用栈），
但只用 Python 自带的 logging + faulthandler，**不加第三方依赖**，打包进 exe 不用改 spec。

一个程序启动时调一次：

    from 运行日志 import install, log, error, summary_path
    install("鲸采影视", 数据目录)

之后：

    log("启动", 端口=8900)                    # 普通事件
    log("请求", 级别="WARN", 路径="/api/list", 状态=500, 耗时ms=12)
    error("抓取失败", exc=e, 地址=url)         # 带调用栈

落三个文件（都在程序数据目录）：
  运行日志.jsonl   一行一个 JSON：ts/level/app/pid/thread/event/msg/字段/异常栈，按 512KB×3 轮转
  运行日志.txt     同样内容的人读版，方便用户和智能体直接看
  错误摘要.json    去重后的最近 30 条告警/错误（类型、次数、首次/最近时间、栈尾），
                   智能体读这一个小文件就够了，不用翻几 MB 日志
  崩溃日志.txt     faulthandler 的硬崩溃转储（段错误/解释器级崩溃，普通异常抓不到的那种）
"""
import faulthandler
import json
import logging
import os
import sys
import threading
import time
import traceback
from logging.handlers import RotatingFileHandler

_LOCK = threading.Lock()
_S = {"app": "程序", "dir": None, "log": logging.getLogger("runlog"), "installed": False}
_MAX_BYTES = 512 * 1024
_BACKUPS = 3
_DIGEST_MAX = 30


class _JsonFormatter(logging.Formatter):
    def format(self, r):
        d = {
            "ts": time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(r.created)),
            "level": r.levelname,
            "app": _S["app"],
            "pid": r.process,
            "thread": r.threadName,
            "event": getattr(r, "event", ""),
            "msg": r.getMessage(),
        }
        extra = getattr(r, "fields", None)
        if isinstance(extra, dict):
            d.update(extra)
        if r.exc_info:
            d["exc"] = "".join(traceback.format_exception(*r.exc_info))[-6000:]
        return json.dumps(d, ensure_ascii=False)


class _TextFormatter(logging.Formatter):
    _LV = {"WARNING": "WARN", "ERROR": "ERR", "CRITICAL": "ERR"}

    def format(self, r):
        ts = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(r.created))
        lv = self._LV.get(r.levelname, r.levelname)
        head = "%s  [%s] %s" % (ts, lv, getattr(r, "event", "") or "")
        body = r.getMessage()
        line = ("%s %s" % (head, body)).rstrip()
        extra = getattr(r, "fields", None)
        if isinstance(extra, dict) and extra:
            line += "  " + " ".join("%s=%s" % (k, v) for k, v in extra.items() if k != "exc")
        if r.exc_info:
            tail = "".join(traceback.format_exception(*r.exc_info)).strip().splitlines()[-3:]
            line += "\n    " + "\n    ".join(tail)
        return line


def _digest(r):
    """告警/错误去重进 错误摘要.json（小文件，智能体直接读它）"""
    if r.levelno < logging.WARNING:
        return
    try:
        exc_type = ""
        if r.exc_info:
            exc_type = getattr(r.exc_info[0], "__name__", str(r.exc_info[0]))
        key = "%s|%s|%s|%s" % (getattr(r, "event", ""), exc_type, r.getMessage()[:120],
                               str(sorted((getattr(r, "fields", {}) or {}).items()))[:200])
        p = os.path.join(_S["dir"], "错误摘要.json")
        _fields = getattr(r, "fields", {}) or {}
        _brief = " ".join("%s=%s" % (k, v) for k, v in _fields.items())[:200]
        with _LOCK:
            items = []
            try:
                with open(p, "r", encoding="utf-8") as f:
                    items = json.load(f) or []
            except Exception:
                items = []
            now = time.strftime("%Y-%m-%d %H:%M:%S")
            hit = next((x for x in items if x.get("key") == key), None)
            if hit:
                hit["count"] = int(hit.get("count", 1)) + 1
                hit["last"] = now
                if r.exc_info:
                    hit["stack"] = "".join(traceback.format_exception(*r.exc_info)).strip()[-1500:]
            else:
                items.insert(0, {
                    "key": key, "level": r.levelname, "event": getattr(r, "event", ""),
                    "msg": (r.getMessage() or _brief)[:300], "exc_type": exc_type,
                    "count": 1, "first": now, "last": now,
                    "stack": "".join(traceback.format_exception(*r.exc_info)).strip()[-1500:] if r.exc_info else "",
                })
            items = items[:_DIGEST_MAX]
            tmp = p + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(items, f, ensure_ascii=False, indent=1)
            os.replace(tmp, p)
    except Exception:
        pass


def install(app, data_dir):
    """建目录、挂两个文件、装异常钩子；重复调用就跳过（多入口程序也安全）"""
    if _S["installed"]:
        return
    try:
        os.makedirs(data_dir, exist_ok=True)
    except Exception:
        return
    _S.update(app=app, dir=data_dir)
    lg = _S["log"]
    lg.setLevel(logging.INFO)
    lg.propagate = False
    lg.handlers.clear()

    jh = RotatingFileHandler(os.path.join(data_dir, "运行日志.jsonl"), maxBytes=_MAX_BYTES,
                             backupCount=_BACKUPS, encoding="utf-8")
    jh.setFormatter(_JsonFormatter())
    th = RotatingFileHandler(os.path.join(data_dir, "运行日志.txt"), maxBytes=_MAX_BYTES,
                             backupCount=_BACKUPS, encoding="utf-8")
    th.setFormatter(_TextFormatter())
    def _digest_filter(r):
        _digest(r)          # 告警/错误顺手去重进摘要（每个进程只挂一次，避免重复计数）
        return True

    jh.addFilter(_digest_filter)   # 只在 JSON 这条上挂，文字那条重复挂会把次数算两遍
    lg.addHandler(jh)
    lg.addHandler(th)

    # 硬崩溃（段错误等）转储：普通 try/except 抓不到
    try:
        crash = open(os.path.join(data_dir, "崩溃日志.txt"), "a", encoding="utf-8")
        faulthandler.enable(crash)
    except Exception:
        pass

    def _hook(t, e, tb):
        lg.error("未捕获异常: %s" % getattr(t, "__name__", t), exc_info=(t, e, tb), extra={"event": "crash"})

    sys.excepthook = _hook
    try:
        def _thook(a):
            lg.error("子线程异常(%s)" % getattr(a.thread, "name", "?"),
                     exc_info=(a.exc_type, a.exc_value, a.exc_traceback), extra={"event": "thread-crash"})
        threading.excepthook = _thook
    except Exception:
        pass
    _S["installed"] = True


def log(event, 级别="INFO", **fields):
    """记一条：event 是给人看的事件名，fields 是键值（端口=8900 也行，中文键会照样写进 JSON）"""
    _emit(event, 级别, fields, None)


def error(event, exc=None, **fields):
    """记错误：exc 传异常对象（带调用栈），自动进错误摘要"""
    if exc is None:
        _emit(event, "ERROR", fields, None)
    elif isinstance(exc, BaseException):
        _emit(event, "ERROR", fields, (type(exc), exc, exc.__traceback__))
    else:
        fields = dict(fields, 详情=str(exc))
        _emit(event, "ERROR", fields, None)


def _emit(event, level, fields, exc_info):
    lg = _S["log"]
    if not _S["installed"]:
        return
    levels = {"DEBUG": logging.DEBUG, "INFO": logging.INFO, "WARN": logging.WARNING,
              "WARNING": logging.WARNING, "ERR": logging.ERROR, "ERROR": logging.ERROR}
    lv = levels.get(str(level).upper(), logging.INFO)
    msg = fields.pop("说明", "") if "说明" in fields else ""
    try:
        lg.log(lv, msg, exc_info=exc_info, extra={"event": event, "fields": fields}, stacklevel=3)
    except Exception:
        pass


def summary_path(data_dir):
    return os.path.join(data_dir, "错误摘要.json")
