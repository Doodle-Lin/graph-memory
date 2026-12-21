"""干净克隆自检：从提交里 clone 一份出来，确认"别人拿到这个仓库"也能用。\n\n用 `git worktree` 而不是 `clone`：不复制对象，只把 HEAD 检出到临时目录；\n`clone --local` 在跨盘时会因为硬链接失败（"Improper link"），关掉硬链接又要复制 70 MB。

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
    "docs/TEAM.md",
    "start-team.cmd",
    "start-team.command",
    "web/index.html",
    "web/team.html",
    "web/app.js",
    "web/app.css",
    "web/roundtable.js",
    "web/staff.js",
    "web/portfolio.js",
    "web/portfolio.css",
    "scripts/verify-all.ps1",
    "scripts/verify-task-center.py",
    "scripts/verify-task-mcp.py",
    "scripts/verify-team.py",
    "scripts/verify-team-ui.py",
    "scripts/verify-team-only.py",
    "scripts/verify-portfolio.py",
    "scripts/verify-browser.py",
    "scripts/verify-duty.py",
    "scripts/verify-repair-tree.py",
    "scripts/verify-supervisor.py",
    "scripts/verify-dsh-team.py",
    "scripts/verify-first-run-ui.py",
    "scripts/verify-ui-flows.py",
    "scripts/verify-v1-memories.py",
    "scripts/check-docs.py",
    "scripts/check-repo.py",
    "scripts/ui_harness.py",
    "scripts/team/roundtable.py",
    "scripts/team/join.py",
    "scripts/team/server.py",
    "scripts/team/python_check.py",
    "scripts/team/web_check.py",
    "scripts/team/browser_check.py",
    "scripts/team/web_modules.cjs",
    "scripts/team/portfolio.py",
    "scripts/team/project_watch.py",
    "scripts/team/project_update.py",
    "scripts/team/pick_directory.py",
    "scripts/team/staff.py",
    "scripts/team/duty.py",
    "scripts/team/goal_flow.py",
    "scripts/team/repair_tree.py",
    "scripts/team/supervisor.py",
    "scripts/team-login.ps1",
    "scripts/team/SKILL.md",
    "scripts/team/EMPLOYEE.md",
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
        # worktree 不复制对象，只把 HEAD 检出到一个新目录——比 clone 快一个数量级。
        # 语义对我们够用：检出的就是"提交里的东西"。
        r = subprocess.run(
            ["git", "worktree", "add", "--detach", str(clone), "HEAD"],
            capture_output=True, text=True,
        )
        if r.returncode != 0:
            print("worktree 失败：" + (r.stderr or "").strip()[:300])
            return 1

        tracked = subprocess.run(["git", "ls-files"], cwd=clone, capture_output=True, text=True).stdout.split()
        print(f"HEAD 检出 {len(tracked)} 个文件（提交 {subprocess.run(['git','rev-list','--count','HEAD'], cwd=clone, capture_output=True, text=True).stdout.strip()}）")

        for rel in REQUIRED:
            if not (clone / rel).is_file():
                problems.append(f"检出里缺少 {rel}")

        scripts = sorted(p for p in (clone / "scripts").rglob("*.py") if "__pycache__" not in p.parts)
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
                problems.append(f"检出里 {name} 没通过：{summary}")
    finally:
        subprocess.run(["git", "worktree", "remove", "--force", str(clone)], cwd=ROOT,
                       capture_output=True)
        subprocess.run(["git", "worktree", "prune"], cwd=ROOT, capture_output=True)
        shutil.rmtree(work, ignore_errors=True)

    print()
    for p in problems:
        print("✗ " + p)
    if problems:
        print(f"{len(problems)} 个问题")
        return 1
    print("提交检出的这份可以直接用")
    return 0


if __name__ == "__main__":
    sys.exit(main())
