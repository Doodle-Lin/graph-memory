/* ------------------------------------------------------------------ data */
const teamOnly = document.body.classList.contains("team-only");
let T0 = new Date("2026-11-26T10:10:00+08:00");
const HOSTS = {
  "claude-code": { color:"#b4623a", label:"claude-code" },
  "codex":       { color:"#1f6f5c", label:"codex" },
  "dsh":         { color:"#38598f", label:"dsh" },
  "human":       { color:"#6b6f76", label:"我" }
};
const ago = (min) => new Date(T0.getTime() - min*60000);
const fmt = (d) => {
  const m = Math.round((T0 - d)/60000);
  if (m < 1) return "刚刚";
  if (m < 60) return m + " 分钟前";
  const h = Math.round(m/60);
  if (h < 24) return h + " 小时前";
  return Math.round(h/24) + " 天前";
};

const PROJECTS = [
  {
    id:"gm", name:"Graph Memory", stage:"验证中", status:"active",
    workspaces:[
      {path:"E:\\workspace\\graph-memory", role:"main"},
      {path:"E:\\workspace\\gm-docs", role:"sub"},
      {path:"D:\\design\\task-center", role:"reference"}
    ],
    git:{branch:"main", ahead:3, dirty:7},
    hosts:["claude-code","codex"],
    tasks:[
      {
        id:"gm-t1", title:"任务与日志数据模型定稿", stage:"设计", state:"doing",
        goal:"把状态从 work_log 的元数据里拆出来，做成可查询、可排序、可汇总的一等公民。",
        next:"写 S1 的 DDL 与 CLI 写入路径，先跑通一个项目",
        criteria:[
          {text:"tasks / logs / workspaces 三张表 DDL 有评审记录", done:true},
          {text:"MCP v2 工具面冻结为 5 个，写进契约文档", done:false},
          {text:"备份白名单与恢复建表同步改，往返校验通过", done:false}
        ],
        logs:[
          {at:ago(12), actor:"claude-code", summary:"把现有 work_log 的五个必填字段与四值状态读完了，结论是它只能表达「一天的摘要」，表达不了「一项工作从开始到结束」。"},
          {at:ago(190), actor:"human", summary:"确认不迁就旧结构：任务与日志分表，日志 append-only。", next:"按这个前提重画数据模型"},
          {at:ago(1520), actor:"codex", summary:"读了 memory_store.rs 的建表与备份逻辑，新增表必须同步改 snapshot 白名单，否则恢复到旧二进制会崩。"}
        ]
      },
      {
        id:"gm-t2", title:"项目锚点文件 .workpilot/project.json", stage:"实现", state:"doing",
        goal:"让 AI 在任何子目录里都能认出这是哪个项目，不必猜 project_id。",
        next:"定 JSON schema 与校验失败时的降级行为",
        criteria:[
          {text:"15 行以内，人能读、AI 能改", done:true},
          {text:"锚点与库不一致时以库为准，并给出可见提示", done:false}
        ],
        logs:[
          {at:ago(58), actor:"codex", summary:"草拟了 schema：project_id / name / workspaces / hint 四个键，多余键拒绝。"}
        ]
      },
      {
        id:"gm-t3", title:"旧 work_log 迁移脚本", stage:"实现", state:"blocked",
        goal:"1.0.0 已有的真实写入不能丢，至少要以只读形式可查。",
        next:"等归属判定规则定稿",
        blockers:["旧记录的目录归属无法自动判定：一个目录对应一个项目的老模型下，有一批记录落在收件箱里，搬还是不搬没有依据。"],
        criteria:[
          {text:"迁移后 export→verify→restore 计数一致", done:false}
        ],
        logs:[
          {at:ago(1450), actor:"human", summary:"试跑了 200 条旧记录，其中 37 条落在「未归属收件箱」，没有足够信息判断属于哪个项目，先停在这里。"}
        ]
      },
      {
        id:"gm-t4", title:"看板信息密度实测", stage:"验证", state:"todo",
        goal:"验证「10 秒内说出下一步」这个门槛是不是真的能达到。",
        next:"等主界面原型出来后抽样 10 次",
        criteria:[{text:"抽样 10 次 ≥8 次成功", done:false}],
        logs:[]
      }
    ]
  },
  {
    id:"nss", name:"车载 NSS 反馈打标", stage:"设计中", status:"active",
    workspaces:[{path:"E:\\workspace\\nss-tagging", role:"main"}],
    git:{branch:"feat/skill-v2", ahead:0, dirty:2},
    hosts:["claude-code"],
    tasks:[
      {
        id:"nss-t1", title:"把打标规则从脚本搬进 skill", stage:"设计", state:"doing",
        goal:"让任何一个 AI 工具接上就能按同一套维度打标，不再依赖某个人记得规则。",
        next:"整理一级/二级维度的匹配优先级表",
        criteria:[
          {text:"维度表覆盖 6 个模块", done:true},
          {text:"跨模块检测有反例用例", done:false}
        ],
        logs:[
          {at:ago(240), actor:"claude-code", summary:"读完旧脚本，发现无效反馈过滤与一级维度匹配是两套逻辑，合并会丢边界，建议拆成两步。"}
        ]
      }
    ]
  },
  {
    id:"seres", name:"Seres 流水线部署", stage:"实现", state:"active",
    workspaces:[{path:"E:\\workspace\\seres-deploy", role:"main"}],
    git:{branch:"main", ahead:1, dirty:14},
    hosts:["dsh"],
    tasks:[
      {
        id:"seres-t1", title:"Dockerfile 内网源替换", stage:"实现", state:"blocked",
        goal:"在 Seres 内网流水线上能把镜像拉下来，不依赖公网。",
        next:"拿到 nexus 的只读账号后重试拉取",
        blockers:["apt 源替换后 pip 仍走公网，怀疑基础镜像里写死了 index-url。"],
        criteria:[
          {text:"三条源全部走内网，构建成功一次", done:false},
          {text:"失败时日志能看出是哪一条源", done:false}
        ],
        logs:[
          {at:ago(1600), actor:"dsh", summary:"镜像源与 apt 源已改完，构建停在 pip install，日志显示仍在访问 pypi.org。"}
        ]
      }
    ]
  },
  {
    id:"fr", name:"财报看板 fr-insight", stage:"发布", status:"active",
    workspaces:[{path:"E:\\workspace\\fr-insight", role:"main"}],
    git:{branch:"main", ahead:0, dirty:0},
    hosts:["codex"],
    tasks:[
      {
        id:"fr-t1", title:"港股年报模板补齐", stage:"验证", state:"done",
        goal:"港股与 A 股共用一套抽取逻辑，减少两条维护线。",
        next:"等下一份真实年报验证",
        criteria:[
          {text:"3 份港股年报抽取字段齐全", done:true},
          {text:"与 A 股模板字段对齐表", done:true}
        ],
        logs:[
          {at:ago(2900), actor:"codex", summary:"补完港股模板，三份年报抽取字段齐全，与 A 股对齐表已更新。"}
        ]
      }
    ]
  },
  {
    id:"rust", name:"Rust 异步（个人学习）", stage:"暂停", status:"paused",
    workspaces:[{path:"E:\\workspace\\rust-async-lab", role:"main"}],
    git:{branch:"main", ahead:0, dirty:1},
    hosts:[],
    tasks:[],
    dormant:true
  }
];

const NOTES = [
  {project:"gm", text:"备份快照对未知表直接拒绝 —— 加表必须同步改白名单与恢复建表", at:ago(1520)},
  {project:"gm", text:"看板用 json_extract 实时聚合就够，不要先建派生表", at:ago(4300)},
  {project:"nss", text:"无效反馈过滤必须先跑，否则二级维度会被无效文本污染", at:ago(2600)}
];

/* ------------------------------------------------------------- 数据源：真实 / 演示
   页面由服务同源托管（graph-memory-service --web-root <dir>）时走 /api/v2；直接双击打开
   file:// 时没有同源后端，就退回演示数据，并在侧栏明确写出当前是哪一种。绝不在两者之间
   伪装：连不上就显示"演示数据"和原因，不假装连上了。                                   */
const LIVE = { on: false, error: null, stale: false };
// 最近一次体检结论（loadLive 填充）。走廊顶部据此提示"有影响可观测性的项"。
let DOCTOR = null;

/* 所有请求都带超时：服务卡住时按钮会一直停在"保存中…"，那是最难查的一种"点了没反应"。
   `window.__apiTimeout` 只是给自检留的口子，正常永远是 12 秒。 */
const apiTimeoutMs = () => window.__apiTimeout || 12000;
async function api(path, body) {
  const ctrl = new AbortController();
  const timer = setTimeout(() => ctrl.abort(), ["/staff/repairTree","/staff/pickProject"].includes(path)?900000:apiTimeoutMs());
  const init = { signal: ctrl.signal };
  if (body !== undefined) {
    init.method = "POST";
    init.headers = { "Content-Type": "application/json" };
    init.body = JSON.stringify(body);
  }
  try {
    const res = await fetch(path, init);
    const text = await res.text();
    let data = null;
    if (text) {
      try { data = JSON.parse(text); }
      catch (e) { throw new Error("接口返回的不是 JSON：" + text.slice(0, 120)); }
    }
    if (!res.ok) throw new Error((data && data.error) || (res.status + " " + res.statusText));
    return data;
  } catch (e) {
    if (e && e.name === "AbortError") {
      throw new Error(`服务 ${Math.round(apiTimeoutMs() / 1000)} 秒没有响应，可能卡住了`);
    }
    throw e;
  } finally {
    clearTimeout(timer);
  }
}

function actorKey(name) {
  const key = (name || "").trim() || "human";
  if (!HOSTS[key]) HOSTS[key] = { color: "#7a7f86", label: key };
  return key;
}

async function loadLive() {
  const projects = (await api("/api/v2/projects")).projects || [];
  const tasks = (await api("/api/v2/tasks/list", {})).tasks || [];
  const entries = (await api("/api/v2/report", {})).entries || [];
  // 会话观测：只取一次，按项目挂到行上。取不到就当没有——不猜。
  let activity = { gaps: [], sessions: [] };
  try { activity = await api("/api/v2/activity"); } catch (e) { /* 老构建没有这个端点 */ }
  // 体检结论也带一份：走廊顶部只在"有影响可观测性的项"时提示一句。
  try { DOCTOR = await api("/api/v2/doctor"); } catch (e) { DOCTOR = null; }
  const gapByProject = {};
  (activity.gaps || []).forEach(g => { gapByProject[g.project_id] = g; });
  const lastSessionByProject = {};
  const sessionsByProject = {};
  (activity.sessions || []).forEach(s => {
    if (!s.project_id) return;
    (sessionsByProject[s.project_id] ||= []).push({
      at: s.closed_at || s.started_at,
      host: s.host || "unknown",
      gap: !!s.gap,
      logsAfter: typeof s.logs_after === "number" ? s.logs_after : null,
      open: !s.closed_at
    });
    if (!s.closed_at) return;
    if (!lastSessionByProject[s.project_id] || s.closed_at > lastSessionByProject[s.project_id]) {
      lastSessionByProject[s.project_id] = s.closed_at;
    }
  });
  Object.values(sessionsByProject).forEach(list =>
    list.sort((a, b) => (a.at < b.at ? 1 : -1)));
  return projects.map(p => {
    const mine = tasks.filter(t => t.project_id === p.id);
    const mapped = mine.map(t => ({
      id: t.id,
      title: t.title,
      goal: t.goal,
      stage: t.stage || "—",
      state: t.state,
      next: t.next_step,
      blockers: t.blockers || [],
      updated_at: t.updated_at,
      version: t.version,
      criteria: (t.done_criteria || []).map(c => ({ text: c.text, done: !!c.done })),
      logs: entries
        .filter(e => e.task_id === t.id)
        .sort((a, b) => (a.at < b.at ? 1 : -1))
        .map(e => ({ at: new Date(e.at), actor: actorKey(e.actor), summary: e.summary,
                     next: e.next_after || undefined }))
    }));
    const hosts = [...new Set(mapped.flatMap(t => t.logs.map(l => l.actor)))];
    // 项目阶段取"最近更新的那个任务"，跳过已放弃的（放弃的任务不代表项目现在在哪一步）。
    const newest = mapped.filter(t => t.state !== "abandoned")
      .sort((a, b) => (a.updated_at < b.updated_at ? 1 : -1))[0];
    return {
      id: p.id, name: p.name, status: p.status || "active",
      stage: newest ? newest.stage : "—",
      workspaces: p.workspaces || [],
      hosts, tasks: mapped, discussion: p.discussion,
      gap: gapByProject[p.id] || null,
      lastSessionAt: lastSessionByProject[p.id] || null,
      sessions: (sessionsByProject[p.id] || []).slice(0, 6),
      dormant: mapped.length === 0
    };
  });
}

async function refresh() {
  if (!LIVE.on) {
    // 首次就没连上：重试必须真的重建连接，而不是立刻又画一遍演示数据。
    try {
      const fresh = await loadLive();
      T0 = new Date();
      PROJECTS.splice(0, PROJECTS.length, ...fresh);
      LIVE.on = true;
      LIVE.error = null;
      LIVE.stale = false;
      LIVE.updatedAt = new Date();
    } catch (e) {
      LIVE.error = e.message;
      // 还没连上：过几秒再试，别让"服务没起"变成需要人手动点一次的状态。
      scheduleStaleRetry();
    }
    render();
    return;
  }
  try {
    const fresh = await loadLive();
    PROJECTS.splice(0, PROJECTS.length, ...fresh);
    LIVE.error = null;
    LIVE.stale = false;
    LIVE.updatedAt = new Date();
    if (staleRetryTimer) { clearTimeout(staleRetryTimer); staleRetryTimer = null; }
  } catch (e) {
    // 读不到就明说"这是上次的数据"，不清空、不假装还在线。
    LIVE.error = e.message;
    LIVE.stale = true;
    scheduleStaleRetry();
  }
  render();
}

/* 自动同步：AI 在别的窗口写完，切回来就该看到，不用手动刷新。
   三条护栏：页面不可见不刷、弹窗开着不刷、正在输入框里打字不刷（避免打断/丢输入）。 */
function canAutoRefresh() {
  if (!LIVE.on || document.hidden) return false;
  if ($(".roundtable") && !LIVE.stale) return false; // 讨论区独立刷新，不打断阅读
  const modal = $("#modal");
  if (modal && modal.classList.contains("on")) return false;
  const active = document.activeElement;
  if (active && active.matches && active.matches("input, textarea, select")) return false;
  return true;
}
let lastAutoRefresh = 0;
async function maybeAutoRefresh(force) {
  const now = Date.now();
  if (!force && now - lastAutoRefresh < 5000) return;
  if (!canAutoRefresh()) return;
  lastAutoRefresh = now;
  await refresh();
}

/* 服务重启（升级、崩溃后重启）很常见，不该让用户一直盯着"离线"手点重试。 */
let staleRetryTimer = null;
function scheduleStaleRetry() {
  if (staleRetryTimer) return;
  staleRetryTimer = setTimeout(() => {
    staleRetryTimer = null;
    // 两种都值得再试：读过的数据过期了，或者压根一次都没连上。
    if (!LIVE.on || LIVE.stale) {
      if (document.hidden) { scheduleStaleRetry(); return; } // 后台不刷，切回来再说
      refresh();
    }
  }, 5000);
}

function offlineBanner() {
  if (LIVE.stale) {
    // 原因也走 friendlyError：网络层失败原本是英文原文，会在这里裸奔。
    return `<div class="banner"><span>连不上服务（${esc(friendlyError(LIVE.error || "") || "未知原因")}），下面显示的是上次读到的数据。</span>
      <button class="btn" id="btnRetry">重试</button></div>`;
  }
  // 首次就连不上：PROJECTS 里还是演示数据。必须说清楚，否则人会以为那 4 个项目是自己的。
  if (!LIVE.on && (location.protocol === "http:" || location.protocol === "https:")) {
    const raw = String(LIVE.error || "");
    // 这里最常见的真实原因是"这个端口上没有服务，回的是别的页面"，原始报文留在悬停里就够。
    const why = /不是 JSON|Unexpected token|DOCTYPE/i.test(raw)
      ? "这个地址上没有任务中心服务"
      : (friendlyError(raw) || "未知原因");
    return `<div class="banner danger" id="demoBanner" title="${esc(raw)}"><span>连不上服务（${esc(why)}）。下面是<b>演示数据</b>，不是你自己的项目。</span>
      <button class="btn" id="btnRetry">重试</button></div>`;
  }
  // 直接双击打开了文件：这不是"坏了"，但也不是真实数据。
  if (!LIVE.on && location.protocol === "file:") {
    return `<div class="banner"><span>演示数据模式（直接打开了网页文件）。用 <code>start-task-center.cmd</code> 起服务，再打开它打印的地址，看到的才是你自己的数据。</span></div>`;
  }
  return "";
}

/* --------------------------------------------------------------- helpers */
const $ = (s, r=document) => r.querySelector(s);
const esc = (s) => String(s).replace(/[&<>"]/g, c => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;"}[c]));
const P = (id) => PROJECTS.find(p => p.id === id);
const currentProjectId = () => { const m = location.hash.match(/^#\/p\/([^/]+)/); return m ? m[1] : null; };
/* 项目"现在"这一行只反映还在跑的工作：放弃的任务和已完成的日志不该抢这个位置。 */
const latestLog = (p) => {
  const live = p.tasks.filter(t => t.state !== "abandoned" && t.state !== "done");
  const pool = live.length ? live : p.tasks.filter(t => t.state !== "abandoned");
  const source = pool.length ? pool : p.tasks;
  const logs = source.flatMap(t => t.logs.map(l => ({ ...l, task: t })));
  return logs.sort((a, b) => b.at - a.at)[0];
};
/* 搜索覆盖项目名、任务标题、目标、日志正文——搜"上次那个报错"也要能命中。 */
const haystack = (p) => (p.name + " " + p.tasks.map(t => t.title + " " + t.goal + " " + t.logs.map(x => x.summary).join(" ")).join(" ")).toLowerCase();

const openTasks = (p) => p.tasks.filter(t => t.state === "doing" || t.state === "blocked" || t.state === "todo");
const blockers = (p) => p.tasks.flatMap(t => t.blockers || []);
const projectStats = (p) => {
  const open = openTasks(p);
  const done = p.tasks.filter(t => t.state === "done");
  const active = open.length + done.length;
  return {
    open,
    done,
    active,
    percent: active ? Math.round(done.length * 100 / active) : 0
  };
};
const projectPhase = (p) => {
  if (blockers(p).length) return { key: "blocked", label: "阻塞" };
  const open = openTasks(p);
  if (open.length) return { key: "doing", label: "在跑" };
  if (p.tasks.some(t => t.state === "done")) return { key: "done", label: "已完成" };
  if (p.tasks.length) return { key: "dropped", label: "已放弃" };
  return { key: "empty", label: "未启动" };
};
const activityAt = (p) => {
  const values = [lastAt(p), p.lastSessionAt ? new Date(p.lastSessionAt) : null].filter(Boolean);
  return values.length ? new Date(Math.max(...values.map(x => x.getTime()))) : null;
};
const nextOf = (p) => {
  const t = p.tasks.filter(x => x.state === "blocked").concat(openTasks(p))[0];
  return t ? {task:t, text:t.next} : null;
};
const isStale = (p) => {
  const l = latestLog(p);
  if (!l) return false;
  const days = (T0 - l.at)/86400000;
  return p.tasks.some(t => t.state === "doing") && days > 3;
};
const lastAt = (p) => { const l = latestLog(p); return l ? l.at : null; };
/* 宿主 key → 显示名。走廊、缺口、报告 markdown 里各写过一遍，统一在这里，别再各自漂移。 */
const hostLabel = (h) => (HOSTS[h] ? HOSTS[h].label : (h || "未知"));
const hostDots = (hosts) => hosts.map(h => `<span class="dot" style="background:${HOSTS[h].color}" title="${HOSTS[h].label}"></span>`).join("");

const STATE_LABEL = {doing:"进行中", blocked:"阻塞", done:"已完成", todo:"未开始", abandoned:"已放弃"};

/* ---------------------------------------------------------------- render */
// -1 表示"还没有选中任何行"：第一次按 J 应该落在第一行，而不是跳过它。
let cursor = -1;
let demoEmpty = false;

function render() {
  const h = location.hash || "#/";
  document.querySelectorAll(".nav a").forEach(a => a.classList.remove("on"));
  if(window.mountStaff&&!document.querySelector('[data-nav="team"]')){
    document.querySelectorAll('.nav a[href="#/report"], .tb-nav a[href="#/report"]').forEach(a=>
      a.insertAdjacentHTML("beforebegin",'<a href="#/team" data-nav="team">我的团队</a>'));
  }
  const navKey = window.mountStaff && h==="#/team" ? "team" : h.startsWith("#/report") ? "report" : h.startsWith("#/settings") ? "settings" : "corridor";
  document.querySelector(`.nav a[data-nav="${navKey}"]`)?.classList.add("on");
  const tbHref = navKey === "team" ? "#/team" : navKey === "report" ? "#/report" : navKey === "settings" ? "#/settings" : "#/";
  document.querySelectorAll(".tb-nav a").forEach(a =>
    a.classList.toggle("on", a.getAttribute("href") === tbHref));
  $("#navCount").textContent = PROJECTS.filter(p => p.status !== "archived").length;
  $("#hosts").innerHTML = PROJECTS.filter(p => p.status !== "archived")
    .sort((a,b) => (lastAt(b) || 0) - (lastAt(a) || 0)).slice(0,7)
    .map(p => `<a class="host" href="#/p/${esc(p.id)}">${esc(p.name)}</a>`).join("");
  const src = $("#srcLine");
  const srcTop = $("#srcLineTop");
  const dot = (color) => `<span style="display:inline-block;width:6px;height:6px;border-radius:50%;background:${color};margin-right:5px"></span>`;
  const timeHint = LIVE.updatedAt
    ? ` · ${String(LIVE.updatedAt.getHours()).padStart(2, "0")}:${String(LIVE.updatedAt.getMinutes()).padStart(2, "0")} 更新`
    : "";
  const stateText = !LIVE.on
    ? `演示数据 · ${LIVE.error ? esc(friendlyError(LIVE.error).slice(0, 46)) : "未连接服务"}`
    : LIVE.stale
      ? `${dot("var(--warn)")}离线 · 显示上次数据`
      : `${dot("var(--accent)")}已连接`;
  const sourceText = stateText + (LIVE.on && !LIVE.stale ? timeHint : "");
  // 侧栏窄，只放状态 + 时间；顶部栏宽，带上地址
  const railText = sourceText;
  const topText = LIVE.on && !LIVE.stale ? `${stateText} · ${esc(location.host)}${timeHint}` : sourceText;
  if (src) src.innerHTML = railText;
  if (srcTop) srcTop.innerHTML = topText;

  if(navKey==="team"){
    $("#view").innerHTML='<header class="phead"><h1>我的团队</h1></header><div id="teamSlot" hidden></div>';
    return window.mountStaff({id:"personal",tasks:[]},$("#teamSlot"));
  }
  if (h.startsWith("#/report")) return viewReport();
  if (h.startsWith("#/settings")) return viewSettings();
  const m = h.match(/^#\/p\/([^/]+)(?:\/t\/([^/]+))?/);
  if (m) return viewProject(m[1], m[2]);
  viewCorridor();
}

function rowHtml(p, i, closed, droppedRow) {
  const l = latestLog(p);
  const nx = nextOf(p);
  const bl = blockers(p);
  const stats = projectStats(p);
  const phase = projectPhase(p);
  // 全被放弃的项目不给"完成"的灰色条：它没有做完任何事，只是不做了。
  const state = droppedRow ? "" : closed ? "done" : phase.key;
  const lean = window.__density !== "full";
  const sel = (window.__cursorActive && i === cursor) ? "sel" : "";
  const metaInline = `<span class="ptop-right"><button class="rowact quick" data-record="${p.id}" title="不用先建任务，直接记一句进展">记进展</button><button class="rowact" data-handoff="${p.id}" title="复制续接摘要并打开工作区">接力</button><span class="pmeta-inline">${l ? fmt(l.at) : "无记录"}</span></span>`;
  const staleDays = l ? Math.floor((T0 - l.at) / 86400000) : 0;
  const staleNow = isStale(p) && staleDays >= 1;
  // 两档密度都要显示：紧凑模式走的是 pstage 模板，别让同一个事实只在一种密度下可见。
  const gapChip = p.gap
    ? `<span class="chip danger" title="${esc((p.gap.reason || "") + " · 来源 " + hostLabel(p.gap.host) + " · " + fmt(new Date(p.gap.at)))}">有产出无记录</span>`
    : "";
  const phaseChip = `<span class="pstate ${phase.key === "empty" ? "unstarted" : phase.key}">${phase.label}</span>`;
  if (phase.key === "empty" && !closed && !droppedRow) {
    return `<article class="prow lean unstarted ${sel}" data-i="${i}" data-id="${p.id}">
      <div class="spine unstarted"></div>
      <div class="pbody">
        <div class="ptop">
          <span class="pname">${esc(p.name)}</span>${phaseChip}
          <span class="pstage">未建任务</span>${gapChip}${metaInline}
        </div>
      </div>
    </article>`;
  }
  const chips = lean
    ? `${phaseChip}<span class="pstage ${staleNow?"warn":""}">${esc(p.stage)}${staleNow ? ` · 最后记录 ${staleDays} 天前` : ""}</span>${gapChip}${droppedRow ? `<span class="chip ghost">全部放弃</span>` : ""}`
    : `${phaseChip}<span class="chip stage">${esc(p.stage)}</span>${bl.length ? `<span class="chip danger">阻塞 ${bl.length}</span>` : ""}${gapChip}${droppedRow ? `<span class="chip ghost">全部放弃</span>` : ""}<span class="chip ghost">${p.hosts.map(h=>HOSTS[h].label).join(" · ") || "没有记录"}</span>`;
  const nextLine = closed || (phase.key !== "doing" && phase.key !== "blocked") ? "" :
    `<div class="pline"><span class="k accent">下一步</span><span class="v ${nx?"":"muted"}" title="${nx ? esc(nx.text) : ""}">${nx ? esc(nx.text) : "未记录下一步"}</span></div>`;
  const progressLine = stats.active
    ? `<div class="pprogress"><div class="ptrack"><i style="width:${stats.percent}%"></i></div><span>${stats.done.length}/${stats.active} 个任务完成 · ${stats.open.length} 个未完成</span></div>`
    : `<div class="pprogress unstarted"><span>未建任务，先补目标再看完成度</span></div>`;
  return `
    <article class="prow ${lean?"lean":""} ${sel} ${closed?"closed":""}" data-i="${i}" data-id="${p.id}">
      <div class="spine ${state}"></div>
      <div class="pbody">
        <div class="ptop">
          <span class="pname">${esc(p.name)}</span>
          ${chips}${window.roundtable?.badge(p) || ""}
          ${lean ? metaInline : ""}
        </div>
        <div class="pline"><span class="k">现在</span><span class="v ${l?"":"muted"}" title="${l ? esc(`${l.task ? l.task.title : ""}：${l.summary}`) : ""}">${l ? esc(l.summary) : "未记录进展"}</span></div>
        ${bl.length ? `<div class="pline"><span class="k danger">卡在</span><span class="v danger" title="${esc(bl[0])}">${esc(bl[0])}</span></div>` : ""}
        ${nextLine}
        ${progressLine}
      </div>
      ${lean ? "" : `<div class="pmeta">
        <div class="t">${l ? fmt(l.at) : "—"}</div>
        <div class="git">${p.git ? `⎇ ${p.git.branch} +${p.git.ahead} ~${p.git.dirty}` : ""}</div>
        <div class="hostrow">${hostDots(p.hosts.length?p.hosts:["human"])}</div>
      </div>
      <div class="actcell"><button class="btn" data-record="${p.id}">记进展</button><button class="btn" data-jump="${p.id}">接力</button></div>`}
    </article>`;
}

function viewCorridor() {
  // 归档的项目默认不进走廊（记录都在，只是不再占位置），单独一档可查。
  const archived = PROJECTS.filter(p => p.status === "archived");
  const live = PROJECTS.filter(p => p.status !== "archived");
  const all = live.filter(p => !p.dormant);
  const dormantAll = live.filter(p => p.dormant);
  const q = (window.__q || "").trim().toLowerCase();
  const keep = (p) => !q || haystack(p).includes(q);
  const running = all.filter(p => openTasks(p).length && keep(p));
  // 「没有在跑的任务」有两种完全不同的意思，别混在一起说：
  // 有一项真做完了 → 刚结束；一条完成的都没有、全被放弃 → 已放弃（不是"做完了"）。
  const closedAll = all.filter(p => !openTasks(p).length && keep(p));
  const finished = closedAll.filter(p => p.tasks.some(t => t.state === "done"));
  const dropped = closedAll.filter(p => !p.tasks.some(t => t.state === "done"));
  const closed = finished;
  const dormant = dormantAll.filter(keep);
  const nBlocked = all.filter(p => blockers(p).length).length;
  const runningAll = live.filter(p => openTasks(p).length);
  const noTaskProjects = live.filter(p => p.dormant);
  const taskTotals = live.reduce((sum, p) => {
    const s = projectStats(p);
    sum.done += s.done.length;
    sum.active += s.active;
    return sum;
  }, { done: 0, active: 0 });
  const activityTimes = live.map(activityAt).filter(Boolean);
  const f = window.__filter || "portfolio";
  // 规范 §3：阻塞 > 有下一步 > 最近活动 > 项目名。纯规则，不做"智能排序"。
  const rank = (p) => (blockers(p).length ? 0 : nextOf(p) ? 1 : 2);
  running.sort((a, b) => {
    const ra = rank(a), rb = rank(b);
    if (ra !== rb) return ra - rb;
    const la = lastAt(a) ? lastAt(a).getTime() : 0;
    const lb = lastAt(b) ? lastAt(b).getTime() : 0;
    if (la !== lb) return lb - la;
    return a.name.localeCompare(b.name);
  });
  const portfolioRank = (p) => ({ blocked: 0, doing: 1, empty: 2, done: 3, dropped: 4 }[projectPhase(p).key] ?? 5);
  const portfolioRows = live.filter(keep).sort((a, b) => {
    const phaseGap = portfolioRank(a) - portfolioRank(b);
    if (phaseGap) return phaseGap;
    const activityGap = (activityAt(b)?.getTime() || 0) - (activityAt(a)?.getTime() || 0);
    if (activityGap) return activityGap;
    return a.name.localeCompare(b.name);
  });
  const list = f === "blocked" ? running.filter(p => blockers(p).length)
    : f === "portfolio" ? portfolioRows
    : f === "untasked" ? portfolioRows.filter(p => p.dormant)
    : f === "done" ? closed
    : f === "dropped" ? dropped
    : f === "archived" ? archived.filter(keep)
    : running;
  const emptyState = demoEmpty || (LIVE.on && PROJECTS.length === 0);
  const subLine = emptyState
    ? "从工作文件夹开始，围绕一个目标一起推敲和交付。"
    : `<b>${live.length}</b> 个项目 · <b>${runningAll.length}</b> 个在跑 · <b>${noTaskProjects.length}</b> 个未建任务 · <b>${nBlocked}</b> 个有阻塞 · 最近活动 ${activityTimes.length ? fmt(new Date(Math.max(...activityTimes.map(x => x.getTime())))) : "—"}`;
  let html = `${offlineBanner()}
    <div class="top">
      <div>
        <h1>我的项目</h1>
        <div class="sub">${subLine}</div>
      </div>
    </div>
    ${emptyState ? "" : `<section class="portfolio-pulse" aria-label="项目总览">
      <div><b>${live.length}</b><span>未归档项目</span></div>
      <div><b>${runningAll.length}</b><span>在跑</span></div>
      <div><b>${noTaskProjects.length}</b><span>未建任务</span></div>
      <div><b>${nBlocked}</b><span>有阻塞</span></div>
      <div class="portfolio-progress"><div class="ptrack"><i style="width:${taskTotals.active ? Math.round(taskTotals.done * 100 / taskTotals.active) : 0}%"></i></div><span>任务完成 ${taskTotals.done}/${taskTotals.active}</span></div>
    </section>`}
    ${(() => {
      if (!LIVE.on || !DOCTOR || !PROJECTS.length || window.__doctorDismissed) return "";
      const checks = DOCTOR.checks || [];
      const bad = checks.filter(c => c.level === "fail" || c.level === "warn");
      if (!bad.length) return "";
      const names = bad.slice(0, 3).map(c => ({
        hook_config: "hook 未配置",
        observation: "还没有登记过会话",
        adoption: "项目未接入自动写回"
      }[c.key] || c.label)).join("、") + (bad.length > 3 ? " 等" : "");
      return `<div class="hbanner" id="docBanner">
        <span>${bad.length} 项设置未完成：${esc(names)}。配好后 AI 才会自动写回；不配也可以用「记进展」手动记。</span>
        <a href="#/settings">去设置看体检</a>
        <button class="btn" data-doctor-dismiss>知道了</button>
      </div>`;
    })()}
    <div class="toolbar">
      <div class="seg" id="filter">
        <button class="${f==="portfolio"?"on":""}" data-f="portfolio">全部 ${live.length}</button>
        <button class="${f==="all"?"on":""}" data-f="all">在跑 ${runningAll.length}</button>
        <button class="${f==="blocked"?"on":""}" data-f="blocked">有阻塞</button>
        ${(noTaskProjects.length || f === "untasked") ? `<button class="${f==="untasked"?"on":""}" data-f="untasked">未建任务 ${noTaskProjects.length}</button>` : ""}
        <button class="${f==="done"?"on":""}" data-f="done">刚结束</button>
        ${dropped.length ? `<button class="${f==="dropped"?"on":""}" data-f="dropped">已放弃 ${dropped.length}</button>` : ""}
        ${archived.length ? `<button class="${f==="archived"?"on":""}" data-f="archived">已归档 ${archived.length}</button>` : ""}
      </div>
      <button class="btn" id="btnRecord">记录状态</button>
      <button class="btn primary" id="btnNewProject">${window.roundtable?"＋ 从文件夹导入":"＋ 项目"}</button>
      ${window.roundtable?'<button class="btn" id="moreProject">其他方式</button>':""}
      <div class="search" onclick="document.getElementById('q').focus()">
        <span>⌕</span><input id="q" placeholder="搜项目 / 任务 / 日志　按 / 聚焦">
      </div>
    </div>`;

  if (emptyState) {
    html += `
    <div class="empty">
      <h2>添加第一个项目</h2>
      <p>已有项目可以直接从文件夹导入。</p>
      <div class="steps">
        <div class="step"><b>1 · 建一个项目并绑文件夹</b><span>这个目录以后就是它的证据来源；一个项目可以绑多个文件夹。</span></div>
        <div class="step"><b>2 · 写第一个任务</b><span>目标 + 完成条件。没有目标的任务只是一条笔记。</span></div>
        <div class="step"><b>3 · 邀请成员</b><span>把同一份项目指令发给参与者，查看提案、异议和修订。</span></div>
      </div>
      <div style="margin-top:18px"><button class="btn primary" id="btnCreateProject">＋ 建第一个项目</button></div>
    </div>`;
    $("#view").innerHTML = html;
    $("#btnRecord").onclick = openRecord;
    const cp = $("#btnCreateProject");
    if (cp) cp.onclick = openNewProject;
    const np0 = $("#btnNewProject");
    if (np0) np0.onclick = window.roundtable ? chooseProjectFolder : openNewProject;
    if ($("#moreProject")) $("#moreProject").onclick = openNewProject;
    return;
  }

  // 「在跑」为空不代表页面为空：下面还可能有"刚结束"和"没有记录"两组。
  // 只有当三组都空时才说"没有符合条件的项目"；否则给一行提示，别用大空态盖掉真实内容。
  const nothingToShow = !list.length && !closed.length && !dropped.length && !dormant.length;
  const narrowed = !!(q || f !== "portfolio");
  html += `<div class="rows" id="rows">` + (list.length
    ? list.map((p, i) => rowHtml(p, i, f === "done" || f === "dropped", f === "dropped")).join("")
    : nothingToShow
      ? `<div class="empty" style="padding:26px"><h2>没有符合条件的项目</h2><p>${narrowed ? "换个筛选，或把搜索框清空。" : "还没有项目。"}</p></div>`
      : `<div style="padding:8px 2px 2px;color:var(--ink3);font-size:12.5px">${narrowed
          ? "没有符合条件的项目；可切回「全部」查看所有项目。"
          : "还没有项目。"}</div>`) + `</div>`;

  const collapsed = window.__collapsed || {};
  // 一大片"没有记录"的项目默认收起：第一眼该看到在做的事，不是一个空项目名录。
  // 但如果走廊上本来就没有别的可看（全是没记录的项目），收起就等于什么都不显示——
  // 真实库里有 15 个刚导入的项目，那样打开就是一片空白。这时候展开。
  // 用户点过之后以他的选择为准（存在 window.__collapsed 里）。
  const hasOtherRows = list.length + closed.length + dropped.length > 0;
  const dormantCollapsed = collapsed.dormant !== undefined
    ? !!collapsed.dormant
    : (dormant.length > 5 && hasOtherRows);
  const collapsedView = { ...collapsed, dormant: dormantCollapsed };
  const groupLabel = (key, count, text) =>
    `<button class="grouplbl" data-group="${key}" data-collapsed="${collapsedView[key] ? 1 : 0}"><span class="caret">${collapsedView[key] ? "▸" : "▾"}</span>${text} · ${count} 个</button>`;

  if (f === "all" && closed.length) {
    html += groupLabel("closed", closed.length, "刚结束");
    if (!collapsed.closed) {
      html += `<div class="rows">` + closed.map((p, i) => rowHtml(p, 100 + i, true)).join("") + `</div>`;
    }
  }
  // "全部放弃"和"做完了"是两件事：前者项目里一项完成的都没有。
  if (f === "all" && dropped.length) {
    html += groupLabel("dropped", dropped.length, "已放弃");
    if (!collapsedView.dropped) {
      html += `<div class="rows">` + dropped.map((p, i) => rowHtml(p, 200 + i, true, true)).join("") + `</div>`;
    }
  }
  if (f === "all" && dormant.length) {
    html += groupLabel("dormant", dormant.length, "没有记录");
    if (!dormantCollapsed) {
      html += `<div class="rows">` + dormant.map(p => `
        <article class="prow lean closed" data-id="${p.id}">
          <div class="spine done"></div>
          <div class="pbody"><div class="ptop"><span class="pname">${esc(p.name)}</span>
            <span class="chip done">${esc(p.stage)}</span><span class="chip ghost">没有记录 · 不算活跃</span></div></div>
        </article>`).join("") + `</div>`;
    }
  }

  $("#view").innerHTML = html;
  $("#btnRecord").onclick = () => openRecord();
  const np = $("#btnNewProject");
  if (np) np.onclick = window.roundtable ? chooseProjectFolder : openNewProject;
  if ($("#moreProject")) $("#moreProject").onclick = openNewProject;
  document.querySelectorAll("[data-group]").forEach(b => b.onclick = () => {
    window.__collapsed = window.__collapsed || {};
    // 用渲染时写下的真实状态取反：默认收起的分组第一次点击才是「展开」。(!undefined 会是 true，点了没反应。)
      window.__collapsed[b.dataset.group] = b.dataset.collapsed !== "1";
    render();
  });
  document.querySelectorAll(".prow").forEach(el => {
    el.onclick = (e) => { if (e.target.dataset.jump || e.target.dataset.handoff || e.target.dataset.record) return; location.hash = "#/p/" + el.dataset.id; };
  });
  document.querySelectorAll("[data-record]").forEach(b => b.onclick = (e) => {
    e.stopPropagation();
    openRecord(b.dataset.record);
  });
  document.querySelectorAll("[data-handoff]").forEach(b => b.onclick = (e) => {
    e.stopPropagation();
    rowHandoff(b.dataset.handoff);
  });
  document.querySelectorAll("[data-jump]").forEach(b => b.onclick = (e) => { e.stopPropagation(); rowHandoff(b.dataset.jump); });
  document.querySelectorAll("#filter button").forEach(b => b.onclick = () => {
    window.__filter = b.dataset.f;
    render();
  });
  document.querySelectorAll("[data-doctor-dismiss]").forEach(b => b.onclick = () => {
    window.__doctorDismissed = true;
    render();
  });
  const qel = $("#q");
  if (qel) {
    qel.value = window.__q || "";
    qel.oninput = (e) => { window.__q = e.target.value; window.__qFocus = true; render(); };
    qel.onblur = () => { window.__qFocus = false; };
    if (window.__qFocus) {
      qel.focus();
      const n = qel.value.length;
      try { qel.setSelectionRange(n, n); } catch (_) {}
    }
  }
}

async function viewProject(pid, tid) {
  const route = location.hash;
  const needInfo = !window.roundtable || route.split("?")[0].endsWith("/info");
  const p = P(pid);
  if (!p) { location.hash = "#/"; return; }
  // 接入/文档是否已经做过：读磁盘现状，让引导卡别一直劝人做已经做过的事。
  let adoptState = null;
  let V1M = null;
  if (LIVE.on && needInfo) {
    try { adoptState = await api("/api/v2/projects/adoption", { project_id: p.id }); } catch (e) { adoptState = null; }
    // v1 的记忆：只读展示，不搬进 v2。取不到就不显示这张卡。
    try { V1M = await api("/api/v2/v1/memories", { project_id: p.id }); } catch (e) { V1M = null; }
  }
  if (route !== location.hash) return;
  const tasks = p.tasks;
  const task = tasks.find(t => t.id === tid) || tasks[0];
  document.title = p.name + " · 任务中心";
  // 断线横幅不属于走廊：项目页同样拿的是"上次读到的数据"，得在同一处说明。
  let html = `${offlineBanner()}
    <a class="back" href="#/">← 我的项目</a>
    <div class="phead">
      <div>
        <h1><span class="pnamelink" id="btnRenameProject" title="点一下改名">${esc(p.name)}</span> <span class="chip stage">${esc(p.stage)}</span>
          ${blockers(p).length ? `<span class="chip danger">阻塞 ${blockers(p).length}</span>` : ""}</h1>
        <div class="wsline">工作区 ${p.workspaces.length
          ? p.workspaces.map(w => `<code>${esc(w.path)}</code><span class="role">${w.role}</span>`).join('<span style="color:var(--line2)">·</span>')
          : `<span>未绑定工作区 · 自动归属不可用，先在右侧「绑定文件夹」</span>`}</div>
      </div>
      <div class="hacts">
        <button class="btn" id="btnAdopt" title="${adoptState && adoptState.adopted ? "已经接入：点开可以看现状或撤销" : "把 AGENTS.md / CLAUDE.md / .mcp.json 写进项目目录"}">${adoptState && adoptState.adopted ? "接入 ✓" : "接入"}</button>
        <button class="btn" id="btnDoc" title="查看/生成 .task-center/status.md">文档</button>
        <button class="btn" id="btnArchive" title="${p.status === "archived" ? "让它回到走廊" : "从走廊收起，记录一条不删"}">${p.status === "archived" ? "取消归档" : "归档"}</button>
        <button class="btn" id="btnHandoff">接力</button>
        <button class="btn primary" id="btnRecord">＋ 记录状态</button>
      </div>
    </div>
    <div class="cols">
      <section class="panel">
        <h3>未完成 · ${openTasks(p).length} / 全部 ${tasks.length}</h3>
        <div class="tlist">
          ${tasks.length ? tasks.map(t => `
            <div class="titem ${task && t.id===task.id?"on":""}" data-t="${t.id}">
              <div class="tt"><span class="ticon ${t.state}"></span><span>${esc(t.title)}</span></div>
              <div class="tm"><span>${esc(t.stage)}</span><span>·</span><span>${STATE_LABEL[t.state]}</span><span>·</span><span>${t.logs.length?"上次 "+fmt(t.logs[0].at):"无记录"}</span></div>
            </div>`).join("") : `<div class="sbody" style="color:var(--ink3);font-size:12.5px">这个项目还没有任务。一个项目可以有 1–5 项在跑的工作。</div>`}
        </div>
        <div class="sbody" style="border-top:1px solid var(--line)"><button class="btn" style="width:100%" id="btnNewTask">＋ 新建任务</button></div>
      </section>

      <section class="panel detail">
        ${task ? renderTask(p, task) : `<div class="sbody"><div class="empty" style="padding:22px 26px">
          <h2>这个项目要完成什么？</h2>
          <p>可以先建任务，也可以在协作中直接写下目标。</p>
          <button class="btn primary" id="firstTask">＋ 新建任务</button>
          <details class="advanced-setup"><summary>可选设置 · 自动记录与状态文档</summary>
          <div class="steps">
            <div class="step"><b>自动记录${adoptState && adoptState.adopted ? ` <span class="chip done">已完成</span>` : ""}</b><span>${adoptState && adoptState.adopted
              ? "目录里已经有接入文件了。以后想撤掉，可以在「接入」里一键撤销。"
              : "安装项目指令和 MCP 配置，用于写回任务状态。参与协作无需安装。"}</span>
              <div style="margin-top:8px"><button class="btn" id="firstAdopt">${adoptState && adoptState.adopted ? "查看接入" : "接入"}</button></div></div>
            <div class="step"><b>生成状态文档${adoptState && adoptState.doc ? ` <span class="chip done">已完成</span>` : ""}</b><span>${adoptState && adoptState.doc
              ? "目录里已经有 .task-center/status.md 了；库变了它会显示过期，重新生成不会覆盖你手改的内容。"
              : "让目录里有一份人也能读的进度。手改它不会被覆盖。"}</span>
              <div style="margin-top:8px"><button class="btn" id="firstDoc">${adoptState && adoptState.doc ? "查看文档" : "生成文档"}</button></div></div>
          </div></details>
        </div></div>`}
      </section>

      <aside class="side">
        <div class="panel">
          <h3>工作区 · ${p.workspaces.length}</h3>
          <div class="sbody">
            ${p.workspaces.map(w => `<div class="witem" title="${esc(w.path)}"><code>${esc(w.path.split("\\").pop())}</code><span class="role">${w.role}</span><button class="rowact" data-unbind="${esc(w.path)}" title="解绑这个文件夹（任务和记录都会保留）">解绑</button></div>`).join("")}
            <button class="btn" style="width:100%;margin-top:9px" id="btnBindWs">＋ 绑定文件夹</button>
          </div>
        </div>
        <div class="panel">
          <h3>工作区证据</h3>
          <div class="sbody" id="evBody">
            ${p.git ? `
            <div class="kv"><span>分支</span><b class="mono">${esc(p.git.branch)}</b></div>
            <div class="kv"><span>领先远端</span><b>${p.git.ahead}</b></div>
            <div class="kv"><span>未提交</span><b>${p.git.dirty} 个文件</b></div>` :
            `<div style="font-size:12px;color:var(--ink3)">读取中…</div>`}
          </div>
        </div>
        <div class="panel">
          <h3>会话观测</h3>
          <div class="sbody">
            ${p.lastSessionAt
              ? `<div class="kv"><span>最近一次会话</span><b>${fmt(new Date(p.lastSessionAt))}</b></div>`
              : `<div style="font-size:12px;color:var(--ink3)">还没有登记过会话。宿主没接 hook 时，界面无法判断"有产出没记录"——不是没进展，是看不见。</div>`}
            ${p.gap
              ? `<div class="kv"><span>仍然成立的缺口</span><b style="color:var(--danger,#b3261e)">有产出无记录</b></div>
                 <div style="font-size:12px;color:var(--ink3);margin-top:4px;line-height:1.6">${esc(p.gap.reason || "")}<br>${esc(hostLabel(p.gap.host))} · ${fmt(new Date(p.gap.at))}</div>`
              : p.lastSessionAt
                ? `<div class="kv"><span>仍然成立的缺口</span><b>没有</b></div>`
                : ""}
            ${(p.sessions || []).length ? `<div style="margin-top:10px;border-top:1px solid var(--line);padding-top:8px">
              <div style="font-size:12px;color:var(--ink3);margin-bottom:6px">最近 ${p.sessions.length} 次会话</div>
              ${p.sessions.map(s => {
                // 日志没有会话 id，归因做不到。只能说"这次会话改了没写"和"之后项目里又记了几条"。
                const label = s.open ? "进行中"
                  : !s.gap ? "有记录"
                  : s.logsAfter ? `之后有 ${s.logsAfter} 条记录`
                  : "未写回";
                const bad = !s.open && s.gap && !s.logsAfter;
                const tip = s.open ? "会话还没结束"
                  : !s.gap ? "会话期间写过记录"
                  : s.logsAfter ? "这次会话改了工作区没写；之后项目里另有记录，但不一定是补这一次"
                  : "改了工作区，没有写任何记录";
                return `<div class="kv" title="${esc(tip)}">
                <span>${fmt(new Date(s.at))} · ${esc(hostLabel(s.host))}</span>
                <b style="${bad ? "color:var(--danger,#b3261e)" : ""}">${esc(label)}</b>
              </div>`; }).join("")}
            </div>` : ""}
          </div>
        </div>
        ${(() => {
          // 有经验才显示这张卡。v2 目前没有"经验"这个物件，NOTES 只在演示数据里有；
          // 摆一张永远说"没有相关经验"的卡，比根本没有这张卡更糟。
          const mine = NOTES.filter(n => n.project === p.id);
          if (!mine.length) return "";
          return `<div class="panel">
          <h3>相关记录 · 经验</h3>
          <div class="sbody">
            ${mine.map(n => `<div class="recall"><b>${esc(n.text)}</b><em>${fmt(n.at)} · 个人经验</em></div>`).join("")}
          </div>
        </div>`;
        })()}
        ${V1M && V1M.matched && (V1M.items || []).length ? `<div class="panel">
          <h3 class="plaincase">v1 时期的记忆 · ${V1M.items.length}</h3>
          <div class="sbody">
            <details class="v1m"><summary>展开看（只读，来自旧库 work-memory.db）</summary>
              <input id="v1q" placeholder="筛关键词（标题 / 正文 / 适用条件）" style="width:100%;margin:8px 0;padding:5px 8px;border:1px solid var(--line);border-radius:7px;font:12px inherit">
              <div id="v1count" class="v1meta"></div>
              ${(() => { const n = V1M.items.filter(m => !(m.conditions || "").trim()).length; return n ? `<div class="v1meta">${V1M.items.length} 条里有 ${n} 条没写适用条件</div>` : ""; })()}
              ${V1M.items.map(m => {
                const hay = ((m.title || "") + " " + (m.content || "") + " " + (m.conditions || "")).toLowerCase();
                return `<div class="v1item" data-v1="${esc(hay)}">
                <b>${esc(m.title || "（无标题）")}</b>
                <div class="v1body">${esc((m.content || "").slice(0, 500))}${(m.content || "").length > 500 ? "…" : ""}</div>
                ${m.conditions
                  ? `<div class="v1cond">适用条件：${esc(m.conditions.slice(0, 200))}${m.conditions.length > 200 ? "…" : ""}</div>`
                  : `<div class="v1nocond" title="没有写适用条件：这条经验什么时候不该用，只能自己判断">未写适用条件</div>`}
                <div class="v1meta">${esc((m.created_at || "").slice(0, 10))} · v1 记忆${m.source ? " · 来源：" + esc(m.source.slice(0, 80)) : ""}</div>
              </div>`; }).join("")}
              ${V1M.retracted ? `<div class="v1meta">另有 ${V1M.retracted} 条在 v1 里已被撤回，不展示</div>` : ""}
            </details>
          </div>
        </div>` : ""}
      </aside>
    </div>`;
  $("#view").innerHTML = html;
  $("#btnRecord").onclick = () => openRecord(p.id, task && task.id);
  if (LIVE.on && window.roundtable) window.roundtable.mount(p, task);
  const et = $("#btnEditTask");
  if (et) et.onclick = () => openEditTask(p, task);
  // 放弃是可逆的：走 task_log 改回未开始，于是这次恢复本身也留下一条记录。
  const rv = $("#btnReviveTask");
  if (rv) rv.onclick = async () => {
    rv.disabled = true;
    try {
      await api("/api/v2/log", {
        task_id: task.id,
        summary: "恢复这项任务（此前被放弃）",
        actor: "human",
        state: "todo"
      });
      toast("已恢复：这项任务回到「未开始」");
      await refresh();
    } catch (e) {
      rv.disabled = false;
      toast("恢复失败：" + friendlyError(e.message));
    }
  };
  const evBody = $("#evBody");
  if (evBody && LIVE.on && needInfo) {
    api("/api/v2/evidence", { project_id: p.id }).then(ev => {
      const box = $("#evBody");
      if (!box) return;
      box.innerHTML = ev.available
        ? `<div class="kv"><span>分支</span><b class="mono">${esc(ev.branch)}</b></div>
           <div class="kv"><span>领先远端</span><b>${ev.ahead === null || ev.ahead === undefined ? "无上游" : ev.ahead}</b></div>
           <div class="kv"><span>未提交</span><b>${ev.dirty} 个文件</b></div>
           ${ev.last_commit ? `<div class="ev commit" style="margin-top:9px"><code>${esc(ev.last_commit)}</code></div>` : ""}
           ${ev.last_commit_at ? `<div class="ev" style="margin-top:2px"><span style="font-size:10.5px;color:var(--ink4)">最后提交 ${esc(ev.last_commit_at.slice(0, 16).replace("T", " "))}</span></div>` : ""}`
        : `<div style="font-size:12px;color:var(--ink3);line-height:1.6">${esc(ev.reason || "读不到证据")}</div>`;
    }).catch(e => {
      const box = $("#evBody");
      if (box) box.innerHTML = `<div style="font-size:12px;color:var(--ink3);line-height:1.6">证据读取失败：${esc(friendlyError(e.message))}</div>`;
    });
  }
  const ad = $("#btnAdopt");
  if (ad) ad.onclick = () => openAdopt(p);
  const doc = $("#btnDoc");
  if (doc) doc.onclick = () => openProjectDoc(p);
  const rn = $("#btnRenameProject");
  if (rn) rn.onclick = () => openRenameProject(p);
  const ar = $("#btnArchive");
  if (ar) ar.onclick = async () => {
    const leaving = p.status !== "archived";
    ar.disabled = true;
    try {
      await api(`/api/v2/projects/${leaving ? "archive" : "unarchive"}`, { project_id: p.id });
      toast(leaving ? "已归档：记录一条都没删" : "已取消归档");
      await refresh();
      if (leaving) location.hash = "#/";
    } catch (e) {
      ar.disabled = false;
      toast("失败：" + friendlyError(e.message));
    }
  };
  const ho = $("#btnHandoff");
  if (ho) ho.onclick = async () => {
    if (!LIVE.on) { toast("演示模式：接力需要连上服务"); return; }
    try {
      const h = await api("/api/v2/handoff", { project_id: p.id, task_id: task && task.id });
      showHandoff(h);
    } catch (e) { toast("生成续接摘要失败：" + friendlyError(e.message)); }
  };
  const nt = $("#btnNewTask");
  document.querySelectorAll("[data-unbind]").forEach(b => b.onclick = (e) => {
    e.stopPropagation();
    const path = b.dataset.unbind;
    confirmDialog({
      title: "解绑这个工作区？",
      body: `会从项目里移除 ${path}。任务、日志、会话记录都不受影响，之后可以再绑回来。`,
      okLabel: "解绑",
      danger: true,
      onOk: async () => {
        const res = await api("/api/v2/workspaces/remove", { project_id: p.id, path });
        toast(res.so || "已解绑");
        await refresh();
      }
    });
  });
  const bw = $("#btnBindWs");
  if (bw) bw.onclick = () => {
    if (!LIVE.on) { toast("演示模式：绑定工作区需要连上服务"); return; }
    formDialog({
      title: "绑定工作区",
      hint: "一个文件夹只能属于一个项目；嵌套目录按最长前缀归属",
      fields: [
        { name: "path", label: "文件夹路径", required: true, placeholder: "E:\\workspace\\some-repo" },
        { name: "role", label: "角色", type: "segments", options: ["main", "sub", "reference"], value: "main" }
      ],
      submitLabel: "绑定",
      onSubmit: async (v) => {
        await api("/api/v2/projects/bind", { project_id: p.id, path: v.path, role: v.role });
        toast("已绑定 " + v.path);
        await refresh();
      }
    });
  };
  if (nt) nt.onclick = () => {
    if (!LIVE.on) { toast("演示模式：新建任务需要连上服务"); return; }
    formDialog({
      title: "新建任务",
      hint: "一个项目建议 1–5 个在跑的任务",
      fields: [
        { name: "title", label: "标题", required: true, placeholder: "这件事做什么" },
        { name: "goal", label: "目标", required: true, type: "textarea", rows: 2, placeholder: "为什么做这件事" },
        { name: "stage", label: "阶段", type: "segments", options: TASK_STAGES, value: TASK_STAGES[0] },
        { name: "criteria", label: "完成条件", type: "textarea", rows: 3, placeholder: "一行一条", hint: "留空也可以，但收尾时就没有「怎么算做完」的判据，服务端也会拒绝直接标完成" }
      ],
      submitLabel: "建任务",
      onSubmit: async (v) => {
        await api("/api/v2/tasks", {
          project_id: p.id,
          title: v.title,
          goal: v.goal,
          stage: v.stage,
          state: "todo",
          done_criteria: v.criteria.split("\n").map(s => s.trim()).filter(Boolean).map(text => ({ text }))
        });
        toast("已创建任务：" + v.title);
        await refresh();
      }
    });
  };
  // 空项目页的三步引导：按钮直接接现有动作，不发明第二套流程。
  // v1 记忆的关键词过滤：纯前端，不改数据。
  const v1q = $("#v1q");
  if (v1q) {
    const applyV1Filter = () => {
      const s = v1q.value.trim().toLowerCase();
      let shown = 0;
      document.querySelectorAll("#view .v1item").forEach(el => {
        const hit = !s || (el.dataset.v1 || "").includes(s);
        el.style.display = hit ? "" : "none";
        if (hit) shown++;
      });
      const box = $("#v1count");
      if (box) box.textContent = s ? `匹配 ${shown} 条` : "";
    };
    v1q.oninput = applyV1Filter;
  }
  const fa = $("#firstAdopt");
  if (fa) fa.onclick = () => openAdopt(p);
  const ft = $("#firstTask");
  if (ft) ft.onclick = () => { if (nt) nt.click(); };
  const fd = $("#firstDoc");
  if (fd) fd.onclick = () => openProjectDoc(p);
  document.querySelectorAll(".titem").forEach(el => el.onclick = () => location.hash = `#/p/${p.id}/t/${el.dataset.t}`);
  // 任务多时，点了深处的任务后列表会重渲染回顶部——把当前选中的那条滚回视野。
  const active = document.querySelector(".titem.on");
  if (active) active.scrollIntoView({ block: "nearest" });
  document.querySelectorAll(".crit input").forEach(inp => inp.onchange = async () => {
    const i = +inp.dataset.i;
    const next = task.criteria.map((c, j) => ({ text: c.text, done: j === i ? inp.checked : c.done }));
    if (!LIVE.on) {
      task.criteria = next;
      render();
      return;
    }
    // 真实数据：勾选必须落库，否则刷新就回弹——那等于界面在撒谎。
    inp.disabled = true;
    try {
      await api("/api/v2/tasks", {
        task_id: task.id,
        expected_version: task.version,
        done_criteria: next
      });
      toast(inp.checked ? "已勾选" : "已取消勾选");
      await refresh();
    } catch (e) {
      inp.checked = !inp.checked;
      toast("保存失败：" + friendlyError(e.message));
      inp.disabled = false;
    }
  });
}

function renderTask(p, t) {
  const logs = t.logs.slice().sort((a,b)=>b.at-a.at);
  return `
    <div class="dhead">
      <div style="display:flex;align-items:flex-start;gap:12px">
        <div style="flex:1;min-width:0">
          <h2>${esc(t.title)}</h2>
          <div class="dmeta">
            <span class="chip stage">${esc(t.stage)}</span>
            <span class="chip ${t.state==="blocked"?"danger":""}">${STATE_LABEL[t.state]}</span>
            <span>更新于 ${t.logs.length?fmt(t.logs[0].at):"—"}</span>
            <span>·</span><span>${t.logs.length} 条日志</span>
          </div>
        </div>
        ${t.state === "abandoned" ? `<button class="btn" id="btnReviveTask" title="放回未开始，会写一条记录说明是恢复">恢复这项任务</button>` : ""}
        <button class="btn" id="btnEditTask" title="改标题、目标、阶段、完成条件">编辑</button>
      </div>
    </div>
    <div class="block">
      <div class="lbl">目标 · 为什么做这件事</div>
      <div class="goal">${esc(t.goal)}</div>
    </div>
    <div class="block">
      <div class="lbl">下一步</div>
      <div class="nextline"><span class="arrow">→</span><span>${esc(t.next)}</span></div>
      ${(t.blockers||[]).map(b=>`<div class="blocker">${esc(b)}</div>`).join("")}
    </div>
    <div class="block">
      <div class="lbl">完成条件</div>
      ${t.criteria.length ? `<div class="crit">
        ${t.criteria.map((c,i)=>`<label class="${c.done?"done":""}"><input type="checkbox" data-i="${i}" ${c.done?"checked":""}><span>${esc(c.text)}</span></label>`).join("")}
      </div>` : `<div style="font-size:12.5px;color:var(--ink3);line-height:1.6">这个任务还没有完成条件——收尾时就不存在"怎么算做完"的判据，服务端也会拒绝直接标完成。</div>`}
    </div>
    <div class="block">
      <div class="lbl">事件时间线 · 只追加，不改写</div>
      <div class="tl">
        ${logs.length ? logs.map(l=>`
          <div class="log">
            <div class="node ${l.actor==="human"?"accent":(l.summary.includes("阻塞")?"danger":"")}"></div>
            <div>
              <div class="lh"><span class="actor ${l.actor}">${HOSTS[l.actor].label}</span><span>${fmt(l.at)}</span></div>
              <div class="ls">${esc(l.summary)}</div>
              ${l.next?`<div class="lnext">下一步 → ${esc(l.next)}</div>`:""}
            </div>
          </div>`).join("") : `<div style="font-size:12.5px;color:var(--ink3)">还没有日志。AI 干完一段就写一条，人也可以手动写。</div>`}
      </div>
    </div>`;
}

async function viewReport() {
  const idx = window.__range || 0;
  const mode = window.__reportMode || "project";
  const dayKey = (d) => `${d.getFullYear()}-${String(d.getMonth()+1).padStart(2,"0")}-${String(d.getDate()).padStart(2,"0")}`;
  // 「本周 / 上周」按自然周（周一起算）：周报要的是一周，不是"最近 7 天"。
  const today = new Date(T0.getFullYear(), T0.getMonth(), T0.getDate());
  const endOfToday = new Date(T0.getFullYear(), T0.getMonth(), T0.getDate(), 23, 59, 59, 999);
  const mondayOf = (d) => {
    const x = new Date(d.getFullYear(), d.getMonth(), d.getDate());
    x.setDate(x.getDate() - ((x.getDay() + 6) % 7));
    return x;
  };
  const thisMonday = mondayOf(today);
  const lastMonday = new Date(thisMonday.getFullYear(), thisMonday.getMonth(), thisMonday.getDate() - 7);
  const lastSundayEnd = new Date(thisMonday.getFullYear(), thisMonday.getMonth(), thisMonday.getDate(), 0, 0, 0, -1);
  const shift = (d, days) => new Date(d.getFullYear(), d.getMonth(), d.getDate() + days);
  const ranges = [
    { label: "今天", start: today, end: endOfToday },
    { label: "本周", start: thisMonday, end: endOfToday },
    { label: "上周", start: lastMonday, end: lastSundayEnd },
    { label: "近 7 天", start: shift(today, -6), end: endOfToday },
    { label: "近 30 天", start: shift(today, -29), end: endOfToday },
    { label: "自定义", custom: true }
  ];
  // 自定义区间：月报跨月、或复盘某个具体阶段都要用到。默认值先给近 7 天。
  const parseDay = (s) => {
    const m = /^(\d{4})-(\d{2})-(\d{2})$/.exec(String(s || "").trim());
    if (!m) return null;
    const d = new Date(+m[1], +m[2] - 1, +m[3]);
    return isNaN(d.getTime()) ? null : d;
  };
  const custom = window.__customRange || {};
  let pick = ranges[Math.min(Math.max(idx, 0), ranges.length - 1)];
  if (pick.custom) {
    const from = parseDay(custom.from);
    const to = parseDay(custom.to);
    const ok = from && to && from <= to;
    pick = {
      label: "自定义",
      custom: true,
      start: ok ? from : shift(today, -6),
      end: ok ? new Date(to.getFullYear(), to.getMonth(), to.getDate(), 23, 59, 59, 999) : endOfToday,
      invalid: !!custom.from && !!custom.to && !ok
    };
  }
  const start = pick.start;
  const end = pick.end;
  const total = Math.round((new Date(end.getFullYear(), end.getMonth(), end.getDate())
    - new Date(start.getFullYear(), start.getMonth(), start.getDate())) / 86400000) + 1;
  const rangeLabel = `${dayKey(start)} → ${dayKey(end)}`;
  const inRange = (d) => d >= start && d <= end;
  // 区间本身不成立时，一个字都不该显示：显示"另一个区间"的内容会让人以为看到的就是自己输入的那段。
  if (pick.invalid) {
    $("#view").innerHTML = `
      <div class="top"><div><h1>报告</h1><div class="sub">区间不成立：起始日晚于结束日</div></div></div>
      <div class="toolbar">
        <div class="seg" id="range">${ranges.map((r,i)=>`<button class="${r===pick?"on":""}" data-r="${i}">${r.label}</button>`).join("")}</div>
        <div class="search" style="cursor:default;gap:6px">
          <input type="date" id="cFrom" value="${esc(custom.from || "")}">
          <span style="color:var(--ink3)">→</span>
          <input type="date" id="cTo" value="${esc(custom.to || "")}">
          <button class="btn" id="cApply" style="padding:2px 8px">应用</button>
        </div>
      </div>
      <section class="panel"><div style="padding:34px 20px;text-align:center;color:var(--ink3);font-size:13px;line-height:1.9">
        这段时间不成立（${esc(custom.from || "")} → ${esc(custom.to || "")}），所以没有可显示的内容。<br>
        <span style="font-size:12px">把起止改对，再点「应用」。</span>
      </div></section>`;
    const applyAgain = () => { window.__customRange = { from: $("#cFrom").value, to: $("#cTo").value }; render(); };
    $("#cApply").onclick = applyAgain;
    ["#cFrom", "#cTo"].forEach(sel => $("#cFrom") && $(sel).addEventListener("keydown", e => { if (e.key === "Enter") { e.preventDefault(); applyAgain(); } }));
    document.querySelectorAll("#range button").forEach(b => b.onclick = () => { window.__range = +b.dataset.r; render(); });
    return;
  }

  // 会话缺口：改了工作区却没写记录。它是这段时间里发生过的事，
  // 所以和日志一样进报告——否则"最该被看见的那种日子"在日报里完全隐形。
  let repGaps = [];
  if (LIVE.on) {
    try {
      const rep = await api("/api/v2/report", { from: dayKey(start), to: dayKey(end) });
      repGaps = rep.gaps || [];
    } catch (e) { repGaps = []; }
  }
  const gapEntries = repGaps.map(g => ({
    gap: true,
    at: new Date(g.at),
    actor: g.host || "unknown",
    summary: "有产出无记录：会话改了工作区，没写任何记录",
    reason: g.reason || "",
    proj: PROJECTS.find(p => p.id === g.project_id) || { id: "", name: g.project || "（未知项目）", tasks: [] },
    task: null
  })).filter(g => inRange(g.at));

  const groups = PROJECTS.filter(p => !p.dormant).map(p => ({
    p,
    logs: p.tasks.flatMap(t => t.logs.map(l => ({ ...l, task: t, proj: p })))
      .filter(l => inRange(l.at))
      .concat(gapEntries.filter(g => g.proj.id === p.id))
      .sort((a, b) => b.at - a.at),
    gaps: gapEntries.filter(g => g.proj.id === p.id)
  })).filter(g => g.logs.length);

  const entries = groups.flatMap(g => g.logs);
  // 筛选只影响"显示哪些"，缺口仍按**全部**记录计算——否则筛选会让缺口凭空变多。
  const rq = (window.__reportQ || "").trim().toLowerCase();
  const shownGroups = rq ? groups.filter(g => g.p.name.toLowerCase().includes(rq)) : groups;
  // 这段时间里完全没有记录的项目。周报里最该被看见的就是这一行——
  // 并且要分清"根本没有任务"和"有任务却没记录"，两者要采取的动作完全不同。
  const silentAll = PROJECTS.filter(p => p.status !== "archived")
    .map(p => {
      const n = p.tasks.flatMap(t => t.logs).filter(l => inRange(l.at)).length;
      return { p, n, openN: openTasks(p).length, allN: p.tasks.length };
    })
    .filter(x => x.n === 0)
    .sort((a, b) => (b.openN - a.openN) || a.p.name.localeCompare(b.p.name));
  // "被落下"指的是有工作在做却没记录。从没建过任务的项目不算——把它列出来只是噪音：
  // 真实库里有 15 个这样的项目，一列就把报告本身挤没了。
  const silent = silentAll.filter(x => x.allN > 0);
  const neverStarted = silentAll.length - silent.length;
  // 覆盖缺口 = 那天没有**记录**。会话缺口（有产出无记录）本身不是记录，
  // 所以它不能把那天算成"有记录"——否则底下的缺口说明就成了假话。
  const seen = new Set(entries.filter(e => !e.gap).map(l => dayKey(l.at)));
  // 缺口：先算完整日期，再把连续的日子压成区间（30 天里列 16 个日期没人读得下去）。
  const missingDays = [];
  for (let i = 0; i < total; i++) {
    const d = new Date(start.getFullYear(), start.getMonth(), start.getDate() + i);
    if (!seen.has(dayKey(d))) missingDays.push(d);
  }
  const missingLabel = (() => {
    if (!missingDays.length) return "";
    const out = [];
    let runStart = missingDays[0], prev = missingDays[0];
    const push = () => {
      const a = dayKey(runStart).slice(5), b = dayKey(prev).slice(5);
      out.push(a === b ? a : `${a}~${b}`);
    };
    missingDays.slice(1).forEach(d => {
      if (d - prev === 86400000) { prev = d; return; }
      push();
      runStart = d; prev = d;
    });
    push();
    return out.join("、");
  })();
  const hasGap = missingDays.length > 0;

  // 按天视图：日期倒序，天内再按项目分组（日报的口径）
  const dayBuckets = {};
  entries.forEach(e => { (dayBuckets[dayKey(e.at)] ||= []).push(e); });
  const dayOrder = Object.keys(dayBuckets).sort().reverse();

  const lineHtml = (e) => e.gap
    ? `<div class="rline gap" title="${esc(e.reason)}"><span class="s">⚠ 有产出无记录</span><span class="rw">${esc(hostLabel(e.actor))}</span></div>`
    : `<div class="rline" data-goto="#/p/${e.proj.id}/t/${e.task.id}" title="打开任务：${esc(e.task.title)}"><span class="s">${esc(e.summary)}</span><span class="rw">${esc(HOSTS[e.actor].label)}</span></div>${e.next ? `<div class="nx">→ ${esc(e.next)}</div>` : ""}`;

  // 复制出去的文本看不出"这是哪一周"，所以绝对区间 + 范围名都写上。
  let md = `# 工作报告 · ${pick.label}（${rangeLabel}）\n\n`;
  // 缺口在 markdown 里也要出现，否则复制出去的周报会把它吞掉。
  const mdLine = (e) => e.gap
    ? `- ⚠ **有产出无记录**（${hostLabel(e.actor)}）${e.reason ? "：" + e.reason : ""}\n`
    : `- **${e.proj.name}** [${HOSTS[e.actor].label}] ${e.summary}\n`;
  const mdLineProject = (e) => e.gap
    ? `- ⚠ 有产出无记录（${hostLabel(e.actor)}）${e.reason ? "：" + e.reason : ""}\n`
    : `- [${HOSTS[e.actor].label}] ${e.summary}\n`;
  if (mode === "day") {
    dayOrder.forEach(d => {
      const kept = dayBuckets[d].filter(e => !rq || e.proj.name.toLowerCase().includes(rq));
      if (!kept.length) return;
      md += `## ${d}\n`;
      kept.forEach(e => { md += mdLine(e); });
      md += `\n`;
    });
  } else {
    shownGroups.forEach(g => {
      md += `## ${g.p.name}${g.p.stage ? " · " + g.p.stage : ""}\n`;
      const byDay = {};
      g.logs.forEach(l => { (byDay[dayKey(l.at)] ||= []).push(l); });
      Object.keys(byDay).sort().reverse().forEach(d => {
        md += `### ${d.slice(5)}\n`;
        byDay[d].forEach(l => { md += mdLineProject(l); });
      });
      const bl = blockers(g.p);
      if (bl.length) md += `- 未闭合阻塞：${bl[0]}\n`;
      const nx = nextOf(g.p);
      if (nx) md += `- 下一步：${nx.text}\n`;
      md += `\n`;
    });
  }
  md += hasGap
    ? `> 覆盖缺口：${missingLabel} 没有任何记录（不等于那几天没工作）。\n`
    : `> 这个区间每天都有记录。\n`;
  if (silent.length || neverStarted) {
    if (silent.length) {
      md += `\n> ${pick.label}有工作却没记录的项目：` +
        silent.slice(0, 10).map(x => x.openN ? `${x.p.name}（有 ${x.openN} 项在跑但没记录）` : `${x.p.name}（任务都结束了）`).join("、") +
        (silent.length > 10 ? `，等 ${silent.length} 个` : "") + "\n";
    }
    if (neverStarted) {
      md += `> 另有 ${neverStarted} 个项目还没有任务（没开始的工作不算"被落下"）。\n`;
    }
  }

  const projectView = shownGroups.map(g => `
    <div class="byproj">
      <h4>${esc(g.p.name)} <span class="pstage">${esc(g.p.stage)}</span>
        ${blockers(g.p).length ? `<span class="chip danger">阻塞 ${blockers(g.p).length}</span>` : ""}</h4>
      ${(() => {
        const byDay = {};
        g.logs.forEach(l => { (byDay[dayKey(l.at)] ||= []).push(l); });
        return Object.keys(byDay).sort().reverse().map(d => `
          <div class="rday"><div class="d">${d.slice(5)}</div><div class="c">
            ${byDay[d].map(lineHtml).join("")}
          </div></div>`).join("");
      })()}
    </div>`).join("");

  // 按天视图：一条时间线，日期只在当天第一条出现。30 天时这样才读得动。
  const dayRows = [];
  dayOrder.forEach(d => {
    const kept = dayBuckets[d].filter(e => !rq || e.proj.name.toLowerCase().includes(rq));
    kept.forEach((e, i) => {
      const host = hostLabel(e.actor);
      dayRows.push(`
        <div class="rday"><div class="d">${i === 0 ? d.slice(5) : ""}</div><div class="c">
          ${e.gap
            ? `<div class="rline gap" title="${esc(e.reason)}">
            <span class="pjn">${esc(e.proj.name)}</span>
            <span class="s">⚠ 有产出无记录</span>
            <span class="rw">${esc(host)}</span>
          </div>`
            : `<div class="rline" data-goto="#/p/${e.proj.id}/t/${e.task.id}" title="打开任务：${esc(e.task.title)}">
            <span class="pjn">${esc(e.proj.name)}</span>
            <span class="s">${esc(e.summary)}</span>
            <span class="rw">${esc(host)}</span>
          </div>
          ${e.next ? `<div class="nx">→ ${esc(e.next)}</div>` : ""}`}
        </div></div>`);
    });
  });
  const dayView = dayRows.join("");

  $("#view").innerHTML = `
    ${offlineBanner()}
    <div class="top">
      <div><h1>报告</h1><div class="sub">从日志直接聚合，不调模型 · <b>${entries.filter(e => !e.gap).length}</b> 条记录${entries.some(e => e.gap) ? ` · <b>${entries.filter(e => e.gap).length}</b> 个未写回的会话` : ""} / <b>${groups.length}</b> 个项目</div></div>
    </div>
    <div class="toolbar">
      <div class="seg" id="range">${ranges.map((r,i)=>`<button class="${r===pick?"on":""}" data-r="${i}">${r.label}</button>`).join("")}</div>
      <div class="seg" id="rmode">
        <button class="${mode==="project"?"on":""}" data-m="project">按项目</button>
        <button class="${mode==="day"?"on":""}" data-m="day">按天</button>
      </div>
      <div class="search" id="repFilter"><span>⌕</span><input id="rq" placeholder="筛项目名"></div>
      ${pick.custom ? `<div class="search" style="cursor:default;gap:6px">
          <input type="date" id="cFrom" value="${esc(custom.from || dayKey(pick.start))}" title="起始日（含）" style="border:0;background:transparent;font:inherit;color:inherit;width:118px">
          <span style="color:var(--ink3)">→</span>
          <input type="date" id="cTo" value="${esc(custom.to || dayKey(new Date(pick.end.getFullYear(), pick.end.getMonth(), pick.end.getDate())))}" title="结束日（含）" style="border:0;background:transparent;font:inherit;color:inherit;width:118px">
          <button class="btn" id="cApply" style="padding:2px 8px">应用</button>
        </div>${pick.invalid ? `<span class="chip danger">区间不成立：起止反了</span>` : ""}`
        : `<div class="search" style="cursor:default"><span>⌗</span><span style="color:var(--ink2)">${rangeLabel}</span></div>`}
    </div>
    <div class="repgrid">
      <section class="panel ${mode==="day" ? "byday" : ""}">
        ${hasGap && entries.length ? `<div class="gap">${missingLabel} 没有记录。空白不是"没工作"，是"没写"——报表面板不会替你说谎。</div>` : ""}
        ${(silent.length || neverStarted) ? `<div class="silentbox">
          ${silent.length ? `<div class="sbhead">${esc(pick.label)}有工作却没记录的项目 · ${silent.length}</div>
          ${silent.slice(0, 10).map(x => `<div class="sbrow" data-goto2="${x.p.id}">
            <span class="n">${esc(x.p.name)}</span>
            <span class="w">${x.openN ? `有 ${x.openN} 项在跑，但没记录` : "任务都结束了"}</span>
          </div>`).join("")}
          ${silent.length > 10 ? `<div class="sbmore">还有 ${silent.length - 10} 个…</div>` : ""}` : ""}
          ${neverStarted ? `<div class="${silent.length ? "sbmore" : "sbhead"}">另有 ${neverStarted} 个项目还没有任务（没开始的工作不算"被落下"）</div>` : ""}
        </div>` : ""}
        ${entries.length
          ? ((rq && shownGroups.length === 0 && mode === "project")
              ? `<div style="padding:26px 20px;text-align:center;color:var(--ink3);font-size:13px">没有项目名匹配「${esc(rq)}」。</div>`
              : (mode === "day" ? dayView : projectView))
          : `<div style="padding:30px 20px;text-align:center;color:var(--ink3);font-size:13px;line-height:1.8">这个区间没有任何记录。<br><span style="font-size:12px">不是"没工作"，是"没写"。</span></div>`}
      </section>
      <section class="panel">
        <div class="copybar"><h3 style="padding:0;border:0">Markdown · 可直接贴走</h3>
          <button class="btn" id="btnCopy">复制</button></div>
        <div class="md" id="md">${esc(md)}</div>
      </section>
    </div>`;
  document.querySelectorAll("#range button").forEach(b => b.onclick = () => { window.__range = +b.dataset.r; render(); });
  const rqEl = $("#rq");
  if (rqEl) {
    rqEl.value = window.__reportQ || "";
    rqEl.oninput = (e) => { window.__reportQ = e.target.value; window.__rqFocus = true; render(); };
    rqEl.onblur = () => { window.__rqFocus = false; };
    if (window.__rqFocus) {
      rqEl.focus();
      const n = rqEl.value.length;
      try { rqEl.setSelectionRange(n, n); } catch (_) {}
    }
  }
  document.querySelectorAll("#rmode button").forEach(b => b.onclick = () => { window.__reportMode = b.dataset.m; render(); });
  const applyCustom = () => {
    const from = ($("#cFrom") || {}).value || "";
    const to = ($("#cTo") || {}).value || "";
    window.__customRange = { from, to };
    render();
  };
  const ca = $("#cApply");
  if (ca) {
    ca.onclick = applyCustom;
    // 选完日期直接回车也生效，不用再去点按钮
    ["#cFrom", "#cTo"].forEach(sel => {
      const el = $(sel);
      if (el) el.addEventListener("keydown", e => { if (e.key === "Enter") { e.preventDefault(); applyCustom(); } });
    });
  }
  document.querySelectorAll("[data-goto]").forEach(el => el.onclick = () => { location.hash = el.dataset.goto; });
  document.querySelectorAll("[data-goto2]").forEach(el => el.onclick = () => { location.hash = `#/p/${el.dataset.goto2}`; });
  $("#btnCopy").onclick = () => navigator.clipboard?.writeText(md)
    .then(() => toast("已复制 markdown"), () => toast("复制失败：请在右侧手动选择"));
}

/* 导出整库备份：服务端只给 JSON，落盘这一步在浏览器里做。 */
async function exportBackup() {
  if (!LIVE.on) { toast("演示模式：备份需要连上服务"); return; }
  try {
    const res = await fetch("/api/v2/backup", { headers: { Accept: "application/json" } });
    if (!res.ok) throw new Error("HTTP " + res.status);
    const dump = await res.json();
    const text = JSON.stringify(dump, null, 2);
    const blob = new Blob([text], { type: "application/json" });
    const url = URL.createObjectURL(blob);
    const stamp = new Date().toISOString().slice(0, 10);
    const a = document.createElement("a");
    a.href = url;
    a.download = `task-center-${stamp}.json`;
    document.body.appendChild(a);
    a.click();
    a.remove();
    setTimeout(() => URL.revokeObjectURL(url), 2000);
    const c = dump.counts || {};
    toast(`已导出 ${Math.round(text.length / 1024)} KB：项目 ${c.t2_projects || 0} · 任务 ${c.t2_tasks || 0} · 日志 ${c.t2_logs || 0}`);
  } catch (e) {
    toast("导出失败：" + friendlyError(e.message));
  }
}

async function viewSettings() {
  const hashAtStart = location.hash;
  let info = null;
  let err = null;
  if (LIVE.on) {
    try { info = await api("/api/service"); } catch (e) { err = e.message; }
  }
  // 会话观测：有没有 hook 在报告，是"能不能判断有产出没记录"的前提。没接就明说没接。
  let watch = { count: 0, last: null, error: null };
  if (LIVE.on) {
    try {
      const act = await api("/api/v2/activity");
      const list = act.sessions || [];
      watch.count = list.length;
      watch.last = list.length ? list[0].last_seen_at || list[0].started_at : null;
    } catch (e) { watch.error = e.message; }
  }
  // 体检：判断只有一份（服务端 /api/v2/doctor），界面原样展示，不在前端再写一遍规则。
  let doctor = null;
  if (LIVE.on) {
    try { doctor = await api("/api/v2/doctor"); } catch (e) { doctor = null; }
  }
  if (location.hash !== hashAtStart) return;

  const cli = `graph-memory-cli task log --id <task-id> --summary "做了什么" --actor <tool> --state doing --next "下一步"`;
  const cliShort = `graph-memory-cli task log --id <task-id> --summary "…" --actor <tool>`;
  // 必须定义在 cards 之前：cards 里会用到它，const 在声明前使用会抛 TDZ 错，
  // 整个设置页就会卡在"读取中…"（这轮就是这么踩的）。
  const tidy = (v) => String(v || "").replace(/^\\\\\?\\/, "");
  const cards = [
    {
      title: "服务", group: "data", when: "连不上、或想确认数据在哪个目录时",
      lines: LIVE.on
        ? [
            ["地址", info?.api_url || location.origin],
            ["数据目录", info?.data_dir || (err ? friendlyError(err) : "接口没有返回")],
            ["实例 ID", info?.instance_id ? info.instance_id.slice(0, 8) + "…（报问题时带上它）" : "—"],
            ["检索", info?.mode === "keyword-only" ? "关键词（本地，不调用外部模型）" : (info?.mode || "—")]
          ]
        : [["状态", "现在看到的是演示数据。用 start-task-center.cmd 起服务，再打开它打印的地址就是真实数据"]]
    },
    {
      title: "让 AI 工具写状态", group: "ai", when: "第一次把某个工具接进来时",
      lines: [
        ["命令", cliShort],
        ["说明", "人和 AI 走同一个 task_log：一句事实 + 一个状态 + 一句下一步。不写批量、不改历史。"]
      ],
      action: { label: "复制完整命令", value: cli }
    },
    {
      title: "显示密度", group: "pref", when: "项目多到一屏放不下时",
      lines: [["说明", "紧凑适合项目多、只想扫下一步；舒适适合慢慢读。设置只存本机浏览器"]],
      seg: { options: [["comfortable", "舒适"], ["compact", "紧凑"]], value: DENSITY }
    },
    {
      title: "数据边界", group: "data", when: "想知道数据会不会外传时",
      lines: [
        ["监听", "只在本机（127.0.0.1），并拒绝跨源请求——别处读不到它"],
        ["任务库", "数据目录里的 tasks-v2.db；与旧的记忆库并列，互不影响"],
        ["带走", "导出与恢复在下面「备份」那张卡里"]
      ]
    },
    {
      title: "会话观测", group: "ai", when: "怀疑有改动没被记录时",
      lines: watch.error
        ? [["状态", "读不到：" + friendlyError(watch.error)]]
        : watch.count === 0
          ? [
              ["状态", "还没有登记过任何会话"],
              ["说明", "宿主没挂 hook。此时界面无法判断「有产出没记录」——不是没进展，是看不见"],
              ["怎么接", "看下面那张卡，可以一键复制 hooks 配置"]
            ]
          : [
              ["已登记会话", String(watch.count)],
              ["最近一次", watch.last ? fmt(new Date(watch.last)) : "—"],
              ["能看到什么", "服务端按会话区间核对：改了工作区却没有记录，走廊上标「有产出无记录」"]
            ]
    },
    {
      title: "让 AI 自动感知会话（可选）", group: "ai", when: "想让界面能发现「有产出无记录」时",
      lines: info && info.hook_script
        ? [["脚本", info.hook_script],
           ["作用", "会话开始/结束时告诉服务端；有改动没记录时，走廊会标「有产出无记录」"],
           ["怎么用", "一条命令：scripts\install-hook.ps1 -Apply（先预览就去掉 -Apply）；或者复制下面的 JSON 自己合并"]]
        : [["状态", "当前构建找不到 scripts/host-hook.ps1（可能不是从仓库运行的）"],
           ["说明", "没有 hook 也能用：界面只是无法判断「有产出无记录」"]],
      copy: info && info.hook_script ? JSON.stringify({
        hooks: {
          SessionStart: [{ hooks: [{ type: "command", command: `powershell -NoProfile -ExecutionPolicy Bypass -File "${info.hook_script}" -Event start -HostName claude-code` }] }],
          Stop: [{ hooks: [{ type: "command", command: `powershell -NoProfile -ExecutionPolicy Bypass -File "${info.hook_script}" -Event stop -HostName claude-code` }] }]
        }
      }, null, 2) : null
    },
    {
      title: doctor && doctor.ok === false ? "体检 · 有必须修的问题" : "体检", group: "ai", when: "装完、换机器、或哪里不对劲时",
      lines: doctor
        ? (doctor.checks || []).map(c => {
            const mark = c.level === "ok" ? "✓" : c.level === "warn" ? "！" : "✗";
            return [`${mark} ${c.label || ""}`, (c.detail || "") + (c.fix ? `　→ ${c.fix}` : "")];
          })
        : [["状态", "读不到体检结果"]],
      doctor: true
    },
    {
      title: "备份", group: "data", when: "换机器或要清理之前",
      lines: [
        ["导出", "项目 / 工作区 / 任务 / 日志 / 事件，一份 JSON，带格式与版本号"],
        ["恢复", "只允许恢复到空库；格式、版本、每表行数全部核对通过才写入"]
      ],
      backup: { label: "导出备份" }
    }
  ];

  // 按用途分组：这张页原本是长出来的，先分组再谈"简洁"。
  const GROUPS = [
    { key: "data", title: "服务与数据", hint: "它在哪、数据在哪、怎么带走" },
    { key: "ai", title: "AI 接入与观测", hint: "让 AI 写回来，并且看得出它没写" },
    { key: "pref", title: "偏好", hint: "只影响你自己怎么看" }
  ];
  const cardHtml = (c) => `
    <article class="prow settings" style="cursor:default">
      <div class="spine"></div>
      <div class="pbody">
        <div class="ptop"><span class="pname">${esc(c.title)}</span>${c.when ? `<span class="whenhint">${esc(c.when)}</span>` : ""}</div>
        ${c.lines.map(([k, v]) => `
          <div class="kv2"><span class="k">${esc(k)}</span><span class="v">${esc(tidy(v))}</span></div>`).join("")}
        ${c.action ? `<div style="display:flex;justify-content:flex-end;margin-top:10px">
          <button class="btn" data-copy="${esc(c.action.value)}">${esc(c.action.label)}</button></div>` : ""}
        ${c.seg ? `<div class="seg" style="margin-top:10px">${c.seg.options.map(([v, label]) =>
          `<button data-den="${v}" class="${c.seg.value === v ? "on" : ""}">${label}</button>`).join("")}</div>` : ""}
        ${c.backup ? `<div style="display:flex;justify-content:flex-end;margin-top:10px">
          <button class="btn" id="btnBackup">${esc(c.backup.label)}</button></div>` : ""}
        ${c.copy ? `<div style="display:flex;justify-content:flex-end;margin-top:10px">
          <button class="btn" data-copy="${esc(c.copy)}">复制 hook 配置</button></div>` : ""}
        ${c.doctor ? `<div style="display:flex;justify-content:flex-end;gap:8px;margin-top:10px">
          ${doctor && (doctor.checks || []).some(x => x.key === "adoption" && x.level !== "ok")
            ? `<button class="btn" id="btnBulkAdopt" title="先预览，再决定">批量接入…</button>` : ""}
          <button class="btn" id="btnDoctor">重新体检</button></div>` : ""}
      </div>
    </article>`;

  $("#view").innerHTML = `
    ${offlineBanner()}
    <div class="top"><div><h1>设置</h1><div class="sub">管理本地数据、显示偏好和可选的自动记录。</div></div></div>
    <div class="rows">
      ${GROUPS.map(g => {
        const list = cards.filter(c => c.group === g.key);
        if (!list.length) return "";
        return `<h2 class="gsec">${g.title}<span>${g.hint}</span></h2>` + list.map(cardHtml).join("");
      }).join("")}
    </div>`;
  document.querySelectorAll("[data-copy]").forEach(b => b.onclick = () =>
    navigator.clipboard.writeText(b.dataset.copy)
      .then(() => toast("已复制"), () => toast("复制失败")));
  document.querySelectorAll("[data-den]").forEach(b => b.onclick = () => {
    setDensity(b.dataset.den);
    render();
  });
  const bk = $("#btnBackup");
  if (bk) bk.onclick = exportBackup;
  const doc2 = $("#btnDoctor");
  if (doc2) doc2.onclick = () => render();
  const ba = $("#btnBulkAdopt");
  if (ba) ba.onclick = () => openBulkAdopt();
}

/* ----------------------------------------------------------- record flow */
/* ------------------------------------------------------------------ 表单弹窗
   替代 prompt()：字段明确、就地校验、失败原因留在弹窗里而不是一个一闪而过的提示。 */
/* 显示密度是使用者的偏好，不是开发开关：存进 localStorage，设置页可切换。 */
let DENSITY = "comfortable";
function setDensity(value) {
  DENSITY = value === "compact" ? "compact" : "comfortable";
  try { localStorage.setItem("tc.density", DENSITY); } catch (_) {}
  document.body.classList.toggle("compact", DENSITY === "compact");
}

/* 服务端错误保持英文（对 MCP/CLI 稳定可判），界面负责翻译成人话。
   未命中规则的原文照旧显示，不做"出了点问题"这种糊弄。 */
const ERROR_HINTS = [
  // 网络层的失败是浏览器给的英文（Failed to fetch 之类），最容易被原样漏到界面上。
  // 它常被包在"写入被拒："这类前缀里，所以先匹配先翻译。
  [/Failed to fetch|NetworkError|Load failed|fetch failed|net::ERR_|ERR_CONNECTION/i,
    () => "请求没有送到服务：它可能没在运行，或这个地址上没有任务中心"],
  [/project name "(.+?)" already exists as (\S+)/, (m) => `已经有一个叫「${m[1]}」的项目了`],
  [/folder (\S+) is already a workspace of (.+?) \((\S+)\)/, (m) => `这个文件夹已经属于「${m[2]}」`],
  [/path is required/, () => "要填文件夹路径"],
  [/workspace path must not be blank/, () => "工作区路径不能为空"],
  [/goal is required/, () => "任务必须有目标——没有目标的任务只是一条笔记"],
  [/title is required/, () => "任务要有标题"],
  [/summary is required/, () => "先写一句这次实际做了什么"],
  [/actor is required/, () => "缺少 actor"],
  [/state=done requires every completion criterion/, () => "完成条件还没勾完，不能标完成"],
  [/state=blocked requires at least one blocker/, () => "选了阻塞就要写清卡在哪"],
  [/version conflict on \S+: expected \d+, current (\d+)/, (m) => `这条已被别处改过（当前版本 ${m[1]}），刷新后再试`],
  [/folder does not exist: (.+)/, (m) => `文件夹不存在：${m[1]}`],
  [/not a folder: (.+)/, (m) => `这不是一个文件夹：${m[1]}（要填目录，不是文件）`],
  [/this project has no workspace; bind a folder before exporting/, () => "这个项目还没绑定工作区：先绑一个文件夹，文档要写在里面"],
  [/this project has no workspace; nothing to compare/, () => "这个项目还没绑定工作区，没有可对照的文档"],
  [/task not found: (.+)/, (m) => `找不到这项任务（${m[1]}）：可能已被删掉，刷新看看`],
  [/project not found: (.+)/, (m) => `找不到这个项目（${m[1]}）：可能已被删掉，刷新看看`],
  [/only folders bound to this project can be opened/, () => "只能打开这个项目已绑定的文件夹"],
  [/this project has no workspace to open/, () => "这个项目还没绑定工作区"],
];
function friendlyError(message) {
  const text = String(message || "");
  for (const [pattern, build] of ERROR_HINTS) {
    const hit = text.match(pattern);
    if (hit) return build(hit);
  }
  return text;
}

/* 改名：入口在标题本身上，不再往顶栏塞按钮。 */
function openRenameProject(p) {
  if (!LIVE.on) { toast("演示模式：改名需要连上服务"); return; }
  formDialog({
    title: "改项目名",
    hint: "名字只是标签：任务、日志、工作区都不受影响。",
    fields: [{ name: "name", label: "项目名", required: true, value: p.name }],
    submitLabel: "保存",
    onSubmit: async (v) => {
      const name = (v.name || "").trim();
      if (name === p.name) { toast("名字没有变化"); return; }
      await api("/api/v2/projects/rename", { project_id: p.id, name });
      toast("已改名为：" + name);
      await refresh();
    }
  });
}

/* 批量接入：先对每个项目做 dry-run 汇总，确认后才写。
   库里导入十几个项目时，一个个点「接入」不现实——但一次写十几个目录更要点得明白。 */
// 会写盘的状态只在这里定义一次：批量接入与单项目预览必须用同一份，否则会出现
// "预览说没有要写的、其实有" 这种只有批量路径才犯的错（曾经就漏过 updated）。
const WRITABLE_STATUSES = ["created", "appended", "updated"];

const ADOPT_STATUS = { created: "将新建", exists: "已存在", appended: "将追加", updated: "将更新", changed: "未改动", merged: "需合并", conflict: "冲突", skipped: "跳过", failed: "失败" };

async function openBulkAdopt() {
  if (!LIVE.on) { toast("演示模式：批量接入需要连上服务"); return; }
  let projects = [];
  try { projects = (await api("/api/v2/projects")).projects || []; } catch (e) { toast("读不到项目列表：" + friendlyError(e.message)); return; }
  const withWs = projects.filter(p => (p.workspaces || []).length);
  if (!withWs.length) { toast("还没有绑定工作区的项目"); return; }

  const rows = [];
  const totals = {};
  for (const p of withWs) {
    try {
      const r = await api("/api/v2/projects/adopt", { project_id: p.id, api_url: location.origin, dry_run: true });
      const counts = {};
      (r.actions || []).forEach(a => {
        counts[a.status] = (counts[a.status] || 0) + 1;
        totals[a.status] = (totals[a.status] || 0) + 1;
      });
      const bits = Object.entries(counts).map(([k, v]) => `${ADOPT_STATUS[k] || k} ${v}`);
      rows.push(`${p.name} — ${bits.join(" · ") || "没有可写的东西"}`);
    } catch (e) {
      rows.push(`${p.name} — 预览失败：${friendlyError(e.message)}`);
    }
  }
  const summary = Object.entries(totals).map(([k, v]) => `${ADOPT_STATUS[k] || k} ${v}`).join("，");
  const willWrite = WRITABLE_STATUSES.reduce((n, k) => n + (totals[k] || 0), 0);
  if (!willWrite) {
    confirmDialog({
      title: "批量接入 · 没有需要写的东西",
      body: "这些项目的工作区里都已经有接入文件了。如果某个项目需要重来，去那个项目的「接入」里撤销后再接。",
      details: rows,
      okLabel: "知道了",
      cancelLabel: "关闭",
      onOk: async () => {}
    });
    return;
  }
  confirmDialog({
    title: `批量接入 ${withWs.length} 个项目？`,
    body: `预览：${summary}。会往每个项目的主工作区写 AGENTS.md / CLAUDE.md（只追加带标记的一段）和 .mcp.json。现在还没有写入任何东西。`,
    details: rows,
    okLabel: `确认写入`,
    danger: true,
    onOk: async () => {
      const done = {};
      let failed = 0;
      for (const p of withWs) {
        try {
          const r = await api("/api/v2/projects/adopt", { project_id: p.id, api_url: location.origin });
          (r.actions || []).forEach(a => { done[a.status] = (done[a.status] || 0) + 1; });
        } catch (e) { failed++; }
      }
      const written = Object.entries(done).map(([k, v]) => `${ADOPT_STATUS[k] || k} ${v}`).join("，");
      toast(`已接入 ${withWs.length} 个项目：${written}${failed ? `；${failed} 个失败` : ""}`);
      render();
    }
  });
}

/* 一个只说两句话的确认框：用于"会改动已有东西"的动作，避免误点，也不假装有撤销。 */
function confirmDialog({ title, body, details = [], okLabel = "确定", cancelLabel = "取消", danger = false, onOk }) {
  $("#dialog").innerHTML = `
    <header><b>${esc(title)}</b><button class="btn" data-close>Esc</button></header>
    <div class="body">
      <div class="fhint">${esc(body)}</div>
      ${details.length ? `<div class="dlglist">${details.map(d => `<div class="dlgrow">${esc(d)}</div>`).join("")}</div>` : ""}
    </div>
    <footer><div class="hint"></div>
      <div style="display:flex;gap:8px">
        <button class="btn" data-close>${esc(cancelLabel)}</button>
        <button class="btn ${danger ? "dangerbtn" : "primary"}" id="dlgOk">${esc(okLabel)}</button>
      </div></footer>`;
  $("#modal").classList.add("on");
  document.querySelectorAll("#dialog [data-close]").forEach(b => b.onclick = closeModal);
  const ok = $("#dlgOk");
  ok.onclick = async () => {
    ok.disabled = true;
    try { await onOk(); closeModal(); }
    catch (e) { ok.disabled = false; toast("失败：" + friendlyError(e.message)); }
  };
}

function formDialog({ title, hint, fields, submitLabel = "保存", onSubmit }) {
  const body = fields.map(f => {
    const lab = `<label>${esc(f.label)}${f.required ? ' <span class="req">必填</span>' : ""}</label>`;
    if (f.type === "textarea") {
      return `<div class="field">${lab}<textarea data-f="${f.name}" rows="${f.rows || 3}" placeholder="${esc(f.placeholder || "")}">${esc(f.value || "")}</textarea>${f.hint ? `<div class="fhint">${esc(f.hint)}</div>` : ""}</div>`;
    }
    if (f.type === "segments") {
      return `<div class="field">${lab}<div class="seg" data-seg="${f.name}">${f.options.map(o =>
        `<button type="button" data-v="${esc(o)}" class="${(f.value || f.options[0]) === o ? "on" : ""}">${esc(o)}</button>`).join("")}</div></div>`;
    }
    return `<div class="field">${lab}<input data-f="${f.name}" value="${esc(f.value || "")}" placeholder="${esc(f.placeholder || "")}">${f.hint ? `<div class="fhint">${esc(f.hint)}</div>` : ""}</div>`;
  }).join("");

  $("#dialog").innerHTML = `
    <header><b>${esc(title)}</b><button class="btn" data-close>Esc</button></header>
    <div class="body">${body}<div class="formerr" id="formErr"></div></div>
    <footer><div class="hint">${esc(hint || "")}</div>
      <div style="display:flex;gap:8px">
        <button class="btn" data-close>取消</button>
        <button class="btn primary" id="formGo">${esc(submitLabel)}</button>
      </div></footer>`;
  $("#modal").classList.add("on");

  document.querySelectorAll("#dialog [data-close]").forEach(b => b.onclick = closeModal);
  document.querySelectorAll("#dialog .seg button").forEach(b => b.onclick = () => {
    b.parentElement.querySelectorAll("button").forEach(x => x.classList.remove("on"));
    b.classList.add("on");
  });

  const collect = () => {
    const out = {};
    fields.forEach(f => {
      if (f.type === "segments") {
        out[f.name] = document.querySelector(`#dialog .seg[data-seg="${f.name}"] button.on`)?.dataset.v || f.options[0];
      } else {
        out[f.name] = (document.querySelector(`#dialog [data-f="${f.name}"]`).value || "").trim();
      }
    });
    return out;
  };
  const fail = (msg) => {
    const box = $("#formErr");
    box.textContent = msg;
    box.classList.add("on");
  };
  const go = async () => {
    const values = collect();
    const missing = fields.find(f => f.required && !values[f.name]);
    if (missing) { fail(`「${missing.label}」不能为空`); return; }
    const btn = $("#formGo");
    btn.disabled = true;
    btn.textContent = "保存中…";
    try {
      await onSubmit(values);
      if (btn.isConnected) closeModal(); // 预览已替换表单时，保留新弹窗
    } catch (e) {
      fail(friendlyError(e.message || String(e)));
      btn.disabled = false;
      btn.textContent = submitLabel;
    }
  };
  $("#formGo").onclick = go;
  const folderInput = $('#dialog input[data-f="path"]');
  if (folderInput && window.roundtable) {
    const pick = document.createElement("button");
    pick.className="btn";
    pick.textContent="浏览文件夹";
    folderInput.after(pick);
    pick.onclick=async()=>{
      pick.disabled=true;
      try {
        const result=await pickNativeFolder();
        if(result) folderInput.value=result;
      } catch(e) {fail("无法打开选择器，请粘贴目录路径。"+e.message);}
      finally {pick.disabled=false;}
    };
  }
  document.querySelectorAll("#dialog input").forEach(el =>
    el.addEventListener("keydown", ev => { if (ev.key === "Enter") { ev.preventDefault(); go(); } }));
  document.querySelectorAll("#dialog textarea").forEach(el =>
    el.addEventListener("keydown", ev => {
      if (ev.key === "Enter" && (ev.ctrlKey || ev.metaKey)) { ev.preventDefault(); go(); }
    }));
  setTimeout(() => document.querySelector("#dialog [data-f]")?.focus(), 30);
}

/* 接力：先把弹窗打开，再异步尝试复制。
   曾经先 await clipboard.writeText 再开弹窗——在拿不到剪贴板权限的上下文里那个 Promise
   既不 resolve 也不 reject，结果点了「接力」永远没反应。 */
function showHandoff(h) {
  $("#dialog").innerHTML = `
    <header><b>接力：${esc(h.project.name)}</b><button class="btn" data-close>Esc</button></header>
    <div class="body">
      <div class="fhint" id="hoHint">正在复制到剪贴板…</div>
      <pre class="md" style="max-height:280px">${esc(h.markdown)}</pre>
      <div class="formerr" id="hoErr"></div>
    </div>
    <footer>
      <div class="hint">${h.workspace ? "工作区：" + esc(h.workspace) : "这个项目还没绑工作区，只能复制摘要"}</div>
      <div style="display:flex;gap:8px">
        <button class="btn" data-close>关闭</button>
        <button class="btn" id="hoCopy">复制摘要</button>
        ${h.workspace ? `<button class="btn primary" id="hoOpen">在资源管理器打开</button>` : ""}
      </div>
    </footer>`;
  $("#modal").classList.add("on");
  document.querySelectorAll("#dialog [data-close]").forEach(b => b.onclick = closeModal);

  const setHint = (text) => { const el = $("#hoHint"); if (el) el.textContent = text; };
  const copyText = () => {
    if (!navigator.clipboard || !navigator.clipboard.writeText) return Promise.reject(new Error("no clipboard"));
    return navigator.clipboard.writeText(h.markdown);
  };
  copyText()
    .then(() => setHint("续接摘要已复制到剪贴板，可以直接粘进任何 AI 工具。"))
    .catch(() => setHint("没拿到剪贴板权限：请手动选择下面这段复制。"));

  $("#hoCopy").onclick = () => copyText()
    .then(() => { setHint("已复制。"); toast("已复制"); }, () => setHint("复制失败，请手动选择。"));
  const op = $("#hoOpen");
  if (op) op.onclick = async () => {
    op.disabled = true;
    try {
      await api("/api/v2/open-folder", { project_id: h.project.id });
      toast("已在资源管理器打开");
      closeModal();
    } catch (e) {
      const box = $("#hoErr");
      box.textContent = "打开失败：" + friendlyError(e.message);
      box.classList.add("on");
      op.disabled = false;
    }
  };
}

const TASK_STAGES = ["设计", "实现", "验证", "发布"];

/* 任务写错了要能改。状态不在这里改——那要走「记录状态」，才会留下一条日志。 */
function openEditTask(p, t) {
  if (!LIVE.on) { toast("演示模式：编辑任务需要连上服务"); return; }
  formDialog({
    title: "编辑任务",
    hint: "状态请用「记录状态」改，那样会留下一条可追溯的日志",
    fields: [
      { name: "title", label: "标题", required: true, value: t.title },
      { name: "goal", label: "目标", required: true, type: "textarea", rows: 2, value: t.goal },
      { name: "stage", label: "阶段", type: "segments", options: TASK_STAGES,
        value: TASK_STAGES.includes(t.stage) ? t.stage : TASK_STAGES[0] },
      { name: "criteria", label: "完成条件", type: "textarea", rows: 4,
        value: t.criteria.map(c => c.text).join("\n"),
        hint: "一行一条；文字没变的条件保留原来的勾选状态" }
    ],
    submitLabel: "保存",
    onSubmit: async (v) => {
      const criteria = v.criteria.split("\n").map(s => s.trim()).filter(Boolean).map(text => {
        const old = t.criteria.find(c => c.text === text);
        return { text, done: old ? old.done : false };
      });
      await api("/api/v2/tasks", {
        task_id: t.id,
        expected_version: t.version,
        title: v.title,
        goal: v.goal,
        stage: v.stage,
        done_criteria: criteria
      });
      toast("已保存");
      await refresh();
    }
  });
}

/* 走廊里点「接力」：先生成摘要再复制，失败照实说。 */
async function rowHandoff(projectId) {
  if (!LIVE.on) { toast("演示模式：接力需要连上服务"); return; }
  const proj = PROJECTS.find(x => x.id === projectId);
  if (!proj) return;
  try {
    const h = await api("/api/v2/handoff", { project_id: proj.id });
    showHandoff(h);
  } catch (err) {
    toast("生成续接摘要失败：" + friendlyError(err.message));
  }
}

/* 把接入文件写进项目目录：调用 /api/v2/projects/adopt，把每个文件的处理结果摊开给人看。 */
async function openAdopt(p) {
  if (!LIVE.on) { toast("演示模式：接入文件需要连上服务"); return; }
  // 先预览：写文件之前让人看清要动哪些文件。和「从文件夹导入」保持同样的保护水平。
  try {
    const res = await api("/api/v2/projects/adopt", { project_id: p.id, api_url: location.origin, dry_run: true });
    showAdoptPreview(p, res);
  } catch (e) {
    toast("预览失败：" + friendlyError(e.message));
  }
}

function showAdoptPreview(p, res) {
  const actions = res.actions || [];
  // updated 也要算"将要写入"：否则标记段过期的项目在界面上永远点不到确认按钮。
  const willWrite = actions.filter(a => WRITABLE_STATUSES.includes(a.status));
  const rows = actions.map(a => {
    const label = {
      created: "将新建", appended: "将追加", updated: "将更新标记段",
      exists: "已存在（不改动）", changed: "跳过（刚刚被改过）", skipped: "跳过", failed: "会失败"
    }[a.status] || a.status;
    // 服务端对"新建"给的原因就是"新建"，别在预览里重复一遍
    const extra = a.reason && a.reason !== "新建" && a.reason !== label ? ` · ${esc(a.reason)}` : "";
    return `<div class="kv2"><span class="k">${esc(a.file || "—")}</span>
      <span class="v">${esc(label)}${extra}</span></div>`;
  }).join("");
  const snippet = actions.find(a => a.snippet && a.snippet.mcpServers);
  $("#dialog").innerHTML = `
    <header><b>接入前的预览 · ${esc(p.name)}</b><button class="btn" data-close>Esc</button></header>
    <div class="body">
      <div class="fhint">写进去的是"什么时候该记录状态"的指令，AI 靠它才知道要写回。已有文件只追加带标记的一段；标记段过期时只更新段内内容，段外不动。</div>
      ${rows || `<div style="color:var(--ink3);font-size:12.5px">这个项目还没有绑定工作区，先绑一个文件夹。</div>`}
      ${snippet ? `<div class="fhint">项目里已有 <code>.mcp.json</code>，不会改动；需要合并这段：</div>
        <pre class="md" style="max-height:200px">${esc(JSON.stringify(snippet.snippet, null, 2))}</pre>` : ""}
    </div>
    <footer><div class="hint">${willWrite.length ? `将写 ${willWrite.length} 个文件；预览没有动任何东西。` : "没有需要写入的文件。"}</div>
      <div style="display:flex;gap:8px">
        <button class="btn" data-close>取消</button>
        ${willWrite.length ? `<button class="btn primary" id="doAdopt">确认写入</button>` : ""}
      </div></footer>`;
  $("#modal").classList.add("on");
  document.querySelectorAll("#dialog [data-close]").forEach(b => b.onclick = closeModal);
  const go = $("#doAdopt");
  if (go) go.onclick = async () => {
    go.disabled = true;
    try {
      const written = await api("/api/v2/projects/adopt", { project_id: p.id, api_url: location.origin });
      // 先刷新背后的页面：不然关掉这个结果弹窗，卡片还在劝你「接入」。
      await refresh();
      showAdoptResult(p, written);
    } catch (e) {
      go.disabled = false;
      toast("写入失败：" + friendlyError(e.message));
    }
  };
}

function showAdoptResult(p, res) {
  const actions = res.actions || [];
  const rows = actions.map(a => {
    const statusText = {
      created: "新建", appended: "追加", updated: "已更新标记段",
      exists: "已存在（未改动）", changed: "未改动（文件刚被改过）",
      skipped: "跳过", failed: "失败"
    }[a.status] || a.status;
    const detail = a.reason && a.reason !== statusText ? ` · ${esc(a.reason)}` : "";
    return `<div class="kv2"><span class="k">${esc(a.file || "—")}</span>
      <span class="v">${esc(statusText)}${detail}</span></div>`;
  }).join("");
  const snippet = actions.find(a => a.snippet && a.snippet.mcpServers);
  $("#dialog").innerHTML = `
    <header><b>接入 AI 工具 · ${esc(p.name)}</b><button class="btn" data-close>Esc</button></header>
    <div class="body">
      <div class="fhint">写进项目的每个工作区。已有文件只追加带标记的一段，不会覆盖你原来的内容。</div>
      ${rows || `<div style="color:var(--ink3);font-size:12.5px">这个项目还没有绑定工作区，先绑一个文件夹。</div>`}
      ${snippet ? `<div class="fhint">项目里已有 <code>.mcp.json</code>，没有改动。需要合并这段：</div>
        <pre class="md" style="max-height:220px">${esc(JSON.stringify(snippet.snippet, null, 2))}</pre>` : ""}
      <div class="fhint">下一步：在宿主里重载 MCP，让它读一下项目里的 <code>AGENTS.md</code> / <code>CLAUDE.md</code>。</div>
    </div>
    <footer><div class="hint">幂等：再点一次只会把已写过的报成"已存在"。</div>
      <div style="display:flex;gap:8px">
        <button class="btn" data-close>关闭</button>
        <button class="btn" id="doUnadopt" title="把我们写进去的内容撤回：追加过的还原、新建的删除，被改过的一律不碰">撤销接入</button>
      </div></footer>`;
  $("#modal").classList.add("on");
  document.querySelectorAll("#dialog [data-close]").forEach(b => b.onclick = closeModal);
  const un = $("#doUnadopt");
  if (un) un.onclick = () => runUnadopt(p);
}

/* 撤销接入：界面里能写，就得能在界面里撤。规则与服务端一致——被改过的文件不碰。 */
async function runUnadopt(p) {
  const btn = $("#doUnadopt");
  if (btn) btn.disabled = true;
  try {
    const res = await api("/api/v2/projects/unadopt", { project_id: p.id });
    // 撤销之后同样要先刷新背后那页：卡片上的「已完成」标记必须跟着消失。
    await refresh();
    const acts = res.actions || [];
    if (!acts.length) {
      closeModal();
      toast(res.note || "没有可撤销的接入记录");
      return;
    }
    const label = { restored: "已还原", deleted: "已删除", skipped: "跳过（被改过）", gone: "已不在了", failed: "失败" };
    $("#dialog").innerHTML = `
      <header><b>撤销接入 · ${esc(p.name)}</b><button class="btn" data-close>Esc</button></header>
      <div class="body">
        ${acts.map(a => `<div class="kv2"><span class="k">${esc(a.file)}</span><span class="v">${esc(label[a.status] || a.status)}${a.reason ? " · " + esc(a.reason) : ""}</span></div>`).join("")}
        <div class="fhint">接入之后被改过的文件不会被删或被覆盖——那已经是你的内容。</div>
      </div>
      <footer><div class="hint"></div><div><button class="btn" data-close>关闭</button></div></footer>`;
    $("#modal").classList.add("on");
    document.querySelectorAll("#dialog [data-close]").forEach(b => b.onclick = closeModal);
  } catch (e) {
    if (btn) btn.disabled = false;
    toast("撤销失败：" + friendlyError(e.message));
  }
}

async function pickNativeFolder(){
  const response=await fetch("/roundtable/pick",{method:"POST",headers:{"Content-Type":"application/json"},body:"{}"});
  const result=await response.json();
  if(!response.ok) throw Error(result.error);
  return result;
}

async function chooseProjectFolder(){
  if (!LIVE.on) return toast("任务服务未连接，请重试");
  $("#dialog").innerHTML='<header><b>选择项目文件夹</b><button class="btn" id="cancelPicker">关闭</button></header><div class="body"><p id="pickProgress">请在 Windows 文件夹选择器中选择项目目录。</p><button class="btn" id="pasteInstead">改为粘贴路径</button></div>';
  $("#modal").classList.add("on");
  const progress=$("#pickProgress");
  $("#cancelPicker").onclick=closeModal;
  $("#pasteInstead").onclick=openImportDialog;
  const current=()=>progress.isConnected && $("#modal").classList.contains("on");
  try{
    const path=await pickNativeFolder();
    if(!current())return;
    if(!path)return closeModal();
    progress.textContent="正在检查 "+path;
    const res=await api("/api/v2/projects/import",{path,dry_run:true});
    if(current())showImportPreview(path,res);
  }catch(e){if(current())progress.textContent="无法选择或读取目录，请粘贴路径重试。"+friendlyError(e.message);}
}

function openNewProject() {
  if (!LIVE.on) { toast("演示模式：建项目需要连上服务（用 --web-root 启动，走 http 打开）"); return; }
  // 先问"哪种方式"：手建，或从文件夹导入。导入是更自然的那条路，所以放在上面。
  $("#dialog").innerHTML = `
    <header><b>新增项目</b><button class="btn" data-close>Esc</button></header>
    <div class="body">
      <button class="pick" id="pickFolder">从文件夹导入
        <small>选一个已存在的目录，项目名默认取目录名；同一个目录导两次还是同一个项目</small></button>
      ${window.roundtable?'<button class="pick" id="pasteFolder">粘贴文件夹路径</button>':""}
      <button class="pick" id="pickBlank">新建空白项目
        <small>先建项目，稍后在项目页再绑工作区</small></button>
    </div>
    <footer><div class="hint">导入前会先给一份预览，确认了才写入。</div>
      <div><button class="btn" data-close>关闭</button></div></footer>`;
  $("#modal").classList.add("on");
  document.querySelectorAll("#dialog [data-close]").forEach(b => b.onclick = closeModal);
  $("#pickFolder").onclick = window.roundtable ? chooseProjectFolder : openImportDialog;
  if($("#pasteFolder")) $("#pasteFolder").onclick=openImportDialog;
  $("#pickBlank").onclick = () => openBlankProject();
}

function openBlankProject() {
  formDialog({
    title: "建一个项目",
    hint: "工作区可留空，之后在项目页再绑",
    fields: [{ name: "name", label: "项目名", required: true, placeholder: "例如：任务中心" }],
    submitLabel: "建项目",
    onSubmit: async (v) => {
      await api("/api/v2/projects", { name: v.name, workspaces: [] });
      toast("已创建 " + v.name);
      await refresh();
    }
  });
}

function openImportDialog() {
  formDialog({
    title: "从文件夹导入",
    hint: "填一个已存在的目录。先预览，确认后才真正创建。",
    fields: [{ name: "path", label: "文件夹路径", required: true, placeholder: "E:\\workspace\\my-project" }],
    submitLabel: "预览",
    onSubmit: async (v) => {
      const path=v.path.replace(/^"(.+)"$/, "$1");
      const res = await api("/api/v2/projects/import", { path, dry_run: true });
      showImportPreview(path, res);
    }
  });
}

function showImportPreview(path, res) {
  const editable=res.status==="would_create" || !!res.conflicting_project_id;
  const kind = {
    would_create: ["确认项目", "所选文件夹将作为主工作区。"],
    reused: ["这个目录已经是项目了", `属于「${res.name}」（${res.project_id}）。不会重复创建。`],
    needs_confirm: ["需要你决定", res.reason || "这个文件夹有问题"]
  }[res.status] || ["未知结果", String(res.status)];
  const overlap = (res.overlapping || [])
    .map(o => `<div class="kv2"><span class="k">${esc(o.project)}</span><span class="v">${esc(o.path)}</span></div>`)
    .join("");
  $("#dialog").innerHTML = `
    <header><b>${esc(kind[0])}</b><button class="btn" data-close>Esc</button></header>
    <div class="body">
      <div class="fhint">${esc(kind[1])}</div>
      <div class="kv2"><span class="k">目录</span><span class="v">${esc(path)}</span></div>
      ${editable?`<div class="field"><label for="importName">${res.conflicting_project_id?"项目重名，请修改名称":"项目名"}</label><input id="importName" value="${esc(res.name)}"></div>`:`<div class="kv2"><span class="k">项目名</span><span class="v">${esc(res.name || "—")}</span></div>`}
      <div id="importError" class="formerr"></div>
      ${overlap ? `<div class="fhint">这个文件夹里已有的项目：</div>${overlap}` : ""}
    </div>
    <footer><div class="hint">预览没有写入任何东西。</div>
      <div style="display:flex;gap:8px">
        <button class="btn" data-close>取消</button>
        ${editable ? `<button class="btn primary" id="doImport">确认导入</button>`
          : res.status === "reused" ? `<button class="btn" id="openExisting">打开这个项目</button>` : ""}
      </div></footer>`;
  $("#modal").classList.add("on");
  document.querySelectorAll("#dialog [data-close]").forEach(b => b.onclick = closeModal);
  const go = $("#doImport");
  if (go) go.onclick = async () => {
    go.disabled = true;
    try {
      const name=$("#importName").value.trim();
      if(!name)throw Error("请填写项目名");
      if(res.conflicting_project_id && name===res.name)throw Error("这个项目名已被使用，请换一个名称再导入。");
      const made = await api("/api/v2/projects/import", { path, name });
      if(made.status==="needs_confirm")return showImportPreview(path,made);
      if(!made.project_id)throw Error("服务未返回项目编号，请重试");
      window.__collapsed={...window.__collapsed,dormant:false};
      window.__filter="all";
      window.__q="";
      await refresh();
      if(!P(made.project_id))throw Error("服务已返回项目编号，但列表暂未同步。请重试，同一目录不会重复创建。");
      closeModal();
      toast((made.status==="reused"?"已打开 ":"已导入 ")+made.name);
      location.hash = `#/p/${made.project_id}`;
    } catch (e) {
      go.disabled = false;
      if($("#importError")){ $("#importError").textContent=friendlyError(e.message); $("#importError").classList.add("on"); }
    }
  };
  const open = $("#openExisting");
  if (open) open.onclick = () => { closeModal(); location.hash = `#/p/${res.project_id}`; };
}

/* 项目页的「文档」：.task-center/status.md 和任务库对不对得上。 */
async function openProjectDoc(p) {
  if (!LIVE.on) { toast("演示模式：文档需要连上服务"); return; }
  let drift;
  try {
    drift = await api("/api/v2/project/drift", { project_id: p.id });
  } catch (e) { toast("读不到文档状态：" + friendlyError(e.message)); return; }
  const label = {
    clean: "文档与库一致",
    stale: "库里有新进展，这份文档是旧的",
    edited: "文档被手改过，它的内容不是状态",
    missing: "还没有生成过状态文档"
  }[drift.status] || drift.status;
  $("#dialog").innerHTML = `
    <header><b>状态文档 · ${esc(p.name)}</b><button class="btn" data-close>Esc</button></header>
    <div class="body">
      <div class="fhint">${esc(label)}</div>
      <div class="kv2"><span class="k">位置</span><span class="v">${esc(drift.file || "—")}</span></div>
      <div class="fhint">${esc(drift.so || "")}</div>
      <div class="fhint">这份文档只从任务库生成，不会被读回；手改它不会改变状态。</div>
    </div>
    <footer><div class="hint">${drift.status === "edited" ? "原文件不会被覆盖，新内容写到 status.md.new。" : ""}</div>
      <div style="display:flex;gap:8px">
        <button class="btn" data-close>关闭</button>
        ${drift.status !== "clean" ? `<button class="btn primary" id="doExport">${drift.status === "missing" ? "生成文档" : "更新文档"}</button>` : ""}
      </div></footer>`;
  $("#modal").classList.add("on");
  document.querySelectorAll("#dialog [data-close]").forEach(b => b.onclick = closeModal);
  const btn = $("#doExport");
  if (btn) btn.onclick = async () => {
    btn.disabled = true;
    try {
      const res = await api("/api/v2/project/export", { project_id: p.id });
      closeModal();
      toast({ created: "已生成状态文档", updated: "已更新状态文档",
              unchanged: "没有变化", edited: "原文件被改过，新内容写到 status.md.new" }[res.status] || res.status);
    } catch (e) { btn.disabled = false; toast("生成失败：" + friendlyError(e.message)); }
  };
}

/* 记录状态时最该先看到的是"卡住的"和"在做的"，不是按创建顺序排的任务列表。
   选项前面带状态，选的时候不用回忆哪条是哪条。 */
const TASK_RANK = { blocked: 0, doing: 1, todo: 2, done: 3, abandoned: 4 };
const pickableTasks = (p) => p.tasks
  .slice()
  .sort((a, b) => (TASK_RANK[a.state] ?? 9) - (TASK_RANK[b.state] ?? 9));

function openRecord(pid, tid) {
  // 从项目页按 R 时落到这个项目；从走廊打开时先选项目，不能默默写到第一个项目。
  const choosingProject = !pid;
  let p = P(pid) || P(currentProjectId()) ||
    PROJECTS.find(x => x.status !== "archived" && !x.dormant) ||
    PROJECTS.find(x => x.status !== "archived") || PROJECTS[0];
  if (!p) { toast("还没有项目：先创建一个项目"); return; }
  if (p.status === "archived") { toast("这个项目已归档，先恢复后再记录"); return; }
  let task = p.tasks.find(t=>t.id===tid) || pickableTasks(p)[0] || p.tasks[0] || null;
  $("#dialog").innerHTML = `
    <header><b>记录项目状态</b><button class="btn" data-close>Esc</button></header>
    <div class="body">
      ${choosingProject ? `<div class="field"><label for="rProject">项目</label>
        <select id="rProject">${PROJECTS.filter(x => x.status !== "archived").map(x =>
          `<option value="${x.id}" ${x.id===p.id?"selected":""}>${esc(projectPhase(x).label)} · ${esc(x.name)}</option>`).join("")}</select></div>` : ""}
      <div class="field" id="rTaskField"><label for="rTask">任务${p.tasks.length > 8 ? ` <span class="req">共 ${p.tasks.length} 个，按状态排列</span>` : ""}</label>
        <select id="rTask">
          ${pickableTasks(p).map(t=>`<option value="${t.id}" ${task&&t.id===task.id?"selected":""}>${STATE_LABEL[t.state] || t.state} · ${esc(t.title)}</option>`).join("")}
        </select>
      </div>
      <div id="rNewTask" hidden>
        <div class="field"><label for="rNewTitle">这个项目还没有任务，先给它起个名</label>
          <input id="rNewTitle" maxlength="100" value="主线推进"></div>
        <div class="fhint">不用先去建任务。写入时会自动创建这项任务，并把下面的内容记成第一条进度；之后可在项目页改标题和目标。</div>
      </div>
      <div class="field"><label>这次实际做了什么（一句事实，不是计划）</label>
        <textarea id="rSum" placeholder="例如：把三张表的 DDL 写完了，备份白名单还没动"></textarea></div>
      <div class="field"><label>状态</label>
        <div class="seg" id="rState">
          <button class="on" data-s="doing">进行中</button>
          <button data-s="blocked">阻塞</button>
          <button data-s="done">完成</button>
          <button data-s="abandoned">放弃</button>
        </div></div>
      <div class="field" id="rBlockWrap" style="display:none"><label>卡在哪 <span class="req">阻塞必填</span></label>
        <input id="rBlock" placeholder="因为什么、缺什么、在等谁"></div>
      <div class="field"><label>下一步（写成具体动作，下一会话能直接执行）</label>
        <input id="rNext" placeholder="例如：改 snapshot 白名单，跑一次 export→verify→restore"></div>
      <div class="fhint" id="rCritHint" style="display:none"></div>
      <div class="formerr" id="rErr"></div>
      <details class="adv"><summary>查看 AI 实际发出的调用（同一个接口，人不特殊）</summary>
        <div class="callprev" id="rPrev"></div></details>
    </div>
    <footer>
      <div class="hint">写入带 actor 与时间；不覆盖历史，只追加。</div>
      <div style="display:flex;gap:8px"><button class="btn" data-close>取消</button>
        <button class="btn primary" id="rGo">写入</button></div>
    </footer>`;
  $("#modal").classList.add("on");
  document.querySelectorAll("#dialog [data-close]").forEach(b => b.onclick = closeModal);

  // 本次弹窗里已经创建、但还没成功写入日志的任务：网络失败后重试时复用，别重复建。
  const createdByProject = new Map();
  const choices = () => {
    const rows = p.tasks.slice();
    const created = createdByProject.get(p.id);
    if (created && !rows.some(t => t.id === created.id)) rows.push(created);
    return pickableTasks({tasks: rows});
  };
  // 状态一变就把后果说清楚：阻塞必须先写清卡在哪，完成前得勾完条件。
  const syncState = () => {
    const s = $("#rState .on").dataset.s;
    $("#rBlockWrap").style.display = s === "blocked" ? "" : "none";
    const hint = $("#rCritHint");
    const left = ((task && (task.criteria || task.done_criteria)) || []).filter(c => !c.done);
    if (s === "done" && left.length) {
      hint.style.display = "";
      hint.style.color = "var(--warn)";
      hint.textContent = `还有 ${left.length} 条完成条件没勾：${left.map(c => c.text).join("、")}。服务端会拒绝直接标完成。`;
    } else {
      hint.style.display = "none";
    }
  };
  const setDefaultState = () => {
    const initial = task && STATE_LABEL[task.state] && task.state !== "todo" ? task.state : "doing";
    document.querySelectorAll("#rState button").forEach(x => x.classList.toggle("on", x.dataset.s === initial));
    syncState();
  };
  const paintTasks = () => {
    const options = choices();
    const field = $("#rTaskField"), fresh = $("#rNewTask"), pick = $("#rTask");
    field.hidden = !options.length;
    fresh.hidden = !!options.length;
    pick.innerHTML = options.map(t =>
      `<option value="${t.id}" ${task && t.id===task.id?"selected":""}>${STATE_LABEL[t.state] || t.state} · ${esc(t.title)}</option>`).join("");
    setDefaultState();
  };
  const upd = () => {
    const s = $("#rState .on").dataset.s;
    const blockLine = s === "blocked"
      ? `,\n            "blockers": ["${$("#rBlock").value.slice(0,20)}…"]` : "";
    $("#rPrev").textContent =
`{ "tool": "task_log",
  "args": { "task_id": "${task ? task.id : "（写入时新建）"}",
            "summary": "${$("#rSum").value.slice(0,26)}…",
            "state": "${s}"${blockLine},
            "next_step": "${$("#rNext").value.slice(0,20)}…" } }`;
  };
  document.querySelectorAll("#rState button").forEach(b=>b.onclick=()=>{
    document.querySelectorAll("#rState button").forEach(x=>x.classList.remove("on"));
    b.classList.add("on");
    syncState(); upd();
    if (b.dataset.s === "blocked") $("#rBlock").focus();
  });
  // 输入框同一套行为（更新调用预览 + Enter 提交）：写成一个循环，别让两条列表各自漂移。
  ["rSum","rNext","rBlock","rNewTitle"].forEach(id => { const el = $("#"+id); if (!el) return;
    el.oninput = upd;
    el.onkeydown = ev => { if (ev.key === "Enter" && (ev.ctrlKey || ev.metaKey || el.tagName !== "TEXTAREA")) { ev.preventDefault(); $("#rGo").click(); } }; });
  $("#rTask").onchange = () => {
    task = choices().find(x => x.id === $("#rTask").value) || task;
    setDefaultState(); upd();
  };
  const rp = $("#rProject");
  if (rp) rp.onchange = () => {
    p = P(rp.value) || p;
    task = createdByProject.get(p.id) || pickableTasks(p)[0] || p.tasks[0] || null;
    paintTasks(); upd();
  };
  paintTasks(); upd();
  // 按 R 打开后直接能打字：焦点落在"这次做了什么"，省掉一串 Tab。
  setTimeout(() => { const el = $("#rSum"); if (el) el.focus(); }, 30);

  const showErr = (msg) => { const box = $("#rErr"); box.textContent = friendlyError(msg); box.classList.add("on"); };
  $("#rGo").onclick = async () => {
    let t = task;
    const state = $("#rState .on").dataset.s;
    const sum = $("#rSum").value.trim();
    const next = $("#rNext").value.trim();
    const blocker = $("#rBlock") ? $("#rBlock").value.trim() : "";
    $("#rErr").classList.remove("on");
    if (!sum) { showErr("先写一句这次实际做了什么——一句事实就够"); return; }
    if (state === "blocked" && !blocker) { showErr("选了阻塞，就必须说清卡在哪"); return; }
    const btn = $("#rGo");
    btn.disabled = true;
    btn.textContent = "写入中…";
    if (LIVE.on) {
      try {
        if (!t) {
          const title = ($("#rNewTitle").value.trim() || "主线推进").slice(0, 100);
          t = await api("/api/v2/tasks", {
            project_id: p.id, title, goal: `持续推进「${p.name}」的当前主线`,
            stage: "实现", state: "todo"
          });
          task = t;
          createdByProject.set(p.id, t);
        }
        await api("/api/v2/log", {
          task_id: t.id, summary: sum, actor: "human", state,
          next_step: next || undefined,
          blockers: state === "blocked" ? [blocker] : undefined,
          event_id: "ui:" + t.id + ":" + Date.now()
        });
        closeModal();
        toast("已记录 · actor: 我");
        await refresh();
      } catch (e) {
        showErr("写入被拒：" + friendlyError(e.message));
        btn.disabled = false;
        btn.textContent = "写入";
      }
      return;
    }
    if (!t) {
      t = { id: p.id+"-t1", title: ($("#rNewTitle").value.trim() || "主线推进"), stage:"设计", state:"todo",
            goal:`持续推进「${p.name}」的当前主线`, next:"", criteria:[], logs:[] };
      task = t;
      p.tasks.push(t);
      p.dormant = false;
    }
    t.logs.unshift({ at:new Date(), actor:"human", summary:sum, next:next });
    t.state = state;
    if (next) t.next = next;
    t.blockers = state === "blocked" ? [blocker] : [];
    closeModal();
    toast("已记录 · 演示数据 · " + p.name);
    cursor = Math.max(0, PROJECTS.filter(x=>!x.dormant).findIndex(x=>x.id===p.id));
    render();
  };
}
function closeModal(){ $("#modal").classList.remove("on"); }
$("#modal").onclick = (e) => {
  if (e.target.id !== "modal") return;
  // 正在提交时点背景不关闭：否则写进去了但弹窗没了，用户以为没成功又写一遍。
  if (document.querySelector("#dialog [disabled]")) return;
  closeModal();
};
/* 断线横幅在走廊、项目页、报告、设置四处都会出现，其中都有「重试」。
   统一挂一个委托监听，省得每个视图各绑一次（也避免重试按钮在别的页面变哑巴）。 */
document.addEventListener("click", (e) => {
  if (e.target && e.target.id === "btnRetry") refresh();
});

let toastTimer;
function toast(msg) {
  const el = $("#toast");
  el.textContent = msg; el.classList.add("on");
  clearTimeout(toastTimer);
  toastTimer = setTimeout(()=>el.classList.remove("on"), 2200);
}

/* -------------------------------------------------------------- keyboard */
document.addEventListener("keydown", (e) => {
  if (e.key === "Escape") {
    if ($("#modal").classList.contains("on")) return closeModal();
    if (location.hash.startsWith("#/p/")) { location.hash = "#/"; return; }
  }
  if (teamOnly) return;
  // 输入框里不抢键。target 可能是 document（合成事件/某些宿主），所以先确认有 matches。
  if (e.target && e.target.matches && e.target.matches("input,textarea,select")) return;
  if (e.key === "/") { e.preventDefault(); location.hash = "#/"; setTimeout(()=>{$("#q")&&$("#q").focus();},0); return; }
  if (e.key === "r" || e.key === "R") { e.preventDefault(); openRecord(); return; }
  if (location.hash && location.hash !== "#/" ) return;
  const rows = document.querySelectorAll(".prow");
  if (e.key === "j" || e.key === "k") {
    if (!rows.length) return;
    e.preventDefault();
    cursor = Math.max(0, Math.min(rows.length - 1, (cursor < 0 ? -1 : cursor) + (e.key === "j" ? 1 : -1)));
    window.__cursorActive = true;
    render();
  }
  if (e.key === "Enter" && rows[cursor]) location.hash = "#/p/" + rows[cursor].dataset.id;
  if (/^[1-9]$/.test(e.key)) {
    // 数字要对应"你看到的那几行"。走廊是按 阻塞→下一步→最近活动 排过序的，
    // 用原始数组顺序会导致按 1 打开的不是第一行——一行假的操作提示比没有更糟。
    const row = rows[+e.key - 1];
    if (row) location.hash = "#/p/" + row.dataset.id;
  }
});

/* URL 参数在**每次**路由变化时都重新读：粘一条带参数的链接进来也得生效，
   不能只在首次加载时读一次。 */
function applyUrlParams() {
  const qp = new URLSearchParams((location.hash.split("?")[1] || ""));
  if (qp.get("density") === "full") window.__density = "full";
  if (qp.get("empty") === "1") demoEmpty = true;
  if (qp.get("mode") === "day") window.__reportMode = "day";
  if (qp.get("range") !== null && qp.get("range") !== "") window.__range = +qp.get("range");
  // ?from=YYYY-MM-DD&to=YYYY-MM-DD 直接进自定义区间（分享"这段时间"的链接）
  if (qp.get("from") && qp.get("to")) {
    window.__customRange = { from: qp.get("from"), to: qp.get("to") };
    window.__range = 5;
  }
}
applyUrlParams();
if (!teamOnly) window.addEventListener("hashchange", () => { applyUrlParams(); render(); });

/* 验证钩子：打开 `#/?selftest=1` 时，页面自己通过 /api/v2/log 写一条，用来证明
   "界面 → 接口 → 库" 这条链路真的通（不是只有读通）。只在原型里存在。 */
async function selfTest() {
  const p = PROJECTS.find(x => !x.dormant && x.tasks.length);
  if (!p) { toast("自检跳过：没有可写的任务"); return; }
  const t = p.tasks[0];
  try {
    await api("/api/v2/log", {
      task_id: t.id,
      summary: "界面自检：这条是页面自己通过 /api/v2/log 写进去的",
      actor: "human",
      state: "doing",
      next_step: "确认走廊刷出了这一条",
      event_id: "selftest:" + Date.now()
    });
    toast("界面写入成功 · 已落库");
    await refresh();
  } catch (e) {
    toast("界面写入失败：" + e.message);
  }
}

/* 启动：同源托管（http/https）时读真实数据，双击打开时退回演示数据。 */
async function boot() {
  if (teamOnly) {
    // 独立团队只读自己的看板，不向任务库发请求，也不显示示例项目。
    PROJECTS.length = NOTES.length = 0;
    if (location.protocol === "file:") {
      $("#teamConnection").textContent = "尚未启动";
      $("#view").textContent = "请双击项目根目录的 start-team.command 启动工作台，不要直接打开此网页。";
      return;
    }
    return window.mountStaff({id:"personal", tasks:[]}, $("#teamSlot"));
  }
  let saved = "comfortable";
  try { saved = localStorage.getItem("tc.density") || "comfortable"; } catch (_) {}
  const startQp = new URLSearchParams((location.hash.split("?")[1] || ""));
  setDensity(startQp.get("density") === "compact" ? "compact" : saved);
  if (location.protocol === "http:" || location.protocol === "https:") {
    try {
      const fresh = await loadLive();
      T0 = new Date();
      PROJECTS.splice(0, PROJECTS.length, ...fresh);
      NOTES.splice(0, NOTES.length);
      LIVE.on = true;
      LIVE.updatedAt = new Date();
    } catch (e) {
      LIVE.error = e.message;
    }
    // 首次没连上也要安排重试：服务起来之后页面自己就该恢复。
    if (!LIVE.on) scheduleStaleRetry();
  }
  render();
  // 自动同步：30 秒一轮，切回窗口/标签页时立即补一次
  setInterval(() => maybeAutoRefresh(false), 30000);
  window.addEventListener("focus", () => maybeAutoRefresh(true));
  document.addEventListener("visibilitychange", () => { if (!document.hidden) maybeAutoRefresh(true); });
  const qp = new URLSearchParams((location.hash.split("?")[1] || ""));
  if (qp.get("selftest") === "1" && LIVE.on) await selfTest();
}
boot();
