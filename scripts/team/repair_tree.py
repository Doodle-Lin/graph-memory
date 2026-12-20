"""Prepare an accepted repair in a new local Git worktree. Never merge or push."""
import argparse
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

import evidence
import roundtable as rt
import staff
import worktree


def git(root, *args):
    result = worktree._git(root, "--literal-pathspecs", *args)
    if result.returncode:
        raise worktree._failure(result, "Git ")
    return result.stdout.rstrip("\n")


def target(root, name):
    parts = name.split("/")
    rt.require(all(p and not p.startswith(".") and not p.endswith((" ", ".")) and
                   not worktree.WINDOWS_DEVICE_RE.fullmatch(p) and
                   not any(c in p for c in ":\\\r\n\t") for p in parts), "不支持的修复路径")
    path = worktree._check_path(root, tuple(parts), expect_dirs=False)
    rt.require(path.is_file() and path.stat().st_nlink == 1, "缺少普通文件 · " + name)
    return path


def approved(board, uid):
    fix = staff.ticket(board, uid)
    rt.require(fix["kind"] == "work" and fix["status"] == "accepted" and
               fix.get("release") and fix.get("repairOf"), "需要已通过复核的修复工单")
    review = next((t for t in board["tickets"] if t.get("parent") == uid and
                   t["kind"] == "review" and t["status"] == "done" and t.get("verdict") == "pass"), None)
    rt.require(review and review["actor"] != fix["actor"], "缺少非作者复核")
    verified = staff.ticket(board, fix["repairOf"])
    rt.require(verified.get("outcome") == "confirmed" and verified["status"] == "accepted"
               and verified.get("release") and verified["actor"] != fix["actor"]
               and verified["sourceWork"] == fix["sourceWork"],
               "缺少独立验证")
    room = staff.room(board)
    evidence.verified(room, verified)
    source = staff.ticket(board, fix["sourceWork"])
    rt.require(source["status"] == "accepted" and source.get("release"), "原件尚未归档")
    original = evidence.verified(room, source)
    files = evidence.verified(room, fix)
    rt.require(files == staff.repaired_files(original, files), "修复副本与替换清单不一致")
    changes = {name: body for name, body in files.items() if name not in ("repair.md", "repair.json")}
    return fix, original, changes


def render(root, original, changes):
    result = {}
    for name, body in changes.items():
        path = target(root, name)
        raw = path.read_bytes()
        text = raw.decode("utf-8-sig")
        rt.require(text.replace("\r\n","\n") == original[name].replace("\r\n","\n"),
                   "文件与原件不一致，停止修复 · " + name)
        newline = "\r\n" if "\r\n" in text else "\n"
        rt.require("\r\n" not in text or "\n" not in text.replace("\r\n",""), "不支持混合换行")
        encoding = "utf-8-sig" if raw.startswith(b"\xef\xbb\xbf") else "utf8"
        result[name] = body.replace("\r\n","\n").replace("\n",newline).encode(encoding)
        rt.require(result[name] != raw, "没有实质改动 · " + name)
    return result


def run_tests(root):
    # Explicit local opt-in only. -I and a small environment are not a sandbox.
    runner = """import sys,unittest
sys.path.insert(0,'.')
suite=unittest.defaultTestLoader.discover('.')
result=unittest.TextTestRunner().run(suite)
if not result.wasSuccessful() or result.testsRun <= len(result.skipped):
    sys.exit(1)
print('TEAM_OK',result.testsRun-len(result.skipped))
"""
    env = {k:os.environ[k] for k in ("SystemRoot","WINDIR","TEMP","TMP") if k in os.environ}
    with tempfile.TemporaryFile() as log:
        try:
            proc = subprocess.run([sys.executable,"-I","-B","-S","-X","utf8","-c",runner],
                                  cwd=root, env=env, stdin=subprocess.DEVNULL, stdout=log,
                                  stderr=subprocess.STDOUT, timeout=60)
        except subprocess.TimeoutExpired:
            raise ValueError("测试超过 60 秒") from None
        log.seek(max(0,log.tell()-1500))
        tail = log.read().decode("utf8","replace").strip()
    line = tail.splitlines()[-1] if tail else ""
    rt.require(proc.returncode == 0 and line.startswith("TEAM_OK ") and line[8:].isdigit(),
               "测试失败或没有执行有效用例 · " + tail)
    return int(line[8:])


def prepare(board, uid, project, test=False):
    fix, original, changes = approved(board, uid)
    root = worktree._root(project)
    base = git(root,"rev-parse","HEAD")
    render(root, original, changes)
    rt.require(not git(root,"status","--porcelain","--",*changes), "目标文件有未提交改动")
    git(root,"ls-files","--error-unmatch","--",*changes)
    info = worktree.create(root, uid, fix["actor"], base)
    tree = Path(info["path"])
    try:
        rt.require(info["head"] == base, "工作区基准不一致")
        expected = render(tree, original, changes)
        for name, raw in expected.items():
            target(tree,name).write_bytes(raw)
        git(tree,"add","--",*changes)
        git(tree,"diff","--cached","--check")
        staged = set(git(tree,"diff","--cached","--name-only","-z").strip("\0").split("\0"))
        rt.require(staged == set(changes), "暂存文件与修复范围不一致")
        snapshot = git(tree,"write-tree")
        count = run_tests(tree) if test else 0
        rt.require(all(target(tree,n).read_bytes()==v for n,v in expected.items())
                   and git(tree,"write-tree")==snapshot and not git(tree,"diff","--name-only")
                   and not git(tree,"ls-files","--others","--exclude-standard"),
                   "工作区内容在验证期间发生变化")
        rt.require(git(root,"rev-parse","HEAD")==base and git(tree,"rev-parse","HEAD")==base
                   and git(tree,"symbolic-ref","--short","HEAD")==info["branch"],
                   "基准或分支已变化，请重新检查")
        render(root, original, changes)
        return dict(info, files=list(changes), tests=count, tree=snapshot)
    except (ValueError,OSError) as exc:
        raise ValueError(f"{exc}\n已保留独立工作区供检查 · {tree}") from exc


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--board", type=Path, required=True)
    parser.add_argument("--ticket", required=True)
    parser.add_argument("--project", type=Path, required=True)
    parser.add_argument("--unittest", action="store_true", help="Run trusted repository Python tests")
    args = parser.parse_args()
    print(json.dumps(prepare(rt.read(args.board),args.ticket,args.project,args.unittest),ensure_ascii=False))
