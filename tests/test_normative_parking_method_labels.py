"""Known counts, unknown operands and the declared average-flat estimate method."""
import copy
import html
import io
import json

import pytest
import main
from tests import page_blocks
from tests.test_normative_known_office_readiness import office_project

core = main.core


def _count_case(bundle, built, required):
    candidate = copy.deepcopy(bundle)
    parking = candidate["consolidated"]["parking"]
    parking["rows"] = parking["social_rows"] = []
    parking["provision"] = {"built": built, "required": required}
    parking["project_required"]["total"] = required
    return candidate


@pytest.mark.parametrize("built,required", [(None, 936), (916, None), (0, 0),
    (None, 0), (0, None), (None, None)])
def test_known_count_is_named_and_unknown_operand_is_not_called_zero(office_project, built, required):
    _, _, bundle = office_project
    candidate = _count_case(bundle, built, required)
    result = candidate["consolidated"]
    view = core.parking_provision_view(result["parking"])
    assert view["built"] == built and view["required"] == required and view["ratio"] is None
    label = view["label"]
    assert "не посчитана" not in label
    if required is not None:
        assert f"расчётная потребность {required} мест" in label
    elif built is not None:
        assert "расчётная потребность неизвестна" in label
    if built is None:
        assert "Число построенных мест" in label and "неизвест" in label
    else:
        assert label.startswith(f"{built} мест /")
    if required == 0:
        assert "соотношение не определено: нулевая расчётная потребность" in label
    assert core._result_snapshot(result)["parking_provision"] == label
    assert core.presentation_numbers(result)["parking"]["provision_label"] == label


@pytest.mark.parametrize("built,required", [(None, 936), (916, None), (0, 0)])
def test_unknown_operand_reason_and_known_count_reach_real_pdfs(office_project, built, required):
    from pypdf import PdfReader
    inputs, tep, bundle = office_project
    candidate = _count_case(bundle, built, required)
    result = candidate["consolidated"]
    label = " ".join(core.parking_provision_view(result["parking"])["label"].split())
    for payload in (core._build_developaid_pdf({"result": result, "inputs": inputs, "tep": tep}),
                    core.build_teaser_pdf(candidate, inputs, tep, None)):
        text = " ".join(" ".join(p.extract_text() or "" for p in PdfReader(io.BytesIO(payload)).pages).split())
        assert label in text


def _residential(inputs=None, count=100):
    inputs = dict(core.DEFAULT_INPUTS, vri_region="msk", **(inputs or {}))
    tep = {"apartments": {"saleable": 9800, "units": count}}
    resident = core.underground_parking_requirement(inputs, tep)
    demand = core.parking_demand(inputs, tep)
    requirement = core.project_parking_requirement(inputs, tep, demand)
    parking = dict(demand, project_required=requirement,
                   provision=core.parking_provision(requirement["total"], requirement))
    return inputs, tep, resident, parking


def test_average_120_is_a_declared_estimate_while_literal_mix_stays144():
    assert core.moscow_permanent_parking_by_average(20*50+80*110, 100)[0] == 120
    assert core.moscow_permanent_parking_by_mix(20, 0, 80) == 144
    _, _, resident, parking = _residential()
    assert resident["permanent"] == 120 and resident["guest"] == 12
    assert resident["estimate"] is True and "оценка, состава квартир до АГР нет" in resident["basis"]
    provision = core.parking_provision_view(parking)
    assert provision["built"] == provision["required"] == 132 and provision["ratio"] == 1
    assert provision["scenario"] and "в расчётном сценарии" in provision["label"]
    assert "оценка, состава квартир до АГР нет" in provision["label"] and "по норме" not in provision["label"]
    assert provision["missing"] == [] and provision["basis_readiness"]["gaps"] == []


def test_literal_p1_and_unchanged_city_remain_not_owner_average():
    _, _, p1, parking = _residential(count=0)
    assert p1["estimate"] is False and "пункт 1" in p1["basis"]
    assert not core.parking_provision_view(parking)["scenario"]
    assert "по норме" in core.parking_provision_view(parking)["label"]
    imported = {"_glavapu_import": {"normalized": {"apartment_area_sqm": 9800,
        "apartment_units": 100, "parking_permanent": 150, "parking_guest": 15}}}
    _, _, city, parking = _residential(imported)
    assert city["permanent"] == 150 and city["guest"] == 15 and city["estimate"] is False
    assert "по норме" in core.parking_provision_view(parking)["label"]
    imported["_glavapu_import"]["normalized"]["apartment_units"] = 99
    _, _, recalculated, parking = _residential(imported)
    assert recalculated["permanent"] == 120 and recalculated["estimate"] is True
    assert core.parking_provision_view(parking)["scenario"]


@pytest.mark.parametrize("method", [None, 1, "true", "false"])
def test_legacy_or_untyped_method_does_not_mean_literal(method):
    _, _, _, parking = _residential()
    parking["project_required"]["estimate"] = method
    parking["project_required"]["estimate_note"] = "do not infer the method from this text"
    got = core.parking_provision_view(parking)
    assert got["ratio"] == 1 and got["scenario"]
    assert "Метод расчёта потребности жителей неизвестен" in got["label"]
    assert "do not infer" not in got["label"] and "по норме" not in got["label"]
    parking["project_required"].pop("estimate")
    assert "Метод расчёта потребности жителей неизвестен" in core.parking_provision_view(parking)["label"]
    parking["provision"] = {"built": 132, "required": 132,
        "label": "132 мест / 132 по норме = 1,00×", "basis_readiness": {"status": "confirmed", "gaps": []}}
    printed, _ = page_blocks.run("let phaseBundle=null;let lastResult="+json.dumps({"parking":parking})+";",
                                "console.log(parkingProvisionText())")
    assert "по норме" not in printed and "Метод расчёта потребности жителей неизвестен" in printed


NODE_PREFIX = """
let inputs={underground_manual_spaces:132},tep={apartments:{saleable:9800,units:100},
 underground_parking:{label:'Подземный паркинг',units:132,gns:4620,total_area:4620,useful:0,saleable:0,transfer:0}};
function num(v){return String(v)}
function classRegion(){return 'msk'}
function withoutHousing(){return false}
const STANDALONE_OBJECTS=[];
"""


def test_page_average_factory_and_shortfall_use_explicit_estimate():
    printed, _ = page_blocks.run(NODE_PREFIX, "console.log(JSON.stringify(permanentByNorm(9800,100)));"
        "inputs.underground_manual_spaces=1;console.log(undergroundShortfallNote());"
        "tep.apartments.units=0;console.log(JSON.stringify(normativeUnderground()));")
    rows = printed.splitlines()
    average = json.loads(rows[0])
    assert average["permanent"] == 120 and average["estimate"] is True
    assert "оценка, состава квартир до АГР нет" in average["basis"]
    assert "оценка потребности — 132" in rows[1] and "потребность по норме" not in rows[1]
    assert json.loads(rows[2])["estimate"] is False


def test_actual_tep_html_calls_average_an_estimate():
    frame = """
const tepBody={innerHTML:'',rows:[],appendChild(x){this.rows.push(x)}};
const document={createElement(){return {innerHTML:'',className:''}}};
const MKD_PRODUCTS=[],TEP_SOCIAL_INPUTS={},TEP_RATIOS={},TEP_ROW_SWITCH={},TEP_ROW_INPUTS={};
function repairParkingFromGlavapu(){}
function partialTepMode(){return false}
function tepGroupRows(){return [{keys:['underground_parking']}]}
function parkingByHand(){return false}
function tepRowSwitches(){return ''}
function objectParkingNote(){return ''}
function inputDisplay(v){return String(v||0)}
function escapeHtml(v){return String(v)}
function updateTepTotals(){}
function renderTepRatioNote(){}
"""
    printed, _ = page_blocks.run(NODE_PREFIX+frame,
        "renderTep();console.log(tepBody.rows.map(x=>x.innerHTML).join(' '))")
    assert "По оценке:" in printed and "Оценка потребности:" in printed
    assert "оценка, состава квартир до АГР нет" in printed and "По нормативу:" not in printed


def test_average_method_reaches_ordinary_telegram_and_plato(monkeypatch):
    _, _, _, parking = _residential()
    label = core.parking_provision_view(parking)["label"]
    assert core._result_snapshot({"parking": parking})["parking_provision"] == label
    printed, _ = page_blocks.run("let phaseBundle=null;let lastResult="+json.dumps({"parking":parking})+";",
                                "console.log(parkingProvisionText())")
    assert printed.strip() == label
    sent = []
    monkeypatch.setattr(core, "_telegram_verify_session", lambda _: {"chat_id": 42, "cad": []})
    monkeypatch.setattr(core, "_telegram_user_allowed", lambda _: True)
    monkeypatch.setattr(core, "_telegram_send_message", lambda _chat, text, **_kw: sent.append(text))
    monkeypatch.setattr(core, "_telegram_web_app_url", lambda *_a, **_kw: "https://example.org/")
    core.telegram_result(core.TelegramResultRequest(session="test", summary={"parking_provision_label": printed.strip()}))
    assert sent and label in html.unescape(" ".join(sent))


def test_page_city_recalculation_transports_the_same_explicit_method():
    n = {"apartment_area_sqm": 9800, "apartment_units": 100,
         "parking_permanent": 150, "parking_guest": 15}
    tail = "inputs._glavapu_import={normalized:"+json.dumps(n)+"};console.log(JSON.stringify(getGlavapuUnderground()));"
    tail += "inputs._glavapu_import.normalized.apartment_units=99;console.log(JSON.stringify(getGlavapuUnderground()));"
    printed, _ = page_blocks.run(NODE_PREFIX, tail)
    unchanged, recalculated = [json.loads(row) for row in printed.splitlines()]
    assert unchanged["permanent"] == 150 and unchanged["estimate"] is False
    assert recalculated["permanent"] == 120 and recalculated["estimate"] is True
    assert "оценка, состава квартир до АГР нет" in recalculated["basis"]


@pytest.fixture(scope="module")
def full_moscow_project(office_project):
    inputs, tep, _ = office_project
    inputs = dict(inputs, vri_region="msk")
    bundle = core._run_authoritative_model(inputs, copy.deepcopy(tep), [], None)
    provision = bundle["consolidated"]["parking"]["provision"]
    assert (provision["built"], provision["required"]) == (1199, 1215)
    assert provision["ratio"] == pytest.approx(1199/1215)
    assert provision["scenario"] and "оценка, состава квартир до АГР нет" in provision["label"]
    return inputs, tep, bundle


def test_full_moscow_estimate_reaches_real_report_and_teaser(full_moscow_project):
    from pypdf import PdfReader
    inputs, tep, bundle = full_moscow_project
    result = bundle["consolidated"]
    expected = " ".join(result["parking"]["provision"]["label"].split())
    assert "по норме" not in expected
    assert "приобъектные места нежилья не учтены" not in expected
    assert core._result_snapshot(result)["parking_provision"] == result["parking"]["provision"]["label"]
    for payload in (core._build_developaid_pdf({"result":result,"inputs":inputs,"tep":tep}),
                    core.build_teaser_pdf(bundle, inputs, tep, None)):
        text = " ".join(" ".join(p.extract_text() or "" for p in PdfReader(io.BytesIO(payload)).pages).split())
        assert expected in text


def test_full_moscow_estimate_reaches_standalone_visible_workbook(full_moscow_project):
    import openpyxl
    import v4_dashboard
    from xlsx_eval import Evaluator
    inputs, tep, bundle = full_moscow_project
    expected = bundle["consolidated"]["parking"]["provision"]["basis_note"]
    assert "приобъектные места нежилья не учтены" not in expected
    payload, _, _ = core.build_project_workbook(inputs, tep, [], None)
    book = openpyxl.load_workbook(io.BytesIO(payload), data_only=False)
    try:
        evaluator = Evaluator(book)
        assert evaluator.cell(v4_dashboard.DATA_SHEET, f'C{v4_dashboard.DATA_ROWS["parking_built_total"]}') == 1199
        assert evaluator.cell(v4_dashboard.DATA_SHEET, f'C{v4_dashboard.DATA_ROWS["parking_required_total"]}') == 1215
        assert evaluator.cell(v4_dashboard.DATA_SHEET, f'C{v4_dashboard.DATA_ROWS["parking_provision"]}') == pytest.approx(1199/1215)
        note_formula = "=" + v4_dashboard.data_cell("parking_basis_note")
        visible = [cell for row in book[v4_dashboard.DASHBOARD_SHEET] for cell in row if cell.value == note_formula]
        assert len(visible) == 1
        assert evaluator.cell(v4_dashboard.DASHBOARD_SHEET, visible[0].coordinate) == expected
        assert "оценка, состава квартир до АГР нет" in expected and visible[0].alignment.wrap_text
    finally:
        book.close()
