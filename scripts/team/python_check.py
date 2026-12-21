"""Opt-in checks for small pure Python modules plus a test_*.py script."""
import ast
import json
import keyword
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile


# Darwin aliases RLIMIT_AS to RLIMIT_RSS; it cannot enforce our address-space cap.
SUPPORTED = sys.platform != "darwin"
UNSUPPORTED = "macOS 暂不支持受限的 Python 联合测试，请关闭此选项"


def bundle(parts):
    files={}
    for part in parts:
        for name,body in part["files"].items():
            if not name.endswith(".py"):
                continue
            if not re.fullmatch("[a-zA-Z][a-zA-Z0-9_]{0,63}\\.py",name):
                raise ValueError("仅支持顶层 Python 模块")
            if name.lower() in {n.lower() for n in files}:
                raise ValueError("同名模块冲突 · "+name)
            files[name]=body
    if len(files)>12 or not 0<sum(n.startswith("test_") for n in files)<len(files):
        raise ValueError("需要实现模块和 test_*.py，合计最多 12 个文件")
    if any(keyword.iskeyword(n[:-3]) or n[:-3] in sys.builtin_module_names for n in files):
        raise ValueError("模块名不能是 Python 关键字或内置模块名")
    if sum(len(v.encode()) for v in files.values())>64000:
        raise ValueError("Python 文件合计超过 64 KB")
    return files


def check(parts):
    if not SUPPORTED:
        return dict(ok=False, summary=UNSUPPORTED)
    try:
        files=bundle(parts)
        with tempfile.TemporaryDirectory() as cwd:
            proc=subprocess.run([sys.executable,"-I","-S","-B",str(Path(__file__).resolve())],
                input=json.dumps(files).encode(),cwd=cwd,env={k:os.environ[k] for k in
                    ("SystemRoot","WINDIR") if k in os.environ},capture_output=True,timeout=4)
        if proc.returncode:
            raise ValueError("验证进程异常退出")
        return json.loads(proc.stdout)
    except subprocess.TimeoutExpired:
        return dict(ok=False,summary="测试超过 4 秒")
    except (OSError,ValueError) as exc:
        return dict(ok=False,summary=str(exc)[:180])


def limit_memory():
    if os.name!="nt":
        import resource
        resource.setrlimit(resource.RLIMIT_AS,(160<<20,160<<20))
        return
    import ctypes as c
    from ctypes import wintypes as w
    kernel=c.WinDLL("kernel32",use_last_error=True)
    kernel.CreateJobObjectW.restype=w.HANDLE
    job=kernel.CreateJobObjectW(None,None)
    # JOBOBJECT_EXTENDED_LIMIT_INFORMATION, 64-bit Windows.
    if not job or c.sizeof(c.c_void_p)!=8:
        raise ValueError("无法建立内存限制")
    info=c.create_string_buffer(144)
    c.c_uint32.from_buffer(info,16).value=0x100
    c.c_size_t.from_buffer(info,112).value=160<<20
    if not kernel.SetInformationJobObject(w.HANDLE(job),9,c.byref(info),len(info)) or not kernel.AssignProcessToJobObject(w.HANDLE(job),w.HANDLE(-1)):
        raise ValueError("当前系统不允许限制测试进程内存")


ALLOWED="""Module FunctionDef arguments arg Return Assign AugAssign For If Expr Raise Pass
Continue Break Assert Try ExceptHandler Name Load Store Tuple List Dict Set Constant Call
Attribute Subscript Slice Compare BinOp UnaryOp BoolOp IfExp Add Sub Mult Div FloorDiv
USub UAdd And Or Not Eq NotEq Gt GtE Lt LtE Is IsNot In NotIn""".split()
SAFE=dict(set=set,len=len,str=str,int=int,type=type,ValueError=ValueError,abs=abs,
          min=min,max=max,sum=sum,sorted=sorted,range=range,enumerate=enumerate)


def validate(tree,filename,calls,testing):
    for node in ast.walk(tree):
        def reject():
            raise ValueError(f"{filename} 第 {getattr(node,'lineno',1)} 行不支持 {type(node).__name__}")
        if type(node).__name__ not in ALLOWED:
            reject()
        if isinstance(node,ast.FunctionDef):
            if testing or node not in tree.body or node.decorator_list or node.name.startswith("_") or node.name in SAFE:
                reject()
        if isinstance(node,ast.Name) and (node.id.startswith("__") or
                isinstance(node.ctx,ast.Store) and node.id in calls):
            reject()
        if isinstance(node,ast.arg) and (node.arg in calls or node.arg.startswith("__")):
            reject()
        if isinstance(node,ast.Attribute) and (node.attr not in ("add","append","get") or not isinstance(node.ctx,ast.Load)):
            reject()
        if isinstance(node,ast.Call):
            if isinstance(node.func,ast.Name):
                if node.func.id not in calls or (node.func.id=="type" and len(node.args)!=1):
                    reject()
            elif not isinstance(node.func,ast.Attribute):
                reject()
        if isinstance(node,ast.ExceptHandler) and (node.name or not isinstance(node.type,ast.Name) or node.type.id!="ValueError"):
            reject()
        if isinstance(node,ast.Try) and node.finalbody:
            reject()


def execute(files):
    # Resolve only explicit imports from the submitted bundle, never sys.path.
    trees={}
    exports={}
    imports={}
    tests=[]
    for name in sorted(files):
        tree=ast.parse(files[name],name)
        trees[name]=tree
        testing=name.startswith("test_")
        if testing:
            tests.append(name)
        deps=imports[name]={}
        while tree.body and isinstance(tree.body[0],ast.ImportFrom):
            imp=tree.body.pop(0)
            source=f"{imp.module}.py"
            if imp.level or source not in files or source.startswith("test_"):
                raise ValueError(f"{name} 第 {imp.lineno} 行只能从本次实现模块导入函数")
            for item in imp.names:
                if item.asname or item.name in deps:
                    raise ValueError(f"{name} 禁止别名或重复导入")
                deps[item.name]=source
        if testing and not deps:
            raise ValueError(f"{name} 首行须从实现模块导入函数")
        names=[n.name for n in tree.body if isinstance(n,ast.FunctionDef)]
        if not testing and (not names or len(names)!=len(tree.body) or len(set(names))!=len(names)):
            raise ValueError(f"{name} 导入后仅可定义不重名的函数")
        exports[name]=set(names)
        if exports[name] & deps.keys():
            raise ValueError(f"{name} 函数与导入重名")
        validate(tree,name,exports[name]|deps.keys()|SAFE.keys(),testing)

    order=[]
    visiting=set()
    def resolve(name):
        if name in visiting:
            raise ValueError(f"{name} 存在循环导入")
        if name in order:
            return
        visiting.add(name)
        for symbol,source in imports[name].items():
            if symbol not in exports[source]:
                raise ValueError(f"{name} 导入失败，{source} 未定义 {symbol}")
            resolve(source)
        visiting.remove(name)
        order.append(name)
    for name in trees:
        resolve(name)

    stats=[0,0]
    covered=set()
    def count():
        stats[0]+=1
    class CountAssertions(ast.NodeTransformer):
        def visit_Assert(self,node):
            return [node,ast.copy_location(ast.Expr(ast.Call(ast.Name("__count",ast.Load()),[],[])),node)]
    scopes={}
    def wrap(source,fn):
        def call(*args):
            stats[1]+=1
            covered.add(source)
            return fn(*args)
        return call

    for name in order:
        tree=trees[name]
        if name in tests:
            CountAssertions().visit(tree)
            ast.fix_missing_locations(tree)
        scopes[name]={"__builtins__":SAFE,"__count":count,**{
            symbol:wrap(src,scopes[src][symbol]) for symbol,src in imports[name].items()}}
        before=stats.copy()
        exec(compile(tree,name,"exec",optimize=0),scopes[name])
        if name in tests and any(x==y for x,y in zip(before,stats)):
            raise ValueError(f"{name} 必须实际调用实现并执行断言")
    missing=set(files)-set(tests)-covered
    if missing:
        raise ValueError("测试未调用模块 · "+", ".join(sorted(missing)))
    return dict(ok=True,summary=f"{len(files)-len(tests)} 个模块 · {len(tests)} 个脚本通过 · {stats[0]} 次断言 · {stats[1]} 次跨模块调用",files=order)


if __name__=="__main__":
    try:
        limit_memory()
        files=json.load(sys.stdin)
        result=execute(files)
    except Exception as exc:
        where=""
        tb=exc.__traceback__
        while tb:
            if tb.tb_frame.f_code.co_filename in globals().get("files",{}):
                where=f"{tb.tb_frame.f_code.co_filename} 第 {tb.tb_lineno} 行 · "
            tb=tb.tb_next
        result=dict(ok=False,summary=where+type(exc).__name__+" "+str(exc)[:140])
    print(json.dumps(result))
