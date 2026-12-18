from developaid_contract_rds import _operation_question, _lift_scope_review


def test_repeated_installation_cannot_hide_or_authorize_independent_milestones():
    label = '(Л9.8) в Корпусе 9'
    position = dict(number='12', unit='комплекс', name=(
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
    ops = _lift_scope_review(position, schedule)
    assert [x['code'] for x in ops] == ['12.6.1','12.6.2','12.7']
    assert all(x['status']=='scope_review' and x['share'] is None and x['installation_conflict']=='12.5' for x in ops)
    question = _operation_question(position, ops, schedule)
    assert 'две строки 12.5' in question and '01.01.2027–05.01.2027' in question
    assert 'монтаж оборудования целиком' in question and 'Л9.8' in question
    for change in (dict(corrected=True), dict(bar=None), dict(segments=[bar, bar])):
        changed = dict(schedule, lines=[dict(lines[0], **change), *lines[1:]])
        assert '01.01.2027' not in _operation_question(position, ops, changed)
    regular = dict(position, number='12.1')
    clean = dict(lines=lines[:-1])
    note = _operation_question(regular, _lift_scope_review(regular, clean), clean)
    assert 'РДС 12.1' in note and '12.5, 12.6.1, 12.6.2, 12.7' in note
    assert not _lift_scope_review(position, dict(schedule, lines=lines+[lines[1]]))
    assert not _lift_scope_review(position, dict(schedule, unfit={}))
    assert not _lift_scope_review(position, dict(schedule, lines=lines[:-1]))
    assert not _lift_scope_review(dict(position,number='12.1'), schedule)
    lines[2]['name'] = lines[2]['name'].replace('Л9.8','Л9.7')
    assert not _lift_scope_review(position, schedule)
