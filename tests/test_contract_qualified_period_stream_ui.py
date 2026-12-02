"""The native page must retain unknown source ownership without a legacy cash fallback."""
import copy
import pytest
from tests.test_contract_qualified_period_stream import native,compose,calculate
from tests.test_contract_known_schedule_dates_without_fact import source_card  # noqa:F401


@pytest.mark.parametrize('width',[390,1440])
def test_native_unknown_source_selection_is_visible_escaped_and_not_legacy_cash(source_card,width):
    from playwright.sync_api import expect
    from tests.test_monitor_cumulative_controls import browser_page,CONTRACT
    from tests.test_contract_card_shows_its_documents import _serve
    edition,old=native();_,new=native('b',different=True,rename=True,day='2026-04-01')
    _,_,actual,measured=calculate(edition,compose(old,new))
    source_card.update(control=measured,fact=actual)
    selection=measured['statement_summary']['source_selection']
    selection['per_source'][0]['source']['filename']='<img src=x onerror=alert(1)>.xlsx'
    before=copy.deepcopy(selection)
    with browser_page(width) as (page,responses,errors):
        inventory_calls=[]
        page.on('request',lambda request:inventory_calls.append(request.url) if request.url.endswith('/monitor/contracts/identity/execution-books') else None)
        row=responses.data['rows'][0]
        row.update(completed=987654321.,completion_ratio=.99,source_kind='cumulative')
        row['schedule_control']={'statement_summary':measured['statement_summary']}
        _serve(page,source_card,[])
        page.locator('#contractsTab').click()
        expect(page.locator('#contractsRows [data-source-selection="unknown"]')).to_contain_text('Источник выполнения не выбран')
        page.locator(f'tr[data-contract-id="{CONTRACT}"] .contract-open').click()
        summary=page.locator('#contractCardSummary')
        expect(summary.locator('[data-source-selection="unknown"]')).to_be_visible()
        choice=page.locator(f'#contractDialog [data-execution-books="{CONTRACT}"]')
        expect(choice).to_be_visible()
        button_box=choice.bounding_box();warning_box=summary.locator('[data-source-selection="unknown"]').bounding_box()
        assert 0<warning_box['y']-button_box['y']<220
        assert inventory_calls==[]  # rendering never opens or changes a source
        expect(summary.locator('[data-label="Денежное выполнение"]')).to_have_count(0)
        expect(summary).not_to_contain_text('987 654 321')
        summary.get_by_text('Суммы каждой исходной книги',exact=True).click()
        expect(summary).to_contain_text('<img src=x onerror=alert(1)>.xlsx')
        expect(summary).to_contain_text('Renamed.xlsx')
        expect(summary).to_contain_text('Отдельный итог: 300 ₽')
        expect(summary.locator('img')).to_have_count(0)
        assert page.evaluate('document.documentElement.scrollWidth<=innerWidth')
        assert not errors
    assert selection==before


def test_calendar_statement_projection_retains_unqualified_source_evidence():
    from developaid_contract_gpr_export import statement_projection,statement_text
    edition,old=native();_,new=native('b',different=True,rename=True)
    _,_,_,measured=calculate(edition,compose(old,new))
    projected=statement_projection({'source':'ks6a','statement_summary':measured['statement_summary']})
    before=copy.deepcopy(projected)
    assert projected['total'] is None and projected['known_total'] is None
    text='\n'.join(statement_text(projected))
    assert 'Источник выполнения не выбран' in text and 'Original.xlsx' in text and 'Renamed.xlsx'in text
    assert 'a'*64 in text and 'b'*64 in text
    assert projected==before


@pytest.mark.parametrize('prefix',['=HYPERLINK("https://example.invalid","x")','+command','-command','@command'])
def test_source_metadata_is_literal_in_both_existing_excel_writers(source_card,prefix):
    import io,zipfile
    from openpyxl import load_workbook
    import developaid_contract_comparison_export as comparison_export
    import developaid_contract_gpr_export as gpr_export
    from tests.contract_rds_fixtures import native_card,PROJECT,CUT,CONTRACT
    edition,old=native();_,new=native('b',different=True)
    _,_,_,measured=calculate(edition,compose(old,new))
    summary=measured['statement_summary'];filename=prefix+'.xlsx'
    summary['source_selection']['per_source'][0]['source']['filename']=filename
    summary['source_selection']['reason']=prefix+' source selection is unresolved'
    value=native_card();table=value['rds_comparison'];table['statement_summary']=summary
    binding=comparison_export.bind_snapshot(PROJECT,CUT,CONTRACT,value,{})
    standalone=comparison_export.workbook(binding,table,table['rows'])
    listed=copy.deepcopy(source_card);listed['rds_comparison']=table
    listed['rds_comparison']['source']='ks6a'
    state=listed['gpr'];project=state['project'];cut=state['cut'];cid=state['contract_id']
    metadata=gpr_export.bind_snapshot(project,cut,cid,listed,{})
    assert metadata['available']
    unified=gpr_export.workbook(metadata,listed)
    for raw,expected_sheets in [(standalone,1),(unified,3)]:
        book=load_workbook(io.BytesIO(raw));assert len(book.sheetnames)==expected_sheets
        cells=[c for sheet in book for row in sheet for c in row if isinstance(c.value,str) and filename in c.value]
        assert cells and all(c.data_type=='s' and c.hyperlink is None for c in cells)
        with zipfile.ZipFile(io.BytesIO(raw)) as archive:
            assert not any('externalLink' in name for name in archive.namelist())
