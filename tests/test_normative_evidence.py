"""Отдельная приёмка скана, применимости, двух участков и журнала."""
import csv
import re
from datetime import date
from decimal import Decimal
import hashlib
import json
from pathlib import Path

from fastapi.testclient import TestClient
import pytest

import main
import normatives_registry as registry
import normative_parameters as audit
from scripts import check_moscow_kr as kr

core = main.core
ROOT = Path(__file__).parents[1]


def test_all_quarter_pairs_and_recognition_thresholds():
    path = ROOT / "docs/normative/moscow_kr_2226.tsv"
    assert hashlib.sha256(path.read_bytes()).hexdigest() == "64ca5ca925f7c5df26aceafc4a3240127a95ac3d6529ea9563eacac8d2e76f58"
    with path.open() as source:
        rows = list(csv.DictReader(source, delimiter="\t"))
    assert len(rows) == len({r["quarter"] for r in rows}) == 3122
    assert [int(r["row"]) for r in rows] == list(range(1, 3123))
    assert {int(r["page"]) for r in rows} == set(range(490, 519))
    decoded = [(int(r["row"]), int(r["page"]), r["quarter"], r["kr"],
                float(r["loss"]), float(r["margin"])) for r in rows]
    expected = [(r["text_quarter"], r["text_kr"]) for r in rows]
    assert all(r[-1] == "match" for r in kr.compare(decoded, expected))
    assert expected[1161] == ("77:07:0008006", "0,1161")
    assert expected[216] == ("77:01:0004023", "0,1497")
    assert core.MOSCOW_QUARTER_REFERENCE[expected[216][0]]["rent_coeff"] == .1497
    decoded[0] = (*decoded[0][:4], .04, .2)
    decoded[1] = (*decoded[1][:4], .01, .01)
    expected[2] = (expected[2][0], "0,0000")
    assert [r[-1] for r in list(kr.compare(decoded, expected))[:3]] == [
        "unreadable", "unreadable", "different"]
    with pytest.raises(ValueError):
        list(kr.compare(decoded[1:], expected))


def test_exact_owner_boundary_only_blocks_legal_accrual():
    def schedule(amount=100_000_000, right="ownership", **kw):
        return core.build_vri_schedule(dict(vri_region="msk", vri_payment_mode="installment",
            land_right=right, rate_start_pct=12), amount, date(2026, 12, 20), **kw)
    with pytest.raises(ValueError, match="3.1 и 3.2"):
        schedule(legal=True)
    current, history = schedule(), schedule(replay=True)
    assert current["settings"]["legal_accrual"] == "blocked"
    assert current["rows"] == history["rows"] and len(history["rows"]) == 4
    assert "legal_accrual" not in history["settings"]
    assert len(schedule(99_999_999.99, legal=True)["rows"]) == 4
    assert len(schedule(100_000_000.01, legal=True)["rows"]) == 12
    assert "legal_accrual" not in schedule(right="lease")["settings"]
    assert audit.installment_review(100_000_000, right="lease", months_left=50) == 36


def test_real_sites_separate_scenario_from_certification():
    rows = {r["id"]: r for r in audit.regional(core, {}, "2026-12-20")}
    for key, expected in [("mo48_sol", 1231635724.16), ("mo48_myt", 5224427389.33)]:
        assert rows[key]["actual"] == rows[key]["expected"] == expected
        assert rows[key]["status"] == audit.UNKNOWN and not rows[key]["confirmed"]
    assert "ООПТ" in rows["mo48_myt"]["detail"]
    assert "2.6" in rows["mo48_sol"]["detail"]
    payment, social = audit.mytishchi(core)
    assert payment["upks_p_basis"].startswith("округ")
    assert payment["delta_rub"] == 264160463.52
    assert social["population"] == 7839 and social["school"]["places"] == 875
    assert all(r["expected"] is None for r in audit.regional(core, {}, "2027-01-01")
               if r["id"].startswith("mo48_"))


@pytest.mark.parametrize("changes", [
    {"at":"invalid"}, {"months_extra":float("nan")}, {"at":"2026-03-26"},
    {"at":"2026-03-27"}, {"at":"2026-10-15"}, {"months_extra":11}, {"guaranteed":98.99}, {"approved_cost":98.99},
    {"agreement":False}, {"eligible":None}, {"guarantee_valid":False}, {"area_basis":"density"},
    {"evidence":{}}, {"evidence":{"result":"ok"}},
    {"evidence":{"result":"unreachable","verified_text":True}}, {"gross":0}, {"gross":-10}])
def test_ksu_cannot_be_certified_by_arithmetic(changes):
    facts = dict(at="2026-10-16", gross=100, requested=99, approved_cost=100, guaranteed=100,
                 months_extra=12, agreement=True, guarantee_valid=True, eligible=True,
                 evidence={"result":"ok","verified_text":True}, area_basis="ppt_and_pmt")
    assert audit.mo48_review(**dict(facts, **changes)) is None
    for amount in [1, 98.99, 99, 100]:
        reference = audit.mo48_review(**dict(facts, requested=amount))
        assert Decimal(str(core.mo_vri_compensation(100, amount)["payment_used_rub"])) == reference


@pytest.fixture
def disk(tmp_path, monkeypatch):
    monkeypatch.setattr(registry, "_ANNOUNCE_PATH", tmp_path / "pending.jsonl")
    monkeypatch.setattr(registry, "_STATE_PATH", tmp_path / "watch.json")
    monkeypatch.setattr(registry, "_ENGINE", None)
    monkeypatch.setattr(registry, "_load_registry", lambda: [dict(id="a", short_name="act")])
    monkeypatch.setattr(registry, "_probe", lambda *_: {"result":"unreachable","message":"offline"})
    return tmp_path


@pytest.mark.parametrize("after_write", [False, True])
def test_restart_between_queue_and_watch_state(disk, monkeypatch, after_write):
    save = registry._save_state
    def interrupt(state):
        if after_write:
            save(state)
        raise SystemExit
    with monkeypatch.context() as m:
        m.setattr(registry, "_save_state", interrupt)
        with pytest.raises(SystemExit):
            registry._run_check()
    assert (disk / "pending.jsonl.txn").exists()
    assert registry._load_state()["checks"]["a"]["result"] == "unreachable"
    registry._run_check()
    assert [r["id"] for r in registry.take_announcements()] == ["a"]
    assert not (disk / "pending.jsonl.txn").exists()


def test_migrate_legacy_once_even_when_interrupted(disk, monkeypatch):
    registry._queue_announcements([{"id":"new"}])
    old = disk / "pending.jsonl.taken"
    old.write_text('{"id":"old"}\n')
    unlink = Path.unlink
    def crash(path, *args, **kwargs):
        if path == old:
            raise SystemExit
        return unlink(path, *args, **kwargs)
    with monkeypatch.context() as m:
        m.setattr(Path, "unlink", crash)
        with pytest.raises(SystemExit):
            registry.take_announcements()
    for _ in range(2):
        assert [r["id"] for r in registry.take_announcements()] == ["old","new"]
    assert not old.exists()


def test_mixed_hosts_cannot_consume_queue(disk, monkeypatch):
    monkeypatch.setattr(core, "_telegram_token", lambda: "test")
    monkeypatch.setattr(core.app.state, "normatives_announcements_take", registry.take_announcements, raising=False)
    registry._queue_announcements([{"id":"unconfirmed"}])
    old = core._web_login_sign("normatives-announcements", 0)
    route = "/internal/normatives/announcements"
    assert TestClient(core.app).post(route, json={"sign":old,"chat_id":0}).status_code == 403
    monkeypatch.setattr(core, "usage_admin_ids", lambda:{42})
    monkeypatch.setattr(core, "_telegram_webhook_enabled", lambda: True)
    monkeypatch.setattr(core, "_projects_remote_url", lambda *_: route)
    def old_host(url, payload, timeout):
        assert payload["sign"] != old
        raise RuntimeError("403")
    monkeypatch.setattr(core, "_core_post", old_host)
    monkeypatch.setattr(core, "_telegram_send_message", lambda *_: pytest.fail("external delivery"))
    with pytest.raises(RuntimeError, match="403"):
        main._deliver_normatives_announcements()
    assert registry.take_announcements() == [{"id":"unconfirmed"}]


def test_mo_price_and_kd_tables_against_published_texts():
    directory = ROOT / "docs/normative"
    text = (directory / "mo_1745/1745-PP_kodeks.txt").read_text()
    groups = text[text.index(" 1 Балашиха, Долгопрудный"):].split("Электронный текст")[0]
    kd = {}
    for group in re.split(r"(?m)^ [123] ", groups)[1:]:
        rate = int(re.search(r"(\d+)%", group)[1]) / 100
        names = re.sub(r"\d+%", "", group).replace("-\n ", "-")
        for name in " ".join(names.split()).split(", "):
            kd[name] = rate
    assert len(kd) == 56
    with (ROOT / "data/mo_vri_kd.csv").open() as source:
        assert kd == {r["municipality"]:float(r["kd"]) for r in csv.DictReader(source)}
    text = (directory / "mo_114r/114-R_2026-04-28.txt").read_text()
    prices = {name:int(rate) for name, rate in re.findall(r"(?m)^ \d+ (.+?) (\d+)$", text)}
    assert len(prices) == 56
    prices["Московская область (среднее)"] = int(re.search(r"в размере (\d+) рублей", text)[1])
    with (ROOT / "data/mo_market_price.csv").open() as source:
        assert len(list(csv.DictReader(source))) == len(prices)
    for name, expected in prices.items():
        canonical = core._mo_district_upks(name)["district"] or name
        price, _, _, basis = core._mo_market_price_for(canonical)
        expected_basis = "среднее по области" if "среднее" in name else "округ"
        assert (name, price, basis) == (name, expected, expected_basis)
    # Отдельный путь без канонизации. Не засчитывать среднее как цену округа.
    missing = {name for name in prices if core._mo_market_price_for(name)[3] != "округ"}
    assert missing == {"Московская область (среднее)"}
    for name, expected in prices.items():
        if "среднее" not in name:
            assert core._mo_market_price_for(name, legal=True)[0] == expected
            canonical = core._mo_district_upks(name)["district"]
            assert canonical and core._mo_vri_kd_for(name)[0] == core._mo_vri_kd_for(canonical)[0] is not None
    for name, expected in kd.items():
        assert core._mo_vri_kd_for(name)[0] == expected


def test_verified_amendment_sources_do_not_certify_full_mo_rule():
    acts = {r["id"]: r for r in json.loads((ROOT / "data/normatives/registry.json").read_text())}
    entry = acts["mo-1745-vri-kd"]
    urls = {r["url"] for r in entry["verification"]["sources"]}
    assert "https://mosreg.ru/download/document/1352146" in urls
    assert "https://mosreg.ru/download/document/1373919" in urls
    assert entry["status"] == "not_confirmed"
    from scripts.moscow_money_gate import mo_acceptance
    blockers = list(mo_acceptance(acts, audit.inventory()))
    assert any("mo.48" in x for x in blockers)
    assert any("mo.ksu" in x for x in blockers)
