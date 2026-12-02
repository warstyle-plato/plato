"""The real PAGE consumes typed monetary component zeros without relabelling totals."""
import json
import pytest
from developaid_monitor_page import MONITOR_PAGE
from tests import page_blocks


@pytest.mark.parametrize('field,value',[('planned',100),('fact',0),('deviation',-100)])
def test_native_page_displays_combined_first_and_keeps_material_unknown(field,value):
    row={'planned':900,'fact':800,'deviation':-100,'money_components':{
        'schema':'rds-money-components-v1',
        'work':{field:value,'comments':{field:'Раздельная стоимость работ.'}},
        'material':{field:None,'comments':{field:'Цена материала не подтверждена.'}},
        'combined':{field:None,'comments':{field:'Полный итог не определён.'}}}}
    prelude='const row='+json.dumps(row,ensure_ascii=False)+';'
    out=page_blocks.run_json(prelude,'const html=contractRdsMoneyHtml(row,'+json.dumps(field)+');console.log(JSON.stringify({html}));',page=MONITOR_PAGE)['html']
    assert 'data-money-component="work"' in out and 'data-money-component="material"' in out
    assert out.index('data-money-component="combined"') < out.index('<summary>Работы и материалы отдельно</summary>')
    assert out.index('<summary>Работы и материалы отдельно</summary>') < out.index('data-money-component="work"')
    assert out.count('data-money-component="combined"') == 1
    assert 'Неизвестно' in out and 'Цена материала не подтверждена.' in out
    assert ('0 ₽' in out) if value==0 else (str(abs(value)) in out)


@pytest.mark.parametrize('metadata',[None,{'schema':'old-money-components','work':{'fact':0}},
    {'schema':'rds-money-components-v1','work':{'fact':True}},
    {'schema':'rds-money-components-v1','work':{'fact':'0'}}])
def test_missing_or_invalid_component_metadata_never_relabels_legacy_mixed_cash(metadata):
    row={'fact':9999,'money_components':metadata}
    out=page_blocks.run_json('const row='+json.dumps(row)+';',
        'console.log(JSON.stringify({html:contractRdsMoneyHtml(row,"fact")}));',page=MONITOR_PAGE)['html']
    work = out.split('data-money-component="work"', 1)[1].split('</div>', 1)[0]
    combined = out.split('data-money-component="combined"', 1)[1].split('</div>', 1)[0]
    assert '9999' not in work and '9 999' not in work
    assert 'Работы без материалов: Неизвестно' in work
    assert 'Учтённая стоимость работ и материалов: 9 999 ₽' in combined.replace('\xa0',' ')


def test_component_notes_and_values_are_literal_not_html():
    row={'money_components':{'schema':'rds-money-components-v1','work':{
        'fact':0,'comments':{'fact':'<img src=x onerror=alert(1)>'}}}}
    html=page_blocks.run_json('const row='+json.dumps(row)+';',
        'console.log(JSON.stringify({html:contractRdsMoneyHtml(row,"fact")}));',page=MONITOR_PAGE)['html']
    assert '<img' not in html and '&lt;img' in html


def reported_zero_row():
    note='Подробное основание: '+('Данные прочитанной ведомости сохранены. '*40)+' <img src=x onerror=alert(1)>'
    return {'code':'rds:0:1','name':'Учебная работа','display_code':'1.1','state':'behind','ks_reporting':True,
        'rds':{'estimate':0,'index':1,'unit':'м2','contract_quantity':10,'plan_quantity':5,
            'plan_quantity_ratio':.5,'fact_quantity':0,'fact_quantity_ratio':0,'quantity_deviation':-5,
            'ks_reporting_note':note,'money_components':{'schema':'rds-money-components-v1',
                'work':{'planned':100,'fact':0,'deviation':-100,'comments':{'fact':'Работы по КС.'}},
                'material':{'planned':200,'fact':None,'deviation':None},
                'combined':{'planned':300,'fact':None,'deviation':None}}}},note


def test_native_row_keeps_work_cash_before_qualified_source_note_and_full_basis_is_escaped():
    row,note=reported_zero_row()
    html=page_blocks.run_json('const data='+json.dumps(row,ensure_ascii=False)+';',
        'console.log(JSON.stringify({html:contractRdsComparisonRow(data)}));',page=MONITOR_PAGE)['html']
    actual=html.split('data-label="Факт по загруженным КС"',1)[1].split('</td>',1)[0]
    assert actual.index('data-money-component="work"') < actual.index('contract-ks-reporting-basis')
    assert 'Работы без материалов: 0 ₽' in actual
    assert 'Учтено по загруженным КС; это не подтверждение физического нуля на площадке.' in actual
    assert '<details class="contract-comparison-reason contract-ks-reporting-details">' in actual
    assert 'Основание учтённого факта' in actual and '<img' not in actual and '&lt;img' in actual
    assert note.replace('<','&lt;').replace('>','&gt;') in actual


def test_native_mobile_row_keeps_zero_visible_and_can_expand_the_entire_source_basis():
    from playwright.sync_api import expect
    from tests.test_monitor_cumulative_controls import browser_page
    row,note=reported_zero_row()
    with browser_page(390) as (page,_,errors):
        page.evaluate("""data=>{const host=document.createElement('div');host.id='moneyRowProof';host.className='contract-modal';
            host.innerHTML='<table class="contract-table contract-comparison"><tbody>'+contractRdsComparisonRow(data)+'</tbody></table>';
            document.body.appendChild(host)}""",row)
        actual=page.locator('#moneyRowProof [data-label="Факт по загруженным КС"]')
        work=actual.locator('[data-money-component="work"]')
        short=actual.locator('.contract-ks-reporting-short')
        detail=actual.locator('.contract-ks-reporting-details')
        combined=actual.locator('[data-money-component="combined"]')
        expect(combined).to_contain_text('Учтённая стоимость работ и материалов: Неизвестно')
        expect(combined).to_be_visible()
        expect(work).not_to_be_visible()
        actual.locator('.contract-money-secondary > summary').click()
        expect(work).to_contain_text('Работы без материалов: 0 ₽')
        expect(work).to_be_visible()
        expect(short).to_be_visible()
        assert work.bounding_box()['y']+work.bounding_box()['height'] <= short.bounding_box()['y']
        assert not detail.evaluate('element=>element.open')
        expect(detail.locator('.contract-ks-reporting-full')).not_to_be_visible()
        detail.locator('summary').click()
        expect(detail.locator('.contract-ks-reporting-full')).to_have_text(note)
        assert actual.locator('img').count()==0
        assert not errors


@pytest.mark.parametrize('field,canonical,stale', [('planned',100,90),('fact',29,0),('fact',-29,0),('deviation',-471,-500),('deviation',0,-500)])
def test_conflicting_component_projection_cannot_mask_a_canonical_combined_amount(field,canonical,stale):
    row={field:canonical,'money_components':{'schema':'rds-money-components-v1',
        'work':{field:0},'material':{field:0},'combined':{field:stale}}}
    html=page_blocks.run_json('const row='+json.dumps(row)+';',
        'console.log(JSON.stringify({html:contractRdsMoneyHtml(row,'+json.dumps(field)+')}));',page=MONITOR_PAGE)['html']
    work=html.split('data-money-component="work"',1)[1].split('</div>',1)[0]
    material=html.split('data-money-component="material"',1)[1].split('</div>',1)[0]
    combined=html.split('data-money-component="combined"',1)[1].split('</div>',1)[0]
    assert 'Неизвестно' in work and 'Неизвестно' in material
    assert str(canonical)+' ₽' in combined and 'не соответствует общему итогу' in html


@pytest.mark.parametrize('amount',[True,False,'0'])
def test_untyped_cash_does_not_display_as_a_component_number(amount):
    row={'fact':amount,'money_components':{'schema':'rds-money-components-v1',
        'work':{'fact':amount},'material':{'fact':amount},'combined':{'fact':amount}}}
    html=page_blocks.run_json('const row='+json.dumps(row)+';',
        'console.log(JSON.stringify({html:contractRdsMoneyHtml(row,"fact")}));',page=MONITOR_PAGE)['html']
    assert html.count(': Неизвестно')==3 and '0 ₽' not in html
