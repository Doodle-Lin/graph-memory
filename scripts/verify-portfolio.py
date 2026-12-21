"""Standalone multi-project integration checks: no real accounts, model calls or user data."""
from datetime import datetime, timedelta
import json
import os
from pathlib import Path
import runpy
import subprocess
import sys
import tempfile
from unittest.mock import patch

suite = runpy.run_path(str(Path(__file__).with_name("verify-team.py")))
Front, wait, raises = (suite[x] for x in ("Front", "wait", "raises"))
staff, joiner, rt = (suite[x] for x in ("staff", "joiner", "rt"))
import portfolio  # noqa: E402
import project_watch as watch  # noqa: E402

checks = []


def expect(value, description):
    if not value:
        raise AssertionError(description)
    print("PASS ", description, flush=True)
    checks.append(description)


def create_board(root):
    root.mkdir()
    b = staff.create("personal", root)
    for name in ("主理", "小林", "小丁", "小周"):
        staff.employee(b, dict(actor=name, action="join", text="分工与复核",
                               capabilities=dict(read=False, write=False, run=False)))
    for name in ("甲站", "乙站", "丙站"):
        portfolio.manage(root, b, "projectSave", dict(name=name))
    return b, tuple(b["_projects"])


def reply(b, t, **kw):
    staff.employee(b, dict(actor=t["actor"], id=t["id"], text="已按要求逐项核对", **kw))


def plan(b, title, **kw):
    staff.manager(b, "plan", dict(text=title, managed=True, goalFlow=True, **kw))
    return b["tickets"][-1]


def assign(b, t):
    reply(b, t, assignments={"小林":dict(job="整理收入.csv", deliverable="files", criteria=["复算金额"])})
    return b["tickets"][-1]


def submit(b, t):
    room = staff.room(b)
    staff.office.prepare(room, b)
    joiner.deliver(room, "draft", {"收入.csv":"amount\n850\n"}, destination=staff.office.job_path(room, b, t))
    reply(b, t)
    return b["tickets"][-1]


def online(b, **active):
    for n in b["people"]:
        rt.write(staff.room(b)/"presence"/f"member-{n}.json", dict(at=rt.clock(), token="b"*32,
                 office=1, ack="c"*32, current=active.get(n, "")))
        b.setdefault("probes", {})[n] = dict(session="b"*32, verified=True, challenge="c"*32, at=rt.clock())


def schedule(root):
    b, (a, c, d) = create_board(root)
    lead = b["lead"]
    room = staff.room(b)
    for key, prefix in ((a, "甲"), (c, "乙"), (d, "丙"), ("", "原")):
        for i in range(3):
            staff.manager(b, "plan", dict(projectKey=key, text=prefix+str(i)))
    initial = [t["text"] for t in staff.pending_for(b, lead)]
    expected = [k+str(i) for i in range(3) for k in "甲乙丙原"]
    expect(initial == expected, "三项目和未分组轮转，每个项目内部保持先进先出")
    current = b["tickets"][4]
    online(b, 主理=current["id"])
    loads = staff.workload(b)
    expect(loads[lead]["current"] == current["id"] and current["id"] not in loads[lead]["queue"], "排队变化不会挤掉正在办理的工单")
    expect(raises(lambda:reply(b, b["tickets"][0], assignments={lead:"错误"}), "自派") and not b.get("projectTurns"), "失败的回执不消耗轮次")
    online(b)
    served = []
    for i in range(len(expected)):
        t = staff.pending_for(b, lead)[0]
        if i == 1:
            rt.write(room/"board.json", staff.public(b))
            result = joiner.wait_desktop(room, lead, "b"*32, None, 5)
            expect(result["tickets"] == [t["id"]] and result["queued"] == len(expected)-2,
                   "桌面会话实际只领取轮转队首，看板不必带任何目录记录")
        served.append(t["text"])
        reply(b, t)
        rt.write(root/"state.json", b)
        b = rt.read(root/"state.json")
    expect(served == expected, "连续回执与状态重载后的十二次实际接单顺序与排队预览一致")
    staff.offboard(b, lead)
    expect(lead not in b.get("projectTurns", {}), "离职后不继承轮次")

    b, (a, c, d) = create_board(root/"transfer")
    works = [assign(b, plan(b, name, projectKey=key)) for key, name in [(a,"客服一"), (a,"客服二"), (c,"周报")]]
    online(b, 小林=works[0]["id"])
    loads = staff.workload(b)
    expect(loads["小林"]["queue"] == [works[2]["id"], works[1]["id"]], "在办算作本项目一轮，其他项目先接单")
    expect(staff.rebalance(root/"state.json", b), "忙碌员工的排队任务可自动转交")
    shifts = b["tickets"][-2:]
    expect([t["projectKey"] for t in shifts] == [c,a] and {t["actor"] for t in shifts} == {"小丁","小周"}
           and works[0]["status"] == "pending", "按跨项目排队次序交给两位空闲执行人，保留原项目与在办任务")
    review = submit(b, shifts[0])
    expect(review["projectKey"] == c and review["actor"] != shifts[0]["actor"], "转交后的复核继承正确项目且不是作者自验")
    rows = portfolio.overview(b, staff.goal_flow.cards(b), staff.workload(b), only=c)
    expect(len(rows[0]["goals"]) == 1 and any("转交" in e["source"] for e in rows[0]["history"]), "转交历史不误报为停止或重复目标")
    b["paused"] = True
    expect("团队已暂停" in portfolio.overview(b, staff.goal_flow.cards(b), staff.workload(b), only=c)[0]["risks"], "暂停阻碍可定位到具体项目")
    b["paused"] = False
    duties = {review["actor"]:dict(enabled=True, used=8, limit=8, state="已达上限")}
    expect("额度" in portfolio.status(b, b["_projects"][c], staff.workload(b), duties)["risks"][0], "排队复核的调用额度耗尽进入需跟进")


def priorities(root):
    b, (a, c, d) = create_board(root)
    name = b["lead"]
    room = staff.room(b)
    tasks = [plan(b, text, projectKey=key) for key,text in
             ((a,"甲1"), (a,"甲2"), (a,"甲3"), (c,"乙1"), (c,"乙2"), (d,"丙1"), (d,"丙2"))]
    ids = [t["id"] for t in tasks]
    online(b, 主理=ids[0])

    def load():
        return staff.workload(b)[name]

    def request(i):
        info = load()
        return dict(actor=name, id=ids[i] if i is not None else "", first=info["queue"][0],
                    current=info["current"], previous=info["preferred"], key=tasks[i]["projectKey"] if i is not None else "")

    def choose(msg):
        staff.manager(b, "preferNext", msg)

    original = load()["queue"]
    expect(original == [ids[i] for i in (3,5,1,4,6,2)] and load()["canPrefer"] == [ids[5],ids[1]],
           "按员工显示完整队列，只能优先其他项目的第一项")
    expect(all(raises(lambda:choose(request(i)), "最前") for i in (0,2,3,4,6)), "不抢在办、不跳过项目内前项、不重复优先队首")
    old = request(1)
    choose(request(5))
    arranged = load()
    expect(arranged["current"] == ids[0] and arranged["queue"] == [ids[i] for i in (5,3,1,6,4,2)] and
           "下一项优先" in portfolio.status(b,b["_projects"][d],staff.workload(b))["next"],
           "优先调整下一轮，在办不动，项目进度与队列一致")
    expect(raises(lambda:choose(old), "队列已变化"), "过期窗口不能覆盖新的优先项")
    old = request(None)
    assign(b,tasks[0])
    expect(raises(lambda:choose(old), "队列已变化") and load()["preferred"] == ids[5], "在办办结后保留优先项，过期撤销不会生效")
    choose(request(None))
    expect(load()["queue"] == original, "撤销恢复原轮转，不污染下一轮")
    choose(request(1))
    choose(request(5))
    rt.write(room/"board.json",staff.public(b))
    result = joiner.wait_desktop(room, name, "b"*32, None, 5)
    expect(result["tickets"] == [ids[5]] and load()["current"] == ids[5], "更换优先项后，真实桌面接单与预览一致")
    expect(raises(lambda:reply(b,tasks[5]), "assignments") and b["projectNext"][name]==ids[5], "被拒回执不消费优先项")
    assign(b,tasks[5])
    expect(not b["projectNext"] and load()["queue"] == [ids[i] for i in (3,1,6,4,2)], "仅优先一次，之后其余项目正常轮转")
    choose(request(1))
    portfolio.manage(root,b,"projectMove",dict(id=ids[1],key=c))
    expect(not b["projectNext"] and not load()["preferred"], "移动目标不会把原项目的优先权带过去")
    choose(request(6))
    staff.manager(b,"cancel",dict(id=ids[6]))
    staff.sync(root/"state.json",b,lambda *args:None)
    expect(not b["projectNext"] and ids[6] not in load()["queue"], "终止工单自动清除优先项，不影响其他项目")


def versioning(root):
    b, (a, c, _) = create_board(root)
    p = b["_projects"][a]
    before = plan(b, "统计收入")
    review = submit(b, assign(b, before))
    reply(b, review, verdict="pass", proof=["收入为 850 元"])
    staff.advance_goals(b)
    def state():
        return portfolio.status(b, p, staff.workload(b))
    portfolio.manage(root, b, "projectMove", {"id":before["id"], "from":"", "key":a})
    expect(state()["delivered"] == 0 and state()["goals"][0]["passed"] == 1, "旧目标可直接归类，分项通过不计入总交付")
    expect(raises(lambda:portfolio.manage(root, b, "projectArchive", dict(key=a, archived=True)), "待办"), "在办总验收阻止项目归档")
    reply(b, b["tickets"][-1], verdict="pass", proof=["独立复算 500+350"], usage="查看表格", limits="样例")
    expect(state()["delivered"] == 1 and state()["state"] == "已交付", "真实归档的成果通过总验收后才计数")
    def digest(days=1, style="brief"):
        return portfolio.report(b, staff.workload(b), dict(key=a, days=days, style=style))["text"]
    final = b["tickets"][-1]
    final["updated"] = (datetime.now().astimezone()-timedelta(days=3)).isoformat()
    expect("1 个通过总验收" in digest() and "本期通过总验收 0 项" in digest() and "本期通过总验收 1 项" in digest(7),
           "本期交付以总验收实际时间为准，区别于当前累计通过数")
    args = dict(basedOn=before["id"], keep=["上版1-收入.csv"])
    expect(raises(lambda:plan(b, "增加一列", projectKey=c, **args), "原项目"), "继续修改时拒绝跨项目混用旧文件")
    new = plan(b, "增加一列", **args)
    expect(new["projectKey"] == a and len(state()["goals"]) == 1 and state()["delivered"] == 0,
           "修改版继承原项目，当前目标分母不翻倍，旧版本不冒充新版验收")
    expect("本期通过总验收 0 项" in digest(7) and "历史版" not in digest(7) and "总验收通过（历史版）" in digest(7,"detail"),
           "速览不重复列出历史版交付，明细标出历史版")
    pending = assign(b,new)
    previous = dict(pending)
    portfolio.manage(root, b, "projectMove", dict(id=new["id"], key=c))
    expect(all(t["projectKey"] == c for t in b["tickets"]) and not state()["goals"] and joiner.still_assigned(b, previous),
           "移动一条修改版时原版、复核和在办任务一起移动，不丢失在办答复")
    expect(raises(lambda:portfolio.manage(root, b, "projectMove", {"id":new["id"],"key":"","from":a}), "已变化"), "拒绝过期窗口里的重复移动")
    reply(b, pending, action="blocked")
    expect(not joiner.still_assigned(b, previous) and portfolio.report(b, staff.workload(b), {})["text"].count("需跟进 1：乙站") == 1,
           "工作状态变化时旧回执失效，当前阻碍只在目标归属的项目里出现")
    portfolio.note(p, dict(summary="甲站不公开的进展", blocker="卡点"))
    p["notes"][0]["at"] = (datetime.now().astimezone()-timedelta(days=9)).isoformat()
    for i in range(105):
        portfolio.note(p, dict(actor="测试", summary=f"记录{i}"), external=True)
    expect(len(p["notes"]) == 100 and len(portfolio.open_notes(p["notes"])) == 2, "密集上报保持容量上限且不挤掉别人的未关闭阻碍")
    detail = portfolio.report(b, staff.workload(b), dict(key=a, days=1))["text"]
    brief = portfolio.report(b, staff.workload(b), dict(key=a, days=1, style="brief"))["text"]
    expect("最近 24 小时" in detail and "甲站不公开的进展" in detail and "乙站" not in detail and "10 / 99" in detail,
           "按时段限制最近动态，早于时间窗的跟进仍在单项目明细")
    expect("记录104" in brief and "记录103" not in brief and "卡点" in brief and len(brief)<len(detail), "简报合并同一来源的重复动态，保留当前阻碍")
    expect("甲站不公开" not in json.dumps(staff.public(b), ensure_ascii=False), "外部和手工记录默认不投递给员工")


def lifecycle(root):
    b, (a, _, _) = create_board(root)
    b["proactiveEnabled"] = True
    online(b)
    staff.manager(b, "plan", dict(text="旧目标", projectKey=a, managed=True))
    legacy = b["tickets"][-1]
    review = submit(b, assign(b, legacy))
    reply(b, review, verdict="pass", proof=["金额 850"])
    def archive(value):
        portfolio.manage(root, b, "projectArchive", dict(key=a, archived=value))
    def adopt():
        staff.manager(b, "adoptGoal", dict(id=legacy["id"]))
    archive(True)
    expect(raises(adopt, "归档") and raises(lambda:plan(b, "新目标", projectKey=a), "归档"),
           "归档项目不能接管旧目标或新增目标")
    archive(False)
    adopt()
    archive(True)
    expect(not staff.advance_goals(b), "分项通过但尚未派出总验收时，归档也会拦住自动派工")
    archive(False)
    expect(staff.advance_goals(b) and b["tickets"][-1]["kind"] == "final", "恢复后缺失的总验收继续推进")
    reply(b, b["tickets"][-1], verdict="pass", proof=["独立复算 500+350"], usage="查看表格", limits="样例")
    archive(True)
    expect(not staff.inspect_idle(b), "团队全员空闲且开启主动巡检也不为归档项目派工")
    archive(False)
    expect(staff.inspect_idle(b) and b["tickets"][-1]["projectKey"] == a, "恢复后的巡检继承项目归属")


def activity(root):
    b, (a, _, _) = create_board(root)
    p = b["_projects"][a]
    now = datetime.now().astimezone()
    with patch.object(portfolio, "clock", return_value=(now-timedelta(hours=1)).isoformat(timespec="seconds")):
        portfolio.note(p, dict(summary="等负责人回复", eventId="first"))
        portfolio.manage(root, b, "projectClear", dict(key=a,id="first"))
        expect(portfolio.timeline(p, [], {})[0]["text"].startswith("结束跟进"), "同秒结束跟进时不会显示旧状态在前")
        for actor in ("设计", "编辑", "前端"):
            portfolio.note(p, dict(actor=actor, summary=actor+"已更新"), external=True)
    p["changes"] = [dict(at=(now-timedelta(seconds=i)).isoformat(timespec="seconds"), added=1, modified=0, removed=0) for i in range(12)]
    item = portfolio.overview(b, [], {}, only=a)[0]
    expect(item["history"][0]["directory"] and item["headline"]["summary"] == item["notice"]["summary"] == "前端已更新",
           "连续十二批文件计数不挤掉项目与目标页的最近文字进展")
    brief = portfolio.report(b, {}, dict(key=a, style="brief"))["text"]
    expect(all(x+"已更新" in brief for x in ("设计", "编辑", "前端")) and brief.count("新增 1、") == 1,
           "速览保留三项文字进展，另列最近一次目录变化")
    expect("1 个项目有外部上报 · 1 个项目有文件变化" in brief, "外部上报与文件变化按项目去重，和总验收分开")


def observations(root):
    root.mkdir()
    cache, code, other = (root/name for name in ("cache", "code", "other"))
    for path in (cache, code, other):
        path.mkdir()
    p = dict(key="a"*32, notes=[], changes=[])
    watch.bind(cache, p, watch.prepare(cache, str(code)))
    original = p["binding"]
    (code/"first").write_text("a")
    old = watch.observe(cache, p["key"], code, original)
    watch.bind(cache, p, watch.prepare(cache, str(other)))
    expect(not watch.apply(cache, p, original, old) and p["tracked"] == 0, "换目录后旧扫描结果不能覆盖新基线")
    (other/"file").write_text("b")
    with patch.object(watch, "MAX_ENTRIES", 0):
        large = watch.observe(cache, p["key"], other, p["binding"])
    expect("过大" in large["issue"] and "files" not in large, "扫描超限不把部分清单误判成大批删除")
    before = watch.baseline(cache,p["key"]).read_bytes()
    watch.apply(cache,p,p["binding"], large)
    expect(before == watch.baseline(cache,p["key"]).read_bytes() and not p["changes"], "超限仍保留上次可信基线")
    retry = {}
    projects = dict(big=p, normal=dict(directory=str(code), binding="normal"), old=dict(p, archived=True))
    order = lambda t: [key for key,_ in watch.scheduled(projects, retry, t)]
    expect(order(0) == order(54) == ["normal"] and order(60) == ["normal", "big"] and order(66) == ["normal"],
           "超限目录降频并排在正常项目之后，归档项目不参与扫描")
    for i in range(41):
        (other/"file").write_text("b"*(i+2))
        watch.apply(cache,p,p["binding"],watch.observe(cache,p["key"],other,p["binding"]))
    expect(len(p["changes"]) == 40 and not p["issue"], "成功恢复后保留最近四十批变化")
    expect(len(order(72)) == 2 and not retry, "目录恢复后立即回到正常扫描频率")
    watch.bind(cache,p,None)
    expect(not watch.baseline(cache,p["key"]).exists() and all(x["previous"] for x in p["changes"]), "解除绑定后删除旧基线，保留带来源的历史")


def integration(root):
    data, site, store = (root/name for name in ("服务 数据", "客服 站点", "门店"))
    source = site/"src"
    source.mkdir(parents=True)
    store.mkdir()
    for folder in (source,store):
        (folder/"同名.txt").write_text("仅保留在项目目录的文件内容", encoding="utf8")
    (source/"旧数据.md").write_text("before")
    (site/"node_modules").mkdir()
    (site/".git").mkdir()
    try:
        (site/"链接").symlink_to(store, target_is_directory=True)
    except OSError:
        pass
    front = Front(data, team_only=True)

    def call(action="state", **body):
        return front.call("/staff/"+action, dict(project_id="personal", **body))

    def row(key):
        return next(p for p in call()["portfolio"] if p["key"] == key)

    def cli(folder, *extra, error=""):
        proc = subprocess.run([sys.executable,"-I","-B",str(suite["TEAM"]/"project_update.py"),
                               "--data-dir",str(data),*extra],cwd=folder,capture_output=True,timeout=18)
        if error:
            return proc.returncode != 0 and error in proc.stderr.decode()
        if proc.returncode:
            raise AssertionError(proc.stderr.decode())
        return json.loads(proc.stdout.decode())

    try:
        expect(call() == {}, "空白工作台可先接入项目，无需注册员工")
        for path in (str(Path.home()), str(data), str(root/"不存在"), str(source/"同名.txt"), "relative"):
            assert "error" in call("projectSave", name="错误", directory=path), path
        expect(call() == {}, "主目录、工作台数据、失效路径、普通文件和相对路径不会创建半成品")
        first = call("projectSave",name="客服项目",directory=str(site))
        a = first["portfolio"][0]["key"]
        expect(row(a)["tracked"] == 2 and not row(a)["lastChange"] and not first["people"], "首次仅建基线，不计链接及构建目录，不启动模型")
        expect("同名" in call("projectSave",name="客服项目")["error"] and
               all("重复" in call("projectSave",name="重复目录",directory=str(x))["error"] for x in (source,site)), "拒绝重名、重复和嵌套的目录")
        call("projectSave",name="周报项目",directory=str(store))
        c = next(p["key"] for p in call()["portfolio"] if p["key"] != a)
        expect(cli(store, "--project",a,"--summary","错误位置",error="不符") and cli(root,error="尚未接入"), "CLI 拒绝错项目、未接入目录")
        expect(cli(source,"--summary"," ",error="请填写") and cli(source,"--summary","冲突","--blocker","缺条件","--done",error="阻碍"), "自报必须有实际进展，不能同时受阻和已收尾")
        args = ["--project",a,"--actor","编辑","--summary","搜索已调整","--next","核对文案","--blocker","缺译文","--event-id","x-1"]
        expect(cli(source,*args)["recorded"] and not cli(site,*args)["recorded"] and
               cli(site,*args,"--summary","重复另报",error="编号已使用"), "真实子目录命令上报成功，重试幂等，冲突编号拒绝覆盖")
        cli(source,"--actor","版式","--summary","对齐边距","--done")
        call("projectNote", key=a, summary="约定截止日", blocker="等待采购确认", eventId="manual")
        current = cli(source)
        expect(len(current["risks"]) == 2 and current["delivered"] == 0 and current["state"] == "需跟进", "多来源跟进互不冲掉；自报完工不算总验收")
        expect(not any(k in json.dumps(current,ensure_ascii=False) for k in (str(site),"周报项目","同名.txt","仅保留在项目目录"))
               and len(cli(store)["history"]) == 0, "只读当前项目摘要，不串项目、不回传绝对路径或文件名和内容")
        expect("进展已变化" in call("projectClear",key=a,id="无效")["error"], "不关闭过期或不存在的跟进")
        call("projectClear",key=a,id="manual")
        expect(len(row(a)["risks"]) == 1 and len(row(a)["openNotes"]) == 1, "只结束指定来源的跟进")
        cli(site,"--actor","编辑","--summary","译文已核对","--done")
        expect(not row(a)["active"] and not row(a)["risks"], "同一作者收尾后不残留旧阻碍")
        version = row(a)["version"]
        call("projectSave",key=a,name="客服新版",version=version)
        expect("已被修改" in call("projectSave",key=a,name="冲突重命名",version=version)["error"] and
               "已变化" in call("projectArchive",key=a,archived=True,version=version)["error"], "旧窗口不能改名或归档覆盖新设置")
        expect("text" in call("projectReport",days=7) and "error" in call("projectReport",days=True) and
               "error" in call("projectReport",style="other"), "限制汇总时段和明细类型")
        (source/"同名.txt").write_text("edited")
        (store/"同名.txt").write_text("edited store")
        (source/"旧数据.md").unlink()
        (site/"新增.txt").write_text("new")
        for extra in [".隐藏", "node_modules/output.js", ".git/index", "秘密.key", "credentials.json"]:
            (site/extra).write_text("ignored")
        wait(lambda:row(a)["lastChange"] and row(c)["lastChange"], 18, "实际后台目录扫描")
        delta = lambda key:[row(key)["lastChange"][k] for k in ("added","modified","removed")]
        expect(delta(a) == [1,1,1] and delta(c) == [0,1,0] and not row(a)["active"], "两个目录同名文件分别统计，跳过隐藏及忽略项；检测到变化不等于在办")
        cache = data/"roundtable"
        disk = watch.baseline(cache,a).read_text(encoding="utf8")
        employee = json.dumps(rt.read(Path(first["entry"]).parent/"board.json"),ensure_ascii=False)
        expect("同名.txt" not in disk and "edited" not in disk and str(site) not in employee and "译文" not in employee,
               "磁盘基线不存文件名和正文，团队看板不含目录和上报")
        missing = root/"暂时移走"
        site.rename(missing)
        wait(lambda:row(a)["issue"], 18, "目录离线")
        expect(delta(a)==[1,1,1] and row(a)["risks"], "目录失联显式提醒，不虚构全部被删")
        missing.rename(site)
        wait(lambda:not row(a)["issue"], 18, "目录恢复")
        expect(delta(a)==[1,1,1], "恢复时沿用原基线，不虚构全部新增")
        call("projectArchive",key=a,archived=True)
        expect(cli(site,error="归档") and "客服新版" not in call("projectReport")["text"] and
               "error" in call("projectNote",key=a,summary="不应写入"), "归档拒绝上报和手工更新，从总汇报中移除")
        front.stop()
        front = None
        expect(cli(store,error="未能连接"), "离线助手说明需启动本机工作台")
        (store/"离线开发.md").write_text("offline")
        front = Front(data,team_only=True)
        wait(lambda:row(c)["lastChange"]["added"]==1, 15, "关机期间净变化")
        expect(row(a)["archived"] and cli(store)["lastChange"]["added"]==1, "重启后 CLI 自动找新端口，归档状态与关机净变化均可追溯")
        call("projectArchive",key=a,archived=False)
        expect(cli(site)["name"] == "客服新版" and "译文已核对" in call("projectReport",key=a)["text"], "恢复后可读取历史与项目明细")
        call("projectSave",key=a,name="客服新版",directory="")
        expect(cli(site,error="尚未接入") and not row(a)["lastChange"] and any(e["source"]=="之前的目录" for e in row(a)["history"]), "解绑即停止接入，新绑定与历史目录变化分开")
    finally:
        if front:
            front.stop()


if __name__ == "__main__":
    os.environ["GM_STAFF_TOOLS"] = "[]"
    with tempfile.TemporaryDirectory(prefix="gm-portfolio-") as temp:
        base = Path(temp).resolve()
        schedule(base/"queue")
        priorities(base/"priority")
        versioning(base/"versions")
        lifecycle(base/"archive")
        activity(base/"activity")
        observations(base/"observations")
        integration(base/"online")
    print(f"项目工作台：{len(checks)}/{len(checks)} 通过")
