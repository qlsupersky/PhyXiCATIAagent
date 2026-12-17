// CATIA-Conn operation_script_exec. Use a fresh request_id. args.spokes = 8..24.
const count=args.spokes ?? 16;
assert(Number.isInteger(count) && count>=8 && count<=24, 'Invalid spoke count');
const lines=['Language="VBSCRIPT"','Sub CATMain(runId, outputPath, resultPath)',
 'Dim doc,part,body,sk,f,op','Set doc=CATIA.Documents.Add("Part")',
 'Set part=doc.Part','Set body=part.MainBody','body.Name="Own_" & runId',
 'doc.Product.PartNumber="ConnectWheel"'];
const features=[];
const profile=(name,depth,cut,draw)=>{
  lines.push('part.InWorkObject=body','Set sk=body.Sketches.Add(part.OriginElements.PlaneXY)',
    'sk.Name="'+name+'Profile"','Set f=sk.OpenEdition()');
  draw();
  lines.push('sk.CloseEdition','Set op=part.ShapeFactory.AddNew'+(cut?'Pocket':'Pad')+'(sk,'+depth+')',
    'op.Name="'+name+'"');
  if(cut)lines.push('op.IsSymmetric=True');
  lines.push('part.Update');
  features.push({name,depth_mm:depth,symmetric:cut});
};
const num=x=>x.toFixed(7);
const circle=(r,x=0,y=0)=>lines.push('f.CreateClosedCircle '+[x,y,r].map(num).join(','));
const polar=(r,a)=>[r*Math.cos(a),r*Math.sin(a)];
const pi=Math.PI;
profile('Web',20,false,()=>circle(220));
profile('Barrel',145,false,()=>{circle(220);circle(208);});
profile('Hub',65,false,()=>circle(86));
let removed=0;
profile('Windows',180,true,()=>{
  for(let i=0;i<count;i++){
    const a=2*pi*i/count, d=pi/count;
    const poly=[polar(97,a-.51*d),polar(196,a-.49*d),polar(196,a+.82*d),polar(97,a+.51*d)];
    for(let j=0;j<4;j++){
      const p=poly[j], q=poly[(j+1)%4];
      removed+=(p[0]*q[1]-p[1]*q[0])/2;
      lines.push('f.CreateLine '+[...p,...q].map(num).join(','));
    }
  }
});
profile('BoltHoles',180,true,()=>{for(let i=0;i<5;i++)circle(7,...polar(58,2*pi*i/5));});
profile('Bore',180,true,()=>circle(33));
lines.push('End Sub');
const volume=pi*((220**2-208**2)*145+208**2*20+86**2*45-(33**2+5*7**2)*65)-removed*20;
const job=(await tools.native_modeling.modeling_execute({request_id:connectorRequestId+'-wheel',
  requirement:'Create an editable wheel with '+count+' windows, five bolt holes and center bore.',
  macro_ascii:lines.join('\n')+'\n',checks:{features,sketch_count:features.length,volume_mm3:volume},
  summary:'Wheel with swept polygon windows and analytical volume check.'})).data;
assert(job.final.passed && job.reopened_readback.passed,'Wheel verification failed');
return {model:job.final.model,expected:volume,volume:job.reopened_readback.volume_mm3,spokes:count};
