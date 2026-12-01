# -*- coding: utf-8 -*-
"""可选错误上报——脱敏后 POST 到共享错误库，默认开启、用户可一键关闭。

设计红线：
  1. 默认开启：包内内置 Supabase 公共地址 + publishable key（设计上可公开，
     配合 RLS 只允许 INSERT、不可 SELECT/UPDATE/DELETE），让真实错误能发回来。
  2. 用户可关：在运行目录放 错误上报.local.json 并设 "启用": false 即关闭；
     也可填自己的 supabase_url / anon_key 覆盖内置配置。
  3. 最小字段白名单：只发 错误类型 / 栈尾(过正则) / 版本 / build id / provider /
     天级时间 / 匿名 report_id。绝不外发 URL、token、IP、本地路径、频道名、片名、邮箱、错误原文。
  4. 端点无管理凭据：只带 publishable key；PAT / service_role / secret 绝不进客户端。
  5. 上报失败不影响主程序：全程 try/except + 超时，失败静默，绝不抛给业务链路。

配置文件（可选，放本机运行目录，不进 git）：错误上报.local.json
  {"启用": false}                      ← 关闭上报
  {"启用": true, "supabase_url": "...", "anon_key": "...", "项目名": "xxx"}  ← 自填覆盖
"""
import hashlib
import json
import os
import re
import threading
import time
import uuid

# 内置公共配置（publishable key，配合 RLS 只写不可读，可公开）
_BUILTIN_URL = 'https://llemyzdbfxwzpnmwviwy.supabase.co'
_BUILTIN_KEY = 'sb_publishable_tuepS2QT3eMYlKPq1KRWvg_uBv925I2'
_TABLE = 'errors'
_PROJECT = 'live-iptv'          # 各项目复制后只改这一行

# 只发这些字段（白名单）；任何其它字段一律丢弃
_FIELDS = ('project', 'report_id', 'event', 'exc_type', 'stack_tail',
           'version', 'build_id', 'provider', 'day')

# 脱敏正则：命中即替换为占位，绝不外发原文
_RE_URL = re.compile(r'https?://[^\s\'"<>]+', re.I)
_RE_WINPATH = re.compile(r'[A-Za-z]:[\\/][^\s\'"<>]+')
_RE_UNIXPATH = re.compile(r'(?<![\w])/(?:Users|home|root|tmp|var|etc)/[^\s\'"<>]+')
_RE_IP = re.compile(r'\b(?:\d{1,3}\.){3}\d{1,3}\b')
_RE_EMAIL = re.compile(r'[\w.+-]+@[\w.-]+\.[A-Za-z]{2,}')
_RE_TOKEN = re.compile(r'(?i)(token|key|secret|auth|bearer|password|passwd)[=: ]+[A-Za-z0-9._\-]{6,}')

_CFG_NAME = '错误上报.local.json'
_lock = threading.Lock()
_cfg = None
_cfg_loaded = False
_last = {'ok': None, 'msg': '未初始化', 'ts': 0}
# 限频去重：同一事件 60 秒内只上报一次；全局每分钟最多 10 条，防灌爆免费层
_sent = {}
_rate = {'win': 0, 'n': 0}
_EVENT_TTL = 60
_RATE_MAX = 10


def _config_path(base, cache_dir):
    """优先运行目录，其次数据目录。"""
    for d in (base, cache_dir):
        if not d:
            continue
        p = os.path.join(d, _CFG_NAME)
        if os.path.isfile(p):
            return p
    return None


def _valid_url(url):
    return bool(re.match(r'^https://[A-Za-z0-9.\-]+\.supabase\.co$', str(url or '').strip().rstrip('/')))


def _load(base, cache_dir):
    """默认用内置配置（开启）；local.json 可关闭或覆盖。"""
    global _cfg, _cfg_loaded
    if _cfg_loaded:
        return _cfg
    _cfg_loaded = True
    # 先看用户是否放了 local.json（关闭 or 自定义）
    p = _config_path(base, cache_dir)
    if p:
        try:
            with open(p, encoding='utf-8-sig') as f:
                c = json.load(f)
            if not c.get('启用', True):            # 用户明确关闭
                _cfg = None
                return None
            url = str(c.get('supabase_url') or '').strip().rstrip('/')
            key = str(c.get('anon_key') or '').strip()
            if url and key and _valid_url(url):    # 用户自定义覆盖
                _cfg = {
                    'url': url + '/rest/v1/' + str(c.get('表名') or _TABLE).strip(),
                    'key': key,
                    'project': str(c.get('项目名') or _PROJECT).strip()[:40],
                }
                return _cfg
        except Exception:
            pass
    # 没有 local.json（或没填全）→ 用内置默认，默认开启
    _cfg = {
        'url': _BUILTIN_URL + '/rest/v1/' + _TABLE,
        'key': _BUILTIN_KEY,
        'project': _PROJECT,
    }
    return _cfg


def _scrub(s):
    """把任意文本里的敏感信息抹掉，再截断——发的是类型/形态，不是原文。"""
    s = str(s or '')
    s = _RE_TOKEN.sub(r'\1=***', s)
    s = _RE_URL.sub('[URL]', s)
    s = _RE_WINPATH.sub('[PATH]', s)
    s = _RE_UNIXPATH.sub('[PATH]', s)
    s = _RE_EMAIL.sub('[EMAIL]', s)
    s = _RE_IP.sub('[IP]', s)
    return s[:500]


def enabled(base, cache_dir):
    """给 /api/diag 显示用：是否开启（不暴露 key）。"""
    return bool(_load(base, cache_dir))


def status():
    with _lock:
        return dict(_last)


def report(event, exc=None, base='', cache_dir='', version='', build_id='', provider=''):
    """上报一次错误。任何异常都吞掉，只更新本机状态，绝不影响调用方。"""
    global _last
    try:
        cfg = _load(base, cache_dir)
        if not cfg:
            _last = {'ok': None, 'msg': '用户已关闭上报', 'ts': int(time.time())}
            return False
        now = time.time()
        win = int(now // 60)
        if win != _rate['win']:
            _rate.update(win=win, n=0)
            _sent.clear()
        if _rate['n'] >= _RATE_MAX or (event in _sent and now - _sent[event] < _EVENT_TTL):
            _last = {'ok': None, 'msg': '限频跳过', 'ts': int(now)}
            return False
        _rate['n'] += 1
        _sent[event] = now
        exc_type = ''
        stack = ''
        if exc is not None:
            try:
                exc_type = type(exc).__name__
                import traceback
                stack = ''.join(traceback.format_exception(type(exc), exc, getattr(exc, '__traceback__', None)))
            except Exception:
                exc_type = 'Exception'
        row = {
            'project': cfg['project'],
            'report_id': hashlib.sha256((uuid.uuid4().hex + str(time.time())).encode()).hexdigest()[:24],
            'event': _scrub(event)[:80],
            'exc_type': _scrub(exc_type)[:80],
            'stack_tail': _scrub(stack)[-400:],
            'version': _scrub(version)[:40],
            'build_id': _scrub(build_id)[:60],
            'provider': _scrub(provider)[:40],
            'day': time.strftime('%Y-%m-%d', time.gmtime()),
        }
        row = {k: v for k, v in row.items() if k in _FIELDS}
        body = json.dumps(row, ensure_ascii=False).encode('utf-8')
        import urllib.request
        req = urllib.request.Request(
            cfg['url'], data=body, method='POST',
            headers={
                'apikey': cfg['key'],
                'Authorization': 'Bearer ' + cfg['key'],
                'Content-Type': 'application/json',
                'Prefer': 'return=minimal',
                'User-Agent': 'ErrorReport/2.0',
            })
        with urllib.request.urlopen(req, timeout=8) as r:
            code = r.getcode()
        with _lock:
            _last = {'ok': 200 <= code < 300, 'msg': 'HTTP %d' % code, 'ts': int(time.time())}
        return True
    except Exception as e:
        with _lock:
            _last = {'ok': False, 'msg': '上报失败(已忽略): %s' % type(e).__name__, 'ts': int(time.time())}
        return False
