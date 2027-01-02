// Calculation and legal presets come from developaid_land_rent, never JS rates.
const LAND_RENT_SPEC=__DEVELOPAID_LAND_RENT_SPEC__;
let landRentRedrawQueued=false;
let landRentNeedsRedraw=false;
function landRentResult(){return ((lastResult||{}).consolidated||lastResult||{}).land_rent||null}
let landRentAppliedTerritoryKey=null;
let landRentCalculatedTerritoryKey;
function landRentMoTerritoryKey(record){
 const numbers=(record?.vri?.parcels||[]).map(p=>String(p.cadastral_number||'')).filter(n=>CADASTRAL_NUMBER_RE.test(n));
 return numbers.length?[...new Set(numbers)].sort().join('|'):'';
}
function landRentTerritory(){
 const accepted=[];
 const msk=inputs._glavapu_import;
 if(msk?.mappings&&msk.normalized&&(msk.normalized.cadastral_quarter||(msk.recognized||[]).length))accepted.push({region:'msk',label:'Москва',source:'Применённая территория ГлавАПУ',key:'msk:'+JSON.stringify([msk.normalized.cadastral_quarter,msk.recognized||[],msk.normalized.site_area_ha]),numbers:(msk.recognized||[]).map(String).filter(n=>CADASTRAL_NUMBER_RE.test(n))});
 const mo=inputs._mo_calc;
 const moNumbers=landRentMoTerritoryKey(mo).split('|').filter(Boolean);
 if(moNumbers.length)accepted.push({region:'mo',label:'Московская область',source:'Применённый расчёт по участкам',key:'mo:'+moNumbers.join('|'),record:mo,numbers:moNumbers});
 const other=inputs._other_region;
 if(other?.numbers?.length&&other.region)accepted.push({region:'other',label:other.region,source:'Применённый участок ЕГРН',key:'other:'+other.numbers.slice().sort().join('|'),record:other,numbers:other.numbers});
 if(accepted.length!==1)return {region:null,label:'Регион участка ещё не подтверждён',source:'Примените данные участка в разделе ТЭП',key:null};
 const result=accepted[0];
 if(classRegion()!==result.region)return {region:null,label:'Регион проекта отличается от применённого участка',source:'Проверьте данные участка в разделе ТЭП',key:null};
 return result;
}
function landRentSyncTerritory(){
 const territory=landRentTerritory();
 if(withoutHousing()&&LAND_RENT_SPEC.presets[inputs.land_rent_mode]){
  inputs.land_rent_mode='manual';inputs.land_rent_preset_confirmed=false;
 }
 if(!territory.key){landRentFillCadastral(territory);return territory}
 if(landRentAppliedTerritoryKey&&landRentAppliedTerritoryKey!==territory.key){
  inputs.land_rent_preset_confirmed=false;
  if(LAND_RENT_SPEC.presets[inputs.land_rent_mode]?.region!==territory.region&&LAND_RENT_SPEC.presets[inputs.land_rent_mode])inputs.land_rent_mode='unspecified';
 }
 landRentAppliedTerritoryKey=territory.key;
 if(!inputs.land_rent_mode||inputs.land_rent_mode==='unspecified'){
  inputs.land_rent_mode=withoutHousing()?'manual':territory.region==='msk'?'msk_mkd_3_2':territory.region==='mo'?'mo_housing_new_2026':'manual';
  inputs.land_rent_preset_confirmed=false;
  if(LAND_RENT_SPEC.presets[inputs.land_rent_mode])inputs.land_rent_simple_estimate=true;
 }
 landRentFillCadastral(territory);
 landRentFillSimpleIndices();
 return territory;
}
function landRentFillSimpleIndices(){
 if(inputs.land_right!=='lease'||inputs.land_rent_simple_estimate!==true||inputs.land_rent_mode!=='mo_housing_new_2026')return false;
 const rows=Array.isArray(inputs.land_rent_calendar_indices)?inputs.land_rent_calendar_indices.map(r=>({...r})):[];
 const origin={...(inputs.land_rent_indices_origin||{})};
 let changed=false;
 landRentIndexYears().forEach(year=>{
  // A default estimate never replaces a saved index, an explicitly empty
  // cell or a past year's missing official index.
  if(year<=new Date().getUTCFullYear()||rows.some(r=>Number(r.year)===year))return;
  rows.push({year,index_pct:0});origin[year]={source:'default_estimate',text:'Простая оценка: 0%, без будущей индексации; не нормативный индекс'};changed=true;
 });
 inputs.land_rent_calendar_indices=rows.sort((a,b)=>a.year-b.year);
 inputs.land_rent_indices_origin=origin;
 return changed;
}
function landRentEnableSimpleEstimate(){inputs.land_rent_simple_estimate=true;landRentFillSimpleIndices();landRentRefresh(true)}
// Parcels of the applied territory with their cadastral value from ЕГРН. The
// Moscow Region calculation also knows each parcel's value after the VRI change.
function landRentParcels(territory){
 if(!territory?.key)return [];
 const seen=new Set(),valid=n=>CADASTRAL_NUMBER_RE.test(n)&&!seen.has(n)&&seen.add(n);
 const value=v=>v==null||v===''||!Number.isFinite(Number(v))||Number(v)<=0?null:Number(v);
 const mo=territory.region==='mo'?(territory.record?.vri?.parcels||[]):[];
 if(mo.length)return mo.filter(p=>valid(String(p.cadastral_number||''))).map(p=>({number:String(p.cadastral_number),
  area_sqm:value(p.area_sqm),upks_rub_sqm:value(p.upks_target),current_mln:value(p.cadastral_value_rub)==null?null:Number(p.cadastral_value_rub)/1e6,
  target_mln:value(p.cadastral_value_new_rub)==null?null:Number(p.cadastral_value_new_rub)/1e6}));
 const other=territory.region==='other'?territory.record:null;
 const wanted=new Set(territory.numbers||[]);
 if(other?.parcels?.length){
  const found=other.parcels.filter(p=>wanted.has(String(p.cadastral_number||''))&&valid(String(p.cadastral_number||''))).map(p=>({number:String(p.cadastral_number),current_mln:value(p.cadastral_value_mln),target_mln:null}));
  for(const number of wanted)if(!seen.has(number))found.push({number,area_sqm:null,current_mln:null,target_mln:null});
  return found;
 }
 // An older saved territory keeps only the total: one value for all its parcels.
 if(other&&(territory.numbers||[]).length===1&&value(other.cadastral_value_mln)!=null)return [{number:String(territory.numbers[0]),current_mln:value(other.cadastral_value_mln),target_mln:null}];
 const found=((inputs._land_lookup||{}).results||[]).filter(x=>x&&x.found&&x.kind==='land'&&(!wanted.size||wanted.has(String(x.cadastral_number)))&&valid(String(x.cadastral_number||'')))
  .map(x=>({number:String(x.cadastral_number),area_sqm:value(x.area_sqm),current_mln:value(x.cadastral_value_mln),target_mln:null}));
 for(const number of wanted)if(!seen.has(number))found.push({number,area_sqm:null,current_mln:null,target_mln:null});
 return found;
}
const LAND_RENT_AUTO_FIELDS=['land_rent_cadastral_mln','land_rent_cadastral_target_mln'];
function landRentOwnOrigin(path){
 const o=(inputs._field_origin||{})[path];
 if(o?.source==='manual')return false;
 return !o?inputs[path.replace(/^inputs\./,'')]==null||inputs[path.replace(/^inputs\./,'')]==='':['land_rent_egrn','land_rent_estimate'].includes(o.kind)||/^ЕГРН принятого арендуемого участка/.test(o.text||'');
}
// The value is the sum over the leased parcels, recomputed while the owner has
// not typed it. A parcel without a value in ЕГРН leaves the sum unknown, not partial.
function landRentFillCadastral(territory){
 if(inputs.land_right!=='lease'||(inputs.land_rent_base_kind||'cadastral_percent')!=='cadastral_percent')return;
 const parcels=landRentParcels(territory),excluded=new Set(inputs.land_rent_parcels_excluded||[]);
 const leased=parcels.filter(p=>!excluded.has(p.number)),out=parcels.filter(p=>excluded.has(p.number));
 if(territory.region==='msk')leased.forEach(p=>{
  const row=(inputs.land_rent_cadastral_parameters||[]).find(r=>r.number===p.number)||{};
  const area=Object.hasOwn(row,'area_sqm')?row.area_sqm:p.area_sqm,upks=row.upks_rub_sqm;
  p.target_mln=Number(area)>0&&Number(upks)>0?Number(area)*Number(upks)/1e6:null;
 });
 const fill=(key,field,label)=>{
  const path='inputs.'+key;
  if(!landRentOwnOrigin(path))return;
  if(!leased.length||leased.some(p=>p[field]==null)){
   if((inputs._field_origin||{})[path]){inputs[key]=null}
   return;
  }
  inputs[key]=Math.round(leased.reduce((sum,p)=>sum+p[field],0)*1e6)/1e6;
  fieldOrigins()[path]={source:field==='target_mln'?'calculated':'document',kind:field==='target_mln'?'land_rent_estimate':'land_rent_egrn',
   text:label+' '+leased.map(p=>p.number).join(', ')+(out.length?'. Не в аренде: '+out.map(p=>p.number).join(', '):'')};
 };
 fill('land_rent_cadastral_mln','current_mln','Из ЕГРН: сумма кадастровой стоимости участков');
 fill('land_rent_cadastral_target_mln','target_mln','Расчётная будущая КС (не ЕГРН), площадь × целевой земельный УПКС');
}
function landRentParcelToggle(number,leased){
 const excluded=new Set(inputs.land_rent_parcels_excluded||[]);
 if(leased)excluded.delete(number);else excluded.add(number);
 inputs.land_rent_parcels_excluded=[...excluded].sort();
 landRentRefresh(true);
}
function landRentCadastralParameter(number,key,value){
 const rows=(inputs.land_rent_cadastral_parameters||[]).map(r=>({...r}));
 let row=rows.find(r=>r.number===number);if(!row){row={number};rows.push(row)}
 row[key]=['area_sqm','upks_rub_sqm'].includes(key)?(value.trim()===''?null:Number(value)):value;
 inputs.land_rent_cadastral_parameters=rows;landRentRefresh(true);
}
function renderLandRentCadastralParameters(parent,territory){
 const box=document.createElement('div');box.className='lr-cadastral-parameters';parent.appendChild(box);
 const excluded=new Set(inputs.land_rent_parcels_excluded||[]),parcels=landRentParcels(territory).filter(p=>!excluded.has(p.number));
 const text=document.createElement('p');text.className='lr-note';
 text.textContent='Расчётная будущая КС Москвы = сумма (площадь арендуемого участка, м² × целевой земельный УПКС, ₽/м²). Укажите показатель земли для целевого ВРИ, его источник и дату. Параметры платы за ВРИ сюда не переносятся. Официальную новую КС определяет бюджетное учреждение; оценка не заменяет запись ЕГРН.';box.appendChild(text);
 const method=LAND_RENT_SPEC.cadastral_methodology;
 if(method){const note=document.createElement('p');note.className='lr-note';note.textContent=method.text+' Проверено на '+landRentDate(method.as_of)+'. ';const link=document.createElement('a');link.href=method.url;link.target='_blank';link.rel='noopener';link.textContent='Официальный текст методики';note.appendChild(link);box.appendChild(note)}
 parcels.forEach(p=>{
  const row=(inputs.land_rent_cadastral_parameters||[]).find(r=>r.number===p.number)||{};
  const title=document.createElement('b');title.textContent=p.number;box.appendChild(title);
  const grid=document.createElement('div');grid.className='fields lr-fields';box.appendChild(grid);
  [['area_sqm','Площадь участка, м²','number'],['upks_rub_sqm','Целевой земельный УПКС, ₽/м²','number'],['target_use','Целевой ВРИ и группа оценки','text'],['valuation_territory','Территория оценки земельного показателя','text'],['source','Источник земельного УПКС','text'],['source_date','Дата оценки земельного показателя','date']].forEach(([key,label,type])=>{
   const wrap=document.createElement('label');wrap.className='field';wrap.textContent=label;
   const el=document.createElement('input');el.type=type;el.step='any';el.dataset.cadastralParcel=p.number;el.dataset.cadastralParameter=key;
   el.setAttribute('aria-label',label+' — '+p.number);el.value=Object.hasOwn(row,key)?row[key]??'':(key==='area_sqm'?p.area_sqm??'':'');
   el.onchange=()=>landRentCadastralParameter(p.number,key,el.value);wrap.appendChild(el);grid.appendChild(wrap);
  });
 });
 if(!parcels.length){const note=document.createElement('p');note.textContent='Примените участки ЕГРН в ТЭП: площадь и оценка нужны по каждому арендуемому участку.';box.appendChild(note)}
}
function landRentRefresh(rebuild=false){
 landRentNeedsRedraw=landRentNeedsRedraw||rebuild;
 if(landRentRedrawQueued)return;
 landRentRedrawQueued=true;
 queueMicrotask(()=>{landRentRedrawQueued=false;const redraw=landRentNeedsRedraw;landRentNeedsRedraw=false;if(redraw)renderLandRentEditor();calculate()});
}
function landRentSet(key,value){
 if(key==='land_rent_mode'&&value!==inputs.land_rent_mode)inputs.land_rent_preset_confirmed=false;
 if(key==='land_rent_mode'||key==='land_rent_calendar_indices'||key==='land_rent_payment_mode')inputs.land_rent_simple_estimate=false;
 inputs[key]=value;
 if(key==='land_rent_cadastral_target_kind')markFieldManual('inputs.land_rent_cadastral_target_mln');
 // A cleared cadastral value goes back to the sum from ЕГРН.
 const refill=LAND_RENT_AUTO_FIELDS.includes(key)&&value==null;
 if(refill)delete fieldOrigins()['inputs.'+key];else markFieldManual('inputs.'+key);
 if(key==='land_right')refreshGroupPeeks();
 landRentRefresh(refill||['land_right','land_rent_mode','land_rent_base_kind','land_rent_first_year_relation','land_rent_payment_mode','land_rent_contract_date','land_rent_vri_change','land_rent_cadastral_target_kind'].includes(key));
}
function landRentManualRates(){
 return Array.isArray(inputs.land_rent_rates)?inputs.land_rent_rates:[];
}
function landRentRateEdit(index,value){
 const rows=landRentManualRates().map(r=>({...r}));
 while(rows.length<=index)rows.push({year:rows.length+1,rate_pct:null});
 rows[index].rate_pct=String(value).trim()===''?null:Number(String(value).replace(',','.'));
 landRentSet('land_rent_rates',rows);
}
function landRentAddYear(){
 const rows=landRentManualRates().map(r=>({...r}));
 rows.push({year:rows.length?Math.max(...rows.map(r=>Number(r.year)||0))+1:1,rate_pct:null});
 landRentSet('land_rent_rates',rows);
}
function landRentSelectedPreset(mode){
 const preset=LAND_RENT_SPEC.presets[mode];
 const rule=landRentResult()?.rent_rule;
 const anchor=inputs.land_rent_regime_start||inputs.project_start;
 if(!preset||!rule||rule.id!==preset.rule_id||rule.as_of!==anchor)return preset;
 return {...preset,rates:rule.value.rates,tail_rate_pct:rule.value.tail_rate_pct};
}
function landRentCopyPreset(){
 const p=landRentSelectedPreset(inputs.land_rent_mode);if(!p)return;
 inputs.land_rent_rates=p.rates.map((rate,i)=>({year:i+1,rate_pct:rate}));
 inputs.land_rent_tail_rule='unknown';
 inputs.land_rent_mode='manual';
 inputs.land_rent_simple_estimate=false;
 inputs.land_rent_preset_confirmed=false;
 markFieldManual('inputs.land_rent_rates');landRentRefresh(true);
}
function landRentIndexYears(){
 const signed=new Date(inputs.land_rent_contract_date||(inputs.land_rent_simple_estimate?inputs.project_start:'')||'');
 if(Number.isNaN(signed.getTime()))return [];
 const result=landRentResult();
 let finish=new Date(result&&result.rve||'');
 if(Number.isNaN(finish.getTime())){finish=new Date(inputs.project_start||'');finish.setMonth(finish.getMonth()+Number(inputs.ird_months||0)+Number(inputs.construction_months||0))}
 const from=signed.getUTCFullYear()+1,to=Number.isNaN(finish.getTime())?from:Math.min(from+99,finish.getUTCFullYear());
 return Array.from({length:Math.max(0,to-from+1)},(_,i)=>from+i);
}
function landRentIndexEdit(year,value){
 const rows=(Array.isArray(inputs.land_rent_calendar_indices)?inputs.land_rent_calendar_indices:[]).filter(r=>Number(r.year)!==year).map(r=>({...r}));
 rows.push({year,index_pct:String(value).trim()===''?null:Number(String(value).replace(',','.'))});
 inputs.land_rent_indices_origin={...(inputs.land_rent_indices_origin||{}),[year]:{source:'manual',text:'Индекс введён пользователем'}};
 landRentSet('land_rent_calendar_indices',rows.sort((a,b)=>a.year-b.year));
}
function landRentForecastIndices(){
 const value=inputs.land_rent_forecast_index_pct;
 if(value==null||value===''||!Number.isFinite(Number(value))||Number(value)<0)return;
 const rows=Array.isArray(inputs.land_rent_calendar_indices)?inputs.land_rent_calendar_indices.map(r=>({...r})):[];
 const origin={...(inputs.land_rent_indices_origin||{})};
 landRentIndexYears().forEach(year=>{
  // Only empty future cells; previously entered actual/manual values survive.
  if(year<=new Date().getUTCFullYear())return;
  const old=rows.find(r=>Number(r.year)===year);
  if(old&&old.index_pct!=null&&old.index_pct!=='')return;
  if(old)old.index_pct=Number(value);else rows.push({year,index_pct:Number(value)});
  origin[year]={source:'forecast',text:'Прогноз пользователя: '+value+'%, не нормативный индекс'};
 });
 inputs.land_rent_indices_origin=origin;
 landRentSet('land_rent_calendar_indices',rows.sort((a,b)=>a.year-b.year));
}
function renderLandRentCalendarIndices(root){
 const grid=document.createElement('div');grid.className='fields lr-fields';root.appendChild(grid);
 const years=landRentIndexYears(),indices=Array.isArray(inputs.land_rent_calendar_indices)?inputs.land_rent_calendar_indices:[];
 const table=document.createElement('div');table.className='scroll lr-index-table';
 table.innerHTML='<p class="lr-note">МО: базовая ставка '+escapeHtml(landRentPercent(LAND_RENT_SPEC.presets.mo_housing_new_2026.rates[0]))+' индексируется с 1 января года после заключения договора. Пустой индекс не считается нулевым.</p><table><thead><tr><th>Календарный год</th><th>Индекс, %</th><th>Источник</th></tr></thead><tbody>'+
 years.map(year=>{const entry=indices.find(r=>Number(r.year)===year)||{};const origin=(inputs.land_rent_indices_origin||{})[year]||{};return '<tr><td>'+year+'</td><td><input data-land-rent-index="'+year+'" aria-label="Индекс МО на '+year+' год" type="number" min="0" step="any" value="'+escapeHtml(String(entry.index_pct??''))+'" onchange="landRentIndexEdit('+year+',this.value)"></td><td class="lr-index-origin">'+escapeHtml(entry.index_pct==null||entry.index_pct===''?'Индекс не задан':origin.text||'Источник индекса не указан')+'</td></tr>'}).join('')+'</tbody></table>';
 root.appendChild(table);
 landRentField(grid,'land_rent_forecast_index_pct','Мой прогноз будущих индексов, % в год','number');
 const fill=document.createElement('button');fill.type='button';fill.className='tep-refill';fill.textContent='Заполнить пустые будущие годы моим прогнозом';fill.onclick=landRentForecastIndices;root.appendChild(fill);
}
function landRentField(box,key,label,type,options){
 const wrap=document.createElement('div');wrap.className='field';
 const caption=document.createElement('label');caption.htmlFor='f_'+key;caption.textContent=label;wrap.appendChild(caption);
 let el;
 if(options){el=document.createElement('select');options.forEach(o=>{const n=document.createElement('option');n.value=o[0];n.textContent=o[1];el.appendChild(n)})}
 else{el=document.createElement('input');el.type=type||'text';if(type==='number'){el.step='any';el.min='0'}}
 el.id='f_'+key;
 el.dataset.inputOwner='land-rent';
 if(type==='checkbox')el.checked=inputs[key]===true;else el.value=inputs[key]??(options?options[0][0]:'');
 el.onchange=()=>landRentSet(key,type==='checkbox'?el.checked:type==='number'?(el.value.trim()===''?null:Number(el.value)):el.value);
 wrap.appendChild(el);
 if(LAND_RENT_AUTO_FIELDS.includes(key)||key==='land_rent_annual_base_mln')wrap.insertAdjacentHTML('beforeend',fieldOriginNote('inputs.'+key));
 box.appendChild(wrap);return el;
}
function landRentMoney(value){
 if(value==null||!Number.isFinite(Number(value)))return 'Не определено';
 const v=Number(value),scale=Math.abs(v)>=1e6?1e6:Math.abs(v)>=1e3?1e3:1;
 return new Intl.NumberFormat('ru-RU',{maximumFractionDigits:2}).format(v/scale)+(scale===1e6?' млн ₽':scale===1e3?' тыс. ₽':' ₽');
}
function landRentDate(value){
 const match=/^(\d{4})-(\d{2})-(\d{2})/.exec(String(value||''));
 return match?match[3]+'.'+match[2]+'.'+match[1]:'Не задана';
}
function landRentPercent(value){return value==null?'Не задана':new Intl.NumberFormat('ru-RU',{maximumFractionDigits:4}).format(Number(value))+'%'}
function landRentSourceLabel(preset){return preset?(preset.short_source||preset.source):String(inputs.land_rent_source||'Источник договора не указан')}
function landRentShownResult(){
 const territory=landRentTerritory();
 if(landRentCalculatedTerritoryKey!==undefined&&landRentCalculatedTerritoryKey!==territory.key)return null;
 const r=landRentResult();return r&&r.mode===(inputs.land_rent_mode||'unspecified')?r:null;
}
function landRentPhased(){
 const r=landRentResult();
 return r?.cutoff_origin==='phases'||(typeof phasing!=='undefined'&&!!phasing.enabled&&Number(phasing.phase_count||1)>1);
}
function landRentPhaseHtml(r){
 const land=r?.phase_land||[];
 if(land.length<2)return '<p class="lr-note">Даты ввода очередей и их доли появятся после расчёта.</p>';
 const pct=v=>new Intl.NumberFormat('ru-RU',{maximumFractionDigits:1}).format(100*Number(v))+'%';
 const num=(v,d)=>new Intl.NumberFormat('ru-RU',{maximumFractionDigits:d}).format(Number(v));
 const basis=p=>r.phase_share_basis==='area'?num(p.site_area_ha,4)+' га участка':
  p.total_area!=null?num(p.total_area,0)+' м² общей площади':
  (p.total_area_missing||[]).length?'нет общей площади: '+p.total_area_missing.join(', '):'общая площадь не известна';
 const cfg=i=>(typeof phasing!=='undefined'?phasing.phases||[]:[])[i]||{};
 let html='<p class="lr-note">Доли земли посчитаны '+escapeHtml(r.phase_share_basis_text||'')+'.'+(r.phase_share_note?' '+escapeHtml(r.phase_share_note):'')+'</p>';
 html+='<div class="scroll lr-phase-wrap"><table class="lr-phase-table"><thead><tr><th>Очередь</th><th>Доля земли</th><th>Ввод по экономике</th><th>Аренда доли учитывается до</th><th>Начислено</th><th>В затратах очереди</th></tr></thead><tbody>';
 html+=land.map((p,i)=>{
  const typed=cfg(i).land_rent_release_date,origin=p.release_origin||'derived';
  return '<tr><td>'+escapeHtml(p.name||cfg(i).name||('Очередь '+(i+1)))+'</td><td>'+escapeHtml(pct(p.share))+'<small>'+escapeHtml(basis(p))+'</small></td><td>'+escapeHtml(landRentDate(p.commissioning))+
   '</td><td><input type="date" data-land-rent-release="'+i+'" value="'+escapeHtml(typed||p.derived_rve||p.rve||'')+'" aria-label="Аренда доли очереди учитывается до"><small>'+
   (origin==='manual'?'Ваша дата. Очистите поле, чтобы вернуть сценарный срок.':origin==='invalid'?'Дата не распознана, взят сценарный срок.':'Сценарный срок регистрации или выхода из владения; можно изменить.')+
   '</small></td><td>'+escapeHtml(landRentMoney(p.accrual_total))+'</td><td>'+escapeHtml(landRentMoney(p.cash_total))+'</td></tr>'}).join('');
 html+='</tbody><tfoot><tr><th>Весь участок</th><th>'+escapeHtml(pct(land.reduce((a,p)=>a+Number(p.share||0),0)))+'</th><th></th><th>'+escapeHtml(landRentDate(r.rve))+'</th><th>'+escapeHtml(landRentMoney(r.known_total))+'</th><th>'+escapeHtml(landRentMoney(r.cash_total))+'</th></tr></tfoot></table></div>';
 // Годовая раскладка: сумма очередей за год равна аренде всего участка.
 const years={},add=(bucket,month,v)=>{const y=String(month).slice(0,4);(years[y]=years[y]||{q:land.map(()=>0),all:0});if(bucket<0)years[y].all+=Number(v)||0;else years[y].q[bucket]+=Number(v)||0};
 Object.entries(r.accrual_monthly||{}).forEach(([m,v])=>add(-1,m,v));
 (r.phase_accrual_monthly||[]).forEach((b,i)=>Object.entries(b||{}).forEach(([m,v])=>add(i,m,v)));
 const rows=Object.keys(years).sort();
 if(rows.length){
  html+='<div class="scroll lr-phase-wrap"><table class="lr-phase-years"><thead><tr><th>Год</th>'+land.map((p,i)=>'<th>'+escapeHtml(p.name||('Очередь '+(i+1)))+'</th>').join('')+'<th>Весь участок</th></tr></thead><tbody>'+
   rows.map(y=>'<tr><td>'+escapeHtml(y)+'</td>'+years[y].q.map(v=>'<td>'+escapeHtml(landRentMoney(v))+'</td>').join('')+'<td>'+escapeHtml(landRentMoney(years[y].all))+'</td></tr>').join('')+
   '</tbody></table></div><p class="lr-note">Начисления по ставкам за календарный год. Доля очереди перестаёт начисляться с даты в колонке «Аренда доли учитывается до»; дата ввода, сроки финансирования и продажи очереди от неё не меняются.</p>';
 }
 return html;
}
function landRentExposureHtml(r){
 const items=r?.land_exposures||[];if(!items.length)return '';
 const pct=v=>new Intl.NumberFormat('ru-RU',{maximumFractionDigits:1}).format(Number(v)*100)+'%';
 return '<div class="scroll lr-phase-wrap"><table class="lr-exposure-table"><thead><tr><th>Объект</th><th>Доля земли</th><th>Ввод</th><th>Аренда до</th><th>Основание</th></tr></thead><tbody>'+items.map(p=>{
  const typed=(inputs.land_rent_exposure_exit_dates||{})[p.id]||'';
  return '<tr><td>'+escapeHtml(p.name||p.object_key)+'</td><td>'+escapeHtml(pct(p.share))+'</td><td>'+escapeHtml(landRentDate(p.commissioning))+'</td><td><input type="date" data-land-rent-exposure-exit="'+escapeHtml(p.id)+'" value="'+escapeHtml(typed||p.lease_exit)+'" aria-label="Дата выхода объекта из арендного расчёта"><small>'+escapeHtml(typed?'Ваша дата; очистите, чтобы вернуть сценарный срок.':'Сценарное допущение; можно изменить.')+'</small></td><td>'+escapeHtml(p.source||'')+'</td></tr>'}).join('')+'</tbody></table></div>';
}
function landRentExposureEdit(id,value){
 const dates={...(inputs.land_rent_exposure_exit_dates||{})};
 if(String(value||'').trim()==='')delete dates[id];else dates[id]=value;
 inputs.land_rent_exposure_exit_dates=dates;markFieldManual('inputs.land_rent_exposure_exit_dates');landRentRefresh(false);
}
function landRentReleaseEdit(index,value){
 if(typeof phasing==='undefined'||!phasing.phases?.[index])return;
 if(String(value||'').trim()==='')delete phasing.phases[index].land_rent_release_date;
 else phasing.phases[index].land_rent_release_date=value;
 if(typeof calculate==='function')calculate();
}
const LAND_RENT_MANUAL_DATE_HINT='Дата указана вручную. Очистите поле, чтобы вернуть значение по умолчанию.';
function landRentDateHint(key,caption){
 const raw=inputs[key];
 if(raw!=null&&raw!=='')return LAND_RENT_MANUAL_DATE_HINT;
 if(key!=='land_rent_regime_start')return caption;
 const shown=landRentDate(inputs.project_start);
 return shown==='Не задана'?'По договору дата начала аренды ещё не подтверждена. Укажите дату из договора.':
  'Для расчёта взята дата проекта '+shown+'; по договору дата ещё не подтверждена.';
}
function landRentCanConfirmStartDate(field){
 const raw=inputs.land_rent_regime_start,value=field?.value||'';
 return (raw==null||raw==='')&&!!value&&field.checkValidity()&&value>='1900-01-01'&&value<='2200-12-31';
}
function landRentConfirmStartDate(button){
 const field=button.closest('.field')?.querySelector('#f_land_rent_regime_start');
 if(!landRentCanConfirmStartDate(field))return;
 landRentSet('land_rent_regime_start',field.value);button.hidden=true;
}
function landRentDateField(box,key,label,auto,caption){
 // Значение по умолчанию видно в поле, но во вводные не пишется: пока поле
 // не изменено вручную, оно следует за экономикой; очистка возвращает его.
 const el=landRentField(box,key,label,'date');
 el.dataset.landRentAuto=key;el.value=inputs[key]||auto||'';
 el.onchange=()=>{
  if(el.value.trim()===''){delete inputs[key];delete fieldOrigins()['inputs.'+key];landRentRefresh(true);return}
  landRentSet(key,el.value);
 };
 const hint=document.createElement('p');hint.className='lr-note lr-date-hint';hint.dataset.landRentHint=key;
 hint.dataset.caption=caption;hint.textContent=landRentDateHint(key,caption);
 el.closest('.field').appendChild(hint);
 if(key==='land_rent_regime_start'){
  const confirm=document.createElement('button');confirm.type='button';confirm.className='btn';
  confirm.dataset.landRentConfirmStart='';confirm.textContent='Подтвердить эту дату по договору';
  confirm.hidden=!landRentCanConfirmStartDate(el);confirm.onclick=()=>landRentConfirmStartDate(confirm);el.closest('.field').appendChild(confirm);
 }
 return el;
}
function landRentDateDefaults(r){
 return {land_rent_regime_start:inputs.project_start||'',land_rent_manual_cutoff:r?.rve||r?.derived_rve||''};
}
function landRentReasons(r){return [...new Set([...(r?.missing||[]),...(r?.financial_missing||[]),...(r?.notes||[])])]}
function landRentPrimaryReason(r){
 return r?.missing?.[0]||r?.financial_missing?.[0]||(r?.post_rve_unknown?'После ввода нужен отдельный расчёт аренды.':
  (r?.financial_missing_codes||[]).includes('vat')?'Налоговые условия аренды ещё не подтверждены.':
  (r?.financial_missing_codes||[]).includes('payments')?'Сроки оплаты по договору ещё не подтверждены.':landRentReasons(r)[0]||'Уточните условия договора и оплаты.');
}
function landRentOpenConditions(link){
 const root=link.closest('#landRentEditor');
 const advanced=root?.querySelector('[data-land-rent-advanced]');if(advanced)advanced.open=true;
 const conditions=root?.querySelector('[data-land-rent-detail=conditions]');if(conditions)conditions.open=true;
}
function landRentFocusStartDate(){
 const root=document.getElementById('landRentEditor'),field=document.getElementById('f_land_rent_regime_start');
 if(!root||!field)return;
 root.open=true;field.focus({preventScroll:true});field.scrollIntoView({block:'center'});
}
function landRentSummaryHtml(){
 const r=landRentShownResult(),mode=inputs.land_rent_mode||'unspecified',preset=landRentSelectedPreset(mode);
 const total=r?.construction_total;
 const preliminary=r&&r.status!=='not_applicable'&&r.financial_complete!==true;
 let html='<div class="kpis lr-hero"><div class="kpi"><span class="lr-eyebrow">Начислено по ставкам:</span><b class="lr-amount" title="'+escapeHtml(total==null?'Сумма ещё не определена':new Intl.NumberFormat('ru-RU',{maximumFractionDigits:2}).format(total)+' ₽')+'">'+escapeHtml(landRentMoney(total))+'</b>';
 if(total==null&&r?.known_total>0)html+='<div class="lr-note">Известная часть: '+escapeHtml(landRentMoney(r.known_total))+'</div>';
 html+='</div><div class="kpi lr-cutoff"><span>Аренда учитывается до</span><b>'+escapeHtml(landRentDate(r?.rve))+'</b><small>'+(r?.cutoff_origin==='exposures'?'Регистрация жилья или выход из владения':r?.cutoff_origin==='manual'?'Дата, которую вы указали':'Сценарная граница арендного расчёта')+'</small></div></div>';
 if(!r)html+='<p class="note warning lr-status">Введите условия аренды. Результат появится после расчёта.</p>';
 else if(r.status==='not_applicable')html+='<p class="lr-status">'+escapeHtml(r.source||'Аренда не применяется')+'</p>';
 else if(preliminary)html+='<div class="note warning lr-status"><b>Предварительный расчёт</b><span>'+escapeHtml(landRentPrimaryReason(r))+'</span><a href="#landRentEditor" class="lr-link" onclick="event.preventDefault();landRentOpenConditions(this)">Условия и уточнения</a></div>';
 const annual=r?.annual_rows||[],manual=mode==='manual',rates=landRentManualRates();
 let rows=annual.map(a=>({...a,editIndex:rates.findIndex(rate=>Number(rate.year)===Number(a.year))}));
 if(manual){
  rows=rates.map((rate,index)=>({...annual.find(a=>Number(a.year)===Number(rate.year)),year:rate.year,rate_pct:rate.rate_pct,editIndex:index}));
  annual.filter(a=>!rates.some(rate=>Number(rate.year)===Number(a.year))).forEach(a=>rows.push({...a,editIndex:Math.max(0,Number(a.year)-1)}));
 }
 if(mode!=='unspecified'&&mode!=='not_applicable'&&r?.status!=='not_applicable'){
  if(mode==='mo_housing_new_2026')html+='<p class="lr-note lr-index-note">Суммы включают календарные индексы. В таблице — базовая ставка.</p>';
  html+='<div class="scroll lr-table-wrap"><table class="metric-table lr-main-table"><thead><tr><th>Год аренды</th><th>'+(mode==='mo_housing_new_2026'?'Базовая ставка':'Ставка')+'</th><th>Сумма</th></tr></thead><tbody>';
  html+=rows.length?rows.map(a=>{
   const period=a.overlap_start?landRentDate(a.overlap_start)+' — '+landRentDate(a.overlap_end):'Сумма за этот год ещё не рассчитана';
   const rate=manual?'<input data-input-owner="land-rent" aria-label="Ставка за '+escapeHtml(String(a.year))+' год" type="number" min="0" step="any" value="'+escapeHtml(String(a.rate_pct??''))+'" onchange="landRentRateEdit('+a.editIndex+',this.value)"><span class="lr-percent">%</span>':escapeHtml(landRentPercent(a.rate_pct));
   const amount=a.included_in_vri?'Включён в ВРИ':a.amount===undefined&&total!=null?'Вне периода':landRentMoney(a.amount);
   return '<tr><td title="'+escapeHtml(period)+'"><b>'+escapeHtml(String(a.year))+'-й</b>'+(a.overlap_start?'<small>'+escapeHtml(String(a.overlap_start).slice(0,4))+'</small>':'')+'</td><td class="lr-rate">'+rate+'</td><td title="'+escapeHtml(a.amount==null?period:new Intl.NumberFormat('ru-RU',{maximumFractionDigits:2}).format(a.amount)+' ₽ · '+period)+'">'+escapeHtml(amount)+'</td></tr>';
  }).join(''):'<tr><td colspan="3" class="lr-empty">Подтвердите условия договора, чтобы увидеть начисления по годам.</td></tr>';
  html+='</tbody><tfoot><tr><th colspan="2">Итого по сроку аренды</th><th>'+escapeHtml(landRentMoney(total))+'</th></tr></tfoot></table></div><div class="lr-tools"><button type="button" class="btn" onclick="'+(preset?'landRentCopyPreset()':'landRentAddYear()')+'">'+(preset?'Изменить ставки вручную':'+ Год аренды')+'</button><span class="hint">'+escapeHtml(landRentSourceLabel(preset))+'</span></div>';
 }
 return html;
}
function renderLandRentSummary(){
 landRentCalculatedTerritoryKey=landRentTerritory().key;
 // Новый срок проекта или очередей может открыть ещё один будущий год.
 // Добавляется только отсутствующая оценка; следующий расчёт использует
 // те же входы, что сохраняются и передаются в книги.
 if(landRentFillSimpleIndices())landRentRefresh(true);
 const box=document.getElementById('landRentSummary');
 if(box){
  const next=document.createElement('div');next.innerHTML=landRentSummaryHtml();
  const tools=box.querySelector('.lr-tools'),nextTools=next.querySelector('.lr-tools');
  if(tools&&nextTools){
   // Keep action buttons alive through the blur -> mousedown -> click sequence.
   for(const selector of ['.lr-hero','.lr-status','.lr-index-note','.lr-table-wrap']){
    const old=box.querySelector(selector),fresh=next.querySelector(selector);
    if(old?.contains(document.activeElement))continue;
    if(old&&fresh)old.replaceWith(fresh);
    else if(old)old.remove();
    else if(fresh){const following=selector==='.lr-status'?box.querySelector('.lr-index-note,.lr-table-wrap'):box.querySelector('.lr-table-wrap');box.insertBefore(fresh,following||tools)}
   }
   tools.querySelector('.hint').textContent=nextTools.querySelector('.hint').textContent;
  }else box.innerHTML=next.innerHTML;
 }
 const root=document.getElementById('landRentEditor');if(root)landRentRefreshDetails(root);
}
function landRentRefreshDetails(root){
 const r=landRentShownResult(),reasons=root.querySelector('.lr-reasons');
 const cadastral=root.querySelector('.lr-cadastral-result');
 if(cadastral)cadastral.textContent=[r?.target_cadastral_origin?.text,
  r?.cadastral_change?('Новая база с '+landRentDate(r.cadastral_change.date)+'. '+r.cadastral_change.basis):'Смена кадастровой базы не задана.',
  r?.target_cadastral_origin?.source_date?('Дата источника: '+landRentDate(r.target_cadastral_origin.source_date)):''].filter(Boolean).join(' ');
 if(reasons)reasons.innerHTML=landRentReasons(r).map(line=>'<li>'+escapeHtml(line)+'</li>').join('');
 const scope=root.querySelector('.lr-scope-result');
 if(scope)scope.textContent=r?(r.cutoff_basis||'Расчёт до ввода')+' · '+landRentDate(r.rve):'Дата расчёта появится после заполнения условий.';
 const phases=root.querySelector('.lr-phases');
 if(phases&&!phases.contains(document.activeElement))phases.innerHTML=landRentPhaseHtml(r);
 const exposures=root.querySelector('.lr-exposures');
 if(exposures&&!exposures.contains(document.activeElement))exposures.innerHTML=landRentExposureHtml(r);
 const defaults=landRentDateDefaults(r);
 root.querySelectorAll('[data-land-rent-auto]').forEach(el=>{const key=el.dataset.landRentAuto;if(!inputs[key]&&document.activeElement!==el)el.value=defaults[key]||''});
 root.querySelectorAll('[data-land-rent-hint]').forEach(el=>{const key=el.dataset.landRentHint;if(!el.dataset.caption)el.dataset.caption=el.textContent;el.textContent=landRentDateHint(key,el.dataset.caption)});
 root.querySelectorAll('[data-land-rent-confirm-start]').forEach(button=>{button.hidden=!landRentCanConfirmStartDate(button.closest('.field')?.querySelector('#f_land_rent_regime_start'))});
 const premium=root.querySelector('.lr-premium');
 if(premium)premium.textContent=r?.premium?.derived?r.premium.source:(r?.premium?.misfit||'');
 const cash=root.querySelector('.lr-cash-result');
 if(cash)cash.textContent=r?.historical?'Денежный поток '+(r.historical.mode==='classified'?'с фактом аренды':'с сохранённым импортом')+': '+landRentMoney(r.applied_total??r.cash_total):r?'Денежный поток: '+landRentMoney(r.cash_total)+(r.cash_schedule_estimated?' · плановое начисление, сроки оплаты не подтверждены':' · по графику оплаты'):'';
 const periods=root.querySelector('.lr-periods');
 if(periods)periods.innerHTML=(r?.annual_rows||[]).map(a=>'<li>'+escapeHtml(String(a.year))+'-й год: '+escapeHtml(landRentDate(a.overlap_start))+' — '+escapeHtml(landRentDate(a.overlap_end))+'</li>').join('');
 const segments=root.querySelector('.lr-segments');
 if(segments)segments.innerHTML=(r?.annual_rows||[]).flatMap(a=>a.calendar_segments||[]).map(a=>'<li>'+escapeHtml(landRentDate(a.start))+' — '+escapeHtml(landRentDate(a.end))+': '+(a.index_factor==null?'индекс не задан':'коэффициент '+escapeHtml(new Intl.NumberFormat('ru-RU',{maximumFractionDigits:4}).format(a.index_factor)))+' · '+escapeHtml(landRentMoney(a.amount))+'</li>').join('');
 root.querySelectorAll('[data-land-rent-index]').forEach(el=>{
  const year=Number(el.dataset.landRentIndex),row=(inputs.land_rent_calendar_indices||[]).find(r=>Number(r.year)===year);
  if(document.activeElement!==el)el.value=row?.index_pct??'';
  const origin=el.closest('tr').querySelector('.lr-index-origin');if(origin)origin.textContent=row?.index_pct==null||row?.index_pct===''?'Индекс не задан':(inputs.land_rent_indices_origin||{})[year]?.text||'Источник индекса не указан';
 });
}
function landRentStyle(){
 if(document.getElementById('landRentCompactStyle'))return;
 const style=document.createElement('style');style.id='landRentCompactStyle';style.textContent=`
 #landRentEditor .lr-fields{grid-template-columns:repeat(2,minmax(0,1fr))}
 #landRentEditor .field{min-width:0}
 #landRentEditor .lr-defaults{padding:12px;margin:8px 0;background:#f4f7fa;border:1px solid #dce3ea;border-radius:8px}
 #landRentEditor .lr-defaults .lr-note{margin:7px 0 0}
 #landRentEditor .lr-advanced{margin-top:12px;border-top:1px solid #ddd;padding-top:8px}
 #landRentEditor .lr-advanced>summary{font-weight:600;cursor:pointer}
 #landRentEditor input,#landRentEditor select{min-width:0;max-width:100%}
 #landRentEditor .lr-hero{grid-template-columns:repeat(2,minmax(0,1fr));margin:8px 0 12px}
 #landRentEditor .lr-status{margin:10px 0 14px}
 #landRentEditor .lr-status>span{display:block;margin-top:3px}
 #landRentEditor .lr-main-table{table-layout:fixed}
 #landRentEditor .lr-main-table th:first-child{width:25%}
 #landRentEditor .lr-main-table th:nth-child(2){width:29%}
 #landRentEditor .lr-main-table td{overflow-wrap:anywhere}
 #landRentEditor td small{display:block;margin-top:3px}
 #landRentEditor .lr-phase-table input{width:100%;box-sizing:border-box}
 #landRentEditor .lr-phase-table td,#landRentEditor .lr-phase-years td{overflow-wrap:anywhere;vertical-align:top}
 #landRentEditor .lr-phase-table th:first-child,#landRentEditor .lr-phase-table td:first-child,#landRentEditor .lr-phase-years td:first-child,#landRentEditor .lr-phase-years th:first-child{text-align:left}
 #landRentEditor .lr-rate input{width:calc(100% - 16px);padding:7px 5px}
 #landRentEditor .lr-percent{margin-left:3px}
 #landRentEditor .lr-tools{display:flex;align-items:center;justify-content:space-between;gap:12px;margin:12px 0}
 #landRentEditor .lr-tools .hint{text-align:right;min-width:0;overflow-wrap:anywhere}
 /* Поясняющий текст — тот же, что у подсказок полей блока «Смена ВРИ»: 12px, #666, обычный интерлиньяж. */
 #landRentEditor .lr-note,#landRentEditor .lr-detail li,#landRentEditor .lr-tools .hint,#landRentEditor td small{font-size:12px;color:#666;line-height:normal;overflow-wrap:anywhere}
 #landRentEditor .lr-detail ul{padding-left:18px}
 #landRentEditor .lr-index-table table{table-layout:fixed;min-width:0}
 #landRentEditor .lr-index-table td,#landRentEditor .lr-index-table th{overflow-wrap:anywhere;padding:8px}
 @media(max-width:640px){#landRentEditor .lr-fields{grid-template-columns:minmax(0,1fr)}#landRentEditor .kpi{padding:12px}#landRentEditor .lr-tools{align-items:flex-start;flex-direction:column}#landRentEditor .lr-tools .btn{white-space:normal;max-width:100%}#landRentEditor .lr-tools .hint{max-width:100%;text-align:left}}
 `;document.head.appendChild(style);
}
function renderLandRentEditor(){
 const host=document.getElementById('vriInputGroups');if(!host)return;
 landRentStyle();
 const territory=landRentSyncTerritory();
 const old=document.getElementById('landRentEditor'),expanded=!old||old.open;
 const advancedOpen=!!old?.querySelector('[data-land-rent-advanced]')?.open;
 const open=new Set(old?[...old.querySelectorAll('details[data-land-rent-detail]')].filter(d=>d.open).map(d=>d.dataset.landRentDetail):[]);
 if(old)old.remove();
 const root=document.createElement('details');root.id='landRentEditor';root.className='input-group';root.open=expanded;
 const title=document.createElement('summary');title.textContent='Аренда земли';root.appendChild(title);
 const note=(parent,text)=>{const p=document.createElement('p');p.className='lr-note';p.textContent=text;parent.appendChild(p);return p};
 const fields=parent=>{const box=document.createElement('div');box.className='fields lr-fields';parent.appendChild(box);return box};
 const advanced=document.createElement('details');advanced.dataset.landRentAdvanced='';advanced.className='lr-advanced';advanced.open=advancedOpen;
 const advancedTitle=document.createElement('summary');advancedTitle.textContent='Уточнить расчёт';advanced.appendChild(advancedTitle);
 note(advanced,'Необязательно для предварительной оценки. Меняйте только условия своего договора; введённые значения сохраняются.');
 const detail=(key,label)=>{const box=document.createElement('details');box.className='lr-detail';box.dataset.landRentDetail=key;box.open=open.has(key);const summary=document.createElement('summary');summary.textContent=label;box.appendChild(summary);advanced.appendChild(box);return box};
 const lead=note(root,'Аренда до регистрации жилья или выхода из владения объектом. Плата за ВРИ учитывается отдельно.');lead.className='lr-note lr-intro';
 note(root,territory.label+' · '+territory.source);
 if(withoutHousing()){
  const field=FIELD_GROUPS.flatMap(group=>group[1]).find(field=>field[0]==='land_right');
  const control=landRentField(fields(root),field[0],field[1],field[3],field[4]);
  control.closest('.field').dataset.field='land_right';
 }
 const mode=inputs.land_rent_mode||'unspecified',preset=landRentSelectedPreset(mode);
 if(String(inputs.land_right||'ownership')==='ownership'){
  note(root,'Выбрана собственность на землю: аренда не начисляется. Сохранённые условия договора остаются в проекте. Для арендованного участка выберите право «Аренда».');
  host.appendChild(root);return;
 }
 if(preset){
  const guide=document.createElement('div');guide.className='lr-defaults';
  const heading=document.createElement('b');heading.textContent=preset.region!==territory.region?'Сохранённые условия: проверьте регион':territory.region==='msk'?'Москва: расчёт по ставкам региона':'Подмосковье: расчёт по ставке региона';guide.appendChild(heading);
  note(guide,'Кадастр — из ЕГРН; ставки — '+preset.short_source+'. Срок и условия договора меняются в «Уточнить расчёт»; ваши значения сохраняются.');
  if(inputs.land_rent_simple_estimate===true&&mode==='mo_housing_new_2026')note(guide,'Для пустых будущих лет принята индексация 0%: это оценка в текущих ценах, а не утверждённая аренда. Сохранённые индексы не меняются.');
  if(preset.region===territory.region&&mode==='mo_housing_new_2026'&&inputs.land_rent_simple_estimate!==true){
   const simple=document.createElement('button');simple.type='button';simple.className='tep-refill';simple.textContent='Оценить без будущей индексации';simple.onclick=landRentEnableSimpleEstimate;guide.appendChild(simple);
  }
  root.appendChild(guide);
 }
 const basis=fields(root);
 if(mode!=='unspecified'&&mode!=='not_applicable'){
  if(mode==='manual'&&inputs.land_rent_base_kind==='annual_amount')landRentField(basis,'land_rent_annual_base_mln','Годовая сумма по договору, млн ₽ (100%)','number');
  else{
   landRentField(basis,'land_rent_cadastral_mln','Кадастровая стоимость арендуемой земли, млн ₽','number');
   if(inputs.land_rent_cadastral_mln==null)note(basis,'Возьмите кадастровую стоимость участка из выписки ЕГРН. Например, 100 000 000 ₽ — это 100 млн ₽.');
  }
  landRentDateField(basis,'land_rent_regime_start','Начало аренды',landRentDateDefaults(landRentResult()).land_rent_regime_start,'По умолчанию — дата начала проекта. Можно изменить, если аренда началась в другой день.');
  if(inputs.land_rent_base_kind!=='annual_amount'){
   const parcels=landRentParcels(territory),excluded=new Set(inputs.land_rent_parcels_excluded||[]);
   if(parcels.length&&!(parcels.length===1&&parcels[0].current_mln==null&&Number(inputs.land_rent_cadastral_mln)>0)){
    const list=document.createElement('div');list.className='lr-parcels';
    list.innerHTML='<p class="lr-note">Участки из ЕГРН. Снимите отметку с участка, который не берётся в аренду: его стоимость не войдёт в сумму.'+
     (isFieldManual('inputs.land_rent_cadastral_mln')?' Сейчас стоимость вписана вручную, поэтому отметки её не меняют. Очистите поле, чтобы вернуть сумму из ЕГРН.':'')+'</p>'+
     parcels.map(p=>'<label class="lr-parcel"><input type="checkbox" data-land-rent-parcel="'+escapeHtml(p.number)+'"'+(excluded.has(p.number)?'':' checked')+
      ' onchange="landRentParcelToggle(this.dataset.landRentParcel,this.checked)"> '+escapeHtml(p.number)+' — '+
      escapeHtml(p.current_mln==null?'в ЕГРН нет кадастровой стоимости, впишите сумму вручную':landRentMoney(p.current_mln*1e6))+'</label>').join('');
    root.appendChild(list);
   }
  }
 }
 const result=document.createElement('div');result.id='landRentSummary';result.innerHTML=landRentSummaryHtml();root.appendChild(result);
 root.appendChild(advanced);
 const conditions=detail('conditions','Договор, источник и следующие ставки'),contract=fields(conditions);
  const choices=Object.entries(LAND_RENT_SPEC.presets).filter(([key,p])=>p.region===territory.region&&!withoutHousing()).map(([key,p])=>[key,p.label]);
  if(preset&&!choices.some(([key])=>key===mode))choices.push([mode,'Сохранённые условия — применимость требует проверки']);
  landRentField(contract,'land_rent_mode','Условия договора','select',[
   ['unspecified','Условия не заданы'],['manual','Ставки по договору вручную'],['not_applicable','Аренда не применяется'],...choices]);
 if(mode!=='unspecified'&&mode!=='not_applicable'){
  if(preset){
   note(conditions,preset.source+'. '+preset.condition);
   if(/^https:\/\//.test(preset.url||'')){const link=document.createElement('a');link.href=preset.url;link.target='_blank';link.rel='noopener noreferrer';link.textContent='Открыть текст акта: '+preset.url_label;conditions.appendChild(link)}
   landRentField(contract,'land_rent_preset_confirmed','Подтверждены ставки аренды по договору','checkbox');
   const dateHint=note(contract,'Отметка подтверждает только ставки. Начало аренды указывается отдельно. ');
   const goDate=document.createElement('button');goDate.type='button';goDate.className='lr-link';goDate.textContent='Проверить дату начала аренды';goDate.onclick=landRentFocusStartDate;dateHint.appendChild(goDate);
   note(conditions,preset.rates.map((rate,index)=>(index+1)+'-й год: '+landRentPercent(rate)).join(' · '));
   note(conditions,mode==='mo_housing_new_2026'?'Базовая ставка '+landRentPercent(preset.rates[0])+'; сумма зависит от календарных индексов.':'После таблицы до ввода: '+landRentPercent(preset.tail_rate_pct)+' в пределах выбранного режима.');
  }else{
   landRentField(contract,'land_rent_source','Основание ставок: договор / пункт / дата','text');
   landRentField(contract,'land_rent_tail_rule','После последнего заданного года','select',[
    ['unknown','Не определено — запросить ставку'],['repeat_last','Продолжать последнюю ставку (моё допущение)']]);
   landRentField(contract,'land_rent_vat_treatment','НДС по договору','select',[
    ['unknown','Налоговые условия не подтверждены'],['public_exempt','Публичная земля, платёж в бюджет: освобождение (ст. 149 НК)'],['taxable','Аренда с НДС по договору (суммы включают НДС)']]);
  }
  if(!preset||inputs.land_rent_base_kind==='annual_amount')landRentField(contract,'land_rent_base_kind','База для годовых ставок','select',[
   ['cadastral_percent','Кадастровая стоимость × ставка, %'],['annual_amount','Годовая сумма договора × доля, %']]);
  const reasons=document.createElement('ul');reasons.className='lr-reasons';conditions.appendChild(reasons);
  if(mode==='mo_housing_new_2026'){
   landRentField(contract,'land_rent_contract_date','Дата заключения договора','date');
   landRentField(contract,'land_rent_public_scope','Чья земля','select',[
    ['','Не подтверждено'],['regional','Собственность Московской области'],['undelimited','Государственная собственность не разграничена'],['municipal','Муниципальная — отдельный акт / вручную']]);
   landRentField(contract,'land_rent_grant_basis','Основание предоставления','select',[
    ['','Не подтверждено'],['ordinary_nonauction','Обычное предоставление без торгов, вне специальных правил КРТ'],['special','Аукцион / КРТ / иное специальное основание']]);
   const indices=detail('indices','Московская область: календарные индексы и мой прогноз');
   renderLandRentCalendarIndices(indices);
   const segments=document.createElement('ul');segments.className='lr-segments';indices.appendChild(segments);
  }
  const moscow=territory.region==='msk'||preset?.region==='msk';
  const payment=detail('payments',moscow?'Москва: первый год, ВРИ и оплата':'Смена ВРИ и оплата аренды'),extra=fields(payment);
  if(inputs.land_rent_base_kind!=='annual_amount'){
   const change=landRentField(extra,'land_rent_vri_change','Предусмотрена смена ВРИ','checkbox');
   change.checked=inputs.land_rent_vri_change??(Number(inputs.land_rights_cost_mln)>0||inputs.vri_required===true);
   landRentField(extra,'land_rent_cadastral_change_date','Дата применения новой КС по ЕГРН (если известна)','date');
   landRentField(extra,'land_rent_cadastral_target_mln','КС после смены ВРИ, млн ₽','number');
   const targetKind=landRentField(extra,'land_rent_cadastral_target_kind','Происхождение новой КС','select',[
    ['manual_confirmed','Подтверждено вручную'],['estimate','Расчётная оценка (не ЕГРН)'],['official_egrn','Официальная новая КС из ЕГРН']]);
   const targetOrigin=(inputs._field_origin||{})['inputs.land_rent_cadastral_target_mln'];
   targetKind.value=targetOrigin?.source!=='manual'&&targetOrigin?.kind==='land_rent_estimate'?'estimate':inputs.land_rent_cadastral_target_kind||targetOrigin?.value_type||'manual_confirmed';
   landRentField(extra,'land_rent_cadastral_target_source','Источник подтверждённого значения (выписка или расчёт)','text');
   landRentField(extra,'land_rent_cadastral_target_source_date','Дата источника новой КС','date');
   const cadastral=note(payment,'');cadastral.className='lr-note lr-cadastral-result';
   note(payment,'Льгота по оплате ВРИ не отменяет смену кадастровой базы. Без даты из ЕГРН принята сценарная дата смены ВРИ. Пока новая КС неизвестна, показана предварительная аренда от нынешней стоимости.');
   if(moscow)renderLandRentCadastralParameters(payment,territory);
  }
  if(moscow||inputs.land_rent_first_year_relation==='full_year_in_vri'){
  landRentField(extra,'land_rent_first_year_relation','Первый год и ВРИ','select',[
   ['regular_only','Здесь обычная аренда; повышенная часть уточняется отдельно'],['full_year_in_vri','Вся аренда первого года уже включена в сумму ВРИ']]);
  if(inputs.land_rent_first_year_relation==='full_year_in_vri')landRentField(extra,'land_rent_first_year_confirmed','Подтверждаю: в ВРИ включены обычная аренда и повышенная часть первого года','checkbox');
  }
  if(preset?.region==='msk'){
   // Only the backend's amount-bound composition proof can answer this;
   // a positive calculated/imported fee alone does not establish inclusion.
   const premiumProof=landRentResult()?.premium;
   const currentProof=(inputs._field_origin||{})['inputs.land_rights_cost_mln']?.rent_premium;
   const sourceProved=premiumProof?.derived&&premiumProof.vri_amount_mln===Number(inputs.land_rights_cost_mln)
    &&JSON.stringify(currentProof)===JSON.stringify(premiumProof.evidence)
    &&(!inputs.land_rent_premium_status||inputs.land_rent_premium_status==='unknown');
   if(!sourceProved)landRentField(extra,'land_rent_premium_status','В первый год аренды к обычной ставке добавляется повышенная часть. Входит ли она в плату за смену ВРИ?','select',[
    ['unknown','Пока не знаю'],['in_vri','Да, входит в плату за смену ВРИ'],['separate_required','Нет, её нужно посчитать отдельно'],['not_applicable','К моему договору она не применяется']]);
   const premium=note(payment,'');premium.className='lr-premium lr-note';
  }
  landRentField(extra,'land_rent_payment_mode','Когда оплачиваем аренду','select',[
   ['monthly_estimate','Плановое начисление помесячно (оценка)'],['manual','По датам и суммам договора']]);
  if(inputs.land_rent_payment_mode==='manual'){
   const schedule=document.createElement('div');payment.appendChild(schedule);
   renderScheduleEditor(schedule,'land_rent_payment_schedule',{value:'money_or_share',anchor:'project_start',value_label:'Оплата',when_label:'Месяц оплаты',empty_label:'График должен точно сходиться с рассчитанной арендой.'});
  }
  const cash=note(payment,'');cash.className='lr-cash-result lr-note';
  const scope=detail('scope','Срок расчёта и объекты на участке'),dates=fields(scope);
  const registration=landRentField(dates,'land_rent_registration_months','После ввода до регистрации первых квартир, мес.','number');registration.step='1';registration.max='120';
  note(scope,'По умолчанию — 3 месяца аренды после ввода: сценарное допущение до регистрации первых квартир. Можно задать другой срок, включая 0. Для удерживаемых офисов и гостиниц аренда продолжается весь операционный горизонт.');
  const scopeResult=note(scope,'');scopeResult.className='lr-scope-result lr-note';
  if(landRentPhased()){
   note(scope,'Аренда общего участка начинается с начала проекта. Каждая доля земли учитывается до её собственного сценарного выхода: регистрации жилья или окончания владения нежилым объектом.');
   const phases=document.createElement('div');phases.className='lr-phases';scope.appendChild(phases);
   phases.addEventListener('change',e=>{const i=e.target?.dataset?.landRentRelease;if(i!=null)landRentReleaseEdit(Number(i),e.target.value)});
   // Пока дата в фокусе, таблицу не перерисовывают; после ухода фокуса — сразу.
   phases.addEventListener('focusout',()=>setTimeout(()=>{if(!phases.contains(document.activeElement))phases.innerHTML=landRentPhaseHtml(landRentShownResult())},0));
  }else landRentDateField(dates,'land_rent_manual_cutoff','Учитывать аренду до',landRentDateDefaults(landRentResult()).land_rent_manual_cutoff,'По умолчанию — сценарная дата регистрации или выхода из владения; можно изменить. Это граница расчёта, а не прекращение договора.');
  const exposures=document.createElement('div');exposures.className='lr-exposures';scope.appendChild(exposures);
  exposures.addEventListener('change',e=>{const id=e.target?.dataset?.landRentExposureExit;if(id!=null)landRentExposureEdit(id,e.target.value)});
  exposures.addEventListener('focusout',()=>setTimeout(()=>{if(!exposures.contains(document.activeElement))exposures.innerHTML=landRentExposureHtml(landRentShownResult())},0));
  landRentField(dates,'land_rent_termination_date','Подтверждённая дата прекращения аренды (если есть)','date');
  note(scope,'Ввод сам по себе не прекращает аренду. Сценарные даты регистрации и выхода из владения не подтверждают юридическое прекращение договора; известная дата прекращения ограничивает начисление.');
  note(scope,LAND_RENT_SPEC.convention);
  const periods=document.createElement('ul');periods.className='lr-periods';scope.appendChild(periods);
 }
 root.querySelectorAll('input,select,textarea').forEach(el=>el.dataset.inputOwner='land-rent');
 host.appendChild(root);landRentRefreshDetails(root);
}
