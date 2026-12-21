"""Group immutable ticket histories by their originating plan, never by title."""
import re
from graphlib import CycleError, TopologicalSorter

import evidence
import office
from roundtable import child, require


def groups(b):
    index={}
    roots={}
    for t in b["tickets"]:
        if t.get("proactive"):
            continue
        if t["kind"]=="plan":
            roots[t["id"]]=[]
            key=t["id"]
        else:
            key=index.get(t.get("parent"))
        if key:
            roots[key].append(t)
            index[t["id"]]=key
    return roots


def latest(rows):
    # A retry or transfer supersedes its predecessor in the same work group.
    return list({t["group"]:t for t in rows if t["kind"]=="work"}.values())


def validate_dependencies(plan, assignments):
    """Names only identify assignments at planning time, never files or later authors."""
    graph={name:a.get("dependsOn",[]) for name,a in assignments.items()}
    for name,needs in graph.items():
        require(isinstance(needs,list) and all(isinstance(n,str) and n in graph for n in needs),
                "dependsOn 请列出同一份分工中的员工名，例如 [\"小林\"]")
        require(name not in needs and len(needs)==len(set(needs)),"不能依赖自己或重复列出同一分项")
    if not any(graph.values()):
        return False
    require(plan.get("managed") and plan.get("goalFlow") and
            all(a["deliverable"]=="files" for a in assignments.values()),"分阶段派工只支持托管目标的 files 文件交付")
    try:
        TopologicalSorter(graph).prepare()
    except CycleError as exc:
        raise ValueError("分工不能循环依赖："+" → ".join(exc.args[1])) from exc
    return True


def ordered(works):
    """Walk prerequisites first, even for plans listing the integrator first."""
    by_group={w["group"]:w for w in works}
    graph={key:w.get("needs",[]) for key,w in by_group.items()}
    return [by_group[key] for key in TopologicalSorter(graph).static_order()]


def sources(works,work):
    by_group={w["group"]:w for w in works}
    needs=work.get("needs",[])
    require(all(key in by_group for key in needs),"前置分项不属于当前目标")
    return [by_group[key] for key in needs]


def read_parts(room,works):
    result=[]
    for w in works:
        require(w["status"]=="accepted" and w.get("release"),"分项未通过或缺少归档")
        files=evidence.verified(room,w)
        require(files,"缺少实际成果")
        result.append(dict(id=w["id"],actor=w["actor"],job=w["text"],criteria=w.get("criteria",[]),
                           review=w.get("decision",""),files=files))
    return result


def check_binding(works,work):
    parts=sources(works,work)
    require(work.get("upstreamIds",[])==[w["id"] for w in parts],"前置成果已变更，请用最新文件重新交付")
    return parts


def upstream(room,b,work):
    if not work.get("needs"):
        return []
    rows=next((rows for rows in groups(b).values() if any(t["id"]==work["id"] for t in rows)),None)
    require(rows,"未找到当前分项所属目标")
    return read_parts(room,check_binding(latest(rows),work))


def inspect(rows):
    root=rows[0]
    works=latest(rows)
    active=[t for t in rows if t["status"] in ("pending","blocked","decision","waiting")]
    complete=[t for t in works if t["status"]=="accepted"]
    final=next((t for t in reversed(rows) if t["kind"]=="final"),{})
    if any(t["status"]=="decision" for t in active):
        stage="待裁决"
    elif any(t["status"]=="blocked" for t in active):
        stage="受阻"
    elif root["status"]=="stopped" or any(w["status"]=="stopped" for w in works) or final.get("status")=="stopped":
        stage="已停止" if not active else "部分停止"
    elif active:
        kinds={t["kind"] for t in active if t["status"]!="waiting" or t["kind"]=="final"}
        stage=next((label for k,label in (("plan","规划"),("opinion","讨论"),("summary","汇总"),
            ("work","执行"),("review","复核"),("final","总验收")) if k in kinds),"进行中")
    elif not works:
        stage="已停止" if any(t["kind"]=="summary" and t["status"]=="stopped" for t in rows) else "已答复"
    elif len(complete)!=len(works):
        stage="未完成"
    elif final.get("verdict")=="pass":
        stage="已交付"
    else:
        stage="分项通过"
    return dict(id=root["id"],title=root.get("changeRequest") or root["text"],stage=stage,auto=bool(root.get("goalFlow")),
                basedOn=root.get("basedOn",""),projectKey=root.get("projectKey",""),
                ids=[t["id"] for t in rows],active=[t["id"] for t in active],
                works=[t["id"] for t in works],passed=len(complete),total=len(works),
                final=final.get("id",""),updated=max(t.get("updated","") for t in rows),
                summary=final.get("reply","") if final else root.get("reply",""))


def cards(b):
    return [inspect(rows) for rows in reversed(list(groups(b).values()))]


def components(room,b,t):
    """Read and verify each archived component, even when two authors used the same filename."""
    rows=groups(b).get(t["parent"],[])
    works=latest(rows)
    require(works and t["parts"]==[w["id"] for w in works],"验收对象已变化")
    for w in works:
        if w.get("needs"):
            check_binding(works,w)
    return read_parts(room,works)


def revision_source(room,b,uid):
    """Build the selectable, verified snapshot again on submit, not from browser text."""
    require(isinstance(uid,str),"请选择要修改的目标")
    rows=groups(b).get(uid)
    require(rows and inspect(rows)["stage"]=="已交付","只能基于已交付的目标修改")
    root=rows[0]
    final=next(t for t in reversed(rows) if t["kind"]=="final")
    files={}
    choices=[]
    # Prior outputs used as inputs are replaced by the latest outputs, never accumulated.
    for name,text in evidence.inputs(room,root).items():
        if name not in root.get("previousOutputs",[]):
            files[name]=text
            choices.append(dict(key=name,name=name,size=len(text.encode()),author=""))
    for part in components(room,b,final):
        for name,text in sorted(part["files"].items()):
            # Two members can submit the same basename. Keep distinct flat input names.
            leaf=re.sub(r"[\\:\x00-\x1f]","_",name.split("/")[-1])[-150:]
            index=len(choices)+1
            key=f"上版{index}-{leaf}"
            while key in files:
                index+=1
                key=f"上版{index}-{leaf}"
            files[key]=text
            choices.append(dict(key=key,name=name,size=len(text.encode()),author=part["actor"]))
    return root,choices,files


def revision_plan(room,b,msg,text,extra):
    root,choices,files=revision_source(room,b,msg["basedOn"])
    require(msg.get("task","")==root.get("task",""),"修改必须关联原任务")
    keep=msg.get("keep")
    require(isinstance(keep,list) and all(isinstance(k,str) and k in files for k in keep)
            and len(set(keep))==len(keep),"沿用的资料有变化，请重新选择")
    require(not set(extra).intersection(keep),"新附件与沿用资料重名，请取消勾选旧文件或重命名新附件")
    inputs={k:files[k] for k in keep}
    inputs.update(extra)
    meta=dict(basedOn=root["id"],changeRequest=text,
              previousOutputs=[f["key"] for f in choices if f["author"] and f["key"] in keep])
    goal=root["text"]+"\n\n追加修改（与之前要求冲突时以本次为准）："+text
    require(len(goal)<=12000,"历次要求合计超过 12000 字，请精简修改要求或新建目标")
    return goal,inputs,meta


def folder(room,uid):
    require(isinstance(uid,str) and re.fullmatch("[0-9a-f]{32}",uid),"目标编号无效")
    return child(child(room,"goals"),uid)


def assemble(room,b,rows,by,final=None):
    works=latest(rows)
    require(works and all(t["status"]=="accepted" for t in works),"分项尚未全部通过")
    # Exclude abandoned attempts, unrelated work and after-delivery inspection reports.
    keep={w["id"] for w in works}
    originals={w["id"]:w for w in rows if w["kind"]=="work"}
    tickets=[]
    for t in rows:
        if t["kind"]=="work":
            if t["id"] not in keep:
                continue
            review=next((x for x in rows if x["kind"]=="review" and x["parent"]==t["id"]),{})
            source=originals.get(t["group"],t)
            t=dict(t,proof=review.get("proof",[]),assignedTo=source["actor"],assignmentParent=source.get("parent"))
        tickets.append(t)
    names={t["actor"] for t in tickets}
    scoped=dict(b,tickets=tickets,people={n:v for n,v in b["people"].items() if n in names},
                capabilities={n:v for n,v in b.get("capabilities",{}).items() if n in names})
    uid=rows[0]["id"]
    target=office.directory(office.directory(room,"goals"),uid)
    note=final["reply"] if final else "历史分项汇编，未进行目标总验收"
    return office.assemble(room,scoped,by,note,destination=target,final=final)
