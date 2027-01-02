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


def evidence():
    texts = {params.DGI: "29 октября 2026 г. № 441 1. Утвердить с 29 октября 2026 г. коэффициент изменения цен 1,9775.",
             params.PARK: "2118-ПП Приложение 5 Nп = S / (S1 × 2,1) × 0,8"}
    acts = {e["id"]: e for e in registry._load_registry()}
    return {key: {"result": "ok", "parameters": params.extract(key, text, acts[key])}
            for key, text in texts.items()}


def snapshot():
    return json.loads((Path(__file__).parent / "normative_moscow_snapshot.json").read_text())


@pytest.mark.parametrize("day,own,rent", [
    ("2026-10-28", 851.315, 850.473), ("2026-10-29", 872.448, 871.585)])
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
    assert answer["source"]["scenario"]
    assert answer["source"]["as_of"] in answer["warnings"][0]
    assert "Сценарий" in answer["warnings"][0]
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
    monkeypatch.setattr(params, "grodno", lambda core, at: original(core, "2026-10-28", replay=True))
    report, events = params.run(core, {}, NOW, checks=evidence())
    alert, weekly = events
    text = registry.announcement_text([alert])
    assert all(x in text for x in ["441", "2026-10-29", "851.309", "872.448", "21.139", "PR", params.MSK])
    assert "Не проверены" in weekly["message"]
    report, events = params.run(core, report, NOW, checks=evidence())
    assert not events
    monkeypatch.setattr(params, "snapshot", lambda: (_ for _ in ()).throw(TimeoutError()))
    report, events = params.run(core, report, NOW, checks=evidence())
    assert not events and all(r["status"] == params.UNKNOWN for r in report["rows"])
    monkeypatch.setattr(params, "snapshot", snapshot)
    report, events = params.run(core, report, NOW, checks=evidence())
    assert not events
    monkeypatch.setattr(params, "grodno", original)
    report, events = params.run(core, report, NOW, checks=evidence())
    assert report["released"] and not events
    data = snapshot()
    data["costIndicators"][params.K1] = 2.1
    data["costIndicatorMeta"][params.K1].update(actNumber="№ 999", effectiveFrom="2026-12-01")
    monkeypatch.setattr(params, "snapshot", lambda: data)
    report, events = params.run(core, report, NOW, checks=evidence())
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
    monkeypatch.setattr(registry, "_probe", lambda e, _: evidence().get(e["id"], {"result": "ok"}))
    monkeypatch.setattr(params, "snapshot", snapshot)
    original = params.grodno
    monkeypatch.setattr(params, "grodno", lambda core, at: original(core, "2026-10-28", replay=True))
    registry._run_check()
    queued = registry.take_announcements()
    assert "21.139" in main._normatives_announcement_text(queued)
    registry._run_check()
    assert registry.take_announcements() == queued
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
        assert result["branch"] == "Крнж" and result["rate"] == Decimal(".05")
        # 5% — сценарий по приложению 7. Проверяем размерность и делитель.
        sample = params.reconstruction_review(kind, 1000, 1201, appendix7_rate=.05, **case)
        assert sample["scenario_rub"] == Decimal("4999950.00")
        assert sample["status"] == params.UNKNOWN
    case["cadastral_after"] = case["cadastral_before"]
    assert "scenario_rub" not in params.reconstruction_review("mkd", 1000, 1200, appendix7_rate=.05, **case)


def test_saved_estimate_and_new_historical_application(monkeypatch, tmp_path):
    monkeypatch.setattr(core, "_PROJECTS_DIR", tmp_path / "projects")
    day = "2026-10-28"
    old = core.vri_manual_payment(ROWS, .1161, rates_at=day, replay=True)
    assert old["price_k1"] == 1.929587 and old["total_mln"] == 851.309
    card = core.project_save(42, "Гродненская", {"inputs": {"fee": old}})
    path = core._project_path(42, card["id"])
    saved = path.read_bytes()
    new = core.vri_manual_payment(ROWS, .1161, rates_at=day)
    assert new["price_k1"] == 1.9296 and new["total_mln"] == 851.315
    assert core.project_open(42, card["id"])["payload"]["inputs"]["fee"] == old
    assert path.read_bytes() == saved
    scenario = core.vri_manual_payment(ROWS, .1161)
    assert scenario["scenario"] and scenario["application_date"] is None
    assert "Сценарий" in scenario["basis"] and scenario["as_of"] in scenario["basis"]
    with pytest.raises(core.HTTPException):
        core.vri_manual_payment(ROWS, .1161, rates_at="2025-01-01")


@pytest.mark.parametrize("after,rate", [
    (1000, None), (1001, .015), (1050, .015), (1050.5, None), (1051, .025),
    (1100, .025), (1100.3, None), (1101, .035), (1150, .035), (1150.9, None),
    (1151, .05), (1199, .05), (1200, .05), (1201, None)])
def test_appendix7_literal_intervals(after, rate):
    for kind in ("hotel", "office", "residential"):
        facts = {} if kind == "office" else {"gzk_spp": (1000, after)}
        case = params.reconstruction_review(kind, 1000, after, cadastral_before=10,
                                            cadastral_after=100001, **facts)
        if rate is None:
            assert "scenario_rub" not in case
        else:
            assert float(case["rate"]) == rate
            assert float(case["scenario_rub"]) == pytest.approx(100000 * rate)
    assert params.lease_area_review(1000, 50, 200) == 1050


def test_2821_receipt_and_exceptions():
    facts = dict(received="2026-01-01", signed="2026-10-16", authority="ДИПП", agreement="МПТ",
                 years=6, use="office", approved=True, mkd=True)
    check = params.deferral_review
    assert check(**facts) == {"defer_from": "2026-01-01", "refund_before_signature": False}
    assert "обратиться" in check(**dict(facts, signed="2026-10-15"))
    assert check(**dict(facts, received="2026-12-31", signed="2027-01-15",
                        authority="ДГП", agreement="инфраструктурный"))["defer_from"] == "2026-12-31"
    for change in [dict(approved=False), dict(signed=None), dict(mkd=False), dict(years=7),
                   dict(received="2025-12-31"), dict(received="2027-01-01", signed="2027-02-01")]:
        assert check(**dict(facts, **change)) == params.UNKNOWN
    for excluded in ("hotel", "industrial", "integrated_logistics", "culture"):
        assert check(**dict(facts, use=excluded)) == params.UNKNOWN


def test_two_sources_and_delivery_of_non_price_alert(monkeypatch, tmp_path):
    original = params.grodno
    monkeypatch.setattr(params, "snapshot", snapshot)
    monkeypatch.setattr(params, "grodno", lambda c, at: dict(original(c, at), parking_permanent=123))
    missing = {params.PARK: {"result": "unreachable", "parameters": evidence()[params.PARK]["parameters"]}}
    report, queue = params.run(core, {}, NOW, checks=missing)
    assert [x["id"] for x in queue] == ["parameter-week"]
    assert next(x for x in report["rows"] if x["id"] == "parking_permanent")["status"] == params.UNKNOWN
    sent = []
    monkeypatch.setattr(core, "_telegram_token", lambda: "test")
    monkeypatch.setattr(core, "_telegram_webhook_enabled", lambda: True)
    monkeypatch.setattr(core, "_projects_remote_url", lambda *_: "")
    monkeypatch.setattr(core, "usage_admin_ids", lambda: {42, 43})
    monkeypatch.setattr(core, "chat_notification_overrides", lambda: {"43": {"normatives": False}})
    # Включая штатный сериализатор и проверку ответа. За границу процесса запрос не уходит.
    import io
    def accept(request, **kwargs):
        assert request.full_url == "https://api.telegram.org/bottest/sendMessage"
        payload = json.loads(request.data)
        assert payload["parse_mode"] == "HTML"
        sent.append((payload["chat_id"], payload["text"]))
        return io.BytesIO(json.dumps({"ok": True, "result": {"message_id": len(sent)}}).encode())
    monkeypatch.setattr(core.urllib.request, "urlopen", accept)
    monkeypatch.setattr(registry, "_ANNOUNCE_PATH", tmp_path / "queue.jsonl")
    monkeypatch.setattr(core.app.state, "normatives_announcements_take", registry.take_announcements, raising=False)
    monkeypatch.setattr(core.app.state, "normatives_delivery", registry.announcement_delivery, raising=False)
    registry._queue_announcements(queue)
    main._deliver_normatives_announcements()
    assert main._NORMATIVES_DELIVERY["sent"] == 1
    assert len(sent) == 1 and "Не проверены" in sent[0][1]
    for day, count in [(20, 2), (20, 2), (26, 2), (27, 3)]:
        report, queue = params.run(core, json.loads(json.dumps(report)),
                                   NOW.replace("20T", f"{day}T"), checks=evidence())
        registry._queue_announcements(queue)
        main._deliver_normatives_announcements()
        assert len(sent) == count
    assert all(chat == 42 for chat, _ in sent)
    assert all(x in sent[1][1] for x in ["2118-ПП", params.MSK, "123", "144", "PR"])
    assert "за неделю" in sent[-1][1]


def test_daily_due(monkeypatch):
    from datetime import datetime, timedelta
    class Clock(datetime):
        @classmethod
        def now(cls, tz):
            return datetime.fromisoformat(NOW).astimezone(tz)
    monkeypatch.setattr(registry, "datetime", Clock)
    for hours in (23, 24, 25):
        last = (datetime.fromisoformat(NOW) - timedelta(hours=hours)).isoformat()
        monkeypatch.setattr(registry, "_load_state", lambda: {"last_run_at": last})
        assert registry._watch_due(24) == (hours >= 24)


def test_trace_backward_from_result_through_hidden_fallback():
    from scripts.normative_trace import trace
    sources = {"engine/a.py": """def output(data, mode=True):
    'test 123'
    unused = 789
    if mode:
        total = data.get('value', 10)
    else:
        total = fallback()
    return total
""", "engine/b.py": "def fallback(): return 100 * 1.234"}
    hits, technical = trace(sources, {"engine/a.py": "output"})
    assert ("engine/a.py", 3) not in hits
    assert technical == {("engine/a.py", 2): "AST docstring"}
    assert all(("engine/a.py", line) in hits for line in [1, 4, 5, 7])
    assert hits["engine/b.py", 1] == ["engine/a.py:output", "engine/b.py:fallback"]
    with pytest.raises(ValueError):
        trace(sources, {"engine/a.py": "missing"})


def test_solmanovo_against_separate_source_pack():
    import math
    import mo_rngp_reference as ref
    _, social = params.solmanovo(core)
    residents = math.ceil(65361 / ref.LAND_POPULATION_PER_FLAT_AREA["value"])
    for key, rule, step in [("school", ref.SOCIAL_SCHOOL_PLACES, 25),
                            ("kindergarten", ref.SOCIAL_KINDERGARTEN_PLACES, 1)]:
        assert rule["official_source"] and rule["status"] == "CONFIRMED_PRIMARY"
        assert social[key]["places"] == math.ceil(residents * rule["value"] / 1000 / step) * step
    for key, rule in [("temporary", ref.PARKING_TEMPORARY_RATE), ("permanent", ref.PARKING_PERMANENT_RATE)]:
        assert social["parking"][key+"_spaces"] == math.ceil(residents * rule["value"] / 1000)


def test_mo_observation_needs_amending_text_and_live_output(monkeypatch):
    text = "1420-ПП 26 октября 2026 5.18 цифры «65» заменить цифрами «50», цифры «135» заменить цифрами «109»"
    key = "mo-1420-rngp"
    proof = {key: {"result": "ok", "parameters": params.extract(key, text)}}
    monkeypatch.setattr(params, "snapshot", snapshot)
    pay, social = params.solmanovo(core)
    social["school"]["required_places"] += 1
    monkeypatch.setattr(params, "solmanovo", lambda _, at: (pay, social))
    first, queue = params.run(core, {}, NOW, checks=proof)
    assert queue[0]["id"] == "parameter-mo_school"
    assert params.MO in queue[0]["message"]
    assert params.run(core, first, NOW, checks=proof)[1] == []
    assert params.run(core, {}, NOW, checks={})[1][0]["id"] == "parameter-week"


def test_territorial_keys_reject_duplicates_and_missing_is_not_zero(tmp_path):
    from scripts.normative_trace import table_values
    tables = {"test.csv": ("mo.kd", "district", ["kd"])}
    p = tmp_path / "test.csv"
    p.write_text("district,kd\nA,0\nB,\n")
    a, b = table_values(tmp_path, tables)
    assert a["value"] == 0 and b["value"] is None
    assert a["id"] == "mo.kd/A/kd"
    for row in ["A,1", "C,nan", "C,-1"]:
        p.write_text("district,kd\nA,0\n" + row)
        with pytest.raises(ValueError):
            list(table_values(tmp_path, tables))


def test_unrecognised_act_is_not_a_second_source(monkeypatch):
    monkeypatch.setattr(params, "snapshot", snapshot)
    original = params.grodno
    monkeypatch.setattr(params, "grodno", lambda c, at: original(c, "2026-10-28", replay=True))
    for text in ["DDoS-Guard", "1,9775", "29 октября 2026 г. № 442 1. Утвердить с 29 октября 2026 коэффициент изменения цен 1,9775"]:
        assert not params.extract(params.DGI, text, next(e for e in registry._load_registry() if e["id"] == params.DGI))
    for result in ("unreachable", "changed", "review_required"):
        proof = evidence()
        proof[params.DGI]["result"] = result
        report, queue = params.run(core, {}, NOW, checks=proof)
        row = next(r for r in report["rows"] if r["id"] == "ownershipfallback")
        assert row["status"] == params.UNKNOWN and not row["confirmed"]
        assert [event["id"] for event in queue] == ["parameter-week"]


def test_kuntsevo_needs_territory():
    from scripts.normative_trace import table_values, TABLES
    key = "data/moscow_parking_k2.csv"
    rows = table_values(Path(__file__).parents[1], {key: TABLES[key]})
    row = next(r for r in rows if r["id"] == "msk.attached/Кунцево/k2")
    assert row["value"] is None and "эксклава" in row["condition"]


def test_new_order_alerts_before_version_is_merged(monkeypatch):
    old = core.vri_manual_payment(ROWS, .1161, rates_at=NOW[:10])
    data = snapshot()
    data["costIndicators"][params.K1] = 2.1234
    data["costIndicatorMeta"][params.K1].update(actNumber="№ 999", effectiveFrom="2026-12-02",
                                                editionDate="2026-12-01")
    monkeypatch.setattr(params, "snapshot", lambda: data)
    report, events = params.run(core, {}, NOW)
    assert [event["id"] for event in events] == ["parameter-week"]
    # Тестовый приказ пока является только карточкой обхода, без price_k1.
    entry = dict(id="test-999", issuer="ДГИ Москвы", scope="Москва", cited_as=["№ 999"],
                 adopted_at="2026-12-01", effective_from="2026-12-02", clause="п. 1",
                 source_url="https://example.test/999", pr="https://example.test/pr/123")
    text = "1 декабря 2026 г. № 999 1. Утвердить с 2 декабря 2026 коэффициент изменения цен 2,1234."
    proof = params.extract(entry["id"], text, entry)
    assert proof["price"] == 2.1234
    checks = {entry["id"]: {"result": "ok", "parameters": proof}}
    report, events = params.run(core, report, NOW, [entry], checks)
    assert {event["id"] for event in events} == {"parameter-ownershipmanual",
        "parameter-ownershipfallback", "parameter-leasemanual"}
    assert all(all(fragment in event["message"] for fragment in ("№ 999", "2026-12-02",
               "2.1234", entry["pr"], params.MSK)) for event in events)
    candidate = report["pending"]["ownershipmanual"]["candidate"]
    assert candidate["status"] == "подготовить отдельный PR"
    assert candidate["price_k1"] == 2.1234 and candidate["source_url"] == entry["source_url"]
    assert not params.run(core, report, NOW, [entry], checks)[1]
    assert old == core.vri_manual_payment(ROWS, .1161, rates_at=NOW[:10])
