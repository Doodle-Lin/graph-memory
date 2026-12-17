"""Manage isolated per-ticket Git worktrees for project staff.

用法：
    python scripts/team/worktree.py create --project <path> --ticket <id> --alias <name> [--base <ref>]
    python scripts/team/worktree.py list --project <path>
    python scripts/team/worktree.py status --project <path> --ticket <id>
    python scripts/team/worktree.py remove --project <path> --ticket <id> [--force]

worktree 固定位于 <project>/.task-center/employees/worktrees/<ticket>，分支固定为
staff/<ticket 前8位>-<清洗后的 alias>。只操作指定项目的 worktree：不复制整个仓库，
不触碰主工作区的 checkout/stash/reset，remove 也不删除分支。
"""
import argparse
import json
import os
import re
import subprocess
from pathlib import Path

WORK_DIR = (".task-center", "employees", "worktrees")
TICKET_RE = re.compile(r"[A-Za-z0-9_-]{1,64}")
ALIAS_BAD_RE = re.compile(r"[^\w-]", re.UNICODE)
WINDOWS_DEVICE_RE = re.compile(r"(CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9])(\..*)?", re.I)
# 这些环境变量会把 git 指向别的仓库/索引，可能导致操作落到主工作区以外。
GIT_ENV_DROP = {
    "GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "GIT_COMMON_DIR",
    "GIT_OBJECT_DIRECTORY", "GIT_ALTERNATE_OBJECT_DIRECTORIES",
    "GIT_NAMESPACE", "GIT_PREFIX", "GIT_CEILING_DIRECTORIES",
    "GIT_SSH_COMMAND", "GIT_ASKPASS", "GIT_TERMINAL_PROMPT", "GIT_EXTERNAL_DIFF",
    "GIT_EDITOR", "GIT_PAGER", "GIT_SEQUENCE_EDITOR", "GIT_SSH_VARIANT",
}


def _git(cwd, *args):
    """以 argv 列表运行 git -C <cwd>，不经过 shell。"""
    env = {key: value for key, value in os.environ.items()
           if key.upper() not in GIT_ENV_DROP
           and not key.upper().startswith("GIT_CONFIG_")}
    try:
        return subprocess.run(
            ["git", "-C", str(cwd), *args],
            capture_output=True, text=True, encoding="utf-8", errors="replace",
            env=env,
        )
    except FileNotFoundError as exc:
        raise ValueError("未找到 git 命令，请先安装 Git") from exc


def _failure(result, action):
    """把 git 自己的 stderr（没有则退回 stdout）作为报错内容。"""
    detail = (result.stderr or "").strip() or (result.stdout or "").strip()
    if not detail:
        detail = f"git 退出码 {result.returncode}"
    return ValueError(f"{action}失败：{detail}")


def _ticket(ticket):
    if not isinstance(ticket, str) or TICKET_RE.fullmatch(ticket) is None:
        raise ValueError("待办编号仅允许 1 至 64 位字母、数字、下划线或短横线")
    if WINDOWS_DEVICE_RE.fullmatch(ticket):
        raise ValueError("待办编号不能使用 Windows 保留设备名")
    return ticket


def _alias(alias):
    if not isinstance(alias, str):
        raise ValueError("化名无效")
    cleaned = ALIAS_BAD_RE.sub("", alias)
    if not cleaned:
        raise ValueError("化名清洗后为空，请使用字母、汉字、数字、下划线或短横线")
    return cleaned


def _is_junction(path):
    checker = getattr(path, "is_junction", None)
    return bool(checker and checker())


def _check_path(root, parts, expect_dirs=True):
    """构造 root/parts 路径并确认它没有被符号链接或联接点带出项目。

    已存在的路径逐级检查：拒绝链接、要求 resolve 后仍等于字面路径且在项目内。
    中间目录必须是目录；最后一级在 expect_dirs 为 False 时允许由调用方处理。
    """
    current = root
    for index, name in enumerate(parts):
        current = current / name
        expected = root.joinpath(*parts[:index + 1])
        if not os.path.lexists(current):
            continue
        if current.is_symlink() or _is_junction(current):
            raise ValueError("worktree 路径不能包含符号链接或联接点")
        resolved = current.resolve()
        if resolved != expected or not resolved.is_relative_to(root):
            raise ValueError("worktree 路径必须位于项目内")
        if (index < len(parts) - 1 or expect_dirs) and not resolved.is_dir():
            raise ValueError(f"worktree 路径被非目录占用：{current}")
    return root.joinpath(*parts)


def _root(project):
    path = Path(project).expanduser()
    if not str(project).strip() or not path.is_dir():
        raise ValueError("仅支持 git 项目")
    root = path.resolve()
    result = _git(root, "rev-parse", "--is-inside-work-tree")
    if result.returncode != 0 or result.stdout.strip() != "true":
        raise ValueError("仅支持 git 项目")
    top = _git(root, "rev-parse", "--show-toplevel")
    if top.returncode != 0 or Path(top.stdout.strip()).resolve() != root:
        raise ValueError("请把 --project 指向 git 仓库根目录")
    return root


def _ensure_ignored(root):
    """确保主工作区不会把 .task-center 当成未跟踪改动。"""
    result = _git(root, "check-ignore", "-q", ".task-center")
    if result.returncode == 0:
        return
    if result.returncode != 1:
        raise _failure(result, "检查 .task-center 忽略规则")
    exclude = _git(root, "rev-parse", "--git-path", "info/exclude")
    if exclude.returncode != 0:
        raise _failure(exclude, "定位 .git/info/exclude")
    path = Path(exclude.stdout.strip())
    if not path.is_absolute():
        path = root / path
    path.parent.mkdir(parents=True, exist_ok=True)
    existing = path.read_text("utf-8", errors="replace") if path.is_file() else ""
    if ".task-center/" not in existing.splitlines():
        with path.open("a", encoding="utf-8") as stream:
            if existing and not existing.endswith("\n"):
                stream.write("\n")
            stream.write(".task-center/\n")


def _worktree_path(root, ticket=None):
    parts = WORK_DIR + ((ticket,) if ticket is not None else ())
    return _check_path(root, parts, expect_dirs=ticket is None)


def _porcelain(root):
    """解析 `git worktree list --porcelain`，返回原始条目。"""
    result = _git(root, "worktree", "list", "--porcelain")
    if result.returncode != 0:
        raise _failure(result, "读取 worktree 列表")
    entries = []
    current = None
    for line in result.stdout.splitlines():
        if not line.strip():
            if current is not None:
                entries.append(current)
                current = None
            continue
        key, _, value = line.partition(" ")
        if key == "worktree":
            if current is not None:
                entries.append(current)
            current = {"path": value, "head": "", "branch": None}
        elif current is not None and key == "HEAD":
            current["head"] = value
        elif current is not None and key == "branch":
            current["branch"] = (value[len("refs/heads/"):]
                                 if value.startswith("refs/heads/") else value)
    if current is not None:
        entries.append(current)
    return entries


def _entry_path(root, entry):
    path = Path(entry["path"])
    if not path.is_absolute():
        path = root / path
    return path.resolve()


def _find_entry(root, target, entries):
    wanted = target.resolve()
    return next((entry for entry in entries if _entry_path(root, entry) == wanted), None)


def _registered_worktree(root, ticket):
    target = _worktree_path(root, ticket)
    if not os.path.lexists(target):
        raise ValueError(f"待办 {ticket} 的 worktree 不存在：{target}")
    if not target.is_dir():
        raise ValueError(f"待办 {ticket} 的 worktree 不是目录：{target}")
    entry = _find_entry(root, target, _porcelain(root))
    if entry is None:
        raise ValueError(f"待办 {ticket} 的目录不是本项目登记的 worktree：{target}")
    return target, entry


def create(project, ticket, alias, base="HEAD"):
    ticket = _ticket(ticket)
    alias = _alias(alias)
    root = _root(project)
    target = _worktree_path(root, ticket)
    branch = f"staff/{ticket[:8]}-{alias}"
    if os.path.lexists(target):
        raise ValueError(f"待办 {ticket} 的 worktree 已存在：{target}")
    exists = _git(root, "show-ref", "--verify", "--quiet", f"refs/heads/{branch}")
    if exists.returncode == 0:
        raise ValueError(f"分支已存在：{branch}")
    reference = base.strip() if isinstance(base, str) else ""
    if not reference:
        raise ValueError("基准引用不能为空")
    # 只在确认路径安全后创建父目录；目标目录本身必须由 git 新建，不能覆盖。
    _ensure_ignored(root)
    target.parent.mkdir(parents=True, exist_ok=True)
    _worktree_path(root, ticket)
    if os.path.lexists(target):
        raise ValueError(f"待办 {ticket} 的 worktree 已存在：{target}")
    result = _git(root, "worktree", "add", "-b", branch, "--", str(target), reference)
    if result.returncode != 0:
        raise _failure(result, "创建 worktree ")
    head = _git(target, "rev-parse", "HEAD")
    return {
        "ticket": ticket,
        "alias": alias,
        "path": str(target),
        "branch": branch,
        "base": reference,
        "head": head.stdout.strip() if head.returncode == 0 else "",
    }


def list_worktrees(project):
    root = _root(project)
    base = _worktree_path(root)
    base_resolved = base.resolve()
    items = []
    for entry in _porcelain(root):
        path = _entry_path(root, entry)
        if path == base_resolved or not path.is_relative_to(base_resolved):
            continue
        try:
            ticket = path.relative_to(base_resolved).as_posix()
        except ValueError:
            continue
        items.append({
            "ticket": ticket,
            "path": str(path),
            "branch": entry["branch"],
            "head": entry["head"],
        })
    items.sort(key=lambda item: (item["ticket"].casefold(), item["ticket"]))
    return items


def status(project, ticket):
    ticket = _ticket(ticket)
    root = _root(project)
    target, entry = _registered_worktree(root, ticket)
    head = _git(target, "rev-parse", "HEAD")
    if head.returncode != 0:
        raise _failure(head, "读取 worktree HEAD ")
    branch = _git(target, "symbolic-ref", "--quiet", "--short", "HEAD")
    dirty = _git(target, "status", "--porcelain")
    if dirty.returncode != 0:
        raise _failure(dirty, "检查 worktree 状态 ")
    current = branch.stdout.strip() if branch.returncode == 0 else ""
    return {
        "ticket": ticket,
        "path": str(target),
        "branch": current or entry["branch"],
        "head": head.stdout.strip(),
        "dirty": bool(dirty.stdout.strip()),
    }


def remove(project, ticket, force=False):
    ticket = _ticket(ticket)
    root = _root(project)
    target, entry = _registered_worktree(root, ticket)
    command = ["worktree", "remove"]
    if force:
        command.append("--force")
    command += ["--", str(target)]
    result = _git(root, *command)
    if result.returncode != 0:
        raise _failure(result, "移除 worktree ")
    return {
        "ticket": ticket,
        "path": str(target),
        "branch": entry["branch"],
        "removed": True,
        "forced": bool(force),
    }


def parser():
    app = argparse.ArgumentParser(description=__doc__,
                                  formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = app.add_subparsers(dest="command", required=True)

    p_create = sub.add_parser("create", help="为待办创建隔离 worktree 和分支")
    p_create.add_argument("--project", required=True, help="git 项目路径")
    p_create.add_argument("--ticket", required=True, help="待办编号")
    p_create.add_argument("--alias", required=True, help="员工化名（清洗到 [\\w-]）")
    p_create.add_argument("--base", default="HEAD", help="基准引用，默认 HEAD")

    p_list = sub.add_parser("list", help="列出本项目的员工 worktree")
    p_list.add_argument("--project", required=True, help="git 项目路径")

    p_status = sub.add_parser("status", help="查看待办 worktree 的状态")
    p_status.add_argument("--project", required=True, help="git 项目路径")
    p_status.add_argument("--ticket", required=True, help="待办编号")

    p_remove = sub.add_parser("remove", help="移除待办 worktree（保留分支）")
    p_remove.add_argument("--project", required=True, help="git 项目路径")
    p_remove.add_argument("--ticket", required=True, help="待办编号")
    p_remove.add_argument("--force", action="store_true", help="透传 git worktree remove --force")
    return app


def main(argv=None):
    args = parser().parse_args(argv)
    try:
        if args.command == "create":
            result = create(args.project, args.ticket, args.alias, args.base)
        elif args.command == "list":
            result = list_worktrees(args.project)
        elif args.command == "status":
            result = status(args.project, args.ticket)
        else:
            result = remove(args.project, args.ticket, args.force)
    except (ValueError, OSError, subprocess.SubprocessError) as exc:
        raise SystemExit(str(exc))
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
