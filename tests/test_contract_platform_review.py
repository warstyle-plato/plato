from developaid_contract_rds import _operation_question, _platform_scope_review


def test_platform_handover_is_not_construction_and_is_not_costed():
    position = dict(number='2.1', unit='комплекс', quantity=1, name=(
        'Устройством шахты из сэндвич панелей, монтаж, пуско-наладочных работ, '
        'полного технического освидетельствования платформы подъемной для МГН'))
    bar = dict(start='2027-01-04', finish='2027-01-25')
    lines = [dict(code='2.' + suffix, name=name, bar=bar, date_precision='chart_marks',
                  parent='2', **bar) for suffix, name in (
        ('1', 'Подготовка и передача лифтовой шахты'),
        ('5', 'Монтаж оборудования'),
        ('6', 'Выполнение пуско-наладочных работ, полного технического освидетельствования '
              'инженерным центром из реестра Ростехнадзора'),
        ('7', 'Подписание акта ввода платформы в эксплуатацию и Акта о завершении работ'))]
    def review(data, **options):
        return _platform_scope_review(position, dict(lines=data, **options), [position])
    ops = review(lines)
    assert [op['code'] for op in ops] == ['2.5', '2.6']
    assert all(op['share'] is None and op['status'] == 'scope_review' for op in ops)
    question = _operation_question(position, ops, dict(lines=lines))
    assert 'ГПР 2.1' in question and 'строят саму шахту' in question and 'РДС 2.1' in question
    assert not review(lines[:-1])
    assert not review(lines[1:])
    assert not review(lines + [lines[1]])
    assert not review(lines, unfit={'2.6':'нет срока'})
    assert not _platform_scope_review(position, dict(lines=lines), [position,position])
    for change in (dict(parent='9'), dict(section='Лифты'), dict(bar=None), dict(corrected=True)):
        assert not review([lines[0],dict(lines[1],**change),*lines[2:]])
