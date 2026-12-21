"""One project, one shared goal. Only the coordinator changes the board."""
import hashlib
import json
import os
import re
import shutil
import time
import uuid
from datetime import datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent
END = ("ready", "stopped")
GRACE = 30
MAX_REVIEWS = 3


def read(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def write(path, obj):
    tmp = path.with_name(uuid.uuid4().hex + ".tmp")
    tmp.write_text(json.dumps(obj, ensure_ascii=False, indent=2), encoding="utf8")
    # Windows：另一个进程正读着目标文件时 os.replace 会 PermissionError（读句柄不带
    # FILE_SHARE_DELETE）。读窗口很短，重试几次即可；不重试会把一次心跳抖动放大成
    # 值守进程退出（真实演练里出现过：sim-reader 读板/写在线记录时撞上读窗口）。
    last = None
    for attempt in range(6):
        try:
            tmp.replace(path)
            return
        except OSError as exc:
            last = exc
            time.sleep(0.02 * (attempt + 1))
    try:
        tmp.unlink()
    except OSError:
        pass
    raise last


def rename(source, target, attempts=10):
    # 同类的瞬时占用也会落在目录 rename 上：Windows 上新写入的 .js 会被扫描程序
    # 短暂持有，把所在目录改名报 WinError 5（实测 data.js / app.js 必现，过
    # 0.1 秒再试就好）。交付草稿和成果快照都是「写好目录再改名」，重试几次。
    last = None
    for attempt in range(attempts):
        try:
            Path(source).rename(target)
            return
        except PermissionError as exc:
            last = exc
            time.sleep(0.05 * (attempt + 1))
    raise last


def clock():
    return datetime.now().astimezone().isoformat(timespec="seconds")


def require(condition, error):
    if not condition:
        raise ValueError(error)


def clean(value):
    require(isinstance(value, str) and 0 < len(value.strip()) <= 12000, "请提交 1 至 12000 字的正文")
    return value.strip()


def child(parent, name):
    path = parent / name
    require(not path.is_symlink() and path.resolve() == parent.resolve() / name, "协作路径不能重定向")
    return path


def folder(board):
    path = Path(board["root"])
    for name in (".task-center", "rounds", board["id"]):
        path = child(path, name)
    return path


def manifest(board):
    base = child(child(folder(board), "output"), str(board["round"]))
    result = {}
    size = 0
    for file in base.rglob("*"):
        require(not file.is_symlink() and file.resolve() == file, "成果中不能有链接")
        if file.is_file():
            size += file.stat().st_size
            require(size <= 32_000_000 and len(result) < 300, "请精简交付或改为补丁，最多 300 个文件、32 MB")
            result[file.relative_to(base).as_posix()] = hashlib.sha256(file.read_bytes()).hexdigest()
    require(result, "请先写入本轮 output 目录，再提交交付说明")
    return result


def start(root, project, task, seats=2):
    require(type(seats) is int and 2 <= seats <= 8, "启动门槛可设为 2 至 8 人")
    require(root.is_dir(), "主工作区不可用")
    b = dict(id=uuid.uuid4().hex, root=str(root.resolve()), project_id=project,
             task_id=task["id"], goal=task["goal"], title=task["title"],
             criteria=task["done_criteria"], seats=seats, members=[], events=[],
             pending=[], phase="propose", round=1, writer="", created=clock(), receipts={},
             panel=[], paused=[], deadline=None)
    room = folder(b)
    room.mkdir(parents=True)
    for name in ("inbox", "receipts", "output"):
        (room/name).mkdir()
    shutil.copyfile(HERE/"SKILL.md", room/"SKILL.md")
    write(room/"goal.json", {k:b[k] for k in ("goal","title","criteria","seats","task_id")})
    return b


def resync_skill(b):
    """圆桌房间的 SKILL.md 是启动时的快照：协作协议更新后不会自己变，而
    进行中的成员只会读到房间里那份旧规则。发现不一致就刷新并留一条动态，
    与员工房间（staff.sync）同机制。返回 True 表示发生过刷新。
    GM_SKILL_SRC 仅供验收脚本注入，生产不设，默认是 team 目录的 SKILL.md。
    """
    src = os.environ.get("GM_SKILL_SRC") or (HERE/"SKILL.md")
    skill = folder(b)/"SKILL.md"
    if not Path(src).is_file() or not skill.is_file():
        return False
    if skill.read_bytes() == Path(src).read_bytes():
        return False
    shutil.copyfile(src, skill)
    b["events"].append(dict(actor="项目发起人", phase="note", round=b["round"],
                            at=clock(), text="协议更新 · 房间规则已同步为最新版本"))
    return True


def publish(b):
    public = {k:v for k,v in b.items() if k not in ("root", "receipts", "log_error", "logged")}
    if b["phase"] == "propose":
        public["events"] = [e for e in b["events"] if e["actor"] == "项目发起人"]
    write(folder(b)/"board.json", public)


def upgrade(b):
    if "panel" in b:
        return False
    b.update(panel=[] if b["phase"]=="propose" else b["members"].copy(),
             paused=[], deadline=None)
    return True


def active(b):
    return [m for m in b["members"] if m not in b["paused"]]


def begin(b):
    panel = active(b)
    require(b["phase"]=="propose" and len(panel)>=2, "至少两份有效提案才能开始互评")
    b.update(phase="review", panel=panel, pending=panel.copy(), deadline=None)


def advance(b):
    """Recompute outstanding votes from accepted events, including after a return."""
    online = active(b)
    phase = b["phase"]
    if phase == "propose":
        if len(online)<b["seats"]:
            b["deadline"]=None
        elif b["deadline"] is None:
            b["deadline"]=time.time()+GRACE
        return
    if phase in END or phase=="decision":
        return
    core = [m for m in b["panel"] if m in online]
    if phase == "draft":
        b["pending"]=[b["writer"]]
        return
    eligible = core if phase!="check" else [m for m in online if m!=b["writer"]]
    received = [e for e in b["events"] if e["phase"]==phase and e["round"]==b["round"]]
    b["pending"]=[m for m in eligible if not any(e["actor"]==m for e in received)]
    if b["pending"] or not eligible or len(online)<2:
        return
    if phase=="review":
        b.update(phase="revise", pending=core)
    elif phase=="revise":
        votes=[e["nominate"] for e in received if e["actor"] in core]
        writer=max(core,key=votes.count)
        b.update(writer=writer, phase="draft",pending=[writer])
    elif any(e.get("verdict")=="change" for e in received):
        if sum(e["phase"]=="draft" for e in b["events"]) >= b.get("max_reviews",MAX_REVIEWS):
            b.update(phase="decision",pending=[])
            return
        writer=b["writer"] if b["writer"] in online else online[0]
        b.update(phase="draft", round=b["round"]+1, writer=writer,pending=[writer])
    else:
        b.update(phase="ready",closed=clock())


def decide(b, action, reason):
    require(b["phase"]=="decision","当前无需裁决")
    text=clean(reason)
    if action=="accept":
        last=next(e for e in reversed(b["events"]) if e["phase"]=="draft")
        require(last["files"]==manifest(b),"成果已变动，请追加复核")
        b.update(phase="ready",closed=clock(),override=True)
    else:
        require(len(active(b))>=2,"请先恢复至少两位成员")
        writer=b["writer"] if b["writer"] in active(b) else active(b)[0]
        b.update(phase="draft",round=b["round"]+1,writer=writer,pending=[writer],
                 max_reviews=sum(e["phase"]=="draft" for e in b["events"])+1)
    b["events"].append(dict(actor="项目发起人",phase="note",round=b["round"],at=clock(),
                           text=("人工采纳 · " if action=="accept" else "追加一轮 · ")+text))


def availability(b, actor, pause):
    require(actor in b["members"] and b["phase"] not in END, "成员或协作状态已改变")
    require((actor in b["paused"])!=pause, "成员状态已变化")
    if pause:
        remaining=[m for m in active(b) if m!=actor]
        if b["phase"] in ("review","revise"):
            require(any(m in b["panel"] for m in remaining),"请保留至少一名原提案人")
        if b["phase"]=="draft" and actor==b["writer"]:
            require(remaining,"请先恢复一名成员接手")
            # A new output directory keeps a partially written version isolated.
            b.update(writer=remaining[0],round=b["round"]+1)
        b["paused"].append(actor)
    else:
        b["paused"].remove(actor)
    b["events"].append(dict(actor="项目发起人",phase="note",round=b["round"],at=clock(),
                            text=("暂停等待 " if pause else "恢复参与 ")+actor))
    advance(b)


def accept(b, message):
    require(isinstance(message, dict), "消息应为 JSON 对象")
    actor = clean(message.get("actor"))
    require(re.fullmatch(r"[\w-]{1,32}", actor) and actor != "项目发起人", "使用 1 至 32 位字母、汉字、数字、下划线或短横线作为化名")
    phase = message.get("phase")
    require(b["phase"] not in END and phase in (b["phase"], "note","propose")
            and (message.get("round")==b["round"] or phase=="propose" and message.get("round")==1),
            "轮次已变化，请重新读 board.json")
    event = dict(actor=actor, phase=phase, round=b["round"], text=clean(message.get("text")), at=clock())
    members = b["members"]
    if phase == "propose":
        require(actor.casefold() not in {m.casefold() for m in members}, "化名已使用，请换一个")
        if b["phase"]!="propose":
            event["phase"]="join"
        members.append(actor)
        b["events"].append(event)
        advance(b)
        return
    require(actor in members, "本轮未登记该化名")
    require(actor not in b["paused"], "已暂停，请在项目页恢复参与")
    if phase == "note":
        b["events"].append(event)
        return
    require(actor in b["pending"], "你已提交或当前未轮到你")
    if phase == "review":
        feedback = message.get("feedback")
        require(isinstance(feedback, dict) and set(feedback) == set(b["panel"])-{actor}, "feedback 须逐个评议 panel 中其他成员")
        event["feedback"] = {k:clean(v) for k,v in feedback.items()}
    if phase == "revise":
        replies = message.get("replies")
        require(isinstance(replies,dict) and set(replies)==set(b["panel"])-{actor},
                "replies 须逐个回应其他成员的评议")
        event["replies"] = {k:clean(v) for k,v in replies.items()}
        choice = message.get("nominate")
        require(choice in b["panel"], "nominate 须填写原提案人的化名")
        event["nominate"] = choice
    if phase == "draft":
        event["files"] = manifest(b)
    if phase == "check":
        require(message.get("verdict") in ("change","pass"), "verdict 请填 pass 或 change")
        draft = next(e for e in reversed(b["events"]) if e["phase"] == "draft")
        event["verdict"] = message["verdict"]
        try:
            require(manifest(b) == draft["files"], "交付后文件发生变化")
        except (ValueError, OSError) as err:
            event.update(verdict="change", text=f"交付内容需重新核对（{err}）\n"+event["text"])
    b["events"].append(event)
    if phase=="draft":
        b["phase"]="check"
    advance(b)


def consume(b, save):
    room = folder(b)
    inbox = child(room,"inbox")
    receipts = child(room,"receipts")
    for file in sorted(inbox.glob("*.json"))[:32]:
        if not re.fullmatch(r"[\w-]{1,80}\.json", file.name) or file.is_symlink() or not file.is_file():
            continue
        if file.name not in b["receipts"]:
            try:
                require(file.stat().st_size < 128_000, "单条消息过长")
                accept(b, read(file))
                status = "ok"
            except (ValueError, RecursionError) as err:
                status = str(err)
            b["receipts"][file.name] = status
            save(b)
        publish(b)
        write(receipts/file.name, {"status": b["receipts"][file.name]})
        file.unlink()
        if b["phase"] in END:
            break
    if b.get("deadline") and time.time()>=b["deadline"]:
        begin(b)
        b["published"]=False
        save(b)
        publish(b)
        b["published"]=True
        save(b)
