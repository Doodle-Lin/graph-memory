"""其余界面行为的可重复回归：键盘 / 恢复被放弃的任务 / 解绑工作区 / 报告周区间 / 批量接入预览 /
断网与报错说人话 / 空态与表单校验。

每个场景单独起一次浏览器与应用（各自全新的临时库）。这样做的原因很实际：
页面在 `--virtual-time-budget` 用尽后会彻底停摆，把多个场景塞进一次运行，
后面的场景就会卡在"点了没反应"上——那不是产品的问题。
"""
import sys
from concurrent.futures import ThreadPoolExecutor

import ui_harness as d

KEYBOARD = r"""
      var pa = await post("/api/v2/projects", { name: "AAA最早", workspaces: [] });
      var pb = await post("/api/v2/projects", { name: "BBB阻塞", workspaces: [] });
      var pc = await post("/api/v2/projects", { name: "CCC较新", workspaces: [] });
      await post("/api/v2/tasks", { project_id: pa.id, title: "a", goal: "g", stage: "实现", state: "doing", next_step: "x" });
      await post("/api/v2/tasks", { project_id: pb.id, title: "b", goal: "g", stage: "实现", state: "blocked", next_step: "x", blockers: ["卡住"] });
      await post("/api/v2/tasks", { project_id: pc.id, title: "c", goal: "g", stage: "实现", state: "doing", next_step: "x" });
      await refresh(); location.hash = "#/"; await wait(1600);
      function key(k) { document.body.dispatchEvent(new KeyboardEvent("keydown", { key: k, bubbles: true })); }
      function selName() { var r = q(".prow.sel"); return r ? r.querySelector(".pname").innerText : null; }
      var order = await until(function () { return document.querySelectorAll(".prow").length === 3; }, 8000)
        ? [].map.call(document.querySelectorAll(".prow"), function (r) { return r.querySelector(".pname").innerText; })
        : [];
      ok(order[0] === "BBB阻塞", "A1 走廊按阻塞优先排序（第一行 " + order[0] + "）");
      key("j"); await wait(400);
      ok(selName() === order[0], "A2 第一次按 J 落在第一行（原来会跳过）");
      key("j"); await wait(300);
      ok(selName() === order[1], "A3 再按 J 到第二行");
      key("k"); await wait(300);
      ok(selName() === order[0], "A4 K 回到上一行");
      key("Enter"); await wait(900);
      ok(location.hash === "#/p/" + pb.id, "A5 Enter 打开选中的项目");
      key("Escape"); await wait(700);
      key("1"); await wait(900);
      ok(location.hash === "#/p/" + pb.id, "A6 按 1 打开看到的第一行（不是创建顺序）");
      key("Escape"); await wait(700);
      key("/"); await wait(700);
      ok(document.activeElement && document.activeElement.id === "q", "A7 / 聚焦搜索框");
"""

PORTFOLIO = r"""
      var pActive = await post("/api/v2/projects", { name: "总览-在跑", workspaces: [] });
      var pDone = await post("/api/v2/projects", { name: "总览-已完成", workspaces: [] });
      var pCold = await post("/api/v2/projects", { name: "总览-未启动", workspaces: [] });
      await post("/api/v2/tasks", { project_id: pActive.id, title: "活", goal: "g", stage: "实现", state: "doing", next_step: "x" });
      await post("/api/v2/tasks", {
        project_id: pDone.id, title: "完", goal: "g", stage: "验证", state: "done",
        done_criteria: [{ text: "完成", done: true }]
      });
      await refresh(); location.hash = "#/"; await wait(1600);
      ok(await until(function () { return !!q(".portfolio-pulse"); }, 10000), "P1 多项目总览显示在项目页顶部");
      var pulse = q(".portfolio-pulse").innerText;
      ok(pulse.indexOf("3") >= 0 && pulse.indexOf("在跑") >= 0 && pulse.indexOf("未建任务") >= 0, "P2 总览能看到项目数、在跑数和未建任务数");
      ok(pulse.indexOf("任务完成 1/2") >= 0, "P3 总览按未放弃任务计算整体完成度");
      ok(document.querySelectorAll("#rows .prow").length === 3, "P4 默认「全部」列出全部未归档项目");
      ok(q('[data-f="portfolio"]').innerText.indexOf("全部 3") >= 0, "P5 全部按钮带项目数");
      ok(q('[data-f="all"]').innerText.indexOf("在跑 1") >= 0, "P6 在跑按钮与全部按钮分开");
      ok(q("#rows .prow .pstate").innerText === "在跑", "P7 在跑项目排在第一行");
      var cold = Array.prototype.find.call(document.querySelectorAll("#rows .prow"), function (r) { return r.innerText.indexOf("总览-未启动") >= 0; });
      ok(!!cold && cold.classList.contains("unstarted") && cold.innerText.indexOf("未建任务") >= 0, "P8 未建任务项目用紧凑行说明状态");
      q('[data-f="all"]').click(); await wait(700);
      ok(document.querySelectorAll("#rows .prow").length === 1 && q("#rows .pname").innerText === "总览-在跑", "P9 切到在跑后只显示有未完成工作的项目");
      q('[data-f="portfolio"]').click(); await wait(700);
      ok(document.querySelectorAll("#rows .prow").length === 3, "P10 回到全部后恢复多项目清单");
      var untasked = q('[data-f="untasked"]');
      ok(!!untasked && untasked.innerText.indexOf("未建任务 1") >= 0, "P11 未建任务有独立筛选并显示数量");
      if (untasked) untasked.click();
      await wait(700);
      ok(document.querySelectorAll("#rows .prow").length === 1 &&
         q("#rows .pname").innerText === "总览-未启动", "P12 点未建任务后只剩没有任务的项目");
      q('[data-f="portfolio"]').click(); await wait(700);
      ok(document.querySelectorAll("#rows .prow").length === 3, "P13 切回全部恢复所有项目");
"""

DOCTOR_BANNER = r"""
      var pd = await post("/api/v2/projects", { name: "体检提示可见", workspaces: [] });
      // 完整版页面加载 roundtable.js 后 window.roundtable 是真值；这里用最小替身还原它，
      // 防止“有 roundtable 就把体检告警全藏掉”的回归再次发生。
      window.roundtable = { badge: function () { return ""; }, mount: function () {} };
      await refresh(); location.hash = "#/"; await wait(1600);
      ok(!!q("#docBanner"), "H1 完整版项目页仍显示设置告警");
      var ht = q("#docBanner") ? q("#docBanner").innerText : "";
      ok(ht.indexOf("设置未完成") >= 0 && ht.indexOf("hook 未配置") >= 0,
         "H2 告警说明具体缺口，不再是笼统的“看得出来”");
      ok(!!q('#docBanner a[href="#/settings"]'), "H3 告警能直接去设置页");
      if (q("#docBanner a")) q("#docBanner a").click();
      await wait(1300);
      ok(location.hash.indexOf("#/settings") === 0, "H4 点击后进入设置页");
      ok(await until(function () {
        var txt = q("#view").innerText || "";
        return txt.indexOf("AI 接入与观测") >= 0 && txt.indexOf("体检") >= 0;
      }, 10000), "H5 设置页直接展开 AI 接入与体检，不再藏在折叠项里");
"""

QUICK_LOG = r"""
      var pEmpty = await post("/api/v2/projects", { name: "零任务项目", workspaces: [] });
      var pOther = await post("/api/v2/projects", { name: "另一个空项目", workspaces: [] });
      var pHas = await post("/api/v2/projects", { name: "已有任务项目", workspaces: [] });
      await post("/api/v2/tasks", { project_id: pHas.id, title: "已有任务", goal: "g", stage: "实现", state: "doing" });
      await refresh(); location.hash = "#/"; await wait(1600);

      var emptyRow = null;
      await until(function () {
        emptyRow = Array.prototype.find.call(document.querySelectorAll("#rows .prow"),
          function (r) { return r.innerText.indexOf("零任务项目") >= 0; });
        return !!emptyRow;
      }, 8000);
      var quick = emptyRow && emptyRow.querySelector('[data-record="' + pEmpty.id + '"]');
      ok(!!quick, "W1 零任务项目行里有「记进展」而不是只能先去建任务");
      if (quick) quick.click();
      ok(await waitModal(true), "W2 点「记进展」打开记录弹窗");
      await wait(300);
      ok((q("#dialog").innerText || "").indexOf("这个项目还没有任务") >= 0, "W3 无任务时说明会自动创建任务");
      ok(!!q("#rNewTitle") && q("#rNewTitle").value === "主线推进", "W4 新任务有默认名字且可改");
      setVal(q("#rNewTitle"), "环境整理");
      setVal(q("#rSum"), "先把旧的验证环境停掉");
      setVal(q("#rNext"), "补齐新环境说明");
      q("#rGo").click();
      ok(await waitModal(false), "W5 第一次记录无需先去别处建任务");
      await wait(1500);
      var made = (await post("/api/v2/tasks/list", {})).tasks.filter(function (t) { return t.project_id === pEmpty.id; });
      ok(made.length === 1 && made[0].title === "环境整理", "W6 自动创建了本次记录的任务");
      ok(made[0].state === "doing" && made[0].next_step === "补齐新环境说明", "W7 首次记录同时落了状态和下一步");
      var recs = (await post("/api/v2/report", {})).entries;
      ok(recs.some(function (e) { return e.task_id === made[0].id && e.summary === "先把旧的验证环境停掉"; }), "W8 首次记录进入可追溯日志");
      ok(await until(function () {
        var txt = q("#view").innerText || "";
        return txt.indexOf("零任务项目") >= 0 && txt.indexOf("先把旧的验证环境停掉") >= 0;
      }, 10000), "W9 回到总览后直接看到刚记的进展");

      q("#btnRecord").click();
      ok(await waitModal(true), "W10 从总览打开「记录状态」");
      await wait(300);
      ok(!!q("#rProject"), "W11 总览的记录状态可以先选项目");
      q("#rProject").value = pOther.id;
      q("#rProject").dispatchEvent(new Event("change", { bubbles: true }));
      await wait(300);
      ok(q("#dialog").innerText.indexOf("这个项目还没有任务") >= 0, "W12 切换项目后弹窗跟着切到该项目的任务状态");
      setVal(q("#rSum"), "项目 B 开始盘点");
      setVal(q("#rNext"), "列出三条优先事项");
      q("#rGo").click();
      ok(await waitModal(false), "W13 给另一个零任务项目记录成功");
      await wait(1500);
      var after = (await post("/api/v2/tasks/list", {})).tasks;
      var bTasks = after.filter(function (t) { return t.project_id === pOther.id; });
      ok(bTasks.length === 1 && bTasks[0].title === "主线推进", "W14 记录写到了选中的项目，不是默认第一个项目");
      ok(after.filter(function (t) { return t.project_id === pEmpty.id; }).length === 1, "W15 选项目不会误改之前那个项目");
"""
REVIVE = r"""
      var p1 = await post("/api/v2/projects", { name: "误放弃", workspaces: [] });
      var t1 = await post("/api/v2/tasks", { project_id: p1.id, title: "误放弃的任务", goal: "g", stage: "实现", state: "doing", next_step: "y" });
      await post("/api/v2/log", { task_id: t1.id, summary: "不做了", actor: "human", state: "abandoned", event_id: "rv:1" });
      await refresh(); location.hash = "#/p/" + p1.id; await wait(1600);
      ok(await until(function () { return !!q("#btnReviveTask"); }, 10000), "B1 已放弃的任务有「恢复这项任务」");
      q("#btnReviveTask").click(); await wait(1200);
      ok(await until(async function () {
        var t = (await post("/api/v2/tasks/list", {})).tasks.filter(function (x) { return x.project_id === p1.id; });
        return t.length && t[0].state === "todo";
      }, 10000), "B2 恢复后状态回到 todo");
      ok(await until(async function () {
        var es = (await post("/api/v2/report", {})).entries;
        return es.some(function (e) { return e.task_id === t1.id && e.summary.indexOf("恢复这项任务") >= 0; });
      }, 10000), "B3 恢复本身留下一条记录");
"""

UNBIND = r"""
      var p2 = await post("/api/v2/projects", { name: "两个工作区", workspaces: [{ path: "__WS_A__", role: "main" }] });
      await post("/api/v2/projects/bind", { project_id: p2.id, path: "__WS_B__", role: "sub" });
      await refresh(); location.hash = "#/p/" + p2.id; await wait(1600);
      ok(await until(function () { return document.querySelectorAll("[data-unbind]").length === 2; }, 10000), "C1 两行工作区都有「解绑」");
      document.querySelectorAll("[data-unbind]")[0].click(); await wait(600);
      ok(q("#dialog").innerText.indexOf("解绑这个工作区") >= 0, "C2 先确认");
      var firstPath = document.querySelectorAll("[data-unbind]")[0].dataset.unbind;
      q("#dlgOk").click();
      var after2 = null;
      for (var k = 0; k < 50; k++) {
        await wait(200);
        var all = (await (await fetch("/api/v2/projects")).json()).projects.filter(function (p) { return p.id === p2.id; });
        if (all.length && all[0].workspaces.length === 1) { after2 = all[0]; break; }
      }
      if (!after2) {
        var diag = ((q("#dialog") || {}).innerText || "").replace(/\n/g, " ").slice(0, 70);
        var direct = await post("/api/v2/workspaces/remove", { project_id: p2.id, path: firstPath });
        ok(false, "C3 确认后只剩 1 个工作区（弹窗：" + diag + "；直接调用返回：" + JSON.stringify(direct).slice(0, 140) + "）");
      } else {
        ok(true, "C3 确认后只剩 1 个工作区");
      }
"""

REPORT = r"""
      var p3 = await post("/api/v2/projects", { name: "报告演练", workspaces: [] });
      var t3 = await post("/api/v2/tasks", { project_id: p3.id, title: "活", goal: "g", stage: "实现", state: "doing", next_step: "x" });
      await post("/api/v2/log", { task_id: t3.id, summary: "今天的记录", actor: "human", state: "doing", event_id: "rp:1" });
      await refresh(); location.hash = "#/report"; await wait(1700);
      q('#range button[data-r="2"]').click(); await wait(1200);
      var cap = "";
      navigator.clipboard.writeText = function (s) { cap = s; return Promise.resolve(); };
      q("#btnCopy").click(); await wait(600);
      var m = cap.match(/上周（(\d{4}-\d{2}-\d{2}) → (\d{4}-\d{2}-\d{2})）/);
      ok(!!m, "D1 markdown 头写明「上周」与绝对区间");
      if (m) {
        ok(new Date(m[1] + "T00:00:00").getDay() === 1, "D2 上周从周一开始");
        ok(new Date(m[2] + "T00:00:00").getDay() === 0, "D3 上周到周日结束");
      }
      q('#range button[data-r="5"]').click(); await wait(900);
      setVal(q("#cFrom"), "2026-12-30"); setVal(q("#cTo"), "2026-12-01");
      q("#cApply").click(); await wait(900);
      ok(q("#view").innerText.indexOf("区间不成立") >= 0 && !q("#btnCopy"), "D4 区间不成立时不给内容也不给 markdown");
      ok(q("#cFrom").value === "2026-12-30", "D5 输入框保留用户刚输的值");
"""

BULK = r"""
      var p4 = await post("/api/v2/projects", { name: "待接入", workspaces: [{ path: "__WS_A__", role: "main" }] });
      await refresh(); location.hash = "#/settings"; await wait(1900);
      ok(await until(function () { return !!q("#btnBulkAdopt"); }, 10000), "E1 体检卡里有「批量接入…」");
      q("#btnBulkAdopt").click();
      ok(await until(function () { return !!document.querySelector(".dlgrow"); }, 12000), "E2 预览逐项列出有工作区的项目");
      await wait(400);
      ok(q("#dialog").innerText.indexOf("还没有写入任何东西") >= 0, "E3 明说还没写");
      q("#dialog [data-close]").click(); await wait(600);
      ok((await post("/api/v2/projects/adoption", { project_id: p4.id })).adopted === false, "E4 取消后确实没有接入");
"""

NARROW = r"""
      var p1 = await post("/api/v2/projects", { name: "登录页改造一个比较长的项目名字", workspaces: [{ path: "__WS_A__", role: "main" }] });
      await post("/api/v2/projects", { name: "流水线部署", workspaces: [] });
      await post("/api/v2/projects", { name: "没有任务的项目", workspaces: [] });
      var t1 = await post("/api/v2/tasks", { project_id: p1.id, title: "把登录页换成新设计并接上错误态与埋点", goal: "减少首次登录放弃率", stage: "实现", state: "doing", next_step: "接上接口错误态" });
      await post("/api/v2/log", { task_id: t1.id, summary: "骨架完成，等接口联调", actor: "human", state: "doing", event_id: "nw:1" });
      // 真正的横向溢出发生在滚动容器 main 里：documentElement 不会变宽，
      // 所以只量它会在窄屏"看起来正常"而按钮其实被裁掉。
      function over() {
        var m = document.querySelector("main");
        if (!m) { var de = document.documentElement; return de.scrollWidth - window.innerWidth; }
        return Math.max(m.scrollWidth - m.clientWidth, document.documentElement.scrollWidth - window.innerWidth);
      }
      // 先把新项目读进内存，否则跳过去会被 viewProject 弹回走廊——上一版就是这么假通过的
      await refresh(); await wait(800);
      var routes = [["#/", "走廊"], ["#/p/" + p1.id, "项目页"], ["#/report", "报告"], ["#/settings", "设置"]];
      for (var i = 0; i < routes.length; i++) {
        location.hash = routes[i][0]; await wait(2400);
        ok(location.hash === routes[i][0], "F" + (i + 1) + " 确实停在「" + routes[i][1] + "」（" + location.hash + "）");
        ok(over() <= 1, "F" + (i + 1) + "b " + routes[i][1] + " 无横向溢出（多出 " + over() + "px）");
      }
      // 顶栏按钮不能竖排：文字折行会让高度变成两倍以上
      location.hash = "#/p/" + p1.id;
      await until(function () { return document.querySelectorAll(".hacts .btn").length > 0; }, 10000);
      var btns = [].slice.call(document.querySelectorAll(".hacts .btn"));
      var wrapped = btns.filter(function (b) { return b.scrollHeight > b.clientHeight + 2; });
      ok(btns.length >= 4 && wrapped.length === 0, "F5 顶栏 " + btns.length + " 个按钮文字都没有竖排");
      // 布局形态：≤900 用顶栏，>900 用左侧栏。断点写死在 CSS 里，这里断言它真的生效。
      var railShown = getComputedStyle(document.querySelector(".rail")).display !== "none";
      var topShown = getComputedStyle(document.querySelector(".topbar")).display !== "none";
      var wantNarrow = __NARROW__;
      ok(wantNarrow ? (topShown && !railShown) : (railShown && !topShown),
         "F6 " + window.innerWidth + "px 下用的是" + (wantNarrow ? "顶栏" : "左侧栏") + "（rail=" + railShown + "，top=" + topShown + "）");
"""

FOCUS = r"""
      var p1 = await post("/api/v2/projects", { name: "焦点演练", workspaces: [] });
      await post("/api/v2/tasks", { project_id: p1.id, title: "活", goal: "g", stage: "实现", state: "doing", next_step: "x" });
      await refresh(); location.hash = "#/"; await wait(1500);

      // 1) 样式表里必须有明确的键盘焦点规则
      function cssText() {
        var out = "";
        for (var i = 0; i < document.styleSheets.length; i++) {
          try { var rs = document.styleSheets[i].cssRules; for (var j = 0; j < rs.length; j++) out += rs[j].cssText + "\n"; } catch (e) {}
        }
        return out;
      }
      var css = cssText();
      ok(/:focus-visible\s*\{[^}]*outline:\s*2px/.test(css), "J1 样式表定义了 :focus-visible 焦点环");
      ok(/\.search:focus-within/.test(css), "J2 搜索框关掉 outline 后有容器高亮兜底");

      // 2) 行为验证：搜索框聚焦时，容器真的变了样（:focus-within 对程序化 focus 也生效）
      var box = q(".search");
      var before = getComputedStyle(box).borderColor + "|" + getComputedStyle(box).boxShadow;
      q("#q").focus(); await wait(250);
      var after = getComputedStyle(box).borderColor + "|" + getComputedStyle(box).boxShadow;
      ok(before !== after, "J3 搜到焦点时容器有可见变化（" + before + " → " + after + "）");
      q("#q").blur();

      // 3) 不该有"只关不补"的地方：全表里把所有 outline:0 的选择器找出来，逐个看有没有 focus 规则
      var killers = [];
      (css.match(/[^{}]+\{[^{}]*outline:\s*0[^{}]*\}/g) || []).forEach(function (rule) {
        var sel = rule.split("{")[0].trim();
        if (/focus/.test(sel)) return;           // 规则本身就带 focus，不算"只关不补"
        sel.split(",").forEach(function (part) { killers.push(part.trim()); });
      });
      var uncovered = killers.filter(function (part) {
        var hasOwn = css.indexOf(part + ":focus") >= 0;
        // 搜索框的特殊处理：输入框自己不画环，由外层容器 :focus-within 补
        var hasWrapper = part.indexOf(".search input") === 0 && /\.search:focus-within/.test(css);
        return !hasOwn && !hasWrapper;
      });
      ok(killers.length > 0 && uncovered.length === 0,
         "J4 " + killers.length + " 处关掉 outline 的都有 focus 兜底" + (uncovered.length ? "（漏了：" + uncovered.join(" ; ") + "）" : ""));
"""

TABORDER = r"""
      var p1 = await post("/api/v2/projects", { name: "顺序演练", workspaces: [] });
      await post("/api/v2/tasks", { project_id: p1.id, title: "活", goal: "g", stage: "实现", state: "doing", next_step: "x" });
      await refresh(); location.hash = "#/"; await wait(1500);

      var sel = 'a[href], button, input, select, textarea, summary, [tabindex]';
      var all = [].slice.call(document.querySelectorAll(sel));
      var focusable = all.filter(function (el) {
        if (el.disabled) return false;
        if (el.getAttribute("tabindex") === "-1") return false;
        if (el.offsetParent === null) return false;          // 不可见的不算
        return el.tabIndex >= 0;
      });
      function label(el) {
        var t = (el.innerText || el.value || el.getAttribute("aria-label") || el.id || el.tagName).trim();
        return t.replace(/\s+/g, " ").slice(0, 12);
      }

      // 1) 没有正数 tabindex：它会把 DOM 顺序打乱
      var positive = all.filter(function (el) { return (el.getAttribute("tabindex") || "") !== "" && parseInt(el.getAttribute("tabindex"), 10) > 0; });
      ok(positive.length === 0, "K1 没有正数 tabindex（" + positive.length + " 处）");

      // 2) 可达元素不少于 5 个，且第一个是导航
      ok(focusable.length >= 5, "K2 走廊上可获得焦点的元素 " + focusable.length + " 个");
      ok(/\.nav a|\.tb-nav a/.test(focusable[0].className) || focusable[0].closest(".nav, .tb-nav") !== null,
         "K3 第一站是导航（" + label(focusable[0]) + "）");

      // 3) 主操作在列表里，且排在筛选之后（先选，再动手）
      var recIdx = focusable.indexOf(q("#btnRecord"));
      var filterIdx = focusable.findIndex(function (el) { return el.closest("#filter") !== null; });
      ok(recIdx > 0 && filterIdx > 0 && recIdx > filterIdx,
         "K4 「记录状态」在筛选之后（筛选 #" + filterIdx + "，记录状态 #" + recIdx + "）");

      // 4) 顺序里没有不可见的元素夹在中间
      ok(focusable.every(function (el) { return el.offsetParent !== null; }), "K5 顺序里没有隐藏元素");

      ok(true, "前 8 站：" + focusable.slice(0, 8).map(label).join(" → "));
"""

CONTRAST = r"""
      var p1 = await post("/api/v2/projects", { name: "对比度演练", workspaces: [] });
      await post("/api/v2/tasks", { project_id: p1.id, title: "活", goal: "g", stage: "实现", state: "doing", next_step: "x" });
      await refresh(); location.hash = "#/"; await wait(1500);

      function pc(s) {
        var m = String(s).match(/rgba?\(([^)]+)\)/);
        if (!m) return null;
        var p = m[1].split(",").map(Number);
        return { r: p[0], g: p[1], b: p[2], a: p.length > 3 ? p[3] : 1 };
      }
      function lum(c) {
        function f(v) { v /= 255; return v <= 0.03928 ? v / 12.92 : Math.pow((v + 0.055) / 1.055, 2.4); }
        return 0.2126 * f(c.r) + 0.7152 * f(c.g) + 0.0722 * f(c.b);
      }
      function ratio(a, b) {
        var l1 = lum(a), l2 = lum(b);
        if (l1 < l2) { var t = l1; l1 = l2; l2 = t; }
        return (l1 + 0.05) / (l2 + 0.05);
      }
      function bgOf(el) {
        var n = el;
        while (n && n !== document.documentElement) {
          var c = pc(getComputedStyle(n).backgroundColor);
          if (c && c.a > 0.9) return c;
          n = n.parentElement;
        }
        var b = pc(getComputedStyle(document.body).backgroundColor);
        return b && b.a > 0.9 ? b : { r: 255, g: 255, b: 255, a: 1 };
      }
      // 正文小字按 WCAG AA 要求 4.5:1。次要说明也是 11px 小字，同样按 4.5 判。
      var probes = [
        [".pname", "项目名"], [".pline .v", "行内正文"], [".pline .k", "行内标签"],
        [".pstage", "项目阶段"], [".nav a", "导航"], [".railfoot", "左下角提示"]
      ];
      var low = [];
      for (var i = 0; i < probes.length; i++) {
        var el = q(probes[i][0]);
        if (!el) { ok(false, "L 找不到元素：" + probes[i][0]); continue; }
        var r = ratio(pc(getComputedStyle(el).color), bgOf(el));
        if (r < 4.5) low.push(probes[i][1] + " " + r.toFixed(2));
        ok(true, "L" + (i + 1) + " " + probes[i][1] + " 对比度 " + r.toFixed(2));
      }
      ok(low.length === 0, "L7 所有被检查的文字都 ≥ 4.5:1" + (low.length ? "（不达标：" + low.join("；") + "）" : ""));
"""

CONTRAST2 = r"""
      var p1 = await post("/api/v2/projects", { name: "对比度二", workspaces: [] });
      var t1 = await post("/api/v2/tasks", { project_id: p1.id, title: "卡住的活", goal: "g", stage: "验证", state: "blocked", next_step: "等人", blockers: ["缺账号"] });
      await post("/api/v2/log", { task_id: t1.id, summary: "今天记一条", actor: "human", state: "blocked", next_step: "等人", event_id: "ct2:1" });
      await refresh(); await wait(800);

      function pc(s) {
        var m = String(s).match(/rgba?\(([^)]+)\)/);
        if (!m) return null;
        var p = m[1].split(",").map(Number);
        return { r: p[0], g: p[1], b: p[2], a: p.length > 3 ? p[3] : 1 };
      }
      function lum(c) {
        function f(v) { v /= 255; return v <= 0.03928 ? v / 12.92 : Math.pow((v + 0.055) / 1.055, 2.4); }
        return 0.2126 * f(c.r) + 0.7152 * f(c.g) + 0.0722 * f(c.b);
      }
      function ratio(a, b) { var l1 = lum(a), l2 = lum(b); if (l1 < l2) { var t = l1; l1 = l2; l2 = t; } return (l1 + 0.05) / (l2 + 0.05); }
      function bgOf(el) {
        var n = el;
        while (n && n !== document.documentElement) {
          var c = pc(getComputedStyle(n).backgroundColor);
          if (c && c.a > 0.9) return c;
          n = n.parentElement;
        }
        var b = pc(getComputedStyle(document.body).backgroundColor);
        return b && b.a > 0.9 ? b : { r: 255, g: 255, b: 255, a: 1 };
      }
      // 项目页的 id 只能在 JS 里拿到，不能用字面量（上一版就是这里写死了 PID，四条全跳过）
      var proj = "#/p/" + p1.id;
      var probes = [
        ["#/", ".pline .k.danger", "走廊阻塞标签"],
        ["#/", ".hbanner", "体检横幅文字"],
        [proj, ".blocker", "阻塞行"],
        [proj, ".chip.danger", "阻塞标记"],
        ["#/report", ".md", "markdown 块"],
        ["#/settings", ".gsec", "分组标题"],
        ["#/settings", ".kv2 .k", "字段名"]
      ];
      var low = [], seen = 0, missing = [];
      for (var i = 0; i < probes.length; i++) {
        location.hash = probes[i][0]; await wait(1700);
        var el = q(probes[i][1]);
        // 找不到元素默认算失败：元素被删或类名被改时，检查不该安静地继续绿。
        // 真要允许缺失，必须在探针里显式标 optional。
        if (!el) {
          if (probes[i][3] === true) { ok(true, "M" + (i + 1) + " " + probes[i][2] + "（可选，缺失）"); continue; }
          missing.push(probes[i][1] + " @ " + probes[i][0]);
          ok(false, "M" + (i + 1) + " 找不到 " + probes[i][1] + "（" + probes[i][2] + "）");
          continue;
        }
        var fg = pc(getComputedStyle(el).color), bg = bgOf(el);
        var r = ratio(fg, bg);
        seen++;
        if (r < 4.5) low.push(probes[i][2] + " " + r.toFixed(2));
        ok(true, "M" + (i + 1) + " " + probes[i][2] + " 对比度 " + r.toFixed(2) + "（" + getComputedStyle(el).color + "）");
      }
      ok(low.length === 0, "M8 检查了 " + seen + " 处，全部 ≥ 4.5:1" + (low.length ? "（不达标：" + low.join("；") + "）" : "") + (missing.length ? "（缺元素：" + missing.join("；") + "）" : ""));
"""

COLORNOTONLY = r"""
      var p1 = await post("/api/v2/projects", { name: "颜色演练", workspaces: [] });
      var t1 = await post("/api/v2/tasks", { project_id: p1.id, title: "卡住的活", goal: "g", stage: "验证", state: "blocked", next_step: "等人", blockers: ["缺 nexus 账号"] });
      await post("/api/v2/log", { task_id: t1.id, summary: "今天卡住了", actor: "human", state: "blocked", next_step: "等人", event_id: "cn:1" });
      await refresh(); await wait(800);

      // 设计原则：状态不只靠颜色。凡是靠颜色表达状态的元素，必须同时有可读的文字。
      // 装饰性的时间线圆点（.node）不算——它的含义已在同一条记录的文字里。
      var SEL = ".chip.danger, .chip.warn, .pstage.warn, .banner.danger, .pline .k.danger, .pline .v.danger, .blocker, .gap, .hbanner";
      var seen = 0, bad = [], names = [];
      var routes = [["#/", "走廊"], ["#/p/" + p1.id, "项目页"], ["#/report", "报告"]];
      for (var r = 0; r < routes.length; r++) {
        location.hash = routes[r][0]; await wait(1800);
        var els = [].slice.call(document.querySelectorAll(SEL));
        for (var i = 0; i < els.length; i++) {
          seen++;
          var txt = (els[i].innerText || "").trim();
          var hasReadable = /[\u4e00-\u9fa5A-Za-z0-9]/.test(txt);
          if (txt.length < 2 || !hasReadable) {
            bad.push(routes[r][1] + " " + (els[i].className || els[i].tagName) + " → 「" + txt.slice(0, 12) + "」");
          }
          if (names.length < 5 && txt) names.push(txt.replace(/\s+/g, " ").slice(0, 10));
        }
      }
      ok(seen >= 3, "N1 找到 " + seen + " 个靠颜色表达状态的元素（够多才有意义）");
      ok(bad.length === 0, "N2 它们都带可读文字" + (bad.length ? "（有问题的：" + bad.join("；") + "）" : ""));
      ok(names.length > 0, "N3 样例：" + names.join(" / "));
"""

SCALE = r"""
      var t0 = performance.now();
      for (var i = 1; i <= 200; i++) {
        var pr = await post("/api/v2/projects", { name: "规模项目 " + i, workspaces: [] });
        await post("/api/v2/tasks", {
          project_id: pr.id, title: "任务 " + i, goal: "g", stage: "实现",
          state: (i % 7 === 0) ? "blocked" : "doing", next_step: "下一步 " + i,
          blockers: (i % 7 === 0) ? ["卡住 " + i] : []
        });
      }
      var seedMs = performance.now() - t0;
      var payload = await (await fetch("/api/v2/projects")).text();
      ok(true, "O0b /api/v2/projects 响应 " + Math.round(payload.length / 1024) + " KB");
      ok(true, "O0 造数据用了 " + Math.round(seedMs) + " ms（200 项目 / 200 任务）");

      // 一次完整刷新：拉数据 + 渲染
      location.hash = "#/";
      var t1 = performance.now();
      await refresh();
      await wait(50);
      var refreshMs = performance.now() - t1;

      var rows = document.querySelectorAll(".prow").length;
      var de = document.documentElement;
      ok(rows >= 200, "O1 走廊渲染了 " + rows + " 行");
      ok(de.scrollWidth - window.innerWidth <= 1, "O2 200 个项目下没有横向溢出");
      ok(refreshMs < 3000, "O3 一次完整刷新 " + Math.round(refreshMs) + " ms（上限 3000）");

      // 纯渲染（不含网络）
      var t2 = performance.now();
      render();
      await wait(30);
      var renderMs = performance.now() - t2;
      ok(renderMs < 1500, "O4 纯渲染 " + Math.round(renderMs) + " ms（上限 1500）");
      // 真正的滚动在 #view 内部，文档高度等于视口高度是设计如此
      var viewBox = q("#view");
      ok(viewBox.scrollHeight > 15000, "O5 内容区真的滚起来了（scrollHeight " + viewBox.scrollHeight + "px，200 行）");
"""

ADOPT_UPDATE = r"""
      // 预置一份"标记段过期"的 AGENTS.md，再走界面接入：应显示将更新 / 已更新
      var pr = await post("/api/v2/projects", { name: "更新演练", workspaces: [{ path: "__WS_A__", role: "main" }] });
      await refresh(); location.hash = "#/p/" + pr.id;
      // 等按钮出现再点：项目页是异步渲染的，固定 sleep 在虚拟时间下可能等于没等
      ok(await until(function () { return !!q("#btnAdopt"); }, 10000), "P0 项目页渲染出接入按钮");
      q("#btnAdopt").click();
      await until(function () { return (q("#dialog").innerText || "").indexOf("接入前的预览") >= 0; }, 10000);
      var prev = q("#dialog").innerText;
      ok(prev.indexOf("将更新标记段") >= 0, "P1 预览显示「将更新标记段」");
      ok(prev.indexOf("updated") < 0, "P2 预览里没有裸露的英文状态");
      ok(!!q("#doAdopt"), "P3 有过期段落时确认按钮存在（否则这条路点不下去）");
      q("#doAdopt").click();
      for (var i = 0; i < 25; i++) { await wait(300); if ((q("#dialog").innerText || "").indexOf("接入 AI 工具") >= 0) break; }
      await wait(800);
      var res = q("#dialog").innerText;
      ok(res.indexOf("已更新标记段") >= 0, "P4 结果弹窗显示「已更新标记段」");
      ok(res.indexOf("更新了标记段") >= 0, "P5 并说明只改标记段");
"""

DIALOGS = r"""
      var pr = await post("/api/v2/projects", { name: "弹窗演练", workspaces: [{ path: "__WS_A__", role: "main" }] });
      var t1 = await post("/api/v2/tasks", { project_id: pr.id, title: "把登录页换成新设计并接上错误态与埋点", goal: "减少首次登录放弃率", stage: "实现", state: "doing", next_step: "接上接口错误态" });
      await refresh(); location.hash = "#/p/" + pr.id;
      await until(function () { return !!q("#btnRecord"); }, 10000);
      await wait(400);

      function fits(name) {
        var d = q(".dialog");
        if (!d) { ok(false, name + "：弹窗没出现"); return; }
        var r = d.getBoundingClientRect();
        var okBox = r.left >= -1 && r.top >= -1 && r.right <= window.innerWidth + 1 && r.bottom <= window.innerHeight + 1;
        ok(okBox, name + " 完整在视口里（left " + Math.round(r.left) + ", top " + Math.round(r.top) + ", right " + Math.round(r.right) + "/" + window.innerWidth + ", bottom " + Math.round(r.bottom) + "/" + window.innerHeight + "）");
        // 底部按钮必须看得见，否则这条路在窄屏上等于没有
        var btns = [].slice.call(d.querySelectorAll("footer .btn"));
        var hidden = btns.filter(function (b) { var br = b.getBoundingClientRect(); return br.bottom > window.innerHeight + 1 || br.right > window.innerWidth + 1 || br.width === 0; });
        ok(btns.length > 0 && hidden.length === 0, name + " 底部 " + btns.length + " 个按钮都在视口内");
        // 内容比视口高时，应当是弹窗内部在滚，而不是把底部按钮顶出屏幕
        var body = d.querySelector(".body");
        if (body) {
          var scrolls = body.scrollHeight > body.clientHeight + 1;
          ok(true, name + " 内容区" + (scrolls ? ("可滚（" + body.scrollHeight + " > " + body.clientHeight + "）") : "放得下") + "，底部始终可见");
        }
      }

      q("#btnRecord").click();
      await until(function () { return q("#modal").classList.contains("on"); }, 8000);
      await wait(500);
      fits("R1 记录状态");
      q("#dialog [data-close]").click(); await wait(400);

      q("#btnNewTask").click();
      await until(function () { return q("#modal").classList.contains("on"); }, 8000);
      await wait(500);
      fits("R2 新建任务");
      q("#dialog [data-close]").click(); await wait(400);

      q("#btnAdopt").click();
      await until(function () { return (q("#dialog").innerText || "").indexOf("接入前的预览") >= 0; }, 10000);
      await wait(500);
      fits("R3 接入预览");
"""

OFFLINE_TALK = r"""
      // 出错时界面得说人话：浏览器给的英文（Failed to fetch 之类）与服务端拒绝的英文原文，
      // 都必须翻成中文；而且"没写进去"要留在弹窗里，不能一闪而过。
      var p = await post("/api/v2/projects", { name: "断网演练", workspaces: [{ path: "__WS_A__", role: "main" }] });
      var t = await post("/api/v2/tasks", {
        project_id: p.id, title: "断网时也要说人话", goal: "g", stage: "实现", state: "doing",
        next_step: "x", done_criteria: [{ text: "条件一", done: false }]
      });
      await post("/api/v2/log", { task_id: t.id, summary: "先记一条", actor: "human", state: "doing", event_id: "of:1" });
      await refresh(); location.hash = "#/"; await wait(1200);

      // 1) 翻译规则本身（改前 network / no workspace / not a folder 都是英文裸奔）
      var cases = [
        ["TypeError: Failed to fetch", "请求没有送到服务"],
        ["not a folder: E:\\tmp\\a.txt", "不是一个文件夹"],
        ["this project has no workspace; nothing to compare", "还没绑定工作区"],
        ["task not found: t-404", "找不到这项任务"]
      ];
      var missed = cases.filter(function (c) { return friendlyError(c[0]).indexOf(c[1]) < 0; });
      ok(missed.length === 0, "S1 英文原文都翻成中文" + (missed.length ? "（漏了：" + missed.map(function (c) { return c[0]; }).join("；") + "）" : ""));

      // 2) 断网后逐条真实路径
      var realFetch = window.fetch;
      window.fetch = function () { return Promise.reject(new TypeError("Failed to fetch")); };
      await refresh(); await wait(300);

      location.hash = "#/p/" + p.id; await wait(600);
      ok(await until(function () { return (q("#view").innerText || "").indexOf("上次读到的数据") >= 0 && !!q("#btnRetry"); }, 10000),
         "S2a 项目页也有离线横幅（不是只有走廊才说）");
      ok(await until(function () { return (q("#evBody").innerText || "").indexOf("证据读取失败") >= 0; }, 10000), "S2 证据读不到时明说「证据读取失败」");
      ok(q("#evBody").innerText.indexOf("Failed to fetch") < 0, "S3 证据失败的原因不是英文原文");

      q("#btnHandoff").click();
      ok(await until(function () { var x = q("#toast"); return x.classList.contains("on") && x.innerText.indexOf("生成续接摘要失败") >= 0; }, 10000), "S4 接力失败有说明");
      ok(q("#toast").innerText.indexOf("Failed to fetch") < 0, "S5 接力失败的原因不是英文原文");

      var cb = q(".crit input");
      ok(!!cb, "S6 找到可勾的完成条件");
      if (cb) {
        cb.click();
        ok(await until(function () { return (q("#toast").innerText || "").indexOf("保存失败") >= 0; }, 10000), "S7 勾选落库失败有说明");
        ok(q("#toast").innerText.indexOf("Failed to fetch") < 0, "S8 勾选失败的原因不是英文原文");
        ok(cb.checked === false, "S9 勾选失败后复选框回滚（不假装已保存）");
      }

      location.hash = "#/settings"; await wait(800);
      ok(await until(function () { return (q("#view").innerText || "").indexOf("请求没有送到服务") >= 0; }, 10000), "S10 设置页读不到服务时给中文原因");
      ok(q("#view").innerText.indexOf("Failed to fetch") < 0, "S11 设置页不出现英文原文");
      ok(q("#view").innerText.indexOf("上次读到的数据") >= 0 && !!q("#btnRetry"), "S11a 设置页也有离线横幅");

      location.hash = "#/"; await wait(700);
      q("#btnRecord").click();
      await until(function () { return !!q("#rSum"); }, 8000); await wait(300);
      setVal(q("#rSum"), "断网时写一条");
      q("#rGo").click();
      ok(await until(function () { var e = q("#rErr"); return e && e.classList.contains("on"); }, 10000), "S12 断网写入的报错留在弹窗里");
      var et = q("#rErr").innerText || "";
      ok(/写入被拒/.test(et) && /请求没有送到服务/.test(et) && et.indexOf("Failed to fetch") < 0,
         "S13 断网写入的报错是中文且说明没写进去（" + et.slice(0, 50) + "）");
      ok(q("#modal").classList.contains("on"), "S14 写入失败时弹窗不关");
      ok(!q("#rGo").disabled && q("#rGo").innerText.trim() === "写入", "S15 写入按钮恢复可点（不停在「写入中…」）");
      q("#dialog [data-close]").click(); await wait(300);

      // 3) 走廊以外的页面同样得说"这是上次数据"，而且「重试」要真的能恢复
      location.hash = "#/report"; await wait(600);
      await refresh();
      ok(await until(function () {
        var txt = q("#view").innerText || "";
        return txt.indexOf("上次读到的数据") >= 0 && txt.indexOf("Failed to fetch") < 0 && !!q("#btnRetry");
      }, 12000), "S16 断网时报告页也有离线横幅（中文原因 + 重试）");

      window.fetch = realFetch;
      q("#btnRetry").click();
      ok(await until(function () {
        var txt = q("#view").innerText || "";
        return txt.indexOf("上次读到的数据") < 0 && !q("#btnRetry") && (q("#srcLine").innerText || "").indexOf("已连接") >= 0;
      }, 15000), "S17 点「重试」后横幅消失、数据源回到已连接");

      // 4) 从没连上过的情形：侧栏也不能把英文原文写在脸上
      LIVE.on = false; LIVE.error = "TypeError: Failed to fetch"; render(); await wait(500);
      var src = q("#srcLine").innerText || "";
      ok(/演示数据/.test(src) && src.indexOf("Failed to fetch") < 0, "S18 演示数据时侧栏原因是中文（" + src + "）");
      LIVE.on = true; LIVE.error = null; await refresh(); await wait(300);
"""

EMPTY_STATES = r"""
      // 空态与表单校验：没数据时要说清"下一步做什么"，校验失败要把话说在弹窗里。
      await refresh(); location.hash = "#/"; await wait(1200);
      ok(await until(function () { return (q("#view").innerText || "").indexOf("建第一个项目") >= 0; }, 10000), "U1 空库给出「建第一个项目」这一步");
      ok(q("#view").innerText.indexOf("0 个项目在跑") < 0, "U2 空库不显示 0 计数");

      q("#btnCreateProject").click(); await wait(400);
      ok(!!q("#pickBlank"), "U3 新增项目先问「导入还是空白」");
      q("#pickBlank").click(); await wait(400);
      q("#formGo").click(); await wait(400);
      ok(q("#formErr").classList.contains("on") && q("#formErr").innerText.indexOf("不能为空") >= 0, "U4 必填留空：错误就地显示");
      ok(q("#modal").classList.contains("on"), "U5 校验失败时弹窗不关");
      setVal(q("#dialog [data-f=name]"), "空态项目");
      q("#formGo").click();
      var pid = null;
      ok(await until(async function () {
        var ps = (await (await fetch("/api/v2/projects")).json()).projects;
        var one = ps.filter(function (x) { return x.name === "空态项目"; })[0];
        pid = one ? one.id : null;
        return !!pid;
      }, 10000), "U6 填上名字就能建成功");
      await refresh();
      location.hash = "#/p/" + pid;
      ok(await until(function () {
        var txt = q("#view").innerText || "";
        return txt.indexOf("未绑定工作区") >= 0 && txt.indexOf("这个项目还没有任务") >= 0 && txt.indexOf("这个项目要完成什么？") >= 0;
      }, 12000), "U7 没绑工作区 + 0 任务：项目页把两件事都说清楚");
      q("#btnDoc").click();
      ok(await until(function () {
        var x = q("#toast");
        return x.classList.contains("on") && x.innerText.indexOf("还没绑定工作区") >= 0;
      }, 10000), "U8 没绑工作区时开文档：错误翻成中文");
      ok(q("#toast").innerText.indexOf("no workspace") < 0, "U9 不出现英文原文 no workspace");

      location.hash = "#/report";
      ok(await until(function () { return (q("#view").innerText || "").indexOf("这个区间没有任何记录") >= 0; }, 12000), "U10 报告 0 条时明说「任何记录」");

      location.hash = "#/"; await wait(900);
      q("#btnNewProject").click(); await wait(400);
      q("#pickBlank").click(); await wait(400);
      setVal(q("#dialog [data-f=name]"), "空态项目");
      q("#formGo").click();
      ok(await until(function () { var e = q("#formErr"); return e.classList.contains("on") && e.innerText.indexOf("已经有一个叫") >= 0; }, 10000), "U11 撞名：服务端拒绝原因翻成中文留在弹窗");
      ok(q("#formErr").innerText.indexOf("already exists") < 0, "U12 不出现英文原文 already exists");
      ok(q("#modal").classList.contains("on") && !q("#formGo").disabled && q("#formGo").innerText.trim() === "建项目", "U13 被拒后弹窗还在、按钮恢复可点");
      q("#dialog [data-close]").click(); await wait(300);
"""

SCENARIOS = [
    ("A 键盘导航", KEYBOARD, None),
    ("V 多项目总览", PORTFOLIO, None),
    ("H 完整版设置告警", DOCTOR_BANNER, None),
    ("W 零任务项目也能记进展", QUICK_LOG, None),
    ("B 恢复被放弃的任务", REVIVE, None),
    ("C 解绑工作区", UNBIND, ("__WS_A__", "__WS_B__")),
    ("D 报告的上周与不成立区间", REPORT, None),
    ("E 批量接入预览", BULK, ("__WS_A__",)),
    ("F 720px", NARROW.replace("__NARROW__", "true"), ("__WS_A__",), "720,1000"),
    ("G 900px", NARROW.replace("__NARROW__", "true"), ("__WS_A__",), "900,1000"),
    ("H 1024px", NARROW.replace("__NARROW__", "false"), ("__WS_A__",), "1024,1000"),
    ("I 1180px", NARROW.replace("__NARROW__", "false"), ("__WS_A__",), "1180,1000"),
    ("J 键盘焦点", FOCUS, None),
    ("K Tab 顺序", TABORDER, None),
    ("L 对比度", CONTRAST, None),
    ("M 对比度·其它页", CONTRAST2, ("__WS_A__",)),
    ("N 颜色之外有文字", COLORNOTONLY, None),
    ("O 规模 200", SCALE, None),
    ("P 接入更新", ADOPT_UPDATE, ("__WS_A__",)),
    # Chrome headless 最小窗口宽度是 500：要更小的请求都只给 500，再小的截图是被裁的
    ("Q 500px（Chrome 下限）", NARROW.replace("__NARROW__", "true"), ("__WS_A__",), "500,1000"),
    ("R 弹窗 @500x900", DIALOGS, ("__WS_A__",), "500,900"),
    ("S 弹窗 @500x460（矮窗口）", DIALOGS, ("__WS_A__",), "500,460"),
    ("T 断网与报错说人话", OFFLINE_TALK, ("__WS_A__",)),
    ("U 空态与表单校验", EMPTY_STATES, None),
]


MARKER_BEGIN = "<!-- task-center:begin（本段由任务中心生成，可整段删除或改写） -->"
MARKER_END = "<!-- task-center:end -->"


def seed_stale_block(data, ws, ws2):
    """三个文件都预置好，且标记段都是旧的：
    这样"这次要写入的"就只有 updated——否则 created 会顺带给出确认按钮，测不出问题。"""
    stale = f"# 我的项目\n\n自己的说明，不许动。\n\n{MARKER_BEGIN}\n旧的接入说明（缺状态词汇）\n{MARKER_END}\n"
    (ws / "AGENTS.md").write_text(stale, encoding="utf-8")
    (ws / "CLAUDE.md").write_text(stale, encoding="utf-8")
    (ws / ".mcp.json").write_text('{"mcpServers": {"taskcenter": {"command": "x"}}}\n', encoding="utf-8")


def run_one(spec):
    """跑单个场景。每个场景自带服务/数据/浏览器，所以可以并行——只是 harness 文件名必须唯一。"""
    name, js, needs, *rest = spec
    window_size = rest[0] if rest else "1440,1000"
    if needs:
        def builder(ctx, js=js):
            return js.replace("__WS_A__", ctx["ws"]).replace("__WS_B__", ctx["ws2"])
        body = builder
    else:
        body = js
    seed = seed_stale_block if name.startswith("P ") else None
    lines, note = d.run(body, budget_ms=120000, window_size=window_size, seed=seed)
    return name, lines, note


def main() -> int:
    all_lines, failures = [], 0
    # 串行要 8x 秒；这些场景彼此不共享任何东西，并行把反馈时间压到 1/3 左右。
    workers = max(1, min(3, len(SCENARIOS)))
    with ThreadPoolExecutor(max_workers=workers) as pool:
        results = list(pool.map(run_one, SCENARIOS))
    for name, lines, note in results:
        print(f"— {name}")
        if note:
            print("  FAIL  " + note)
            failures += 1
            continue
        for line in lines:
            print("  " + line)
        all_lines.extend(lines)
        failures += sum(1 for l in lines if l.startswith("FAIL"))
    print()
    if failures:
        print(f"{len(all_lines) - failures}/{len(all_lines)} 通过，{failures} 项失败")
        return 1
    print(f"{len(all_lines)}/{len(all_lines)} 通过")
    return 0


if __name__ == "__main__":
    sys.exit(main())
