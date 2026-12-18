"""Section periods from a separate annex are only notes on the comparison."""
import copy
import pytest
import developaid_contract_rds as rds


def example():
    contract = dict(number='TEST', date='2026-01-01')
    source = dict(sha256='a'*64, contract=contract, edition=dict(contract, kind='contract'))
    line = dict(code='3', name='Монтаж кабельных линий 6кВ', relative_unit='week',
                duration_printed=2, relative_segments=[dict(start_offset=7, end_offset=21)])
    schedule = dict(source_identity=source, calendar_state='relative', calendar_basis='relative',
                    relative_unit='week', lines=[line], columns=[1, 2, 3])
    chart = dict(sha256=source['sha256'], contract=contract, schedule=schedule)
    position = dict(number='5', name='Кабель', unit='м', quantity=5, group=dict(name='Монтаж КЛ 6 кВ'))
    estimate = dict(scope='full', positions=[position])
    annex = dict(sha256='b'*64, contract=contract, estimates=[estimate])
    fact = dict(position='5', name='Кабель', unit='м', plan_quantity=5)
    card = dict(documents=[chart, annex], fact=dict(physical_source_rows=[fact]),
                gpr=dict(preview=dict(schedule=schedule, source=source),
                         pending=[dict(source=source, state='pending_signed_confirmation')]))
    return card, annex['sha256'], estimate


def test_week_notes_do_not_activate_chart():
    args = example()
    old = copy.deepcopy(args)
    note = rds._separate_weekly_reviews(*args)[0]
    assert 'недели 2–3' in note and 'Предварительный' in note
    assert args == old


@pytest.mark.parametrize('case', ['amendment', 'contract', 'quantity', 'duplicate', 'anchor', 'active',
                                  'withdrawn', 'ambiguous', 'split', 'nonwork', 'unit'])
def test_unproved_week_stays_absent(case):
    card, sha, estimate = example()
    gpr = card['gpr']
    schedule = gpr['preview']['schedule']
    fact = card['fact']['physical_source_rows'][0]
    if case == 'amendment':
        card['documents'][1]['agreement'] = dict(number='1')
    elif case == 'contract':
        card['documents'][1]['contract'] = dict(number='OTHER', date='2026-01-01')
    elif case == 'quantity':
        fact['plan_quantity'] = 7
    elif case == 'duplicate':
        schedule['lines'] *= 2
    elif case == 'anchor':
        schedule['anchor'] = '2026-02-01'
    elif case == 'active':
        gpr['schedule'] = schedule
    elif case == 'withdrawn':
        gpr['withdrawal_sources'] = [sha]
    elif case == 'ambiguous':
        gpr['pending'] *= 2
    elif case == 'split':
        schedule['lines'][0]['relative_segments'] *= 2
    elif case == 'nonwork':
        estimate['positions'][0]['group']['name'] = 'Сопутствующие работы'
    elif case == 'unit':
        fact['unit'] = 'шт'
    assert not rds._separate_weekly_reviews(card, sha, estimate)


def _embedded():
    sha = 'a'*64
    contract = dict(number='T', date='2026-01-10')
    amendment = dict(number='1', date='2026-03-01')
    cut = '2026-05-01'
    positions = [dict(name=name, number=str(i), unit='м', quantity=3)
                 for i, name in enumerate(['=Монтаж', 'Подготовка'], 1)]
    lines = [dict(name=p['name'], code=p['number'], page=2, duration_printed=1, relative_unit='week',
                  relative_segments=[dict(start_offset=0, end_offset=i*7)]) for i, p in enumerate(positions, 1)]
    schedule = dict(relative_unit='week', calendar_basis='relative', columns=[1, 2], lines=lines)
    facts = [dict(name=p['name'], unit=p['unit'], position=p['number'], plan_quantity=p['quantity'],
                  completed_quantity=q, snapshot_date=cut) for p, q in zip(positions, [0, None])]
    evidence = dict(source=dict(sha256=sha, filename='=test.pdf'), financial_adoption=False,
                    excluded_from_active_calculation=True)
    doc = dict(sha256=sha, contract=contract, agreement=amendment)
    obs = dict(**evidence, state='pending_source_review', source_pdf_sha256=sha,
               candidate=dict(contract=contract, agreement=amendment, schedule=schedule))
    estimate = dict(scope='full', edition=amendment, positions=positions)
    return dict(documents=[doc], plan=dict(cut=cut), fact=dict(source='ks6a', cut=cut, physical_source_rows=facts),
                gpr=dict(read_observations=[obs]), estimate_discoveries=[dict(**evidence, state='pending',
                                                                              estimates=[estimate])])


def test_embedded_week_review_cannot_activate_and_keeps_unknown_and_zero():
    import io
    import openpyxl
    import developaid_contract_comparison_export as export
    card = _embedded()
    before = copy.deepcopy(card)
    result = rds.build(card)
    assert not result['available'] and not result['rows'] and card == before
    rows = result['weekly_review']
    assert [x['completed'] for x in rows] == [0, None]
    assert 'расходится' in rows[1]['note']
    book = openpyxl.Workbook()
    export._weekly_review_sheet(book, rows)
    stream = io.BytesIO()
    book.save(stream)
    sheet = openpyxl.load_workbook(stream)['Сверка ДС по неделям']
    assert sheet['E3'].value == 0 and sheet['E4'].value is None
    assert sheet['B3'].data_type == sheet['J3'].data_type == 's'


@pytest.mark.parametrize('case', ['other', 'duplicate', 'withdrawn', 'document', 'date', 'quantity', 'active'])
def test_embedded_week_rejects_unverified_pair(case):
    card = _embedded()
    state = card['gpr']
    fact = card['fact']['physical_source_rows'][0]
    if case == 'other':
        state['read_observations'][0]['source_pdf_sha256'] = 'b'*64
    elif case == 'duplicate':
        state['read_observations'] *= 2
    elif case == 'withdrawn':
        state['withdrawal_review'] = {'source': 'a'*64}
    elif case == 'document':
        card['documents'][0]['agreement'] = dict(number='2', date='2026-03-01')
    elif case == 'date':
        fact['snapshot_date'] = '2026-05-02'
    elif case == 'quantity':
        fact['plan_quantity'] = 4
    else:
        card['documents'][0]['schedule'] = {'lines': [1]}
    assert 'weekly_review' not in rds.build(card)


def test_duplicate_beds_require_distinct_slab_neighbours_and_equal_bars():
    card = _embedded()
    positions = card['estimate_discoveries'][0]['estimates'][0]['positions']
    lines = card['gpr']['read_observations'][0]['candidate']['schedule']['lines']
    facts = card['fact']['physical_source_rows']
    for rows in (positions, lines, facts):
        rows.extend(copy.deepcopy(rows))
    for i, name in enumerate(['Устройство песчаного основания t=50 мм под укладку дорожных плит',
                              'Укладка дорожных плит ПАГ-1',
                              'Устройство песчаного основания t=50мм под укладку дорожных плит',
                              'Укладка дорожных плит ПДП 2']):
        number = str(i+1)
        positions[i].update(name=name, unit='м2', number=number, group=dict(number=str(i//2+1)))
        facts[i].update(name=name, unit='м2', position=number)
        lines[i].update(name=name, code=number, relative_segments=[dict(start_offset=i//2*7, end_offset=(i//2+1)*7)])
    assert [r['code'] for r in rds._pending_weekly_review(card)] == ['1', '2', '3', '4']
    lines[0]['relative_segments'] = lines[2]['relative_segments']
    assert [r['code'] for r in rds._pending_weekly_review(card)] == [None, '2', '3', '4']


@pytest.mark.parametrize('width', [390, 1440])
def test_weekly_review_browser(width):
    from tests.test_monitor_cumulative_controls import browser_page
    rows = rds._pending_weekly_review(_embedded())
    rows[0]['work'] = '<img src=x>'
    with browser_page(width) as (page, response, errors):
        values = page.evaluate("""rows=>{
            const div=document.createElement('div');
            div.innerHTML=contractWeeklyReviewHtml(rows);
            return [div.querySelectorAll('img').length,...Array.from(div.querySelectorAll('tbody tr'),r=>r.cells[4].textContent)];
        }""", rows)
        assert values == [0, '0', '—'] and not errors


def _earlier_preview():
    card, sha, estimate = example()
    document = card['documents'][1]
    amendment = dict(number='7', date='2026-02-10')
    document.update(agreement=amendment)
    estimate.update(scope='remaining', edition=amendment)
    current = dict(date=amendment['date'], estimate_sha256=sha)
    return card, current, document, '2026-03-01'


def test_retained_base_chart_explains_missing_dates_after_amendment():
    args = _earlier_preview()
    before = copy.deepcopy(args)
    notice = rds._earlier_chart_notice(*args)
    assert '01.01.2026' in notice and 'ДС № 7 от 10.02.2026' in notice
    assert 'не выбран' in notice and args == before


@pytest.mark.parametrize('case', ['active', 'other', 'newer', 'withdrawn', 'different_revision',
                                  'duplicate', 'changed', 'removed', 'composition', 'after_cut'])
def test_old_chart_notice_requires_exact_inactive_base_preview(case):
    card, current, doc, cut = _earlier_preview()
    gpr = card['gpr']
    if case == 'active':
        current['schedule_sha256'] = 'a'*64
    elif case == 'other':
        doc['contract'] = dict(number='OTHER', date='2026-01-01')
    elif case == 'newer':
        gpr['read_observations'] = [dict(state='pending_source_review')]
    elif case == 'withdrawn':
        doc['schedule_withdrawal'] = dict(note='withdrawn')
    elif case == 'different_revision':
        doc['estimates'][0]['edition'] = dict(number='8', date=current['date'])
    elif case == 'duplicate':
        gpr['pending'] *= 2
    elif case == 'changed':
        card['documents'][0]['schedule'] = dict(lines=[])
    elif case == 'removed':
        card['documents'][0]['removed_at'] = cut
    elif case == 'composition':
        current['estimate_composition'] = dict(state='pending')
    else:
        cut = '2026-02-09'
    assert rds._earlier_chart_notice(card, current, doc, cut) is None
