import pytest
import developaid_contract_fact as fact


@pytest.mark.parametrize('left,right', [('компл.', 'компл'), ('м.п', 'пог. м'), ('ПОГ. М', 'м.п'), ('м.п.', 'пог. м'), ('ПОГ. М', 'м.п.'), ('п.м.', 'пог. м'), ('пог. м', 'п.м.')])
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


def test_meter_alias_preserves_the_original_unit_and_does_not_clear_a_name_conflict():
    import developaid_contract_physical_audit as audit
    position = dict(number='1', name='Монтаж трубы', unit='пог. м', quantity=20)
    current = dict(estimates=[dict(scope='full', positions=[position])], estimate_sha256='a'*64)
    item = dict(position='1', name='Монтаж трубы', unit='п.м.', reported_completed_quantity=0,
                source=dict(file_sha256='b'*64, sheet='Ведомость', row=10))
    for name, status, conversion in [('Монтаж трубы', 'linked', '1:1'), ('Изоляция', 'rejected', 'unit_conflict')]:
        data = dict(source='ks6a', physical_source_rows=[dict(item, name=name)])
        result = audit.position_audit(position, (0, 0), current, data, None, None, '2026-03-05')
        source = result['sources'][0]
        assert source['match_status'] == status and source['conversion'] == conversion
        assert source['unit'] == 'п.м.' and result['accepted_work_quantity'] is None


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
