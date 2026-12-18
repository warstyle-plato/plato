"""One-page amount-only annexes with reconciled parent rows."""
import pymupdf as pm
import pytest

import developaid_contract_documents as reader
from tests.test_contract_native_nine_column_estimate import _font, _text


def sample(parent='15', total='15', second='1.2.', qty='2', title='на выполненные и принятые работы'):
    doc = pm.open()
    page = doc.new_page(width=850, height=800)
    page.insert_font(fontname='cyr', fontfile=_font())
    _text(page, 40, 35, 'Приложение № 3. Расчет договорной стоимости '+title)
    _text(page, 40, 60, 'К дополнительному соглашению № 7 от 01.05.2026')
    xs = [20, 40, 160, 370, 430, 490, 730, 755]
    for y in range(100, 201, 20):
        page.draw_line((xs[0], y), (xs[-1], y))
    for x in xs:
        page.draw_line((x, 100), (x, 200))
    rows = [['Номер по Расчету', 'Наименование работ', 'Ед. изм.', 'Кол-во', 'Стоимость всего, руб., в т.ч. НДС'],
            ['1', 'Группа', 'комплекс', '1', parent], ['1.1.', 'А', 'шт', '1', '15'],
            [second, 'Б', 'шт', qty, '0'], ['', 'ВСЕГО ПО ОБЪЕКТУ', '', '', total]]
    for n, row in enumerate(rows):
        for x, value in zip(xs[1:], row):
            if value:
                _text(page, x+2, 114+n*20, value)
    raw = doc.tobytes()
    doc.close()
    return raw


@pytest.mark.parametrize('title,scope', [('на выполненные и принятые работы', 'accepted'),
                                         ('на завершение работ', 'remaining')])
def test_parent_kept_once_as_structure_without_invented_price(title, scope):
    estimate, = reader.read(sample(title=title))['estimates']
    assert estimate['scope'] == scope
    assert [r['number'] for r in estimate['positions']] == ['1.1', '1.2']
    assert all(r['unit_price']['total'] is None for r in estimate['positions'])
    assert estimate['positions'][1]['amount']['total'] == 0
    assert estimate['structure'][0]['number'] == '1'
    assert estimate['source_notes'][0]['cells'][9] == '15'
    assert estimate['totals'][0]['amount'] == 15
    assert not estimate['warnings']


@pytest.mark.parametrize('case', [dict(parent='19'), dict(total='14'), dict(second='1.1.'),
                                  dict(second='3.2'), dict(qty=''), dict(title='')])
def test_reject_incomplete_or_unreconciled_annex(case):
    assert not reader.read(sample(**case))['estimates']


def test_only_unread_single_page_annex_needs_a_new_pass():
    import developaid_contract_estimate_discovery as discovery

    options = dict(max_pages=10, estimate_reader=1, composition_reader=1)
    for pages, found in [(1, []), (2, []), (1, [1])]:
        layout = discovery.native_coverage(b'pdf', pages, [1], found, 1, 1)
        record = dict(pages=pages, sha256=layout['source_pdf_sha256'])
        record['estimate_layout'] = discovery.bound_layout(record, layout)
        assert discovery.current(record, **options)
        del record['estimate_layout']['subtotal_header_version']
        assert discovery.current(record, **options) == (pages > 1 or bool(found))
        record['estimate_layout']['subtotal_header_version'] = 2
        with pytest.raises(discovery.DiscoveryProblem):
            discovery.current(record, **options)
