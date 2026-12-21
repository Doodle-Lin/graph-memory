"""Persistent project employees. Each turn consumes one addressed ticket."""
from collections import deque

import evidence
import goal_flow
import python_check
import web_check
import browser_check
import office
import copy
import json
import os
import re
import shutil
import shlex
import sys
import time
import uuid
from datetime import datetime
from pathlib import Path
import roundtable as rt
from roundtable import require, clean, clock, child

OWNER = "项目发起人"
LIMIT = 3
REVIEW_WAIT_SECONDS = 10
# 离职/移出相关文案集中定义，事件与待办 reason 引用同一份，避免漂移。
DEFAULT_REASON = "成员已离职"
LEAD_LEFT = "原验收人离职"
LEAD_LEFT_WORK = "原验收人离职，请人工裁决"
# 成员入职/续岗时声明自己能做什么；未声明按未知处理，不替成员假定能力。
CAPS = ("read", "run", "write")
CAP_LABELS = {"read": "读取项目文件", "run": "运行命令", "write": "修改代码"}
DELIVERABLES = ("text", "files", "branch")
# 交付形式隐含所需能力：分支交付必须能读源码、跑命令、改代码。
DELIVERY_REQUIRES = {"": (), "text": (), "files": (), "branch": ("read", "run", "write")}
# 复核所需能力：files/text 的实际内容会随复核上下文内联给复核人，谁都能复核；
# branch 的代码在隔离 worktree 里，复核人必须能读源码并跑测试。
REVIEW_REQUIRES = {"": (), "text": (), "files": (), "branch": ("read", "run")}
# 本机可被 join.py 驱动的非交互命令。只检测、不执行；一键值守也只允许这些白名单。
TOOLS = (
    dict(id="dsh", label="DSH", argv=["dsh", "--profile", "headless", "-"],
         hint="本机已登录的 DeepSeek Harness 无头会话"),
    dict(id="claude", label="Claude Code", argv=["claude", "-p", "--tools", ""],
         hint="已在本机登录的 Claude Code"),
    dict(id="codex", label="Codex", argv=["codex", "exec", "--skip-git-repo-check", "--sandbox", "read-only", "-"],
         hint="已在本机登录的 Codex"),
)


def dsh_settings():
    """Use one credential/routing pair. Never combine keys and endpoints from different scopes."""
    key,base="DEEPSEEK_API_KEY","DEEPSEEK_BASE_URL"
    process={k:os.environ.get(k,"").strip() for k in (key,base)}
    if process[key] and process[base]:
        return process
    user={}
    if os.name=="nt":
        import winreg
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER,"Environment") as env:
                for k in (key,base):
                    try:
                        value,kind=winreg.QueryValueEx(env,k)
                        if kind==winreg.REG_SZ and isinstance(value,str):
                            user[k]=value.strip()
                    except FileNotFoundError:
                        pass
        except OSError:
            return {}
    if process[key]:
        if user.get(base):
            return user if user.get(key)==process[key] else {}
        return {key:process[key]}
    if user.get(key) and user.get(base) and process[base] in ("",user[base]):
        return user
    return {}


def runner_environment(tool_id,data):
    env={**os.environ,"GM_DATA_DIR":str(data),"PYTHONIOENCODING":"utf-8"}
    if tool_id=="dsh":
        pair=dsh_settings()
        require(pair,"DSH 密钥和接口地址不完整，请检查同一环境中的配置")
        env.update(pair)
    return env


def detect_tools():
    """列出本机可用的值守命令。GM_STAFF_TOOLS 仅供验收脚本注入假工具。"""
    specs = list(TOOLS)
    override = os.environ.get("GM_STAFF_TOOLS")
    if override:
        try:
            raw = json.loads(override)
            require(isinstance(raw, list), "工具清单无效")
            specs = []
            for item in raw:
                require(isinstance(item, dict) and isinstance(item.get("id"), str)
                        and isinstance(item.get("label"), str), "工具清单无效")
                argv = item.get("argv", [])
                require(isinstance(argv, list) and argv and all(isinstance(x, str) for x in argv),
                        "工具清单无效")
                specs.append(dict(id=item["id"], label=item["label"], argv=argv,
                                  hint=str(item.get("hint", "")), path=str(item.get("path", ""))))
        except (ValueError, TypeError) as exc:
            # 测试注入写坏时直接报错，不能静默退回真实工具——那会让验收脚本
            # 意外拉起本机的 claude/codex，花真钱也污染结果。
            raise ValueError("GM_STAFF_TOOLS 无效：" + str(exc))
    result = []
    for spec in specs:
        path = (spec.get("path") or shutil.which(spec["id"])
                or (shutil.which(spec["argv"][0]) if spec["argv"] else "") or "")
        available = bool(path) and Path(path).is_file()
        reason = ""
        # 无头 DSH 用的是独立配置：桌面端登录过不代表 headless 拿得到模型路由。
        # 没有环境变量时先如实标成不可启动，避免一键入职只弹一个凭据错误。
        if spec["id"] == "dsh" and available and not dsh_settings():
            available = False
            reason = "请检查 DSH 密钥与网关配置是否来自同一环境"
        result.append(dict(id=spec["id"], label=spec["label"],
                           argv=list(spec["argv"]), hint=spec["hint"],
                           path=str(path), available=available,
                           reason=reason,
                           command=shlex.join(spec["argv"]) if os.name != "nt" else " ".join(arg or '""' for arg in spec["argv"])))
    return result


def hire(b, tool_id, *, resume=None):
    """校验工具并给出 join.py 的启动参数；真正拉起进程由前门负责。"""
    require(isinstance(tool_id, str) and tool_id, "请选择本机工具")
    tool = next((t for t in detect_tools() if t["id"] == tool_id), None)
    require(tool is not None, "未知工具")
    require(tool["available"], tool["reason"] or ("未检测到 " + tool["label"]))
    require(tool["argv"] and isinstance(tool["argv"][0], str), "工具命令不可用")
    require(bool(shutil.which(tool["argv"][0])) or Path(tool["argv"][0]).is_file(),
            "工具命令不可用")
    name = (re.sub(r"[^\w-]", "", tool["id"])[:20] or "员工") + "-" + uuid.uuid4().hex[:4]
    if resume is not None:
        require(resume in b["people"],"员工已离队")
        name=resume
    else:
        require(name not in b["people"], "化名已被使用")
    args = [sys.executable, "-B", str(rt.HERE/"join.py"), "--employee",
            "--name", name, "--role", "由 " + tool["label"] + " 值守 · 本机常驻轮询",
            "--limit", "0",
            str(room(b)), "--", *tool["argv"]]
    return dict(name=name, label=tool["label"], args=args)


def room(b):
    return child(child(Path(b["root"]), ".task-center"), "employees")


def create(project, root):
    require(root.is_dir(), "请先绑定可用的项目文件夹")
    b = dict(root=str(root.resolve()), project_id=project, people={}, lead="",
             tickets=[], events=[], receipts={}, logged=[], paused=False, capabilities={})
    base = room(b)
    base.mkdir(parents=True, exist_ok=False)
    for name in ("inbox", "receipts", "presence", "output", "members", "former", "results", "inputs"):
        (base/name).mkdir()
    shutil.copyfile(rt.HERE/"EMPLOYEE.md", base/"SKILL.md")
    return b


def public(b):
    # 本机的目录绑定、外部进展和额度等私有字段不进入员工房间。
    return {k:v for k,v in b.items() if not k.startswith("_") and k not in ("root","receipts","logged")}


def results(b):
    """对外稳定的正式成果列表（最新验收在前）；空结果返回 []，旧看板缺字段不报错。"""
    return office.results(room(b),b)


def package_state(b):
    """最终交付包摘要（只读）：是否已整理、是否落后于最新成果。"""
    return office.package_state(room(b),b)


def event(b, actor, text, tid=""):
    item = dict(actor=actor, text=text, at=clock())
    if tid:
        item["tid"] = tid
    b["events"].append(item)


def enqueue(b, actor, kind, text, *, task="", group="", attempt=1, parent=""):
    require(actor in b["people"],"请选择已加入的员工")
    uid = uuid.uuid4().hex
    b["tickets"].append(dict(id=uid, actor=actor, kind=kind, text=text, task=task,
                             group=group or uid, parent=parent, attempt=attempt,
                             status="pending", at=clock(), updated=clock()))
    source=next((t for t in b["tickets"] if t["id"]==parent),None)
    if source:
        for key in ("managed","materials","goal","inspectable","proactive","sourceWork","handoff","goalFlow","recoveries","verifyOf","repairOf","testPython","testBrowser","browserSteps","projectKey"):
            if key in source:
                b["tickets"][-1][key]=source[key]
    return uid


def discuss(b, text, task="", parent=""):
    require(len(b["people"])>=2, "集体讨论至少需要两位员工")
    group = uuid.uuid4().hex
    for name in b["people"]:
        enqueue(b,name,"opinion",text,task=task,group=group,parent=parent)


def ticket(b, uid):
    t=next((t for t in b["tickets"] if t["id"]==uid),None)
    require(t is not None, "待办不存在")
    return t


def optional_text(value, limit=200):
    """可选的原因/备注：缺省或纯空白按空串处理，其余只留前 limit 字（非字符串仍拒绝）。"""
    if value is None or (isinstance(value, str) and not value.strip()):
        return ""
    require(isinstance(value, str), "请提交 1 至 12000 字的正文")
    return value.strip()[:limit]


def parse_capabilities(value):
    """把入职/续岗声明的能力归一为 {read,run,write} 布尔表；缺省返回 None。"""
    if value is None:
        return None
    if isinstance(value, dict):
        require(all(k in CAPS for k in value), "capabilities 只支持 read（读文件）、run（跑命令）、write（改代码）")
        require(all(type(v) is bool for v in value.values()),
                "capabilities 的每项需要 true 或 false，例如 {\"read\":true,\"run\":false,\"write\":false}")
        return {key: bool(value.get(key, False)) for key in CAPS}
    if isinstance(value, list):
        require(all(isinstance(item, str) for item in value), "capabilities 需要字符串列表")
        require(all(item in CAPS for item in value),
                "capabilities 只支持 read（读文件）、run（跑命令）、write（改代码）")
        return {key: key in value for key in CAPS}
    raise ValueError("capabilities 需要 {\"read\":true,\"run\":false,\"write\":false} 或 [\"read\",\"run\",\"write\"]")


def capability_label(caps):
    return "、".join(CAP_LABELS[key] for key in CAPS if key in caps)


def capabilities_of(b, name):
    value = b.get("capabilities", {}).get(name)
    return {key: bool(value.get(key)) for key in CAPS} if isinstance(value, dict) else None


def capable_members(b, need):
    found = []
    for member in b["people"]:
        caps = capabilities_of(b, member)
        if caps is not None and all(caps[key] for key in need):
            found.append(member)
    return found


def review_need(deliverable):
    return REVIEW_REQUIRES.get(deliverable or "", ())


def discussion_groups(b):
    """按首次出现顺序列出所有讨论组（以 opinion 的 group 为准）。"""
    groups=[]
    for t in b["tickets"]:
        if t["kind"]=="opinion" and t["group"] not in groups:
            groups.append(t["group"])
    return groups


def maybe_summary(b, group):
    """讨论收敛：该组意见都已 done/stopped 且还没有 summary 时，给主 AI 生成汇总。

    返回新生成的 summary 待办编号；还在等人、已有汇总（含已停止的）或没有主 AI 时
    返回 None。重复调用安全，不会把同一组讨论汇总两次。
    """
    same=[t for t in b["tickets"] if t["group"]==group]
    opinions=[t for t in same if t["kind"]=="opinion"]
    if not opinions or any(t["status"] not in ("done","stopped") for t in opinions):
        return None
    if any(t["kind"]=="summary" for t in same):
        return None
    lead=b.get("lead") or ""
    if lead not in b["people"]:
        return None
    first=opinions[0]
    return enqueue(b,lead,"summary",first["text"],task=first.get("task",""),group=group,parent=first["id"])


def offboard(b, actor, reason="", by_owner=True):
    """移出成员或成员自助离职：停待办、移交主 AI/验收、清在线记录并留痕。

    历史 tickets/events 一律保留（只改状态，不删记录），output 与 worktree 不动；
    actor 从 people 移除后，仍可用同名化名重新入职，不设黑名单。
    """
    require(isinstance(actor,str) and actor in b["people"], "员工不存在")
    # 正常情况下 people 里的化名都经过 join 校验；这里再兜一道，防止被改坏的
    # 看板把路径分隔符带进 presence 文件名。
    require(re.fullmatch(r"[\w-]{1,32}", actor), "化名格式无效")
    # 空原因用默认文案；原因最多留 200 字（调用方已 clean，这里兜底直调方）。
    reason=(reason.strip()[:200] if isinstance(reason,str) else "") or DEFAULT_REASON
    old_lead=b.get("lead","")
    was_lead=old_lead==actor
    new_lead=""
    if was_lead:
        # 按 people 的插入顺序（加入先后）选下一位；Python 字典保序。
        new_lead=next((name for name in b["people"] if name!=actor),"")
        b["lead"]=new_lead
    # 先记下被移除者手上 pending 的意见组，停办后再看讨论能否收敛出汇总。
    groups=[]
    for t in b["tickets"]:
        if (t["actor"]==actor and t["status"] in ("pending","blocked")
                and t["kind"]=="opinion" and t["group"] not in groups):
            groups.append(t["group"])
    if was_lead and new_lead:
        for t in b["tickets"]:
            if t["actor"]!=actor or t["status"] not in ("pending","blocked"):
                continue
            if t["kind"] in ("plan","summary","final"):
                # 主 AI 的规划/汇总待办直接移交给新主 AI。
                t["actor"]=new_lead
                t["updated"]=clock()
            elif t["kind"]=="review":
                work=next((x for x in b["tickets"] if x["id"]==t["parent"]),None)
                if work is not None and work["actor"]==new_lead:
                    # 新主 AI 正是成果作者：不能自验，验收单停止、成果转人工裁决。
                    t.update(status="stopped",reason=LEAD_LEFT,updated=clock())
                    work.update(status="decision",reason=LEAD_LEFT_WORK,updated=clock())
                else:
                    t["actor"]=new_lead
                    t["reviewer"]=new_lead
                    t["updated"]=clock()
                    if work is not None:
                        work["reviewer"]=new_lead
    # 成果作者离队：挂在主 AI 手里的待验收不能再退给已离队的人返工。
    # 停止验收并让成果转人工，和主 AI 离队时的自验冲突共用同一出口。
    for t in b["tickets"]:
        if t["status"] in ("pending","blocked") and t["kind"]=="review":
            work=next((x for x in b["tickets"] if x["id"]==t["parent"]),None)
            if work is not None and work["actor"]==actor:
                t.update(status="stopped",reason=LEAD_LEFT,updated=clock())
                work.update(status="decision",reason=LEAD_LEFT_WORK,updated=clock())
    # 交叉复核人离队：pending 验收交回主 AI；主 AI 恰是作者时不能自验，转人工裁决。
    lead=b.get("lead") or ""
    for t in b["tickets"]:
        if t["actor"]==actor and t["status"] in ("pending","blocked") and t["kind"]=="review":
            work=next((x for x in b["tickets"] if x["id"]==t["parent"]),None)
            if lead and lead in b["people"] and (work is None or work["actor"]!=lead):
                t["actor"]=lead
                t["reviewer"]=lead
                t["updated"]=clock()
                if work is not None:
                    work["reviewer"]=lead
            else:
                t.update(status="stopped",reason=LEAD_LEFT,updated=clock())
                if work is not None:
                    work.update(status="decision",reason=LEAD_LEFT_WORK,updated=clock())
    # 其余 pending 待办（含无接手人时主 AI 名下的全部）一律停止，历史保留。
    for t in b["tickets"]:
        if t["actor"]==actor and t["status"] in ("pending","blocked","waiting"):
            t.update(status="stopped",reason=reason,updated=clock())
    # 被停的 pending 意见若让整组意见收敛，给主 AI 补一条汇总；
    # 没有主 AI 时先不生成，等新成员入职接任主 AI 时再补。
    for group in groups:
        maybe_summary(b,group)
    # 在线记录只删普通文件，不跟随符号链接；删不掉也不阻塞移出（看板已不含该成员）。
    try:
        presence=child(room(b),"presence")
        file=child(presence,"member-"+actor+".json")
        if not presence.is_symlink() and file.is_file() and not file.is_symlink():
            file.unlink()
    except (OSError,ValueError):
        pass
    b.get("probes",{}).pop(actor,None)
    b.get("capabilities",{}).pop(actor,None)
    b.get("projectTurns",{}).pop(actor,None)
    b.get("projectNext",{}).pop(actor,None)
    b.get("_duty",{}).pop(actor,None)
    office.retire(room(b),b,actor)
    del b["people"][actor]
    # 留痕：写清移出/离职原因与旧、新主 AI，便于看板回溯。
    if was_lead:
        lead_part=("主 AI 由 "+actor+" 变更为 "+new_lead) if new_lead else "主 AI 待定（无其他成员）"
    else:
        lead_part=("主 AI 仍为 "+old_lead) if old_lead else "主 AI 待定"
    parts=["移出成员" if by_owner else "离职",actor,lead_part]
    if reason!=DEFAULT_REASON:
        parts.append("原因："+reason)
    event(b,OWNER if by_owner else actor," · ".join(parts))


def transfer(b,t,target,reason,automatic=False):
    if t.get("repairOf"):
        require(target!=ticket(b,t["repairOf"])["actor"],"验证人不能接手修复")
    if t.get("verifyOf"):
        require(target!=ticket(b,t["verifyOf"])["actor"],"不能让巡检人验证自己的发现")
    uid=enqueue(b,target,"work",t["text"],group=t["group"],task=t["task"],
                parent=t["id"],attempt=t["attempt"])
    # 旧看板的工单可能没有 criteria 键：转交不能因此崩溃，空标准照样随行。
    new=ticket(b,uid)
    new.update(handoff=t["actor"],criteria=list(t.get("criteria",[])))
    for key in ("deliverable","requires","assignedBy","goal","feedback","revisionOf","needs","upstreamIds"):
        if key in t:
            new[key]=copy.deepcopy(t[key])
    if t["status"]=="waiting":
        new["status"]="waiting"
    # 复核人随单转交；若新作者恰好是原复核人，则清空让主 AI 复核，避免自验。
    reviewer=t.get("reviewer","")
    new["reviewer"]=reviewer if reviewer and reviewer!=target else ""
    t.update(status="stopped",reason=reason[:200]+" · 已转交 "+target,updated=clock())
    event(b,OWNER,("自动转交" if automatic else "人工转交")+" · "+t["actor"]+" → "+target,uid)


def archived_project(b,t):
    return b.get("_projects",{}).get(t.get("projectKey"),{}).get("archived",False)


def manager(b, action, msg):
    actor=msg.get("actor")
    if action=="lead":
        require(actor in b["people"],"员工不存在")
        old_lead=b.get("lead","")
        for t in b["tickets"]:
            if t["status"] in ("pending","blocked") and t["kind"] in ("plan","review","summary","final"):
                if t["kind"]=="review":
                    # 非主 AI 指派的交叉复核保持原复核人，不因换主 AI 改派。
                    if t["actor"]!=old_lead and t.get("reviewer") and t.get("reviewer")!=old_lead:
                        continue
                    work=ticket(b,t["parent"])
                    require(work["actor"]!=actor,"该成员的成果正在验收，不能由本人验收")
                    work["reviewer"]=actor
                    t["reviewer"]=actor
                t["actor"]=actor
                t["updated"]=clock()
        b["lead"]=actor
        event(b,OWNER,"指定主 AI · "+actor)
    elif action=="preferNext":
        require(b.get("project_id")=="personal" and b.get("_projects"),"请先在独立工作台添加项目")
        require(isinstance(actor,str) and actor in b["people"],"员工不存在")
        load=workload(b)[actor]
        uid=msg.get("id")
        # 只改这个成员的下一轮。接单、转交、移动项目或另一个窗口调整后不能照旧操作。
        require(load["queue"] and msg.get("first")==load["queue"][0] and msg.get("current")==load["current"]
                and msg.get("previous")==load["preferred"],"队列已变化，请重新选择")
        if uid=="":
            require(load["preferred"],"没有待取消的优先项")
            prior=b["projectNext"].pop(actor)
            event(b,OWNER,"恢复轮转 · "+actor,prior)
        else:
            require(uid in load["canPrefer"],"只能优先其他项目排在最前的待接单项")
            require(msg.get("key")==ticket(b,uid).get("projectKey",""),"目标归属已变化，请重新选择")
            b.setdefault("projectNext",{})[actor]=uid
            event(b,OWNER,"下一项优先 · "+actor,uid)
    elif action=="transfer":
        t=ticket(b,msg.get("id"))
        require(not b["paused"] and t["kind"]=="work" and t["status"] in ("pending","blocked","waiting"),
                "只能转交未完成的执行工单")
        loads=workload(b)
        # 受阻单不在任何人手里，永远可转；排队单保持原校验，不许抢正在办的事。
        if t["status"]=="pending":
            require(t["id"] in loads[t["actor"]]["queue"],"员工正在处理，不能转交")
        require(isinstance(actor,str) and actor not in (b["lead"],t["actor"])
                and loads.get(actor,{}).get("state")=="idle","请选择空闲的非主 AI 员工")
        if t.get("goalFlow"):
            require(can_take_work(b,t,actor),"接手人或复核人能力不足，请检查能力声明")
            if t.get("upstreamIds"):
                goal_flow.upstream(room(b),b,t)
        transfer(b,t,actor,"发起人调整分工")
    elif action=="adoptGoal":
        rows=goal_flow.groups(b).get(msg.get("id"))
        require(rows and rows[0].get("managed") and not rows[0].get("goalFlow"),"目标已接管或不支持")
        require(not archived_project(b,rows[0]),"项目已归档，请先恢复")
        require(goal_flow.inspect(rows)["stage"] not in ("已答复","已停止","部分停止"),"该目标已结束")
        for row in rows:
            row["goalFlow"]=True
            if row["status"]=="blocked" and row.get("reason")=="值守失联超过 5 分钟，请检查进程":
                row["timeout"]=True
        event(b,OWNER,"启用目标托管 · "+rows[0]["text"][:80],rows[0]["id"])
    elif action=="repairs":
        require(type(msg.get("enabled")) is bool,"请指定修复开关")
        b["repairs"]=msg["enabled"]
        event(b,OWNER,"开启修复副本" if msg["enabled"] else "暂停新增修复")
    elif action=="recordFinding":
        scan=ticket(b,msg.get("id"))
        require(scan["kind"]=="work" and scan.get("proactive") and not scan.get("verifyOf")
                and not scan.get("repairOf") and scan["status"]=="accepted" and scan.get("release")
                and not scan.get("finding"),"请选择尚未登记问题的已验收巡检")
        evidence.verified(room(b),scan)
        finding={k:optional_text(msg.get(k),600) for k in ("issue","evidence","plan")}
        require(all(finding.values()),"请写明问题、证据和验证计划")
        scan.update(finding=finding,updated=clock())
        event(b,OWNER,"登记巡检问题 · "+finding["issue"][:100],scan["id"])
    elif action=="followups":
        require(type(msg.get("enabled")) is bool,"请指定自动验证开关")
        b["followups"]=msg["enabled"]
        event(b,OWNER,"开启独立验证" if msg["enabled"] else "暂停新增独立验证")
    elif action=="archiveFinding":
        scan=ticket(b,msg.get("id"))
        require(scan.get("finding") and not scan.get("archivedFinding"),"问题已处理或不存在")
        if scan.get("verifyId"):
            require(verification_status(b,scan)[0] in ("已证实","未复现","证据不足","已停止"),"请先完成或停止验证")
        if scan.get("repairId"):
            require(repair_status(b,scan)[0] in ("修复已交付","已停止"),"请先完成或停止修复")
        scan.update(archivedFinding=True,updated=clock())
        event(b,OWNER,"归档巡检问题 · "+scan["finding"]["issue"][:100],scan["id"])
    elif action=="initiative":
        require(type(msg.get("enabled")) is bool,"请指定巡检开关")
        b["proactiveEnabled"]=msg["enabled"]
        event(b,OWNER,"开启主动巡检" if msg["enabled"] else "关闭主动巡检")
    elif action=="assemble":
        # 由一个人整理：发起人（页面按钮）或主 AI（inbox action）触发；引擎确定性汇编。
        out=office.assemble(room(b),b,OWNER,optional_text(msg.get("text"),400))
        event(b,OWNER,"整理交付包 · "+str(len(out["manifest"]["results"]))+" 项成果")
    elif action=="toggle":
        b["paused"]=not b["paused"]
        event(b,OWNER,"暂停团队" if b["paused"] else "恢复团队")
    elif action=="retry":
        t=ticket(b,msg["id"])
        require(t["status"]=="blocked" and t["actor"] in b["people"],"请先确认员工仍在团队")
        if t.get("needs"):
            goal_flow.upstream(room(b),b,t)
        if t.get("browserCheck",{}).get("unavailable"):
            require(not b["paused"],"请先恢复团队")
            t.pop("browserCheck")
            t.update(status="waiting",reason="",updated=clock())
            event(b,OWNER,"重新运行浏览器验收",t["id"])
            return
        if t.get("webAuto"):
            require(not b["paused"],"团队已暂停，请先恢复团队")
            if msg.get("browserSteps") is not None:
                # 验收步骤本身写错时，发起人可以修正后用新步骤原地重跑本轮总验收：
                # 不消耗作者返工次数、不动已验收分项；失败轮次保留在 browserHistory。
                require(t.get("testBrowser") and t.get("browserCheck"),
                        "只有浏览器验收失败的目标可以修改验收步骤")
                steps=browser_check.validate(msg.get("browserSteps"))
                rows=goal_flow.groups(b)[t["parent"]]
                sources=[r for r in rows if r["kind"] in ("plan","summary") and r.get("browserSteps") is not None]
                require(sources,"找不到原验收步骤，请新开目标")
                for r in sources:
                    r["browserSteps"]=copy.deepcopy(steps)
                history=list(t.get("browserHistory",[]))
                if t.get("browserCheck"):
                    history.append(dict(attempt=t["attempt"],**t["browserCheck"]))
                t.update(browserHistory=history,webAuto=False,status="waiting",reason="",updated=clock())
                t["browserSteps"]=copy.deepcopy(steps)
                t.pop("browserCheck",None)
                event(b,OWNER,"修正浏览器验收步骤并重跑 · "+str(len(steps))+" 步",t["id"])
                return
            failed=t.get("browserCheck") or t["webCheck"]
            target=failed.get("target")
            require(target and msg.get("webTarget")==target,"请确认要再修一次的分项")
            require(t["actor"]==b["lead"],"请先指定主 AI")
            revise_part(b,t,target,"发起人要求再次整改 · "+failed["summary"])
            t.pop("reason",None)
            event(b,OWNER,"手动退回网页分项 · "+ticket(b,target)["actor"],t["id"])
            return
        if "clarification" in msg:
            require(t["kind"]=="plan" and t.get("managed") and not t.get("parent")
                    and not t.get("assignments") and not any(x.get("parent")==t["id"] for x in b["tickets"]),
                    "只能补充尚未派工的受阻目标")
            extra="\n\n发起人补充（有冲突时以本次为准）："+clean(msg["clarification"])
            goal=clean(t["text"]+extra)
            t.setdefault("pastBlocks",[]).append(dict(at=t["updated"],reason=t.get("reason","")))
            t.update(text=goal,goal=goal)
            if t.get("changeRequest"):
                t["changeRequest"]+=extra
        t.update(status="pending",updated=clock(),timeout=False,reason="",retry=t.get("retry",0)+1)
        event(b,OWNER,"重试 · "+t["text"][:100],t["id"])
    elif action=="resolve":
        t=ticket(b,msg["id"])
        require(t["status"]=="decision","此任务已处理")
        decision=clean(msg.get("text"))
        if msg["accept"] is True and t.get("kind")=="work":
            # 人工采纳同样归档正式成果；空结果也写清单，不因缺文件/缺文字报错。
            goal_flow.upstream(room(b),b,t)
            office.release(room(b),t)
        t["status"]="accepted" if msg["accept"] is True else "stopped"
        t["decision"]=decision
        t["updated"]=clock()
        event(b,OWNER,("人工采纳 · " if t["status"]=="accepted" else "终止 · ")+t["decision"][:200])
    elif action=="cancel":
        t=ticket(b,msg["id"])
        require(t["status"] in ("pending","blocked","waiting"),"此待办已处理")
        for other in b["tickets"]:
            if other["group"]==t["group"] and other["status"] in ("pending","blocked","waiting"):
                other["status"]="stopped"
                other["updated"]=clock()
                if other["kind"]=="review" and other.get("goalFlow"):
                    ticket(b,other["parent"]).update(status="stopped",reason="复核已终止",updated=clock())
        group=t["group"]
        if any(x["kind"]=="opinion" and x["group"]==group for x in b["tickets"]):
            maybe_summary(b,group)
        event(b,OWNER,"终止本组待办 · "+t["text"][:100])
    elif action=="remove":
        require(isinstance(actor,str) and actor in b["people"],"员工不存在")
        offboard(b,actor,optional_text(msg.get("text")),by_owner=True)
    else:
        text=clean(msg.get("text"))
        task=msg.get("task","")
        if action=="meeting":
            require(not b["paused"],"团队已暂停，恢复后才能召集讨论")
            discuss(b,text,task)
        elif action=="plan":
            require("basedOn" not in msg or msg.get("managed") is True,"继续修改需重新分工和验收")
            project=msg.get("projectKey","")
            if "basedOn" in msg:
                original=ticket(b,msg["basedOn"]).get("projectKey","")
                require("projectKey" not in msg or project==original,"修改版必须归属原项目")
                project=original
            require(isinstance(project,str) and (not project or (b["project_id"]=="personal" and
                    project in b.get("_projects",{}) and not b["_projects"][project].get("archived"))),
                    "项目不存在或已归档，请重新选择")
            if msg.get("managed") is True:
                require(len(b["people"])>=2,"请先邀请一位执行员工，由主 AI 独立验收")
                if msg.get("testBrowser") is True:
                    require(msg.get("goalFlow") is True and msg.get("testPython") is not True,"浏览器验收仅支持独立网页目标")
                    env=browser_check.preflight()
                    require(env["ok"],"浏览器验收不可用：(" + (env["reason"] or "请先安装 Playwright 和 Chrome") + ")")
                require(msg.get("testPython") is not True or python_check.SUPPORTED, python_check.UNSUPPORTED)
                files=msg.get("inputs",{})
                revision={}
                if "basedOn" in msg:
                    require(not b["paused"],"团队已暂停，请先恢复团队")
                    evidence.validate_inputs(files)
                    text,files,revision=goal_flow.revision_plan(room(b),b,msg,text,files)
                key=evidence.validate_inputs(files)
                if files:
                    folder=child(room(b),"inputs")
                    folder.mkdir(exist_ok=True)
                    rt.write(child(folder,key+".json"),files)
                uid=enqueue(b,b["lead"],"plan",text,task=task)
                ticket(b,uid).update(managed=True,goalFlow=msg.get("goalFlow") is True,
                                     testPython=msg.get("testPython") is True,testBrowser=msg.get("testBrowser") is True,
                                     goal=text,materials=key if files else "",sources=list(files),
                                     inspectable=b.get("proactiveEnabled",True),**revision)
            else:
                uid=enqueue(b,b["lead"],"plan",text,task=task)
            if project:
                ticket(b,uid)["projectKey"]=project
        elif action=="mention":
            mention(b,text)
        else:
            raise ValueError("未知操作")
        event(b,OWNER,text[:200]+("…" if len(text)>200 else ""))


def mention(b,text):
    names=set(re.findall(r"(?<![a-zA-Z0-9._%+-])@([\w-]+)",text))
    require(names and names.issubset(b["people"]), "请用 @员工名 加空格指定已加入的员工")
    for name in names:
        enqueue(b,name,"mention",text)


def employee(b,msg):
    require(isinstance(msg,dict),"需要 JSON 对象")
    name=clean(msg.get("actor"))
    require(re.fullmatch(r"[\w-]{1,32}",name) and name!=OWNER,"化名格式无效")
    if msg.get("action")=="leave":
        # 自助离职：必须在团队里、暂停期间也允许、原因可空；其余校验与 remove 共用 offboard。
        require(name in b["people"],"尚未加入团队")
        offboard(b,name,optional_text(msg.get("text")),by_owner=False)
        return
    if msg.get("action")=="capability":
        # 续岗声明能力：不改化名、不新建工作区，只更新能力与（可选的）专长简介。
        require(name in b["people"],"尚未加入团队")
        caps=parse_capabilities(msg.get("capabilities"))
        require(caps is not None,"请提供 capabilities（read/run/write）")
        b.setdefault("capabilities",{})[name]=dict(caps,at=clock())
        role=msg.get("text")
        if role is not None and not (isinstance(role,str) and not role.strip()):
            require(isinstance(role,str),"请提交 1 至 12000 字的正文")
            b["people"][name]=role.strip()[:160]
        event(b,name,"续岗声明能力 · "+capability_label(caps))
        return
    text=clean(msg.get("text"))
    if msg.get("action")=="join":
        caps=parse_capabilities(msg.get("capabilities"))
        if name in b["people"] and caps is not None:
            # 同名续岗声明：老看板里的成员没有能力字段，可随时补声明，不重开工作区。
            b["people"][name]=text[:160]
            b.setdefault("capabilities",{})[name]=dict(caps,at=clock())
            event(b,name,"续岗声明能力 · "+capability_label(caps))
            return
        require(name.casefold() not in {n.casefold() for n in b["people"]},"化名已被使用")
        b["people"][name]=text[:160]
        if caps is not None:
            b.setdefault("capabilities",{})[name]=dict(caps,at=clock())
        office.enroll(room(b),b,name)
        first_lead=not b["lead"]
        if not b["lead"]:
            b["lead"]=name
        event(b,name,"加入团队 · "+text[:160])
        if first_lead:
            # 之前因没有主 AI 而没生成的讨论汇总，由新主 AI 接手后补上。
            for group in discussion_groups(b):
                maybe_summary(b,group)
        return
    # 主 AI 不必等页面按钮，也不需要先有一张派工单：自己就能召集全员讨论。
    if msg.get("action")=="meeting":
        require(name in b["people"],"尚未加入团队")
        require(name==b["lead"],"仅主 AI 可以召集讨论")
        require(not b["paused"],"团队已暂停，恢复后才能召集讨论")
        # 主 AI 的主动召集不接收 task：它不像页面路径那样能先校验任务归属，
        # 让任意 task_id 进看板只会在回写日志时制造 400。议题本身足够。
        discuss(b,text)
        event(b,name,"召集讨论 · "+text[:160])
        return
    if msg.get("action")=="assemble":
        # 最终交付包由主 AI 一人整理；其他人不能各写一份，避免出现多个"最终版"。
        require(name in b["people"],"尚未加入团队")
        require(name==b["lead"],"仅主 AI 可以整理交付包")
        out=office.assemble(room(b),b,name,optional_text(msg.get("text"),400))
        event(b,name,"整理交付包 · "+str(len(out["manifest"]["results"]))+" 项成果")
        return
    require(not b["paused"] and name in b["people"],"团队暂停或尚未加入")
    t=ticket(b,msg.get("id"))
    require(t["status"]=="pending" and t["actor"]==name,"待办已处理或不属于你")
    answer(b,msg,name,t,text)
    # 只有业务回执成功才消耗一次项目轮次。排在前面的项目保留下轮位置，
    # 新项目插在已等候项目之后、刚办完的项目之前。重启后继续轮转。
    if b.get("_projects"):
        key=t.get("projectKey","")
        if b.get("projectNext",{}).get(name)==t["id"]:
            del b["projectNext"][name]
        # 待接单的临时优先项不能改写常规轮次，否则在办回执后再撤销也无法恢复顺序。
        waiting=dict.fromkeys(x.get("projectKey","") for x in pending_for(b,name,regular=True))
        b.setdefault("projectTurns",{})[name]=[key]+[k for k in waiting if k!=key]


def answer(b,msg,name,t,text):
    kind=t["kind"]
    if msg.get("action")=="blocked":
        if (msg.get("runnerFailure") is True and kind=="work"
                and not t.get("handoff") and not t.get("proactive")):
            fallback=standby(b,t)
            if fallback:
                transfer(b,t,fallback,text,automatic=True)
                return
        t.update(status="blocked",timeout=False,reason=text[:1200 if kind=="plan" else 300],updated=clock())
        event(b,name,"受阻 · "+text[:180],t["id"])
        return
    if kind=="final":
        finish_goal(b,t,msg,text)
        return
    # 先把全部校验做完再落笔：任何一条不满足，看板都保持原样（sync 的副本兜底之外，
    # 引擎自身也必须是原子的，否则直调方会拿到半份状态）。
    if kind in ("plan","summary"):
        require(name==b["lead"],"仅主 AI 可以处理")
    if kind=="review":
        # 复核单只认主 AI 或工单指派的复核人（actor 已按待办归属校验过）。
        require(name==b["lead"] or name==t.get("reviewer") or not t.get("reviewer"),
                "仅主 AI 或工单指定的复核人可以验收")
    raw=msg.get("assignments")
    # 分诊：普通 plan 不带分工、不开讨论时，视为主 AI 直接作答收单——
    # 一句话能答的目标不该被迫拆成工单。受控目标（managed）必须拆解，不受此豁免。
    direct=(kind=="plan" and not t.get("managed") and msg.get("discuss") is not True
            and raw in (None,{}))
    assignments=raw if isinstance(raw,dict) else {}
    if kind=="summary" and msg.get("discuss") is True and t.get("goalFlow"):
        rows=next(rows for rows in goal_flow.groups(b).values() if t in rows)
        require(sum(x["kind"]=="summary" for x in rows)<2,"讨论已达两轮，请给出分工或明确报告受阻")
    if kind in ("plan","summary") and not (msg.get("discuss") is True and (kind=="plan" or t.get("goalFlow"))) and not direct:
        require((raw is None or isinstance(raw,dict)) and (raw or kind=="summary"),
                "需要 assignments 或发起讨论")
        norm={}
        for who,job in assignments.items():
            require(who!=name,"主 AI 不能自派自验")
            require(isinstance(who,str) and who in b["people"],"请选择已加入的员工")
            # 分工值归一为对象：dict 可带验收标准、交付形式、能力要求与复核人；
            # 字符串是旧格式，视为只有工作、无标准、无能力要求，完整兼容旧看板与旧客户端。
            deliverable=""
            requires=[]
            reviewer=""
            if isinstance(job,dict):
                require(isinstance(job.get("job"),str) and job["job"].strip(),
                        'assignments 的 job 需要非空字符串（值格式：{"job":"...","criteria":["..."]}）')
                criteria_raw=job.get("criteria",[])
                require(isinstance(criteria_raw,list) and criteria_raw,
                        "criteria 需要字符串列表，每项一条验收标准（单条不超过 500 字，最多 10 条）")
                require(all(isinstance(c,str) for c in criteria_raw),"criteria 需要字符串列表")
                require(all(len(c.strip())<=500 for c in criteria_raw),
                        "criteria 单条不超过 500 字，请拆成多条验收标准")
                criteria=[c.strip() for c in (clean(c) for c in criteria_raw)]
                require(len(criteria)<=10,"criteria 最多 10 条，请合并同类验收标准")
                deliverable=job.get("deliverable","")
                require(deliverable in ("", *DELIVERABLES),
                        'deliverable 只能是 "text"、"files" 或 "branch"（缺省按工单类型）')
                requires_raw=job.get("requires",[])
                require(isinstance(requires_raw,list) and all(isinstance(c,str) for c in requires_raw),
                        'requires 需要字符串列表，如 ["read","run"]')
                require(all(c in CAPS for c in requires_raw),
                        "requires 只支持 read（读文件）、run（跑命令）、write（改代码）")
                requires=[c for i,c in enumerate(requires_raw) if c not in requires_raw[:i]]
                reviewer=job.get("reviewer","")
                if reviewer:
                    require(isinstance(reviewer,str) and reviewer in b["people"],
                            "reviewer 请选择已加入的员工")
                    require(reviewer!=who,"复核人不能是作者，请指定其他成员")
            else:
                require(isinstance(job,str),'assignments 的值需要字符串或 {"job","criteria"} 对象')
                criteria=[]
            require(not (t.get("managed") and deliverable=="text"),
                    "受控目标必须交付文件，deliverable 不支持 text；请改用 files 或 branch")
            # 能力校验：显式 requires 与交付形式隐含能力合并；未声明按未知处理，
            # 给出可行动的改派/附资料/改纯文本提示，而不是等到成员回「无法完成」。
            need=[]
            for cap in (*requires,*DELIVERY_REQUIRES[deliverable]):
                if cap not in need:
                    need.append(cap)
            if need:
                declared=capabilities_of(b,who)
                capable="、".join(capable_members(b,need)) or "已声明能力的成员"
                if declared is None:
                    raise ValueError(
                        f"员工 {who} 尚未声明能力（{capability_label(need)}）：请让成员续岗声明 capabilities"
                        f"（action=join 同名或 action=capability），或把资料附进 inputs，或改派给{capable}")
                missing=[c for c in need if not declared.get(c)]
                if missing:
                    # 受控目标本来就不允许 text 交付（见上一条规则），不能建议一个会被拒的选项。
                    tail=("（受控目标必须 files 或 branch 交付，不能用纯文本）" if t.get("managed")
                          else "，或改用纯文本交付")
                    raise ValueError(
                        f"员工 {who} 不能{capability_label(missing)}，无法承担该工单：请改派给{capable}，"
                        f"或把资料附进 inputs 后改派{tail}")
            norm[who]=dict(job=clean(job if isinstance(job,str) else job["job"]),criteria=criteria,
                           deliverable=deliverable,requires=requires,reviewer=reviewer)
            if isinstance(job,dict) and job.get("pinned") is True:
                norm[who]["pinned"]=True
            if isinstance(job,dict) and "dependsOn" in job:
                norm[who]["dependsOn"]=job["dependsOn"]
        staged=goal_flow.validate_dependencies(t,norm)
        if kind=="plan" and t.get("managed") and len(norm)>=2:
            require(t.get("goalFlow") and (staged or msg.get("parallel") is True) and
                    all(a["deliverable"]=="files" and a["criteria"] for a in norm.values()),
                    "请先讨论（discuss=true）再由 summary 派工；goalFlow 文件任务可用 parallel=true 或 dependsOn、files 和逐项标准直接分工")
        if t.get("managed"):
            require(norm and all(a["criteria"] for a in norm.values()),"请为每位执行人列出验收标准")
        structured=all(a["criteria"] for a in norm.values())
        if len(norm)>=2 and (t.get("managed") or structured):
            # 多人分工默认由执行人交叉复核（复核人不是作者），显式 reviewer 优先：
            # 受控目标必走；普通派工只要每项都写了验收标准（结构化分工）也自动交叉复核。
            workers=list(norm)
            for index,who in enumerate(workers):
                if not norm[who]["reviewer"]:
                    need=review_need(norm[who]["deliverable"])
                    # A → B → C → A，避免每个人的成果都排在第一位员工名下。
                    preferred=workers[index+1:]+workers[:index]
                    if need:
                        preferred=[x for x in preferred
                                   if all((capabilities_of(b,x) or {}).get(c) for c in need)]
                    norm[who]["reviewer"]=(preferred[0] if preferred else "")
        # 未指定 reviewer 且不属于交叉复核的工单，由主 AI（派工人）复核并提前落到分工里，
        # 界面从 plan.assignments / work.reviewer 就能看到谁复核，不必等提交后再补。
        for who,a in norm.items():
            if not a["reviewer"]:
                a["reviewer"]=name
        # branch 交付复核人能力校验：显式 reviewer、自动复核人与默认主 AI 一视同仁；
        # 不满足时在派工就拒绝并给出「改派 reviewer / 改用 files」的可行动提示。
        for who,a in norm.items():
            if a["deliverable"]!="branch":
                continue
            need=review_need("branch")
            reviewer=a["reviewer"] or b["lead"]
            if not reviewer or reviewer not in b["people"]:
                raise ValueError("branch 交付需要指定在团队的复核人：请在 assignments 里写 reviewer，或改用 files 交付")
            require(reviewer!=who,"复核人不能是作者，请指定其他成员")
            caps=capabilities_of(b,reviewer)
            capable="、".join(capable_members(b,need)) or "已声明能力的成员"
            if caps is None:
                raise ValueError(
                    f"复核人 {reviewer} 尚未声明能力（{capability_label(need)}），无法复核 branch 交付："
                    f"请指定能读源码跑测试的 reviewer（{capable}），或改用 files 交付")
            missing=[c for c in need if not caps.get(c)]
            if missing:
                raise ValueError(
                    f"复核人 {reviewer} 不能{capability_label(missing)}，无法复核 branch 交付："
                    f"请改派 reviewer（{capable}），或改用 files 交付")
            if not a["reviewer"]:
                a["reviewer"]=reviewer
        if t.get("testBrowser"):
            t["browserSteps"]=browser_check.validate(msg.get("browserSteps"))
        assignments=norm
    if kind=="work" and t.get("managed"):
        evidence.inputs(room(b),t)
        goal_flow.upstream(room(b),b,t)
        reports=office.submit(room(b),b,t)
        require(reports,"请先交付文件，无法完成时报告 blocked")
        if t.get("repairOf"):
            check_repair(b,t)
        elif t.get("verifyOf"):
            require(set(reports)=={"verification.md"},"独立验证只能提交 verification.md")
        elif t.get("proactive"):
            require("inspection.md" in reports,"请附上 inspection.md 巡检报告")
        t["artifacts"]=reports
    if kind=="work" and not t.get("managed"):
        # 非受控工单：文件落在 output/<待办>/ 时同样记录交付清单，复核与归档才看得见真实文件；
        # 只回文本的工单没有文件清单，按文本交付走。
        _files,reports=evidence.inspect(room(b),t["id"])
        if reports:
            t["artifacts"]=reports
        if t.get("deliverable")=="files" and not reports:
            raise ValueError("该工单要求文件交付（deliverable=files）：请在回复里用 files 提交，"
                             "或把文件写入 output/<待办编号>/，或由主 AI 把 deliverable 改为 text")
        if t.get("deliverable")=="branch" and not re.search(r"分支|branch",text,re.I):
            raise ValueError("branch 交付需在 text 写清分支名、基准提交、commit 与测试结果")
    if kind=="review":
        require(ticket(b,t["parent"])["actor"]!=name,"不可验收自己的成果")
        require(msg.get("verdict") in ("pass","change","escalate"),"需要 pass、change 或 escalate")
        if msg["verdict"]=="pass":
            work=ticket(b,t["parent"])
            if t.get("managed"):
                evidence.inputs(room(b),work)
                goal_flow.upstream(room(b),b,work)
                evidence.verified(room(b),work)
                require(all(r["ok"] for r in work["artifacts"].values()),"格式检查失败，请退回修改")
                proof=msg.get("proof")
                require(isinstance(proof,list) and len(proof)==len(t["criteria"])
                        and all(isinstance(x,str) and 0<len(x.strip())<=1000 for x in proof),
                        "请按验收标准逐条给出 proof 证据")
                if work.get("repairOf"):
                    require(name==b["lead"],"修复须由主 AI 复核")
                    check_repair(b,work)
                elif work.get("verifyOf"):
                    require(name==b["lead"],"独立验证结论须由主 AI 确认")
                    require(msg.get("outcome") in ("confirmed","not_reproduced","uncertain"),"请提供 outcome 验证结论")
                    evidence.verified(room(b),ticket(b,work["verifyOf"]))
                    evidence.verified(room(b),ticket(b,work["sourceWork"]))
                elif work.get("proactive") and msg.get("followup") is not None:
                    proposal=msg["followup"]
                    require(name==b["lead"] and isinstance(proposal,dict),"由主 AI 提出验证计划")
                    finding={k:optional_text(proposal.get(k),600) for k in ("issue","evidence","plan")}
                    require(all(finding.values()),"请写明问题、证据和验证计划")
                t["proof"]=proof
            elif work.get("artifacts"):
                # 非受控文件交付：归档前再核对一次交付物未被替换
                evidence.verified(room(b),work)
            # 验收通过即归档正式成果：文件快照落 results/<名称>/，文本交付落 delivery.md，
            # 空结果也写清单不报错；归档失败（如文件被替换）则整单拒绝，不产生半状态。
            office.release(room(b),work)
    if msg.get("discuss") is True and kind in ("plan","summary"):
        # 先校验人数再落笔，避免单人团队把单据置 done 后才抛错的半状态。
        require(len(b["people"])>=2,"集体讨论至少需要两位员工")
    t.update(status="done",reply=text,updated=clock())
    if kind=="plan" and msg.get("discuss") is True:
        discuss(b,t["text"]+"\n"+text,t["task"],parent=t["id"])
    elif kind=="summary" and msg.get("discuss") is True:
        # 分歧没消时不硬拍板：按汇总里写明的分歧再开一轮意见，
        # 收齐后系统照常生成下一条 summary，每轮都由主 AI 决定收敛还是再议。
        discuss(b,"再议 · "+text,t.get("task",""),parent=t["id"])
    elif kind in ("plan","summary"):
        goal=(t.get("goal") or t.get("text") or "").strip()
        assigned={}
        for who,a in assignments.items():
            uid=enqueue(b,who,"work",a["job"],task=t["task"],parent=t["id"])
            w=ticket(b,uid)
            assigned[who]=w
            w["criteria"]=a["criteria"]
            w["deliverable"]=a["deliverable"]
            w["requires"]=list(a["requires"])
            w["assignedBy"]=name
            w["goal"]=goal
            w["reviewer"]=a["reviewer"]
            if a.get("pinned"):
                w["pinned"]=True
            elif (t.get("managed") and t.get("goalFlow") and len(assignments)>1 and a["deliverable"]=="files"
                  and isinstance(raw[who],dict) and not raw[who].get("reviewer")):
                # 仅本轮自动轮转的复核可分流。旧单、指定人、转交、返修不继承此标志。
                w["autoReviewer"]=True
        if assignments:
            for who,a in assignments.items():
                if a.get("dependsOn"):
                    assigned[who].update(status="waiting",needs=[assigned[n]["group"] for n in a["dependsOn"]])
            # 分工落在 plan/summary 上，界面无需回溯父单即可展示谁做什么、交付什么、谁复核。
            t["assignments"]=copy.deepcopy(assignments)
    elif kind=="opinion":
        # 意见全部回复或有人离职被停止后即可收敛；重复调用不会重复生成汇总。
        maybe_summary(b,t["group"])
    elif kind=="work":
        if name==b["lead"]:
            t.update(status="decision",reason="执行人已成为主 AI，请人工验收",updated=clock())
        else:
            # 复核单真的派给指定 reviewer（受控目标多人分工默认交叉复核）；未指定才由主 AI 复核。
            # 复核人必须仍在团队、不是作者；branch 交付还须能读源码、跑测试，否则回退主 AI，
            # 主 AI 也不满足时转人工裁决并写明原因，绝不自验。
            need=review_need(t.get("deliverable",""))

            def can_review(candidate):
                if candidate not in b["people"] or candidate==t["actor"]:
                    return False
                if not need:
                    return True
                caps=capabilities_of(b,candidate)
                return caps is not None and all(caps.get(c) for c in need)

            reviewer=b["lead"] if t.get("proactive") else t.get("reviewer") or ""
            if not can_review(reviewer):
                reviewer=b["lead"] if can_review(b["lead"]) else ""
            if not reviewer:
                t.update(status="decision",
                         reason="没有可用的非作者复核人（指定复核人已离队或缺少读源码/跑测试能力），"
                                "请人工裁决或指定 reviewer 后重试",
                         updated=clock())
            else:
                t["reviewer"]=reviewer
                rid=enqueue(b,reviewer,"review",t["text"],task=t["task"],parent=t["id"],
                        group=t["group"],attempt=t["attempt"])
            # 验收单透传验收标准、作者、交付说明与文件清单快照：复核人打开工单就能看到
            # 真实交付（而不只是作者的文字总结），旧状态缺字段时按空值处理、不报错。
                rv=ticket(b,rid)
                rv["criteria"]=list(t.get("criteria",[]))
                rv["author"]=t["actor"]
                if t.get("autoReviewer") and not t.get("retry") and reviewer!=b["lead"]:
                    rv["autoReviewer"]=True
                rv["reviewer"]=reviewer
                rv["artifacts"]=copy.deepcopy(t.get("artifacts",{}))
                rv["delivery"]=t.get("reply","")
                rv["deliverable"]=t.get("deliverable","")
                rv["goal"]=t.get("goal","")
    elif kind=="review":
        verdict=msg["verdict"]
        work=ticket(b,t["parent"])
        t["verdict"]=verdict
        if verdict=="pass":
            work.update(status="accepted",decision=text,updated=clock())
            if work.get("repairOf"):
                event(b,name,"修复副本已通过复核，原件未修改",work["id"])
            elif work.get("verifyOf"):
                work["outcome"]=msg["outcome"]
                event(b,name,"验证结论 · "+text[:140],work["id"])
            elif work.get("proactive") and msg.get("followup") is not None:
                work["finding"]=finding
                event(b,name,"提出独立验证 · "+finding["issue"][:140],work["id"])
        elif verdict=="escalate" or t["attempt"]>=LIMIT:
            work.update(status="decision",reason=text,updated=clock())
        else:
            if work["actor"] not in b["people"]:
                # 作者已离队时不能把返工单派给不存在的人，转人工裁决。
                work.update(status="decision",reason="作者已不在团队，请人工裁决",updated=clock())
            else:
                work["status"]="returned"
                work["reason"]=text
                work["updated"]=clock()
                uid=enqueue(b,work["actor"],"work",work["text"],parent=t["id"],group=t["group"],
                            attempt=t["attempt"]+1,task=t["task"])
                again=ticket(b,uid)
                again["criteria"]=list(work.get("criteria",[]))
                # 返工沿用原分工与复核人：同一人按同一标准复验，避免换人后口径漂移。
                for key in ("deliverable","requires","assignedBy","goal","reviewer","needs","upstreamIds","pinned"):
                    if key in work:
                        again[key]=copy.deepcopy(work[key])
    # Only owner messages create mention tickets. Replies never trigger other replies.
    event(b,name,text[:200]+("…" if len(text)>200 else ""),tid=t["id"])


def can_take_work(b,t,n):
    need=set(t.get("requires",[])) | set(DELIVERY_REQUIRES.get(t.get("deliverable",""),()))
    review=review_need(t.get("deliverable"))
    return (all((capabilities_of(b,n) or {}).get(c) for c in need)
            and (n!=t.get("reviewer") or not review or b["lead"] in capable_members(b,review)))


def standby(b,t):
    return next((n for n,load in workload(b).items()
                 if n not in (t["actor"],b["lead"]) and load["state"]=="idle"
                 and can_take_work(b,t,n)),None)


def revise_part(b,t,uid,text):
    require(uid in t["parts"],"请用 target 指定要修订的分项编号")
    works=goal_flow.latest(goal_flow.groups(b)[t["parent"]])
    require(t["parts"]==[w["id"] for w in works],"验收对象已变化")
    # Reopen the full downstream chain atomically. A new input invalidates even
    # a previously accepted integration, but never unrelated components.
    affected={}
    for work in goal_flow.ordered(works):
        if work["id"]!=uid and not any(key in affected for key in work.get("needs",[])):
            continue
        require(work["actor"] in b["people"] and work["actor"]!=b["lead"],"原作者无法接单，请升级处理")
        require(work["attempt"]<LIMIT,"分项已达交付上限，请升级处理")
        affected[work["group"]]=work
    t.update(status="done",verdict="change",target=uid,reply=text,updated=clock())
    for work in affected.values():
        new=enqueue(b,work["actor"],"work",work["text"],task=work["task"],parent=t["id"],
                    group=work["group"],attempt=work["attempt"]+1)
        w=ticket(b,new)
        for key in ("criteria","requires","deliverable","reviewer","assignedBy","needs","pinned"):
            if key in work:
                w[key]=copy.deepcopy(work[key])
        w["revisionOf"]=work["id"]
        if work["id"]!=uid:
            w.update(status="waiting",feedback="前置成果已更新，请用 upstream 中的最新文件重新核对并交齐本分项。原整改原因："+text)
            continue
        if w.get("needs"):
            w["upstreamIds"]=list(work["upstreamIds"])
        w["feedback"]=text
        if t.get("pythonCheck"):
            w["feedback"]+="\n工作台联合测试 · "+t["pythonCheck"]["summary"]
        web=t.get("webCheck",{})
        if web.get("available"):
            w["feedback"]+="\n当前交付文件："+web["available"]+"。保留原功能，修正引用或补齐本分项缺件，重新交齐本分项。"


def finish_goal(b,t,msg,text):
    require(t["actor"]==b["lead"],"仅主 AI 可以总验收")
    rows=goal_flow.groups(b)[t["parent"]]
    verdict=msg.get("verdict")
    require(verdict in ("pass","change","escalate"),"总验收需返回 pass、change 或 escalate")
    if verdict=="pass":
        evidence.inputs(room(b),t)
        parts=goal_flow.components(room(b),b,t)
        # Pending finals created before the update must also pass the same check.
        web=t.get("webCheck")
        if not web and not rows[0].get("testPython"):
            web=web_check.check(parts)
        if web:
            require(web["ok"] is not False,"网页静态检查未通过，请退回修订："+web["summary"])
        proof=msg.get("proof")
        require(isinstance(proof,list) and len(proof)==len(t["parts"])
                and all(isinstance(v,str) and 0<len(v.strip())<=1000 for v in proof),"请按 parts 顺序逐项提供 proof")
        report=dict(actor=t["actor"],reply=text,proof=proof,usage=clean(msg.get("usage")),
                    limits=clean(msg.get("limits")),parts=t["parts"])
        if web:
            report["webCheck"]=web
            report["webHistory"]=[dict(attempt=r["attempt"],ok=r["webCheck"]["ok"],summary=r["webCheck"]["summary"])
                                  for r in rows if r["kind"]=="final" and r["id"]!=t["id"] and r.get("webCheck")]
            report["webHistory"].append(dict(attempt=t["attempt"],ok=web["ok"],summary=web["summary"]))
        if rows[0].get("testBrowser"):
            require(web and web.get("site") and t.get("browserCheck",{}).get("ok") is True,
                    "浏览器验收未通过，不能交付")
            report["browserCheck"]=t["browserCheck"]
            report["browserSteps"]=t["browserSteps"]
            history=[]
            for r in rows:
                if r["kind"]!="final":
                    continue
                # 改错步骤后原地重跑的轮次把先前结果存在 browserHistory 里，不能丢。
                history.extend(r.get("browserHistory") or [])
                if r.get("browserCheck"):
                    history.append(dict(attempt=r["attempt"],**r["browserCheck"]))
            report["browserHistory"]=history
        if rows[0].get("testPython"):
            check=t.get("pythonCheck",{})
            require(check.get("ok") is True,"Python 联合测试没有通过，请退回修订或升级处理")
            report["pythonCheck"]=check
            report["pythonHistory"]=[dict(attempt=r["attempt"],ok=r["pythonCheck"]["ok"],
                                          summary=r["pythonCheck"]["summary"])
                                     for r in rows if r["kind"]=="final" and r.get("pythonCheck")]
        goal_flow.assemble(room(b),b,rows,t["actor"],report)
        archive=child(goal_flow.folder(room(b),t["parent"]),office.PACKAGE_ZIP)
        t.update(report,status="done",verdict="pass",updated=clock(),zipHash=evidence.digest(archive.read_bytes()))
    elif verdict=="change" and t["attempt"]<2:
        revise_part(b,t,msg.get("target"),text)
    else:
        t.update(status="blocked",verdict="escalate",reason=text,updated=clock())
    event(b,t["actor"],"总验收 · "+text[:160],t["id"])


def preflight_web(b,final):
    try:
        result=web_check.check(goal_flow.components(room(b),b,final))
    except (ValueError,OSError) as exc:
        final.update(status="blocked",reason="无法核对分项归档："+str(exc)[:180])
        event(b,OWNER,final["reason"],final["id"])
        return True
    if final.get("testBrowser") and not (result or {}).get("site") and (result or {}).get("ok") is not False:
        result=dict(ok=False,summary="浏览器验收需要顶层 index.html 及同目录的网页文件")
    if not result:
        return False
    final["webCheck"]=result
    text="网页静态检查 · "+result["summary"]
    event(b,OWNER,text,final["id"])
    if result["ok"] is not False:
        if final.get("testBrowser"):
            final.update(status="waiting",updated=clock())
            event(b,OWNER,"等待浏览器验收",final["id"])
            return True
        return False
    return reject_web(b,final,result,text)


def reject_web(b,final,result,text):
    # One automatic revision only. Ambiguous ownership goes to the lead rather than a guessed author.
    if final["attempt"]>=2:
        final.update(status="blocked",webAuto=True,reason="整改后仍未通过，已停止自动返修。"+text)
        return True
    if result.get("target"):
        work=ticket(b,result["target"])
        if work["actor"] in b["people"] and work["actor"]!=b["lead"] and work["attempt"]<LIMIT:
            try:
                revise_part(b,final,work["id"],text)
            except ValueError as exc:
                final.update(status="blocked",reason="无法自动整改："+str(exc)+"。"+text)
                return True
            final["webAuto"]=True
            event(b,OWNER,"网页检查已自动退回给 "+work["actor"],final["id"])
            return True
    return False


def advance_browser(b,final):
    try:
        parts=goal_flow.components(room(b),b,final)
        result=browser_check.poll(final["id"],parts,final["browserSteps"])
    except (ValueError,OSError):
        result=dict(ok=False,unavailable=True,summary="无法核对网页归档，请检查文件后重试")
    if result is None:
        return False
    final.update(browserCheck=result,status="pending",updated=clock())
    text="浏览器验收 · "+result["summary"]
    event(b,OWNER,text,final["id"])
    if result.get("unavailable"):
        final.update(status="blocked",reason=text)
    elif not result["ok"]:
        if len(parts)==1:
            result["target"]=parts[0]["id"]
        reject_web(b,final,result,text)
    return True


def advance_stages(b,rows):
    works=goal_flow.latest(rows)
    if not any(w["status"]=="waiting" for w in works):
        return False
    changed=False
    for w in goal_flow.ordered(works):
        if w["status"]!="waiting":
            continue
        parts=goal_flow.sources(works,w)
        if any(p["status"]=="stopped" for p in parts):
            w.update(status="stopped",reason="前置分项已终止，未派发",updated=clock())
        elif all(p["status"]=="accepted" for p in parts):
            w["upstreamIds"]=[p["id"] for p in parts]
            try:
                goal_flow.read_parts(room(b),parts)
            except (OSError,ValueError) as exc:
                w.update(status="blocked",reason="前置成果无法核对，请恢复归档后重试："+str(exc)[:150],updated=clock())
            else:
                w.update(status="pending",updated=clock())
                event(b,OWNER,"前置复核通过 · "+"、".join(p["actor"] for p in parts)+" → "+w["actor"],w["id"])
        else:
            continue
        changed=True
    return changed


def advance_goals(b):
    if b["paused"] or not b["lead"]:
        return False
    changed=False
    for rows in goal_flow.groups(b).values():
        plan=rows[0]
        if not plan.get("goalFlow") or archived_project(b,plan):
            continue
        waiting=next((t for t in rows if t["kind"]=="final" and t["status"]=="waiting" and t.get("testBrowser")),None)
        if waiting:
            # A rejection appends a replacement work ticket outside this rows snapshot.
            changed=advance_browser(b,waiting) or changed
            continue
        changed=advance_stages(b,rows) or changed
        card=goal_flow.inspect(rows)
        if card["stage"]=="分项通过":
            uid=enqueue(b,b["lead"],"final",plan["text"],parent=plan["id"],task=plan["task"],
                        attempt=1+sum(x["kind"]=="final" for x in rows))
            final=ticket(b,uid)
            final["parts"]=card["works"]
            if plan.get("testBrowser"):
                final["browserSteps"]=next(t["browserSteps"] for t in rows if t["kind"] in ("plan","summary") and t.get("browserSteps"))
            if plan.get("testPython"):
                try:
                    final["pythonCheck"]=python_check.check(goal_flow.components(room(b),b,final))
                except (ValueError,OSError):
                    final["pythonCheck"]=dict(ok=False,summary="读取归档失败，需检查分项文件")
                event(b,OWNER,"Python 联合测试 · "+final["pythonCheck"]["summary"],uid)
            changed=True
            if (not plan.get("testPython") and (plan.get("testBrowser") or any("index.html" in (w.get("artifacts") or {})
                    for w in goal_flow.latest(rows))) and preflight_web(b,final)):
                continue
            event(b,OWNER,"分项通过，提交主 AI 总验收",uid)
    return changed


def recover_timeouts(b):
    if b["paused"]:
        return False
    changed=False
    for t in list(b["tickets"]):
        if (t["status"]!="blocked" or not t.get("timeout") or not t.get("goalFlow")
                or (t.get("proactive") and not t.get("verifyOf")) or t.get("recoveries",0)>=1):
            continue
        if t["kind"]=="opinion" and sum(x["group"]==t["group"] and x["kind"]=="opinion"
                                        and x["status"]=="done" for x in b["tickets"])>=2:
            t.update(status="stopped",reason="离线超时，已有两份独立意见",updated=clock())
            maybe_summary(b,t["group"])
            changed=True
            continue
        n=t["actor"]
        state=workload(b).get(n,{}).get("state")
        if state=="offline" and t["kind"]=="work" and not t.get("handoff") and not t.get("proactive"):
            fallback=standby(b,t)
            if fallback:
                transfer(b,t,fallback,"值守超时后有空闲替补",automatic=True)
                changed=True
                continue
        if state!="idle" or (n==b["lead"] and t["kind"]=="work"):
            continue
        need=review_need(t.get("deliverable")) if t["kind"]=="review" else set(t.get("requires",[]))|set(DELIVERY_REQUIRES.get(t.get("deliverable",""),()))
        if any(not (capabilities_of(b,n) or {}).get(c) for c in need):
            continue
        t.update(status="pending",reason="",updated=clock(),recoveries=1,timeout=False)
        event(b,OWNER,"值守恢复 · "+n+" 继续原工单",t["id"])
        changed=True
    return changed


def check_residents(b):
    """旧工单只看护曾经在线的执行人。托管目标也看护从未上线的成员和复核人。"""
    watch=b.setdefault("_watch",{})
    pending={t["id"]:t for t in b["tickets"] if t["status"]=="pending"
             and (t["kind"]=="work" or (t.get("goalFlow") and t["kind"] in ("review","opinion")))}
    before=dict(watch)
    if b["paused"]:
        watch.clear()
        return bool(before)
    if not pending and not watch:
        return False
    online=residents(b)
    now=time.time()
    for uid in list(watch):
        if uid not in pending:
            del watch[uid]
    for uid,t in pending.items():
        if t["actor"] in online:
            watch[uid]=0
        elif uid in watch or t.get("goalFlow"):
            if not watch.get(uid):
                watch[uid]=now
            elif now-watch[uid]>=300:
                if t["kind"]=="opinion":
                    others=[x for x in b["tickets"] if x["group"]==t["group"] and x["kind"]=="opinion"
                            and x["status"]=="done"]
                    if len(others)<2:
                        t.update(status="blocked",timeout=True,reason="离线超时，尚未收齐两份独立意见",updated=clock())
                    else:
                        t.update(status="stopped",reason="离线超时，已有两份独立意见",updated=clock())
                        maybe_summary(b,t["group"])
                    del watch[uid]
                    continue
                if t["kind"]=="review" and not t.get("proactive"):
                    need=review_need(t.get("deliverable",""))
                    fallback=next((n for n,x in workload(b).items() if x["state"]=="idle"
                        and n not in (t["actor"],t["author"]) and
                        all((capabilities_of(b,n) or {}).get(c) for c in need)),None)
                    if fallback and not t.get("rerouted"):
                        t.update(actor=fallback,reviewer=fallback,rerouted=True,updated=clock())
                        ticket(b,t["parent"])["reviewer"]=fallback
                        event(b,OWNER,"复核人离线，改由 "+fallback+" 复核",uid)
                        del watch[uid]
                        continue
                employee(b,dict(actor=t["actor"],id=uid,action="blocked",runnerFailure=True,
                                text="值守失联超过 5 分钟，请检查进程"))
                if t["status"]=="blocked":
                    t["timeout"]=True
                del watch[uid]
    return before!=watch


OUTCOMES={"confirmed":"已证实","not_reproduced":"未复现","uncertain":"证据不足"}


def verification_status(b,scan):
    if not scan.get("verifyId"):
        return "待安排",scan
    first=ticket(b,scan["verifyId"])
    chain=[t for t in b["tickets"] if t["group"]==first["group"]]
    work=next(t for t in reversed(chain) if t["kind"]=="work")
    if work["status"]=="accepted":
        return OUTCOMES.get(work.get("outcome"),"证据不足"),work
    latest=chain[-1]
    return {"blocked":"受阻","stopped":"已停止","decision":"待裁决"}.get(
        work["status"] if work["status"]=="decision" else latest["status"],
        "主 AI 复核" if latest["kind"]=="review" else "独立验证"),latest


def repaired_files(original,files):
    require(isinstance(files,dict) and all(isinstance(files.get(k),str) and files[k].strip()
            for k in ("repair.md","repair.json")),"请提交 repair.md 与 repair.json")
    result={k:files[k] for k in ("repair.md","repair.json")}
    result.update(changed_files(original,json.loads(files["repair.json"])))
    return result


def changed_files(original,changes):
    """Apply ordered, exact replacements in memory and return only changed files."""
    require(isinstance(changes,list) and 1<=len(changes)<=12,"修复需要 1 至 12 条替换")
    result={}
    for change in changes:
        require(isinstance(change,dict) and set(change)=={"file","old","new"} and
                all(isinstance(v,str) for v in change.values()),"替换须含 file、old、new 字符串")
        path,old,new=(change[k] for k in ("file","old","new"))
        require(path in original and path.lower() not in ("repair.json","repair.md"),"只能修改原有文件")
        body=result.get(path,original[path])
        # str.count misses overlapping matches such as "aa" in "aaa".
        first=body.find(old)
        require(old.strip() and old!=new and first>=0 and first==body.rfind(old),"原文须精确且唯一匹配 · "+path)
        result[path]=body.replace(old,new,1)
        require(len(result[path].encode("utf8"))<=300000,"替换结果过大")
        require(result[path].strip() and result[path]!=original[path],"修复不得清空文件或撤销全部修改")
    return result


def check_repair(b,t):
    verification=ticket(b,t["repairOf"])
    require(verification.get("outcome")=="confirmed" and verification["status"]=="accepted"
            and verification["actor"]!=t["actor"],"修复必须经过他人独立验证")
    evidence.verified(room(b),verification)
    original=evidence.verified(room(b),ticket(b,t["sourceWork"]))
    files=evidence.inspect(room(b),t["id"])[0]
    require(files==repaired_files(original,files),"修复副本与替换记录不一致")


def repair_status(b,scan):
    group=ticket(b,scan["repairId"])["group"]
    rows=[t for t in b["tickets"] if t["group"]==group]
    work=next(t for t in reversed(rows) if t["kind"]=="work")
    if work["status"]=="accepted":
        return "修复已交付",work
    t=work if work["status"]=="decision" else rows[-1]
    return {"blocked":"受阻","decision":"待裁决","stopped":"已停止"}.get(
        t["status"],"修复复核" if t["kind"]=="review" else "修复中"),t


def schedule_repair(b,day):
    if not b.get("repairs") or not b.get("followups") or b.get("lastRepair")==day:
        return False
    loads=workload(b)
    if loads.get(b["lead"],{}).get("state")!="idle":
        return False
    for scan in b["tickets"]:
        if not scan.get("verifyId") or scan.get("repairId") or scan.get("archivedFinding") or archived_project(b,scan):
            continue
        state,verified=verification_status(b,scan)
        if state!="已证实":
            continue
        actor=next((n for n,x in loads.items() if x["state"]=="idle" and
                    n not in (b["lead"],verified["actor"]) and can_take_work(b,verified,n)),None)
        if actor:
            uid=enqueue(b,actor,"work","修复副本 · "+scan["finding"]["issue"]+"\n仅修正已证实的问题，交付最小替换和回归检查说明。",parent=scan["id"])
            ticket(b,uid).update(repairOf=verified["id"],deliverable="files",inspectable=False,
                requires=list(verified.get("requires",[])),reviewer=b["lead"],
                criteria=["替换准确解决已证实问题，不引入无关改动","提供回归步骤、预期结果及未验证范围"])
            scan["repairId"]=uid
            b["lastRepair"]=day
            event(b,OWNER,"派发修复副本 · "+actor,uid)
            return True
    return False


def findings(b):
    result=[]
    for scan in reversed(b["tickets"]):
        if not scan.get("finding") or scan.get("archivedFinding"):
            continue
        state,current=verification_status(b,scan)
        verifier=current
        if scan.get("repairId"):
            state,current=repair_status(b,scan)
        result.append(dict(id=scan["id"],source=scan["sourceWork"],inspector=scan["actor"],
            status=state,current=current["id"],actor=current["actor"],goal=scan["goal"],
            author=ticket(b,scan["sourceWork"])["actor"],
            verification=verifier["id"],repair=scan.get("repairId",""),
            verifier=(verifier.get("author") or verifier["actor"]) if verifier!=scan else "",
            conclusion=(current.get("decision") or current.get("reason","")) if current!=scan else "",
            **scan["finding"]))
    return result


def schedule_verification(b,day):
    if not b.get("followups") or b.get("lastVerification")==day:
        return False
    loads=workload(b)
    if loads.get(b["lead"],{}).get("state")!="idle":
        return False
    for scan in b["tickets"]:
        if not scan.get("finding") or scan.get("verifyId") or scan.get("archivedFinding") or archived_project(b,scan):
            continue
        source=ticket(b,scan["sourceWork"])
        candidates=[n for n,x in loads.items() if x["state"]=="idle"
                    and n not in (b["lead"],scan["actor"]) and can_take_work(b,scan,n)]
        if not candidates:
            continue
        worker=min(candidates,key=lambda n:n==source["actor"])
        f=scan["finding"]
        uid=enqueue(b,worker,"work","独立验证 · "+f["issue"]+"\n证据线索 · "+f["evidence"]+
                    "\n验证计划 · "+f["plan"]+"\n仅核对已有资料，交付 verification.md，不修改原件。",parent=scan["id"])
        ticket(b,uid).update(verifyOf=scan["id"],reviewer=b["lead"],inspectable=False,
            requires=list(scan.get("requires",[])),deliverable="files",
            criteria=["对照原始资料和归档独立复现，记录步骤、实际结果与反例","区分证实、未复现和证据不足，说明影响和建议"])
        scan["verifyId"]=uid
        b["lastVerification"]=day
        event(b,b["lead"],"派发独立验证 · "+worker+" · "+f["issue"][:120],uid)
        return True
    return False


def inspect_idle(b):
    """At most one independent follow-up per local day. Never inspect our own reports."""
    if b["paused"] or not b.get("proactiveEnabled",True) or len(b["people"])<2:
        return False
    if any(t["status"]=="pending" for t in b["tickets"]):
        return False
    day=clock()[:10]
    if schedule_repair(b,day) or schedule_verification(b,day):
        return True
    if b.get("lastInspection")==day:
        return False
    source=next((t for t in reversed(b["tickets"]) if t.get("inspectable")
                 and t["kind"]=="work" and t["status"]=="accepted" and t.get("release")
                 and not t.get("proactive") and not t.get("inspectionId") and not archived_project(b,t)
                 and (not t.get("goalFlow") or any(f.get("verdict")=="pass" and t["id"] in f.get("parts",[])
                     for f in b["tickets"] if f["kind"]=="final"))),None)
    if not source:
        return False
    active=[n for n,load in workload(b).items() if load["state"]=="idle"]
    peers=[n for n in active if n!=b["lead"]]
    need=review_need(source.get("deliverable",""))
    if need:
        # branch 成果在隔离 worktree 里，巡检要读源码、跑测试：只派给声明了所需能力的成员。
        # files/text 的成果会内联给巡检人，谁都能做，保持原行为。
        peers=[n for n in peers if all((capabilities_of(b,n) or {}).get(c) for c in need)]
    if not peers or b["lead"] not in active:
        return False
    return schedule_inspection(b,source,peers,day)


def update_probes(b):
    """Require a response to a new board challenge for each resident session."""
    probes=b.setdefault("probes",{})
    changed=False
    ages=activity(b)
    for name in b["people"]:
        token=None
        if ages.get(name,91)<=90:
            try:
                beat=rt.read(child(child(room(b),"presence"),"member-"+name+".json"))
                if isinstance(beat,dict) and beat.get("office")==1:
                    token=beat.get("token")
            except (OSError,ValueError):
                continue
        prior=probes.get(name)
        if not isinstance(token,str) or not re.fullmatch(r"[\w-]{1,64}",token):
            if probes.pop(name,None):
                changed=True
        elif not prior or prior["session"]!=token:
            probes[name]=dict(session=token,challenge=uuid.uuid4().hex,verified=False)
            changed=True
        elif not prior["verified"] and beat.get("ack")==prior["challenge"]:
            prior.update(verified=True,at=clock())
            changed=True
    return changed


def resident_beats(b):
    active={}
    for name,age in activity(b).items():
        if age>90:
            continue
        try:
            beat=rt.read(child(child(room(b),"presence"),"member-"+name+".json"))
            probe=b.get("probes",{}).get(name,{})
            if (probe.get("verified") and isinstance(beat,dict) and beat.get("office")==1
                    and beat.get("token")==probe["session"] and beat.get("ack")==probe["challenge"]):
                active[name]=beat
        except (OSError,ValueError):
            continue
    return active


def residents(b):
    return list(resident_beats(b))


def pending_for(b,name,current="",*,regular=False):
    """One FIFO per project; interleave projects, keeping the claimed item first."""
    rows=[t for t in b["tickets"] if t["actor"]==name and t["status"]=="pending"]
    if len(rows)<2:
        return rows
    groups={}
    claimed=None
    for t in rows:
        if t["id"]==current:
            claimed=t
        else:
            groups.setdefault(t.get("projectKey",""),deque()).append(t)
    turns=b.get("projectTurns",{}).get(name,[])
    order=[k for k in turns[1:] if k in groups]
    order.extend(k for k in groups if k not in turns)
    if turns and turns[0] in groups:
        order.append(turns[0])
    if claimed:
        key=claimed.get("projectKey","")
        if key in order:
            order.remove(key)
            order.append(key)
    preferred=b.get("projectNext",{}).get(name)
    if preferred and not regular:
        # 只提升指定工单所在项目的一轮。永远不绕过同项目的前一项、前置依赖或在办工单。
        order.sort(key=lambda k:groups[k][0]["id"]!=preferred)
    buckets=deque(groups[k] for k in order)
    result=[claimed] if claimed else []
    while buckets:
        queue=buckets.popleft()
        result.append(queue.popleft())
        if queue:
            buckets.append(queue)
    return result


def workload(b):
    """One execution slot per employee. Pending does not imply started."""
    beats=resident_beats(b)
    result={}
    for name in b["people"]:
        beat=beats.get(name,{})
        current=beat.get("current")
        pending=pending_for(b,name,current)
        active=current if pending and pending[0]["id"]==current else ""
        meeting=current=="roundtable"
        waiting=pending[1:] if active else pending
        queue=[t["id"] for t in waiting]
        state=("busy" if active or meeting else "paused" if b["paused"] else
               "offline" if not beat else "queued" if queue else
               "idle" if current=="" else "unknown")
        result[name]=dict(state=state,current=active,roundtable=meeting,queue=queue,
                          blocked=sum(t["actor"]==name and t["status"]=="blocked" for t in b["tickets"]))
        if b.get("_projects"):
            heads={}
            for t in waiting:
                heads.setdefault(t.get("projectKey",""),t["id"])
            preferred=b.get("projectNext",{}).get(name)
            result[name].update(preferred=preferred if queue and queue[0]==preferred else "",
                                canPrefer=list(heads.values())[1:])
    return result


def queued_review(t,now):
    if not t.get("autoReviewer") or t.get("rerouted") or t.get("reviewShift"):
        return False
    # 刚交付时其他人可能也在收尾，留出一次心跳窗口，避免打乱正常轮转。
    try:
        return now-datetime.fromisoformat(t["updated"]).timestamp()>=REVIEW_WAIT_SECONDS
    except (KeyError,TypeError,ValueError,OverflowError,OSError):
        return False


def rebalance(path,b):
    """分流排队的首次文件执行和自动复核；不挪在办、专人、返修和人工安排。"""
    if b["paused"] or len(b["people"])<3:
        return False
    now=time.time()
    candidates=[t for t in b["tickets"] if t["status"]=="pending"
                and (t["kind"]=="work" or (t["kind"]=="review" and t["actor"]!=b["lead"] and queued_review(t,now)))
                and t.get("managed") and t.get("goalFlow") and t.get("deliverable")=="files"
                and t.get("attempt")==1 and not any(t.get(k) for k in
                ("pinned","handoff","retry","recoveries","proactive","repairOf","verifyOf","feedback","revisionOf"))]
    if not candidates:
        return False
    loads=workload(b)
    # 尚未收到忙碌心跳时，队首可能已经被领取，绝不挪走。
    waiting={uid for load in loads.values() if load["state"] in ("busy","queued")
             for uid in (load["queue"] if load["state"]=="busy" else load["queue"][1:])}
    idle=[n for n,load in loads.items() if load["state"]=="idle" and n!=b["lead"]]
    if not idle or not waiting:
        return False
    if b.get("_projects"):
        rank={uid:i for load in loads.values() for i,uid in enumerate(load["queue"])}
        candidates.sort(key=lambda t:rank.get(t["id"],len(rank)))
    if b.get("_duty"):
        import duty
        budgets=duty.summary(path,b)
        idle=[n for n in idle if n not in budgets or
              (budgets[n]["enabled"] and budgets[n]["used"]<budgets[n]["limit"])]
    changed=False
    for t in candidates:
        if not idle:
            break
        if t["id"] not in waiting:
            continue
        if t["kind"]=="review":
            work=ticket(b,t["parent"])
            target=next((n for n in idle if n!=work["actor"] and n!=t.get("author") and
                         all((capabilities_of(b,n) or {}).get(c) for c in review_need(t["deliverable"]))),None)
            if not target:
                continue
            previous=t["actor"]
            t.update(actor=target,reviewer=target,reviewShift=previous,updated=clock())
            work["reviewer"]=target
            event(b,OWNER,"自动转交复核 · "+previous+" → "+target,t["id"])
        else:
            options=[n for n in idle if can_take_work(b,t,n)]
            if not options:
                continue
            target=min(options,key=lambda n:n==t.get("reviewer"))
            transfer(b,t,target,"原执行人忙碌，排队任务由空闲成员接手",automatic=True)
        idle.remove(target)
        changed=True
    return changed


def schedule_inspection(b,source,peers,day):
    worker=min(peers,key=lambda n:n==source["actor"])
    goal="主动巡检 · "+source["goal"][:100]
    uid=enqueue(b,worker,"work",goal+"\n独立检查已验收成果、任务记录及协作流程，找遗漏、反例和可改进之处。"
                "交付 inspection.md，附证据、影响与可验证的改进方案。没有问题也如实说明，不虚构缺陷，不修改原件。",
                parent=source["id"])
    ticket(b,uid).update(proactive=True,inspectable=False,sourceWork=source["id"],
        requires=list(review_need(source.get("deliverable",""))),
        criteria=["逐项对照原目标和实际文件，给出可复核证据","区分已确认问题和改进建议，说明验证办法与未覆盖范围"])
    source["inspectionId"]=uid
    b["lastInspection"]=day
    event(b,OWNER,"主动巡检 · "+worker+" · "+source["goal"][:80],uid)
    return True


def sync(path,b,api):
    # 旧看板可能缺字段（预发布版本）；读入时补默认，避免每轮 sync 在 KeyError 上重试。
    for key,default in (("people",{}),("lead",""),("tickets",[]),("events",[]),
                        ("paused",False),("receipts",{}),("logged",[]),("capabilities",{})):
        b.setdefault(key,default)
    base=room(b)
    # 房间里的 SKILL.md 是入职时的快照：源协议更新后它不会自己变，而新入职的
    # 成员只会读到房间里那份旧规则。发现不一致就刷新并留一条动态，让在场的人知道。
    skill=base/"SKILL.md"
    if not skill.is_file() or skill.read_bytes()!=(rt.HERE/"EMPLOYEE.md").read_bytes():
        shutil.copyfile(rt.HERE/"EMPLOYEE.md",skill)
        event(b,OWNER,"协议更新 · 房间规则已同步为最新版本")
        rt.write(path,b)
    inbox=child(base,"inbox")
    pending_receipts=[]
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
            except (ValueError,TypeError,RecursionError,OSError) as exc:
                result=str(exc)
            b["receipts"][file.name]=result
            rt.write(path,b)
        pending_receipts.append((file,b["receipts"][file.name]))
    # 旧看板的 accepted work 没有正式成果归档：按需补归档（文本→delivery.md，能读到
    # output 文件则快照），读不到或已损坏就跳过，不让 sync 因旧数据卡死。
    backfilled=False
    for t in b["tickets"]:
        if t.get("kind")=="work" and t.get("status")=="accepted" and not t.get("release"):
            try:
                office.release(base,t)
                backfilled=True
            except (ValueError,OSError):
                continue
    changed=update_probes(b) or backfilled
    changed=check_residents(b) or changed
    changed=recover_timeouts(b) or changed
    changed=advance_goals(b) or changed
    changed=rebalance(path,b) or changed
    if b.get("projectNext"):
        # 停止、转交或更换主 AI 时，优先权不转移给其他工单或其他人。
        pending={(t["actor"],t["id"]) for t in b["tickets"] if t["status"]=="pending"}
        for name,uid in list(b["projectNext"].items()):
            if (name,uid) not in pending:
                del b["projectNext"][name]
                changed=True
    scheduled=inspect_idle(b)
    if office.prepare(base,b) or scheduled or changed:
        rt.write(path,b)
    board=base/"board.json"
    if not board.exists() or board.stat().st_mtime_ns<=path.stat().st_mtime_ns:
        rt.write(board,public(b))
    # 回执必须放在看板写盘之后：runner 收到 ok 会立刻读看板（join 后马上 claim 在线记录），
    # 看板若还是旧的，它读不到刚加入的自己就会以「无法写入在线记录」退出。
    for file,status in pending_receipts:
        rt.write(child(base,"receipts")/file.name,{"status":status})
        file.unlink()
    for t in b["tickets"]:
        if t["status"]=="accepted" and t["task"] and t["id"] not in b["logged"]:
            api("log",dict(task_id=t["task"],actor="项目团队",event_id="staff-"+t["id"],
                           summary="子任务验收通过 · "+t["actor"]+" · "+(t.get("reply") or "")[:350]))
            # 成果回流：验收通过的交付摘要进项目记忆库。event_id 幂等，
            # 失败不阻塞日志回写，下一轮不会重发（logged 已记）。
            try:
                api("memory/inject",dict(project_id=b["project_id"],task_id=t["task"],
                                         title=((t.get("text") or "").splitlines() or [""])[0][:48],
                                         summary="子任务验收通过 · "+t["actor"]+" · "+(t.get("reply") or "")[:350],
                                         event_id="mem-staff-"+t["id"]))
            except (ValueError,OSError,KeyError):
                pass
            b["logged"].append(t["id"])
            rt.write(path,b)


def activity(b):
    folder=child(room(b),"presence")
    result={}
    for name in b["people"]:
        file=folder/("member-"+name+".json")
        if file.is_file() and not file.is_symlink():
            # 先看文件里的 at：mtime 会被复制、checkout、编辑器保存误刷新。
            # 读不到 at 的旧文件回退 mtime，兼容升级前的房间。
            try:
                age=time.time()-file.stat().st_mtime
                data=rt.read(file)
                at=data.get("at") if isinstance(data,dict) else ""
                if isinstance(at,str) and at:
                    if at.endswith("Z"):
                        at=at[:-1]+"+00:00"
                    age=(datetime.now().astimezone()-datetime.fromisoformat(at)).total_seconds()
            except (OSError,ValueError,TypeError,KeyError):
                continue
            result[name]=max(0,int(age))
    return result


def roundtable_state(b, room=None):
    """项目在进行的圆桌协作（唯一活动的一个），没有就返回 None。

    员工值守空闲时用它判断能否参与协作：看板只取值守需要的字段，
    协作结束（ready/stopped）后返回 None。
    root 优先取 board；board 是 public() 发布的（不含 root，防泄露主机
    路径），此时从 room 反推——room 固定是 <root>/.task-center/employees。
    读不到 root、目录不存在、看板损坏一律返回 None——值守进程绝不能
    因为「有没有协作」的判断而崩掉。
    """
    try:
        root = b.get("root") if isinstance(b, dict) else None
        if not isinstance(root, str) or not root:
            if room is not None:
                root = str(Path(str(room)).parents[1])
            else:
                return None
        rounds=child(child(Path(root),".task-center"),"rounds")
        if not rounds.is_dir():
            return None
        for d in sorted(rounds.iterdir()):
            if not d.is_dir() or d.is_symlink():
                continue
            board=d/"board.json"
            if not board.is_file():
                continue
            data=rt.read(board)
            if not isinstance(data,dict) or data.get("phase") in (*rt.END,"decision"):
                continue
            return dict(rid=d.name,phase=data["phase"],round=data["round"],
                        members=data.get("members",[]),pending=data.get("pending",[]),
                        panel=data.get("panel",[]),writer=data.get("writer",""),
                        goal=data.get("goal",""),criteria=data.get("criteria",[]),
                        title=data.get("title",""))
    except (OSError,ValueError,TypeError,KeyError):
        return None
    return None
