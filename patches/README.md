# 热更补丁（LIVE直播源）

exe 里的主程序是"可替换文件"，改主程序不用重发整包，只需要在这里出一份签名补丁。

## 补丁记录

**seq=3（2026-12-15）· 修「检查更新」读不到升级源**
- 现象：1.5.0 用户点「检查更新」频繁报「读取升级源失败」（云端 26 条，跨 26 个会话，12-09～12-14 持续）。
- 根因：清单只有一个真源（raw 直连）。jsDelivr 那条备用写的是 `@<分支名>`，而 jsDelivr 只认 `库/路径` 或 `@<tag>` —— **从上线起每次都是 404**，等于没有备用；raw 在国内一断就全线失败。
- 改动：`LIVE直播源.py` 清单源改为 raw → gh-proxy → ghfast.top → jsDelivr（不带版本），整轮限 45 秒，失败日志写清「几次尝试 + 每个源什么错」；`hotpatch_live.py` 补丁源同样加两个前缀代理、jsDelivr 去掉 `@main`。
- 实测：正常 / raw 全断 两种情形都能读到 1.5.0 并验签通过；全断时返回失败且日志带原因；本地模拟目录装 seq=3 后两文件 sha 与清单一致、`current.json` seq=3。

## 客户端怎么用
- 启动先跑补丁（`app.py` → `patcher.boot()`），再加载 `LIVE直播源.py`（优先 exe 同级，其次包内）。
- 每次启动探活成功才认补丁；连续两次起不来就自动回滚到上一份。
- 补丁源顺序：raw.githubusercontent.com → gh-proxy.com 前缀 → ghfast.top 前缀 → GitHub Pages → jsDelivr（不带版本，取最新 tag）；可用环境变量 `LIVE_PATCH_BASE` 顶掉（自测用）。
- 状态与日志：exe 同级 `.hotpatch\\`（current.json / pending.json / backup\\）、`hotpatch.log`。
- 诊断口 `/api/diag` 的 `patchSeq` 就是当前生效补丁序号。

## 出一份补丁
```bat
python F:\AgentWorkspace\projects\热点新闻\tools\热更原型.py pack ^
  --app live --seq 2 ^
  --src  <改了文件的暂存目录> ^
  --files LIVE直播源.py ^
  --out  F:\AgentWorkspace\projects\LIVE直播源\repo\patches ^
  --min-launcher 1.5.0 --key <私钥转成的十六进制文件>
```
然后把 `patches\\` 三件套（patch.json / patch.sig / live-patch-<seq>.zip）**原样复制**到 `docs\\patches\\`。
不要重新 pack 第二份：时间戳变了签名就变了，必须同一份字节。

私钥是二进制 32 字节（`F:\AgentWorkspace\secrets\raw\live-iptv-ed25519.key`），`ed25519密钥工具.py` 只吃十六进制文本，
签名时直接用项目里的 `_ed25519.signature(raw, sk)` 签 `version.json` / 用 hex 文本喂 pack 工具。