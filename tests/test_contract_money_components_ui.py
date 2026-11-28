"""The real PAGE consumes typed monetary component zeros without relabelling totals."""
import json
import pytest
from developaid_monitor_page import MONITOR_PAGE
from tests import page_blocks


@pytest.mark.parametrize('field,value',[('planned',100),('fact',0),('deviation',-100)])
def test_native_page_displays_the_work_component_first_and_keeps_material_unknown(field,value):
    row={'planned':900,'fact':800,'deviation':-100,'money_components':{
        'schema':'rds-money-components-v1',
        'work':{field:value,'comments':{field:'Раздельная стоимость работ.'}},
        'material':{field:None,'comments':{field:'Цена материала не подтверждена.'}},
        'combined':{field:None,'comments':{field:'Полный итог не определён.'}}}}
    prelude='const row='+json.dumps(row,ensure_ascii=False)+';'
    out=page_blocks.run_json(prelude,'const html=contractRdsMoneyHtml(row,'+json.dumps(field)+');console.log(JSON.stringify({html}));',page=MONITOR_PAGE)['html']
    assert 'data-money-component="work"' in out and 'data-money-component="material"' in out
    assert out.index('data-money-component="work"') < out.index('<summary>Материалы и полный итог</summary>')
    assert 'Неизвестно' in out and 'Цена материала не подтверждена.' in out
    assert ('0 ₽' in out) if value==0 else (str(abs(value)) in out)


@pytest.mark.parametrize('metadata',[None,{'schema':'old-money-components','work':{'fact':0}},
    {'schema':'rds-money-components-v1','work':{'fact':True}},
    {'schema':'rds-money-components-v1','work':{'fact':'0'}}])
def test_missing_or_invalid_component_metadata_never_relabels_legacy_mixed_cash(metadata):
    row={'fact':9999,'money_components':metadata}
    out=page_blocks.run_json('const row='+json.dumps(row)+';',
        'console.log(JSON.stringify({html:contractRdsMoneyHtml(row,"fact")}));',page=MONITOR_PAGE)['html']
    assert '9999' not in out and '9 999' not in out
    assert 'Неизвестно' in out


def test_component_notes_and_values_are_literal_not_html():
    row={'money_components':{'schema':'rds-money-components-v1','work':{
        'fact':0,'comments':{'fact':'<img src=x onerror=alert(1)>'}}}}
    html=page_blocks.run_json('const row='+json.dumps(row)+';',
        'console.log(JSON.stringify({html:contractRdsMoneyHtml(row,"fact")}));',page=MONITOR_PAGE)['html']
    assert '<img' not in html and '&lt;img' in html
