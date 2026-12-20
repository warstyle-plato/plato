"""Сверки воспроизводятся без сети и без отправки сообщений."""
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

import main
import normative_parameters as params
import normatives_registry as registry

core = main.core
NOW = "2026-12-20T12:00:00+03:00"
ROWS = [{"type": "mkd", "spp_sqm": 20328, "base_cost_rub": 186939.25}]


def snapshot():
    return json.loads((Path(__file__).parent / "normative_moscow_snapshot.json").read_text())


@pytest.mark.parametrize("day,own,rent", [
    ("2026-10-28", 851.309, 850.467), ("2026-10-29", 872.448, 871.585)])
def test_application_date_not_publication_or_rerun(day, own, rent):
    for right, amount in [("ownership", own), ("lease", rent)]:
        request = core.VriManualRequest(application_date=day, land_right=right, rent_coeff=.1161, rows=ROWS)
        answer = core.vri_manual(request)
        assert answer["total_mln"] == amount
        assert answer["application_date"] == day
        if right == "lease":
            assert answer["rent_premium"]["fee_mln"] == amount
    assert params.grodno(core, day)["change_vri_mln"] == own


def test_fallback_is_not_an_export(monkeypatch):
    monkeypatch.setattr(core, "_glavapu_headless_available", lambda: False)
    monkeypatch.setattr(core, "_glavapu_tep_cached", lambda *a, **k: None)
    monkeypatch.setattr(core, "_glavapu_tep_store", lambda *a, **k: None)
    monkeypatch.setattr(core, "land_restrictions", lambda *a: {"area_ha": .5808, "restrict_ha": 0})
    monkeypatch.setattr(core, "_cadastral_analysis_for", lambda *a: {
        "territory": {"area_ha": .5808, "district": "Можайский"},
        "coefficients": {"rent": .1161, "base_cost_zh_high": 186939.25}})
    answer = core.cadastral_tep_server(core.CadastralAnalysisRequest(cadastral_numbers=params.MSK))
    assert answer["normalized"]["change_vri_mln"] == 872.448
    assert answer["source"]["fallback"] and not answer["source"].get("calculator_url")
    assert answer["provenance"]
    for row in answer["provenance"].values():
        assert row["source"] == "developaid" and "выгрузка" not in row["text"]


def test_public_asset_uses_reviewed_rate():
    response = core._proxy_genplan("assets/index-B0jIwkVO.js", SimpleNamespace())
    assert b"constant_price_change:1.9775" in response.body
    assert b"constant_price_change:1.8964" not in response.body


def test_watch_alert_weekly_recovery_and_candidate(monkeypatch):
    # Подмена именно результата резервной ветки при исправном справочнике.
    original = params.grodno
    monkeypatch.setattr(params, "snapshot", snapshot)
    monkeypatch.setattr(params, "grodno", lambda core, at: original(core, "2026-10-28"))
    report, events = params.run(core, {}, NOW)
    alert, weekly = events
    text = registry.announcement_text([alert])
    assert all(x in text for x in ["441", "2026-10-29", "851.309", "872.448", "21.139", "PR", params.MSK])
    assert "Не проверены" in weekly["message"]
    report, events = params.run(core, report, NOW)
    assert not events
    monkeypatch.setattr(params, "snapshot", lambda: (_ for _ in ()).throw(TimeoutError()))
    report, events = params.run(core, report, NOW)
    assert not events and all(r["status"] == params.UNKNOWN for r in report["rows"])
    monkeypatch.setattr(params, "snapshot", snapshot)
    report, events = params.run(core, report, NOW)
    assert not events
    monkeypatch.setattr(params, "grodno", original)
    report, events = params.run(core, report, NOW)
    assert report["released"] and not events
    data = snapshot()
    data["costIndicators"][params.K1] = 2.1
    data["costIndicatorMeta"][params.K1].update(actNumber="№ 999", effectiveFrom="2026-12-01")
    monkeypatch.setattr(params, "snapshot", lambda: data)
    report, events = params.run(core, report, NOW)
    assert report["pending"]["ownershipfallback"]["candidate"]["price_k1"] == 2.1
    assert not events and core.moscow_price_index()["value"] == 1.9775
    report, events = params.run(core, report, NOW.replace("20T", "27T"))
    assert [r["id"] for r in events] == ["parameter-week"]


def test_regional_snapshot_and_compensation():
    fee, social = params.solmanovo(core)
    assert fee["payment_used_mln"] == 1231.636
    assert fee["kd"] == .1 and fee["upks_p"] == 98419.8
    assert core.mo_vri_compensation(1000, 250)["payment_used_rub"] == 750
    assert social["school"]["places"] == 275 and social["parking"]["permanent_spaces"] == 749
    assert params.regional(core)[0]["status"] == params.UNKNOWN


def test_same_number_two_years(monkeypatch):
    monkeypatch.setattr(params, "snapshot", snapshot)
    new = next(e for e in registry._load_registry() if e.get("number") == "2958-ПП")
    old = dict(new, adopted_at="2025-12-02", effective_from="2025-12-09")
    assert params.identity(new) != params.identity(old)
    assert new["effective_from"] == "2027-03-01"
    report, events = params.run(core, {}, NOW, [old, new])
    assert events[0]["id"] == params.identity(new) and "2027-03-01" in events[0]["message"]
    assert params.run(core, report, NOW, [old, new])[1] == []


@pytest.mark.parametrize("kind,gzk", [("office", False), ("hotel", True), ("mkd", True), ("mkd", False)])
@pytest.mark.parametrize("after", [1199, 1200, 1201])
def test_2886_applicability_gap(kind, gzk, after):
    # Контрольный оракул для изолированных фактов, без внедрения непроверенной ставки.
    # До реконструкции 1000 м². В специальной ветке измеряется СПП ГНС по ГЗК.
    check = params.reconstruction_review(kind, 1000, after,
                                         gzk_spp=(1000, after) if gzk else None)
    assert (check["status"] == "вне 2.1(1)") == (after == 1201)
    if after <= 1200:
        assert check["branch"] == ("Крнж" if gzk else "Крн")
        assert "scenario_rub" not in check and check["status"] == params.UNKNOWN
    # Зафиксированный пробел. Движок принимает метры, но игнорирует эти факты.
    # При реализации заменить на сверку суммы с действующим приложением 7.
    row = dict(ROWS[0], type=kind, spp_sqm=after)
    plain = core.vri_manual_payment([row], .1161)
    marked = core.vri_manual_payment([dict(row, reconstruction_before=1000, gzk=gzk)], .1161)
    assert plain == marked


def test_guard_rejects_missing_authority_and_invalid_editions():
    from scripts.normative_coverage import errors, candidates
    acts = {x["id"]: x for x in registry._load_registry()}
    rows = params.inventory()
    assert not list(errors(rows, acts))
    current = acts["moscow-dgi-441-vri-index"]
    for field, value in [("source_url", ""), ("effective_from", "2026-07-30"),
                         ("scope", "МО"), ("legal_date", "published_at")]:
        broken = dict(acts)
        broken[current["id"]] = dict(current, **{field: value})
        assert list(errors(rows, broken))
    for file, code in [("engine/vri_tep.py", b"vri_msk = spp * 1.899"),
                       ("engine/other.py", b"if fallback: return 100"),
                       ("client.js", b"const tax = 0.21"),
                       ("rates.json", b'{"k1": 1.9999}')]:
        current_sites = json.loads((Path(__file__).parents[1] / "reference_data/normative_sites.json").read_text())
        hits = list(candidates(file, code))
        assert hits and all(key not in current_sites for key, _ in hits)


def test_watch_dispatches_through_existing_queue(monkeypatch, tmp_path):
    monkeypatch.setattr(registry, "_ENGINE", core)
    monkeypatch.setattr(registry, "_STATE_PATH", tmp_path / "watch.json")
    monkeypatch.setattr(registry, "_ANNOUNCE_PATH", tmp_path / "queue.jsonl")
    monkeypatch.setattr(registry, "_now_iso", lambda: NOW)
    monkeypatch.setattr(registry, "_probe", lambda *a: {"result": "ok"})
    monkeypatch.setattr(params, "snapshot", snapshot)
    original = params.grodno
    monkeypatch.setattr(params, "grodno", lambda core, at: original(core, "2026-10-28"))
    registry._run_check()
    queued = registry.take_announcements()
    assert "21.139" in main._normatives_announcement_text(queued)
    registry._run_check()
    assert not registry.take_announcements()
    assert "ownershipfallback" in registry.watch_state()["parameters"]["pending"]


def test_reimport_keeps_local_origin():
    result = params.grodno(core, "2026-10-29")
    assert result["price_k1"] == 1.9775


def test_gzk_spp_and_unverified_appendix7():
    from decimal import Decimal
    case = dict(gzk_spp=(1000, 1200), cadastral_before=90000000, cadastral_after=100000000)
    assert params.reconstruction_review("office", 1000, 1201, **case)["status"] == "вне 2.1(1)"
    for kind in ("hotel", "mkd"):
        result = params.reconstruction_review(kind, 1000, 1201, **case)
        assert result["branch"] == "Крнж" and "scenario_rub" not in result
        # 5% — только сценарий по прежней таблице. Проверяем размерность и делитель.
        sample = params.reconstruction_review(kind, 1000, 1201, appendix7_rate=.05, **case)
        assert sample["scenario_rub"] == Decimal("4999950.00")
        assert sample["status"] == params.UNKNOWN
    case["cadastral_after"] = case["cadastral_before"]
    assert "scenario_rub" not in params.reconstruction_review("mkd", 1000, 1200, appendix7_rate=.05, **case)
