/* AI 员工页（按 .task-center/STAFF-UX-CONTRACT.md 重写）。
   一个输入框：直接写 = 交给主 AI；@名字 = 点名；/讨论 = 召集全员。
   动态流最新在上，讨论按 group 聚合成一张卡。状态优先 SSE 推送，断流回退 3 秒轮询；
   状态真变了才重绘，重绘前后保留输入内容、光标和滚动位置。 */
window.mountStaff=function(p,cols){
  const personal=p.id==="personal";
  let attachments=[];
  const view=document.createElement("section");
  view.className="roundtable staff-page";
  cols.before(view);

  const call=(action,body={})=>api("/staff/"+action,{project_id:p.id,...body});
  const types={mention:"提及",plan:"规划派工",opinion:"独立意见",summary:"汇总决策",work:"执行",review:"验收"};
  const status={blocked:"受阻",pending:"待处理",done:"已回复",decision:"待你裁决",returned:"已退回",accepted:"已采纳",stopped:"已停止"};
  // 系统事件白名单：只保留结构性的那几种，绝不把每条回复的全文再渲染一遍。
  // 后端移出事件为「移出成员 · …」（兼容「移出员工 · …」），员工自助离职为「离职 · …」。
  const SYSTEM_TEXT=/^(加入团队|指定主 AI|暂停团队|恢复团队|终止本组待办|人工采纳|终止 ·|协议更新|启动值守|召集讨论|主动巡检|开启主动巡检|关闭主动巡检|自动转交|人工转交|移出成员|移出员工|离职)/;
  const OWNER="项目发起人";
  const ONLINE_SECONDS=90;      // presence <= 90 秒算值守中
  const PRESENCE_BUCKET=30;     // 轮询 key 里 presence 量化到 30 秒
  const REPLY_OPEN_LIMIT=240;   // 超过这个长度的非验收回复默认折叠

  let lastState=null,lastKey="",busy=false,sending=false;
  let hireOpen=false;
  let hireTouched=false;
  let hiredNote=null;
  let timer=0,actionAt=0;
  let composing=false;
  let sug={items:[],index:0,closedFor:""};
  let openDetails=new Set();
  let planTexts=[];
  // SSE 优先、轮询兜底：EventSource 收到状态变化帧就拉一次 state；
  // 12 秒没收到任何帧（含 15 秒周期的 keep-alive 之前）判定断流，切回 3 秒轮询，
  // 轮询恢复后再试 SSE。两条路共用 renderStaff 的 stateKey 去重。
  let es=null,lastFrame=0,sseMode=false;

  const ta=()=>view.querySelector("#staffText");
  const namesOf=()=>Object.keys((lastState&&lastState.people)||{});
  const presenceRaw=(n)=>lastState&&lastState.presence?lastState.presence[n]:undefined;

  function availability(b,n){
    const load=b?.workload?.[n];
    if(!load)return "";
    const label={busy:"忙碌",queued:"待接单",idle:"空闲",paused:"已暂停",offline:"未常驻",unknown:"负载未知"}[load.state];
    return label+(load.queue.length?" · 排队 "+load.queue.length:"");
  }

  function presenceInfo(n){
    const raw=presenceRaw(n);
    if(raw==null)return {on:false,text:"无值守记录"};
    const v=Number(raw);
    if(!Number.isFinite(v))return {on:false,text:"无值守记录"};
    if(v<=ONLINE_SECONDS){
      if(lastState.residents?.includes(n))return {on:true,text:"常驻 · 轮询已验证"};
      return {on:false,text:lastState.probes?.[n]?"等待接单验证":"近期活动 · 未确认常驻"};
    }
    const d=new Date(Date.now()-Math.max(0,v)*1000);
    const hh=String(d.getHours()).padStart(2,"0");
    const mm=String(d.getMinutes()).padStart(2,"0");
    if(v>12*3600){
      return {on:false,text:`最后在线 ${String(d.getMonth()+1).padStart(2,"0")}-${String(d.getDate()).padStart(2,"0")} ${hh}:${mm}`};
    }
    return {on:false,text:"最后在线 "+hh+":"+mm};
  }

  function timeText(v){
    if(!v)return "";
    const d=new Date(v);
    if(isNaN(d.getTime()))return "";
    // 不用 app.js 的 fmt：它以 T0（页面启动时刻）为基准，页面开久了会把新消息
    // 永远显示成“刚刚”。这里直接对 Date.now() 算，跨天给绝对日期。
    const diff=Date.now()-d.getTime();
    if(diff<0)return "刚刚";
    const min=Math.floor(diff/60000);
    if(min<1)return "刚刚";
    if(min<60)return min+" 分钟前";
    const hours=Math.floor(min/60);
    if(hours<24)return hours+" 小时前";
    const mm=String(d.getMonth()+1).padStart(2,"0");
    const dd=String(d.getDate()).padStart(2,"0");
    const hh=String(d.getHours()).padStart(2,"0");
    const mi=String(d.getMinutes()).padStart(2,"0");
    return `${mm}-${dd} ${hh}:${mi}`;
  }

  function stamp(v){
    const n=Date.parse(v||"");
    return Number.isFinite(n)?n:0;
  }

  function isSystemEvent(e){
    if(!e)return false;
    const text=String(e.text||"").trim();
    if(!text)return false;
    if(SYSTEM_TEXT.test(text))return true;
    return String(e.actor||"")===OWNER&&SYSTEM_TEXT.test(text);
  }

  async function copy(text){
    try{await navigator.clipboard.writeText(text);toast("已复制");}
    catch{prompt("复制以下内容",text);}
  }

  function randomSuffix(){
    try{return crypto.randomUUID().replace(/-/g,"").slice(0,6);}
    catch(e){return (Math.random().toString(36)+"000000").slice(2,8);}
  }

  function inviteText(b){
    return dutyText(b,"请作为本团队长期 AI 员工入职，登记唯一化名和专长。");
  }

  function dutyText(b,start,name){
    const room=b.entry.slice(0,-9);
    return `${start}阅读并遵循「${b.entry}」。默认持续轮询，处理指派、讨论和提及。请先实际尝试在当前会话前台执行 python -B "${b.runner}" --wait --name "${name||"你的化名"}" "${room}"${name?"":"（替换化名）"}，按协议响应验证并反复等待。没有待办或等待超时也要再次调用，直到我要求停止或你被移出。若宿主限制前台等待，检查可用的本地监听和定时唤醒能力。仅当确实无法持续接单时才降级，说明尝试和具体限制，不要只写一次心跳就宣称常驻。`;
  }

  function wakeText(b,n,tid){
    return `请以员工「${n}」身份值守一轮：读取并遵循「${b.entry}」，查看 .task-center/employees/board.json，办完你名下全部 status=pending 的待办${tid?`（先办 ${tid}）`:""}，一次一件、从早到晚，按协议回复。没有常驻能力，结束时请如实说明，不要声称仍在监听。`;
  }

  function toolCommand(t){
    if(t&&t.command)return String(t.command);
    const argv=Array.isArray(t&&t.argv)?t.argv:[];
    return [String(t&&t.id||""),...argv.map(String)].join(" ").trim();
  }

  function hireCommand(b,t){
    const runner=b.runner||"join.py";
    const room=String(b.entry||"").slice(0,-9);
    return `python -B "${runner}" --employee --name 员工${randomSuffix()} "${room}" -- ${toolCommand(t)}`;
  }

  /* ------------------------------------------------------------- 状态 key */
  function stateKey(b){
    const people=b.people||{};
    const presence=b.presence||{};
    const tickets=Array.isArray(b.tickets)?b.tickets:[];
    const events=Array.isArray(b.events)?b.events:[];
    const tools=Array.isArray(b.tools)?b.tools:[];
    return JSON.stringify([
      String(b.entry||""),String(b.runner||""),people,String(b.lead||""),!!b.paused,String(b.warning||""),
      b.proactiveEnabled,b.lastInspection,b.desks,b.residents,b.probes,b.workload,
      tickets.map(t=>[t.id,t.kind,t.actor,t.status,t.attempt,t.updated||t.at,t.text,t.reply,t.reason,
                     t.decision,t.verdict,t.group,t.task,t.parent]),
      events.map(e=>[e.at,e.actor,e.text,e.tid||""]),
      Object.keys(presence).sort().map(n=>[n,Math.floor(Number(presence[n])/PRESENCE_BUCKET)||0]),
      tools.map(t=>{
        const tool=t&&typeof t==="object"?t:{};
        return [String(tool.id||""),String(tool.label||""),!!tool.available,toolCommand(tool),
                String(tool.hint||""),String(tool.reason||"")];
      }),
      b.hired?[b.hired.name,b.hired.label]:null
    ]);
  }

  /* --------------------------------------------------------------- 输入推断 */
  function intentOf(text){
    const v=String(text||"").trimStart();
    if(!v)return "plan";
    if(/^(\/讨论|讨论[:：])/.test(v))return "meeting";
    if(/@[\p{L}\p{N}_-]+/u.test(v))return "mention";
    return "plan";
  }

  function meetingBody(text){
    return String(text||"").replace(/^(\/讨论|讨论[:：])\s*/,"").trim();
  }

  function currentTask(){
    const sel=view.querySelector("#staffTask");
    const tasks=Array.isArray(p.tasks)?p.tasks:[];
    return sel&&sel.value?tasks.find(t=>String(t.id)===sel.value)||null:null;
  }

  function taskGoal(t,body){
    const criteria=Array.isArray(t.criteria)?t.criteria.map(c=>c.text):[];
    return [t.goal,...criteria,body].join("\n");
  }

  /* -------------------------------------------------------------- @ 补全 */
  function suggestCtx(){
    const el=ta();
    if(!el)return null;
    if(el.selectionStart!==el.selectionEnd)return null;
    const pos=el.selectionStart;
    const before=el.value.slice(0,pos);
    // 不要求 @ 前面有空格：中文里「请@知微」很常见，光标前最后一个 @ 就是补全起点。
    const m=/@([\p{L}\p{N}_-]*)$/u.exec(before);
    if(!m)return null;
    const word=m[1];
    return {start:pos-word.length-1,end:pos,word};
  }

  function hideSuggest(){
    const box=view.querySelector("#staffSuggest");
    if(box){box.hidden=true;box.innerHTML="";}
    sug.items=[];
  }

  function updateSuggest(){
    const box=view.querySelector("#staffSuggest");
    if(!box)return;
    const ctx=suggestCtx();
    if(!ctx||!lastState||!lastState.entry){hideSuggest();return;}
    const token=ctx.start+":"+ctx.word;
    if(sug.closedFor===token){hideSuggest();return;}
    const q=ctx.word.toLowerCase();
    const items=namesOf().filter(n=>n.toLowerCase().startsWith(q)).slice(0,6);
    if(!items.length){hideSuggest();return;}
    if(sug.index>=items.length)sug.index=0;
    if(sug.index<0)sug.index=0;
    sug.items=items;
    box.innerHTML=items.map((n,i)=>{
      const pr=presenceInfo(n);
      return `<button type="button" class="staff-opt ${i===sug.index?"on":""}" data-sug="${esc(n)}" title="${esc(pr.text)}"><span class="mdot ${pr.on?"on":""}"></span><span class="optname">${esc(n)}</span><span class="staff-load-label">${esc(availability(lastState,n))}</span>${n===lastState.lead?'<span class="chip ghost">主 AI</span>':""}</button>`;
    }).join("");
    box.hidden=false;
    box.querySelectorAll("[data-sug]").forEach(btn=>{
      btn.addEventListener("mousedown",ev=>{ev.preventDefault();pick(btn.dataset.sug);});
    });
  }

  function pick(name){
    const el=ta();
    const ctx=suggestCtx();
    if(!el||!ctx)return;
    const next=el.value.slice(0,ctx.start)+"@"+name+" "+el.value.slice(ctx.end);
    el.value=next;
    const caret=ctx.start+name.length+2;
    el.focus();
    try{el.setSelectionRange(caret,caret);}catch(e){}
    sug.closedFor="";
    hideSuggest();
    updateIntent();
  }

  function moveSug(delta){
    if(!sug.items.length)return;
    sug.index=(sug.index+delta+sug.items.length)%sug.items.length;
    updateSuggest();
  }

  /* ------------------------------------------------------------ 顶栏与面板 */
  function toolRows(b,tools){
    if(!tools.length){
      return `<p class="sub">后端没有返回本机可用的值守命令。仍可复制员工邀请，在已经开着的会话里入职。</p>`;
    }
    return tools.map(t=>{
      const tool=t&&typeof t==="object"?t:{};
      const ok=!!tool.available;
      const id=String(tool.id||"");
      const label=String(tool.label||id||"未命名工具");
      const cmd=toolCommand(tool);
      // available=false 表示“现在不能启动”，具体原因由后端给（缺凭据、版本不对等）；
      // 没有原因就退回 hint，别让灰按钮没有解释。
      const note=ok?String(tool.hint||""):String(tool.reason||tool.hint||"");
      return `<div class="staff-tool ${ok?"":"off"}">
        <div class="staff-toolhead"><b>${esc(label)}</b>${ok?'<span class="chip stage">可启动</span>':'<span class="chip">不可用</span>'}</div>
        <code class="staff-cmd" title="${esc(cmd)}">${esc(cmd||"（没有命令）")}</code>
        ${note?`<div class="staff-toolnote ${ok?"":"warn"}">${esc(note)}</div>`:""}
        <div class="staff-toolact">
          <button class="btn primary" data-hire="${esc(id)}" ${ok?"":"disabled"} title="${ok?"":"本机当前无法启动，原因见上方"}">启动值守</button>
          <button class="btn" data-copytool="${esc(id)}">复制命令</button>
        </div>
      </div>`;
    }).join("");
  }

  function hirePanel(b,tools){
    const note=hiredNote||b.hired;
    return `<section class="panel staff-hire" id="staffHire" ${hireOpen?"":"hidden"}>
      <h3>邀请员工</h3>
      <div class="sbody">
        <div class="staff-hirefoot"><button class="btn primary" id="staffInvite">复制通用邀请</button>
          <span class="hint">发给任意能读写本地文件的 AI 会话。持续自动处理需要常驻值守。</span>
        </div>
        <details class="staff-details" data-dkey="local-tools" ${openDetails.has("local-tools")?"open":""}><summary>本机常驻值守</summary>
        <p class="hint">一键启动的是<b>本机常驻值守进程</b>（join.py --employee 轮询待办），不设调用次数上限；它不是子 agent，关闭那个窗口就停止值守，不会留下后台进程。标为“不可用”的工具仍可复制命令，在已有凭据的终端里自行运行。</p>
        ${note?`<p class="staff-hired">已启动 ${esc(note.label||"值守")} 值守 · ${esc(note.name||"")}，等它响应看板验证后显示常驻。</p>`:""}
        <div class="staff-tools">${toolRows(b,tools)}</div>
        </details>
      </div>
    </section>`;
  }

  function memberCards(b,names){
    if(!names.length)return '<p class="sub">还没有成员。复制员工邀请，或在上方一键启动值守。</p>';
    const tickets=Array.isArray(b.tickets)?b.tickets:[];
    return names.map(n=>{
      const pr=presenceInfo(n);
      const pend=tickets.filter(t=>t.actor===n&&t.status==="pending").length;
      const decisions=tickets.filter(t=>t.actor===n&&t.status==="decision").length;
      const load=b.workload?.[n];
      const active=tickets.find(t=>t.id===load?.current);
      const badges=load?`<span class="chip ${load.state==='busy'?'stage':'ghost'}">${esc(availability(b,n))}</span>`+
        (load.blocked?`<span class="chip danger">受阻 ${load.blocked}</span>`:"")+(decisions?`<span class="chip danger">待裁决 ${decisions}</span>`:""):(pend?`<span class="chip danger">${pend} 项待办</span>`:"")
        +(decisions?`<span class="chip danger">${decisions} 项待裁决</span>`:"")
        ||'<span class="chip ghost">无待办</span>';
      const expertise=String((b.people||{})[n]||"");
      return `<article class="member" data-member="${esc(n)}">
        <div class="mhead">
          <span class="mdot ${pr.on?"on":""}" title="${esc(pr.text)}"></span>
          <b class="mname" title="${esc(n)}">${esc(n)}</b>
          ${n===b.lead?'<span class="chip stage">主 AI</span>':""}
          ${badges}
        </div>
        ${load?.roundtable?'<div class="staff-current">正在参与圆桌讨论</div>':""}
        ${active?`<button class="staff-current" data-find="${esc(active.id)}">正在${esc(types[active.kind]||"处理")} · ${esc(active.text.slice(0,60))}</button>`:""}
        ${load?.queue.length?`<details class="staff-queue" data-dkey="queue-${esc(n)}" ${openDetails.has("queue-"+n)?"open":""}>
          <summary>查看排队顺序</summary>
          ${load.queue.map((id,i)=>{const t=tickets.find(x=>x.id===id);return t?`<button data-find="${esc(id)}">${i+1}. ${esc(types[t.kind])} · ${esc(t.text.slice(0,42))}</button>`:"";}).join("")}
        </details>`:""}
        <div class="mmeta">${esc(pr.text)}</div>
        <p class="msub" title="${esc(expertise)}">${esc(expertise||"未填写专长")}</p>
        <div class="mact">
          ${b.desks?.[n]?`<button class="btn" data-desk="${esc(n)}">工作区</button>`:""}
          ${pr.on?"":`<button class="btn" data-resume="${esc(n)}">复制续岗指令</button>`}
          <button class="btn" data-wake="${esc(n)}">仅唤醒一轮</button>
          ${n===b.lead?"":`<button class="btn" data-lead="${esc(n)}">设为主 AI</button>`}
          <button class="btn" data-remove="${esc(n)}">移出</button>
        </div>
      </article>`;
    }).join("");
  }

  function logHtml(events){
    const sys=events.filter(isSystemEvent).slice(-8).reverse();
    if(!sys.length)return '<p class="sub">还没有系统动态。</p>';
    return sys.map(e=>`<div class="slog-row"><time title="${esc(e.actor||"")}">${esc(timeText(e.at))||"时间未知"}</time><span>${esc(e.text)}</span></div>`).join("");
  }

  /* ------------------------------------------------------------- 动态流条目 */
  function replyHtml(t){
    const reply=String(t.reply||"");
    if(!reply)return "";
    const dkey="r-"+t.id;
    // 验收回复默认展开；其余过长折叠，避免一条千字回复把页面撑爆。
    if(t.kind==="review"||reply.length<=REPLY_OPEN_LIMIT){
      return `<blockquote class="staff-reply">${esc(reply)}</blockquote>`;
    }
    return `<details class="staff-details" data-dkey="${esc(dkey)}" ${openDetails.has(dkey)?"open":""}>
      <summary>回复 · ${reply.length} 字</summary>
      <blockquote class="staff-reply">${esc(reply)}</blockquote>
    </details>`;
  }

  function ticketHtml(t){
    const ty=(t.proactive?"主动巡检 · ":"")+(types[t.kind]||t.kind||"待办");
    const load=lastState?.workload?.[t.actor];
    const position=load?.queue.indexOf(t.id)??-1;
    const st=load?.current===t.id?"处理中":position>=0?"排队第 "+(position+1)+" 位":status[t.status]||t.status||"";
    const chip=["blocked","decision"].includes(t.status)?"danger":t.status==="pending"?"stage":"done";
    const attempt=Number(t.attempt)||1;
    const verdict=t.kind==="review"&&t.verdict
      ?(t.verdict==="pass"?"通过":t.verdict==="change"?"要求修改":t.verdict==="escalate"?"升级裁决":String(t.verdict))
      :"";
    return `<article class="rt-event staff-item" data-tid="${esc(t.id)}">
      <div class="staff-itemhead">
        <span class="chip ${chip}">${esc(ty)}</span>
        <span class="chip ghost">${esc(st)}</span>
        <b>${esc(t.actor)}</b>
        ${t.kind==="work"||t.kind==="review"?`<span class="staff-attempt">第 ${attempt}/3 次</span>`:""}
        <time>${esc(timeText(t.updated||t.at))}</time>
      </div>
      <p class="staff-text">${esc(t.text)}</p>
      ${t.handoff?`<p class="staff-meta">接手自 ${esc(t.handoff)}</p>`:""}
      ${t.sources?.length?`<p class="staff-meta">原始资料 · ${esc(t.sources.join("、"))}</p>`:""}
      ${replyHtml(t)}
      ${(t.criteria||[]).map((c,i)=>`<p class="staff-meta">${i+1}. ${esc(c)}${t.proof?.[i]?" · "+esc(t.proof[i]):""}</p>`).join("")}
      ${Object.entries(t.artifacts||{}).map(([name,r])=>`<p class="staff-meta"><button class="btn" data-download="${esc(t.id)}" data-file="${esc(name)}">下载 ${esc(name)}</button> ${r.ok?"":"检查失败 · "}${esc(r.detail)}</p>`).join("")}
      ${t.reason?`<p class="staff-meta">转交理由 · ${esc(t.reason)}</p>`:""}
      ${t.decision?`<p class="staff-meta">${t.status==="accepted"?"采纳理由":"裁决"} · ${esc(t.decision)}</p>`:""}
      ${verdict?`<p class="staff-meta">验收结论 · ${esc(verdict)}</p>`:""}
      <div class="staff-itemact">
        ${t.status==="pending"?`<button class="btn" data-wake="${esc(t.actor)}|${esc(t.id)}">唤醒</button><button class="btn" data-cancel="${esc(t.id)}">终止本组</button>`:""}
        ${position>=0&&t.managed&&t.kind==="work"&&!lastState.paused?Object.entries(lastState.workload)
          .filter(([n,x])=>n!==lastState.lead&&n!==t.actor&&x.state==="idle")
          .map(([n])=>`<button class="btn" data-transfer="${esc(t.id)}" data-to="${esc(n)}">转交给 ${esc(n)}</button>`).join(""):""}
        ${retryHtml(t)}
        ${t.status==="decision"?`<button class="btn primary" data-accept="${esc(t.id)}">采纳</button><button class="btn" data-end="${esc(t.id)}">终止</button>`:""}
      </div>
    </article>`;
  }

  function retryHtml(t){
    return t?.status==="blocked"?`<button class="btn" data-retry="${esc(t.id)}">重试</button><button class="btn" data-cancel="${esc(t.id)}">终止本组</button>`:"";
  }

  function issueOf(text){
    let s=String(text||"");
    for(const prefix of planTexts){
      if(prefix&&s.startsWith(prefix+"\n")){s=s.slice(prefix.length+1);break;}
    }
    return s;
  }

  function discussionHtml(gid,list){
    const opinions=list.filter(t=>t.kind==="opinion");
    const summary=list.find(t=>t.kind==="summary");
    const first=opinions[0]||summary||list[0]||{};
    const issue=issueOf(first.text);
    const done=opinions.filter(t=>t.status==="done").length;
    // 意见和汇总都可能是等待中的待办；只按 opinion 算会让“意见已收齐、汇总
    // 挂在主 AI 手里”的讨论失去终止入口。
    const pending=[...opinions,...(summary?[summary]:[])].filter(t=>t.status==="pending");
    const time=Math.max(...list.map(t=>stamp(t.updated||t.at)));
    const rows=opinions.map(t=>{
      const pr=presenceInfo(t.actor);
      const isDone=t.status==="done";
      const chipText=isDone?"已回复":t.status==="pending"?"等待回复":(status[t.status]||"未回复");
      return `<div class="dreply ${isDone?"":"pending"}">
        <div class="dwho">
          <span class="mdot ${pr.on?"on":""}"></span><b>${esc(t.actor)}</b>
          <span class="chip ${isDone?"done":t.status==="pending"?"stage":"ghost"}">${esc(chipText)}</span>
          ${retryHtml(t)}
          ${t.status==="pending"?`<button class="btn" data-wake="${esc(t.actor)}|${esc(t.id)}">唤醒</button>`:""}
        </div>
        ${isDone?`<p>${esc(t.reply||"（空回复）")}</p>`:`<p class="sub">${t.status==="pending"?"还没有回复。":esc(status[t.status]||t.status||"未回复")}</p>`}
      </div>`;
    }).join("");
    const sumBlock=`<div class="dsum">
      <div class="dwho"><span class="chip stage">汇总</span>${summary&&summary.status==="done"&&summary.actor?`<b>${esc(summary.actor)}</b>`:""}</div>
      ${summary
        ?(summary.status==="done"?`<p>${esc(summary.reply||summary.text||"（空汇总）")}</p>`
          :summary.status==="stopped"?'<p class="sub">讨论已停止，没有汇总。</p>'
          :'<p class="sub">等待主 AI 汇总。</p>')
        :'<p class="sub">全员回复后由主 AI 汇总。</p>'}
    </div>`;
    return `<article class="rt-event discussion" data-gid="${esc(gid)}">
      <div class="dhead">
        <span class="chip stage">讨论</span>
        <span class="staff-attempt">已回复 ${done}/${opinions.length}</span>
        <time>${esc(timeText(time))}</time>
      </div>
      <p class="dissue">${esc(issue)}</p>
      <div class="dreplies">${rows||'<p class="sub">还没有成员回复。</p>'}</div>
      ${sumBlock}${retryHtml(summary)}
      <div class="staff-itemact">${pending.length?`<button class="btn" data-cancel="${esc(pending[0].id)}">终止本组</button>`:""}</div>
    </article>`;
  }

  function feedHtml(b){
    const tickets=Array.isArray(b.tickets)?b.tickets:[];
    planTexts=tickets.filter(t=>t.kind==="plan"&&t.text).map(t=>String(t.text));
    const items=[];
    const groups=new Map();
    tickets.forEach((t,index)=>{
      if(t.kind==="opinion"||t.kind==="summary"){
        const gid=String(t.group||t.id||"");
        if(!groups.has(gid))groups.set(gid,[]);
        groups.get(gid).push(t);
      }else{
        items.push({time:stamp(t.updated||t.at),seq:index,html:ticketHtml(t)});
      }
    });
    for(const [gid,list] of groups){
      const seq=Math.max(...list.map(t=>tickets.indexOf(t)));
      items.push({time:Math.max(...list.map(t=>stamp(t.updated||t.at))),seq,html:discussionHtml(gid,list)});
    }
    // 同一秒内创建的条目不能靠“插入顺序”决定上下，按看板里的先后倒序兜底。
    items.sort((a,c)=>(c.time-a.time)||(c.seq-a.seq));
    if(!items.length){
      return '<p class="staff-empty">还没有动态。先把员工邀请发给参与者；第一位加入的成员默认担任主 AI，可随时改派。</p>';
    }
    return items.map(i=>i.html).join("");
  }

  /* ---------------------------------------------------------------- 渲染 */
  function emptyHtml(){
    return `<div class="panel rt-intro">
      <h2>${personal?"组建常驻团队":"建立项目团队"}</h2>
      <p>一次邀请，跨任务参与。主 AI 可以召集讨论、分配工作、检查交付。遇到分歧时由你裁决。建好后，页面只有一个输入框：直接写交给主 AI，@名字 点名，/讨论 召集全员。</p>
      <button class="btn primary" id="createTeam">创建员工入口</button>
      <p class="sub">${personal?"使用独立工作目录，无需创建或绑定项目。":"在项目文件夹中生成通用 Skill，不需要选择工具。"}</p>
    </div>`;
  }

  function inboxHtml(tickets){
    const ready=tickets.filter(t=>t.status==="accepted"&&t.artifacts).reverse();
    const needs=tickets.filter(t=>["blocked","decision"].includes(t.status));
    if(!ready.length&&!needs.length)return "";
    return `<section class="panel staff-results">
      ${needs.length?`<h3>等你处理 · ${needs.length}</h3><div class="sbody">${needs.map(t=>
        `<p><button class="btn" data-find="${esc(t.id)}">${esc(t.actor)} · ${esc(status[t.status])}</button> ${esc((t.reason||t.text).slice(0,100))}</p>`
      ).join("")}</div>`:""}
      ${ready.length?`<h3>最近验收 · ${ready.length} 项已采纳</h3><div class="sbody">${ready.slice(0,3).map(t=>
        `<div class="staff-itemact"><span>${t.proactive?"巡检 · ":""}${esc(t.actor)} · ${esc((t.goal||t.text).slice(0,48))}</span>
        ${Object.keys(t.artifacts).map(name=>`<button class="btn" title="${esc(name)}" data-download="${esc(t.id)}" data-file="${esc(name)}">下载 ${esc(name.split("/").pop())}</button>`).join("")}</div>`
      ).join("")}</div>`:""}
    </section>`;
  }

  function mainHtml(b){
    const people=b.people||{};
    const names=Object.keys(people);
    const presence=b.presence||{};
    const tickets=Array.isArray(b.tickets)?b.tickets:[];
    const events=Array.isArray(b.events)?b.events:[];
    const tools=Array.isArray(b.tools)?b.tools:[];
    const lead=b.lead||"";
    const emptyTeam=names.length===0;
    const noLead=!lead;
    const canSend=!b.paused&&!emptyTeam&&!noLead;
    const sendWhy=b.paused?"团队已暂停，恢复后可发送":(emptyTeam||noLead?"先邀请员工，等第一位入职后成为主 AI":"");
    const online=names.filter(n=>{
      const v=Number(presence[n]);
      return b.residents?.includes(n)&&Number.isFinite(v)&&v>=0&&v<=ONLINE_SECONDS;
    }).length;
    const loads=Object.values(b.workload||{});
    const capacity=loads.length?` · 忙碌 ${loads.filter(x=>x.state==="busy").length} · 空闲 ${loads.filter(x=>x.state==="idle").length} · 排队 ${loads.reduce((sum,x)=>sum+x.queue.length,0)}`:"";
    const todo=tickets.filter(t=>["pending","blocked","decision"].includes(t.status)).length;
    const options=(typeof openTasks==="function"?openTasks(p):[]).map(t=>
      `<option value="${esc(t.id)}">${esc(t.title)}</option>`).join("");
    return `<section class="panel staff-top">
      <div class="staff-topmain">
        <span class="chip ${b.paused?"danger":"stage"}">${b.paused?"已暂停":personal?"独立团队":"项目团队"}</span>
        <span class="staff-count">${names.length} 人 · 常驻 ${online}${capacity||" · 待处理 "+todo}</span>
        <span class="staff-count">· 主 AI · ${lead?esc(lead):"待定"}</span>
      </div>
      <div class="staff-topact">
        ${Array.isArray(b.residents)?'<button class="btn" id="openResults">正式成果</button>':""}
        <button class="btn primary" id="staffHireBtn" aria-expanded="${hireOpen?"true":"false"}">邀请员工</button>
      </div>
    </section>
    ${b.warning?`<p class="staff-warn">同步异常 · ${esc(b.warning)}</p>`:""}
    ${lead&&!b.residents?.includes(lead)?'<p class="staff-note">主 AI 尚未验证常驻，目标可能等待处理。请把成员卡的续岗指令发回原会话。</p>':""}
    ${hirePanel(b,tools)}
    <section class="panel staff-compose">
      <div class="field staff-taskfield" ${personal?'style="display:none"':""}>
        <label for="staffTask">关联任务</label>
        <select id="staffTask"><option value="">项目级讨论</option>${options}</select>
      </div>
      <div class="field">
        <label for="staffText">交代目标</label>
        <div class="staff-inputwrap">
          <textarea id="staffText" rows="3" placeholder="直接写：简单问题主 AI 当场答，复杂目标自动拆解派发；@ 员工提问；/讨论 召集全员"></textarea>
          <div class="staff-suggest" id="staffSuggest" hidden></div>
        </div>
      </div>
      <div class="staff-itemact">
        <input type="file" hidden multiple id="teamFiles">
        <button class="btn" id="pickInputs">附上资料</button>
        <span class="sub" id="inputNames"></span>
        <button class="btn" id="clearInputs" hidden>清空</button>
      </div>
      <p class="sub">目标会生成可下载的文件，由主 AI 逐项验收。可附 UTF-8 文本、代码、CSV 等，共 120 KB。资料将交给团队使用的模型，请先移除敏感信息。</p>
      <div class="staff-actions">
        <span class="staff-intent plan" id="staffIntent">交给主 AI</span>
        <span class="staff-hintsline">默认交给主 AI · @ 指定员工 · /讨论 召集全员</span>
        <button class="btn primary" id="staffSend" ${canSend?"":"disabled"}${sendWhy?` title="${esc(sendWhy)}"`:""}>发送</button>
      </div>
      ${b.paused?'<p class="staff-warn">团队已暂停，恢复后可发送。暂停不撤销已有待办。</p>':""}
      ${emptyTeam
        ?'<p class="staff-note">先邀请员工，等第一位入职后成为主 AI。</p>'
        :noLead
          ?'<p class="staff-note">主 AI 待定。先邀请员工，等第一位入职后成为主 AI。</p>'
          :names.length<2?'<p class="staff-note">只有一位成员时，主 AI 无法分工；先邀请第二位。</p>':""}
      <div class="staff-slash" id="staffSlash" hidden>/讨论 召集全员</div>
    </section>
    ${inboxHtml(tickets)}
    <div class="staff-grid">
      <section class="panel staff-feedpanel">
        <h3>团队动态 · 最新在上</h3>
        <div class="staff-feed">${feedHtml(b)}</div>
      </section>
      <aside>
        ${Array.isArray(b.residents)?`<section class="panel"><h3>主动巡检</h3><div class="sbody">
          <label class="staff-auto"><input type="checkbox" id="initiative" ${b.proactiveEnabled!==false?"checked":""}> 空闲时检查新成果</label>
          <p class="sub">每天最多发起一次，优先请另一位员工找遗漏、复查协作流程。巡检也会调用模型，报告交主 AI 验收。</p>
          <p class="staff-auto-state">${b.proactiveEnabled===false?"已关闭，已派发的任务可单独终止":b.paused?"随团队暂停":!b.residents?.includes(lead)||b.residents.length<2?"需要主 AI 和至少一位员工使用新版常驻值守":"值守已就绪"}${b.lastInspection?" · 最近派发 "+esc(b.lastInspection):""}</p>
        </div></section>`:'<section class="panel"><h3>工作台待更新</h3><div class="sbody">重新打开 start-task-center.cmd 后可使用员工工作区和主动巡检。</div></section>'}
        <section class="panel"><h3>团队成员 · ${names.length} 人</h3><p class="staff-capacity-note">每人一次处理一项，后续任务按顺序排队。</p><div class="sbody">${memberCards(b,names)}</div></section>
        <section class="panel"><h3>系统动态</h3><div class="sbody staff-log">${logHtml(events)}</div></section>
        <section class="panel"><h3>团队设置</h3><div class="sbody">
          <button class="btn" id="toggle">${b.paused?"恢复团队":"暂停团队"}</button>
          <p class="sub">暂停只停止收新回复，不撤销已有待办。每项工作最多交付三次，仍未通过就交给你裁决。</p>
        </div></section>
      </aside>
    </div>`;
  }

  function capture(){
    const el=ta();
    const feed=view.querySelector(".staff-feed");
    const sel=view.querySelector("#staffTask");
    const active=document.activeElement;
    const box=view.querySelector("#staffSuggest");
    let anchor="",delta=0;
    if(feed&&feed.scrollTop>8){
      const top=feed.getBoundingClientRect().top;
      for(const el of feed.children){
        const r=el.getBoundingClientRect();
        if(r.bottom>top+1){
          anchor=el.dataset.tid||el.dataset.gid||"";
          delta=Math.round(r.top-top);
          break;
        }
      }
    }
    return {
      value:el?el.value:"",
      start:el?el.selectionStart:0,
      end:el?el.selectionEnd:0,
      focus:(active&&active.id&&view.contains(active))?active.id:"",
      feedTop:feed?feed.scrollTop:0,
      anchor,delta,
      task:sel?sel.value:"",
      open:[...view.querySelectorAll("details[open][data-dkey]")].map(d=>d.dataset.dkey),
      suggest:!!box&&!box.hidden
    };
  }

  function restore(s){
    const sel=view.querySelector("#staffTask");
    if(sel&&s.task){
      sel.value=s.task;
      if(sel.selectedIndex<0)sel.value="";
    }
    const el=ta();
    if(el){
      el.value=s.value||"";
      try{el.setSelectionRange(s.start||0,s.end||0);}catch(e){}
      if(s.focus==="staffText"){
        el.focus();
        try{el.setSelectionRange(s.start||0,s.end||0);}catch(e){}
      }
    }
    if(s.focus==="staffTask"&&sel)sel.focus();
    const feed=view.querySelector(".staff-feed");
    if(feed){
      if(s.anchor&&s.feedTop>8){
        const el=[...feed.children].find(x=>x.dataset.tid===s.anchor||x.dataset.gid===s.anchor);
        if(el){
          const top=el.getBoundingClientRect().top-feed.getBoundingClientRect().top+feed.scrollTop;
          feed.scrollTop=Math.max(0,top-(s.delta||0));
        }else{
          feed.scrollTop=s.feedTop||0;
        }
      }else{
        feed.scrollTop=s.feedTop||0;
      }
    }
  }

  function renderStaff(b,opts={}){
    if(!view.isConnected)return;
    if(!b||typeof b!=="object")return;
    const key=stateKey(b);
    if(!opts.force&&key===lastKey)return;
    lastKey=key;
    lastState=b;
    if(hiredNote&&b.people&&b.people[hiredNote.name])hiredNote=null;
    const snap=capture();
    openDetails=new Set(snap.open);
    if(!b.entry){
      view.innerHTML=emptyHtml();
      const btn=view.querySelector("#createTeam");
      if(btn)btn.onclick=()=>change("create");
      return;
    }
    // 新团队一个人都没有时直接把入职面板展开；用户手动关过一次就不再抢开。
    if(!Object.keys(b.people||{}).length&&!hireTouched)hireOpen=true;
    view.innerHTML=mainHtml(b);
    restore(snap);
    bind(b);
    updateIntent();
    const feed=view.querySelector(".staff-feed");
    if(feed&&opts.scroll===0)feed.scrollTop=0;
    if(snap.suggest)updateSuggest();
  }

  /* ---------------------------------------------------------------- 交互绑定 */
  function bind(b){
    const tools=(Array.isArray(b.tools)?b.tools:[]).filter(t=>t&&typeof t==="object");
    const initiative=view.querySelector("#initiative");
    if(initiative)initiative.onchange=async()=>{
      initiative.disabled=true;
      await change("initiative",{enabled:initiative.checked});
      initiative.checked=lastState.proactiveEnabled!==false;
      initiative.disabled=false;
    };
    const openFolder=async body=>{
      try{await call("folder",body);}catch(e){toast(e.message);}
    };
    view.querySelector("#openResults")?.addEventListener("click",()=>openFolder({}));
    view.querySelectorAll("[data-desk]").forEach(btn=>btn.onclick=()=>openFolder({actor:btn.dataset.desk}));
    const hireBtn=view.querySelector("#staffHireBtn");
    if(hireBtn)hireBtn.onclick=()=>{
      hireTouched=true;
      hireOpen=!hireOpen;
      hireBtn.setAttribute("aria-expanded",hireOpen?"true":"false");
      const panel=view.querySelector("#staffHire");
      if(panel)panel.hidden=!hireOpen;
    };

    view.querySelectorAll("[data-find]").forEach(btn=>btn.onclick=()=>{
      const t=b.tickets.find(x=>x.id===btn.dataset.find);
      if(!t)return;
      const target=view.querySelector('[data-tid="'+CSS.escape(t.id)+'"]')||
        view.querySelector('[data-gid="'+CSS.escape(t.group)+'"]');
      target?.scrollIntoView({block:"center"});
    });
    const picker=view.querySelector("#teamFiles"),clear=view.querySelector("#clearInputs");
    const showFiles=()=>{
      view.querySelector("#inputNames").textContent=attachments.map(f=>f.name).join("、");
      clear.hidden=!attachments.length;
    };
    showFiles();
    view.querySelector("#pickInputs").onclick=()=>picker.click();
    picker.onchange=()=>{
      if(!picker.files.length)return;
      const files=Array.from(picker.files);
      picker.value="";
      if(files.length>20||files.reduce((n,f)=>n+f.size,0)>120000)return toast("最多 20 份资料，共 120 KB");
      if(new Set(files.map(f=>f.name)).size!==files.length)return toast("资料不能重名");
      attachments=files;
      showFiles();
    };
    clear.onclick=()=>{attachments=[];showFiles();};
    view.querySelectorAll("[data-retry]").forEach(btn=>btn.onclick=()=>change("retry",{id:btn.dataset.retry}));
    view.querySelectorAll("[data-download]").forEach(btn=>btn.onclick=async()=>{
      try{
        const name=btn.dataset.file;
        const file=await call("download",{id:btn.dataset.download,name});
        const link=document.createElement("a");
        link.href=URL.createObjectURL(new Blob([file.text],{type:"application/octet-stream"}));
        link.download=name.split("/").pop();
        link.click();
        setTimeout(()=>URL.revokeObjectURL(link.href),30000);
      }catch(e){toast(e.message);}
    });
    const invite=view.querySelector("#staffInvite");
    if(invite)invite.onclick=()=>copy(inviteText(b));

    view.querySelectorAll("[data-hire]").forEach(btn=>{
      btn.onclick=async()=>{
        const id=btn.dataset.hire;
        const tool=tools.find(t=>String(t.id)===id);
        if(busy)return;
        if(!tool||!tool.available){toast("未检测到 "+(tool?tool.label||id:"该工具"));return;}
        const label=tool.label||id;
        busy=true;
        view.querySelectorAll("[data-hire]").forEach(x=>{x.disabled=true;});
        btn.textContent="启动中…";
        let next=null,err=null;
        try{next=await call("hire",{tool:id});}
        catch(e){err=e;}
        finally{busy=false;}
        if(err){
          toast(err.message);
          if(lastState)renderStaff(lastState,{force:true});
          return;
        }
        toast(`已启动 ${label} 值守，等它入职`);
        hiredNote=(next&&next.hired)||null;
        actionAt=Date.now();
        if(next&&next.tools)renderStaff(next,{force:true});
        else if(lastState)renderStaff(lastState,{force:true});
      };
    });

    view.querySelectorAll("[data-copytool]").forEach(btn=>{
      btn.onclick=()=>{
        const tool=tools.find(t=>String(t.id)===btn.dataset.copytool);
        if(!tool)return;
        copy(hireCommand(b,tool));
      };
    });

    const toggle=view.querySelector("#toggle");
    if(toggle)toggle.onclick=()=>change("toggle");

    view.querySelectorAll("[data-resume]").forEach(btn=>{
      btn.onclick=()=>copy(dutyText(b,`请以现有员工「${btn.dataset.resume}」身份恢复常驻值守，沿用原化名和工作区，不要重复入职。`,btn.dataset.resume));
    });
    view.querySelectorAll("[data-wake]").forEach(btn=>{
      const raw=String(btn.dataset.wake||"");
      const cut=raw.indexOf("|");
      const name=cut<0?raw:raw.slice(0,cut);
      const tid=cut<0?"":raw.slice(cut+1);
      btn.onclick=()=>copy(wakeText(b,name,tid));
    });

    view.querySelectorAll("[data-transfer]").forEach(btn=>{
      btn.onclick=()=>confirmDialog({
        title:`转交给「${btn.dataset.to}」？`,
        body:"原工单将停止接收提交。新工单沿用原资料和验收标准，未提交的草稿仍留在原工作区。",
        okLabel:"确认转交",
        onOk:async()=>apply(await call("transfer",{id:btn.dataset.transfer,actor:btn.dataset.to}))
      });
    });
    view.querySelectorAll("[data-lead]").forEach(btn=>{
      btn.onclick=()=>change("lead",{actor:btn.dataset.lead});
    });

    view.querySelectorAll("[data-remove]").forEach(btn=>{
      const name=btn.dataset.remove;
      btn.onclick=()=>{
        const members=Object.keys((b&&b.people)||{});
        const isLead=!!b&&b.lead===name;
        const others=members.filter(x=>x!==name);
        let title,body;
        if(!isLead){
          title=`移出员工「${name}」？`;
          body=`会停止「${name}」名下未完成的待办，并移除其值守记录；历史发言与交付保留。之后仍可重新邀请同名员工入职。`;
        }else if(others.length){
          title=`移出主 AI「${name}」？`;
          body=`「${name}」是当前主 AI。移出后会自动把主 AI 改派给下一位成员，待处理的规划、汇总与验收随之移交；若验收的正是新主 AI 的成果，该验收会转为人工裁决。其余未完成待办停止，历史发言与交付保留。`;
        }else{
          title=`移出主 AI「${name}」？`;
          body=`「${name}」是团队最后一名成员。移出后主 AI 将待定，团队回到 0 人；其名下未完成的待办会停止，历史发言与交付保留。之后可重新邀请员工入职，第一位入职者会成为主 AI。`;
        }
        confirmDialog({
          title,body,okLabel:"移出",danger:true,
          onOk:async()=>{await change("remove",{actor:name});}
        });
      };
    });

    view.querySelectorAll("[data-cancel]").forEach(btn=>{
      btn.onclick=()=>confirmDialog({
        title:"终止本组待办？",
        body:"未完成的同组待办将停止接收回复。",
        okLabel:"终止",
        danger:true,
        onOk:async()=>{apply(await call("cancel",{id:btn.dataset.cancel}));}
      });
    });

    view.querySelectorAll("[data-accept],[data-end]").forEach(btn=>{
      const accept=!!btn.dataset.accept;
      const id=btn.dataset.accept||btn.dataset.end;
      btn.onclick=()=>formDialog({
        title:btn.textContent,
        fields:[{name:"text",label:"裁决理由",required:true}],
        onSubmit:async v=>{apply(await call("resolve",{...v,id,accept}));}
      });
    });

    const sendBtn=view.querySelector("#staffSend");
    if(sendBtn)sendBtn.onclick=()=>send();

    const el=ta();
    if(el)bindInput(b,el);
  }

  function bindInput(b,el){
    el.addEventListener("input",()=>{
      sug.closedFor="";
      sug.index=0;
      updateIntent();
      updateSuggest();
    });
    el.addEventListener("compositionstart",()=>{composing=true;});
    el.addEventListener("compositionend",()=>{
      composing=false;
      setTimeout(()=>{updateIntent();updateSuggest();},0);
    });
    el.addEventListener("keydown",ev=>{
      if(ev.isComposing||composing||ev.keyCode===229)return;
      const box=view.querySelector("#staffSuggest");
      const open=!!(box&&!box.hidden&&sug.items.length);
      if(open){
        if(ev.key==="ArrowDown"){ev.preventDefault();moveSug(1);return;}
        if(ev.key==="ArrowUp"){ev.preventDefault();moveSug(-1);return;}
        if(ev.key==="Enter"||ev.key==="Tab"){ev.preventDefault();pick(sug.items[sug.index]);return;}
        if(ev.key==="Escape"){
          ev.preventDefault();
          ev.stopPropagation();
          const ctx=suggestCtx();
          if(ctx)sug.closedFor=ctx.start+":"+ctx.word;
          hideSuggest();
          return;
        }
      }
      if(ev.key==="Enter"&&!ev.shiftKey&&!ev.ctrlKey&&!ev.metaKey&&!ev.altKey){
        ev.preventDefault();
        send();
      }
    });
    el.addEventListener("blur",()=>{
      // 点选项时用的是 mousedown + preventDefault，这里只关闭没有选择的情况。
      setTimeout(()=>{const box=view.querySelector("#staffSuggest");if(box)hideSuggest();},120);
    });
  }

  function updateIntent(){
    const el=ta();
    const intentEl=view.querySelector("#staffIntent");
    const slash=view.querySelector("#staffSlash");
    if(!el)return;
    const value=el.value;
    const intent=intentOf(value);
    if(intentEl){
      intentEl.textContent=intent==="meeting"?"召集全员讨论":intent==="mention"?"@ 指定员工":"交给主 AI";
      intentEl.className="staff-intent "+intent;
    }
    if(slash)slash.hidden=!(/^\/(?!讨论)/.test(value));
  }

  function syncSendButton(){
    const btn=view.querySelector("#staffSend");
    if(!btn)return;
    const b=lastState;
    const blocked=!b||!b.lead||!Object.keys(b.people||{}).length;
    btn.disabled=!!(sending||blocked||(b&&b.paused));
    btn.textContent=sending?"发送中…":"发送";
  }

  /* -------------------------------------------------------------- 发送与动作 */
  async function send(){
    if(sending||busy)return;
    const b=lastState;
    if(!b||!b.entry)return;
    const members=Object.keys(b.people||{});
    if(!members.length){toast("先邀请员工，等第一位入职后成为主 AI");return;}
    if(!b.lead){toast("主 AI 待定，请先指定主 AI 或邀请员工入职后再发送");return;}
    if(b.paused){toast("团队已暂停，恢复后可发送");return;}
    const el=ta();
    if(!el)return;
    const text=el.value.trim();
    if(!text){el.focus();return;}
    const intent=intentOf(text);
    const body=intent==="meeting"?meetingBody(text):text;
    if(!body){toast("写下讨论议题");el.focus();return;}
    const task=currentTask();
    const out=intent==="mention"?text:(task?taskGoal(task,body):body);
    sending=true;
    busy=true;
    syncSendButton();
    let next=null,err=null;
    try{
      if(attachments.length&&intent!=="plan")throw Error("附带资料时请直接交代目标，由主 AI 派工");
      const inputs=Object.create(null);
      for(const f of attachments){
        try{inputs[f.name]=new TextDecoder("utf-8",{fatal:true}).decode(await f.arrayBuffer());}
        catch{throw Error(f.name+" 无法作为 UTF-8 文本读取");}
      }
      next=await call(intent,{task:task?task.id:"",text:out,managed:intent==="plan",inputs});
      attachments=[];
    }
    catch(e){err=e;}
    finally{sending=false;}
    if(err){
      busy=false;
      toast(err.message);
      syncSendButton();
      return;
    }
    actionAt=Date.now();
    el.value="";
    sug.closedFor="";
    hideSuggest();
    if(next&&next.tools)renderStaff(next,{force:true,scroll:0});
    else{lastKey="";}
    busy=false;
    const el2=ta();
    if(el2)el2.focus();
    syncSendButton();
    updateIntent();
  }

  function apply(next){
    actionAt=Date.now();
    if(next&&next.tools)renderStaff(next,{force:true});
    else if(lastState)renderStaff(lastState,{force:true});
  }

  async function change(action,body={}){
    if(busy)return;
    busy=true;
    let next=null,err=null;
    try{next=await call(action,body);}
    catch(e){err=e;}
    finally{busy=false;}
    if(err){toast(err.message);return;}
    apply(next);
  }

  /* ------------------------------------------------------------------ 实时 */
  async function fetchState(){
    const started=Date.now();
    try{
      const b=await call("state");
      // 输入法组合中不重绘，否则正在拼的字会被 innerHTML 冲掉；组合结束后下一轮再画。
      if(view.isConnected&&!busy&&!composing&&started>=actionAt)renderStaff(b);
      return true;
    }catch(e){
      if(view.isConnected&&!lastState){
        view.innerHTML=`<div class="panel rt-intro"><h2>暂时读不到团队状态</h2><p>${esc(e.message)}</p><p class="sub">页面会每 3 秒自动重试。</p></div>`;
      }
      return false;
    }
  }

  function poll(){
    if(!view.isConnected)return;
    fetchState();
    if(view.isConnected)timer=setTimeout(poll,3000);
  }

  function sseAlive(){
    if(!sseMode)return;
    if(Date.now()-lastFrame>45000){
      // 断流：SSE 静默超过 45 秒（服务端每 20 秒发一次 ping 帧），切回轮询兜底。
      sseMode=false;
      closeSse();
      poll();
      return;
    }
    if(view.isConnected)timer=setTimeout(sseAlive,5000);
  }

  function closeSse(){
    if(es){es.close();es=null;}
  }

  function openSse(){
    if(sseMode||!view.isConnected)return;
    sseMode=true;
    lastFrame=Date.now();
    try{
      es=new EventSource("/staff/events?project_id="+encodeURIComponent(p.id));
    }catch(e){sseMode=false;poll();return;}
    es.onmessage=(ev)=>{
      lastFrame=Date.now();
      // ping 帧只证明连接还在，不触发一次 state 拉取。
      let frame=null;
      try{frame=JSON.parse(ev.data);}catch(e){}
      if(frame&&frame.ping)return;
      fetchState();
    };
    es.onerror=()=>{
      // EventSource 自带重连，但服务真的没了时它无限重试会掩盖问题；
      // 这里交给 sseAlive 的 12 秒静默判定统一切回轮询。
      if(es&&es.readyState===EventSource.CLOSED){sseMode=false;closeSse();poll();}
    };
    sseAlive();
  }

  view.innerHTML='<div class="panel rt-intro"><p class="sub">正在读取团队状态…</p></div>';
  // 先拉一次状态：还没创建团队时 watch 不会为这个项目发布 SSE 首帧，
  // 不能等推送才显示「创建员工入口」。SSE 随后接管实时更新。
  fetchState();
  openSse();
  // 兜底：SSE 建连失败时 sseMode 立即回 false，5 秒后再试。
  timer=setTimeout(()=>{if(!sseMode&&view.isConnected)openSse();},5000);
};
