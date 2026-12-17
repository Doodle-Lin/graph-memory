"""worktree.py 的验收脚本：用临时 git 仓库验证 create/list/status/remove。

用法：python scripts/verify-worktree.py
覆盖：非 git 目录报错且不复制、固定路径与分支命名、alias 清洗、重复 create 拒绝、
list 只列本项目 worktree、status 的 branch/head/dirty、remove 默认拒绝脏工作区、
--force 才移除且保留分支、主工作区 HEAD/状态不变、路径重定向防护。
退出码：0 全过（本机没有 git 时明确跳过）；1 有失败。运行后清理临时目录。
"""
import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
TOOL = REPO / "scripts" / "team" / "worktree.py"
DROP = {
    "GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "GIT_COMMON_DIR",
    "GIT_OBJECT_DIRECTORY", "GIT_ALTERNATE_OBJECT_DIRECTORIES",
    "GIT_NAMESPACE", "GIT_PREFIX", "GIT_CEILING_DIRECTORIES",
}
results = []


def check(ok, msg):
    results.append((bool(ok), msg))
    print(("PASS  " if ok else "FAIL  ") + msg, flush=True)


def env():
    values = {key: value for key, value in os.environ.items()
              if key.upper() not in DROP}
    values["PYTHONIOENCODING"] = "utf-8"
    values["PYTHONUTF8"] = "1"
    return values


def git(cwd, *args):
    return subprocess.run(["git", "-C", str(cwd), *args], capture_output=True,
                          text=True, encoding="utf-8", errors="replace", env=env())


def tool(cwd, *args):
    return subprocess.run([sys.executable, str(TOOL), *args], cwd=str(cwd),
                          capture_output=True, text=True, encoding="utf-8",
                          errors="replace", env=env())


def output(result):
    return (result.stderr or "") + (result.stdout or "")


def parse(result):
    try:
        return json.loads(result.stdout)
    except (json.JSONDecodeError, TypeError):
        return None


def same_path(left, right):
    if not left:
        return False
    try:
        return Path(left).resolve() == Path(right).resolve()
    except OSError:
        return False


def branch_exists(repo, branch):
    return git(repo, "show-ref", "--verify", "--quiet",
               f"refs/heads/{branch}").returncode == 0


def _retry(func, path, _exc):
    try:
        os.chmod(path, stat.S_IWRITE)
        func(path)
    except OSError:
        pass


def make_dir_link(link, target):
    """尽量建目录符号链接；Windows 无权限时退回目录联接（junction）。"""
    try:
        os.symlink(target, link, target_is_directory=True)
        return "符号链接"
    except (OSError, NotImplementedError) as exc:
        if os.name != "nt":
            print(f"SKIP  当前环境不能创建目录符号链接，跳过重定向防护检查：{exc}", flush=True)
            return None
        result = subprocess.run(["cmd", "/d", "/c", "mklink", "/J", str(link), str(target)],
                                capture_output=True, text=True, encoding="utf-8",
                                errors="replace", env=env())
        if result.returncode == 0:
            return "目录联接"
        print(f"SKIP  当前环境不能创建目录符号链接/联接，跳过重定向防护检查：{exc}", flush=True)
        return None


def cleanup(tmp):
    """删除临时仓库和其中所有 worktree；失败时放开只读权限再试一次。"""
    try:
        shutil.rmtree(tmp)
    except OSError:
        try:
            if sys.version_info >= (3, 12):
                shutil.rmtree(tmp, onexc=_retry)
            else:
                shutil.rmtree(tmp, onerror=_retry)
        except OSError as exc:
            print(f"WARN  临时目录清理失败：{tmp}（{exc}）", flush=True)
    return not tmp.exists()


def make_repo(repo):
    repo.mkdir()
    init = git(repo, "init", "-q")
    if init.returncode != 0:
        return None, output(init).strip()
    git(repo, "config", "user.name", "Worktree Verifier")
    git(repo, "config", "user.email", "worktree@example.com")
    git(repo, "config", "commit.gpgsign", "false")
    (repo / "README.md").write_text("# worktree verify\n", encoding="utf-8")
    (repo / ".gitignore").write_text(".task-center/\n", encoding="utf-8")
    git(repo, "add", "README.md", ".gitignore")
    commit = git(repo, "commit", "-q", "-m", "init")
    if commit.returncode != 0:
        return None, output(commit).strip()
    head = git(repo, "rev-parse", "HEAD").stdout.strip()
    branch = git(repo, "branch", "--show-current").stdout.strip()
    return (head, branch), ""


def run_checks(tmp):
    repo = tmp / "project with space"
    prepared, error = make_repo(repo)
    check(prepared is not None, "准备：临时 git 仓库初始化并提交文件" + (f"（{error}）" if error else ""))
    if prepared is None:
        return
    base_a, main_branch = prepared

    # 非 git 目录：明确报错，不复制目录，不建 worktree。
    plain = tmp / "not a git repo"
    plain.mkdir()
    keep = plain / "keep.txt"
    keep.write_text("keep", encoding="utf-8")
    result = tool(tmp, "create", "--project", str(plain), "--ticket", "t1", "--alias", "alice")
    check(result.returncode != 0 and "仅支持 git 项目" in output(result),
          "非 git 目录：create 报错「仅支持 git 项目」")
    check(not (plain / ".task-center").exists()
          and keep.read_text(encoding="utf-8") == "keep",
          "非 git 目录：不复制、不创建 worktree 目录")
    result = tool(tmp, "list", "--project", str(plain))
    check(result.returncode != 0 and "仅支持 git 项目" in output(result),
          "非 git 目录：list 同样报错「仅支持 git 项目」")
    result = tool(tmp, "create", "--project", str(tmp / "missing-dir"),
                  "--ticket", "t1", "--alias", "alice")
    check(result.returncode != 0 and "仅支持 git 项目" in output(result),
          "不存在的项目路径：报错「仅支持 git 项目」")

    # 参数校验：ticket 只允许 [A-Za-z0-9_-]{1,64}，alias 清洗后必须非空。
    for ticket in ("../escape", "bad id", "a/b", "x" * 65, ""):
        result = tool(tmp, "create", "--project", str(repo), "--ticket", ticket, "--alias", "alice")
        check(result.returncode != 0, f"非法待办编号 {ticket!r} 被拒绝")
    check(not (tmp / "escape").exists() and not (repo / ".task-center").exists(),
          "非法待办编号不会创建目录")
    result = tool(tmp, "create", "--project", str(repo), "--ticket", "t-1", "--alias", " / \t ")
    check(result.returncode != 0 and "化名" in output(result),
          "化名清洗后为空：create 报错")

    # 对照：在 worktrees 目录外建一个 worktree，list 不应把它列出来。
    control = tmp / "control worktree"
    added = git(repo, "worktree", "add", "-b", "control-branch", "--", str(control), "HEAD")
    check(added.returncode == 0,
          "准备：在 worktrees 目录外建对照 worktree" + (f"（{output(added).strip()}）" if added.returncode else ""))

    # T1：固定路径、分支命名、alias 清洗、默认 base、UTF-8 化名。
    ticket = "ab12cd34ef"
    alias = "张三 / dev"
    expected_branch = "staff/ab12cd34-张三dev"
    wt = repo / ".task-center" / "employees" / "worktrees" / ticket
    result = tool(tmp, "create", "--project", str(repo), "--ticket", ticket, "--alias", alias)
    data = parse(result)
    check(result.returncode == 0 and isinstance(data, dict),
          "create：成功并返回 JSON" + (f"（{output(result).strip()[:160]}）" if result.returncode else ""))
    check(isinstance(data, dict) and same_path(data.get("path"), wt),
          "create：路径固定在 .task-center/employees/worktrees/<ticket>")
    check(isinstance(data, dict) and data.get("branch") == expected_branch,
          f"create：分支为 staff/<前8位>-<清洗化名>（期望 {expected_branch}）")
    check(wt.is_dir() and git(wt, "branch", "--show-current").stdout.strip() == expected_branch,
          "create：worktree 已检出到目标分支")
    check(wt.is_dir() and git(wt, "rev-parse", "HEAD").stdout.strip() == base_a,
          "create：base 默认主工作区当前 HEAD")

    # status：干净状态。
    result = tool(tmp, "status", "--project", str(repo), "--ticket", ticket)
    data = parse(result)
    check(result.returncode == 0 and isinstance(data, dict)
          and same_path(data.get("path"), wt)
          and data.get("branch") == expected_branch
          and data.get("head") == base_a
          and data.get("dirty") is False,
          "status：输出路径、分支、HEAD，干净 worktree 的 dirty=false")

    # list：只列本项目 worktrees 目录下的 worktree。
    result = tool(tmp, "list", "--project", str(repo))
    items = parse(result)
    check(result.returncode == 0 and isinstance(items, list),
          "list：返回 JSON 数组" + (f"（{output(result).strip()[:160]}）" if result.returncode else ""))
    tickets = [item.get("ticket") for item in items] if isinstance(items, list) else []
    check(tickets == [ticket],
          f"list：只列出本项目员工 worktree，排除主工作区和外部对照 worktree（实际 {tickets}）")
    first = items[0] if isinstance(items, list) and items else {}
    check(isinstance(first, dict) and same_path(first.get("path"), wt)
          and first.get("branch") == expected_branch and first.get("head") == base_a,
          "list：条目包含路径、分支和 HEAD")

    # 重名目录保护：重复 create 报错且不覆盖已有内容。
    marker = wt / "marker.txt"
    marker.write_text("do not overwrite", encoding="utf-8")
    result = tool(tmp, "create", "--project", str(repo), "--ticket", ticket, "--alias", alias)
    check(result.returncode != 0 and bool(output(result).strip()),
          "重复 create：目录已存在时报错")
    check(marker.is_file() and marker.read_text(encoding="utf-8") == "do not overwrite",
          "重复 create：已有目录内容未被覆盖")
    result = tool(tmp, "status", "--project", str(repo), "--ticket", ticket)
    data = parse(result)
    check(result.returncode == 0 and isinstance(data, dict) and data.get("dirty") is True,
          "status：有未跟踪文件时 dirty=true")

    # remove 默认不 force：脏 worktree 必须失败，目录保留。
    result = tool(tmp, "remove", "--project", str(repo), "--ticket", ticket)
    check(result.returncode != 0 and bool(result.stderr.strip()),
          "remove 默认：有未提交改动时失败并把 git stderr 作为报错")
    check(wt.is_dir(), "remove 默认：失败后 worktree 仍保留")
    # remove --force：成功，分支保留。
    result = tool(tmp, "remove", "--project", str(repo), "--ticket", ticket, "--force")
    check(result.returncode == 0 and not wt.exists(),
          "remove --force：透传 --force 后移除 worktree" + (f"（{output(result).strip()[:160]}）" if result.returncode else ""))
    check(branch_exists(repo, expected_branch), "remove --force：不删除分支")
    items = parse(tool(tmp, "list", "--project", str(repo)))
    check(isinstance(items, list) and items == [], "list：移除后为空")
    # 分支已存在但目录不存在：create 仍必须报错。
    clash = "ab12cd34x"
    clash_path = repo / ".task-center" / "employees" / "worktrees" / clash
    result = tool(tmp, "create", "--project", str(repo), "--ticket", clash, "--alias", alias)
    check(result.returncode != 0 and "分支已存在" in output(result),
          "create：分支已存在时拒绝，不覆盖")
    check(not clash_path.exists(), "create：分支冲突时未创建 worktree 目录")

    # 主工作区新增一个提交，验证默认 base 跟随 HEAD、--base 可指定旧提交。
    (repo / "README.md").write_text("# worktree verify\n\nsecond commit\n", encoding="utf-8")
    git(repo, "add", "README.md")
    second = git(repo, "commit", "-q", "-m", "second")
    base_b = git(repo, "rev-parse", "HEAD").stdout.strip()
    check(second.returncode == 0 and base_b != base_a, "准备：主工作区新增提交")

    ticket2 = "ticket02"
    branch2 = "staff/ticket02-bob"
    wt2 = repo / ".task-center" / "employees" / "worktrees" / ticket2
    result = tool(tmp, "create", "--project", str(repo), "--ticket", ticket2, "--alias", "bob")
    check(result.returncode == 0 and wt2.is_dir(), "create：第二个 worktree 成功")
    check(wt2.is_dir() and git(wt2, "rev-parse", "HEAD").stdout.strip() == base_b,
          "create：默认 base 跟随主工作区最新 HEAD")

    ticket3 = "ticket03"
    wt3 = repo / ".task-center" / "employees" / "worktrees" / ticket3
    result = tool(tmp, "create", "--project", str(repo), "--ticket", ticket3,
                  "--alias", "bob", "--base", base_a)
    check(result.returncode == 0 and wt3.is_dir(), "create：--base 指定历史提交成功")
    check(wt3.is_dir() and git(wt3, "rev-parse", "HEAD").stdout.strip() == base_a,
          "create：--base 指向的提交生效")

    # 无效 base：git 失败，stderr 回传，不残留目录/分支。
    bad_ticket = "ticket04"
    bad_wt = repo / ".task-center" / "employees" / "worktrees" / bad_ticket
    result = tool(tmp, "create", "--project", str(repo), "--ticket", bad_ticket,
                  "--alias", "bob", "--base", "no-such-ref")
    check(result.returncode != 0 and "no-such-ref" in output(result),
          "create：无效基准把 git stderr 作为报错返回")
    check(not bad_wt.exists() and not branch_exists(repo, "staff/ticket04-bob"),
          "create：无效基准失败后不留下目录或分支")

    items = parse(tool(tmp, "list", "--project", str(repo)))
    tickets = [item.get("ticket") for item in items] if isinstance(items, list) else []
    check(tickets == [ticket2, ticket3],
          f"list：排序稳定且仍只含本项目 worktree（实际 {tickets}）")

    # 重复 create（目录存在）保留已有内容。
    keep_file = wt2 / "keep-me.txt"
    keep_file.write_text("keep", encoding="utf-8")
    result = tool(tmp, "create", "--project", str(repo), "--ticket", ticket2, "--alias", "bob")
    check(result.returncode != 0, "重复 create：已存在目录时报错")
    check(keep_file.is_file() and keep_file.read_text(encoding="utf-8") == "keep",
          "重复 create：已有内容保持不变")

    # 修改已跟踪文件 + 未跟踪文件：dirty=true；默认 remove 失败；--force 成功。
    (wt2 / "README.md").write_text("changed in worktree\n", encoding="utf-8")
    data = parse(tool(tmp, "status", "--project", str(repo), "--ticket", ticket2))
    check(isinstance(data, dict) and data.get("dirty") is True,
          "status：修改已跟踪文件后 dirty=true")
    result = tool(tmp, "remove", "--project", str(repo), "--ticket", ticket2)
    check(result.returncode != 0 and wt2.is_dir(),
          "remove 默认：脏 worktree 被拒绝且目录保留")
    result = tool(tmp, "remove", "--project", str(repo), "--ticket", ticket2, "--force")
    check(result.returncode == 0 and not wt2.exists(), "remove --force：脏 worktree 被移除")
    check(branch_exists(repo, branch2), "remove --force：分支 staff/ticket02-bob 仍保留")

    # 干净 worktree 无需 --force 即可移除，分支同样保留。
    result = tool(tmp, "remove", "--project", str(repo), "--ticket", ticket3)
    check(result.returncode == 0 and not wt3.exists(),
          "remove 默认：干净 worktree 无需 --force 即可移除")
    check(branch_exists(repo, "staff/ticket03-bob"), "remove 默认：同样保留分支")
    items = parse(tool(tmp, "list", "--project", str(repo)))
    check(isinstance(items, list) and items == [], "list：所有待办 worktree 移除后为空")

    # 不存在的 worktree 报错。
    result = tool(tmp, "status", "--project", str(repo), "--ticket", "nosuchticket")
    check(result.returncode != 0 and "不存在" in output(result), "status：不存在的 worktree 报错")
    result = tool(tmp, "remove", "--project", str(repo), "--ticket", "nosuchticket")
    check(result.returncode != 0 and "不存在" in output(result), "remove：不存在的 worktree 报错")

    # 主工作区未被 checkout/reset，状态保持干净。
    check(git(repo, "rev-parse", "HEAD").stdout.strip() == base_b, "主工作区：HEAD 未被改动")
    check(git(repo, "branch", "--show-current").stdout.strip() == main_branch, "主工作区：当前分支未变")
    check(git(repo, "status", "--porcelain").stdout.strip() == "",
          "主工作区：没有新增未提交改动")
    for name in (expected_branch, branch2, "staff/ticket03-bob", "control-branch"):
        check(branch_exists(repo, name), f"分支保留：{name}")

    # 路径重定向防护：.task-center 是符号链接时拒绝，且不在链接目标里建目录。
    link_repo = tmp / "link repo"
    prepared, error = make_repo(link_repo)
    if prepared is None:
        check(False, f"准备：符号链接测试仓库（{error}）")
    else:
        outside = tmp / "outside"
        outside.mkdir()
        kind = make_dir_link(link_repo / ".task-center", outside)
        if kind is not None:
            result = tool(tmp, "create", "--project", str(link_repo),
                          "--ticket", "t1", "--alias", "alice")
            check(result.returncode != 0 and "符号链接" in output(result),
                  f"路径重定向（{kind}）：create 拒绝经过 .task-center 链接的路径")
            check(not (outside / "employees").exists(),
                  "路径重定向：未在项目外创建目录")


def main():
    if not shutil.which("git"):
        print("SKIP  未找到 git 命令，无法验证 worktree 工具；请安装 Git 后重试", flush=True)
        return 0
    if not TOOL.is_file():
        print(f"FAIL  缺少脚本：{TOOL}", flush=True)
        return 1
    tmp = Path(tempfile.mkdtemp(prefix="gm worktree "))
    try:
        run_checks(tmp)
    except Exception as exc:  # 验证脚本自身异常也要清理临时目录后如实报失败
        check(False, f"验证过程异常：{type(exc).__name__}: {exc}")
    finally:
        cleaned = cleanup(tmp)
    check(cleaned, "清理临时目录")
    passed = sum(1 for ok, _ in results if ok)
    print(f"\n{passed}/{len(results)} 项通过", flush=True)
    return 0 if passed == len(results) else 1


if __name__ == "__main__":
    raise SystemExit(main())
