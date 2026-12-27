import csv
from datetime import date
import io
import json
from pathlib import Path

import openpyxl
import pytest
import normative_parameters as audit
from scripts import moscow_money_gate as gate
from tests.test_mo_district_controls import core, alekseevo

ROOT = Path(__file__).parents[1]
JAN = date(2027, 1, 1)


def evidence():
    acts = {r["id"]:r for r in json.loads((ROOT / "data/normatives/registry.json").read_text())}
    return acts, next(r for r in audit.inventory() if r["id"] == "mo.ksr")


def test_379r_evidence():
    acts, rule = evidence()
    doc = acts["mo-379r-market-price"]
    for day in (JAN, date(2027,6,30)):
        assert gate.ksr_379_evidence(doc,rule,day)
        assert "последующие" in gate.ksr_blocker(acts,rule,day)
    for day in (date(2026,12,31),date(2027,7,1)):
        assert not gate.ksr_379_evidence(doc,rule,day)
    doc["status"] = "verified"
    assert gate.ksr_blocker(acts,rule,JAN)
    assert gate.ksr_blocker(acts,rule,date(2026,12,31)) is None
    with (ROOT / "docs/normative/mo-379r-followup.tsv").open() as f:
        assert [int(r["number_R"]) for r in csv.DictReader(f, delimiter="\t")] == list(range(380,618))
    snap = core._mo_dated_prices(JAN)
    assert snap["prices"][core._MO_MARKET_PRICE_REGION_KEY] == 205147
    assert len(snap["prices"]) == 57


@pytest.mark.parametrize("filename",["mo_379r.pdf","mo_market_price_379r.csv"])
def test_changed_bytes_fail(monkeypatch,filename):
    acts,rule=evidence()
    read=Path.read_bytes
    monkeypatch.setattr(Path,"read_bytes",lambda p:read(p)+(b"x" if p.name==filename else b""))
    assert not gate.ksr_379_evidence(acts["mo-379r-market-price"],rule,JAN)


@pytest.mark.parametrize("field",["through","rows_verified","table_sha256","region_average","published","archive_sha256"])
def test_changed_proof_fails(field):
    acts,rule=evidence()
    doc=acts["mo-379r-market-price"]
    doc["verification"]["municipal_price_review"][field]=None
    assert not gate.ksr_379_evidence(doc,rule,JAN)


def test_dated_report_and_freshness(monkeypatch,tmp_path):
    monkeypatch.setattr(core,"_MO_MARKET_PRICE_PATH",tmp_path/"candidate.csv")
    monkeypatch.setattr(core,"_mo_market_price",None)
    monkeypatch.setattr(audit,"snapshot",lambda:{})
    core._mo_market_price_save([dict(municipality="Одинцовский городской округ",price_rub_per_sqm=77777)],"test","test")
    for ts,day,act,price in [("20:59:59","2026-12-31","114-Р",223135),("21:00:00","2027-01-01","379-Р",232573)]:
        report,_=audit.run(core,{},"2026-12-31T"+ts+"Z")
        rows={r["id"]:r for r in report["rows"]}
        assert rows["mo_price"]["actual"]==price
        for key in ["mo48_sol","mo48_myt","mo_price"]:
            assert act in rows[key]["document"] and rows[key]["status"]==audit.UNKNOWN
        for key in ["mo48_sol","mo48_myt"]:
            assert rows[key]["actual"]==rows[key]["expected"] and rows[key]["actual"]>0
        fresh=next(r for r in core.reference_freshness(date.fromisoformat(day)) if r["key"]=="mo_market_price")
        assert act in fresh["source"]
        if price==232573:
            assert fresh["valid_until"]=="2027-06-30" and fresh["review_required"] and fresh["stale"]
    rows={r["id"]:r for r in audit.regional(core,{},"2027-07-01")}
    assert rows["mo_price"]["actual"] is None and rows["mo48_sol"]["expected"] is None


def test_expired_reason(alekseevo):
    with pytest.raises(core.HTTPException) as e:
        alekseevo(application_date="2027-07-01")
    assert e.value.status_code==422 and "Кср на дату не подтверждён" in e.value.detail


def test_unknown_district_excel():
    r=core.mo_calculate(core.MoCalculateRequest(site_area_ha=1,district="Нет округа"))
    x=dict(core.DEFAULT_INPUTS,vri_region="mo")
    x.update(r["inputs"])
    x["_mo_calc"]=r
    book=core.build_project_workbook(x,core.TEP_DEFAULT,[],None,project_name="Нет округа")[0]
    wb=openpyxl.load_workbook(io.BytesIO(book),read_only=True)
    try:
        text=" ".join(str(c) for row in wb["Источники"].values for c in row)
        assert "114-Р" not in text and "379-Р" not in text
    finally:
        wb.close()


def test_volume_cannot_replace_shipped_files(monkeypatch,tmp_path):
    ref=tmp_path/"reference_data"
    (ref/"ksr").mkdir(parents=True)
    (ref/"normatives_registry.json").write_text("[]")
    (tmp_path/"data").mkdir()
    monkeypatch.setitem(core._mo_dated_prices.__globals__,"__file__",str(tmp_path/"main_legacy.py"))
    for name in ("mo_market_price.csv","mo_market_price_379r.csv"):
        (tmp_path/"data"/name).write_text("stale")
        (ref/"ksr"/name).write_bytes((ROOT/"data"/name).read_bytes())
    assert core._mo_dated_prices(JAN)["edition"]=="mo-379r-market-price"
    assert core._mo_dated_prices(date(2026,12,31))["edition"]=="mo-114r-market-price"


def test_trace_keeps_both_editions(monkeypatch,tmp_path):
    from scripts import normative_trace as trace
    acts,_=evidence()
    table = {k:v for k,v in trace.TABLES.items() if v[0]=="mo.ksr"}
    values = list(trace.table_values(ROOT, table))
    monkeypatch.setattr(trace,"table_values",lambda root: values)
    trace.table_report(ROOT,tmp_path/"scope.md",{r["id"]:r for r in audit.inventory()},acts)
    cells = [json.loads(line) for line in (tmp_path/"tables.jsonl").read_text().splitlines()]
    assert len(cells)==len({r["id"] for r in cells})==114
    for cell in cells:
        if "379r" in cell["file"]:
            assert cell["source"].endswith("/1375299") and cell["since"]=="2027-01-01"
        else:
            assert cell["since"]=="2026-07-01"
        assert cell["status"]=="не подтверждено"


def test_rebound_carriers():
    from scripts.normative_coverage import candidates
    path = "engine/mo_calc.py"
    source=(ROOT/path).read_bytes()
    lines=source.decode().splitlines()
    bindings=json.loads((ROOT/"reference_data/normative_sites.json").read_text())
    actual={lines[n-1].strip():bindings.get(k) for k,n in candidates(path,source)}
    for prefix,group in [('def _mo_market_price_for(', 'mo.ksr'),
                         ('"ksr": None if req.', 'mo.ksr'), ('if not upks["district"]:', 'mo.48'),
                         ('if not req.replay and not req.market_price_rub_per_sqm', 'mo.48')]:
        assert [v for k,v in actual.items() if k.startswith(prefix)]==[group]
