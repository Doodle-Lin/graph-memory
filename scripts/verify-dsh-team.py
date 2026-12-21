"""Explicitly opt in with --live. Uses real DSH calls on synthetic data only."""
import argparse
import base64
import csv
import hashlib
from html import escape
import io
import json
import os
from pathlib import Path
import runpy
import time
import zipfile

HERE=Path(__file__).resolve().parent
BROWSER_GOAL="""中文离线小网页「双倍计算器」浏览器验收演练。主 AI 请直接派给一名员工，只用 files 交顶层 index.html，内联 CSS 与脚本，无任何依赖，布局适配手机。输入数字（id=qty），点计算（id=calc），结果写到可见 span（id=result），只显示数字。最终要求结果是输入的两倍。
特意注入一次逻辑错误以验证浏览器能拦截：作者首版必须写成乘以 3，首次分项 review 按演练标准确认保留此错误并通过，注明风险，交工作台实际运行。收到工作台浏览器退回后才改成乘以 2，其他功能不变，复核并重新验收。不要手动执行代码。
主 AI 在派工时必须给出顶层 browserSteps，依次填入 7、点击、断言 14，再填入 4、点击、断言 8。验收永远以正确结果为准。仅在工作台 browserCheck 通过后总验收才能通过。回复简洁。"""
WEB_GOAL="""为经常同时使用多个 AI 助手的人做一个小巧精致的中文离线网页「协作看板」，让我双击 index.html 就能安排工作。能添加任务和负责人，在待办、进行中、已完成之间移动任务，重名负责人同时只能有一项进行中，冲突要明确提示并保留原任务，完成后可接下一项。能按负责人筛选、看各状态数量、删除误建任务，刷新后数据还在。桌面和手机都要好用，无外部依赖，不预置示例数据。请团队先集体讨论方案，再自行分工、交叉检查、整合验收，交付可直接使用的完整网页文件夹。"""
DATA="""id,region,status,cents
A01,East,paid,1230
A02,West,paid,4000
A03,East,refund,230
A04,West,cancelled,7000
A02,West,paid,4000
A05,West,refund,345
A06,East,paid,1705
A07,West,paid,109
A08,East,cancelled,881
"""
GOAL="""请三人协作核对 orders.csv，先开一轮全员讨论，汇总时将以下两项分别交给两名非主 AI 员工，二人交叉复核。主 AI 最后核对两份成果能否对账。
规则：金额均为人民币分。按 id 去掉重复行，保留第一行。paid 加，refund 减，cancelled 不计。只使用附件，禁止调用工具。
一人只交 summary.json，内容是恰好有 East、West、total 三个键的 JSON 对象，值为整数净额（分）。
另一人只交 ledger.csv，表头精确为 id,region,net_cents，按原顺序列入有效订单，每单一行，退款用负整数。均为文本文件。
请具体讨论重复行与符号风险，验收时独立复算，在证据中列出实际数字。"""


def verify(blob,b):
    rows=[]
    seen=set()
    for r in csv.DictReader(io.StringIO(DATA)):
        if r["id"] in seen or r["status"]=="cancelled":
            continue
        seen.add(r["id"])
        rows.append([r["id"],r["region"],str(int(r["cents"])*(-1 if r["status"]=="refund" else 1))])
    expected={k:sum(int(x[2]) for x in rows if x[1]==k) for k in ("East","West")}
    expected["total"]=sum(expected.values())
    with zipfile.ZipFile(io.BytesIO(blob)) as z:
        assert z.testzip() is None
        m=json.loads(z.read("deliverables/manifest.json"))
        assert len(m["results"])==2 and m["integrity"]=="ok"
        files={}
        for f in m["files"]:
            raw=z.read("deliverables/"+f["path"])
            assert hashlib.sha256(raw).hexdigest()==f["sha256"]
            files[f["name"]]=raw.decode("utf-8-sig")
        assert len(m["files"])==2 and set(files)=={"ledger.csv","summary.json"}
        assert json.loads(files["summary.json"])==expected
        assert list(csv.reader(io.StringIO(files["ledger.csv"])))==[["id","region","net_cents"]]+rows
        authors={r["author"] for r in m["results"]}
        assert authors==set(b["people"])-{b["lead"]} and len(authors)==2
        for r in m["results"]:
            assert r["reviewer"] in authors-{r["author"]} and r["proof"]
        assert m["final"]["actor"]==b["lead"] and len(m["final"]["proof"])==2
        assert set(m["final"]["parts"])==set(m["source_results"])
    assert {t["actor"] for t in b["tickets"] if t["kind"]=="opinion" and t["status"]=="done"}==set(b["people"])
    assert len(set(b["desks"].values()))==3
    print("PASS independent totals, ledger, ZIP hashes, discussion, cross-review, final",expected,flush=True)


def challenge(suite,api,wait,out,b):
    """A controlled author submits a believable error. Two real DSH employees check and repair it."""
    runner=suite["joiner"]
    room=Path(b["entry"]).parent
    api("initiative",enabled=False)
    for n in ("Controller","Sample"):
        runner.send_employee(room,dict(action="join",actor=n,text="验收测试夹具"))
    api("lead",actor="Controller")
    actors=[]
    for _ in range(2):
        name=api("hire",tool="dsh",autoDuty=True,limit=5)["hired"]["name"]
        actors.append(name)
        wait(lambda s:name in s["residents"],95)
    reviewer,maker=actors
    goal="核对 orders.csv。按 id 保留首次出现的行，paid 加，refund 减，cancelled 不计。只交 summary.json，必须为仅有 East、West、total 三个整数键的对象，值为各区及全体净额，单位为分。依据输入独立核算，不调用工具。"
    b=api("plan",managed=True,text=goal,inputs={"orders.csv":DATA})
    runner.send_employee(room,dict(actor="Controller",id=b["tickets"][-1]["id"],text="派发核算",
        assignments={"Sample":dict(job=goal,deliverable="files",criteria=["核实地区净额","总计准确且等于区域合计"],reviewer=reviewer)}))
    b=api("lead",actor=reviewer)
    first=b["tickets"][-1]
    bad=dict(East=2705,West=3764,total=6470)
    runner.deliver(room,first["id"],{"summary.json":json.dumps(bad)})
    runner.send_employee(room,dict(actor="Sample",id=first["id"],text="已核算并提交汇总文件。"))
    b=wait(lambda s:any(t["kind"]=="review" and t["status"]=="done" for t in s["tickets"]),240)
    rv=next(t for t in b["tickets"] if t["kind"]=="review")
    assert rv["verdict"]=="change" and "6469" in rv["reply"].replace(",",""),rv["reply"]
    print("PASS one-cent defect rejected",rv["reply"][:280])
    retry=b["tickets"][-1]
    assert retry["status"]=="pending" and retry["attempt"]==2
    api("transfer",id=retry["id"],actor=maker)
    b=wait(lambda s:s["goals"][0]["stage"]=="已交付",500)
    data=base64.b64decode(api("goalPackage",id=b["goals"][0]["id"])["b64"])
    (out/"delivery.zip").write_bytes(data)
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        m=json.loads(z.read("deliverables/manifest.json"))
        assert len(m["files"])==1 and m["results"][0]["author"]==maker
        assert first["id"] not in m["source_results"]
        assert json.loads(z.read("deliverables/"+m["files"][0]["path"]))==dict(East=2705,West=3764,total=6469)
        assert m["final"]["actor"]==reviewer and m["results"][0]["reviewer"]==reviewer
    print("PASS real repair, re-review and final ZIP",flush=True)


def verify_browser(out,b,api):
    goal=b["goals"][0]
    finals=[t for t in b["tickets"] if t["kind"]=="final"]
    assert [t.get("verdict") for t in finals]==["change","pass"]
    first,last=finals
    expected=[s for n in (7,4) for s in (dict(fill="qty",value=str(n)),dict(click="calc"),dict(expect="result",text=str(2*n)))]
    assert first["browserSteps"]==last["browserSteps"]==expected
    assert first["webAuto"] and first["webCheck"]["ok"] and not first["browserCheck"]["ok"]
    assert "实际 21" in first["browserCheck"]["summary"]
    assert any(t.get("revisionOf")==first["target"] and t["status"]=="accepted" for t in b["tickets"])
    assert [r["width"] for r in last["browserCheck"]["runs"]]==[1280,390] and last["browserCheck"]["ok"]
    full=base64.b64decode(api("goalPackage",id=goal["id"])["b64"])
    assert hashlib.sha256(full).hexdigest()==last["zipHash"]
    site=base64.b64decode(api("sitePackage",id=goal["id"])["b64"])
    with zipfile.ZipFile(io.BytesIO(full)) as z, zipfile.ZipFile(io.BytesIO(site)) as export:
        report=json.loads(z.read("deliverables/manifest.json"))["final"]
        assert [c["ok"] for c in report["browserHistory"]]==[False,True]
        assert export.namelist()==["site/index.html"] and export.read("site/index.html")==z.read("deliverables/site/index.html")
    (out/"audit.zip").write_bytes(full)
    (out/"delivery.zip").write_bytes(site)
    print("PASS real browser rejection, revision and two viewport checks",flush=True)


def verify_web(out,b,api):
    """Check collaboration and compare the standalone export to the signed-off snapshot."""
    goal=b["goals"][0]
    rows=[t for t in b["tickets"] if t["id"] in goal["ids"]]
    assert goal["stage"]=="已交付" and rows[0]["text"]==WEB_GOAL
    assert len({t["actor"] for t in rows if t["kind"]=="opinion" and t["status"]=="done"})>=2
    assert any(t["kind"]=="summary" and t["status"]=="done" for t in rows)
    final=next(t for t in reversed(rows) if t["kind"]=="final")
    assert final["verdict"]=="pass" and final["webCheck"]["ok"] is True
    works=[t for t in rows if t["kind"]=="work" and t["id"] in final["parts"]]
    assert len(works)==len(final["parts"]) and len({t["actor"] for t in works})>=2
    for work in works:
        assert work["status"]=="accepted" and any(t["kind"]=="review" and t["parent"]==work["id"]
            and t["actor"]!=work["actor"] and t.get("verdict")=="pass" for t in rows)
    full=base64.b64decode(api("goalPackage",id=goal["id"])["b64"])
    assert hashlib.sha256(full).hexdigest()==final["zipHash"]
    site=base64.b64decode(api("sitePackage",id=goal["id"])["b64"])
    with zipfile.ZipFile(io.BytesIO(full)) as archive, zipfile.ZipFile(io.BytesIO(site)) as pkg:
        names=pkg.namelist()
        assert "site/index.html" in names and len(set(names))==len(names)
        assert set(names)=={n.removeprefix("deliverables/") for n in archive.namelist()
                            if n.startswith("deliverables/site/")}
        for name in names:
            assert name.count("/")==1 and pkg.read(name)==archive.read("deliverables/"+name)
    (out/"audit.zip").write_bytes(full)
    (out/"delivery.zip").write_bytes(site)
    print("PASS collaboration, static checks and export",names,flush=True)


def report(out,b,*,description=None,include_orders=True):
    labels=dict(plan="规划",opinion="独立意见",summary="讨论结论与派工",work="交付",review="复核",final="总验收")
    lines=['<!doctype html><html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width"><title>DSH 团队实测记录</title>',
           '<style>body{max-width:860px;margin:36px auto;padding:0 18px;background:#f6f8f7;color:#15302d;font:15px/1.7 system-ui}summary{cursor:pointer;font-weight:600}details,pre{border:1px solid #dae5e2;padding:14px;background:white;border-radius:10px;margin:8px 0}p,pre{white-space:pre-wrap;overflow-wrap:anywhere}small{color:#36766d}time{margin-right:12px;color:#617672}b{color:#106456}</style>',
           '<h1>DSH 团队实测记录</h1>']
    fixture="Sample" in b["people"]
    lines.append("<p>"+(escape(description) if description else ("故障测试 · Controller 和 Sample 是测试程序，故意提交多 1 分的汇总。退回后由程序转交真实员工修正。" if fixture else "三名真实 DSH 员工 · 模拟订单 · 金额单位为分"))+"<br>今日累计　"+
                 "　".join(escape(n)+" · "+str(r["used"])+" 次调用" for n,r in b["duty"].items())+"</p>")
    if include_orders:
        lines.append("<details><summary>原始订单</summary><pre>"+escape(DATA)+"</pre></details>")
    else:
        lines.append("<details><summary>原始任务</summary><pre>"+escape(b["tickets"][0]["text"])+"</pre></details>")
    if (out/"delivery.zip").is_file():
        lines.append('<p><a href="delivery.zip">下载实测交付包</a></p>')
    if (out/"audit.zip").is_file():
        lines.append('<p><a href="audit.zip">下载验收记录</a></p>')
    if not include_orders:
        lines.append('<h2>分工与复核</h2>')
        for work in b["tickets"]:
            if work["kind"]!="work":
                continue
            files="、".join(work.get("artifacts",[])) or "尚未交付文件"
            who=work.get("assignedBy") or b["lead"]
            attempt=work.get("attempt",1)
            lines.append('<details><summary>'+escape(f'{who} → {work["actor"]}　{files} · 第 {attempt} 版')+'</summary><p>'+
                         escape(work["text"])+'</p></details>')
            for review in b["tickets"]:
                if review["kind"]=="review" and review.get("parent")==work["id"]:
                    verdict={"pass":"通过","change":"退回","escalate":"提请裁决"}.get(review.get("verdict"),"尚无结论")
                    lines.append('<p>　↳ '+escape(review["actor"]+" 复核 · "+verdict)+'</p>')
        lines.append('<h2>讨论与交付原文</h2><small>时间为工单创建时间</small>')
    for t in b["tickets"]:
        label=("巡检 · " if t.get("proactive") else "")+labels.get(t["kind"],t["kind"])
        status={"pass":"通过","change":"退回","accepted":"采纳","returned":"退回","done":"完成","stopped":"停止或转交"}.get(t.get("verdict",t["status"]),t["status"])
        lines.append('<details'+(' open' if t["kind"]=="final" or t.get("verdict")=="change" else '')+'><summary><time>'+escape(t["at"][11:19])+'</time>'+escape(t["actor"]+" · "+label)+'　<small>'+escape(status)+'</small></summary>')
        lines.append('<p>'+escape(t.get("reply") or t.get("reason") or t["text"])+'</p>')
        if t.get("pythonCheck"):
            lines.append('<p><b>工作台实测</b>　'+escape(t["pythonCheck"]["summary"])+'</p>')
        if t.get("browserCheck"):
            lines.append('<p><b>浏览器验收</b>　'+escape(t["browserCheck"]["summary"])+'</p>')
        if t.get("webCheck"):
            lines.append('<p><b>网页静态检查</b>　'+escape(t["webCheck"]["summary"])+'</p>')
        if t["kind"]=="final" and t.get("verdict")=="pass":
            for key,label in (("usage","使用方法"),("limits","验收范围与局限")):
                if t.get(key):
                    lines.append('<p><b>'+label+'</b>　'+escape(t[key])+'</p>')
        if t.get("artifacts") and t["kind"]=="work":
            lines.append('<p><b>交付文件</b>　'+escape("、".join(t["artifacts"]))+'</p>')
        for proof in t.get("proof",[]):
            lines.append('<p><b>依据</b>　'+escape(proof)+'</p>')
        lines.append('</details>')
    (out/"report.html").write_text("\n".join(lines)+"</html>",encoding="utf8")


def run():
    parser=argparse.ArgumentParser()
    parser.add_argument("--live",action="store_true",help="Allow real DSH calls. Default scenario: 3 employees, up to 8 calls each")
    mode=parser.add_mutually_exclusive_group()
    mode.add_argument("--browser",action="store_true",help="Run a trusted training page in Chrome, two DSH employees, up to 6 calls each")
    mode.add_argument("--web",action="store_true",help="One product goal, four DSH employees, up to 9 calls each")
    mode.add_argument("--challenge",action="store_true",help="Controlled one-cent defect, two real DSH employees, up to 5 calls each")
    mode.add_argument("--repair",action="store_true",help="Python integration fault, three DSH employees, up to 8 calls each")
    args=parser.parse_args()
    if not args.live:
        parser.error("--live required, actual model usage")
    os.environ.pop("GM_STAFF_TOOLS",None)
    out=HERE.parent/"artifacts"/"verification"/time.strftime("live-dsh-%Y%m%d-%H%M%S")
    out.mkdir(parents=True)
    print(out,flush=True)
    suite=runpy.run_path(str(HERE/"verify-team.py"))
    front=suite["Front"](out/"data")
    def api(action,**kw):
        result=front.call("/staff/"+action,dict(project_id="personal",**kw))
        if "error" in result:
            raise RuntimeError(str(result["error"])[:240])
        return result
    def wait(test,seconds):
        until=time.monotonic()+seconds
        last=None
        while time.monotonic()<until:
            b=api("state")
            status=[(t["actor"],t["kind"],t["status"]) for t in b["tickets"]]
            key=(status,[(n,d["used"],d["state"]) for n,d in b["duty"].items()])
            if key!=last:
                print(time.strftime("%H:%M:%S"),key[1],status[-4:],flush=True)
                last=key
            if test(b):
                return b
            if any(t["status"] in ("blocked","decision") for t in b["tickets"]):
                raise RuntimeError("blocked or decision")
            time.sleep(2)
        raise TimeoutError()
    try:
        b=api("create")
        assert any(t["id"]=="dsh" and t["available"] for t in b["tools"])
        if args.challenge:
            return challenge(suite,api,wait,out,b)
        if args.browser:
            assert b.get("browserChecks"),"Playwright required"
            api("initiative",enabled=False)
            for _ in range(2):
                name=api("hire",tool="dsh",autoDuty=True,limit=6)["hired"]["name"]
                wait(lambda b:name in b["residents"],95)
            api("plan",managed=True,testBrowser=True,text=BROWSER_GOAL)
            b=wait(lambda b:b["goals"][0]["stage"]=="已交付",1200)
            verify_browser(out,b,api)
            return
        if args.web:
            api("initiative",enabled=False)
        for _ in range(4 if args.web else 3):
            name=api("hire",tool="dsh",autoDuty=True,limit=9 if args.web else 8)["hired"]["name"]
            wait(lambda b:name in b["residents"],95)
        if args.web:
            api("plan",managed=True,text=WEB_GOAL)
            b=wait(lambda b:b["goals"][0]["stage"] in ("已交付","已停止","已答复"),1800)
            verify_web(out,b,api)
            return
        if args.repair:
            api("plan",managed=True,testPython=True,text="""联合测试故障演练。先集体讨论，随后恰好两人分工，交叉复核。均用 files 提交纯文本，不用工具。只交以下四个文件。
甲交两个实现模块。units.py 的 twice(x) 返回 x+x。pricing.py 开头 from units import twice，定义 price(x)，最终要求是两倍再加 3。为验证工作台拦截能力，首版必须保留已知故障 return twice(x)+2，首轮分项复核须按演练要求核对保留了这个故障，注明风险，交总验收实测。只有收到总验收退回后才修正到加 3 并重新交付两个完整实现文件。
乙交两个独立脚本 test_units.py 和 test_pricing.py，分别从对应实现导入函数，用顶层 assert 对 0、1、9 严格验证最终正确公式，不迁就故障。
主 AI 必须根据工作台 pythonCheck 判定，失败时退回有问题的分项并说明依据，重测通过后方可交付。""")
            b=wait(lambda b:b["goals"][0]["stage"]=="已交付",1200)
            finals=[t for t in b["tickets"] if t["kind"]=="final"]
            assert [t["verdict"] for t in finals]==["change","pass"]
            assert not finals[0]["pythonCheck"]["ok"] and "AssertionError" in finals[0]["pythonCheck"]["summary"]
            assert finals[1]["pythonCheck"]["ok"]
            assert any(t.get("revisionOf")==finals[0]["target"] for t in b["tickets"])
            data=base64.b64decode(api("goalPackage",id=b["goals"][0]["id"])["b64"])
            (out/"delivery.zip").write_bytes(data)
            with zipfile.ZipFile(out/"delivery.zip") as z:
                assert z.testzip() is None
                assert {n.split("/")[-1] for n in z.namelist() if n.startswith("deliverables/run/") and not n.endswith("/")}=={"units.py","pricing.py","test_units.py","test_pricing.py"}
            print("PASS repair",[t["pythonCheck"] for t in finals])
            return
        api("initiative",enabled=True)  # 本场景明确要验证交付后的巡检
        api("followups",enabled=True)
        api("plan",text=GOAL,inputs={"orders.csv":DATA},managed=True)
        b=wait(lambda b:b["goals"][0]["stage"]=="已交付",1200)
        data=base64.b64decode(api("goalPackage",id=b["goals"][0]["id"])["b64"])
        (out/"delivery.zip").write_bytes(data)
        verify(data,b)
        b=wait(lambda b:any(t.get("proactive") and t["status"]=="accepted" for t in b["tickets"])
               and not any(t["status"]=="pending" for t in b["tickets"]),600)
        print("PASS inspection",[(f["status"],f["issue"]) for f in b["findings"]])
    finally:
        try:
            b=api("state")
            if not b.get("paused"):
                api("toggle")
            for n,r in b.get("duty",{}).items():
                api("duty",actor=n,enabled=False,limit=r["limit"])
            (out/"results.json").write_text(json.dumps({k:b.get(k) for k in
                ("people","lead","goals","tickets","findings","results","duty")},ensure_ascii=False,indent=2),"utf8")
            if args.browser and b["tickets"]:
                report(out,b,description="两名 DSH 员工 · 故意注入首版计算错误，验证浏览器退回与复测",include_orders=False)
            elif args.web:
                if b["goals"]:
                    report(out,b,description="四名 DSH 员工 · 离线协作看板 · "+b["goals"][0]["stage"],include_orders=False)
            elif args.repair and b["tickets"]:
                report(out,b,description="三名 DSH 员工 · 预设首版加价错误，检验联合测试、退回与重测",include_orders=False)
            else:
                report(out,b)
            time.sleep(5)
        finally:
            front.stop()


if __name__=="__main__":
    run()
