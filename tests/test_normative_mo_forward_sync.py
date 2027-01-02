"""Both legal and scenario protections survive synchronization with #1327."""
from datetime import date
import pytest
import main

core = main.core


def test_dated_scenario_forwarded_with_new_contract(monkeypatch):
    monkeypatch.setattr(core, '_MO_CALC_API_URL', 'https://test.invalid')
    calls = []
    event = {'payable_rub': None, 'model_amount_mln': 1.0}
    response = {'scenario_contract': 2, 'vri': {'event': event, 'payment_used_mln': None},
                'inputs': {'land_rights_cost_mln': 1.0, '_mo_vri_event': event}}
    table = core._mo_dated_prices(date(2026, 12, 24))
    response["territory"] = {"district": "Одинцовский городской округ"}
    response["vri"].update(application_date="2026-12-24", market_price_rub_per_sqm=223135, market_price_document=table["document"],
                           table_versions=dict(as_of="2026-12-24", scenario_date=False,
                                               ksr=table["edition"], ksr_sha256=table["sha256"]))
    monkeypatch.setattr(core, '_core_post', lambda url, payload, timeout: calls.append(payload) or response)
    answer = core.mo_calculate(core.MoCalculateRequest(query='50:20:0070312:8320', application_date=date(2026, 12, 24)))
    assert answer == response
    assert calls[0]['application_date'] == '2026-12-24'
    assert calls[0]['scenario_contract'] == 2


def test_unverified_remote_core_cannot_compute_legal_charge(monkeypatch):
    monkeypatch.setattr(core, '_MO_CALC_API_URL', 'https://test.invalid')
    monkeypatch.setattr(core, '_core_post', lambda *args: pytest.fail('unverified legal forwarding'))
    with pytest.raises(core.HTTPException) as exc:
        core.mo_calculate(core.MoCalculateRequest(query='50:20:0070312:8320', legal=True, application_date=date(2026, 12, 24)))
    assert exc.value.status_code == 422
    assert 'Версия удалённого ядра' in exc.value.detail


def test_pre_date_legacy_proxy_cannot_turn_unknown_into_demo_price(monkeypatch):
    from fastapi.testclient import TestClient
    payload = core.MoCalculateRequest(query='50:20:0070312:8320').model_dump()
    for key in ('scenario_contract', 'application_date', 'replay', 'legal'):
        del payload[key]
    monkeypatch.setattr(core, 'mo_calculate', lambda request: {'inputs': {'land_rights_cost_mln': None}})
    with TestClient(core.app) as client:
        response = client.post('/mo/calculate', json=payload, headers={'User-Agent': 'Python-urllib/3.12'})
    assert response.status_code == 409
