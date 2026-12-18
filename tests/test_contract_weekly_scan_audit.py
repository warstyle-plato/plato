import numpy as np
import developaid_contract_weekly_scan_audit as grid
import copy
from openpyxl import Workbook
from developaid_contract_weekly_scan_audit import _weekly_code_review


def test_weekly_code_review_handles_parent_and_conflicts_without_assigning_dates():
    line = dict(code='1.2', days=14, start='2026-01-05', finish='2026-01-12')
    scan = dict(pages=[dict(page=3, rows=[line])])
    rows = [dict(number=n, name='=1+2', unit='м', contract_quantity=0) for n in ('1.2', '1.2.4', '1.20.4', '1.2.3.4')]
    before = copy.deepcopy(rows)
    book = Workbook()
    _weekly_code_review(book, scan, rows)
    sh = book.worksheets[-1]
    assert sh.max_row == 7 and sh['B4'].data_type == 's' and sh['D4'].value == 0
    assert sh['G4'].value.isoformat() == line['start'] and sh['H5'].value.isoformat() == line['finish']
    assert sh['G6'].value is sh['G7'].value is None
    scan['pages'].append(dict(page=4, rows=[line]))
    book = Workbook()
    _weekly_code_review(book, scan, rows[:1])
    assert book.worksheets[-1]['G4'].value is None and book.worksheets[-1].max_row == 4
    scan['pages'][1]['rows'] = [dict(line, code='1.2.4')]
    book = Workbook()
    _weekly_code_review(book, scan, rows[1:2])
    assert book.worksheets[-1]['G4'].value is None
    assert rows == before
    book = Workbook()
    _weekly_code_review(book, None, rows)
    _weekly_code_review(book, dict(pages=[dict(page=1, rows=[{}])]), rows)
    assert len(book.worksheets) == 1

def test_weekly_ranges_exclude_gaps_wrong_duration_and_uncertain_cells():
    dark, light, faint = [np.full((9,17), i, dtype=np.uint8) for i in (125, 255, 195)]
    assert grid._weekly_marks([light,dark,dark,light], 14) == [1,2]
    assert grid._weekly_marks([dark,light,dark], 14) is None
    assert grid._weekly_marks([dark,dark], 7) is None
    assert grid._weekly_marks([dark,faint], 7) is None
    assert grid._weekly_marks([dark,light[:3]], 7) is None


def test_unrelated_scan_or_unknown_revision_never_reaches_ocr():
    import hashlib
    import pytest
    sample = b'not a PDF'
    chart = dict(sha256=hashlib.sha256(sample).hexdigest(), scan={'card_number_found': True},
                 contract=dict(number='A', date='2026-01-01'))
    estimate = dict(sha256='a'*64, estimates=[{}], agreement={'date': '2026-02-01'},
                    contract=dict(number='B', date='2026-01-01'))
    card = dict(documents=[chart, estimate], rds_comparison=dict(available=True,
                estimate_sha256=estimate['sha256'], rows=[{}]))
    with pytest.raises(ValueError, match='документы'):
        grid.audit(card, b'other')
    with pytest.raises(ValueError, match='договор'):
        grid.audit(card, sample)
    card['documents'].append(estimate)
    with pytest.raises(ValueError, match='документы'):
        grid.audit(card, sample)
