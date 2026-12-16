"""把三个宿主里的 Graph Memory 配置统一到一份新 server 上。

- Claude Code：删掉指向 9121 的死条目「graph-memory」和 1.0.0 的「graph_memory_v1」，
  新增一条 taskcenter（新构建，5 记忆 + 5 任务工具，数据仍是 workspace-v1）
- Codex：把 0.4.0 的 graph_memory_v1 换成 taskcenter（含 env 表——命令行覆盖在 Windows 上不可靠）
用法：python scripts/migrate-host-configs.py [--apply]   默认只演练
"""
import json
import pathlib
import re
import shutil
import sys
import time

APPLY = "--apply" in sys.argv
HOME = pathlib.Path.home()
# 从脚本位置推仓库根：写死绝对路径换个 checkout 就跑不了（check-repo 会拦这个）
REPO = pathlib.Path(__file__).resolve().parent.parent
NEW_MCP = REPO / "src-tauri/target/debug/mcp_server.exe"
NEW_SVC = REPO / "src-tauri/target/debug/graph-memory-service.exe"
DATA_DIR = pathlib.Path.home() / "AppData/Local/GraphMemory/workspace-v1"

ENTRY = {
    "command": str(NEW_MCP),
    "args": [],
    "env": {
        "GM_MEMORY_V1": "1",
        "GM_SERVICE_DIR": str(DATA_DIR),
        "GM_SERVICE_EXE": str(NEW_SVC),
        "GM_ACTOR": "claude-code",
    },
}

def plan_claude():
    p = HOME / ".claude.json"
    cfg = json.loads(p.read_text(encoding="utf-8"))
    servers = cfg.get("mcpServers", {})
    before = sorted(servers.keys())
    removed = [k for k in ("graph-memory", "graph_memory_v1") if k in servers]
    for k in removed:
        print(f"  - 删除 [{k}]  ({servers[k].get('command')})")
        servers.pop(k)
    servers["taskcenter"] = ENTRY
    print(f"  + 新增 [taskcenter] -> {NEW_MCP}")
    cfg["mcpServers"] = servers
    return p, cfg, before


CODEX_BLOCK = f"""[mcp_servers.taskcenter]
command = {json.dumps(str(NEW_MCP))}
args = []

[mcp_servers.taskcenter.env]
GM_MEMORY_V1 = "1"
GM_SERVICE_DIR = {json.dumps(str(DATA_DIR))}
GM_SERVICE_EXE = {json.dumps(str(NEW_SVC))}
GM_ACTOR = "codex"
"""

def plan_codex():
    p = HOME / ".codex/config.toml"
    lines = p.read_text(encoding="utf-8").splitlines()
    start = next(i for i, l in enumerate(lines) if l.strip() == "[mcp_servers.graph_memory_v1]")
    end = start + 1
    while end < len(lines) and not (lines[end].startswith("[") and not lines[end].startswith("[mcp_servers.graph_memory_v1")):
        end += 1
    old = lines[start:end]
    print(f"  - 替换 {len(old)} 行（0.4.0 的 graph_memory_v1）")
    new_lines = lines[:start] + CODEX_BLOCK.splitlines() + lines[end:]
    return p, "\n".join(new_lines) + "\n", old


def main():
    print(f"目标 server: {NEW_MCP}")
    print(f"数据目录   : {DATA_DIR}\n")
    for path in (NEW_MCP, NEW_SVC):
        if not path.exists():
            print(f"缺少构建产物 {path}，先 cargo build")
            return 1

    print("Claude Code (~/.claude.json):")
    cp, cc, _ = plan_claude()
    print("\nCodex (~/.codex/config.toml):")
    xp, xc, _ = plan_codex()

    if not APPLY:
        print("\n（演练模式，没有写盘。加 --apply 执行）")
        return 0

    stamp = time.strftime("%Y%m%d-%H%M%S")
    for p in (cp, xp):
        shutil.copy2(p, p.with_suffix(p.suffix + f".bak-{stamp}"))
    cp.write_text(json.dumps(cc, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    xp.write_text(xc, encoding="utf-8")
    print(f"\n已写入。备份后缀 .bak-{stamp}")
    return 0


if __name__ == "__main__":
    sys.exit(main())