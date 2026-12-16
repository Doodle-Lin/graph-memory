"""检查 .git/hooks/pre-commit 是否与仓库里的版本一致。

装过钩子但仓库里的版本更新过，是这类机制的典型失效方式：提交前看起来"检查跑了"，
跑的是旧规则。没装不算错（克隆下来的人可能不想装），只是提示一句。
"""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SOURCE = ROOT / "scripts" / "git-hooks" / "pre-commit"
INSTALLED = ROOT / ".git" / "hooks" / "pre-commit"

if not SOURCE.is_file():
    print("仓库里没有 pre-commit 源文件（scripts/git-hooks/pre-commit）")
    sys.exit(1)

if not INSTALLED.is_file():
    print("未安装（可选：scripts/install-git-hooks.ps1）")
    sys.exit(0)

if INSTALLED.read_bytes() != SOURCE.read_bytes():
    print("已安装的钩子与仓库版本不同——它在跑旧规则。重装：scripts/install-git-hooks.ps1")
    sys.exit(1)

print("已安装且与仓库版本一致")
sys.exit(0)
