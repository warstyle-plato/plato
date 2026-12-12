"""The actual card helper presents generation3 as unapplied source evidence."""
import copy
import json

import pytest

import developaid_contract_scan_table_candidate as candidate
from developaid_monitor_page import MONITOR_PAGE
from tests import page_blocks
from tests.test_scan_uncertain_guide_evidence import damaged


def render(item):
    return page_blocks.run_json('const item='+json.dumps(item)+';',
        'console.log(JSON.stringify({html:contractScanTableProposalHtml(item),item}));',page=MONITOR_PAGE)


def test_actual_card_labels_uncertain_guide_and_keeps_each_source_contact():
    obs,_,entry,record,row=damaged()
    item=candidate.preview(entry,record,obs);before=copy.deepcopy(item)
    result=render(item);html=result['html']
    assert 'data-scan-guide-state="uncertain"' in html
    assert 'Возможная разметка граф — не определена' in html
    assert 'не является работой' in html and 'не используются как количество или стоимость' in html
    for evidence in row['header_annotation']['uncertainty_evidence']:
        assert 'data-scan-word-id="'+evidence['word']['id']+'"' in html
    assert 'Принадлежность к одной ячейке не определена' in html
    assert 'В расчёт не включено' in html
    assert result['item']==before


def test_actual_card_escapes_all_contact_literals_instead_of_executing_them():
    obs,_,entry,record,_=damaged()
    item=candidate.preview(entry,record,obs)
    annotation=next(r for r in item['proposal']['rows'] if r['kind']=='header_annotation')['header_annotation']
    annotation['uncertainty_evidence'][0]['word'].update(text='<img onerror=evil()>',id='" onclick="evil()')
    annotation['columns'][1]['raw_quote']='<script>evil()</script>'
    html=render(item)['html']
    assert '<img' not in html and '<script>' not in html
    assert '&lt;img onerror=evil()&gt;' in html and '&lt;script&gt;evil()&lt;/script&gt;' in html
    assert 'data-scan-word-id="&quot; onclick=&quot;evil()"' in html


@pytest.mark.parametrize('flag',['financial_adoption','calculation_eligible','header_approval',
                                  'work_identity_confirmed','text_accuracy_accepted'])
def test_actual_card_never_presents_generation3_as_accepted(flag):
    obs,_,entry,record,_=damaged();item=candidate.preview(entry,record,obs)
    item['proposal'][flag]=True
    assert render(item)['html']==''


def test_foreign_source_or_unknown_schema_is_not_presented():
    obs,_,entry,record,_=damaged();item=candidate.preview(entry,record,obs)
    wrong=copy.deepcopy(item);wrong['source']['sha256']='f'*64
    assert render(wrong)['html']==''
    item['proposal']['schema']='contract-scan-table-role-proposals-v99'
    assert render(item)['html']==''
