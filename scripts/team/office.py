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
    name=t["at"][:10]+"-"+t["actor"]+"-"+t["id"]
    snapshot(room,t,None,directory(room,"results"),name)
    t["release"]=name
