from __future__ import annotations

import datetime
import json
import logging
import os
import re
import sys
import threading
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from urllib.parse import parse_qs, quote, unquote

from fastapi import APIRouter, BackgroundTasks, FastAPI, HTTPException, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.exception_handlers import http_exception_handler, request_validation_exception_handler
from fastapi.exceptions import RequestValidationError
from fastapi.routing import APIRoute
from fastapi import Response
from fastapi.responses import HTMLResponse, RedirectResponse, JSONResponse
from pydantic import BaseModel, Field, model_validator
from starlette.exceptions import HTTPException as StarletteHTTPException

from request_body import json_object
from developaid_reports_pwa import enhance as enhance_reports

from . import bnmap
from . import bnmap_ui
from . import salesroom
from . import cabinet as cabinet_module
from . import sales_store, chessboard, pulse_upload, secondary_sales
from .geocoder import GeocodingError
from .http import RemoteServiceError
from .service_v6 import MarketDiscoveryService
from . import board
from .plan import PlanNotFound, parse_plan
from . import contracting
from . import demand as demand_module
from . import report_pdf
from . import price_hint_ui
from . import stage as stage_module
from . import sales_deck
from . import region_market as region_market_module
from .subject import SubjectNotFound


class MarketDiscoveryRequest(BaseModel):
    address: str | None = None
    latitude: float | None = Field(default=None, ge=-90, le=90)
    longitude: float | None = Field(default=None, ge=-180, le=180)
    radius_km: float = Field(default=3.0, ge=0.25, le=10.0)
    limit: int = Field(default=10, ge=1, le=20)
    # Пусто — класс выводится по ближайшим соседям: своего класса у площадки нет,
    # она ещё не построена.
    segment: str | None = None

    @model_validator(mode="after")
    def address_or_coordinates(self) -> "MarketDiscoveryRequest":
        have_coords = self.latitude is not None and self.longitude is not None
        if not have_coords and not str(self.address or "").strip():
            raise ValueError("Нужен адрес либо координаты")
        if (self.latitude is None) != (self.longitude is None):
            raise ValueError("Широта и долгота передаются вместе")
        return self


class PriceHintRequest(BaseModel):
    """Ориентир для поля «Цена квартир»: нужна только точка и, если известен, класс."""

    address: str | None = None
    latitude: float | None = Field(default=None, ge=-90, le=90)
    longitude: float | None = Field(default=None, ge=-180, le=180)
    segment: str | None = None
    radius_km: float = Field(default=2.5, ge=0.5, le=5.0)
    # Стадии строительства аналогов (коды `stage.CONSTRUCTION_STAGES`). Пусто —
    # отбора по стадии нет. Неизвестный код — 422, а не молчаливое «любая».
    stages: list[str] | None = None
    include_estimated_stage: bool = True
    # Сроки НАШЕГО проекта — только для подсказки стадии, не для отбора.
    project_sales_start: str | None = None
    project_commissioning: str | None = None
    # Кадастровый номер участка, присланный вместе с точкой: по нему
    # выбирается свод региона (у точки адреса с областью нет).
    cadastral: str | None = None

    @model_validator(mode="after")
    def address_or_coordinates(self) -> "PriceHintRequest":
        have_coords = self.latitude is not None and self.longitude is not None
        if not have_coords and not str(self.address or "").strip():
            raise ValueError("Нужен адрес, кадастровый номер или координаты")
        self.stages = stage_module.normalize_stage_codes(self.stages)
        return self

    def stage_options(self) -> dict[str, Any]:
        return {
            "stages": self.stages,
            "include_estimated_stage": self.include_estimated_stage,
            "project_sales_start": self.project_sales_start,
            "project_commissioning": self.project_commissioning,
        }


class ReportRequest(BaseModel):
    """Конструктор отчёта: объект и набор разделов.

    Ввод один — тот же, что в поле «Участок» основного сервиса: кадастровый
    номер, координаты, название проекта или адрес. Второго разбора для рынка
    не заводим, иначе один и тот же ввод даст в двух местах разные точки.
    """

    query: str
    codes: list[str] | None = None
    radius_km: float = Field(default=3.0, ge=0.25, le=10.0)
    peers_limit: int = Field(default=12, ge=1, le=40)
    # Пусто — класс берётся у «Пульса». Ручной выбор не отменяет решения от
    # 18.08.2026, а называется в отчёте отдельным источником.
    segment: str | None = None
    # Соседи, поставленные человеком: взятый из справочника проект вне радиуса
    # и вписанный руками, которого в источнике нет. Они входят в расчёт
    # разделов наравне с найденными, поэтому и приходят на сервер, а не живут
    # на странице: иначе добавленный проект виден на графике, но на медианы и
    # вывод не влияет — отчёт, где сосед есть и не считается.
    extra_peers: list[dict[str, Any]] | None = Field(default=None, max_length=40)
    # Сравнение с городом. Для площадки без своего проекта медиана класса по
    # всей Москве отвечает не на тот вопрос — решают соседи в трёх километрах.
    city_reference: bool = True
    # Наши сроки для сравнения с конкурентами. У площадки проекта в «Пульсе»
    # нет, и без них отчёт честно говорит «нашего ввода нет». Заданное здесь
    # называется в отчёте «задано в отчёте», а не выдаётся за источник.
    project_sales_start: str | None = Field(default=None, max_length=20)
    project_commissioning: str | None = Field(default=None, max_length=20)

    @model_validator(mode="after")
    def query_is_not_blank(self) -> "ReportRequest":
        if not str(self.query or "").strip():
            raise ValueError("Нужен кадастровый номер, адрес, координаты или название проекта")
        return self


def _plan_payload(data: bytes) -> dict[str, Any]:
    """План продаж книги вместе с отчётом правлению.

    Отчёт правлению читается из той же книги и тем же вызовом: просить
    человека загрузить один файл дважды — значит однажды получить два разных
    файла и показать их как один проект.

    Его отсутствие не ошибка: у книги без листов статуса есть план, и это
    законный отчёт. Поэтому неудача идёт причиной рядом, а не пятисоткой
    поверх удавшегося разбора.
    """
    got = parse_plan(data)
    for key, reader in (("board_sales", board.parse_board_sales),
                        ("board_status", board.parse_board_status)):
        try:
            got[key] = reader(data)
        except PlanNotFound as exc:
            got.setdefault("board_missing", []).append(str(exc))
        except Exception as exc:  # noqa: BLE001
            got.setdefault("board_missing", []).append(f"{key}: {exc}")
    return got


def _uploaded_file_name(raw: object) -> str:
    """Имя загруженного файла из заголовка.

    Заголовок HTTP обязан быть ASCII, поэтому страница шлёт имя процентно
    закодированным. Раскодировать его обязан сервер: нераскодированное имя
    печатается подписью источника на экране и уезжает Платону в вопрос —
    русское «Продажи Кутузов Сити.xlsx» занимало там двести знаков нечитаемой
    строки и съедало предел вопроса.

    Битую кодировку не угадываем: не раскодировалось — берём как пришло.
    """
    text = str(raw or "").strip()
    if not text:
        return ""
    try:
        text = unquote(text, errors="strict")
    except (UnicodeDecodeError, ValueError):
        pass
    return text[:120]


class _PrivateSalesRoute(APIRoute):
    """Keep private source responses uncached without changing app middleware.

    A module can be installed after another core route has already served a
    request. Starlette then forbids adding application middleware, while route
    registration is still supported. Keep this policy on the two source routes.
    """

    source_error = "Не удалось получить отчёт о продажах. Повторите запрос; если ошибка сохраняется, сообщите время и действие."

    @staticmethod
    def _uncached(response: Response) -> Response:
        response.headers["Cache-Control"] = "private, no-store"
        response.headers["Pragma"] = "no-cache"
        return response

    async def handle(self, scope, receive, send):
        try:
            await super().handle(scope, receive, send)
        except StarletteHTTPException as exc:
            # Method rejection (405) happens before get_route_handler. Keep its
            # standard status/detail/Allow header and the same cache policy.
            response = await http_exception_handler(Request(scope, receive), exc)
            await self._uncached(response)(scope, receive, send)

    def get_route_handler(self):
        route_handler = super().get_route_handler()

        async def private_response(request: Request) -> Response:
            try:
                response = await route_handler(request)
            except RequestValidationError as exc:
                response = await request_validation_exception_handler(request, exc)
            except StarletteHTTPException as exc:
                response = await http_exception_handler(request, exc)
            except Exception as exc:
                # Never include bodies, credentials, source values or exception text.
                logging.getLogger(__name__).warning("private source request failed (%s)", type(exc).__name__)
                response = JSONResponse(status_code=500, content={"detail": self.source_error})
            return self._uncached(response)

        return private_response


class _PrivatePulseRoute(_PrivateSalesRoute):
    source_error = "Не удалось обработать книгу «Пульса». Проверьте состояние импорта перед повтором."


def install(app: FastAPI) -> MarketDiscoveryService:
    if getattr(app.state, "market_discovery_installed", False):
        return app.state.market_discovery_service

    data_dir = Path(os.getenv("DATA_DIR", "data")) / "market"
    service = MarketDiscoveryService(data_dir)
    app.state.market_discovery_installed = True
    app.state.market_discovery_service = service

    private_sources = APIRouter(route_class=_PrivateSalesRoute)
    private_pulse = APIRouter(route_class=_PrivatePulseRoute)
    pulse_imports = pulse_upload.Imports(data_dir, service.dynamics.last_month)
    market_snapshot = pulse_upload.SnapshotReader(service, pulse_imports)
    # Executive PWA and Cabinet must read the same server-published Pulse
    # archive. The base discovery service remains available for other routes.
    app.state.market_snapshot_reader = market_snapshot

    def require_pulse_import(request: Request) -> None:
        cabinet_module.require_cabinet(request)
        core = cabinet_module._engine_core()
        allowed = getattr(core, "admin_key_allowed", None)
        # Shared market access is for reading. Writes are reserved for administrators.
        key = request.headers.get(getattr(core, "ADMIN_KEY_HEADER", "x-developaid-admin-key"), "")
        if not cabinet_module.authorised(request) or not key or not callable(allowed) or not allowed(key):
            raise HTTPException(403, "Для импорта нужен ключ администратора DevelopAid.")

    @private_pulse.post("/cabinet/market/pulse-import")
    async def pulse_start(request: Request, month: str, size: int):
        require_pulse_import(request)
        return await run_in_threadpool(pulse_imports.start, month, size)

    @private_pulse.get("/cabinet/market/pulse-import/{token}")
    async def pulse_status(request: Request, token: str):
        require_pulse_import(request)
        return await run_in_threadpool(pulse_imports.status, token)

    @private_pulse.delete("/cabinet/market/pulse-import/{token}")
    async def pulse_cancel(request: Request, token: str):
        require_pulse_import(request)
        return await run_in_threadpool(pulse_imports.cancel, token)

    @private_pulse.put("/cabinet/market/pulse-import/{token}")
    async def pulse_chunk(request: Request, token: str, offset: int, tasks: BackgroundTasks):
        require_pulse_import(request)
        if request.headers.get("content-type") != "application/octet-stream":
            raise HTTPException(415, "Ожидается часть файла Excel.")
        data = await pulse_upload.read_chunk(request)
        state = await run_in_threadpool(pulse_imports.chunk, token, offset, data)
        if state["status"] == "processing":
            tasks.add_task(pulse_imports.process, token)
        return state

    # Недельный свод рынка по регионам из кабинета «Пульса». Поток только
    # проверяет срок раз в час; сбор идёт раз в 7 дней и берёт замок-файл,
    # так что из двух воркеров работает один. В pytest не стартует.
    if (
        "pytest" not in sys.modules
        and os.getenv(region_market_module.SWITCH_ENV, "1").strip() not in {"0", "false", "no"}
    ):
        threading.Thread(
            target=region_market_module.background_loop,
            args=(service.region_market,),
            name="pulse-regions-weekly",
            daemon=True,
        ).start()

    @app.post("/market/price-hint")
    def market_price_hint(req: PriceHintRequest) -> dict[str, Any]:
        """Одно число для поля модели. Список проектов сюда не отдаётся.

        Обработчик синхронный намеренно: внутри поход к геокодеру и к «Пульсу»
        по каждому соседу, и на событийном цикле он держал бы весь воркер —
        одно нажатие кнопки останавливало половину сайта.
        """
        try:
            return market_snapshot.get().price_hint(
                address=req.address,
                latitude=req.latitude,
                longitude=req.longitude,
                segment=req.segment,
                radius_km=req.radius_km,
                cadastral=req.cadastral,
                **req.stage_options(),
            )
        except SubjectNotFound as exc:
            # Неопознанный ввод — это ОТВЕТ, а не поломка: кадастровый номер, у
            # которого ЕГРН не дал границ, приходит с поля «Участок» и раньше
            # ронял маршрут в 500 с текстом «Internal Server Error». Браузер
            # разбирал его как JSON и показывал «Unexpected token» — поломку
            # разбора вместо причины (владелец, 04.09.2026).
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        except GeocodingError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        except RemoteServiceError as exc:
            raise HTTPException(status_code=502, detail=str(exc)) from exc
        except HTTPException:
            raise
        except Exception as exc:  # noqa: BLE001
            # Любая другая ошибка тоже уходит JSON'ом и с именем: молчаливая
            # пятисотка на этом маршруте неотличима от сломанной страницы.
            raise HTTPException(
                status_code=502,
                detail=f"Ориентир не посчитан: {type(exc).__name__}: {exc}") from exc


    @app.post("/market/price-hint/details")
    def market_price_hint_details(request: Request, req: PriceHintRequest) -> dict[str, Any]:
        """Расшифровка ориентира: конкретные проекты доступны только кабинету."""
        cabinet_module.require_cabinet(request)
        try:
            return market_snapshot.get().price_hint(
                address=req.address,
                latitude=req.latitude,
                longitude=req.longitude,
                segment=req.segment,
                radius_km=req.radius_km,
                cadastral=req.cadastral,
                include_projects=True,
                **req.stage_options(),
            )
        except SubjectNotFound as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        except GeocodingError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        except RemoteServiceError as exc:
            raise HTTPException(status_code=502, detail=str(exc)) from exc
        except HTTPException:
            raise
        except Exception as exc:  # noqa: BLE001
            raise HTTPException(
                status_code=502,
                detail=f"Расшифровка цены не собрана: {type(exc).__name__}: {exc}",
            ) from exc

    @app.get("/cabinet", response_class=HTMLResponse)
    async def cabinet_home(request: Request) -> HTMLResponse:
        """Кабинет. Без ключа — форма входа, а не отказ: сюда приходит человек."""
        # Ключ, демо-ссылка с разделом «Рынок» или отказ с причиной.
        refused = cabinet_module.page_gate(request)
        if refused:
            return HTMLResponse(refused[1], status_code=refused[0])
        # Страница меняется по нескольку раз в день, а браузер держит HTML без
        # заголовка сколько сочтёт нужным. Выкаченная правка на экране не
        # появлялась, и отличить «не сделано» от «показана вчерашняя копия»
        # было нечем — та же беда, из-за которой версия печатается в шапке.
        return HTMLResponse(
            cabinet_module.cabinet_page("home", allow_layouts=cabinet_module.authorised(request)),
            headers={"Cache-Control": "no-store, must-revalidate"},
        )

    def _cabinet_view(request: Request, view: str) -> HTMLResponse:
        """Тот же кабинет, другой его вид. Вход проверяется тем же способом."""
        reports_section = 'sales' if view == 'sales' else 'market'
        # Ключ, демо-ссылка с разделом «Рынок» или отказ с причиной.
        refused = cabinet_module.page_gate(request)
        if refused:
            return HTMLResponse(enhance_reports(refused[1], reports_section),
                                status_code=refused[0], headers={'Cache-Control': 'private, no-store'})
        return HTMLResponse(enhance_reports(cabinet_module.cabinet_page(view, allow_pulse_import=cabinet_module.authorised(request)), reports_section),
                            headers={"Cache-Control": "private, no-store, must-revalidate"})

    @app.get("/cabinet/sales", response_class=HTMLResponse)
    async def cabinet_sales_page(request: Request) -> HTMLResponse:
        """Свод продаж своей страницей."""
        return _cabinet_view(request, "sales")

    @app.get("/cabinet/market", response_class=HTMLResponse)
    async def cabinet_market_page(request: Request) -> HTMLResponse:
        """Конструктор отчёта о рынке своей страницей."""
        return _cabinet_view(request, "market")


    @app.get("/cabinet/price-hint", response_class=HTMLResponse)
    async def cabinet_price_hint_page(request: Request) -> HTMLResponse:
        """Отдельная расшифровка рекомендации цены с ручным составом аналогов."""
        # Ключ, демо-ссылка с разделом «Рынок» или отказ с причиной.
        refused = cabinet_module.page_gate(request)
        if refused:
            return HTMLResponse(refused[1], status_code=refused[0])
        return HTMLResponse(
            price_hint_ui.page(),
            headers={"Cache-Control": "no-store, must-revalidate"},
        )

    @app.get("/cabinet/assets/{name}.webp")
    async def cabinet_face(name: str) -> Any:
        """Портреты кабинетов. Файла нет — 404, и карточка сама скажет, чего
        не хватает: пустой круг читается как «так и надо»."""
        from fastapi.responses import FileResponse

        if not re.fullmatch(r"[a-z0-9-]{1,40}", name):
            raise HTTPException(status_code=404, detail="нет такого портрета")
        path = Path(__file__).resolve().parent / "assets" / f"{name}.webp"
        if not path.exists():
            raise HTTPException(status_code=404, detail=f"портрет {name} ещё не загружен")
        return FileResponse(path, media_type="image/webp",
                            headers={"Cache-Control": "public, max-age=86400"})

    @app.post("/cabinet/login")
    async def cabinet_login(request: Request) -> Any:
        # Тело разбираем руками: `Form(...)` в Starlette тянет python-multipart,
        # и ставить зависимость в образ ради одного поля не стоит.
        raw = (await request.body()).decode("utf-8", errors="replace")
        fields = parse_qs(raw)
        key = (fields.get("key") or [""])[0]
        # A PWA login returns to its selected report, with an explicit allowlist.
        # No arbitrary redirects, credentials or user-provided URLs enter it.
        target = (fields.get('next') or [''])[0]
        allowed = {'/cabinet/sales?app=reports': 'sales',
                   '/cabinet/market?app=reports': 'market'}
        reports_section = allowed.get(target)
        if not cabinet_module.key_accepted(key):
            # Задержки и счётчиков здесь нет нарочно: ключ один, и подбор его
            # по сети упирается в длину, а не в скорость ответа. Что именно не
            # так — не уточняем.
            page = cabinet_module.login_page("Ключ не подошёл.")
            return HTMLResponse(enhance_reports(page, reports_section) if reports_section else page,
                                status_code=401, headers={'Cache-Control': 'private, no-store'})
        response = RedirectResponse(target if reports_section else "/cabinet", status_code=303,
                                    headers={'Cache-Control': 'private, no-store'})
        cabinet_module.set_cookie(response, key)
        return response

    @app.get("/market/projects/suggest")
    async def market_projects_suggest(request: Request, q: str = "") -> dict[str, Any]:
        """Подсказки по названию ЖК. Закрыты ключом: это перечень чужой базы.

        Пустой ответ всегда объясняется. Раньше подсказки гасились признаком
        `available` до того, как справочник вообще спрашивали: доступы нужны
        только на обновление кэша, а сам список лежит файлом рядом и годится
        без входа. На стенде с тёплым кэшем и без доступов поле молчало, и
        отличить «источник выключен» от «такого проекта нет» было нельзя —
        оба выглядели как пустой выпадающий список.
        """
        cabinet_module.require_cabinet(request)
        # В поток, а не на цикле событий: разбор справочника — это чтение и
        # перебор мегабайтного файла, а подсказка приходит на каждую вторую
        # букву. Пока это считалось прямо здесь, оба воркера стояли, и наружу
        # выходил «502» от nginx.
        items = await run_in_threadpool(service.pulse.suggest, q)
        if items:
            return {"items": items}
        if len(" ".join(str(q or "").split())) < 2:
            return {"items": [], "reason": "Введите хотя бы две буквы."}
        # Причину выбирает состояние справочника, а не наличие доступов. Пока
        # список загружен, пустой ответ значит «такого проекта в нём нет» — и
        # доступы тут ни при чём, даже когда их не задали.
        loaded = await run_in_threadpool(lambda: bool(service.pulse.projects(fetch=False)))
        if loaded:
            return {"items": [], "reason": f"В справочнике нет проектов по запросу «{q}»."}
        if not service.pulse.available:
            return {"items": [], "reason": "Источник выключен: не заданы PULSE_LOGIN и PULSE_PASSWORD"}
        return {
            "items": [],
            "reason": (
                "Справочник проектов ещё не загружен. Соберите любой отчёт — он его наполнит: "
                "по нажатию клавиши за ним не ходим, страница карты весит мегабайты."
            ),
        }

    @app.get("/market/krt/suggest")
    async def market_krt_suggest(request: Request, q: str = "") -> dict[str, Any]:
        """Projects from the public Moscow KRT catalogue; market data stays separate."""
        cabinet_module.require_cabinet(request)
        text = " ".join(str(q or "").split())
        if len(text) < 2:
            return {"items": [], "reason": "Введите хотя бы две буквы."}
        items = await run_in_threadpool(service.krt.suggest, text, 8)
        return {"items": items, "reason": None if items else "В каталоге КРТ совпадений нет."}

    @app.get("/market/pulse/fields")
    async def market_pulse_fields(request: Request) -> dict[str, Any]:
        """Что источник кладёт в общий ответ и что из этого мы выбрасываем.

        Нужна, чтобы ответить на вопрос «почему свод по файлу, а не по сайту»
        фактом, а не догадкой: если цена и класс приходят вместе со списком
        проектов, живой свод стоит пять запросов, а не семьсот.
        """
        cabinet_module.require_cabinet(request)
        return await run_in_threadpool(service.pulse.probe_fields)

    @app.get("/market/pulse/catalog")
    async def market_pulse_catalog(
        request: Request, refresh: bool = False, q: str = "", check: bool = False
    ) -> Response:
        """Справочник «Пульса»: из какой базы, когда обновлён, сколько по регионам.

        `refresh=1` — забрать карту и классы заново, мимо суточного кэша.
        `q=Мытищи` — что найдёт подсказка по этой строке, тем же отбором.
        `check=1` вместе с `q` — спросить у базы-владельца цену и остатки
        первого найденного проекта: это и есть проверка «проекты региона
        не только видны, но и отвечают».
        """
        cabinet_module.require_cabinet(request)
        pulse = service.pulse
        report = await run_in_threadpool(lambda: pulse.catalog_report(refresh=refresh))
        if "bases" not in report:
            report = {
                "bases": [report],
                "projects": report.get("projects", 0),
                "duplicates": 0,
                "conflicts": 0,
                "conflict_sample": [],
            }
        report["configured"] = "PULSE_BASE_URL" if os.getenv("PULSE_BASE_URL") else "по умолчанию"
        text = " ".join(str(q or "").split())
        if text:
            found = await run_in_threadpool(pulse.suggest, text, 10)
            report["query"] = {"q": text, "found": len(found), "items": found}
            if check and found:
                first = found[0]["complex_id"]

                def ask() -> dict[str, Any]:
                    seen = set(pulse.errors)
                    price = pulse.price(first) or {}
                    remaining = pulse.remaining(first) or {}
                    return {
                        "complex_id": first,
                        "price_per_sqm": price.get("price_per_sqm"),
                        "observed_at": price.get("observed_at"),
                        "remaining_units": remaining.get("remaining_units"),
                        "ok": bool(price.get("price_per_sqm")) and remaining.get("remaining_units") is not None,
                        "errors": [e for e in pulse.errors if e not in seen][:5],
                    }

                report["query"]["check"] = await run_in_threadpool(ask)
        # Страницу открывают в браузере телефона: без `charset` Safari читал
        # русские причины и заголовки кракозябрами.
        return Response(
            content=json.dumps(report, ensure_ascii=False, indent=1, default=str),
            media_type="application/json; charset=utf-8",
        )

    @app.get("/market/pulse/regions")
    async def market_pulse_regions(request: Request) -> Response:
        """Недельный свод рынка по регионам из кабинета: когда, сколько, ошибки.

        Только диск: состояние сбора и готовые своды. Сам сбор идёт фоном раз
        в неделю или по `POST /market/pulse/regions/run`.

        Кодировка названа в заголовке: эту страницу открывают прямо в
        браузере телефона, и без `charset` Safari читал причины кракозябрами.
        """
        cabinet_module.require_cabinet(request)
        status = await run_in_threadpool(service.region_market.status)
        return Response(
            content=json.dumps(status, ensure_ascii=False, indent=1),
            media_type="application/json; charset=utf-8",
        )

    @app.post("/market/pulse/regions/run")
    async def market_pulse_regions_run(
        request: Request, region: str = "", force: bool = False
    ) -> dict[str, Any]:
        """Ручной запуск сбора под ключом кабинета — в фоне, не в запросе.

        `force=1` начинает сбор заново, мимо недельного срока и прогресса.
        `region=50` — только этот регион. Ответ сразу: идёт ли сбор и почему
        нет; ход и итог — в `GET /market/pulse/regions`.
        """
        cabinet_module.require_cabinet(request)
        collector = service.region_market
        code = " ".join(str(region or "").split())
        if code and code not in collector.regions:
            raise HTTPException(
                status_code=400,
                detail=(
                    f"Регион {code} не в настройке {region_market_module.REGIONS_ENV} "
                    f"(сейчас: {', '.join(collector.regions)})"
                ),
            )
        blocker = collector.blocker()
        if blocker:
            return {"started": False, "reason": blocker}
        if collector.lock_path.exists():
            return {"started": False, "reason": "Сбор уже идёт", "status": collector.status()}
        threading.Thread(
            target=collector.run_due,
            kwargs={"force": force, "only": code or None},
            name="pulse-regions-manual",
            daemon=True,
        ).start()
        return {"started": True, "regions": [code] if code else collector.regions, "force": force}

    @app.get("/market/pulse/project-page")
    async def market_pulse_project_page(
        request: Request, complex_id: str = "", q: str = "", refresh: bool = False
    ) -> dict[str, Any]:
        """Страница проекта в ЛК — как её понял разбор, и даты из всех источников.

        `complex_id=…` или `q=Зиларт` (первый из подсказки). `refresh=1` —
        открыть страницу заново, мимо кэша. Ответ кладёт рядом: найденные
        подписи (что разбор узнал на живой странице), стадию по корпусам,
        поля по корпусам с датой состояния, даты проекта по каждому
        источнику — страница, таблица API, карта, месячная выгрузка. Так
        «старт продаж сентябрь против ноября» решается чтением, а не догадкой.
        """
        cabinet_module.require_cabinet(request)
        pulse = service.pulse
        cid = " ".join(str(complex_id or "").split())
        picked = None
        if not cid and q.strip():
            found = await run_in_threadpool(pulse.suggest, q, 1)
            if found:
                picked = found[0]
                cid = str(found[0]["complex_id"])
        if not cid:
            raise HTTPException(status_code=400, detail="Укажите complex_id или q (название проекта)")

        def collect() -> dict[str, Any]:
            seen = set(pulse.errors)
            page = pulse.project_page(cid, refresh=refresh)
            dates = pulse.project_dates(cid)
            card = market_snapshot.get().cards.card(cid)
            return {
                "complex_id": cid,
                "picked": picked,
                "page": page,
                "dates": dates,
                "monthly_report": {
                    "sales_start": card.get("sales_start"),
                    "commissioning": card.get("commissioning"),
                    "source": "месячная выгрузка Пульса (XLSX)",
                },
                "stage": pulse.project_stage(cid),
                "facts": pulse.project_facts(cid),
                "errors": [e for e in pulse.errors if e not in seen][:10],
            }

        return await run_in_threadpool(collect)

    @app.get("/market/pulse/project-dates")
    async def market_pulse_project_dates(
        request: Request, complex_id: str = ""
    ) -> dict[str, Any]:
        """Проверка дат проекта прямо в ЛК Пульса, без месячного XLSX."""
        cabinet_module.require_cabinet(request)
        if not complex_id:
            known = await run_in_threadpool(service.pulse.projects)
            complex_id = next((row.complex_id for row in known or []), "")
        if not complex_id:
            raise HTTPException(status_code=503, detail="Справочник проектов пуст")
        dates = await run_in_threadpool(service.pulse.project_dates, complex_id)
        return {"complex_id": complex_id, **dates}

    @app.get("/market/pulse/object-types")
    async def market_pulse_object_types(request: Request, complex_id: str = "") -> dict[str, Any]:
        """Есть ли у источника коммерция и машино-места.

        Всё, что мы берём, прибито к жилью: `object_type: "living"` у цены и
        приставка `living_` у каждого поля таблицы. Приставка говорит, что типы
        источник различает, — но это признак, а не доказательство. Проба
        спрашивает историю по каждому типу и печатает сырые ключи таблицы:
        `commercial_count` или `parking_count` в них отвечают на вопрос без
        всякой интерпретации.

        Без `complex_id` берётся первый проект справочника — чтобы спросить,
        достаточно любого живого.
        """
        cabinet_module.require_cabinet(request)
        if not complex_id:
            # Справочник берётся как берут его все — из кэша, если он есть.
            # Свежий (`refresh=True`) я тут однажды затребовал, чтобы гарантировать
            # вход, и получил обратное: повторный вход меняет CSRF-токен, и все
            # запросы пробы пошли с 403, тогда как обычный отчёт в ту же минуту
            # собирался. Проба обязана ходить тем же путём, что рабочий код, —
            # иначе она проверяет саму себя.
            known = await run_in_threadpool(service.pulse.projects)
            complex_id = next((row.complex_id for row in known or []), "")
        if not complex_id:
            raise HTTPException(
                status_code=503,
                detail="Справочник проектов пуст — укажите complex_id вручную",
            )
        return await run_in_threadpool(service.pulse.probe_object_types, complex_id)

    @app.get("/market/bnmap/probe")
    async def market_bnmap_probe(request: Request) -> dict[str, Any]:
        """Что отвечает bnMAP — второй источник рынка, ещё не разобранный.

        Доступ прислан владельцем 30.08.2026, отчёт на этом источнике пока не
        собирается: живого ответа bnMAP не видел никто, а разбор по догадке уже
        приезжал на прод тридцатью гаражами. Проба ходит с ядра — из песочницы
        `bnmap.pro` закрыт сетевой политикой (403 на CONNECT) — и показывает
        ответ как есть. Список `wanted` в ответе называет, что источник обязан
        уметь, чтобы отчёт на нём стало можно собрать: он собран из того, что
        отчёт сегодня берёт у «Пульса», а не из воображения.
        """
        cabinet_module.require_cabinet(request)
        return await run_in_threadpool(bnmap.probe)

    @app.get("/market/bnmap/browser")
    async def market_bnmap_browser(
        request: Request, url: str = "", seconds: float = 60.0
    ) -> dict[str, Any]:
        """За какими адресами страница bnMAP ходит сама, войдя под нашим доступом.

        У SPA числа приезжают не в HTML, а отдельными вызовами бэкенда: без них
        читатель писать не по чему. Открыть страницу браузером — обычный визит
        тем же Chromium, которым считается калькулятор ГлавАПУ; капчу проба
        называет вслух и на этом останавливается.

        Адрес принимается только на самом bnMAP: проба заведена под этот
        источник, и открывать её браузером что угодно по чужой ссылке — это уже
        не проба, а прокси.
        """
        cabinet_module.require_cabinet(request)
        target = (url or bnmap.ENTRY_PAGE).strip()
        if not bnmap.own_url(target):
            raise HTTPException(
                status_code=400,
                detail=f"Проба открывает только {bnmap.HOST}, а не «{target}»",
            )
        return await run_in_threadpool(
            bnmap.probe_browser, target, max(5.0, min(float(seconds), 180.0))
        )

    @app.get("/market/bnmap/report")
    async def market_bnmap_report(
        request: Request, object_id: str = "", base: str = "msk", radius_km: float = 0
    ) -> dict[str, Any]:
        """Тестовый свод bnMAP — вкладка рядом с отчётом, для сравнения.

        Действующий отчёт этого маршрута не касается: он собирает «Пульс», а
        здесь показано, что на те же вопросы отвечает второй источник. Числа
        отдаются как пришли — считать их второй раз значит завести две
        достоверные на вид версии одного рынка.

        Оговорка, которая обязана дойти до человека: аккаунт bnMAP
        односеансный, и обращение отсюда выбивает того, кто сидит в их
        кабинете. Поэтому свод собирается по нажатию, а не сам собой.
        """
        cabinet_module.require_cabinet(request)
        if not bnmap.available():
            raise HTTPException(
                status_code=503,
                detail="Источник выключен: не заданы BNMAP_LOGIN и BNMAP_PASSWORD",
            )
        report = await run_in_threadpool(
            bnmap.clone_report, Path(data_dir) / "bnmap", object_id.strip(),
            base=(base or "msk").strip(),
            # Ноль — это «не сужать», а не «радиус ноль»: соседей назначает
            # bnMAP, и отсечка нужна только тогда, когда её попросили.
            radius_km=float(radius_km) if radius_km and radius_km > 0 else None,
        )
        return {**report, "html": bnmap_ui.render(report)}

    @app.get("/market/address/suggest")
    async def market_address_suggest(request: Request, q: str = "") -> dict[str, Any]:
        """Подсказки адресов — тем же DaData, что и адресный поиск движка.

        Кабинет умел подсказывать только названия ЖК, а объект чаще ищут по
        месту: кадастровый номер под рукой не всегда, а адрес — всегда. Свой
        геокодер здесь не заводится, вызывается движковый через хук: вторая
        реализация адресного поиска разошлась бы с первой на нормализации, и
        одна и та же строка приводила бы к разным точкам.
        """
        cabinet_module.require_cabinet(request)
        text = " ".join(str(q or "").split())
        if len(text) < 3:
            return {"items": [], "reason": "Введите хотя бы три буквы."}
        finder = getattr(service, "address_suggest", None)
        if not callable(finder):
            return {"items": [], "reason": "Адресные подсказки на этом сервере не подключены."}
        try:
            found = await run_in_threadpool(finder, text, 6)
        except Exception as exc:  # geocoder is remote; its failure is not ours
            return {"items": [], "reason": f"Адресный поиск не ответил: {exc}"}
        items = [
            {
                "label": row.get("label"),
                "latitude": row.get("lat"),
                "longitude": row.get("lng"),
                "cadastre": row.get("cadastral_number") or None,
            }
            for row in (found or [])
            if row.get("label")
        ]
        if not items:
            return {"items": [], "reason": f"Адрес «{text}» не найден."}
        return {"items": items}

    @app.get("/market/project/{complex_id}")
    async def market_project(
        request: Request, complex_id: str, latitude: float | None = None, longitude: float | None = None
    ) -> dict[str, Any]:
        """Один проект в той же форме, что и сосед в отчёте.

        Нужен, чтобы добавить в сравнение кого угодно из справочника: рядом
        может не быть аналога, а за три километра — быть. Расстояние считается
        от точки объекта, если она передана; иначе его просто нет.
        """
        cabinet_module.require_cabinet(request)
        if not service.pulse.available:
            raise HTTPException(status_code=502, detail="Источник выключен")
        try:
            return market_snapshot.get().peer_row(complex_id, latitude=latitude, longitude=longitude)
        except LookupError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @app.post("/cabinet/ask")
    async def cabinet_ask(request: Request) -> dict[str, Any]:
        """Вопрос Платону по числам отчёта.

        Свой маршрут, а не прямой вызов `/agent/chat` со страницы: тому нужны
        вводные проекта и ТЭП, и с пустыми он падает пятисоткой, пересчитывая
        модель ни из чего. Здесь подставляются умолчания движка — Платону они
        не мешают, потому что вопрос не о проекте, а о рынке.
        """
        cabinet_module.require_cabinet(request)
        ask = getattr(service, "plato_ask", None)
        if ask is None:
            raise HTTPException(
                status_code=503,
                detail="Платон недоступен: модуль рынка запущен без движка DevelopAid",
            )
        payload = await json_object(request)
        message = str((payload or {}).get("message") or "").strip()
        if not message:
            raise HTTPException(status_code=422, detail="Пустой вопрос")
        # Разговор, а не один ответ: уточнить сказанное можно только тогда,
        # когда Платон это сказанное помнит. История несёт реплики, а не
        # числа — числа едут свежими в самом вопросе.
        history = [
            {"role": str(item.get("role") or ""),
             "content": str(item.get("content") or "")}
            for item in ((payload or {}).get("history") or [])
            if isinstance(item, dict)
            and str(item.get("role") or "") in ("user", "assistant")
            and str(item.get("content") or "").strip()
        ][-6:]
        try:
            return ask(message, request, history)
        except HTTPException:
            raise
        except Exception as exc:
            raise HTTPException(
                status_code=502, detail=f"Платон не ответил: {type(exc).__name__}: {exc}"
            ) from exc

    @app.post("/cabinet/report.pdf")
    async def cabinet_report_pdf(request: Request) -> Response:
        """PDF отчёта: печатает сервер, а не диалог печати браузера.

        Номера страниц из CSS не ставятся — margin-boxes с `counter(page)` не
        понимает ни Chrome, ни Safari, а свой колонтитул браузер печатает
        целиком, вместе с адресом страницы и датой. У `page.pdf()` шаблон свой,
        и номер в нём есть.

        Разметка приходит с экрана готовой и здесь не пересчитывается: два
        расчёта на одни данные разошлись бы молча, а видно бы это не было —
        оба выглядят достоверно.
        """
        cabinet_module.require_cabinet(request)
        payload = await json_object(request)
        body = str((payload or {}).get("html") or "")
        if not body.strip():
            raise HTTPException(status_code=422, detail="Печатать нечего: отчёт пуст")
        if len(body) > 8 * 1024 * 1024:
            raise HTTPException(status_code=413, detail="Отчёт больше восьми мегабайт разметки")
        title = str((payload or {}).get("title") or "Отчёт о рынке").strip()
        footer = str((payload or {}).get("footer") or title).strip()

        def local(url: str) -> tuple[bytes, str] | None:
            """Байты того, что лежит по нашему же адресу.

            Chromium в этом документе — не браузер человека: ни сессии, ни
            адреса сервера у него нет. Ходить по сети за собственной картинкой
            он не будет, поэтому байты берутся у того же кода, который отдал бы
            их по этому адресу.
            """
            fetch = getattr(service, "local_asset", None)
            if fetch is None:
                return None
            found = fetch(url)
            if not found:
                return None
            return found, report_pdf.local_mime(url)

        document = report_pdf.document(
            report_pdf.inline_assets(body, local),
            style=cabinet_module.cabinet_style(),
            title=title,
        )
        try:
            raw = await run_in_threadpool(report_pdf.render, document, footer=footer)
        except report_pdf.PdfUnavailable as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc
        name = "".join(ch for ch in title if ch.isalnum() or ch in " -_")[:80].strip() or "report"
        return Response(
            raw,
            media_type="application/pdf",
            headers={"Content-Disposition":
                     f"attachment; filename*=UTF-8''{quote(name)}.pdf"},
        )

    @app.post("/cabinet/sales.pptx")
    async def cabinet_sales_deck(request: Request) -> Response:
        """Свод продаж презентацией: слайд — раздел того же отчёта.

        Разметка приходит с экрана та же, что уходит в PDF, и здесь ничего не
        пересчитывается. Собрать колоду «по тем же данным» значило бы завести
        вторую реализацию отчёта о продажах: она разошлась бы с экраном молча,
        и обе выглядели бы верными.
        """
        cabinet_module.require_cabinet(request)
        payload = await json_object(request)
        body = str((payload or {}).get("html") or "")
        if not body.strip():
            raise HTTPException(status_code=422, detail="Показывать нечего: свод пуст")
        if len(body) > 8 * 1024 * 1024:
            raise HTTPException(status_code=413, detail="Свод больше восьми мегабайт разметки")
        title = str((payload or {}).get("title") or "Продажи проекта").strip()
        subtitle = str((payload or {}).get("subtitle") or "").strip()
        footer = str((payload or {}).get("footer") or title).strip()

        # Эмблема берётся тем же крючком, что карта и картинки отчёта: она
        # лежит в `PAGE`, и копии у неё нет — её негде было бы обновлять.
        fetch = getattr(service, "local_asset", None)
        logo = fetch("/guide/assets/logo.webp") if fetch is not None else None

        def collect() -> bytes:
            # Разделы берутся из той же разметки, что печатается в PDF: каждое
            # число слайда буквально взято со строки экрана. Собирать колоду
            # «по тем же данным» значило бы завести вторую реализацию отчёта.
            return sales_deck.build(sales_deck.sections(body),
                                    title=title, subtitle=subtitle, footer=footer,
                                    logo=logo)

        try:
            raw = await run_in_threadpool(collect)
        except sales_deck.DeckUnavailable as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc
        name = sales_deck.file_name(title)
        return Response(
            raw,
            media_type=("application/vnd.openxmlformats-officedocument"
                        ".presentationml.presentation"),
            headers={"Content-Disposition":
                     f"attachment; filename*=UTF-8''{quote(name)}.pptx"},
        )

    @app.post("/cabinet/plan")
    async def cabinet_plan(request: Request) -> dict[str, Any]:
        """План продаж из книги ПЛАТО: сырые байты файла в теле запроса.

        Без multipart нарочно: `Form`/`UploadFile` в Starlette тянут
        python-multipart, а книга приходит одна и целиком — тело запроса и
        есть файл.
        """
        cabinet_module.require_cabinet(request)
        data = await request.body()
        if not data:
            raise HTTPException(status_code=422, detail="Пустой файл")
        if len(data) > 60 * 1024 * 1024:
            raise HTTPException(status_code=413, detail="Книга больше 60 МБ — это не финмодель")
        try:
            return _plan_payload(data)
        except PlanNotFound as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    def _cabinet_dir() -> Path:
        return sales_store.default_dir()

    def _report_catalog(request):
        known = sales_store.projects(_cabinet_dir())
        pair = secondary_sales.config()
        if (pair and cabinet_module.authorised(request) and secondary_sales.available(pair)
                and any(x["project"] == pair["primary"] for x in known)):
            known.append({"project": pair["secondary"], "sources": [], "secondary": True})
        return known

    def _sales_view(kept: dict[str, Any], project: str) -> dict[str, Any]:
        """Свод продаж из того, что лежит на складе.

        Собирается ОДНОЙ функцией и для загрузки файла, и для открытия
        кабинета: два сборщика на один проект однажды разойдутся, и обе
        картинки будут выглядеть верными.
        """
        # Следующая загрузка должна вернуться в открытый сохранённый проект.
        # Имя внутри контрактации может быть пустым или прежним; у старого
        # безымянного импорта адресом служит ключ, по которому его открыли.
        project = kept.get("project") or project
        sources = kept.get("sources") or {}

        def part(kind: str) -> Any:
            return ((sources.get(kind) or {}).get("data")) or None

        contracts = part("contracting")
        if not contracts:
            stock = chessboard.overlay(part("chessboard"), None, datetime.date.today().isoformat())
            return {"project": project,
                    "sources": [{"kind": kind, "name": sales_store.KINDS.get(kind, kind),
                                 "at": value.get("at"), "file": value.get("file")}
                                for kind, value in sources.items()],
                    "chessboard": stock, "chessboard_html": chessboard.render(stock),
                    "missing": ["контрактация не загружена"], "empty": True}
        # Та же календарная база, что в сводке: месяц среза выгрузки тоже
        # учитывается, даже если в нём ещё не было договоров.
        uploaded = str((sources.get("contracting") or {}).get("at") or "")[:10]
        try:
            until = datetime.date.fromisoformat(uploaded).strftime("%Y-%m")
        except ValueError:
            until = None
        got = contracting.summarise(contracts, part("ledger") or {}, until=until)
        got["project"] = project
        fm, bank, pool = part("fm_plan"), part("bank_plan"), part("pool")
        got["chessboard"] = chessboard.overlay(part("chessboard"), contracts.get("rows") or [],
                                               datetime.date.today().isoformat(), contracts.get("coverage"))
        got["chessboard_html"] = chessboard.render(got["chessboard"])
        got["fm_plan"] = fm
        got["bank_plan"] = bank
        got["pool"] = contracting.pool_progress(got, contracts.get("rows") or [], fm, pool)
        for kind, name in contracting_sources_missing(sources):
            got.setdefault("missing", []).append(f"источник «{name}» не загружен")
        got["sources"] = [
            {"kind": kind, "name": sales_store.KINDS.get(kind, kind),
             "at": (value or {}).get("at"), "file": (value or {}).get("file")}
            for kind, value in sorted(sources.items())]
        got["plans"] = contracting.plan_comparison(got)
        # Спрос против витрины: чего просят покупатели — против того, что
        # осталось показывать. Прямого «почему не купил» в CRM нет, и выдумывать
        # его по слову «отказ» мы не станем: разрыв честнее заявленной причины.
        # Хватит ли эскроу к погашению ПФ: план из листа «КРЕДИТЫ» книги,
        # факт — из графика поступлений по договорам. Второго счёта эскроу
        # здесь не заводится: он уже посчитан для свода.
        got["escrow"] = contracting.escrow_sufficiency(
            got, contracts.get("rows") or [], part("credit"))
        crm = part("demand")
        if crm:
            got["demand"] = demand_module.demand_summary(
                crm.get("deals") or [], (got.get("pool") or {}).get("bands") or [], crm)
        # Чат отдела продаж: воронка от встреч и то, о чём говорят покупатели.
        # Свод продаж начинался с подписанного договора и дотягивался вверх до
        # обращения CRM; выше обращения не было ничего, а там слышно, чего
        # человек хотел. Полосы площади берутся ТЕ ЖЕ, что у квартирографии:
        # свои завели бы второе деление одной величины.
        room = part("salesroom")
        if room:
            got["salesroom"] = salesroom.summarise(
                room, (got.get("pool") or {}).get("bands") or [])
            # Воронка и менеджеры за последние 30 дней отчётов — тем же
            # расчётом, что в сводке руководству.
            days = sorted(str(m.get("day") or "") for m in room.get("messages") or []
                          if m.get("day"))
            if days:
                last = datetime.date.fromisoformat(days[-1][:10])
                first = (last - datetime.timedelta(days=29)).isoformat()
                pipe = salesroom.sales_funnel(room, contracts.get("rows") or [], first,
                                              last.isoformat())
                if pipe:
                    got["salesroom"]["pipeline"] = dict(pipe, first=first, last=last.isoformat())
            # Подписано в месяце против «зарегистрировано» по отчёту отдела
            # продаж — тот же расчёт и те же слова, что в сводке руководству.
            checked = salesroom.registration_check(
                room, contracts.get("rows") or [],
                uploaded=(sources.get("contracting") or {}).get("at"))
            if checked:
                got["salesroom"]["registered"] = checked
        # Условия рынка: наша рассрочка и рассрочка соседей по району. Свод
        # продаж отвечает на «почему не покупают» нашими числами, а витрину
        # двигает не только наш прайс — без второй половины предложение по
        # акции строится на одной. Считает это свод рассрочек, экран только
        # печатает; охват и правило отбора соседей едут вместе с числами.
        market_data = market_snapshot.get()
        got["market_terms"] = market_data.installments.district_terms(
            got.get("project") or "", market_data.registry)
        got["conclusions"] = contracting.conclusions(got)
        # План продаж и отчёт правлению едут отсюда же: у них была своя кнопка
        # загрузки, то есть свой файл и своя дата рядом с общим складом.
        got["plan"] = part("plan")
        return got

    def contracting_sources_missing(sources: dict[str, Any]) -> list[tuple[str, str]]:
        return [(kind, name) for kind, name in sales_store.KINDS.items()
                if kind not in sources and kind != "chessboard"]

    def _parse_sources(data: bytes) -> tuple[dict[str, Any], list[str]]:
        """Что в файле нашлось, то и разобрано.

        Какой источник в каком файле лежит, спрашивать у человека незачем:
        лист либо есть, либо нет. Не нашлось ничего — это отказ с перечнем
        того, что искали, а не молчаливый пустой ответ.
        """
        parts: dict[str, Any] = {}
        notes: list[str] = []
        for kind, reader in (("contracting", contracting.read_contracts),
                             ("ledger", contracting.read_ledger),
                             ("fm_plan", contracting.read_fm_plan),
                             ("bank_plan", contracting.read_bank_plan),
                             ("pool", contracting.read_pool),
                             ("chessboard", chessboard.read),
                             ("credit", contracting.read_credit_plan),
                             ("demand", demand_module.read_demand),
                             # Экспорт чата отдела продаж принимается той же
                             # кнопкой: две загрузки на один проект однажды
                             # приносят файлы разных дат под одним именем.
                             ("salesroom", salesroom.read_salesroom)):
            try:
                parts[kind] = reader(data)
            except Exception as exc:  # noqa: BLE001
                notes.append(f"{sales_store.KINDS[kind]}: {exc}")
        # План продаж и отчёт правлению — из той же книги и тем же разбором,
        # что и у отдельного маршрута. Второй загрузки для них больше нет:
        # две кнопки «загрузить» рядом означали два файла разных дат, поданных
        # как один проект, — ровно то, от чего заведён общий склад
        # (владелец, 27.08.2026: «оставь только загрузка файлов проекта»).
        try:
            parts["plan"] = _plan_payload(data)
        except Exception as exc:  # noqa: BLE001
            notes.append(f"{sales_store.KINDS['plan']}: {exc}")
        return parts, notes

    @private_sources.post("/cabinet/contracting")
    async def cabinet_contracting(request: Request) -> dict[str, Any]:
        """Принять файл проекта: что в нём нашлось, то и прочитано.

        Тело запроса — сам файл. Источников на один проект несколько, и
        приходят они порознь: выгрузка ЦФ несёт контрактацию и оба плана,
        книга финмодели — квартирографию. Загруженное ложится на склад ядра и
        переживает закрытие вкладки: просить оба файла при каждом открытии
        значит однажды получить два файла разных дат и показать их как один
        проект.
        """
        cabinet_module.require_cabinet(request)
        escrow_as_of = str(request.query_params.get("escrow_as_of") or "").strip()
        if escrow_as_of:
            try:
                if not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", escrow_as_of):
                    raise ValueError
                escrow_day = datetime.date.fromisoformat(escrow_as_of)
                if escrow_day > datetime.datetime.now(ZoneInfo("Europe/Moscow")).date():
                    raise ValueError
            except ValueError:
                raise HTTPException(422, "Укажите дату состояния эскроу в формате ГГГГ-ММ-ДД, не позднее сегодняшней даты.")
        data = await request.body()
        if not data:
            raise HTTPException(status_code=422, detail="Пустой файл")
        if len(data) > 60 * 1024 * 1024:
            raise HTTPException(status_code=413, detail="Файл больше 60 МБ — это не выгрузка проекта")
        name = _uploaded_file_name(request.headers.get("x-file-name"))
        parts, notes = await run_in_threadpool(_parse_sources, data)
        if not parts:
            raise HTTPException(
                status_code=422,
                detail="Ни одного знакомого листа: " + "; ".join(notes)[:600])
        if escrow_as_of and "contracting" in parts:
            parts["contracting"]["as_of"] = escrow_as_of
            parts["contracting"]["as_of_provenance"] = "uploader_declared"
        if "chessboard" in parts:
            as_of = str(request.query_params.get("as_of") or "").strip()
            if not chessboard.day(as_of) or len(as_of) != 10:
                raise HTTPException(422, "Укажите дату шахматки рядом с кнопкой загрузки.")
            for corpus in parts["chessboard"]["buildings"].values():
                corpus["as_of"] = as_of
        project = str(request.query_params.get("project") or "").strip()
        if not project:
            project = str(((parts.get("contracting") or {}).get("project")) or "").strip()
        if not project:
            # Имя проекта у книги финмодели своего нет: она ложится к тому
            # проекту, который уже открыт. Иначе квартирография уедет в
            # «без-имени» и не встретится со своей контрактацией никогда.
            kept = sales_store.projects(_cabinet_dir())
            project = kept[0]["project"] if len(kept) == 1 else ""
        pair = secondary_sales.config()
        if secondary_sales.matches(pair, project) and secondary_sales.available(pair):
            raise HTTPException(403, "Этот проект принимает только отчёты из разрешённой группы.")
        if "chessboard" in parts and not project:
            raise HTTPException(422, "Сначала откройте проект отчёта о продажах для этой шахматки.")
        try:
            kept = await run_in_threadpool(
                sales_store.save, _cabinet_dir(), project, parts, name)
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        got = _sales_view(kept, project)
        got["known"] = await run_in_threadpool(_report_catalog, request)
        for line in notes:
            got.setdefault("read_notes", []).append(line)
        return got

    @private_sources.get("/cabinet/sales/summary")
    async def cabinet_sales(request: Request, project: str = "") -> dict[str, Any]:
        """Свод продаж по уже загруженным источникам — без файла."""
        cabinet_module.require_cabinet(request)
        known = await run_in_threadpool(_report_catalog, request)
        if not project:
            project = known[0]["project"] if known else ""
        if not project:
            return {"project": "", "sources": [], "known": known,
                    "missing": ["источники не загружены"], "empty": True}
        pair = secondary_sales.config()
        if secondary_sales.matches(pair, project) and secondary_sales.available(pair):
            if not any(x.get("secondary") and x["project"] == pair["secondary"] for x in known):
                raise HTTPException(403, "Нет доступа к отчёту.")
            project = pair["secondary"]
            kept = await run_in_threadpool(sales_store.load, secondary_sales.directory(), project)
            if not secondary_sales.valid_snapshot(kept, project):
                raise HTTPException(409, "Проверьте источник отчёта.")
            got = _sales_view(kept, project)
            got.update(known=known, secondary=True, daily=secondary_sales.daily(kept))
            return got
        kept = await run_in_threadpool(sales_store.load, _cabinet_dir(), project)
        got = _sales_view(kept, project)
        got["known"] = known
        return got

    @app.post("/market/report")
    async def market_report(request: Request, req: ReportRequest) -> dict[str, Any]:
        """Отчёт по объекту: соседи из «Пульса» и выбранные разделы.

        Ошибки разделены нарочно. Не опознан объект — 422, это ответ человеку,
        а не поломка. Неизвестный код раздела — тоже 422: опечатка в списке не
        должна выглядеть как «раздел ничего не показал». Источник недоступен —
        502, потому что чинить нечего, надо ждать или включить доступы.

        Маршрут закрыт ключом кабинета: он отдаёт список чужих проектов с
        ценами. Кнопка ориентира цены (`/market/price-hint`) остаётся открытой
        — она отдаёт одно число без источников, и это разные вещи.
        """
        cabinet_module.require_cabinet(request)
        try:
            active = await run_in_threadpool(market_snapshot.get)
            return await run_in_threadpool(
                active.build_report, req.query,
                codes=req.codes,
                radius_km=req.radius_km,
                peers_limit=req.peers_limit,
                segment_override=req.segment,
                extra_peers=req.extra_peers,
                city_reference=req.city_reference,
                project_sales_start=req.project_sales_start,
                project_commissioning=req.project_commissioning,
                include_timing=True,
            )
        except SubjectNotFound as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        except GeocodingError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        except RemoteServiceError as exc:
            raise HTTPException(status_code=502, detail=str(exc)) from exc

    @app.post("/market/discovery")
    async def market_discovery(req: MarketDiscoveryRequest) -> dict[str, Any]:
        try:
            return market_snapshot.get().discover(
                address=req.address,
                latitude=req.latitude,
                longitude=req.longitude,
                radius_km=req.radius_km,
                limit=req.limit,
                segment=req.segment,
            )
        except GeocodingError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        except RemoteServiceError as exc:
            raise HTTPException(status_code=502, detail=str(exc)) from exc
        except Exception as exc:  # preview: never return an opaque HTML 500 to the UI
            detail = f"Внутренняя ошибка market discovery: {type(exc).__name__}: {exc}"
            raise HTTPException(status_code=500, detail=detail) from exc

    app.include_router(private_sources)
    app.include_router(private_pulse)
    return service
