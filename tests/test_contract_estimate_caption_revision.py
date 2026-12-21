import pymupdf
import pytest

import developaid_contract_documents as documents
from tests.test_contract_documents_are_read_from_their_tables import estimate_pdf, _text


@pytest.mark.parametrize('y, amendment, accepted', [
    (52, 'в редакции Дополнительного осглашения № 4 от 03.02.2025', True),
    (83, 'в редакции Дополнительного осглашения № 4 от 03.02.2025', False),
    (52, 'в редакции Дополнительного осглашения № 4 от 31.02.2025', False),
    (52, 'в редакции Дополнительного осглашения № 4 от 03.02.2024', False),
    (52, 'в редакции Дополнительного осглашения № 4', False),
])
def test_revision_typo_requires_a_dated_printed_heading(y, amendment, accepted):
    title = ('Приложение № 1.2 к Договору подряда № 77-Т от 01.01.2025', '',
             'Расчет договорной стоимости на завершение работ')
    with pymupdf.open(stream=estimate_pdf(title=title), filetype='pdf') as doc:
        _text(doc[0], 40, y, amendment)
        result = documents.read(doc.tobytes(), native_only=True)
    expected = {'number': '4', 'date': '2025-02-03'} if accepted else None
    assert result['agreement'] == result['estimates'][0]['edition'] == expected


def test_table_note_cannot_supply_a_remaining_scope_for_revision():
    title = ('Приложение № 1.2 к Договору подряда № 77-Т от 01.01.2025',
             'в редакции Дополнительного осглашения № 4 от 03.02.2025',
             'Расчет договорной стоимости на дополнительные работы')
    with pymupdf.open(stream=estimate_pdf(title=title), filetype='pdf') as doc:
        _text(doc[0], 40, 750, 'на завершение работ')
        result = documents.read(doc.tobytes(), native_only=True)
    assert result['agreement'] is None
    assert result['estimates'][0]['edition'] is None


def test_wrapped_cost_note_is_not_a_second_total_and_keeps_the_original_cells():
    state = dict(positions=[], totals=[], section=None, group=None, headings={}, untitled=None)
    total = ['', 'ИТОГО', '', '', '', '', '', '', '', '100']
    note = ['1. В', 'итоговой стоимости учтено', 'оборудование', 'на сумму',
            '10 руб.', '', '', '', '', '']
    documents._estimate_rows([total, note], 1, state, [], retain_notes=True)
    assert [t['amount'] for t in state['totals']] == [100]
    assert state['source_notes'][0]['cells'] == note
    assert state['source_notes'][0]['state'] == 'untyped_source_note'
    documents._estimate_rows([total[:-1]+['']], 2, state, [], retain_notes=True)
    assert [t['amount'] for t in state['totals']] == [100, None]
