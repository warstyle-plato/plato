// Screen-pixel smart guides for protected SVG plan editing. No persistent geometry.
const NS='http://www.w3.org/2000/svg';
const EPS=1e-6;
const num=x=>Number.isFinite(x);
const midpoint=(a,b)=>(a+b)/2;
function point(m,x,y){return {x:m.a*x+m.c*y+m.e,y:m.b*x+m.d*y+m.f};}
function matrix(svg,node){try{return svg.getCTM().inverse().multiply(node.getCTM());}catch{return null;}}
function bounds(svg,node){try{const b=node.getBBox(),m=matrix(svg,node);if(!m)return null;const p=[point(m,b.x,b.y),point(m,b.x+b.width,b.y),point(m,b.x,b.y+b.height),point(m,b.x+b.width,b.y+b.height)];return {left:Math.min(...p.map(v=>v.x)),right:Math.max(...p.map(v=>v.x)),top:Math.min(...p.map(v=>v.y)),bottom:Math.max(...p.map(v=>v.y))};}catch{return null;}}
function anchor(svg,node){const m=matrix(svg,node);return m?point(m,0,0):null;}
function axes(box){return {x:[box.left,midpoint(box.left,box.right),box.right],y:[box.top,midpoint(box.top,box.bottom),box.bottom]};}
function addBox(targets,b,kind){const a=axes(b);for(const axis of ['x','y'])for(const v of a[axis])targets[axis].push({value:v,kind});}
function lineSegment(targets,a,b){
 if(Math.hypot(a.x-b.x,a.y-b.y)<EPS)return;
 if(Math.abs(a.x-b.x)<EPS)targets.x.push({kind:'wall',value:a.x,min:Math.min(a.y,b.y),max:Math.max(a.y,b.y)});
 if(Math.abs(a.y-b.y)<EPS)targets.y.push({kind:'wall',value:a.y,min:Math.min(a.x,b.x),max:Math.max(a.x,b.x)});
}
// Only true straight-axis segments. Unsupported curves/arcs produce no wall guides.
function pathSegments(d){
 const t=d?.match(/[a-zA-Z]|[-+]?(?:\d*\.\d+|\d+\.?)(?:[eE][-+]?\d+)?/g)||[];
 if(t.some(x=>/^[A-Za-z]$/.test(x)&&!/[MLHVZmlhvz]/.test(x)))return [];
 let i=0,cmd=null,c={x:0,y:0},first=null,segments=[];
 while(i<t.length){
  if(/^[A-Za-z]$/.test(t[i])){cmd=t[i++];if(/[Zz]/.test(cmd)){if(first)segments.push([c,first]);c=first??c;cmd=null;continue;}}
  if(!cmd)return [];
  const rel=cmd===cmd.toLowerCase(),op=cmd.toUpperCase(),n=op==='H'||op==='V'?1:2;
  if(i+n>t.length)return [];
  const values=t.slice(i,i+n).map(Number);if(values.some(x=>!num(x)))return [];i+=n;
  let next={x:c.x,y:c.y};
  if(op==='H')next.x=(rel?c.x:0)+values[0];
  else if(op==='V')next.y=(rel?c.y:0)+values[0];
  else{next.x=(rel?c.x:0)+values[0]; next.y=(rel?c.y:0)+values[1];}
  if(op==='M'){first=next;cmd=rel?'l':'L';}else segments.push([c,next]);
  c=next;
 }
 return segments;
}
function wallSegments(svg,targets){
 for(const n of svg.querySelectorAll('#Wall path,#Wall line,#Wall rect,#Wall polygon,#Wall polyline')){
  const m=matrix(svg,n);if(!m)continue;const tag=n.localName,attr=k=>Number(n.getAttribute(k)),ps=(x,y)=>({x,y});let segments=[];
  if(tag==='path')segments=pathSegments(n.getAttribute('d'));
  else if(tag==='line')segments=[[ps(attr('x1'),attr('y1')),ps(attr('x2'),attr('y2'))]];
  else if(tag==='rect'){const x=attr('x'),y=attr('y'),w=attr('width'),h=attr('height');const a=ps(x,y),b=ps(x+w,y),c=ps(x+w,y+h),d=ps(x,y+h);segments=[[a,b],[b,c],[c,d],[d,a]];}
  else{const p=Array.from(n.points||[],a=>ps(a.x,a.y));for(let i=1;i<p.length;i++)segments.push([p[i-1],p[i]]);if(tag==='polygon'&&p.length>2)segments.push([p.at(-1),p[0]]);}
  for(const [a,b] of segments){const p=point(m,a.x,a.y),q=point(m,b.x,b.y);if([p.x,p.y,q.x,q.y].every(num))lineSegment(targets,p,q);}
 }
}
function targetSet(svg,exclude){
 const targets={x:[],y:[]};const vb=svg.viewBox.baseVal;
 addBox(targets,{left:vb.x,right:vb.x+vb.width,top:vb.y,bottom:vb.y+vb.height},'bounds');
 for(const n of svg.querySelectorAll('#Furniture > g')){
  if(n===exclude||n.contains(exclude))continue;const b=bounds(svg,n);if(b)addBox(targets,b,'furniture');
 }
 for(const n of svg.querySelectorAll('#Labels > g:not(#AddedLabels),#AddedLabels > g')){
  if(n===exclude||n.contains(exclude))continue;const p=anchor(svg,n);if(p){targets.x.push({kind:'label',value:p.x});targets.y.push({kind:'label',value:p.y});}
 }
 wallSegments(svg,targets);
 return targets;
}
function thresholds(svg,pointerType){
 const m=svg.getScreenCTM();const px=pointerType==='touch'||pointerType==='pen'?10:7;
 return {x:px/Math.max(1e-6,Math.hypot(m.a,m.b)),y:px/Math.max(1e-6,Math.hypot(m.c,m.d))};
}
function shifted(b,dx,dy){return {left:b.left+dx,right:b.right+dx,top:b.top+dy,bottom:b.bottom+dy};}
export function snapBox(box,dx,dy,targets,threshold,gridStep=0){
 const shiftedBox=shifted(box,dx,dy),a=axes(shiftedBox),result={dx,dy,x:null,y:null};
 const rank={furniture:0,label:0,wall:1,bounds:1,grid:2};
 for(const axis of ['x','y']){
  const orth=axis==='x'?[shiftedBox.top,shiftedBox.bottom]:[shiftedBox.left,shiftedBox.right];
  const limit=threshold[axis],candidates=targets[axis].slice();
  if(gridStep>EPS)for(const v of a[axis])candidates.push({kind:'grid',value:Math.round(v/gridStep)*gridStep});
  let best=null;
  for(const t of candidates){
   if(t.kind==='wall'&&(orth[1]<t.min-limit||orth[0]>t.max+limit))continue;
   for(const v of a[axis]){const delta=t.value-v,d=Math.abs(delta);
    if(d>limit||!num(d))continue;
    if(!best||d<best.distance-EPS||(Math.abs(d-best.distance)<=EPS&&(rank[t.kind]??3)<(rank[best.kind]??3)))best={delta,distance:d,value:t.value,kind:t.kind};
   }
  }
  if(best){result[axis]=best.value;result[axis==='x'?'dx':'dy']+=best.delta;}
 }
 return result;
}
export function captureGesture(svg,target,{point:nullPoint=null,scale=1,pointerType='mouse'}={}){
 const b=nullPoint?{left:nullPoint.x,right:nullPoint.x,top:nullPoint.y,bottom:nullPoint.y}:target?bounds(svg,target):{left:0,right:0,top:0,bottom:0};
 return b?{box:b,targets:targetSet(svg,target),threshold:thresholds(svg,pointerType),scale}:null;
}
export function clearGuides(svg){svg?.querySelector('#AlignmentGuides')?.remove();}
function svgElement(name,attrs){const n=document.createElementNS(NS,name);for(const [k,v] of Object.entries(attrs))n.setAttribute(k,v);return n;}
function draw(svg,result,gridStep){
 clearGuides(svg);if(result.x==null&&result.y==null&&!gridStep)return;
 const vb=svg.viewBox.baseVal,g=svgElement('g',{id:'AlignmentGuides','pointer-events':'none','aria-hidden':'true','data-transient-guides':'true'});
 const line=(x1,y1,x2,y2,grid=false)=>svgElement('line',{x1,y1,x2,y2,stroke:grid?'#94a3b8':'#0f9f9a','stroke-opacity':grid?'.22':'.95','stroke-width':grid?'.5':'1.4','stroke-dasharray':grid?'1 4':'5 3','vector-effect':'non-scaling-stroke'});
 if(gridStep>EPS){let step=gridStep;while(vb.width/step+vb.height/step>180)step*=2;
  for(let x=Math.ceil(vb.x/step)*step;x<=vb.x+vb.width;x+=step)g.append(line(x,vb.y,x,vb.y+vb.height,true));
  for(let y=Math.ceil(vb.y/step)*step;y<=vb.y+vb.height;y+=step)g.append(line(vb.x,y,vb.x+vb.width,y,true));
 }
 if(result.x!=null)g.append(line(result.x,vb.y,result.x,vb.y+vb.height));
 if(result.y!=null)g.append(line(vb.x,result.y,vb.x+vb.width,result.y));
 svg.append(g);
}
export function snapMotion(svg,gesture,dx,dy,settings,event){
 if(!gesture||!settings.enabled||event?.altKey){clearGuides(svg);return {dx,dy};}
 const gridStep=settings.grid?100/gesture.scale:0;
 const r=snapBox(gesture.box,dx,dy,gesture.targets,thresholds(svg,event?.pointerType||'mouse'),gridStep);
 draw(svg,r,gridStep);return r;
}
export function snapPoint(svg,gesture,p,settings,event){
 if(!gesture)return p;
 const r=snapMotion(svg,gesture,p.x-gesture.box.left,p.y-gesture.box.top,settings,event);
 return {x:gesture.box.left+r.dx,y:gesture.box.top+r.dy};
}
