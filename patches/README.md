# 热更补丁（LIVE直播源）

exe 里的主程序是"可替换文件"，改主程序不用重发整包，只需要在这里出一份签名补丁。

## 补丁记录

**seq=3（2026-12-15）· 修「检查更新」读不到升级源**
- 现象：1.5.0 用户点「检查更新」频繁报「读取升级源失败」（云端 26 条，跨 26 个会话，12-09～12-14 持续）。
- 根因：清单只有一个真源（raw 直连）。jsDelivr 那条备用写的是 `@<分支名>`，而 jsDelivr 只认 `库/路径` 或 `@<tag>` —— **从上线起每次都是 404**，等于没有备用；raw 在国内一断就全线失败。
- 改动：`LIVE直播源.py` 清单源改为 raw → gh-proxy → ghfast.top → jsDelivr（不带版本），整轮限 45 秒，失败日志写清「几次尝试 + 每个源什么错」；`hotpatch_live.py` 补丁源同样加两个前缀代理、jsDelivr 去掉 `@main`。
- 实测：正常 / raw 全断 两种情形都能读到 1.5.0 并验签通过；全断时返回失败且日志带原因；本地模拟目录装 seq=3 后两文件 sha 与清单一致、`current.json` seq=3。

**seq=4（2026-12-17）· 节目单类降级提示不再进云端**
- 现象：`EPG 抓取失败` 7 天 275 条、`内置节目单抓取失败` 10 条、`内置第三方节目表抓取失败` 2 条 —— 同一台机器每 30 分钟一条，把真故障全埋了。
- 根因：这三类都自带「不影响其它功能」，本是降级提示却按 error 上报；12-13 加的 6 小时节流只进了源码，exe（12-02 打的）里没有这段，所以一直刷。
- 改动：`LIVE直播源.py` 增 `_REPORT_SILENT_PREFIX`，这三类**只写本地 client.log，不再上报云端**；`_REPORT_THROTTLE` 只留「所有地址」。
- 实测：线上 raw 回读验签 PASS、zip 内文件 sha 与清单一致；模拟目录装 seq=4 后 `installed_seq=4`。

## 客户端怎么用
- 启动先跑补丁（`app.py` → `patcher.boot()`），再加载 `LIVE直播源.py`（优先 exe 同级，其次包内）。
- 每次启动探活成功才认补丁；连续两次起不来就自动回滚到上一份。
- 补丁源顺序：raw.githubusercontent.com → gh-proxy.com 前缀 → ghfast.top 前缀 → GitHub Pages → jsDelivr（不带版本，取最新 tag）；可用环境变量 `LIVE_PATCH_BASE` 顶掉（自测用）。
- 状态与日志：exe 同级 `.hotpatch-live\`（current.json / pending.json / backup\）、`hotpatch-live.log`。
- 诊断口 `/api/diag` 的 `patchSeq` 就是当前生效补丁序号。

## 出一份补丁（2026-12-17 起用通用打包器）
```bat
python F:\AgentWorkspace\tools\热更打包.py --app live --seq 5 ^
  --repo F:\AgentWorkspace\projects\LIVE直播源\repo ^
  --files LIVE直播源.py --min-launcher 1.5.0
```
一次写完 `patches\` 与 `docs\patches\` 两份、自动签名并自验（同一份字节，不用手抄）。
私钥是二进制 32 字节（`F:\AgentWorkspace\secrets\raw\live-iptv-ed25519.key`），打包器已兼容二进制与十六进制两种格式。
**seq=5（2026-12-18）· EPG 抓取失败的诊断与容错**
- 现象：`EPG 抓取失败(界面显示 —，不影响其它功能): syntax error: line 1, column 0`，12-18 仍在报。
- 根因：`_epg_parse` 把响应直接丢给 ElementTree，而这句话只在「内容根本不是 XML」时出现（源站 404/403 文本、JSON 报错体、挑战页）；deflate 压缩也没解。用户只看到含糊的 syntax error，分不清是源站挂了还是地址填错。
- 改动：`_epg_fetch` 增加 deflate/zlib 解压，检查 Content-Type 与首个非空白字节，非 XML 时直接抛「源站返回的不是节目单 XML（Content-Type: …，开头：…）」；`_epg_parse` 剥 BOM/NUL/空白，解析失败带前 160 字预览，根元素不是 `<tv>` 时报「不是 XMLTV（根元素 <html>）」。失败兜底不变：仍回落内置央视节目单，界面照常有节目。
- 实测：Not Found / 空内容 / gzip / deflate / 带 BOM / HTML 挑战页 / 正常 XML 七种输入逐一验过；`EPG 抓取失败`与`内置节目单抓取失败`上报 0 次，`所有地址均失败`等真故障仍上报。

**seq=6（2026-12-18）· 单源失败不再进云端，缓存损坏自愈**
- 现象：12-17/12-18 云端 12 条 `源[德国/美国/朝鲜…·iptv-org] 所有地址(含备选)均失败`，一个源一个指纹；另有 1 条 `缓存加载失败: Expecting value`。
- 根因：单源挂掉是上游常态（iptv-org 里不少国家台早没画面），界面已用「0 条」标出，却仍按 WARN 上报；6 小时节流是进程内内存，重启即清零，一天开几次就几条。缓存文件损坏（断电/写一半）被当成异常报出去，其实重抓一轮就好。
- 改动：①`_REPORT_SILENT_SUBSTR` 收走「所有地址(含备选)均失败」，只写本地 client.log；②聚合信号顶替：所有启用源同时抓不到时报一条 `全部数据源不可用：N 个源全部抓取失败`（措辞必须带「失败」，否则 log() 判不出级别、等于静默）；③`读取升级源失败` 加 24 小时节流；④缓存解析失败改为把坏文件改名 `<名>.bad.json` + 打「提示:」前缀（该前缀本就跳过上报），本轮自动重抓。
- 实测：`测直播源降噪.py` 七个用例 + 升级源限频 + 全挂/单活/空三种聚合判定全部 PASS；`py_compile` 通过。

**seq=10（2026-12-22）· 「检查更新」45 秒里只试到 1 个源，镜像白写**
- 现象：1.5.1 仍在报 `读取升级源失败（1 次尝试都失败）：raw.githubusercontent.com(The read operation timed out)`（12-18～12-21，多台机器，`7431afbee5cb4f3e` 等 4 个指纹 9 条）。
- 根因：清单源确实是 raw→gh-proxy→ghfast→jsDelivr 四条，但每条固定 12 秒、且按「剩余 45 秒」硬截断。国内 raw 一路超时，第一个源就把预算吃掉，后面三个镜像一个都没轮到——等于写了没用。附带缺陷：镜像的报错行把 host 取成了 `raw.githubusercontent.com`（`split("//")[-1]` 取到的是内层地址），日志里看不出镜像到底试没试过。
- 改动：`LIVE直播源.py` 的 `check_self_update` 改成按剩余时间切片——单源最多 8 秒（清单、签名各占一半），剩余时间按「还要试几个源」均分，保证头 3 个源都能被摸到；超预算时补一条「剩余时间不足（试到第 N 个源）」；镜像报错的 host 改为真实第一段（`split("//", 1)[1].split("/", 1)[0]`）。
- 实测：三项单测全 PASS——① raw 全断时 gh-proxy 被轮到并成功拿到 1.5.2；② 全断时日志同时出现 `gh-proxy.com` / `ghfast.top` / `cdn.jsdelivr.net` 各自的原因；③ 单源超时最大 8.0 秒（旧版 12 秒）。`py_compile` 通过。

**seq=11（2026-12-23）· 连接阶段卡死时，45 秒预算仍然被第一个源吃光**
- 现象：seq=10 上线后同一台机器（DESKTOP-KR4PFE3，12-23 早）两分钟里报两条：`读取升级源失败（1 次尝试都失败）：raw.githubusercontent.com(<urlopen error timed out>)` 和 `（4 次尝试都失败）：…；剩余时间不足`。
- 根因：`urlopen(timeout=…)` 只管单次 socket 读写；**DNS 解析 / 连接排队卡住时不受它约束**，一次调用能拖 30 秒以上。于是「按剩余时间均分」算出来的 8 秒没有意义，第一个源照样把 45 秒吃光，后面三个镜像一个都没摸到——所以同一次检查既可能显示「试了 4 个源」，也可能显示「只试了 1 个源」。
- 改动：新增 `_fetch_deadline(url, secs)`，用一次性守护线程 + `join(secs)` 做**硬墙钟**，超了就把线程丢下、立刻换下一个源。单源硬上限 6 秒（清单 3.5s + 签名 2.5s，按剩余预算再收），预算剩不到 3 秒才判「剩余时间不足」。
- 实测：三项单测全 PASS——① 四源全部「卡死 4×timeout」时总耗时 28.0 秒（旧版必然 45 秒满额且只试 1 个源），日志里 raw / gh-proxy / ghfast / jsDelivr 四个源各自留了 `清单:硬超时 3.5s`；② 调用方在每个源上最长停留 3.51 秒（上限 7 秒）；③ raw 卡死、gh-proxy 正常时能从镜像拿到清单并返回新版本。`py_compile` 通过。

