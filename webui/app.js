'use strict';
const $ = id => document.getElementById(id);
const token = new URLSearchParams(location.hash.slice(1)).get('token') || sessionStorage.getItem('phyxiToken');
if (token) sessionStorage.setItem('phyxiToken', token);
history.replaceState(null, '', location.pathname);
let files = [], busy = false, requestBusy = false, taskMode = false, catalog = {}, operation = null;
let lastView = '', lastPlans = '', direct = false;
function notice(text, error=false) { $('notice').textContent = text; $('notice').classList.toggle('error', error); }
async function api(route, body) {
  const response = await fetch('/api/' + route, {method: body === undefined ? 'GET':'POST',
    headers: {'Authorization':'Bearer ' + token, 'Content-Type':'application/json'}, body: body === undefined ? undefined:JSON.stringify(body)});
  const result = await response.json();
  if (!response.ok) throw new Error(result.error || 'HTTP ' + response.status);
  return result;
}
function element(tag, text, cls) {const node=document.createElement(tag);if(text!==undefined)node.textContent=text;if(cls)node.className=cls;return node;}
function options(id, list, label, selected) {
  const select=$(id); select.replaceChildren(new Option(label,''));
  for(const item of list)select.add(new Option(item.label,item.id));
  if(selected!==undefined)select.value=selected;
}
function choose() {
  const model = catalog.models?.find(m=>m.providerID+'/'+m.id===$('models').value);
  return {model:model?{id:model.id,providerID:model.providerID,...($('variants').value?{variant:$('variants').value}:{})}:null,agent:$('agents').value||null};
}
function setBusy(value) {
  busy = value;
  for(const id of ['observe','capture','open-pmi','open-draw','draft-inspect','draft-analyze','draft-reconstruct','draft-project','draft-flat','draft-ortho','draft-profile','draft-rebuild']){
    $(id).disabled=value||requestBusy;
  }
  for(const id of ['send','new','connect','sessions','models','agents','variants','attach','file','clear','refresh','prompt'])$(id).disabled = value || requestBusy;
}
function render(state) {
  direct = state.mode === 'direct';
  if(direct) {
    $('cad-review').hidden = false;
    if (!$('radial').disabled) {
      $('radial').checked = !!state.radial_enabled;
      $('radial-status').textContent = state.radial_status || '';
    }
    document.querySelector('.version').textContent = 'GLM 直连 · CATIA Code Mode';
    $('connect').textContent = '连接 CATIA';
    $('attach').textContent = '＋ 图片 / 文本';
    $('file').accept = '.png,.jpg,.jpeg,.txt,.md,.json,.csv';
    for(const id of ['full','full-hint','stop']) $(id).hidden = true;
    for(const id of ['agents','variants']) $(id).closest('label').hidden = true;
    $('interrupt').textContent = '停止后续编排';
  }
  setBusy(!!state.active);
  $('connection').textContent = state.connected?'已连接':'未连接';$('connection').classList.toggle('ready',state.connected);
  $('project').textContent = state.project || '';
  $('mcp').replaceChildren();
  for(const server of state.mcp||[]) {const row=element('div',undefined,'server'); row.append(element('i',undefined,'dot '+(server.status.status==='connected'?'ok':'')),element('span',server.name+' · '+server.status.status));$('mcp').append(row);}
  if(state.catalog?.models?.length && JSON.stringify(catalog)!==JSON.stringify(state.catalog)) {
    catalog=state.catalog;
    options('models',catalog.models.map(m=>({id:m.providerID+'/'+m.id,label:m.providerID+' / '+m.name})),'沿用会话模型');
    options('agents',catalog.agents.map(a=>({id:a.id,label:a.name})),'沿用会话 Agent');
    if(direct) $('models').selectedIndex=1;
  }
  if(state.sessions)options('sessions',state.sessions.map(s=>({id:s.id,label:s.title||s.id})),'选择或新建会话',state.session||'');
  if(JSON.stringify(state.plans)!==lastPlans){
    lastPlans=JSON.stringify(state.plans);$('plan-progress').replaceChildren();
    if(state.plans?.length)$('plan-progress').append(element('div','共享 CAD 队列的最近计划','section-label'));
    for(const plan of state.plans||[]){
      const card=element('div',undefined,'tool');card.append(element('div',plan.request_id+' · '+plan.status,'tool-title'));
      for(const result of plan.results||[])card.append(element('div',result.step+' · '+result.code+' · 核验 '+result.verification.status,'step'));
      const event=plan.events?.at(-1);if(event?.type==='step_started')card.append(element('div','正在执行：'+event.step,'step'));
      if(plan.skipped_steps?.length)card.append(element('div','未执行：'+plan.skipped_steps.join(', '),'check'));
      $('plan-progress').append(card);
    }
  }
  const view=JSON.stringify([state.messages,state.tools]);
  if(view!==lastView) {
    lastView=view;
    const box=$('messages'),atBottom=box.scrollHeight-box.scrollTop-box.clientHeight<90;
    if(state.messages?.length) {
      box.replaceChildren();
      for(const message of state.messages){const row=element('article',undefined,'message '+message.role);row.append(element('div',message.role==='user'?'你':direct?'GLM':'OPENCODE','role'),element('div',message.text));if(message.files?.length)row.append(element('div',message.files.join(' · '),'file-names'));box.append(row);}
      if(atBottom)box.scrollTop=box.scrollHeight;
    } else box.replaceChildren(element('div',direct?'连接 CATIA，开始图文对话或多步骤任务。':'连接 OpenCode，开始图文对话或多步骤任务。','empty'));
    $('tools').replaceChildren();
    for(const tool of state.tools||[]) {
      const card=element('div',undefined,'tool'),title=element('div',undefined,'tool-title');
      title.append(element('strong',tool.name),element('span',tool.status));card.append(title);
      for(const program of tool.programs||[]) {
        const source=element('details');source.open=true;
        source.append(element('summary','实际 PTC 编排程序 · '+(program.request_id||'')),element('pre',program.code));card.append(source);
      }
      const plan=tool.feedback?.plan;
      if(plan?.results)for(const result of plan.results){card.append(element('div',result.step+' · '+result.tool+' · '+result.code,'step'));card.append(element('div','核验：'+result.verification.status+' / 完成：'+result.completion,'check'));}
      const detail=element('details'); detail.append(element('summary','查看实际工具返回'),element('pre',tool.text));card.append(detail);$('tools').append(card);
    }
  }
  if(state.active){operation=state.active;sessionStorage.setItem('phyxiOperation',operation);$('job-status').textContent='正在执行 · '+state.active;}
}
async function action(fn){if(requestBusy)return;requestBusy=true;setBusy(busy);try{await fn();}catch(error){notice(error.message,true);}finally{requestBusy=false;setBusy(busy);}}
$('connect').onclick=()=>action(async()=>{notice(direct?'正在连接 CATIA 工具…':'正在连接本机 OpenCode…');render(await api('connect',{}));notice('已连接。文字、图片与工具在同一会话中连续工作。');});
$('new').onclick=()=>action(async()=>{render(await api('new',choose()));notice('新对话已建立');});
$('sessions').onchange=()=>action(async()=>{if(!$('sessions').value)return;render(await api('select',{session:$('sessions').value}));if(!direct){$('models').value='';$('agents').value='';$('variants').value='';}notice(direct?'已切换会话':'已切换会话，沿用该会话模型和 Agent');});
$('models').onchange=()=>{const m=catalog.models.find(m=>m.providerID+'/'+m.id===$('models').value);options('variants',(m?.variants||[]).map(v=>({id:typeof v==='string'?v:v.id,label:typeof v==='string'?v:v.id})),'沿用模型变体');};
$('refresh').onclick=()=>action(async()=>{const state=await api('refresh',{});render(state);notice(state.pending?'原请求仍在执行或等待确认；未重发':'已有结果已刷新');});
$('full').onclick=()=>action(async()=>{await api('full',{});notice('已打开同一会话的 OpenCode 原生界面');});
$('interrupt').onclick=()=>action(async()=>{notice((await api('interrupt',{})).message);});
$('stop').onclick=()=>action(async()=>{await api('stop-waiting',{});notice('已停止前端等待，后端任务可能继续。刷新原会话核对，不重复发送。');});
function previews(){
  $('attachments').replaceChildren();
  for(const file of files){const card=element('div',undefined,'attachment');if(file.type.startsWith('image/')){const image=document.createElement('img');image.src=URL.createObjectURL(file);image.onload=()=>URL.revokeObjectURL(image.src);card.append(image);}card.append(element('span',file.name));$('attachments').append(card);}
}
function addFiles(items){if(busy)return;if(files.length+items.length>12)return notice('每轮最多12个附件',true);const next=[...files,...items];if(next.some(f=>f.size>8*1024*1024)||next.reduce((s,f)=>s+f.size,0)>16*1024*1024)return notice('单附件最多8MiB，每轮合计16MiB',true);files=next;previews();}
$('attach').onclick=()=>$('file').click();$('file').onchange=()=>{addFiles(Array.from($('file').files));$('file').value='';};
$('clear').onclick=()=>{files=[];previews();};
$('prompt').addEventListener('paste',event=>{const items=[...event.clipboardData.items].filter(i=>i.kind==='file').map(i=>i.getAsFile());if(items.length){event.preventDefault();addFiles(items);}});
function mode(enabled){taskMode=enabled;$('task-help').hidden=!enabled;$('chat-tab').classList.toggle('selected',!enabled);$('task-tab').classList.toggle('selected',enabled);$('prompt').placeholder=enabled?'每行一个目标，例如：\n创建制动盘原生零件\n检查体积和孔数\n保存并重新打开核对':'例如：按参考图创建五孔制动盘，检查体积并保存原生零件…';}
$('chat-tab').onclick=()=>mode(false);$('task-tab').onclick=()=>mode(true);
async function fileData(file){return new Promise((resolve,reject)=>{const r=new FileReader();r.onerror=reject;r.onload=()=>resolve({name:file.name,data:r.result.split(',')[1]});r.readAsDataURL(file);});}
$('send').onclick=()=>action(async()=>{
  let text=$('prompt').value.trim();if(!text&&!files.length)return;
  if(taskMode)text='请在同一轮中按顺序完成以下任务，使用实际工具结果反馈每一步。若支持catia_plan_run，可将明确的CATIA工具步骤合并为一次计划调用；遇到失败停止后续修改，报告已完成、失败和未执行项，不把未测量项标为通过。\n'+text.split('\n').filter(x=>x.trim()).map((x,i)=>(i+1)+'. '+x).join('\n');
  const payload={operation_id:crypto.randomUUID(),text,files:await Promise.all(files.map(fileData)),...choose()};
  // A lost HTTP response never triggers automatic POST replay.
  operation=payload.operation_id;sessionStorage.setItem('phyxiOperation',operation);
  const job=await api('send',payload);setBusy(job.status==='RUNNING');$('prompt').value='';files=[];previews();notice('任务已提交。工具反馈将持续更新。');
});
$('prompt').addEventListener('keydown',e=>{if(e.ctrlKey&&e.key==='Enter'){e.preventDefault();if(!busy&&!requestBusy)$('send').click();}});
async function poll(){
  try{
    if(!token)return notice('缺少本机会话认证，请使用启动入口重新打开。',true);
    const state=await api('state');render(state);
    const id=operation||sessionStorage.getItem('phyxiOperation');
    if(id){const job=await api('jobs/'+id);$('job-status').textContent=job.status+' · '+id+(job.message?'\n'+job.message:'');if(job.status!=='RUNNING'&&job.status!=='NOT_FOUND'){notice(job.status==='SUCCEEDED'?'本轮已完成。请查看实际工具反馈与核验结果。':'本轮状态：'+job.status+'。请刷新原会话核对。',job.status!=='SUCCEEDED');operation=null;sessionStorage.removeItem('phyxiOperation');}}
  }catch(error){if(busy)notice('连接暂时不可用，未重发请求。可稍后刷新原会话。',true);}
  finally{setTimeout(poll,900);}
}
async function observeModel(capture = false) {
  if (!direct || busy || requestBusy) return;
  await action(async () => {
    const panel = $('model-facts');
    panel.textContent = '正在读取活动文档…';
    const image = $('model-image');
    image.hidden = true;
    try {
      const watched=$('auto-dfm').dataset.doc;
      const state = await api('observe', {capture,auto_dfm:$('auto-dfm').checked && watched===modelPath ? watched : ''});
      if(state.dfm){
        const d=state.dfm, s=d.statuses;
        $('auto-result').textContent='DFM · 通过 '+(s.pass||0)+' · 未通过 '+(s.fail||0)+' · 待核对 '+(s.unresolved||0)+
          (d.cached?' · 模型未变化':' · 更新 '+d.updated+' 条，修改后请保存');
      }
      bindModel(state);
      if (!state.document_id) {
        panel.textContent = 'CATIA 中没有打开的文档';
        return;
      }
      const doc = state.document;
      const features = (doc.bodies || []).flatMap(body => body.features);
      panel.replaceChildren(element('strong', doc.name), element('div', '快照 ' + state.revision));
      if (doc.type === 'CATPart') {
        panel.append(element('div', features.length + ' 个特征 · ' + (doc.parameters_count ?? '—') + ' 个参数'));
        if (state.inertia?.volume_mm3 != null) {
          panel.append(element('div', '体积 ' + state.inertia.volume_mm3 + ' mm³'));
        }
        if (features.length) panel.append(element('div', features.slice(0, 20).join(' · ')));
      }
      for (const item of state.reviews) {
        const label = item.kind === 'face' ? '已关联原生面' :
          item.kind === 'measurement' ? item.target + ' ' + item.actual + ' · ' + item.health :
          item.text || item.axis + ' = ' + item.offset_mm + ' mm';
        panel.append(element('div', item.id + ' · ' + label,
          item.health === 'fail' || item.severity === 'error' ? 'review-error' : 'review-item'));
      }
      if (state.jpeg) {
        image.src = 'data:image/jpeg;base64,' + state.jpeg;
        image.hidden = false;
      }
    } catch (error) {
      panel.textContent = error.message;
      bindModel({});
    }
  });
}
$('observe').onclick = () => observeModel();
$('capture').onclick = () => observeModel(true);
let modelPath, pageOffset=0, pendingWatch=false, watchController;
const planes=new Map();
function bindModel(state) {
  bindDrawing(state);
  const next=state.document?.type==='CATPart' ? state.document_id : null;
  $('native-review').hidden=!next;
  if(next===modelPath)return;
  $('auto-dfm').checked=false;
  $('auto-dfm').disabled=!next;
  $('auto-dfm').dataset.doc='';
  $('auto-result').textContent='';
  modelPath=next;
  $('face-controls').hidden=true;
  $('faces').replaceChildren();
  $('review-status').textContent='';
  $('note').value='';
  $('depth').hidden=true;
  $('reset-clip').disabled=!planes.has(modelPath);
}
function review(actionName, extra={}, onResult) {
  if(busy || requestBusy || !modelPath) return;
  return action(async()=>{
    const status=$('review-status');
    status.textContent='正在读取 CATIA…';
    try {
      const result=await api('review',{document_id:modelPath,action:actionName,...extra});
      if(result.jpeg) {
        $('model-image').src='data:image/jpeg;base64,'+result.jpeg;
        $('model-image').hidden=false;
      }
      status.textContent=onResult ? onResult(result) : '操作完成';
      if(result.capture_failed){
        $('model-image').hidden=true;
        status.textContent+=' · 截图失败，请手动刷新查看，勿重复写入';
      }
    } catch(e) {status.textContent=e.message+' · 请核对实际状态，勿重发修改';}
  });
}
function listFaces(offset){
  review('faces',{offset,limit:20},data=>{
    pageOffset=offset;
    $('faces').replaceChildren(...data.items.map((item,i)=>new Option((i+offset+1)+' · '+item.type,item.label)));
    $('prev-faces').disabled=!offset;
    $('next-faces').disabled=offset+20>=data.count;
    $('face-controls').hidden=!data.items.length;
    return data.count+' 个原生面 · 序号仅用于本页显示';
  });
}
$('get-faces').onclick=()=>listFaces(0);
$('prev-faces').onclick=()=>listFaces(pageOffset-20);
$('next-faces').onclick=()=>listFaces(pageOffset+20);
$('clear-face').onclick=()=>review('clear',{capture:true});
$('highlight').onclick=()=>review('highlight',{label:$('faces').value,capture:true});
$('color-face').onclick=()=>review('color',{label:$('faces').value,capture:true,
  rgb:$('tint').value.slice(1).match(/../g).map(x=>parseInt(x,16))},r=>'已回读 RGB '+r.rgb.join(' / '));
$('annotate').onclick=()=>{
  const text=$('note').value.trim();
  if(!text){$('review-status').textContent='请填写标注文字';return;}
  review('annotate',{text,label:$('faces').value,capture:true},r=>'标注已写入 · '+r.text);
};
$('clip').onclick=()=>review('clip',{},r=>{
  if(!planes.has(modelPath))planes.set(modelPath,r);
  const input=$('depth');
  input.min=Math.max(.01,r.focus-(r.far-r.focus)*.98);
  input.max=r.far-.01;
  input.step=.01;
  input.value=r.mode===1?r.near:r.focus;
  input.hidden=false;
  $('reset-clip').disabled=false;
  return '拖动后松开，在 CATIA 沿视线裁剪';
});
$('depth').oninput=()=>{$('review-status').textContent='近裁剪距离 '+$('depth').value;};
$('depth').onchange=()=>review('clip',{mode:1,near:Number($('depth').value),capture:true},
  r=>'当前近裁剪距离 '+r.near.toFixed(2));
$('reset-clip').onclick=()=>{
  const {mode,near,far}=planes.get(modelPath);
  review('clip',{mode,near,far,capture:true},()=>{
    planes.delete(modelPath);$('depth').hidden=true;$('reset-clip').disabled=true;
    return '已恢复原视口裁剪设置';
  });
};
async function watch(signal){
  let cursor='';
  while(!signal.aborted){
    try{
      const response=await fetch('/api/events?watch=1&tail=1',{signal,headers:{
        Authorization:'Bearer '+token,...(cursor?{'Last-Event-ID':cursor}:{})}});
      if(!response.ok)throw Error('SSE '+response.status);
      $('watch-status').textContent='事件流已连接';
      const reader=response.body.pipeThrough(new TextDecoderStream()).getReader();
      let buffer='';
      while(!signal.aborted){
        const {value,done}=await reader.read();
        if(done)break;
        const frames=(buffer+value).split('\n\n');
        buffer=frames.pop();
        for(const frame of frames){
          const id=frame.match(/^id: (\d+)/m);
          if(!id)continue;
          cursor=id[1];
          if(/^event: (cad_activity|catia_window|\w+_changed|removed)$/m.test(frame)){
            pendingWatch=true;
            $('watch-status').textContent='已收到事件 '+cursor;
          }
        }
      }
    }catch(e){
      if(signal.aborted)return;
      $('watch-status').textContent='事件流重连中，保留定时复核';
    }
    await new Promise(resolve=>setTimeout(resolve,3000));
  }
}
$('auto-dfm').disabled=true;
$('auto-dfm').onchange=()=>{
  $('auto-dfm').dataset.doc=$('auto-dfm').checked?modelPath:'';
  if($('auto-dfm').checked){
    $('watch-model').checked=true;
    $('watch-model').onchange();
  }else $('auto-result').textContent='';
};
$('watch-model').onchange=()=>{
  if(!$('watch-model').checked){
    $('auto-dfm').checked=false;
    $('auto-result').textContent='';
  }
  watchController?.abort();
  $('watch-status').textContent='';
  if($('watch-model').checked){
    pendingWatch=true;
    watchController=new AbortController();
    watch(watchController.signal);
  }
};
setInterval(()=>{pendingWatch=true;},30000);
setInterval(()=>{
  if(!pendingWatch || busy || requestBusy || $('pmi-dialog').open || !$('watch-model').checked ||
    !$('cad-review').open || document.hidden) return;
  pendingWatch=false;
  observeModel(!$('model-image').hidden);
},1000);
poll();


let draftingPath = null;
function bindDrawing(state) {
  const type=state.document?.type;
  const path=state.document_id;
  if(draftingPath!==path){
    $('draft-depth').value='';
    $('draft-view').value='Profile';
    $('draft-views').value='XY,XZ,YZ';
  }
  draftingPath=path && /\.(CATPart|CATDrawing)$/i.test(path) ? path : null;
  $('draft-source').textContent=draftingPath || '请读取已保存的 CATPart 或 CATDrawing';
  $('draft-part').hidden=!draftingPath || type!=='CATPart';
  $('draft-sheet').hidden=!draftingPath || type!=='CATDrawing';
}
function draft(actionName){
  if(busy||requestBusy||!draftingPath)return;
  const args={document_id:draftingPath,action:actionName};
  const result=$('draft-result');
  if(['project','flatten','ortho'].includes(actionName)){
    args.plane=$('draft-plane').value.toLowerCase();
    args.pdf=$('draft-pdf').checked;
    args.dfm_index=$('draft-dfm').checked;
    args.dimensions=$('draft-dims').checked;
    if(actionName==='ortho')delete args.plane;
  }
  if(['analyze','reconstruct'].includes(actionName)){
    const names=$('draft-views').value.split(/[,，]/).map(v=>v.trim());
    if(names.length!==3||!names.every(Boolean)||new Set(names).size!==3){
      result.textContent='请输入三个不同的视图名';return;
    }
    args.view_names=names;
  }
  if(['profile','rebuild'].includes(actionName)){
    args.view_name=$('draft-view').value.trim();
    if(!args.view_name){result.textContent='请输入独立二维视图名称';return;}
    if(actionName==='rebuild'){
      args.thickness_mm=Number($('draft-depth').value);
      if(!(args.thickness_mm>0)){result.textContent='请明确输入拉伸厚度';return;}
    }
  }
  return action(async()=>{
    result.textContent='正在处理，请勿切换 CATIA 文档…';
    try{
      const r=await api('drafting',args);
      if(actionName==='inspect'){
        result.textContent=r.sheet+' · '+r.views.map(v=>v.name+'（'+(v.linked?'关联':'独立')+'，'+v.dimensions+' 个尺寸）').join(' / ');
      }else if(actionName==='analyze'){
        const types={step:'阶梯孔段',through:'通孔',blind:'盲孔',boss:'凸台',ring:'轮缘'};
        result.textContent='基板 '+r.base_mm+' mm · '+r.hole_count+' 个孔位 · '+(r.window_count?r.window_count+' 个窗口 · ':'')+'预计体积 '+r.expected_mm3.toFixed(3)+' mm³';
        for(const f of r.features)result.append(element('div',types[f.kind]+' ('+f.center.join(', ')+') Ø'+2*f.radius+' · Z '+f.start+' 到 '+f.end));
      }else if(actionName==='profile'){
        result.textContent='外轮廓 '+r.outer.length+' 段 · '+r.holes.length+' 个圆孔 · 净面积 '+r.area_mm2.toFixed(3)+' mm²';
      }else{
        result.textContent=(r.limitation?'仅外形尺寸，未验证逆向建模（'+r.limitation+'）。':'')+(r.measurements?.length?'已排布 '+r.measurements.length+' 个尺寸。':'')+'已保存 '+r.document_id+(r.pdf?' 及 '+(r.pdfs||[r.pdf]).join('、'):'')+
          (r.volume_mm3!=null?' · 体积 '+r.volume_mm3.toFixed(3)+' mm³':'')+'。请重新读取模型。';
        bindModel({});
      }
    }catch(e){result.textContent=e.message+'。请检查当前文档和输出文件，未自动重发。';}
  });
}
for(const [id,op] of Object.entries({ortho:'ortho',analyze:'analyze',reconstruct:'reconstruct',project:'project',flat:'flatten',inspect:'inspect',profile:'profile',rebuild:'rebuild'})){
  $('draft-'+id).onclick=()=>draft(op);
}
