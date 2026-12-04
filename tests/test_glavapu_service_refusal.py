"""Недоступность ГлавАПУ не является ответом об участке или его регионе."""

from __future__ import annotations

import io
import json
import ssl
import urllib.error
from pathlib import Path

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

import main as wrapper
from tests import page_blocks

core = wrapper.core
NUMBERS = ["77:01:0002014:6331", "77:09:0004014:13"]
EMPTY_TERRITORY = "Анализ территории не найден или БД вернула пустой результат"
MARKER = "X-DevelopAid-Source-Result"


@pytest.fixture(autouse=True)
def local_core(monkeypatch):
    monkeypatch.setattr(core, "_MO_CALC_API_URL", "")


def http_error(monkeypatch, status, body, *, headers=None):
    calls = []

    def fail(request, **kwargs):
        calls.append(json.loads(request.data))
        raw = body if isinstance(body, bytes) else json.dumps(body).encode()
        raise urllib.error.HTTPError(request.full_url, status, "private upstream reason",
                                     headers or {}, io.BytesIO(raw))

    monkeypatch.setattr(core.urllib.request, "urlopen", fail)
    return calls


@pytest.mark.parametrize("status", [400, 401, 403, 404, 405, 410, 422, 429, 500, 502, 503])
@pytest.mark.parametrize("body", [b"<html>private upstream body</html>",
                                  {"detail": "private upstream body"}])
def test_source_http_failure_stays_unknown_and_does_not_probe(monkeypatch, status, body):
    calls = http_error(monkeypatch, status, body)
    with TestClient(core.app) as client:
        response = client.post("/cadastral/analyze", json={"cadastral_numbers": NUMBERS})
    assert response.status_code == 502
    assert len(calls) == 1
    assert MARKER not in response.headers
    data = response.json()
    assert list(data) == ["detail"]  # нет выдуманных recognized/missing/нулевой территории
    assert f"HTTP {status}" in data["detail"]
    assert "ГлавАПУ" in data["detail"]
    assert "не получены" in data["detail"]
    assert not any(word in response.text for word in ("private", "<html>", "проверьте номер", "не нашёл"))
    assert core._glavapu_knows_number(NUMBERS[0]) is None
    assert len(calls) == 2  # один прямой вопрос; внутренних повторов нет


@pytest.mark.parametrize("field", ["message", "detail"])
def test_only_the_known_structured_400_is_a_parcel_refusal(monkeypatch, field):
    http_error(monkeypatch, 400, {field: EMPTY_TERRITORY})
    with TestClient(core.app) as client:
        response = client.post("/cadastral/analyze", json={"cadastral_numbers": NUMBERS[0]})
    assert response.status_code == 400
    assert response.headers[MARKER] == "territory-not-found"
    assert core._glavapu_knows_number(NUMBERS[0]) is False


@pytest.mark.parametrize("oversized", [False, True])
def test_400_refusal_requires_a_complete_bounded_json_body(monkeypatch, oversized):
    raw = json.dumps({"message": EMPTY_TERRITORY}, ensure_ascii=False).encode()
    if oversized:
        raw += b" " * (8192 - len(raw)) + b"not-json-after-the-limit"
    calls = http_error(monkeypatch, 400, raw)
    with TestClient(core.app) as client:
        response = client.post("/cadastral/analyze", json={"cadastral_numbers": NUMBERS if oversized else NUMBERS[0]})
    assert response.status_code == (502 if oversized else 400)
    assert response.headers.get(MARKER) == (None if oversized else "territory-not-found")
    assert len(calls) == 1
    assert "not-json" not in response.text


def test_known_words_in_unstructured_or_other_status_errors_are_not_a_parcel_verdict(monkeypatch):
    for status, body in [(400, EMPTY_TERRITORY.encode()), (403, {"message": EMPTY_TERRITORY}),
                         (404, {"detail": EMPTY_TERRITORY})]:
        calls = http_error(monkeypatch, status, body)
        assert core._glavapu_knows_number(NUMBERS[0]) is None
        assert len(calls) == 1


@pytest.mark.parametrize("error", [urllib.error.URLError("private network reason"),
                                   TimeoutError("private timeout"), OSError("private socket")])
def test_network_failure_does_not_probe_or_disclose_the_exception(monkeypatch, error):
    calls = []

    def fail(*args, **kwargs):
        calls.append(1)
        raise error

    monkeypatch.setattr(core.urllib.request, "urlopen", fail)
    with pytest.raises(HTTPException) as failure:
        core._glavapu_analysis_with_diagnosis(NUMBERS)
    assert failure.value.status_code == 502
    assert "ГлавАПУ" in failure.value.detail and "private" not in failure.value.detail
    assert len(calls) == 1
    assert core._glavapu_knows_number(NUMBERS[0]) is None


@pytest.mark.parametrize("payload", [None, [], {"error": "private body"}, {},
    {"cadZU": {"features": []}, "insideMSC": False},
    {"cadZU": {"features": "wrong"}, "insideMSC": True},
    {"cadZU": {"features": [None]}, "insideMSC": True},
    {"cadZU": {"features": [{"properties": []}]}, "insideMSC": True},
    {"cadZU": {"features": [{"properties": {}}]}, "insideMSC": True},
    {"cadZU": {"features": [{"properties": {"cad_num": NUMBERS[0]}}]}, "insideMSC": True},
    {"cadZU": {"features": [{"properties": {"cad_num": NUMBERS[0]}}], "square": "wrong"}, "insideMSC": True},
    {"cadZU": {"features": [{"properties": {"cad_num": NUMBERS[0]}}]}}])
def test_incomplete_200_does_not_become_a_zero_or_outside_moscow(monkeypatch, payload):
    monkeypatch.setattr(core.urllib.request, "urlopen", lambda *a, **k: io.BytesIO(json.dumps(payload).encode()))
    with TestClient(core.app) as client:
        response = client.post("/cadastral/analyze", json={"cadastral_numbers": NUMBERS})
    assert response.status_code == 502
    assert list(response.json()) == ["detail"]
    assert "private" not in response.text
    assert core._glavapu_knows_number(NUMBERS[0]) is None


def test_genuine_success_keeps_the_source_values(monkeypatch):
    payload = json.loads((Path(__file__).parent / "fixtures/glavapu_analysis_stub_nagatino.json").read_text())
    monkeypatch.setattr(core.urllib.request, "urlopen", lambda *a, **k: io.BytesIO(json.dumps(payload).encode()))
    number = payload["cadZU"]["features"][0]["properties"]["cad_num"]
    with TestClient(core.app) as client:
        response = client.post("/cadastral/analyze", json={"cadastral_numbers": number})
    assert response.status_code == 200
    data = response.json()
    assert data["recognized"] == [number]
    assert data["territory"]["area_ha"] == payload["cadZU"]["square"]
    assert data["territory"]["inside_moscow"] is True
    assert data["coefficients"]["rent"] == payload["cadQuarter"]["coeff_rent"]
    assert data["source"]["service"] == core.urllib.parse.urlsplit(core._GLAVAPU_ANALYSIS_URL).netloc
    assert data["source"]["analysis_endpoint"] == core._GLAVAPU_ANALYSIS_URL.removeprefix("https://")


def test_source_request_contains_only_the_public_analysis_contract(monkeypatch):
    assert core._GLAVAPU_ANALYSIS_URL == "https://genplan.mos.ru/calc/api/analysis"
    payload = json.loads((Path(__file__).parent / "fixtures/glavapu_analysis_stub_nagatino.json").read_text())
    numbers = [payload["cadZU"]["features"][0]["properties"]["cad_num"]]
    calls = []

    def answer(request, timeout, *, context):
        assert isinstance(context, ssl.SSLContext)
        assert context.verify_mode == ssl.CERT_REQUIRED
        assert context.check_hostname is True
        calls.append(request)
        return io.BytesIO(json.dumps(payload).encode())

    monkeypatch.setattr(core.urllib.request, "urlopen", answer)
    core._glavapu_analysis_payload(numbers)
    assert len(calls) == 1
    request = calls[0]
    assert request.full_url == core._GLAVAPU_ANALYSIS_URL
    assert request.method == "POST"
    assert json.loads(request.data) == {"mode": "zu", "cad_numbers": numbers}
    assert dict(request.header_items()) == {"Accept": "application/json",
        "Content-type": "application/json; charset=utf-8", "User-agent": core.USER_AGENT}


def test_another_recognized_number_is_not_a_verdict_about_the_requested_parcel(monkeypatch):
    payload = {"cadZU": {"features": [{"properties": {"cad_num": NUMBERS[1], "square": 1}}]}, "insideMSC": True}
    monkeypatch.setattr(core.urllib.request, "urlopen", lambda *a, **k: io.BytesIO(json.dumps(payload).encode()))
    assert core._glavapu_knows_number(NUMBERS[0]) is None


@pytest.mark.parametrize("change", [
    {"cadZU": {"square": 1, "features": [{"properties": {"cad_num": NUMBERS[1], "square": 1}}]}},
    {"cadZU": {"square": 1, "features": [{"properties": {"cad_num": NUMBERS[0], "square": "wrong"}}]}},
    {"cadZU": {"square": 1, "features": [{"properties": {"cad_num": NUMBERS[0], "square": "NaN"}}]}},
    {"cadZU": {"square": 1, "features": [{"properties": {"cad_num": NUMBERS[0]}}]}},
    {"district": []}, {"district": {"properties": []}}, {"cadQuarter": []},
    {"rail_transport_availability": []}, {"transport_coeff_business_activity": []},
    {"pointPosition": []},
])
def test_wrong_parcel_or_malformed_nested_200_is_unknown_in_the_native_route(monkeypatch, change):
    payload = {"cadZU": {"square": 1, "features": [{"properties": {"cad_num": NUMBERS[0], "square": 1}}]},
               "insideMSC": True, **change}
    calls = []

    def answer(*args, **kwargs):
        calls.append(1)
        return io.BytesIO(json.dumps(payload).encode())

    monkeypatch.setattr(core.urllib.request, "urlopen", answer)
    with TestClient(core.app) as client:
        response = client.post("/cadastral/analyze", json={"cadastral_numbers": NUMBERS[0]})
    assert response.status_code == 502
    assert list(response.json()) == ["detail"]
    assert len(calls) == 1
    assert core._glavapu_knows_number(NUMBERS[0]) is None


def test_a_genuine_partial_subset_keeps_only_its_source_values(monkeypatch):
    payload = {"cadZU": {"square": 1, "features": [{"properties": {"cad_num": NUMBERS[0], "square": 1}}]},
               "insideMSC": True}
    monkeypatch.setattr(core.urllib.request, "urlopen", lambda *a, **k: io.BytesIO(json.dumps(payload).encode()))
    with TestClient(core.app) as client:
        response = client.post("/cadastral/analyze", json={"cadastral_numbers": NUMBERS})
    assert response.status_code == 200
    assert response.json()["recognized"] == [NUMBERS[0]]
    assert response.json()["missing"] == [NUMBERS[1]]
    assert response.json()["territory"]["area_ha"] == 1


@pytest.mark.parametrize("value", ["NaN", "Infinity", "-Infinity", "1e400"])
def test_nonfinite_json_numbers_are_unknown_even_in_optional_source_fields(monkeypatch, value):
    raw = json.dumps({"cadZU": {"square": 1, "features": [{"properties": {"cad_num": NUMBERS[0], "square": 1}}]},
                      "insideMSC": True, "cadQuarter": {"coeff_rent": "NUMBER"}}).replace('"NUMBER"', value).encode()
    monkeypatch.setattr(core.urllib.request, "urlopen", lambda *a, **k: io.BytesIO(raw))
    with TestClient(core.app) as client:
        response = client.post("/cadastral/analyze", json={"cadastral_numbers": NUMBERS[0]})
    assert response.status_code == 502
    assert list(response.json()) == ["detail"]
    assert core._glavapu_knows_number(NUMBERS[0]) is None


def test_malformed_json_with_a_known_refusal_message_is_not_a_domain_refusal(monkeypatch):
    raw = json.dumps({"message": EMPTY_TERRITORY, "invalid": "NUMBER"}).replace('"NUMBER"', 'NaN').encode()
    http_error(monkeypatch, 400, raw)
    assert core._glavapu_knows_number(NUMBERS[0]) is None


def test_an_unmarked_400_is_not_a_probe_verdict(monkeypatch):
    def fail(*args, **kwargs):
        raise HTTPException(status_code=400, detail="unrelated validation error")
    monkeypatch.setattr(core, "_glavapu_analysis_payload", fail)
    assert core._glavapu_knows_number(NUMBERS[0]) is None


def test_document_budget_uses_the_same_refusal_classification(monkeypatch):
    import document_processing

    stream = io.BytesIO(b"<html>private upstream body</html>")
    calls = []

    def fail(request, timeout):
        calls.append(request.full_url)
        raise urllib.error.HTTPError(request.full_url, 403, "private", {}, stream)

    monkeypatch.setattr(document_processing, "post_bytes", fail)
    with document_processing.operation(seconds=1):
        assert core._glavapu_knows_number(NUMBERS[0]) is None
    assert calls == [core._GLAVAPU_ANALYSIS_URL]
    assert stream.closed


def test_unanswered_probes_do_not_turn_into_a_domain_400(monkeypatch):
    def answer(numbers, timeout=30):
        if len(numbers) > 1:
            raise core._glavapu_territory_refusal(EMPTY_TERRITORY)
        raise HTTPException(status_code=502, detail="source unavailable")
    monkeypatch.setattr(core, "_glavapu_analysis_payload", answer)
    with pytest.raises(HTTPException) as failure:
        core._glavapu_analysis_with_diagnosis(NUMBERS)
    assert failure.value.status_code == 502
    assert not core._glavapu_is_territory_refusal(failure.value)


@pytest.mark.parametrize("path,status,marker,expected", [
    ("/cadastral/analyze", 400, "territory-not-found", 400),
    ("/cadastral/analyze", 400, "", 502),
    ("/cadastral/analyze", 403, "territory-not-found", 502),
    ("/cadastral/analyze", 502, "territory-not-found", 502),
    ("/land/lookup", 400, "territory-not-found", 502),
    ("/mo/calculate", 400, "territory-not-found", 502),
    ("https://other.invalid/cadastral/analyze", 400, "territory-not-found", 502),
])
def test_only_the_marked_first_party_analysis_refusal_survives_forwarding(monkeypatch, path, status, marker, expected):
    monkeypatch.setattr(core, "_MO_CALC_API_URL", "https://core.invalid/mo/calculate")
    headers = {MARKER: marker, "Authorization": "private", "X-Unrelated": "private"}
    calls = http_error(monkeypatch, status, {"detail": "safe core detail"}, headers=headers)
    url = path if path.startswith("https:") else "https://core.invalid" + path
    with pytest.raises(HTTPException) as failure:
        core._core_post(url, {"cadastral_numbers": NUMBERS}, 1)
    assert failure.value.status_code == expected
    assert failure.value.detail == "safe core detail"
    assert (failure.value.headers or {}) == ({MARKER: marker} if expected == 400 else {})
    assert calls == [{"cadastral_numbers": NUMBERS}]


def page_attempt(number, status=502, marker="", inside=None, cached=False, network=False):
    reply = {"detail": "Сервис ГлавАПУ временно недоступен: его сервер ответил HTTP 403."}
    if inside is not None:
        reply = {"requested": [number], "recognized": [number], "territory": {"inside_moscow": inside}}
    saved = {"site_area_ha": 0}
    if cached:
        saved = {"site_area_ha": 2.5,
                 "_glavapu_import": {"source": {"filename": "saved.xlsx", "export_date": "2026-01-01", "format": "серверный расчёт"}},
                 "_manual_tep_import": {"source": {"filename": "manual.xlsx"}}, "_cadastral_analysis": {"saved": True}}
    config = json.dumps({"number": number, "status": status, "marker": marker, "reply": reply,
                         "saved": saved, "network": network}, ensure_ascii=False)
    prelude = "const c=" + config + ";" + """
let inputs=structuredClone(c.saved),tep={apartments:{gns:12345}};
let glavapuImport={cached:true},moResult={cached:true};
const nodes={};
const document={getElementById(id){return nodes[id]||(nodes[id]={value:'',textContent:'',innerHTML:'',style:{display:'block'}})}};
document.getElementById('cadastralNumbers').value=c.number;
const calls=[];
async function fetch(url,options){calls.push(url);if(c.network)throw new Error('network unavailable');
 return {ok:c.status===200,status:c.status,headers:{get:()=>c.marker},json:async()=>c.reply}}
async function calculateMo(raw){calls.push('MO')}
async function obtainCadastralTep(data){calls.push('MSK')}
function dropStaleLandPreview(){}
"""
    result, taken = page_blocks.run(prelude, """
const previousLabel=tepSourceLabel(false);
obtainTep().then(()=>console.log(JSON.stringify({calls,inputs,tep,previousLabel,sourceLabel:tepSourceLabel(false),
 message:document.getElementById('cadastralStatus').innerHTML,
 glavapuImport,moResult,preview:document.getElementById('glavapuPreview').style.display,
 moPreview:document.getElementById('moPreview').style.display})))
 .catch(e=>{console.error(e);process.exit(1)});
""")
    assert "obtainTep" in taken and "dropGlavapuPreview" in taken and "dropMoPreview" in taken
    return json.loads(result), saved


@pytest.mark.parametrize("number", [NUMBERS[0], "50:21:0000000:1"])
@pytest.mark.parametrize("cached", [False, True])
@pytest.mark.parametrize("network", [False, True])
def test_real_page_does_not_choose_a_region_or_refresh_cached_values_on_failure(number, cached, network):
    got, saved = page_attempt(number, cached=cached, network=network)
    assert got["calls"] == ["/cadastral/analyze"]
    assert got["inputs"] == saved
    assert got["tep"] == {"apartments": {"gns": 12345}}
    assert got["glavapuImport"] is None and got["moResult"] is None
    assert got["preview"] == "none" and got["moPreview"] == "none"
    assert "Значения проекта не обновлены" in got["message"]
    assert got["sourceLabel"] == got["previousLabel"]
    if cached:
        assert "ранее применённого файла «saved.xlsx»" in got["message"]
        assert "по его формулам" in got["sourceLabel"]


@pytest.mark.parametrize("status,marker,inside,expected", [
    (400, "territory-not-found", None, "MO"),
    (400, "", None, None),
    (200, "", False, "MO"),
    (200, "", True, "MSK"),
])
def test_real_page_preserves_genuine_50_outcomes(status, marker, inside, expected):
    got, _ = page_attempt("50:21:0000000:1", status, marker, inside)
    assert got["calls"] == ["/cadastral/analyze"] + ([expected] if expected else [])
