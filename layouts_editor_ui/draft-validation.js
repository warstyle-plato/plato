// Mirror the private server's version-state validation before applying or exporting.
export function validateDraftState(apt,v,templates,glyphs){
 const plain=x=>x&&typeof x==='object'&&!Array.isArray(x);
 const finite=x=>typeof x==='number'&&Number.isFinite(x);
 const bounded=(x,n=100000)=>finite(x)&&Math.abs(x)<=n;
 const close=(a,b,abs=1e-6,rel=1e-8)=>Math.abs(a-b)<=Math.max(abs,rel*Math.max(Math.abs(a),Math.abs(b)));
 const area=x=>typeof x==='string'&&/^[+-]?(?:[0-9]+(?:[.,][0-9]*)?|[.,][0-9]+)(?:[eE][+-]?[0-9]+)?$/.test(x.trim())&&Number.isFinite(Number(x.replace(',','.')))&&Number(x.replace(',','.'))>0;
 const vb=apt.viewBox,position=(x,y)=>finite(x)&&finite(y)&&vb[0]-vb[2]<=x&&x<=vb[0]+2*vb[2]&&vb[1]-vb[3]<=y&&y<=vb[1]+2*vb[3];
 if(!plain(v)||!plain(v.changes)||!plain(v.labelChanges)||Object.keys(v.changes).length>Object.keys(apt.objects).length+100||Object.keys(v.labelChanges).length>100)throw Error('Неверный формат или слишком много изменений');
 let added=0;
 for(const [id,c] of Object.entries(v.changes)){
  if(!plain(c)||!bounded(c.dx)||!bounded(c.dy)||!bounded(c.da,36000))throw Error('Координаты мебели вне допустимого диапазона');
  const isAdded=Object.hasOwn(c,'added')?c.added:false;if(typeof isAdded!=='boolean'||('removed'in c&&typeof c.removed!=='boolean'))throw Error('Неверное состояние мебели');
  const allowed=new Set(['dx','dy','da','removed','template','added']);
  if(isAdded){
   added++;for(const k of ['cx','cy','x','y','rot'])allowed.add(k);
   if(!/^added_[0-9]{1,24}$/.test(id)||Object.hasOwn(apt.objects,id)||!['cx','cy','x','y','rot'].every(k=>bounded(c[k]))||!position(c.cx,c.cy)||c.rot!==0||!('template'in c)||!close(c.x,(c.cx-vb[0])*apt.scale,1e-5)||!close(c.y,(vb[1]+vb[3]-c.cy)*apt.scale,1e-5))throw Error('Неверное положение добавленного блока');
  }else if(!Object.hasOwn(apt.objects,id))throw Error('Неизвестный блок мебели');
  if(Object.keys(c).some(k=>!allowed.has(k))||('template'in c&&(typeof c.template!=='string'||!Object.hasOwn(templates,c.template))))throw Error('Неизвестный шаблон или поле мебели');
 }
 if(added>100)throw Error('Слишком много добавленной мебели');
 const original=Object.fromEntries(apt.labels.map(l=>[l.id,l]));
 for(const [id,l] of Object.entries(v.labelChanges)){
  if(!plain(l)||!['area,existing,name,x,y','area,dx,dy,existing,name,x,y'].includes(Object.keys(l).filter(k=>k!=='hidden').sort().join(','))||('hidden' in l&&(!l.existing||l.hidden!==true))||typeof l.existing!=='boolean'||typeof l.name!=='string'||(l.name!==""&&!l.name.trim())||[...l.name.trim()].length>80||[...l.name].some(c=>!Object.hasOwn(glyphs,c)||'<>&\r\n'.includes(c))||!area(l.area)||Number(l.area.replace(',','.'))>1000||!position(l.x,l.y))throw Error('Неверная подпись помещения');
  if(l.existing){
   const source=Object.hasOwn(original,id)?original[id]:null;
   if(!source||(!l.name&&(source.name||!('dx' in l)))||Number(source.area.replace(',','.'))!==Number(l.area.replace(',','.'))||!close(source.x,l.x,1e-6,1e-9)||!close(source.y,l.y,1e-6,1e-9))throw Error('Исходные метраж и координаты подписи защищены');
   if('dx' in l){
    const x=source.x+l.dx,y=source.y+l.dy;
    if(!finite(l.dx)||!finite(l.dy)||x<vb[0]||y<vb[1]||x>vb[0]+vb[2]||y>vb[1]+vb[3])throw Error('Подпись за пределами плана');
   }
  }else if(!l.name||'dx' in l||!/^label_[0-9]{1,24}$/.test(id)||Object.hasOwn(original,id))throw Error('Неверный идентификатор новой подписи');
 }
 return {changes:structuredClone(v.changes),labelChanges:structuredClone(v.labelChanges)};
}
