"""DevelopAid application entrypoint with persistent Telegram user registry."""

import fcntl
import os
import threading
import time
from pathlib import Path

import main as _base
from auction_search import install as install_auction_search
from developaid_statistics_page import install as install_statistics
from developaid_layouts import install as install_layouts
from developaid_v2 import install as install_v2
from developaid_v2_account_projects import install as install_v2_account_projects
from developaid_v2_upgrade import install as install_v2_upgrade
from developaid_reports_pwa import install as install_reports_pwa
from developaid_demo_project_view import install as install_demo_project_view
from guide import install as install_guide
from ia_preview import install as install_ia_preview
from market_search import install as install_market_search
from market_search.ui_v6 import install as install_market_ui, install_price_hint
from mpt_bot_menu import install as install_mpt_bot_menu
from mpt_extension import install as install_mpt
from normatives_registry import install as install_normatives
from pdf_first_page_v2 import install as install_pdf_first_page
from telegram_user_registry import install
from tep_progress_ui import install as install_tep_progress_ui

app = _base.app
core = _base.core
install_reports_pwa(app, core)
install_demo_project_view(app, core)
install_pdf_first_page(core)
install_tep_progress_ui(core)
install_mpt(_base)
install_mpt_bot_menu(_base)
registry = install(_base)
market_search = install_market_search(app)
# Private plans are an independent cabinet module; no engine calculations.
install_layouts(app, core)
install_auction_search(app)
# Свод источников себестоимости — страница `/statistics` и её API. Модуль
# перенесён из ветки «Сводного чата» один в один: у числа не бывает двух жизней.
install_statistics(app, core)
# Нормативная база — публичный реестр зависимостей движка и закрытая админом
# проверка официальных источников. Юридическую редакцию HTTP-кодом не считаем.
install_normatives(app, core)

# Вкладка «Рынок» — сниппетный конвейер, который мы списываем: приёмка по нему
# красная, и в production ему пока нечего делать. Умолчание выключено, и это
# не осторожность, а правило: отсутствующая переменная не должна читаться как
# согласие. Иначе вкладка появляется у брокеров ровно тогда, когда переменную
# забыли — при пересоздании контейнера, на новой машине, после чистки `.env`.
# Стенду превью она нужна, и там она включается явно: `MARKET_TAB_ENABLED=1`.
if os.getenv("MARKET_TAB_ENABLED", "").strip().lower() in ("1", "true", "yes", "on"):
    install_market_ui(core)
else:
    # Кнопка ориентира цены нужна и без панели: это одно число у поля модели.
    install_price_hint(core)


def _cadastre_from_egrn(number: str):
    """Участок по кадастровому номеру — тем же путём, что ТЭП и анализ территории."""
    try:
        features = core._nspd_search_features(number)
    except Exception:
        return None
    for feature in features or []:
        parcel = core._normalize_nspd_feature(feature)
        if parcel.get("center"):
            return parcel
    return None


def _plato_ask(message: str, request, history=None):
    """Вопрос Платону из кабинета рынка.

    Вводные и ТЭП подставляются умолчаниями движка: без них
    `_run_authoritative_model` пересчитывает модель ни из чего и падает
    пятисоткой. Вопрос при этом о рынке, а не о проекте, поэтому конкретные
    вводные роли не играют — важно, чтобы модель было из чего собрать.
    """
    payload = core.AgentChatRequest(
        message=message,
        inputs=dict(core.DEFAULT_INPUTS),
        tep={key: dict(value) for key, value in core.TEP_DEFAULT.items()},
        # Разговор кабинета едет тем же полем, что и разговор главной
        # страницы: своего механизма памяти у кабинета нет.
        history=list(history or []),
    )
    # Спрашивает браузер, а не бот: соединение держится только до передачи
    # работы опросу. `plato_answer` ждёт ответ целиком и годится тому, кому
    # забирать результат неоткуда, — боту в своём потоке. Кабинету он давал
    # страницу ошибки от nginx вместо ответа: цепочка ядро → Render → OpenAI
    # одним соединением не держится.
    return core.plato_answer_handoff(payload, request)


def _plato_result(trace_id: str, request):
    """Готовый ответ по номеру запуска — тем же путём, что и у окна расчёта.

    Своего хранилища ответов модуль не заводит: воркеров два, память у них
    раздельная, и ответ лежит на диске у движка. Карточка КРТ ходит за
    результатом в свой маршрут (он же кладёт ответ в отчёт площадки), а тот —
    сюда.
    """
    actor = core._agent_check_run(trace_id, request)
    # This adapter writes to a shared lot report. A private chat/monitor run
    # must never be relabelled as a public lot answer, even by its owner.
    if actor.private or actor.surface != "public:" + request.url.path:
        raise core.HTTPException(403, "Этот ответ нельзя сохранить в общий отчёт.")
    return core.agent_result(trace_id, request)


market_search.cadastre_lookup = _cadastre_from_egrn
market_search.plato_ask = _plato_ask
market_search.plato_result = _plato_result

def _address_suggest(query: str, limit: int):
    """Адресные подсказки кабинета — тот же DaData, что у движка и ленты `/ia`.

    Свой геокодер в модуле рынка знает только Яндекс и Nominatim, а ключа
    Яндекса на ядре нет — значит на деле один Nominatim. «Москва, Саввинская
    наб, д 25» он не находит вовсе, и кабинет отвечал «место не найдено» на
    адрес, который основной сервис разбирает без запинки.

    Третий случай одной и той же ошибки за день: своё правило там, где уже
    есть общее. Первым был разбор ввода у кнопки цены, вторым — подсказки.
    """
    if not os.getenv("DADATA_API_KEY", "").strip():
        raise RuntimeError("адресные подсказки выключены: не задан DADATA_API_KEY")
    return core._geocode_dadata(query, limit)


market_search.address_suggest = _address_suggest

# Массовый прогон КРТ вызывает геокодирование десятков адресов подряд. Цепочка
# движка в отсутствие платного геокодера доходит до Nominatim, у которого
# публичный лимит около одного запроса в секунду. Без общей защёлки даже
# последовательный рейтинг двух воркеров получал 429 и оставлял строки пустыми.
#
# Защёлка — файл на диске: воркеров два, память у них раздельная, и
# `threading.Lock` в каждом свой (вместе они давали около двух запросов в
# секунду). Под замком только ожидание очереди, а не вся цепочка
# Яндекс/DaData/Nominatim: запрос человека не стоит за фоновым целиком.
_MARKET_GEOCODE_SPACING_SECONDS = 1.10
_market_geocode_lock = threading.Lock()


def _market_geocode_gate_path() -> Path:
    return Path(os.getenv("DATA_DIR", "data")) / "market" / "geocode.gate"


def _market_geocode_turn() -> None:
    """Дождаться своей очереди к геокодеру — общей для всех воркеров."""
    path = _market_geocode_gate_path()
    with _market_geocode_lock:
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            handle = path.open("a+")
        except OSError:
            time.sleep(_MARKET_GEOCODE_SPACING_SECONDS)
            return
        with handle:
            fcntl.flock(handle, fcntl.LOCK_EX)
            try:
                handle.seek(0)
                try:
                    last = float(handle.read().strip() or 0)
                except ValueError:
                    last = 0.0
                wait = _MARKET_GEOCODE_SPACING_SECONDS - (time.time() - last)
                if wait > 0:
                    time.sleep(min(wait, _MARKET_GEOCODE_SPACING_SECONDS))
                handle.seek(0)
                handle.truncate()
                handle.write(f"{time.time():.3f}")
                handle.flush()
            finally:
                fcntl.flock(handle, fcntl.LOCK_UN)


def _geocode_for_market(query: str):
    """Адрес объекта отчёта — движковой цепочкой: Яндекс, DaData, Nominatim.

    Свой геокодер у модуля рынка знает только Яндекс и Nominatim, а ключа
    Яндекса на ядре нет — значит на деле один Nominatim. «Москва, Саввинская
    наб, д 25» он не находит вовсе, и кабинет отвечал «место не найдено» на
    адрес, который основной сервис разбирает без запинки.

    Третий случай одной и той же ошибки за день: своё правило там, где уже
    есть общее. Первым был разбор ввода у кнопки цены, вторым — подсказки.
    """
    from market_search.geocoder import GeocodingError, GeoPoint

    _market_geocode_turn()
    found, warnings = core._geocode_address(query, 1)
    if not found:
        raise GeocodingError("; ".join(warnings) or f"Адрес «{query}» не найден")
    row = found[0]
    return GeoPoint(
        latitude=float(row["lat"]),
        longitude=float(row["lng"]),
        display_name=str(row.get("label") or query),
        provider=str(row.get("provider") or "движок"),
    )


def _local_asset(url: str):
    """Байты того, что приложение отдало бы по этому адресу.

    Нужны печати: Chromium, печатающий PDF, — не браузер человека, и за нашей
    же картинкой по сети он не пойдёт. Крючок, а не свой путь к файлам: карту
    рисует движок (`/land/basemap`), эмблему и баннер он же отдаёт из `assets`,
    и знать, где что лежит, модулю рынка незачем — это уже четвёртый случай
    того же правила.
    """
    from urllib.parse import parse_qs, urlparse

    parts = urlparse(url)
    query = parse_qs(parts.query)
    try:
        if parts.path == "/land/basemap":
            answer = core.land_basemap(
                bbox=(query.get("bbox") or [""])[0],
                width=int((query.get("width") or ["1024"])[0]),
            )
        elif parts.path.startswith("/assets/"):
            answer = core.developaid_asset(parts.path.rsplit("/", 1)[-1])
        elif parts.path == "/guide/assets/logo.webp":
            # Эмблема лежит в `PAGE` и берётся оттуда же, что и на страницах:
            # копии у неё нет, потому что её негде обновлять. Крючок тот же —
            # заводить второй путь к картинкам модулю рынка незачем.
            import guide

            return guide.brand_logo(core) or None
        else:
            return None
    except Exception:
        # Не отдалось — пусть картинки в PDF не будет. Печать целого отчёта
        # дороже одной иллюстрации, а подставлять пустоту вместо карты нельзя.
        return None
    return getattr(answer, "body", None)


market_search.local_asset = _local_asset
market_search.geocode_address = _geocode_for_market
install_v2(app)
# UI-расширение ставится после штатных маршрутов v2 и использует тот же core:
# Telegram-сессия, нейтральный старт и OCR не заводят второй расчётный движок.
install_v2_upgrade(app, core)
# Сохранённые проекты используют ту же Telegram-сессию и те же /projects/*,
# а не отдельное хранилище v2. Ставится после upgrade, чтобы финальная /v2
# загрузила account-projects.js между auth/photo hook и штатным app.js.
install_v2_account_projects(app)
# Тестовый адрес новой информационной архитектуры: та же PAGE, другой порядок.
install_ia_preview(app, core)
# Руководство пользователя — обычная страница приложения на /guide.
install_guide(app, core)
