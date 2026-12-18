"""Coordinator-owned membership directories and append-only delivery snapshots."""
import re
import tempfile
import uuid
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
            home.rename(dest)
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
            stage.rename(target)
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
                stage.rename(target)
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
