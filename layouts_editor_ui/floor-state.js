// Floor-wide view of explicitly saved apartment drafts. Does not mutate source assets.
const NS='http://www.w3.org/2000/svg';
function make(name,attrs={}){const e=document.createElementNS(NS,name);for(const [k,v] of Object.entries(attrs))e.setAttribute(k,v);return e}
function object(v){return v&&typeof v==='object'&&!Array.isArray(v)}
function finite(v){return typeof v==='number'&&Number.isFinite(v)}
function signature(node){
  const attrs=Array.from(node.attributes).filter(a=>a.localName!=='id').map(a=>[a.namespaceURI||'',a.localName,a.value]).sort((a,b)=>JSON.stringify(a).localeCompare(JSON.stringify(b)));
  const children=Array.from(node.childNodes).filter(n=>n.nodeType===1||(n.nodeType===3&&n.textContent.trim())).map(n=>n.nodeType===1?signature(n):n.textContent);
  return JSON.stringify([node.namespaceURI,node.localName,attrs,children]);
}
function safeSetId(node,root,base){
  let id=base,n=0;while(Array.from(root.querySelectorAll('[id]')).some(e=>e.id===id))id=base+'-'+(++n);
  node.setAttribute('id',id);return id;
}
function uniquePrefix(a,id){return 'saved-'+[a.id,id].map(x=>Array.from(String(x)).map(c=>c.codePointAt(0).toString(16)).join('_')).join('-')}
function buildNode(a,id,c,original,templates){
  const o=a.objects[id]??(c.added?c:null),t=c.template?templates[c.template]:null;
  if(!o||!['dx','dy','da'].every(k=>finite(c[k]))||!finite(o.cx)||!finite(o.cy)||!finite(a.scale)||a.scale<=0)throw Error('Неверные координаты сохранённой мебели');
  if(c.template&&!t)throw Error('Блок мебели отсутствует в библиотеке');
  let g;
  if(t){
    g=make('g',{transform:`translate(${o.cx} ${o.cy})`});
    const inner=make('g',{transform:`translate(${-t.cx} ${-t.cy})`});
    const src=document.importNode(new DOMParser().parseFromString(t.svg,'image/svg+xml').documentElement,true);
    inner.append(src);g.append(inner);
  }else if(original){g=original.cloneNode(true)}
  else throw Error('Нет исходного блока мебели');
  const orig=g.getAttribute('transform')||'';
  g.setAttribute('transform',`translate(${c.dx/a.scale} ${-c.dy/a.scale}) rotate(${-c.da} ${o.cx} ${o.cy}) ${orig}`);
  g.classList.remove('selected');g.removeAttribute('id');
  for(const n of g.querySelectorAll('[id]'))n.removeAttribute('id');
  g.setAttribute('data-layout-apartment',a.id);g.setAttribute('data-layout-object',id);
  return g;
}
function validChanges(a,raw,templates){
  if(raw==null)return {};
  if(!object(raw))throw Error('Неверный формат локальной версии');
  for(const [id,c] of Object.entries(raw)){
    if(!object(c)||!['dx','dy','da'].every(k=>finite(c[k]))||(!Object.hasOwn(a.objects,id)&&!c.added)|| (c.added&&Object.hasOwn(a.objects,id)) || (c.template&&!Object.hasOwn(templates,c.template)))throw Error('Неверное изменение блока мебели');
    if(c.added&&(!c.template||!['cx','cy','x','y'].every(k=>finite(c[k]))))throw Error('Неверная добавленная мебель');
  }
  return raw;
}
// Catalog order identifies a label within its apartment. Floor order can differ.
export function roomNode(l,source,original){
  const g=make('g',{'font-family':'Montserrat','text-anchor':'middle',fill:'#1F3247'});
  if(source && l.hidden)return g;
  if(source && l.name===source.name){
    g.setAttribute('transform',`translate(${l.dx||0} ${l.dy||0})`);
    g.append(original.cloneNode(true));
    return g;
  }
  const scale=original?.cloneNode(false).transform.baseVal.consolidate()?.matrix.a || 1;
  const size=Number(original?.querySelector('text')?.getAttribute('font-size'))||7.6;
  const k=scale*size/7.6;
  const x=source?source.x+(l.dx||0):l.x,y=source?source.y+(l.dy||0):l.y;
  g.setAttribute('transform',`translate(${x} ${y}) scale(${k})`);
  const t=make('text',{y:-2.7,'font-size':7.6});
  t.textContent=l.name;
  const hw=1.8*[...l.name].length;
  const a=make('text',{y:7,'font-size':7.1});
  a.textContent=(source||l).area.replace('.',',');
  g.append(t,make('path',{d:`M${-hw} 0H${hw}`,stroke:'#1F3247','stroke-width':.32}),a);
  return g;
}
async function labelNodes(a,raw,loadSVG,floorLabels,claimed){
  if(raw==null)return [];
  if(!object(raw))throw Error('Неверный формат подписей');
  const originals=Object.values(raw).some(l=>l?.existing)
    ?(await loadSVG(a.svg)).querySelector('#Labels').children:null;
  return Object.entries(raw).map(([id,l])=>{
    if(!object(l)||typeof l.name!=='string'||!finite(l.x)||!finite(l.y)||typeof l.existing!=='boolean'||typeof l.area!=='string')throw Error('Неверная сохранённая подпись');
    const i=a.labels.findIndex(x=>x.id===id),source=a.labels[i];
    let old=null;
    if(l.existing){
      if(!source||!originals[i])throw Error('Исходная подпись не найдена');
      const key=signature(originals[i]);
      const matches=Array.from(floorLabels.children).filter(n=>signature(n)===key);
      if(matches.length!==1||claimed.has(matches[0]))throw Error('Неоднозначная подпись');
      old=matches[0];
    }else if(source||!l.name.trim())throw Error('Неверная новая подпись');
    const g=roomNode(l,source,originals?.[i]);
    g.setAttribute('data-layout-apartment',a.id);
    g.setAttribute('data-layout-label',id);
    return [id,g,old];
  });
}
export async function renderSavedFloor(floorSvg,apartments,readSaved,loadSVG,templates){
  const floorFurniture=floorSvg.querySelector('#Furniture'),floorLabels=floorSvg.querySelector('#Labels');
  if(!floorFurniture||!floorLabels)throw Error('Нет слоёв мебели или подписей этажа');
  const originalIndex=new Map();
  for(const n of floorFurniture.children){const key=signature(n);if(!originalIndex.has(key))originalIndex.set(key,[]);originalIndex.get(key).push(n);}
  const errors=[],plans=[],claimed=new Set();
  for(const apt of apartments){
    try{
      const saved=readSaved(apt);if(saved==null)continue;
      if(!object(saved)||saved.apartment!==apt.id)throw Error('Локальная версия другой квартиры');
      const changes=validChanges(apt,saved.changes,templates),labels=await labelNodes(apt,saved.labelChanges,loadSVG,floorLabels,claimed);
      if(!Object.keys(changes).length&&!labels.length)continue;
      const edits=[],found=new Set();
      if(Object.keys(changes).length){
        const src=await loadSVG(apt.svg),f=src.querySelector('#Furniture');
        if(!f)throw Error('Исходная мебель квартиры отсутствует');
        const base=Object.fromEntries(Array.from(f.children).map(n=>[n.id,n]));
        // Match actual drawing geometry + transform, never a floor-global ID.
        // Match the entire baseline before making any change to this apartment.
        const match=new Map();
        for(const [id,n] of Object.entries(base)){
          const candidates=originalIndex.get(signature(n))||[];
          if(candidates.length!==1||claimed.has(candidates[0])||found.has(candidates[0]))throw Error('Мебель квартиры не сопоставилась с этажом однозначно');
          match.set(id,candidates[0]);found.add(candidates[0]);
        }
        if(match.size!==Object.keys(apt.objects).length||Object.keys(apt.objects).some(id=>!match.has(id)))throw Error('Неполный состав исходной мебели');
        for(const [id,c] of Object.entries(changes)){
          if(c.added){if(!c.removed)edits.push([id,null,buildNode(apt,id,c,null,templates)]);}
          else{
            const old=match.get(id);if(!old)throw Error('Изменяемая мебель не сопоставлена');
            edits.push([id,old,c.removed?null:buildNode(apt,id,c,base[id],templates)]);
          }
        }
      }
      for(const n of found)claimed.add(n);
      for(const [,,old] of labels)if(old)claimed.add(old);
      plans.push({apt,edits,labels});
    }catch{errors.push(apt.num);}
  }
  let applied=0;
  const labelsGroup=make('g',{'font-family':'Montserrat','text-anchor':'middle',fill:'#1F3247','pointer-events':'none','data-saved-floor-labels':'true'});
  for(const {apt,edits,labels} of plans){
    for(const [id,old,node] of edits){
      if(node)safeSetId(node,floorSvg,uniquePrefix(apt,id));
      if(old){if(node)old.replaceWith(node);else old.remove();}
      else if(node)floorFurniture.append(node);
    }
    for(const [id,node,old] of labels){safeSetId(node,floorSvg,uniquePrefix(apt,'label-'+id));old?.remove();labelsGroup.append(node);}
    if(edits.length||labels.length)applied++;
  }
  if(labelsGroup.childElementCount)floorLabels.append(labelsGroup);
  return {applied,errors};
}
