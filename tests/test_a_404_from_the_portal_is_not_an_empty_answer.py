"""404 от сервиса — это «сервис не отдал», а не «объекта нет».

06.09.2026 НСПД отвечал 404 по ВСЕМ своим адресам: поиск, слои карты,
GetFeatureInfo. Замер на проде в тот час: `/land/map-probe` — 404 по всем
четырём вариантам, `/land/screen-probe` в точке Кремля — ноль объектов на всех
восьми слоях, четыре настоящих кадастровых номера (77:01:0004621:72,
77:09:0004014:13, 77:04:0001019:173, 50:21:0120316:1221) — «не найден».

Наша половина беды жила одной строкой: `if exc.code == 404: return None`.
Тёмный источник выглядел как отрицательный ответ источника, и на экране это
читалось как плохо введённый адрес (экран владельца). Правило «отсутствие
ответа внешнего источника нельзя показывать как его отрицательный ответ» было
записано давно — эта ветка его обходила.

Ни один вызов `_land_fetch_json` не адресует объект по идентификатору: это
поиск, WMS и геокодеры. У них 404 означает, что адреса нет у СЕРВИСА.

Запуск: python3 -m pytest tests/test_a_404_from_the_portal_is_not_an_empty_answer.py -q
"""

from __future__ import annotations

import sys
import ast
import io
import urllib.error
from pathlib import Path

import pytest
from fastapi import HTTPException

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import main_legacy as core  # noqa: E402
from engine_source import engine_source  # noqa: E402


def _raise_404(*_args, **_kwargs):
    raise urllib.error.HTTPError(
        core._NSPD_BASE_URL + "/api/geoportal/v2/search/geoportal",
        404, "Not Found", {}, None)  # type: ignore[arg-type]


def test_a_404_is_reported_not_swallowed(monkeypatch) -> None:
    monkeypatch.setattr(core.urllib.request, "urlopen", _raise_404)
    with pytest.raises(HTTPException) as fail:
        core._land_fetch_json(core._NSPD_BASE_URL + "/api/geoportal/v2/search/geoportal?query=x",
                              service="Сервис НСПД")
    said = str(fail.value.detail)
    assert "404" in said, said
    assert "не отдал" in said, said


def test_the_search_does_not_report_an_empty_result(monkeypatch) -> None:
    """Тёмный поиск обязан сказать о себе, а не вернуть пустой список."""
    monkeypatch.setattr(core.urllib.request, "urlopen", _raise_404)
    core._land_cache_clear() if hasattr(core, "_land_cache_clear") else None
    with pytest.raises(HTTPException):
        core._nspd_search_features("77:01:0004621:72")


@pytest.mark.parametrize("query", ["77:01:0004621:72", "г Москва, ул Мишина, 46"])
def test_the_lookup_names_the_reason_instead_of_not_found(monkeypatch, query: str) -> None:
    """На экране вместо «участок не найден» стоит ответ сервиса.

    Причина лежит в разных местах: по адресу — в предупреждениях поиска, по
    номеру — в примечании своей строки (у каждого номера ответ свой, и общий
    список их бы слил). Читателю нужна одна фраза, и `reason` берёт её оттуда,
    где она есть, — поэтому спрашиваем обе формы запроса.
    """
    monkeypatch.setattr(core.urllib.request, "urlopen", _raise_404)
    if hasattr(core, "_land_cache_clear"):
        core._land_cache_clear()
    answer = core.land_lookup(core.LandLookupRequest(query=query, limit=5))
    assert answer.get("found_count") == 0
    assert answer.get("reason"), f"причина не названа: {answer.get('warnings')}"
    assert "404" in answer["reason"], answer["reason"]
    assert answer["reason"] not in core._LAND_LOOKUP_STANDING_NOTES


_REVIEWED_FETCH_TARGETS = {
    '_nspd_search_features': 'f"{_NSPD_BASE_URL}/api/geoportal/v2/search/geoportal?{params}"',
    '_nspd_point_features': 'f"{_NSPD_BASE_URL}/api/aeggis/v3/{_NSPD_LANDS_LAYER_ID}/wms?{params}"',
    '_nspd_getfeatureinfo_request': 'f"{_NSPD_BASE_URL}/api/aeggis/{version}/{layer_id}/wms?{params}"',
    '_geocode_yandex': 'f"https://geocode-maps.yandex.ru/1.x/?{params}"',
    '_dadata_suggest': '"https://suggestions.dadata.ru/suggestions/api/4_1/rs/suggest/address"',
    '_geocode_nominatim': 'f"{_NOMINATIM_BASE_URL}/search?{params}"',
    '_site_sunlight_nspd_layer': 'f"{_NSPD_BASE_URL}/api/aeggis/v3/{layer}/wms?{params}"',
    '_site_sunlight_osm': '"https://overpass-api.de/api/interpreter"',
    # This is our own bounded analysis resource, not a provider's object ID.
    # Native tests below require a fixed route and a validated40hex key.
    'site_sunlight_poll_route': 'url',
}


def _assert_reviewed_fetch_sites(source):
    assert "if exc.code == 404:\n            return None" not in source, (
        "404 снова превращается в пустой ответ")
    module=ast.parse(source)
    is_fetch=lambda n:isinstance(n,ast.Call)and isinstance(n.func,ast.Name)and n.func.id=='_land_fetch_json'
    found={node.name:[call for call in ast.walk(node)if is_fetch(call)]
           for node in module.body if isinstance(node,(ast.FunctionDef,ast.AsyncFunctionDef))}
    found={name:calls for name,calls in found.items()if calls}
    assert set(found)==set(_REVIEWED_FETCH_TARGETS),'Изменился состав читателей внешнего JSON; нужен обзор адреса и контракта отказа.'
    assert sum(is_fetch(n)for n in ast.walk(module))==len(_REVIEWED_FETCH_TARGETS),'Новый или вложенный вызов не прошёл обзор.'
    for name,target in _REVIEWED_FETCH_TARGETS.items():
        assert len(found[name])==1,name
        assert ast.dump(found[name][0].args[0])==ast.dump(ast.parse(target,mode='eval').body),name


def test_no_call_site_asks_for_an_object_by_id() -> None:
    """Каждый адрес разобран явно; новый адрес не прикрывается числом вызовов.

    Портальные читатели — поиск/WMS/геокодеры. Отдельно проверен наш ресурс
    анализа по ключу: его404 также не превращается в успешный пустой ответ.
    """
    _assert_reviewed_fetch_sites(engine_source())


def test_a_new_object_lookup_or_retargeted_reviewed_call_is_not_silently_admitted():
    source=engine_source()
    added=source+'\ndef unreviewed_object(number):\n return _land_fetch_json("https://provider.invalid/objects/"+number,service="Объект")\n'
    with pytest.raises(AssertionError):_assert_reviewed_fetch_sites(added)
    replaced=source.replace('/api/aeggis/v3/{layer}/wms?{params}','/objects/{layer}?{params}',1)
    assert replaced!=source
    with pytest.raises(AssertionError):_assert_reviewed_fetch_sites(replaced)


@pytest.mark.parametrize('status',[404,500])
@pytest.mark.parametrize('reader',['nspd','osm','own_analysis'])
def test_new_sunlight_readers_propagate_real_http_failure(monkeypatch,reader,status):
    def failed(request,*args,**kwargs):
        raise urllib.error.HTTPError(request.full_url,status,'Unavailable',{},io.BytesIO(b'{"error":"source unavailable"}'))
    monkeypatch.setattr(core.urllib.request,'urlopen',failed)
    monkeypatch.setattr(core,'_core_api_url',lambda path:'https://core.invalid'+path)
    with pytest.raises(HTTPException)as fail:
        if reader=='nspd':core._site_sunlight_nspd_layer((37.6,55.7,37.61,55.71),36048)
        elif reader=='osm':core._site_sunlight_osm((37.6,55.7,37.61,55.71))
        else:core.site_sunlight_poll_route('a'*40)
    assert fail.value.status_code==(400 if status==404 else 502)and str(status)in str(fail.value.detail)


@pytest.mark.parametrize('key',['','../outside','https://outside.invalid/x','a'*40+'/extra','g'*40])
def test_own_analysis_poll_rejects_nonkeys_before_constructing_a_url(monkeypatch,key):
    def unexpected(*args,**kwargs):raise AssertionError('Invalid key reached a source')
    monkeypatch.setattr(core,'_core_api_url',unexpected)
    monkeypatch.setattr(core,'_land_fetch_json',unexpected)
    with pytest.raises(HTTPException)as fail:core.site_sunlight_poll_route(key)
    assert fail.value.status_code==400


def test_successful_empty_wms_is_empty_and_own_poll_uses_only_its_fixed_route(monkeypatch):
    monkeypatch.setattr(core.urllib.request,'urlopen',lambda *a,**kw:io.BytesIO(b'{"features":[]}'))
    assert core._site_sunlight_nspd_layer((37.6,55.7,37.61,55.71),36048)==[]
    paths=[];urls=[]
    monkeypatch.setattr(core,'_core_api_url',lambda path:paths.append(path)or'https://core.invalid'+path)
    monkeypatch.setattr(core,'_land_fetch_json',lambda url,**kw:urls.append(url)or{'status':'pending','key':'a'*40})
    core.site_sunlight_poll_route('a'*40)
    assert paths==['/site-massing/sunlight/'+'a'*40]and urls==['https://core.invalid'+paths[0]]


def test_a_portal_failure_names_its_side_and_code(monkeypatch) -> None:
    """5xx НСПД — сбой портала: причина называет сторону, код и ответ сервиса.

    Образец — ответ НСПД 11–12.10.2026, когда автозагрузка 77:05:0004001:*
    находила 0 из 20, а тот же запрос на том же выпуске позже — 20 из 20.
    """
    import io

    def _raise_500(*_args, **_kwargs):
        raise urllib.error.HTTPError(
            core._NSPD_BASE_URL + "/api/geoportal/v2/search/geoportal", 500,
            "Internal Server Error", {},  # type: ignore[arg-type]
            io.BytesIO('{"code":1024,"message":"registers: post-objdoc-by-external_key '
                       '(код=1024)"}'.encode("utf-8")))

    monkeypatch.setattr(core.urllib.request, "urlopen", _raise_500)
    with pytest.raises(HTTPException) as fail:
        core._land_fetch_json(core._NSPD_BASE_URL + "/api/geoportal/v2/search/geoportal?query=x",
                              service="Сервис НСПД")
    said = str(fail.value.detail)
    assert fail.value.status_code == 502
    assert "HTTP 500" in said and "стороне портала" in said, said
    assert "post-objdoc-by-external_key" in said, said


def test_a_4xx_is_not_blamed_on_the_portal(monkeypatch) -> None:
    """4xx может быть нашим запросом: сбоем портала его не называем."""
    def _raise_400(*_args, **_kwargs):
        raise urllib.error.HTTPError(
            core._NSPD_BASE_URL + "/api/geoportal/v2/search/geoportal", 400,
            "Bad Request", {}, None)  # type: ignore[arg-type]

    monkeypatch.setattr(core.urllib.request, "urlopen", _raise_400)
    with pytest.raises(HTTPException) as fail:
        core._land_fetch_json(core._NSPD_BASE_URL + "/api/geoportal/v2/search/geoportal?query=x",
                              service="Сервис НСПД")
    said = str(fail.value.detail)
    assert "HTTP 400" in said, said
    assert "стороне портала" not in said, said
