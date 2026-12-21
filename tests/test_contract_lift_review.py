import copy
import hashlib
import pymupdf
from developaid_contract_lift_review import preview


def _source(folder, title):
    with pymupdf.open() as pdf:
        page = pdf.new_page()
        page.insert_font(fontname='test', fontbuffer=pymupdf.Font('helv').buffer)
        page.insert_text((20, 30), title, fontname='test', fontsize=7)
        data = pdf.tobytes()
    sha = hashlib.sha256(data).hexdigest()
    (folder / (sha + '.pdf')).write_bytes(data)
    return dict(sha256=sha, pages=1)


def test_preview_requires_three_matching_originals_and_never_allocates(tmp_path):
    title = 'на поставку и монтаж лифтового оборудования № УЧ-42'
    base = 'Договор № УЧ-42 от «11» мая 2027 года Договор '+title+' г. Москва «11» мая 2027 года'
    annex = 'Приложение № 2.2. к Договору '+title+' от 11.05.2027'
    docs = [_source(tmp_path, t) for t in (base, annex, annex.replace('2.2.', '3'))]
    label = '(Л9.8) в Корпусе 9'
    position = dict(number='12', unit='комплекс', quantity=1, name=(
        'Монтаж, пуско-наладочных работ, полного технического освидетельствования и '
        'получение декларации соответствия пассажирского лифта ' + label + ':'))
    bar = dict(start='2027-01-01', finish='2027-01-05')
    lines = [dict(code='12.' + suffix, name=name + ' ' + label, bar=bar, date_precision='chart_marks',
                  parent='12.6' if suffix.startswith('6.') else '12', **bar) for suffix, name in (
        ('5', 'Сборка каркаса кабины в шахте, монтаж направляющих противовесов лифт'),
        ('6.1', 'Пуск лифта в режиме "Ревизия" лифт'),
        ('6.2', 'Выполнение пуско-наладочных работ лифта'),
        ('7', 'Выполнение полного технического освидетельствования и получение декларации соответствия лифта'))]
    lines.append(dict(code='12.5, повтор', printed='12.5', name='Монтаж оборудования (по заявке)', parent='12'))
    schedule = dict(lines=lines, unfit={'12.5, повтор':'нет полосы'})
    candidate = dict(contract=dict(number='УЧ-42', date='2027-05-11'), schedule=schedule)
    flags = dict(financial_adoption=False, excluded_from_active_calculation=True)
    read = dict(state='pending_source_review', source=docs[2], source_pdf_sha256=docs[2]['sha256'],
                candidate=candidate, **flags)
    estimate = dict(annex='2.2', scope='full', positions=[position])
    discovery = dict(source=docs[1], state='pending', estimates=[estimate], **flags)
    card = dict(documents=docs, plan=dict(cut='2027-06-01'), estimate_discoveries=[discovery],
                gpr=dict(cut='2027-06-01', read_observations=[read]))
    before = copy.deepcopy(card)
    rows = preview(card, [tmp_path])
    assert card == before
    assert len(rows) == 1 and len(rows[0]['steps']) == 3
    assert all(x['share'] is None and x['status'] == 'scope_review' for x in rows[0]['steps'])
    assert 'две строки 12.5' in rows[0]['question']
    for key in ('withdrawal_sources', 'preview', 'source', 'schedule', 'pending'):
        assert not preview(dict(card, gpr={**card['gpr'], key: True}), [tmp_path])
    assert not preview(dict(card, estimate_discoveries=[discovery, discovery]), [tmp_path])
    assert not preview(card, [tmp_path, tmp_path])
    for invalid in ({}, {'code': None}, {'code': ' '}, {'code': []}, lines[0]):
        test_card = copy.deepcopy(card)
        test_card['gpr']['read_observations'][0]['candidate']['schedule']['lines'].append(invalid)
        assert not preview(test_card, [tmp_path])
    other = _source(tmp_path, annex.replace('УЧ-42', 'УЧ-43'))
    assert not preview(dict(card, documents=[other, *docs[1:]]), [tmp_path])
    (tmp_path / (docs[1]['sha256'] + '.pdf')).write_bytes(b'changed')
    assert not preview(card, [tmp_path])
