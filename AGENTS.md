# LIVE直播源 · 助手须知

本文件给 AI 助手读：改动前先看这里，别凭记忆猜参数。
项目规则以 `F:\AgentWorkspace\AGENTS.md` 与 `rules\` 为准。

<!-- UI:TOKENS:START sha256=76f940f528fa7368 page=2b01ef3805e3 -->
## 设计令牌索引（`tools/ui_index.py` 生成，别手改）

- 出处：`_page.html` 里的 `:root`（暗色档）与 `[data-theme="light"]`（亮色档），**只改这里**
- 镜像（代码里取色用的副本）必须逐字跟随页面。改完跑 `init` 刷本块，再跑 `check` 过闸
- **别在页面或代码里写死色号**：要新色就加令牌，要改色就改令牌
- 自检：`python tools\ui_index.py check`（块过期 / 跨副本漂移都会报出来并退 1）

| 令牌 | _page.html·暗 | _page.html·亮 | 镜像·镜像 LIVE直播源.py·暗 | 镜像·镜像 LIVE直播源.py·亮 |
|---|---|---|---|---|
| `--bg` | `#171a20` | `#f3f5f9` | `#171a20` | `#f3f5f9` |
| `--card` | `#20252d` | `#ffffff` | `#20252d` | `#ffffff` |
| `--accent` | `#e5484d` | `#c62b31` | `#e5484d` | `#c62b31` |
| `--accent-ink` | `#230407` | `#fff` | `#230407` | `#fff` |
| `--bg-1` | `#1c2027` | `#e9edf4` | `#1c2027` | `#e9edf4` |
| `--card-2` | `#262d37` | `#f7f9fc` | `#262d37` | `#f7f9fc` |
| `--danger` | `#f2555a` | `#d13438` | `#f2555a` | `#d13438` |
| `--font` | `"Microsoft YaHei UI","Microsoft YaHei","PingFang SC","Segoe UI",system-ui,sans-serif` | - | `"Microsoft YaHei UI","Microsoft YaHei","PingFang SC","Segoe UI",system-ui,sans-serif` | - |
| `--fs-body` | `13px` | - | `13px` | - |
| `--fs-h` | `14px` | - | `14px` | - |
| `--fs-meta` | `12px` | - | `12px` | - |
| `--fs-micro` | `11px` | - | `11px` | - |
| `--fs-title` | `20px` | - | `20px` | - |
| `--info` | `#4f8cff` | `#1a5fd0` | `#4f8cff` | `#1a5fd0` |
| `--line` | `#303844` | `#e2e7ef` | `#303844` | `#e2e7ef` |
| `--line-2` | `#3e4856` | `#d3dae5` | `#3e4856` | `#d3dae5` |
| `--mono` | `"Cascadia Mono",Consolas,"Courier New",monospace` | - | `"Cascadia Mono",Consolas,"Courier New",monospace` | - |
| `--ok` | `#3ecf8e` | `#12a150` | `#3ecf8e` | `#12a150` |
| `--r-btn` | `8px` | - | `8px` | - |
| `--r-card` | `10px` | - | `10px` | - |
| `--r-pill` | `999px` | - | `999px` | - |
| `--shadow-1` | `0 1px 0 rgba(0,0,0,.18)` | `0 1px 0 rgba(16,30,54,.04)` | `0 1px 0 rgba(0,0,0,.18)` | `0 1px 0 rgba(16,30,54,.04)` |
| `--shadow-2` | `0 14px 40px rgba(0,0,0,.45)` | `0 18px 40px rgba(20,34,60,.14)` | `0 14px 40px rgba(0,0,0,.45)` | `0 18px 40px rgba(20,34,60,.14)` |
| `--txt` | `#e7ebf1` | `#17202b` | `#e7ebf1` | `#17202b` |
| `--txt-2` | `#a3aebe` | `#4a5563` | `#a3aebe` | `#4a5563` |
| `--txt-3` | `#76818f` | `#7b8794` | `#76818f` | `#7b8794` |
| `--warn` | `#f0b429` | `#a86f00` | `#f0b429` | `#a86f00` |
<!-- UI:TOKENS:END -->
