# 发布手册（1.0.0 起适用）

本文件是发布前的**检查清单与运行手册**。任何一条没有证据，就不算可发布。

## 版本单一来源

`src-tauri/Cargo.toml` 的 `[package] version` 是唯一来源。`scripts/package-release.ps1` 会校验
`desktop/GraphMemory.Desktop/GraphMemory.Desktop.csproj` 的 `<Version>` 与
`src-tauri/src/bin/mcp_server.rs` 里 `serverInfo.version` 与之一致，不一致直接失败并打印三方取值。

升级版本时同时改这三处，再跑一次打包（它会重写 `VERSION.txt` 与 `SHA256SUMS.txt`）。

## 构建发布包

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File scripts\package-release.ps1
```

产物：

```
artifacts/release/graph-memory-<版本>-win-x64/        目录（233 个文件，约 197 MB）
artifacts/release/graph-memory-<版本>-win-x64.zip     分发包（约 77 MB）
```

目录里含 4 个 Rust 可执行文件、自包含的桌面运行时、`README.md`、`VERSION.txt`、`SHA256SUMS.txt`，以及
`graph-memory-hook.ps1` / `graph-memory-log.ps1` / `install-host-hooks.ps1` / `gm.cmd`（随桌面一起发布）。

## 验证发布包（必做）

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File scripts\verify-release.ps1 `
    -Package artifacts\release\graph-memory-<版本>-win-x64
```

它按顺序检查：目录完整性、版本一致性、逐文件 SHA256、ZIP 解压到全新临时目录后
`GraphMemory.Desktop.exe --smoke-test` 退出码、解压出的 `mcp_server.exe` 的 MCP initialize 版本、
以及一次真实往返（服务 → 建项目/记忆 → 导出 → 校验 → 恢复到空目录 → 计数一致 → 再导出 payload 哈希相同）。

判定：**只有 `VERIFY-RELEASE ok ... failures=0` 才算通过**；失败必须保留输出的 JSON。

## 源码回归（必做）

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File scripts\test-windows.ps1 `
    -Dotnet <dotnet.exe> -Python python
```

覆盖 Rust 单元测试、Python 服务/备份/召回门禁/误召回探针、hook CLI、安装器（临时 HOME）、
编辑器控件套件、升级回滚演练（临时 LOCALAPPDATA）、DSH 插件模拟、压缩浸泡、首次使用走查、视觉帧、桌面 smoke。

## 发布前人工检查

1. `CHANGELOG.md` 有本版本的条目，且"已知限制"写的是**事实**，不是愿望。
2. `docs/design/ACCEPTANCE.md` 的每条验收都有可复查证据（命令输出 / 截图路径 / 用例名）。
3. 在干净环境里走一遍：解压 → 双击 `GraphMemory.Desktop.exe` → 首页空态 → 添加项目并绑定目录 →
   接入页 `装上自动写入` → 在宿主里干一件小事 → 看板出现记录。
4. 备份演练：`graph-memory-backup export/verify/restore` 各一次，恢复只写空目录。
5. 升级与回滚演练：`scripts/upgrade-local-install.ps1 -Apply` 后 `-Rollback`，两次都要看 board 校验结果。

## 安装、升级、回滚、卸载

- 安装：解压分发包到任意目录（建议 `%LOCALAPPDATA%\GraphMemory\versions\<版本>`），直接运行桌面 exe。
  桌面会在需要时拉起同目录的服务；`gm.cmd` 也在同目录。
- 升级：`scripts/upgrade-local-install.ps1 -Apply`（先导出并校验快照，再备份整份安装，失败自动还原）。
- 回滚：`scripts/upgrade-local-install.ps1 -Rollback`；演练用 `scripts/rollback-drill.ps1`（临时目录，不碰真实安装）。
- 卸载宿主钩子：`install-host-hooks.ps1 -Uninstall`（只删自己加的那一条，字节级还原）。
- 卸载应用：删除安装目录即可；数据在 `%LOCALAPPDATA%\GraphMemory\workspace-v1`，不受影响，需自行删除。

## 升级后必须处理的宿主路径

安装目录带版本号（`versions\<版本>`），而宿主配置里的 MCP 命令写的是绝对路径。升级到新版本后，
**旧路径仍然存在**，所以 Agent 会继续用旧构建而且不报错——这比报错更危险。

- `scripts/upgrade-local-install.ps1` 结束时自动扫描 `~/.claude.json`、`~/.claude/settings.json`，
  列出仍指向旧版本的条目；加 `-RepointHosts` 会先备份再改写，并校验 JSON 仍然合法。
- 手工等价操作：把配置里 `versions\<旧版本>\` 全部替换成 `versions\<新版本>\`，然后重启宿主。
- DRY-RUN 独立检查：`python -X utf8 scripts/relink-host-configs.py 1.0.0`（不带 `--apply` 只报告）。
## 隐私与数据边界

- 全部数据留在本机 `%LOCALAPPDATA%\GraphMemory\workspace-v1`；服务只监听 `127.0.0.1` 随机端口。
- 不发遥测、无账号。钩子只写本地库；`GM_HOOK_DEBUG=1` 的调试日志也在本地。
- **唯一的对外网络请求**：启用语义检索时，服务会从 `https://hf-mirror.com` 下载 `bge-small-zh-v1.5` 模型并缓存到本地；此外不发起任何外部请求。纯关键词模式不需要联网。
- 浏览器来源的请求被拒绝（带 `Origin` 头返回 403），服务只接受本机客户端。
- 记录正文来自宿主会话，`Remove-Secrets` 会过滤常见密钥形态（`sk-…`、`Bearer …`、`api_key=…`、
  cookie 等）。**这不是安全边界**：不要把密钥粘进会话。

## 回滚策略（发布后发现问题）

1. 用 `-Rollback` 回到上一个已备份的安装；
2. 数据侧用最近一次 `upgrade-backups\*\work-memory.gmbackup` 恢复到空目录再切换；
3. 在 `CHANGELOG.md` 顶部补一条"撤回/修复"说明，并注明受影响版本。
