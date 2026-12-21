"""Local project catalogue and progress projections for the shared personal team.

Only opaque projectKey values belong on tickets. Directory bindings, external reports
and observations are private; neither a changed file nor a report can accept work.
"""
from datetime import datetime, timedelta
from pathlib import Path
import re
import uuid

import goal_flow
import project_watch
from roundtable import clock, require

ACTIONS = {"projectSave", "projectArchive", "projectMove", "projectNote", "projectClear"}
KIND = {"plan": "规划", "opinion": "讨论", "summary": "汇总", "work": "执行", "review": "复核", "final": "总验收"}
MAX_NOTES = 100


def field(msg, key, label, limit, optional=False):
    value = msg.get(key, "")
    require(isinstance(value, str) and (optional or value.strip()) and len(value.strip()) <= limit,
            f"{label}请填写{'0' if optional else '1'} 至 {limit} 字")
    return " ".join(value.split())


def project_of(b, key, allow_archived=False):
    require(isinstance(key, str) and key in b.get("_projects", {}), "找不到项目，请刷新后重试")
    p = b["_projects"][key]
    require(allow_archived or not p.get("archived"), "项目已归档，请先恢复")
    return p


def save(cache, b, msg, prepared):
    name = field(msg, "name", "项目名称", 60)
    require(name != "未分组", "请换一个项目名称，未分组用于尚未归类的目标")
    key = msg.get("key", "")
    require(isinstance(key, str), "项目编号无效")
    projects = b.setdefault("_projects", {})
    p = project_of(b, key) if key else dict(key=uuid.uuid4().hex, created=clock(), directory="", notes=[], changes=[])
    if key:
        require(msg.get("version", p["version"]) == p["version"], "项目设置已被修改，请重新打开")
    directory = prepared["directory"] if prepared else ""
    require(not msg.get("directory") or prepared, "请重新选择项目目录")
    for other in projects.values():
        if other is p:
            continue
        require(other["name"].casefold() != name.casefold(), "已存在同名项目，请检查归档或换一个名称")
        if directory and other.get("directory"):
            a, c = Path(directory), Path(other["directory"])
            require(not project_watch.overlap(a, c) and not (c.exists() and a.samefile(c)),
                    "与「" + other["name"] + "」的目录重复或互相包含，请分别绑定独立目录")
    if "directory" in msg and directory != p["directory"]:
        project_watch.bind(cache, p, prepared)
    p.update(name=name, version=uuid.uuid4().hex)
    projects[p["key"]] = p


def move(b, msg):
    """A revision and all its ancestors/siblings form one project assignment."""
    key = msg.get("key")
    if key != "":
        project_of(b, key)
    roots = {}
    for uid, rows in goal_flow.groups(b).items():
        roots[uid] = roots.get(rows[0].get("basedOn"), uid)
    uid = msg.get("id")
    require(isinstance(uid, str) and uid in roots, "请选择要归类的目标")
    ids = {k for k, value in roots.items() if value == roots[uid]}
    plan = next(t for t in b["tickets"] if t["id"] == uid)
    require(plan.get("projectKey", "") == msg.get("from", plan.get("projectKey", "")), "目标归属已变化，请刷新后重试")
    if plan.get("projectKey"):
        project_of(b, plan["projectKey"])
    for t in b["tickets"]:
        if t["id"] in ids or t.get("parent") in ids:
            ids.add(t["id"])
            if key != t.get("projectKey", "") and b.get("projectNext", {}).get(t["actor"]) == t["id"]:
                del b["projectNext"][t["actor"]]
            t["projectKey"] = key


def locate(b, msg):
    cwd = project_watch.local_directory(msg.get("cwd"))
    for p in b.get("_projects", {}).values():
        if not p.get("directory"):
            continue
        root = Path(p["directory"])
        if project_watch.within(root, cwd):
            require(not p.get("archived"), "项目已归档，请在工作台恢复")
            require(not msg.get("key") or msg["key"] == p["key"], "当前目录与指定项目不符，未同步")
            return p
    raise ValueError("此目录尚未接入，请先在项目总览绑定目录，再在其内部执行")


def note(p, msg, external=False):
    actor = field(msg, "actor", "上报人", 40) if external else "我"
    require(not external or actor != "我", "请使用外部 Agent 的名称")
    uid = msg.get("eventId", uuid.uuid4().hex)
    require(isinstance(uid, str) and re.fullmatch(r"[\w:.-]{1,96}", uid), "记录编号格式有误")
    blocker = field(msg, "blocker", "阻碍", 300, True)
    require(type(msg.get("done", False)) is bool, "请选择是否收尾")
    require(not (blocker and msg.get("done")), "有阻碍时不能同时标为收尾")
    row = dict(id=uid, actor=actor, external=external, summary=field(msg, "summary", "实际进展", 800),
               next=field(msg, "next", "下一步", 400, True), blocker=blocker, done=msg.get("done") is True)
    before = next((n for n in p["notes"] if n["id"] == uid), None)
    if before:
        require(all(before[k] == value for k, value in row.items()), "记录编号已使用且内容不同，请更换编号")
        return False
    notes = [dict(row, at=clock()), *p["notes"]]
    if len(notes) > MAX_NOTES:
        # 留住其他人的待跟进事项。不能让一个高频上报的 Agent 挤掉另一人的阻碍。
        active = {n["id"] for n in open_notes(notes)}
        drop = next((i for i in range(len(notes)-1, 0, -1) if notes[i]["id"] not in active), None)
        require(drop is not None, "本项目的跟进人数已达上限，请先结束无须继续跟进的记录")
        notes.pop(drop)
    p["notes"] = notes
    return True


def open_notes(notes):
    # 不同 Agent 的阻塞独立保留，不能因另一人报喜而消失。
    latest = {}
    for n in notes:
        latest.setdefault(n["actor"], n)
    return [n for n in latest.values() if not n["done"] and not n.get("closed")]


def manage(cache, b, action, msg, prepared=None):
    if action == "projectSave":
        save(cache, b, msg, prepared)
    elif action == "projectMove":
        move(b, msg)
    elif action == "projectArchive":
        p = project_of(b, msg.get("key"), True)
        require(msg.get("version", p["version"]) == p["version"], "项目设置已变化，请重新打开")
        value = msg.get("archived")
        require(type(value) is bool, "请选择归档或恢复")
        if value:
            require(not any(t.get("projectKey") == p["key"] and t["status"] in ("pending", "waiting", "decision", "blocked")
                            for t in b["tickets"]), "还有团队待办，请先处理或终止目标")
        p.update(archived=value, version=uuid.uuid4().hex)
    elif action == "projectNote":
        note(project_of(b, msg.get("key")), msg)
    elif action == "projectClear":
        p = project_of(b, msg.get("key"))
        row = next((n for n in open_notes(p["notes"]) if n["id"] == msg.get("id")), None)
        require(row, "进展已变化，请刷新后重试")
        row["closed"] = clock()
    b["_portfolioVersion"] = uuid.uuid4().hex


def short(value, count=130):
    text = " ".join(str(value or "").split())
    return text[:count-1] + "…" if len(text) > count else text


def file_summary(row):
    return f"新增 {row['added']}、修改 {row['modified']}、删除 {row['removed']} 个文件（未验收）"


def detail(g, index, loads, paused, duties, positions):
    tickets = [index[uid] for uid in g["active"]]
    pending = [t for t in tickets if t["status"] == "pending"]
    busy = [t for t in pending if loads.get(t["actor"], {}).get("current") == t["id"]]
    offline = [t for t in pending if loads.get(t["actor"], {}).get("state") == "offline"]
    exhausted = next((t["actor"] for t in pending if t not in busy and (d := duties.get(t["actor"]))
                      and d["enabled"] and d["used"] >= d["limit"] and d["state"] != "其他会话在线"), None)
    risk = next((t for t in tickets if t["status"] in ("decision", "blocked")), None)
    issue = ""
    if risk:
        issue = risk["actor"] + " · " + short(risk.get("reason") or g["stage"], 240)
        step = "打开目标，" + ("裁决复核意见" if risk["status"] == "decision" else "补充条件、重试或转交")
    elif pending and paused:
        issue, step = "团队已暂停", "在团队管理中恢复"
    elif exhausted:
        issue, step = exhausted + " 今日额度已用完", "等明天恢复，或在团队管理中调整额度"
    elif offline:
        issue, step = offline[0]["actor"] + " 未常驻", "检查值守或唤醒员工"
    elif g["stage"] == "部分停止":
        issue, step = "部分分项已停止", "打开目标检查剩余工作，按需重新提交"
    elif pending:
        t = busy[0] if busy else min(pending, key=lambda x:positions.get(x["id"], len(index)))
        position = positions.get(t["id"], 0)
        state = " 正在" if busy else (f" 排队第 {position} 位 · " if position > 1 else " 待接单 · ")
        if not busy and loads.get(t["actor"], {}).get("preferred") == t["id"]:
            state = " 下一项优先 · "
        step = t["actor"] + state + KIND.get(t["kind"], "办理")
    elif g["stage"] in ("未完成", "分项通过"):
        issue, step = "尚未通过总验收", "打开目标检查分项和验收状态"
    else:
        step = {"已交付": "可下载成果或继续修改", "已答复": "查看答复", "已停止": "按需重新提交"}.get(g["stage"], "等待前置复核")
    return dict(id=g["id"], title=short(g["title"], 150), stage=g["stage"], updated=g["updated"],
                active=bool(tickets), passed=g["passed"], total=g["total"], issue=issue, next=step,
                busy=[t["actor"] for t in busy], queued=len(pending)-len(busy))


def timeline(p, goals, index):
    events = []
    previous = {g["basedOn"] for g in goals if g["basedOn"]}
    for n in p["notes"]:
        by = "外部 · " + n["actor"] if n["external"] else "我的记录"
        summary = n["summary"] + ("（已收尾）" if n["done"] else "")
        content = summary
        if n["blocker"]:
            content += " · 当时受阻：" + n["blocker"]
        if n["next"]:
            content += " · 下一步：" + n["next"]
        # 记录按新到旧排列，时间精度为秒。刚上报就结束跟进时，结束应排在上报之前。
        if n.get("closed"):
            events.append(dict(at=n["closed"], source="我", text="结束跟进：" + short(n["summary"])))
        events.append(dict(at=n["at"], source=by, text=content, summary=summary, external=n["external"]))
    for row in p["changes"]:
        events.append(dict(at=row["at"], source="之前的目录" if row.get("previous") else "目录",
                           directory=True, text=file_summary(row)))
    for g in goals:
        transfers = {t.get("parent") for uid in g["ids"] if (t := index[uid])["kind"] == "work" and t.get("handoff")}
        for uid in reversed(g["ids"]):
            t = index[uid]
            kind = t["kind"]
            if t["status"] in ("pending", "waiting") and kind != "plan":
                continue
            phase = {"accepted": "分项通过", "returned": "退回", "stopped": "停止", "blocked": "受阻",
                     "decision": "待裁决", "pending": "提交目标"}.get(t["status"], KIND.get(kind, kind))
            if t["status"] == "stopped" and uid in transfers:
                phase = "转交"
            if t.get("verdict"):
                phase += {"pass": "通过", "change": "退改", "escalate": "待处理"}.get(t["verdict"], "")
            body = short(t.get("reason") or t.get("reply") or t.get("decision") or g["title"])
            actor = "我" if phase == "提交目标" else t["actor"]
            if g["id"] in previous:
                phase += "（历史版）"
            events.append(dict(at=t.get("updated") or t.get("at", ""), source=actor + " · " + phase,
                               text=body, goal=g["id"]))
    return sorted(events, key=lambda e:e["at"], reverse=True)


def overview(b, cards, loads, *, history=8, only=None, duties=None):
    """Current leaves count once. Retain every revision in history, never as extra deliveries."""
    index = {t["id"]:t for t in b["tickets"]}
    positions = {uid:0 if uid == load.get("preferred") else i for load in loads.values()
                 for i,uid in enumerate(load.get("queue", []), 1)}
    previous = {g["basedOn"] for g in cards if g["basedOn"]}
    grouped = {}
    for g in cards:
        grouped.setdefault(g["projectKey"], []).append(g)
    projects = list(b.get("_projects", {}).values())
    if grouped.get(""):
        projects.append(dict(key="", name="未分组", directory="", notes=[], changes=[], created=""))
    result = []
    for p in projects:
        if only is not None and p["key"] != only:
            continue
        goals = grouped.get(p["key"], [])
        current = [detail(g, index, loads, b["paused"], duties or {}, positions) for g in goals if g["id"] not in previous]
        # 同一项目排了多个目标时，首页与简报应提示快轮到的那项，而不是最后提交的那项。
        ranks = {g["id"]:min((positions[uid] for uid in g["active"] if uid in positions), default=len(index)+1) for g in goals}
        current.sort(key=lambda g: g["updated"], reverse=True)
        current.sort(key=lambda g: (not g["issue"], not g["active"], not g["busy"], 0 if g["busy"] else ranks[g["id"]]))
        events = timeline(p, goals, index)
        notes = open_notes(p["notes"])
        blockers = [n for n in notes if n["blocker"]]
        risks = [g["issue"] for g in current if g["issue"]]
        risks.extend((n["actor"] + " 自报：" if n["external"] else "我的记录：") + n["blocker"] for n in blockers)
        if p.get("issue"):
            risks.append(p["issue"])
        live = any(g["active"] for g in current)
        delivered = sum(g["stage"] == "已交付" for g in current)
        change = next((row for row in p["changes"] if not row.get("previous")), None)
        new_files = change and events and events[0]["source"] == "目录"
        step = current[0]["next"] if current else "添加目标或记录进展"
        if not any(g["issue"] for g in current):
            if blockers:
                step = blockers[0]["next"] or "确认阻碍，解决后更新进展或结束跟进"
            elif p.get("issue"):
                step = "检查项目设置中的目录，或由 Agent 主动上报"
            elif not live and notes:
                n = notes[0]
                step = (n["actor"] + " · " if n["external"] else "") + (n["next"] or "更新进展或结束跟进")
            elif not live and new_files:
                step = "确认目录变化，记录进展或请 Agent 上报"
        if p.get("archived"):
            state = "已归档"
        elif risks:
            state = "需跟进"
        elif live:
            state = "进行中" if any(g["busy"] for g in current) else "待接单"
        elif notes:
            state = "外部推进" if any(n["external"] for n in notes) else "自行推进"
        elif new_files:
            state = "有文件变化"
        elif current and len({g["stage"] for g in current}) == 1:
            state = current[0]["stage"]
        else:
            state = "暂无进行项" if current or events else "待开始"
        row = {k:p[k] for k in ("key", "name", "version", "directory", "tracked", "issue", "archived") if k in p}
        # 文件扫描通常晚于 Agent 的主动上报，不要让连续的计数挤掉「做了什么」。
        headline = next((e for e in events if not e.get("directory")), None)
        notice = next((e for e in events if not e.get("directory") and "goal" not in e), None)
        row.update(state=state, active=not p.get("archived") and (live or bool(notes)), delivered=delivered,
                   headline=headline, notice=notice,
                   goals=current, risks=list(dict.fromkeys(risks)), next=step, history=events[:history],
                   openNotes=notes, lastChange=change, updated=events[0]["at"] if events else p["created"])
        result.append(row)
    result.sort(key=lambda x:x["updated"], reverse=True)
    return sorted(result, key=lambda x:(bool(x.get("archived")), not x["risks"], not x["active"]))


def status(b, p, loads, duties=None):
    # 范围仅限当前目录所在项目；不带绝对路径、员工板、附件、回复全文或其他项目。
    item = overview(b, goal_flow.cards(b), loads, only=p["key"], duties=duties)[0]
    return {k:item[k] for k in ("key", "name", "state", "goals", "delivered", "risks", "next", "openNotes",
                                "lastChange", "headline", "history", "updated")}


def since(at, start):
    try:
        return datetime.fromisoformat(at).astimezone() >= start
    except (ValueError, TypeError, OverflowError, OSError):
        return False


def highlights(events):
    """Reserve three slots for actual progress; show the latest observation separately."""
    seen = set()
    observation = None
    for event in events:
        if event.get("directory"):
            if observation is None:
                observation = event
            continue
        key = event.get("goal") or event["source"]
        if key not in seen and len(seen) < 3:
            yield event
            seen.add(key)
        if len(seen) == 3 and observation:
            break
    if observation:
        yield observation


def report(b, loads, msg, duties=None):
    days = msg.get("days", 7)
    require(type(days) is int and days in (1, 7, 30), "请选择最近 1、7 或 30 天")
    style = msg.get("style", "detail")
    require(style in ("brief", "detail"), "请选择汇总或明细")
    key = msg.get("key")
    if key is not None:
        project_of(b, key)
    cards = goal_flow.cards(b)
    rows = overview(b, cards, loads, history=None, only=key, duties=duties)
    rows = [r for r in rows if not r.get("archived")]
    now = datetime.now().astimezone()
    start = now - timedelta(days=days)
    projects = [r for r in rows if r["key"]]
    goals = [g for p in rows for g in p["goals"]]
    current = {g["id"] for g in goals}
    recent_by_key = {p["key"]:[e for e in p["history"] if since(e["at"], start)] for p in rows}
    # 本期验收按当前版本的实际总验收时间算，不能把后续改名、移动或旧版通过当作新交付。
    passed = {g["final"] for g in cards if g["id"] in current and g["stage"] == "已交付"}
    completed = sum(t["id"] in passed and since(t.get("updated"), start) for t in b["tickets"])
    external = sum(any(e.get("external") for e in recent_by_key[p["key"]]) for p in projects)
    changed = sum(any(e.get("directory") for e in recent_by_key[p["key"]]) for p in projects)
    period = "最近 24 小时" if days == 1 else f"最近 {days} 天"
    lines = [f"项目进度汇总 · {period} · " + now.strftime("%Y-%m-%d %H:%M %z"),
             f"{len(projects)} 个项目" + (" · 另有未分组目标" if len(projects) != len(rows) else "") +
             f" · {len(goals)} 个当前目标 · {sum(p['delivered'] for p in rows)} 个通过总验收",
             f"本期通过总验收 {completed} 项 · {external} 个项目有外部上报 · {changed} 个项目有文件变化"]
    for label, names in (("推进中", [p["name"] for p in projects if p["active"]]),
                         ("需跟进", [p["name"] for p in projects if p["risks"]])):
        lines.append(f"{label} {len(names)}" + ("：" + "、".join(names) if names else ""))
    lines.append("按当前版本统计，只有通过总验收才计为交付。外部进展为自报，文件变化不代表任务完成。")
    for p in rows:
        progress = f"通过总验收 {p['delivered']}/{len(p['goals'])}" if p["goals"] else "暂无团队目标"
        lines.extend(["", f"【{p['name']}】{p['state']} · {progress}"])
        recent = recent_by_key[p["key"]]
        if style == "brief":
            recent = [e for e in recent if not e.get("goal") or e["goal"] in current]
            active = [g for g in p["goals"] if g["active"]]
            if active:
                lines.append(f"  在推进 {len(active)} 项：" + "；".join(f"{short(g['title'], 60)} [{g['stage']}]" for g in active[:3])
                             + ("…" if len(active) > 3 else ""))
            if recent:
                for event in highlights(recent):
                    when = event["at"][5:16].replace("T", " ")
                    lines.append(f"  {when} · {event['source']}：" + short(event.get("summary") or event["text"]))
            else:
                lines.append(f"  {period}当前版本暂无动态" if recent_by_key[p["key"]] else f"  {period}暂无动态")
        lines.extend("  需跟进：" + issue for issue in p["risks"])
        lines.append("  下一步：" + p["next"])
        if style == "brief":
            continue
        for g in p["goals"]:
            parts = f" · 分项 {g['passed']}/{g['total']}" if g["total"] else ""
            lines.append(f"  • {g['title']} [{g['stage']}{parts}]" + (" · " + g["next"] if g["active"] else ""))
        # 阻碍可能早于时间窗，或已被大量工单淹没。仍在跟进的记录不从简报消失。
        for n in p["openNotes"]:
            if not any(e["at"] == n["at"] and e.get("summary") == n["summary"] for e in recent[:10]):
                lines.append(f"  跟进中 · {n['actor']}（{n['at'][:10]}）：{n['summary']}" + (" · 下一步："+n["next"] if n["next"] else ""))
        lines.append(f"  {period}动态" + (f"（最新 10 / {len(recent)} 条）" if len(recent)>10 else ""))
        if not recent:
            lines.append("  暂无记录")
        for event in recent[:10]:
            lines.append("  - " + event["at"][:16].replace("T", " ") + " · " + event["source"] + "：" + event["text"])
    return dict(text="\n".join(lines), name=now.strftime("项目进度-%Y%m%d-%H%M.txt"))
