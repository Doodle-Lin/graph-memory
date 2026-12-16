"""安全的多行字面替换：改不到就报错，而不是静默成功。

为什么需要它：这轮迭代里两次用 `String.Replace`（PowerShell）改多行文本，因为文件是 CRLF、
给的串是 LF，替换没有发生，而 Replace 不报错——于是"改完了"其实是"没改"，后面的
反向验证变成证明"没改到"也能通过。这个脚本把"改没改到"变成输出和退出码。

用法：
  python scripts/patch.py <文件> --old-file 旧.txt --new-file 新.txt
  python scripts/patch.py <文件> --old "旧" --new "新"
  可选：--all（允许替换多处）、--dry-run（只报告不改）、--eol=lf|crlf（重写时的行尾，默认沿用原文件）

行为：
  - 精确匹配优先；找不到时按行尾归一（CRLF↔LF）再找一次，并明确告诉你用的是哪种；
  - 匹配 0 处 → 退出 1，不写文件；
  - 匹配多处且没给 --all → 退出 1，不写文件；
  - 成功 → 打印"替换 N 处"，保留原文件的 BOM 与行尾风格。
"""
import argparse
import sys
from pathlib import Path


def read_text(path: Path) -> tuple[str, bool, str]:
    raw = path.read_bytes()
    bom = raw.startswith(b"\xef\xbb\xbf")
    text = raw.decode("utf-8-sig")
    eol = "\r\n" if "\r\n" in text else "\n"
    return text, bom, eol


def write_text(path: Path, text: str, bom: bool) -> None:
    data = text.encode("utf-8")
    if bom:
        data = b"\xef\xbb\xbf" + data
    path.write_bytes(data)


def normalize(s: str) -> str:
    return s.replace("\r\n", "\n")


def main() -> int:
    ap = argparse.ArgumentParser(description="安全的多行字面替换")
    ap.add_argument("file", type=Path)
    ap.add_argument("--old")
    ap.add_argument("--new")
    ap.add_argument("--old-file", type=Path)
    ap.add_argument("--new-file", type=Path)
    ap.add_argument("--all", action="store_true", help="允许替换多处")
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args()

    if not a.file.is_file():
        print(f"文件不存在：{a.file}")
        return 1
    old = a.old_file.read_text(encoding="utf-8") if a.old_file else a.old
    new = a.new_file.read_text(encoding="utf-8") if a.new_file else a.new
    if old is None or new is None or old == "":
        print("必须给 --old/--old-file 与 --new/--new-file（旧串不能为空）")
        return 1

    text, bom, eol = read_text(a.file)
    count = text.count(old)
    mode = "精确"
    if count == 0:
        # 行尾差异是最常见的"替换没发生"：按 LF 归一后再找，按原文件行尾重建
        t_norm, o_norm = normalize(text), normalize(old)
        count = t_norm.count(o_norm)
        mode = "行尾归一后"
        if count:
            new = normalize(new)
            text = t_norm

    if count == 0:
        print(f"没有匹配：{a.file}（精确与行尾归一都没有）。文件未改动。")
        return 1
    if count > 1 and not a.all:
        print(f"匹配到 {count} 处，未指定 --all，拒绝改动。{a.file}")
        return 1

    if mode == "行尾归一后":
        text = text.replace("\n", eol)
        out = text.replace(normalize(old).replace("\n", eol), new.replace("\n", eol))
    else:
        out = text.replace(old, new)

    print(f"{'将' if a.dry_run else ''}替换 {count} 处（{mode}匹配）：{a.file}")
    if a.dry_run:
        return 0
    write_text(a.file, out, bom)
    return 0


if __name__ == "__main__":
    sys.exit(main())
