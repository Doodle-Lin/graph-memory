"""v1 记忆卡片（只读）：项目页能看见旧库里的记忆，撤回的不展示。

需要先造一个 v1 库（work-memory.db），所以用驱动的 seed 钩子在起服务前写进去。
"""
import json
import sqlite3
import sys

import ui_harness as d

JS = r"""
      var p1 = await post("/api/v2/projects", { name: "远期项目", workspaces: [] });
      await refresh();
      location.hash = "#/p/" + p1.id;
      // 固定等待而不是轮询：虚拟时间下轮询会瞬间烧完，等于没等。
      await wait(3000);
      var t = q("#view").innerText;
      // 面板标题的 CSS 是 capitalize，渲染出来是 "V1"，这里按大小写不敏感判断
      ok(t.toLowerCase().indexOf("v1 时期的记忆") >= 0, "E1 项目页出现 v1 记忆卡");
      var head = (t.match(/v1 时期的记忆 · (\d+)/) || [])[1];
      ok(t.indexOf("V1 时期的记忆") < 0, "E1b 标题没被 CSS 改成大写（产品名保持 v1）");
      ok(head === "2", "E2 只列未撤回的 2 条（实得 " + head + "）");
      ok(!!q("details.v1m") && !q("details.v1m").open, "E3 默认折叠");
      q("details.v1m").open = true; await wait(400);
      var items = document.querySelectorAll(".v1item");
      ok(items.length === 2, "E4 展开后 2 条");
      ok(q("#view").innerText.indexOf("另有 1 条在 v1 里已被撤回") >= 0, "E5 撤回的只报数量、不展示");
      ok(items[0].innerText.indexOf("v1 记忆") >= 0, "E6 每条标注来历");
      ok(q("#view").innerText.indexOf("只读") >= 0, "E7 明说只读");
      ok(items[1].innerText.indexOf("适用条件：") >= 0, "E8 标出适用条件（什么时候不该用）");
      // 关键词筛选：只留下含"白名单"的那条
      var q1 = q("#v1q");
      q1.value = "白名单"; q1.dispatchEvent(new Event("input", { bubbles: true })); await wait(300);
      var visible = [].filter.call(document.querySelectorAll(".v1item"), function (e) { return e.style.display !== "none"; });
      ok(visible.length === 1, "E9 筛关键词只留 1 条（实得 " + visible.length + "）");
      ok((q("#v1count").innerText || "").indexOf("匹配 1 条") >= 0, "E10 显示匹配数");
      q1.value = ""; q1.dispatchEvent(new Event("input", { bubbles: true })); await wait(300);
      var back = [].filter.call(document.querySelectorAll(".v1item"), function (e) { return e.style.display !== "none"; });
      ok(back.length === 2, "E11 清空后恢复 2 条");
      ok(q("#view").innerText.indexOf("未写适用条件") >= 0, "E12 没写条件的记忆有标记");
      ok(q("#view").innerText.indexOf("2 条里有 1 条没写适用条件") >= 0, "E13 汇总里报出没写条件的数量");
"""


def seed(data, ws, ws2):
    db = sqlite3.connect(data / "work-memory.db")
    db.execute(
        "CREATE TABLE work_projects(id TEXT PRIMARY KEY,name TEXT NOT NULL,"
        "directory TEXT NOT NULL DEFAULT '',created_at TEXT NOT NULL)"
    )
    db.execute(
        "CREATE TABLE work_memories(id TEXT PRIMARY KEY,memory_scope TEXT NOT NULL,"
        "project_id TEXT,body TEXT NOT NULL)"
    )
    db.execute("INSERT INTO work_projects VALUES('vp1','远期项目','', '2026-01-01T00:00:00Z')")
    rows = [
        ("m1", {"title": "服务端按 Content-Length 读请求",
                "content": "客户端改用 StringContent 后写入正常；排查时要同时看编码与服务端解析。",
                "source": "2026-11-02 集成测试", "conditions": ".NET 10 客户端",
                "created_at": "2026-11-02T03:08:51Z", "kind": "note"}),
        ("m2", {"title": "备份白名单必须同步改",
                "content": "加表要同时改 snapshot 白名单，否则恢复到旧二进制会崩。",
                "source": "回归记录", "conditions": "", "created_at": "2026-11-05T03:08:51Z", "kind": "note"}),
        ("m3", {"title": "这条被撤回了", "content": "不应出现",
                "source": "", "conditions": "", "created_at": "2026-11-06T03:08:51Z",
                "retracted_at": "2026-11-07T00:00:00Z", "retract_reason": "结论有误"}),
    ]
    for mid, body in rows:
        db.execute("INSERT INTO work_memories VALUES(?,?,?,?)", (mid, "project", "vp1", json.dumps(body, ensure_ascii=False)))
    db.commit()
    db.close()


def main() -> int:
    lines, note = d.run(JS, budget_ms=60000, seed=seed)
    if note:
        print(note)
        return 1
    return d.report(lines)


if __name__ == "__main__":
    sys.exit(main())
