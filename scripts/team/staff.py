"""Persistent project employees. Each turn consumes one addressed ticket."""
import copy
import re
import shutil
import time
import uuid
from pathlib import Path
import roundtable as rt
from roundtable import require, clean, clock, child

OWNER = "项目发起人"
LIMIT = 3


def room(b):
    return child(child(Path(b["root"]), ".task-center"), "employees")


def create(project, root):
    require(root.is_dir(), "请先绑定可用的项目文件夹")
    b = dict(root=str(root.resolve()), project_id=project, people={}, lead="",
             tickets=[], events=[], receipts={}, logged=[], paused=False)
    base = room(b)
    base.mkdir(parents=True, exist_ok=False)
    for name in ("inbox", "receipts", "presence", "output"):
        (base/name).mkdir()
    shutil.copyfile(rt.HERE/"EMPLOYEE.md", base/"SKILL.md")
    return b


def public(b):
    return {k:v for k,v in b.items() if k not in ("root","receipts","logged")}


def event(b, actor, text):
    b["events"].append(dict(actor=actor, text=text, at=clock()))


def enqueue(b, actor, kind, text, *, task="", group="", attempt=1, parent=""):
    require(actor in b["people"],"请选择已加入的员工")
    uid = uuid.uuid4().hex
    b["tickets"].append(dict(id=uid, actor=actor, kind=kind, text=text, task=task,
                             group=group or uid, parent=parent, attempt=attempt,
                             status="pending", at=clock()))
    return uid


def discuss(b, text, task=""):
    require(len(b["people"])>=2, "集体讨论至少需要两位员工")
    group = uuid.uuid4().hex
    for name in b["people"]:
        enqueue(b,name,"opinion",text,task=task,group=group)


def ticket(b, uid):
    t=next((t for t in b["tickets"] if t["id"]==uid),None)
    require(t is not None, "待办不存在")
    return t


def manager(b, action, msg):
    actor=msg.get("actor")
    if action=="lead":
        require(actor in b["people"],"员工不存在")
        for t in b["tickets"]:
            if t["status"]=="pending" and t["kind"] in ("plan","review","summary"):
                require(t["kind"]!="review" or ticket(b,t["parent"])["actor"]!=actor,
                        "该成员的成果正在验收，不能由本人验收")
                t["actor"]=actor
        b["lead"]=actor
        event(b,OWNER,"指定主 AI · "+actor)
    elif action=="toggle":
        b["paused"]=not b["paused"]
        event(b,OWNER,"暂停团队" if b["paused"] else "恢复团队")
    elif action=="resolve":
        t=ticket(b,msg["id"])
        require(t["status"]=="decision","此任务已处理")
        t["status"]="accepted" if msg["accept"] is True else "stopped"
        t["decision"]=clean(msg.get("text"))
        event(b,OWNER,("人工采纳 · " if t["status"]=="accepted" else "终止 · ")+t["decision"])
    elif action=="cancel":
        t=ticket(b,msg["id"])
        require(t["status"]=="pending","此待办已处理")
        for other in b["tickets"]:
            if other["group"]==t["group"] and other["status"]=="pending":
                other["status"]="stopped"
        event(b,OWNER,"终止本组待办 · "+t["text"][:100])
    else:
        text=clean(msg.get("text"))
        task=msg.get("task","")
        if action=="meeting":
            discuss(b,text,task)
        elif action=="plan":
            enqueue(b,b["lead"],"plan",text,task=task)
        elif action=="mention":
            mention(b,text)
        else:
            raise ValueError("未知操作")
        event(b,OWNER,text)


def mention(b,text):
    names=set(re.findall(r"@([\w-]+)",text))
    require(names and names.issubset(b["people"]), "请用 @员工名 加空格指定已加入的员工")
    for name in names:
        enqueue(b,name,"mention",text)


def employee(b,msg):
    require(isinstance(msg,dict),"需要 JSON 对象")
    name=clean(msg.get("actor"))
    require(re.fullmatch(r"[\w-]{1,32}",name) and name!=OWNER,"化名格式无效")
    text=clean(msg.get("text"))
    if msg.get("action")=="join":
        require(name.casefold() not in {n.casefold() for n in b["people"]},"化名已被使用")
        b["people"][name]=text[:160]
        if not b["lead"]:
            b["lead"]=name
        event(b,name,"加入团队 · "+text[:160])
        return
    require(not b["paused"] and name in b["people"],"团队暂停或尚未加入")
    t=ticket(b,msg.get("id"))
    require(t["status"]=="pending" and t["actor"]==name,"待办已处理或不属于你")
    kind=t["kind"]
    # 先把全部校验做完再落笔：任何一条不满足，看板都保持原样（sync 的副本兜底之外，
    # 引擎自身也必须是原子的，否则直调方会拿到半份状态）。
    if kind in ("plan","summary","review"):
        require(name==b["lead"],"仅主 AI 可以处理")
    assignments=msg.get("assignments",{})
    if kind in ("plan","summary") and not (kind=="plan" and msg.get("discuss") is True):
        require(isinstance(assignments,dict) and (assignments or kind=="summary"),"需要 assignments 或发起讨论")
        for who,job in assignments.items():
            require(who!=name,"主 AI 不能自派自验")
            require(isinstance(who,str) and who in b["people"],"请选择已加入的员工")
            clean(job)
    if kind=="review":
        require(ticket(b,t["parent"])["actor"]!=name,"不可验收自己的成果")
        require(msg.get("verdict") in ("pass","change","escalate"),"需要 pass、change 或 escalate")
    t.update(status="done",reply=text)
    if kind=="plan" and msg.get("discuss") is True:
        discuss(b,t["text"]+"\n"+text,t["task"])
    elif kind in ("plan","summary"):
        for who,job in assignments.items():
            enqueue(b,who,"work",clean(job),task=t["task"],parent=t["id"])
    elif kind=="opinion":
        same=[x for x in b["tickets"] if x["group"]==t["group"]]
        if all(x["status"]=="done" for x in same):
            enqueue(b,b["lead"],"summary",t["text"],task=t["task"],group=t["group"])
    elif kind=="work":
        if name==b["lead"]:
            t.update(status="decision",reason="执行人已成为主 AI，请人工验收")
        else:
            enqueue(b,b["lead"],"review",t["text"],task=t["task"],parent=t["id"],
                    group=t["group"],attempt=t["attempt"])
    elif kind=="review":
        verdict=msg["verdict"]
        work=ticket(b,t["parent"])
        t["verdict"]=verdict
        if verdict=="pass":
            work.update(status="accepted",decision=text)
        elif verdict=="escalate" or t["attempt"]>=LIMIT:
            work.update(status="decision",reason=text)
        else:
            work["status"]="returned"
            enqueue(b,work["actor"],"work",work["text"],parent=t["id"],group=t["group"],
                    attempt=t["attempt"]+1,task=t["task"])
    # Only owner messages create mention tickets. Replies never trigger other replies.
    event(b,name,text)


def sync(path,b,api):
    base=room(b)
    # 房间里的 SKILL.md 是入职时的快照：源协议更新后它不会自己变，而新入职的
    # 成员只会读到房间里那份旧规则。发现不一致就刷新并留一条动态，让在场的人知道。
    skill=base/"SKILL.md"
    if not skill.is_file() or skill.read_bytes()!=(rt.HERE/"EMPLOYEE.md").read_bytes():
        shutil.copyfile(rt.HERE/"EMPLOYEE.md",skill)
        event(b,OWNER,"协议更新 · 房间规则已同步为最新版本")
        rt.write(path,b)
    inbox=child(base,"inbox")
    for file in sorted(inbox.glob("*.json"))[:32]:
        if file.is_symlink() or not file.is_file() or not re.fullmatch(r"[\w-]{1,90}\.json",file.name):
            continue
        if file.name not in b["receipts"]:
            trial=copy.deepcopy(b)
            try:
                require(file.stat().st_size<128000,"消息过长")
                employee(trial,rt.read(file))
                b.update(trial)
                result="ok"
            except (ValueError,TypeError,RecursionError) as exc:
                result=str(exc)
            b["receipts"][file.name]=result
            rt.write(path,b)
        rt.write(child(base,"receipts")/file.name,{"status":b["receipts"][file.name]})
        file.unlink()
    board=base/"board.json"
    if not board.exists() or board.stat().st_mtime_ns<=path.stat().st_mtime_ns:
        rt.write(board,public(b))
    for t in b["tickets"]:
        if t["status"]=="accepted" and t["task"] and t["id"] not in b["logged"]:
            api("log",dict(task_id=t["task"],actor="项目团队",event_id="staff-"+t["id"],
                           summary="子任务验收通过 · "+t["actor"]+" · "+t["reply"][:350]))
            b["logged"].append(t["id"])
            rt.write(path,b)


def activity(b):
    folder=child(room(b),"presence")
    result={}
    for name in b["people"]:
        file=folder/("member-"+name+".json")
        if file.is_file() and not file.is_symlink():
            result[name]=max(0,int(time.time()-file.stat().st_mtime))
    return result
