"""Repeated PDF attachment headings stay outside the legal contract number."""
import base64
import hashlib

import pytest
import pymupdf

import developaid_contract_documents as documents
import developaid_contract_files as files
from tests.test_contract_documents_are_read_from_their_tables import _page, _text
from test_contract_pdf_intake import project  # noqa: F401
from test_contract_pdf_intake_api import client, body, finish, PREFIX  # noqa: F401


def attachment(number='73/02.27-УЧ', day='04.03.2027', *, agreement=False):
    lines = [f'Договор подряда № {number}', 'Приложение № 8',
             f'к Договору подряда № {number}', f'от {day}']
    if agreement:
        lines.append('(в редакции Дополнительного соглашения № 1 от 21.08.2027)')
    lines.append('ГРАФИК АВАНСИРОВАНИЯ')
    doc = pymupdf.open()
    page = _page(doc)
    for index, text in enumerate(lines):
        _text(page, 40, 45 + 20*index, text)
    raw = doc.tobytes()
    doc.close()
    return raw


@pytest.mark.parametrize('number', ['73/02.27-УЧ', '74/02.27-УЧ'])
@pytest.mark.parametrize('agreement', [False, True])
def test_complete_pdf_reference_excludes_the_undated_running_header(number, agreement):
    read = documents.read(attachment(number, agreement=agreement))
    assert read['contract'] == {'number': number, 'date': '2027-03-04'}
    assert read['estimates'] == [] and read['schedule'] is None
    assert read['agreement'] == ({'number': '1', 'date': '2027-08-21'} if agreement else None)


@pytest.mark.parametrize('middle', ['Приложение № 8 к', 'к'])
def test_a_different_skipped_running_header_is_an_actionable_refusal(middle):
    text = ('Договор подряда № SIGNED-A '+middle+
            ' Договору подряда № OTHER-B от 04.03.2027')
    with pytest.raises(ValueError, match='неоднозначны'):
        documents.identity(text)
    doc = pymupdf.open()
    page = _page(doc)
    _text(page, 40, 45, text)
    raw = doc.tobytes()
    doc.close()
    with pytest.raises(files.ContractFilesProblem, match='неоднозначны'):
        files._record('a'*64, 'synthetic.pdf', raw, '2027-04-05T00:00:00+00:00')


def test_an_identical_running_header_without_an_annex_is_valid():
    read = documents.identity('Договор подряда № УЧ / 7.2 - А Б '
                              'к Договору подряда № УЧ/7.2-АБ от 04.03.2027')
    assert read['contract'] == {'number': 'УЧ/7.2-АБ', 'date': '2027-03-04'}


def test_dated_main_and_agreement_references_keep_their_existing_selection():
    text = ('Договор подряда № AGREEMENT-PARENT от 04.03.2027 '
            'Дополнительное соглашение № 2 от 05.03.2027 '
            'к Договору подряда № AGREEMENT-PARENT от 04.03.2027')
    read = documents.identity(text)
    assert read['contract'] == {'number': 'AGREEMENT-PARENT', 'date': '2027-03-04'}
    assert read['agreement'] == {'number': '2', 'date': '2027-03-05'}


def test_an_ordinary_dated_contract_may_mention_another_contract_in_its_body():
    read = documents.identity('Договор подряда № SIGNED-A от 04.03.2027 '
                              'Работы по Договору подряда № OTHER-B от 01.02.2027')
    assert read['contract'] == {'number': 'SIGNED-A', 'date': '2027-03-04'}


def test_mixed_headers_have_an_actionable_initial_preview_refusal_before_storage(project, client):
    values = body()
    doc = pymupdf.open()
    page = _page(doc)
    _text(page, 40, 45, 'Договор подряда № SIGNED-A Приложение № 8 '
                       'к Договору подряда № OTHER-B от 04.03.2027')
    _text(page, 40, 75, values['customer']['quote'])
    _text(page, 40, 95, values['contractor']['quote'])
    raw = doc.tobytes()
    doc.close()
    values.update(content_base64=base64.b64encode(raw).decode(), source_sha256=hashlib.sha256(raw).hexdigest(),
                  contract_number='OTHER-B', contract_date='2027-03-04')
    result = finish(client, client.post(PREFIX+'preview', json=values))
    assert result.status_code == 200
    payload = result.json()
    assert payload['ok'] is False and payload['status'] == 400 and 'неоднозначны' in payload['detail']
    assert not (project/'contract_pdf_sources.json').exists()
    assert not (project/'contract_documents').exists()


@pytest.mark.parametrize('row', [
    {'contract': 'OTHER-УЧ', 'contract_date': '2027-03-04'},
    {'contract': '73/02.27-УЧ', 'contract_date': '2027-03-05'},
])
def test_repaired_pdf_identity_still_refuses_another_number_or_date(row):
    read = documents.read(attachment())
    assert files._same_contract(read['contract'], row)


@pytest.mark.parametrize('found,target', [('88-УЧ-СМР', '88-УЧ-ВП'), ('89-УЧ-ОВ', '89-УЧ-Вент')])
def test_contract_work_suffixes_are_never_folded_together(found, target):
    read = documents.identity(f'Договор подряда № {found} на выполнение работ г. Москва «4» марта 2027 г.')
    assert read['contract'] == {'number': found, 'date': '2027-03-04'}
    assert files._same_contract(read['contract'], {'contract': target, 'contract_date': '2027-03-04'})


def test_number_punctuation_and_spaces_are_kept_in_an_ordinary_reference():
    read = documents.identity('Договор подряда № УЧ / 7.2 - А Б от 04.03.2027')
    assert read['contract'] == {'number': 'УЧ / 7.2-А Б', 'date': '2027-03-04'}


def test_general_contract_reference_is_not_the_agreement_dateline():
    text = ('Дополнительное соглашение № 7 к Договору генерального подряда № УЧ-42 '
            'от 12.08.2024 г. Москва «19» марта 2025 года')
    expected = dict(contract=dict(number='УЧ-42', date='2024-08-12'),
                    agreement=dict(number='7', date='2025-03-19'))
    assert documents.identity(text) == expected
    assert documents.identity(text.split(' г. Москва')[0])['agreement']['date'] is None
    annex = ('Приложение № 3.2 к Договору генерального подряда № УЧ-42 от 12 августа 2024 '
             'в редакции Дополнительного соглашения № 7 от 19.03.2025')
    assert documents.identity(annex) == expected
    with pytest.raises(documents.ContractHeaderAmbiguity):
        documents.identity('Договор генерального подряда № УЧ-43 ' + annex)


def _short_amendment(reference='Т-12 от 02.03.2026', dateline='г. Москва «08» апреля 2026 года'):
    return (f'Договор подряда № Т-12 от 02.03.2026\nДополнительное соглашение № 2\n'
            f'к Договору № {reference}\n{dateline}\n'
            'Стороны заключили соглашение к Договору подряда № Т-12 от 02.03.2026. Срок до 30.12.2026.')


def test_short_amendment_title_reads_city_date_before_body_reference():
    result = documents.identity(_short_amendment())
    assert result['contract'] == dict(number='Т-12', date='2026-03-02')
    assert result['agreement'] == dict(number='2', date='2026-04-08')


@pytest.mark.parametrize('reference', ['Т-13 от 02.03.2026', 'Т-12 от 03.03.2026',
                                       'Т - 13 от 02.03.2026г.', 'Т-12 без даты'])
def test_short_reference_must_agree_with_contract(reference):
    with pytest.raises(documents.ContractHeaderAmbiguity):
        documents.identity(_short_amendment(reference))


@pytest.mark.parametrize('dateline', ['', 'г. Москва 31.04.2026', 'Оплачено 02.04.2026',
                                      'г. Москва Оплачено 02.04.2026', 'г.\nОплачено 02.04.2026'])
def test_short_amendment_does_not_borrow_another_date(dateline):
    assert documents.identity(_short_amendment(dateline=dateline))['agreement']['date'] is None


def test_short_amendment_needs_a_full_reference_and_accepts_other_city():
    title = _short_amendment(dateline='г. Санкт-Петербург 08.04.2026')
    assert documents.identity(title)['agreement']['date'] == '2026-04-08'
    short_only = title.splitlines()[1:4]
    assert documents.identity(' '.join(short_only))['agreement']['date'] is None


def test_short_reference_spaced_number_and_year_suffix():
    title = _short_amendment('Т - 12 от 02.03.2026г.')
    assert documents.identity(title)['agreement']['date'] == '2026-04-08'
