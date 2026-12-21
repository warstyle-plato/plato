import pytest
import developaid_contract_fact as fact


@pytest.mark.parametrize('left,right', [('компл.', 'компл'), ('м.п', 'пог. м'), ('ПОГ. М', 'м.п'), ('м.п.', 'пог. м'), ('ПОГ. М', 'м.п.'), ('п.м.', 'пог. м'), ('пог. м', 'п.м.'), ('пог. м', 'п.м'), ('п.м', 'пог. м')])
def test_linear_meters_require_a_unique_number_and_matching_name(left, right):
    work = dict(number='2', name='Прокладка кабеля', unit=left)
    act = dict(work, unit=right)
    def match(*positions):
        return fact.match(act, [dict(positions=positions)])
    assert match(work) == (0, 0, 'number')
    assert isinstance(match(work, work), str)
    assert isinstance(match(dict(work, name='Другой вид работ')), str)
    assert isinstance(match(dict(work, unit='100 '+left)), str)
    assert isinstance(match(dict(work, unit=left+'/ч')), str)
    assert isinstance(match(work, dict(act, number='3')), str)


@pytest.mark.parametrize('unit', ['п.м.', 'п.м'])
def test_meter_alias_preserves_the_original_unit_and_does_not_clear_a_name_conflict(unit):
    import developaid_contract_physical_audit as audit
    position = dict(number='1', name='Монтаж трубы', unit='пог. м', quantity=20)
    current = dict(estimates=[dict(scope='full', positions=[position])], estimate_sha256='a'*64)
    item = dict(position='1', name='Монтаж трубы', unit=unit, reported_completed_quantity=0,
                source=dict(file_sha256='b'*64, sheet='Ведомость', row=10))
    for name, status, conversion in [('Монтаж трубы', 'linked', '1:1'), ('Изоляция', 'rejected', 'unit_conflict')]:
        data = dict(source='ks6a', physical_source_rows=[dict(item, name=name)])
        result = audit.position_audit(position, (0, 0), current, data, None, None, '2026-03-05')
        source = result['sources'][0]
        assert source['match_status'] == status and source['conversion'] == conversion
        assert source['unit'] == unit and result['accepted_work_quantity'] is None


def test_repeated_number_in_different_annexes_requires_one_exact_meter_name():
    first = dict(number='1', name='Труба Ду50', unit='пог. м')
    second = dict(first, name='Труба Ду80')
    evidence = dict(first, unit='п.м.')
    def annex(letter, row):
        return dict(scope='full', source_document=dict(sha256=letter*64, annex=letter), positions=[row])
    left, right = annex('a', first), annex('b', second)
    assert fact.match(evidence, [left, right]) == (0, 0, 'number')
    assert fact.match(evidence, [right, left]) == (1, 0, 'number')
    for peer in (annex('a', second), annex('b', first), dict(positions=[second])):
        assert isinstance(fact.match(evidence, [left, peer]), str)
    for unit in ('100 п.м.', 'п.м./ч', 'м²'):
        assert isinstance(fact.match(dict(evidence, unit=unit), [left, right]), str)


def test_plain_metres_are_not_the_printed_linear_abbreviation():
    work = dict(number='2', name='Монтаж трубы', unit='пог. м')
    for unit in ('м', '100 п.м', 'п.м/ч'):
        assert isinstance(fact.match(dict(work, unit=unit), [dict(positions=[work])]), str)


def test_linear_abbreviation_does_not_choose_between_metres_and_linear_metres():
    work = dict(number='2', name='Монтаж трубы', unit='пог. м')
    plain = dict(work, unit='м')
    for positions in ([plain, work], [work, plain]):
        assert isinstance(fact.match(dict(work, unit='п.м'), [dict(positions=positions)]), str)


def test_combined_material_grade_requires_full_model_and_section():
    line = dict(number='8.1', name='Эмаль ПФ-237', unit='кг', section='Корпус 2')
    act = dict(line, name='ЭмальПФ-237', quantity=0, act_section='Корпус 2',
               source=dict(current_act_group='E10', sheet='Акт'))

    def match(*rows):
        return fact.match(act, [dict(positions=rows)])

    assert match(line) == (0, 0, 'number')
    assert isinstance(match(line, dict(line, name=act['name'])), str)
    for name in ('Эмаль ПФ-238', 'Эмаль ПФ-237 белая', 'Эмаль ПФ-23', 'Эмаль ПФ-237А'):
        assert isinstance(match(dict(line, name=name)), str)
    for change in (dict(section='Корпус 3'), dict(unit='т'), dict(number='8.2')):
        assert isinstance(match(dict(line, **change)), str)
    assert fact._printed_model('НасосПФ-237') != fact._printed_model('Насос ПФ-237')


@pytest.mark.parametrize('label,other', [
    ('XYZ30-ABC10 3- 20 angleT2', 'XYZ30-ABC10 3-21 angleT2'),
    ('Счётчик (без КМЧ), 31- 22-640', 'Счётчик (без КМЧ), 31-22-641'),
    ('ГОСТ 12345- 01', 'ГОСТ 12345-02'),
    ('ГОСТ 2345- 2008', 'ГОСТ 2345-2018'),
    ('TEST-FAN-3- 60-НО-100х200-А', 'TEST-FAN-3-60-НО-200х100-А'),
    ('TEST-FAN-7-С- 120-НЗ-300х250-Б', 'TEST-FAN-7-С-120-НО-300х250-Б'),
    ('TEST-FAN-3 - 90-НО-200х100-А', 'TEST-FAN-3 -120-НО-200х100-А')])
def test_wrapped_standard_year_and_equipment_code_keep_distinct_values(label, other):
    line = dict(number='1.2', name=label, unit='шт', section='Корпус 2')
    joined = dict(line, name=label.replace('- ', '-'))
    act = dict(joined, act_section=line['section'], source=dict(current_act_group='F5', sheet='Акт'))
    assert fact.match(act, [dict(positions=[line])]) == (0, 0, 'number')
    for positions in ([line, joined], [dict(line, name=other)], [dict(line, section='Корпус 3')]):
        assert isinstance(fact.match(act, [dict(positions=positions)]), str)
    for plain in ('Размер 100- 200 мм', 'ГОСТ 123- 456', 'TEST-FAN-1- 90-НО', '2 - 10',
                  'Размер 30- 20-300', '3- 20 angleT2', '(без КМЧ), 12- 23-4'):
        assert fact._printed_model(plain) != fact._printed_model(plain.replace('- ', '-'))
