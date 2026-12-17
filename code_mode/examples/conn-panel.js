// Use operation_script_exec with {kind:'roof'|'fender', dest:'...unique.CATPart'}.
// Caller must reserve a NEW absolute path. No edits to existing documents.
const roof=args.kind==='roof';
assert(roof || args.kind==='fender','Choose panel kind');
assert(/^[A-Za-z]:[\\/].+\.CATPart$/i.test(args.dest),'Absolute new path required');
const active=async ()=>(await v5.catia_get_active_document_info({})).data;
const prior=(await v5.catia_list_documents({})).data;
const name='Panel'+connectorRequestId.replace(/[^a-z0-9]/gi,'').slice(-12);
await v5.catia_new_part({name});
const initial=await active();
assert(initial.type==='CATPart' && initial.bodies.every(b=>!b.features.length));
assert(!Array.isArray(prior)||!prior.some(d=>d.path===initial.path),'Not a new document');
const steps=[];
const add=(tool,parameters)=>steps.push({id:'s'+steps.length,tool:'catia_'+tool,arguments:parameters});
add('gsd_create_geoset',{name:'Style'});
const sections=[];
for(let i=0;i<=6;i++){
  const u=(i-3)/3, points=[];
  for(let j=0;j<=6;j++){
    const v=(j-3)/3;
    points.push(roof?[710*u,460*v,110-36*u*u-50*v*v+7*u*v]:
      [555*u,80-30*u*u-39*v*v+8*u*v+4*v*v*v,310*v]);
  }
  sections.push('Curve'+i);
  add('gsd_spline',{name:sections[i],points});
}
add('gsd_multi_section_surface',{sections,name:'OuterSkin'});
add('gsd_thick_surface',{surface:'OuterSkin',thickness1:2,thickness2:0});
const sketch=()=>add('create_sketch',{plane:roof?'xy':'zx'});
const pocket=()=>{add('close_sketch',{});add('pocket',{depth:320,symmetric:true});};
sketch();
if(roof)add('sketch_rectangle',{x1:-270,y1:-165,x2:270,y2:165});
else add('sketch_circle',{cx:-300,cy:0,radius:330});
pocket();
sketch();
for(const x of [-1,1])for(const y of [-1,1])
  add('sketch_circle',{cx:x*(roof?630:252),cy:y*(roof?392:498),radius:8});
pocket();
const guard={id:'guard',tool:'catia_get_active_document_info',expect:[{path:'/path',value:initial.path}]};
await v5.catia_plan_run({request_id:connectorRequestId+'-panel',steps:[guard,...steps]});
const before=await active();
assert(before.path===initial.path && before.bodies[0].features.length===3);
await v5.catia_save_document({file_path:args.dest});
assert((await active()).path===args.dest);
await v5.catia_review({document_id:args.dest,action:'geoset_visibility',feature:'Style',visible:false});
await v5.catia_save_document({});
await v5.catia_close_document({save:false});
await v5.catia_open_document({file_path:args.dest});
const doc=await active();
assert(doc.path===args.dest && doc.bodies[0].features.length===3);
return {kind:args.kind,points:49,features:doc.bodies[0].features,volume:(await v5.catia_get_inertia({})).data.volume_mm3};
