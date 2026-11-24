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
        # Byte-level edit on purpose: these configs are not always pure UTF-8, and decoding with
        # errors="replace" then re-encoding silently corrupts every byte it could not decode (this
        # happened once and broke a real ~/.claude.json). Only the ASCII path fragment changes.
        raw = path.read_bytes()
        try:
            text = raw.decode('utf-8-sig')
        except UnicodeDecodeError:
            print(f'{host}: {path} is not UTF-8; 拒绝修改（请手工把 versions/<旧版本>/ 改成 versions/{new_dir}/）')
            continue
        olds = find_old_paths(text, new_dir)
        if not olds:
            continue
        found = True
        print(f'{host}: {path} still points at versions/{sorted(olds)}')
        print(f'   {host}: 期望指向 versions/{new_dir}；不修的话 Agent 会继续用旧构建（不报错，只是不更新）')
        if not apply:
            continue
        shutil.copy2(path, path.with_suffix(path.suffix + '.bak-' + time.strftime('%Y%m%d-%H%M%S')))
        updated_raw = raw
        for old in olds:
            for pattern in (f'versions\\\\{old}\\\\'.encode(), f'versions\\{old}\\'.encode(),
                            f'versions/{old}/'.encode()):
                updated_raw = updated_raw.replace(pattern, pattern.replace(old.encode(), new_dir.encode()))
        # Refuse to keep a config that no longer parses.
        try:
            if path.suffix == '.json':
                json.loads(updated_raw.decode('utf-8-sig'))
        except Exception as error:
            print(f'   {host}: 改写后无法解析（{error}），已放弃写入，原文件未动')
            continue
        path.write_bytes(updated_raw)
        print(f'   {host}: 已改指向 versions/{new_dir}（原文件已备份）')
    if not found:
        print(f'宿主配置都指向 versions/{new_dir}（或未配置 Graph Memory），无需修改')
    return 0

if __name__ == '__main__':
    raise SystemExit(main())