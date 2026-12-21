"""Opt-in supervision for local runners. Only the server chooses commands."""
import os
import subprocess
import time
import uuid
from datetime import date
from pathlib import Path

import roundtable as rt
import staff


def lock(path):
    handle=path.open("a+b")
    try:
        handle.seek(0)
        if os.name == "nt":
            import msvcrt
            msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        return handle
    except OSError:
        handle.close()
        return None


def allocation(value):
    rt.require(type(value) is int and 1<=value<=500,"每天调用次数应为 1 至 500")
    return value


def enroll(b,tool_id,budget):
    allocation(budget)
    tool=staff.hire(b,tool_id)
    name=tool["name"]
    staff.employee(b,dict(action="join",actor=name,text="本机自动值守 · "+tool["label"],
                         capabilities=dict(read=False,run=False,write=False)))
    b.setdefault("_duty",{})[name]=dict(key=uuid.uuid4().hex,tool=tool_id,enabled=True,
        desk=b["desks"][name],limit=budget,starts=[],state="准备启动")
    return tool


def configure(b,msg):
    n=msg.get("actor")
    rec=b.get("_duty",{}).get(n)
    rt.require(rec and n in b["people"],"该员工未绑定自动值守")
    enabled=msg.get("enabled")
    rt.require(type(enabled) is bool,"请指定值守开关")
    prior=rec["limit"]
    rec["limit"]=allocation(msg.get("limit"))
    if enabled==rec["enabled"]:
        staff.event(b,staff.OWNER,f"每日额度调整 · {n} · {prior} → {rec['limit']}")
        if enabled and rec["state"]=="今日额度已用完" and prior<rec["limit"]:
            rec.update(starts=[],state="准备恢复")
        return
    rec.update(enabled=enabled,starts=[],state="准备启动" if enabled else "已停用")
    staff.event(b,staff.OWNER,("启用自动值守 · " if enabled else "停止自动值守 · ")+n)


def ledger(path,rec):
    return rt.child(path.parent,"runner-"+rec["key"]+".json")


def usage(file):
    record=rt.read(file) if file.exists() else {}
    today=date.today().isoformat()
    if record.get("day")!=today:
        record.update(day=today,used=0)
    return record


def summary(path,b):
    result={}
    for n,rec in b.get("_duty",{}).items():
        log=usage(ledger(path,rec))
        result[n]=dict(enabled=rec["enabled"],limit=rec["limit"],used=log["used"],
                       state=rec["state"],starts=len(rec["starts"]))
    return result


def external(b,n,record):
    if staff.activity(b).get(n,999)>90:
        return False
    beat=rt.read(rt.child(rt.child(staff.room(b),"presence"),"member-"+n+".json"))
    return not record.get("session") or beat.get("token")!=record["session"]


def ensure(path,b,n,rec):
    file=ledger(path,rec)
    log=usage(file)
    now=time.time()
    rec["starts"]=[stamp for stamp in rec["starts"] if now-stamp<1800]
    if not rec["enabled"]:
        return "已停用"
    if b["paused"]:
        return "随团队暂停"
    if external(b,n,log):
        return "其他会话在线"
    guard=lock(file.with_suffix(".lock"))
    if not guard:
        if log["used"]>=rec["limit"]:
            return "本次完成后休息"
        return "值守中" if n in staff.residents(b) else "等待心跳验证"
    guard.close()
    if log["used"]>=rec["limit"]:
        return "今日额度已用完"
    # execv temporarily releases the runner lock on Windows. Give its replacement
    # time to acquire it before charging a crash restart against the rate limit.
    if 0<usage(file).get("reloadUntil",0)-time.time()<=12:
        return "正在更新值守"
    starts=rec["starts"]
    if starts and now-starts[-1]<(10,30,90,90)[min(3,len(starts)-1)]:
        return "等待启动或恢复"
    if len(starts)>=4:
        return "频繁退出，暂缓恢复"
    starts.append(now)
    tool=staff.hire(b,rec["tool"],resume=n)
    args=tool["args"]
    index=args.index("--employee")+1
    args[index:index]=["--duty",str(path),rec["key"]]
    # Start outside the project, resolving tools from the server's trusted environment.
    with file.with_suffix(".log").open("ab") as output:
        subprocess.Popen(args,cwd=str(rt.HERE),stdin=subprocess.DEVNULL,stdout=output,stderr=output,
                         creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0),close_fds=True,
                         env=staff.runner_environment(rec["tool"],path.parents[1]))
    staff.event(b,staff.OWNER,("启动自动值守 · " if len(starts)==1 else "恢复自动值守 · ")+n)
    return "等待启动或恢复"


def supervise(path,b):
    if not b.get("_duty"):
        return
    lease=path.with_suffix(".alive")
    if not lease.exists() or time.time()-lease.stat().st_mtime>12:
        lease.touch()
    changed=False
    for n,rec in b["_duty"].items():
        before=(rec["state"],list(rec["starts"]))
        try:
            rec["state"]=ensure(path,b,n,rec)
        except (ValueError,OSError) as exc:
            rec["state"]="启动异常 · "+str(exc)[:140]
        changed|=before!=(rec["state"],rec["starts"])
    if changed:
        rt.write(path,b)


class Shift:
    """The runner owns the lock and counter, the server owns configuration."""
    def __init__(self,path,key,name,room):
        self.path=Path(path)
        self.name=name
        self.key=key
        self.room=room
        b,rec=self.policy()
        self.file=ledger(self.path,rec)
        self.guard=lock(self.file.with_suffix(".lock"))
        rt.require(self.guard,"已有值守进程")
        log=usage(self.file)
        rt.require(not external(b,name,log),"其他会话已接管")
        self.token=uuid.uuid4().hex
        log.pop("reloadUntil",None)
        log.update(session=self.token)
        rt.write(self.file,log)

    def prepare_reload(self):
        log=usage(self.file)
        log["reloadUntil"]=time.time()+12
        rt.write(self.file,log)

    def policy(self):
        b=rt.read(self.path)
        rec=b.get("_duty",{}).get(self.name)
        if (not rec or not rec["enabled"] or rec["key"]!=self.key or
                b["desks"].get(self.name)!=rec["desk"] or staff.room(b)!=self.room
                or time.time()-self.path.with_suffix(".alive").stat().st_mtime>60):
            raise SystemExit("自动值守已停止")
        return b,rec

    def check(self,charge=False):
        b,rec=self.policy()
        log=usage(self.file)
        if log["used"]>=rec["limit"]:
            raise SystemExit("今日额度已用完")
        if charge:
            if b["paused"] or external(b,self.name,log):
                raise SystemExit("暂停或会话已变更")
            log["used"]+=1
            rt.write(self.file,log)
