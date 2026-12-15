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


def tracked(path: Path) -> bool:
    rel = path.relative_to(ROOT).as_posix()
    r = subprocess.run(["git", "ls-files", "--error-unmatch", rel], cwd=ROOT,
                       capture_output=True, text=True)
    return r.returncode == 0


def local_module(name: str) -> Path | None:
    """只认 scripts/ 下真实存在的模块；标准库与三方库自动跳过。"""
    base = name.split(".")[0]
    for cand in (SCRIPTS / f"{base}.py", SCRIPTS / base / "__init__.py"):
        if cand.is_file():
            return cand
    return None


def main() -> int:
    problems: list[str] = []
    checked = 0

    # 1) 脚本里 import 到的本地模块必须入库
    for script in sorted(SCRIPTS.glob("*.py")):
        # utf-8-sig：带 BOM 的脚本也要能识别 import（第一版就被 BOM 骗过一次）
        text = script.read_text(encoding="utf-8-sig")
        for m in IMPORT_RE.finditer(text):
            name = m.group(1) or m.group(2)
            if not name:
                continue
            mod = local_module(name)
            if not mod or mod == script:
                continue
            checked += 1
            if not tracked(mod):
                problems.append(f"{script.name} 依赖 {mod.name}，但它没有被 git 跟踪（可能被 .gitignore 忽略）")

    # 2) verify-all 里编排的脚本必须存在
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

    for p in problems:
        print("✗ " + p)
    print()
    if problems:
        print(f"{len(problems)} 个问题（检查了 {checked} 处依赖）")
        return 1
    print(f"检查了 {checked} 处依赖，都在版本库里")
    return 0


if __name__ == "__main__":
    sys.exit(main())
