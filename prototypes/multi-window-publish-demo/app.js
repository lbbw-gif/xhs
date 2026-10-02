'use strict';
const $=id=>document.getElementById(id), KEY='xhs-multi-window-demo-v1';
const copy=x=>JSON.parse(JSON.stringify(x));
const esc=x=>String(x).replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const tracks={ear:{name:'耳饰',windows:[1,2,3,4],products:['珍珠耳钉','几何耳夹','银色耳环']},home:{name:'家居',windows:[5,6],products:['陶瓷花瓶','棉麻桌布','木质托盘']}};
const titles=['把温柔戴在耳边','白衬衫的精致小搭配','今天也有一点小闪光','通勤穿搭里的细节','周末出门的轻盈搭配','简单一点，刚刚好','低调却让人记住的小饰品','日常也值得认真打扮','挽起头发的那一刻','给基础款加一点变化','阳光下的细腻光泽','不费力的温柔感','今天想换一种心情','一件小物的搭配日记','喜欢这样的松弛日常','留一点精致给自己','还在制作中的新搭配','已经发布的搭配记录'];
const notes=Object.entries(tracks).flatMap(([track,t])=>titles.map((title,i)=>({id:track+'-'+(i+1),track,title:track==='ear'?title:['把日常过成喜欢的样子','一角温柔的家','周末整理的小小仪式'][i%3]+' · '+(i+1),product:t.products[i%3],color:['#eee5d8','#e2e8e5','#e8e2e9'][i%3],variant:i%3,ready:i!==16,published:i===17})));
const note=id=>notes.find(n=>n.id===id);
function freshPlan(track){return {selected:notes.filter(n=>n.track===track&&n.ready&&!n.published).slice(0,tracks[track].windows.length*3).map(n=>n.id),windows:tracks[track].windows.map(id=>({id,on:true,quota:3,held:false,due:0})),min:3,max:5,jobs:[],logs:[],run:'draft',started:false,dirty:false,cursor:0,active:null,scene:'success',offset:0};}
function fresh(){return {version:1,track:'ear',plans:{ear:freshPlan('ear'),home:freshPlan('home')},records:{},archives:[]};}
let state=fresh(),storageOK=true,picks=new Set(),filter='all',confirmAction=null,toastTimer,loadWarning='';
function validate(s){
 if(!s||s.version!==1||!tracks[s.track]||!s.records||typeof s.records!=='object')throw Error('invalid');
 for(const track of Object.keys(tracks)){
  const p=s.plans[track];if(!p||!Array.isArray(p.jobs)||!Array.isArray(p.selected)||!Array.isArray(p.windows)||!Array.isArray(p.logs)||!Number.isFinite(p.offset)||!Number.isInteger(p.cursor)||!['draft','ready','running','pausing','paused','stopping','complete','ended'].includes(p.run))throw Error('invalid');
  if(p.windows.length!==tracks[track].windows.length||p.windows.some((w,i)=>w.id!==tracks[track].windows[i]||!Number.isInteger(w.quota)||w.quota<0||w.quota>100||!Number.isFinite(w.due)))throw Error('invalid');
  if(!Number.isInteger(p.min)||!Number.isInteger(p.max)||p.min<0||p.max<p.min||p.max>1440)throw Error('invalid');
  if(new Set(p.selected).size!==p.selected.length||p.selected.some(id=>note(id)?.track!==track))throw Error('invalid');
  if(new Set(p.jobs.map(j=>j.id)).size!==p.jobs.length||p.jobs.some(j=>note(j.id)?.track!==track||!tracks[track].windows.includes(j.win)||!['queued','active','success','failed','uncertain','cancelled'].includes(j.status)))throw Error('invalid');
  if(p.active&&(!p.jobs.some(j=>j.id===p.active.id&&j.status==='active')||!Number.isFinite(p.active.end)))throw Error('invalid');
 }
 if(!Array.isArray(s.archives))s.archives=[];
 return s;
}
try{const raw=localStorage.getItem(KEY);if(raw)state=validate(JSON.parse(raw));}catch(e){loadWarning='保存内容无法读取，已加载初始示例；旧存档不会被自动覆盖，请使用“重置演示”重新保存。';storageOK=false;}
const plan=()=>state.plans[state.track], now=p=>Date.now()+p.offset;
function log(p,text){p.logs.push({at:now(p),text});}
function gap(p){return (p.min+Math.floor(Math.random()*(p.max-p.min+1)))*60000;}
for(const p of Object.values(state.plans)){
 if(p.active){const j=p.jobs.find(j=>j.id===p.active.id);j.status='uncertain';state.records[j.id]='uncertain';p.windows.find(w=>w.id===j.win).due=now(p)+gap(p);p.active=null;log(p,'演示中断：当前篇结果待核实，禁止自动重发。');}
 if(['running','pausing','stopping'].includes(p.run)){p.run='paused';log(p,'重新打开演示：计划已暂停，等待手动继续。');}
 if(p.started&&p.run==='paused'&&!p.jobs.some(j=>j.status==='queued')){p.run='complete';log(p,'没有剩余待执行笔记，本次计划结束。');}
}
function save(){if(!storageOK)return;try{localStorage.setItem(KEY,JSON.stringify(state));$('saved').textContent='本地已保存';}catch(e){storageOK=false;$('saved').textContent='保存不可用，请保持页面打开';toast('浏览器未允许本地保存，本次操作仍保留在当前页面。');}}
function toast(text){$('toast').textContent=text;$('toast').hidden=false;clearTimeout(toastTimer);toastTimer=setTimeout(()=>$('toast').hidden=true,4000);}
function ask(text,action){confirmAction=action;$('confirm-text').textContent=text;$('confirm').showModal();}
function error(text=''){$('error').hidden=!text;$('error').textContent=text;}
function available(n){return n.ready&&!n.published&&!['success','uncertain'].includes(state.records[n.id]);}
function markDirty(){const p=plan();if(p.jobs.length)p.dirty=true;error();save();render();}
function enabledWindows(p=plan()){return p.windows.filter(w=>w.on);}
function need(p=plan()){return enabledWindows(p).reduce((n,w)=>n+w.quota,0);}
function art(n){return `<span class="cover" aria-hidden="true"><svg viewBox="0 0 80 100"><rect width="80" height="100" fill="${n.color}"/><path d="M22 25 Q40 15 58 25" fill="none" stroke="#ffffff" stroke-width="2"/>${n.track==='home'?'<path d="M27 40 L32 28 H48 L53 40 V75 Q40 83 27 75Z" fill="#c1ac91"/><path d="M40 29 Q28 12 23 16 M40 29 Q48 9 56 12" fill="none" stroke="#71836e" stroke-width="2"/>':n.variant===1?'<path d="M25 36 L13 58 L25 78 L37 58Z M56 36 L44 58 L56 78 L68 58Z" fill="none" stroke="#ae9262" stroke-width="3"/>':'<circle cx="25" cy="40" r="10" fill="none" stroke="#b59862" stroke-width="3"/><circle cx="55" cy="40" r="10" fill="none" stroke="#b59862" stroke-width="3"/><circle cx="25" cy="62" r="12" fill="#fffaf0"/><circle cx="55" cy="62" r="12" fill="#fffaf0"/>'}</svg></span>`;}
const labels={queued:'待执行',active:'发布中',success:'已成功',failed:'单篇失败',uncertain:'待核实',cancelled:'已取消'};
function render(){
 const p=plan(),locked=p.started;
 $('track').value=state.track;$('track').disabled=Object.values(state.plans).some(q=>['running','pausing','stopping'].includes(q.run));
 $('selected-count').textContent=p.selected.length;$('min-gap').value=p.min;$('max-gap').value=p.max;
 ['choose','uniform','apply-quota','min-gap','max-gap'].forEach(id=>$(id).disabled=locked);
 $('window-config').innerHTML=p.windows.map(w=>`<div class="window-option"><label><input type="checkbox" data-window="${w.id}" ${w.on?'checked':''} ${locked?'disabled':''}> ${w.id} 号</label><input type="number" min="1" max="100" data-quota="${w.id}" value="${w.quota}" aria-label="${w.id}号窗口篇数" ${locked||!w.on?'disabled':''}><span class="muted">篇</span></div>`).join('');
 const diff=need(p)-p.selected.length;
 $('balance').textContent=`${enabledWindows(p).length} 个窗口 · 需要 ${need(p)} 篇 · 已选 ${p.selected.length} 篇`+(diff>0?` · 缺 ${diff} 篇`:diff<0?` · 多选 ${-diff} 篇，请增加篇数或减少选稿`:' · 数量匹配');
 $('shrink').hidden=locked||diff<=0||p.selected.length===0;$('generate').disabled=locked;$('generate').textContent=p.jobs.length?'重新分配':'生成分配';
 $('plan-state').textContent=p.dirty?'设置已变更，请重新分配':({draft:'待分配',ready:'待开始',running:'执行中',pausing:'正在暂停',paused:'已暂停',stopping:'正在结束',complete:'已结束',ended:'已结束'})[p.run];
 renderCards();renderRows();renderExecution();renderHistory();
}
function renderHistory(){ $('history-list').innerHTML=state.archives.filter(a=>a.track===state.track).map(a=>`<li>${new Date(a.at).toLocaleString('zh-CN')} · ${a.jobs.length} 篇<ul>${a.jobs.map(j=>`<li>${j.win} 号 · ${esc(note(j.id)?.title||j.id)} · ${labels[j.status]}</li>`).join('')}</ul></li>`).join('')||'<li>尚无历史批次。新建下一批后，结果会归档到这里。</li>'; }
function renderCards(){const p=plan();$('window-cards').innerHTML=p.windows.filter(w=>w.on||p.jobs.some(j=>j.win===w.id)).map(w=>{const jobs=p.jobs.filter(j=>j.win===w.id),success=jobs.filter(j=>j.status==='success').length,left=jobs.filter(j=>['queued','active'].includes(j.status)).length;return `<div class="window-card ${filter===w.id?'selected':''}"><button class="quiet window-select" data-filter="${w.id}" aria-pressed="${filter===w.id}"><span class="window-name">${w.id} 号窗口 <span class="pill ${w.held?'failed':''}">${w.held?'待处理':p.active&&jobs.some(j=>j.id===p.active.id)?'执行中':jobs.length?'已分配':'待分配'}</span></span><span class="amount">${jobs.length} <small>篇笔记</small></span><span class="muted">成功 ${success} · 剩余 ${left} · 异常 ${jobs.filter(j=>['failed','uncertain'].includes(j.status)).length}</span><progress max="${jobs.length||1}" value="${success}"></progress></button>${w.held?`<button class="small" data-recover="${w.id}">模拟恢复窗口</button>`:''}</div>`;}).join('');}
function renderRows(){const p=plan(),locked=p.started||p.dirty,jobs=p.jobs.filter(j=>filter==='all'||j.win===filter);$('empty').hidden=p.jobs.length>0;$('table-wrap').hidden=!p.jobs.length;$('detail-title').textContent=filter==='all'?'全部笔记':filter+' 号窗口的笔记';$('detail-count').textContent=jobs.length+' 篇';
 $('rows').innerHTML=jobs.map(j=>{const n=note(j.id),siblings=p.jobs.filter(x=>x.win===j.win),index=siblings.indexOf(j),w=p.windows.find(w=>w.id===j.win);return `<tr data-job="${j.id}" class="${j.status==='active'?'current':''}"><td><div class="note-cell">${art(n)}<button data-preview="${j.id}"><span class="title">${esc(n.title)}</span><small class="muted">${esc(n.product)} · ${j.id.toUpperCase()}</small></button></div></td><td><select data-move="${j.id}" aria-label="${esc(n.title)}的目标窗口" ${locked?'disabled':''}>${p.windows.map(w=>`<option value="${w.id}" ${w.id===j.win?'selected':''}>${w.id} 号窗口</option>`).join('')}</select></td><td><div class="order"><span>${index+1}</span><button data-up="${j.id}" aria-label="上移${esc(n.title)}" ${locked||index===0?'disabled':''}>↑</button><button data-down="${j.id}" aria-label="下移${esc(n.title)}" ${locked||index===siblings.length-1?'disabled':''}>↓</button></div></td><td><span class="pill ${j.status}">${w.held&&j.status==='queued'?'窗口待处理':labels[j.status]}</span></td><td><button class="small quiet" data-remove="${j.id}" ${locked?'disabled':''}>移除</button></td></tr>`;}).join('');}
function renderExecution(){const p=plan(),counts=Object.fromEntries(Object.keys(labels).map(k=>[k,p.jobs.filter(j=>j.status===k).length])),done=p.jobs.length-counts.queued-counts.active;
 $('totals').textContent=`总计 ${p.jobs.length} · 成功 ${counts.success} · 失败 ${counts.failed} · 待核实 ${counts.uncertain} · 已取消 ${counts.cancelled} · 剩余 ${counts.queued+counts.active}`;
 $('progress-fill').style.width=(p.jobs.length?done/p.jobs.length*100:0)+'%';
 let title=p.jobs.length?'分配已就绪，确认后开始':'分配确认后，即可开始',sub='全局一次一篇，按窗口轮流执行。';
 if(p.active){const j=p.jobs.find(j=>j.id===p.active.id);title=`${j.win} 号窗口 · ${note(j.id).title}`;sub=['模拟上传与填写','模拟回读核对','模拟提交与保存结果'][Math.min(2,Math.floor((Date.now()-p.active.start)/1200))];}
 else if(p.run==='running'){const pending=p.windows.filter(w=>!w.held&&p.jobs.some(j=>j.win===w.id&&j.status==='queued')),due=Math.min(...pending.map(w=>w.due));title='等待下一篇';sub=Number.isFinite(due)?`最近可执行时间 ${new Date(due).toLocaleTimeString('zh-CN')} · 还需 ${Math.max(0,Math.ceil((due-now(p))/1000))} 秒，可快进等待`:'剩余窗口待处理，请先模拟恢复窗口。';}
 else if(p.run==='paused'){title='计划已暂停';sub='已完成结果保留。继续仅处理待执行笔记，失败和待核实不会自动重试。';}
 else if(['complete','ended'].includes(p.run)){title=counts.failed||counts.uncertain||counts.cancelled?'计划已结束，有未成功项目':'本次计划全部完成';sub='可以查看每篇结果和执行日志；下一批不会自动加入成功或待核实笔记。';}
 if(p.run==='pausing')sub+=' · 当前篇结束后暂停';if(p.run==='stopping')sub+=' · 当前篇结束后取消剩余任务';
 $('run-title').textContent=title;$('run-sub').textContent=sub;
 $('start').textContent=p.run==='paused'?'继续模拟发布':'开始模拟发布';$('start').disabled=!p.jobs.length||p.dirty||!['ready','paused'].includes(p.run)||!p.jobs.some(j=>j.status==='queued');
 $('pause').disabled=p.run!=='running';$('stop').disabled=!p.started||!['running','paused','pausing'].includes(p.run);$('fast').disabled=p.run!=='running'||!!p.active||!p.windows.some(w=>!w.held&&p.jobs.some(j=>j.win===w.id&&j.status==='queued'));
 $('new-plan').hidden=!['complete','ended'].includes(p.run);$('scenario-open').textContent=p.scene==='success'?'设置演示场景':'下一篇：'+({failed:'单篇失败',window:'窗口不可用',uncertain:'待核实'})[p.scene];
 $('log-count').textContent=`（${p.logs.length}）`;$('logs').innerHTML=p.logs.slice().reverse().map(e=>`<li>${new Date(e.at).toLocaleTimeString('zh-CN')}　${esc(e.text)}</li>`).join('');
}
function visibleNotes(){return notes.filter(n=>n.track===state.track&&n.title.includes($('search').value)&&(!$('product-filter').value||n.product===$('product-filter').value));}
function renderPicker(){$('picker-list').innerHTML=visibleNotes().map(n=>`<div class="pick-row ${available(n)?'':'unavailable'}"><label><input type="checkbox" data-pick="${n.id}" ${picks.has(n.id)?'checked':''} ${available(n)?'':'disabled'}>${art(n)}<span class="text">${esc(n.title)}<br><small class="muted">${esc(n.product)} · ${available(n)?'可发布':!n.ready?'尚未确认成稿':state.records[n.id]==='uncertain'?'结果待核实':'已经发布'}</small></span></label><button class="small" data-preview="${n.id}">预览</button></div>`).join('');$('picker-count').textContent=`已选 ${picks.size} 篇`;$('pick-save').disabled=!picks.size;}
function syncQuotas(){const p=plan();p.windows.forEach(w=>{w.quota=p.jobs.filter(j=>j.win===w.id).length;w.on=w.quota>0;});}
function build(){const p=plan();if(p.started)return;if(!enabledWindows(p).length||!p.selected.length)return error('请至少选择一个窗口和一篇成稿。');if(need(p)!==p.selected.length)return error('选稿数量与窗口篇数不一致，请先处理上方差额。');if(p.selected.some(id=>!available(note(id))))return error('所选成稿状态已变化，请重新选稿。');
 const apply=()=>{p.jobs=[];let i=0;while(i<p.selected.length){for(const w of enabledWindows(p)){if(p.jobs.filter(j=>j.win===w.id).length<w.quota&&i<p.selected.length)p.jobs.push({id:p.selected[i++],win:w.id,status:'queued'});}}p.run='ready';p.dirty=false;p.cursor=0;p.logs=[];p.windows.forEach(w=>{w.held=false;w.due=0;});log(p,`已分配 ${p.jobs.length} 篇至 ${enabledWindows(p).length} 个窗口。`);error();save();render();};
 if(p.jobs.length)ask('重新分配将覆盖本次人工调整，是否继续？',apply);else apply();
}
function tick(){const p=plan();if(!['running','pausing','stopping'].includes(p.run))return;
 if(p.active){if(Date.now()<p.active.end){renderExecution();return;}finish(p);return;}
 if(p.run==='pausing'){p.run='paused';save();render();return;}if(p.run==='stopping'){endPlan(p);return;}
 if(!p.jobs.some(j=>j.status==='queued')){p.run='complete';log(p,'本次计划结束，已保存全部模拟结果。');save();render();return;}
 const wins=p.windows;for(let k=0;k<wins.length;k++){const index=(p.cursor+k)%wins.length,w=wins[index],j=p.jobs.find(j=>j.win===w.id&&j.status==='queued');if(!j||w.held||w.due>now(p))continue;p.cursor=(index+1)%wins.length;j.status='active';p.active={id:j.id,start:Date.now(),end:Date.now()+3600,scene:p.scene};p.scene='success';log(p,`${w.id} 号窗口开始：${note(j.id).title}`);save();render();return;}
 if(p.windows.filter(w=>p.jobs.some(j=>j.win===w.id&&j.status==='queued')).every(w=>w.held)){p.run='paused';log(p,'剩余任务的窗口均待处理，计划暂停。');save();render();}else renderExecution();
}
function finish(p){const j=p.jobs.find(j=>j.id===p.active.id),w=p.windows.find(w=>w.id===j.win),scene=p.active.scene;p.active=null;
 if(scene==='window'){j.status='queued';w.held=true;log(p,`${w.id} 号窗口不可用：本篇未执行，挂起该窗口剩余任务。`);}
 else{j.status=scene;state.records[j.id]=scene;const wait=gap(p);w.due=now(p)+wait;log(p,`${w.id} 号窗口 · ${note(j.id).title} · ${labels[scene]}；同窗下次间隔 ${wait/60000} 分钟。`);if(scene==='uncertain')log(p,'模拟保留待核实页面、隔离后续执行页面；此篇不会自动重发。');}
 if(p.run==='pausing')p.run=p.jobs.some(j=>j.status==='queued')?'paused':'complete';if(p.run==='stopping')endPlan(p);save();render();
}
function endPlan(p){p.jobs.filter(j=>j.status==='queued').forEach(j=>j.status='cancelled');p.run='ended';log(p,'用户结束计划：未执行任务已取消，已有结果保留。');save();render();}
function preview(id){const n=note(id);$('preview-body').innerHTML=`${art(n)}<div><span class="pill">示例成稿 · ${esc(n.product)}</span><h2>${esc(n.title)}</h2><p>在日常搭配里，留一点心思给喜欢的小物。\n\n${esc(n.product)}，和今天的心情刚刚好。简单的细节，也可以让一天变得不同。</p><p class="muted">#日常分享 #搭配记录 #${esc(tracks[n.track].name)}\n封面为本地绘制示意图，非真实商品照片。</p></div>`;$('preview').showModal();}
document.addEventListener('click',e=>{const b=e.target.closest('button');if(!b||b.disabled)return;
 if(b.dataset.close){$(b.dataset.close).close();return;}if(b.dataset.preview){preview(b.dataset.preview);return;}
 if(b.dataset.filter){filter=Number(b.dataset.filter);renderCards();renderRows();return;}
 if(b.dataset.recover){const w=plan().windows.find(w=>w.id===Number(b.dataset.recover));w.held=false;log(plan(),`${w.id} 号窗口已模拟恢复；尚未执行的任务可继续。`);save();render();return;}
 const id=b.dataset.up||b.dataset.down||b.dataset.remove;if(!id||plan().started||plan().dirty)return;const p=plan(),j=p.jobs.find(j=>j.id===id);
 if(b.dataset.remove){p.jobs=p.jobs.filter(j=>j.id!==id);p.selected=p.selected.filter(x=>x!==id);syncQuotas();}
 else{const siblings=p.jobs.filter(x=>x.win===j.win),index=siblings.indexOf(j),other=siblings[index+(b.dataset.up?-1:1)];if(!other)return;const a=p.jobs.indexOf(j),c=p.jobs.indexOf(other);[p.jobs[a],p.jobs[c]]=[p.jobs[c],p.jobs[a]];}
 save();render();
});
document.addEventListener('change',e=>{const el=e.target,p=plan();if(el.dataset.pick){if(el.checked)picks.add(el.dataset.pick);else picks.delete(el.dataset.pick);renderPicker();return;}
 if(p.started)return;
 if(el.dataset.window){const w=p.windows.find(w=>w.id===Number(el.dataset.window));w.on=el.checked;if(w.on&&!w.quota)w.quota=1;markDirty();}
 if(el.dataset.quota){const n=Number(el.value);if(!Number.isInteger(n)||n<1||n>100){error('每窗篇数须为 1–100 的整数。');render();return;}p.windows.find(w=>w.id===Number(el.dataset.quota)).quota=n;markDirty();}
 if(el.dataset.move&&!p.dirty){const j=p.jobs.find(j=>j.id===el.dataset.move),target=Number(el.value);if(!p.windows.some(w=>w.id===target))return;j.win=target;syncQuotas();save();render();}
});
$('choose').onclick=()=>{picks=new Set(plan().selected.filter(id=>available(note(id))));$('search').value='';$('product-filter').innerHTML='<option value="">全部商品</option>'+tracks[state.track].products.map(x=>`<option>${esc(x)}</option>`).join('');renderPicker();$('picker').showModal();};
$('search').oninput=renderPicker;$('product-filter').onchange=renderPicker;$('pick-all').onclick=()=>{visibleNotes().filter(available).forEach(n=>picks.add(n.id));renderPicker();};$('pick-clear').onclick=()=>{picks.clear();renderPicker();};
$('pick-save').onclick=()=>{if(plan().started)return;plan().selected=notes.filter(n=>picks.has(n.id)&&available(n)).map(n=>n.id);$('picker').close();markDirty();};
$('apply-quota').onclick=()=>{const n=Number($('uniform').value);if(!Number.isInteger(n)||n<1||n>100)return error('统一篇数须为 1–100 的整数。');enabledWindows().forEach(w=>w.quota=n);markDirty();};
for(const id of ['min-gap','max-gap'])$(id).onchange=()=>{const min=Number($('min-gap').value),max=Number($('max-gap').value);if($('min-gap').value===''||$('max-gap').value===''||!Number.isInteger(min)||!Number.isInteger(max)||min<0||max<min||max>1440){error('请填写 0–1440 分钟的整数，最小值不能大于最大值。');$('generate').disabled=true;$('start').disabled=true;return;}plan().min=min;plan().max=max;error();save();render();};
$('shrink').onclick=()=>{const p=plan(),counts=Object.fromEntries(p.windows.map(w=>[w.id,0]));let left=p.selected.length;while(left>0){for(const w of enabledWindows(p)){if(counts[w.id]<w.quota&&left>0){counts[w.id]++;left--;}}}ask('按现有成稿缩减为：'+enabledWindows(p).map(w=>`${w.id} 号 ${counts[w.id]} 篇`).join('，')+'。确认后仍需点击生成分配。',()=>{p.windows.forEach(w=>{w.quota=counts[w.id];w.on=w.quota>0;});markDirty();});};
$('generate').onclick=build;$('all-filter').onclick=()=>{filter='all';renderCards();renderRows();};
$('start').onclick=()=>{const p=plan();if(p.dirty||!p.jobs.length||!['ready','paused'].includes(p.run))return;p.started=true;p.run='running';log(p,'用户开始 / 继续模拟发布。');save();render();tick();};
$('pause').onclick=()=>{const p=plan();p.run=p.active?'pausing':'paused';log(p,'用户请求暂停，当前篇结束后停止推进。');save();render();};
$('stop').onclick=()=>ask('结束后会取消所有尚未执行的笔记，并保留成功、失败和待核实结果。当前篇会处理完。',()=>{const p=plan();if(p.active)p.run='stopping';else endPlan(p);save();render();});
$('fast').onclick=()=>{const p=plan(),due=Math.min(...p.windows.filter(w=>!w.held&&p.jobs.some(j=>j.win===w.id&&j.status==='queued')).map(w=>w.due));if(Number.isFinite(due)){p.offset+=Math.max(0,due-now(p));log(p,'已快进演示时钟至下一篇可执行时间。');save();tick();}};
$('new-plan').onclick=()=>ask('开始新一批选稿。已有模拟结果会保留，成功和待核实笔记不可再次选择。',()=>{const old=plan(),p=freshPlan(state.track);state.archives.push({track:state.track,at:Date.now(),jobs:copy(old.jobs),logs:copy(old.logs)});p.selected=notes.filter(n=>n.track===state.track&&available(n)).slice(0,need(p)).map(n=>n.id);p.logs=old.logs.concat({at:Date.now(),text:'新建下一批计划，保留先前模拟结果。'});state.plans[state.track]=p;filter='all';save();render();});
$('scenario-open').onclick=()=>{document.querySelector(`[name=scene][value="${plan().scene}"]`).checked=true;$('scenario').showModal();};$('scene-save').onclick=()=>{plan().scene=document.querySelector('[name=scene]:checked').value;$('scenario').close();save();renderExecution();};
$('confirm-ok').onclick=()=>{const fn=confirmAction;confirmAction=null;$('confirm').close();fn?.();};
$('reset').onclick=()=>ask('清空此 Demo 的两个赛道计划及模拟记录，恢复初始示例？正式程序资料不会受影响。',()=>{state=fresh();storageOK=true;filter='all';error();save();render();});
$('track').onchange=()=>{state.track=$('track').value;filter='all';error();save();render();};
render();save();if(loadWarning){$('saved').textContent='存档异常，未覆盖旧数据';toast(loadWarning);}setInterval(tick,250);
