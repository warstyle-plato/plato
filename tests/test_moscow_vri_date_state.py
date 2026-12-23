from pathlib import Path
import subprocess

ROOT = Path(__file__).resolve().parents[1]


def part(name, start, end):
    raw = (ROOT / 'engine' / name).read_text()
    return raw[raw.index(start):raw.index(end, raw.index(start))]


def test_one_control_lives_in_vri():
    raw = (ROOT / 'engine/page_markup.py').read_text()
    assert raw.count('id="vriApplicationDate"') == 1
    vri = raw[raw.index('<div id="vri" class="panel">'):raw.index('<div id="vriInputGroups">')]
    assert 'id="vriApplicationDate"' in vri
    assert 'min="2026-07-30"' in vri
    assert 'id="vriApplicationDateBox" style="display:none;' in vri
    assert 'id="vriApplicationDate"' not in raw[raw.index('<div id="inputs"'):raw.index('<div id="vri"')]
    fields=(ROOT/'engine/page_js_inputs.py').read_text()
    assert "if(id==='vri_region'){if(classRegionBefore!==classRegion())invalidateMoscowTepPreview(" in fields


def test_date_state_survives_render_and_request_without_other_changes():
    functions = part('page_js_land.py', 'let tepRunSequence=0;', 'function tepRunLog(')
    functions += part('page_js_land.py', 'async function obtainServerTep(', '// Браузер сообщает')
    functions += part('page_js_land.py', 'async function obtainTep(){', '// Режим «Другой регион»')
    functions += part('page_js_export_projects.py', 'function persistLocalSilently(', 'function loadLocal(')
    functions += part('page_js_export_projects.py', 'function projectStorePayload(', 'async function storeProject(')
    harness = r"""
const assert=require('node:assert/strict');
let inputs={vri_region:'msk',land_rights_cost_mln:851.315,vri_obligation_date:'2027-01-01',arbitrary:12};
const tep={apartments:{saleable:123}},phasing={x:1},scenarioSelect={value:'base'};
let glavapuImport={prior:true},glavapuStatus={append(){}},requests=[],saved=null,hold=null,cadastralAnalysis=null;
const el={vriApplicationDate:{value:''},vriApplicationDateBox:{style:{}},vriApplicationDateStatus:{},vriApplicationDateDetails:{open:false},vriApplicationRefresh:{style:{}},
 glavapuPreview:{style:{}},cadastralPreview:{style:{}},cadastralStatus:{append(){}},cadastralNumbers:{value:'77:07:0008006:3'},cadastralAnalyzeButton:{disabled:false},genplanAutomationFrame:{src:''}};
const document={getElementById:id=>el[id]},projectRegion=()=>({region:inputs.vri_region});
const persistedTep=x=>x,cloneValue=x=>structuredClone(x),normalizeMoVriRegion=()=>{};
const projectSummaryForStore=()=>({}),projectCadastral=()=>[],localStorage={setItem:(k,v)=>{saved=JSON.parse(v)}};
const renderGlavapuPreview=()=>{},drawLandPreviewQuiet=()=>{},tepRunLog=()=>{},escapeHtml=x=>x;
const dropGlavapuPreview=()=>{glavapuImport=null;el.glavapuPreview.style.display='none';el.cadastralPreview.style.display='none'};
const dropMoPreview=()=>{},dropStaleLandPreview=()=>{},outsideMoscowRegion=()=>false;
const CADASTRAL_NUMBER_RE=/^\d{2}:\d{2}:\d{6,8}:\d+$/,renderCadastralPreview=()=>{throw Error('stale preview')};
const importedSiteAreaHa=()=>0,isTelegramWebApp=()=>false,CONNECTION_HINT='test';
const payload={source:{date_label:'test',application_date:'2026-10-28'}};
let fetch=async (url,req)=>{requests.push([url,JSON.parse(req.body)]);return {ok:true,json:async()=>payload}};
async function run(){
 syncMoscowVriApplicationDate();assert.equal(el.vriApplicationDateBox.style.display,'');assert.equal(el.vriApplicationDate.value,'');assert.equal(el.vriApplicationDateDetails.open,false);
 el.vriApplicationDate.value='2026-10-28';invalidateVriDatePreview();
 assert.equal(inputs._vri_application_date,'2026-10-28');assert.equal(glavapuImport,null);
 assert.equal(saved.inputs._vri_application_date,'2026-10-28');assert.equal(saved.tep.apartments.saleable,123);
 assert.equal(inputs.land_rights_cost_mln,851.315);assert.equal(inputs.vri_obligation_date,'2027-01-01');assert.equal(inputs.arbitrary,12);
 const snapshot=structuredClone(projectStorePayload().payload);
 el.vriApplicationDate.value='2026-10-29';invalidateVriDatePreview();
 inputs=snapshot.inputs;syncMoscowVriApplicationDate();assert.equal(el.vriApplicationDate.value,'2026-10-28');
 // The state, not an uncommitted DOM edit or a duplicate field, owns the request.
 el.vriApplicationDate.value='2026-10-29';
 const analysis={recognized:['77:07:0008006:3'],territory:{area_ha:.5808}};
 await obtainServerTep(analysis,el.cadastralStatus,++tepRunSequence);
 assert.equal(requests[0][0],'/cadastral/tep-server');assert.equal(requests[0][1].application_date,'2026-10-28');
 inputs._glavapu_import={source:payload.source,normalized:{price_k1:1.8964}};syncMoscowVriApplicationDate();
 assert.ok(el.vriApplicationDateStatus.textContent.includes('Дата применённого расчёта k1: 2026-10-28'));
 el.vriApplicationDate.value='2026-10-29';invalidateVriDatePreview();
 assert.ok(el.vriApplicationDateStatus.textContent.includes('Последний импорт: 2026-10-28'));
 assert.ok(el.vriApplicationDateStatus.textContent.includes('k1 = 1,8964'));assert.equal(el.vriApplicationRefresh.style.display,'');assert.equal(el.vriApplicationDateDetails.open,true);
 // A switched date invalidates the response from the prior date.
 fetch=(url,req)=>new Promise(resolve=>{hold=resolve});
 const pending=obtainServerTep(analysis,el.cadastralStatus,++tepRunSequence);
 el.vriApplicationDate.value='';invalidateVriDatePreview();
 hold({ok:true,json:async()=>payload});assert.equal(await pending,null);assert.equal(glavapuImport,null);
 assert.equal(moscowVriApplicationDate(),null);assert.equal(saved.inputs._vri_application_date,'');
 // Explicit clearing must not resurrect the historical source date.
 syncMoscowVriApplicationDate();assert.equal(el.vriApplicationDate.value,'');
 inputs={vri_region:'msk', _glavapu_import:{source:{application_date:'2026-10-28'}}};
 syncMoscowVriApplicationDate();assert.equal(inputs._vri_application_date,'2026-10-28');
 inputs.vri_region='mo';syncMoscowVriApplicationDate();assert.equal(el.vriApplicationDateBox.style.display,'none');
 assert.equal(el.vriApplicationDate.disabled,true);assert.equal(moscowVriApplicationDate(),null);
 inputs.vri_region='other';syncMoscowVriApplicationDate();assert.equal(moscowVriApplicationDate(),null);
 inputs.vri_region='msk';syncMoscowVriApplicationDate();assert.equal(el.vriApplicationDate.value,'2026-10-28');
 // The exact failing case: same object, same run id, but region changes
 // while Moscow server response is pending. No date or Moscow data returns.
 const pendingMoscow=obtainServerTep(analysis,el.cadastralStatus,++tepRunSequence);
 inputs.vri_region='mo';const territory={mo:true};inputs._cadastral_analysis=territory;
 glavapuImport={moPreview:true};const beforeStatus=el.cadastralStatus.textContent;
 hold({ok:true,json:async()=>payload});assert.equal(await pendingMoscow,null);
 assert.equal(inputs._cadastral_analysis,territory);assert.deepEqual(glavapuImport,{moPreview:true});
 assert.equal(el.cadastralStatus.textContent,beforeStatus);
 // Actual region-change cancellation clears preview and invalidates token,
 // but leaves the manual payment and all applied data untouched.
 inputs.land_rights_cost_mln=345;const previousToken=tepRunSequence;
 invalidateMoscowTepPreview('Регион изменился. Получите ТЭП заново.');
 assert.equal(tepRunSequence,previousToken+1);assert.equal(glavapuImport,null);
 assert.equal(inputs.land_rights_cost_mln,345);assert.equal(inputs._cadastral_analysis,territory);
 // A newly opened same-region/same-date project is a different owner.
 inputs={vri_region:'msk',_vri_application_date:'2026-10-28'};
 const pendingOldProject=obtainServerTep(analysis,el.cadastralStatus,++tepRunSequence);
 inputs={vri_region:'msk',_vri_application_date:'2026-10-28',site_area_ha:8};
 hold({ok:true,json:async()=>payload});assert.equal(await pendingOldProject,null);
 assert.equal(inputs._cadastral_analysis,undefined);assert.equal(inputs.site_area_ha,8);
 // A late /cadastral/analyze response must not even write area, cadastral
 // analysis or preview, nor fall back to a newly selected region.
 const pendingAnalysis=obtainCadastralTep();
 inputs.vri_region='mo';invalidateMoscowTepPreview('Регион изменился');
 const analysisBefore=el.cadastralStatus.textContent;
 hold({ok:true,json:async()=>analysis});assert.equal(await pendingAnalysis,null);
 assert.equal(inputs._cadastral_analysis,undefined);assert.equal(inputs.site_area_ha,8);
 assert.equal(cadastralAnalysis,null);assert.equal(el.cadastralStatus.textContent,analysisBefore);
 // Check the outer routing request as well (main user entry point).
 inputs.vri_region='msk';
 const pendingRouting=obtainTep();
 inputs.vri_region='mo';invalidateMoscowTepPreview('Регион изменился');
 hold({ok:true,json:async()=>({...analysis,territory:{inside_moscow:true,area_ha:.58}})});
 assert.equal(await pendingRouting,undefined);assert.equal(inputs._cadastral_analysis,undefined);
 assert.equal(inputs.site_area_ha,8);assert.equal(cadastralAnalysis,null);
}
run().catch(e=>{console.error(e);process.exit(1)});
"""
    result = subprocess.run(['node', '-'], input=functions+harness, text=True, capture_output=True)
    assert result.returncode == 0, result.stderr


def test_full_reset_clears_date_ui_and_discards_old_request():
    # Execute the actual reset, shared territory cancellation and actual date
    # renderer; only unrelated UI/finance operations are mocked.
    functions = part('page_js_land.py', 'let tepRunSequence=0;', 'function tepRunLog(')
    functions += part('page_js_land.py', 'async function obtainServerTep(', '// Браузер сообщает')
    functions += part('page_js_export_projects.py', 'function forgetTerritoryState(){', 'function applyProjectSnapshot(')
    functions += part('page_js_export_projects.py', 'function resetInputsWanted(){', 'function blankResultSurfaces(')
    functions += part('page_js_export_projects.py', 'function resetTepControls(){', 'function resetMoParams(')
    functions += part('page_js_export_projects.py', 'function resetAll(){', '// Сброс, который проверяет сам себя')
    harness = r"""
const assert=require('node:assert/strict');
const old={vri_region:'msk',_vri_application_date:'2026-10-28',_glavapu_import:{source:{application_date:'2026-10-28'}},land_rights_cost_mln:851.315};
let inputs=old,tep={},phasing={},phaseBundle=null,reportView='',siteParkingConflictSeen='',vriFeeAskedWithoutSum=false,vriFeeClearedMln=0,rates=[],resetRun=0,calcRun=0,lastResult=null;
let cadastralAnalysis=null,landLookup=null,otherRegionPending=null,landScreeningLast=null,LAND_MAP=null,calcWentWithoutContour=false,glavapuImport=null,moResult=null,landRentAppliedTerritoryKey=null,landRentCalculatedTerritoryKey=null,sitePositionRun={},tepAutoTimer=null,moAutoApartments=null,moAutoBusy=false,landScreeningRun=0,glavapuScenarioRun=0;
const scenarioSelect={value:'base'},INPUT_DEFAULT={vri_region:'msk',land_rights_cost_mln:0},TEP_DEFAULT={},TERRITORY_INPUT_KEYS=[],SITE_ONLY_INPUTS=[];
const el={vriApplicationDate:{value:''},vriApplicationDateBox:{style:{}},vriApplicationDateStatus:{},vriApplicationDateDetails:{open:false},vriApplicationRefresh:{style:{}},cadastralStatus:{append(){}},cadastralAnalyzeButton:{disabled:true},genplanAutomationFrame:{src:'pending'}};
const document={getElementById:id=>el[id]},projectRegion=()=>({region:inputs.vri_region});
const cloneValue=x=>structuredClone(x),vriPaymentActive=()=>false,makeDefaultPhasing=()=>({}),localStorage={removeItem(){}};
const noop=()=>{};
const [siteHeightForget,siteSunlightForget,resetSalesPeriodCharts,hideKpiTip,siteMassingPlanStop,closeTepConfirm,resetMoTerritoryDraft,closeGlavapuScenario,dropMoPreview,resetMoVriRelief,renderInputs,renderTep,renderStoredGlavapu,renderScenarioNote,syncProjectClassSelector,syncProjectKindSelector,resetMoParams,resetProjectState,blankResultSurfaces,syncRateControlsFromInputs,generateRateCurve,renderRates,refreshCurrentKeyRate,tepRunLog,renderGlavapuPreview,drawLandPreviewQuiet]=Array(27).fill(noop);
const resetLeftovers=()=>[],dropGlavapuPreview=()=>{glavapuImport=null};
let release;
const fetch=()=>new Promise(resolve=>{release=resolve});
(async()=>{
 syncMoscowVriApplicationDate();assert.equal(el.vriApplicationDate.value,'2026-10-28');assert.equal(el.vriApplicationDateDetails.open,true);
 const started=++tepRunSequence;
 const pending=obtainServerTep({recognized:['77:07:0008006:3'],territory:{area_ha:.58}},el.cadastralStatus,started);
 resetAll();
 assert.notEqual(inputs,old);assert.equal(old._vri_application_date,'2026-10-28');
 assert.equal(moscowVriApplicationDate(),null);assert.equal(inputs._vri_application_date,undefined);
 assert.equal(el.vriApplicationDate.value,'');assert.equal(el.vriApplicationDateDetails.open,false);assert.equal(el.vriApplicationRefresh.style.display,'none');
 assert.equal(inputs.land_rights_cost_mln,0);assert.equal(tepRunSequence,started+1);
 assert.equal(el.cadastralAnalyzeButton.disabled,false);assert.equal(el.genplanAutomationFrame.src,'about:blank');
 release({ok:true,json:async()=>({source:{application_date:'2026-10-28'}})});
 assert.equal(await pending,null);assert.equal(glavapuImport,null);assert.equal(inputs._cadastral_analysis,undefined);
 assert.equal(el.vriApplicationDate.value,'');assert.equal(el.vriApplicationDateDetails.open,false);
})().catch(e=>{console.error(e);process.exit(1)});
"""
    result=subprocess.run(['node','-'],input=functions+harness,text=True,capture_output=True)
    assert result.returncode==0,result.stderr


if __name__ == '__main__':
    test_one_control_lives_in_vri()
    test_date_state_survives_render_and_request_without_other_changes()
    test_full_reset_clears_date_ui_and_discards_old_request()
