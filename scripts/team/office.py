"""Coordinator-owned membership directories and append-only delivery snapshots."""
import io
import json
import re
import shutil
import tempfile
import uuid
import zipfile
from pathlib import Path

import evidence
import roundtable as rt


def directory(parent, name):
    rt.require(isinstance(name,str) and re.fullmatch(r"[\w-]{1,100}",name),"目录编号无效")
    path=rt.child(parent,name)
    path.mkdir(exist_ok=True)
    return path


def enroll(room,b,name):
    rt.require(re.fullmatch(r"[\w-]{1,32}",name),"员工名无效")
    key=name+"-"+uuid.uuid4().hex[:12]
    home=directory(directory(room,"members"),key)
    for part in ("jobs","memory","scratch"):
        directory(home,part)
    rt.write(home/"profile.json",dict(actor=name,role=b["people"][name],joined=rt.clock()))
    b.setdefault("desks",{})[name]=key


def retire(room,b,name):
    key=b.get("desks",{}).get(name)
    if key:
        home=rt.child(directory(room,"members"),key)
        dest=rt.child(directory(room,"former"),key)
        if home.exists():
            rt.require(not dest.exists(),"离职目录已存在")
            rt.rename(home,dest)
        b["desks"].pop(name)


def home_path(room,b,name):
    key=b.get("desks",{}).get(name)
    rt.require(isinstance(key,str) and re.fullmatch(r"[\w-]+-[a-f0-9]{12}",key),"员工工作区不存在")
    home=rt.child(rt.child(room,"members"),key)
    rt.require(home.is_dir(),"员工工作区不可用")
    return home


def job_path(room,b,t):
    home=home_path(room,b,t["actor"])
    rt.require(re.fullmatch("[0-9a-f]{32}",t["id"]),"工单编号错误")
    return rt.child(rt.child(home,"jobs"),t["id"])


def prepare(room,b):
    """Only touch new/changed records. Old completed tickets have no membership identity."""
    changed=False
    for name in b["people"]:
        if name not in b.get("desks",{}):
            enroll(room,b,name)
            changed=True
    for t in b["tickets"]:
        if t["actor"] not in b["people"]:
            continue
        key=b["desks"][t["actor"]]
        if t.get("desk")!=key and t["status"] not in ("pending","blocked"):
            continue
        stamp=[key,t["status"],t["updated"],t.get("retry",0)]
        if b.setdefault("_filed",{}).get(t["id"])==stamp:
            continue
        path=job_path(room,b,t)
        path.mkdir(exist_ok=True)
        t["desk"]=key
        rt.write(rt.child(path,"ticket.json"),t)
        if t["kind"]=="work" and t["status"] in ("returned","accepted","decision"):
            memory=directory(home_path(room,b,t["actor"]),"memory")
            rt.write(rt.child(memory,t["id"]+".json"),dict(
                job=t["text"],status=t["status"],at=t["updated"],criteria=t.get("criteria",[]),
                outcome=t.get("decision") or t.get("reason",""),release=t.get("release","")))
        b["_filed"][t["id"]]=stamp
        changed=True
    return changed


def snapshot(room,t,base,parent,name):
    """Publish the exact validated bytes once, never follow links or overwrite a delivery."""
    files,reports=evidence.inspect(room,t["id"],base=base,binary=True)
    rt.require(files,"请先交付文件，无法完成时报告 blocked")
    if "artifacts" in t:
        rt.require(t["artifacts"]==reports,"交付物已被修改，无法归档")
    target=rt.child(parent,name)
    if not target.exists():
        with tempfile.TemporaryDirectory(dir=parent) as tmp:
            stage=Path(tmp)/"snapshot"
            for filename,data in files.items():
                out=stage/filename
                rt.require(out.resolve().is_relative_to(stage.resolve()),"文件路径越界")
                out.parent.mkdir(parents=True,exist_ok=True)
                with out.open("xb") as stream:
                    stream.write(data)
            rt.rename(stage,target)
    _,published=evidence.inspect(room,t["id"],base=target)
    rt.require(published==reports,"已有不同版本，禁止覆盖")
    return reports


def submit(room,b,t):
    draft=rt.child(job_path(room,b,t),"draft")
    if draft.exists():
        return snapshot(room,t,draft,rt.child(room,"output"),t["id"])
    # Compatible with file-mode clients that already published to output/<ticket>.
    return evidence.inspect(room,t["id"])[1]


def release(room,t):
    """验收通过后归档正式成果并写清单；重复调用幂等，追加写入不覆盖。

    成果落 results/<日期-作者-工单>/：文件交付放原样快照；只有文本说明（含 branch
    的提交说明）时把说明落成 delivery.md，使文本交付也有稳定可读的文件与校验和；
    既无文件又无文字的空结果也成功写清单（files 为空），不报错。
    清单放在 results/<名称>.json（快照目录之外），不污染交付文件清单，也不改
    artifacts 与 evidence.verified 的语义。
    """
    actor=t.get("actor","")
    day=(t.get("at") or "")[:10]
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}",day):
        day=rt.clock()[:10]
    name=t.get("release") or (day+"-"+actor+"-"+t["id"])
    rt.require(re.fullmatch(r"[0-9-]{10}-[\w-]+-[0-9a-f]{32}",name),"成果目录无效")
    base=directory(room,"results")
    target=rt.child(base,name)
    mpath=rt.child(base,name+".json")
    already=target.is_dir() or mpath.exists()
    if not already:
        if "artifacts" not in t:
            # 旧看板的已采纳工单没有交付清单：能读到 output 文件就补记，读不到不报错。
            _files,reports=evidence.inspect(room,t["id"])
            if reports:
                t["artifacts"]=reports
        artifacts=t.get("artifacts") or {}
        reply=t.get("reply","") if isinstance(t.get("reply"),str) else ""
        text_only=(not artifacts) or (
            set(artifacts)=={"delivery.md"}
            and t.get("deliverable")!="files"
            and bool(reply.strip())
            and artifacts["delivery.md"].get("sha256")==evidence.digest(reply.encode("utf8")))
        if artifacts and not text_only:
            snapshot(room,t,None,base,name)
        elif reply.strip():
            with tempfile.TemporaryDirectory(dir=base) as tmp:
                stage=Path(tmp)/"snapshot"
                stage.mkdir()
                data=reply.encode("utf8")
                with (stage/"delivery.md").open("xb") as stream:
                    stream.write(data)
                rt.rename(stage,target)
            path=rt.child(target,"delivery.md")
            rt.require(path.is_file() and not path.is_symlink(),"已有不同版本，禁止覆盖")
            data=path.read_bytes()
            rt.require(data==reply.encode("utf8"),"已有不同版本，禁止覆盖")
            # detail 用与 evidence.inspect 相同的格式，归档后 evidence.verified 才能逐项一致。
            t["artifacts"]={"delivery.md":dict(sha256=evidence.digest(data),size=len(data),
                                               ok=True,detail=evidence.check_file("delivery.md",reply))}
    t["release"]=name
    t.setdefault("releasedAt",rt.clock())
    files=[dict(name=key,**value) for key,value in sorted((t.get("artifacts") or {}).items())]
    deliverable=t.get("deliverable") or ""
    if deliverable in ("text","files","branch"):
        delivery=deliverable
    elif not files:
        delivery="none"
    elif set(t.get("artifacts") or {})=={"delivery.md"}:
        delivery="text"
    else:
        delivery="files"
    manifest=dict(
        release=name,id=t["id"],actor=actor,author=actor,
        at=t.get("at",""),acceptedAt=t["releasedAt"],
        task=t.get("task",""),title=((t.get("text") or "").splitlines() or [""])[0][:120],
        goal=t.get("goal",""),criteria=list(t.get("criteria",[])),
        proof=list(t.get("proof",[])),reviewer=t.get("reviewer",""),
        deliverable=deliverable,delivery=delivery,
        reply=t.get("reply","") if isinstance(t.get("reply"),str) else "",
        files=files)
    if mpath.exists():
        rt.require(not mpath.is_symlink() and mpath.is_file(),"成果清单不可用")
        old=rt.read(mpath)
        rt.require(isinstance(old,dict) and old.get("release")==name and old.get("id")==t["id"],
                   "已有不同版本，禁止覆盖")
    else:
        rt.write(mpath,manifest)
    return manifest


def _result_files(manifest,artifacts):
    raw=manifest.get("files") if isinstance(manifest,dict) else None
    source=raw if isinstance(raw,list) else [
        dict(name=key,**value) for key,value in sorted(artifacts.items())
        if isinstance(value,dict)]
    files=[]
    for item in source:
        if not isinstance(item,dict) or not isinstance(item.get("name"),str):
            continue
        size=item.get("size",item.get("bytes",0))
        files.append(dict(name=item["name"],size=size,bytes=size,
                          sha256=item.get("sha256",""),ok=item.get("ok",True),
                          detail=item.get("detail","")))
    return files


def result_entry(room,t,reviewer=""):
    """把一条 accepted work 整理成对外稳定的成果条目（旧数据缺字段时给安全默认）。"""
    release=t.get("release","") if isinstance(t.get("release"),str) else ""
    results_dir=room/"results"
    manifest=None
    if release and re.fullmatch(r"[0-9-]{10}-[\w-]+-[0-9a-f]{32}",release) and results_dir.is_dir():
        mpath=rt.child(results_dir,release+".json")
        if mpath.is_file() and not mpath.is_symlink():
            try:
                data=rt.read(mpath)
                if isinstance(data,dict):
                    manifest=data
            except (OSError,ValueError):
                manifest=None
    artifacts=t.get("artifacts") if isinstance(t.get("artifacts"),dict) else {}
    files=_result_files(manifest,artifacts)
    actor=t.get("actor","")
    title=manifest.get("title") if manifest else ""
    if not isinstance(title,str) or not title:
        title=((t.get("text") or "").splitlines() or [""])[0][:120]
    delivery=manifest.get("delivery") if manifest else None
    if delivery not in ("files","text","branch","none"):
        deliverable=t.get("deliverable") or ""
        if deliverable in ("text","files","branch"):
            delivery=deliverable
        elif not files:
            delivery="none"
        elif set(artifacts)=={"delivery.md"}:
            delivery="text"
        else:
            delivery="files"
    accepted=(manifest.get("acceptedAt") if manifest else "") or t.get("releasedAt") or t.get("updated","")
    text=manifest.get("reply") if manifest and isinstance(manifest.get("reply"),str) else (t.get("reply","") or "")
    entry=dict(
        name=release,release=release,
        ticket=t["id"],ticket_short=t["id"][:8],id=t["id"],
        actor=actor,author=actor,
        at=(manifest.get("at") if manifest else "") or t.get("at",""),
        accepted_at=accepted,acceptedAt=accepted,
        task=t.get("task",""),title=title,goal=t.get("goal",""),
        criteria=list(t.get("criteria",[])),proof=list(t.get("proof",[])),
        reviewer=(manifest.get("reviewer") if manifest else "") or t.get("reviewer","") or reviewer,
        delivery=delivery,text=text,files=files,
        path=("results/"+release) if release else "",
        dir=("results/"+release) if release else "",
        manifest=("results/"+release+".json") if manifest else "",
        archived=bool(release),hasFiles=bool(files),proactive=bool(t.get("proactive")))
    return entry


def results(room,b):
    """对外稳定的正式成果列表：最新验收在前；空结果返回 []，不读坏旧看板。"""
    passed={}
    for t in b.get("tickets",[]):
        if t.get("kind")=="review" and t.get("verdict")=="pass" and t.get("parent"):
            passed[t["parent"]]=t.get("actor","")
    entries=[]
    for t in reversed(b.get("tickets",[])):
        if t.get("kind")=="work" and t.get("status")=="accepted":
            entries.append(result_entry(room,t,passed.get(t["id"],"")))
    return entries


PACKAGE_NAME="deliverables"
PACKAGE_ZIP="deliverables.zip"


def package_state(room,b):
    """交付包摘要（只读，不创建任何东西）：给界面显示是否已整理、是否落后于最新成果。"""
    entries=results(room,b)
    source_ids=[e["ticket"] for e in entries]
    folder=rt.child(room,PACKAGE_NAME)
    mpath=rt.child(folder,"manifest.json")
    zpath=rt.child(room,PACKAGE_ZIP)
    state=dict(ready=False,name=PACKAGE_NAME,dir=PACKAGE_NAME,zip="",zip_bytes=0,
               generated_at="",generated_by="",count=0,results=0,stale=False,
               files=[],note="")
    if mpath.is_file() and not mpath.is_symlink():
        try:
            m=rt.read(mpath)
        except (OSError,ValueError):
            m=None
        if isinstance(m,dict):
            built=[x for x in (m.get("source_results") or []) if isinstance(x,str)]
            files=[]
            for x in (m.get("files") or []):
                if not isinstance(x,dict):
                    continue
                files.append(dict(path=str(x.get("path","")),name=str(x.get("name","")),
                                  bytes=int(x.get("bytes",x.get("size",0)) or 0),
                                  sha256=str(x.get("sha256","")),author=str(x.get("author","")),
                                  ticket=str(x.get("ticket","")),note=str(x.get("note",""))))
            state.update(ready=True,generated_at=str(m.get("generated_at","")),
                         generated_by=str(m.get("generated_by","")),
                         count=len(files),results=len(built),
                         # manifest 按验收时间升序、results() 按最新在前：只比集合，别被顺序判成过期。
                         stale=(sorted(built)!=sorted(source_ids)),files=files)
            if zpath.is_file() and not zpath.is_symlink():
                state["zip"]=PACKAGE_ZIP
                state["zip_bytes"]=zpath.stat().st_size
            if state["stale"]:
                state["note"]="有新验收的成果还没纳入交付包，建议重新整理。"
            return state
    if not entries:
        state["note"]="还没有验收通过的成果；先让团队完成并验收至少一项。"
    else:
        state["note"]="还没整理成交付包；点「整理交付包」会把全部已验收成果收进一个文件夹。"
    return state


def _package_result_files(room,entry):
    """按成果清单读出归档文件；缺失或 sha256 不符如实记下，不静默裁掉。"""
    base=rt.child(rt.child(room,"results"),entry["release"])
    out=[]
    for item in (entry.get("files") or []):
        if not isinstance(item,dict) or not isinstance(item.get("name"),str) or not item["name"]:
            continue
        name=item["name"]
        rec=dict(name=name,size=item.get("size",item.get("bytes",0)),
                 sha256=item.get("sha256",""),ok=False,data=None,note="")
        path=rt.child(base,name)
        try:
            safe=path.is_file() and not path.is_symlink() and path.resolve().is_relative_to(base.resolve())
        except OSError:
            safe=False
        if not safe:
            rec["note"]="归档文件缺失"
        else:
            data=path.read_bytes()
            rec["data"]=data
            if rec["sha256"] and evidence.digest(data)!=rec["sha256"]:
                rec["note"]="文件内容与清单 sha256 不一致"
            else:
                rec["ok"]=True
        out.append(rec)
    return out


def _clip(text,limit):
    s=str(text or "").replace("\r\n","\n").strip()
    if len(s)>limit:
        s=s[:limit]+"\n…（已截断，全文见 manifest.json 或原始记录）"
    return s


def _cell(text,limit=60):
    s=str(text or "").replace("\n"," ").replace("|","／").strip()
    return s if len(s)<=limit else s[:limit]+"…"


def site_package(blob):
    """Export only the flat site from the already verified, immutable goal ZIP."""
    prefix=PACKAGE_NAME+"/site/"
    output=io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(blob)) as source, zipfile.ZipFile(output,"w") as target:
        rt.require(prefix+"index.html" in source.namelist(),"这份交付包没有合并的网页，请下载完整交付包")
        for item in source.infolist():
            if not item.filename.startswith(prefix):
                continue
            name=item.filename[len(prefix):]
            rt.require(name not in ("", ".", "..") and not re.search(r"[/\\:]",name),"网页文件名无效")
            # Preserve the original timestamp so repeated downloads of a version agree.
            info=zipfile.ZipInfo("site/"+name,item.date_time)
            target.writestr(info,source.read(item),compress_type=zipfile.ZIP_DEFLATED)
    return output.getvalue()


def _package_readme(b,manifest):
    """人读的交付包说明：目标、团队、分工、讨论、验收成果、未完成项、局限。"""
    L=[]
    L.append("# 交付包 · "+str(manifest.get("project_title") or b.get("project_id") or "团队工作"))
    L.append("")
    L.append(f"- 生成时间：{manifest['generated_at']}（整理人：{manifest['generated_by']}）")
    L.append(f"- 包含 **{len(manifest['results'])}** 项已验收成果、**{len(manifest['files'])}** 个文件；另有 **{len(manifest['unfinished'])}** 项未完成/未验收（见第 6 节）")
    L.append("- 机器可读清单：`manifest.json`（标准、证据、每个文件的 sha256 都在里面）")
    if manifest.get("note"):
        L.append(f"- 整理说明：{_clip(manifest['note'],400)}")
    L.append("")
    L.append("## 1. 目标")
    L.append("")
    L.append(_clip(manifest.get("goal") or "（没有记录目标）",2000))
    L.append("")
    if manifest.get("final"):
        final=manifest["final"]
        L.extend(["## 总验收 · "+final["actor"],"",final["reply"],"",
                  "### 使用方法",final["usage"],"","### 限制与未验证项",final["limits"],""])
        if final.get("pythonCheck"):
            L.append("### 工作台联合测试")
            for entry in final.get("pythonHistory",[final["pythonCheck"]]):
                status="通过" if entry["ok"] else "未通过"
                L.append(f"- 第 {entry.get('attempt',1)} 轮 · {status} · {entry['summary']}")
            L.extend(["","已测试的所有 Python 文件放在 run/，请在该目录中使用。",""])
        if final.get("webCheck"):
            L.extend(["### 网页静态检查" if final.get("browserCheck") else "### 网页静态检查（未运行网页）", ""])
            for entry in final["webHistory"]:
                status={True:"通过",False:"未通过",None:"未检查"}[entry["ok"]]
                L.append(f"- 第 {entry['attempt']} 轮 · {status} · {entry['summary']}")
            L.append("")
        if final.get("browserCheck"):
            L.extend(["### 浏览器验收",""])
            for entry in final["browserHistory"]:
                L.append(f"- 第 {entry['attempt']} 轮 · {entry['summary']}")
            L.extend(["","在临时站点运行，仅覆盖以下预设步骤，不代表本地双击或真机验证。",""])
            for step in final["browserSteps"]:
                L.append("- "+json.dumps(step,ensure_ascii=False))
        if manifest.get("site"):
            note="" if final.get("browserCheck") else "工作台未自动运行网页。"
            L.extend(["请检查代码，再使用 site/index.html。files/ 下是分项原件，可能缺少其他成员提供的脚本或样式。"+note, ""])
        for item in final["proof"]:
            L.append("- "+item)
    L.append("## 2. 团队")
    L.append("")
    L.append(f"- 主 AI：{manifest['team'].get('lead') or '（待定）'}")
    for name,role in (manifest["team"].get("people") or {}).items():
        caps=manifest["team"].get("capabilities",{}).get(name) or {}
        done=[k for k in ("read","run","write") if caps.get(k)]
        access="、".join(done) if done else ("无（仍可提交文件，由工作台保存）" if caps else "未声明")
        L.append(f"- {name}：{_cell(role,80)} ｜ 本机项目权限：{access}")
    L.append("")
    L.append("## 3. 分工与交付形式")
    L.append("")
    if manifest["assignments"]:
        L.append("| 执行人 | 工作 | 交付形式 | 要求能力 | 复核人 | 工单状态 |")
        L.append("| --- | --- | --- | --- | --- | --- |")
        for a in manifest["assignments"]:
            L.append("| "+" | ".join([
                _cell(a["actor"],24),_cell(a["job"],80),_cell(a["deliverable"] or "（未指定）",16),
                _cell("、".join(a["requires"]) or "—",20),_cell(a["reviewer"] or "—",24),
                _cell(a["work_status"] or "（未找到工单）",16)])+" |")
    else:
        L.append("（没有分工记录）")
    L.append("")
    L.append("## 4. 讨论与结论")
    L.append("")
    if manifest["discussions"]:
        for i,d in enumerate(manifest["discussions"],1):
            L.append(f"### 讨论 {i}：{_cell(d['topic'],80)}")
            L.append("")
            for o in d["opinions"]:
                L.append(f"- **{o['actor']}**（{o['status']}）：{_clip(o['text'],600)}")
            if d.get("summary"):
                L.append(f"- **汇总 · {d['summary']['actor']}**：{_clip(d['summary']['text'],1200)}")
            L.append("")
    else:
        L.append("（这轮没有记录到讨论）")
        L.append("")
    L.append("## 5. 验收过的成果")
    L.append("")
    for i,r in enumerate(manifest["results"],1):
        L.append(f"### {i}) {r['title'] or '（无标题成果）'}")
        L.append("")
        L.append(f"- 作者：{r['author']} ｜ 复核人：{r['reviewer'] or '（未记录）'} ｜ 验收时间：{r['accepted_at'] or '（未记录）'} ｜ 交付形式：{r['delivery']}")
        if r.get("proactive"):
            L.append("- 类型：主动巡检成果")
        if r["files"]:
            for f in r["files"]:
                flag="" if f.get("ok") else f" ⚠️ {f.get('note','校验未通过')}"
                shown=f.get("path") or f.get("name","")
                L.append(f"- 包内文件：`{shown}`（{f.get('bytes',0)} 字节，sha256 `{str(f.get('sha256',''))[:16]}…`{flag}）")
        else:
            L.append("- 包内文件：无（纯说明或无文件交付）")
        L.append(f"- 原始归档：`{r['source_path']}`")
        if r["criteria"]:
            L.append("- 验收标准与证据：")
            for j,c in enumerate(r["criteria"]):
                pf=r["proof"][j] if j<len(r["proof"]) else ""
                L.append(f"  {j+1}. {_cell(c,120)}" + (f" —— {_clip(pf,200)}" if pf else ""))
        if r.get("text"):
            L.append(f"- 作者交付说明：{_clip(r['text'],800)}")
        L.append("")
    L.append("## 6. 未完成 / 未通过验收（如实列出）")
    L.append("")
    if manifest["unfinished"]:
        L.append("| 执行人 | 状态 | 内容 | 原因/裁决 |")
        L.append("| --- | --- | --- | --- |")
        for u in manifest["unfinished"]:
            L.append("| "+" | ".join([_cell(u["actor"],24),_cell(u["status"],12),_cell(u["text"],70),
                                        _cell(u["reason"] or "—",70)])+" |")
        L.append("")
        L.append("> 这些条目没有通过验收，不包含在成品文件里；原始记录仍在 `.task-center/employees/board.json`。")
    else:
        L.append("（没有未完成的工单）")
    L.append("")
    L.append("## 7. 说明与局限")
    L.append("")
    L.append("- 本包由引擎按团队记录自动整理，**未包含的内容视为未交付或未验收**；没有人工逐项复核全部文件。")
    L.append("- 包内文件从 `results/` 原样复制；复制时逐个核对清单里的 sha256，不符的会在第 5 节标出。")
    L.append("- 讨论与验收证据全文见 `manifest.json`；为便于阅读，本文件对长文本做了截断并标注。")
    L.append("")
    return "\n".join(L)


def assemble(room,b,by,note="",*,destination=None,final=None):
    """把团队已验收的成果整理成**一个文件夹**（deliverables/：README + manifest + files/），并打 zip。

    「由一个人整理」：主 AI 或发起人触发，引擎确定性汇编，不改原记录、不编造。
    重新整理是原子的：新包先在临时目录建好，再整体替换旧的 deliverables/ 与 deliverables.zip。
    """
    by=str(by or "").strip() or "项目发起人"
    entries=results(room,b)
    rt.require(entries,"还没有验收通过的成果，暂时没有可整理的内容")
    ordered=sorted(entries,key=lambda e:(str(e.get("accepted_at") or ""),str(e.get("ticket") or "")))
    if destination is not None:
        ids=[t["id"] for t in b["tickets"] if t["kind"]=="work"]
        rt.require(set(ids)=={e["ticket"] for e in entries},"目标归档不完整")
        # 分项归档旁的 JSON 是展示用副本。目标包必须严格使用看板里的已验收清单。
        work_index={t["id"]:t for t in b["tickets"] if t["kind"]=="work"}
        for entry in entries:
            work=work_index[entry["ticket"]]
            entry["files"]=_result_files(None,work.get("artifacts",{}))
            entry["text"]=work.get("reply","")
            entry["reviewer"]=work.get("reviewer","")
        if final:
            rt.require(set(ids)==set(final["parts"]),"总验收范围不一致")
            positions={uid:i for i,uid in enumerate(final["parts"])}
            ordered.sort(key=lambda e:positions[e["ticket"]])
    accepted={e["ticket"] for e in ordered}
    unfinished=[]
    for t in b.get("tickets",[]):
        if t.get("kind")!="work" or t.get("status")=="accepted" or t["id"] in accepted:
            continue
        unfinished.append(dict(id=t["id"],ticket_short=t["id"][:8],actor=t.get("actor",""),
                               status=t.get("status",""),text=_clip(t.get("text",""),160),
                               reason=_clip(t.get("reason") or t.get("decision") or "",240),
                               updated=t.get("updated",""),proactive=bool(t.get("proactive"))))
    assignments=[]
    for t in b.get("tickets",[]):
        if t.get("kind") not in ("plan","summary") or not isinstance(t.get("assignments"),dict):
            continue
        for who,a in t["assignments"].items():
            if not isinstance(a,dict):
                continue
            work=next((w for w in b.get("tickets",[]) if w.get("kind")=="work"
                       and w.get("assignmentParent",w.get("parent"))==t["id"] and w.get("assignedTo",w.get("actor"))==who),None)
            assignments.append(dict(plan_id=t["id"],plan_kind=t.get("kind",""),actor=work["actor"] if work else who,
                                    job=str(a.get("job","")),deliverable=str(a.get("deliverable","")),
                                    requires=list(a.get("requires") or []),
                                    criteria=list(a.get("criteria") or []),
                                    reviewer=str((work or {}).get("reviewer") or a.get("reviewer","")),
                                    upstream_ids=list((work or {}).get("upstreamIds",[])),
                                    work_id=work["id"] if work else "",
                                    work_status=str(work.get("status","")) if work else ""))
    discussions=[]
    for gid in dict.fromkeys(t.get("group") for t in b.get("tickets",[]) if t.get("kind")=="opinion"):
        items=[t for t in b.get("tickets",[]) if t.get("group")==gid]
        ops=[t for t in items if t.get("kind")=="opinion"]
        sm=next((t for t in items if t.get("kind")=="summary"),None)
        topic=(ops[0].get("text","") if ops else "") or (sm.get("text","") if sm else "")
        discussions.append(dict(group=gid,topic=_clip(topic,300),
                                opinions=[dict(actor=t.get("actor",""),status=t.get("status",""),
                                               text=_clip(t.get("reply",""),1200)) for t in ops],
                                summary=dict(actor=sm.get("actor",""),text=_clip(sm.get("reply",""),2000)) if sm else None))
    plans=[t for t in b.get("tickets",[]) if t.get("kind")=="plan"]
    goal=""
    for t in reversed(plans):
        goal=str(t.get("goal") or t.get("text") or "").strip()
        if goal:
            break
    if not goal and b.get("tickets"):
        goal=str(b["tickets"][-1].get("goal") or "")
    caps={n:{k:bool(v) for k,v in (c or {}).items() if k in ("read","run","write")}
          for n,c in (b.get("capabilities") or {}).items() if isinstance(c,dict)}
    dest=destination or room
    tmp=rt.child(dest,".pkg-"+uuid.uuid4().hex)
    target=rt.child(dest,PACKAGE_NAME)
    old=None
    try:
        tmp.mkdir()
        files_dir=tmp/"files"
        files_dir.mkdir()
        pkg_files=[]
        pkg_results=[]
        for i,r in enumerate(ordered,1):
            digits=f"{i:02d}"
            src=_package_result_files(room,r)
            if destination is not None:
                rt.require(src and all(f["ok"] and f["sha256"] for f in src),"成果缺失或已变化，无法交付")
            pkg_paths=[]
            for f in src:
                base=rt.child(tmp,"files")/f"{digits}-{re.sub(r'[^\w-]','_',r['author'])}-{r['ticket_short']}"
                target_file=base/f["name"]
                try:
                    safe=target_file.resolve().is_relative_to(tmp.resolve())
                except OSError:
                    safe=False
                if destination is not None:
                    rt.require(safe and target_file.resolve().is_relative_to(base.resolve()) and not target_file.exists(),
                               "成果路径冲突或越界")
                if not safe or f.get("data") is None:
                    pkg_paths.append(dict(name=f["name"],path="",bytes=0,sha256=f.get("sha256",""),
                                          ok=False,note=f.get("note","未复制")))
                    continue
                target_file.parent.mkdir(parents=True,exist_ok=True)
                target_file.write_bytes(f["data"])
                rel=target_file.relative_to(tmp).as_posix()
                pkg_paths.append(dict(name=f["name"],path=rel,bytes=len(f["data"]),
                                      sha256=f.get("sha256",""),ok=bool(f.get("ok")),
                                      note=f.get("note","")))
                pkg_files.append(dict(path=rel,name=f["name"],bytes=len(f["data"]),
                                      sha256=f.get("sha256",""),ok=bool(f.get("ok")),
                                      note=f.get("note",""),author=r["author"],ticket=r["ticket"]))
            pkg_results.append(dict(index=i,ticket=r["ticket"],title=r["title"],author=r["author"],
                                    reviewer=r["reviewer"],accepted_at=r["accepted_at"],
                                    delivery=r["delivery"],proactive=r.get("proactive",False),
                                    criteria=r["criteria"],proof=r["proof"],text=r.get("text",""),
                                    source_path=r["path"],files=pkg_paths))
        manifest=dict(name=PACKAGE_NAME,generated_at=rt.clock(),generated_by=by,
                      note=str(note or ""),project_id=str(b.get("project_id","")),
                      team=dict(lead=b.get("lead",""),people=dict(b.get("people") or {}),capabilities=caps),
                      goal=goal,source_results=[r["ticket"] for r in ordered],
                      results=pkg_results,assignments=assignments,discussions=discussions,
                      unfinished=unfinished,files=pkg_files,
                      integrity=("ok" if all(f["ok"] for f in pkg_files) else "issues"),
                      zip=PACKAGE_ZIP)
        if destination is not None:
            manifest["goal_id"]=plans[0]["id"]
            manifest["final"]=final
            if final and final.get("pythonCheck"):
                run=rt.child(tmp,"run")
                run.mkdir()
                for name in final["pythonCheck"]["files"]:
                    src=next(f for f in pkg_files if f["name"]==name)
                    shutil.copyfile(tmp/src["path"],rt.child(run,name))
            elif final and final.get("webCheck",{}).get("site"):
                # The same verified snapshot used by the web check, not a second eligibility rule.
                site=rt.child(tmp,"site")
                site.mkdir()
                for f in pkg_files:
                    shutil.copyfile(tmp/f["path"],rt.child(site,f["name"]))
                manifest["site"]="site/index.html"
        (tmp/"README.md").write_text(_package_readme(b,manifest),encoding="utf-8")
        (tmp/"manifest.json").write_text(json.dumps(manifest,ensure_ascii=False,indent=2),encoding="utf-8")
        if target.exists():
            old=rt.child(dest,".pkg-old-"+uuid.uuid4().hex)
            rt.rename(target,old)
        try:
            rt.rename(tmp,target)
        except OSError:
            if old is not None and old.exists() and not target.exists():
                rt.rename(old,target)
            raise
        if old is not None:
            shutil.rmtree(old,ignore_errors=True)
        # 打 zip（固定名字，供下载 / 链接；也放在临时文件里再替换）
        zpath=rt.child(dest,PACKAGE_ZIP)
        tmpz=rt.child(dest,".pkg-"+uuid.uuid4().hex+".zip")
        with zipfile.ZipFile(tmpz,"w",zipfile.ZIP_DEFLATED) as zf:
            for p in sorted(target.rglob("*")):
                if p.is_file() and not p.is_symlink():
                    zf.write(p,(PACKAGE_NAME+"/"+p.relative_to(target).as_posix()))
        last=None
        for _ in range(5):
            try:
                tmpz.replace(zpath)
                last=None
                break
            except OSError as exc:
                last=exc
                import time as _t
                _t.sleep(0.05)
        if last is not None:
            try:
                tmpz.unlink()
            except OSError:
                pass
            raise last
        return dict(manifest=manifest,zip_bytes=zpath.stat().st_size)
    finally:
        if tmp.exists():
            shutil.rmtree(tmp,ignore_errors=True)
        if old is not None and old.exists():
            shutil.rmtree(old,ignore_errors=True)
