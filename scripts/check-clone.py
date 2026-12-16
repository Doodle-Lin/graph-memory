"""干净克隆自检：从提交里 clone 一份出来，确认"别人拿到这个仓库"也能用。\n\n用 --no-hardlinks：仓库可能在另一个盘上（E: → C: 时硬链接会报 "Improper link"），\n这份仓库的 .git 只有几十 MB，复制一遍比修一个跨盘假设便宜。

本地能跑不代表克隆能跑——这已经踩过两次：共享驱动被 ignore 规则漏掉、
文档里写死的断言数量。这个脚本换一个工作目录，用克隆里的文件重跑关键检查。

检查：关键文件在不在、每个 Python 脚本能不能编译、克隆里跑 check-repo / check-docs。
不构建 Rust（太慢，且 cargo 的依赖解析与克隆无关）。
"""
import py_compile
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

REQUIRED = [
    "README.md",
    "web/index.html",
    "web/app.js",
    "web/app.css",
    "scripts/verify-all.ps1",
    "scripts/verify-task-center.py",
    "scripts/verify-task-mcp.py",
    "scripts/verify-first-run-ui.py",
    "scripts/verify-ui-flows.py",
    "scripts/verify-v1-memories.py",
    "scripts/check-docs.py",
    "scripts/check-repo.py",
    "scripts/ui_harness.py",
    "skills/task-center/SKILL.md",
    "docs/design/TASK_CENTER_UI_SPEC.md",
    "docs/design/TASK_CENTER_API_V2.md",
    "docs/design/TASK_CENTER_VERIFY.md",
    "src-tauri/Cargo.toml",
]


def main() -> int:
    problems = []
    work = Path(tempfile.mkdtemp(prefix="gm-clone-"))
    clone = work / "repo"
    try:
        r = subprocess.run(
            ["git", "clone", "--quiet", "--local", "--no-hardlinks", str(ROOT), str(clone)],
            capture_output=True, text=True,
        )
        if r.returncode != 0:
            print("clone 失败：" + (r.stderr or "").strip()[:300])
            return 1

        tracked = subprocess.run(["git", "ls-files"], cwd=clone, capture_output=True, text=True).stdout.split()
        print(f"克隆里 {len(tracked)} 个文件（提交 {subprocess.run(['git','rev-list','--count','HEAD'], cwd=clone, capture_output=True, text=True).stdout.strip()}）")

        for rel in REQUIRED:
            if not (clone / rel).is_file():
                problems.append(f"克隆里缺少 {rel}")

        scripts = sorted((clone / "scripts").glob("*.py"))
        for script in scripts:
            try:
                py_compile.compile(str(script), cfile=str(work / "x.pyc"), doraise=True)
            except Exception as e:  # noqa: BLE001 - 任何编译错误都要报出来
                problems.append(f"{script.name} 编译失败：{e}")

        for name in ("check-repo.py", "check-docs.py"):
            r = subprocess.run(
                [sys.executable, str(clone / "scripts" / name)],
                cwd=clone, capture_output=True, text=True,
            )
            tail = (r.stdout or "").strip().splitlines()
            summary = tail[-1] if tail else (r.stderr or "").strip()[:200]
            print(f"{name}: exit={r.returncode} | {summary}")
            if r.returncode != 0:
                problems.append(f"克隆里 {name} 没通过：{summary}")
    finally:
        shutil.rmtree(work, ignore_errors=True)

    print()
    for p in problems:
        print("✗ " + p)
    if problems:
        print(f"{len(problems)} 个问题")
        return 1
    print("干净克隆可以直接用")
    return 0


if __name__ == "__main__":
    sys.exit(main())
