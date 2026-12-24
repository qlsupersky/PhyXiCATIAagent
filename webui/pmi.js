'use strict';
(()=>{
  const dialog=$('pmi-dialog'),status=$('pmi-result'),pad=$('draw-pad');
  let doc,selection,tab='note',offset=0,shapes=[],start=null,working=false;
  function report(text,bad=false){
    status.textContent=text;
    status.classList.toggle('bad',bad);
  }
  async function request(op,params={},done=()=>{}){
    if(working||busy||!doc)return;
    working=true;
    const controls=[...dialog.querySelectorAll('button,input,select,textarea')].filter(el=>!el.disabled);
    controls.forEach(el=>{el.disabled=true;});
    report('正在读取 CATIA…');
    try{
      const r=await api('pmi',{action:op,document_id:doc,...params});
      controls.forEach(el=>{el.disabled=false;});
      done(r);
    }catch(err){
      controls.forEach(el=>{el.disabled=false;});
      if(op==='dfm_scan'||op==='dfm_recheck')$('scan-output').textContent='未完成，详见下方错误信息';
      report(err.message+' · 请核对原生标注列表，避免重复写入。',true);
    }finally{working=false;}
  }
  const number=v=>Number(v.toFixed(5));
  function showSelection(r){
    selection=r.count?r:null;
    $('pmi-picked').replaceChildren(...r.items.map(obj=>{
      const el=element('div',obj.type+' · '+obj.label);
      el.title=obj.label;
      return el;
    }));
    if(!selection)$('pmi-picked').textContent='没有选择对象';
    $('pmi-comments').replaceChildren(...(r.comments||[]).map(n=>element('p',n.text,'review-item')));
    if(r.count===2)$('pmi-dim').value='distance';
    report('已选 '+r.count+' 项 · 本地批注 '+(r.comments||[]).length+' 条');
  }
  function reset(){
    selection=null;
    $('pmi-picked').textContent='请重新读取当前选择';
    $('pmi-comments').replaceChildren();
  }
  function switchTab(name){
    tab=name;
    for(const id of ['note','datum','dimension','dfm'])$('pmi-'+id).hidden=id!==name;
    for(const b of dialog.querySelectorAll('[data-tab]'))b.classList.toggle('primary',b.dataset.tab===tab);
    $('pmi-local').hidden=name!=='note';
    $('pmi-measure').hidden=name!=='dimension';
    $('pmi-apply').textContent={note:'写入三维批注',datum:'写入基准',dimension:'写入尺寸',dfm:'写入 DFM 批注'}[tab];
  }
  async function open(draw,which='note'){
    if(busy||requestBusy||working)return;
    await observeModel();
    if(!modelPath){notice('请先打开已保存的 CATPart',true);return;}
    if(doc!==modelPath){
      shapes=[];
      $('pmi-text').value='';
      for(const field of ['dfm-id','dfm-text','dfm-min','dfm-rule']) $(field).value='';
      $('scan-output').textContent='';
      $('scan-rows').replaceChildren();
      for(const rule of ['radius','gap','diameter'])$('scan-'+rule).value='';
      $('pmi-objects').replaceChildren();
    }
    doc=modelPath;
    reset();
    $('pmi-path').textContent=doc;
    $('pmi-records').replaceChildren();
    $('pmi-title').textContent=draw?'自定义草图':'批注与 PMI';
    $('draw-work').hidden=!draw;
    $('pmi-work').hidden=draw;
    $('pmi-list').hidden=draw;
    switchTab(which);
    report('');
    dialog.showModal();
    if(draw)paint();
    else await request('selection',{},showSelection);
  }
  $('pmi-close').onclick=()=>dialog.close();
  dialog.oncancel=e=>{if(working)e.preventDefault();};
  $('open-pmi').onclick=()=>open(false);
  $('open-draw').onclick=()=>open(true);
  $('pmi-read').onclick=()=>request('selection',{},showSelection);
  for(const b of dialog.querySelectorAll('[data-tab]'))b.onclick=()=>switchTab(b.dataset.tab);
  function browse(page){
    reset();
    $('pmi-objects').replaceChildren();
    const kind=$('pmi-kind').value;
    request('browse',{kind,offset:page,limit:30},r=>{
      if(kind!==$('pmi-kind').value)return;
      offset=page;
      r.items.forEach((obj,i)=>{
        const opt=new Option((page+i+1)+'  '+obj.type+' · '+obj.label,obj.label);
        opt.title=obj.label;
        $('pmi-objects').add(opt);
      });
      $('pmi-prev').disabled=!offset;
      $('pmi-next').disabled=offset+30>=r.count;
      report('共 '+r.count+' 项 · 可按 Ctrl 在当前页多选');
    });
  }
  $('pmi-browse').onclick=()=>browse(0);
  $('pmi-prev').onclick=()=>browse(Math.max(0,offset-30));
  $('pmi-next').onclick=()=>browse(offset+30);
  $('pmi-kind').onchange=()=>{$('pmi-objects').replaceChildren();offset=0;};
  $('pmi-pick').onclick=()=>{
    const labels=[...$('pmi-objects').selectedOptions].map(item=>item.value);
    if(!labels.length)return report('请选中对象',true);
    request('pick',{kind:$('pmi-kind').value,labels},showSelection);
  };
  function detail(r){
    const tol=r.tolerance?.[0]?'  (+'+r.tolerance[4]+' / '+r.tolerance[5]+')':'';
    return [r.name,r.type,r.text??r.datum??(r.value==null?'':number(r.value)+' mm'+tol)].join(' · ');
  }
  function scan(write,refresh=false){
    const rules={};
    if(!refresh){
      for(const k of ['diameter','radius','gap']){
        const raw=$('scan-'+k).value;
        if(!raw)continue;
        if(!(Number(raw)>0&&Number(raw)<=100000))return report('下限应为 0 到 100000 之间的正数',true);
        rules[k]=Number(raw);
      }
      if(!Object.keys(rules).length)return report('请填写至少一项工艺下限',true);
    }
    const body={write,limit:100};
    if(!refresh)Object.assign(body,{rules,severity:$('dfm-level').value,text:$('dfm-text').value.trim()||'复核工艺下限及几何尺寸'});
    $('scan-output').textContent='正在读取实体及标注…';
    $('scan-rows').replaceChildren();
    request(refresh?'dfm_recheck':'dfm_scan',body,r=>{
      const s=r.statuses||{}, c=r.coverage;
      const msg=refresh ? '已更新 '+r.updated+' 条 · 通过 '+(s.pass||0)+' · 未通过 '+(s.fail||0)+' · 待核对 '+(s.unresolved||0) :
        c.Bodies+' 个实体容器 · '+c.Face+' 个面 · 异常 '+r.count+' 项 · 新增 '+r.written.length+' 条 · 待写 '+r.pending+' 条';
      $('scan-output').textContent=msg+(r.items.length<r.count?'（显示前 100 项）':'')+(r.errors?.length?' · 有未测对象':'');
      for(const row of r.items){
        const state={pass:'通过',fail:'未通过',unresolved:'待核对'}[row.status]||(row.existing?'已有批注':'低于下限');
        const rule={gap:'间距',radius:'半径',diameter:'直径'}[row.rule];
        const label=(row.existing||row.issue_id)+' '+state+(rule?' · '+rule+' '+number(row.actual_mm)+' / 下限 '+row.minimum_mm+' mm':'');
        const suffix=(row.previous_limit_mm!=null?' · 原批注下限 '+row.previous_limit_mm+' mm，未改写':'')+(row.reason?' · '+row.reason:'');
        $('scan-rows').append(element('div',label+suffix,row.status==='pass'?'review-item':'review-error'));
      }
      report(msg);
    });
  }
  $('scan-only').onclick=()=>scan(false);
  $('scan-write').onclick=()=>scan(true);
  $('scan-recheck').onclick=()=>scan(true,true);
  $('dfm-check').onclick=()=>apply('dfm_check');
  $('dfm-list').onclick=()=>request('dfm_list',{limit:100},r=>{
    $('pmi-records').replaceChildren(...r.items.map(n=>element('div',detail(n))));
    report('DFM 共 '+r.count+' 项，显示前 '+r.items.length+' 项');
  });
  $('pmi-list').onclick=()=>request('list',{limit:100},r=>{
    $('pmi-records').replaceChildren(...r.items.map(n=>element('div',detail(n))));
    report('原生标注共 '+r.count+' 项，显示前 '+r.items.length+' 项');
  });
  function apply(op){
    if(!selection)return report('请先读取选择集',true);
    const args={token:selection.token};
    if(['note','comment','datum'].includes(op)){
      args.text=(op==='datum'?$('pmi-letter'):$('pmi-text')).value.trim();
      if(!args.text)return report('请输入文字或基准代号',true);
    }
    if(op==='dfm'||op==='dfm_check'){
      const rule=$('dfm-rule').value;
      if(rule){
        args.rule=rule;
        args.minimum_mm=Number($('dfm-min').value);
        if(!(args.minimum_mm>0))return report('请输入正数工艺下限',true);
      }else if(op==='dfm_check')return report('请选择一个测量规则',true);
      if(op==='dfm'){
        args.issue_id=$('dfm-id').value.trim();
        args.severity=$('dfm-level').value;
        args.text=$('dfm-text').value.trim();
        if(!/^[a-zA-Z0-9_-]{1,28}$/.test(args.issue_id)||!args.text)
          return report('请填写编号（字母、数字、下划线或短横线）和修改建议',true);
      }
    }
    if(tab==='dimension'&&op!=='measure'){
      args.semantic=$('pmi-semantic').checked;
      const t=$('pmi-tol').value;
      if(t){
        if(!(Number(t)>0))return report('公差需为正数',true);
        args.tolerance=Number(t);
      }
    }
    const x=$('pmi-x').value,y=$('pmi-y').value;
    if((x==='')!==(y===''))return report('标注位置请同时填写 X、Y，或同时留空',true);
    if(x){args.x=Number(x);args.y=Number(y);}
    request(op,args,r=>{
      if(r.written===false && r.actual_mm!=null){
        return report((r.passes?'通过':'低于下限')+' · 实测 '+number(r.actual_mm)+' mm · 下限 '+r.minimum_mm+' mm · 未写入',!r.passes);
      }
      if(op==='comment'){showSelection(r);return;}
      if(op==='measure'){
        const names={minimum_mm:'最小距离',length_mm:'长度',radius_mm:'半径',diameter_mm:'直径'};
        return report(Object.entries(r).filter(([k])=>names[k]).map(([k,v])=>names[k]+' '+number(v)+' mm').join(' · '));
      }
      report('已写入 '+detail(r));
      $('pmi-records').prepend(element('div',detail(r)));
    });
  }
  $('pmi-local').onclick=()=>apply('comment');
  $('pmi-measure').onclick=()=>apply('measure');
  $('pmi-apply').onclick=()=>apply(tab==='dimension'?$('pmi-dim').value:tab);
  $('pmi-text').onkeydown=e=>{
    if(e.key==='Enter'&&!e.shiftKey&&!e.isComposing&&!e.repeat){e.preventDefault();apply('note');}
  };
  $('radial').onchange=async()=>{
    const box=$('radial');box.disabled=true;
    try{
      const state=await api('radial',{enabled:box.checked});
      box.checked=state.enabled;
      $('radial-status').textContent=state.detail;
      notice(box.checked?'CATIA 快捷菜单已开启。关闭此页前可取消勾选。':'CATIA 快捷菜单已关闭');
    }catch(e){box.checked=false;$('radial-status').textContent=e.message;notice(e.message,true);}
    finally{box.disabled=false;}
  };
  function paint(preview){
    const ctx=pad.getContext('2d');
    ctx.clearRect(0,0,400,300);
    for(let i=0;i<=400;i+=20){
      ctx.fillStyle=i===200?'#709898':'#dbe8e9';ctx.fillRect(i,0,1,300);
    }
    for(let i=10;i<=300;i+=20){
      ctx.fillStyle=i===150?'#709898':'#dbe8e9';ctx.fillRect(0,i,400,1);
    }
    ctx.save();ctx.translate(200,150);ctx.scale(2,-2);ctx.lineWidth=1;
    for(const shape of preview?[...shapes,preview]:shapes){
      const [x,y,a,b]=shape.points;
      ctx.strokeStyle=shape===preview?'#d78323':'#126b68';
      ctx.beginPath();
      if(shape.type==='rect')ctx.rect(x,y,a-x,b-y);
      if(shape.type==='line'){ctx.moveTo(x,y);ctx.lineTo(a,b);}
      if(shape.type==='circle'||shape.type==='point')ctx.arc(x,y,shape.type==='circle'?a:1,0,2*Math.PI);
      ctx.stroke();
    }
    ctx.restore();
    $('draw-count').textContent=shapes.length+' / 100';
    $('draw-list').replaceChildren(...shapes.map(o=>element('div',o.type+'  '+o.points.join(', '))));
  }
  const coords=e=>{
    const b=pad.getBoundingClientRect();
    return [Math.round(200*(e.clientX-b.left)/b.width-100),Math.round(75-150*(e.clientY-b.top)/b.height)];
  };
  function shape(end){
    const type=$('draw-kind').value;
    const points=type==='circle'?[...start,number(Math.hypot(end[0]-start[0],end[1]-start[1]))]:
      type==='point'?end:[...start,...end];
    return {type,points};
  }
  function add(o){
    const [x,y,a,b]=o.points;
    if(o.points.length!==({point:2,circle:3,line:4,rect:4})[o.type]||!o.points.every(Number.isFinite)||
      (o.type==='circle'&&a<=0)||(o.type==='rect'&&(x===a||y===b))||(o.type==='line'&&x===a&&y===b))
      return report('请检查点数、半径及线段长度',true);
    if(shapes.length>=100)return report('每张草图最多 100 个图形',true);
    shapes.push(o);paint();report('');
  }
  pad.onpointerdown=e=>{if(working)return;pad.setPointerCapture(e.pointerId);start=coords(e);};
  pad.onpointermove=e=>{if(start)paint(shape(coords(e)));};
  pad.onpointerup=e=>{if(start)add(shape(coords(e)));start=null;paint();};
  pad.onpointercancel=()=>{start=null;paint();};
  $('draw-kind').onchange=()=>{
    $('draw-help').textContent=({circle:'圆心 X, Y, 半径',rect:'对角点 X1, Y1, X2, Y2',line:'端点 X1, Y1, X2, Y2',point:'点 X, Y'})[$('draw-kind').value];
  };
  $('draw-kind').onchange();
  $('draw-add').onclick=()=>add({type:$('draw-kind').value,points:$('draw-coords').value.trim().split(/[\s,，]+/).map(Number)});
  $('draw-clear').onclick=()=>{shapes=[];paint();};
  $('draw-undo').onclick=()=>{shapes.pop();paint();};
  $('draw-save').onclick=()=>{
    if(!shapes.length)return report('请先绘制图形',true);
    request('sketch',{shapes,plane:$('draw-plane').value.toLowerCase()},r=>{
      report('已写入 '+r.name+' · '+r.primitives+' 个几何元素');
      shapes=[];paint();
    });
  };
})();
