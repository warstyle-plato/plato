"""Independent UI-consumer checks of one synthetic, source-bound calendar DTO."""
import copy
import json
from pathlib import Path
import subprocess
import pytest
import developaid_management_report as report
import developaid_report_gantt as gantt
from developaid_gpr_work_forecast import executive_summary
from developaid_schedule_weighted_forecast import from_readiness
from test_gpr_three_surfaces_assessment import report_value
from test_schedule_weighted_forecast import row

def fixture():
    # Keep an actual partial producer note; replace dates/target share only to
    # exercise the user's exact display case, not to recompute live forecast.
    v=report_value();v.update(project='Synthetic test',kind='week',start='2026-11-09');g=v['gantt'];s=g['readiness'];c=g['calendar']
    cut=v['end'];sha=s['source_sha256'];s.update(profile_state='active',profile_revision=3,profile_sha256='b'*64,profile_effective_from=cut)
    raw=from_readiness(dict(profile_state='active',profile_revision=3,source_sha256=sha,cut=cut,
        weighted_calendar_weights={'ref':60,'missing':40},
        forecast_identity=dict(source_sha256=sha,remaining_ids={'ref':'work'}),project=dict(coverage=88)),
        [dict(id='work',construction_work=True,plan_start='2026-09-20',plan_finish='2027-03-20',
              display_progress=dict(value=.57,date=cut),object='К3',section='ВИС')],{},'2027-09-30')
    assert raw['weight_coverage']==.6 and raw['state']=='partial'
    raw.update(finish='2028-04-21',at_target=.979,known_weight=60,groups=[
        dict(object='К3',group='ВИС',weight=6,at_target=.79,finish='2028-04-21',
             earned_date='2026-10-01',plan_finish='2027-09-15'),
        dict(object='К1',group='Монолит',weight=54,at_target=1.,finish=None)])
    s['weighted_construction_forecast']=raw
    for target in [s['project']['forecast'],s['project']['forecast']['display'],c['display']]:
        target['finish']='2029-05-17'
        if 'rows' in target:
            for p in target['rows']:
                if p['work_id']=='source-1':p['finish']='2029-05-17'
    c['points']['source-1']['finish']='2029-05-17'
    c['rows'][0]['task']['plan_pace_scenario']['finish']='2029-05-17'
    return v

def check_text(s):
    assert '97,9%' in s and '2,1%' in s
    assert '60,0% заданного веса' in s
    assert '88,0%' in s
    assert 'Не учтены в календарном сценарии 1 работ' in s
    assert 'К3 / ВИС' in s and '21.04.2028' in s
    assert '17.05.2029' in s
    assert 'Остаток каждой работы считается от её собственного факта' in s
    assert 'Диагностика — эквивалент факта на исходной кривой' in s
    assert 'Остаток календаря при плановом темпе перенесён от среза' not in s
    assert 'не прогноз РНВ' in s.lower() or 'не рнв' in s.lower()

def test_shared_weighted_scenario_report_html_money_and_canonical_tail():
    v=fixture();frozen=copy.deepcopy(v)
    model=report._report_gpr_compact(v)
    assert model['qualified'],model
    raw=model['summary'];assert raw['finish']=='2029-05-17'
    chosen=report._report_gpr_summary(v)
    assert chosen['finish']=='2028-04-21' and chosen['tail_finish']=='2029-05-17'
    check_text(chosen['forecast_text'])
    cover=report.tiles(v)
    assert next(t for t in cover if t.get('gpr_role')=='forecast')['value']=='21.04.2028'
    assert next(t for t in cover if t.get('gpr_role')=='tail_risk')['value']=='17.05.2029'
    body=report._gantt_html(v)
    check_text(body)
    assert 'data-project-forecast="2028-04-21"' in body
    assert report._executive_schedule(v)['rnv_forecast'] is None
    d=dict(schedule=dict(qualified_rnv=v['gantt']['dependency_timeline']['rnv'],
                         weighted_construction_forecast=raw['weighted_construction_forecast']))
    commissioning=report._commissioning(d)
    assert commissioning['date']=='2027-09-30' and report._forecast_shift(d,commissioning) is None
    assert v==frozen

def test_same_scenario_actual_monitor_kpi_and_headline_renderer():
    v=fixture();model=report._report_gpr_compact(v);raw=model['summary']
    # Browser-independent execution of exact embedded JS with source/cut/profile
    # binding checks active; no claim of actual browser layout/PDF.
    source=(Path(__file__).parents[1]/'developaid_monitor_page.py').read_text()
    functions='function legacyWorkResponse(v){'+source.split('function legacyWorkResponse(v){',1)[1].split('function gprWhyEvidence(',1)[0]
    harness=r"""
const assert=require('node:assert/strict');
const raw=JSON.parse(process.argv[2]),cut=raw.cut,sha=raw.source_sha256;
const $=()=>({value:cut}),gprWhyEvidence=()=>true,gprCalendarProjection=v=>v.calendar;
const toDate=x=>typeof x==='string'&&/^\d{4}-\d{2}-\d{2}$/.test(x);
const dt=x=>x.split('-').reverse().join('.'),pct=x=>(x*100).toLocaleString('ru-RU',{maximumFractionDigits:1})+'%',esc=x=>String(x||'');
const kpi=(title,value,note)=>'<div class="kpi">'+title+' '+value+' '+note+'</div>';
const project={work_ids:[],progress:raw.progress,coverage:raw.coverage,forecast:{finish:raw.finish,comparison_plan_finish:raw.plan_finish,delta_days:raw.delta_days}};
const d={schema:1,basis:'gpr_work_forecast',cut,source_sha256:sha,state:'partial',profile_state:'active',profile_revision:3,profile_sha256:'b'.repeat(64),profile_effective_from:cut,project,summary:raw,source_order:[],ordered_members:[]};
const v={cut,calendar:{},schedule:{cut,approved_plan:{source_sha256:sha},rows:[],work_forecast:d,readiness:{cut,source_sha256:sha,profile_state:'active',profile_revision:3,profile_sha256:'b'.repeat(64),profile_effective_from:cut,project}}};
let k=canonicalWorkKpis(v),h=canonicalWorkHeadline(v);
assert.ok(k.includes('id="gprProjectAssessment">Взвешенный прогноз СМР (условный) 21.04.2028'));
assert.ok(h.includes('<h3>Взвешенный прогноз СМР (условный)</h3><strong>21.04.2028</strong>'));
for(let s of [k,h])for(let x of ['97,9%','2,1%','60,0% заданного веса','88,0%','К3 / ВИС','17.05.2029','Не учтены в календарном сценарии 1 работ','Остаток каждой работы считается от её собственного факта','Диагностика — эквивалент факта на исходной кривой'])assert.ok(s.includes(x),x+' missing from '+s);
for(let f of ['cut','source_sha256','profile_revision']){
 let stale=JSON.parse(JSON.stringify(v));stale.schedule.work_forecast.summary.weighted_construction_forecast[f]='bad';
 for(let s of [canonicalWorkKpis(stale),canonicalWorkHeadline(stale)])assert.ok(!s.includes('Взвешенный прогноз СМР (условный)'));
}
"""
    result=subprocess.run(['node','-',json.dumps(raw,ensure_ascii=False)],input=functions+harness,text=True,capture_output=True)
    assert result.returncode==0,result.stderr
