"""仓库自检：验证脚本依赖的本地模块必须真的在版本库里。

为什么需要它：`scripts/_ui_driver.py` 曾被 `.gitignore` 的 `_*.py` 规则忽略，
从来没被提交过。本地一切正常，换台机器克隆下来两个验证脚本直接
`ModuleNotFoundError`——而"我这里好好的"是最难被发现的那种故障。
"""
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SCRIPTS = ROOT / "scripts"

IMPORT_RE = re.compile(r"^\s*(?:import\s+([A-Za-z_][\w.]*)|from\s+([A-Za-z_][\w.]*)\s+import)", re.M)

# 盘符路径。首字符限定为字母/数字/下划线/汉字，避免把文档里的 `s:\-|]` 之类当成路径。
DRIVE_PATH = re.compile(r"[A-Za-z]:[\\/][A-Za-z0-9_\u4e00-\u9fff.][^\s\"'`|<>,;)]*")


def is_comment(line: str) -> bool:
    s = line.strip()
    return s.startswith("#") or s.startswith("//") or s.startswith("*") or s.startswith("<#")


def scan_paths(path: Path, repo_root: Path) -> tuple[list[str], list[str]]:
    """返回 (必须修的问题, 仅供人看的提示)。

    只有两类算问题：写死了本机仓库位置、或写死了用户目录。
    其余盘符路径（Chrome 安装位置、帮助里的示例）只提示，不判错——
    它们大多有 fallback，一刀切会逼人写一堆无意义的豁免。
    """
    problems, notes = [], []
    root = str(repo_root).replace("/", "\\").lower()
    for i, line in enumerate(path.read_text(encoding="utf-8-sig").splitlines(), 1):
        if is_comment(line):
            continue
        for m in DRIVE_PATH.finditer(line):
            p = m.group(0)
            low = p.replace("/", "\\").lower()  # 候选路径也要归一，否则 E:/... 与 E:\... 比不出相等
            if low.startswith(root):
                problems.append(f"{path.name}:{i} 写死了本机仓库路径：{p}")
            elif "\\users\\" in low:
                problems.append(f"{path.name}:{i} 写死了用户目录：{p}")
            else:
                notes.append(f"{path.name}:{i} {p}")
    return problems, notes


_ALLL = None


def tracked_all() -> list[str]:
    """一次取回全部跟踪文件（仓库相对路径，正斜杠）。"""
    global _ALLL
    if _ALLL is None:
        out = subprocess.run(["git", "ls-files"], cwd=ROOT, capture_output=True, text=True).stdout
        _ALLL = [line.strip() for line in out.splitlines() if line.strip()]
    return _ALLL


def tracked(path: Path) -> bool:
    rel = path.relative_to(ROOT).as_posix()
    return rel in tracked_all()


def local_module(name: str) -> Path | None:
    """只认 scripts/ 树里真实存在的模块；标准库与三方库自动跳过。

    递归找：scripts/team 里的内部 import（join.py 依赖 roundtable.py）曾经
    完全查不到，等于整块新功能对"克隆下来能不能用"零覆盖。
    """
    base = name.split(".")[0]
    for cand in (SCRIPTS / f"{base}.py", SCRIPTS / base / "__init__.py"):
        if cand.is_file():
            return cand
    return next(SCRIPTS.rglob(f"{base}.py"), None)


# 调试残留：这些东西不该进版本库。ignore 规则挡不住 `git add -f`，
# 而它们一旦入库，别人克隆下来就多一个来路不明的文件。
LEFTOVER_PATTERNS = [
    (re.compile(r"^web/_[-A-Za-z0-9_.]*\.html$"), "网页 harness 探针（运行产物）"),
    (re.compile(r"(^|/)scripts/_[-A-Za-z0-9_.]*\.py$"), "临时诊断脚本"),
    (re.compile(r"\.(orig|rej|bak)$"), "冲突/备份残留"),
    (re.compile(r"(^|/)__pycache__/"), "Python 字节码目录"),
]


def main() -> int:
    problems: list[str] = []
    checked = 0

    # 1) 脚本里 import 到的本地模块必须入库（rglob：scripts/ 子目录里的脚本同样要查）
    seen: set[tuple[str, str]] = set()
    for script in sorted(SCRIPTS.rglob("*.py")):
        # utf-8-sig：带 BOM 的脚本也要能识别 import（第一版就被 BOM 骗过一次）
        text = script.read_text(encoding="utf-8-sig")
        for m in IMPORT_RE.finditer(text):
            name = m.group(1) or m.group(2)
            if not name:
                continue
            mod = local_module(name)
            if not mod or mod == script:
                continue
            # 同一文件对同一模块的多条 import 语句只算一处依赖
            if (script.name, mod.name) in seen:
                continue
            seen.add((script.name, mod.name))
            checked += 1
            if not tracked(mod):
                problems.append(f"{script.name} 依赖 {mod.name}，但它没有被 git 跟踪（可能被 .gitignore 忽略）")

    # 2) 调试残留不许入库
    for rel in sorted(tracked_all()):
        for pattern, why in LEFTOVER_PATTERNS:
            if pattern.search(rel):
                problems.append(f"{rel} 是{why}，不该提交（git rm --cached 后删掉本地文件）")
                checked += 1
                break

    # 3) .gitignore 的作用域：诊断脚本只在 scripts/ 下忽略。
    # 这条防的是真实事故：全局 _*.py 曾把共享驱动 ui_harness.py 一起忽略，
    # 结果本地一切正常、别人克隆下来 import 失败。
    def ignored(rel: str) -> bool:
        r = subprocess.run(["git", "check-ignore", "-q", "--no-index", rel], cwd=ROOT,
                           capture_output=True)
        return r.returncode == 0

    checked += 1
    if not ignored("scripts/_diag.py"):
        problems.append(".gitignore 没再忽略 scripts/_*.py：诊断脚本会被一起提交")
    checked += 1
    if ignored("web/_shared.py") or ignored("src-tauri/_shared.py"):
        problems.append(".gitignore 的 _*.py 规则又变回全局了：scripts/ 之外的共享模块会被静默忽略")

    # 4) 含中文的 .ps1 必须有 BOM：PowerShell 5.1 按 ANSI 解码无 BOM 的 UTF-8，
    #    症状是中文变乱码、甚至因为引号配对错乱而整份脚本语法失败（本会话踩过三次）。
    for ps1 in sorted(SCRIPTS.rglob("*.ps1")):
        raw = ps1.read_bytes()
        checked += 1
        if raw.startswith(b"\xef\xbb\xbf"):
            continue
        try:
            body = raw.decode("utf-8")
        except UnicodeDecodeError:
            continue
        if any(ord(ch) > 127 for ch in body):
            problems.append(f"{ps1.name} 含非 ASCII 字符却缺少 UTF-8 BOM（PS 5.1 会按 ANSI 解码成乱码）")

    # 5) verify-all 里编排的脚本必须存在
    all_ps1 = SCRIPTS / "verify-all.ps1"
    if all_ps1.is_file():
        text = all_ps1.read_text(encoding="utf-8")
        for m in re.finditer(r'Join-Path \$PSScriptRoot "([^"]+)"', text):
            target = SCRIPTS / m.group(1)
            checked += 1
            if not target.is_file():
                problems.append(f"verify-all.ps1 引用了不存在的脚本：{m.group(1)}")
            elif not tracked(target):
                problems.append(f"verify-all.ps1 引用的 {m.group(1)} 没有被 git 跟踪")

    # 3) 脚本里不该写死本机路径（仓库位置 / 用户目录）
    notes: list[str] = []
    for script in sorted(list(SCRIPTS.rglob("*.py")) + list(SCRIPTS.rglob("*.ps1"))):
        probs, found = scan_paths(script, ROOT)
        problems.extend(probs)
        notes.extend(found)
        checked += 1

    for p in problems:
        print("✗ " + p)
    if notes:
        print(f"（另有 {len(notes)} 处盘符路径，多为工具安装位置或帮助示例，不判错）")
        for n in notes[:5]:
            print("  · " + n)
    print()
    if problems:
        print(f"{len(problems)} 个问题（检查了 {checked} 处依赖）")
        return 1
    print(f"检查了 {checked} 处依赖，都在版本库里")
    return 0


if __name__ == "__main__":
    sys.exit(main())
