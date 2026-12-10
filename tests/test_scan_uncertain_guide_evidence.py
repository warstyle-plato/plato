"""A damaged column guide is visible uncertainty, never a work quantity."""
import copy
import io
import json

import pytest
from openpyxl import Workbook, load_workbook

import developaid_contract_scan_table_candidate as candidate
import developaid_contract_scan_table_observations as tables
import developaid_contract_scan_table_roles as roles
import developaid_contract_scan_table_review as review
from tests.test_scan_caption_guide_unit_candidate import owned, reseal_candidate
from tests.test_scan_caption_guide_membership import extra


def damaged(confidence=20):
    obs,geom=owned(guide='incomplete')
    # One WORD crosses both a column edge and the guide's bottom line. Its
    # numeral is not permission to assign it to either cell or to a work.
    extra(obs,'9',[290,125,310,152],confidence)
    record={'sha256':'a'*64,'pages':1,'filename':'OWNED.pdf','scan':{}}
    entry=candidate.construct(obs,geom)
    assert candidate.validate(entry,record,obs)==entry
    row=next(row for row in entry['proposal']['rows'] if row['source_H_stroke_pair']==[1,2])
    return obs,geom,entry,record,row


@pytest.mark.parametrize('confidence',[0,20,99])
def test_unsafe_guide_has_full_contact_evidence_and_no_work_values(confidence):
    obs,geom,entry,record,row=damaged(confidence)
    annotation=row['header_annotation']
    assert row['kind']=='header_annotation' and annotation['state']=='uncertain'
    assert annotation['reason']=='source_cell_contacts_unresolved'
    assert all(c['ordinal'] is None for c in annotation['columns'])
    assert annotation['columns'][0]['source_word_ids']==[]
    assert all(f['state']=='unknown' and f['value'] is None and f['printed_decimal'] is None
               and not f['source_word_ids'] for f in row['fields'].values())
    assert row['calculation_eligible'] is False and row['financial_adoption'] is False
    crossing=next(e for e in annotation['uncertainty_evidence'] if e['word']==obs['words'][-1])
    assert crossing['unique_cell_index'] is None
    assert len(crossing['intersected_cell_indices'])==2
    assert crossing['reasons']==['no_unique_closed_cell_ownership','unsafe_source_cell']
    conservation=entry['proposal']['word_conservation']
    assert obs['words'][-1]['id'] in conservation['unresolved_body_ids']
    assert obs['words'][-1]['id'] not in conservation['annotation_source_ids']
    categories=[set(conservation['header_source_ids']),set(conservation['annotation_source_ids']),
        set(conservation['unresolved_body_ids']),{wid for one in entry['proposal']['rows']
        for field in one['fields'].values() for wid in field['source_word_ids']}]
    assert set.union(*categories)=={w['id'] for w in obs['words']}
    assert sum(map(len,categories))==len(obs['words'])


@pytest.mark.parametrize('kind',['omit','quote','native_group','confidence','cell_bool','owner',
                                 'reason','upgrade','ordinal','quantity'])
def test_resealed_uncertain_evidence_cannot_drop_or_upgrade_source(kind):
    obs,geom,entry,record,row=damaged()
    annotation=row['header_annotation'];evidence=annotation['uncertainty_evidence']
    crossing=next(e for e in evidence if e['unique_cell_index'] is None)
    if kind=='omit':evidence.remove(crossing)
    elif kind=='quote':crossing['word']['text']='1'
    elif kind=='native_group':crossing['word']['ocr_identity'][1]=False
    elif kind=='confidence':crossing['word']['confidence']=100
    elif kind=='cell_bool':crossing['intersected_cell_indices'][0]=True
    elif kind=='owner':crossing['unique_cell_index']=crossing['intersected_cell_indices'][0]
    elif kind=='reason':crossing['reasons']=[]
    elif kind=='upgrade':
        annotation['state']='incomplete';annotation.pop('uncertainty_evidence')
        annotation['reason']='first_column_unresolved_no_ordinal_invented'
    elif kind=='ordinal':annotation['columns'][0]['ordinal']=1
    else:row['fields']['quantity'].update(value=4.0,printed_decimal='4',state='proposed')
    reseal_candidate(entry)
    with pytest.raises(tables.TableProblem):candidate.validate(entry,record,obs)


def test_uncertain_guide_validation_uses_stored_references_not_the_guide_parser(monkeypatch):
    obs,geom,entry,record,row=damaged()
    monkeypatch.setattr(candidate,'_guide_annotations',lambda *a,**k:pytest.fail('Reclassified stored guide'))
    assert candidate.validate(entry,record,obs)==entry


def test_common_excel_review_writer_keeps_uncertain_guide_and_all_raw_contacts():
    from developaid_contract_comparison_export import _text
    obs,geom,entry,record,row=damaged()
    book=Workbook();book.remove(book.active)
    review.append_review_sheet(book,[candidate.preview(entry,record,obs)],text=_text,problem=ValueError)
    sheet=book[review.TITLE]
    cells=[c for values in sheet for c in values if isinstance(c.value,str)
           and c.value.startswith('Возможная разметка граф')]
    assert len(cells)==1
    note=json.loads(cells[0].comment.text)
    assert note['header_annotation']==row['header_annotation']
    stream=io.BytesIO();book.save(stream)
    reopened=load_workbook(io.BytesIO(stream.getvalue()),data_only=False)
    actual=reopened[review.TITLE][cells[0].coordinate]
    assert actual.value==cells[0].value and actual.data_type=='s'
    assert json.loads(actual.comment.text)==note


def test_ordinary_generation_remains_byte_equal_after_uncertain_candidate():
    obs,geom,_,_,_=damaged()
    before=tables._seal(obs,geom,roles.build_pending(obs,geom))
    candidate.construct(obs,geom)
    after=tables._seal(obs,geom,roles.build_pending(obs,geom))
    assert tables._canonical(before)==tables._canonical(after)
