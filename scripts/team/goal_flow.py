"""Group immutable ticket histories by their originating plan, never by title."""
import re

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


def inspect(rows):
    root=rows[0]
    works=latest(rows)
    active=[t for t in rows if t["status"] in ("pending","blocked","decision")]
    complete=[t for t in works if t["status"]=="accepted"]
    final=next((t for t in reversed(rows) if t["kind"]=="final"),{})
    if any(t["status"]=="decision" for t in active):
        stage="待裁决"
    elif any(t["status"]=="blocked" for t in active):
        stage="受阻"
    elif root["status"]=="stopped" or any(w["status"]=="stopped" for w in works) or final.get("status")=="stopped":
        stage="已停止" if not active else "部分停止"
    elif active:
        kinds={t["kind"] for t in active}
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
    return dict(id=root["id"],title=root["text"],stage=stage,auto=bool(root.get("goalFlow")),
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
    result=[]
    for w in works:
        require(w["status"]=="accepted" and w.get("release"),"分项未通过或缺少归档")
        files=evidence.verified(room,w)
        require(files,"缺少实际成果")
        result.append(dict(id=w["id"],actor=w["actor"],job=w["text"],criteria=w.get("criteria",[]),
                           review=w.get("decision",""),files=files))
    return result


def folder(room,uid):
    require(isinstance(uid,str) and re.fullmatch("[0-9a-f]{32}",uid),"目标编号无效")
    return child(child(room,"goals"),uid)


def assemble(room,b,rows,by,final=None):
    works=latest(rows)
    require(works and all(t["status"]=="accepted" for t in works),"分项尚未全部通过")
    # Exclude abandoned attempts, unrelated work and after-delivery inspection reports.
    keep={w["id"] for w in works}
    tickets=[]
    for t in rows:
        if t["kind"]=="work":
            if t["id"] not in keep:
                continue
            review=next((x for x in rows if x["kind"]=="review" and x["parent"]==t["id"]),{})
            t=dict(t,proof=review.get("proof",[]))
        tickets.append(t)
    names={t["actor"] for t in tickets}
    scoped=dict(b,tickets=tickets,people={n:v for n,v in b["people"].items() if n in names},
                capabilities={n:v for n,v in b.get("capabilities",{}).items() if n in names})
    uid=rows[0]["id"]
    target=office.directory(office.directory(room,"goals"),uid)
    note=final["reply"] if final else "历史分项汇编，未进行目标总验收"
    return office.assemble(room,scoped,by,note,destination=target,final=final)
