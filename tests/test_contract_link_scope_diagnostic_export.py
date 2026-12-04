"""The native workbook retains the link's unknown floor scope, without new math."""
import copy
import io

from openpyxl import load_workbook

import developaid_contract_rds as rds
import developaid_contract_comparison_export as export
from tests.test_contract_rds_projection import edition, card, statement, CUT

NOTE = 'В одном документе этажи не указаны. Совпадение полного состава этажей не подтверждено.'


def projected_pair():
    source = edition()
    baseline = card([copy.deepcopy(source)], statement())
    source['estimates'][0]['links']['positions'][0]['scope_diagnostic'] = NOTE
    projected = card([source], statement())
    return baseline, projected


def test_scope_diagnostic_changes_only_the_source_comment_of_the_position():
    baseline, projected = projected_pair()
    old, new = baseline['rds_comparison']['rows'][0], projected['rds_comparison']['rows'][0]
    assert new['comments']['name'] == NOTE
    def without_scope_note(value):
        # The physical provenance carries its original binding as well.
        if isinstance(value, dict):
            return {key:without_scope_note(item) for key,item in value.items()
                    if key != 'scope_diagnostic'}
        if isinstance(value, list):
            return [without_scope_note(item) for item in value]
        return value
    assert without_scope_note({k:v for k,v in old.items() if k != 'comments'}) == \
        without_scope_note({k:v for k,v in new.items() if k != 'comments'})
    assert {k:v for k,v in old['comments'].items() if k != 'name'} == {
        k:v for k,v in new['comments'].items() if k != 'name'}
    before = copy.deepcopy(projected)
    assert rds.build(projected) == projected['rds_comparison']
    assert projected == before


def test_native_excel_keeps_the_unknown_scope_note_on_the_same_position():
    _, cached = projected_pair()
    cached['ok'] = True
    contract = 'c' * 64
    binding = export.bind_snapshot('Учебный проект', CUT, contract, cached, {})
    cached['comparison_export'] = binding
    meta, comparison, rows = export.select_snapshot(
        cached, 'Учебный проект', CUT, contract, binding['revision'], binding['row_tokens'])
    before = copy.deepcopy(cached)
    raw = export.workbook(meta, comparison, rows)
    sheet = load_workbook(io.BytesIO(raw)).active
    position = next(row for row in sheet if row[0].value == '1')
    assert NOTE in position[1].comment.text
    assert cached == before
