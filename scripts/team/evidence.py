"""Bounded text snapshots shared by the coordinator and resident clients."""
import csv
import hashlib
import io
import json
import re
from pathlib import Path

from roundtable import child, require


def digest(data):
    return hashlib.sha256(data).hexdigest()


def validate_inputs(files):
    require(isinstance(files, dict) and len(files) <= 20, "最多附上 20 份资料")
    size = 0
    for name, text in files.items():
        require(isinstance(name, str) and re.fullmatch(r"[^/\\:\x00-\x1f]{1,180}", name)
                and isinstance(text, str) and "\0" not in text, "请使用 UTF-8 文本资料")
        size += len(text.encode("utf8"))
    require(size <= 120000, "资料合计最多 120 KB")
    return digest(json.dumps(files, sort_keys=True, ensure_ascii=False).encode())


def inputs(room, ticket):
    key = ticket.get("materials")
    if not key:
        return {}
    require(re.fullmatch("[0-9a-f]{64}", key), "资料编号无效")
    path = child(child(room, "inputs"), key+".json")
    require(path.stat().st_size <= 800000, "资料过大")
    files = json.loads(path.read_text("utf8"))
    require(validate_inputs(files) == key, "原始资料已变化")
    return files


def preview(name, text, report):
    """Only structure a CSV that passed the same checks as the archived file."""
    result = dict(text=text)
    if not report.get("ok"):
        result["warning"] = "文件格式检查未通过，仅显示原文：" + report.get("detail", "")
    elif Path(name).suffix.lower() == ".csv":
        rows = csv.reader(io.StringIO(text, newline=""), strict=True)
        header = next(rows)
        sample = []
        count = 0
        for count, row in enumerate(rows, 1):
            if count <= 50:
                sample.append(row[:16])
        result["table"] = dict(header=header[:16], rows=sample, totalRows=count, totalColumns=len(header))
    return result


def check_file(name, text):
    require(text.strip(), "文件为空")
    ext = Path(name).suffix.lower()
    if ext == ".json":
        def unique(pairs):
            require(len(dict(pairs)) == len(pairs), "JSON 含重复键")
            return dict(pairs)
        def invalid(value):
            raise ValueError("JSON 数字无效")
        json.loads(text, object_pairs_hook=unique, parse_constant=invalid)
        return "JSON 解析通过"
    if ext == ".csv":
        rows = csv.reader(io.StringIO(text, newline=""), strict=True)
        header = next(rows, [])
        require(header, "缺少 CSV 表头")
        count = 0
        for count, row in enumerate(rows, 1):
            require(len(row) == len(header), f"CSV 第 {count+1} 行列数不符")
        return f"CSV 表头后 {count} 行 · {len(header)} 列"
    if ext == ".py":
        compile(text, name, "exec", dont_inherit=True)
        return "Python 编译通过，未执行"
    return f"UTF-8 文本 · {len(text)} 字符"


def signals(inputs, files):
    """Deterministic hints only. Never execute attachments or traverse the project."""
    findings=[]
    for origin,items in (("inputs",inputs),("files",files)):
        for name,text in items.items():
            if origin=="inputs":
                try:
                    check_file(name,text)
                except (ValueError,SyntaxError,csv.Error,RecursionError,OverflowError) as exc:
                    findings.append(dict(origin=origin,file=name,issue=str(exc)[:160]))
            for number,line in enumerate(text.splitlines(),1):
                if line.startswith(("<<<<<<< ",">>>>>>> ")):
                    findings.append(dict(origin=origin,file=name,line=number,issue="可能有未解决的合并冲突"))
                    break
                if re.search(r"\b(?:FIXME|TODO|HACK)\b",line):
                    findings.append(dict(origin=origin,file=name,line=number,issue="待核实的遗留标记"))
                    break
            if len(findings)>=20:
                return findings[:20]
    return findings


def inspect(room, uid, *, base=None, binary=False):
    require(re.fullmatch("[0-9a-f]{32}", uid), "工作编号错误")
    if base is None:
        base = child(child(room, "output"), uid)
    files, reports = {}, {}
    size = 0

    def visit(directory, depth):
        nonlocal size
        require(depth <= 16, "交付目录层级过深")
        for item in directory.iterdir():
            path = child(directory, item.name)
            if path.is_dir():
                visit(path, depth+1)
                continue
            require(path.is_file() and path.stat().st_nlink == 1, "仅允许普通文件")
            require(len(files) < 100, "最多交付 100 个文件")
            with path.open("rb") as f:
                data = f.read(300001-size)
            size += len(data)
            require(size <= 300000, "交付过大，请精简为 300 KB 内的文本或补丁")
            name = path.relative_to(base).as_posix()
            text = data.decode("utf-8-sig")
            require("\0" not in text, "仅支持 UTF-8 文本")
            files[name] = data if binary else text
            report = dict(sha256=digest(data), size=len(data), ok=True)
            try:
                report["detail"] = check_file(name, text)
            except (ValueError, SyntaxError, csv.Error, RecursionError, OverflowError) as exc:
                report.update(ok=False, detail=str(exc)[:180])
            reports[name] = report

    if base.is_dir():
        visit(base, 0)
    return files, reports


def verified(room, work):
    base = None
    if work.get("release"):
        require(re.fullmatch(r"[0-9-]{10}-[\w-]+-[0-9a-f]{32}",work["release"]), "成果目录无效")
        base = child(child(room,"results"), work["release"])
    files, reports = inspect(room, work["id"], base=base)
    # 文本交付归档后 artifacts 含 delivery.md；空结果（无文件也无文字）允许为空清单。
    # 有文件清单时仍严格要求逐项 sha256 与归档/交付时一致，防止事后替换。
    expected = work.get("artifacts") or {}
    require(reports == expected, "交付物缺失或已被修改，请重新交付")
    return files
