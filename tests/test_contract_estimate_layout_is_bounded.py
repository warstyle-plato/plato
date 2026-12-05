"""RDS layout refuses excess work before pair/region/cell work or cache output."""
import copy
import hashlib
import json
from types import SimpleNamespace

import pytest
import developaid_contract_documents as D


def limits(monkeypatch, **values):
    monkeypatch.setattr(D, '_ESTIMATE_LAYOUT_LIMITS', {**D._ESTIMATE_LAYOUT_LIMITS, **values})


def never(*args, **kwargs):
    raise AssertionError('Work happened after its resource bound.')


class Coordinate(float):
    def __sub__(self, value):
        raise AssertionError('A topology pair was inspected before its bound.')


@pytest.mark.parametrize('kind,cap', [('segments', 5), ('topology_work', 8)])
def test_rule_and_pair_counts_are_checked_before_comparing_coordinates(monkeypatch, kind, cap):
    x = Coordinate(0)
    monkeypatch.setattr(D, '_rules', lambda page: ([(x, x, x)]*3, [(x, x, x)]*3))
    monkeypatch.setattr(D, '_words', never)
    limits(monkeypatch, **{kind: cap})
    with pytest.raises(D.EstimateLayoutLimit) as caught:
        D._estimate_grid(object())
    assert caught.value.kind == kind
    assert caught.value.observed == (6 if kind == 'segments' else 9)


def test_region_count_refuses_before_word_extraction(monkeypatch):
    monkeypatch.setattr(D, '_rules', lambda page: ([(i*20, 0, 5) for i in range(3)], []))
    monkeypatch.setattr(D, '_words', never)
    limits(monkeypatch, regions=2)
    with pytest.raises(D.EstimateLayoutLimit) as caught:
        D._estimate_grid(object())
    assert caught.value.kind == 'regions' and caught.value.observed == 3


@pytest.mark.parametrize('kind,cap', [('words', 2), ('region_word_work', 5)])
def test_region_text_work_refuses_before_accessing_word_coordinates(monkeypatch, kind, cap):
    monkeypatch.setattr(D, '_rules', lambda page: ([(0, 0, 10), (20, 0, 10)], []))
    monkeypatch.setattr(D, '_words', lambda page: [object()]*3)
    limits(monkeypatch, **{kind: cap})
    with pytest.raises(D.EstimateLayoutLimit) as caught:
        D._estimate_grid(object())
    assert caught.value.kind == kind


@pytest.mark.parametrize('kind,cap', [('columns', 2), ('rows', 3), ('cells', 11)])
def test_rds_grid_bounds_refuse_before_words_or_cell_allocation(monkeypatch, kind, cap):
    rules = ([(y, 0, 30) for y in range(0, 50, 10)], [(x, 0, 40) for x in range(0, 40, 10)])
    monkeypatch.setattr(D, '_words', never)
    limits(monkeypatch, **{kind: cap})
    with pytest.raises(D.EstimateLayoutLimit) as caught:
        D._Grid(object(), rules=rules, estimate_limits=True)
    assert caught.value.kind == kind


def test_other_grid_callers_do_not_acquire_rds_resource_policy(monkeypatch):
    rules = ([(y, 0, 30) for y in (0, 10, 20)], [(x, 0, 20) for x in (0, 10, 20)])
    monkeypatch.setattr(D, '_words', lambda page: [])
    limits(monkeypatch, columns=0, rows=0, cells=0, words=0)
    grid = D._Grid(object(), rules=rules)
    assert len(grid.cells) == 2 and len(grid.cells[0]) == 2


def test_row_word_work_is_checked_before_word_assignment(monkeypatch):
    rules = ([(y, 0, 30) for y in range(0, 50, 10)], [(x, 0, 40) for x in range(0, 40, 10)])
    monkeypatch.setattr(D, '_words', lambda page: [object()]*3)
    limits(monkeypatch, row_word_work=11)
    with pytest.raises(D.EstimateLayoutLimit) as caught:
        D._Grid(object(), rules=rules, estimate_limits=True)
    assert caught.value.kind == 'row_word_work' and caught.value.observed == 12


def test_disabling_the_pair_bound_fails_its_counterexample(monkeypatch):
    monkeypatch.setattr(D, '_rules', lambda page: ([(0, 0, 20), (10, 0, 20)],
                                                [(0, 0, 10), (10, 0, 10)]))
    monkeypatch.setattr(D, '_words', lambda page: [])
    limits(monkeypatch, topology_work=3)
    def requires_refusal():
        try:
            D._estimate_grid(object())
        except D.EstimateLayoutLimit:
            return
        raise AssertionError('The unbounded topology was silently accepted.')
    requires_refusal()
    monkeypatch.setattr(D, '_estimate_layout_bound', lambda *args: None)
    with pytest.raises(AssertionError, match='silently accepted'):
        requires_refusal()


@pytest.mark.parametrize('reader', [17, 18])
@pytest.mark.parametrize('stage', [False, True])
def test_resource_refusal_never_returns_or_publishes_a_partial_refresh(monkeypatch, tmp_path, reader, stage):
    import developaid_contract_files as files
    from tests.test_contract_native_nine_column_estimate import native_pdf
    raw = native_pdf(); sha = hashlib.sha256(raw).hexdigest()
    folder = tmp_path/('c'*64); folder.mkdir()
    (folder/(sha+'.pdf')).write_bytes(raw)
    record = {'sha256': sha, 'filename': 'OWNED.pdf', 'reader': reader, 'uploaded_at': '2026-03-01',
        'estimates': [{'positions': [{'number': '1'}], 'totals': [{'kind': 'overall'}], 'reader_version': 3}],
        'estimate_composition': {'reader_version': 1, 'declarations': []}, 'contract': {'number': 'OLD'},
        'price': {'candidates': [{'amount': 42}]}, 'terms': {'source': 'retained'},
        'signature_evidence': {'state': 'unknown'}, 'gpr_pending': True,
        'price_reader_provenance': {'state': 'retained'}, 'removed_at': '2026-03-02'}
    old = copy.deepcopy(record); original = json.dumps(record).encode()
    (folder/(sha+'.json')).write_bytes(original)
    monkeypatch.setattr(files, '_publish_reread', never)
    limits(monkeypatch, segments=1)
    with pytest.raises(files.ContractFilesProblem, match='предел безопасного разбора'):
        files._reread(folder, sha, record, verified_bytes=raw, _stage=stage)
    assert record == old and (folder/(sha+'.json')).read_bytes() == original
    assert (folder/(sha+'.pdf')).read_bytes() == raw
