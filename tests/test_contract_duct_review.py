import developaid_contract_rds as rds


def test_duct_routes_need_two_verified_bars_for_the_same_building():
    position = dict(number='4.1.1', name='Воздуховоды из оцинкованной стали 200 мм', unit='пог. м',
                    section='Раздел 4. Монтаж системы вентиляции и противодымной защиты. Корпус 3')
    title = '4. Монтаж систем вентиляции и противодымной защиты в Корпусе 3:'
    lines = []
    for index, route in enumerate(('вертикали', 'кровля'), 1):
        bar = dict(start=f'2027-0{index}-01', finish=f'2027-0{index}-05')
        lines.append(dict(code=f'4.{index}', parent='4', page=1, **bar, bar=bar,
                          name=f'Прокладка воздуховодов в изоляции ({route})'))
    preview = [dict(x, section=title) for x in lines]
    result = rds._duct_review(position, dict(lines=lines), preview)
    assert len(result) == 2 and all(x['status'] == 'scope_review' and x['share'] is None for x in result)
    assert rds._duct_review(position, dict(lines=preview), []) == result
    for bad in ([], preview[:1], preview*2, [dict(preview[0], section=title.replace('3:', '7:')), preview[1]],
                [preview[0], dict(preview[1], start='2027-02-02')]):
        assert not rds._duct_review(position, dict(lines=lines), bad)
    assert not rds._duct_review(position, dict(lines=lines*2), preview)
    assert not rds._duct_review(dict(position, name='Крепление'), dict(lines=lines), preview)


def test_only_unambiguous_confirmed_duct_volumes_are_grouped_by_building():
    cut = '2026-03-20'
    audit = dict(state='confirmed_quantity', cut=cut, accepted_work_quantity=2, accounted_work_quantity=2)
    row = dict(unit='пог. м', name='Канал', fact_quantity=2, physical_audit=audit)
    routes = [dict(code='1.5', start=cut, finish=cut)]
    candidates = {str(i): (str(i%2+1), routes) for i in range(10)}
    rows = [dict(row, number=str(i)) for i in range(10)]
    rows.append(rows[3])
    rows[4]['start'] = cut
    rows[5]['physical_audit'] = dict(audit, state='unknown')
    rows[6]['physical_audit'] = dict(audit, accounted_work_quantity=1)
    rows[7]['unit'] = 'м2'
    rows[8]['fact_quantity'] = None
    rows[9]['physical_audit'] = dict(audit, accepted_work_quantity=3)
    groups = rds._duct_questions(rows, candidates, cut)
    assert [(g['building'], g['quantity']) for g in groups] == [('1', 4), ('2', 2)]
    assert [p['number'] for p in groups[0]['positions']] == ['0', '2']
    assert not rds._duct_questions(rows, candidates, '2026-03-21')


def test_duct_review_in_schedule_mode_is_scoped_to_current_statement():
    from tests.test_monitor_cumulative_controls import browser_page
    group = dict(building='7', quantity=12, positions=[dict(number='5.1.2', quantity=12, name='Канал <пример>')],
                 routes=[dict(code='5.4', start='2026-01-01', finish='2026-01-10', duct_route='кровля')])
    data = dict(layout=rds.LAYOUT, available=True, cut='2026-01-31', rows=[], source='ks6a', duct_questions=[group])
    with browser_page(390) as (page, _, errors):
        page.evaluate("() => {document.body.innerHTML=contractComparisonShell()}")
        render = "data=>renderContractComparison({cut:'2026-01-31',lines:[]},{},{},data)"
        page.evaluate(render, data)
        box = page.locator('.contract-duct-review')
        assert 'Корпус 7' in box.text_content() and '5.1.2' in box.text_content()
        assert '<пример>' in box.text_content() and not box.locator('пример').count()
        for change in (dict(cut='2026-01-30'), dict(source='ks2'), dict(schedule_withdrawn=True)):
            page.evaluate(render, dict(data, **change))
            assert not box.count()
        assert not errors
