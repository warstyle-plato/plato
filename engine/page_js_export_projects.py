"""Кусок страницы PAGE: Скрипт: экспорт PDF/архива, локальное сохранение, пресеты,
проекты (вход, сохранение, общий доступ, файлы настроек), сброс.

Страница — один шаблон с плейсхолдерами `__DEVELOPAID_*__`, разложенный по
кускам `engine/page_*.py` в порядке строк `_engine_part("page_*")` в
`main_legacy.py`; каждый кусок дописывает свой текст к `PAGE` как есть,
и их склейка — прежняя страница байт в байт. Плейсхолдеры подставляет
engine/page_build.py. Стенды на node берут куски скрипта из собранной
`core.PAGE` через tests/page_blocks.py, тексты — через tests/engine_source.py.

Не самостоятельный модуль. `main_legacy.py` выполняет этот файл в своём
пространстве имён (`_engine_part("page_js_export_projects")`), поэтому здесь видны все имена
движка. Отдельно не импортировать: второй импорт поднял бы вторую копию движка.
"""
# ruff: noqa

PAGE += r"""// Partial source imports are opt-in. Legacy snapshots retain their usual rules.
const PARTIAL_TEP_SCHEMA=__DEVELOPAID_PARTIAL_TEP_SCHEMA__;
function partialTepMode(){return !!(inputs&&inputs._partial_tep&&inputs._partial_tep.kind===PARTIAL_TEP_SCHEMA.kind)}
function partialTepRequiredInputs(rows){const out=[...PARTIAL_TEP_SCHEMA.base_inputs];for(const key of rows){const price=PARTIAL_TEP_SCHEMA.prices[key];if(price)out.push(price)}if(rows.some(k=>['storage','underground_parking'].includes(k)))out.push('main_under_th_per_sqm');return [...new Set(out)]}
function partialTepKnown(value){return typeof value==='number'&&Number.isFinite(value)&&value>=0}
function partialTepMissing(){if(!partialTepMode())return[];if(inputs.project_kind!=='mixed'||PARTIAL_TEP_SCHEMA.unsupported_switches.some(k=>inputs[k]))return[{path:'inputs.project_kind',label:'Частичный ТЭП v1 поддерживает только продукты МКД; отдельные нежилые объекты не поддержаны.'}];const out=[],rows=inputs._partial_tep.rows||[];for(const key of rows){const present=PARTIAL_TEP_SCHEMA.fields.some(f=>partialTepKnown(tep[key]?.[f])&&tep[key][f]>0);for(const field of PARTIAL_TEP_SCHEMA.fields){const v=tep[key]?.[field];if(!partialTepKnown(v)||(field==='gns'&&present&&!(v>0)))out.push({path:'tep.'+key+'.'+field,label:PARTIAL_TEP_SCHEMA.products[key]+': '+PARTIAL_TEP_SCHEMA.labels[field]})}if(key==='underground_parking'){const guest=tep[key]?.guest_units;if(!partialTepKnown(guest)||(partialTepKnown(tep[key]?.units)&&guest>tep[key].units))out.push({path:'tep.'+key+'.guest_units',label:'Подземный паркинг: гостевые места (от 0 до общего количества)'})}}for(const key of partialTepRequiredInputs(rows)){const v=inputs[key],known=key==='project_start'?typeof v==='string'&&/^\d{4}-\d{2}-\d{2}$/.test(v)&&!isNaN(Date.parse(v))&&new Date(v).toISOString().slice(0,10)===v:partialTepKnown(v);if(!known||(key==='construction_months'&&(!(v>0)||!Number.isInteger(v))))out.push({path:'inputs.'+key,label:PARTIAL_TEP_SCHEMA.input_labels[key]||key})}return out}
function partialTepGuardSurfaces(){
 const mode=partialTepMode(),masked=mode&&(partialTepMissing().length>0||!lastResult);
 if(!mode&&!document.querySelector('.partial-tep-hidden'))return;
 if(!document.getElementById('partialTepGateStyle')){const style=document.createElement('style');style.id='partialTepGateStyle';style.textContent='.partial-tep-hidden > :not(.partial-tep-gate):not(#calcLocked):not(#calcAccessLine){display:none!important}';document.head.append(style)}
 for(const id of ['report','finance','calendar','sensitivity']){const panel=document.getElementById(id);if(!panel)continue;panel.classList.toggle('partial-tep-hidden',!!masked);let gate=panel.querySelector('.partial-tep-gate');if(masked){if(!gate){gate=document.createElement('div');gate.className='card partial-tep-gate';gate.setAttribute('role','status');panel.prepend(gate)}gate.textContent='Нет финансового результата для текущего черновика. Уточните обязательные поля ТЭП и запустите расчёт.'}else if(gate)gate.remove()}
}
function clearCalculatedProjectResult(){lastResult=null;phaseBundle=null;sensitivityReport=null;blankResultSurfaces()}
function invalidateProjectCalculation(){calcRun++;clearCalculatedProjectResult()}
function partialTepInvalidateResult(){invalidateProjectCalculation()}
function partialTepNotice(){partialTepGuardSurfaces();let box=document.getElementById('partialTepNotice');if(!partialTepMode()){if(box)box.remove();return}if(!box){box=document.createElement('div');box.id='partialTepNotice';box.className='card';box.setAttribute('role','status');box.style.cssText='padding:14px;border-left:4px solid #b87511;overflow-wrap:anywhere';const anchor=document.querySelector('.tabs')||document.getElementById('inputs');anchor.parentNode.insertBefore(box,anchor)}const missing=partialTepMissing();box.replaceChildren();const title=document.createElement('b');title.textContent=missing.length?'Черновик ТЭП: известные данные загружены, расчёт и документы заблокированы.':'ТЭП уточнён: обязательные поля заполнены. Расчёт доступен по вашей команде.';box.append(title);const note=document.createElement('p');note.textContent='Пустое поле означает «не указано», а не ноль. Прямые значения не достраиваются пропорциями. Прочие параметры модели — предпосылки, а не данные документа.';box.append(note);if(missing.length){const details=document.createElement('details'),summary=document.createElement('summary'),list=document.createElement('ul');summary.textContent='Не хватает полей: '+missing.length;for(const item of missing){const li=document.createElement('li');li.textContent=item.label;list.append(li)}details.append(summary,list);box.append(details)}const refs=inputs._partial_tep.references;if(refs?.rnv_quarter){const p=document.createElement('p');p.textContent='План РНВ из источника: '+String(refs.rnv_quarter)+' (квартал, не точная дата).';box.append(p)}if(refs?.actual_storeys){const p=document.createElement('p');p.textContent='Этажность из источника: '+String(refs.actual_storeys.value??refs.actual_storeys)+'; не градостроительный предел.';box.append(p)}const source=inputs._partial_tep.source;if(source?.label){const p=document.createElement('p');p.textContent='Источник: '+source.label;box.append(p)}}
function partialTepSetOrigin(path,value){const state=inputs._partial_tep;state.origins=state.origins||{};state.origins[path]={origin:value==null?'tbd':'source',method:'manual',note:value==null?'Не указано':'Уточнено пользователем'};fieldOrigins()[path]={source:'document',text:state.origins[path].note}}
function partialTepEditInput(id,el,type){if(!partialTepMode())return false;const raw=el.value;inputs[id]=type==='checkbox'?el.checked:type==='number'?(raw.trim()===''?null:Number(raw)):raw;partialTepSetOrigin('inputs.'+id,inputs[id]);if(id==='underground_manual_spaces'&&tep.underground_parking){tep.underground_parking.units=inputs[id];partialTepSetOrigin('tep.underground_parking.units',inputs[id])}if(id==='underground_manual_gns_sqm'&&tep.underground_parking){tep.underground_parking.gns=inputs[id];partialTepSetOrigin('tep.underground_parking.gns',inputs[id])}partialTepInvalidateResult();persistLocalSilently();partialTepNotice();return true}
function partialTepEditCell(key,col,value){if(!partialTepMode())return false;tep[key][col]=String(value).trim()===''?null:Number(value);partialTepSetOrigin('tep.'+key+'.'+col,tep[key][col]);if(key==='underground_parking'&&col==='gns')inputs.underground_manual_gns_sqm=tep[key][col];if(key==='underground_parking'&&col==='units')inputs.underground_manual_spaces=tep[key][col];partialTepInvalidateResult();persistLocalSilently();renderTep();partialTepNotice();return true}
function partialTepTotals(){const ids={gns:'tg',total_area:'ta',useful:'tu',saleable:'ts',transfer:'tt',units:'tn'},rows=inputs._partial_tep.rows;for(const [field,id]of Object.entries(ids)){const values=rows.map(k=>tep[k]?.[field]),host=document.getElementById(id);if(host)host.textContent=values.every(partialTepKnown)?num(values.reduce((a,b)=>a+b,0)):'не указано'}partialTepNotice()}
function preparePartialTep(data){if(data.version!==1||!data.tep||typeof data.tep!=='object'||Array.isArray(data.tep))throw new Error('Неверная версия или таблица частичного ТЭП.');const saved=data.inputs?._partial_tep,rows=[...new Set(saved?.rows||Object.keys(data.tep))];if((data.inputs?.project_kind&&data.inputs.project_kind!=='mixed')||PARTIAL_TEP_SCHEMA.unsupported_switches.some(k=>data.inputs?.[k]))throw new Error('Частичный ТЭП v1 поддерживает только продукты МКД.');for(const [key,row]of Object.entries(data.tep)){if(!rows.includes(key)&&row&&PARTIAL_TEP_SCHEMA.fields.some(f=>partialTepKnown(row[f])&&row[f]>0))throw new Error('Активная строка ТЭП отсутствует в составе черновика.')}if(!rows.length||rows.some(k=>!Object.hasOwn(PARTIAL_TEP_SCHEMA.products,k)))throw new Error('Нужны поддерживаемые строки: квартиры, встроенная коммерция, подземный паркинг, кладовые.');const x=cloneValue(INPUT_DEFAULT),t=cloneValue(TEP_DEFAULT),origins={};for(const key of Object.keys(x))origins['inputs.'+key]={origin:'assumption',note:'Предустановка модели, не данные документа'};for(const key of partialTepRequiredInputs(rows)){x[key]=null;origins['inputs.'+key]={origin:'tbd',note:'В источнике не указано; заполните перед расчётом'}}for(const [key,value]of Object.entries(data.inputs||{})){if(Object.hasOwn(INPUT_DEFAULT,key)||['_cadastral_query','_project_uid'].includes(key)){x[key]=cloneValue(value);origins['inputs.'+key]={origin:value==null?'tbd':'source',note:value==null?'Не указано':'Из импортированного источника'}}}for(const [key,row]of Object.entries(t)){if(key==='underground_parking')row.guest_units=rows.includes(key)?null:0;for(const field of PARTIAL_TEP_SCHEMA.fields)row[field]=rows.includes(key)?null:0}for(const key of rows){const source=data.tep[key];if(!source||typeof source!=='object'||Array.isArray(source))throw new Error('Некорректная строка ТЭП.');for(const field of PARTIAL_TEP_SCHEMA.fields){const value=source[field];if(value!=null&&!partialTepKnown(value))throw new Error('Числа ТЭП должны быть конечными и неотрицательными.');t[key][field]=value??null;origins['tep.'+key+'.'+field]={origin:value==null?'tbd':'source',note:value==null?'Не указано':'Из импортированного источника'}}if(key==='underground_parking')origins['tep.underground_parking.guest_units']={origin:partialTepKnown(source.guest_units)?'source':'tbd',note:partialTepKnown(source.guest_units)?'Гостевые места из источника':'Не указано'}}for(const [path,origin]of Object.entries(saved?.origins||data.provenance||{})){if(Object.hasOwn(origins,path)&&origin&&['source','derived','assumption','tbd'].includes(origin.origin))origins[path]=cloneValue(origin)}if(rows.includes('underground_parking')){x.underground_manual_spaces=t.underground_parking.units;x.underground_manual_gns_sqm=t.underground_parking.gns;if(partialTepKnown(data.tep.underground_parking.guest_units))t.underground_parking.guest_units=data.tep.underground_parking.guest_units}x._partial_tep={kind:PARTIAL_TEP_SCHEMA.kind,version:1,rows,origins,source:cloneValue(saved?.source||data.source||{}),references:cloneValue(saved?.references||data.references||{})};x._field_origin={};for(const [path,origin]of Object.entries(origins))x._field_origin[path]={source:'document',text:({source:'Источник',derived:'Вычислено по источнику',assumption:'Предпосылка',tbd:'Не указано'}[origin.origin]||'')+': '+(origin.note||origin.origin)};x._manual_tep_import={project_name:String(data.name||'Черновик ТЭП'),source:{label:String(x._partial_tep.source.label||'Частичный ТЭП из документа')}};x.project_class='custom';x._class_manual=Object.keys(INPUT_DEFAULT);x._parking_by_hand=['underground'];return{inputs:x,tep:t,phasing:null,scenario:data.scenario||'base'}}

function currentPdfReportPayload(cads=[]){
 const glavapuMeta=inputs._glavapu_import||null;
 const manualMeta=inputs._manual_tep_import||null;
 const source=(glavapuMeta&&glavapuMeta.source)||(manualMeta&&manualMeta.source)||{};
 return {result:lastResult,inputs:inputs,tep:tep,rates:rates,phasing:phasing,scenario:scenarioSelect.value||'base',cadastral_numbers:cads.length?cads:((cadastralAnalysis&&cadastralAnalysis.recognized)||source.cadastral_numbers||[]),project_name:(manualMeta&&manualMeta.project_name)||'',export_name:currentExportName(),source_label:tepSourceLabel(!!manualMeta),
   // Чувствительность попадает в отчёт только если её считали: гнать полсотни
   // расчётов внутри сборки PDF ради раздела, который никто не просил, незачем.
   sensitivity:sensitivityReport,
   // Потолок цены входа, уже подобранный на странице: сервер возьмёт его без
   // пересчёта, только если отпечаток вводных и подпись совпали.
   goal_seek:typeof window.pageGoalSeek==='function'?window.pageGoalSeek():null};
}

async function exportReportPdf(){
 if(partialTepMode()&&partialTepMissing().length){partialTepNotice();openTab('tep');alert('Сначала заполните неизвестные поля черновика ТЭП.');return}
 // Полный PDF проверяет ограничения у каждого участка проекта; на площадке
 // из двадцати участков это минуты НСПД, и сервер отвечает 202 с билетом —
 // PDF забирается опросом, как у тизера, а кнопка называет стадию.
 await calculate();
 const button=document.querySelector('[onclick="exportReportPdf()"]');
 const label=button?button.textContent:'';
 const show=text=>{if(button){button.disabled=!!text;button.textContent=text||label}};
 const payload=currentPdfReportPayload();
 const filename=projectExportFileName('Отчет',payload.export_name,'pdf',`DevelopAid_Отчет_${new Date().toISOString().slice(0,10)}.pdf`);
 try{
  let response=await fetch('/report/pdf',{method:'POST',headers:{'Content-Type':'application/json'},
   body:JSON.stringify(Object.assign({session:activeSession(),access_key:projectsAdminKey||''},payload))});
  const deadline=Date.now()+TEASER_POLL_LIMIT_MS;
  while(response.status===202){
   let state={};try{state=await response.json()}catch(e){}
   if(!state.ticket)break;
   show(serverDetail(state)||'PDF-отчёт готовится…');
   if(Date.now()>deadline){alert('PDF-отчёт всё ещё готовится ('+(serverDetail(state)||'')+'). Нажмите «Экспорт PDF» позже.');return;}
   await new Promise(done=>setTimeout(done,TEASER_POLL_MS));
   response=await fetch('/report/pdf/'+encodeURIComponent(state.ticket));
  }
  if(!response.ok||response.status!==200){let detail='Не удалось сформировать PDF';try{const x=await response.json();detail=serverDetail(x)||detail}catch(e){}alert(detail);return;}
  const blob=await response.blob();
  downloadBlobResponse(blob,response.headers.get('Content-Disposition')||'',filename);
 }finally{show('')}
}

async function exportTeaserPdf(){
 if(partialTepMode()&&partialTepMissing().length){partialTepNotice();openTab('tep');alert('Сначала заполните неизвестные поля черновика ТЭП.');return}
 // Тизер считает сервер тем же расчётом, что PDF и книгу: страница только
 // шлёт вводные. Ответ разбирается с оглядкой на то, что он может быть не PDF.
 // На холодных кэшах сервер собирает тизер минутами и отвечает 202 с билетом
 // и стадией: PDF забирается опросом, кнопка называет, что сейчас идёт.
 await calculate();
 const button=document.querySelector('[onclick="exportTeaserPdf()"]');
 const label=button?button.textContent:'';
 const show=text=>{if(button){button.disabled=!!text;button.textContent=text||label}};
 const payload=currentPdfReportPayload();
 const filename=projectExportFileName('Тизер',payload.export_name,'pdf','DevelopAid_Тизер.pdf');
 try{
  let response=await fetch('/report/teaser',{method:'POST',headers:{'Content-Type':'application/json'},
   body:JSON.stringify(Object.assign({session:activeSession(),access_key:projectsAdminKey||''},payload))});
  const deadline=Date.now()+TEASER_POLL_LIMIT_MS;
  while(response.status===202){
   let state={};try{state=await response.json()}catch(e){}
   if(!state.ticket)break;
   show(serverDetail(state)||'Тизер готовится…');
   if(Date.now()>deadline){alert('Тизер всё ещё готовится ('+(serverDetail(state)||'')+'). Нажмите «Скачать тизер» позже.');return;}
   await new Promise(done=>setTimeout(done,TEASER_POLL_MS));
   response=await fetch('/report/teaser/'+encodeURIComponent(state.ticket));
  }
  if(!response.ok||response.status!==200){let detail='Не удалось сформировать тизер';try{const x=await response.json();detail=serverDetail(x)||detail}catch(e){}alert(detail);return;}
  const blob=await response.blob();
  downloadBlobResponse(blob,response.headers.get('Content-Disposition')||'',filename);
 }finally{show('')}
}
const TEASER_POLL_MS=3000;
const TEASER_POLL_LIMIT_MS=25*60*1000;

function downloadBlobResponse(blob,disposition,fallback){
 const utf=String(disposition||'').match(/filename\*=UTF-8''([^;]+)/i);
 const filename=utf?decodeURIComponent(utf[1]):fallback;
 const url=URL.createObjectURL(blob);
 const a=document.createElement('a');a.href=url;a.download=filename;document.body.appendChild(a);a.click();a.remove();
 setTimeout(()=>URL.revokeObjectURL(url),1500);
}

async function exportModelArchive(){
 if(moPreviewOnly){alert('ВРИ и финансовые итоги — не подтверждено. Предварительный ТЭП нельзя выгрузить как финансовую модель.');return}
 if(partialTepMode()&&partialTepMissing().length){partialTepNotice();openTab('tep');alert('Сначала заполните неизвестные поля черновика ТЭП.');return}
 // Одна модель на выгрузку: книга DevelopAid v4, считающая проект формулами
 // из текущих вводных. Прежние выгрузки — архив очередей с консолидатором и
 // заполненный шаблон ПЛАТО — сняты вместе с маршрутами: они остались от
 // времени, когда очереди собирались отдельными файлами, и две выгрузки
 // рядом читались как разные модели одного проекта.
 const button=document.getElementById('exportModelButton');
 const label=button?button.textContent:'';
 if(button){button.disabled=true;button.textContent='Собираю модель…'}
 try{
  await calculate();
  const manualMeta=inputs._manual_tep_import||null;
  const exportName=currentExportName();
  const filename=projectExportFileName('модель',exportName,'xlsx',`DevelopAid_модель_${new Date().toISOString().slice(0,10)}.xlsx`);
  const response=await fetch('/report/workbook',{
   method:'POST',headers:{'Content-Type':'application/json'},
   body:JSON.stringify({
    inputs,tep,rates,
    application_date:inputs._mo_calc?moDay():null,
    phasing:(typeof phasing!=='undefined'?phasing:{}),
    project_name:(manualMeta&&manualMeta.project_name)||'',
    export_name:exportName,
    scenario:scenarioSelect.value||'base',
    session:activeSession(),access_key:projectsAdminKey
   })
  });
  if(!response.ok){
   let detail='Не удалось собрать модель';
   try{const x=await response.json();detail=serverDetail(x)||detail}catch(e){}
   alert(detail);return;
  }
  downloadBlobResponse(
   await response.blob(),
   response.headers.get('Content-Disposition'),
   filename
  );
 }finally{
  if(button){button.disabled=false;button.textContent=label||'Скачать модель (Excel)'}
 }
}

// Кнопки «Сохранить» нет: каждый пересчёт и так пишет состояние в localStorage
// этого браузера — ручная копия того же самого создавала ложное ощущение
// надёжного сохранения (владелец, 16.08.2026). Настоящее сохранение, которое
// переживает смену устройства, — «Личный кабинет».
function persistLocalSilently(){localStorage.setItem('plato_v04',JSON.stringify({inputs,tep:persistedTep(tep),phasing,scenario:scenarioSelect.value}))}
function loadLocal(){try{const x=JSON.parse(localStorage.getItem('plato_v04'));if(x){
 // Сохранённое состояние накладывается на умолчания, а не подменяет их целиком.
 // Иначе поле, добавленное после сохранения, в браузере просто отсутствует:
 // список показывает пустую строку, а число при пересчёте становится нулём —
 // так «Периодичность платежей» ВРИ оказалась 0 при расчёте по квартальной.
 inputs=Object.assign(cloneValue(INPUT_DEFAULT),x.inputs||{});
 seedParkingByHand();adoptObjectRateKind();syncOfficeClasses();restoreKrtClearedVriFee();
 tep=cloneValue(TEP_DEFAULT);
 Object.entries(x.tep||{}).forEach(([key,values])=>{
  if(values&&typeof values==='object')tep[key]=Object.assign(tep[key]||{},values);
 });
 rememberDerivedTail(x.tep,true);
 phasing=x.phasing?phasingFromSaved(x.phasing):phasing;rates=[];scenarioSelect.value=x.scenario||'base';
 // v0.12.25: old browser state could silently carry a three-phase project
 // into a newly imported small site. Only an explicit user choice may restore
 // phasing after this migration.
 if(phasing.user_enabled!==true)phasing=makeDefaultPhasing(1);
 // v0.7.1 migration: v0.7.0 temporarily misclassified the old 5% management rate as technical supervision.
 // Примета состояния v0.7.0 — нет поля управления проектом: там 5 % стояли
 // под технадзором. Нет версии у ЛЮБОГО проекта, сохранённого без неё, — и
 // миграция молча ставила технадзор 0 новому проекту при первой же
 // перезагрузке: CAPEX −1 млрд, LLCR «сам» рос (аудит регрессов, 29.09.2026).
 // Решает сохранённое, а не наложенное на умолчания.
 const savedInputs=x.inputs||{};
 if(savedInputs._cost_structure_version!=='0.7.1'){
   if(savedInputs.project_management_pct==null){
    inputs.project_management_pct=Number(savedInputs.technical_supervision_pct??5);
    // Source model had no separate technical-supervision input: reset migrated value to 0.
    inputs.technical_supervision_pct=0;
   }
   inputs._cost_structure_version='0.7.1';
 }
 if(inputs.author_supervision_pct==null)inputs.author_supervision_pct=0;
 delete inputs.author_supervision_mln;
 // Проект, сохранённый до этой версии, несёт нули в паре «места ↔ площадь»:
 // нуль означал «взять норматив ГлавАПУ», а поля должны показывать расчёт
 // участка, который человек и правит.
 fillUndergroundFromTep();
}}catch(e){
 // Молчаливый catch здесь стоил бы весь сохранённый проект: любая ошибка
 // внутри восстановления сбрасывала человека на умолчания и не говорила
 // ничего — на экране это «проект пропал». Ровно так же однажды молчала
 // рекурсия в `cloneValue`. Причина называется вслух; восстановиться из
 // сломанного состояния всё равно нельзя, поэтому дальше страница идёт на
 // умолчаниях — но человек знает, почему.
 try{
  if(typeof pageFailureBox==='function')pageFailureBox().textContent=
   'Сохранённый проект не восстановился — страница открыта на умолчаниях.\n'
   +String((e&&e.message)||e)+'\nПришлите этот текст.';
 }catch(_){}
}}

// --- импорт пресета проекта ---------------------------------------------------
// Пресет заполняет проект целиком, поэтому применяется в два шага: сначала
// экран проверки, потом «Применить». Молча заменить ТЭП и деньги нельзя —
// человек должен увидеть, что именно поменяется и откуда взялось каждое число.

let presetPreview=null;

async function fillProjectPresets(){
 // Пресеты проектов лежат на сервере рядом с предустановками ТЭП, но это
 // разные вещи: та несёт книгу с площадями, этот — весь проект с деньгами,
 // сроками и очередями. Поэтому и списка два.
 try{
  const answer=await fetch('/api/project-presets'+presetsQuery());
  if(answer.status===403){hidePresetsBlock();return}
  const data=await answer.json();
  const select=document.getElementById('projectPresetSelect');
  (data.presets||[]).forEach(p=>{
   const option=document.createElement('option');
   option.value=p.id;
   option.textContent=p.name+(p.region?' · '+p.region:'');
   select.appendChild(option);
  });
 }catch(e){}
}

async function loadServerProjectPreset(){
 const id=document.getElementById('projectPresetSelect').value;
 if(!id){alert('Выберите пресет проекта из списка');return}
 // Экран проверки пресета — своё окно: два окна друг на друге не читаются.
 closeProjects();
 let parsed;
 try{
  const response=await fetch('/api/project-presets/'+encodeURIComponent(id)+presetsQuery());
  parsed=await response.json();
  if(!response.ok)throw new Error(serverDetail(parsed)||'Пресет не загружен');
 }catch(e){alert(String(e.message||e));return}
 await previewPreset(parsed);
}

async function previewPreset(parsed){
 let data;
 try{
  const response=await fetch('/api/project-presets/import',{
   method:'POST',headers:{'Content-Type':'application/json'},
   body:JSON.stringify({preset:parsed,mode:'preview',inputs,tep})});
  data=await response.json();
  if(!response.ok)throw new Error(serverDetail(data)||'Пресет не разобран');
 }catch(e){alert(String(e.message||e));return}
 presetPreview=parsed;
 renderPresetPreview(data);
}

async function uploadPreset(){
 const file=document.getElementById('presetFile').files[0];
 if(!file){alert('Выберите файл .json с пресетом проекта');return}
 let parsed;
 try{parsed=JSON.parse(await file.text())}
 catch(e){alert('Файл не читается как JSON: '+String(e.message||e));return}
 await previewPreset(parsed);
}

function presetRows(rows){
 return rows.map(r=>`<tr><td>${escapeHtml(String(r.label))}</td>`
  +`<td>${r.was==null||r.was===''?'—':escapeHtml(fmtPresetValue(r.was))}</td>`
  +`<td><b>${escapeHtml(fmtPresetValue(r.becomes))}</b></td>`
  +`<td><small>${escapeHtml(r.action)}</small></td></tr>`).join('');
}

function fmtPresetValue(v){
 if(typeof v==='boolean')return v?'да':'нет';
 if(typeof v==='number')return Math.abs(v)>=1000?num(v):String(Math.round(v*1000)/1000);
 return String(v);
}

function renderPresetPreview(data){
 const origins={source:'из документа',derived:'рассчитано',assumption:'предпосылка',tbd:'не определено'};
 presetTitle.textContent='Импорт: '+(data.project_name||'проект');
 presetSummary.textContent=(data.region?data.region+' · ':'')+'схема '+data.schema_version
  +' · изменений: вводные '+data.diff.inputs.length+', ТЭП '+data.diff.tep.length
  +((data.cadastral_numbers||[]).length?' · участков: '+data.cadastral_numbers.length:'');
 const tbd=(data.notes||[]).filter(n=>n.origin==='tbd');
 presetErrors.style.display=tbd.length?'':'none';
 // У незакрытого поля с известным адресом — поле ввода: документ обычно есть,
 // просто в файл его не внесли, а править JSON ради одного числа никто не станет.
 presetErrors.innerHTML=tbd.length?'<b>Осталось не определённым:</b><br>'
  +tbd.map(n=>escapeHtml(n.note)
    +(n.input_key?` <input type="number" step="0.01" style="width:150px" `
      +`id="fill_${n.input_key}" placeholder="${escapeHtml(n.input_unit||'')}">`:'')).join('<br>'):'';
 const block=(title,html)=>html?`<h3 style="font-size:13px;margin:16px 0 6px">${title}</h3>${html}`:'';
 const table=rows=>rows?`<div class="scroll"><table><thead><tr><th>Показатель</th><th>Было</th><th>Станет</th><th></th></tr></thead><tbody>${rows}</tbody></table></div>`:'';
 presetBody.innerHTML=
  block('ТЭП', table(presetRows(data.diff.tep)))
  +block('Вводные — ВРИ, соцнагрузка, сети', table(presetRows(data.diff.inputs)))
  +block('Откуда числа', '<div class="scroll"><table><tbody>'
    +(data.notes||[]).map(n=>`<tr><td style="width:130px"><small>${origins[n.origin]||n.origin}</small></td>`
      +`<td>${escapeHtml(n.note)}</td></tr>`).join('')+'</tbody></table></div>')
  +block('Вне периметра сделки', (data.reference||[]).map(b=>
    `<div class="note"><b>${escapeHtml(b.title)}</b><br>`
    +b.rows.map(r=>`${escapeHtml(String(r[0]))}: <b>${escapeHtml(fmtPresetValue(r[1]))}</b>`).join('<br>')
    +'</div>').join(''))
  +block('Множители себестоимости', (data.multipliers||[]).length?'<div class="scroll"><table><tbody>'
    +data.multipliers.map(m=>`<tr><td>${escapeHtml(m.object)}</td><td><b>×${m.multiplier}</b></td>`
      +`<td><small>${escapeHtml(m.status)}</small></td></tr>`).join('')+'</tbody></table></div>':'')
  +block('Открытые вопросы', (data.open_items||[]).length?'<ul style="font-size:12px;color:#666">'
    +data.open_items.map(x=>`<li>${escapeHtml(String(x))}</li>`).join('')+'</ul>':'');
 presetDialog.style.display='flex';
}

function closePreset(){presetDialog.style.display='none';presetPreview=null}

function presetFilledValues(){
 const filled={};
 document.querySelectorAll('#presetErrors input[id^="fill_"]').forEach(el=>{
  const value=Number(el.value);
  if(el.value!==''&&isFinite(value))filled[el.id.slice('fill_'.length)]=value;
 });
 return filled;
}

async function applyPreset(){
 if(!presetPreview)return;
 let data;
 try{
  const response=await fetch('/api/project-presets/import',{
   method:'POST',headers:{'Content-Type':'application/json'},
   body:JSON.stringify({preset:presetPreview,mode:'apply',inputs,tep,filled:presetFilledValues()})});
  data=await response.json();
  if(!response.ok)throw new Error(serverDetail(data)||'Пресет не применён');
 }catch(e){alert(String(e.message||e));return}
 // Как и всюду: приходящее накладывается на умолчания, а не заменяет их.
 inputs=Object.assign(cloneValue(INPUT_DEFAULT),data.applied_inputs||{});
 seedParkingByHand();adoptObjectRateKind();syncOfficeClasses();restoreKrtClearedVriFee();
 tep=cloneValue(TEP_DEFAULT);
 Object.entries(data.applied_tep||{}).forEach(([key,values])=>{
  if(values&&typeof values==='object')tep[key]=Object.assign(tep[key]||{},values);
 });
 rememberDerivedTail(data.applied_tep);
 if(data.project_name)inputs._manual_tep_import={project_name:data.project_name};
 // Новый загруженный проект — новый идентификатор: доступ к прежнему на
 // него не переходит (`access_plot` на сервере).
 inputs._project_uid=newProjectUid();
 // Полный пресет приносит и собственную очередность. Оставлять прежний
 // `phasing` нельзя: тогда новый ТЭП раскладывается по долям другого проекта
 // (например, 40/13,1/34/12,9 вместо 25/25/25/25), хотя предпросмотр обещал
 // применить очереди пресета.
 if(data.phasing){
  // Продуктовые доли и служебные аллокации, которых в файле нет, добираются
  // из безопасных умолчаний, чтобы таблицы очередности оставались рабочими.
  phasing=phasingFromSaved(data.phasing);
 }else phasing=makeDefaultPhasing(1);
 renderInputs();renderTep();renderPhasing();persistLocalSilently();
 closePreset();
 // Участок приезжает вместе с проектом: номера в поле, а следом та же
 // выгрузка ЕГРН и скрининг, что при ручном вводе. ТЭП при этом не трогаем —
 // он пришёл из пресета, и штатный расчёт ГлавАПУ его бы перебил.
 const cadastres=data.cadastral_numbers||[];
 if(cadastres.length){
  writeCadastralField(cadastres.join(', '));
  drawLandPreviewQuiet(cadastres.join(', '));
 }
 calculateAndOpen('report');
}

// --- хранилище проектов на сервере -------------------------------------------
// В браузере живёт ровно один проект: следующий участок затирает предыдущий.
// Сюда складывается то, что сохранили явно, — просмотр площадки остаётся
// черновиком. Данные лежат на ядре в России, Render их только пересылает.

let projectsAdminKey=localStorage.getItem('plato_projects_key')||'';

async function projectsCall(path,body){
 const response=await fetch(path,{method:'POST',headers:{'Content-Type':'application/json'},
  body:JSON.stringify(Object.assign({session:activeSession(),key:projectsAdminKey},body||{}))});
 // Тело читаем текстом: «Хранилище недоступно» одинаково выглядело и на
 // пятисотке, и на странице шлюза, и на обрыве сети — то есть не говорило
 // ничего. Правило то же, что у askJson на странице торгов: называем код и
 // первые слова ответа.
 const raw=await response.text();
 let data={};
 try{data=raw?JSON.parse(raw):{}}catch(e){}
 if(!response.ok){
  const said=String(serverDetail(data)||'').trim()
   ||raw.replace(/<[^>]*>/g,' ').replace(/\s+/g,' ').trim().slice(0,160);
  throw new Error(said?('Хранилище ответило '+response.status+': '+said)
   :('Хранилище ответило кодом '+response.status+' и пустым телом'));
 }
 return data;
}

// Кнопка «Личный кабинет» видна всегда: за ней живут готовые примеры, которые
// ключа не требуют. Прежде она появлялась только при настроенном хранилище —
// вместе с ним пропали бы и примеры, а они витрина, а не чужие данные.
let projectsStorageReady=false;
let projectsAcceptsKey=false;
let projectsAcceptsLogin=false;

async function initProjects(){
 document.getElementById('projectsButton').style.display='';
 try{
  const status=await (await fetch('/projects/status')).json();
  projectsAcceptsKey=!!status.accepts_key;
  projectsAcceptsLogin=!!status.accepts_login;
  calcRequiresLogin=!!status.calc_requires_login;
  // Хранилище показывается, когда есть чем войти: сессия (мини-приложение
  // или вход через бота), сам вход через бота или ключ администратора.
  projectsStorageReady=!!status.configured&&(!!activeSession()||projectsAcceptsLogin||projectsAcceptsKey);
 }catch(e){projectsStorageReady=false}
 const actions=document.getElementById('projectsStorageActions');
 if(actions)actions.style.display=projectsStorageReady?'inline-flex':'none';
 renderLoginButton();
 // Демо-ссылка проверяющего ведёт сюда с `#tariffs`: кабинет открывается
 // сразу на «Тарифах и доступе», как клиент увидит его после входа.
 if(location.hash==='#tariffs'){
  try{history.replaceState(null,'',location.pathname+location.search)}catch(e){}
  openTariffs();
 }
 // Личные значения классов подгружаются сразу: класс выбирают из селектора и
 // без открытых настроек, а перекрышка обязана примениться и там.
 loadClassOverrides();
}

function renderLoginButton(){
 const button=document.getElementById('loginButton');
 if(!button)return;
 // В мини-приложении вход уже есть — он и открыл окно.
 const needed=projectsAcceptsLogin&&!telegramSession&&!webSession()&&!projectsAdminKey;
 button.style.display=needed?'':'none';
}

function openLogin(){
 openProjects();
 renderProjectsLogin();
}

function projectSummaryForStore(){
 const s=(lastResult&&lastResult.summary)||{};
 return {revenue_mln:Number(s.revenue||0)/1e6,net_profit_mln:Number(s.net_profit||0)/1e6,
         preliminary:!!s.preliminary,preliminary_reason:s.preliminary_reason||'',
         llcr:Number(s.llcr||0),purchase_price_mln:Number(inputs.purchase_price_mln||0)};
}

function projectCadastral(){
 const source=(cadastralAnalysis&&cadastralAnalysis.cadastral_numbers)
  ||(moResult&&moResult.cadastral_numbers)
  // Ответ источника сильнее: он знает, какие из спрошенных номеров настоящие.
  // Но его молчание — не отсутствие участка у проекта, а отсутствие ответа, и
  // тогда меткой идёт то, что человек вписал. Адрес и координаты меткой не
  // становятся: в поле их вводить можно, а `cadastral` записи — это номера.
  ||cadastralNumbersIn(inputs._cadastral_query)||[];
 return Array.isArray(source)?source.slice(0,20):[];
}

function projectStorePayload(){
 normalizeMoVriRegion();
 return {payload:{inputs,tep:persistedTep(tep),phasing,scenario:scenarioSelect.value||'base'},
  summary:projectSummaryForStore(),cadastral:projectCadastral()};
}

async function storeProject(id,name){
 // Одна дверь на все три кнопки: «Сохранить», «Сохранить как…» и «Поверх» в
 // строке списка. Три сборки одного запроса разошлись бы молча — так уже
 // терялась периодичность платежей ВРИ у присланного проекта.
 try{
  const saved=await projectsCall('/projects/save',
   Object.assign({id,name},projectStorePayload()));
  // Сохранённый проект становится открытым: следующее «Сохранить» пишет
  // поверх него, а не заводит третий экземпляр. Ссылку карточка ответа не
  // несёт — признак берём у того, поверх кого пишем.
  const previous=(id&&openedProject&&openedProject.id===id)?openedProject:null;
  rememberOpenedProject(Object.assign({},saved,{
   share_code:previous?previous.shareCode:'',
   has_share:previous?previous.shared:!!saved.has_share}));
  alert(id?('Записано поверх «'+name+'»'):'Проект сохранён на сервере');
  openProjects();
 }catch(e){
  // 428 от сервера — не отказ, а вопрос «кто вы»: открываем знакомство,
  // а не пугаем человека кодом ошибки.
  if(String(e.message||e).indexOf('Заполните знакомство')>=0){openProfile();return}
  alert(String(e.message||e));
 }
}

function projectShareNote(shared){
 return shared?'\n\nУ проекта есть ссылка «Поделиться»: получатель при '
  +'следующем открытии увидит новые числа.':'';
}

function saveOpenedProject(){
 // Кнопка видна только при открытом проекте, но состояние могло смениться
 // между отрисовкой и нажатием: молчаливое «сохранил как новый» здесь было бы
 // не тем, что человек просил.
 if(!openedProject){alert('Открытого проекта нет — нажмите «Сохранить как…».');return}
 if(!confirm('Записать поверх «'+openedProject.name+'»?'
  +projectShareNote(openedProject.shared)))return;
 storeProject(openedProject.id,openedProject.name);
}

function saveProjectAsNew(){
 const manualMeta=inputs._manual_tep_import||null;
 const suggested=(manualMeta&&manualMeta.project_name)||projectCadastral()[0]||'Проект';
 const asked=prompt('Название проекта в хранилище',suggested);
 if(asked===null)return;
 storeProject('',String(asked));
}

function saveProjectOver(id,name,shared){
 // Запись поверх прямо из строки: открывать проект ради перезаписи незачем,
 // а истории версий у хранилища нет — поэтому спрашиваем именем проекта.
 if(!confirm('Записать текущие вводные поверх «'+name+'»?\n\n'
  +'Прежние числа этого проекта будут заменены — вернуть их будет неоткуда.'
  +projectShareNote(shared)))return;
 storeProject(id,name);
}

function renderProjectsLogin(reason){
 // Панель входа живёт рядом с таблицей, не затирая её: после входа таблица
 // нужна той же самой.
 const stored=document.getElementById('projectsStored');
 if(!stored)return;
 let box=document.getElementById('projectsLoginBox');
 if(!box){
  box=document.createElement('div');
  box.id='projectsLoginBox';
  box.className='cab-login';
  const note=document.createElement('div');
  note.className='cab-muted';
  // Текст статический, innerHTML — только ради ссылки на согласие: вход и
  // есть момент, когда данные начинают собираться.
  note.innerHTML='Проекты хранятся на сервере в России и привязаны к вашему Telegram. '
   +'Войдите через бота — и сохраняйте расчёты с любого устройства. '
   +'После входа станут доступны Платон и PDF-отчёт. Входя, вы соглашаетесь с '
   +'<a href="/consent" target="_blank" rel="noopener">обработкой персональных данных</a>.';
  box.appendChild(note);
  const login=document.createElement('button');
  login.className='btn dark';
  login.textContent='Войти через Telegram';
  const status=document.createElement('div');
  status.className='cab-status';
  login.onclick=()=>loginViaTelegram(status);
  if(!projectsAcceptsLogin)login.style.display='none';
  box.appendChild(login);
  if(projectsAcceptsKey){
   const keyBtn=document.createElement('button');
   keyBtn.className='btn';
   keyBtn.style.marginLeft='8px';
   keyBtn.textContent='У меня ключ администратора';
   keyBtn.onclick=enterProjectsKey;
   box.appendChild(keyBtn);
  }
  box.appendChild(status);
  stored.insertBefore(box,stored.firstChild);
 }
 box.style.display='';
 // Причина показывается в самой панели: «сервер не знает, чей это проект» в
 // окне запроса ключа человек читал уже после того, как ключ ввёл.
 const status=box.querySelector('div:last-child');
 if(status)status.textContent=reason?String(reason):'';
 // Кнопка входа через бота прячется, когда сервер его не предлагает, и
 // человек оставался перед панелью «войдите через бота» без самой кнопки
 // (замечание владельца, 18.08.2026). Отсутствие входа объясняется вслух.
 if(status&&!projectsAcceptsLogin){
  status.textContent=projectsAcceptsKey
   ?'Вход через бота на этом сервере не настроен: не задано имя бота (TELEGRAM_BOT_USERNAME). Пока доступен только ключ администратора.'
   :'Вход на этом сервере не настроен: нет ни имени бота, ни ключа администратора.';
 }
 const scroll=stored.querySelector('.scroll');
 if(scroll)scroll.style.display='none';
 const find=document.getElementById('projectsFind');
 if(find)find.style.display='none';
}

function hideProjectsLogin(){
 const box=document.getElementById('projectsLoginBox');
 if(box)box.style.display='none';
 const stored=document.getElementById('projectsStored');
 const scroll=stored&&stored.querySelector('.scroll');
 if(scroll)scroll.style.display='';
 const find=document.getElementById('projectsFind');
 if(find)find.style.display='';
}

function enterProjectsKey(){
 const key=prompt('Ключ администратора (DEVELOPAID_ADMIN_KEY)');
 if(!key)return;
 projectsAdminKey=key.trim();
 localStorage.setItem('plato_projects_key',projectsAdminKey);
 openProjects();
}

// Кто вошёл и чем выйти. Сессия входа живёт в localStorage браузера; пока
// кнопки не было, выйти можно было только через консоль — на телефоне никак.
function renderAccountBox(){
 const box=document.getElementById('accountBox');
 if(!box)return;
 // В мини-приложении сессия приходит из хеша от бота: выходить там некуда и
 // не из чего — окно и так открыто конкретным человеком.
 if(telegramSession){box.style.display='none';return}
 const web=webSession();
 if(!web&&!projectsAdminKey){box.style.display='none';return}
 const profile=(profileState&&profileState.profile)||{};
 const title=web
  ?(profile.name?escapeHtml(profile.name):'Вход через Telegram подтверждён')
  :'Вход по ключу администратора';
 const details=[];
 if(web&&profile.company)details.push(escapeHtml(profile.company));
 if(web&&profile.role)details.push(escapeHtml(profile.role));
 if(web&&profile.telegram_name)details.push('Telegram: '+escapeHtml(profile.telegram_name));
 box.style.display='';
 box.innerHTML='<div class="cab-row">'+
  '<div><b>'+title+'</b>'+
  (details.length?'<div class="cab-note">'+details.join(' · ')+'</div>':'')+
  (web&&profileState&&profileState.known===false
    ?'<div class="cab-note cab-warn">'+escapeHtml(profileState.reason||'Знакомство не проверено')+'</div>'
    :(web&&profileState&&profileState.known&&!profileState.complete
      ?'<div class="cab-note cab-warn">Знакомство не заполнено — проекты не сохранятся.</div>':''))+
  '</div>'+
  '<span class="cab-push cab-row">'+
  (web?'<button class="btn" onclick="openProfile()">Знакомство</button>':'')+
  '<button class="btn" onclick="logoutFromSite()">Выход</button>'+
  '</span></div>';
}

function logoutFromSite(){
 if(!confirm('Выйти из личного кабинета на этом устройстве?'))return;
 try{localStorage.removeItem(WEB_SESSION_KEY)}catch(e){}
 // Ключ администратора — тоже вход, и он тоже лежит в браузере: оставить его
 // после «Выхода» значит не выйти.
 try{localStorage.removeItem('plato_projects_key')}catch(e){}
 projectsAdminKey='';
 profileState={complete:false,profile:{},sources:profileState.sources};
 renderLoginButton();
 location.reload();
}

async function openProjects(){
 // Окно открывается сразу: примеры в нём есть всегда, и держать человека
 // перед запросом ключа ради витрины незачем. Список сохранённых
 // подгружается следом и только там, где хранилище настроено.
 projectsDialog.style.display='flex';
 renderAccountBox();
 renderTariffsBox();
 renderOpenedProjectButton();
 const stored=document.getElementById('projectsStored');
 if(!projectsStorageReady){
  if(stored)stored.style.display='none';
  return;
 }
 if(stored)stored.style.display='';
 // Входа нет — предлагаем его, а не запираем дверь: кнопка «Войти через
 // Telegram» и, где настроен, ключ администратора.
 if(!activeSession()&&!projectsAdminKey){
  renderProjectsLogin();
  return;
 }
 hideProjectsLogin();
 let data;
 try{data=await projectsCall('/projects/list',{})}
 catch(e){
  // Ключ, который сервер не принял, спрашивался снова и снова: человек сидел
  // в окне ввода, а выход — вход через Telegram — был за его пределами
  // (замечание владельца, 18.08.2026). Непринятый ключ забываем и показываем
  // оба входа сразу, с причиной отказа рядом.
  if(!activeSession()){
   projectsAdminKey='';
   try{localStorage.removeItem('plato_projects_key')}catch(e2){}
   renderAccountBox();
   renderProjectsLogin(String(e.message||e));
   return;
  }
  alert(String(e.message||e));return;
 }
 projectsCards=data.projects||[];
 renderProjectsList();
}

// Список проектов: поиск по названию и номерам участка, порядок — по дате
// изменения или по названию. Выбранный порядок помнит браузер; хранилища может
// не быть (приватное окно), и тогда порядок просто по умолчанию.
let projectsCards=[];
const PROJECTS_SORT_KEY='developaid_projects_sort';
const PROJECTS_SORTS={
 saved_desc:(a,b)=>String(b.saved_at||'').localeCompare(String(a.saved_at||'')),
 saved_asc:(a,b)=>String(a.saved_at||'').localeCompare(String(b.saved_at||'')),
 name:(a,b)=>String(a.name||'').localeCompare(String(b.name||''),'ru',{sensitivity:'base',numeric:true})
};
function projectsSort(){
 const select=document.getElementById('projectsSort');
 let value=select&&select.value;
 if(!projectsSortRestored){
  projectsSortRestored=true;
  try{const kept=localStorage.getItem(PROJECTS_SORT_KEY);if(kept&&PROJECTS_SORTS[kept])value=kept}catch(e){}
  if(select&&value)select.value=value;
 }
 return PROJECTS_SORTS[value]?value:'saved_desc';
}
let projectsSortRestored=false;
function projectsSortChanged(){
 const select=document.getElementById('projectsSort');
 try{if(select)localStorage.setItem(PROJECTS_SORT_KEY,select.value)}catch(e){}
 renderProjectsList();
}
function projectMatches(p,query){
 if(!query)return true;
 const hay=[p.name||''].concat(p.cadastral||[]).join(' ').toLowerCase();
 return query.split(/\s+/).filter(Boolean).every(word=>hay.includes(word));
}
function renderProjectsList(){
 if(typeof projectsBody==='undefined')return;
 const query=String((document.getElementById('projectsSearch')||{}).value||'').trim().toLowerCase();
 const order=PROJECTS_SORTS[projectsSort()];
 const shown=projectsCards.filter(p=>projectMatches(p,query)).slice().sort(order);
 const rows=shown.map(p=>{
  const s=p.summary||{};
  return `<tr><td><b>${escapeHtml(p.name||'')}</b><br><small>${escapeHtml(String(p.saved_at||'').replace('T',' ').replace('+00:00',' UTC'))}`
   +`${p.cadastral&&p.cadastral.length?' · '+escapeHtml(p.cadastral.join(', ')):''}</small></td>`
   +`<td>${s.revenue_mln?money(s.revenue_mln*1e6):'—'}</td>`
   +`<td>${s.net_profit_mln?money(s.net_profit_mln*1e6):'—'}</td>`
   +`<td>${s.llcr?mult(s.llcr):'—'}</td>`
   +`<td><button class="btn" onclick="loadProject('${p.id}')">Открыть</button> `
   +`<button class="btn" title="Сохранить текущие вводные в этот проект, поверх прежних чисел" `
   +`data-id="${escapeHtml(String(p.id||''))}" data-name="${escapeHtml(String(p.name||''))}" `
   +`data-shared="${p.has_share?'1':''}" `
   +`onclick="saveProjectOver(this.dataset.id,this.dataset.name,!!this.dataset.shared)">Сохранить</button> `
   +`<button class="btn" onclick="shareProject('${p.id}')">Ссылка</button> `
   +`<button class="btn" onclick="downloadSettingsFile('${p.id}')">Файл</button> `
   +`<button class="btn" onclick="deleteProject('${p.id}')">Удалить</button></td></tr>`;
 }).join('');
 projectsBody.innerHTML=rows||('<tr><td colspan="5">'+(projectsCards.length
  ?'По запросу «'+escapeHtml(query)+'» ничего не нашлось. Поиск идёт по названию и кадастровым номерам.'
  :'Пока ничего не сохранено.')+'</td></tr>');
}

function closeProjects(){projectsDialog.style.display='none'}

// Вкладки кабинета. Какие видны, решает не страница: вкладку администрирования
// показывает `renderTariffsBox` по ответу сервера.
function cabinetTab(name){
 const tab=document.querySelector('.cab-tab[data-tab="'+name+'"]');
 if(!tab||tab.style.display==='none')name='projects';
 document.querySelectorAll('.cab-tab').forEach(b=>{
  const on=b.dataset.tab===name;
  b.classList.toggle('active',on);b.setAttribute('aria-selected',on?'true':'false');
 });
 document.querySelectorAll('.cab-panel').forEach(p=>{p.hidden=p.dataset.panel!==name});
}

function changeProjectsKey(){
 const key=prompt('Ключ администратора', projectsAdminKey||'');
 if(key===null)return;
 projectsAdminKey=key.trim();
 if(projectsAdminKey)localStorage.setItem('plato_projects_key',projectsAdminKey);
 else localStorage.removeItem('plato_projects_key');
 openProjects();
}

// Присланный проект накладывается на умолчания одним способом — этим.
// Копий было три (кабинет, файл настроек, полученная ссылка), и площадка КРТ
// стала бы четвёртой: поле, добавленное позже, чинится в одной из них и
// остаётся сломанным в остальных — ровно так уже терялась периодичность ВРИ.
// Территория живёт не только во вводных: разбор кадастра, контуры ЕГРН,
// скрининг НСПД, расчёт Подмосковья и карточка ГлавАПУ лежат в переменных
// страницы и в её разметке. Присланный проект подменял вводные, а всё это
// оставалось от прошлого участка — и уезжало в PDF, в подпись площади и в
// имя проекта: площадка КРТ на 15 га приходила «с парой кадастров на 5 га»
// (владелец, 02.09.2026). Забывается разом и в одном месте; то, что несёт сам
// снимок, поднимается заново из его вводных.
// Какой проект хранилища сейчас открыт: `{id, name, shareCode}` или null.
// Открытый проект правят и сохраняют обратно, а страница id не помнила —
// `loadProject` его не запоминал, `saveProjectToServer` не слал, и сервер
// честно заводил второй экземпляр (владелец, 04.09.2026: «открыл сохранённый,
// внёс изменения, и надо сохранять новый»). Перезапись хранилище умеет давно:
// при переданном id запись пишется под тем же именем файла, код «Поделиться»
// сохраняется и против лимита такой проект не считается.
let openedProject=null;

function rememberOpenedProject(record){
 // Помним ровно то, что нужно вопросу перед сохранением: чем перезаписывать,
 // как проект зовут и есть ли у него живая ссылка.
 openedProject=record&&record.id?{id:String(record.id),
  name:String(record.name||'Проект'),
  shareCode:String(record.share_code||''),
  // Код ссылки страница знает не всегда (в строке списка его нет), а
  // предупредить о живой ссылке надо и там: признак отдельно от кода.
  shared:!!(record.share_code||record.has_share)}:null;
 renderOpenedProjectButton();
}

function renderOpenedProjectButton(){
 // «Сохранить» без открытого проекта записать не во что: кнопки нет, а рядом
 // стоит имя того, поверх кого пишем, — иначе «Сохранить» и «Сохранить как…»
 // на экране неразличимы.
 // Функция зовётся из `rememberOpenedProject`, а его гоняют проверки в node,
 // где документа нет вовсе: спрашиваем через typeof, а не надеемся.
 if(typeof document==='undefined')return;
 const button=document.getElementById('projectsSaveOver');
 const label=document.getElementById('projectsOpenedName');
 if(!button||!label)return;
 if(openedProject){
  button.style.display='';
  button.title='Записать поверх «'+openedProject.name+'»';
  label.textContent='открыт: '+openedProject.name;
 }else{
  button.style.display='none';
  button.title='';
  label.textContent='';
 }
}

function forgetTerritoryState(){
 resetMoTerritoryDraft();
 const resultError=document.getElementById('telegramResultError');
 if(resultError&&typeof resultError.remove==='function')resultError.remove();
 cadastralAnalysis=null;landLookup=null;otherRegionPending=null;landScreeningLast=null;LAND_MAP=null;
 calcWentWithoutContour=false;
 glavapuImport=null;moResult=null;moPreviewOnly=false;
 const moDate=document.getElementById('moApplicationDate');
 if(moDate&&moDate.value){moDate.value='';moDistrictPrices={};syncMoPrice();loadMoReference()}
 // Участок, к которому привязаны условия аренды, и участок последнего
 // расчёта аренды — тоже про прошлый проект. Доживи они, и открытый проект
 // со своим договором читался бы как «участок сменился»: подтверждение
 // условий снималось бы, а расчёт аренды прятался как чужой.
 landRentAppliedTerritoryKey=null;landRentCalculatedTerritoryKey=undefined;
 // Запрос района и ТТК по участку — тоже про участок: новый проект спрашивает свой.
 sitePositionRun={key:'',state:'',error:'',count:0};
 // Отложенный пересчёт ТЭП — тоже про участок: доживи он до нового проекта, и
 // ТЭП пересчитается по выгрузке удалённого. Снимается вместе с остальным.
 clearTimeout(tepAutoTimer);tepAutoTimer=null;moAutoApartments=null;moAutoBusy=false;
 // Опрос НСПД по прошлому участку может ещё идти: номер прогона отсекает его
 // ответ, иначе он дорисует чужие зоны поверх нового проекта.
 ++landScreeningRun;
 // A response for the previous project must not restore its application date.
 invalidateMoscowTepPreview();
 // Сверка сценария с ГлавАПУ — про прошлый проект: номер запуска отсекает
 // опоздавший ответ, а таблица и статус снимаются вместе с остальным.
 ++glavapuScenarioRun;
 ['glavapuScenarioResult','glavapuScenarioStatus','glavapuScenarioSummary'].forEach(id=>{const box=document.getElementById(id);if(box){box.innerHTML='';box.style.display=id==='glavapuScenarioResult'?'':'none'}});
 closeGlavapuScenario();
 ['cadastralNumbers','landQuery','moQuery','vriApplicationDate'].forEach(id=>{const field=document.getElementById(id);if(field)field.value=''});
 // Память о вписанном номере (`inputs._cadastral_query`) здесь НЕ трогаем:
 // обе двери этой функции пересобирают `inputs` заново — `applyProjectSnapshot`
 // следом, `resetAll` заранее из `INPUT_DEFAULT`, где ключа нет вовсе. А
 // правка отсюда опаснее, чем кажется: снимок иногда и есть текущий `inputs`
 // (`applyProjectSnapshot(projectStorePayload().payload)`), и удаление стирало
 // бы участок из того самого снимка, который восстанавливают.
 ['landPreview','cadastralPreview','landScreening'].forEach(id=>{const el=document.getElementById(id);if(el)el.style.display='none'});
 const screening=document.getElementById('landScreening');
 if(screening){screening.innerHTML='';screening.className='land-screening'}
 const cadStatus=document.getElementById('cadastralStatus');if(cadStatus)cadStatus.textContent='На внешний сервер передаются только кадастровые номера; финансовая модель не передаётся.';
 const landStatus=document.getElementById('landStatus');if(landStatus)landStatus.textContent='На внешний сервис передаётся только строка поиска; финансовая модель не передаётся.';
 dropGlavapuPreview();dropMoPreview();
}

function applyProjectSnapshot(data){
 siteHeightForget();
 siteSunlightForget();
 // Итог переключателя населения относится к прежнему проекту.
 socialPopulationNoteText='';
 data=data||{};
 // Снимок заменяет и владельца расчёта: старый результат и его запоздалый
 // ответ не должны давать геометрию новому проекту при сбое его расчёта.
 invalidateProjectCalculation();
 // Пришёл другой проект — значит открытый больше не открыт. Забывается здесь,
 // в единственной точке подмены снимка: иначе «Сохранить поверх» записало бы
 // чужие числа в тот проект, из которого их уже не достать — истории версий у
 // хранилища нет. Кто открыл проект по-настоящему, скажет об этом следом.
 openedProject=null;
 renderCalculationQualification(null);
 forgetTerritoryState();
 inputs=Object.assign(cloneValue(INPUT_DEFAULT),cloneValue(data.inputs||{}));
 tep=cloneValue(TEP_DEFAULT);
 Object.entries(data.tep||{}).forEach(([key,values])=>{
  if(values&&typeof values==='object')tep[key]=Object.assign(tep[key]||{},values);
 });
 rememberDerivedTail(data.tep,true);
 phasing=phasingFromSaved(data.phasing);
 // Список тронутых полей паркинга — от ЭТОГО снимка, а не от прошлого проекта.
 seedParkingByHand();adoptObjectRateKind();syncOfficeClasses();restoreKrtClearedVriFee();
 if(typeof scenarioSelect!=='undefined'&&scenarioSelect)scenarioSelect.value=data.scenario||'base';
 renderInputs();renderTep();renderPhasing();
 // Шапка — класс и вид проекта — читает те же вводные, что и форма: без этого
 // загруженный «Пользовательский» проект показывал в шапке класс прежнего
 // проекта с его подсказкой ставок, пока страницу не перезагрузят.
 syncProjectClassSelector();syncProjectKindSelector();
 // Территория снимка — из его же вводных, тем же путём, что при загрузке страницы.
 renderStoredCadastralQuery();
 renderStoredGlavapu();renderStoredCadastral();renderStoredLand();renderStoredMo();
 if(typeof renderSitePanel==='function')renderSitePanel();
 persistLocalSilently();
}

async function loadProject(id){
 let record;
 try{record=await projectsCall('/projects/open',{id})}
 catch(e){alert(String(e.message||e));return}
 const data=record.payload||{};
 // Как и локальная загрузка: сохранённое накладывается на умолчания, а не
 // подменяет их — иначе поле, добавленное позже, исчезнет.
 applyProjectSnapshot(data);
 // После наложения: `applyProjectSnapshot` забывает открытый проект, и это
 // верно для всех её вызовов, кроме этого одного.
 rememberOpenedProject(record);
 closeProjects();
 calculateAndOpen('report');
}

// Файл настроек — второй способ передать проект, рядом со ссылкой (владелец,
// 21.08.2026). Ссылка живёт на нашем сервере: он должен отвечать, а код —
// не протухнуть. Файл не зависит ни от чего — его пересылают почтой, кладут
// в папку проекта, открывают через год. Внутри тот же снимок, что и по
// ссылке: вводные, ТЭП, очерёдность, сценарий — и ничего сверх того.
const SETTINGS_FILE_KIND='developaid.project.settings';

function settingsFileFrom(name,payload){
 return {kind:payload.inputs?._partial_tep?PARTIAL_TEP_SCHEMA.kind:SETTINGS_FILE_KIND,version:1,app_version:'__DEVELOPAID_VERSION__',
  name:name||'Проект',saved_at:new Date().toISOString(),
  inputs:payload.inputs||{},tep:payload.tep||{},
  phasing:payload.phasing||null,scenario:payload.scenario||'base'};
}

// Скачивание собирается на месте: файл не уходит на сервер и обратно, поэтому
// не зависит ни от сети, ни от того, доступен ли он вошедшему.
function saveJsonFile(name,data){
 const blob=new Blob([JSON.stringify(data,null,1)],{type:'application/json'});
 const url=URL.createObjectURL(blob);
 const a=document.createElement('a');
 a.href=url;a.download=name;document.body.appendChild(a);a.click();
 document.body.removeChild(a);setTimeout(()=>URL.revokeObjectURL(url),1000);
}

function safeFileName(name,fallback='Проект'){
 let stem=Array.from(String(name||'').normalize('NFC').replace(/[^\p{L}\p{N}_ -]+/gu,'_').replace(/^[ _]+|[ _]+$/g,'')).slice(0,60).join('');
 while(new TextEncoder().encode(stem).length>160)stem=Array.from(stem).slice(0,-1).join('');
 return stem.replace(/[ _]+$/g,'')||fallback;
}

function projectExportFileName(label,subject,extension,fallback){
 const stem=safeFileName(subject,'');
 return subject?'DevelopAid_'+label+(stem?'_'+stem:'')+'_'+new Date().toISOString().slice(0,10)+'.'+extension:fallback;
}

// Only the current snapshot and its opened cabinet record can name an export.
// The separate metadata leaves document titles and calculation inputs unchanged.
function projectSourceAddress(source,query,stored){
 if(!source)return '';
 const requested=[...new Set(cadastralNumbersIn(query))];
 const known=[...new Set([source.cadastral_numbers,source.recognized,source.territory?.cadastral_numbers,
  source.parcels?.map(p=>p.cadastral_number)].filter(Array.isArray).flat())];
 const bound=query?(String(source.query||'').trim()===query||
  (requested.length&&requested.length===known.length&&requested.every(n=>known.includes(n)))):stored;
 if(!bound)return '';
 return String(source.territory?.address||source.parcels?.find(p=>p.address)?.address||'').trim();
}

function currentExportName(){
 const name=String(openedProject?.name||inputs._manual_tep_import?.project_name||'').trim();
 if(name)return name;
 const address=String(inputs.project_address||inputs.address||'').trim();
 if(address)return address;
 const query=String(inputs._cadastral_query||inputs._mo_calc?.query||'').trim();
 if(query&&!cadastralNumbersIn(query).length&&/\p{L}/u.test(query))return query;
 return projectSourceAddress(inputs._cadastral_analysis,query,true)||projectSourceAddress(inputs._mo_calc,query,true)||
  projectSourceAddress(cadastralAnalysis,query,false)||projectSourceAddress(moResult,query,false);
}

async function downloadSettingsFile(id){
 let record;
 try{record=await projectsCall('/projects/open',{id})}
 catch(e){alert(String(e.message||e));return}
 const payload=record.payload||{};
 saveJsonFile(safeFileName(record.name)+' — настройки DevelopAid.json',
              settingsFileFrom(record.name,Object.assign({},payload,{tep:persistedTep(payload.tep,false)})));
}

// Текущий проект — тот, что открыт на экране, а не сохранённый. Сохранять
// ради выгрузки не заставляем: человек мог ничего не сохранять вовсе.
function downloadCurrentSettings(){
 const name=currentProjectName();
 saveJsonFile(projectExportFileName('настройки',currentExportName(),'json',safeFileName(name)+' — настройки DevelopAid.json'),
  settingsFileFrom(name,
   {inputs:inputs,tep:persistedTep(tep),phasing:phasing,scenario:scenarioSelect.value}));
}

// Настройки называют тот же текущий проект, что PDF и Excel; без имени и
// адреса сохраняют прежнюю метку по кадастровому номеру.
function currentProjectName(){
 return currentExportName()||projectCadastral()[0]||'Проект DevelopAid';
}

function importSettingsFile(){
 const input=document.getElementById('settingsFileInput');
 if(input){input.value='';input.click()}
}

// Чужой файл — данные, а не команда: проверяем, что это наш формат, и
// накладываем на умолчания, а не подменяем их. Иначе поле, добавленное после
// выгрузки, исчезнет — на этом уже обжигались с сохранённым состоянием.
async function applySettingsFile(input){
 const file=input&&input.files&&input.files[0];
 if(!file)return;
 let data;
 try{data=JSON.parse(await file.text())}
 catch(e){alert('Файл не читается как JSON: '+String(e.message||e));return}
 if(!data||(data.kind!==SETTINGS_FILE_KIND&&data.kind!==PARTIAL_TEP_SCHEMA.kind)){
  alert('Это не файл настроек DevelopAid. Нужен .json из кнопки «Скачать настройки текущего».');
  return;
 }
 if(!confirm('Загрузить настройки «'+String(data.name||'без имени')+'»?\n\n'
  +'Сохранён: '+String(data.saved_at||'').replace('T',' ').slice(0,16)
  +(data.app_version?' · версия '+data.app_version:'')+'\n\n'
  +'Текущие вводные на экране будут заменены.'))return;
 if(data.kind===PARTIAL_TEP_SCHEMA.kind){try{data=preparePartialTep(data)}catch(e){alert(String(e.message||e));return}}
 applyProjectSnapshot(data);
 closeProjects();
 if(partialTepMode()){lastResult=null;phaseBundle=null;blankResultSurfaces();partialTepNotice();openTab('tep');return}
 calculateAndOpen('report');
}

// Передача проекта другому человеку: не PDF, а набор параметров для работы
// (владелец, 20.08.2026). Ссылку открывает любой, кто её получил, и живёт она
// бессрочно — поэтому рядом всегда есть «отозвать»: у вечной открытой ссылки
// без выключателя нет способа передумать.
async function shareProject(id){
 let answer;
 try{answer=await projectsCall('/projects/share',{id})}
 catch(e){alert(String(e.message||e));return}
 const link=location.origin+'/?shared='+encodeURIComponent(answer.code);
 // Буфер обмена доступен не везде (нет https, отказ в правах, старый WebView) —
 // тогда ссылку показываем в поле, откуда её можно выделить руками. Молчаливое
 // «скопировано», когда не скопировалось, хуже отсутствия кнопки.
 let copied=false;
 try{await navigator.clipboard.writeText(link);copied=true}catch(e){}
 const message='Ссылка на проект «'+(answer.name||'')+'»:\n'+link+'\n\n'
  +(copied?'Скопирована в буфер обмена. ':'')
  +'Открыть её может любой, кому вы её пришлёте; получатель увидит снимок '
  +'расчёта и сможет сохранить его себе. Ваши дальнейшие правки в этот снимок '
  +'не попадут — обновите ссылку тем же «Поделиться».\n\n'
  +'Отозвать ссылку — «Поделиться» ещё раз и «Отозвать» в этом окне.';
 if(confirm(message+'\n\nОК — оставить ссылку, Отмена — отозвать её.'))return;
 try{await projectsCall('/projects/unshare',{id});alert('Ссылка отозвана.')}
 catch(e){alert(String(e.message||e))}
}

// Присланный проект: открывается по /?shared=<код>, входа не требует.
async function openSharedProject(code){
 let snapshot;
 try{snapshot=await projectsCall('/projects/shared',{id:code})}
 catch(e){alert('Проект по ссылке не открылся. '+String(e.message||e));return}
 const who=snapshot.author?('от '+snapshot.author):'без подписи автора';
 const when=String(snapshot.saved_at||'').replace('T',' ').slice(0,16);
 const s=snapshot.summary||{};
 const numbers=[s.revenue_mln?('выручка '+money(s.revenue_mln*1e6)):'',
                s.net_profit_mln?('прибыль '+money(s.net_profit_mln*1e6)):'',
                s.llcr?('LLCR '+mult(s.llcr)):''].filter(Boolean).join(' · ');
 if(!confirm('Проект «'+(snapshot.name||'без названия')+'» '+who+'\n'
   +(when?('посчитан '+when+'\n'):'')
   +(snapshot.cadastral&&snapshot.cadastral.length?('участок: '+snapshot.cadastral.join(', ')+'\n'):'')
   +(numbers?(numbers+'\n'):'')
   +'\nОткрыть его вводные у себя? Ваш текущий расчёт будет заменён.'))return;
 const data=snapshot.payload||{};
 // Как и своя загрузка: присланное накладывается на умолчания, а не подменяет
 // их — снимок мог быть сделан версией, где поля ещё не было.
 applyProjectSnapshot(data);
 // Ссылка из адреса убирается: перезагрузка страницы не должна второй раз
 // затирать работу, которую человек уже начал на присланных вводных.
 try{history.replaceState(null,'',location.pathname)}catch(e){}
 calculateAndOpen('report');
}

function checkSharedLink(){
 let code='';
 try{code=new URLSearchParams(location.search).get('shared')||''}catch(e){}
 if(code)openSharedProject(code);
}

async function deleteProject(id){
 if(!confirm('Удалить проект из хранилища?'))return;
 try{
  await projectsCall('/projects/delete',{id});
  // Удалённый проект открытым не остаётся: «Сохранить поверх» завело бы его
  // заново под тем же id, и удаление выглядело бы несработавшим.
  if(openedProject&&openedProject.id===String(id))openedProject=null;
  openProjects();
 }catch(e){alert(String(e.message||e))}
}

// Состояние страницы, которое НЕ принадлежит проекту, — и потому сбросу не
// подлежит: сессия и вход, анкета, номера запусков и таймеры. Номер запуска
// сбрасывать нельзя отдельно: на нём держится защита от опоздавшего ответа —
// обнулив его, мы пустили бы ответ на прошлый запрос в чистый проект.
// Справочник Подмосковья (цены округов, документ Кд) — тоже не проект: он
// приезжает с сервера один раз, и вычистить его значит ослепить расчёт МО.
//
// Список объявлен здесь, рядом со сбросом, а не в тесте: тест берёт его
// отсюда и требует, чтобы всякая ОСТАЛЬНАЯ переменная страницы сбросом
// обнулялась. Следующая переменная попадёт в проверку тем, что появилась, —
// а не тем, что о ней вспомнили. Список, ведомый памятью, уже подводил
// трижды: после «Сбросить» оставались то поля Подмосковья, то очередность,
// то посчитанный отчёт прошлого проекта, и человек видел одно — «не работает».
// LAND_MAP_VIEWS — ответ сервера, есть ли ключ Яндекс Карт для гибрида: не проект.
// landContourPending — число запросов контура ЕГРН в пути: его гасит каждый
// ответ, и сброс сбил бы счёт.
// accessUseFree — согласие на бесплатный участок на один запуск расчёта:
// снимается сразу после него и проекта не хранит.
// projectsCards — список сохранённого в хранилище, projectsSortRestored —
// отметка, что порядок списка уже прочитан из браузера: кабинет, не проект.
// demoBlockNames — названия разделов демо-ссылок с сервера для админки: не проект.
// landRentRedrawQueued, landRentNeedsRedraw — очередь одной перерисовки
// редактора аренды в микрозадаче: она гасится до следующего события, то есть
// раньше, чем человек нажмёт «Сбросить», и проекта не хранит.
const NON_PROJECT_STATE=['feedbackShown','feedbackCalcs','feedbackReportSeconds','feedbackReportTimer',
 'profileState','profileAskedOnResult','calcRequiresLogin','accessUseFree','calcRun','calcSettled','webLoginBusy',
 'projectsAdminKey','projectsStorageReady','projectsAcceptsKey','projectsAcceptsLogin',
 'projectsCards','projectsSortRestored',
 'telegramResultSent','telegramCalcOverrides','telegramOverridesReviewRequired','telegramEditSubmitting','telegramFinishing','telegramQualificationSession',
 'aiBusy','moAutoBusy','moRecalcTimer','sensitivityBusy','moDistrictPrices','moKdDocument',
 'landScreeningRun','tepRunSequence','krtSiteRun','krtSiteBusy','glavapuScenarioRun','moVriReliefRun','moTerritoryEpoch','moCalculateRun','strategyCompareRound','landContourPending',
 'CLASS_OVERRIDES','CLASS_OVERRIDES_NOTE','CLASS_OVERRIDES_FROM_SERVER',
 'CLASS_STATS_BY','CLASS_STATS_KEY','CLASS_STATS_ERROR','CLASS_DETAIL_OPEN',
 'PROJECT_KIND_WHERE','LAND_MAP_VIEWS','demoBlockNames','landRentRedrawQueued','landRentNeedsRedraw'];

function resetProjectState(){
 // Данные проекта, которые живут переменными страницы, а не полями формы.
 // Их не видно на экране до тех пор, пока они не всплывут: подпись «Кладовые
 // 3 200 м²» под строкой паркинга, жалоба на пропорции ТЭП, разговор Платона
 // о прошлом проекте, отчёт чувствительности чужой площадки.
 lastResult=null;
 // Сравнение стратегий и его подбор — прошлого проекта: номер запроса
 // растёт, и опоздавший ответ подбора в новый проект не ляжет.
 strategyCompareKey='';strategyCompareBlock=null;++strategyCompareRound;
 // Открытый проект — тоже данные проекта: после сброса «Сохранить поверх»
 // записало бы пустой расчёт в чужую запись.
 openedProject=null;
 aiHistory=[];aiProposals=[];aiIntake=null;aiCard=null;aiDocument=null;aiDocBaseline=null;aiIntakeApplied=[];aiQuestion=null;aiCadastralReady=false;
 territoryCleared=[];tepRatioComplaint='';phaseTepEditWarning='';socialPopulationNoteText='';
 Object.keys(tepRefillNote).forEach(key=>{delete tepRefillNote[key]});
 moLastQuery='';moAutoApartments=null;
 presetPreview=null;sensitivityOptions=null;sensitivityReport=null;sensitivityPicked=null;sensitivityFrameKind=null;
 // Ограничения прошлой площадки на карте новой — это чужие зоны под своим
 // контуром, и выглядят они так же убедительно, как свои.
 landScreeningLast=null;LAND_MAP=null;
}

// Посчитанное остаётся на экране, пока его не сотрут: renderResult при пустом
// результате выходит сразу и ничего не перерисовывает. Поэтому после сброса
// вкладка «Отчёт» показывала ТЭП, выручку и LLCR прошлого проекта — и это
// главное, что человек называл «сброс не работает».
//
// Стирается по строению, а не по списку имён: сгенерированное лежит в телах
// таблиц с id, в плитках и в оглавлении. Статичная разметка не трогается, и
// вставленное слоем перестройки — тоже: оно лежит выше, прямо в панели.
let resetRun=0;
// Каким обязан стать набор вводных после сброса. Объявлено один раз: проверка
// «что уцелело» сверяется с тем же выражением, которым сброс и присваивает.
// Пока их было два, проверка честно жаловалась на поля, которые сброс сам же
// и ставит.
// Каким обязано стать состояние после сброса. Объявлено один раз — и сбросом,
// и его самопроверкой: пока умолчаний было два, проверка жаловалась на поля,
// которые сброс сам же и ставит.
//
// Предпосылки аналитика возвращаются к умолчаниям, ДАННЫЕ УЧАСТКА обнуляются.
// Прежде сброс ставил и то и другое умолчанием, а умолчание ТЭП — это пример:
// 130 716,7 м² ГНС, 80 000 продаваемой, 1 361 квартира. На экране после
// «Сбросить» стояли те же числа, что до него, и читалось это ровно так —
// «ничего не сбросилось» (владелец, 29.08.2026, снимок экрана). Разделение то
// же, что при импорте участка: цена входа, площади объектов и соцнагрузка
// принадлежат площадке, а ставки, сроки и налоги — аналитику.
function resetInputsWanted(){
 const want=Object.assign(cloneValue(INPUT_DEFAULT),{
  project_class:'comfort', rate_scenario:'base',
  scenario_revenue_multiplier:1, scenario_cost_multiplier:1});
 TERRITORY_INPUT_KEYS.forEach(key=>{if(key in want)want[key]=SITE_ONLY_INPUTS.includes(key)?'':0});
 // Признак ВРИ — вид платы (`vriPaymentActive`): плата сброшена — снят и он.
 want.vri_required=vriPaymentActive(want);
 return want;
}
// ТЭП после сброса — нули, а не пример. Строки и подписи остаются: таблица без
// строк читается как поломка, а не как пустой проект.
function resetTepWanted(){
 const want=cloneValue(TEP_DEFAULT);
 Object.keys(want).forEach(row=>{
  ['gns','total_area','useful','saleable','transfer','units'].forEach(field=>{
   if(field in want[row])want[row][field]=0;
  });
 });
 return want;
}
function blankResultSurfaces(){
 ['report','finance','calendar','sensitivity'].forEach(id=>{
  const panel=document.getElementById(id);if(!panel)return;
  panel.querySelectorAll('table').forEach(table=>{
   const generated=table.querySelectorAll('tbody[id]');
   if(generated.length)generated.forEach(body=>{body.innerHTML=''});
   else if(table.id)table.innerHTML='';
  });
  panel.querySelectorAll('.kpis,.report-toc').forEach(node=>{node.innerHTML=''});
 });
 const meta=document.getElementById('pdfReportMeta');if(meta)meta.textContent='—';
 renderSiteMassing();
}

// Кнопка «Сбросить» начинает проект заново, а не чистит его по списку.
// Три захода подряд список чинили — и каждый раз оставалось что-то ещё:
// поля Подмосковья, очередность, применённый файл ГлавАПУ, посчитанный отчёт.
// Перезагрузка страницы не имеет списка вовсе, поэтому и обойти его нечем:
// хранилище чистится, адрес приводится к чистому, окно поднимается заново.
//
// Мини-приложение перезагружать нельзя: бот открывает его ссылкой с сессией в
// хеше, и поднявшаяся заново страница загрузит из этой сессии тот же проект —
// сброс отменил бы сам себя. Там остаётся сброс на месте, а он полный.
function resetProject(){
 const left=resetAll();
 // Уцелевшее называется вслух. «Не всё обнуляется» — спор, который нельзя
 // выиграть памятью: обе стороны правы про разные поля. Молчание здесь и есть
 // причина спора.
 if(left&&left.length){
  try{alert('Сброс оставил: '+left.slice(0,12).join(', ')
    +(left.length>12?' и ещё '+(left.length-12):'')
    +'.\nЭто ошибка — пришлите этот список.')}catch(e){}
 }
 if(isTelegramWebApp())return left;
 try{localStorage.removeItem('plato_v04')}catch(e){}
 // Груз из торгов и КРТ ждёт в sessionStorage и применяется при загрузке:
 // не сняв его, мы перезагрузились бы в ту же площадку.
 try{sessionStorage.removeItem('developaid.auction.pending.v1')}catch(e){}
 try{location.replace(location.pathname)}catch(e){location.reload()}
}

function resetTepControls(){
 // Сброс чистил данные и не перерисовывал экран. renderTep() не трогает ни
 // панель участка, ни очередность: площадь 22,423 га и посадка 18 000 после
 // «Сбросить» оставались на месте, а любое касание поля возвращало их в
 // расчёт через onchange. Очередность при этом показывала прежние очереди
 // при уже сброшенном phasing — экран и состояние расходились молча.
 //
 // Правило: сброс обязан перерисовать всё, что он обнулил. Список того, что
 // рисуется не из inputs, проверяется тестом по самой странице, а не памятью.
 resetMoParams();
 // Московская дата принадлежит вводным нового проекта, а не старой
 // разметке. При полном сбросе inputs уже заменены, старый запрос отменён
 // forgetTerritoryState(); здесь перерисуем дату, статус и раскрытие.
 syncMoscowVriApplicationDate();
 if(typeof renderSitePanel==='function')renderSitePanel();
 // Загрузка контура КРТ вручную — вписанный каталог и выбранный файл прошлого проекта.
 ['siteKrtCatalog','siteKrtPhoto'].forEach(id=>{const el=document.getElementById(id);if(el)el.value=''});
 if(typeof renderPhasing==='function')renderPhasing();
 if(typeof renderPhaseFinancing==='function')renderPhaseFinancing();
 // Выбранный пресет и имя файла настроек — тоже след прошлого проекта:
 // «Сбросить» с оставшимся «Румянцево» в списке читается как «не сработало».
 const presetSelect=document.getElementById('projectPresetSelect');
 if(presetSelect)presetSelect.selectedIndex=0;
 const settingsFile=document.getElementById('settingsFileInput');
 if(settingsFile)settingsFile.value='';
}
function resetMoParams(){
 // Поля Подмосковья живут в разметке, а не в inputs, и сброс их не видел:
 // после «Сбросить» плотность оставалась прежней — 18 000 у чужого участка,
 // — а подпись рядом продолжала обещать умолчание. Значение по умолчанию у
 // каждого поля объявлено один раз, атрибутом value, и восстанавливается
 // оттуда же: вторая копия умолчаний в коде разошлась бы с разметкой.
 const box=document.getElementById('moParamsBox');if(!box)return;
 box.querySelectorAll('input').forEach(el=>{
  if(el.type==='checkbox'){el.checked=el.defaultChecked;return}
  el.value=el.getAttribute('value')||'';
 });
 box.querySelectorAll('select').forEach(el=>{el.selectedIndex=0});
 if(typeof toggleMoPrice==='function')toggleMoPrice();
 if(typeof toggleMoKd==='function')toggleMoKd();
 box.open=false;
}
function resetAll(){
 siteHeightForget();
 siteSunlightForget();
 localStorage.removeItem('plato_v04');
 resetSalesPeriodCharts();
 // Открытая подсказка «i» говорит о числе прошлого проекта — закрыть.
 hideKpiTip();
 inputs=resetInputsWanted();
 tep=resetTepWanted();
 phasing=makeDefaultPhasing(1);phaseBundle=null;reportView='all';
 // Противоречия прошлого проекта не должны глушить раскрытие блока в новом.
 siteParkingConflictSeen='';
 // Подсказка «галочка ВРИ без платы» относится к прошлому проекту.
 vriFeeAskedWithoutSum=false;vriFeeClearedMln=0;
 // Ожидание плана расстановки — ожидание прошлого проекта: его ответ
 // пересчитал бы новый.
 siteMassingPlanStop();
 // Открытое окно подтверждения «Сформировать ТЭП по новым параметрам» — действие
 // над прошлым проектом: по «Сформировать» оно легло бы в новый.
 closeTepConfirm();
 // Территория забывается тем же способом, что при подмене проекта: прежде
 // glavapuImport переживал сброс, и «чистый» проект применял ТЭП удалённого
 // участка.
 forgetTerritoryState();
 rates=[];
 resetMoVriRelief();
 scenarioSelect.value='base';
 renderInputs();renderTep();renderStoredGlavapu();renderScenarioNote();syncProjectClassSelector();syncProjectKindSelector();
 resetTepControls();
 resetProjectState();
 blankResultSurfaces();
 syncRateControlsFromInputs();generateRateCurve();renderRates();
 // Перерисовка полей выше поднимает onchange, а он зовёт calculate(). Расчёт
 // асинхронный: он возвращается уже ПОСЛЕ того, как сброс обнулил lastResult,
 // и заполняет отчёт заново. На сайте это скрыто перезагрузкой, в
 // мини-приложении её нет — и «Сбросить» оставлял на экране посчитанный отчёт.
 // Номер прогона отсекает опоздавший ответ тем же способом, что и везде.
 resetRun=(resetRun||0)+1;
 const stamp=resetRun;
 // Обновление ставки относится к этому пустому проекту. Сам сброс не
 // запускает расчёт; запуск из Telegram дождётся этой же ставки до своего
 // расчёта. Поздний ответ не меняет уже отредактированный или новый проект.
 resetAll.rateRefresh=refreshCurrentKeyRate(false,{inputs,reset:stamp,calculation:calcRun});
 // Отложенная очистка принадлежит сбросу, а не уже запущенному после него
 // расчёту: даже подтверждённая доставка теряет свой результат при позднем таймере.
 const calculation=calcRun;
 setTimeout(()=>{if(stamp!==resetRun||calculation!==calcRun)return;lastResult=null;blankResultSurfaces()},0);
 return resetLeftovers();
}

// Сброс, который проверяет сам себя. «Не всё обнуляется» — спор, который
// нельзя выиграть памятью: обе стороны правы про разные поля. Поэтому после
// сброса состояние сверяется с умолчаниями, и уцелевшее НАЗЫВАЕТСЯ. Пусто —
// значит пусто, а не «кажется, сработало».
function resetLeftovers(){
 const left=[];
 const same=(a,b)=>JSON.stringify(a)===JSON.stringify(b);
 const want=resetInputsWanted();
 Object.keys(want).forEach(key=>{
  if(!same(inputs[key],want[key]))left.push('вводная «'+key+'»');
 });
 Object.keys(inputs).forEach(key=>{
  if(!(key in want))left.push('лишняя вводная «'+key+'»');
 });
 const wantTep=resetTepWanted();
 Object.keys(wantTep).forEach(row=>{
  const was=wantTep[row]||{},now=tep[row]||{};
  Object.keys(was).forEach(field=>{
   if(!same(now[field],was[field]))left.push('ТЭП «'+row+'.'+field+'»');
  });
 });
 return left;
}

// Кабинет показывается до всего остального. Прежде его открывал initProjects()
// в самом конце файла, и любой сбой выше оставлял кнопку скрытой навсегда:
// хранилище работало, а войти в него было нечем.
try{
 var projectsEarly=document.getElementById('projectsButton');
 if(projectsEarly)projectsEarly.style.display='';
}catch(e){}

loadLocal();
initProjects();
// Присланный проект открывается сразу: человек пришёл по ссылке, а не за своей
// вкладкой. Проверка идёт после loadLocal — сначала восстанавливается своё
// состояние, потом спрашивается, заменить ли его присланным.
checkSharedLink();
// Кто зашёл, спрашивается один раз: у вошедшего без анкеты открывается
// Анкету на загрузке только читаем: всплывать на каждой перезагрузке — это не
// «спросить один раз», а спрашивать без конца. Показывается она после входа и
// на выходе к результату.
loadProfile(false);
fillProjectPresets();
{
 const sc=SCENARIOS[scenarioSelect.value]||SCENARIOS.base;
 // Old saved projects did not have the new transparent scenario multipliers.
 // Treat their current inputs as the BASE model and only apply the selected +/-10% overlay.
 if(inputs.scenario_revenue_multiplier==null)inputs.scenario_revenue_multiplier=Number(sc.scenario_revenue_multiplier||1);
 if(inputs.scenario_cost_multiplier==null)inputs.scenario_cost_multiplier=Number(sc.scenario_cost_multiplier||1);
}

// --- Тарифы, мои участки и подписка (решение владельца 21.10.2026) ---------
// Цены, сроки, НДС и реквизиты программы приходят с сервера (`/access/me`):
// у них один источник, и страница их не повторяет.
function accessRub(value){return Number(value||0).toLocaleString('ru-RU')+' ₽'}
function accessDate(ts){
 if(!ts)return '';
 try{return new Date(Number(ts)*1000).toLocaleDateString('ru-RU')}catch(e){return ''}
}
async function loadAccessMe(){
 const response=await fetch('/access/me',{method:'POST',headers:{'Content-Type':'application/json'},
  body:JSON.stringify({session:activeSession()})});
 const data=await response.json();
 if(!response.ok)throw new Error(serverDetail(data)||'Не удалось узнать условия доступа');
 return data;
}
function tariffsHtml(data){
 const terms=data.terms||{},plotOffer=data.plot_offer||{},subOffer=data.subscription_offer||{};
 const vat=plotOffer.vat_note?' ('+escapeHtml(plotOffer.vat_note)+')':'';
 let html='<div class="cab-title">Тарифы и доступ</div>'+
  '<p>После входа '+(terms.free_plots===1?'один участок':(terms.free_plots+' участка'))+
  ' можно посчитать бесплатно. Участок — это один кадастровый номер или набор номеров, который вы считаете вместе.</p>'+
  '<ul>'+
  '<li><b>Один участок — '+accessRub(terms.plot_price_rub)+'</b>'+vat+': доступ на '+terms.plot_days+
  ' дней, пересчитывать можно сколько угодно, PDF-отчёт и Excel-модель входят в цену.</li>'+
  '<li><b>Несколько участков вперёд</b>: каждый по '+accessRub(terms.plot_price_rub)+vat+', до '+Number(data.package_max_plots||10)+' за один раз. '+
  'Текущий участок откроется сразу, остальные останутся в запасе и откроются при первом расчёте нового участка — '+terms.plot_days+' дней с этого момента.</li>'+
  '<li><b>Подписка — '+accessRub(terms.subscription_price_rub)+' в месяц</b>'+(subOffer.vat_note?' ('+escapeHtml(subOffer.vat_note)+')':'')+
  ': любые участки без ограничений.</li></ul>';
 if(!data.signed_in){
  return html+'<p class="muted">Чтобы посчитать участок, войдите через Telegram — это кнопка вверху страницы.</p>';
 }
 // Демо-доступ проверяющих: тот же кабинет, но оплата без настоящих денег —
 // тестовый магазин ЮKassa или пояснение, где откроется форма.
 if(data.demo){
  html+='<p class="cab-demo">'+
   '<b>Это демо-доступ.</b> '+(data.demo_payments==='test'
    ?'Оплата идёт через тестовый магазин ЮKassa — деньги не списываются.'
    :'Кнопки оплаты показывают, где откроется платёжная форма ЮKassa; деньги не списываются.')+
   ((data.demo_sections||[]).length
    ?' Ссылка открывает разделы: '+data.demo_sections.map(x=>'<a href="'+escapeHtml(x.path)+'">'+escapeHtml(x.name)+'</a>'+
      (x.read_only?' (только просмотр)':'')).join(', ')+'.'
    :'')+'</p>';
 }
 const status=data.status||{};
 const active=(status.plots||[]).filter(p=>p.active);
 html+='<div class="cab-sub">Мой доступ</div>';
 if(status.subscription_active){
  html+='<p>Подписка действует до '+accessDate(status.subscription_until)+'.</p>';
 }
 html+='<p>Бесплатных участков осталось: '+Number(status.free_left||0)+' из '+Number(status.free_plots||0)+'.</p>';
 // Запас — участки, оплаченные вперёд и ещё не привязанные: число идёт с
 // сервера (`access_status`), страница его не считает.
 html+='<p id="accessReserve">В запасе участков: '+Number(status.reserve||0)+'.'+
  (Number(status.reserve||0)>0?' Участок из запаса откроется сам при первом расчёте нового участка.':'')+'</p>';
 if(active.length){
  html+='<ul id="accessPlots">'+active.map(p=>'<li>'+escapeHtml(p.label||'участок')+
   ' — доступ до '+accessDate(p.until)+(p.source==='free'?' (бесплатный)':(p.source==='reserve'?' (из запаса)':''))+'</li>').join('')+'</ul>';
 }else if(!status.subscription_active){
  html+='<p class="cab-muted">Открытых участков пока нет.</p>';
 }
 if(data.payments_available||data.demo){
  html+='<fieldset class="cab-pay-options"><legend>Что оплатить</legend>'+
   '<label class="cab-pay-option"><input id="payKindPlot" name="payKind" type="radio" value="plot" checked onchange="payCountChanged()"><span><b>Участки — '+accessRub(terms.plot_price_rub)+' за каждый</b><small>Доступ на '+demoDaysWord(Number(terms.plot_days||30))+' к каждому участку.</small></span></label>'+
   '<label class="cab-pay-option"><input id="payKindSubscription" name="payKind" type="radio" value="subscription" onchange="payCountChanged()"><span><b>Подписка на месяц — '+accessRub(terms.subscription_price_rub)+'</b><small>Любые участки без ограничений, доступ на '+demoDaysWord(Number(terms.subscription_days||30))+'. Продлевается повторной оплатой.</small></span></label></fieldset>'+
   '<div class="cab-row cab-pay">'+
   '<input id="payEmail" type="email" placeholder="Почта для чека">'+
   '<div id="payCountRow" class="cab-pay-count"><label for="payCount">Сколько участков</label>'+
   '<input id="payCount" class="cab-short" type="number" min="1" max="'+Number(data.package_max_plots||10)+'" value="1" oninput="payCountChanged()" onchange="payCountChanged()"></div>'+
   '<button class="btn dark" id="payButton" onclick="payForAccess(payPurchaseKind())">Оплатить текущий участок</button></div>'+
   '<div id="payTotal" data-unit="'+Number(terms.plot_price_rub||0)+'" data-vat="'+escapeHtml(plotOffer.vat_note||'')+'" data-subscription="'+Number(terms.subscription_price_rub||0)+'" data-subscription-vat="'+escapeHtml(subOffer.vat_note||'')+'" data-subscription-days="'+Number(terms.subscription_days||30)+'" class="cab-status" role="status" aria-live="polite"></div>'+
   '<div id="payStatus" class="cab-status"></div>'+
   '<p class="cab-note">Оплачивая, вы принимаете <a href="/offer" target="_blank" rel="noopener">лицензионный договор</a>'+
   ' и <a href="/refund" target="_blank" rel="noopener">условия возврата</a>. Чек придёт на указанную почту.</p>';
 }else{
  html+='<p class="cab-muted">Оплата на сайте пока не подключена. Чтобы получить доступ к участку, напишите нам в бот — администратор откроет его.</p>';
 }
 if(data.registration)html+='<p class="cab-note">'+escapeHtml(data.registration)+'.</p>';
 return html;
}
async function renderTariffsBox(){
 const box=document.getElementById('tariffsBox');
 if(!box)return;
 box.style.display='';
 box.innerHTML='<div class="muted">Загружаю условия доступа…</div>';
 let data;
 try{data=await loadAccessMe()}
 catch(e){box.innerHTML='<div class="import-error">'+escapeHtml(String(e.message||e))+'</div>';return}
 box.innerHTML=tariffsHtml(data);
 payCountChanged();
 const admin=document.getElementById('accessAdminBox'),isAdmin=!!(data.is_admin||projectsAdminKey);
 const adminTab=document.getElementById('cabTabAdmin');
 if(adminTab)adminTab.style.display=isAdmin?'':'none';
 if(!isAdmin&&adminTab&&adminTab.classList.contains('active'))cabinetTab('projects');
 if(admin){admin.style.display=isAdmin?'':'none';if(isAdmin){renderAccessAdmin();renderDemoInvites()}}
}
async function openTariffs(){
 cabinetTab('tariffs');
 await openProjects();
 const box=document.getElementById('tariffsBox');
 if(box&&box.scrollIntoView)box.scrollIntoView({block:'start'});
}
function plotsWord(count){
 count=Math.abs(Number(count)||0);
 if(count%10===1&&count%100!==11)return 'участок';
 if(count%10>=2&&count%10<=4&&(count%100<12||count%100>14))return 'участка';
 return 'участков';
}
function payCount(){
 const field=document.getElementById('payCount');
 if(!field)return 1;
 const max=Number(field.max||10)||10;
 const count=Math.floor(Number(field.value)||1);
 return Math.min(max,Math.max(1,count));
}
function payPurchaseKind(){
 return document.querySelector('input[name="payKind"]:checked')?.value==='subscription'?'subscription':'plot';
}
// Строка «К оплате»: сумма пакета — число участков, умноженное на цену
// участка; сам платёж и чек считает сервер (`payment_offer_item`).
function payCountChanged(){
 const total=document.getElementById('payTotal'),button=document.getElementById('payButton');
 if(!total)return;
 const subscription=payPurchaseKind()==='subscription',countRow=document.getElementById('payCountRow'),field=document.getElementById('payCount');
 if(countRow)countRow.hidden=subscription;
 if(field)field.disabled=subscription;
 if(subscription){
  const vat=total.dataset.subscriptionVat?' ('+total.dataset.subscriptionVat+')':'';
  total.textContent='К оплате: '+accessRub(total.dataset.subscription)+' за подписку на месяц'+vat+'. Любые участки без ограничений, доступ на '+demoDaysWord(Number(total.dataset.subscriptionDays))+'. Продлевается повторной оплатой.';
  if(button)button.textContent='Оформить подписку на месяц';
  return;
 }
 const count=payCount(),unit=Number(total.dataset.unit||0),vat=total.dataset.vat?' ('+total.dataset.vat+')':'';
 if(count>1){
  total.textContent='К оплате: '+accessRub(unit*count)+' за '+count+' '+plotsWord(count)+vat+'. Текущий участок откроется сразу, '+
   (count-1)+' '+plotsWord(count-1)+' останется в запасе; если текущего участка нет, весь пакет ляжет в запас.';
  if(button)button.textContent='Оплатить '+count+' '+plotsWord(count);
 }else{
  total.textContent='К оплате: '+accessRub(unit)+' за один участок'+vat+'.';
  if(button)button.textContent='Оплатить текущий участок';
 }
}
// `where` — откуда оплата: '' — кабинет, 'calc' — плашка доступа над
// расчётом (у неё свои поля почты и состояния, и пакета там нет).
async function payForAccess(kind,where){
 const prefix=where?where+'Pay':'pay';
 const status=document.getElementById(prefix+'Status');
 const email=String((document.getElementById(prefix+'Email')||{}).value||'').trim();
 const count=kind==='subscription'||where?1:payCount();
 if(status)status.textContent='Готовлю оплату…';
 try{
  const response=await fetch('/payments/create',{method:'POST',headers:{'Content-Type':'application/json'},
   body:JSON.stringify({session:activeSession(),kind,inputs,email,count})});
  const data=await response.json();
  if(!response.ok)throw new Error(serverDetail(data)||'Оплату начать не удалось');
  if(data.preview){if(status)status.textContent=data.message;return}
  if(status&&data.price_rub)status.textContent='Переходим к оплате '+accessRub(data.price_rub)+(count>1?' за '+count+' '+plotsWord(count):'')+'…';
  try{localStorage.setItem('developaid_pending_payment',data.payment_id)}catch(e){}
  // Введённое — в браузер до ухода на оплату: вернувшись, человек видит свой
  // проект, и расчёт запускается сам.
  try{persistLocalSilently()}catch(e){}
  location.href=data.confirmation_url;
 }catch(e){if(status)status.innerHTML='<span class="import-error">'+escapeHtml(String(e.message||e))+'</span>'}
}
// Администрирование: люди, оплаты и ручная выдача доступа. Решает сервер
// (`/access/admin/*`): страница только показывает то, что он разрешил.
async function accessAdminCall(path,body){
 let response,data;
 try{response=await fetch(path,{method:'POST',headers:{'Content-Type':'application/json'},
  body:JSON.stringify(Object.assign({session:activeSession(),key:projectsAdminKey},body||{}))})}
 catch(e){throw new Error('Не удалось связаться с сервером. Проверьте подключение и повторите запрос.')}
 try{data=await response.json()}
 catch(e){throw new Error(response.ok?'Сервер вернул непонятный ответ. Повторите запрос.':
  'Сервер не смог выполнить запрос. Повторите позже. (HTTP '+response.status+')')}
 if(!data||typeof data!=='object'||Array.isArray(data))throw new Error('Сервер вернул непонятный ответ. Повторите запрос.');
 if(!response.ok)throw new Error(serverDetail(data)||'Сервер не смог выполнить запрос. (HTTP '+response.status+')');
 return data;
}
async function renderAccessAdmin(){
 const box=document.getElementById('accessAdminList'),reports=document.getElementById('reportsAdminList'),
  recipients=document.getElementById('grantChat');
 if(!box||!reports)return;
 box.textContent='Загружаю…';
 reports.innerHTML='<p role="status">Загружаем аккаунты…</p>';
 if(recipients)recipients.disabled=true;
 let data;
 try{data=await accessAdminCall('/access/admin/overview')}
 catch(e){
  reports.innerHTML='<p class="import-error" role="status">Не удалось загрузить аккаунты. '+escapeHtml(String(e.message||e))+'</p>'+
   '<button class="btn" type="button">Повторить загрузку</button>';
  reports.querySelector('button').addEventListener('click',renderAccessAdmin);
  box.textContent='Текущие доступы не загружены.';
  if(recipients)recipients.innerHTML='<option value="">Не удалось загрузить аккаунты</option>';
  return;
 }
 fillGrantRecipients(data.people||[]);
 if(recipients)recipients.disabled=false;
 const accounts=(data.people||[]).filter(p=>Number.isSafeInteger(Number(p.chat))&&Number(p.chat)>0);
 reports.innerHTML=accounts.length?'<ul class="reports-access-list">'+accounts.map(p=>
  '<li class="reports-access-person" data-reports-person="'+escapeHtml(String(p.chat))+'">'+
  '<div class="reports-access-name"><strong>'+escapeHtml(p.name||'Без имени')+'</strong><small>ID '+escapeHtml(String(p.chat))+
  (p.company?' · '+escapeHtml(p.company):'')+'</small></div>'+
  '<label class="reports-access-toggle"><input type="checkbox" class="access-reports-checkbox" data-reports-chat="'+escapeHtml(String(p.chat))+'" '+
  'data-reports-allowed="'+(p.reports_access&&p.reports_access.allowed===true?'true':'false')+'" '+
  'aria-label="'+escapeHtml('Просмотр отчётов: '+(p.name||'Без имени')+', ID '+String(p.chat))+'" '+
  (p.reports_access&&p.reports_access.allowed===true?'checked ':'')+'><span>Просмотр отчётов</span></label>'+
  '<span class="access-reports-status" role="status" aria-live="polite"></span></li>').join('')+'</ul>':
  '<p class="cab-muted">Личных аккаунтов пока нет. Попросите человека сначала войти через Telegram.</p>';
 const people=(data.people||[]).map(p=>'<tr><td>'+escapeHtml(p.name||'—')+'<br><small>ID '+p.chat+
  (p.company?' · '+escapeHtml(p.company):'')+'</small></td><td>'+(p.free_used?'использован':'не использован')+
  '</td><td>'+((p.active_plots||[]).map(g=>escapeHtml(g.label)+' до '+accessDate(g.until)).join('<br>')||'—')+
  (Number(p.reserve||0)?'<br><small>в запасе: '+Number(p.reserve)+'</small>':'')+
  '</td><td>'+(p.subscription_until&&p.subscription_until*1000>Date.now()?'до '+accessDate(p.subscription_until):'—')+'</td></tr>').join('');
 const payments=(data.payments||[]).map(r=>'<tr><td>'+accessDate(r.at)+'</td><td>ID '+r.chat+'</td><td>'+
  escapeHtml(r.label||'')+'</td><td>'+escapeHtml(r.note||'')+'</td></tr>').join('');
 box.innerHTML='<div class="scroll"><table><thead><tr><th>Пользователь</th><th>Бесплатный участок</th><th>Открытые участки</th><th>Подписка</th></tr></thead><tbody>'+
  (people||'<tr><td colspan="4">Пока никого.</td></tr>')+'</tbody></table></div>'+
  '<div class="cab-sub">Оплаты</div><div class="scroll"><table><thead><tr><th>Дата</th><th>Кто</th><th>Что</th><th>Платёж</th></tr></thead><tbody>'+
  (payments||'<tr><td colspan="4">Оплат пока не было.</td></tr>')+'</tbody></table></div>';
 reports.querySelectorAll('.access-reports-checkbox').forEach(input=>{
  let allowed=input.dataset.reportsAllowed==='true';
  const chat=Number(input.dataset.reportsChat),status=input.closest('.reports-access-person').querySelector('.access-reports-status');
  if(!Number.isSafeInteger(chat)||chat<=0){input.disabled=true;status.textContent='Не удалось подтвердить ID аккаунта.';return}
  input.addEventListener('change',async()=>{
   const requested=input.checked;
   input.disabled=true;status.textContent='Сохраняем доступ…';
   try{
    const result=await accessAdminCall('/access/admin/reports',{chat,allowed:requested});
    if(!result.reports_access||typeof result.reports_access.allowed!=='boolean')throw new Error('Сервер не подтвердил доступ к отчётам.');
    allowed=result.reports_access.allowed;input.checked=allowed;input.dataset.reportsAllowed=String(allowed);
    status.textContent=allowed?'Доступ к отчётам выдан.':'Доступ к отчётам закрыт.';
   }catch(e){input.checked=allowed;status.textContent='Не удалось изменить доступ: '+String(e.message||e)}
   finally{input.disabled=false}
  });
 });
}
// Демо-доступ по ссылке (клиенту, партнёру, ЮKassa): ссылка-приглашение со
// сроком 1, 5 или 30 дней и разделами, которые она открывает; отзыв.
// Названия разделов — с сервера (`DEMO_BLOCKS`), второго списка страница не держит.
let demoBlockNames={};
function demoBlockBoxes(){return Array.from(document.querySelectorAll('#demoInviteBlocks .demo-block'))}
function demoBlocksAll(on){demoBlockBoxes().forEach(box=>{box.checked=!!on})}
function demoBlocksSync(){
 const all=document.getElementById('demoBlockAll'),boxes=demoBlockBoxes();
 if(all)all.checked=boxes.length>0&&boxes.every(box=>box.checked);
}
function demoDaysWord(n){const t=n%100,o=n%10;return n+' '+(t>10&&t<20?'дней':o===1?'день':o>=2&&o<=4?'дня':'дней')}
// Галочки разделов и кнопки срока рисуются по ответу сервера (`DEMO_BLOCKS`,
// `DEMO_DAYS`): срок, которого сервер не примет, кнопкой не появится.
function demoBlocksDraw(names,days){
 const line=document.getElementById('demoInviteBlocks'),buttons=document.getElementById('demoInviteDays');
 if(names&&line&&!demoBlockBoxes().length){
  demoBlockNames=names;
  line.insertAdjacentHTML('beforeend',Object.keys(names).map(b=>'<label><input type="checkbox" class="demo-block" value="'+
   escapeHtml(b)+'" onchange="demoBlocksSync()"> '+escapeHtml(names[b])+'</label>').join(''));
 }
 if(Array.isArray(days)&&buttons&&!buttons.children.length){
  buttons.innerHTML=days.map(d=>'<button class="btn dark demo-days" onclick="accessDemoCreate('+Number(d)+')">'+demoDaysWord(Number(d))+'</button>').join('');
 }
}
function demoBlocksText(blocks){
 const list=(blocks||[]).map(b=>demoBlockNames[b]||b),all=Object.keys(demoBlockNames);
 return all.length&&list.length===all.length?'Полный доступ':list.join(', ');
}
async function renderDemoInvites(){
 const box=document.getElementById('demoInviteList');
 if(!box)return;
 let data;
 try{data=await accessAdminCall('/access/admin/demo/list')}
 catch(e){box.innerHTML='<span class="import-error">'+escapeHtml(String(e.message||e))+'</span>';return}
 demoBlocksDraw(data.blocks,data.days);
 const projects=document.getElementById('demoInviteProject');
 if(projects){const previous=projects.value;projects.innerHTML='<option value="">Выберите проект</option>'+(data.monitor_projects||[]).map(p=>'<option value="'+escapeHtml(p)+'">'+escapeHtml(p)+'</option>').join('');projects.value=previous}
 // Адрес показан один раз и копируется кнопкой: на телефоне длинная ссылка
 // обрезается, и выделять её пальцем неудобно.
 const rows=(data.invites||[]).map(r=>'<tr><td><span class="demo-link">'+escapeHtml(location.origin+r.path)+'</span>'+
  (r.note?'<br><small>'+escapeHtml(r.note)+'</small>':'')+
  '<br><small class="demo-blocks">Разделы: '+escapeHtml(demoBlocksText(r.blocks))+'</small>'+
  (r.monitor_project?'<br><small>Проект: '+escapeHtml(r.monitor_project)+'</small>':(r.blocks||[]).some(b=>b==='monitor'||b==='report')?'<br><small>Проект не выбран: создайте новую ссылку.</small>':'')+'</td><td>до '+accessDate(r.expires)+'</td><td>'+
  (r.active?'действует':(r.revoked_at?'отозвана '+accessDate(r.revoked_at):'срок истёк'))+', входов: '+Number(r.claims||0)+
  (r.last_claim?'<br><small>последний вход '+accessDate(r.last_claim)+'</small>':'')+'</td><td class="cab-nowrap">'+
  (r.active?'<button class="btn" data-link="'+escapeHtml(location.origin+r.path)+'" onclick="accessDemoCopy(this)">Скопировать</button> '+
  '<button class="btn" data-code="'+escapeHtml(r.code)+'" onclick="accessDemoRevoke(this.dataset.code)">Отозвать</button>':'')+
  '</td></tr>').join('');
 box.innerHTML=rows?'<div class="scroll"><table><tbody>'+rows+'</tbody></table></div>':'<div class="cab-muted">Ссылок ещё не выдавали.</div>';
}
async function accessDemoCreate(days){
 const status=document.getElementById('demoInviteStatus');
 const note=String((document.getElementById('demoInviteNote')||{}).value||'');
 const blocks=demoBlockBoxes().filter(box=>box.checked).map(box=>box.value);
 const monitor_project=String((document.getElementById('demoInviteProject')||{}).value||'');
 if(!blocks.length){
  if(status)status.innerHTML='<span class="import-error">Отметьте разделы, которые откроет ссылка, или «Полный доступ».</span>';
  return;
 }
 if(blocks.some(b=>b==='monitor'||b==='report')&&!monitor_project){
  if(status)status.innerHTML='<span class="import-error">Выберите проект для Монитора и сводки.</span>';
  return;
 }
 try{
  const data=await accessAdminCall('/access/admin/demo/create',{days,note,blocks,monitor_project});
  if(status)status.textContent='Ссылка создана: '+demoBlocksText(data.blocks)+', действует до '+accessDate(data.expires)+'. Она в списке ниже — нажмите «Скопировать».';
  renderDemoInvites();
 }catch(e){if(status)status.innerHTML='<span class="import-error">'+escapeHtml(String(e.message||e))+'</span>'}
}
async function accessDemoCopy(button){
 const link=String(button.dataset.link||'');
 const done=()=>{const was=button.textContent;button.textContent='Скопировано';setTimeout(()=>{button.textContent=was},1500)};
 try{await navigator.clipboard.writeText(link);done();return}catch(e){}
 // Старый браузер или страница без разрешения на буфер: выделяем адрес,
 // чтобы его можно было скопировать штатной командой.
 const span=button.closest('tr')&&button.closest('tr').querySelector('.demo-link');
 if(span&&window.getSelection){const range=document.createRange();range.selectNodeContents(span);const sel=window.getSelection();sel.removeAllRanges();sel.addRange(range);
  try{if(document.execCommand('copy')){done();return}}catch(e){}}
 button.textContent='Выделите адрес и скопируйте';
}
async function accessDemoRevoke(code){
 if(!confirm('Отозвать демо-ссылку? Вход по ней перестанет работать сразу.'))return;
 try{await accessAdminCall('/access/admin/demo/revoke',{code});renderDemoInvites()}
 catch(e){alert(String(e.message||e))}
}
// Кому выдать — выбором из тех, кого мы знаем, а не голым номером: опечатка
// в номере открывала доступ несуществующему человеку.
function fillGrantRecipients(people){
 const select=document.getElementById('grantChat');
 if(!select)return;
 const keep=select.value;
 select.innerHTML='<option value="">— выберите пользователя —</option>'+people.filter(p=>Number(p.chat)>0&&Number(p.chat)<1e15).map(p=>
  '<option value="'+Number(p.chat)+'">'+escapeHtml((p.name||'Без имени')+(p.company?', '+p.company:'')+' — ID '+p.chat)+'</option>').join('');
 if(keep)select.value=keep;
}
function grantKindChanged(){
 const row=document.getElementById('grantCadastralRow'),countRow=document.getElementById('grantCountRow'),
  daysRow=document.getElementById('grantDaysRow');
 const kind=(document.getElementById('grantKind')||{}).value;
 if(row)row.style.display=kind==='plot'?'':'none';
 if(countRow)countRow.style.display=kind==='reserve'?'':'none';
 if(daysRow)daysRow.style.display=kind==='reserve'?'none':'';
}
async function accessAdminGrant(){
 const status=document.getElementById('accessAdminStatus');
 const chat=Number((document.getElementById('grantChat')||{}).value||0);
 const kind=(document.getElementById('grantKind')||{}).value||'plot';
 const cadastral=String((document.getElementById('grantCadastral')||{}).value||'').split(/[\s,;]+/).filter(Boolean);
 const days=Number((document.getElementById('grantDays')||{}).value||0);
 const count=Number((document.getElementById('grantCount')||{}).value||0);
 const note=String((document.getElementById('grantNote')||{}).value||'');
 try{
  if(!chat){if(status)status.textContent='Выберите, кому выдать доступ.';return}
  const data=await accessAdminCall('/access/admin/grant',{chat,kind,cadastral:kind==='plot'?cadastral:[],days,count,note});
  if(status)status.textContent='Выдано: '+(data.what||'доступ')+' — '+(data.who||('ID '+chat))+
   (data.until?', до '+accessDate(data.until):', срок каждого участка пойдёт с его первого расчёта')+'.'+
   // Весть человеку в Telegram: дошла — так и сказано, нет — причина, чтобы
   // выдавший написал ему сам.
   // В очереди — не «не отправлено»: ядро само до Telegram не достаёт, и весть
   // отправит бот; писать человеку самому не нужно.
   (data.notice?(data.notice.sent?' Сообщение в Telegram отправлено.':
    data.notice.queued?' Сообщение в Telegram пока не отправлено: '+(data.notice.reason||'')+'.':
    ' Сообщение в Telegram не отправлено: '+(data.notice.reason||'причина неизвестна')+'. Напишите человеку сами.'):'');
  renderAccessAdmin();
 }catch(e){if(status)status.innerHTML='<span class="import-error">'+escapeHtml(String(e.message||e))+'</span>'}
}
"""
