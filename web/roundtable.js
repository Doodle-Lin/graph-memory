// Loaded by the local project launcher. The Rust-only UI remains usable on its own.
window.roundtable = (() => {
  const labels = {propose:"独立提案", join:"加入复核", review:"交叉评议", revise:"回应与修订", draft:"整合交付", check:"成果复核", decision:"待你裁决", ready:"待验收", stopped:"已停止", note:"补充"};
  const done = phase => ["ready","stopped"].includes(phase);
  const badge = p => !p.discussion || p.discussion === "stopped" ? "" :
    `<span class="chip stage">协作 · ${labels[p.discussion]}</span>`;
  function mount(p,task) {
    const base = "#/p/"+p.id;
    const panel = location.hash.split("?")[0].split("/")[3];
    const team = panel === "discussion";
    const staff = panel === "staff";
    const info = panel === "info";
    const head = $(".phead");
    const acts = $(".hacts");
    const cols = $(".cols");
    const side = $(".side");
    head.insertAdjacentHTML("afterend",`<nav class="project-tabs">
      <a class="${team||info||staff?"":"active"}" href="${base}">任务</a>
      <a class="${staff?"active":""}" href="${base}/staff">AI 员工</a>
      <a class="${team?"active":""}" href="${base}/discussion">协作 ${badge(p)}</a>
      <a class="${info?"active":""}" href="${base}/info">项目资料</a></nav>`);
    for(const id of ["btnAdopt","btnDoc","btnArchive"]) $("#"+id).hidden=!info;
    $("#btnAdopt").textContent = "记录配置";
    $("#btnRecord").hidden = $("#btnHandoff").hidden = team||info||staff;
    if(staff){cols.hidden=true;window.mountStaff(p,cols);return;}
    if(!team && !info) {
      cols.classList.add("task-focus");
      side.hidden = true;
      acts.insertAdjacentHTML("beforeend",`<a class="btn" href="${base}/discussion">${p.discussion?"查看协作":"发起协作"}</a>`);
      return;
    }
    cols.hidden=true;
    if(info) {
      cols.before(side);
      side.classList.add("project-info");
      return;
    }
    const view=document.createElement("section");
    view.className="roundtable";
    cols.before(view);
    let board={}, fingerprint="";
    const call=(action,values={})=>api("/roundtable/"+action,{project_id:p.id,id:board.id,...values});
    const prior = openTasks(p);
    const writable = p.workspaces.some(w=>w.role!=="reference");
    function compose(){
      if(p.status==="archived")return toast("请先在项目资料中取消归档");
      if(!writable){location.hash=base+"/info";return toast("先绑定项目文件夹");}
      const existing = prior.length ? `<div class="field"><label>关联任务</label><select id="rtTask">
        <option value="">新目标 · 同时建为任务</option>${prior.map(t=>`<option value="${esc(t.id)}">${esc(t.title)}</option>`).join("")}
        </select></div>`:"";
      $("#dialog").innerHTML=`<header><b>发起协作</b><button class="btn" data-close>Esc</button></header>
        <div class="body">${existing}
        <div class="field"><label for="rtGoal">共同目标</label><textarea id="rtGoal" rows="3" placeholder="希望大家共同解决什么问题？"></textarea></div>
        <div class="field"><label for="rtCriteria">完成条件</label><textarea id="rtCriteria" rows="2" placeholder="每行一条，可稍后补充"></textarea></div>
        <div class="field"><label for="rtSeats">自动开始互评的最低人数</label><select id="rtSeats">${[2,3,4,5,6,7,8].map(n=>`<option value="${n}">${n} 人</option>`).join("")}</select>
        <div class="fhint">默认 2 人。达标后等 30 秒，可邀请更多成员。互评开始后加入的人参加讨论和成果复核。</div></div>
        <div class="formerr" id="rtErr"></div></div>
        <footer><span class="hint">在项目文件夹中创建本次协作目录</span><button class="btn primary" id="rtStart">生成项目入口</button></footer>`;
      $("#modal").classList.add("on");
      $("#dialog [data-close]").onclick=closeModal;
      const select=$("#rtTask"), goal=$("#rtGoal"), criteria=$("#rtCriteria");
      if(select){
        select.value=prior.find(t=>t.id===task?.id)?.id || prior[0].id;
        select.onchange=()=>{
          const t=prior.find(t=>t.id===select.value);
          goal.value=t?.goal||"";
          criteria.value=t?.criteria.map(c=>c.text).join("\n")||"";
          goal.readOnly=criteria.readOnly=!!t;
        };
        select.onchange();
      }
      $("#rtStart").onclick=async e=>{
        const button=e.currentTarget;
        button.disabled=true;
        try{
          const result=await call("start",{task_id:select?.value||"",goal:goal.value,criteria:criteria.value,seats:Number($("#rtSeats").value)});
          closeModal();
          paint(result);
          await refresh();
        }catch(err){$("#rtErr").textContent=err.message; $("#rtErr").classList.add("on");button.disabled=false;}
      };
    }
    function eventHtml(e){
      const tag=e.verdict==="change"?"要求修改":e.verdict==="pass"?"通过":labels[e.phase];
      return `<article class="rt-event"><div><strong>${esc(e.actor)}</strong>
        <span class="chip ${e.verdict==="change"?"danger":"stage"}">${tag}</span>
        <time>第 ${e.round} 轮 · ${esc(fmt(new Date(e.at)))}</time></div>
        <p>${esc(e.text)}</p>
        ${Object.entries(e.feedback||{}).map(([name,text])=>`<blockquote><b>给 ${esc(name)}</b><p>${esc(text)}</p></blockquote>`).join("")}
        ${Object.entries(e.replies||{}).map(([name,text])=>`<blockquote><b>回应 ${esc(name)}</b><p>${esc(text)}</p></blockquote>`).join("")}
        ${e.nominate?`<small>提名 ${esc(e.nominate)} 整合成果</small>`:""}
        ${e.files?`<small>交付文件 · ${Object.keys(e.files).map(esc).join("、")}</small>`:""}</article>`;
    }
    function paint(b){
      if(!view.isConnected)return;
      const key=JSON.stringify(b)+Math.floor(Date.now()/60000);
      if(key===fingerprint)return;
      board=b;fingerprint=key;
      p.discussion=b.phase;
      $(".project-tabs .active").innerHTML="协作 "+badge(p);
      if(!b.id){
        view.innerHTML=`<div class="panel rt-intro"><span class="chip stage">项目协作</span>
          <h2>同一个目标，听听不同的解法</h2>
          <p>每个人先给出完整方案，再逐一找出风险与遗漏。修订后共同选出整合者，由其他成员复核实际成果。</p>
          <button class="btn primary" id="rtNew">${writable?"发起协作":"绑定文件夹"}</button>
          <p class="sub">支持任何能读写项目文件的工具。邀请指令对所有成员相同。</p></div>`;
        $("#rtNew").onclick=compose;
        return;
      }
      const closed=done(b.phase);
      const paused=b.paused||[];
      const online=b.members.length-paused.length;
      const pending=b.phase==="decision"?"返工已暂停，请裁决":closed?(b.phase==="ready"?(b.override?"人工已采纳":"复核通过，请验收"):"讨论记录已保留"):
        b.phase==="propose"?(b.deadline?`将于 ${new Date(b.deadline*1000).toLocaleTimeString()} 自动互评`:`还差 ${Math.max(0,b.seats-online)} 份提案自动开始`):
        online<2?"需要至少两人参与，请恢复或邀请成员":"等待 "+b.pending.join("、");
      const memberRow=(n,i)=>{
        const off=paused.includes(n);
        const last=reversed.find(e=>e.actor===n);
        const idle=b.pending.includes(n)&&Date.now()-Date.parse(last?.at||b.created)>600000;
        const role=off?"已暂停":b.writer===n?"整合者":b.panel?.length&&!b.panel.includes(n)?"独立复核":"提案人";
        return `<div class="kv"><span>${esc(n)}<br><small>${role}${!closed&&idle?" · 超过 10 分钟未发言":""}</small></span>
        ${closed?"":`<button class="rowact" data-member="${i}">${off?"恢复":"暂停等待"}</button>`}</div>`;
      };
      const order=["propose","review","revise","draft","check","ready"];
      const summary=b.events.filter(e=>e.phase==="draft").at(-1);
      const reversed=[...b.events].reverse();
      const expanded = !!view.querySelector("#rtAuto[open]");
      view.innerHTML=`<section class="panel rt-summary">
        <div class="rt-heading"><div><span class="chip stage">${labels[b.phase]}</span>第 ${b.round} 轮</div>
        <div>${closed?'<button class="btn" id="rtNew">新一轮协作</button>':'<button class="btn primary" id="rtJoin">复制邀请指令</button> <button class="btn" id="rtStop">终止本次</button>'}</div></div>
        <h2>${esc(b.goal)}</h2>
        ${b.criteria.length?`<div class="sub">完成条件 · ${b.criteria.map(c=>esc(c.text)).join(" / ")}</div>`:""}
        ${b.phase==="stopped"?"":`<div class="rt-track">${order.map((s,i)=>`<span class="${i<=order.indexOf(b.phase)?"past":""}">${labels[s]}</span>`).join("")}</div>`}
        ${b.phase==="decision"?'<p>已达复核上限，仍有异议。你可以采纳当前版本、仅追加一轮，或停止协作。</p><button id="acceptDraft" class="btn">采纳当前版本</button> <button class="btn primary" id="extendDraft">追加一轮</button>':""}
        ${b.warning?`<p class="danger">同步异常 · ${esc(b.warning)}</p>`:""}
        </section>
        <div class="rt-grid"><section class="panel"><h3>公开讨论 · ${b.events.length} 条</h3>
        ${reversed.map(eventHtml).join("")||'<div class="sbody">等待第一份提案。复制上方指令，发给各个会话即可加入。</div>'}</section>
        <aside><div class="panel"><h3>参与者 · ${b.members.length} 人${paused.length?" · 已暂停 "+paused.length:""}</h3>
        <div class="sbody"><b>${esc(pending)}</b>
        ${b.members.map(memberRow).join("")}
        ${b.phase==="propose"&&online>=2?'<button class="btn" id="rtBegin">立即开始互评</button>':""}
        <p class="sub">${closed?"旧轮次的讨论与成果保留在项目目录。":(b.phase==="propose"?"满 "+b.seats+" 人后再等 30 秒。人数不限，同一邀请可发给更多会话。":"新成员可随时参与讨论和成果复核。恢复时沿用原化名。")+"每个项目同时只进行一次协作。"}</p>
        ${closed?"":'<button class="btn" id="rtNote">补充意见</button> '}
        <button class="btn" id="rtOpen">${b.phase==="ready"?"打开成果":"协作目录"}</button>
        ${closed || !b.runner?"":`<details id="rtAuto" class="advanced-setup" ${expanded?"open":""}>
          <summary>终端自动参与</summary>
          <p>复制命令前缀，在本机终端末尾加上你的 AI 命令。工具需从标准输入读任务，仅输出 JSON。每个成员单独打开一个终端。</p>
          <button class="btn" id="rtPrefix">复制命令前缀</button>
          <p>保持终端运行，轮到自己时自动回复。只传递目标、讨论和交付文本，默认最多调用 12 次。</p>
        </details>`}
        </div></div>
        ${summary?`<div class="panel"><h3>最近交付</h3><div class="sbody">${esc(summary.text)}</div></div>`:""}
        <a class="back" href="${base}/t/${esc(b.task_id)}">查看关联任务 →</a></aside></div>`;
      if(closed) $("#rtNew").onclick=compose;
      $("#rtOpen").onclick=()=>call("open").catch(e=>toast(e.message));
      if(closed)return;
      for(const action of ["accept","extend"]){
        const button=$("#"+action+"Draft");
        if(button)button.onclick=()=>formDialog({title:button.textContent,fields:[{name:"reason",label:"裁决理由或修改要求",required:true,type:"textarea"}],onSubmit:async v=>paint(await call(action,v))});
      }
      const change=async(action,values={})=>{
        try{paint(await call(action,values));}catch(e){toast(e.message);}
      };
      if($("#rtBegin"))$("#rtBegin").onclick=()=>change("begin");
      view.querySelectorAll("[data-member]").forEach(btn=>btn.onclick=()=>{
        const actor=b.members[Number(btn.dataset.member)];
        if(paused.includes(actor))return change("resume",{actor});
        confirmDialog({title:"暂停等待 "+actor+"？",body:b.phase==="draft"&&b.writer===actor?
          "将由另一名成员接手，在新的轮次目录继续交付。请先让原会话停止写入。":
          "保留已有意见，其他成员可继续。恢复后按最新阶段参与，已结束的阶段不会重开。",
          okLabel:"暂停等待",onOk:async()=>paint(await call("pause",{actor}))});
      });
      if($("#rtPrefix")) $("#rtPrefix").onclick=async()=>{
        const room=b.entry.replace(/[\\/]SKILL\.md$/,"");
        const alias="成员"+crypto.randomUUID().slice(0,6);
        const prefix=`python -B "${b.runner}" --name ${alias} "${room}" -- `;
        try{await navigator.clipboard.writeText(prefix);toast("已复制，在末尾追加 AI 命令即可");}
        catch{prompt("复制后追加 AI 命令",prefix);}
      };
      $("#rtJoin").onclick=async()=>{
        const text=`请以独立成员身份参与本项目协作。读取并遵循「${b.entry}」，先提出你自己的完整方案，再与其他成员相互评议、修订并复核交付。保持同一化名直到本次结束。`;
        try{await navigator.clipboard.writeText(text);toast("已复制，发给每位参与者即可");}
        catch{prompt("复制同一份邀请指令",text);}
      };
      $("#rtNote").onclick=()=>formDialog({title:"补充意见",hint:"所有成员都可在看板中看到",fields:[{name:"text",label:"意见或新约束",type:"textarea",required:true}],submitLabel:"发送",onSubmit:async v=>paint(await call("note",v))});
      $("#rtStop").onclick=()=>confirmDialog({title:"终止本次协作？",body:"停止收取新回复，保留已有讨论和成果。每个项目同时只进行一次协作，终止后可以立即发起下一条。",okLabel:"终止",onOk:async()=>paint(await call("stop"))});
    }
    async function poll(){
      if(!view.isConnected)return;
      try{
        const before=fingerprint;
        const b=await call("state");
        if(before===fingerprint){
          const changed = b.logged && !board.logged && !!board.id;
          paint(b);
          if(changed && !$("#modal").classList.contains("on"))await refresh();
        }
      }catch(err){fingerprint=""; view.textContent="暂时无法读取协作 · "+err.message;}
      if(view.isConnected)setTimeout(poll,2500);
    }
    poll();
  }
  return {mount,badge};
})();
