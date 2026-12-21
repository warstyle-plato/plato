import pytest
from tests.test_contract_scan_header_is_confirmed import card, ocr, scan_pdf, ROW  # noqa: F401

from developaid_contract_termination_hint import accepted_hint


def record():
    def entry(n, money):
        return (f'- по акту о приемке выполненных работ (форма № КС-2) № {n} от 10.04.2025, '
                f'справке о стоимости выполненных работ и затрат (форма № КС-3) № {n} '
                f'от 10.04.2025 на сумму {money} рублей, в т. ч. НДС 20%')

    text = ('2.2. Подрядчиком выполнены и предъявлены, а Генподрядчиком приняты работы на '
            'общую сумму 3 000 (Три тысячи) рублей 01 копейка, в т. ч. НДС 20%, в том числе: '
            + entry(1, '1 000,01') + '; ' + entry(2, '2 000,00') + '. 2.3. Удержание')
    return dict(contract=dict(date='2025-01-01'), scan=dict(page=1, confirmed_at='2025-04-12',
                kind='termination', termination_date='2025-04-10', text=text))


def test_hint_needs_confirmed_termination_and_balanced_breakdown():
    doc = record()
    doc['scan']['text'] = doc['scan']['text'].replace('№ 1 от', '№ | от', 1)
    assert accepted_hint(doc) == dict(kopecks=300001, count=2, page=1, clause='2.2')
    for change in [dict(kind='act'), dict(page=2), dict(confirmed_at=None),
                   dict(termination_date='2025-04-09')]:
        assert accepted_hint(dict(doc, scan=dict(doc['scan'], **change))) is None


@pytest.mark.parametrize('before,after', [
    ('01 копейка', '02 копейки'), ('2 000,00', '2 000,01'), ('№ 2 от', '№ 1 от'),
    ('2.2.', '2.2. 2.2.'), ('2.3.', 'дополнительно 500 рублей. 2.3.'),
    ('10.04.2025', '31.04.2025'), ('приняты работы', 'перечислены средства'),
    ('КС-3) № 1', 'КС-3) № 7'), ('20%;', '22%;')])
def test_ambiguous_or_unbalanced_clause_is_not_shown(before, after):
    doc = record()
    doc['scan']['text'] = doc['scan']['text'].replace(before, after)
    assert accepted_hint(doc) is None


def test_only_hint_reaches_reopened_card_at_effective_date(card, ocr):
    import developaid_contract_files as files
    ocr['pages'] = ['Договор подряда № 12-ТСТ от 01.09.2025\n' +
                    record()['scan']['text'].replace('10.04.2025', '10.11.2025')]
    sha = files.store('Учебный', ROW, 'акт.pdf', scan_pdf())['sha256']
    values = dict(contract_number=ROW['contract'], contract_date=ROW['contract_date'],
                  termination_date='2025-11-11')
    files.confirm_scan('Учебный', ROW, sha, 'termination', values, '2025-11-11')
    assert 'termination' not in files.listing('Учебный', ROW['id'], '2025-11-10')['control']
    result = files.listing('Учебный', ROW['id'], '2025-11-11')
    assert result['control']['termination']['accepted_hint']['kopecks'] == 300001
    assert 'text' not in next(d for d in result['documents'] if d['sha256'] == sha)['scan']
    assert result['fact']['total'] is None
