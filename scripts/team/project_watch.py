"""Read-only directory observations. Never import a project, run Git or open its files."""
import hashlib
import os
from pathlib import Path
import time
import unicodedata
import uuid

import roundtable as rt

INTERVAL = 6
MAX_ENTRIES = 12000
MAX_DEPTH = 24
MAX_SECONDS = 1.5
OVERSIZE = "目录过大，未同步文件变化。请改绑较小的源码目录，或由 Agent 主动上报"
OVERSIZE_INTERVAL = 60
IGNORED = {"node_modules", "vendor", "target", "build", "dist", "coverage", "__pycache__",
           "venv", "out", "bin", "obj", "deriveddata", "pods", "__macosx"}


def within(root, path):
    if path.is_relative_to(root):
        return True
    if len(path.parts) < len(root.parts):
        return False
    # macOS 上同一文件夹可能有大小写或 Unicode 组合形式不同的路径。
    # 先筛掉无关目录，只在看起来相同时查文件系统，不合并大小写敏感卷上的两个项目。
    prefix = Path(*path.parts[:len(root.parts)])
    if unicodedata.normalize("NFC", str(prefix)).casefold() != unicodedata.normalize("NFC", str(root)).casefold():
        return False
    try:
        return prefix.samefile(root)
    except OSError:
        return False


def overlap(a, b):
    return within(a, b) or within(b, a)


def local_directory(value):
    rt.require(isinstance(value, str) and 0 < len(value.strip()) <= 4096 and "\x00" not in value,
               "请填写项目目录的完整路径")
    try:
        path = Path(value.strip()).expanduser()
        rt.require(path.is_absolute() and not str(path).startswith(("\\\\", "//")), "请选择本机项目目录，或粘贴完整路径")
        path = path.resolve(strict=True)
    except (OSError, RuntimeError) as exc:
        raise ValueError("目录不存在或不可访问，请检查路径") from exc
    rt.require(path.is_dir(), "请选择项目文件夹，不是文件")
    return path


def excluded(name):
    name = name.casefold()
    return (name.startswith((".", "~", "id_rsa", "id_ed25519", "credentials", "secret", "token")) or
            name in IGNORED or name.endswith(("~", ".key", ".pem", ".pfx", ".p12", ".env", ".tmp", ".pyc", ".swp")))


def snapshot(directory, binding):
    """All or nothing: a partial walk must never masquerade as mass deletion."""
    root = Path(directory)
    end = time.monotonic() + MAX_SECONDS
    files = {}
    todo = [(root, 0)]
    visited = 0
    try:
        while todo:
            folder, depth = todo.pop()
            if folder.resolve(strict=True) != folder:
                return None, "目录路径发生重定向，请重新选择"
            with os.scandir(folder) as entries:
                for entry in entries:
                    visited += 1
                    if visited > MAX_ENTRIES or depth > MAX_DEPTH or time.monotonic() > end:
                        return None, OVERSIZE
                    if excluded(entry.name) or entry.is_symlink() or getattr(os.path, "isjunction", lambda _: False)(entry.path):
                        continue
                    if entry.is_dir(follow_symlinks=False):
                        todo.append((Path(entry.path), depth + 1))
                    elif entry.is_file(follow_symlinks=False):
                        stat = entry.stat(follow_symlinks=False)
                        relative = os.path.relpath(entry.path, root)
                        # 不在磁盘或上报中保留文件名，基线只保存带随机前缀的摘要。
                        key = hashlib.sha256(os.fsencode(binding + relative)).hexdigest()[:32]
                        files[key] = f"{stat.st_mtime_ns}:{stat.st_size}"
    except (OSError, RuntimeError):
        return None, "目录暂不可访问，已保留上次记录，请检查路径或权限"
    return files, ""


def prepare(cache, value):
    """Take the initial baseline before acknowledging a binding, outside the staff lock."""
    if value == "":
        return None
    root = local_directory(value)
    rt.require(root.parent != root and not within(root, Path.home().resolve())
               and not overlap(cache.resolve(), root), "请指定一个具体项目目录，不要选择主目录或工作台数据目录")
    binding = uuid.uuid4().hex
    files, issue = snapshot(root, binding)
    return dict(directory=str(root), binding=binding, issue=issue, files=files)


def baseline(cache, key):
    return rt.child(cache, "directory-" + key + ".json")


def scheduled(projects, retry_after, now):
    """Scan healthy bindings first. Back off oversized trees, not temporarily missing folders."""
    ready = []
    oversized = set()
    for key, p in projects.items():
        if not p.get("directory") or p.get("archived"):
            continue
        if p.get("issue") == OVERSIZE:
            binding = p["binding"]
            oversized.add(binding)
            if now < retry_after.setdefault(binding, now + OVERSIZE_INTERVAL):
                continue
            retry_after[binding] = now + OVERSIZE_INTERVAL
        ready.append((key, p))
    for binding in retry_after.keys() - oversized:
        del retry_after[binding]
    return sorted(ready, key=lambda item: bool(item[1].get("issue")))


def bind(cache, project, prepared):
    file = baseline(cache, project["key"])
    # 保留活动历史，但重新绑定不能把原目录的变动当成新目录的进展。
    for row in project.get("changes", []):
        row["previous"] = True
    if prepared:
        files = prepared["files"]
        if files is not None:
            rt.write(file, dict(binding=prepared["binding"], files=files))
        else:
            file.unlink(missing_ok=True)
        project.update(directory=prepared["directory"], binding=prepared["binding"], issue=prepared["issue"],
                       tracked=len(files or {}), observed=rt.clock() if files is not None else "")
    else:
        project.update(directory="", binding="", issue="", tracked=0, observed="")
        file.unlink(missing_ok=True)


def observe(cache, key, directory, binding):
    """Do disk reads and the diff outside the board lock. Compare generation again on apply."""
    files, issue = snapshot(directory, binding)
    if issue:
        return dict(issue=issue)
    try:
        saved = rt.read(baseline(cache, key))
        old = saved["files"] if saved["binding"] == binding and isinstance(saved["files"], dict) else None
    except (OSError, ValueError, TypeError, KeyError):
        old = None
    if files == old:
        return dict(issue="")
    changes = None
    if old is not None:
        changes = dict(added=len(files.keys() - old.keys()), removed=len(old.keys() - files.keys()),
                       modified=sum(files[k] != old[k] for k in files.keys() & old.keys()))
    return dict(issue="", files=files, changes=changes)


def apply(cache, project, binding, result):
    if project.get("archived") or not binding or project.get("binding") != binding:
        return False
    changed = project.get("issue") != result["issue"]
    project["issue"] = result["issue"]
    if "files" in result:
        files = result["files"]
        rt.write(baseline(cache, project["key"]), dict(binding=binding, files=files))
        project.update(tracked=len(files), observed=rt.clock())
        if result["changes"]:
            event = dict(at=rt.clock(), **result["changes"])
            project["changes"] = [event, *project.get("changes", [])[:39]]
        changed = True
    return changed
