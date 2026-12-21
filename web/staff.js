/* AI 员工页（按 .task-center/STAFF-UX-CONTRACT.md 重写）。
   一个输入框：直接写 = 交给主 AI；@名字 = 点名；/讨论 = 召集全员。
   动态流最新在上，讨论按 group 聚合成一张卡。状态优先 SSE 推送，断流回退 3 秒轮询；
   状态真变了才重绘，重绘前后保留输入内容、光标和滚动位置。 */
window.mountStaff=function(p,cols){
  const personal=p.id==="personal";
  // 独立入口只在本标签页保存草稿和所选目标编号；不保存附件或自动执行选项。
  const workspace=document.body.dataset.workspace;
  const draftKey=workspace && `gm.draft.${workspace}.${p.id}`;
  const draftCache=new Map();
  let draftProject="";
  try{if(draftKey)draftProject=sessionStorage.getItem(draftKey+".project")||"";}catch{}
  function draft(value,project=draftProject){
    if(!draftKey)return "";
    const key=draftKey+(project?"."+project:"");
    try{
      if(value===undefined)return sessionStorage.getItem(key)||"";
      if(value)sessionStorage.setItem(key,value);
      else sessionStorage.removeItem(key);
    }catch{ /* 禁用存储时仍允许输入、发送 */ }
    return "";
  }
  let attachments=[];
  const briefs=new WeakSet();
  const view=document.createElement("section");
  view.className="roundtable staff-page";
  cols.before(view);

  const call=(action,body={})=>api("/staff/"+action,{project_id:p.id,...body});
  let selectedGoal="",focusGoal=false,testPython=false,testBrowser=false,composeOpen=false,manageOpen=false;
  const goalKey=workspace&&`gm.goal.${workspace}.${p.id}`;
  const goalByTicket=new Map(),ticketsById=new Map(),reviewsByWork=new Map(),clarifications=new Map();
  try{
    const saved=goalKey&&sessionStorage.getItem(goalKey);
    if(saved){selectedGoal=saved.split(":")[0];focusGoal=saved.endsWith(":only");}
  }catch{}
  function selectGoal(id,scope=true){
    selectedGoal=id||"";
    focusGoal=scope&&!!selectedGoal;
    if(!goalKey)return;
    try{
      if(selectedGoal)sessionStorage.setItem(goalKey,selectedGoal+(focusGoal?":only":""));
      else sessionStorage.removeItem(goalKey);
    }catch{ /* 禁用存储时仍可切换目标 */ }
  }
  function syncGoalContext(){
    if(!workspace||!lastState)return;
    const unrelated=composeOpen&&(chosenGoal(lastState)?.projectKey||"")!==draftProject;
    view.querySelectorAll(".goal-main>.goal-panel,.goal-main>.goal-activity").forEach(el=>el.hidden=unrelated);
  }
  function showComposer(show){
    composeOpen=show;
    syncGoalContext();
    const panel=view.querySelector(".staff-compose"),btn=view.querySelector("#newGoal");
    if(btn){
      panel.hidden=!show;
      btn.setAttribute("aria-expanded",String(show));
      btn.textContent=show?"收起编辑":composerLabel();
    }
    if(show){
      panel?.scrollIntoView({block:"nearest"});
      ta()?.focus({preventScroll:true});
    }else btn?.focus({preventScroll:true});
  }
  function switchDraft(key){
    if(key===draftProject)return;
    const el=ta();
    draftCache.set(draftProject,{text:el?.value||"",attachments,testPython,testBrowser});
    draftProject=key;
    try{sessionStorage.setItem(draftKey+".project",key);}catch{}
    const saved=draftCache.get(key);
    if(el)el.value=saved?.text??draft();
    attachments=saved?.attachments||[];
    testPython=!!saved?.testPython;
    testBrowser=!!saved?.testBrowser;
    hideSuggest();
  }
  function composerLabel(){
    return ta()?.value.trim()||attachments.length||testPython||testBrowser?"继续草稿":"＋ 新目标";
  }
  function showManagement(show){
    manageOpen=show;
    const btn=view.querySelector("#manageTeam");
    if(!btn)return;
    view.querySelector("#teamManagement").hidden=!show;
    btn.setAttribute("aria-expanded",String(show));
    btn.textContent=show?"收起管理":"团队管理";
  }
  function goalLabel(b,g){
    return `${projectLabel(g)}目标 ${b.goals.length-b.goals.indexOf(g)} · ${firstLine(g.title,42)}`;
  }
  const preparingTrees=new Set(),treeNotes=new Map();
  const types={final:"总验收",mention:"提及",plan:"规划派工",opinion:"独立意见",summary:"汇总决策",work:"执行",review:"验收"};
  const status={blocked:"受阻",pending:"待处理",waiting:"等前置复核",done:"已回复",decision:"待你裁决",returned:"已退回",accepted:"已采纳",stopped:"已停止"};
  // 系统事件白名单：只保留结构性的那几种，绝不把每条回复的全文再渲染一遍。
  // 后端移出事件为「移出成员 · …」（兼容「移出员工 · …」），员工自助离职为「离职 · …」。
  const SYSTEM_TEXT=/^(加入团队|指定主 AI|暂停团队|恢复团队|终止本组待办|人工采纳|终止 ·|协议更新|启动值守|召集讨论|主动巡检|开启主动巡检|关闭主动巡检|自动转交|人工转交|前置复核通过|移出成员|移出员工|离职)/;
  const OWNER="项目发起人";
  const ONLINE_SECONDS=90;      // presence <= 90 秒算值守中
  const PRESENCE_BUCKET=30;     // 轮询 key 里 presence 量化到 30 秒
  const REPLY_OPEN_LIMIT=240;   // 超过这个长度的非验收回复默认折叠

  let lastState=null,lastKey="",busy=false,sending=false;
  let hireOpen=false,autoDuty=false,dailyLimit=24,localTool="";
  let quickTool="",quickLimit="8",quickTarget=2;
  let hireTouched=false;
  let hiredNote=null;
  let actionAt=0;
  let composing=false;
  let sug={items:[],index:0,closedFor:""};
  let openDetails=new Set();
  let planTexts=[];
  // SSE 优先、轮询兜底：EventSource 收到状态变化帧就拉一次 state；
  // 断流或连续 45 秒没收到帧（服务每 20 秒保活）时，每 3 秒补读；推送恢复后停止轮询。
  let es=null,lastFrame=0,retry=false,reading=false;

  const ta=()=>view.querySelector("#staffText");
  const namesOf=()=>Object.keys((lastState&&lastState.people)||{});
  const presenceRaw=(n)=>lastState&&lastState.presence?lastState.presence[n]:undefined;

  // 常驻成员尚未报忙时，队首正等他接单，只有后面的工单需要排队。
  function queuedCount(load){
    return Math.max(0,load.queue.length-(load.state==="queued"?1:0));
  }

  function availability(b,n){
    const load=b?.workload?.[n];
    if(!load)return "";
    const label={busy:"忙碌",queued:"待接单",idle:"空闲",paused:"已暂停",offline:"未常驻",unknown:"负载未知"}[load.state];
    const count=queuedCount(load);
    return label+(count?" · 排队 "+count:"");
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
    if(b===lastState)return ticketsById.get(id)||null;
    return (b&&Array.isArray(b.tickets)?b.tickets:[]).find(x=>x.id===id)||null;
  }

  function reviewsOf(b,workId){
    if(b===lastState)return reviewsByWork.get(workId)||[];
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
    return {short:on.length?"可"+on.join("/"):(off.length?"可交付代码和文档":""),
            full:"可由工作台代存文件。本机操作："+[...on.map(x=>"可"+x),...off.map(x=>"不可"+x)].join(" · ")};
  }

  function capabilityChip(b,name){
    const caps=capabilitiesOf(b,name);
    const info=caps&&capabilityText(caps);
    if(!info||!info.short)return "";
    return `<span class="chip ghost staff-cap" title="入职声明 · ${esc(info.full)}${caps.at?" · "+esc(timeText(caps.at)):""}">${esc(info.short)}</span>`;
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
      const independent=r.review?.verdict==="pass"&&r.review.actor&&r.review.actor!==r.author;
      r.reviewerText=r.byUser?"人工采纳 · 你":independent?`复核通过 · ${r.review.actor}（非作者）`:"验收通过";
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
      if(!groups.has(gid))groups.set(gid,{list:[],seq:0});
      const group=groups.get(gid);
      group.list.push(t);
      group.seq=index;
    });
    const out=[];
    for(const [gid,{list,seq}] of groups){
      const opinions=list.filter(t=>t.kind==="opinion");
      const summary=list.find(t=>t.kind==="summary")||null;
      const first=opinions[0]||summary||list[0]||{};
      const time=Math.max(...list.map(t=>stamp(t.updated||t.at)),0);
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
    try{await navigator.clipboard.writeText(text);toast(okMsg);return true;}
    catch{prompt("无法自动复制，请手动复制以下内容",text);}
  }

  function randomSuffix(){
    try{return crypto.randomUUID().replace(/-/g,"").slice(0,6);}
    catch(e){return (Math.random().toString(36)+"000000").slice(2,8);}
  }

  function inviteText(b){
    return dutyText(b,"请作为本团队长期 AI 员工入职，登记唯一化名和专长，并先说明：你能否在本会话持续前台值守（常驻式），还是只能被唤醒（被唤醒式，不会自动接单）；能否读取本机文件、运行命令、写入文件。");
  }

  function shellArg(b,value){
    if(!b.pythonPath)return `"${value}"`;
    return "'"+String(value).replaceAll("'", "'\\''")+"'";
  }

  function dutyText(b,start,name){
    const room=b.entry.slice(0,-9);
    return `${start}阅读并遵循「${b.entry}」。默认按常驻式持续轮询，处理指派、讨论和提及。请在入职登记成功后，先实际尝试在当前会话前台执行 ${b.pythonPath?shellArg(b,b.pythonPath):"python"} -B ${shellArg(b,b.runner)} --wait --name ${shellArg(b,name||"你的化名")} ${shellArg(b,room)}${name?"":"（替换化名）"}，按协议响应验证并反复等待。没有待办或等待超时也要再次调用，直到我要求停止或你被移出。若宿主限制前台等待，检查可用的本地监听和定时唤醒能力。仅当确实无法持续接单时才降级为被唤醒式，说明尝试和具体限制，不要只写一次心跳就宣称常驻；被唤醒式不会自动接单，需要我每次另发唤醒指令。`;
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
    return `${b.pythonPath?shellArg(b,b.pythonPath):"python"} -B ${shellArg(b,runner)} --employee --name 员工${randomSuffix()} ${shellArg(b,room)} -- ${toolCommand(t)}`;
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
      // 项目动态不改变团队表单；新建、改名、归档等设置变化才需要重建项目选项。
      b.portfolio?.map(p=>[p.key,p.version]).sort(),
      b.pythonChecks,b.browserChecks,b.duty,b.goals,b.findings,b.followups,b.repairs,b.lastRepair,b.lastVerification,b.proactiveEnabled,b.lastInspection,b.desks,b.residents,b.probes,b.workload,
      tickets.map(t=>[t.id,t.kind,t.actor,t.status,t.attempt,t.updated||t.at,t.text,t.reply,t.reason,
                     t.decision,t.verdict,t.group,t.task,t.parent,t.release,t.goal,t.handoff,
                     t.assignedBy,t.deliverable,t.requires,t.reviewer,t.author,t.delivery,t.managed,!!t.proactive,
                     t.criteria,t.proof,t.sources,t.assignments,t.needs,t.upstreamIds,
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
  const mentionPattern=/(?<![a-zA-Z0-9._%+-])@(?=[\p{L}\p{N}_-])/gu;
  function intentOf(text){
    const v=String(text||"").trimStart();
    if(!v)return "plan";
    if(/^(\/讨论|讨论[:：])/.test(v))return "meeting";
    // 目标或资料中常含邮箱、依赖版本号。仍允许“请@知微”或开头直接点名。
    if(v.search(mentionPattern)!==-1)return "mention";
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
    const m=/(?<![a-zA-Z0-9._%+-])@([\p{L}\p{N}_-]*)$/u.exec(before);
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
    draft(next);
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
    const note=ok?String(tool.hint||""):String(tool.reason||(!tool.path?"未找到命令，请先安装命令行工具并重新启动工作台。":tool.hint)||"");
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

  function quickPanel(b,tools){
    const size=Object.keys(b.people).length;
    if(!personal||!b.duty||size>=6)return "";
    const targets=[2,3,4,5,6].filter(n=>n>size);
    const available=tools.filter(t=>t.available);
    if(!available.length)return size>=2?"":`<p class="sub">没检测到可自动接单的本机工具。${!size?"把同一份邀请分别发给两个 AI 会话。":"再邀请一个 AI 会话即可组队。"}成员加入后，这里会自动更新。</p>`;
    return `<div class="staff-quick">
      <b>${!size?"快速组队 · 主 AI + 执行成员":size===1?"补齐团队 · 添加执行成员":`扩充团队 · 现有 ${size} 人`}</b>
      <div class="quick-options">
        <label>团队总人数 <select id="quickTarget">${targets.map(n=>`<option value="${n}" ${n===quickTarget?"selected":""}>${n} 人（新增 ${n-size} 人）</option>`).join("")}</select></label>
        <label>本机工具 <select id="quickTool">${available.map(t=>`<option value="${esc(t.id)}" ${t.id===quickTool?"selected":""}>${esc(t.label||t.id)}</option>`).join("")}</select></label>
        <label>每人每天最多 <input id="quickLimit" type="number" min="1" max="500" required value="${esc(quickLimit)}"> 次调用</label>
        <button class="btn primary" id="quickTeam" ${b.paused?"disabled":""}>${!size?"快速组队":size===1?"补齐团队":"扩充团队"}…</button>
      </div>
      <div class="hint"><span id="sizeHint">${!size?"简单任务建议 2 人。":"已有成员和设置不变。"}有多项独立交付时再增员。</span>新成员会自动接单，调用可能付费。下一步确认，不会发送草稿。</div>
    </div>`;
  }

  function hirePanel(b,tools){
    const note=hiredNote||b.hired;
    return `<section class="panel staff-hire" id="staffHire" ${hireOpen?"":"hidden"}>
      <h3>邀请员工</h3>
      <div class="sbody">
        ${quickPanel(b,tools)}
        <div class="staff-hirefoot"><button class="btn" id="staffInvite" title="复制一段邀请指令，发给能读写本机文件的 AI 会话">复制员工邀请</button>
          <span class="hint">粘贴给能读写本机文件的 AI 会话。第一位加入者负责分工和验收，第二位负责执行。未常驻的成员需要手动唤醒。</span>
        </div>
        <details class="staff-details" data-dkey="local-tools" ${openDetails.has("local-tools")?"open":""}><summary>用本机命令行工具接单 · ${tools.filter(t=>t.available).length} 个可用</summary>
        ${b.duty?`<label class="staff-auto"><input type="checkbox" id="autoDuty" ${autoDuty?"checked":""}> 自动值守 · 后台运行，意外退出后自动恢复</label>
        <label class="staff-auto" id="dutyLimitRow" ${autoDuty?"":"hidden"}>每人每天最多 <input type="number" min="1" max="500" id="dailyLimit" value="${dailyLimit}" style="width:72px"> 次调用</label>`:""}
        <p class="hint">${b.duty?"自动值守仅对勾选后新启动的员工生效。工作台服务运行时可自动恢复，失败重试和圆桌讨论都计次，按本机日期重置。额度限制工具调用次数，实际费用由工具决定。":"重启工作台后可设置自动值守。"}普通值守不限次数；移出成员可停止接单。启动后调用模型可能产生费用。</p>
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
          ${pr.on||duty?"":`<button class="btn" data-resume="${esc(n)}" title="复制续岗指令，发给它原来的会话；恢复常驻值守">复制续岗指令</button>`}
          ${duty?"":`<button class="btn" data-wake="${esc(n)}" title="将指令发给该员工所在会话，处理一轮待办">复制唤醒指令</button>`}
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
    return t.webAuto?(t.browserCheck?"工作台浏览器验收":"工作台静态检查"):t.kind==="final"?"总验收结论":t.kind==="plan"?"主 AI 规划":t.kind==="summary"?"主 AI 汇总":t.kind==="review"?"验收意见":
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
    return ["blocked","decision"].includes(st)?"danger":st==="pending"?"stage":st==="waiting"?"ghost":"done";
  }

  function workStatusLabel(t){
    return t.status==="pending"?"待执行":t.status==="waiting"?status.waiting:t.status==="blocked"?"受阻":t.status==="decision"?"待你裁决":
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

  function reviewShift(t){
    return t.reviewShift&&!t.rerouted?`（接替 ${t.reviewShift}）`:"";
  }

  function reviewContext(b,t){
    if(t.kind!=="review")return "";
    const work=ticketById(b,t.parent);
    const author=String(t.author||(work&&work.actor)||"");
    const reviewer=String(t.actor||t.reviewer||"");
    if(!author&&!reviewer)return "";
    const self=!!author&&author===reviewer;
    return `<p class="staff-meta staff-reviewline">复核人 · <b>${esc(reviewer)}</b>${esc(reviewShift(t))}${author?` · 复核对象 · <b>${esc(author)}</b> 的交付`:""}${self?' <span class="chip danger">作者自验</span>':"（非作者）"}${t.goal?` · 目标「${esc(firstLine(t.goal,48))}」`:""}${t.deliverable?` · 交付形式：${esc(deliverableText(t.deliverable))}`:""}</p>`;
  }

  function reviewerMeta(b,t){
    if(t.kind!=="work")return "";
    const review=latestReview(b,t.id);
    const reviewer=String((review&&review.actor)||t.reviewer||"");
    if(!review&&!reviewer)return "";
    if(review){
      const self=review.actor===t.actor;
      if(review.status==="pending"){
        return `<p class="staff-meta staff-reviewline">复核人 · <b>${esc(review.actor)}</b>${self?' <span class="chip danger">作者自验</span>':"（非作者）"} · 复核 · ${esc(handling(b,review))}${esc(reviewShift(review))}</p>`;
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
      if(t.status==="blocked")return `<p class="staff-meta staff-assignline">${t.kind==="plan"?"规划":"汇总"}受阻，尚未派工。</p>`;
      if(t.status==="stopped")return `<p class="staff-meta staff-assignline">已停止，尚未派工。</p>`;
      if(t.kind==="plan")return `<p class="staff-meta staff-assignline">未派工：主 AI 直接作答或转为讨论，本次没有执行工单。</p>`;
      return "";
    }
    if(declared.length){
      return `<div class="staff-assign">
        <div class="staff-assign-title">分工 · 谁做什么 · ${declared.length} 项</div>
        ${declared.map(([who,a])=>{
          const info=a&&typeof a==="object"?a:{job:String(a||""),criteria:[],deliverable:"",requires:[],reviewer:""};
          const job=String(info.job||"");
          const first=children.find(w=>w.actor===who&&w.text===job)||children.find(w=>w.actor===who);
          const child=first?.group?tickets.findLast(w=>w.kind==="work"&&w.group===first.group):first;
          const assignee=child?.actor||who;
          const criteria=Array.isArray(info.criteria)?info.criteria:[];
          const reviewer=String(child?.reviewer||(child?.handoff?b.lead:info.reviewer)||"");
          return `<div class="staff-assign-row" data-assignee="${esc(assignee)}">
            <b>${esc(assignee)}${assignee!==who?`（接替 ${esc(who)}）`:""}</b>
            <span class="staff-assign-job">${esc(job)}</span>
            <span class="staff-assign-tags">
              ${info.deliverable?`<span class="chip ghost">交付 ${esc(deliverableText(info.deliverable))}</span>`:""}
              ${criteria.length?`<span class="chip ghost">${criteria.length} 条验收标准</span>`:""}
              ${info.dependsOn?.length?`<span class="chip ghost">前置分项 · ${esc(info.dependsOn.join("、"))}</span>`:""}
              ${Array.isArray(info.requires)&&info.requires.length?`<span class="chip ghost">需要 ${esc(requirementText(info.requires))}</span>`:""}
              ${requirementWarning(b,assignee,info.requires)}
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

  function previewButton(id,name){
    return `<button class="btn" data-preview="${esc(id)}" data-file="${esc(name)}" aria-label="预览 ${esc(name)}">预览</button>`;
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
            ${previewButton(id,name)}
            <button class="btn" data-download="${esc(id)}" data-file="${esc(name)}" title="下载 ${esc(name)}">下载 ${esc(shortName(name))}</button>
            <button class="btn" data-copyresult="${esc(resultRelPath("",id,name))}">复制路径</button>
          </div>
        </div>`;
      }).join("")}
    </div>`;
  }

  function ticketHtml(t){
    const ty=(t.repairOf?"修复副本 · ":t.verifyOf?"独立验证 · ":t.proactive?"主动巡检 · ":"")+(types[t.kind]||t.kind||"待办");
    const st=handling(lastState,t);
    const chip=chipForStatus(t.status);
    const attempt=Number(t.attempt)||1;
    const verdict=t.kind==="review"&&t.verdict?verdictLabel(t.verdict):"";
    const delivery=t.kind==="review"&&t.delivery?String(t.delivery):"";
    return `<article class="rt-event staff-item" data-tid="${esc(t.id)}" data-kind="${esc(t.kind||"")}">
      <div class="staff-itemhead">
        <span class="chip ${chip}">${esc(ty)}</span>
        <span class="chip ghost">${esc(st)}</span>
        <b>${esc(t.webAuto?"工作台":t.actor)}</b>
        ${t.kind==="work"||t.kind==="review"?`<span class="staff-attempt">第 ${attempt}/3 次</span>`:""}
        ${t.kind==="work"&&t.status==="accepted"?`<span class="chip done">已进正式成果</span>`:""}
        <time>${esc(timeText(t.updated||t.at))}</time>
      </div>
      ${assignmentLine(t)}
      ${reviewContext(lastState,t)}
      <p class="staff-text">${esc(t.text)}</p>
      ${t.handoff?`<p class="staff-meta">接手自 ${esc(t.handoff)}</p>`:""}
      ${t.sources?.length?`<p class="staff-meta">原始资料 · ${esc(t.sources.join("、"))}</p>`:""}
      ${handoffHtml(lastState,t)}
      ${assignmentsHtml(lastState,t)}
      ${delivery?`<div class="staff-replywrap"><div class="staff-replylabel">作者交付说明</div><blockquote class="staff-reply">${esc(delivery)}</blockquote></div>`:""}
      ${replyHtml(t)}
      ${criteriaHtml(t)}
      ${filesHtml(t,t.kind==="review"?(t.parent||t.id):t.id)}
      ${t.reason?`<p class="staff-meta">${t.status==="blocked"?"受阻原因":t.kind==="work"?"处理原因":"转交理由"} · ${esc(t.reason)}</p>`:""}
      ${t.decision?`<p class="staff-meta">${t.kind==="work"&&t.status==="accepted"?"采纳理由":"裁决"} · ${esc(t.decision)}</p>`:""}
      ${t.kind==="work"?reviewerMeta(lastState,t):""}
      ${verdict?`<p class="staff-meta">验收结论 · ${esc(verdict)}</p>`:""}
      <div class="staff-itemact">
        ${t.kind==="work"&&t.status==="accepted"?`<button class="btn" data-openresults>查看正式成果</button>`:""}
        ${wakeButton(t)}
        ${["pending","waiting"].includes(t.status)?`<button class="btn" data-cancel="${esc(t.id)}">终止本组</button>`:""}
        ${((lastState.workload?.[t.actor]?.queue.includes(t.id)||["blocked","waiting"].includes(t.status))&&t.kind==="work"&&!lastState.paused)?Object.entries(lastState.workload||{})
          .filter(([n,x])=>n!==lastState.lead&&n!==t.actor&&x.state==="idle")
          .map(([n])=>`<button class="btn" data-transfer="${esc(t.id)}" data-to="${esc(n)}" title="把这项工单转给空闲员工；值守失联导致的受阻单改派后立即有人接手">转交给 ${esc(n)}</button>`).join(""):""}
        ${t.kind==="work"&&t.status==="accepted"&&t.proactive&&!t.verifyOf&&!t.repairOf&&!t.finding?`<button class="btn" data-record-finding="${esc(t.id)}">登记巡检问题</button>`:""}
      ${retryHtml(t)}
        ${t.status==="decision"?`<button class="btn primary" data-accept="${esc(t.id)}">采纳并归档</button><button class="btn" data-end="${esc(t.id)}">不采纳 · 终止</button>`:""}
      </div>
    </article>`;
  }

  function wakeButton(t){
    if(t.status!=="pending"||lastState.duty?.[t.actor])return "";
    return `<button class="btn" data-wake="${esc(t.actor)}|${esc(t.id)}" title="复制唤醒指令，发给该员工所在会话">复制唤醒指令</button>`;
  }

  function clarifyHtml(t){
    return t?.status==="blocked"&&t.kind==="plan"&&t.managed&&!t.assignments?`<button class="btn primary" data-clarify="${esc(t.id)}">补充要求再重试</button>`:"";
  }
  function webRetryAuthor(t){
    const w=ticketById(lastState,(t.browserCheck||t.webCheck).target);
    return w&&w.attempt<3&&w.actor!==lastState.lead&&Object.hasOwn(lastState.people,w.actor)?w.actor:"";
  }
  function browserStuck(t){
    return !!(t?.webAuto&&t.browserCheck);
  }
  function browserStepsButton(t){
    // 验收步骤本身写错时，发起人可直接修正并用新步骤重跑当前已验收的版本（不消耗作者次数）。
    return t?.webAuto&&t.browserCheck?`<button class="btn" data-browser-steps="${esc(t.id)}" ${lastState.paused?"disabled":""} title="验收步骤写错时修正后原地重跑；不消耗作者返工次数">修正验收步骤并重跑</button>`:"";
  }
  function retryButton(t){
    if(!t.webAuto)return `<button class="btn" data-retry="${esc(t.id)}">重试</button>`;
    const author=webRetryAuthor(t);
    return author?`<button class="btn" data-web-retry="${esc(t.id)}" ${lastState.paused?"disabled":""}>再让 ${esc(author)} 修一次</button>`:"";
  }
  function retryHtml(t){
    return t?.status==="blocked"?`${clarifyHtml(t)}${retryButton(t)}${browserStepsButton(t)}<button class="btn" data-cancel="${esc(t.id)}">终止本组</button>`:"";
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
          ${wakeButton(t)}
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
    tickets.forEach((t,index)=>{
      if(t.kind!=="opinion"&&t.kind!=="summary"){
        items.push({time:stamp(t.updated||t.at),seq:index,html:ticketHtml(t)});
      }
    });
    for(const {gid,list,time,seq} of discussionGroups(b)){
      items.push({time,seq,html:discussionHtml(gid,list)});
    }
    // 同一秒内创建的条目不能靠“插入顺序”决定上下，按看板里的先后倒序兜底。
    items.sort((a,c)=>(c.time-a.time)||(c.seq-a.seq));
    if(!items.length){
      return '<p class="staff-empty">发送后，可以在这里查看分工、回复和验收记录。</p>';
    }
    return items.map(i=>i.html).join("");
  }

  /* ---------------------------------------------------------------- 渲染 */
  const examples=[
    ["核对费用", "核对以下三笔差旅费用：车票 326 元、住宿 480 元、餐费 95 元。\n交付：一份费用明细 CSV 和一段合计说明。\n验收：逐项核对原始金额，独立复算总额并说明差异。"],
    ["整理会议纪要", "把下面的会议记录整理为行动清单：周一小林提交报价，周三小陈复核；上线日期待定。\n交付：按负责人、事项、期限整理成表格。\n验收：区分已确定和待确认事项，不补造日期。"],
    ["比较方案", "为 12 人的活动比较两种方案：A 每人 80 元，B 包场 600 元另加每人 20 元。\n交付：两种方案的预算表和推荐理由。\n验收：写出计算过程，指出人数变化对结论的影响。"],
    ["做个网页工具", "做一个能离线使用的专注计时器，默认 25 分钟，可自定义时长。\n交付：从 index.html 打开的完整网页，不依赖外部资源。\n验收：支持开始、暂停、继续、重置，结束时有明显提醒。说明哪些功能还需我实际试用。"],
    ["分组核算再汇总", "核对两家门店的收入，汇总每日合计和全周总额\n东店周一 320 元、周二 180 元；西店周一 210 元、周二 140 元。\n交付：两份门店明细 CSV 和一份汇总 CSV。\n团队足够时，两人并行做明细，复核通过后由第三人读取两份文件汇总；人少可合并工作。验收：核对各店小计、每日合计与全周总额。",
      "这个示例用 4 人可分做两店明细、汇总和总验收；2 人可合并执行。"]
  ];
  function exampleButtons(){
    return `<div class="start-examples"><span>填入示例</span>${examples.map(([label],i)=>`<button data-example="${i}">${label}</button>`).join("")}<span id="exampleTip" hidden></span></div>`;
  }

  function emptyHtml(){
    return `<section class="team-start">
      <div class="start-title"><span>第一次协作</span><h2>想让团队完成什么？</h2>
        <p>先写目标和验收要求，或选一个例子试试。创建团队不会发送内容，也不会调用模型。</p></div>
      <div class="start-sheet">
        <div class="field"><label for="staffText">目标草稿</label>
          <textarea id="staffText" maxlength="12000" rows="6" placeholder="希望完成什么？需要交付哪些文件？怎样才算通过？"></textarea></div>
        ${exampleButtons()}
        <div class="start-actions"><span>${personal?"无需绑定项目文件夹":"将在项目文件夹中创建协作目录"}</span><button class="btn primary" id="createTeam">创建团队并邀请成员 →</button></div>
      </div>
      <ol class="start-flow"><li><b>01　组建团队</b>邀请两个 AI 会话，或启动本机工具。</li>
        <li><b>02　确认发送</b>主 AI 负责分工，执行成员提交成果。</li>
        <li><b>03　检查交付</b>复核通过后下载成果，有分歧时由你裁决。</li></ol>
    </section>`;
  }

  function bindStart(){
    const el=ta();
    el.addEventListener("input",()=>draft(el.value));
    bindExamples(el);
  }
  function bindExamples(el){
    const tip=view.querySelector("#exampleTip"),hint=view.querySelector("#sizeHint"),normal=hint?.textContent;
    if(tip){
      const update=()=>{
        const help=examples.find(([,text])=>text===el.value)?.[2]||"";
        tip.hidden=!help;
        tip.textContent=help;
        if(hint)hint.textContent=help||normal;
      };
      el.addEventListener("input",update);
      update();
    }
    view.querySelectorAll("[data-example]").forEach(btn=>btn.onclick=()=>{
      if(el.value.trim()&&!examples.some(([,text])=>text===el.value)&&!confirm("用示例替换当前草稿？"))return;
      el.value=examples[Number(btn.dataset.example)][1];
      el.dispatchEvent(new Event("input",{bubbles:true}));
      el.focus();
    });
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
    const reviewHtml=reviewRows.slice(0,5).join("")||`<p class="sub">${reviews.length?"当前没有待验收或待裁决的交付。":"还没有复核：员工交付后由指定复核人或主 AI 验收（作者不能验收自己的成果），通过后进入正式成果。"}</p>`;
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
      <p class="sub">${decisions.length?`有 ${decisions.length} 项成果等你裁决：采纳后会进入正式成果。`:""}${pendingReviews.length?` 有 ${pendingReviews.length} 项交付正在等复核。`:""}${pendingWorks.length?` 有 ${pendingWorks.length} 项工作还在执行或排队。`:""}${!decisions.length&&!pendingReviews.length&&!pendingWorks.length?"当前没有待验收或待裁决的交付。给主 AI 发送目标，员工交付、主 AI 验收通过后就会出现在这里。":""}</p>
      <div class="staff-itemact">
        ${decisions.length?`<button class="btn primary" data-results-jump="${esc(decisions[0].id)}">查看等你的裁决 · ${decisions.length}</button>`:""}
        ${pendingReviews.length||pendingWorks.length?`<button class="btn" data-results-jump="${esc((pendingReviews[0]||pendingWorks[0]).id)}">查看进行中的工作 · ${pendingReviews.length+pendingWorks.length}</button>`:""}
      </div>
    </div>`;
    const shipped=(b.goals||[]).filter(g=>g.stage==="已交付");
    const cards=all.map(r=>{
      const g=goalByTicket.get(r.id);
      const note=partNote(r.id);
      const showFiles=!!(r.canDownload&&r.files.length);
      const files=showFiles?`<div class="staff-result-files">
        ${r.files.map(f=>`<div class="staff-result-file">
          <div class="staff-result-fname"><b>${esc(f.name)}</b><span class="sub">${esc(sizeText(f.size))}${f.sha256?` · sha256 ${esc(f.sha256.slice(0,12))}…`:""}${f.detail?" · "+esc(f.detail):""}${f.ok?"":" · 检查未通过"}</span></div>
          <code class="staff-result-fpath">${esc(f.path)}</code>
          <div class="staff-result-fact">
            ${previewButton(r.id,f.name)}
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
        ${note?`<button class="goal-owner" data-open-goal="${esc(g.id)}">${esc(note)} · 查看当前进展 →</button>`:""}
        ${files}${textBlock}${proofBlock}${decisionBlock}${reviewBlock}${noBody}
        <div class="staff-itemact">
          ${r.text&&(r.delivery==="text"||!showFiles)?`<button class="btn" data-copytext="${esc(r.id)}">复制正文</button>`:""}
          ${r.archived?`<button class="btn" data-openresult-release="${esc(r.release)}" title="在系统文件管理器中打开这项成果的归档目录">打开成果文件夹</button>`:""}
          ${r.archived?`<button class="btn" data-copyresult="${esc(`.task-center/employees/${r.dir}/`)}">复制归档目录</button>`:(showFiles?`<button class="btn" data-copyresult="${esc(`.task-center/employees/output/${r.id}/`)}">复制目录</button>`:"")}
        </div>
      </article>`;
    }).join("");
    return `<header><b>正式成果${all.length?` · ${all.length} 项`:" · 0 项"}</b><button class="btn" data-results-close>Esc</button></header>
      <div class="body staff-results-body">
        <div class="formerr" id="resultsErr"></div>
        ${shipped.length?`<section class="staff-shipped"><b>已交付目标 · ${shipped.length}</b>　查看用法、下载整包或继续修改
          <div>${shipped.map(g=>`<button class="goal-work" data-open-goal="${esc(g.id)}"><span>${esc(goalLabel(b,g))}</span><span>${esc(timeText(g.updated))} →</span></button>`).join("")}</div>
        </section>`:""}
        ${all.length?`<div class="staff-results-hint">
            <span>以下是分项归档，含历史版本，不代表整个目标已交付。${archived?"预览和下载时会重新核对归档文件；":"当前还没有已归档的文件成果。"}纯文本成果可直接复制正文。</span>
            ${archived?`<button class="btn" id="resultsOpenFolder" title="在系统文件管理器中打开 results 目录">打开成果文件夹</button>`:""}
          </div>
          <p class="sub">归档位置 · <code>.task-center/employees/results/</code>${archived?"":"（本页成果尚未生成归档目录）"}</p>
          <div class="staff-result-list">${cards}</div>`:emptyHtmlBlock}
      </div>`;
  }

  function needsAction(t){
    return ["blocked","decision"].includes(t.status)&&!(t.goalFlow&&t.timeout&&!t.recoveries);
  }

  // 这是全队待办，不能随「只看本目标」隐藏其他需要人处理的事。
  function attentionHtml(b,tickets){
    if(b.paused)return `<section class="panel staff-attention"><div class="staff-needrow">
      <span><b>团队已暂停</b> · 待办仍保留，恢复后可继续接单。</span>
      <button class="btn primary" id="resumeTeam">恢复团队</button></div></section>`;
    const rows=tickets.filter(needsAction).map(t=>{
      const g=goalByTicket.get(t.id);
      return `<div class="staff-needrow">
      <span>${g?`<b>${esc(goalLabel(b,g))}</b><br>`:""}${esc(t.webAuto?"工作台":t.actor)} · ${esc(status[t.status])}　${esc(firstLine(t.reason||t.text,105))}</span>
      <button class="btn" data-find="${esc(t.id)}">查看并处理</button>
      ${t.status==="blocked"&&Object.hasOwn(b.people,t.actor)?`${clarifyHtml(t)||retryButton(t)}${browserStepsButton(t)}`:""}</div>`;
    });
    const pending=new Map();
    for(const t of tickets){
      if((t.status==="pending"||t.status==="blocked"&&!needsAction(t))&&!pending.has(t.actor))pending.set(t.actor,t);
    }
    const starting=[];
    for(const n of Object.keys(b.people)){
      const t=pending.get(n),d=b.duty?.[n],name=esc(n);
      const quota=d?.enabled&&d.used>=d.limit;
      if(!t&&tickets.length&&(!d?.enabled||d.state==="值守中"||quota))continue;
      if(b.residents?.includes(n)&&(!quota||b.workload?.[n]?.current===t?.id))continue;
      if(!t&&!d&&n!==b.lead&&b.residents?.some(x=>x!==b.lead))continue;
      let reason,action;
      if(!d){
        reason=t?`${types[t.kind]||"任务"}等待接单，请把指令发给原会话。`:"尚未确认常驻，可把续岗指令发给原会话。";
        action=t?`<button class="btn" data-wake="${name}|${esc(t.id)}">复制唤醒指令</button>`:
          `<button class="btn" data-resume="${name}">复制续岗指令</button>`;
      }else if(!d.enabled){
        if(!t)continue;
        reason="自动值守已停用，待办尚未接单。";
        action=`<button class="btn" data-duty="${name}">恢复值守</button>`;
      }else if(quota){
        reason=`今日 ${d.limit} 次调用已用完，次日自动恢复。`;
        action=`<button class="btn" data-quota="${name}">调整额度</button>`;
      }else if(/^(启动异常|频繁退出|其他会话在线)/.test(d.state)){
        reason=d.state;
        action=`<button class="btn" data-show-member="${name}">查看成员</button>`;
      }else{
        starting.push(n);
        continue;
      }
      const g=t&&goalByTicket.get(t.id);
      rows.push(`<div class="staff-needrow"><span>${g?`<b>${esc(goalLabel(b,g))}</b><br>`:""}<b>${name}</b> · ${esc(reason)}</span>${action}</div>`);
    }
    const ready=!tickets.length&&!rows.length&&b.residents?.includes(b.lead)&&b.residents.some(n=>n!==b.lead);
    const progress=starting.length?`<div class="staff-starting">正在确认接单状态 · ${esc(starting.join("、"))}。常驻验证通过不代表模型已登录。</div>`:
      ready?'<div class="staff-starting">主 AI 和执行成员已常驻。确认工具已登录后，就可以发送第一个目标了。</div>':"";
    if(!rows.length)return progress;
    return `<section class="panel staff-attention"><b>等你处理 · ${rows.length}</b>${rows.slice(0,3).join("")}
      ${rows.length>3?`<details data-dkey="more-actions" ${openDetails.has("more-actions")?"open":""}><summary>其余 ${rows.length-3} 项</summary>${rows.slice(3).join("")}</details>`:""}
    </section>${progress}`;
  }

  function partNote(id){
    const g=goalByTicket.get(id);
    if(!g?.auto)return "";
    if(!g.works.includes(id))return "历史分项，已被替代";
    return g.stage==="已交付"?"":`仅分项通过，目标${g.stage}`;
  }

  function hasSite(b,g){
    return g?.stage==="已交付"&&!!ticketById(b,g.final)?.webCheck?.site;
  }

  function inboxHtml(b,all,goal){
    const shown=new Set(goal?.stage==="已交付"?goal.works:[]);
    // A web page and its dependencies are one product, not separate recommendations.
    const sites=new Set();
    const ready=all.filter(r=>{
      if(shown.has(r.id)||partNote(r.id))return false;
      const g=goalByTicket.get(r.id);
      if(!hasSite(b,g))return true;
      if(sites.has(g.id))return false;
      sites.add(g.id);
      return true;
    }).slice(0,3);
    if(!ready.length)return "";
    return `<section class="panel staff-results">
      <h3>${shown.size?"其他已验收成果":"最近验收"} · 全队共 ${all.length} 项已通过 <button class="btn staff-inlinebtn" data-openresults>查看全部正式成果</button></h3><div class="sbody">${ready.map(r=>{
        const g=goalByTicket.get(r.id);
        if(hasSite(b,g))return `<div class="staff-inboxrow"><span class="staff-inboxmeta">${esc(goalLabel(b,g))}</span>
          <button class="btn" data-version="${esc(g.id)}">查看网页成品</button></div>`;
        return `<div class="staff-inboxrow">
          <span class="staff-inboxmeta">${ticketById(b,r.id)?.repairOf?"修复 · ":ticketById(b,r.id)?.verifyOf?"验证 · ":r.proactive?"巡检 · ":""}<b>${esc(r.author)}</b> · ${esc(r.title)} · ${esc(timeText(r.at))}</span>
          <span class="staff-inboxact">${r.canDownload?r.files.map(f=>`<button class="btn" title="${esc(f.name)}" data-download="${esc(r.id)}" data-file="${esc(f.name)}">下载 ${esc(shortName(f.name))}</button>`).join(""):`<button class="btn" data-openresults>查看成果</button>`}</span>
        </div>`;
      }).join("")}</div>
    </section>`;
  }

  function chosenGoal(b){
    return b.goals?.find(g=>g.id===selectedGoal)||b.goals?.[0];
  }

  function teamBrief(b){
    if(!Array.isArray(b.findings)||!b.tickets.length||personal&&!b.findings.length)return "";
    const today=new Date().toLocaleDateString("sv-SE");
    const completed=b.tickets.filter(t=>t.kind==="final"&&t.verdict==="pass"&&t.updated?.startsWith(today));
    const scans=b.tickets.filter(t=>t.kind==="work"&&t.proactive&&t.status==="accepted"&&t.updated?.startsWith(today));
    const needs=b.tickets.filter(needsAction);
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

  // 以工单编号对齐本次总验收，不按标题、文件名或全队最近成果猜测。
  function deliveredParts(g,final,results){
    const byId=new Map(results.map(r=>[r.id,r]));
    const proofs=new Map(final.parts.map((id,i)=>[id,final.proof[i]]));
    return g.works.map(id=>({result:byId.get(id),proof:proofs.get(id)}));
  }

  function deliveryFiles(parts,g){
    const rows=parts.flatMap(({result:r})=>{
      if(!r)return ['<p class="staff-warn">找不到分项记录，请查看完整过程。</p>'];
      if(!r.canDownload)return [`<div class="staff-file-row"><div class="staff-file-name"><b>${esc(r.title)}</b> · ${esc(r.author)}</div>
        ${r.text?`<button class="btn" data-copytext="${esc(r.id)}">复制正文</button>`:""}</div>`];
      return r.files.map(f=>`<div class="staff-file-row">
        <div class="staff-file-name"><b>${esc(f.name)}</b><span class="sub">${esc(r.author)} · ${esc(sizeText(f.size))}</span></div>
        <div class="staff-file-act">${previewButton(r.id,f.name)}
          <button class="btn" data-download="${esc(r.id)}" data-file="${esc(f.name)}" aria-label="下载 ${esc(f.name)}">下载</button></div>
      </div>`);
    });
    return `<div class="goal-delivery"><b>本次交付 · ${rows.length} 项</b>${rows.slice(0,4).join("")}
      ${rows.length>4?`<details data-dkey="files-${g.id}" ${openDetails.has("files-"+g.id)?"open":""}><summary>其余 ${rows.length-4} 项</summary>${rows.slice(4).join("")}</details>`:""}</div>`;
  }

  function deliveryEvidence(parts,g,final){
    return `<details class="goal-evidence" data-dkey="proof-${g.id}" ${openDetails.has("proof-"+g.id)?"open":""}>
      <summary>核对验收依据 · ${esc(final.actor)} 总验收</summary>
      ${parts.map(({result:r,proof})=>`<div class="goal-proof">
        ${r?`<b>${esc(r.author)} · ${esc(r.title)}</b><div>${esc(r.reviewerText)}</div>
          ${r.byUser?`<div>采纳理由：${esc(r.decision)}</div>`:r.review?criteriaHtml(r.review):""}`:""}
        <div>总验收依据：${esc(proof||"无记录")}</div></div>`).join("")}
    </details>`;
  }

  function copyDelivery(b){
    const g=chosenGoal(b);
    if(g.stage==="已答复")return copy(g.summary,"已复制完整答复");
    const final=ticketById(b,g.final);
    const lines=[g.title,final.reply,`使用方法：${final.usage}`,`限制与未验证项：${final.limits}`,`总验收：${final.actor}`];
    if(final.browserCheck)lines.push("浏览器验收 · "+final.browserCheck.summary);
    if(final.webCheck)lines.push(`网页静态检查${final.browserCheck?"":"（未运行网页）"}：${final.webCheck.summary}${final.webCheck.site?" 入口：site/index.html":""}`);
    for(const {result:r,proof} of deliveredParts(g,final,resultList(b))){
      if(r)lines.push(`${r.author} · ${r.files.map(f=>f.name).join("、")||r.title} · ${r.reviewerText}`);
      lines.push(`总验收依据：${proof||"无记录"}`);
    }
    return copy(lines.join("\n"),"已复制交付摘要");
  }

  function versionLinks(b,g,results){
    const prev=b.goals.find(x=>x.id===g.basedOn);
    const children=b.goals.filter(x=>x.basedOn===g.id);
    if(!prev&&!children.length)return "";
    const link=(x,label)=>`<button class="goal-owner" data-version="${esc(x.id)}">${label} · ${esc(firstLine(x.title,48))}（${esc(x.stage)}）</button>`;
    const previous=prev&&ticketById(b,prev.final);
    const showDiff=previous&&g.stage==="已交付";
    let comparison="";
    if(showDiff){
      const files=x=>results.filter(r=>x.works.includes(r.id)).flatMap(r=>r.files.map(f=>({...f,author:r.author,id:r.id})));
      const old=files(prev),current=files(g);
      // Compare multisets, so two authors using the same filename cannot mask a change.
      const unmatched=[...old],same=[];
      const changed=current.filter(f=>{
        const i=unmatched.findIndex(o=>o.name===f.name&&o.sha256&&o.sha256===f.sha256);
        if(i===-1)return true;
        same.push([unmatched.splice(i,1)[0],f,"未变"]);
        return false;
      });
      // 按文件配对显示，不能按交付人或交付顺序对齐。重名且剩余多份时不猜测对应关系。
      const pairs=[];
      for(const name of new Set([...changed,...unmatched].map(f=>f.name))){
        const a=unmatched.filter(f=>f.name===name),c=changed.filter(f=>f.name===name);
        if(a.length===1&&c.length===1)pairs.push([a[0],c[0],"已修改"]);
        else{
          a.forEach(f=>pairs.push([f,null,c.length?"有差异":"移除"]));
          c.forEach(f=>pairs.push([null,f,a.length?"有差异":"新增"]));
        }
      }
      const row=([a,c,status])=>{
        const side=(f,label)=>f?`<div class="version-file"><span><small>${label} · </small>${esc(f.name)} · ${esc(f.author)}</span>${previewButton(f.id,f.name)}</div>`:'<div class="version-blank"></div>';
        return `<div class="version-pair"><div class="version-kind"><b>${status}</b>${a&&c&&status!=="未变"?`<button class="btn" data-diff="${esc(a.id)}" data-current="${esc(c.id)}" data-file="${esc(c.name)}" aria-label="查看改动 · ${esc(c.name)}">查看改动</button>`:""}</div>
          ${side(a,"上一版")}${side(c,"本次交付")}</div>`;
      };
      comparison=`<details data-dkey="diff-${g.id}" ${openDetails.has("diff-"+g.id)?"open":""}><summary>对照上一版 · ${changed.length||unmatched.length?"文件有变化":"文件一致"}</summary>
        <div class="version-compare"><div class="version-pair"><div><b>上一版</b><p>${esc(prev.summary)}</p></div><div><b>本次交付</b><p>${esc(g.summary)}</p></div></div>
        ${pairs.concat(same).map(row).join("")}</div>
        <p class="sub">按文件名和内容核对。多个同名文件无法一一对应时，请分别预览。</p></details>`;
    }
    return `<div class="goal-versions">${prev?link(prev,"查看上一版"):""}${children.map(x=>link(x,"查看修改版")).join("")}</div>${comparison}`;
  }

  async function readInputs(files){
    const inputs=Object.create(null);
    for(const f of files){
      if(Object.hasOwn(inputs,f.name))throw Error("资料不能重名");
      try{inputs[f.name]=new TextDecoder("utf-8",{fatal:true}).decode(await f.arrayBuffer());}
      catch{throw Error(f.name+" 无法作为 UTF-8 文本读取");}
    }
    return inputs;
  }

  const revisionDrafts=new Map();
  async function reviseGoal(g){
    const {dialog,close}=staffDialog("staff-revise","基于这次交付继续修改","取消");
    const body=dialog.querySelector(".staff-preview-body");
    body.innerHTML='<p role="status">正在核对原始资料和交付文件…</p>';
    let info;
    try{info=await call("revisionInfo",{id:g.id});}
    catch(e){
      if(dialog.open)body.innerHTML=`<p class="staff-warn" role="alert">无法读取上一版：${esc(errText(e))}</p>`;
      return;
    }
    if(!dialog.open)return;
    const saved=revisionDrafts.get(g.id);
    body.innerHTML=`<div class="revision-form"><details class="revision-source"><summary>沿用目标 · ${esc(firstLine(g.title,54))}</summary><p>${esc(info.goal)}</p></details>
      <div class="field"><label for="revisionText">这次要改什么？</label>
        <textarea id="revisionText" maxlength="12000" rows="3" placeholder="例如：保留原始明细，增加一列金额占比，并核对合计是否为 100%。"></textarea></div>
      <div class="revision-pick"><b>沿用资料</b><button class="btn" id="revisionAll">取消全选</button></div>
      <div class="revision-choices">${info.files.map((f,i)=>`<label><input type="checkbox" value="${i}" ${!saved||saved.keep.includes(f.key)?"checked":""}>
        <span>${esc(f.name)}<small>${f.author?`上一版 · ${esc(f.author)}`:"原始资料"} · ${esc(sizeText(f.size))}</small></span></label>`).join("")}</div>
      <div class="staff-itemact"><input id="revisionFiles" type="file" hidden multiple><button id="revisionAttach" class="btn">补充资料</button>
        <span class="sub" id="revisionAdded"></span><button class="btn" id="revisionClear" hidden>清空补充</button></div>
      <p class="sub" id="revisionCount"></p>
      <p class="sub">历次要求和所选资料将发给团队使用的模型。重新分工和验收可能消耗额度，原版保留。</p></div>
      <div class="revision-footer"><div class="staff-warn" role="alert" id="revisionError"></div>
      <button class="btn primary" id="revisionSend">发送修改要求</button></div>`;
    const find=sel=>body.querySelector(sel);
    const input=find("#revisionText"),sendBtn=find("#revisionSend"),error=find("#revisionError");
    const picker=find("#revisionFiles"),checks=[...body.querySelectorAll('.revision-choices input')];
    const selected=()=>checks.filter(c=>c.checked).map(c=>info.files[Number(c.value)]);
    let added=saved?.added||[];
    input.value=saved?.text||"";
    const update=()=>{
      const kept=selected(),all=[...kept,...added];
      const bytes=all.reduce((n,f)=>n+f.size,0);
      const keys=[...kept.map(f=>f.key),...added.map(f=>f.name)];
      const problem=lastState.paused?"团队已暂停，请先恢复团队。":!lastState.lead||namesOf().length<2?"需要主 AI 和一位执行成员，请先补齐团队。":
        all.length>20||bytes>120000?"最多 20 份、共 120 KB，请减少所选资料。":
        new Set(keys).size<all.length?"资料重名，请取消勾选旧文件或重命名新附件。":"";
      find("#revisionCount").textContent=`将发送 ${all.length} 份资料 · ${sizeText(bytes)}（最多 20 份、120 KB）`;
      find("#revisionAll").textContent=kept.length===checks.length?"取消全选":"全选";
      find("#revisionAdded").textContent=added.map(f=>f.name).join("、");
      find("#revisionClear").hidden=!added.length;
      error.textContent=problem;
      sendBtn.disabled=!!problem||!input.value.trim();
      revisionDrafts.set(g.id,{text:input.value,keep:kept.map(f=>f.key),added});
    };
    find("#revisionAttach").onclick=()=>picker.click();
    find("#revisionClear").onclick=()=>{added=[];update();};
    find("#revisionAll").onclick=()=>{const all=checks.every(c=>c.checked);checks.forEach(c=>c.checked=!all);update();};
    body.oninput=update;
    picker.onchange=()=>{
      added=added.concat([...picker.files]);
      picker.value="";
      update();
    };
    update();
    input.focus();
    sendBtn.onclick=async()=>{
      if(busy||sending){error.textContent="上一个操作还在处理，请稍候。";return;}
      const keep=selected().map(f=>f.key),text=input.value.trim();
      busy=true;
      const controls=[...dialog.querySelectorAll("input,textarea,button")];
      controls.forEach(c=>c.disabled=true);
      sendBtn.textContent="发送中…";
      try{
        const inputs=await readInputs(added);
        const next=await call("plan",{text,managed:true,task:info.task,basedOn:g.id,keep,inputs});
        revisionDrafts.delete(g.id);
        close();
        composeOpen=false;
        selectGoal(next.goals[0].id);
        apply(next);
        view.querySelector(".goal-panel")?.scrollIntoView({block:"nearest"});
        toast("已交给团队修改，上一版已保留");
      }catch(e){
        error.textContent="发送失败："+errText(e);
        controls.forEach(c=>c.disabled=false);
        sendBtn.textContent="重新发送";
      }finally{busy=false;}
    };
  }

  function handling(b,t){
    if(t.status!=="pending")return status[t.status]||t.status;
    const load=b.workload?.[t.actor],duty=b.duty?.[t.actor];
    if(load?.current===t.id)return "处理中";
    if(b.paused)return "已暂停";
    if(duty&&!duty.enabled)return "值守已停用";
    if(duty&&duty.used>=duty.limit)return "今日额度已用完";
    const position=load?.queue.indexOf(t.id)??-1;
    if(!b.residents?.includes(t.actor))return position>=0?`等待上线 · 排队第 ${position+1} 位`:"等待上线";
    return position>0||position===0&&load.state==="busy"?`排队第 ${position+1} 位`:"等待接单";
  }

  function predecessors(b,w){
    if(!w?.needs?.length)return [];
    if(w.upstreamIds)return w.upstreamIds.map(id=>ticketById(b,id)).filter(Boolean);
    const goal=goalByTicket.get(w.id);
    const works=goal?.works.map(id=>ticketById(b,id))||[];
    return w.needs.map(group=>works.find(t=>t?.group===group)).filter(Boolean);
  }

  function handoffHtml(b,t){
    const work=t.kind==="review"?ticketById(b,t.parent):t;
    const parts=predecessors(b,work);
    if(!parts.length)return "";
    return `<div class="staff-meta">前置分项 · ${parts.map(p=>{
      const files=p.status==="accepted"?Object.keys(p.artifacts||{}).join("、"):"";
      return `<button class="goal-owner" data-find="${esc(p.id)}">${esc(p.actor)} · ${esc(files||firstLine(p.text,44))}</button>`;
    }).join(" / ")}</div>`;
  }

  // 只展示每个分项的当前执行单；复核中定位到实际复核人，而不是已提交的作者。
  function workProgress(b,g,waiting){
    if(!g.auto||!g.total||g.stage==="已交付"||g.passed===g.total)return "";
    const reviews=new Map(waiting.filter(t=>t.kind==="review").map(t=>[t.parent,t]));
    const works=g.works.map(id=>ticketById(b,id));
    const pending=works.filter(w=>w.status==="waiting").length;
    const items=works.sort((a,c)=>(a.status==="waiting")-(c.status==="waiting")).map(w=>{
      const review=reviews.get(w.id),t=review||w;
      const label=review?`${w.actor} 已提交 → ${review.actor} 复核`:w.actor+" · 执行";
      const state=w.status==="accepted"?"已通过":handling(b,t);
      const parts=predecessors(b,w);
      const outstanding=parts.filter(p=>p.status!=="accepted");
      const obligation=p=>{
        const check=reviews.get(p.id);
        if((check||p).status==="blocked")return `${(check||p).actor} 恢复${check?"复核":"执行"}`;
        if(p.status==="decision")return `你裁决 ${p.actor} 的成果`;
        if(check)return `${check.actor} 复核 ${p.actor} 的成果`;
        return `${p.actor} 交付`;
      };
      const handoff=!parts.length?"":w.status==="waiting"?`${outstanding.length?"等 "+outstanding.map(obligation).join("、"):"准备交接"} · 已通过 ${parts.length-outstanding.length}/${parts.length}`:
        w.upstreamIds?`前置文件来自 ${parts.map(p=>p.actor).join("、")}`:"";
      return `<button class="goal-work" data-state="${esc(t.status)}" data-find="${esc(t.id)}">
        <span>${esc(firstLine(w.text,70))}${handoff?`<small>${esc(handoff)}</small>`:""}</span>
        <span>${esc(label)}${w.attempt>1?` · 第 ${esc(w.attempt)} 次`:""} · <b>${esc(state)}</b>${review?esc(reviewShift(review)):""}</span>
      </button>`;
    });
    return `<div class="goal-worklist" aria-label="当前分工">${pending?`<p>有 ${pending} 项在等前置复核，文件通过后会自动交接。</p>`:""}${items.join("")}</div>`;
  }

  function goalPicker(b,g){
    return `<select id="goalPicker" aria-label="切换目标">${b.goals.map((x,i)=>`<option value="${esc(x.id)}" ${x.id===g.id?"selected":""}>${b.goals.length-i} · ${esc(projectLabel(x))}${esc(x.stage)} · ${esc(firstLine(x.title,42))}</option>`).join("")}</select>`;
  }

  const projectNames=new Map();
  function projectLabel(g){
    return workspace&&projectNames.has(g?.projectKey)?projectNames.get(g.projectKey)+" · ":"";
  }

  function goalNav(b,g,resultsButton){
    const numbers=new Map(b.goals.map((x,i)=>[x.id,b.goals.length-i]));
    return `<nav class="goal-nav panel" aria-label="我的目标">
      <div class="goal-nav-title"><b>我的目标</b><span>${b.goals.length}</span></div>
      <div class="goal-nav-list">${b.goals.map(x=>{
        const previous=numbers.get(x.basedOn);
        const tag=x.stage==="已交付"?"ready":["受阻","待裁决"].includes(x.stage)?"stuck":"";
        return `<button data-select-goal="${esc(x.id)}" aria-current="${x.id===g.id}" title="${esc(firstLine(x.title,160))}">
          <span><em>${numbers.get(x.id)}${previous?` · 改自 ${previous}`:""}</em><small class="${tag}">${esc(x.stage)}</small></span>
          <b>${esc(projectLabel(x))}${esc(firstLine(x.title,60))}</b>
        </button>`;
      }).join("")}</div>
      ${goalPicker(b,g)}${resultsButton}
    </nav>`;
  }

  function goalPanel(b,results){
    if(!b.goals?.length)return "";
    const g=chosenGoal(b);
    const rows=g.ids.map(id=>ticketById(b,id)).filter(Boolean);
    const latest=ticketById(b,g.final);
    const waiting=g.active.map(id=>ticketById(b,id)).filter(t=>t.status!=="waiting");
    const stuck=waiting.find(needsAction)||waiting.find(x=>x.status==="blocked");
    const done=g.stage==="已交付";
    const siteReady=hasSite(b,g);
    const parts=done?deliveredParts(g,latest,results):[];
    const motion=!waiting.length?"":b.paused?"团队已暂停":waiting.some(needsAction)?"等你处理":
      stuck?"等待恢复":waiting.some(t=>b.workload?.[t.actor]?.current===t.id)?"处理中":
      waiting.some(t=>!b.residents?.includes(t.actor))?"等待成员上线":"等待接单";
    const archived=b.portfolio?.some(p=>p.key===g.projectKey&&p.archived);
    const canAdopt=!archived&&!g.auto&&rows[0].managed&&!["已答复","已停止","部分停止"].includes(g.stage);
    const line=t=>{
      const who=esc(t.webAuto?"工作台":t.actor);
      const kind=esc(types[t.kind]||t.kind);
      const brief=t.reason||t.reply||t.feedback||t.text;
      const verdict={pass:"通过",change:"退回修改",escalate:"升级处理"}[t.verdict];
      const outcome=t.status==="done"&&verdict?verdict:handling(b,t);
      return `<button class="goal-step" data-find="${esc(t.id)}"><time>${esc(timeText(t.updated||t.at))}</time>
        <span><strong>${who} · ${kind}${t.attempt>1?" · 第 "+t.attempt+" 次":""}</strong> · ${esc(outcome)}<br>${esc(firstLine(brief,115))}</span></button>`;
    };
    const worklist=workProgress(b,g,waiting);
    const progress=waiting.map(t=>{
      if(t.webAuto||worklist&&["work","review"].includes(t.kind))return "";
      return `<button class="goal-owner" data-find="${esc(t.id)}">${esc(t.actor)} · ${esc(types[t.kind])} · ${esc(handling(b,t))}</button>`;
    }).join("");
    const revision=waiting.find(t=>t.feedback);
    const next=browserStuck(stuck)?(webRetryAuthor(stuck)?"浏览器验收未通过，自动返修已停止。可修正验收步骤并重跑（不消耗作者次数），或再让原作者修一次。":"浏览器验收未通过，自动返修已停止。可修正验收步骤并重跑，或终止本组后重新提交目标。"):
      stuck?.webAuto?(webRetryAuthor(stuck)?"自动返修已停止。可以再让原作者修一次，这会消耗调用额度。":"自动返修已停止。请终止本组，明确文件名和接口后重新提交目标。"):
      stuck?stuck.reason:revision&&latest?.webAuto?`等待 ${revision.actor} 修正并重新交付，无关分项保留。`:
      revision?"整改要求 · "+revision.feedback:done?latest.reply:g.stage==="分项通过"?"各分项已验收，尚未进行整体验收。":
      latest?.status==="waiting"&&latest.testBrowser?"工作台正在用 Chrome 验证预设操作，结束后再提交主 AI。":
      g.stage==="总验收"?"下一步由主 AI 对照原始目标，检查所有分项能否配合使用。":
      g.stage==="规划"?"等待主 AI 明确验收标准并安排执行，必要时先组织讨论。":
      g.stage==="讨论"?"正在收集独立意见，汇总后由主 AI 决定下一步。":
      g.stage==="复核"?"由非作者检查交付文件和逐项证据。":g.summary;
    const title=firstLine(g.title,workspace?85:160);
    const goalNumber=b.goals.length-b.goals.indexOf(g);
    return `<section class="panel goal-panel" aria-label="目标进展">
      ${workspace?`<div class="goal-caption">${esc(projectLabel(g))}目标 ${goalNumber}${g.basedOn?" · 修改版":""}${portfolio?.moveButton(g)||""}</div>`:
        `<div class="goal-toolbar"><b>目标进展</b>${goalPicker(b,g)}</div>`}
      <h2>${esc(title)}</h2>
      ${portfolio?.context(g)||""}
      ${workspace&&title!==rows[0].text?`<details class="goal-request" data-dkey="request-${g.id}" ${openDetails.has("request-"+g.id)?"open":""}><summary>查看完整要求</summary><p>${esc(rows[0].text)}</p></details>`:""}
      <div class="goal-strip"><span class="chip ${stuck?"danger":done?"done":"stage"}">${esc(g.stage)}</span>
        ${g.total?`<progress max="${g.total}" value="${g.passed}"></progress><span>${g.passed} / ${g.total} 分项通过</span>`:""}
        ${motion?`<span>${motion}</span>`:""}</div>
      ${done?`<div class="goal-site">${siteReady?`<button class="btn primary" data-site-zip="${g.id}">下载网页成品</button>`:`<button class="btn primary" data-goal-zip="${g.id}">下载本目标交付包</button>`}
        ${archived?"":'<button class="btn" data-revise>继续修改</button>'}
        ${siteReady?`<span>解压后保留整个 site 文件夹。${latest?.browserCheck?.ok?"浏览器只验证了预设步骤。":"工作台未运行网页。"}请检查代码后再打开 <b>site/index.html</b>。</span>`:""}</div>`:""}
      ${rows.filter(t=>t.kind==="final"&&t.pythonCheck).map(t=>{
        const result=t.pythonCheck.ok?"通过":t.verdict==="change"?"未通过，已退回":"未通过";
        return `<p class="${t.pythonCheck.ok||t!==latest?"sub":"staff-warn"}"><b>Python 联合测试 · 第 ${esc(t.attempt)} 轮 · ${result}</b>　${esc(t.pythonCheck.summary)}</p>`;
      }).join("")}
      ${rows.filter(t=>t.kind==="final"&&t.browserCheck).map(t=>{
        const check=t.browserCheck;
        const status=check.ok?"通过":check.unavailable?"未完成":t.verdict==="change"?"已退回":"未通过";
        const steps=t.browserSteps.map(s=>s.fill?"填写 #"+s.fill+" 为 "+s.value:s.click?"点击 #"+s.click:"检查 #"+s.expect+" 显示 "+s.text);
        return `<details class="goal-web ${!check.ok&&t===latest?"staff-warn":"sub"}" data-dkey="browser-${t.id}" ${openDetails.has("browser-"+t.id)?"open":""}>
          <summary><b>浏览器验收 · 第 ${esc(t.attempt)} 轮 · ${status}</b>　${esc(check.summary)}</summary>
          <ol>${steps.map(s=>`<li>${esc(s)}</li>`).join("")}</ol>
          ${(check.runs||[]).map(r=>`<p>${esc(r.width)}px · 通过 ${esc(r.passed.length)} / ${steps.length} 步　${esc(r.error)}</p>`).join("")}
        </details>`;
      }).join("")}
      ${rows.filter(t=>t.kind==="final"&&t.webCheck).map(t=>{
        const {ok,summary,partial}=t.webCheck;
        const author=t.verdict==="change"&&ticketById(b,t.target)?.actor;
        const result=ok===null?"未检查":ok?(partial?"部分检查通过":"通过"):author?`已退回给 ${author}`:"未通过";
        return `<p class="goal-web ${ok===false&&t===latest?"staff-warn":"sub"}"><b>网页静态检查 · 第 ${esc(t.attempt)} 轮 · ${esc(result)}</b>　${esc(summary)}${t===latest&&!siteReady&&!t.testBrowser?"<br>工作台未运行网页，交互效果仍需验证。":""}</p>`;
      }).join("")}
      ${worklist}
      ${next?`<p class="goal-summary">${esc(next)}</p>`:""}
      ${stuck?.kind==="plan"&&stuck.managed&&Object.keys(b.people).length>1&&Object.keys(b.people).every(n=>{
        const c=capabilitiesOf(b,n);
        return c?.read===false&&c.run===false&&c.write===false;
      })?'<p class="sub">成员仍能交付完整代码和文档，由工作台保存。需要修改本机项目或实际运行测试时，才需要相应权限。</p>':""}
      ${stuck?.timeout&&g.auto&&!stuck.recoveries?'<p class="sub">原员工重新上线且空闲后可自动续办一次，未转交的执行任务也会寻找合适的替补。</p>':""}
      ${done?`<p><b>使用方法</b>　${esc(latest.usage)}</p><p class="sub"><b>限制与未验证项</b>　${esc(latest.limits)}</p>`:""}
      ${done?deliveryFiles(parts,g):""}
      <div class="goal-actions">${progress}
        ${clarifyHtml(stuck)}
        ${stuck?.webAuto?retryHtml(stuck):""}
        ${canAdopt?`<button class="btn" data-adopt-goal="${g.id}">启用自动推进</button>`:""}
        ${siteReady||(!g.auto&&g.stage==="分项通过")?`<button class="btn${siteReady?"":" primary"}" data-goal-zip="${g.id}">${siteReady?"下载完整包（含验收记录）":"仅下载已验收分项"}</button>`:""}
        ${done||g.stage==="已答复"&&next?`<button class="btn" data-copydelivery>${done?"复制交付摘要":"复制完整答复"}</button>`:""}
      </div>
      ${versionLinks(b,g,results)}
      ${done?deliveryEvidence(parts,g,latest):""}
      <details data-dkey="goal-${g.id}" ${openDetails.has("goal-"+g.id)?"open":""}><summary>查看完整过程 · ${rows.length} 条记录</summary>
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
    const online=names.filter(n=>{
      const v=Number(presence[n]);
      return b.residents?.includes(n)&&Number.isFinite(v)&&v>=0&&v<=ONLINE_SECONDS;
    }).length;
    const loads=Object.values(b.workload||{});
    const ready=loads.filter(x=>x.state==="queued").length;
    const queued=loads.reduce((sum,x)=>sum+queuedCount(x),0);
    const capacity=loads.length?` · 忙碌 ${loads.filter(x=>x.state==="busy").length} · 空闲 ${loads.filter(x=>x.state==="idle").length}${ready?" · 待接单 "+ready:""}${queued?" · 排队 "+queued:""}`:"";
    const todo=tickets.filter(t=>["pending","blocked","decision"].includes(t.status)).length;
    const goal=chosenGoal(b);
    const scope=focusGoal&&goal?new Set(goal.ids):null;
    const results=resultList(b);
    const pkg=(b.package&&typeof b.package==="object")?b.package:{ready:false};
    const options=(typeof openTasks==="function"?openTasks(p):[]).map(t=>
      `<option value="${esc(t.id)}">${esc(t.title)}</option>`).join("");
    const compact=!!(workspace&&goal);
    const resultsButton=`<button class="btn" id="openResults" title="查看全队通过复核的分项，含历史版本">${compact?"分项归档":"正式成果"} <span class="staff-badge ${results.length?"has":""}">${results.length}</span></button>`;
    const packageButton=results.length?`<button class="btn" id="openPackage" title="${pkg.ready?(pkg.stale?"有新验收的成果未纳入，重新整理会更新交付包":"团队总包：全队分项归档，可能包含历史版本"):"把全部已验收成果整理成一个文件夹（README + 清单 + 文件）"}">${pkg.ready?"团队总包":"汇编全队成果"}${pkg.ready&&pkg.stale?' <span class="staff-badge has">!</span>':""}</button>`:"";
    const header=`<section class="panel staff-top">
      <div class="staff-topmain">
        <span class="chip ${b.paused?"danger":"stage"}">${b.paused?"已暂停":personal?"独立团队":"项目团队"}</span>
        <span class="staff-count">${names.length} 人 · 常驻 ${online}${capacity||" · 待处理 "+todo}</span>
        <span class="staff-count">主 AI · ${lead?esc(lead):"待定"}</span>
      </div>
      <div class="staff-topact">
        ${!workspace?packageButton:""}${compact?"":resultsButton}
        ${workspace?`<button class="btn" id="manageTeam" aria-controls="teamManagement" aria-expanded="${manageOpen}">${manageOpen?"收起管理":"团队管理"}</button>`:""}
        <button class="btn ${!hireOpen&&names.length<2?"primary":""}" id="staffHireBtn" aria-expanded="${hireOpen?"true":"false"}">${hireOpen?"收起邀请":"邀请员工"}</button>
        ${compact?`<button class="btn primary" id="newGoal" aria-controls="composer" aria-expanded="${composeOpen}">${composeOpen?"收起编辑":composerLabel()}</button>`:""}
      </div>
    </section>
    ${b.warning?`<p class="staff-warn">同步异常 · ${esc(b.warning)}</p>`:""}
    ${b.serverStale?`<div class="staff-warn staff-stale" role="status"><span>工作台运行的是旧代码（仓库已更新，重启后新功能才生效）。</span><button class="btn" id="restartServer">重启并更新</button></div>`:""}
    ${attentionHtml(b,tickets)}
    ${hirePanel(b,tools)}`;
    const composer=`<section class="panel staff-compose" id="composer" ${compact&&!composeOpen?"hidden":""}>
      ${portfolio?.composer(draftProject)||""}
      <div class="field staff-taskfield" ${personal?'style="display:none"':""}>
        <label for="staffTask">关联任务</label>
        <select id="staffTask"><option value="">项目级讨论</option>${options}</select>
      </div>
      <div class="field">
        <label for="staffText">${compact?"新目标或提问":"交代目标"}</label>
        <div class="staff-inputwrap">
          <textarea id="staffText" rows="3" maxlength="12000" placeholder="想完成什么？要交付哪些文件，怎样才算通过？团队将分工、执行并复核。"></textarea>
          <div class="staff-suggest" id="staffSuggest" hidden></div>
        </div>
      </div>
      ${workspace?exampleButtons():""}
      <div class="staff-itemact">
        <input type="file" hidden multiple id="teamFiles">
        <button class="btn" id="pickInputs">附上资料</button>
        <span class="sub" id="inputNames"></span>
        <button class="btn" id="clearInputs" hidden>清空</button>
      </div>
      ${b.browserChecks?`<label class="staff-auto"><input type="checkbox" id="testBrowser" ${testBrowser?"checked":""}> 总验收前用 Chrome 实测网页</label>
      <p class="sub" id="browserScope" ${testBrowser?"":"hidden"}>仅对可信网页开启。会在本机临时浏览器中运行交付代码。主 AI 预先指定输入、点击和文本检查，工作台在桌面与窄屏分别验证，未通过不能交付。</p>`:(b.browserEnv&&b.browserEnv.reason?`<p class="sub" id="browserUnavailable">浏览器验收不可用：${esc(b.browserEnv.reason)}</p>`:"")}
      ${b.pythonChecks?`<label class="staff-auto"><input type="checkbox" id="testPython" ${testPython?"checked":""}> 总验收前运行 Python 联合测试</label>
      <p class="sub" id="pythonScope" ${testPython?"":"hidden"}>仅本次目标。支持多个纯函数模块和多个 test_*.py 断言脚本，合计最多 12 个文件，限制语法和资源。请仅用于可信任务。失败会阻止交付。</p>`:""}
      <p class="sub">可附 UTF-8 文本、代码或 CSV，共 120 KB。发送后资料将交给团队使用的模型，请先移除敏感信息。</p>
      <div class="staff-actions">
        <span class="staff-intent plan" id="staffIntent">交给主 AI</span>
        <span class="staff-hintsline">@ 指定员工 · /讨论 召集全员${workspace?" · ⌘/Ctrl + Enter 发送":""}</span>
        <button class="btn primary" id="staffSend" aria-describedby="sendReason" disabled>发送</button>
      </div>
      <div class="staff-next" hidden><span id="sendReason" role="status"></span>
        <button class="btn" id="askLead" hidden>改为单独提问</button>
        <button class="btn" id="inviteNext" hidden>邀请成员</button>
      </div>
      <div class="staff-slash" id="staffSlash" hidden>/讨论 召集全员</div>
    </section>`;
    const overview=b.goals?.some(g=>g.auto)?"":overviewHtml(b);
    const inbox=inboxHtml(b,results,goal);
    const feed=`<section class="panel staff-feedpanel">
        <h3>${scope?"本目标":"全部"}工单与对话 · 最新在上
          ${goal?`<button class="btn staff-inlinebtn" id="goalScope" aria-pressed="${!!scope}">${scope?"查看全队":"只看本目标"}</button>`:""}</h3>
        <div class="staff-feed">${feedHtml(scope?{...b,tickets:tickets.filter(t=>scope.has(t.id))}:b)}</div>
      </section>`;
    const management=`<aside ${workspace?`id="teamManagement" aria-label="团队管理" ${manageOpen?"":"hidden"}`:""}>
        <section class="panel"><h3>团队成员 · ${names.length} 人</h3><p class="staff-capacity-note">每人一次处理一项。新文件任务可分给空闲成员；自动复核排队约 10 秒后，可由空闲的非作者接手。</p><div class="sbody">${memberCards(b,names)}</div></section>
        ${Array.isArray(b.residents)?`<details class="panel staff-inspection" data-dkey="inspection" ${openDetails.has("inspection")?"open":""}><summary>主动巡检 · ${b.proactiveEnabled===false?"已关闭":"已开启"}</summary><div class="sbody">
          <label class="staff-auto"><input type="checkbox" id="initiative" ${b.proactiveEnabled!==false?"checked":""}> 空闲时检查新成果</label>
          <p class="sub">每天最多发起一次，优先请另一位员工找遗漏、复查协作流程。巡检也会调用模型，报告交主 AI 验收。</p>
          ${Array.isArray(b.findings)?`<label class="staff-auto"><input type="checkbox" id="followups" ${b.followups?"checked":""}> 自动验证巡检发现</label>
          <p class="sub">每天最多追加一次验证，需开启巡检。由巡检人以外的员工核查，主 AI 复核。会额外调用模型。关闭后不再派发新验证或修复。</p>
          <label class="staff-auto"><input type="checkbox" id="repairs" ${b.repairs?"checked":""}> 已证实的问题自动生成修复副本</label>
          <p class="sub">需同时开启巡检和验证。每天最多派发一次，由验证人以外的员工修复，主 AI 复核。保留原件，不自动应用修改。</p>`:""}
          <p class="staff-auto-state">${b.proactiveEnabled===false?"已关闭，已派发的任务可单独终止":b.paused?"随团队暂停":!b.residents?.includes(lead)||b.residents.length<2?"需要主 AI 和至少一位员工使用新版常驻值守":"值守已就绪"}${b.lastInspection?" · 最近派发 "+esc(b.lastInspection):""}</p>
        </div></details>`:'<section class="panel"><h3>工作台待更新</h3><div class="sbody">重新打开 start-task-center.cmd 后可使用员工工作区和主动巡检。</div></section>'}
        <section class="panel"><h3>系统动态</h3><div class="sbody staff-log">${logHtml(events)}</div></section>
        <section class="panel"><h3>团队设置</h3><div class="sbody">
          <button class="btn" id="toggle">${b.paused?"恢复团队":"暂停团队"}</button>
          ${workspace?packageButton:""}
          <p class="sub">暂停只停止收新回复，不撤销已有待办。每项工作最多交付三次，仍未通过就交给你裁决。</p>
        </div></section>
      </aside>`;
    const panel=goalPanel(b,results),brief=teamBrief(b);
    if(!workspace)return `${header}${brief}${panel}${composer}${overview}${inbox}
      <div class="staff-grid" ${!names.length&&!tickets.length&&!events.length&&!b.paused?"hidden":""}>${feed}${management}</div>`;
    const top=header+management;
    if(!compact)return top+composer+brief+overview+inbox+(tickets.length?feed:"");
    return `${top}<div class="goal-space">${goalNav(b,goal,resultsButton)}
      <div class="goal-main">${composer}${panel}${brief}${overview}
        <details class="goal-activity panel" data-dkey="activity" ${openDetails.has("activity")?"open":""}>
          <summary>工单与对话 · ${scope?"本目标":"全队"} ${scope?scope.size:tickets.length} 条</summary>
          ${feed}${inbox}
        </details>
      </div>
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
      value:el?el.value:draft(),
      start:el?el.selectionStart:0,
      end:el?el.selectionEnd:0,
      textTop:el?.scrollTop||0,
      focus:(active&&active.id&&view.contains(active))?active.id:"",
      navFocus:active?.dataset.selectGoal,
      navCurrent:view.querySelector('[data-select-goal][aria-current="true"]')?.dataset.selectGoal,
      navTop:view.querySelector('.goal-nav-list')?.scrollTop||0,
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
        el.focus({preventScroll:true});
        try{el.setSelectionRange(s.start||0,s.end||0);}catch(e){}
      }
      el.scrollTop=s.textTop;
    }
    if(s.focus==="staffTask"&&sel)sel.focus();
    if(["quickLimit","quickTool","quickTarget","manageTeam","newGoal","goalPicker"].includes(s.focus))view.querySelector("#"+s.focus)?.focus({preventScroll:true});
    const newGoal=view.querySelector("#newGoal");
    if(newGoal&&!composeOpen)newGoal.textContent=composerLabel();
    const nav=view.querySelector(".goal-nav-list");
    if(nav){
      nav.scrollTop=s.navTop;
      const selected=nav.querySelector('[aria-current="true"]');
      if(s.navFocus)selected?.focus({preventScroll:true});
      if(selected&&s.navCurrent!==selected.dataset.selectGoal){
        const top=selected.offsetTop,end=top+selected.offsetHeight;
        if(top<nav.scrollTop)nav.scrollTop=top;
        else if(end>nav.scrollTop+nav.clientHeight)nav.scrollTop=end-nav.clientHeight;
      }
    }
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
    if(!opts.force&&key===lastKey){
      // 外部上报和目录变化只刷新总览和目标提示，保留正在输入的节点、选区和撤销记录。
      if(portfolio&&lastState){
        lastState.portfolio=b.portfolio;
        portfolio.update(lastState);
      }
      return;
    }
    // 只有整页渲染成功后才缓存 key，避免一次异常让同一份数据再也画不出来。
    lastState=b;
    if(hiredNote&&b.people&&b.people[hiredNote.name])hiredNote=null;
    // 页面、工单和交付记录反复按编号引用同一批数据；每次状态更新只建一次索引。
    ticketsById.clear();reviewsByWork.clear();
    for(const t of b.tickets||[]){
      ticketsById.set(t.id,t);
      if(t.kind!=="review")continue;
      if(!reviewsByWork.has(t.parent))reviewsByWork.set(t.parent,[]);
      reviewsByWork.get(t.parent).push(t);
    }
    for(const rows of reviewsByWork.values())rows.sort((a,c)=>stamp(c.updated||c.at)-stamp(a.updated||a.at));
    goalByTicket.clear();
    for(const g of b.goals||[])for(const id of g.ids)goalByTicket.set(id,g);
    if(selectedGoal&&!goalByTicket.has(selectedGoal))selectGoal("");
    const snap=capture();
    projectNames.clear();
    for(const row of b.portfolio||[])if(row.key)projectNames.set(row.key,row.name);
    portfolio?.update(b);
    openDetails=new Set(snap.open);
    if(!b.entry){
      view.innerHTML=emptyHtml();
      restore(snap);
      bindStart();
      const btn=view.querySelector("#createTeam");
      if(btn)btn.onclick=async()=>{
        if(busy){toast("上一个操作还在处理，请稍候");return;}
        const old=btn.textContent;
        btn.disabled=true;btn.textContent="正在创建…";
        const ok=await change("create");
        if(!ok&&btn.isConnected){btn.disabled=false;btn.textContent=old;}
      };
      lastKey=key;
      return;
    }
    // 新团队一个人都没有时直接把入职面板展开；用户手动关过一次就不再抢开。
    if(!Object.keys(b.people||{}).length&&!hireTouched)hireOpen=true;
    view.innerHTML=mainHtml(b);
    syncGoalContext();
    restore(snap);
    bind(b);
    updateIntent();
    const feed=view.querySelector(".staff-feed");
    if(feed&&opts.scroll===0)feed.scrollTop=0;
    if(snap.suggest)updateSuggest();
    lastKey=key;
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
    bindFileActions(dlg,lastState);
    dlg.querySelectorAll("[data-open-goal]").forEach(btn=>btn.onclick=()=>{
      closeDialog();
      composeOpen=false;
      selectGoal(btn.dataset.openGoal);
      renderStaff(lastState,{force:true,scroll:0});
      view.querySelector(".goal-panel")?.scrollIntoView({block:"start"});
    });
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
    const scope=`<p class="staff-warn">这是全队分项归档，可能包含历史版本和还没通过总验收的目标分项。要下载完整成品，请到「正式成果 → 已交付目标」选择对应目标。</p>`;
    if(!pkg.ready){
      return `<header><b>团队总包</b><button class="btn" data-results-close>Esc</button></header>
        <div class="body staff-results-body">
          <div class="formerr" id="packageErr"></div>
          ${scope}
          <div class="staff-pkg-empty">
            <b>把团队成果收进一个文件夹</b>
            <p>整理后会在 <code>.task-center/employees/deliverables/</code> 生成全队归档：</p>
            <ul class="staff-pkg-list">
              <li><code>README.md</code> — 目标、团队与分工、讨论结论、逐项验收记录、<b>未完成或未通过验收的条目</b>、说明与局限</li>
              <li><code>manifest.json</code> — 机器可读清单（每项成果的验收标准、证据、文件大小与 sha256）</li>
              <li><code>files/</code> — 全部已验收成果文件（按 作者-工单 归好，内容原样）</li>
              <li>同目录还有 <code>deliverables.zip</code>，可以直接发压缩包，或复制链接给人下载</li>
            </ul>
            <p class="sub">重新整理会替换上一次生成的总包。${results.length?`当前有 ${results.length} 项已验收成果。`:"当前还没有已验收成果。"}</p>
            <div class="staff-itemact">
              ${results.length?`<button class="btn primary" id="assemblePackage">整理交付包</button>`:`<button class="btn" data-results-close>关闭</button>`}
            </div>
          </div>
        </div>`;
    }
    const files=Array.isArray(pkg.files)?pkg.files:[];
    return `<header><b>团队总包${pkg.results?` · ${pkg.results} 项成果`:""}</b><button class="btn" data-results-close>Esc</button></header>
      <div class="body staff-results-body">
        <div class="formerr" id="packageErr"></div>
        ${scope}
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
    const site=btn.hasAttribute("data-site-zip");
    btn.disabled=true;btn.textContent="打包中…";
    try{
      const r=goalId?await call(site?"sitePackage":"goalPackage",{id:goalId}):await call("package");
      const bin=atob(String(r.b64||""));
      const bytes=new Uint8Array(bin.length);
      for(let i=0;i<bin.length;i++)bytes[i]=bin.charCodeAt(i);
      const blob=new Blob([bytes],{type:"application/zip"});
      const url=URL.createObjectURL(blob);
      const a=document.createElement("a");
      a.href=url;a.download=String(r.name||"deliverables.zip");
      a.click();
      setTimeout(()=>URL.revokeObjectURL(url),30000);
      toast(site?"已开始下载网页成品，解压后查看 site/index.html":"已开始下载交付包压缩包（"+sizeText(r.bytes||0)+"）");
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

  function bindFileActions(root,b){
    root.querySelectorAll("[data-download]").forEach(btn=>btn.onclick=()=>downloadFile(btn));
    root.querySelectorAll("[data-diff]").forEach(btn=>btn.onclick=()=>compareFile(btn));
    root.querySelectorAll("[data-preview]").forEach(btn=>btn.onclick=()=>previewFile(btn));
    root.querySelectorAll("[data-copytext]").forEach(btn=>btn.onclick=()=>{
      const r=resultList(b).find(r=>r.id===btn.dataset.copytext);
      if(r?.text)copy(r.text,"已复制正文");
    });
  }

  function previewTable(table){
    const {header,rows,totalRows,totalColumns}=table;
    const clipped=rows.length<totalRows||header.length<totalColumns;
    return `<div class="staff-table-view"><p>共 ${totalRows} 行数据 · ${totalColumns} 列${clipped?`，表格仅展示前 ${rows.length} 行、${header.length} 列。查看原文或复制可获取完整内容。`:""}</p>
      <div class="staff-table-scroll" tabindex="0"><table><thead><tr>${header.map(c=>`<th scope="col">${esc(c)}</th>`).join("")}</tr></thead>
      <tbody>${rows.map(row=>`<tr>${row.map(c=>`<td>${esc(c)}</td>`).join("")}</tr>`).join("")}</tbody></table></div></div>`;
  }

  function staffDialog(kind,title,label){
    const dialog=document.createElement("dialog");
    dialog.className="staff-preview "+kind;
    dialog.setAttribute("aria-labelledby","previewTitle");
    dialog.innerHTML=`<div class="staff-preview-head"><b id="previewTitle">${esc(title)}</b>
      <button class="btn" data-close>${esc(label)}</button></div><div class="staff-preview-body"></div>`;
    const close=()=>{dialog.close();dialog.remove();};
    const cancel=dialog.querySelector("[data-close]");
    cancel.onclick=close;
    dialog.oncancel=e=>{e.preventDefault();if(!cancel.disabled)close();};
    dialog.onkeydown=e=>e.stopPropagation();
    document.body.append(dialog);
    dialog.showModal();
    return {dialog,close};
  }

  async function compareFile(btn){
    const {diff,current,file:name}=btn.dataset;
    const {dialog}=staffDialog("staff-diff","查看改动 · "+name,"关闭");
    const body=dialog.querySelector(".staff-preview-body");
    body.innerHTML='<p role="status">正在核对两个版本的文件…</p>';
    try{
      const files=await Promise.all([diff,current].map(id=>call("preview",{id,name})));
      if(!dialog.open)return;
      // Trim only common edges. Linear time even with very large, repetitive files.
      const [a,b]=files.map(f=>f.text.split("\n"));
      let start=0,endA=a.length,endB=b.length;
      while(start<endA&&start<endB&&a[start]===b[start])start++;
      while(endA>start&&endB>start&&a[endA-1]===b[endB-1]){endA--;endB--;}
      const section=(label,lines,end)=>{
        const count=end-start;
        const range=count===0?"此处无内容":count===1?`第 ${start+1} 行`:`第 ${start+1}–${end} 行`;
        const text=lines.slice(start,Math.min(end,start+100)).join("\n");
        return `<section><b>${label}</b> · ${range}${count>100?"（仅显示前 100 行）":""}
          ${count?`<pre tabindex="0">${esc(text||"（空行）")}</pre>`:""}</section>`;
      };
      body.innerHTML=`<p>显示从第一处到最后一处改动的原文，中间可能包含未改动的行。</p>
        ${section("上一版",a,endA)}${section("本次交付",b,endB)}`;
    }catch(e){
      if(dialog.open)body.innerHTML=`<p class="staff-warn" role="alert">无法对照：${esc(errText(e))}</p>`;
    }
  }

  function previewFile(btn){
    const id=btn.dataset.preview,name=btn.dataset.file;
    // 独立弹层保留正式成果列表的滚动位置。迟到的响应不能重新打开已关闭的预览。
    const {dialog}=staffDialog("staff-file-preview",name,modalOpen()?"返回正式成果":"关闭");
    const body=dialog.querySelector(".staff-preview-body");
    async function load(){
      body.innerHTML='<p role="status">正在核对交付文件…</p>';
      try{
        const file=await call("preview",{id,name});
        if(!dialog.open)return;
        body.innerHTML=`<div class="staff-preview-actions">
          ${file.table?'<button class="btn" data-toggle>查看原文</button>':""}
          <button class="btn" data-copy>复制完整内容</button><button class="btn" data-save>下载</button>
          <span role="status">文件与交付记录一致</span></div>
          ${file.warning?`<p class="staff-warn">${esc(file.warning)}</p>`:""}
          ${file.table?previewTable(file.table):""}<pre ${file.table?"hidden":""}></pre>`;
        const raw=body.querySelector("pre"),status=body.querySelector("[role=status]");
        raw.textContent=file.text;
        const toggle=body.querySelector("[data-toggle]");
        if(toggle)toggle.onclick=()=>{
          raw.hidden=!raw.hidden;
          body.querySelector(".staff-table-view").hidden=!raw.hidden;
          toggle.textContent=raw.hidden?"查看原文":"查看表格";
        };
        body.querySelector("[data-copy]").onclick=async()=>{
          if(await copy(file.text,"已复制完整内容"))status.textContent="已复制完整内容";
        };
        const save=body.querySelector("[data-save]");
        save.dataset.download=id;
        save.dataset.file=name;
        save.onclick=()=>downloadFile(save,status);
      }catch(e){
        if(!dialog.open)return;
        body.innerHTML=`<p class="staff-warn" role="alert">预览失败：${esc(errText(e))}</p><button class="btn">重新核对</button>`;
        body.querySelector("button").onclick=load;
      }
    }
    load();
  }

  async function downloadFile(btn,status){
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
      if(status)status.textContent="已开始下载";
      toast("已开始下载 "+short);
    }catch(e){
      const msg="下载失败："+errText(e);
      if(status)status.textContent=msg;
      else if(modalOpen())resultsError(msg);
      toast(msg);
    }finally{if(btn.isConnected){btn.disabled=false;btn.textContent=old;}}
  }

  function jumpTo(id,group){
    const g=goalByTicket.get(id)||goalByTicket.get(group);
    if(g&&g.id!==chosenGoal(lastState)?.id){
      // 跳转跨目标时同步上方卡片，已选「只看本目标」则仍然只看目标内工单。
      selectGoal(g.id,focusGoal);
      renderStaff(lastState,{force:true,scroll:0});
    }
    const safe=s=>typeof CSS!=="undefined"&&CSS.escape?CSS.escape(String(s)):String(s).replace(/["\\]/g,"\\$&");
    let target=id?view.querySelector('[data-tid="'+safe(id)+'"]'):null;
    if(!target&&group)target=view.querySelector('[data-gid="'+safe(group)+'"]');
    if(!target&&id)target=view.querySelector('[data-gid="'+safe(id)+'"]');
    if(!target&&focusGoal&&lastState){
      selectGoal(selectedGoal,false);
      renderStaff(lastState,{force:true});
      return jumpTo(id,group);
    }
    if(!target){toast("找不到对应工单");return false;}
    for(let parent=target.parentElement;parent&&parent!==view;parent=parent.parentElement){
      if(parent.tagName==="DETAILS")parent.open=true;
    }
    const feed=target.closest(".staff-feed");
    target.scrollIntoView({block:target.offsetHeight>Math.min(feed?.clientHeight||innerHeight,innerHeight)?"start":"center"});
    if(feed&&feed.offsetHeight<innerHeight)feed.scrollIntoView({block:"nearest"});
    target.tabIndex=-1;
    target.focus({preventScroll:true});
    target.classList.remove("staff-flash");
    void target.offsetWidth;
    target.classList.add("staff-flash");
    return true;
  }

  /* ---------------------------------------------------------------- 交互绑定 */
  function bind(b){
    view.querySelector("#newGoal")?.addEventListener("click",()=>{
      if(!composeOpen&&portfolio&&!ta()?.value.trim()&&!attachments.length&&!testPython&&!testBrowser){
        const key=chosenGoal(b)?.projectKey||"";
        if(key!==draftProject)return startProjectGoal(key);
      }
      showComposer(!composeOpen);
    });
    const target=view.querySelector("#staffProject");
    if(target)target.onchange=()=>{if(busy){target.value=draftProject;return;}startProjectGoal(target.value);};
    view.querySelector("#moveGoal")?.addEventListener("click",()=>portfolio.move(chosenGoal(b).id));
    view.querySelector("#toProject")?.addEventListener("click",()=>portfolio.reveal(chosenGoal(b).projectKey));
    view.querySelector("#projectBrief")?.addEventListener("click",()=>portfolio.report(draftProject));
    view.querySelector("#manageTeam")?.addEventListener("click",()=>showManagement(!manageOpen));
    view.querySelector("[data-copydelivery]")?.addEventListener("click",()=>copyDelivery(b));
    view.querySelector("[data-revise]")?.addEventListener("click",()=>reviseGoal(chosenGoal(b)));
    const pickerGoal=view.querySelector("#goalPicker");
    view.querySelectorAll("[data-version],[data-select-goal]").forEach(btn=>btn.onclick=()=>{
      pickerGoal.value=btn.dataset.version||btn.dataset.selectGoal;
      pickerGoal.onchange();
      if(btn.dataset.version)view.querySelector(".goal-panel")?.scrollIntoView({block:"start"});
    });
    if(pickerGoal)pickerGoal.onchange=()=>{
      composeOpen=false;
      selectGoal(pickerGoal.value);
      if(portfolio&&!busy)switchDraft(chosenGoal(b)?.projectKey||"");
      renderStaff(b,{force:true,scroll:0});
      const space=view.querySelector(".goal-space");
      if(space?.getBoundingClientRect().top<0)space.scrollIntoView({block:"start"});
    };
    const scopeBtn=view.querySelector("#goalScope");
    if(scopeBtn)scopeBtn.onclick=()=>{selectGoal(chosenGoal(b).id,!focusGoal);renderStaff(b,{force:true,scroll:0});};
    view.querySelectorAll("[data-site-zip]").forEach(btn=>btn.onclick=()=>downloadPackage(btn,btn.dataset.siteZip));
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
      showComposer(true);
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
    bindFileActions(view,b);
    const hireBtn=view.querySelector("#staffHireBtn");
    if(hireBtn)hireBtn.onclick=()=>{
      hireTouched=true;
      hireOpen=!hireOpen;
      hireBtn.setAttribute("aria-expanded",hireOpen?"true":"false");
      hireBtn.classList.toggle("primary",!hireOpen&&Object.keys(b.people).length<2);
      hireBtn.textContent=hireOpen?"收起邀请":"邀请员工";
      const panel=view.querySelector("#staffHire");
      if(panel)panel.hidden=!hireOpen;
      syncSendButton();
    };

    view.querySelectorAll("[data-find]").forEach(btn=>btn.onclick=()=>{
      const id=btn.dataset.find;
      const t=ticketById(b,id);
      jumpTo(id,t?t.group:"");
    });
    const test=view.querySelector("#testPython");
    const browser=view.querySelector("#testBrowser");
    function syncChecks(){
      if(test){test.checked=testPython;view.querySelector("#pythonScope").hidden=!testPython;}
      if(browser){browser.checked=testBrowser;view.querySelector("#browserScope").hidden=!testBrowser;}
      syncSendButton();
    }
    if(test)test.onchange=()=>{testPython=test.checked;if(testPython)testBrowser=false;syncChecks();};
    if(browser)browser.onchange=()=>{testBrowser=browser.checked;if(testBrowser)testPython=false;syncChecks();};
    const picker=view.querySelector("#teamFiles"),clear=view.querySelector("#clearInputs");
    const showFiles=()=>{
      view.querySelector("#inputNames").textContent=attachments.map(f=>f.name).join("、");
      clear.hidden=!attachments.length;
      syncSendButton();
    };
    showFiles();
    view.querySelector("#pickInputs").onclick=()=>picker.click();
    picker.onchange=()=>{
      if(!picker.files.length)return;
      const files=attachments.concat([...picker.files]);
      picker.value="";
      if(files.length>20||files.reduce((n,f)=>n+f.size,0)>120000)return toast("最多 20 份资料，共 120 KB");
      if(new Set(files.map(f=>f.name)).size!==files.length)return toast("资料不能重名");
      attachments=files;
      showFiles();
    };
    clear.onclick=()=>{attachments=[];showFiles();};
    view.querySelectorAll("[data-web-retry]").forEach(btn=>btn.onclick=()=>{
      const t=ticketById(lastState,btn.dataset.webRetry);
      retryTicket(t.id,{webTarget:(t.browserCheck||t.webCheck).target},"已退回原作者，修改后将重新复核");
    });
    view.querySelectorAll("[data-browser-steps]").forEach(btn=>btn.onclick=()=>{
      const t=ticketById(lastState,btn.dataset.browserSteps);
      if(!t)return;
      const g=goalByTicket.get(t.id);
      formDialog({title:"修正验收步骤并重跑",
        hint:"只改验收步骤，不消耗作者返工次数：按新步骤对当前已验收的版本重跑本轮总验收。",
        fields:[{type:"textarea",name:"steps",label:"browserSteps（JSON 数组）",required:true,rows:6,
          value:JSON.stringify(t.browserSteps||[]),
          hint:"只有 click / fill+value / expect+text，元素写 id（不加 #），最多 12 步，最后一步必须 expect。",
          placeholder:'[{"fill":"qty","value":"7"},{"click":"calc"},{"expect":"result","text":"14"}]'}],
        submitLabel:"保存并重跑",
        onSubmit:async v=>{
          let steps;
          try{steps=JSON.parse(v.steps);}catch(e){throw Error("不是合法的 JSON："+e.message);}
          const next=await call("retry",{id:t.id,browserSteps:steps});
          apply(next);
          if(g){selectGoal(g.id,focusGoal);renderStaff(lastState,{force:true,scroll:0});}
          view.querySelector(".goal-panel")?.scrollIntoView({block:"nearest"});
          toast("验收步骤已更新，正在重新运行浏览器验收");
        }});
    });
    async function retryTicket(id,extra,message){
      const g=goalByTicket.get(id);
      if(await change("retry",{id,...extra},message)&&g&&g.id!==chosenGoal(lastState)?.id){
        selectGoal(g.id,focusGoal);
        renderStaff(lastState,{force:true,scroll:0});
        view.querySelector(".goal-panel")?.scrollIntoView({block:"nearest"});
      }
    }
    // 代码更新后的前门重启：发给服务端，由登录看护在十几秒内拉起新代码；页面轮询到新状态后刷新。
    async function restartServer(){
      if(busy){toast("上一个操作还在处理，请稍候");return;}
      const btn=view.querySelector("#restartServer");
      busy=true;
      if(btn){btn.disabled=true;btn.textContent="正在重启…";}
      try{
        await call("restartServer",{});
        toast("正在重启工作台，稍候自动刷新…");
        for(let i=0;i<45;i++){
          await new Promise(r=>setTimeout(r,1000));
          try{
            const s=await call("state",{});
            if(s&&s.serverStale===false){location.reload();return;}
          }catch(e){/* 前门正在重启，等下一轮 */}
        }
        toast("45 秒内没有恢复：请检查登录看护，或手动重新启动工作台");
      }catch(e){
        toast("重启失败："+errText(e));
      }finally{
        busy=false;
        if(btn&&btn.isConnected){btn.disabled=false;btn.textContent="重启并更新";}
      }
    }
    const restartBtn=view.querySelector("#restartServer");
    if(restartBtn)restartBtn.onclick=()=>restartServer();
    view.querySelectorAll("[data-retry]").forEach(btn=>btn.onclick=()=>retryTicket(btn.dataset.retry,{},"已重新派发，员工下次值守会处理"));
    view.querySelectorAll("[data-clarify]").forEach(btn=>btn.onclick=()=>{
      const id=btn.dataset.clarify,t=b.tickets.find(x=>x.id===id);
      const g=goalByTicket.get(id);
      formDialog({title:"补充要求再重试",hint:"保留原目标和资料，冲突时以补充为准。发送给团队重新规划，可能消耗额度。",
        fields:[{type:"textarea",name:"clarification",label:"补充范围、资料说明或验收标准",required:true,rows:5,
          value:clarifications.get(id)||"",
          hint:`${g?goalLabel(b,g)+"。":""}受阻原因：${firstLine(t.reason||t.text,140)}`,
          placeholder:"例如：交付完整网页源文件，不直接修改本机项目。注明哪些功能尚未运行验证。"}],
        submitLabel:"发送并重新规划",onSubmit:async v=>{
          const next=await call("retry",{id,...v});
          clarifications.delete(id);
          if(g)selectGoal(g.id,focusGoal);
          apply(next);
          view.querySelector(".goal-panel")?.scrollIntoView({block:"nearest"});
          toast("已保留原资料，等待主 AI 重新规划");
        }});
      const field=document.querySelector('#dialog [data-f="clarification"]');
      field.oninput=()=>clarifications.set(id,field.value);
    });
    const invite=view.querySelector("#staffInvite");
    if(invite)invite.onclick=()=>copy(inviteText(b),"已复制员工邀请，请发给能读写本机文件的 AI 会话");

    const quick=view.querySelector("#quickTeam");
    if(quick){
      const picker=view.querySelector("#quickTool"),input=view.querySelector("#quickLimit");
      const teamSize=view.querySelector("#quickTarget");
      teamSize.onchange=()=>{quickTarget=Number(teamSize.value);};
      picker.onchange=()=>{quickTool=picker.value;};
      input.oninput=()=>{quickLimit=input.value;};
      quick.onclick=()=>{
        if(!input.reportValidity())return;
        const tool=tools.find(t=>t.id===picker.value&&t.available);
        if(!tool)return toast("请重新选择可用工具");
        const target=Number(teamSize.value),count=target-Object.keys(b.people).length,limit=Number(input.value);
        confirmDialog({
          title:`用 ${tool.label||tool.id} 启动 ${count} 名成员？`,
          body:`每位新成员每天最多调用 ${limit} 次，合计 ${count*limit} 次。重试和讨论也计次，按本机日期重置。这不是金额上限。`,
          details:["请先确认工具已登录。接单时资料可能发给模型服务商并产生费用。",
            "工作台重启后会恢复自动接单，可在成员卡停止值守或调整额度。",
            "不会发送当前草稿。已有待办和已开启的巡检可能触发调用。"],
          okLabel:"确认启动自动值守",
          onOk:async()=>{
            if(busy)throw Error("上一个操作还在处理，请稍候");
            busy=true;
            try{
              const next=await call("quickTeam",{tool:tool.id,count,target,limit});
              hireOpen=false;hiredNote=null;quickTarget=2;
              apply(next);
              toast(`已添加 ${count} 名成员，正在验证接单状态`);
            }finally{busy=false;}
          }
        });
      };
    }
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

    view.querySelectorAll("[data-show-member]").forEach(btn=>btn.onclick=()=>{
      showManagement(true);
      const card=[...view.querySelectorAll("[data-member]")].find(el=>el.dataset.member===btn.dataset.showMember);
      card?.scrollIntoView({block:"center"});
      card?.querySelector("[data-duty]")?.focus({preventScroll:true});
    });
    const toggle=view.querySelector("#toggle");
    const resumeTeam=view.querySelector("#resumeTeam");
    if(resumeTeam)resumeTeam.onclick=()=>toggle.click();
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
          body:isDisc?"未回复的意见将停止；已回复的意见保留，主 AI 仍会收到汇总。":"未完成的同组待办将停止接收回复，等待这些成果的后续分项也会停止。已回复的内容保留。",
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
    view.querySelector("#inviteNext").onclick=()=>{
      const panel=view.querySelector("#staffHire");
      if(panel.hidden)hireBtn.click();
      panel.scrollIntoView({block:"nearest"});
      view.querySelector("#staffInvite").focus();
    };
    view.querySelector("#askLead").onclick=()=>{
      const el=ta();
      el.value="@"+b.lead+" "+el.value.trimStart();
      el.dispatchEvent(new Event("input"));
      el.focus();
    };

    const el=ta();
    if(el){bindInput(b,el);bindExamples(el);}
  }

  function bindInput(b,el){
    el.addEventListener("input",()=>{
      draft(el.value);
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
      if(ev.key==="Enter"&&!ev.shiftKey&&!ev.altKey&&(workspace?(ev.metaKey||ev.ctrlKey):(!ev.metaKey&&!ev.ctrlKey))){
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
    syncSendButton();
    if(slash)slash.hidden=!(/^\/(?!讨论)/.test(value));
  }

  function sendProblem(intent){
    const b=lastState;
    if(b?.paused)return "团队已暂停，恢复后可发送。";
    if(intent==="plan"&&draftProject&&!b?.portfolio?.some(p=>p.key===draftProject&&!p.archived))return "草稿所属项目不可用，请先恢复项目或切换草稿。";
    if(!namesOf().length)return "先邀请员工，第一位加入者将成为主 AI。";
    if(!b.lead)return "请先在成员卡上指定主 AI。";
    if(intent!=="plan"&&(attachments.length||testPython||testBrowser))return "附件和自动验收仅支持团队目标，请先取消或改为团队目标。";
    if(namesOf().length<2&&intent!=="mention")return intent==="meeting"
      ?"讨论至少需要两位成员，请再邀请一位。"
      :"还差一位执行成员。也可以先单独提问，不走分工和验收。";
    return "";
  }

  function syncSendButton(){
    const btn=view.querySelector("#staffSend");
    if(!btn)return;
    const intent=intentOf(ta().value);
    const reason=sendProblem(intent);
    btn.disabled=!!(sending||reason||!ta().value.trim());
    btn.title=reason;
    btn.textContent=sending?"发送中…":intent==="mention"?"发送提问":intent==="meeting"?"发起讨论":"发送目标";
    const msg=view.querySelector("#sendReason");
    msg.textContent=reason;
    msg.parentElement.hidden=!reason;
    view.querySelector("#askLead").hidden=lastState.paused||!lastState.lead||namesOf().length!==1||intent!=="plan"||attachments.length>0||testPython||testBrowser;
    view.querySelector("#inviteNext").hidden=lastState.paused||namesOf().length>=2||hireOpen;
  }

  /* -------------------------------------------------------------- 发送与动作 */
  async function send(){
    if(sending||busy){toast("上一个操作还在处理，请稍候");return;}
    const b=lastState;
    if(!b||!b.entry)return;
    const el=ta();
    if(!el)return;
    const text=el.value.trim();
    if(!text){el.focus();return;}
    const intent=intentOf(text);
    const reason=sendProblem(intent);
    if(reason){toast(reason);return;}
    const body=intent==="meeting"?meetingBody(text):text;
    if(!body){toast("写下讨论议题");el.focus();return;}
    const task=currentTask();
    const out=intent==="mention"?text:(task?taskGoal(task,body):body);
    const sentFiles=attachments,sentTest=testPython,sentBrowser=testBrowser;
    sending=true;
    busy=true;
    syncSendButton();
    let next=null,err=null;
    try{
      const inputs=await readInputs(sentFiles);
      next=await call(intent,{task:task?task.id:"",text:out,managed:intent==="plan",inputs,testPython:sentTest,testBrowser:sentBrowser,
                              ...(intent==="plan"&&draftProject?{projectKey:draftProject}:{})});
      if(testPython===sentTest)testPython=false;
      if(testBrowser===sentBrowser)testBrowser=false;
      if(intent==="plan")selectGoal(next.goals?.[0]?.id);
      else selectGoal(selectedGoal,false);
      attachments=attachments.filter(f=>!sentFiles.includes(f));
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
    // 读取附件和发送期间仍可编辑。只清理本次提交的内容，不覆盖下一条草稿。
    const current=ta();
    if(current?.value.trim()===text){current.value="";draft("");}
    const hasDraft=!!(current?.value.trim()||attachments.length||testPython||testBrowser);
    if(!hasDraft)composeOpen=false;
    sug.closedFor="";
    hideSuggest();
    if(next&&next.tools)renderStaff(next,{force:true,scroll:0});
    else{lastKey="";}
    busy=false;
    const el2=ta();
    if(workspace&&intent!=="plan"&&!hasDraft){
      const item=next?.tickets?.findLast(t=>t.kind===(intent==="mention"?"mention":"opinion"));
      if(item)jumpTo(item.id,item.group);
    }else if(focusGoal&&!hasDraft)view.querySelector(".goal-panel")?.scrollIntoView({block:"nearest"});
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

  function startProjectGoal(key,addition=""){
    if(busy){
      if(addition)throw Error("上一个操作还在处理，请稍候");
      toast("上一个操作还在处理，请稍候");return;
    }
    let text;
    if(addition){
      const old=key===draftProject?ta().value:draftCache.get(key)?.text??draft(undefined,key);
      if(intentOf(old)!=="plan")throw Error("该项目有未发送的提问或讨论，请先在团队中处理这份草稿。");
      // 自报中的点名符号只作为文字，不允许它把目标悄悄改成向同事提问。
      text=(old?old+"\n\n":"")+"项目下一步（请核对）："+addition.replace(mentionPattern,"＠");
      if(text.length>ta().maxLength)throw Error("原草稿较长，请先精简再追加");
    }
    switchDraft(key);
    if(chosenGoal(lastState)?.projectKey!==key){
      const related=lastState.goals?.find(g=>g.projectKey===key);
      if(related)selectGoal(related.id);
    }
    composeOpen=true;
    renderStaff(lastState,{force:true});
    if(addition){
      ta().value=text;
      ta().dispatchEvent(new Event("input",{bubbles:true}));
      // 起草确认弹窗关闭、切回团队后再聚焦，不丢掉原先的草稿和附件。
      requestAnimationFrame(()=>{if(draftProject===key&&composeOpen&&!view.hidden)showComposer(true);});
    }else showComposer(true);
  }

  const portfolio=workspace&&window.mountPortfolio?window.mountPortfolio({
    view,call,staffDialog,startProjectGoal,
    openGoal(id){
      composeOpen=false;
      selectGoal(id);
      if(!busy)switchDraft(chosenGoal(lastState)?.projectKey||"");
      renderStaff(lastState,{force:true,scroll:0});
      view.querySelector(".goal-panel")?.scrollIntoView({block:"nearest"});
    },
    attach(key,text){
      if(busy||draftProject!==key)throw Error("当前草稿已变化，请重新打开简报");
      const brief=new File([text],"项目简报.txt",{type:"text/plain"});
      const keep=attachments.filter(f=>!briefs.has(f));
      if(keep.some(f=>f.name===brief.name))throw Error("已附用户提供的同名文件，不能用简报覆盖");
      if(keep.length>=20||keep.reduce((n,f)=>n+f.size,brief.size)>120000)throw Error("资料合计超过 20 份或 120 KB，请精简后重试");
      briefs.add(brief);attachments=[...keep,brief];
      renderStaff(lastState,{force:true});
    },
    async commit(action,body){
      if(busy)throw Error("上一个操作还在处理，请稍候");
      busy=true;
      try{apply(await call(action,body));}finally{busy=false;}
    }
  }):null;

  /* ------------------------------------------------------------------ 实时 */
  function connection(ok){
    const label=document.getElementById("teamConnection");
    if(!label||!view.isConnected)return;
    label.textContent=ok?"已连接本机":"连接中断 · 正在重试";
    label.dataset.online=String(ok);
  }

  async function fetchState(){
    if(!view.isConnected)return;
    if(reading||busy||composing){retry=true;return;}
    retry=false;
    reading=true;
    const started=Date.now();
    let received=false;
    try{
      const b=await call("state");
      received=true;
      // 输入法组合中不重绘，否则正在拼的字会被 innerHTML 冲掉；组合结束后下一轮再画。
      if(view.isConnected&&!busy&&!composing&&started>=actionAt)renderStaff(b);
      else retry=true;
      connection(true);
    }catch(e){
      retry=true;
      connection(false);
      if(received&&view.isConnected){
        const label=document.getElementById("teamConnection");
        if(label)label.textContent="显示异常 · 正在重试";
      }
      if(view.isConnected&&!lastKey){
        view.innerHTML=`<div class="panel rt-intro"><h2>${received?"暂时无法显示团队状态":"暂时读不到团队状态"}</h2><p>${esc(errText(e))}</p><p class="sub">页面会每 3 秒自动重试。</p></div>`;
      }
    }finally{reading=false;}
  }

  // 只有一个兜底计时器。断流、首次读取失败或输入法占用时都能补读，离开页面后释放连接。
  function checkConnection(){
    if(!view.isConnected){es?.close();return;}
    if(retry||!es||es.readyState!==EventSource.OPEN||Date.now()-lastFrame>45000)fetchState();
    setTimeout(checkConnection,3000);
  }

  view.innerHTML='<div class="panel rt-intro"><p class="sub">正在读取团队状态…</p></div>';
  fetchState();
  if(typeof EventSource==="function"){
    try{es=new EventSource("/staff/events?project_id="+encodeURIComponent(p.id));}
    catch{ /* 不支持推送时使用轮询 */ }
  }
  if(es){
    es.onopen=()=>{lastFrame=Date.now();if(retry)fetchState();};
    es.onmessage=ev=>{
      if(!view.isConnected){es.close();return;}
      lastFrame=Date.now();
      try{if(JSON.parse(ev.data).ping)return;}catch{ /* 未知帧也补读 */ }
      fetchState();
    };
    es.onerror=()=>{retry=true;connection(false);};
  }
  setTimeout(checkConnection,3000);
};
