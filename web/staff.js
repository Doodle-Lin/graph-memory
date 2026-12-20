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
  let selectedGoal="",focusGoal=false,testPython=false;
  const preparingTrees=new Set(),treeNotes=new Map();
  const types={final:"总验收",mention:"提及",plan:"规划派工",opinion:"独立意见",summary:"汇总决策",work:"执行",review:"验收"};
  const status={blocked:"受阻",pending:"待处理",done:"已回复",decision:"待你裁决",returned:"已退回",accepted:"已采纳",stopped:"已停止"};
  // 系统事件白名单：只保留结构性的那几种，绝不把每条回复的全文再渲染一遍。
  // 后端移出事件为「移出成员 · …」（兼容「移出员工 · …」），员工自助离职为「离职 · …」。
  const SYSTEM_TEXT=/^(加入团队|指定主 AI|暂停团队|恢复团队|终止本组待办|人工采纳|终止 ·|协议更新|启动值守|召集讨论|主动巡检|开启主动巡检|关闭主动巡检|自动转交|人工转交|移出成员|移出员工|离职)/;
  const OWNER="项目发起人";
  const ONLINE_SECONDS=90;      // presence <= 90 秒算值守中
  const PRESENCE_BUCKET=30;     // 轮询 key 里 presence 量化到 30 秒
  const REPLY_OPEN_LIMIT=240;   // 超过这个长度的非验收回复默认折叠

  let lastState=null,lastKey="",busy=false,sending=false;
  let hireOpen=false,autoDuty=false,dailyLimit=24,localTool="";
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

  /* --------------------------------------------------- 成果 / 分工 / 复核数据
     字段契约来自 /staff/state（team-engine 定稿）：顶层 results、work 的
     assignedBy/goal/deliverable/requires/reviewer、plan/summary 的 assignments、
     review 的 author/reviewer/artifacts/delivery、capabilities。
     旧房间没有这些字段时回退到 tickets 里的 parent/actor/artifacts/release，
     两种状态都能如实渲染，不假装新字段一定存在。 */
  const REQUIREMENTS={read:"读文件",run:"运行命令",write:"写文件"};
  const DELIVERABLES={text:"文本",files:"文件",branch:"分支"};

  function errText(e){
    const raw=String((e&&e.message)||e||"未知错误");
    return typeof friendlyError==="function"?friendlyError(raw):raw;
  }

  function sizeText(n){
    const v=Number(n)||0;
    if(v<1024)return v+" B";
    if(v<1024*1024)return (v/1024).toFixed(v<10240?1:0)+" KB";
    return (v/1024/1024).toFixed(1)+" MB";
  }

  function firstLine(text,limit=72){
    const raw=String(text||"");
    const line=raw.split(/\r?\n/).find(x=>x.trim())||"";
    const s=line.trim();
    return s.length>limit?s.slice(0,limit)+"…":s;
  }

  function shortName(name,limit=26){
    const base=String(name||"").split("/").pop()||"";
    return base.length>limit?base.slice(0,limit)+"…":base;
  }

  const verdictLabel=v=>v==="pass"?"通过":v==="change"?"要求修改":v==="escalate"?"升级裁决":String(v||"");

  function ticketById(b,id){
    return (b&&Array.isArray(b.tickets)?b.tickets:[]).find(x=>x.id===id)||null;
  }

  function reviewsOf(b,workId){
    return (b&&Array.isArray(b.tickets)?b.tickets:[]).filter(x=>x.kind==="review"&&x.parent===workId)
      .sort((a,c)=>stamp(c.updated||c.at)-stamp(a.updated||a.at));
  }

  function latestReview(b,workId){return reviewsOf(b,workId)[0]||null;}

  function originOf(b,t){
    if(!t)return null;
    if(t.assignedBy){
      return {actor:t.assignedBy,kind:"",goal:String(t.goal||""),ticket:null};
    }
    let p=ticketById(b,t.parent),seen=0;
    while(p&&seen++<8){
      if(p.kind==="plan"||p.kind==="summary")return {actor:p.actor,kind:p.kind,goal:p.goal||p.text||"",ticket:p};
      p=ticketById(b,p.parent);
    }
    return null;
  }

  function capabilitiesOf(b,name){
    const caps=b&&b.capabilities&&typeof b.capabilities==="object"?b.capabilities[name]:null;
    return caps&&typeof caps==="object"?caps:null;
  }

  function capabilityText(caps){
    if(!caps)return null;
    const on=[],off=[];
    for(const k of Object.keys(REQUIREMENTS)){
      if(caps[k]===true)on.push(REQUIREMENTS[k]);
      else if(caps[k]===false)off.push(REQUIREMENTS[k]);
    }
    const onlyChat=!on.length&&off.length>0;
    return {short:on.length?"可"+on.join("/"):(onlyChat?"仅对话":""),
            full:[...on.map(x=>"可"+x),...off.map(x=>"不可"+x)].join(" · ")||"能力未声明",
            onlyChat};
  }

  function capabilityChip(b,name){
    const caps=capabilitiesOf(b,name);
    const info=caps&&capabilityText(caps);
    if(!info||!info.short)return "";
    return `<span class="chip ${info.onlyChat?"danger":"ghost"} staff-cap" title="入职声明 · ${esc(info.full)}${caps.at?" · "+esc(timeText(caps.at)):""}">${esc(info.short)}</span>`;
  }

  function requirementWarning(b,name,requires){
    const caps=capabilitiesOf(b,name);
    if(!caps||!Array.isArray(requires)||!requires.length)return "";
    const missing=requires.filter(k=>REQUIREMENTS[k]&&caps[k]===false).map(k=>REQUIREMENTS[k]);
    if(!missing.length)return "";
    return `<span class="chip danger staff-reqwarn" title="这项分工需要的${esc(missing.map(x=>"可"+x).join("、"))}，但「${esc(name)}」入职时声明不具备">未声明${esc(missing.map(x=>"可"+x).join("/"))}</span>`;
  }

  function deliverableText(value){
    const v=String(value||"");
    return DELIVERABLES[v]||v||"";
  }

  function requirementText(requires){
    if(!Array.isArray(requires)||!requires.length)return "";
    return requires.map(k=>REQUIREMENTS[k]||k).join("、");
  }

  function resultRelPath(dir,id,name){
    if(dir)return `.task-center/employees/${dir}/${name}`;
    if(id)return `.task-center/employees/output/${id}/${name}`;
    return name;
  }

  /* 正式成果：优先用后端 results（含归档信息），旧状态回退到 accepted work。
     两种来源统一成同一结构，渲染与测试只看这一份。 */
  function resultList(b){
    const tickets=Array.isArray(b&&b.tickets)?b.tickets:[];
    const fromTickets=()=>tickets.filter(t=>t.kind==="work"&&t.status==="accepted").map(t=>{
      const review=latestReview(b,t.id);
      const files=Object.entries(t.artifacts||{}).map(([name,r])=>{
        const info=r&&typeof r==="object"?r:{};
        return {name,size:Number(info.size)||0,ok:info.ok!==false,detail:String(info.detail||""),sha256:String(info.sha256||"")};
      });
      return {
        id:t.id,author:String(t.actor||""),title:firstLine(t.text,64)||"未命名成果",goal:String(t.goal||""),
        at:t.updated||t.at||"",acceptedAt:t.updated||t.at||"",
        files,hasFiles:files.length>0,delivery:files.length?"files":"text",text:String(t.reply||""),
        reviewer:review?String(review.actor||""):String(t.reviewer||""),release:String(t.release||""),
        dir:t.release?`results/${t.release}`:"",archived:!!t.release,proactive:!!t.proactive,
        criteria:Array.isArray(t.criteria)?t.criteria:[],proof:Array.isArray(review&&review.proof)?review.proof:[],
        ticket:t,review
      };
    });
    let raw=null;
    if(Array.isArray(b&&b.results)){
      raw=b.results.map(r=>{
        const item=r&&typeof r==="object"?r:{};
        const t=ticketById(b,item.ticket||item.id);
        const review=t?latestReview(b,t.id):null;
        const files=(Array.isArray(item.files)?item.files:[]).map(f=>{
          const info=f&&typeof f==="object"?f:{};
          return {name:String(info.name||""),size:Number(info.size!=null?info.size:info.bytes)||0,ok:info.ok!==false,
                  detail:String(info.detail||""),sha256:String(info.sha256||"")};
        }).filter(f=>f.name);
        const release=String(item.release||item.name||(t&&t.release)||"");
        const acceptedAt=String(item.accepted_at||item.acceptedAt||item.at||(t&&(t.updated||t.at))||"");
        const legacyId=String(item.id||item.ticket||(t&&t.id)||"");
        const itemPath=String(item.path||item.dir||"");
        return {
          id:legacyId,author:String(item.author||item.actor||(t&&t.actor)||""),
          actor:String(item.actor||""),
          title:String(item.title||firstLine(item.goal||(t&&t.text)||"",64)||"未命名成果"),
          goal:String(item.goal||(t&&t.goal)||""),
          at:acceptedAt,acceptedAt,
          files,hasFiles:item.hasFiles!=null?!!item.hasFiles:files.length>0,
          delivery:String(item.delivery||(files.length?"files":"text")),text:String(item.text||(t&&t.reply)||""),
          reviewer:String((review&&review.actor)||item.reviewer||""),release,
          dir:String(itemPath||(release?`results/${release}`:"")),
          archived:item.archived!=null?!!item.archived:!!release,
          proactive:!!item.proactive,criteria:Array.isArray(item.criteria)?item.criteria:[],
          proof:Array.isArray(item.proof)?item.proof:[],ticket:t,review,manifest:String(item.manifest||""),
          ticketShort:String(item.ticket_short||""),manifestPath:String(item.manifest||"")
        };
      }).filter(r=>r.id||r.title);
    }
    const list=raw&&raw.length?raw:fromTickets();
    list.sort((a,c)=>stamp(c.at)-stamp(a.at));
    for(const r of list){
      const dir=r.dir||(r.release?`results/${r.release}`:"");
      for(const f of r.files)f.path=resultRelPath(dir,r.id,f.name);
      // 人工采纳：成果有 decision 但最新 review 不是 pass（例如升级裁决后你采纳）。
      r.byUser=!!(r.ticket&&r.ticket.decision&&!(r.review&&r.review.verdict==="pass"));
      r.reviewerText=r.reviewer
        ? (r.byUser?"人工采纳 · 你":`复核通过 · ${r.reviewer}（非作者）`)
        : (r.byUser?"人工采纳 · 你":"验收通过");
      r.canDownload=!!(r.hasFiles&&r.files.length);
      r.kindLabel=r.delivery==="branch"?"分支成果":r.delivery==="text"?"文本成果":
        r.delivery==="none"?"无文件成果":(r.canDownload?"文件成果":"文本成果");
      r.reviewText=r.review&&r.review.reply?String(r.review.reply):"";
      r.decision=String((r.ticket&&r.ticket.decision)||"");
    }
    return list;
  }

  /* 讨论聚合：overview 与动态流共用同一份分组，避免两处各算各的。 */
  function discussionGroups(b){
    const tickets=Array.isArray(b&&b.tickets)?b.tickets:[];
    const groups=new Map();
    tickets.forEach((t,index)=>{
      if(t.kind!=="opinion"&&t.kind!=="summary")return;
      const gid=String(t.group||t.id||"");
      if(!groups.has(gid))groups.set(gid,[]);
      groups.get(gid).push(t);
    });
    const out=[];
    for(const [gid,list] of groups){
      const opinions=list.filter(t=>t.kind==="opinion");
      const summary=list.find(t=>t.kind==="summary")||null;
      const first=opinions[0]||summary||list[0]||{};
      const time=Math.max(...list.map(t=>stamp(t.updated||t.at)),0);
      const seq=Math.max(...list.map(t=>tickets.indexOf(t)),0);
      out.push({gid,list,opinions,summary,issue:issueOf(first.text),
                done:opinions.filter(t=>t.status==="done").length,
                waiting:opinions.filter(t=>t.status==="pending").map(t=>t.actor),time,seq});
    }
    out.sort((a,c)=>(c.time-a.time)||(c.seq-a.seq));
    return out;
  }

  function isSystemEvent(e){
    if(!e)return false;
    const text=String(e.text||"").trim();
    if(!text)return false;
    if(SYSTEM_TEXT.test(text))return true;
    return String(e.actor||"")===OWNER&&SYSTEM_TEXT.test(text);
  }

  async function copy(text,okMsg="已复制"){
    try{await navigator.clipboard.writeText(text);toast(okMsg);}
    catch{prompt("无法自动复制，请手动复制以下内容",text);}
  }

  function randomSuffix(){
    try{return crypto.randomUUID().replace(/-/g,"").slice(0,6);}
    catch(e){return (Math.random().toString(36)+"000000").slice(2,8);}
  }

  function inviteText(b){
    return dutyText(b,"请作为本团队长期 AI 员工入职，登记唯一化名和专长，并先说明：你能否在本会话持续前台值守（常驻式），还是只能被唤醒（被唤醒式，不会自动接单）；能否读取本机文件、运行命令、写入文件。");
  }

  function dutyText(b,start,name){
    const room=b.entry.slice(0,-9);
    return `${start}阅读并遵循「${b.entry}」。默认按常驻式持续轮询，处理指派、讨论和提及。请先实际尝试在当前会话前台执行 python -B "${b.runner}" --wait --name "${name||"你的化名"}" "${room}"${name?"":"（替换化名）"}，按协议响应验证并反复等待。没有待办或等待超时也要再次调用，直到我要求停止或你被移出。若宿主限制前台等待，检查可用的本地监听和定时唤醒能力。仅当确实无法持续接单时才降级为被唤醒式，说明尝试和具体限制，不要只写一次心跳就宣称常驻；被唤醒式不会自动接单，需要我每次另发唤醒指令。`;
  }

  function wakeText(b,n,tid){
    return `请以员工「${n}」身份值守一轮：读取并遵循「${b.entry}」，查看 .task-center/employees/board.json，办完你名下全部 status=pending 的待办${tid?`（先办 ${tid}）`:""}，一次一件、从早到晚，按协议回复。没有常驻能力，结束时请如实说明，不要声称仍在监听；本轮结束后停在当前会话等待下一次唤醒（被唤醒式不会自动接单）。`;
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
      b.pythonChecks,b.duty,b.goals,b.findings,b.followups,b.repairs,b.lastRepair,b.lastVerification,b.proactiveEnabled,b.lastInspection,b.desks,b.residents,b.probes,b.workload,
      tickets.map(t=>[t.id,t.kind,t.actor,t.status,t.attempt,t.updated||t.at,t.text,t.reply,t.reason,
                     t.decision,t.verdict,t.group,t.task,t.parent,t.release,t.goal,t.handoff,
                     t.assignedBy,t.deliverable,t.requires,t.reviewer,t.author,t.delivery,t.managed,!!t.proactive,
                     t.criteria,t.proof,t.sources,t.assignments,
                     t.artifacts?Object.keys(t.artifacts).sort().map(n=>[n,t.artifacts[n]&&t.artifacts[n].size,t.artifacts[n]&&t.artifacts[n].ok]):null]),
      events.map(e=>[e.at,e.actor,e.text,e.tid||""]),
      Object.keys(presence).sort().map(n=>[n,Math.floor(Number(presence[n])/PRESENCE_BUCKET)||0]),
      tools.map(t=>{
        const tool=t&&typeof t==="object"?t:{};
        return [String(tool.id||""),String(tool.label||""),!!tool.available,toolCommand(tool),
                String(tool.hint||""),String(tool.reason||"")];
      }),
      b.results,b.capabilities,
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
    const tool=tools.find(t=>t.id===localTool)||tools.find(t=>t.available)||tools[0];
    const picker=`<select id="localTool" aria-label="本机值守工具">${tools.map(t=>`<option value="${esc(t.id)}" ${t===tool?"selected":""}>${esc(t.label||t.id)}${t.available?"":" · 不可用"}</option>`).join("")}</select>`;
      const ok=!!tool.available;
      const id=String(tool.id||"");
      const cmd=toolCommand(tool);
      // available=false 表示“现在不能启动”，具体原因由后端给（缺凭据、版本不对等）；
      // 没有原因就退回 hint，别让灰按钮没有解释。
      const note=ok?String(tool.hint||""):String(tool.reason||tool.hint||"");
      return `<div class="staff-tool ${ok?"":"off"}">
        <div class="staff-toolhead">${picker}${ok?'<span class="chip stage">可启动</span>':'<span class="chip">不可用</span>'}</div>
        <code class="staff-cmd" title="${esc(cmd)}">${esc(cmd||"（没有命令）")}</code>
        ${note?`<div class="staff-toolnote ${ok?"":"warn"}">${esc(note)}</div>`:""}
        <div class="staff-toolact">
          <button class="btn primary" data-hire="${esc(id)}" ${ok?"":"disabled"} title="${ok?"":"本机当前无法启动，原因见上方"}">启动值守</button>
          <button class="btn" data-copytool="${esc(id)}" title="手动启动不会使用自动值守与额度设置">复制普通值守命令</button>
        </div>
      </div>`;
  }

  function hirePanel(b,tools){
    const note=hiredNote||b.hired;
    return `<section class="panel staff-hire" id="staffHire" ${hireOpen?"":"hidden"}>
      <h3>邀请员工</h3>
      <div class="sbody">
        <div class="staff-hirefoot"><button class="btn primary" id="staffInvite" title="复制一段邀请指令，发给能读写本机文件的 AI 会话">复制员工邀请</button>
          <span class="hint">推荐用下面的<b>本机常驻值守</b>：它会自动持续接单。复制邀请适合已有会话，但对方必须能<b>常驻轮询</b>才会自动处理；只能被唤醒的成员不会自动接单，需要你在成员卡点「复制唤醒指令」逐次叫醒。</span>
        </div>
        <details class="staff-details" data-dkey="local-tools" ${openDetails.has("local-tools")?"open":""}><summary>本机常驻值守</summary>
        ${b.duty?`<label class="staff-auto"><input type="checkbox" id="autoDuty" ${autoDuty?"checked":""}> 自动值守 · 后台运行，意外退出后自动恢复</label>
        <label class="staff-auto" id="dutyLimitRow" ${autoDuty?"":"hidden"}>每人每天最多 <input type="number" min="1" max="500" id="dailyLimit" value="${dailyLimit}" style="width:72px"> 次调用</label>`:""}
        <p class="hint">${b.duty?"自动值守仅对勾选后新启动的员工生效。工作台服务运行时可自动恢复，失败重试和圆桌讨论都计次，按本机日期重置。额度限制工具调用次数，实际费用由工具决定。":"重启工作台后可设置自动值守。"}普通值守关闭窗口即停止，不限次数。</p>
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
      const duty=b.duty?.[n];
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
        ${duty?`<div class="staff-duty">
          <b>自动值守 · ${esc(duty.state)}</b>
          <div>今日调用 ${duty.used} / ${duty.limit} 次</div>
          <progress value="${duty.used}" max="${duty.limit}"></progress>
          <div class="mact"><button class="btn" data-duty="${esc(n)}">${duty.enabled?"停止值守":"恢复值守"}</button>
          <button class="btn" data-quota="${esc(n)}">调整额度</button></div>
        </div>`:""}
        ${capabilityChip(b,n)?`<div class="mcaps">${capabilityChip(b,n)}</div>`:""}
        <p class="msub" title="${esc(expertise)}">${esc(expertise||"未填写专长")}</p>
        <div class="mact">
          ${b.desks?.[n]?`<button class="btn" data-desk="${esc(n)}" title="在系统文件管理器中打开该员工的工作区">工作区</button>`:""}
          ${pr.on?"":`<button class="btn" data-resume="${esc(n)}" title="复制续岗指令，发给它原来的会话；恢复常驻值守">复制续岗指令</button>`}
          <button class="btn" data-wake="${esc(n)}" title="唤醒只复制指令：请把复制的内容发给该员工所在会话，它会处理一轮（被唤醒式不会自动接单）">复制唤醒指令</button>
          ${n===b.lead?"":`<button class="btn" data-lead="${esc(n)}" title="改派主 AI；待处理的规划、汇总与验收会移交">设为主 AI</button>`}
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
  function replyLabel(t){
    return t.kind==="final"?"总验收结论":t.kind==="plan"?"主 AI 规划":t.kind==="summary"?"主 AI 汇总":t.kind==="review"?"验收意见":
      t.kind==="work"?"交付说明":t.kind==="opinion"?"意见":t.kind==="mention"?"回复":"回复";
  }

  function replyHtml(t){
    const reply=String(t.reply||"");
    if(!reply)return "";
    const dkey="r-"+t.id;
    const label=replyLabel(t);
    // 验收回复默认展开；其余过长折叠，避免一条千字回复把页面撑爆。
    if(t.kind==="review"||reply.length<=REPLY_OPEN_LIMIT){
      return `<div class="staff-replywrap"><div class="staff-replylabel">${esc(label)}</div><blockquote class="staff-reply">${esc(reply)}</blockquote></div>`;
    }
    return `<details class="staff-details" data-dkey="${esc(dkey)}" ${openDetails.has(dkey)?"open":""}>
      <summary>${esc(label)} · ${reply.length} 字</summary>
      <div class="staff-replywrap"><blockquote class="staff-reply">${esc(reply)}</blockquote></div>
    </details>`;
  }

  function chipForStatus(st){
    return ["blocked","decision"].includes(st)?"danger":st==="pending"?"stage":"done";
  }

  function workStatusLabel(t){
    return t.status==="pending"?"待执行":t.status==="blocked"?"受阻":t.status==="decision"?"待你裁决":
      t.status==="accepted"?"已通过":t.status==="stopped"?"已停止":t.status==="returned"?"已退回":
      t.status==="done"?"已交付":t.status||"";
  }

  function assignmentLine(t){
    if(t.kind!=="work")return "";
    const origin=originOf(lastState,t);
    if(!origin)return `<p class="staff-meta staff-assignline">派工 · 直接指派</p>`;
    const via=origin.kind==="summary"?"汇总":"规划";
    const deliverable=deliverableText(t.deliverable);
    const requires=requirementText(t.requires);
    return `<p class="staff-meta staff-assignline">派工 · 由 <b>${esc(origin.actor)}</b> 在${via}中分配${origin.goal?` · 目标「${esc(firstLine(origin.goal,48))}」`:""}${deliverable?` · 交付形式：${esc(deliverable)}`:""}${requires?` · 需要：${esc(requires)}`:""} ${requirementWarning(lastState,t.actor,t.requires)}</p>`;
  }

  function reviewContext(b,t){
    if(t.kind!=="review")return "";
    const work=ticketById(b,t.parent);
    const author=String(t.author||(work&&work.actor)||"");
    const reviewer=String(t.actor||t.reviewer||"");
    if(!author&&!reviewer)return "";
    const self=!!author&&author===reviewer;
    return `<p class="staff-meta staff-reviewline">复核人 · <b>${esc(reviewer)}</b>${author?` · 复核对象 · <b>${esc(author)}</b> 的交付`:""}${self?' <span class="chip danger">作者自验</span>':"（非作者）"}${t.goal?` · 目标「${esc(firstLine(t.goal,48))}」`:""}${t.deliverable?` · 交付形式：${esc(deliverableText(t.deliverable))}`:""}</p>`;
  }

  function reviewerMeta(b,t){
    if(t.kind!=="work")return "";
    const review=latestReview(b,t.id);
    const reviewer=String((review&&review.actor)||t.reviewer||"");
    if(!review&&!reviewer)return "";
    if(review){
      const self=review.actor===t.actor;
      if(review.status==="pending"){
        return `<p class="staff-meta staff-reviewline">复核人 · <b>${esc(review.actor)}</b>${self?' <span class="chip danger">作者自验</span>':"（非作者）"} · 正在验收</p>`;
      }
      if(review.status==="done"){
        return `<p class="staff-meta staff-reviewline">复核人 · <b>${esc(review.actor)}</b>${self?' <span class="chip danger">作者自验</span>':"（非作者）"} · ${esc(verdictLabel(review.verdict))}${t.status==="decision"?" · 待你裁决":""} · ${esc(timeText(review.updated||review.at))}</p>`;
      }
      return `<p class="staff-meta staff-reviewline">复核人 · <b>${esc(review.actor)}</b> · ${esc(status[review.status]||review.status||"已停止")}${review.reason?" · "+esc(review.reason):""}</p>`;
    }
    return t.status==="pending"||t.status==="blocked"
      ?`<p class="staff-meta staff-reviewline">复核人 · <b>${esc(reviewer)}</b>（非作者）· 交付后验收</p>`:"";
  }

  function assignmentsHtml(b,t){
    if(t.kind!=="plan"&&t.kind!=="summary")return "";
    const tickets=Array.isArray(b.tickets)?b.tickets:[];
    const children=tickets.filter(x=>x.kind==="work"&&x.parent===t.id);
    const declared=t.assignments&&typeof t.assignments==="object"?Object.entries(t.assignments):[];
    if(!declared.length&&!children.length){
      if(t.status==="pending")return `<p class="staff-meta staff-assignline">等待主 AI 给出分工${t.kind==="summary"?"与结论":""}。</p>`;
      if(t.kind==="plan")return `<p class="staff-meta staff-assignline">未派工：主 AI 直接作答或转为讨论，本次没有执行工单。</p>`;
      return "";
    }
    if(declared.length){
      return `<div class="staff-assign">
        <div class="staff-assign-title">分工 · 谁做什么 · ${declared.length} 项</div>
        ${declared.map(([who,a])=>{
          const info=a&&typeof a==="object"?a:{job:String(a||""),criteria:[],deliverable:"",requires:[],reviewer:""};
          const job=String(info.job||"");
          const child=children.find(w=>w.actor===who&&w.text===job)||children.find(w=>w.actor===who);
          const criteria=Array.isArray(info.criteria)?info.criteria:[];
          const reviewer=String(info.reviewer||(child&&child.reviewer)||"");
          return `<div class="staff-assign-row" data-assignee="${esc(who)}">
            <b>${esc(who)}</b>
            <span class="staff-assign-job">${esc(job)}</span>
            <span class="staff-assign-tags">
              ${info.deliverable?`<span class="chip ghost">交付 ${esc(deliverableText(info.deliverable))}</span>`:""}
              ${criteria.length?`<span class="chip ghost">${criteria.length} 条验收标准</span>`:""}
              ${Array.isArray(info.requires)&&info.requires.length?`<span class="chip ghost">需要 ${esc(requirementText(info.requires))}</span>`:""}
              ${requirementWarning(b,who,info.requires)}
              ${reviewer?`<span class="chip ghost">复核 ${esc(reviewer)}</span>`:""}
            </span>
            ${child?`<button class="btn" data-find="${esc(child.id)}">查看执行</button>`:""}
          </div>`;
        }).join("")}
      </div>`;
    }
    return `<div class="staff-assign">
      <div class="staff-assign-title">分工 · 谁做什么 · ${children.length} 项</div>
      ${children.map(w=>{
        const rv=latestReview(b,w.id);
        return `<div class="staff-assign-row" data-assignee="${esc(w.actor)}">
          <b>${esc(w.actor)}</b>
          <span class="staff-assign-job">${esc(w.text)}</span>
          <span class="staff-assign-tags">
            <span class="chip ${chipForStatus(w.status)}">${esc(workStatusLabel(w))}${w.attempt>1?` · 第 ${w.attempt} 次`:""}</span>
            ${Array.isArray(w.criteria)&&w.criteria.length?`<span class="chip ghost">${w.criteria.length} 条验收标准</span>`:""}
            ${requirementWarning(b,w.actor,w.requires)}
            ${rv?`<span class="chip ghost">${rv.status==="pending"?"验收人 "+esc(rv.actor):rv.status==="done"?esc(verdictLabel(rv.verdict))+" · "+esc(rv.actor):""}</span>`:""}
          </span>
          <button class="btn" data-find="${esc(w.id)}">查看执行</button>
        </div>`;
      }).join("")}
    </div>`;
  }

  function criteriaHtml(t){
    const criteria=Array.isArray(t.criteria)?t.criteria:[];
    if(!criteria.length)return "";
    const proof=Array.isArray(t.proof)?t.proof:[];
    const showProof=t.kind==="review"||proof.length;
    return `<div class="staff-criteria">
      <div class="staff-criteria-title">${showProof?"验收标准与证据":"验收标准"} · ${criteria.length} 条</div>
      ${criteria.map((c,i)=>`<div class="staff-criteria-row"><span class="staff-criteria-no">${i+1}.</span><span>${esc(c)}${proof[i]?`<span class="staff-proof">证据：${esc(proof[i])}</span>`:""}</span></div>`).join("")}
    </div>`;
  }

  function filesHtml(t,downloadId){
    const entries=Object.entries(t.artifacts||{});
    if(!entries.length)return "";
    const id=downloadId||t.id;
    return `<div class="staff-files">
      <div class="staff-files-title">${t.kind==="review"?"待复核交付文件":"交付文件"} · ${entries.length} 个</div>
      ${entries.map(([name,r])=>{
        const info=r&&typeof r==="object"?r:{};
        const ok=info.ok!==false;
        return `<div class="staff-file-row">
          <div class="staff-file-name"><b>${esc(name)}</b><span class="sub">${esc(sizeText(info.size))}${info.sha256?` · sha256 ${esc(String(info.sha256).slice(0,12))}…`:""}${info.detail?" · "+esc(info.detail):""}${ok?"":" · 检查未通过"}</span></div>
          <div class="staff-file-act">
            <button class="btn" data-download="${esc(id)}" data-file="${esc(name)}" title="下载 ${esc(name)}">下载 ${esc(shortName(name))}</button>
            <button class="btn" data-copyresult="${esc(resultRelPath("",id,name))}">复制路径</button>
          </div>
        </div>`;
      }).join("")}
    </div>`;
  }

  function ticketHtml(t){
    const ty=(t.repairOf?"修复副本 · ":t.verifyOf?"独立验证 · ":t.proactive?"主动巡检 · ":"")+(types[t.kind]||t.kind||"待办");
    const load=lastState?.workload?.[t.actor];
    const position=load?.queue.indexOf(t.id)??-1;
    const st=load?.current===t.id?"处理中":position>=0?"排队第 "+(position+1)+" 位":status[t.status]||t.status||"";
    const chip=chipForStatus(t.status);
    const attempt=Number(t.attempt)||1;
    const verdict=t.kind==="review"&&t.verdict?verdictLabel(t.verdict):"";
    const delivery=t.kind==="review"&&t.delivery?String(t.delivery):"";
    return `<article class="rt-event staff-item" data-tid="${esc(t.id)}" data-kind="${esc(t.kind||"")}">
      <div class="staff-itemhead">
        <span class="chip ${chip}">${esc(ty)}</span>
        <span class="chip ghost">${esc(st)}</span>
        <b>${esc(t.actor)}</b>
        ${t.kind==="work"||t.kind==="review"?`<span class="staff-attempt">第 ${attempt}/3 次</span>`:""}
        ${t.kind==="work"&&t.status==="accepted"?`<span class="chip done">已进正式成果</span>`:""}
        <time>${esc(timeText(t.updated||t.at))}</time>
      </div>
      ${assignmentLine(t)}
      ${reviewContext(lastState,t)}
      <p class="staff-text">${esc(t.text)}</p>
      ${t.handoff?`<p class="staff-meta">接手自 ${esc(t.handoff)}</p>`:""}
      ${t.sources?.length?`<p class="staff-meta">原始资料 · ${esc(t.sources.join("、"))}</p>`:""}
      ${assignmentsHtml(lastState,t)}
      ${delivery?`<div class="staff-replywrap"><div class="staff-replylabel">作者交付说明</div><blockquote class="staff-reply">${esc(delivery)}</blockquote></div>`:""}
      ${replyHtml(t)}
      ${criteriaHtml(t)}
      ${filesHtml(t,t.kind==="review"?(t.parent||t.id):t.id)}
      ${t.reason?`<p class="staff-meta">${t.kind==="work"?"受阻或退回原因":"转交理由"} · ${esc(t.reason)}</p>`:""}
      ${t.decision?`<p class="staff-meta">${t.kind==="work"&&t.status==="accepted"?"采纳理由":"裁决"} · ${esc(t.decision)}</p>`:""}
      ${t.kind==="work"?reviewerMeta(lastState,t):""}
      ${verdict?`<p class="staff-meta">验收结论 · ${esc(verdict)}</p>`:""}
      <div class="staff-itemact">
        ${t.kind==="work"&&t.status==="accepted"?`<button class="btn" data-openresults>查看正式成果</button>`:""}
        ${t.status==="pending"?`<button class="btn" data-wake="${esc(t.actor)}|${esc(t.id)}" title="复制唤醒指令，发给该员工所在会话">复制唤醒指令</button><button class="btn" data-cancel="${esc(t.id)}">终止本组</button>`:""}
        ${((position>=0||t.status==="blocked")&&t.kind==="work"&&!lastState.paused)?Object.entries(lastState.workload)
          .filter(([n,x])=>n!==lastState.lead&&n!==t.actor&&x.state==="idle")
          .map(([n])=>`<button class="btn" data-transfer="${esc(t.id)}" data-to="${esc(n)}" title="把这项工单转给空闲员工；值守失联导致的受阻单改派后立即有人接手">转交给 ${esc(n)}</button>`).join(""):""}
        ${t.kind==="work"&&t.status==="accepted"&&t.proactive&&!t.verifyOf&&!t.repairOf&&!t.finding?`<button class="btn" data-record-finding="${esc(t.id)}">登记巡检问题</button>`:""}
      ${retryHtml(t)}
        ${t.status==="decision"?`<button class="btn primary" data-accept="${esc(t.id)}">采纳并归档</button><button class="btn" data-end="${esc(t.id)}">不采纳 · 终止</button>`:""}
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
    const waiting=opinions.filter(t=>t.status==="pending").map(t=>t.actor);
    // 意见和汇总都可能是等待中的待办；只按 opinion 算会让“意见已收齐、汇总
    // 挂在主 AI 手里”的讨论失去终止入口。
    const pending=[...opinions,...(summary?[summary]:[])].filter(t=>t.status==="pending");
    const time=Math.max(...list.map(t=>stamp(t.updated||t.at)));
    const rows=opinions.map(t=>{
      const pr=presenceInfo(t.actor);
      const isDone=t.status==="done";
      const chipText=isDone?"已回复":t.status==="pending"?"等待回复":(status[t.status]||"未回复");
      return `<div class="dreply ${isDone?"":"pending"}" data-opinion="${esc(t.id)}" data-actor="${esc(t.actor)}">
        <div class="dwho">
          <span class="mdot ${pr.on?"on":""}"></span><b>${esc(t.actor)}</b>
          ${t.actor===lastState?.lead?'<span class="chip ghost">主 AI</span>':""}
          <span class="chip ${isDone?"done":t.status==="pending"?"stage":"ghost"}">${esc(chipText)}</span>
          ${retryHtml(t)}
          ${t.status==="pending"?`<button class="btn" data-wake="${esc(t.actor)}|${esc(t.id)}" title="复制唤醒指令，发给该员工所在会话">复制唤醒指令</button>`:""}
        </div>
        ${isDone?`<p>${esc(t.reply||"（空回复）")}</p>`:`<p class="sub">${t.status==="pending"?"还没有回复。":esc(status[t.status]||t.status||"未回复")}${t.reason?" · "+esc(t.reason):""}</p>`}
      </div>`;
    }).join("");
    const sumBlock=`<div class="dsum">
      <div class="dwho"><span class="chip stage">汇总</span>${summary&&summary.actor?`<b>${esc(summary.actor)}</b>`:""}${summary?`<span class="chip ${summary.status==="done"?"done":summary.status==="pending"?"stage":"ghost"}">${esc(summary.status==="done"?"已汇总":summary.status==="pending"?"待汇总":status[summary.status]||summary.status)}</span>`:""}</div>
      ${summary
        ?(summary.status==="done"?`<p>${esc(summary.reply||summary.text||"（空汇总）")}</p>`
          :summary.status==="stopped"?'<p class="sub">讨论已停止，没有汇总。</p>'
          :'<p class="sub">等待主 AI 汇总。</p>')
        :'<p class="sub">全员回复后由主 AI 汇总。</p>'}
    </div>`;
    const progress=`已回复 ${done}/${opinions.length}`+(waiting.length?` · 等待 ${waiting.map(esc).join("、")}`:"")+
      (summary?(summary.status==="done"?" · 已汇总":summary.status==="pending"?" · 待汇总":""):"");
    return `<article class="rt-event discussion" data-gid="${esc(gid)}">
      <div class="dhead">
        <span class="chip stage">讨论</span>
        <span class="staff-attempt">${esc(progress)}</span>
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

  /* 协作进度：把“谁做什么、讨论谁回了、谁在复核”从工单里提炼到页面顶部。
     只用 state 里已有的字段（以及 team-engine 已确认的 assignments/reviewer 等），
     缺字段时按 parent 回退；没有对应工单就不显示这一栏，不写死文案。 */
  function overviewHtml(b){
    const tickets=Array.isArray(b.tickets)?b.tickets:[];
    const works=tickets.filter(t=>t.kind==="work");
    const active=works.filter(t=>["pending","blocked","decision"].includes(t.status))
      .sort((a,c)=>stamp(c.updated||c.at)-stamp(a.updated||a.at));
    const accepted=works.filter(t=>t.status==="accepted")
      .sort((a,c)=>stamp(c.updated||c.at)-stamp(a.updated||a.at));
    const groups=discussionGroups(b);
    const reviews=tickets.filter(t=>t.kind==="review");
    const pendingReviews=reviews.filter(t=>t.status==="pending")
      .sort((a,c)=>stamp(c.updated||c.at)-stamp(a.updated||a.at));
    if(!works.length&&!groups.length&&!reviews.length)return "";
    const workRows=active.slice(0,4).map(w=>{
      const rv=latestReview(b,w.id);
      const reviewer=rv?`${rv.status==="pending"?"验收人 "+esc(rv.actor):rv.status==="done"?esc(verdictLabel(rv.verdict))+" · "+esc(rv.actor):""}`
        :(w.reviewer?`复核人 ${esc(w.reviewer)}`:"");
      return `<button class="staff-ovrow" data-find="${esc(w.id)}">
        <span class="chip ${chipForStatus(w.status)}">${esc(workStatusLabel(w))}</span>
        <b>${esc(w.actor)}</b>
        <span class="staff-ovtext">${esc(firstLine(w.text,48))}</span>
        ${reviewer?`<span class="staff-ovwho">${reviewer}</span>`:""}
      </button>`;
    }).join("");
    const workEmpty=!workRows
      ?`<p class="sub">${works.length?"当前没有进行中的分工；已通过的成果见正式成果。":"还没有分工：给主 AI 发目标，它会拆成谁做什么，并写清验收标准。"}</p>`
      :"";
    const workMore=active.length>4?`<p class="sub">另有 ${active.length-4} 项进行中的分工，见下方团队动态。</p>`:"";
    const workFoot=accepted.length?`<button class="staff-ovlink" data-openresults>已通过 ${accepted.length} 项 · 查看正式成果</button>`:"";
    const discRows=groups.slice(0,3).map(g=>{
      const wait=g.waiting.length?`等待 ${g.waiting.map(esc).join("、")}`:"";
      const sum=g.summary
        ?(g.summary.status==="done"?`已汇总 · ${esc(g.summary.actor)}`:g.summary.status==="pending"?`待汇总 · ${esc(g.summary.actor)}`:"汇总已停止")
        :(g.waiting.length?"待全员回复":"待汇总");
      const chip=!g.waiting.length&&g.opinions.length?"done":"stage";
      return `<button class="staff-ovrow" data-find="${esc(g.gid)}">
        <span class="chip ${chip}">${esc(!g.waiting.length&&g.opinions.length?"已收齐":"讨论中")}</span>
        <span class="staff-ovtext">${esc(firstLine(g.issue,44))}</span>
        <span class="staff-ovwho">已回复 ${g.done}/${g.opinions.length}${wait?" · "+wait:""} · ${sum}</span>
      </button>`;
    }).join("");
    const reviewRows=[];
    pendingReviews.slice(0,3).forEach(r=>{
      const w=ticketById(b,r.parent);
      const author=String(r.author||(w&&w.actor)||"");
      const self=!!author&&author===r.actor;
      reviewRows.push(`<button class="staff-ovrow" data-find="${esc(r.id)}">
        <span class="chip stage">待验收</span><b>${esc(r.actor)}</b>
        <span class="staff-ovtext">${author?esc(firstLine(author+" 的交付",36)):"验收中"}${self?' <span class="chip danger">作者自验</span>':""}</span>
        <span class="staff-ovwho">${esc(timeText(r.updated||r.at))}</span>
      </button>`);
    });
    active.filter(w=>w.status==="decision").slice(0,3).forEach(w=>{
      reviewRows.push(`<button class="staff-ovrow" data-find="${esc(w.id)}">
        <span class="chip danger">等你裁决</span><b>${esc(w.actor)}</b>
        <span class="staff-ovtext">${esc(firstLine(w.text,40))}</span>
        <span class="staff-ovwho">${esc(w.reason?firstLine(w.reason,26):"采纳后进正式成果")}</span>
      </button>`);
    });
    accepted.slice(0,2).forEach(w=>{
      const rv=latestReview(b,w.id);
      const who=rv?String(rv.actor||""):String(w.reviewer||"");
      reviewRows.push(`<button class="staff-ovrow" data-find="${esc(w.id)}">
        <span class="chip done">已通过</span><b>${esc(w.actor)}</b>
        <span class="staff-ovtext">${esc(firstLine(w.text,34))}</span>
        <span class="staff-ovwho">${who?esc(who)+" 验收":"验收人未记录"} · ${esc(timeText(w.updated||w.at))}</span>
      </button>`);
    });
    const reviewHtml=reviewRows.slice(0,5).join("")||`<p class="sub">${reviews.length?"当前没有待验收或待裁决的交付。":"还没有复核：员工交付后由主 AI 独立验收（作者不能验收自己的成果），通过后进入正式成果。"}</p>`;
    return `<section class="panel staff-overview" id="staffOverview">
      <h3>协作进度 <span class="staff-ovhint">谁做什么 · 谁回了 · 谁在复核</span></h3>
      <div class="sbody staff-ovgrid">
        <div class="staff-ovcol">
          <div class="staff-ovtitle">分工 <span>谁做什么</span></div>
          ${workRows||workEmpty}${workMore}${workFoot}
        </div>
        <div class="staff-ovcol">
          <div class="staff-ovtitle">讨论 <span>谁回了、还差谁</span></div>
          ${discRows||'<p class="sub">还没有讨论：用 <code>/讨论 议题</code> 召集全员，或由主 AI 发起；各成员独立回复，主 AI 汇总。</p>'}
        </div>
        <div class="staff-ovcol">
          <div class="staff-ovtitle">复核 <span>谁在验收</span></div>
          ${reviewHtml}
        </div>
      </div>
    </section>`;
  }

  /* 正式成果弹层：有成果列清单（作者/时间/验收人/文件/大小/下载/复制路径/打开），
     没成果给空态与下一步入口。任何情况下点击「正式成果」都会打开这个弹层，
     不再直接弹系统文件夹或静默创建空目录。 */
  function resultsDialogHtml(b){
    const all=resultList(b);
    const tickets=Array.isArray(b.tickets)?b.tickets:[];
    const works=tickets.filter(t=>t.kind==="work");
    const decisions=works.filter(t=>t.status==="decision");
    const pendingWorks=works.filter(t=>["pending","blocked"].includes(t.status));
    const pendingReviews=tickets.filter(t=>t.kind==="review"&&t.status==="pending");
    const archived=all.some(r=>r.archived||r.release);
    const emptyHtmlBlock=`<div class="staff-result-empty">
      <b>还没有正式成果</b>
      <p>主 AI 验收通过（或你人工采纳）的交付会出现在这里：文件成果归档到 <code>.task-center/employees/results/</code>，可下载、复制路径；纯文本成果也会列在这里，可直接复制正文。</p>
      <p class="sub">${decisions.length?`有 ${decisions.length} 项成果等你裁决：采纳后会进入正式成果。`:""}${pendingReviews.length?` 有 ${pendingReviews.length} 项交付正在等主 AI 验收。`:""}${pendingWorks.length?` 有 ${pendingWorks.length} 项工作还在执行或排队。`:""}${!decisions.length&&!pendingReviews.length&&!pendingWorks.length?"当前没有待验收或待裁决的交付。给主 AI 发送目标，员工交付、主 AI 验收通过后就会出现在这里。":""}</p>
      <div class="staff-itemact">
        ${decisions.length?`<button class="btn primary" data-results-jump="${esc(decisions[0].id)}">查看等你的裁决 · ${decisions.length}</button>`:""}
        ${pendingReviews.length||pendingWorks.length?`<button class="btn" data-results-jump="${esc((pendingReviews[0]||pendingWorks[0]).id)}">查看进行中的工作 · ${pendingReviews.length+pendingWorks.length}</button>`:""}
      </div>
    </div>`;
    const cards=all.map(r=>{
      const showFiles=!!(r.canDownload&&r.files.length);
      const files=showFiles?`<div class="staff-result-files">
        ${r.files.map(f=>`<div class="staff-result-file">
          <div class="staff-result-fname"><b>${esc(f.name)}</b><span class="sub">${esc(sizeText(f.size))}${f.sha256?` · sha256 ${esc(f.sha256.slice(0,12))}…`:""}${f.detail?" · "+esc(f.detail):""}${f.ok?"":" · 检查未通过"}</span></div>
          <code class="staff-result-fpath">${esc(f.path)}</code>
          <div class="staff-result-fact">
            <button class="btn" data-download="${esc(r.id)}" data-file="${esc(f.name)}" title="下载 ${esc(f.name)}">下载 ${esc(shortName(f.name))}</button>
            <button class="btn" data-copyresult="${esc(f.path)}">复制路径</button>
          </div>
        </div>`).join("")}
      </div>`:"";
      const showProof=Array.isArray(r.proof)&&r.proof.length&&(r.delivery==="branch"||!r.text);
      const proofBlock=showProof
        ?`<div class="staff-replywrap"><div class="staff-replylabel">${r.delivery==="branch"?"分支与验证证据":"验收证据"}</div><blockquote class="staff-reply">${r.proof.map((x,i)=>`${i+1}. ${esc(x)}`).join("\n")}</blockquote></div>`:"";
      const textBlock=r.text?`<div class="staff-replywrap"><div class="staff-replylabel">${r.delivery==="text"?"文本成果 · 作者交付说明":(showFiles?"作者交付说明":(r.delivery==="branch"?"分支交付说明":"文本成果 · 作者交付说明"))}</div><blockquote class="staff-reply">${esc(r.text)}</blockquote></div>`:"";
      const decisionBlock=r.decision?`<p class="staff-result-decision"><span class="staff-result-label">${r.byUser?"采纳理由":"验收意见"}</span>${esc(r.decision)}</p>`:"";
      const reviewBlock=r.reviewText&&r.reviewText!==r.decision?`<p class="staff-result-decision"><span class="staff-result-label">复核意见</span>${esc(r.reviewText)}</p>`:"";
      const archiveBlock=r.archived
        ?`<span class="staff-result-archive">归档目录 · <code>.task-center/employees/${esc(r.dir)}/</code></span>`
        :(r.release?`<span class="staff-result-archive">未归档</span>`:(r.files.length?`<span class="staff-result-archive">未归档 · 仍在待验收区 output/${esc(r.id)}/</span>`:""));
      const noBody=!showFiles&&!r.text&&!proofBlock&&!r.decision&&!reviewBlock
        ?`<p class="sub">这项成果没有附带文件、交付说明或验收意见；可查看团队动态里的工单记录。</p>`:"";
      return `<article class="staff-result-card" data-result="${esc(r.id)}">
        <div class="staff-result-head">
          <span class="chip done">${esc(r.kindLabel)}</span>
          <b class="staff-result-title" title="${esc(r.ticket?r.ticket.text:r.title)}">${esc(r.title)}</b>
          <time>${esc(timeText(r.at))||"时间未知"}</time>
        </div>
        <div class="staff-result-meta">
          <span>作者 · <b>${esc(r.author)}</b></span>
          <span>${esc(r.reviewerText)}</span>
          ${r.proactive?`<span class="chip ghost">主动巡检</span>`:""}
          ${archiveBlock}
        </div>
        ${r.goal&&r.goal!==(r.ticket&&r.ticket.text)?`<p class="staff-meta">目标 · ${esc(r.goal)}</p>`:""}
        ${files}${textBlock}${proofBlock}${decisionBlock}${reviewBlock}${noBody}
        <div class="staff-itemact">
          ${r.archived?`<button class="btn" data-openresult-release="${esc(r.release)}" title="在系统文件管理器中打开这项成果的归档目录">打开成果文件夹</button>`:""}
          ${r.archived?`<button class="btn" data-copyresult="${esc(`.task-center/employees/${r.dir}/`)}">复制归档目录</button>`:(showFiles?`<button class="btn" data-copyresult="${esc(`.task-center/employees/output/${r.id}/`)}">复制目录</button>`:"")}
        </div>
      </article>`;
    }).join("");
    return `<header><b>正式成果${all.length?` · ${all.length} 项`:" · 0 项"}</b><button class="btn" data-results-close>Esc</button></header>
      <div class="body staff-results-body">
        <div class="formerr" id="resultsErr"></div>
        ${all.length?`<div class="staff-results-hint">
            <span>验收通过的交付都会列在这里。${archived?"文件已归档，下载时会重新核对 SHA-256；":"当前还没有已归档的文件成果。"}纯文本成果可直接复制正文。</span>
            ${archived?`<button class="btn" id="resultsOpenFolder" title="在系统文件管理器中打开 results 目录">打开成果文件夹</button>`:""}
          </div>
          <p class="sub">归档位置 · <code>.task-center/employees/results/</code>${archived?"":"（本页成果尚未生成归档目录）"}</p>
          <div class="staff-result-list">${cards}</div>`:emptyHtmlBlock}
      </div>`;
  }

  function inboxHtml(b,tickets){
    const all=resultList(b);
    const ready=all.slice(0,3);
    const needs=tickets.filter(t=>["blocked","decision"].includes(t.status)&&!(t.goalFlow&&t.timeout&&!t.recoveries));
    if(!ready.length&&!needs.length)return "";
    return `<section class="panel staff-results">
      ${needs.length?`<h3>等你处理 · ${needs.length}</h3><div class="sbody">${needs.map(t=>
        `<p class="staff-needrow"><button class="btn" data-find="${esc(t.id)}">${esc(t.actor)} · ${esc(status[t.status])}</button> <span>${esc((t.reason||t.text||"").slice(0,100))}</span></p>`
      ).join("")}</div>`:""}
      ${ready.length?`<h3>最近验收 · 共 ${all.length} 项已通过 <button class="btn staff-inlinebtn" data-openresults>查看全部正式成果</button></h3><div class="sbody">${ready.map(r=>{
        return `<div class="staff-inboxrow">
          <span class="staff-inboxmeta">${ticketById(b,r.id)?.repairOf?"修复 · ":ticketById(b,r.id)?.verifyOf?"验证 · ":r.proactive?"巡检 · ":""}<b>${esc(r.author)}</b> · ${esc(r.title)} · ${esc(timeText(r.at))}</span>
          <span class="staff-inboxact">${r.canDownload?r.files.map(f=>`<button class="btn" title="${esc(f.name)}" data-download="${esc(r.id)}" data-file="${esc(f.name)}">下载 ${esc(shortName(f.name))}</button>`).join(""):`<button class="btn" data-openresults>查看成果</button>`}</span>
        </div>`;
      }).join("")}</div>`:""}
    </section>`;
  }

  function chosenGoal(b){
    return b.goals?.find(g=>g.id===selectedGoal)||b.goals?.[0];
  }

  function teamBrief(b){
    if(!Array.isArray(b.findings)||!b.tickets.length)return "";
    const today=new Date().toLocaleDateString("sv-SE");
    const completed=b.tickets.filter(t=>t.kind==="final"&&t.verdict==="pass"&&t.updated?.startsWith(today));
    const scans=b.tickets.filter(t=>t.kind==="work"&&t.proactive&&t.status==="accepted"&&t.updated?.startsWith(today));
    const needs=b.tickets.filter(t=>["blocked","decision"].includes(t.status)&&!(t.timeout&&t.goalFlow&&!t.recoveries));
    const findings=b.findings;
    const canVerify=b.proactiveEnabled!==false&&b.followups;
    const row=f=>{
      const waiting=f.status==="待安排";
      const fixed=f.status==="修复已交付"?ticketById(b,f.current):null;
      const finished=["已证实","证据不足","未复现","已停止","修复已交付"].includes(f.status);
      const next=waiting?(!canVerify?"尚未开启独立验证":b.paused?"团队已暂停":b.lastVerification===today?"今日已派发，等待下一天":"等待主 AI 和巡检人以外的验证员工空闲"):
        finished?f.conclusion:f.actor+" · "+(f.conclusion||f.status);
      return `<article class="finding-row">
        <div><span class="chip ${f.status==="已证实"?"danger":"stage"}">${esc(f.status)}</span> <b>${esc(f.issue)}</b></div>
        <p class="sub">${esc(firstLine(f.goal,92))} · ${esc(f.inspector)} 巡检${f.verifier?" · "+esc(f.verifier)+(f.verifier===f.author?"（原作者）":"")+" 验证":""}</p>
        <p>${esc(firstLine(next||"请查看验证记录",180))}</p>
        ${fixed?.release?`<div class="goal-actions"><button class="btn primary" data-openresult-release="${esc(fixed.release)}">打开修复副本</button>
          <button class="btn" data-repair-tree="${esc(fixed.id)}" ${preparingTrees.has(fixed.id)?"disabled":""}>${preparingTrees.has(fixed.id)?"正在准备工作区…":"选择 Git 仓库并暂存"}</button></div>
          <p class="sub">${esc(fixed.actor)} 已交付。请选择可信仓库，文件路径与原件须一致。仅在独立分支暂存，不改主分支。</p>
          ${treeNotes.has(fixed.id)?`<p class="staff-text">${esc(treeNotes.get(fixed.id))}</p>`:""}`:""}
        <details data-dkey="finding-${esc(f.id)}" ${openDetails.has("finding-"+f.id)?"open":""}><summary>证据与验证计划</summary>
          <p><b>证据</b>　${esc(f.evidence)}</p><p><b>计划</b>　${esc(f.plan)}</p>
          <button class="btn" data-find="${esc(f.source)}">原成果</button>
          <button class="btn" data-find="${esc(f.id)}">巡检报告</button>
          ${waiting?"":`<button class="btn" data-find="${esc(f.verification||f.current)}">验证记录</button>`}
          ${f.repair?`<button class="btn" data-find="${esc(f.current)}">修复记录</button>`:""}
        </details>
        ${finished||waiting?`<div class="goal-actions"><button class="btn" data-draft-finding="${esc(f.id)}">拟定后续目标</button><button class="btn" data-archive-finding="${esc(f.id)}">归档问题</button></div>`:""}
      </article>`;
    };
    return `<section class="panel team-brief">
      <div class="goal-toolbar"><b>团队简报</b><span class="sub">今日交付 ${completed.length} · 巡检、验证及修复 ${scans.length} · 待处理 ${needs.length} · 跟进问题 ${findings.length}</span></div>
      ${findings.slice(0,2).map(row).join("")}
      ${findings.length>2?`<details data-dkey="more-findings" ${openDetails.has("more-findings")?"open":""}><summary>其余 ${findings.length-2} 项</summary>${findings.slice(2).map(row).join("")}</details>`:""}
    </section>`;
  }

  function goalPanel(b){
    if(!b.goals?.length)return "";
    const g=chosenGoal(b);
    const rows=g.ids.map(id=>ticketById(b,id)).filter(Boolean);
    const latest=ticketById(b,g.final);
    const waiting=g.active.map(id=>ticketById(b,id));
    const stuck=waiting.find(x=>x.status==="decision"||x.status==="blocked");
    const done=g.stage==="已交付";
    const canAdopt=!g.auto&&rows[0].managed&&!["已答复","已停止","部分停止"].includes(g.stage);
    const line=t=>{
      const who=esc(t.actor);
      const kind=esc(types[t.kind]||t.kind);
      const brief=t.reason||t.reply||t.feedback||t.text;
      const verdict={pass:"通过",change:"退回修改",escalate:"升级处理"}[t.verdict];
      const outcome=t.status==="done"&&verdict?verdict:status[t.status]||t.status;
      return `<button class="goal-step" data-find="${esc(t.id)}"><time>${esc(timeText(t.updated||t.at))}</time>
        <span><strong>${who} · ${kind}${t.attempt>1?" · 第 "+t.attempt+" 次":""}</strong> · ${esc(outcome)}<br>${esc(firstLine(brief,115))}</span></button>`;
    };
    const progress=waiting.map(t=>{
      const load=b.workload?.[t.actor];
      const state=t.status!=="pending"?status[t.status]:b.paused?"已暂停":load?.current===t.id?"处理中":
        b.residents?.includes(t.actor)?"排队中":"等待上线";
      return `<button class="goal-owner" data-find="${esc(t.id)}">${esc(t.actor)} · ${esc(types[t.kind])} · ${esc(state)}</button>`;
    }).join("");
    const revision=waiting.find(t=>t.feedback);
    const next=stuck?stuck.reason:revision?"整改要求 · "+revision.feedback:done?latest.reply:g.stage==="分项通过"?"各分项已验收，尚未进行整体验收。":
      g.stage==="总验收"?"下一步由主 AI 对照原始目标，检查所有分项能否配合使用。":
      g.stage==="规划"?"等待主 AI 明确验收标准并安排执行，必要时先组织讨论。":
      g.stage==="讨论"?"正在收集独立意见，汇总后由主 AI 决定下一步。":
      g.stage==="复核"?"由非作者检查交付文件和逐项证据。":g.summary;
    return `<section class="panel goal-panel">
      <div class="goal-toolbar"><b>目标进展</b>
        <select id="goalPicker" aria-label="切换目标">${b.goals.map((x,i)=>`<option value="${esc(x.id)}" ${x.id===g.id?"selected":""}>${b.goals.length-i} · ${esc(x.stage)} · ${esc(firstLine(x.title,42))}</option>`).join("")}</select>
      </div>
      <h2>${esc(firstLine(g.title,160))}</h2>
      <div class="goal-strip"><span class="chip ${stuck?"danger":done?"done":"stage"}">${esc(g.stage)}</span>
        ${g.total?`<progress max="${g.total}" value="${g.passed}"></progress><span>${g.passed} / ${g.total} 分项通过</span>`:""}
        <span>${g.auto?"自动推进":"历史目标"}</span></div>
      ${rows.filter(t=>t.kind==="final"&&t.pythonCheck).map(t=>{
        const result=t.pythonCheck.ok?"通过":t.verdict==="change"?"未通过，已退回":"未通过";
        return `<p class="${t.pythonCheck.ok||t!==latest?"sub":"staff-warn"}"><b>Python 联合测试 · 第 ${esc(t.attempt)} 轮 · ${result}</b>　${esc(t.pythonCheck.summary)}</p>`;
      }).join("")}
      ${next?`<p class="goal-summary">${esc(String(next).slice(0,460))}</p>`:""}
      ${stuck?.timeout&&g.auto&&!stuck.recoveries?'<p class="sub">原员工重新上线且空闲后可自动续办一次，未转交的执行任务也会寻找合适的替补。</p>':""}
      ${done?`<p><b>使用方法</b>　${esc(latest.usage)}</p><p class="sub"><b>限制与未验证项</b>　${esc(latest.limits)}</p>`:""}
      <div class="goal-actions">${progress}
        ${canAdopt?`<button class="btn" data-adopt-goal="${g.id}">启用自动推进</button>`:""}
        ${done||(!g.auto&&g.stage==="分项通过")?`<button class="btn primary" data-goal-zip="${g.id}">${done?"下载本目标交付包":"仅下载已验收分项"}</button>`:""}
      </div>
      <details data-dkey="goal-${g.id}" ${openDetails.has("goal-"+g.id)?"open":""}><summary>查看完整过程 · ${rows.length} 条记录</summary>
        ${done?`<div class="goal-evidence"><b>总验收依据</b>${latest.parts.map((id,i)=>`<p><b>${esc(ticketById(b,id)?.actor)} · ${esc(firstLine(ticketById(b,id)?.text,54))}</b><br>${esc(latest.proof[i])}</p>`).join("")}</div>`:""}
        ${rows.map(line).join("")}
      </details>
    </section>`;
  }

  function mainHtml(b){
    const people=b.people||{};
    const names=Object.keys(people);
    const presence=b.presence||{};
    const tickets=Array.isArray(b.tickets)?b.tickets:[];
    const events=Array.isArray(b.events)?b.events:[];
    const tools=Array.isArray(b.tools)?b.tools:[];
    planTexts=tickets.filter(t=>t.kind==="plan"&&t.text).map(t=>String(t.text));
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
    const goal=chosenGoal(b);
    const scope=focusGoal&&goal?new Set(goal.ids):null;
    const results=resultList(b);
    const pkg=(b.package&&typeof b.package==="object")?b.package:{ready:false};
    const options=(typeof openTasks==="function"?openTasks(p):[]).map(t=>
      `<option value="${esc(t.id)}">${esc(t.title)}</option>`).join("");
    return `<section class="panel staff-top">
      <div class="staff-topmain">
        <span class="chip ${b.paused?"danger":"stage"}">${b.paused?"已暂停":personal?"独立团队":"项目团队"}</span>
        <span class="staff-count">${names.length} 人 · 常驻 ${online}${capacity||" · 待处理 "+todo}</span>
        <span class="staff-count">主 AI · ${lead?esc(lead):"待定"}</span>
      </div>
      <div class="staff-topact">
        ${results.length?`<button class="btn" id="openPackage" title="${pkg.ready?(pkg.stale?"有新验收的成果未纳入，重新整理会更新交付包":"最终交付包：一个文件夹装全部已验收成果，可打包下载或复制链接"):"把全部已验收成果整理成一个文件夹（README + 清单 + 文件）"}">${pkg.ready?"团队总包":"汇编全队成果"}${pkg.ready&&pkg.stale?' <span class="staff-badge has">!</span>':""}</button>`:""}
        <button class="btn" id="openResults" title="查看验收通过的正式成果（文本与文件）">正式成果 <span class="staff-badge ${results.length?"has":""}">${results.length}</span></button>
        <button class="btn primary" id="staffHireBtn" aria-expanded="${hireOpen?"true":"false"}">${hireOpen?"收起邀请":"邀请员工"}</button>
      </div>
    </section>
    ${b.warning?`<p class="staff-warn">同步异常 · ${esc(b.warning)}</p>`:""}
    ${lead&&!b.residents?.includes(lead)?'<p class="staff-note">主 AI 尚未验证常驻，目标可能等待处理。请把成员卡的续岗指令发回原会话。</p>':""}
    ${hirePanel(b,tools)}
    ${teamBrief(b)}
    ${goalPanel(b)}
    <section class="panel staff-compose">
      <div class="field staff-taskfield" ${personal?'style="display:none"':""}>
        <label for="staffTask">关联任务</label>
        <select id="staffTask"><option value="">项目级讨论</option>${options}</select>
      </div>
      <div class="field">
        <label for="staffText">交代目标</label>
        <div class="staff-inputwrap">
          <textarea id="staffText" rows="3" placeholder="写下目标与验收要求，团队将拆解、执行、复核并总验收。也可用 @员工 提问或 /讨论 召集全员"></textarea>
          <div class="staff-suggest" id="staffSuggest" hidden></div>
        </div>
      </div>
      <div class="staff-itemact">
        <input type="file" hidden multiple id="teamFiles">
        <button class="btn" id="pickInputs">附上资料</button>
        <span class="sub" id="inputNames"></span>
        <button class="btn" id="clearInputs" hidden>清空</button>
      </div>
      ${b.pythonChecks?`<label class="staff-auto"><input type="checkbox" id="testPython" ${testPython?"checked":""}> 总验收前运行 Python 联合测试</label>
      <p class="sub" id="pythonScope" ${testPython?"":"hidden"}>仅本次目标。支持多个纯函数模块和多个 test_*.py 断言脚本，合计最多 12 个文件，限制语法和资源。请仅用于可信任务。失败会阻止交付。</p>`:""}
      <p class="sub">分项由其他成员复核，主 AI 总验收后生成独立交付包。可附 UTF-8 文本、代码、CSV 等，共 120 KB。资料将交给团队使用的模型，请先移除敏感信息。</p>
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
    ${b.goals?.length?"":overviewHtml(b)}
    ${inboxHtml(b,tickets)}
    <div class="staff-grid">
      <section class="panel staff-feedpanel">
        <h3>${scope?"本目标":"全部"}工单与对话 · 最新在上
          ${goal?`<button class="btn staff-inlinebtn" id="goalScope" aria-pressed="${!!scope}">${scope?"查看全队":"只看本目标"}</button>`:""}</h3>
        <div class="staff-feed">${feedHtml(scope?{...b,tickets:tickets.filter(t=>scope.has(t.id))}:b)}</div>
      </section>
      <aside>
        ${Array.isArray(b.residents)?`<section class="panel"><h3>主动巡检</h3><div class="sbody">
          <label class="staff-auto"><input type="checkbox" id="initiative" ${b.proactiveEnabled!==false?"checked":""}> 空闲时检查新成果</label>
          <p class="sub">每天最多发起一次，优先请另一位员工找遗漏、复查协作流程。巡检也会调用模型，报告交主 AI 验收。</p>
          ${Array.isArray(b.findings)?`<label class="staff-auto"><input type="checkbox" id="followups" ${b.followups?"checked":""}> 自动验证巡检发现</label>
          <p class="sub">每天最多追加一次验证，需开启巡检。由巡检人以外的员工核查，主 AI 复核。会额外调用模型。关闭后不再派发新验证或修复。</p>
          <label class="staff-auto"><input type="checkbox" id="repairs" ${b.repairs?"checked":""}> 已证实的问题自动生成修复副本</label>
          <p class="sub">需同时开启巡检和验证。每天最多派发一次，由验证人以外的员工修复，主 AI 复核。保留原件，不自动应用修改。</p>`:""}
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
      if(btn)btn.onclick=async()=>{
        if(busy){toast("上一个操作还在处理，请稍候");return;}
        const old=btn.textContent;
        btn.disabled=true;btn.textContent="正在创建…";
        const ok=await change("create");
        if(!ok&&btn.isConnected){btn.disabled=false;btn.textContent=old;}
      };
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

  /* ------------------------------------------------------------ 弹层与跳转 */
  function closeDialog(){
    if(typeof closeModal==="function")closeModal();
    else document.getElementById("modal")?.classList.remove("on");
  }

  function resultsError(msg){
    const box=document.getElementById("resultsErr");
    if(!box)return;
    box.textContent=msg||"";
    box.classList.toggle("on",!!msg);
  }

  function modalOpen(){
    const m=document.getElementById("modal");
    return !!(m&&m.classList.contains("on"));
  }

  function openResults(){
    if(!lastState){toast("团队状态还没加载好，请稍候再试");return;}
    const dlg=document.getElementById("dialog");
    if(!dlg){toast("弹窗不可用，请刷新页面后重试");return;}
    dlg.innerHTML=resultsDialogHtml(lastState);
    document.getElementById("modal").classList.add("on");
    dlg.querySelectorAll("[data-results-close]").forEach(x=>x.onclick=closeDialog);
    dlg.querySelectorAll("[data-copyresult]").forEach(btn=>btn.onclick=()=>copy(btn.dataset.copyresult,"已复制成果路径"));
    dlg.querySelectorAll("[data-download]").forEach(btn=>btn.onclick=()=>downloadFile(btn));
    dlg.querySelectorAll("[data-results-jump]").forEach(btn=>btn.onclick=()=>{closeDialog();jumpTo(btn.dataset.resultsJump);});
    dlg.querySelectorAll("[data-openresult-release]").forEach(btn=>btn.onclick=()=>openResultsFolder(btn,btn.dataset.openresultRelease));
    const open=dlg.querySelector("#resultsOpenFolder");
    if(open)open.onclick=()=>openResultsFolder(open,"");
  }

  async function openResultsFolder(btn,release){
    resultsError("");
    const old=btn?btn.textContent:"";
    if(btn){btn.disabled=true;btn.textContent="正在打开…";}
    try{
      await call("folder",release?{release}:{});
      toast(release?`已请求打开归档目录「${release}」`:"已请求打开成果文件夹，请在系统文件管理器中查看");
    }catch(e){
      const msg="打开成果文件夹失败："+errText(e);
      resultsError(msg);
      toast(msg);
    }finally{if(btn&&btn.isConnected){btn.disabled=false;btn.textContent=old;}}
  }

  /* ------------------------------------------------------------ 最终交付包
     团队工作收口：由主 AI（或发起人）把全部已验收成果整理进**一个文件夹**
     .task-center/employees/deliverables/（README + manifest.json + files/），
     旁边生成 deliverables.zip。可打开文件夹、下载压缩包、复制路径或下载链接。 */
  function packageLink(){
    return location.origin+"/staff/package?project_id="+encodeURIComponent(p.id);
  }

  function packageError(msg){
    const box=document.getElementById("packageErr");
    if(!box)return;
    box.textContent=msg||"";
    box.classList.toggle("on",!!msg);
  }

  function packageDialogHtml(b){
    const pkg=(b.package&&typeof b.package==="object")?b.package:{ready:false};
    const results=resultList(b);
    if(!pkg.ready){
      return `<header><b>最终交付包</b><button class="btn" data-results-close>Esc</button></header>
        <div class="body staff-results-body">
          <div class="formerr" id="packageErr"></div>
          <div class="staff-pkg-empty">
            <b>把团队成果收进一个文件夹</b>
            <p>整理后会在 <code>.task-center/employees/deliverables/</code> 生成一个完整的交付包：</p>
            <ul class="staff-pkg-list">
              <li><code>README.md</code> — 目标、团队与分工、讨论结论、逐项验收记录、<b>未完成或未通过验收的条目</b>、说明与局限</li>
              <li><code>manifest.json</code> — 机器可读清单（每项成果的验收标准、证据、文件大小与 sha256）</li>
              <li><code>files/</code> — 全部已验收成果文件（按 作者-工单 归好，内容原样）</li>
              <li>同目录还有 <code>deliverables.zip</code>，可以直接发压缩包，或复制链接给人下载</li>
            </ul>
            <p class="sub">由一个人整理：主 AI 或你点这个按钮；重新整理会整体替换上一版，不会混入旧文件。${results.length?`当前有 ${results.length} 项已验收成果。`:"当前还没有已验收成果。"}</p>
            <div class="staff-itemact">
              ${results.length?`<button class="btn primary" id="assemblePackage">整理交付包</button>`:`<button class="btn" data-results-close>关闭</button>`}
            </div>
          </div>
        </div>`;
    }
    const files=Array.isArray(pkg.files)?pkg.files:[];
    return `<header><b>最终交付包${pkg.results?` · ${pkg.results} 项成果`:""}</b><button class="btn" data-results-close>Esc</button></header>
      <div class="body staff-results-body">
        <div class="formerr" id="packageErr"></div>
        ${pkg.stale?`<p class="staff-warn">有新验收的成果还没纳入交付包（现有 ${pkg.results||0} 项）。重新整理后才会包含新成果。</p>`:""}
        <div class="staff-pkg-meta">
          <div class="kv2"><span class="k">文件夹</span><span class="v"><code>.task-center/employees/deliverables/</code></span></div>
          <div class="kv2"><span class="k">压缩包</span><span class="v">${pkg.zip?`<code>.task-center/employees/deliverables.zip</code>（${esc(sizeText(pkg.zip_bytes||0))}）`:"（尚未生成）"}</span></div>
          <div class="kv2"><span class="k">包内结构</span><span class="v"><code>README.md</code> · <code>manifest.json</code> · <code>files/</code></span></div>
          <div class="kv2"><span class="k">整理时间</span><span class="v">${esc(timeText(pkg.generated_at)||pkg.generated_at||"未知")}</span></div>
          <div class="kv2"><span class="k">整理人</span><span class="v">${esc(pkg.generated_by||"未知")}</span></div>
          <div class="kv2"><span class="k">内容</span><span class="v">${pkg.results||0} 项已验收成果 · ${files.length} 个文件</span></div>
        </div>
        <div class="staff-itemact">
          <button class="btn" id="openPackageFolder" title="在系统文件管理器中打开 deliverables 目录">打开文件夹</button>
          <button class="btn primary" id="downloadPackage" ${pkg.zip?"":"disabled"} title="${pkg.zip?"下载 deliverables.zip":"压缩包尚未生成"}">下载压缩包</button>
          <button class="btn" id="copyPackageLink" title="复制下载链接，可发给能访问本机的人">复制下载链接</button>
          <button class="btn" id="copyPackagePath">复制文件夹路径</button>
          <button class="btn" id="assemblePackage" title="按最新成果重新整理，整体替换旧包">重新整理</button>
        </div>
        <p class="sub">链接 · <code>${esc(packageLink())}</code></p>
        <h3 class="staff-pkg-files-title">包内文件 · ${files.length}</h3>
        <div class="staff-result-list">
          ${files.length?files.map(f=>`<div class="staff-result-card staff-pkg-file">
            <div class="staff-result-head"><b class="staff-result-title">${esc(f.name)}</b><span class="sub">${esc(sizeText(f.bytes||0))}${f.sha256?` · sha256 ${esc(String(f.sha256).slice(0,12))}…`:""}</span></div>
            <div class="staff-result-meta">${f.author?`<span>作者 · <b>${esc(f.author)}</b></span>`:""}${f.note?`<span class="staff-pkg-note">${esc(f.note)}</span>`:""}</div>
            <code class="staff-result-fpath">${esc(f.path||"")}</code>
          </div>`).join(""):`<p class="sub">交付包里没有文件（可能有只有文字说明的成果）。</p>`}
        </div>
      </div>`;
  }

  function openPackageDialog(){
    if(!lastState){toast("团队状态还没加载好，请稍候再试");return;}
    const dlg=document.getElementById("dialog");
    if(!dlg){toast("弹窗不可用，请刷新页面后重试");return;}
    dlg.innerHTML=packageDialogHtml(lastState);
    document.getElementById("modal").classList.add("on");
    dlg.querySelectorAll("[data-results-close]").forEach(x=>x.onclick=closeDialog);
    const asm=dlg.querySelector("#assemblePackage");
    if(asm)asm.onclick=()=>assemblePackage(asm);
    const dl=dlg.querySelector("#downloadPackage");
    if(dl)dl.onclick=()=>downloadPackage(dl);
    const ol=dlg.querySelector("#openPackageFolder");
    if(ol)ol.onclick=()=>openPackageFolder(ol);
    const cl=dlg.querySelector("#copyPackageLink");
    if(cl)cl.onclick=()=>copy(packageLink(),"已复制交付包下载链接");
    const cp=dlg.querySelector("#copyPackagePath");
    if(cp)cp.onclick=()=>copy(".task-center/employees/deliverables/","已复制交付包文件夹路径");
  }

  async function assemblePackage(btn){
    if(busy){toast("上一个操作还在处理，请稍候");return;}
    busy=true;
    const old=btn?btn.textContent:"";
    if(btn){btn.disabled=true;btn.textContent="整理中…";}
    try{
      const next=await call("assemble",{});
      if(next&&next.package){lastState=next;renderStaff(next,{force:true});}
      openPackageDialog();
      toast("已整理成交付包：deliverables/ 与 deliverables.zip");
    }catch(e){
      const msg="整理交付包失败："+errText(e);
      toast(msg);packageError(msg);
      if(btn&&btn.isConnected){btn.disabled=false;btn.textContent=old;}
    }finally{busy=false;}
  }

  async function downloadPackage(btn,goalId){
    const old=btn.textContent;
    btn.disabled=true;btn.textContent="打包中…";
    try{
      const r=goalId?await call("goalPackage",{id:goalId}):await call("package");
      const bin=atob(String(r.b64||""));
      const bytes=new Uint8Array(bin.length);
      for(let i=0;i<bin.length;i++)bytes[i]=bin.charCodeAt(i);
      const blob=new Blob([bytes],{type:"application/zip"});
      const url=URL.createObjectURL(blob);
      const a=document.createElement("a");
      a.href=url;a.download=String(r.name||"deliverables.zip");
      a.click();
      setTimeout(()=>URL.revokeObjectURL(url),30000);
      toast("已开始下载交付包压缩包（"+sizeText(r.bytes||0)+"）");
    }catch(e){
      const msg="下载交付包失败："+errText(e);
      packageError(msg);toast(msg);
    }finally{if(btn.isConnected){btn.disabled=false;btn.textContent=old;}}
  }

  async function openPackageFolder(btn){
    const old=btn?btn.textContent:"";
    if(btn){btn.disabled=true;btn.textContent="正在打开…";}
    try{
      await call("folder",{package:true});
      toast("已请求打开交付包文件夹，请在系统文件管理器中查看");
    }catch(e){
      const msg="打开交付包文件夹失败："+errText(e);
      packageError(msg);toast(msg);
    }finally{if(btn&&btn.isConnected){btn.disabled=false;btn.textContent=old;}}
  }

  async function openDesk(btn){
    const name=btn.dataset.desk;
    const old=btn.textContent;
    btn.disabled=true;btn.textContent="打开中…";
    try{
      await call("folder",{actor:name});
      toast(`已请求打开「${name}」的工作区，请在系统文件管理器中查看`);
    }catch(e){
      toast("打开工作区失败："+errText(e));
    }finally{if(btn.isConnected){btn.disabled=false;btn.textContent=old;}}
  }

  async function downloadFile(btn){
    const id=btn.dataset.download;
    const name=btn.dataset.file||"";
    const short=name.split("/").pop()||"文件";
    const old=btn.textContent;
    btn.disabled=true;btn.textContent="下载中…";
    try{
      const file=await call("download",{id,name});
      const blob=new Blob([file.text],{type:"application/octet-stream"});
      const url=URL.createObjectURL(blob);
      const link=document.createElement("a");
      link.href=url;
      link.download=short;
      link.click();
      setTimeout(()=>URL.revokeObjectURL(url),30000);
      toast("已开始下载 "+short);
    }catch(e){
      const msg="下载失败："+errText(e);
      if(modalOpen())resultsError(msg);
      toast(msg);
    }finally{if(btn.isConnected){btn.disabled=false;btn.textContent=old;}}
  }

  function jumpTo(id,group){
    const safe=s=>typeof CSS!=="undefined"&&CSS.escape?CSS.escape(String(s)):String(s).replace(/["\\]/g,"\\$&");
    let target=id?view.querySelector('[data-tid="'+safe(id)+'"]'):null;
    if(!target&&group)target=view.querySelector('[data-gid="'+safe(group)+'"]');
    if(!target&&id)target=view.querySelector('[data-gid="'+safe(id)+'"]');
    if(!target&&focusGoal&&lastState){
      focusGoal=false;
      renderStaff(lastState,{force:true});
      return jumpTo(id,group);
    }
    if(!target){toast("找不到对应工单");return false;}
    target.scrollIntoView({block:"center"});
    target.classList.remove("staff-flash");
    void target.offsetWidth;
    target.classList.add("staff-flash");
    return true;
  }

  /* ---------------------------------------------------------------- 交互绑定 */
  function bind(b){
    const pickerGoal=view.querySelector("#goalPicker");
    if(pickerGoal)pickerGoal.onchange=()=>{selectedGoal=pickerGoal.value;focusGoal=true;renderStaff(b,{force:true,scroll:0});};
    const scopeBtn=view.querySelector("#goalScope");
    if(scopeBtn)scopeBtn.onclick=()=>{focusGoal=!focusGoal;renderStaff(b,{force:true,scroll:0});};
    view.querySelectorAll("[data-goal-zip]").forEach(btn=>btn.onclick=()=>downloadPackage(btn,btn.dataset.goalZip));
    view.querySelectorAll("[data-adopt-goal]").forEach(btn=>btn.onclick=()=>change("adoptGoal",{id:btn.dataset.adoptGoal},"已接管该目标，服务将自动恢复超时任务并安排总验收"));
    const tools=(Array.isArray(b.tools)?b.tools:[]).filter(t=>t&&typeof t==="object");
    view.querySelectorAll(".team-brief [data-openresult-release]").forEach(btn=>btn.onclick=()=>openResultsFolder(btn,btn.dataset.openresultRelease));
    view.querySelectorAll("[data-repair-tree]").forEach(btn=>btn.onclick=async()=>{
      const id=btn.dataset.repairTree;
      if(preparingTrees.has(id))return;
      preparingTrees.add(id);
      renderStaff(lastState,{force:true});
      try{
        const result=await call("repairTree",{id});
        if(!result.cancelled){
          const checks=result.tests?`Python 测试通过 ${result.tests} 项`:"未运行项目测试";
          treeNotes.set(id,`Git 差异检查通过 · ${checks}\n${result.branch} · 已暂存 ${result.files.length} 个文件，未提交\n${result.path}`);
        }
      }catch(e){treeNotes.set(id,errText(e));}
      finally{preparingTrees.delete(id);renderStaff(lastState,{force:true});}
    });
    const repairs=view.querySelector("#repairs");
    if(repairs)repairs.onchange=async()=>{
      repairs.disabled=true;
      const ok=await change("repairs",{enabled:repairs.checked},repairs.checked?"已启用修复副本":"已暂停新增修复");
      if(repairs.isConnected){repairs.disabled=false;if(!ok)repairs.checked=!!b.repairs;}
    };
    view.querySelectorAll("[data-record-finding]").forEach(btn=>btn.onclick=()=>{
      const id=btn.dataset.recordFinding;
      const issue=window.prompt("从这份报告中选一个需要验证的问题（最多 600 字）")?.trim();
      if(!issue)return;
      change("recordFinding",{id,issue,evidence:"见本次巡检报告 inspection.md 中对应问题的证据。",plan:"核对原件与巡检证据，独立验证并寻找反例，说明未验证范围。"},"已登记，跟进进度见团队简报");
    });
    const followups=view.querySelector("#followups");
    if(followups)followups.onchange=async()=>{
      followups.disabled=true;
      const ok=await change("followups",{enabled:followups.checked},followups.checked?"已启用独立验证":"已暂停新增验证");
      if(followups.isConnected){followups.disabled=false;if(!ok)followups.checked=!!b.followups;}
    };
    view.querySelectorAll("[data-archive-finding]").forEach(btn=>btn.onclick=()=>change("archiveFinding",{id:btn.dataset.archiveFinding},"已归档，工单记录保留"));
    view.querySelectorAll("[data-draft-finding]").forEach(btn=>btn.onclick=()=>{
      const f=b.findings.find(x=>x.id===btn.dataset.draftFinding);
      const el=ta();
      if(el.value.trim()||attachments.length){toast("请先处理当前草稿和附件");return;}
      el.value=["请核查下列问题并提出可执行的改进方案，附验证结果和未覆盖范围。不可直接修改原件。","原目标 · "+f.goal,"问题 · "+f.issue,"证据 · "+f.evidence,"验证计划 · "+f.plan,"当前结论 · "+f.status+" "+f.conclusion].join("\n");
      el.dispatchEvent(new Event("input",{bubbles:true}));
      el.focus();
      toast("已填入草稿，检查资料和范围后再发送");
    });
    const initiative=view.querySelector("#initiative");
    if(initiative)initiative.onchange=async()=>{
      const want=initiative.checked;
      initiative.disabled=true;
      const ok=await change("initiative",{enabled:want},want?"已开启主动巡检":"已关闭主动巡检");
      if(initiative.isConnected){
        initiative.checked=lastState?lastState.proactiveEnabled!==false:!want;
        initiative.disabled=false;
      }
      if(!ok&&initiative.isConnected)initiative.checked=lastState?lastState.proactiveEnabled!==false:!want;
    };
    view.querySelector("#openResults")?.addEventListener("click",openResults);
    view.querySelector("#openPackage")?.addEventListener("click",openPackageDialog);
    view.querySelectorAll("[data-openresults]").forEach(btn=>btn.onclick=openResults);
    view.querySelectorAll("[data-desk]").forEach(btn=>btn.onclick=()=>openDesk(btn));
    view.querySelectorAll("[data-copyresult]").forEach(btn=>btn.onclick=()=>copy(btn.dataset.copyresult,"已复制成果路径"));
    view.querySelectorAll("[data-download]").forEach(btn=>btn.onclick=()=>downloadFile(btn));
    const hireBtn=view.querySelector("#staffHireBtn");
    if(hireBtn)hireBtn.onclick=()=>{
      hireTouched=true;
      hireOpen=!hireOpen;
      hireBtn.setAttribute("aria-expanded",hireOpen?"true":"false");
      hireBtn.textContent=hireOpen?"收起邀请":"邀请员工";
      const panel=view.querySelector("#staffHire");
      if(panel)panel.hidden=!hireOpen;
    };

    view.querySelectorAll("[data-find]").forEach(btn=>btn.onclick=()=>{
      const id=btn.dataset.find;
      const t=ticketById(b,id);
      jumpTo(id,t?t.group:"");
    });
    const test=view.querySelector("#testPython");
    if(test)test.onchange=()=>{testPython=test.checked;view.querySelector("#pythonScope").hidden=!testPython;};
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
    view.querySelectorAll("[data-retry]").forEach(btn=>btn.onclick=()=>change("retry",{id:btn.dataset.retry},"已重新派发，员工下次值守会处理"));
    const invite=view.querySelector("#staffInvite");
    if(invite)invite.onclick=()=>copy(inviteText(b),"已复制员工邀请，请发给能读写本机文件的 AI 会话");

    const toolPicker=view.querySelector("#localTool");
    if(toolPicker)toolPicker.onchange=()=>{localTool=toolPicker.value;renderStaff(b,{force:true});};
    const auto=view.querySelector("#autoDuty"),daily=view.querySelector("#dailyLimit");
    if(auto){
      auto.onchange=()=>{autoDuty=auto.checked;view.querySelector("#dutyLimitRow").hidden=!autoDuty;};
      daily.oninput=()=>{dailyLimit=Number(daily.value);};
    }
    view.querySelectorAll("[data-duty],[data-quota]").forEach(btn=>btn.onclick=()=>{
      const actor=btn.dataset.duty||btn.dataset.quota;
      const d=b.duty[actor];
      let limit=d.limit,enabled=!d.enabled;
      if(btn.dataset.quota){
        const input=window.prompt("每天允许调用多少次？已使用次数会保留。",String(limit));
        if(input===null)return;
        limit=Number(input);
        if(!Number.isInteger(limit)||limit<1||limit>500){toast("请输入 1 至 500 的整数");return;}
        enabled=d.enabled;
      }
      change("duty",{actor,limit,enabled},btn.dataset.quota?"已调整每日额度":enabled?"已恢复自动值守":"已停止接单，当前调用结束后退出");
    });
    view.querySelectorAll("[data-hire]").forEach(btn=>{
      btn.onclick=async()=>{
        const id=btn.dataset.hire;
        const tool=tools.find(t=>String(t.id)===id);
        if(busy){toast("上一个操作还在处理，请稍候");return;}
        if(!tool||!tool.available){toast("未检测到 "+(tool?tool.label||id:"该工具")+"，可复制命令到已有凭据的终端运行");return;}
        const label=tool.label||id;
        busy=true;
        view.querySelectorAll("[data-hire]").forEach(x=>{x.disabled=true;});
        btn.textContent="启动中…";
        let next=null,err=null;
        try{
          if(autoDuty&&(!Number.isInteger(dailyLimit)||dailyLimit<1||dailyLimit>500))throw Error("每日额度请输入 1 至 500 的整数");
          next=await call("hire",{tool:id,autoDuty,limit:dailyLimit});
        }
        catch(e){err=e;}
        finally{busy=false;}
        if(err){
          toast("启动失败："+errText(err));
          if(lastState)renderStaff(lastState,{force:true});
          return;
        }
        toast(`已启动 ${label} 值守，等它入职后成员卡会显示常驻验证状态`);
        hiredNote=(next&&next.hired)||null;
        actionAt=Date.now();
        if(next&&next.tools)renderStaff(next,{force:true});
        else if(lastState)renderStaff(lastState,{force:true});
      };
    });

    view.querySelectorAll("[data-copytool]").forEach(btn=>{
      btn.onclick=()=>{
        const tool=tools.find(t=>String(t.id)===btn.dataset.copytool);
        if(!tool){toast("找不到这个值守工具，请刷新后重试");return;}
        copy(hireCommand(b,tool),"已复制启动命令，可粘贴到已有凭据的终端运行");
      };
    });

    const toggle=view.querySelector("#toggle");
    if(toggle)toggle.onclick=()=>change("toggle",{},b.paused?"已恢复团队，可继续发送目标":"已暂停团队，不再收新回复");

    view.querySelectorAll("[data-resume]").forEach(btn=>{
      const name=btn.dataset.resume;
      btn.onclick=()=>copy(dutyText(b,`请以现有员工「${name}」身份恢复常驻值守，沿用原化名和工作区，不要重复入职。`,name),
        `已复制「${name}」的续岗指令，请发给它原来的会话`);
    });
    view.querySelectorAll("[data-wake]").forEach(btn=>{
      const raw=String(btn.dataset.wake||"");
      const cut=raw.indexOf("|");
      const name=cut<0?raw:raw.slice(0,cut);
      const tid=cut<0?"":raw.slice(cut+1);
      btn.onclick=()=>copy(wakeText(b,name,tid),`已复制唤醒指令，请发给「${name}」所在会话；被唤醒式员工不会自动接单`);
    });

    view.querySelectorAll("[data-transfer]").forEach(btn=>{
      btn.onclick=()=>confirmDialog({
        title:`转交给「${btn.dataset.to}」？`,
        body:"原工单将停止接收提交。新工单沿用原资料和验收标准，未提交的草稿仍留在原工作区。",
        okLabel:"确认转交",
        onOk:async()=>{
          const next=await call("transfer",{id:btn.dataset.transfer,actor:btn.dataset.to});
          apply(next);
          toast(`已转交给「${btn.dataset.to}」`);
        }
      });
    });
    view.querySelectorAll("[data-lead]").forEach(btn=>{
      const name=btn.dataset.lead;
      btn.onclick=()=>confirmDialog({
        title:`把主 AI 改派给「${name}」？`,
        body:`改派后，待处理的规划、汇总与验收会移交给「${name}」；若某项验收的正是「${name}」自己的成果，该验收会改为等你裁决。历史发言与交付保留。`,
        okLabel:"确认改派",
        onOk:async()=>{await change("lead",{actor:name},`主 AI 已改由「${name}」担任`);}
      });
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
          onOk:async()=>{await change("remove",{actor:name},`已移出「${name}」，历史发言与交付保留`);}
        });
      };
    });

    view.querySelectorAll("[data-cancel]").forEach(btn=>{
      const id=btn.dataset.cancel;
      btn.onclick=()=>{
        const t=ticketById(b,id);
        const groupTickets=t?(b.tickets||[]).filter(x=>x.group===t.group):[];
        const isDisc=groupTickets.some(x=>x.kind==="opinion");
        confirmDialog({
          title:isDisc?"终止这场讨论？":"终止本组待办？",
          body:isDisc?"未回复的意见将停止；已回复的意见保留，主 AI 仍会收到汇总。":"未完成的同组待办将停止接收回复，已回复的内容保留。",
          okLabel:"终止",
          danger:true,
          onOk:async()=>{apply(await call("cancel",{id}));toast(isDisc?"已终止这场讨论":"已终止本组待办");}
        });
      };
    });

    view.querySelectorAll("[data-accept],[data-end]").forEach(btn=>{
      const accept=!!btn.dataset.accept;
      const id=btn.dataset.accept||btn.dataset.end;
      btn.onclick=()=>formDialog({
        title:accept?"采纳并归档这项成果？":"不采纳并终止这项成果？",
        hint:accept?"采纳后这项成果会进入正式成果（受控目标归档到 results/），理由会留档。":"终止后该成果不会进入正式成果，理由会留档。",
        submitLabel:accept?"采纳并归档":"终止",
        fields:[{name:"text",label:accept?"采纳理由":"终止理由",required:true,placeholder:accept?"例如：符合验收标准，采用。":"例如：与目标不符，不采用。"}],
        onSubmit:async v=>{
          const next=await call("resolve",{...v,id,accept});
          apply(next);
          toast(accept?"已采纳，成果已进入正式成果":"已终止该成果");
        }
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
    if(sending||busy){toast("上一个操作还在处理，请稍候");return;}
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
      if(testPython&&intent!=="plan")throw Error("联合测试只支持目标，请先取消勾选");
      next=await call(intent,{task:task?task.id:"",text:out,managed:intent==="plan",inputs,testPython});
      testPython=false;
      focusGoal=intent==="plan";
      if(focusGoal)selectedGoal="";
      attachments=[];
    }
    catch(e){err=e;}
    finally{sending=false;}
    if(err){
      busy=false;
      toast("发送失败："+errText(err));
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
    if(focusGoal)view.querySelector(".goal-panel")?.scrollIntoView({block:"nearest"});
    else if(el2)el2.focus();
    syncSendButton();
    updateIntent();
  }

  function apply(next){
    actionAt=Date.now();
    if(next&&next.tools)renderStaff(next,{force:true});
    else if(lastState)renderStaff(lastState,{force:true});
  }

  async function change(action,body={},okMsg=""){
    if(busy){toast("上一个操作还在处理，请稍候");return false;}
    busy=true;
    let next=null,err=null;
    try{next=await call(action,body);}
    catch(e){err=e;}
    finally{busy=false;}
    if(err){toast("操作失败："+errText(err));return false;}
    apply(next);
    if(okMsg)toast(okMsg);
    return true;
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
        view.innerHTML=`<div class="panel rt-intro"><h2>暂时读不到团队状态</h2><p>${esc(errText(e))}</p><p class="sub">页面会每 3 秒自动重试。</p></div>`;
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
