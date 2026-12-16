window.mountStaff=function(p,cols){
  const view=document.createElement("section");
  view.className="roundtable";
  cols.before(view);
  const call=(action,body={})=>api("/staff/"+action,{project_id:p.id,...body});
  const types={mention:"提及",plan:"规划派工",opinion:"独立意见",summary:"汇总决策",work:"执行",review:"验收"};
  const status={pending:"待处理",done:"已回复",decision:"待你裁决",returned:"已退回",accepted:"已采纳",stopped:"已停止"};
  let last="",busy=false;
  async function change(action,body){
    busy=true;
    try{renderStaff(await call(action,body));}
    catch(e){toast(e.message);}
    finally{busy=false;}
  }
  async function copy(text){
    try{await navigator.clipboard.writeText(text);toast("已复制");}
    catch{prompt("复制以下内容",text);}
  }
  function renderStaff(b){
    if(!view.isConnected)return;
    // 非常驻成员靠这条指令醒来：一轮办完名下全部待办，而不是每件事都叫一次
    const wake=(n,tid)=>`请以员工「${n}」身份值守一轮：读取并遵循「${b.entry}」，查看 .task-center/employees/board.json，办完你名下全部 status=pending 的待办${tid?`（先办 ${tid}）`:""}，一次一件、从早到晚，按协议回复。没有常驻能力，结束时请如实说明，不要声称仍在监听。`;
    const key=JSON.stringify([b.events,b.warning,b.paused,b.tickets,b.lead,Object.entries(b.presence||{}).map(([k,v])=>[k,Math.floor(v/60)])]);
    if(key===last)return;
    last=key;
    if(!b.entry){
      view.innerHTML=`<div class="panel rt-intro"><h2>建立项目团队</h2><p>一次邀请，跨任务参与。主 AI 可以召集讨论、分配工作、检查交付。遇到分歧时由你裁决。</p>
      <button class="btn primary" id="createTeam">创建员工入口</button><p class="sub">在项目文件夹中生成通用 Skill，不需要选择工具。</p></div>`;
      $("#createTeam").onclick=()=>change("create");
      return;
    }
    const names=Object.keys(b.people);
    const active=b.tickets.filter(t=>["pending","decision"].includes(t.status));
    const jobs=[...active,...b.tickets.filter(t=>!active.includes(t)).reverse()];
    const selected=view.querySelector("select")?.value;
    const body=view.querySelector("textarea")?.value||"";
    const auto=view.querySelector("details[open]");
    const focus=view.contains(document.activeElement)?document.activeElement.id:null;
    view.innerHTML=`<section class="panel rt-summary">
      <div class="rt-heading"><div><span class="chip stage">${b.paused?"已暂停":"项目团队"}</span>${names.length} 人 · ${active.length} 项待处理</div>
      <button class="btn primary" id="staffInvite">复制员工邀请</button></div>
      <div class="field"><label for="staffTask">关联任务</label><select id="staffTask"><option value="">项目级讨论</option>
      ${openTasks(p).map(t=>`<option value="${esc(t.id)}">${esc(t.title)}</option>`).join("")}</select>
      <textarea id="staffText" placeholder="写下目标交给主 AI，或输入 @员工名 和具体问题"></textarea></div>
      <div class="row-team"><button class="btn primary" id="plan">主 AI 派工</button><button class="btn" id="meeting">召集讨论</button><button class="btn" id="mention">发送 @</button></div>
      ${b.warning?`<p>${esc(b.warning)}</p>`:""}</section>
      <div class="rt-grid"><section class="panel"><h3>工作与讨论</h3>
      ${jobs.map(t=>`<article class="rt-event"><div><strong>${esc(t.actor)}</strong><span class="chip ${t.status==="decision"?"danger":"stage"}">${types[t.kind]} · ${status[t.status]}</span>第 ${t.attempt} 次</div>
      <p>${esc(t.text)}</p>${t.reply?`<blockquote>${esc(t.reply)}</blockquote>`:""}
      ${t.reason?`<p>转交理由 · ${esc(t.reason)}</p>`:""}${t.decision?`<small>${esc(t.decision)}</small>`:""}
      ${t.status==="decision"?`<button class="btn" data-accept="${t.id}">采纳</button> <button class="btn" data-end="${t.id}">终止</button>`:""}
      ${t.status==="pending"?`<button class="btn" data-wake="${esc(t.actor)}|${t.id}">唤醒</button> <button class="btn" data-cancel="${t.id}">终止本组</button>`:""}
      </article>`).join("")||'<p class="sbody">先把员工邀请发给参与者。第一位加入的成员默认担任主 AI，可随时改派。</p>'}
      <h3>最近动态</h3>${b.events.slice(-20).reverse().map(e=>`<article class="rt-event"><strong>${esc(e.actor)}</strong> · ${esc(fmt(new Date(e.at)))}<p>${esc(e.text)}</p></article>`).join("")}</section>
      <aside><section class="panel"><h3>项目员工</h3><div class="sbody">
      ${names.map((n,i)=>`<div class="rt-event"><b>${esc(n)}</b> <button class="btn" data-wake="${esc(n)}">唤醒指令</button> ${n===b.lead?'<span class="chip stage">主 AI</span>':`<button class="btn" data-lead="${i}">设为主 AI</button>`}
      <p>${esc(b.people[n])}</p><small>${b.presence[n]==null?"未收到心跳":b.presence[n]<60?"一分钟内有心跳":Math.floor(b.presence[n]/60)+" 分钟前有心跳"}</small></div>`).join("")}
      <button class="btn" id="toggle">${b.paused?"恢复团队":"暂停团队"}</button>
      <details class="advanced-setup" ${auto?"open":""}><summary>终端持续值守</summary><p>复制后在末尾添加本机 AI 命令。默认每次启动最多调用 12 次。空闲只轮询文件。</p><button class="btn" id="staffPrefix">复制命令前缀</button></details>
      <p class="sub">每项工作最多交付三次，仍未通过就交给你裁决。能常驻的会话自己值守；非常驻的按「被唤醒式」入职，用旁边的「唤醒」指令叫醒。</p>
      </div></section></aside></div>`;
    if(selected)$("#staffTask").value=selected;
    $("#staffText").value=body;
    if(focus)document.getElementById(focus)?.focus();
    $("#staffInvite").onclick=()=>copy(`请作为本项目长期 AI 员工入职。阅读并遵循「${b.entry}」，登记唯一化名、专长和值守方式（常驻轮询，或被唤醒式），处理指派、讨论和提及。没有常驻能力就如实声明；被唤醒时一轮办完名下全部待办再结束。`);
    $("#staffPrefix").onclick=()=>copy(`python -B "${b.runner}" --employee --name 员工${crypto.randomUUID().slice(0,6)} "${b.entry.slice(0,-9)}" -- `);
    $("#toggle").onclick=()=>change("toggle");
    for(const action of ["plan","meeting","mention"]){
      $("#"+action).onclick=async()=>{
        const t=p.tasks.find(x=>x.id===$("#staffTask").value);
        const text=$("#staffText").value.trim();
        const goal=t?[t.goal,...t.criteria.map(c=>c.text),text].join("\n"):text;
        await change(action,{task:t?.id||"",text:action==="mention"?text:goal});
      };
    }
    view.querySelectorAll("[data-lead]").forEach(btn=>btn.onclick=()=>change("lead",{actor:names[btn.dataset.lead]}));
    view.querySelectorAll("[data-wake]").forEach(btn=>btn.onclick=()=>{
      const [n,tid]=btn.dataset.wake.split("|");
      copy(wake(n,tid));
    });
    view.querySelectorAll("[data-cancel]").forEach(btn=>btn.onclick=()=>confirmDialog({title:"终止本组待办？",body:"未完成的同组待办将停止接收回复。",onOk:async()=>renderStaff(await call("cancel",{id:btn.dataset.cancel}))}));
    view.querySelectorAll("[data-accept],[data-end]").forEach(btn=>btn.onclick=()=>formDialog({title:btn.textContent,fields:[{name:"text",label:"裁决理由",required:true}],onSubmit:async v=>renderStaff(await call("resolve",{...v,id:btn.dataset.accept||btn.dataset.end,accept:!!btn.dataset.accept}))}));
  }
  async function poll(){
    if(!view.isConnected)return;
    try{if(!busy&&!view.contains(document.activeElement?.closest("textarea,select"))){const old=last;const b=await call("state");if(!busy&&old===last)renderStaff(b);}}
    catch(e){if(!last)view.textContent=e.message;}
    if(view.isConnected)setTimeout(poll,3000);
  }
  poll();
};
