import pytest
import developaid_contract_documents as documents


def test_lift_contract_and_annex_require_a_dated_reference():
    running = 'Договор № УЧ-42 от «11» мая 2027 года'
    title = 'на поставку и монтаж лифтового оборудования № УЧ-42'
    first = running+' Страница 1 Договор '+title+' г. Москва «11» мая 2027 года'
    annex = 'Приложение № 2.2. к Договору '+title+' от 11.05.2027'
    for text in (first, annex, annex.replace('2.2.', '3')):
        assert documents.identity(text)['contract'] == dict(number='УЧ-42', date='2027-05-11')
    for text in (running, title, annex.split(' от ')[0], annex.replace('11.05', '32.05')):
        assert documents.identity(text)['contract'] is None
    for text in (first.replace('УЧ-42', 'УЧ-43', 1), first.replace('11', '10', 1),
                 annex+' '+annex.replace('УЧ-42', 'УЧ-44')):
        with pytest.raises(documents.ContractHeaderAmbiguity):
            documents.identity(text)


def test_six_printed_roles_require_identified_full_annex_and_tax_headers():
    from types import SimpleNamespace
    row = ['№ п/п', 'Наименование работ и затрат', 'Ед. изм.', 'Кол-во',
           'Цена за ед. изм., руб. в т. ч. НДС', 'Стоимость., руб., в т. ч. НДС']
    grid = SimpleNamespace(columns=list(range(7)), cells=[row])
    assert documents._six_header(grid, 'full', None, contract_annex=True) == 0
    assert documents._six_header(grid, 'full', None) is None
    assert documents._six_header(grid, 'accepted', None, contract_annex=True) is None
    row[4], row[5] = row[5], row[4]
    assert documents._six_header(grid, 'full', None, contract_annex=True) is None
