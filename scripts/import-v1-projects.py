"""把 v1 记忆库里的项目搬成 v2 任务中心的项目（只搬名字 + 目录绑定，不搬记录）。

用法：
    python scripts/import-v1-projects.py                 # 演练：只打印计划
    python scripts/import-v1-projects.py --apply         # 真写
    python scripts/import-v1-projects.py --apply --with-missing   # 目录已消失的也导（不绑工作区）

服务地址取 GM_API_URL，否则 http://127.0.0.1:8752。
幂等：名字已存在的 v2 项目跳过；目录已被别的 v2 项目占用的跳过并说明。
"""
import argparse
import json
import os
import sys
import urllib.error
import urllib.request
from pathlib import Path

BASE = (os.environ.get("GM_API_URL") or "http://127.0.0.1:8752").rstrip("/")


def call(path, body=None, method=None):
    url = BASE + path
    data = None if body is None else json.dumps(body, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(url, data=data, method=method or ("POST" if body else "GET"),
                                 headers={"Content-Type": "application/json; charset=utf-8"})
    with urllib.request.urlopen(req, timeout=15) as r:
        return json.loads(r.read().decode("utf-8"))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--apply", action="store_true")
    ap.add_argument("--with-missing", action="store_true", help="目录已不存在的也建项目（不绑工作区）")
    a = ap.parse_args()

    try:
        v1 = call("/api/v1/projects")["projects"]
        v2 = call("/api/v2/projects")["projects"]
    except Exception as e:
        print(f"读不到服务（{BASE}）：{e}")
        return 1

    v2_names = {p["name"] for p in v2}
    v2_paths = {}
    for p in v2:
        for w in p.get("workspaces", []):
            v2_paths[w["path"].lower()] = p["name"]

    plan = []
    seen = set(v2_names)  # v2 已有 + 本批已排进去的，避免同名撞车
    for p in v1:
        name, directory = p.get("name", "").strip(), (p.get("directory") or "").strip()
        if name == "未归属收件箱（项目待确认）":
            plan.append((name, directory, "skip", "收件箱不是项目"))
            continue
        if name in seen:
            why = "v2 里已有同名项目" if name in v2_names else "本批里重名（v2 项目名唯一），改个名字再导"
            plan.append((name, directory, "skip", why))
            continue
        if not directory:
            plan.append((name, directory, "skip", "v1 里没有绑定目录"))
            continue
        native = Path(directory.replace("/", os.sep))
        if not native.is_dir():
            if a.with_missing:
                plan.append((name, directory, "create", "目录已不存在 → 建项目、不绑工作区"))
            else:
                plan.append((name, directory, "skip", "目录已不存在"))
            continue
        key = native.as_posix().lower().replace("\\", "/")
        if key in v2_paths:
            plan.append((name, directory, "skip", f"该目录已属于 v2 项目「{v2_paths[key]}」"))
            continue
        plan.append((name, directory, "create", "建项目 + 绑为 main 工作区"))
        seen.add(name)

    width = max((len(n) for n, *_ in plan), default=10)
    created = 0
    for name, directory, action, why in plan:
        mark = "＋" if action == "create" else "－"
        print(f"  {mark} {name:<{width}}  {directory or '(无目录)'}")
        print(f"      {why}")
        if action == "create" and a.apply:
            body = {"name": name}
            if a.with_missing and not Path(directory.replace("/", os.sep)).is_dir():
                pass
            else:
                body["workspaces"] = [{"path": directory, "role": "main"}]
            try:
                call("/api/v2/projects", body)
                created += 1
            except urllib.error.HTTPError as e:
                print(f"      写入失败：{e.code} {e.read().decode('utf-8', 'replace')[:120]}")

    todo = sum(1 for _, _, act, _ in plan if act == "create")
    print()
    if a.apply:
        print(f"已创建 {created} / {todo} 个项目")
    else:
        print(f"演练：将创建 {todo} 个，跳过 {len(plan) - todo} 个（加 --apply 执行）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
