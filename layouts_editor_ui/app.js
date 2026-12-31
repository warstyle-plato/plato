import {captureGesture,snapMotion,snapPoint,clearGuides} from './smart-guides.js';
import {validateDraftState} from './draft-validation.js';
import {roomNode,renderSavedFloor} from './floor-state.js';
const $=id=>document.getElementById(id), ns='http://www.w3.org/2000/svg';
const ASSET='/cabinet/layouts/assets/'; let dataset=null,datasetStale=false,navSequence=0;const digestOK=x=>typeof x==='string'&&/^[0-9a-f]{64}$/.test(x);function pinned(path){return dataset?path+(path.includes('?')?'&':'?')+'dataset='+encodeURIComponent(dataset):path}function staleDataset(){datasetStale=true;const note='Пакет планировок обновлён. Перезагрузите страницу перед продолжением.';$('status').textContent=note;$('paletteSync').textContent=note;$('datasetVersion').textContent=note;for(const id of ['floorSvg','floorPdf','svgExport','pdfExport','dxfExport'])$(id).disabled=true;}async function privateFetch(path,options={}){if(datasetStale)throw Error('Обновите страницу');const r=await fetch(pinned(path),{...options,cache:'no-store',credentials:'same-origin'});if(r.status===409&&path!==document.querySelector('meta[name="layout-palette-api"]')?.content){staleDataset();throw Error('Пакет изменён. Обновите страницу.');}if(!r.ok){if(r.status===401||r.status===403)location.replace('/cabinet/layouts/');throw Error('Закрытые данные недоступны: '+r.status);}if(path.startsWith(ASSET)&&dataset&&r.headers.get('X-Layouts-Dataset')!==dataset){staleDataset();throw Error('Пакет изменён. Обновите страницу.');}return r;} const catalogResponse=await privateFetch(ASSET+'catalog.json');dataset=catalogResponse.headers.get('X-Layouts-Dataset');if(!digestOK(dataset)){staleDataset();throw Error('Сервер не подтвердил версию пакета');}const fullCatalog=await catalogResponse.json();
const multi=Boolean(fullCatalog.floorBuildings);
const requested=Number(new URL(location.href).searchParams.get('building'));
const activeBuilding=multi && fullCatalog.buildings.includes(requested)?requested:fullCatalog.building;
const byBuilding=b=>Object.fromEntries(Object.entries(fullCatalog.floors).filter(([key])=>
  multi?fullCatalog.floorBuildings[key]===b:b===fullCatalog.building));
const catalog={...fullCatalog,building:activeBuilding,floors:byBuilding(activeBuilding)};
const floorNumber=key=>Number(key.split('-').pop());
const glyphs=await privateFetch(ASSET+'label-glyphs.json').then(r=>r.json());const library=await privateFetch(ASSET+'furniture.json').then(r=>r.json());try{const font=new FontFace('Montserrat',await privateFetch(ASSET+'Montserrat-Regular.ttf').then(r=>r.arrayBuffer()));document.fonts.add(await font.load());}catch(e){if(datasetStale)throw e;} const templates=Object.fromEntries(library.map(x=>[x.id,x])); let floor=Object.keys(catalog.floors).sort((a,b)=>floorNumber(a)-floorNumber(b))[0], apartment=null, svg=null, initial={}, baseGroups={}, changes={}, selected=null, undoStack=[], drag=null, labelChanges={}, placing=null;
$('projectTitle').textContent=catalog.project||'Планировки';$('datasetVersion').textContent='Закрытый раздел · '+catalog.version;$('datasetSource').textContent=catalog.source||'';for(const b of (catalog.buildings||[catalog.building])){const el=document.createElement('button');const n=document.createElement('span');n.textContent='Корпус '+b;el.append(n);const info=document.createElement('small');el.append(info);const floors=Object.values(byBuilding(b));
if(floors.length){
  info.textContent=floors.flat().length+' кв. · этажей '+floors.length;
  if(b===catalog.building)el.className='active';
  else el.onclick=async()=>{
    if(savePending||datasetStale)return;
    if(apartment)persistDraft();
    await paletteServerQueue;
    if(savePending||datasetStale)return;
    const url=new URL(location.href);
    url.searchParams.set('building',String(b));
    location.assign(url.href);
  };
}else{el.disabled=true;info.textContent='нет загруженных данных'}
$('buildings').append(el)}for(const t of library) $('libraryList').append(new Option(`${t.title} · ${t.w} × ${t.h} мм`,t.id)); const assetInfo=()=>{$('assetInfo').textContent=templates[$('libraryList').value]?.source??''};$('libraryList').onchange=assetInfo;assetInfo();
const label=id=>({Double:'Кровать',Wardrobe:'Шкаф',Side:'Тумба',Sofa:'Диван',TV:'ТВ-зона',Armchair:'Кресло',Coffee:'Столик',BayPlant:'Растение',Night:'Тумбочка',Rug:'Ковёр',Dining:'Столовая группа',Plants:'Растения',TerraceSeat:'Мебель террасы',Bench:'Банкетка',Single:'Кровать',Bed:'Кровать',Kitchen:'Кухонная группа',Table:'Стол'}[Object.keys({Double:1,Wardrobe:1,Side:1,Sofa:1,TV:1,Armchair:1,Coffee:1,BayPlant:1,Night:1,Rug:1,Dining:1,Plants:1,TerraceSeat:1,Bench:1,Single:1,Bed:1,Kitchen:1,Table:1}).find(x=>id.includes(x))]||'Мебель')+' · '+id;
const msg=t=>$('status').textContent=t;
let placingGuide=null;
const guidePrefs={enabled:true,grid:false};try{const p=JSON.parse(localStorage.getItem('plato-layout-guides')||'null');if(p){guidePrefs.enabled=p.enabled!==false;guidePrefs.grid=p.grid===true;}}catch{}
$('snapGuides').checked=guidePrefs.enabled;$('gridGuides').checked=guidePrefs.grid;
function setGuidePrefs(){guidePrefs.enabled=$('snapGuides').checked;guidePrefs.grid=$('gridGuides').checked;clearGuides(svg);try{localStorage.setItem('plato-layout-guides',JSON.stringify(guidePrefs))}catch{}}
$('snapGuides').onchange=setGuidePrefs;$('gridGuides').onchange=setGuidePrefs;

let sharedRecord=null,workingBase=null,initializingDraft=false,savePending=false,preserveUnreadableDraft=false;
const versionsAPI='/cabinet/layouts/versions';
const draftKey=a=>'developaid-layouts-'+dataset+'-'+a.id;
const stateOf=()=>({changes:structuredClone(changes),labelChanges:structuredClone(labelChanges)});
const canonical=v=>Array.isArray(v)?v.map(canonical):plain(v)?Object.fromEntries(Object.keys(v).sort().map(k=>[k,canonical(v[k])])):v;
const exactState=v=>JSON.stringify(canonical([v.changes,v.labelChanges]));
const savedState=()=>sharedRecord?{changes:sharedRecord.changes,labelChanges:sharedRecord.labelChanges}:{changes:{},labelChanges:{}};
const dirty=()=>exactState(stateOf())!==exactState(savedState());
function setSharedStatus(text){$('sharedStatus').textContent=text;}
function plain(v){return v&&typeof v==='object'&&!Array.isArray(v);}
function validateDraft(a,v){return validateDraftState(a,v,templates,glyphs);}
function exportGuard(){try{if(!apartment||savePending)return false;validateDraft(apartment,stateOf());return true;}catch(e){msg(e.message);return false;}}
async function versionRequest(path,options={}){
 if(datasetStale)throw Error('Пакет обновлён. Перезагрузите страницу.');
 const r=await fetch(pinned(path),{...options,cache:'no-store',credentials:'same-origin'});
 if(r.status===409){if(!await checkDataset())throw Error('Пакет обновлён. Перезагрузите страницу.');const err=Error('Общая версия изменилась. Ваш черновик сохранён локально.');err.conflict=true;throw err;}
 if(!r.ok){if(r.status===401||r.status===403)location.replace('/cabinet/layouts/');throw Error(r.status===400?'Версия планировки не прошла проверку. Черновик сохранён.':'Общие версии недоступны: '+r.status);}
 return r.json();
}
function versionPath(a){return versionsAPI+'/'+encodeURIComponent(a.id);}
function readLocalDraft(a){let raw=null;try{raw=localStorage.getItem(draftKey(a));if(!raw)return null;const v=JSON.parse(raw);if(v.apartment!==a.id||v.version!==catalog.version)throw Error('Локальная версия другого набора');return {...validateDraft(a,v),baseRevision:digestOK(v.baseRevision)?v.baseRevision:null};}catch(e){if(raw){try{const backup=draftKey(a)+'-recovery-'+Date.now();localStorage.setItem(backup,raw);}catch{preserveUnreadableDraft=true;}}setSharedStatus('Локальный черновик не прочитан; исходная версия не изменена.');return null;}}
function persistDraft(){
 if(initializingDraft||!apartment)return;if(preserveUnreadableDraft){setSharedStatus('Непрочитанный старый черновик сохранён в браузере; новые локальные записи недоступны. Выгрузите текущий JSON.');return;}
 try{if(dirty()||!sharedRecord||workingBase!==sharedRecord.revision){localStorage.setItem(draftKey(apartment),JSON.stringify({version:catalog.version,apartment:apartment.id,dataset,baseRevision:workingBase,...stateOf(),updatedAt:new Date().toISOString()}));setSharedStatus(sharedRecord&&workingBase!==sharedRecord.revision?'Есть несохранённый черновик на прежней общей ревизии. Выгрузите JSON или загрузите актуальную общую версию.':'Личный черновик сохранён в этом браузере. Для всех сотрудников нажмите «Сохранить общую версию».');}
 else {localStorage.removeItem(draftKey(apartment));setSharedStatus(sharedRecord.number?'Общая версия №'+sharedRecord.number+' · '+new Date(sharedRecord.savedAt).toLocaleString('ru-RU'):'Исходная общая версия, изменений нет.');}}
 catch{setSharedStatus('Локальный черновик не удалось сохранить. Выгрузите JSON.');}
}
let lockedControls=[],operation=0;function setSaving(flag){savePending=flag;if(flag){operation++;drag=null;placing=null;placingGuide=null;clearGuides(svg);$('drawing').classList.remove('placing');$('drawing').style.pointerEvents='none';lockedControls=[...document.querySelectorAll('#editor button,#editor select,#editor input,#back')].filter(e=>!e.disabled);for(const e of lockedControls)e.disabled=true;}else{$('drawing').style.pointerEvents='';for(const e of lockedControls)e.disabled=false;lockedControls=[];if($('undo'))$('undo').disabled=!undoStack.length;if(apartment&&svg)updateQuick();}}

function make(name,attrs={}){const e=document.createElementNS(ns,name);for(const [k,v] of Object.entries(attrs))e.setAttribute(k,v);return e;}
async function loadSVG(path){let raw=await privateFetch(ASSET+path).then(r=>r.text());return document.importNode(new DOMParser().parseFromString(raw,'image/svg+xml').documentElement,true)}
async function checkDataset(){try{await privateFetch('/cabinet/layouts/dataset');return true;}catch(e){msg(e.message);return false;}}
window.addEventListener('beforeprint',()=>clearGuides(svg));
function download(name,data,type){if(datasetStale&&type!=='application/json')return;const u=URL.createObjectURL(new Blob([data],{type})),a=document.createElement('a');a.href=u;a.download=name;a.click();setTimeout(()=>URL.revokeObjectURL(u),1000)}
// Building-level palette: one type => one background, shared by every floor and apartment.
const TYPE_LABELS={studio:'Студия',one:'1-комнатная',two:'2-комнатная',three:'3-комнатная',four:'4+ комнаты',unknown:'Не определён'};
const PALETTE_DEFAULT={mode:'mono',mono:'#f3f5f7',colors:{studio:'#f0e5f4',one:'#e2ebf5',two:'#e3eee6',three:'#f4e8d9',four:'#e9e5f1',unknown:'#f3f5f7'},types:{}};
const PALETTE_KEY='developaid-layouts-palette-'+dataset+'-'+catalog.building,allApts=Object.values(catalog.floors).flat();
function provisionalType(a){const names=(a.labels||[]).map(l=>l.name.toLowerCase());if(names.some(x=>/студия/.test(x)))return 'studio';const n=names.filter(x=>/^(спальня|детская|гостиная|комната)(?:\s|$)/.test(x)).length;return ['unknown','one','two','three','four'][Math.min(n,4)];}
function cleanColor(x,fall){return typeof x==='string'&&/^#[0-9a-f]{6}$/i.test(x)?x.toLowerCase():fall;}
function normalizePalette(v){const p={mode:v?.mode==='types'?'types':'mono',mono:cleanColor(v?.mono,PALETTE_DEFAULT.mono),colors:{},types:{}};for(const k of Object.keys(TYPE_LABELS))p.colors[k]=cleanColor(v?.colors?.[k],PALETTE_DEFAULT.colors[k]);for(const a of allApts){const t=v?.types?.[a.id];if(Object.hasOwn(TYPE_LABELS,t))p.types[a.id]=t;}return p;}
let palette;try{palette=normalizePalette(JSON.parse(localStorage.getItem(PALETTE_KEY)||'null'));}catch{palette=normalizePalette(null)}
const paletteBase=document.querySelector('meta[name="layout-palette-api"]')?.content;
const paletteApi=multi&&paletteBase?paletteBase+'?building='+activeBuilding:paletteBase;
let paletteServerRev=null,paletteSeq=0,paletteServerQueue=Promise.resolve();
if(paletteApi){try{const q=await fetch(pinned(paletteApi),{credentials:'same-origin',cache:'no-store'});if(q.status===409){staleDataset();throw Error('Пакет изменён');}if(q.ok){const x=await q.json();paletteServerRev=typeof x.revision==='string'&&/^[0-9a-f]{64}$/.test(x.revision)?x.revision:null;if(x.palette==null){$('paletteSync').textContent='Общая гамма ещё не сохранена';}if(x.palette!=null){palette=normalizePalette(x.palette);localStorage.setItem(PALETTE_KEY,JSON.stringify(palette));$('paletteSync').textContent='Гамма загружена из общей настройки';}}}catch{}}
function typeOf(a){return palette.types[a.id]??provisionalType(a);}
function colorOf(a){return palette.mode==='mono'?palette.mono:palette.colors[typeOf(a)];}
function persistPalette(){try{localStorage.setItem(PALETTE_KEY,JSON.stringify(palette));}catch{}if(paletteApi&&paletteServerRev===null){$('paletteSync').textContent='Локальная копия сохранена; общая гамма недоступна, обновите страницу';return;}if(paletteApi){const body=structuredClone(palette),seq=++paletteSeq;paletteServerQueue=paletteServerQueue.catch(()=>{}).then(async()=>{try{if(paletteServerRev===null)throw Error('Нет подтверждённого revision');const resp=await fetch(pinned(paletteApi),{method:'POST',credentials:'same-origin',headers:{'Content-Type':'application/json'},body:JSON.stringify({palette:body,revision:paletteServerRev})});if(resp.status===409){try{await privateFetch('/cabinet/layouts/dataset')}catch{}paletteServerRev=null;if(seq===paletteSeq)$('paletteSync').textContent='Гамма изменилась на сервере. Локальная копия сохранена; обновите страницу.';return;}if(!resp.ok)throw Error('Не удалось записать общую гамму');const data=await resp.json();if(typeof data.revision!=='string'||!/^[0-9a-f]{64}$/.test(data.revision))throw Error('Сервер не подтвердил revision');paletteServerRev=data.revision;if(seq===paletteSeq)$('paletteSync').textContent='Гамма сохранена для корпуса';}catch{if(seq===paletteSeq)$('paletteSync').textContent='Гамма сохранена локально; серверная запись не подтверждена';}});}else $('paletteSync').textContent='Гамма сохранена в этом браузере';}
function colorApt(s,a){const g=s.querySelector('#Floor');if(g)for(const el of g.querySelectorAll('path'))el.setAttribute('fill',colorOf(a));}
function updateFloorColors(){const s=$('floorPlan').querySelector('svg');if(!s)return;s.querySelector('#TypeFills')?.remove();const base=s.querySelector('#Floor');if(!base)return;const fills=make('g',{id:'TypeFills','pointer-events':'none'});for(const a of catalog.floors[floor]??[]){const g=make('g',{'data-apartment':a.id,fill:colorOf(a)});for(const d of a.hitPaths)g.append(make('path',{d}));fills.append(g);}base.after(fills);}
function updateCardColors(){for(const card of $('apartmentList').querySelectorAll('[data-apt]')){const a=allApts.find(x=>x.id===card.dataset.apt);if(!a)continue;const chip=card.querySelector('.swatch');if(chip)chip.style.background=colorOf(a);const text=card.querySelector('.type-text');if(text)text.textContent=TYPE_LABELS[typeOf(a)]+(a.id in palette.types?'':' • предварительно');const pic=card.querySelector('img');if(pic)loadSVG(a.svg).then(s=>{if(!pic.isConnected)return;colorApt(s,a);const old=pic.dataset.blob;const u=URL.createObjectURL(new Blob([new XMLSerializer().serializeToString(s)],{type:'image/svg+xml'}));pic.src=u;pic.dataset.blob=u;if(old)URL.revokeObjectURL(old);}).catch(()=>{});}}
function updateTypeEditor(){if(!apartment||!svg)return;$('aptType').value=typeOf(apartment);colorApt(svg,apartment);$('aptPaletteInfo').replaceChildren();const chip=document.createElement('span');chip.className='swatch';chip.style.background=colorOf(apartment);$('aptPaletteInfo').append(chip,document.createTextNode((palette.mode==='mono'?'Монохром · ':'Цвет типа · ')+TYPE_LABELS[typeOf(apartment)]+(apartment.id in palette.types?'':' (предварительно по плану)')));}
function renderPalette(){for(const [id,mode] of [['modeMono','mono'],['modeTypes','types']]){$(id).classList.toggle('active',palette.mode===mode);$(id).setAttribute('aria-pressed',String(palette.mode===mode));}const c=$('paletteColors');c.replaceChildren();const entries=palette.mode==='mono'?[['mono','Единый фон',palette.mono]]:Object.keys(TYPE_LABELS).map(k=>[k,TYPE_LABELS[k],palette.colors[k]]);for(const [k,name,color] of entries){const l=document.createElement('label');l.className='palette-color';const p=document.createElement('input');p.type='color';p.value=color;p.setAttribute('aria-label','Цвет '+name);p.dataset.paletteKey=k;p.onchange=()=>{if(k==='mono')palette.mono=cleanColor(p.value,PALETTE_DEFAULT.mono);else palette.colors[k]=cleanColor(p.value,PALETTE_DEFAULT.colors[k]);persistPalette();updateFloorColors();updateCardColors();updateTypeEditor();};l.append(p,document.createTextNode(name));c.append(l);}updateFloorColors();updateCardColors();updateTypeEditor();}
for(const [id,mode] of [['modeMono','mono'],['modeTypes','types']])$(id).onclick=()=>{palette.mode=mode;persistPalette();renderPalette();};
$('paletteReset').onclick=()=>{palette.mono=PALETTE_DEFAULT.mono;palette.colors={...PALETTE_DEFAULT.colors};persistPalette();renderPalette();};
for(const [k,name] of Object.entries(TYPE_LABELS))$('aptType').append(new Option(name,k));$('aptType').onchange=()=>{if(apartment){palette.types[apartment.id]=$('aptType').value;persistPalette();renderPalette();msg('Тип квартиры и цвет обновлены для всего корпуса.');}};
$('floorSvg').onclick=async()=>{if($('floorSvg').disabled)return;const f=floor;if(!await loadFloor(f)||floor!==f||apartment)return;const s=$('floorPlan').querySelector('svg');if(!s)return;const cloned=s.cloneNode(true);cloned.querySelector('#ApartmentHits')?.remove();download(`building-${catalog.building}-${floorNumber(floor)}-floor-colored.svg`,new XMLSerializer().serializeToString(cloned),'image/svg+xml');};
$('floorPdf').onclick=async()=>{if($('floorPdf').disabled)return;const f=floor;if(!await loadFloor(f)||floor!==f||apartment)return;document.body.classList.add('print-floor');window.print();};window.addEventListener('afterprint',()=>document.body.classList.remove('print-floor'));
for(const f of Object.keys(catalog.floors).sort((a,b)=>floorNumber(a)-floorNumber(b))){const b=document.createElement('button');b.textContent=String(floorNumber(f));b.dataset.floor=f;b.onclick=()=>loadFloor(f);$('floors').append(b)}
async function loadFloor(f){const token=++navSequence;floor=f;$('floorSvg').disabled=$('floorPdf').disabled=true;$('floorEditStatus').textContent='Загружаются сохранённые версии квартир…';document.querySelectorAll('[data-floor]').forEach(x=>x.classList.toggle('active',x.dataset.floor===floor));$('floorPlan').replaceChildren();$('apartmentList').querySelectorAll('img[data-blob]').forEach(x=>URL.revokeObjectURL(x.dataset.blob));$('apartmentList').replaceChildren();const group=catalog.floors[f];let s;try{s=await loadSVG(catalog.floorFiles[f])}catch(e){if(token===navSequence)msg(e.message);return;}if(token!==navSequence||f!==floor)return;let result;try{const shared=await versionRequest(versionsAPI+'?floor='+encodeURIComponent(f));if(shared.dataset!==dataset||shared.floor!==f||!plain(shared.versions))throw Error('Неверные версии этажа');result=await renderSavedFloor(s,group,a=>shared.versions[a.id]??null,loadSVG,templates)}catch(e){if(token===navSequence)$('floorEditStatus').textContent='Общие версии этажа недоступны. Экспорт заблокирован; обновите страницу.';return;}if(token!==navSequence||f!==floor)return;const hits=make('g',{id:'ApartmentHits'});s.append(hits);$('floorPlan').append(s);$('floorEditStatus').textContent=result.errors.length?'Не удалось применить сохранённые версии: '+result.errors.join(', ')+'. Экспорт этажа заблокирован.':result.applied?'На плане общие версии изменённых квартир: '+result.applied+'. Личные черновики не включены.':'На плане исходная меблировка. Общих изменений нет.';$('floorSvg').disabled=$('floorPdf').disabled=result.errors.length>0;for(const a of group){let g=make('g',{class:'hit',tabindex:'0',role:'button','aria-label':`Квартира ${a.num}`});for(const path of a.hitPaths)g.append(make('path',{d:path}));hits.append(g);g.onclick=()=>openApartment(a);g.onkeydown=e=>{if(e.key==='Enter'||e.key===' '){e.preventDefault();openApartment(a)}};let bb=g.getBBox(),t=make('text',{x:bb.x+bb.width/2,y:bb.y+bb.height/2,'text-anchor':'middle',class:'hit-label'});t.textContent='№ '+a.num;hits.append(t);const card=document.createElement('button');card.className='card';card.dataset.apt=a.id;const pic=document.createElement('img');pic.alt=`План квартиры ${a.num}`;pic.src=pinned(ASSET+a.svg);pic.onerror=()=>{privateFetch('/cabinet/layouts/dataset').catch(()=>{});};card.append(pic);const strong=document.createElement('strong');strong.textContent=`№ ${a.num} · ${a.area} м²`;card.append(strong);const sm=document.createElement('small');const chip=document.createElement('span');chip.className='swatch';const ty=document.createElement('span');ty.className='type-text';sm.append(chip,ty);card.append(sm);card.onclick=()=>openApartment(a);$('apartmentList').append(card)} updateFloorColors();updateCardColors(); return !result.errors.length; }
$('showMap').onclick=()=>{$('floorPlan').hidden=false;$('showMap').classList.add('active');$('showList').classList.remove('active');document.querySelector('.catalog-grid').style.gridTemplateColumns=''};$('showList').onclick=()=>{$('floorPlan').hidden=true;$('showMap').classList.remove('active');$('showList').classList.add('active');document.querySelector('.catalog-grid').style.gridTemplateColumns='1fr'};
function snapshot(){undoStack.push(JSON.stringify({changes,labelChanges}));if(undoStack.length>100)undoStack.shift()}
function change(id,dx,dy,da,record=true){if(savePending||!id||!objectFor(id))return;if(record)snapshot();const c=changes[id]??{dx:0,dy:0,da:0};changes[id]={...c,dx:(c.dx||0)+dx,dy:(c.dy||0)+dy,da:(c.da||0)+da};applyChanges();}
function applyChanges(){for(const [id,orig] of Object.entries(initial)){const node=svg.querySelector('#'+CSS.escape(id));const c=changes[id]??{dx:0,dy:0,da:0};const o=objectFor(id);node.setAttribute('transform',`translate(${c.dx/apartment.scale} ${-c.dy/apartment.scale}) rotate(${-c.da} ${o.cx} ${o.cy}) ${orig}`);node.classList.toggle('selected',id===selected)}const c=changes[selected]??{dx:0,dy:0,da:0};$('position').textContent=selected?`ΔX ${Math.round(c.dx)} мм · ΔY ${Math.round(c.dy)} мм · поворот ${Math.round(c.da)}°`:'Выберите мебель';$('undo').disabled=!undoStack.length;updateQuick();persistDraft();}
function objectFor(id){return apartment?.objects[id]??(changes[id]?.added?changes[id]:null)}
function select(id){if(savePending)return;if(id)selectRoom('');selected=id;$('objectList').value=id;applyChanges()}
function bindGroup(g,id,a){g.addEventListener('pointerdown',e=>{if(savePending||(e.button!==0&&e.pointerType==='mouse'))return;e.stopPropagation();e.preventDefault();select(id);let p=point(e),c=changes[id]??{dx:0,dy:0,da:0};drag={id,p,startX:e.clientX,startY:e.clientY,c:{...c},pointer:e.pointerId,guide:captureGesture(svg,g,{scale:a.scale,pointerType:e.pointerType})};g.setPointerCapture(e.pointerId)});
 g.addEventListener('pointermove',e=>{if(savePending||!drag||drag.pointer!==e.pointerId||drag.id!==id)return;if(!drag.moved){
   if(Math.hypot(e.clientX-drag.startX,e.clientY-drag.startY)<4)return;
   snapshot();drag.moved=true;
 }let p=point(e);const r=snapMotion(svg,drag.guide,p.x-drag.p.x,p.y-drag.p.y,guidePrefs,e);changes[id]={...drag.c,dx:(drag.c.dx||0)+r.dx*a.scale,dy:(drag.c.dy||0)-r.dy*a.scale,da:drag.c.da||0};applyChanges()});
 const end=e=>{if(drag?.pointer===e.pointerId)drag=null;clearGuides(svg);};g.addEventListener('pointerup',end);g.addEventListener('pointercancel',end);g.addEventListener('lostpointercapture',end);}
function libraryGroup(id,t,o){const g=make('g',{id});const inner=make('g',{transform:`translate(${-t.cx} ${-t.cy})`});const src=document.importNode(new DOMParser().parseFromString(t.svg,'image/svg+xml').documentElement,true); src.removeAttribute('id');inner.append(src);g.append(inner);g.setAttribute('transform',`translate(${o.cx} ${o.cy})`);return g;}
function rebuildFurniture(){updateRemovedList();$('pickLayer').hidden=true;const f=svg.querySelector('#Furniture');f.replaceChildren();initial={};$('objectList').replaceChildren(new Option('Выберите предмет',''));const ids=[...Object.keys(baseGroups),...Object.keys(changes).filter(id=>changes[id].added)];for(const id of ids){const c=changes[id]??{},o=objectFor(id);if(c.removed||!o)continue;let g=c.template&&templates[c.template]?libraryGroup(id,templates[c.template],o):baseGroups[id]?.cloneNode(true);if(!g)continue;initial[id]=g.getAttribute('transform')??'';f.append(g);$('objectList').append(new Option(c.template?templates[c.template].title+' · '+id:label(id),id));bindGroup(g,id,apartment)}if(!Object.hasOwn(initial,selected))selected=null;$('objectList').value=selected??'';applyChanges();}
async function openApartment(a){
 const token=++navSequence;let loaded,record=null;
 try{loaded=await loadSVG(a.svg)}catch(e){if(token===navSequence)msg(e.message);return;}
 try{record=await versionRequest(versionPath(a));if(record.dataset!==dataset||record.apartment!==a.id||!digestOK(record.revision))throw Error('Неверная общая версия');}catch{record=null;}
 if(token!==navSequence)return;
 apartment=a;svg=loaded;initializingDraft=true;preserveUnreadableDraft=false;sharedRecord=record;workingBase=record?.revision??null;
 $('roomList').value='';initial={};baseGroups={};changes={};labelChanges={};placing=null;undoStack=[];selected=null;
 $('catalog').hidden=true;$('editor').hidden=false;$('back').hidden=false;$('aptTitle').textContent=`Корпус ${catalog.building} · этаж ${floorNumber(a.floor)} · квартира №${a.num} · ${a.area} м²`;
 $('drawing').replaceChildren(svg);updateTypeEditor();const f=svg.querySelector('#Furniture');for(const g of f.children){if(a.objects[g.id])baseGroups[g.id]=g.cloneNode(true);}
 try{if(record){const v=validateDraft(a,record);changes=v.changes;labelChanges=v.labelChanges;}}catch{record=null;sharedRecord=null;workingBase=null;}
 const local=readLocalDraft(a);if(local){changes=local.changes;labelChanges=local.labelChanges;workingBase=local.baseRevision;}
 rebuildFurniture();rebuildLabels();initializingDraft=false;persistDraft();
 if(!record)setSharedStatus('Общая версия недоступна. Работайте с личным черновиком; сохранение для всех недоступно до обновления.');
 msg(local?'Загружен личный черновик.':record?'Загружена актуальная общая версия.':'Исходный план; общая версия недоступна.');
 $('historyList').replaceChildren(new Option('Обновить список версий',''));svg.addEventListener('pointerdown',placeRoom,true);svg.addEventListener('pointermove',previewPlaceRoom,true);$('editor').scrollIntoView({block:'start'});
}
$('replaceItem').onclick=()=>{try{if(!selected)return msg('Выберите предмет для замены.');const t=templates[$('libraryList').value];if(!t)return;snapshot();changes[selected]={...(changes[selected]??{dx:0,dy:0,da:0}),template:t.id};rebuildFurniture();msg('Предмет заменён блоком из библиотеки. Проверьте проходы.');}catch(e){msg('Ошибка замены: '+e.message);}};
$('addItem').onclick=()=>{try{const t=templates[$('libraryList').value];if(!t)return;snapshot();const base=selected?objectFor(selected):null,c=selected?changes[selected]:null;let cx=base?base.cx+((c?.dx||0)+500)/apartment.scale:apartment.viewBox[0]+apartment.viewBox[2]/2,cy=base?base.cy-(c?.dy||0)/apartment.scale:apartment.viewBox[1]+apartment.viewBox[3]/2;const id='added_'+Date.now();changes[id]={added:true,template:t.id,cx,cy,x:(cx-apartment.viewBox[0])*apartment.scale,y:(apartment.viewBox[1]+apartment.viewBox[3]-cy)*apartment.scale,rot:0,dx:0,dy:0,da:0};selected=id;rebuildFurniture();msg('Мебель добавлена. Переместите в нужное место.');}catch(e){msg('Ошибка добавления: '+e.message);}};
$('removeItem').onclick=()=>{try{if(!selected)return msg('Выберите предмет для удаления.');snapshot();changes[selected]={...(changes[selected]??{dx:0,dy:0,da:0}),removed:true};rebuildFurniture();msg('Удалён только предмет мебели.');}catch(e){msg('Ошибка удаления: '+e.message);}};
function point(e){let p=svg.createSVGPoint();p.x=e.clientX;p.y=e.clientY;return p.matrixTransform(svg.getScreenCTM().inverse())}
$('objectList').onchange=e=>select(e.target.value||null);$('back').onclick=()=>{clearGuides(svg);placingGuide=null;if(savePending)return;persistDraft();$('catalog').hidden=false;$('editor').hidden=true;$('back').hidden=true;apartment=null;svg=null;loadFloor(floor);};
for(const b of document.querySelectorAll('button[data-dx],button[data-dy],button[data-da]'))b.onclick=()=>{if(!selected)return msg('Сначала выберите предмет.');change(selected,+(b.dataset.dx||0),+(b.dataset.dy||0),+(b.dataset.da||0));msg('Изменение только выбранного блока.');};
$('undo').onclick=()=>{if(undoStack.length){const u=JSON.parse(undoStack.pop());changes=u.changes;labelChanges=u.labelChanges;rebuildFurniture();rebuildLabels();msg('Последнее изменение отменено.')}};$('reset').onclick=()=>{snapshot();changes={};labelChanges={};rebuildFurniture();rebuildLabels();msg('Возвращена исходная меблировка. Исходный файл не изменён.');};

$('save').onclick=async()=>{
 if(!apartment||savePending||!exportGuard())return;persistDraft();if(!sharedRecord||!digestOK(workingBase)){msg('Общая версия недоступна. Личный черновик сохранён. Обновите общую версию.');return;}
 const a=apartment,token=navSequence,body={revision:workingBase,...stateOf()};setSaving(true);const op=operation;
 try{const saved=await versionRequest(versionPath(a),{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)});
  if(token!==navSequence||apartment!==a||operation!==op)return;if(saved.apartment!==a.id||saved.dataset!==dataset||!digestOK(saved.revision))throw Error('Сервер не подтвердил общую версию');
  sharedRecord=saved;workingBase=saved.revision;persistDraft();msg('Общая версия №'+saved.number+' сохранена. Доступна сотрудникам.');
 }catch(e){persistDraft();msg(e.message);if(e.conflict)setSharedStatus('Конфликт: общая версия уже изменилась. Черновик остался в этом браузере. Выгрузите JSON и затем загрузите общую версию.');}
 finally{if(operation===op)setSaving(false);}
};
$('loadShared').onclick=async()=>{
 if(!apartment||savePending)return;
 if(dirty()&&!window.confirm('Загрузить общую версию вместо личного черновика? Если нужен черновик, сначала выгрузите JSON.'))return;
 const a=apartment,token=navSequence;setSaving(true);const op=operation;
 try{const shared=await versionRequest(versionPath(a));if(token!==navSequence||apartment!==a||operation!==op)return;const state=validateDraft(a,shared);if(!digestOK(shared.revision)||shared.dataset!==dataset||shared.apartment!==a.id)throw Error('Неверная общая версия');
  initializingDraft=true;sharedRecord=shared;workingBase=shared.revision;changes=state.changes;labelChanges=state.labelChanges;undoStack=[];selected=null;rebuildFurniture();rebuildLabels();initializingDraft=false;persistDraft();msg('Загружена актуальная общая версия.');
 }catch(e){initializingDraft=false;msg(e.message);}finally{if(operation===op)setSaving(false);}
};
$('refreshHistory').onclick=async()=>{
 if(!apartment||savePending)return;const a=apartment;
 try{const v=await versionRequest(versionPath(a)+'/history');if(apartment!==a)return;$('historyList').replaceChildren(new Option('Выберите версию',''));for(const h of v.history??[])if(digestOK(h.revision))$('historyList').append(new Option(h.number?'№'+h.number+' · '+new Date(h.savedAt).toLocaleString('ru-RU'):'Исходная версия',h.revision));}
 catch(e){msg(e.message);}
};
$('restoreHistory').onclick=async()=>{
 if(!apartment||savePending||!digestOK(workingBase)||!digestOK($('historyList').value))return;
 if(!window.confirm('Восстановить выбранную версию как новую общую? Все прежние сохранения останутся в истории. Личный черновик сначала можно выгрузить в JSON.'))return;
 const a=apartment,token=navSequence;setSaving(true);const op=operation;
 try{const record=await versionRequest(versionPath(a)+'/restore',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({revision:workingBase,restoreRevision:$('historyList').value})});if(token!==navSequence||apartment!==a||operation!==op)return;const value=validateDraft(a,record);if(!digestOK(record.revision)||record.dataset!==dataset||record.apartment!==a.id)throw Error('Неверная общая версия');initializingDraft=true;sharedRecord=record;workingBase=record.revision;changes=value.changes;labelChanges=value.labelChanges;undoStack=[];selected=null;rebuildFurniture();rebuildLabels();initializingDraft=false;persistDraft();msg('Восстановлено как новая общая версия №'+record.number+'. История сохранена.');}
 catch(e){initializingDraft=false;persistDraft();msg(e.message);}finally{if(operation===op)setSaving(false);}
};
$('importVersion').onchange=async e=>{
 const file=e.target.files[0];e.target.value='';if(!file||!apartment||savePending)return;const a=apartment,token=navSequence;
 if(file.size>512*1024)return msg('Файл версии слишком большой.');setSaving(true);const op=operation;
 try{const v=JSON.parse(await file.text());if(apartment!==a||token!==navSequence||operation!==op)return;if(v.version!==catalog.version||v.apartment!==a.id||(v.dataset&&v.dataset!==dataset))throw Error('Файл должен относиться к этой квартире и версии исходного плана.');
 const next=validateDraft(a,v);snapshot();changes=next.changes;labelChanges=next.labelChanges;selected=null;rebuildFurniture();rebuildLabels();persistDraft();msg('JSON загружен как личный черновик. Для публикации сотрудникам отдельно нажмите «Сохранить общую версию».');}
 catch(e){msg(e.message);}finally{if(operation===op)setSaving(false);}
};
$('apply').onclick=()=>{if(!selected)return msg('Сначала выберите предмет.');const input=$('cmd').value.trim().toLowerCase().replace(',','.');const n=input.match(/-?\d+(?:\.\d+)?/);if(!n||!Number.isFinite(+n[0])||Math.abs(+n[0])>10000)return msg('Укажите числовое значение, например вправо 100 мм.');const v=+n[0];if(input.includes('вправо'))change(selected,v,0,0);else if(input.includes('влево'))change(selected,-v,0,0);else if(input.includes('вверх'))change(selected,0,v,0);else if(input.includes('вниз'))change(selected,0,-v,0);else if(input.includes('повер'))change(selected,0,0,v);else return msg('Поддерживаются вправо, влево, вверх, вниз, поверни.');msg('Команда выполнена.');};$('cmd').onkeydown=e=>{if(e.key==='Enter')$('apply').click()};
function normalizedArea(x){const v=Number(String(x).replace(',','.'));return Number.isFinite(v)&&v>0&&v<=1000?v.toFixed(1).replace('.',','):null}
function roomValue(){const name=$('roomName').value.trim();if(!name||[...name].some(c=>!glyphs[c])){msg('Укажите название кириллицей или латиницей.');return null;}return name;}
const labelSources=new WeakMap();
const labelBounds=new Map();
function sourceRoom(id){return apartment.labels.find(l=>l.id===id)}
function roomState(id){
  const source=sourceRoom(id);
  return labelChanges[id]??(source&&{existing:true,name:source.name,area:source.area,x:source.x,y:source.y});
}
function selectRoom(id){
  const l=roomState(id);
  if(placing){placing=null;placingGuide=null;clearGuides(svg);$('drawing').classList.remove('placing')}
  if(l&&selected){selected=null;$('objectList').value='';applyChanges()}
  $('roomList').value=l?id:'';
  $('roomName').value=l?.name||'';
  $('roomArea').value=l?l.area.replace(',','.'):'';
  $('roomArea').readOnly=!!l?.existing;
  $('removeRoom').textContent=l?.existing?'Вернуть исходную подпись':'Удалить добавленную';
  $('removeRoom').disabled=!labelChanges[id];
  $('moveRoom').disabled=!l||!!l.hidden;
  $('nameRoom').disabled=!!l?.hidden;
  updateQuick();
  for(const g of svg.querySelectorAll('[data-label-id]'))g.classList.toggle('room-active',g.dataset.labelId===id);
}
function setRoomEdit(id,l){
  if(l.existing&&l.hidden&&!l.name&&!("dx" in l))l={...l,dx:0,dy:0};
  if(l.existing&&sameRoomLabel(sourceRoom(id),l))delete labelChanges[id];
  else labelChanges[id]=l;
}
function movedRoom(id,l,x,y){
  const [left,top,w,h]=apartment.viewBox;
  const b=labelBounds.get(id);
  const clamp=(v,min,max)=>Math.max(min,Math.min(v,max));
  x=clamp(x,left+(b?.left||0),left+w-(b?.right||0));
  y=clamp(y,top+(b?.top||0),top+h-(b?.bottom||0));
  return l.existing?{...l,dx:x-l.x,dy:y-l.y}:{...l,x,y};
}
function bindRoomDrag(g,id){
  let drag=null;
  g.addEventListener('click',()=>{if(!savePending&&!placing)selectRoom(id)});
  g.addEventListener('pointerdown',e=>{
    if(savePending||placing||!e.isPrimary||e.button!==0)return;
    e.preventDefault();e.stopPropagation();selectRoom(id);
    const l=roomState(id),x=l.x+(l.dx||0),y=l.y+(l.dy||0);
    drag={pointer:e.pointerId,p:point(e),startX:e.clientX,startY:e.clientY,x,y,l,
      guide:captureGesture(svg,g,{point:{x,y},scale:apartment.scale,pointerType:e.pointerType})};
    g.setPointerCapture(e.pointerId);
  });
  g.addEventListener('pointermove',e=>{
    if(!drag||drag.pointer!==e.pointerId||savePending)return;
    if(!drag.next&&Math.hypot(e.clientX-drag.startX,e.clientY-drag.startY)<3)return;
    const p=point(e),r=snapMotion(svg,drag.guide,p.x-drag.p.x,p.y-drag.p.y,guidePrefs,e);
    const next=drag.next=movedRoom(id,drag.l,drag.x+r.dx,drag.y+r.dy);
    g.setAttribute('transform',`translate(${next.x+(next.dx||0)-drag.x} ${next.y+(next.dy||0)-drag.y})`);
  });
  function finish(e){
    if(drag?.pointer!==e.pointerId)return;
    const {next}=drag;drag=null;clearGuides(svg);
    if(!next)return;
    g.removeAttribute('transform');
    if(e.type!=='pointerup'||savePending)return;
    snapshot();setRoomEdit(id,next);rebuildLabels(id);msg('Подпись перемещена.');
  }
  for(const type of ['pointerup','pointercancel','lostpointercapture'])g.addEventListener(type,finish);
}
function previewPlaceRoom(e){if(savePending||!placing)return;const selectedLabel=placing.mode==='move'?svg.querySelector('[data-label-id="'+CSS.escape(placing.id)+'"]'):null;if(!placingGuide)placingGuide=captureGesture(svg,selectedLabel,{point:{x:0,y:0},scale:apartment.scale,pointerType:e.pointerType});snapPoint(svg,placingGuide,point(e),guidePrefs,e);}
function rebuildLabels(active=$('roomList').value){
  $('pickLayer').hidden=true;
  const parent=svg.querySelector('#Labels');
  if(!labelSources.has(parent))labelSources.set(parent,Array.from(parent.children));
  const originals=labelSources.get(parent),list=$('roomList');
  labelBounds.clear();parent.replaceChildren();
  list.replaceChildren(new Option('Выберите помещение',''));
  function append(id,source,original){
    const l=roomState(id);
    list.append(new Option(`${l.hidden?'Удалено · ':''}${l.name||'Без названия'} · ${l.area.replace('.',',')} м²`,id));
    if(l.hidden)return;
    const g=make('g',{'data-label-id':id});
    g.append(roomNode(l,source,original));parent.append(g);
    const b=g.getBBox(),pad=Math.max(1,b.height*.2);
    const x=l.x+(l.dx||0),y=l.y+(l.dy||0);
    labelBounds.set(id,{left:x-b.x,right:b.x+b.width-x,top:y-b.y,bottom:b.y+b.height-y});
    g.prepend(make('rect',{x:b.x-pad,y:b.y-pad,width:b.width+2*pad,height:b.height+2*pad,
      fill:'transparent','pointer-events':'all','data-transient-label-hitbox':'true'}));
    bindRoomDrag(g,id);
  }
  apartment.labels.forEach((l,i)=>append(l.id,l,originals[i]));
  for(const [id,l] of Object.entries(labelChanges))if(!l.existing)append(id);
  selectRoom(active);$('undo').disabled=!undoStack.length;persistDraft();
}
$('roomList').onchange=()=>selectRoom($('roomList').value);
$('nameRoom').onclick=()=>{
  const id=$('roomList').value,l=roomState(id);
  if(!l)return msg('Выберите помещение на плане или в списке.');
  const name=roomValue();if(!name)return;
  if(l.existing&&name===l.name)return msg('Название не изменилось.');
  const area=l.existing?sourceRoom(id).area:normalizedArea($('roomArea').value);
  if(!area)return msg('Укажите площадь новой подписи.');
  snapshot();setRoomEdit(id,{...l,name,area});rebuildLabels(id);msg('Подпись изменена.');
};
$('newRoom').onclick=()=>{if($('roomList').value){selectRoom('');msg('Введите название и площадь, затем нажмите «Поставить новую».');return;}const name=roomValue(),area=normalizedArea($('roomArea').value);if(!name)return;if(!area){msg('Введите площадь новой подписи.');return;}placingGuide=null;placing={mode:'new',name,area};$('drawing').classList.add('placing');msg('Щёлкните на плане в месте новой подписи.');};
$('moveRoom').onclick=()=>{
  if(savePending)return;
  const id=$('roomList').value;if(!roomState(id))return;
  placingGuide=null;placing={mode:'move',id};$('drawing').classList.add('placing');msg('Выберите новое место на плане.');
};
$('removeRoom').onclick=()=>{
  const id=$('roomList').value;if(!labelChanges[id])return;
  snapshot();delete labelChanges[id];rebuildLabels(id);msg(sourceRoom(id)?'Исходная подпись восстановлена.':'Подпись удалена.');
};
function placeRoom(e){if(savePending||!placing)return;e.preventDefault();e.stopImmediatePropagation();const selectedLabel=placing.mode==='move'?svg.querySelector('[data-label-id="'+CSS.escape(placing.id)+'"]'):null;if(!placingGuide)placingGuide=captureGesture(svg,selectedLabel,{point:{x:0,y:0},scale:apartment.scale,pointerType:e.pointerType});const p=snapPoint(svg,placingGuide,point(e),guidePrefs,e);clearGuides(svg);placingGuide=null;snapshot();if(placing.mode==='move'){setRoomEdit(placing.id,movedRoom(placing.id,roomState(placing.id),p.x,p.y));}else{const id='label_'+Date.now();placing.id=id;labelChanges[id]={existing:false,name:placing.name,area:placing.area,x:p.x,y:p.y};}const active=placing.id;placing=null;$('drawing').classList.remove('placing');rebuildLabels(active);msg('Подпись размещена.');}
// A room's anchor is immutable. Ignore redundant edits from earlier drafts as well.
function sameRoomLabel(source,l){
  return !l.hidden&&l.name===source.name&&Math.abs(l.dx??0)<1e-6&&Math.abs(l.dy??0)<1e-6;
}
function prepareLabelDXF(lines,apt,labels,glyphs,splices){
  const extra=[],edits=new Map();
  const fail=()=>{throw Error('Не удалось однозначно сопоставить исходные подписи DXF. Проверьте пакет или выгрузите SVG/PDF.')};
  for(const [id,l] of Object.entries(labels)){
    if(!l.existing){extra.push(l);continue}
    const source=apt.labels.find(r=>r.id===id);
    if(!source)fail();
    if(sameRoomLabel(source,l))continue;
    if(!l.hidden&&!source.name&&!l.dx&&!l.dy){extra.push(l);continue}
    edits.set(id,l);
  }
  if(!edits.size)return extra;
  // Only collect LABEL entities in ENTITIES, never block definitions or furniture.
  const entities=[];
  const section=lines.findIndex((v,i)=>v.trim()==='ENTITIES'&&lines[i-1]?.trim()==='2');
  if(section<0)fail();
  for(let i=section+1;i<apt.endEntities;){
    const start=i,kind=lines[i+1]?.trim(),fields=new Map();
    if(lines[i].trim()!=='0')fail();
    for(i+=2;i<apt.endEntities&&lines[i].trim()!=='0';i+=2){
      const code=lines[i].trim();
      if(!fields.has(code))fields.set(code,[]);
      fields.get(code).push(i+1);
    }
    const value=code=>lines[fields.get(code)?.[0]]?.trim();
    if(value('8')==='LABEL')entities.push({start,end:i,kind,fields,value});
  }
  const sc=apt.scale,[left,top,,height]=apt.viewBox;
  let index=0;
  const near=(a,b)=>Math.abs(a-b)<0.05*sc;
  for(const source of apt.labels){
    const edit=edits.get(source.id),first=index;
    const text=entities[index]?.kind==='TEXT';
    const area=source.area.replace('.',',');
    if(!text&&[...(source.name+area)].some(c=>!Object.hasOwn(glyphs,c)))fail();
    if(text){
      // Imported centered TEXT rows use offsets in millimetres from the same anchor.
      const rows=source.name?[[source.name,75],[area,-80]]:[[area,-80]];
      for(const [token,offset] of rows){
        const entity=entities[index++];
        const str=entity?.value('1')?.replace(/\\U\+([0-9a-f]{4})/gi,(_,hex)=>String.fromCharCode(parseInt(hex,16)));
        if(entity?.kind!=='TEXT'||str!==token||!near(+entity.value('10'),(source.x-left)*sc)
          ||!near(+entity.value('20'),(top+height-source.y)*sc+offset))fail();
      }
    }else{
      // Curves in archived DXFs are sampled more finely than in the font.
      // Compare each contour's bounds, allowing for CAD kerning along X.
      const paths=labelGeometry({...source,area,existing:false},apt,glyphs);
      if(!source.name)paths.shift(); // no separator above a standalone area
      for(const path of paths){
        const entity=entities[index++];
        if(entity?.kind!=='LWPOLYLINE'||!path.points.length)fail();
        for(const [axis,code] of ['10','20'].entries()){
          const rows=entity.fields.get(code);
          if(!rows||rows.length!==+entity.value('90')||rows.length<2)fail();
          const bounds=values=>values.reduce(([lo,hi],v)=>[Math.min(lo,v),Math.max(hi,v)],[Infinity,-Infinity]);
          const actual=bounds(rows.map(i=>Number(lines[i])));
          const expected=bounds(path.points.map(p=>p[axis]+(axis&&!source.name?4.6*sc:0)));
          const tolerance=(axis?0.05:0.51)*sc;
          if(!actual.every((v,k)=>Math.abs(v-expected[k])<=tolerance))fail();
        }
      }
    }
    if(!edit)continue;
    if(edit.hidden){
      for(const e of entities.slice(first,index))splices.push([e.start,e.end-e.start,[]]);
      continue;
    }
    const x=source.x+(edit.dx||0),y=source.y+(edit.dy||0);
    const rename=source.name&&edit.name!==source.name;
    if(rename&&text){
      const field=entities[first].fields.get('1')[0];
      lines[field]=edit.name.replace(/[^\x20-\x7e]|\\/g,c=>'\\U+'+c.charCodeAt(0).toString(16).toUpperCase().padStart(4,'0'));
    }
    const nameEnd=rename&&!text?first+labelGeometry({...source,existing:true},apt,glyphs).length:first;
    for(let i=first;i<index;i++){
      const e=entities[i];
      if(i<nameEnd){splices.push([e.start,e.end-e.start,[]]);continue}
      for(const [code,delta] of [['10',edit.dx],['11',edit.dx],['20',-edit.dy],['21',-edit.dy]]){
        if(delta)for(const row of e.fields.get(code)||[])lines[row]=String(Number(lines[row])+delta*sc);
      }
    }
    if(rename&&!text)extra.push({...edit,x,y,baseline:true});
    if(!source.name&&edit.name)extra.push({...edit,x,y});
  }
  if(index!==entities.length)fail();
  return extra;
}
export function labelGeometry(l,apt,glyphs){const paths=[],sc=apt.scale,X=x=>(x-apt.viewBox[0])*sc,Y=y=>(apt.viewBox[1]+apt.viewBox[3]-y)*sc;function textPaths(str,size,baseline){const chars=[...str],adv=chars.reduce((v,c)=>v+(glyphs[c]?.advance||0),0)*size;let x=l.x-adv/2;for(const c of chars){let g=glyphs[c];if(!g)continue;for(const poly of g.polys){paths.push({points:poly.map(([px,py])=>[X(x+px*size),Y(baseline-py*size)]),closed:true});}x+=g.advance*size;}}textPaths(l.name,7.6,l.y+(l.existing&&!l.baseline?-7.3:-2.7));const hw=1.8*[...l.name].length;paths.push({points:[[X(l.x-hw),Y(l.y+(l.existing&&!l.baseline?-4.6:0))],[X(l.x+hw),Y(l.y+(l.existing&&!l.baseline?-4.6:0))]],closed:false});if(!l.existing)textPaths(l.area,7.1,l.y+7);return paths;}
$('svgExport').onclick=async()=>{if(!exportGuard())return;const token=navSequence;if(!await checkDataset()||token!==navSequence||!svg||!exportGuard())return;clearGuides(svg);const cloned=svg.cloneNode(true);cloned.querySelector('#AlignmentGuides')?.remove();cloned.querySelectorAll('[data-transient-label-hitbox]').forEach(n=>n.remove());cloned.querySelectorAll('.selected,.room-active').forEach(x=>x.classList.remove('selected','room-active'));download(apartment.id+'-edited.svg',new XMLSerializer().serializeToString(cloned),'image/svg+xml')};
export function patchDXF(raw,apt,changes,labels={},glyphData={}){const trailing=raw.endsWith('\n'),lines=raw.trimEnd().split('\n'),splices=[],added=[];let next=apt.nextHandle;for(const [id,c] of Object.entries(changes)){if(!['dx','dy','da'].every(k=>Number.isFinite(c[k])))continue;const o=apt.objects[id];if(c.added){if(c.removed)continue;const h=(next++).toString(16).toUpperCase(),a=((c.da%360)+360)%360;added.push('  0','INSERT','  5',h,'330',apt.owner,'100','AcDbEntity','  8','FURN','100','AcDbBlockReference','  2',c.template,' 10',String(c.x+c.dx),' 20',String(c.y+c.dy),' 30','0.0',' 50',String(a));continue;}if(!o)continue;if(c.removed){splices.push([o.start,o.end-o.start,[]]);continue;}if(c.template)lines[o.nameline]=c.template;if(c.dx!==0)lines[o.xline]=String(o.x+c.dx);if(c.dy!==0)lines[o.yline]=String(o.y+c.dy);if(c.da!==0){let a=((o.rot+c.da)%360+360)%360;if(o.rline!==null&&o.rline!==undefined)lines[o.rline]=String(a);else splices.push([o.end,0,[' 50',String(a)]]);}}for(const l of prepareLabelDXF(lines,apt,labels,glyphData,splices)){for(const p of labelGeometry(l,apt,glyphData)){const h=(next++).toString(16).toUpperCase();added.push('  0','LWPOLYLINE','  5',h,'330',apt.owner,'100','AcDbEntity','  8','LABEL','100','AcDbPolyline',' 90',String(p.points.length),' 70',p.closed?'1':'0');for(const [x,y] of p.points)added.push(' 10',String(x),' 20',String(y));}}if(added.length){lines[apt.handseed]=next.toString(16).toUpperCase();splices.push([apt.endEntities,0,added]);}for(const [idx,d,v] of splices.sort((a,b)=>b[0]-a[0]||b[1]-a[1]))lines.splice(idx,d,...v);return lines.join('\n')+(trailing?'\n':'');}
$('dxfExport').onclick=async()=>{if(!exportGuard())return;const a=apartment,c=structuredClone(changes),l=structuredClone(labelChanges),token=navSequence;try{const raw=await privateFetch(ASSET+a.exportDxf).then(r=>{if(!r.ok)throw Error('DXF недоступен');return r.text()});if(token!==navSequence||!await checkDataset()||token!==navSequence||!exportGuard())return;download(a.id+'-edited.dxf',patchDXF(raw,a,c,l,glyphs),'application/dxf');msg('DXF выгружен. Исходная геометрия сохранена.')}catch(err){msg(err.message)}};
$('jsonExport').onclick=()=>{if(!exportGuard())return;download(apartment.id+'-version.json',JSON.stringify({version:catalog.version,apartment:apartment.id,dataset,changes,labelChanges,palette:structuredClone(palette)},null,2),'application/json');};$('pdfExport').onclick=async()=>{if(!exportGuard())return;const token=navSequence;if(!await checkDataset()||token!==navSequence||!exportGuard())return;clearGuides(svg);document.body.classList.remove('print-floor');window.print();};renderPalette();await loadFloor(floor);

function updateQuick(){
  const l=roomState($('roomList').value);
  const title=selected?$('objectList').selectedOptions[0]?.textContent.split(' · ')[0]:'';
  $('quickHint').textContent=l?(l.hidden?'Подпись удалена':l.area.replace('.',',')+' м²'):
    title||'Нажмите на мебель или подпись. Для переноса потяните её.';
  $('quickName').hidden=$('quickApply').hidden=!l||!!l.hidden;
  $('quickName').value=l?.name||'';
  $('quickRotate').hidden=$('quickReplace').hidden=!selected;
  $('quickDelete').hidden=!l&&!selected;
  $('copyBlock').hidden=!selected||!changes[selected]?.template;
  $('resetBlock').hidden=!selected||!changes[selected]||!!changes[selected].added;
  $('quickDelete').textContent=l?.hidden?'Вернуть':'Удалить';
  $('quickUndo').disabled=!undoStack.length;
}
$('quickName').oninput=()=>$('roomName').value=$('quickName').value;
$('roomName').oninput=()=>$('quickName').value=$('roomName').value;
$('quickName').onkeydown=e=>{
  if(e.key==='Enter'&&!e.isComposing)$('quickApply').click();
};
$('quickApply').onclick=()=>$('nameRoom').click();
$('quickUndo').onclick=()=>$('undo').click();
$('quickRotate').onclick=()=>document.querySelector('button[data-da="90"]').click();
$('quickReplace').onclick=()=>{
  $('libraryList').scrollIntoView({block:'center'});
  $('libraryList').focus();
  msg('Выберите предмет из библиотеки и нажмите «Заменить».');
};
$('quickDelete').onclick=()=>{
  if(savePending||placing||drag)return;
  if(selected)return $('removeItem').click();
  const id=$('roomList').value,l=roomState(id);
  if(!l)return;
  if(!l.existing)return $('removeRoom').click();
  snapshot();
  const next={...l};
  if(l.hidden)delete next.hidden;
  else next.hidden=true;
  setRoomEdit(id,next);
  rebuildLabels(id);
  msg(l.hidden?'Подпись возвращена.':'Подпись убрана с плана. Исходная площадь сохранена.');
};
document.addEventListener('keydown',e=>{
  if($('editor').hidden||savePending||drag||e.isComposing||e.defaultPrevented||
     e.target.closest?.('input,textarea,select,[contenteditable]'))return;
  if(e.key==='Escape'){
    select(null);selectRoom('');return;
  }
  if(placing||e.altKey||e.shiftKey)return;
  if((e.ctrlKey||e.metaKey)&&e.code==='KeyZ'){
    e.preventDefault();$('undo').click();
  }else if(e.key==='Delete'&&!e.repeat&&!e.ctrlKey&&!e.metaKey&&!$('quickDelete').hidden&&!roomState($('roomList').value)?.hidden){
    e.preventDefault();$('quickDelete').click();
  }
});

function updateRemovedList(){
  const list=$('bringBack');
  list.replaceChildren(new Option('Вернуть удалённое…',''));
  for(const [id,c] of Object.entries(changes)){
    if(c.removed)list.append(new Option(c.template?templates[c.template].title+' · '+id:label(id),id));
  }
  list.hidden=list.options.length===1;
}
function chooseBlock(id){
  selectRoom('');
  selected=id;
  rebuildFurniture();
}
function busyPlan(){return savePending||!!placing||!!drag||!svg||!apartment}
$('bringBack').onchange=()=>{
  const id=$('bringBack').value;
  if(busyPlan()||!changes[id]?.removed)return;
  snapshot();
  const c={...changes[id]};
  delete c.removed;
  if(!c.added&&!c.template&&!c.dx&&!c.dy&&!c.da)delete changes[id];
  else changes[id]=c;
  chooseBlock(id);
  msg('Предмет возвращён на прежнее место.');
};
$('resetBlock').onclick=()=>{
  if(busyPlan()||!selected||!changes[selected]||changes[selected].added)return;
  snapshot();
  delete changes[selected];
  rebuildFurniture();
  msg('Восстановлен только выбранный предмет.');
};
$('copyBlock').onclick=()=>{
  if(busyPlan()||!selected)return;
  const c=changes[selected],o=objectFor(selected);
  if(!c?.template||!o)return;
  const [left,top,w,h]=apartment.viewBox,sc=apartment.scale;
  const ox=o.cx+c.dx/sc,cy=o.cy-c.dy/sc;
  const cx=ox+(ox>left+w/2?-500:500)/sc;
  if(cx<left||cx>left+w||cy<top||cy>top+h)return msg('Переместите предмет ближе к центру плана.');
  let key=Date.now();
  while(Object.hasOwn(changes,'added_'+key))key++;
  const id='added_'+key;
  const copy={added:true,template:c.template,cx,cy,x:(cx-left)*sc,y:(top+h-cy)*sc,rot:0,dx:0,dy:0,da:c.da};
  try{validateDraft(apartment,{changes:{...changes,[id]:copy},labelChanges})}
  catch(e){return msg(e.message)}
  snapshot();
  changes[id]=copy;
  chooseBlock(id);
  msg('Копия выделена. Перетащите её на свободное место.');
};
$('drawing').addEventListener('pointerdown',e=>{
  const picker=$('pickLayer');
  picker.hidden=true;
  if(busyPlan()||!e.isPrimary||e.button!==0)return;
  const hits=new Map();
  for(const el of document.elementsFromPoint(e.clientX,e.clientY)){
    if(!svg.contains(el))continue;
    const g=el.closest('[data-label-id], #Furniture > g');
    if(!g)continue;
    const room=g.dataset.labelId;
    if(room){
      const l=roomState(room);
      if(l&&!l.hidden)hits.set('r'+room,(l.name||'Без названия')+' · '+l.area.replace('.',',')+' м²');
    }else if(Object.hasOwn(initial,g.id)){
      hits.set('f'+g.id,changes[g.id]?.template?templates[changes[g.id].template].title+' · '+g.id:label(g.id));
    }
  }
  if(hits.size<2)return;
  picker.replaceChildren(new Option('Под указателем ('+hits.size+')',''));
  for(const [id,title] of hits)picker.append(new Option(title,id));
  picker.hidden=false;
},true);
$('pickLayer').onchange=()=>{
  const value=$('pickLayer').value,id=value.slice(1);
  if(!value||busyPlan())return;
  if(value.startsWith('r')&&roomState(id))selectRoom(id);
  if(value.startsWith('f')&&Object.hasOwn(initial,id))select(id);
};
