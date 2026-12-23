"""A new unbound volume of a confirmed work withdraws its full-scope mark (owner decision 4 А)."""
import datetime as dt
import json

import pytest

import developaid_schedule_gpr_physical as physical
from test_schedule_physical import item
from test_schedule_links_carry import site, save, journal, PROJECT, OLD_DAY, TODAY  # noqa: F401

OLD_ID, NEW_ID = '2026-11-06-' + 'b' * 64, TODAY + '-' + 'c' * 64


def ledger(rows, contract='Д-1', year=2026):
    return {'period_year': year, 'customer': 'ООО «Учебный заказчик»', 'contractor': 'Учебный подрядчик',
            'contract': contract, 'contract_date': '2025-01-01', 'items': rows}


def work(name, position, **changes):
    return item(name=name, position=position, **changes)


def archive(sid, ledgers):
    return {'snapshot_id': sid, 'ledgers': ledgers}


def config():
    return {'tasks': [{'task_id': '1', 'mode': 'quantities', 'scope_confirmed': True, 'actual_finish': ''},
                      {'task_id': '2', 'mode': 'plan_duration', 'scope_confirmed': True, 'actual_finish': ''}],
            'components': [{'task_id': '1', 'component_id': 'Монтаж', 'item_ids': ['0:0']}],
            'note': 'Проверены работа, участок и полный состав.'}


def put(site, *snapshots):
    store = site[1]
    for snap in snapshots:
        store[snap['snapshot_id']] = snap
    store['current'] = snapshots[-1]


def confirmed(state):
    return {t['task_id']: t['scope_confirmed'] for t in state['configuration']['tasks']}


def test_a_volume_visible_at_confirmation_keeps_the_mark(site):
    old = archive(OLD_ID, [ledger([work('Монтаж', '1'), work('Кладка стен', '2')])])
    put(site, old)
    save(OLD_DAY, config())
    # A fresh row of another contract does not make the old one new.
    new = archive(NEW_ID, [ledger([work('Монтаж', '1', done=70), work('Кладка стен', '2')]),
                           ledger([work('Кровля', '1')], contract='Д-2')])
    put(site, old, new)
    state = physical.catalog(PROJECT, TODAY)
    assert state['binding_projected'] and state['binding_scope_revoked'] == []
    assert confirmed(state) == {'1': True, '2': True}
    assert state['model']['tasks'][0]['progress'] is not None


@pytest.mark.parametrize('extra,named', [
    # Another work of a contract already bound to the confirmed work.
    (lambda: [ledger([work('Монтаж', '1'), work('Кладка стен', '2')])], 'Кладка стен'),
    # The next year of the bound work itself.
    (lambda: [ledger([work('Монтаж', '1')]), ledger([work('Монтаж', '1', year=2027)], year=2027)], 'Монтаж'),
    # Another contract whose work the review proposes for the confirmed one.
    (lambda: [ledger([work('Монтаж', '1')]), ledger([work('Фасад корпуса', '1')], contract='Д-2')], 'Фасад корпуса'),
])
def test_a_new_related_volume_withdraws_the_mark_without_writing(site, extra, named):
    old = archive(OLD_ID, [ledger([work('Монтаж', '1')])])
    put(site, old)
    save(OLD_DAY, config())
    before = journal(site)
    put(site, old, archive(NEW_ID, extra()))
    state = physical.catalog(PROJECT, TODAY)
    assert confirmed(state) == {'1': False, '2': True}
    revoked, = state['binding_scope_revoked']
    assert revoked['task_id'] == '1' and revoked['name'] == 'Фасад корпуса'
    assert named in [w['name'] for w in revoked['works']]
    assert 'появились непривязанные объёмы' in revoked['reason']
    task = state['model']['tasks'][0]
    assert task['progress'] is None and task['reason'] == revoked['reason']
    built = physical.build(PROJECT, TODAY)
    assert built['binding_scope_revoked'] == state['binding_scope_revoked']
    assert built['tasks'][0]['forecast_finish'] is None and built['tasks'][0]['reason'] == revoked['reason']
    assert journal(site) == before


def test_an_unrelated_new_volume_keeps_the_mark(site):
    old = archive(OLD_ID, [ledger([work('Монтаж', '1')])])
    put(site, old)
    save(OLD_DAY, config())
    # The other contract's work matches only the plan-duration work.
    put(site, old, archive(NEW_ID, [ledger([work('Монтаж', '1')]), ledger([work('Кровля', '1')], contract='Д-2')]))
    state = physical.catalog(PROJECT, TODAY)
    assert state['binding_scope_revoked'] == [] and confirmed(state) == {'1': True, '2': True}


def test_the_withdrawn_mark_is_saved_and_a_new_confirmation_holds(site, monkeypatch):
    old = archive(OLD_ID, [ledger([work('Монтаж', '1')])])
    put(site, old)
    save(OLD_DAY, config())
    put(site, old, archive(NEW_ID, [ledger([work('Монтаж', '1'), work('Кладка стен', '2')])]))
    monkeypatch.setattr(physical, '_now', lambda: dt.datetime(2026, 11, 9, 12, tzinfo=dt.timezone.utc))
    state = physical.catalog(PROJECT, TODAY)
    save(TODAY, state['configuration'])
    saved = physical.catalog(PROJECT, TODAY)
    assert saved['binding_scope_revoked'] == [] and confirmed(saved) == {'1': False, '2': True}
    again = dict(saved['configuration'], tasks=[dict(t, scope_confirmed=True) for t in saved['configuration']['tasks']])
    save(TODAY, again)
    assert confirmed(physical.catalog(PROJECT, TODAY)) == {'1': True, '2': True}


def test_an_unreadable_confirmation_archive_withdraws_the_mark_with_that_reason(site, monkeypatch):
    old = archive(OLD_ID, [ledger([work('Монтаж', '1'), work('Кладка стен', '2')])])
    put(site, old)
    save(OLD_DAY, config())
    put(site, old, archive(NEW_ID, [ledger([work('Монтаж', '1'), work('Кладка стен', '2')])]))
    real = physical._fresh_rows
    monkeypatch.setattr(physical, '_fresh_rows', lambda *a: None)
    state = physical.catalog(PROJECT, TODAY)
    assert confirmed(state)['1'] is False
    assert 'сейчас не читается' in state['binding_scope_revoked'][0]['reason']
    monkeypatch.setattr(physical, '_fresh_rows', real)
    assert confirmed(physical.catalog(PROJECT, TODAY))['1'] is True


def test_real_page_names_the_withdrawn_work_and_its_new_volumes(site):
    from test_monitor_cumulative_controls import browser_page
    old = archive(OLD_ID, [ledger([work('Монтаж', '1')])])
    put(site, old)
    save(OLD_DAY, config())
    put(site, old, archive(NEW_ID, [ledger([work('Монтаж', '1'), work('Кладка стен', '2')])]))
    state = json.loads(json.dumps(physical.catalog(PROJECT, TODAY), default=str, ensure_ascii=False))
    with browser_page(390) as (page, responses, errors):
        text = page.evaluate('s=>{renderPhysicalSchedule(s);return document.getElementById("physicalScheduleState").textContent}', state)
        assert 'Снята отметка полного состава у работ графика (1): «Фасад корпуса» — объёмы: Корпус 1, Кладка стен.' in text
        assert 'разберите эти объёмы и подтвердите состав заново' in text
        assert not errors


def test_a_work_with_a_new_volume_is_no_longer_a_completed_fact(site):
    old = archive(OLD_ID, [ledger([work('Монтаж', '1', done=100)])])
    put(site, old)
    save(OLD_DAY, config())
    same = archive(NEW_ID, [ledger([work('Монтаж', '1', done=100)])])
    put(site, old, same)
    facts = physical.catalog(PROJECT, TODAY)['model']['completed_facts']
    assert [f['source_task_id'] for f in facts['qualified_task_completions']] == ['1']
    put(site, old, archive(NEW_ID, [ledger([work('Монтаж', '1', done=100), work('Кладка стен', '2')])]))
    facts = physical.catalog(PROJECT, TODAY)['model']['completed_facts']
    assert facts['qualified_task_completions'] == []


@pytest.mark.parametrize('changed_gpr', [False, True])
def test_partial_archive_preserves_exact_components_and_prior_only_evidence(site, changed_gpr):
    from test_schedule_links_carry import approve, book
    old = archive(OLD_ID, [ledger([work('Монтаж', '1')]),
                          ledger([work('Монтаж другого участка', '2', done=100)], contract='Д-2')])
    put(site, old)
    cfg = config()
    cfg['components'].append({'task_id': '1', 'component_id': 'Другой участок', 'item_ids': ['1:0']})
    save(OLD_DAY, cfg)
    before = journal(site)
    new = archive(NEW_ID, [ledger([work('Монтаж', '1', done=70)])])
    put(site, old, new)
    if changed_gpr:
        approve(book(finish='2027-03-01'))
    state = physical.catalog(PROJECT, TODAY)
    assert state['configuration']['components'] == cfg['components'][:1]
    assert confirmed(state) == {'1': False, '2': True}
    issue, = state['binding_projection_issues']
    assert issue['reason'] == 'prior_contract_missing'
    prior, = state['binding_prior_only_evidence']
    assert prior['snapshot_id'] == OLD_ID and prior['source_admission_date'] == OLD_ID[:10]
    assert prior['position_key'] and prior['current_forecast'] is None
    assert state['model']['tasks'][0]['progress'] is None
    assert '1' not in state['model']['seeds']
    assert not state['model']['completed_facts']['qualified_task_completions']
    assert journal(site) == before


def test_all_missing_prior_contracts_remain_changed_source_without_rebinding(site):
    old = archive(OLD_ID, [ledger([work('Монтаж', '1')])])
    put(site, old)
    cfg = config()
    cfg['tasks'] = cfg['tasks'][:1]
    save(OLD_DAY, cfg)
    put(site, old, archive(NEW_ID, [ledger([work('Кровля', '1')], contract='Д-2')]))
    state = physical.catalog(PROJECT, TODAY)
    assert state['source_changed'] and not state['configuration']['components']
    assert state['binding_prior_only_evidence'][0]['snapshot_id'] == OLD_ID
    built = physical.build(PROJECT, TODAY)
    assert built['evidence_status']['state'] == 'source_changed'
    assert 'отсутствуют ранее привязанные договоры' in built['evidence_status']['reason']



def test_real_page_distinguishes_absent_contract_from_changed_link(site):
    from test_monitor_cumulative_controls import browser_page
    old = archive(OLD_ID, [ledger([work('Монтаж', '1')]),
                          ledger([work('Монтаж участка', '2')], contract='Д-2')])
    put(site, old)
    cfg = config()
    cfg['components'].append({'task_id': '1', 'component_id': 'Участок', 'item_ids': ['1:0']})
    save(OLD_DAY, cfg)
    put(site, old, archive(NEW_ID, [ledger([work('Монтаж', '1')])]))
    state = json.loads(json.dumps(physical.catalog(PROJECT, TODAY), default=str, ensure_ascii=False))
    with browser_page(390) as (page, responses, errors):
        content = page.evaluate('s=>{renderPhysicalSchedule(s);return document.getElementById("physicalScheduleState").textContent}', state)
        assert 'Точные сохранённые компоненты повторно не сопоставляйте' in content
        assert 'В новом архиве отсутствуют договоры' in content
        assert 'свежий темп по отсутствующим позициям не рассчитан' in content
        assert not errors



def test_pending_origin_survives_saving_draft_and_restores_only_exact_binding(site, monkeypatch):
    old = archive(OLD_ID, [ledger([work('Монтаж', '1')]),
                          ledger([work('Монтаж участка', '2')], contract='Д-2')])
    put(site, old)
    cfg = config()
    cfg['components'].append({'task_id': '1', 'component_id': 'Участок', 'item_ids': ['1:0']})
    save(OLD_DAY, cfg)
    partial = archive(NEW_ID, [ledger([work('Монтаж', '1')])])
    put(site, old, partial)
    monkeypatch.setattr(physical, '_now', lambda: dt.datetime(2026, 11, 9, 12, tzinfo=dt.timezone.utc))
    state = physical.catalog(PROJECT, TODAY)
    with pytest.raises(physical.PhysicalProblem, match='Не подтверждайте полный состав'):
        save(TODAY, dict(state['configuration'], tasks=[dict(t, scope_confirmed=True) for t in state['configuration']['tasks']]))
    save(TODAY, state['configuration'])
    saved = physical.catalog(PROJECT, TODAY)
    assert saved['binding_prior_only_evidence'][0]['snapshot_id'] == OLD_ID
    origin, = physical._history(PROJECT)[-1]['pending_binding_origins_v1']
    assert (origin['revision'], origin['task_id'], origin['component_id'], origin['snapshot_id']) == (1, '1', 'Участок', OLD_ID)
    assert origin['positions'][0]['item_id'] == '1:0' and len(origin['positions'][0]['position_key']) == 64
    returned = archive(TODAY + '-' + 'd'*64, [ledger([work('Монтаж участка', '2', done=90)], contract='Д-2'),
                                             ledger([work('Монтаж', '1')])])
    put(site, old, partial, returned)
    state = physical.catalog(PROJECT, TODAY)
    assert not state['binding_pending_origins']
    assert {c['component_id']:c['item_ids'] for c in state['configuration']['components']} == {'Монтаж':['1:0'], 'Участок':['0:0']}
    assert confirmed(state)['1'] is False
    assert state['model']['tasks'][0]['progress'] is None
    assert '1' not in state['model']['seeds']
    save(TODAY, {'tasks': [], 'components': [], 'note': 'Отозвано всё.'})
    assert physical.catalog(PROJECT, TODAY)['binding_pending_origins'] == []
    assert physical.catalog(PROJECT, TODAY)['configuration']['components'] == []


def test_pending_origin_does_not_restore_ambiguous_or_changed_position(site, monkeypatch):
    old = archive(OLD_ID, [ledger([work('Монтаж', '1')])])
    put(site, old)
    cfg = config()
    cfg['tasks'] = cfg['tasks'][:1]
    save(OLD_DAY, cfg)
    partial = archive(NEW_ID, [ledger([work('Кровля', '1')], contract='Д-2')])
    put(site, old, partial)
    monkeypatch.setattr(physical, '_now', lambda: dt.datetime(2026, 11, 9, 12, tzinfo=dt.timezone.utc))
    state = physical.catalog(PROJECT, TODAY)
    # No exact current bindings, but show an unconfirmed task to preserve its old reference.
    assert state['source_changed'] and not state['configuration']['components']
    save(TODAY, state['configuration'])
    assert physical.catalog(PROJECT, TODAY)['source_changed']
    for items in ([work('Монтаж', '1', plan_quantity=150)], [work('Монтаж', '1'), work('Монтаж', '1')]):
        returned = archive(TODAY + '-' + 'd'*64, [ledger(items)])
        put(site, old, partial, returned)
        state = physical.catalog(PROJECT, TODAY)
        assert state['binding_pending_origins'] and not state['configuration']['components']
        assert state['binding_projection_issues'][0]['reason'] == 'position_changed_or_ambiguous'
        assert not state['model']['seeds']



def test_pending_origin_is_not_transferred_to_changed_gpr_definition(site, monkeypatch):
    from test_schedule_links_carry import approve, book
    old = archive(OLD_ID, [ledger([work('Монтаж', '1')])])
    put(site, old)
    save(OLD_DAY, config())
    partial = archive(NEW_ID, [ledger([work('Кровля', '1')], contract='Д-2')])
    put(site, old, partial)
    monkeypatch.setattr(physical, '_now', lambda: dt.datetime(2026, 11, 9, 12, tzinfo=dt.timezone.utc))
    save(TODAY, physical.catalog(PROJECT, TODAY)['configuration'])
    approve(book(cells={'E5': 'Изменённый фасад'}))
    returned = archive(TODAY+'-'+'e'*64, [ledger([work('Монтаж', '1')])])
    put(site, old, partial, returned)
    state = physical.catalog(PROJECT, TODAY)
    assert state['binding_pending_origins'] == []
    assert [t['task_id'] for t in state['configuration']['tasks']] == ['2']
    assert not state['configuration']['components']



def test_rollback_to_exact_archive_after_later_revoke_never_restores_binding(site, monkeypatch):
    old = archive(OLD_ID, [ledger([work('Монтаж', '1', done=100)])])
    put(site, old)
    save(OLD_DAY, config())
    before = physical.catalog(PROJECT, OLD_DAY)
    assert before['model']['tasks'][0]['progress'] == 1
    archive_a = archive(NEW_ID, [ledger([work('Монтаж', '1', done=100)])])
    put(site, old, archive_a)
    monkeypatch.setattr(physical, '_now', lambda: dt.datetime(2026, 11, 9, 10, tzinfo=dt.timezone.utc))
    save(TODAY, config())
    archive_b = archive(TODAY+'-'+'d'*64, [ledger([work('Кровля', '1')], contract='Д-2')])
    put(site, old, archive_a, archive_b)
    monkeypatch.setattr(physical, '_now', lambda: dt.datetime(2026, 11, 9, 11, tzinfo=dt.timezone.utc))
    save(TODAY, {'tasks': [], 'components': [], 'note': 'Явно отозваны все привязки.'})
    saved = journal(site)
    # The archive reader can expose the earlier exact snapshot again (same day).
    put(site, old, archive_b, archive_a)
    state = physical.catalog(PROJECT, TODAY)
    assert state['source_changed'] and not state['configuration']['tasks']
    assert not state['binding_pending_origins'] and not state['binding_prior_only_evidence']
    assert not state['model']['seeds'] and not state['model']['completed_facts']['qualified_task_completions']
    # Selecting a date before revocation is independent of future journal events.
    put(site, old)
    historical = physical.catalog(PROJECT, OLD_DAY)
    assert historical['configuration'] == before['configuration']
    assert historical['model']['tasks'][0]['progress'] == before['model']['tasks'][0]['progress']
    assert historical['model']['completed_facts'] == before['model']['completed_facts']
    assert journal(site) == saved



@pytest.mark.parametrize('remove_task', [True, False])
def test_rollback_uses_latest_partial_revocation_without_restoring_removed_bindings(site, monkeypatch, remove_task):
    old = archive(OLD_ID, [ledger([work('Монтаж', '1', done=100), work('Монтаж секции', '2', done=100)]),
                          ledger([work('Кровля', '1', done=100)], contract='Д-2')])
    put(site, old)
    cfg = config()
    cfg['components'].append({'task_id': '1', 'component_id': 'Секция', 'item_ids': ['0:1']})
    cfg['tasks'][1]['mode'] = 'quantities'
    cfg['components'].append({'task_id': '2', 'component_id': 'Кровля', 'item_ids': ['1:0']})
    save(OLD_DAY, cfg)
    historical_before = physical.catalog(PROJECT, OLD_DAY)
    archive_a = archive(NEW_ID, old['ledgers'])
    put(site, old, archive_a)
    monkeypatch.setattr(physical, '_now', lambda: dt.datetime(2026, 11, 9, 10, tzinfo=dt.timezone.utc))
    save(TODAY, cfg)
    archive_b = archive(TODAY+'-'+'d'*64, old['ledgers'])
    put(site, old, archive_a, archive_b)
    monkeypatch.setattr(physical, '_now', lambda: dt.datetime(2026, 11, 9, 11, tzinfo=dt.timezone.utc))
    removed = dict(cfg, tasks=cfg['tasks'][1:] if remove_task else [dict(cfg['tasks'][0],scope_confirmed=False),cfg['tasks'][1]],
                   components=cfg['components'][2:] if remove_task else [cfg['components'][0],cfg['components'][2]])
    save(TODAY, removed)
    before = journal(site)
    put(site, old, archive_b, archive_a)
    state = physical.catalog(PROJECT, TODAY)
    assert state['configuration'] == removed
    assert state['binding_projected'] and state['binding_source_snapshot_id'] == archive_b['snapshot_id']
    assert state['binding_pending_origins'] == []
    assert '1' not in state['model']['seeds']
    assert not any(f['source_task_id']=='1' for f in state['model']['completed_facts']['qualified_task_completions'])
    put(site, old)
    historical = physical.catalog(PROJECT, OLD_DAY)
    assert historical['configuration'] == historical_before['configuration']
    assert historical['model']['completed_facts'] == historical_before['model']['completed_facts']
    assert journal(site) == before
