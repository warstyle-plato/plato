"""Standalone readonly height window, outside the TEP synchronization owner.

Executed in the core namespace; PAGE remains one native script. Geometry
inputs already use their massing onchange/calculate owner. Keep this window
separate from syncTep and its declared program-field dependency contract.
"""
# ruff: noqa
PAGE += r"""// Высота сравнивается на копиях текущего проекта; применение — отдельно.
function siteHeightInitialState(generation){return {generation,signature:'',controller:null,timer:null,key:'',data:null,choice:null,opener:null,overflow:''}}
let siteHeightState=siteHeightInitialState(0);
function siteHeightContext(){
 const m=siteMassingResult()||{},layout=(m.scheme||{}).layout||{};
 const screening=typeof landScreeningLast==='object'&&landScreeningLast?landScreeningLast:null;
 const payload={inputs,tep,phasing,...(screening?{screening}:{})};
 const project=typeof openedProject==='object'&&openedProject?openedProject:null;
 return {payload,title:String(project&&project.name||'Текущий участок'),
  signature:JSON.stringify([project&&project.id||'',project&&project.name||'',payload,layout.site_rings_merc||[],layout.site_cadastral_numbers||[],typeof calcRun==='number'?calcRun:0])};
}
function siteHeightAbort(){
 siteHeightState.generation++;
 if(siteHeightState.controller)siteHeightState.controller.abort();
 if(siteHeightState.timer)clearTimeout(siteHeightState.timer);
 siteHeightState.controller=null;siteHeightState.timer=null;
}
function siteHeightDialog(){
 let d=document.getElementById('siteHeightDialog');if(d)return d;
 d=document.createElement('dialog');d.id='siteHeightDialog';d.className='site-sunlight-dialog';d.setAttribute('aria-labelledby','siteHeightTitle');
 d.innerHTML='<div class="site-sunlight-header"><div><h2 id="siteHeightTitle">Варианты этажности</h2><p id="siteHeightProject"></p></div><button type="button" class="btn" id="siteHeightClose" autofocus onclick="siteHeightClose()">Закрыть</button></div>'+
 '<div class="site-sunlight-body"><p>Сравните число жилых корпусов и свободную землю при той же жилой площади. Пока вы сравниваете варианты, расчёт проекта не меняется.</p>'+
 '<p class="site-sunlight-quality" id="siteHeightPermission">Разрешённая высота не установлена. Для вывода о допустимости строительства нужны действующие документы и проверка окружающей застройки.</p>'+
 '<button type="button" class="btn" id="siteHeightRetry" onclick="siteHeightStart()">Сравнить текущий проект</button><p id="siteHeightStatus" role="status" aria-live="polite"></p><div id="siteHeightResult"></div><div id="siteHeightPreview"></div></div>';
 document.body.appendChild(d);d.addEventListener('cancel',e=>{e.preventDefault();siteHeightClose()});return d;
}
function siteHeightOpen(){
 const d=siteHeightDialog();if(d.open)return;
 siteHeightState.opener=document.activeElement;siteHeightState.overflow=document.body.style.overflow;
 document.body.style.overflow='hidden';d.showModal();siteHeightStart();
}
function siteHeightClose(){
 const d=document.getElementById('siteHeightDialog');siteHeightAbort();
 if(d&&d.open)d.close();document.body.style.overflow=siteHeightState.overflow;
 const opener=siteHeightState.opener;if(opener&&opener.isConnected)opener.focus({preventScroll:true});
}
function siteHeightForget(){
 const d=document.getElementById('siteHeightDialog');if(d&&d.open)siteHeightClose();else siteHeightAbort();
 siteHeightState=siteHeightInitialState(siteHeightState.generation);
}
function siteHeightRefreshContext(){
 const d=document.getElementById('siteHeightDialog');if(!d||!d.open||!siteHeightState.signature)return;
 if(siteHeightContext().signature===siteHeightState.signature)return;
 siteHeightAbort();siteHeightState.signature='';siteHeightState.data=null;siteHeightState.choice=null;siteHeightState.key='';
 document.getElementById('siteHeightResult').replaceChildren();document.getElementById('siteHeightPreview').replaceChildren();
 document.getElementById('siteHeightStatus').textContent='Проект или исходные данные изменились. Сравните текущий проект заново.';
 document.getElementById('siteHeightRetry').disabled=false;
}
function siteHeightCurrent(g){
 siteHeightRefreshContext();const d=document.getElementById('siteHeightDialog');
 return !!d&&d.open&&g===siteHeightState.generation&&siteHeightContext().signature===siteHeightState.signature;
}
function siteHeightError(message){
 document.getElementById('siteHeightStatus').textContent=String(message||'Сравнение не завершено. Повторите запрос.');document.getElementById('siteHeightRetry').disabled=false;
}
async function siteHeightResponse(response){
 let answer;
 try{answer=await response.json()}catch(e){
  throw new Error('Сервис сравнения этажности вернул некорректный ответ (HTTP '+response.status+'). Повторите запрос позже.');
 }
 if(!response.ok)throw new Error(serverDetail(answer)||'Сервис сравнения этажности ответил ошибкой HTTP '+response.status+'. Повторите запрос позже.');
 if(!answer||typeof answer!=='object'||Array.isArray(answer))throw new Error('Сервис сравнения этажности не передал результат (HTTP '+response.status+'). Повторите запрос позже.');
 return answer;
}
async function siteHeightStart(){
 const d=siteHeightDialog();if(!d.open)return;siteHeightAbort();const g=siteHeightState.generation,c=siteHeightContext();
 siteHeightState.signature=c.signature;siteHeightState.data=null;siteHeightState.choice=null;siteHeightState.key='';
 document.getElementById('siteHeightProject').textContent=c.title;
 document.getElementById('siteHeightResult').replaceChildren();document.getElementById('siteHeightPreview').replaceChildren();
 document.getElementById('siteHeightRetry').disabled=true;
 if(typeof calcIdle==='function'&&!calcIdle()){siteHeightError('Расчёт обновляется. Дождитесь его завершения и повторите сравнение.');return}
 document.getElementById('siteHeightStatus').textContent='Проверяем несколько вариантов этажности и размещения зданий. Это может занять около минуты.';
 const controller=new AbortController();siteHeightState.controller=controller;
 try{
  const response=await fetch('/site-massing/heights/build',{method:'POST',headers:{'Content-Type':'application/json'},signal:controller.signal,body:JSON.stringify(c.payload)});
  const answer=await siteHeightResponse(response);if(!siteHeightCurrent(g))return;
  siteHeightReceive(answer,g,0);
 }catch(e){if(siteHeightCurrent(g)&&e.name!=='AbortError')siteHeightError(e.message)}
}
function siteHeightReceive(answer,g,tries){
 if(!siteHeightCurrent(g))return;
 if(answer.status==='ready'&&answer.result&&Array.isArray(answer.result.cases)){
  siteHeightState.data=answer.result;document.getElementById('siteHeightStatus').textContent='';document.getElementById('siteHeightRetry').disabled=false;siteHeightRender();return;
 }
 if(answer.status==='error'){siteHeightError(serverDetail(answer)||'Не удалось закончить сравнение.');return}
 const key=String(answer.key||'');if(answer.status!=='pending'||!/^[a-f0-9]{40}$/.test(key)){siteHeightError('Сервис не вернул результат сравнения.');return}
 if(tries>=90){siteHeightError('Сравнение не завершилось за отведённое время. Повторите запрос.');return}
 siteHeightState.key=key;siteHeightState.timer=setTimeout(()=>siteHeightPoll(g,tries+1),2000);
}
async function siteHeightPoll(g,tries){
 siteHeightState.timer=null;if(!siteHeightCurrent(g))return;
 try{
  const response=await fetch('/site-massing/heights/'+encodeURIComponent(siteHeightState.key),{cache:'no-store',signal:siteHeightState.controller.signal});
  const answer=await siteHeightResponse(response);if(!siteHeightCurrent(g))return;
  siteHeightReceive(answer,g,tries);
 }catch(e){if(siteHeightCurrent(g)&&e.name!=='AbortError')siteHeightError(e.message)}
}
function siteHeightRender(){
 const r=siteHeightState.data;if(!r)return;const legal=r.legal_context||{};
 const findings=(legal.screening_findings||[]).map(f=>String(f.cadastral_number||'Участок')+': '+String(f.name||f.category||f.category_name||'Ограничение')+
  (f.reg_number||f.registry_number?' · запись '+String(f.reg_number||f.registry_number):'')+(f.scope==='point_only'?'. Проверена одна точка, площадь пересечения и режим не установлены.':'')+
  (f.document?' · '+String(f.document):''));
 const rows=r.cases.map((c,index)=>{
  const drawn=(c.drawn_home_storeys||[]).map(n=>Number(n)).filter(Number.isFinite).join(', ');
  const status=c.geometry_status==='passed_heuristics'?'Размещение и расчётные разрывы проверены.':String(c.reason||'Нужна доработка размещения.');
  return '<tr data-height="'+Number(c.requested_storeys)+'"><td data-label="Цель, этажей">'+escapeHtml(c.requested_storeys?String(c.requested_storeys):'Автоматически')+'</td><td data-label="На схеме, этажей">'+escapeHtml(drawn||'Нет данных')+(c.target_met===false?'<br><small>Цель не достигнута</small>':'')+'</td><td data-label="Жилых корпусов">'+Number(c.homes_count)+'</td><td data-label="Пятно жилых домов">'+num(c.footprint_sqm)+' м²</td><td data-label="Свободная земля">'+num(c.free_ground_sqm)+' м²</td><td data-label="Проверка схемы">'+escapeHtml(status)+(c.target_note?'<br>'+escapeHtml(c.target_note):'')+'</td><td><button type="button" class="btn site-height-select" data-index="'+index+'" onclick="siteHeightChoose(Number(this.dataset.index))"'+(c.can_apply===true?'':' disabled')+'>'+(c.can_apply===true?'Выбрать для расчёта':'Не предлагается')+'</button></td></tr>';
 }).join('');
 document.getElementById('siteHeightResult').innerHTML='<p>'+escapeHtml(r.summary||'')+'</p><div class="site-sunlight-table-scroll"><table id="siteHeightTable"><thead><tr><th>Цель, этажей</th><th>На схеме, этажей</th><th>Жилых корпусов</th><th>Пятно жилых домов</th><th>Остаток свободной земли</th><th>Проверка схемы</th><th>Выбор</th></tr></thead><tbody>'+rows+'</tbody></table></div>'+
 '<p>Свободная земля показана по расчётному балансу. Она ещё не проверена на ограничения использования. Более высокие корпуса и меньшее число домов не означают, что вариант разрешён.</p>'+
 '<details id="siteHeightEvidence"><summary>Каких данных не хватает и какие допущения использованы</summary>'+siteSunlightList([...(legal.unknowns||[]),...(legal.risks||[]),...findings,...(legal.assumptions||[])])+'</details>';
}
function siteHeightChoose(index){
 const g=siteHeightState.generation;if(!siteHeightCurrent(g))return;
 const c=(siteHeightState.data&&siteHeightState.data.cases||[])[index];
 if(!c||c.can_apply!==true||!Number.isInteger(c.requested_storeys)||c.requested_storeys<1||c.requested_storeys>60)return;
 siteHeightState.choice=c.id;
 const before=Number(inputs.residential_storeys_typical||0),manual=Number(inputs.building_footprint_sqm||0);
 document.getElementById('siteHeightPreview').innerHTML='<h3>Изменение расчёта</h3><p>Целевая этажность жилых домов: '+escapeHtml(before?String(before):'автоматически')+' → '+c.requested_storeys+'. На проверенной схеме — '+escapeHtml((c.drawn_home_storeys||[]).join(', '))+' этажей, жилых корпусов — '+Number(c.homes_count)+'.</p>'+
 (manual>0?'<p>Заданное вами пятно '+num(manual)+' м² сохраняется.</p>':'')+'<p>После применения расчёт проекта обновится. Допустимость строительства этим действием не подтверждается.</p><button type="button" class="btn" id="siteHeightApply" onclick="siteHeightApply()">Применить целевую этажность '+c.requested_storeys+'</button>';
 document.getElementById('siteHeightPreview').scrollIntoView({block:'nearest'});
}
function siteHeightApply(){
 if(!siteHeightCurrent(siteHeightState.generation)||typeof calcIdle==='function'&&!calcIdle())return;
 const c=(siteHeightState.data&&siteHeightState.data.cases||[]).find(c=>c.id===siteHeightState.choice);
 if(!c||c.can_apply!==true||!Number.isInteger(c.requested_storeys)||c.requested_storeys<1||c.requested_storeys>60)return;
 const n=c.requested_storeys;siteHeightClose();siteMassingTakeStoreys(n);
}

"""
