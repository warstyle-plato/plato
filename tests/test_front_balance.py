from datetime import date
from developaid_schedule_weighted_forecast import calculate,front_balance
def run(cut='2026-12-29',target='2027-09-30'):
    rows=[dict(id=k,weight=1,object='К3',group='Сети',name='Вода',start='2026-09-20',
               end='2027-03-20',source_date='2026-12-17',progress=p,origin='weekly_gpr')
          for k,p in [('A',.57),('B',0),('C',1)]]
    history={'A':[(date(2026,11,6),.55,'weekly_gpr'),(date(2026,12,17),.57,'weekly_gpr')]}
    w=calculate(rows,cut,target=target,history=history)
    return front_balance(rows,w) if w.get('known_weight') else None
def test_real_rate_partial():
    f=run()
    a,b=f['groups']['Сети']
    assert a['observed']=='2029-05-29' and a['observed_pp']>0
    assert b['needs_start'] and b['observed'] is None and b['observed_pp'] is None
    assert f['post_rnv'] is None
def test_no_backfill():
    assert run(target='2026-12-01')['groups']['Сети'][0]['observed_pp'] is None
def test_stale_and_future():
    assert not run('2027-02-28') and not run('2026-12-01')
def test_no_drift_of_missing_start():
    for cut in ['2026-12-24','2026-12-29']:
        assert run(cut)['groups']['Сети'][1]['observed'] is None


def test_partial_group_has_no_range_even_if_one_rate_is_known():
    line = run()['details'][1]
    assert 'уточнить старт' in line and 'недостаточно данных' in line
    assert '29.05.2029' not in line


def test_complete_group_and_unmapped_gap():
    rows = [dict(id=k, weight=1, group='Сети', start='2026-09-20',
                 end='2027-03-20', source_date='2026-12-17', progress=p, origin='weekly_gpr')
            for k, p in [('A', .57), ('B', .6)]]
    history = {r['id']: [(date(2026,11,6),.55,'weekly_gpr'),
                        (date(2026,12,17),r['progress'],'weekly_gpr')] for r in rows}
    w = calculate(rows, '2026-12-29', history=history)
    line = front_balance(rows,w)['details'][1]
    assert '–29.05.2029' in line
    w['gaps'] = [dict(id='unknown')]
    assert '29.05.2029' not in front_balance(rows,w)['details'][1]


def test_report_unknown_rnv_and_same_explanation():
    from test_gpr_exec_independent_mo import fixture
    import developaid_management_report as report
    v = fixture()
    f = run()
    v['gantt']['readiness']['weighted_construction_forecast']['front_balance'] = f
    assert report._executive_schedule(v)['rnv_forecast'] is None
    tile = next(a for a in report.tiles(v) if a.get('gpr_role') == 'forecast')
    assert all(line in tile['details'] for line in f['details'])


def test_compact_warning_and_full_explanation_in_both_sections():
    from lxml import html
    from test_gpr_exec_independent_mo import fixture
    import developaid_reports_results as results

    value = fixture()
    weighted = value['gantt']['readiness']['weighted_construction_forecast']
    weighted['start_warning'] = 'Уточнить дату старта.'
    fronts = weighted['front_balance']
    views = results.sections(value)
    for section in ('report', 'gpr'):
        root = html.fragment_fromstring(views[section]['html'], create_parent='div')
        card = root.xpath(".//*[@data-gpr-role='forecast']")[0]
        note = card.xpath('./div[@class="n"]')[0].text
        assert len(note) < 180 and 'Не РНВ' in note and 'Старт работ не подтверждён' in note
        assert 'Положительный темп у 0 из 1.' in note
        explanation = card.xpath('./details[not(@open)]')[0].text_content()
        assert fronts['short'] in explanation
        assert all(line in explanation for line in fronts['details'])
