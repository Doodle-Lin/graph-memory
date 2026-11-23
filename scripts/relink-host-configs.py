"""Report (and optionally repoint) host MCP configs that still reference an older install path.

After an upgrade the binaries live in versions/<new>, but a host config that points at
versions/<old>/mcp_server.exe keeps working against the old build with no visible warning — a stale
agent is worse than a broken one, because nothing tells the user. This step finds those references
and, with -RepointHosts, rewrites them in place after backing the file up.
"""
import json
import pathlib
import shutil
import sys
import time

repo = pathlib.Path(__file__).resolve().parent.parent
marker = 'graph-memory-service.exe'
hosts = [
    ('claude-code', pathlib.Path.home() / '.claude.json'),
    ('claude-code', pathlib.Path.home() / '.claude' / 'settings.json'),
]

def find_old_paths(text, new_dir):
    hits = set()
    import re
    for match in re.finditer(r'versions[\\\\/]+(\d+\.\d+\.\d+)[\\\\/]+[A-Za-z0-9_.-]*graph-memory-(service|cli)\.exe', text):
        if match.group(1) != new_dir:
            hits.add(match.group(1))
    return hits

def main():
    apply = '--apply' in sys.argv
    new_dir = sys.argv[1] if len(sys.argv) > 1 else ''
    if not new_dir:
        print('usage: relink-host-configs.py <new-version> [--apply]')
        return 2
    found = False
    for host, path in hosts:
        if not path.is_file():
            continue
        text = path.read_text(encoding='utf-8', errors='replace')
        olds = find_old_paths(text, new_dir)
        if not olds:
            continue
        found = True
        print(f'{host}: {path} still points at versions/{sorted(olds)}')
        print(f'   {host}: 期望指向 versions/{new_dir}；不修的话 Agent 会继续用旧构建（不报错，只是不更新）')
        if not apply:
            continue
        shutil.copy2(path, path.with_suffix(path.suffix + '.bak-' + time.strftime('%Y%m%d-%H%M%S')))
        updated = text
        for old in olds:
            updated = updated.replace(f'versions\\\\{old}\\\\', f'versions\\\\{new_dir}\\\\')
            updated = updated.replace(f'versions\\{old}\\', f'versions\\{new_dir}\\')
        if path.suffix == '.json':
            json.loads(updated)  # refuse to write a broken config
        path.write_text(updated, encoding='utf-8')
        print(f'   {host}: 已改指向 versions/{new_dir}（原文件已备份）')
    if not found:
        print(f'宿主配置都指向 versions/{new_dir}（或未配置 Graph Memory），无需修改')
    return 0

if __name__ == '__main__':
    raise SystemExit(main())
