"""patch.py 的行为自测：改到了没有、改错了几次、拒绝得对不对。

这些正是"多行替换静默不生效"那类事故的现场，所以它们本身要有断言：
用 Python 校验而不是 PowerShell —— PowerShell 5.1 读无 BOM 的 UTF-8 会乱码，
用它校验会得到假失败（本会话已经吃过一次）。
"""
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

PY = sys.executable
PATCH = Path(__file__).resolve().parent / "patch.py"
ok = True


def run(args):
    r = subprocess.run([PY, str(PATCH)] + args, capture_output=True, text=True)
    return r.returncode, (r.stdout or "") + (r.stderr or "")


def case(name, cond, detail=""):
    global ok
    ok = ok and cond
    print(("PASS  " if cond else "FAIL  ") + name + (f"  [{detail.strip()}]" if detail and not cond else ""))


def main() -> int:
    tmp = Path(tempfile.mkdtemp(prefix="gm-patch-"))
    target = tmp / "t.txt"
    old = tmp / "old.txt"
    new = tmp / "new.txt"
    try:
        # 1) CRLF 文件 + LF 旧串：按行尾归一匹配，并保留 CRLF
        target.write_bytes("第一行\r\n第二行\r\n第三行\r\n".encode())
        old.write_text("第二行\n第三行\n", encoding="utf-8")
        new.write_text("第二行（改过）\n第三行\n", encoding="utf-8")
        code, out = run([str(target), "--old-file", str(old), "--new-file", str(new)])
        data = target.read_bytes()
        case("CRLF 文件 + LF 旧串：改成且保留 CRLF",
             code == 0 and b"\r\n" in data and "第二行（改过）".encode() in data and "行尾归一" in out, out)

        # 2) 旧串不存在 → 退出 1，文件不变
        before = target.read_bytes()
        old.write_text("根本不存在的一段\n", encoding="utf-8")
        code, out = run([str(target), "--old-file", str(old), "--new-file", str(new)])
        case("旧串不存在：退出 1 且不改文件", code == 1 and target.read_bytes() == before, out)

        # 3) 多处匹配、没给 --all → 拒绝
        target.write_bytes("甲\r\n甲\r\n".encode())
        old.write_text("甲", encoding="utf-8")
        new.write_text("乙", encoding="utf-8")
        code, out = run([str(target), "--old-file", str(old), "--new-file", str(new)])
        case("多处匹配且无 --all：拒绝", code == 1 and target.read_bytes() == "甲\r\n甲\r\n".encode(), out)

        # 4) 给了 --all → 两处都换
        code, out = run([str(target), "--old-file", str(old), "--new-file", str(new), "--all"])
        case("给了 --all：两处都换", code == 0 and target.read_bytes() == "乙\r\n乙\r\n".encode(), out)

        # 5) --dry-run 不落盘
        target.write_bytes("丙\r\n".encode())
        old.write_text("丙", encoding="utf-8")
        new.write_text("丁", encoding="utf-8")
        code, out = run([str(target), "--old-file", str(old), "--new-file", str(new), "--dry-run"])
        case("--dry-run 不改文件", code == 0 and target.read_bytes() == "丙\r\n".encode(), out)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    print()
    print("全部通过" if ok else "有失败")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
