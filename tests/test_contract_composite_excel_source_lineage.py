"""Composite Excel rows remain traceable to their own original annex PDF."""
import copy
import io

from openpyxl import load_workbook
import developaid_contract_comparison_export as export
from tests.test_contract_explicit_estimate_composition import records,listing,CUT


def workbook(table):
    raw=export.workbook({'layout':export.LAYOUT,'project':'Учебный','cut':CUT,'label':{}},table,table['rows'])
    return load_workbook(io.BytesIO(raw),data_only=False)


def test_each_composite_position_name_comment_keeps_original_pdf_annex_page_and_identity():
    table=listing(records())['rds_comparison'];before=copy.deepcopy(table)
    book=workbook(table);sheet=book.active
    found=[]
    for row in sheet:
        if row[1].comment and 'Источник позиции РДС:'in row[1].comment.text:
            found.append(row[1].comment.text)
    assert len(found)==3
    for index,text in enumerate(found,1):
        assert str(index)*64 in text and f'приложение № 1.{index}'in text
        assert 'страница 1'in text and 'индекс расчёта в PDF 0'in text
        assert f'исходный номер позиции {index}.1.1'in text
    assert table==before


def test_composite_lineage_changes_only_comments_and_keeps_all_values_and_formulas():
    table=listing(records())['rds_comparison'];old=copy.deepcopy(table)
    for row in old['rows']:row.pop('source_document')
    before,after=workbook(old),workbook(table)
    assert before.sheetnames==after.sheetnames
    for left,right in zip(before,after):
        assert list(left.values)==list(right.values)
        assert (left.max_row,left.max_column)==(right.max_row,right.max_column)


def test_single_document_export_does_not_gain_composite_lineage_comments():
    table=listing(records()[1:])['rds_comparison']
    book=workbook(table)
    assert not any(c.comment and 'Источник позиции РДС:'in c.comment.text for row in book.active for c in row)
