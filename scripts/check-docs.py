"""文档自检：表格是否完整、相对链接是否指向真实文件、代码围栏是否成对。

用法：python scripts/check-docs.py [--quiet]
退出码：0 全过；1 有问题。

存在的理由：一次脚本化的多行替换把 UI_SPEC 里所有表格分隔符拍平了，
而脚本当时打印的是"成功"。行数与结构这类东西必须由机器复核。
"""
import argparse
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TARGETS = [ROOT / "README.md"]
for pattern in ("docs/**/*.md", "skills/**/*.md"):
    TARGETS.extend(sorted(ROOT.glob(pattern)))

LINK = re.compile(r"\[[^\]]*\]\(([^)\s]+)\)")
SEPARATOR = re.compile(r"^\|[\s:\-|]+\|$")


def check_tables(path, lines, problems):
    block = []  # (lineno, text)
    def flush():
        if len(block) < 2:
            block.clear()
            return
        header = block[0][1]
        cols = header.count("|")
        for lineno, text in block:
            if text.count("|") != cols:
                problems.append(f"{path}:{lineno}: 表格列数不一致（表头 {cols} 个竖线，这行 {text.count('|')}）")
        if not SEPARATOR.match(block[1][1].strip()):
            problems.append(f"{path}:{block[1][0]}: 表格第二行不是分隔行：{block[1][1].strip()[:40]}")
        block.clear()

    for i, line in enumerate(lines, 1):
        if line.lstrip().startswith("|"):
            block.append((i, line.strip()))
        else:
            flush()
    flush()


_TRACKED: set[str] | None = None


def tracked_set() -> set[str]:
    """一次性取回全部跟踪文件：每条链接开一个 git 进程会让 check-docs 从秒级掉到分钟级。"""
    global _TRACKED
    if _TRACKED is None:
        out = subprocess.run(["git", "ls-files"], cwd=ROOT, capture_output=True, text=True).stdout
        _TRACKED = {line.strip() for line in out.splitlines() if line.strip()}
    return _TRACKED


def is_tracked(path: Path) -> bool:
    try:
        rel = path.relative_to(ROOT).as_posix()
    except ValueError:
        return True
    tracked = tracked_set()
    if rel in tracked:
        return True
    # 目录：任一个被跟踪的文件在它下面就算已入库（链接到 ../../web/ 是合法的）
    prefix = rel.rstrip("/") + "/"
    return any(p.startswith(prefix) for p in tracked)


def is_ignored(path: Path) -> bool:
    """被 .gitignore 覆盖 = 克隆里一定没有。目录也要判断（artifacts/ 就是目录）。"""
    try:
        rel = path.relative_to(ROOT).as_posix()
    except ValueError:
        return False
    return subprocess.run(["git", "check-ignore", "-q", rel], cwd=ROOT,
                          capture_output=True).returncode == 0


def check_links(path, lines, problems):
    for i, line in enumerate(lines, 1):
        for target in LINK.findall(line):
            if target.startswith(("http://", "https://", "mailto:", "#")):
                continue
            clean = target.split("#")[0].strip()
            if not clean or clean.startswith("?"):
                continue
            resolved = (path.parent / clean).resolve()
            if not resolved.exists():
                problems.append(f"{path}:{i}: 链接指向不存在的文件：{target}")
            elif not is_tracked(resolved):
                # 先查"是否入库"（一次集合查询），只有没入库的才去问 .gitignore 要原因
                why = "被 .gitignore 忽略" if is_ignored(resolved) else "没有加入 git"
                problems.append(f"{path}:{i}: 链接指向未入库的路径：{target}（{why}，克隆后会失效）")


def check_fences(path, lines, problems):
    fences = sum(1 for l in lines if l.lstrip().startswith("```"))
    if fences % 2 == 1:
        problems.append(f"{path}: 代码围栏不成对（{fences} 个 ```，应为偶数）")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--quiet", action="store_true")
    args = ap.parse_args()

    problems = []
    checked = 0
    for path in TARGETS:
        if not path.exists():
            problems.append(f"{path}: 文件不存在")
            continue
        lines = path.read_text(encoding="utf-8").splitlines()
        checked += 1
        check_tables(path, lines, problems)
        check_links(path, lines, problems)
        check_fences(path, lines, problems)

    for p in problems:
        print("✗ " + str(p).replace(str(ROOT) + "\\", "").replace(str(ROOT) + "/", ""))
    if not args.quiet:
        print(f"\n检查了 {checked} 份文档，{len(problems)} 个问题")
    return 0 if not problems else 1


if __name__ == "__main__":
    sys.exit(main())
