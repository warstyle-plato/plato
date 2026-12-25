"""Публичный реестр нормативной базы DevelopAid.

GET  /normatives           публичная страница;
GET  /api/normatives       данные реестра;
POST /api/normatives/check техническая проверка источников, только для
                           существующего администратора DevelopAid.

Важно: HTTP-проверка источника не подтверждает юридическую актуальность
редакции. Она только фиксирует доступность и изменение содержимого; после
изменения карточка требует содержательной сверки.
"""
from __future__ import annotations

import hashlib
import html
import json
import os
import re
import threading
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from fastapi import HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse

import normative_parameters
from normative_sources import registry_path

_ENGINE = None
_PARAMETER_LOCK = threading.Lock()

_ROOT = Path(__file__).resolve().parent
_REGISTRY_PATH = registry_path(_ROOT)
_STATE_PATH = Path(
    os.getenv("NORMATIVES_STATE_FILE", "").strip()
    or (_ROOT / "data" / "normatives" / "check_state.json")
)
_STATE_LOCK = threading.RLock()
_HEADERS = {"Cache-Control": "no-store, no-cache, must-revalidate, max-age=0"}


def _now_iso() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def _load_registry() -> list[dict[str, Any]]:
    raw = json.loads(_REGISTRY_PATH.read_text(encoding="utf-8"))
    if not isinstance(raw, list):
        raise RuntimeError("data/normatives/registry.json должен содержать список")
    return [row for row in raw if isinstance(row, dict)]


def official_link(entry_id: str) -> dict[str, str]:
    """Адрес первоисточника акта для ссылок из расчёта.

    Страница самого акта на портале органа власти (`act_page_url`) важнее
    стороннего сводного текста: сводный текст — то, по чему сверяли редакцию,
    он остаётся в карточке /normatives. Нет страницы акта — берётся источник
    карточки. Ссылку на акт держит реестр, а не каждый модуль своей строкой.
    """
    entry = next((row for row in _load_registry() if row.get("id") == entry_id), None)
    if entry is None:
        raise KeyError(f"В реестре нормативной базы нет акта {entry_id}")
    for url_key, label_key in (("act_page_url", "act_page_label"), ("source_url", "source_label")):
        url = str(entry.get(url_key) or "").strip()
        if url.startswith("https://"):
            return {"url": url, "label": str(entry.get(label_key) or "Текст акта").strip()}
    return {"url": "", "label": ""}


def _load_state() -> dict[str, Any]:
    _recover_if_needed()
    with _STATE_LOCK:
        try:
            raw = json.loads(_STATE_PATH.read_text(encoding="utf-8"))
            return raw if isinstance(raw, dict) else {}
        except Exception:
            return {}


def _save_state(state: dict[str, Any]) -> None:
    with _STATE_LOCK:
        _atomic_text(_STATE_PATH, json.dumps(state, ensure_ascii=False, indent=2))


def _is_admin(request: Request, core: Any) -> bool:
    """Используем единую авторизацию DevelopAid, второй секрет не заводим.

    Гейт движка принимает ДВЕ СТРОКИ — сессию и ключ, — а сюда передавался
    целиком `Request`: он молча вставал на место сессии, ключ до проверки не
    доезжал вовсе, и `TypeError`, ради которого стоял запасной путь, не
    возникал никогда. Значит владелец не опознавался НИ РАЗУ: кнопка проверки
    источников не показывалась никому, а `POST /api/normatives/check` отвечал
    403 всем и всегда. Ошибка того же рода, что «пустой параметр в `bool`»:
    снаружи кнопка выглядит существующей, а нажать её нельзя.
    """
    checker = getattr(core, "_is_admin_request", None)
    if not callable(checker):
        return False
    params = getattr(request, "query_params", {}) or {}
    cookies = getattr(request, "cookies", {}) or {}
    session = str(params.get("session") or cookies.get("developaid_session") or "")
    key = str(params.get("key") or cookies.get("developaid_admin_key") or "")
    try:
        return bool(checker(session, key))
    except Exception:
        return False


def _fmt_date(value: Any) -> str:
    text = str(value or "").strip()
    if not text:
        return "—"
    try:
        return datetime.fromisoformat(text.replace("Z", "+00:00")).strftime("%d.%m.%Y")
    except ValueError:
        return text


def _status_label(status: str) -> tuple[str, str]:
    """Наш внутренний контур: очередь сверки редакций. Виден администратору."""
    return {
        "verified": ("Актуальность сверена", "ok"),
        "current": ("Действующая редакция сверена", "ok"),
        "verified_in_engine_source_pack": ("Подтверждено source pack движка", "ok"),
        "review_required": ("Требует ревизии", "warn"),
        "manual_source_required": ("Нужен первичный источник", "warn"),
        "source_link_missing": ("Нет ссылки на текст документа", "warn"),
        "not_confirmed": ("Не подтверждено", "warn"),
    }.get(status, (status or "Статус не задан", "muted"))


# Что показывать ЧИТАТЕЛЮ. «Требует ревизии» — отметка НАША: мы не сверили
# консолидированную редакцию. Человеку она говорит «половине нашей базы не
# верьте», при том что расчёт на этих нормах уже идёт (владелец, 07.09.2026:
# «Зачем пользователю видеть что источник требует проверки»). Читателя касается
# другое: какая редакция учтена и не изменился ли документ у публикатора —
# и то и другое приходит от ИСТОЧНИКА, а не из нашей очереди.
_READER_SOURCE_NEWS = {
    "changed": ("Источник изменился — редакция уточняется", "warn"),
    "unreachable": ("Источник сейчас не отвечает", "muted"),
    "repealed": ("В источниках: документ утратил силу", "bad"),
    "amended": ("В источниках: вышла новая редакция", "warn"),
}


# Номер акта в том виде, в каком его печатают: «1080-ПП», «774-ПП», «713/30»,
# «214-ФЗ», «ДИПП-ПР-34/20».
_ACT_NUMBER_RE = re.compile(r"\b\d+[-/][0-9A-Za-zА-Яа-яЁё]+", re.I)

_MONTHS_GENITIVE = ("января", "февраля", "марта", "апреля", "мая", "июня", "июля",
                    "августа", "сентября", "октября", "ноября", "декабря")


def _accounted_text(entry: dict[str, Any]) -> str:
    """Текст, которым карточка называет учтённые редакции (см. `accounted_numbers`)."""
    parts = [str(entry.get("latest_amendment") or "")]
    parts += [str(x) for x in (entry.get("amendment_history") or [])]
    # Сверенная редакция называет поправки, по которым карточку проверяли
    # («последнее известное изменение — постановление от такого-то числа»): они учтены так же, как
    # строка редакции, и новостью о себе быть не могут.
    ver = entry.get("verification")
    if isinstance(ver, dict):
        parts.append(str(ver.get("edition") or ""))
    # Цепочка — это «какие поправки существуют», и учтённой делает не наличие
    # акта в ряду, а разбор его содержания: пока он не разобран, находка о нём
    # остаётся новостью. Читать надо сам ряд, а не второй список рядом с ним.
    for step in chain_steps(entry):
        if str(step.get("status") or "").startswith("разобран"):
            parts.append(str(step.get("number") or ""))
    return " ".join(parts)


def accounted_numbers(entry: dict[str, Any]) -> set[str]:
    """Редакции, которые в реестре УЖЕ учтены, — номерами.

    Нужны затем, чтобы находка не светилась вечно. Поиск будет приносить одну и
    ту же публикацию каждую неделю и после того, как мы её разобрали: «вышла
    новая редакция» на карточке 713/30 стояло бы всегда, а постоянная приписка
    перестаёт читаться — и настоящую следующую поправку под ней уже не увидеть.
    """
    return {match.group(0).lower() for match in _ACT_NUMBER_RE.finditer(_accounted_text(entry))}


def chain_steps(entry: dict[str, Any]) -> list[dict[str, Any]]:
    """Ряд поправок к акту — так, как его объявил сам акт."""
    steps = entry.get("amendment_chain")
    return [s for s in steps if isinstance(s, dict)] if isinstance(steps, list) else []


def step_in_library(step: dict[str, Any]) -> bool:
    """Лежит ли поправка у нас — файлом или распознанным текстом.

    Сканы официальных публикаций в репозитории не хранятся (решение владельца
    27.09.2026): у такой строки есть распознанный текст (`text_file`), ссылка
    на сам PDF (`file_url`) и его отпечаток. «В библиотеке» — это текст, по
    которому норму можно прочитать, а не обязательно исходный файл.
    """
    return bool(step.get("file") or step.get("text_file"))


def cited_numbers(rows: list[dict[str, Any]]) -> set[str]:
    """Номера актов, на которые реестр отвечает, — строчными.

    Ответ на «этот номер закрыт контуром» один: номер самого акта, все его
    печатные написания (`cited_as`) и номера поправок его ряда. Второй такой
    список — у сторожа контура или на странице — разошёлся бы с этим молча, и
    акт, заведённый в реестр, продолжал бы числиться неопознанным.
    """
    numbers: set[str] = set()
    for row in rows:
        for name in row.get("cited_as") or []:
            numbers.add(str(name).strip().lower())
        own = own_number(row)
        if own:
            numbers.add(own.strip().lower())
        for step in chain_steps(row):
            number = str(step.get("number") or "").strip().lower()
            if number:
                numbers.add(number)
    return {number for number in numbers if number}


# Порядок страницы (решение владельца 26.10.2026: «разнобой в
# последовательности и значимости документов»): сверху то, о чём источник
# сообщил новость, затем разделы по уровню акта, внутри раздела сначала акты,
# от которых зависят деньги расчёта; заменённые и отменённые — внизу, в
# свёрнутой истории. Уровень и влияние записаны в строке реестра явно
# (`level`, `impact`): по имени или тексту их не угадываем.
PAGE_LEVELS: tuple[tuple[str, str], ...] = (
    ("federal_law", "Федеральные законы и кодексы"),
    ("rules", "Своды правил"),
    ("moscow", "Москва"),
    ("mo", "Московская область"),
    ("cost_norms", "Нормативы цены строительства"),
    ("product", "Правовая рамка сервиса"),
)
IMPACT_LABELS = {
    "money": "Влияет на деньги в расчёте",
    "reference": "Справочно, в расчёт не входит",
}
# Наша очередь сверки — для администратора; читателю «требует внимания» —
# только новость от источника (`_reader_label`).
_ATTENTION_STATUSES = ("review_required", "manual_source_required",
                       "source_link_missing", "not_confirmed")


def in_history(entry: dict[str, Any]) -> bool:
    """Акт заменён или отменён — его место в истории, а не в действующих."""
    return bool(entry.get("superseded_from") or entry.get("repealed_from"))


def needs_attention(entry: dict[str, Any], admin: bool = False) -> bool:
    """Источник сообщил о новой редакции или отмене; админу — ещё и наша очередь."""
    if in_history(entry):
        return False
    check = entry.get("check") if isinstance(entry.get("check"), dict) else {}
    if _reader_label(entry, check)[1] in ("warn", "bad"):
        return True
    return admin and str(entry.get("status") or "") in _ATTENTION_STATUSES


def page_sections(rows: list[dict[str, Any]], admin: bool = False) -> list[dict[str, Any]]:
    """Разделы страницы по порядку: внимание, уровни, история.

    Строка без отметки уровня не теряется: она идёт отдельным разделом в
    конце действующих, а тест реестра требует отметку у каждой строки.
    """
    def by_impact(group: list[dict[str, Any]]) -> list[dict[str, Any]]:
        rank = {"money": 0, "reference": 1}
        return sorted(group, key=lambda row: rank.get(str(row.get("impact") or ""), 2))

    attention = [row for row in rows if needs_attention(row, admin)]
    taken = {id(row) for row in attention}
    history = [row for row in rows if in_history(row)]
    taken |= {id(row) for row in history}
    current = [row for row in rows if id(row) not in taken]
    sections: list[dict[str, Any]] = []
    if attention:
        sections.append({"key": "attention", "title": "Требует внимания", "rows": attention})
    known = {key for key, _ in PAGE_LEVELS}
    for key, title in PAGE_LEVELS:
        group = [row for row in current if row.get("level") == key]
        if group:
            sections.append({"key": key, "title": title, "rows": by_impact(group)})
    unmarked = [row for row in current if row.get("level") not in known]
    if unmarked:
        sections.append({"key": "unmarked", "title": "Уровень акта не отмечен",
                         "rows": by_impact(unmarked)})
    if history:
        sections.append({"key": "history", "title": "История: заменённые и отменённые акты",
                         "rows": history})
    return sections


def _sections_html(rows: list[dict[str, Any]], admin: bool = False) -> str:
    parts = []
    for section in page_sections(rows, admin=admin):
        cards = "".join(_card(row, admin=admin) for row in section["rows"])
        title = html.escape(section["title"])
        count = len(section["rows"])
        if section["key"] == "history":
            parts.append(
                f'<details class="nsection history" data-section="history">'
                f'<summary class="sechead">{title} <span>{count}</span></summary>'
                '<p class="seclead">Эти акты больше не действуют. Расчёт на них не опирается, '
                'они оставлены, чтобы было видно, что их сменило.</p>'
                f'{cards}</details>')
            continue
        lead = ('<p class="seclead">Источник сообщил о новой редакции или отмене. '
                'Мы проверяем, что изменилось и затрагивает ли это расчёт.</p>'
                if section["key"] == "attention" else "")
        parts.append(f'<section class="nsection" data-section="{section["key"]}">'
                     f'<h2 class="sechead">{title} <span>{count}</span></h2>{lead}{cards}</section>')
    return "".join(parts)


# Итог сверки акта — один из двух, и у каждого своё доказательство. Ответ на
# «можно ли этой строке верить» даёт эта функция, и только она: страница, тест
# и сторож читают её, а не повторяют условие у себя.
VERDICT_STATUSES = ("verified", "not_confirmed")


def verdict_problems(row: dict[str, Any]) -> list[str]:
    """Чего не хватает строке, чтобы её итог сверки был доказан.

    «verified» с полем `verification` — это редакция, источник с адресом и хотя
    бы один пункт с дословной цитатой. «not_confirmed» — причина и то, что
    нужно, чтобы подтвердить. Подтверждение без цитаты и «не подтверждено» без
    причины выглядят одинаково уверенно, поэтому оба считаются недоказанными.
    Строки, сверенные до введения поля (`verified` без `verification`), этой
    функцией не судятся: их доказательство — в source pack и ревизии.
    """
    status = str(row.get("status") or "")
    problems: list[str] = []
    if status == "not_confirmed":
        for field in ("unconfirmed_reason", "to_confirm"):
            if not str(row.get(field) or "").strip():
                problems.append("нет поля %s" % field)
        return problems
    ver = row.get("verification")
    if status != "verified" or ver is None:
        return problems
    if not isinstance(ver, dict):
        return ["verification — не объект"]
    if not str(ver.get("checked_at") or "").strip():
        problems.append("нет даты сверки")
    if not str(ver.get("edition") or "").strip():
        problems.append("не названа редакция")
    if not any(isinstance(src, dict) and str(src.get("url") or "").startswith("http")
               for src in ver.get("sources") or []):
        problems.append("нет источника с адресом")
    quoted = [item for item in ver.get("provisions") or []
              if isinstance(item, dict) and str(item.get("point") or "").strip()
              and len(str(item.get("quote") or "").strip()) >= 20]
    if not quoted:
        problems.append("нет пункта с дословной цитатой")
    return problems


def coverage(rows: list[dict[str, Any]]) -> dict[str, int]:
    """Чем закрыт контур: акты, сверка и поправки — числом, а не на глаз.

    «Подтверждено» и «требует сверки» — это разные ответы, и один без
    другого читается как полнота. Поправки считаются по цепочкам: сколько их
    объявлено и у скольких в библиотеке лежит текст или файл.
    """
    steps = [step for row in rows for step in chain_steps(row)]
    return {
        "acts": len(rows),
        "verified": sum(1 for row in rows
                        if str(row.get("status") or "").startswith(("verified", "current"))),
        "review": sum(1 for row in rows if str(row.get("status") or "") == "review_required"),
        "not_confirmed": sum(1 for row in rows
                             if str(row.get("status") or "") == "not_confirmed"),
        "chained": sum(1 for row in rows if chain_steps(row)),
        "steps": len(steps),
        "steps_in_library": sum(1 for step in steps if step_in_library(step)),
    }


def chain_counts(entry: dict[str, Any]) -> dict[str, int]:
    """Сколько поправок в ряду, сколько у нас в библиотеке и сколько не получено.

    Число молчания здесь такое же обязательное, как у сторожа: «29 поправок»
    без «8 не получено» читается как полная библиотека.
    """
    steps = chain_steps(entry)
    return {
        "all": len(steps),
        "in_library": sum(1 for s in steps if step_in_library(s)),
        "studied": sum(1 for s in steps if str(s.get("status") or "").startswith("разобран")),
        "missing": sum(1 for s in steps if str(s.get("status") or "") == "не получен"),
    }


def own_number(entry: dict[str, Any]) -> str:
    """Номер самого акта — первый «№ …» его заголовка."""
    match = re.search(r"№\s*([0-9][^\s,«»]*)", str(entry.get("title") or ""))
    return match.group(1).strip().lower().rstrip(".,;") if match else ""


def signal_is_accounted(signal: dict[str, Any], entry: dict[str, Any]) -> bool:
    """Названа ли в находке только та редакция, которую мы уже учли.

    Номер в цитате есть и он наш учтённый — новостью это быть перестало.
    Номера в цитате нет вовсе — решать нечем, и находка остаётся новостью:
    «не поняли» безопаснее выдавать за новость, чем за учтённое.
    """
    known = accounted_numbers(entry)
    if not known:
        return False
    numbers = {m.group(0).lower() for m in _ACT_NUMBER_RE.finditer(signal_text(signal))}
    # Собственный номер базового акта ничего не говорит о редакции: он стоит и
    # в поправке, и в самом акте. Берётся он из заголовка, а не из watch_terms:
    # там рядом лежат номера УЧТЁННЫХ поправок (мы сами их туда кладём, чтобы
    # проба узнавала страницу публикатора), и вычитание всего списка глушило бы
    # ровно те находки, ради которых список и заведён.
    own = own_number(entry)
    if own:
        numbers -= {own}
    return bool(numbers) and numbers.issubset(known)


def signal_text(signal: dict[str, Any]) -> str:
    """Что находка говорит об акте: изменяющий акт, найденный Платоном, или цитата.

    Платон дочитывает находку поиска до конкретного акта (`plato_specify`):
    номер, дата, что меняет. Его ответ точнее цитаты — заголовок «О внесении
    изменений в постановление...» номера изменяющего акта не называет.
    """
    act = str(signal.get("act") or "").strip()
    if act:
        what = str(signal.get("what") or "").strip()
        return f"{act}: {what}" if what else act
    return str(signal.get("quote") or "")


def signal_is_concrete(signal: dict[str, Any], entry: dict[str, Any]) -> bool:
    """Новость ли находка: назван ли изменяющий или отменяющий акт, которого нет в карточке.

    Владелец, 29.10.2026, о девяти «вышла новая редакция» над заголовками
    «О внесении изменений в постановление...» без номера: «странные
    предупреждения непонятно о чём; пусть Платон ищет конкретные данные по
    отмене или изменению». Находка без названного акта — повод Платону
    искать, а не новость для посетителя. Карточка, у которой правки адресные
    (`watch_amendments: false`, ПЗЗ), новостью считает только отмену.
    """
    if signal.get("kind") != "repealed" and entry.get("watch_amendments") is False:
        return False
    return bool(signal_new_numbers(signal, entry))


def source_signals(check: dict[str, Any], entry: dict[str, Any] | None = None,
                   ) -> list[dict[str, Any]]:
    """Находки открытых источников о судьбе акта. Отвечает ОДНО место.

    Читателей у находки стало трое — подпись карточки, сама карточка и
    счётчик сторожа, — и «где они лежат» должно быть объявлено один раз:
    перечисление в трёх местах расходится молча.
    """
    sources = check.get("sources") if isinstance(check, dict) else None
    if not isinstance(sources, dict):
        return []
    signals = [item for item in (sources.get("signals") or []) if isinstance(item, dict)]
    if entry is None:
        return signals
    return [item for item in signals
            if not signal_is_accounted(item, entry)
            and not signal_names_other_act(item, entry)
            and signal_is_concrete(item, entry)]


def vague_signals(check: dict[str, Any], entry: dict[str, Any]) -> list[dict[str, Any]]:
    """Находки без названного нового акта: видит только администратор.

    Посетителю они не новость (`signal_is_concrete`), но молча выброшенная
    находка неотличима от не найденной — администратор видит, что поиск
    принёс и что Платон по ней ответил.
    """
    shown = source_signals(check, entry)
    return [item for item in source_signals(check)
            if item not in shown and not signal_is_accounted(item, entry)
            and not signal_names_other_act(item, entry)]


_ISSUER_RE = re.compile(
    r"Правительства\s+((?:[А-ЯЁ][а-яё-]+)(?:\s+(?:области|края|республики|"
    r"автономного\s+округа|автономной\s+области))?)")


def signal_names_other_act(signal: dict[str, Any], entry: dict[str, Any]) -> bool:
    """Находка говорит о ЧУЖОМ акте с тем же номером — её не показываем нигде.

    На карточке 945-ПП Москвы висело «О внесении изменений в отдельные
    постановления Правительства Магаданской области (№ 402-пп, № 945-пп)» —
    сохранённая находка поиска от 24.10.2026, сделанная до того, как номер
    стал якорем только вместе с датой акта. Сохранённое состояние живёт до
    следующего поиска, поэтому тот же отбор применяется и при показе: чужой
    орган власти в цитате (Правительство другого региона) или номер акта рядом
    с чужой датой — это другой акт. Ответ один для карточки, подписи, счётчика
    сторожа и сообщения: все они читают `source_signals`.
    """
    quote = str(signal.get("quote") or "")
    if quote_names_other_act(quote, entry):
        return True
    title = str(entry.get("title") or "")
    own = _ISSUER_RE.search(title)
    if not own:
        return False
    named = [m.group(1).lower() for m in _ISSUER_RE.finditer(quote)]
    return bool(named) and own.group(1).lower() not in named


def _reader_label(entry: dict[str, Any], check: dict[str, Any]) -> tuple[str, str]:
    """Новость от источника — или учтённая редакция. Наша очередь молчит.

    Находка открытых источников сильнее отпечатка ссылки: «страницу
    переписали» — это про страницу, а «акт утратил силу» — про сам акт.
    Прежде ключи `repealed` и `amended` в этой карте были МЁРТВЫМИ: сюда
    приходил результат пробы, а она таких значений не возвращает вовсе, и
    находки поиска не показывались нигде, кроме очереди боту. Ровно это и
    значило «проверки не выкидывают изменения».
    """
    signals = source_signals(check, entry)
    if signals:
        worst = "repealed" if any(s.get("kind") == "repealed" for s in signals) else "amended"
        return _READER_SOURCE_NEWS[worst]
    check_result = str(check.get("result") or "") if isinstance(check, dict) else ""
    if check_result in _READER_SOURCE_NEWS:
        return _READER_SOURCE_NEWS[check_result]
    stamp = _fmt_date(entry.get("current_as_of"))
    return (f"Учтено на {stamp}" if stamp and stamp != "—" else "Учтено", "ok")


def _decode(body: bytes, content_type: str) -> tuple[str, str]:
    """Текст читается той кодировкой, которую объявил сервер.

    Страницы правовых порталов приходят в windows-1251, а разбор читал их как
    utf-8 с `errors="ignore"`: кириллица при этом пропадает целиком, и ни одно
    русское слово документа не находится НИКОГДА. На проде 09.09.2026 это дало
    «своих слов не найдено» у источников, где они есть, а следом — ложное
    «содержимое изменилось». Чем прочитано — часть ответа, поэтому имя
    кодировки уезжает в запись проверки.
    """
    declared = ""
    match = re.search(r"charset=\s*\"?([\w\-]+)", content_type or "")
    if match:
        declared = match.group(1).strip().lower()
    for name in (declared, "utf-8", "cp1251"):
        if not name:
            continue
        try:
            return body.decode(name), name
        except (UnicodeDecodeError, LookupError):
            continue
    # Ни одна кодировка не подошла целиком — читаем как есть и говорим об этом:
    # молча испорченный текст неотличим от текста, где слов и правда нет.
    return body.decode("utf-8", errors="ignore"), "utf-8 с потерями"


# --- опознание документа по его собственному имени ---------------------------
#
# Набор обрывков (`watch_terms`) опознаёт документ ровно до первого падежа:
# реестр называет акт «Об утверждении НОРМАТИВОВ градостроительного
# проектирования Московской области», а сам акт и все, кто о нём пишет, —
# «нормативЫ». Точное совпадение строки не находит такое имя НИКОГДА, и на
# проде 19.09.2026 это дало пять источников из пятнадцати с «контрольные
# маркеры документа не найдены» на страницах, где имя акта стоит первой
# строкой. То же в обратную сторону: поправку к акту ищут по его номеру, а
# акт, изложивший абзац в новой редакции, номера базового акта в заголовке не
# называет — он называет ИМЯ («О внесении изменений в нормативы
# градостроительного проектирования Московской области», 1080-ПП от
# 01.09.2026, и мы его не увидели).
#
# Отсюда сравнение по корням. Стемминг здесь грубый и намеренно свой: снимаем
# окончание, а не разбираем морфологию — библиотеки в образе нет, а вопрос
# стоит ровно один: «это то же слово в другом падеже?».
_NAME_ENDINGS = (
    "ого", "его", "ому", "ему", "ыми", "ими", "ами", "иями", "ями",
    "ях", "ах", "ям", "ам", "ов", "ев", "ей", "ой", "ый", "ий", "ая", "яя",
    "ое", "ее", "ые", "ие", "ую", "юю", "ом", "ем", "ья", "ью", "ия", "ии",
    "а", "я", "ы", "и", "о", "е", "у", "ю", "ь", "й",
)
# Служебные слова в имени не опознают ничего: «о», «в», «и» стоят в любом
# тексте, и пускать их в сравнение значит считать совпадением предлог.
_NAME_STOP = {
    "о", "об", "обо", "и", "в", "во", "на", "по", "для", "при", "с", "со",
    "из", "к", "не", "или", "от", "до", "за", "том", "числе", "иных", "иные",
    "а", "также", "город", "города", "городе", "прочие",
}
# Сколько имени должно стоять ПОДРЯД. Два разных вопроса — два порога, и это не
# вкус: 945-ПП Москвы зовётся «Об утверждении нормативов градостроительного
# проектирования города Москвы в области транспорта…», и с 713/30 области у него
# совпадают пять слов из шести как МНОЖЕСТВО. Подряд — четыре, потому что на
# пятом стоит «Москвы» против «Московской». Поэтому находка о судьбе акта
# требует непрерывного отрезка почти во всё имя, а опознание страницы, которую
# мы сами и указали, — меньшего.
NAME_SIGNAL_RUN_SHARE = 0.8
NAME_RECOGNISE_RUN_SHARE = 0.6
_WORD_RE = re.compile(r"[а-яёa-z0-9][а-яёa-z0-9./\-]*", re.I)


def _stem(word: str) -> str:
    """Слово без окончания. Короткое слово не трогаем: там снимать нечего."""
    low = word.lower().replace("ё", "е")
    if any(ch.isdigit() for ch in low) or len(low) < 5:
        return low
    for ending in _NAME_ENDINGS:
        if low.endswith(ending) and len(low) - len(ending) >= 4:
            return low[: -len(ending)]
    return low


def _stems(text: str) -> list[str]:
    """Значимые корни текста по порядку.

    Отсев служебных слов обязан быть ОДИН на имя и на текст: сняв «города» из
    имени и оставив его в тексте, мы разрываем отрезок ровно там, где он
    совпадает, и собственное имя акта не находится в собственном заголовке.
    """
    out: list[str] = []
    for word in _WORD_RE.findall(str(text or "")):
        low = word.lower().replace("ё", "е")
        if low in _NAME_STOP or len(low) < 4:
            continue
        out.append(_stem(low))
    return out


def act_name(entry: dict[str, Any]) -> str:
    """Собственное имя акта — то, что в заголовке стоит в кавычках.

    Берётся из реестра, а не заводится полем: имя у акта уже есть, и второй
    его экземпляр разошёлся бы с первым молча.
    """
    match = re.search(r"«([^»]+)»", str(entry.get("title") or ""))
    return match.group(1).strip() if match else ""


def name_stems(entry: dict[str, Any]) -> list[str]:
    """Значимые слова имени по порядку — порядок здесь и есть улика."""
    return _stems(act_name(entry))


def name_run(text: str, words: list[str]) -> int:
    """Длина самого длинного отрезка имени, стоящего в тексте ПОДРЯД.

    Считаем по строке корней: окно имени либо стоит в тексте, либо нет, и
    поиск подстроки отвечает на это быстрее, чем обход словами.
    """
    if not words:
        return 0
    haystack = " " + " ".join(_stems(text)) + " "
    for size in range(len(words), 0, -1):
        for start in range(0, len(words) - size + 1):
            needle = " " + " ".join(words[start:start + size]) + " "
            if needle in haystack:
                return size
    return 0


def name_recognised(text: str, entry: dict[str, Any], share: float) -> bool:
    """Назван ли в тексте сам акт. Имени нет в реестре — ответа нет, а не «да»."""
    words = name_stems(entry)
    if not words:
        return False
    need = max(1, int(len(words) * share + 0.999))
    return name_run(text, words) >= need


# --- какой адрес сверяет отпечаток -------------------------------------------
#
# У большинства карточек `source_url` — публикация ПОПРАВКИ на pravo.gov.ru.
# Страница публикации заморожена днём выхода и не изменится никогда, поэтому
# отпечаток с неё новую редакцию увидеть не может по построению: 713/30 молчал
# и о 774-ПП, и о 1080-ПП (ревизия 16.10.2026, §8). Меняется с редакцией текст
# консолидированный, и когда его адрес назван (`consolidated_url`), отпечаток
# снимается с него. Ответ на «что сверяет отпечаток» живёт здесь ОДИН раз:
# проба, диагностика и страница его читают, а не выбирают поле каждая сама.
WATCH_FIELD_CONSOLIDATED = "consolidated_url"
WATCH_FIELD_SOURCE = "source_url"


def watch_target(entry: dict[str, Any]) -> dict[str, str]:
    """Адрес, с которого сторож снимает отпечаток, и откуда он взят.

    `field` — имя поля карточки, `label` — подпись для читателя. Пустой `url`
    значит, что сверять нечего; причину называет проба, а не этот выбор.
    """
    consolidated = str(entry.get(WATCH_FIELD_CONSOLIDATED) or "").strip()
    if consolidated:
        return {"url": consolidated, "field": WATCH_FIELD_CONSOLIDATED,
                "label": str(entry.get("consolidated_label")
                             or "Действующая редакция").strip()}
    return {"url": str(entry.get(WATCH_FIELD_SOURCE) or "").strip(),
            "field": WATCH_FIELD_SOURCE,
            "label": str(entry.get("source_label") or "Источник").strip()}


def watch_url(entry: dict[str, Any]) -> str:
    """Адрес отпечатка — строкой; читатели не выбирают поле сами."""
    return watch_target(entry)["url"]


def _probe(entry: dict[str, Any], previous: dict[str, Any]) -> dict[str, Any]:
    target = watch_target(entry)
    url = target["url"]
    checked_at = _now_iso()
    if not url:
        # «Адрес забыт» и «адреса нет вовсе» — разные ответы, и второй
        # называется причиной: у выдержки без реквизитов утверждающего акта
        # ссылки не существует по построению, и «источник не задан» валило бы
        # этот пробел на нас. Молча одинаковые, они сливаются в наш недосмотр.
        absent = str(entry.get("source_absent") or "").strip()
        return {"checked_at": checked_at, "result": "no_source",
                "message": absent or "Источник не задан"}

    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": "DevelopAid-Normatives/1.1 (+https://developaid.ru/normatives)",
            "Accept": "text/html,application/pdf,application/json;q=0.9,*/*;q=0.8",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=20) as response:
            body = response.read(2_500_000)
            http_status = int(getattr(response, "status", 200) or 200)
            content_type = str(response.headers.get("Content-Type") or "").lower()
            last_modified = str(response.headers.get("Last-Modified") or "").strip()
    except urllib.error.HTTPError as exc:
        return {
            "checked_at": checked_at,
            "result": "unreachable",
            "http_status": int(exc.code),
            "message": f"Источник ответил HTTP {exc.code}",
        }
    except Exception as exc:
        return {
            "checked_at": checked_at,
            "result": "unreachable",
            "message": f"Источник недоступен: {type(exc).__name__}",
        }

    digest, kind = _fingerprint(body, content_type)
    old_digest = str(previous.get("sha256") or "")
    # Снимок без вида отпечатка сделан по сырым байтам.
    old_kind = str(previous.get("fingerprint_kind") or FINGERPRINT_KIND_RAW)
    new_kind = bool(old_digest and old_kind != kind)
    # Отпечаток — свойство АДРЕСА. Сменили адрес в реестре (редакция 2118-ПП
    # вместо PDF 2025 года) — прежний отпечаток другого документа, и «содержимое
    # изменилось» было бы утверждением о смене редакции, которой не было.
    # Снимок без адреса (до этой правки) сравнивается по-прежнему: пропустить
    # настоящую смену хуже одного лишнего оповещения.
    old_url = str(previous.get("source_url") or "")
    new_source = bool(old_url and old_url != url)
    changed = bool(old_digest and old_digest != digest and not new_source
                   and not new_kind)
    terms = [str(x).strip() for x in entry.get("watch_terms", []) if str(x).strip()]
    found: list[str] = []
    missing: list[str] = []
    is_text = any(kind in content_type for kind in ("text/", "json", "xml"))
    charset = ""
    named = False
    words = name_stems(entry)
    if is_text and (terms or words):
        decoded, charset = _decode(body, content_type)
        low = decoded.lower()
        for term in terms:
            (found if term.lower() in low else missing).append(term)
        # Документ опознаёт и собственное имя — оно на странице стоит в том
        # падеже, который ей нужен, а обрывок реестра в своём. Порог здесь
        # мягче, чем у находки о судьбе акта, и это безопасно: страницу мы
        # указали сами, чужой сюда не приходит.
        named = name_recognised(decoded, entry, NAME_RECOGNISE_RUN_SHARE)

    # Порядок ответов здесь и есть утверждение. «Содержимое изменилось» — это
    # заявление О ДОКУМЕНТЕ, и делать его, не найдя в теле ни одного его
    # собственного слова, нельзя: чаще это значит, что скачана не та страница —
    # обёртка, редирект или заглушка. Пока документ не опознан, честный ответ
    # «нужна ревизия», а не «сменилась редакция». Прежде проверка маркеров
    # стояла в `elif` ПОСЛЕ `changed` и до неё не доходило вовсе: на проде
    # 09.09.2026 шесть источников из семи объявили смену редакции, не найдя у
    # себя ни одного своего слова. Хуже того, переход объявляется один раз
    # (`_changes_between`), и застрявший в ложном «изменилось» источник
    # настоящую смену редакции уже не объявит никогда.
    unrecognised = bool(is_text and (terms or words) and not found and not named)
    if unrecognised:
        result = "review_required"
        message = ("Источник доступен, но ни контрольные маркеры, ни имя документа "
                   "в теле не найдены"
                   + (" — содержимое изменилось, и это похоже не на новую редакцию, "
                      "а на другую страницу" if changed else ""))
    elif changed:
        result = "changed"
        message = "Содержимое источника изменилось — нужна ревизия редакции"
    else:
        result = "ok"
        message = ("Источник сменён в реестре; зафиксирован отпечаток нового источника"
                   if new_source
                   else "Отпечаток теперь считается по тексту документа; зафиксирован заново"
                   if new_kind
                   else "Источник доступен; содержимое не изменилось с предыдущей проверкой"
                   if old_digest
                   else "Источник доступен; зафиксирован контрольный отпечаток")

    return {
        "checked_at": checked_at,
        "result": result,
        "http_status": http_status,
        "parameters": (normative_parameters.extract(entry.get("id"), _visible_text(decoded), entry)
                       if result == "ok" and is_text and (terms or words) else {}),
        "content_type": content_type,
        "charset": charset,
        "last_modified": last_modified,
        "sha256": digest,
        "fingerprint_kind": kind,
        # Адрес, с которого снят отпечаток, и поле карточки, откуда он взят:
        # без второго «проверено» не говорит, публикацию поправки сверили или
        # действующий текст.
        "source_url": url,
        "watch_field": target["field"],
        "changed": changed,
        "found_terms": found,
        "missing_terms": missing,
        # Чем опознан документ: своими обрывками или собственным именем. Без
        # этого «маркеры не найдены, но страница опознана» неотличимо от
        # «опознали по обрывку».
        "found_name": named,
        "message": message,
    }


# Отпечаток считается по ТЕКСТУ ДОКУМЕНТА, а не по байтам страницы. Страница
# Гаранта несёт сегодняшнюю дату («<time> 6 октября 2026</time>») и ленту
# новостей с часами публикации: байты меняются каждый день, и сторож объявлял
# «содержимое изменилось — нужна ревизия редакции» у акта, текст которого не
# менялся (1874-ПП на источнике 2072-ПП, 06.10.2026). Вид отпечатка хранится
# в снимке: смена способа — не смена редакции.
FINGERPRINT_KIND_RAW = "raw"
FINGERPRINT_KIND_TEXT = "text-v1"
FINGERPRINT_KIND_GARANT = "garant-doc-v1"
_GARANT_DOC_START = 'id="block_'
_GARANT_DOC_END = "Откройте актуальную версию документа"


def _visible_text(markup: str) -> str:
    markup = re.sub(r"(?is)<(script|style|noscript|time)\b.*?</\1\s*>", " ", markup)
    markup = re.sub(r"(?s)<!--.*?-->", " ", markup)
    text = html.unescape(re.sub(r"<[^>]+>", " ", markup))
    return " ".join(text.split())


def _fingerprint(body: bytes, content_type: str) -> tuple[str, str]:
    """Отпечаток содержимого: (sha256, вид отпечатка)."""
    if "html" not in (content_type or ""):
        return hashlib.sha256(body).hexdigest(), FINGERPRINT_KIND_RAW
    decoded, _charset = _decode(body, content_type)
    start = decoded.find(_GARANT_DOC_START)
    if start >= 0:
        end = decoded.find(_GARANT_DOC_END, start)
        doc = _visible_text(decoded[decoded.rfind("<", 0, start):end if end > 0 else None])
        if doc:
            return (hashlib.sha256(doc.encode("utf-8")).hexdigest(),
                    FINGERPRINT_KIND_GARANT)
    return (hashlib.sha256(_visible_text(decoded).encode("utf-8")).hexdigest(),
            FINGERPRINT_KIND_TEXT)


def _merged_registry() -> list[dict[str, Any]]:
    checks = _load_state().get("checks")
    checks = checks if isinstance(checks, dict) else {}
    rows: list[dict[str, Any]] = []
    for item in _load_registry():
        row = dict(item)
        row["check"] = checks.get(str(item.get("id") or ""), {})
        rows.append(row)
    return rows


_ANNOUNCE_PATH = Path(
    os.getenv("NORMATIVES_ANNOUNCE_FILE", "").strip()
    or (_ROOT / "data" / "normatives" / "announcements.jsonl")
)
_ANNOUNCE_LOCK = threading.Lock()

# Результаты, о которых стоит будить человека. «Источник не задан» сюда не
# входит: это наш пробел, он и так виден в справочнике, а сообщение о нём
# приходило бы после каждой проверки и перестало бы читаться.
_ANNOUNCE_RESULTS = {"changed", "review_required", "unreachable"}


def _announcement_parts(records):
    """Заморозить состав и границы частей до первой попытки доставки."""
    groups = {"urgent": [], "weekly": [], "ordinary": []}
    for row in records:
        kind = ("weekly" if row.get("id") == "parameter-week" else
                "urgent" if row.get("result") == "parameter" else "ordinary")
        groups[kind].append(row)
    for kind, batch in groups.items():
        if not batch:
            continue
        text = announcement_text(batch)
        if len(text.encode("utf-16-le")) <= 8000:
            yield kind, text
            continue
        # Сначала убрать только разметку самого форматтера. Не рвать HTML-сущности.
        plain = html.unescape(re.sub(r"<[^>]+>", "", text))
        for offset in range(0, len(plain), 2000):
            yield kind, html.escape(plain[offset:offset + 2000])


def _atomic_text(path, text):
    import tempfile
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as tmp:
        try:
            tmp.write(text)
            tmp.flush()
            os.fsync(tmp.fileno())
            os.replace(tmp.name, path)
        finally:
            Path(tmp.name).unlink(missing_ok=True)
    directory = os.open(path.parent, os.O_RDONLY)
    try:
        os.fsync(directory)
    finally:
        os.close(directory)


def _queue_sidecar(suffix):
    return _ANNOUNCE_PATH.with_suffix(_ANNOUNCE_PATH.suffix + suffix)


def _recover_if_needed():
    if _queue_sidecar(".txn").exists() or _queue_sidecar(".taken").exists():
        _update_queue(None)


def _finish_commit(journal, taken):
    # Пока журнал существует, никакая выдача пакетов не может обогнать восстановление.
    pending = json.loads(journal.read_text(encoding="utf-8"))
    _atomic_text(_ANNOUNCE_PATH, pending["queue"])
    if pending["state"] is not None:
        _save_state(pending["state"])
    if pending["legacy"]:
        taken.unlink(missing_ok=True)
    journal.unlink()


def _update_queue(operation, *, state=None):
    """Воркеры на одном POSIX-диске. Журнал содержит полный результат, повтор идемпотентен."""
    import fcntl
    path = _ANNOUNCE_PATH
    path.parent.mkdir(parents=True, exist_ok=True)
    journal, taken = _queue_sidecar(".txn"), _queue_sidecar(".taken")
    with _ANNOUNCE_LOCK, _queue_sidecar(".lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        if journal.exists():
            _finish_commit(journal, taken)
        legacy = taken.exists()
        if not legacy and operation is None:
            return
        rows = []
        for source in (taken, path):
            if source.exists():
                rows.extend(json.loads(line) for line in source.read_text(encoding="utf-8").splitlines()
                            if line.strip())
        result = operation(rows) if operation else None
        content = "".join(json.dumps(row, ensure_ascii=False) + "\n" for row in rows)
        if state is None and not legacy:
            _atomic_text(path, content)
        else:
            _atomic_text(journal, json.dumps(dict(queue=content, state=state, legacy=legacy), ensure_ascii=False))
            _finish_commit(journal, taken)
        return result


def _queue_announcements(changes: list[dict[str, Any]]) -> None:
    if changes:
        _update_queue(lambda rows: rows.extend(changes))


def take_announcements() -> list[dict[str, Any]]:
    """Снимок без изъятия. Удалять можно только подтверждённые части."""
    _recover_if_needed()
    if not _ANNOUNCE_PATH.exists():
        return []
    return [json.loads(line) for line in _ANNOUNCE_PATH.read_text(encoding="utf-8").splitlines()
            if line.strip()]


def queued_count() -> int:
    return len(take_announcements())


def announcement_delivery(command):
    """Срок захвата защищает от второго воркера и допускает повтор после аварии."""
    import uuid
    def apply(rows):
        action = command["action"]
        if action == "claim":
            targets = sorted(set(command["targets"]))
            fresh = [r for r in rows if "_packet" not in r]
            if fresh and targets:
                rows[:] = [r for r in rows if "_packet" in r]
                for kind, text in _announcement_parts(fresh):
                    for chat in targets:
                        rows.append(dict(_packet=uuid.uuid4().hex, chat=chat, kind=kind, text=text))
            now = time.time()
            picked = []
            for row in rows:
                if row.get("chat") in targets and row.get("until", 0) <= now:
                    row.update(lease=uuid.uuid4().hex, until=now + 300)
                    picked.append(row)
                    if len(picked) == 8:
                        break
            return dict(packets=picked, pending=len(rows))
        if action not in ("ack", "release"):
            raise ValueError("unknown queue command")
        for row in rows:
            if (row.get("_packet") == command["packet"] and row.get("lease") == command["lease"]
                    and row.get("chat") == command["chat"]):
                if action == "ack":
                    if type(command.get("message_id")) is not int or command["message_id"] <= 0:
                        raise ValueError("missing Telegram receipt")
                    rows.remove(row)
                else:
                    row.pop("until")
                    row.pop("lease")
                    rows.append(rows.pop(rows.index(row)))
                return dict(saved=True, pending=len(rows))
        return dict(saved=False, pending=len(rows))
    return _update_queue(apply)


def watch_state() -> dict[str, Any]:
    """Состояние сторожа нормативной базы — числом, а не молчанием.

    Снаружи «в базе ничего не менялось», «сторож выключен», «проверка ни разу
    не заходила» и «очередь копится, а забрать её некому» — одно и то же
    молчание. Ровно этим вопросом уже отвечал `/auctions/krt/watch`; здесь та
    же половина ответа, только про нормативы. Пара к нему — `/normatives/delivery`
    на хосте с ботом: очередь копится тут, а забирают её там.
    """
    state = _load_state()
    checks = state.get("checks")
    checks = checks if isinstance(checks, dict) else {}
    entries = {str(row.get("id") or ""): row for row in _load_registry()}
    results: dict[str, int] = {}
    signals = 0
    asked = 0
    search_queries = 0
    for item_id, item in checks.items():
        if isinstance(item, dict):
            key = str(item.get("result") or "unknown")
            results[key] = results.get(key, 0) + 1
            sources = item.get("sources")
            if isinstance(sources, dict):
                if sources.get("asked"):
                    asked += 1
                # Сколько запросов ушло, а не только скольких актов спросили:
                # один запрос на акт поправок не находил, и снаружи это
                # читалось как «поправок нет».
                search_queries += sum(
                    1 for q in (sources.get("queries") or [])
                    if isinstance(q, dict) and q.get("asked"))
                # Считаем то же, что показывает карточка: учтённая редакция в
                # счётчике находок — это находка, которой на экране нет.
                if source_signals(item, entries.get(str(item_id) or "")):
                    signals += 1
    hours = max(1.0, float(os.getenv("NORMATIVES_WATCH_HOURS", "24") or 24))
    search_hours = max(hours, float(os.getenv("NORMATIVES_SEARCH_HOURS", "24") or 24))
    return {
        "enabled": os.getenv("NORMATIVES_WATCH", "1").strip() not in {"0", "false", "no"},
        "entries": len(_load_registry()),
        "parameters": state.get("parameters", {}),
        "checked": len(checks),
        "results": results,
        "last_run_at": state.get("last_run_at") or "",
        "last_attempt_at": state.get("last_attempt_at") or "",
        "last_search_at": state.get("last_search_at") or "",
        "last_error": state.get("last_error") or "",
        "link_period_hours": hours,
        "search_period_hours": search_hours,
        "link_check_due": _watch_due(hours),
        "search_due": _watch_due(search_hours, key="last_search_at"),
        # Платный поиск отвечает на «отменён ли акт»: без ключа он не идёт
        # вовсе, и тогда отмена до нас не доедет никаким путём.
        "search_available": _search_client() is not None,
        # Сколько актов спрошено у открытых источников и у скольких есть
        # находка о судьбе акта. Ноль находок при нуле спрошенных и ноль
        # находок при пятнадцати спрошенных — разные ответы, а снаружи оба
        # выглядели молчанием.
        "searched": asked,
        "search_queries": search_queries,
        "signals": signals,
        "queued": queued_count(),
        # Какой адрес сверяет отпечаток у каждого акта и из какого поля он
        # взят: публикация поправки не меняется никогда, и без этого списка
        # «отпечаток не изменился» неотличимо от «сверяли замороженную страницу».
        "watched": [
            {"id": entry_id, **watch_target(entry)}
            for entry_id, entry in entries.items()
        ],
    }


def signal_new_numbers(signal: dict[str, Any], entry: dict[str, Any]) -> set[str]:
    """Номера поправок в находке, которых в карточке нет.

    Пусто — либо находка называет только учтённые редакции, либо не называет
    никакой: в обоих случаях сказать «вышла новая редакция» нечем.
    """
    found = [m.group(0) for m in _ACT_NUMBER_RE.finditer(str(signal.get("message")
                                                            or signal_text(signal)))]
    skip = accounted_numbers(entry) | ({own_number(entry)} - {""})
    # Номер, который Платон вынес отдельным полем, бывает и без суффикса
    # («№ 880» приказа МЧС): шаблон номера его не ловит, а новостью он быть обязан.
    act_number = str(signal.get("act_number") or "").strip().lstrip("№N ").strip()
    if (act_number and act_number.lower() not in skip and act_number not in found
            and not re.search(r"№\s*" + re.escape(act_number) + r"(?![0-9A-Za-zА-Яа-яЁё/-])",
                              _accounted_text(entry), re.I)):
        found.append(act_number)
    # Номер печатается так, как его написал источник: «ПП», а не «пп».
    return {number for number in found if number.lower() not in skip}


_DATE_RE = (r"(\d{1,2}\.\d{2}\.\d{4}|\d{1,2}\s+(?:%s)\s+\d{4})"
            % "|".join(_MONTHS_GENITIVE))


def quote_names_other_act(quote: str, entry: dict[str, Any]) -> bool:
    """Номер акта в цитате стоит рядом с ЧУЖОЙ датой — это другой акт.

    «Федеральный закон от 30.04.2021 N 127-ФЗ» — не закон о банкротстве от
    26.10.2002, а «постановление … от 09.09.2025 № 1160-ПП» — не парки Москвы
    2008 года. Находку, которая уже лежит в очереди, проверяем тем же, чем
    поиск: номер без своей даты акт не называет.
    """
    own = own_number(entry)
    dates = act_date_forms(entry)
    if not own or not dates:
        return False
    low = re.sub(r"\s+", " ", str(quote or "").lower())
    num = re.escape(own)
    pattern = (r"от\s+%s(?:\s+(?:г\.|года))?\s*(?:№|n)?\s*%s|%s\s+от\s+%s"
               % (_DATE_RE, num, num, _DATE_RE))
    for match in re.finditer(pattern, low):
        found = next(group for group in match.groups() if group)
        if not any(found == date for date in dates):
            return True
    return False


def _names_only_with_foreign_date(quote: str, entry: dict[str, Any]) -> bool:
    """Номер акта в цитате есть, своей даты нет, а чужая есть.

    «N 593-ПП "О внесении изменений в правовые акты … от 18 июля 2012 г."» —
    у московского 593-ПП дата 10.09.2013, и 2012 год говорит о другом акте.
    Применяется только к находке без номера новой поправки: там, где
    поправка названа, чужая дата — её собственная.
    """
    dates = act_date_forms(entry)
    own = own_number(entry)
    low = re.sub(r"\s+", " ", str(quote or "").lower())
    if not dates or not own or own not in low or any(d in low for d in dates):
        return False
    return bool(re.search(_DATE_RE, low))


def _usage_words(entry: dict[str, Any]) -> str:
    """Какой расчёт задевает акт — из `engine_usage`, а не пересказом."""
    rows = [row for row in entry.get("engine_usage") or [] if isinstance(row, dict)]
    used = [row for row in rows
            if not str(row.get("usage") or "").startswith("в действующем расчёте не участвует")]
    if not used:
        return "в расчёте не участвует — числа DevelopAid не меняются"
    parts = []
    for row in used[:2]:
        usage = str(row.get("usage") or "").strip()
        # «_PARKING_2118_SQM_PER_PERSON — 33 м² …»: имя константы владельцу
        # ничего не говорит, говорит то, что после тире.
        head, sep, rest = usage.partition(" — ")
        if sep and re.fullmatch(r"[\w.\[\]«»() ,/-]+", head) and re.search(r"[A-Za-z_]", head):
            usage = rest.strip()
        parts.append(usage if len(usage) <= 140 else usage[:140].rsplit(" ", 1)[0] + "…")
    return "; ".join(parts)


def announcement_text(records: list[dict[str, Any]],
                      entries: dict[str, dict[str, Any]] | None = None) -> str:
    """Сообщение сторожа владельцу: по пункту на акт и ответ на четыре вопроса.

    Владелец, 25.10.2026, о прежнем сообщении — «сырое»: ложные тревоги по
    чужим актам с тем же номером, каждый акт дважды, «пишут о новой
    редакции» без номера поправки, ни слова о том, что это меняет в расчёте,
    и сбой источника вперемешку с изменениями. Теперь у каждого пункта есть
    что изменилось (акт и поправка), какой расчёт задет (`engine_usage`), что
    делать и кто решает. Нет изменений по существу — одна строка.
    """
    parameters = [html.escape(item["message"]) for item in records if item.get("result") == "parameter"]
    if parameters:
        other = [item for item in records if item.get("result") != "parameter"]
        if other:
            parameters.append(announcement_text(other, entries))
        return "\n\n".join(parameters)
    if entries is None:
        entries = {str(row.get("id") or ""): row for row in _load_registry()}
    # Очередь копит находки нескольких заходов: пункт об акте — ровно один,
    # последний.
    latest: dict[str, dict[str, Any]] = {}
    for item in records:
        key = str(item.get("id") or item.get("short_name") or "")
        latest.pop(key, None)
        latest[key] = item
    runs = len({str(item.get("checked_at") or "")[:16] for item in records
                if item.get("checked_at")}) or 1

    news: list[str] = []
    unnumbered: list[str] = []
    failed: list[str] = []
    pages: list[str] = []
    for key, item in latest.items():
        entry = entries.get(key) or {}
        name = str(item.get("short_name") or entry.get("short_name") or key)
        result = str(item.get("result") or "")
        message = re.sub(r"\s+", " ", str(item.get("message") or "")).strip()
        if result == "unreachable":
            failed.append(f"{name} ({message[:60] or 'не ответил'})")
            continue
        if result in ("changed", "review_required"):
            pages.append(name)
            continue
        if result not in ("amended", "repealed"):
            continue
        if entry and quote_names_other_act(message, entry):
            continue
        fresh = sorted(signal_new_numbers(item, entry)) if entry else []
        if result == "amended" and not fresh:
            if entry and _names_only_with_foreign_date(message, entry):
                continue
            if not entry or not signal_is_accounted({"quote": message}, entry):
                unnumbered.append(name)
            continue
        if result == "repealed":
            what = "в источниках пишут, что акт утратил силу"
            todo = ("сверить по тексту и решить, на что заменить основание "
                    "расчёта")
        else:
            what = "в источниках названа поправка, которой в реестре нет: " + ", ".join(fresh)
            todo = ("сверить поправку по тексту акта; если она меняет число "
                    "из расчёта — поменять число")
        uses = _usage_words(entry) if entry else "акта нет в реестре"
        if uses.startswith("в расчёте не участвует"):
            todo = "обновить карточку реестра; расчёт не трогать"
            who = "сессия нормативов, без владельца"
        else:
            who = "сверяет сессия нормативов, число меняет только владелец"
        quote = message[:200] + ("…" if len(message) > 200 else "")
        news.append(
            f"• <b>{html.escape(name)}</b>\n"
            f"  Что изменилось: {html.escape(what)}. Цитата: «{html.escape(quote)}»\n"
            f"  Что задевает в расчёте: {html.escape(uses)}\n"
            f"  Что делать: {html.escape(todo)}\n"
            f"  Кто решает: {html.escape(who)}")

    tail: list[str] = []
    if pages:
        tail.append("Изменилась страница источника, номера поправки нет: "
                    + ", ".join(pages) + ". Сверить, когда дойдут руки; сама по "
                    "себе это не новая редакция.")
    if unnumbered:
        tail.append("Пишут об изменениях, но не называют поправку: "
                    + ", ".join(unnumbered) + ". Новая ли это редакция, по "
                    "находке не понять — сверить по тексту акта.")
    if failed:
        tail.append("Источник не ответил (это сбой проверки, а не изменение): "
                    + ", ".join(failed) + ".")
    tens, ones = runs % 100, runs % 10
    times = "раза" if ones in (2, 3, 4) and tens not in (12, 13, 14) else "раз"
    runs_words = f"Сторож заходил {runs} {times}"
    if not news:
        head = f"<b>Нормативная база:</b> {runs_words}, изменений по существу нет."
        return "\n".join([head] + [html.escape(x) for x in tail])
    lines = [f"<b>Нормативная база: изменения ({len(news)})</b>", ""]
    lines += news
    if tail:
        lines.append("")
        lines += [html.escape(x) for x in tail]
    lines += ["", f"{runs_words}. Цитаты и ссылки — на странице /normatives"]
    return "\n".join(lines)


def _changes_between(before: dict[str, Any], after: dict[str, Any],
                     entries: dict[str, dict[str, Any]]) -> list[dict[str, Any]]:
    """Что изменилось с прошлой проверки — построчно и с причиной.

    Сообщается ПЕРЕХОД, а не состояние: источник, который лежит третью неделю,
    новостью не является, и повторять о нём каждую проверку значит приучить
    не читать эти сообщения вовсе.
    """
    changes: list[dict[str, Any]] = []
    for entry_id, check in after.items():
        entry = entries.get(entry_id) or {}
        # Находка открытых источников — новость сама по себе, даже когда ссылка
        # жива и не переписана: акт отменяют, не трогая наш PDF.
        signals = source_signals(check or {}, entry)
        was_signals = source_signals(before.get(entry_id) or {}, entry)
        def signal_key(item: dict[str, Any]) -> tuple[str, str, str]:
            # Находка — это документ и что с ним сделано. У документа с адресом
            # цитата в ключ не входит: иначе смена выбора цитаты (заголовок
            # вместо фразы описания) повторно объявит уже известный акт.
            url = str(item.get("url") or "").strip().lower()
            quote = "" if url else re.sub(r"\s+", " ", str(item.get("quote") or "").strip().lower())
            return (str(item.get("kind") or ""), url, quote)
        was_keys = {signal_key(item) for item in was_signals}
        new_signals = [item for item in signals if signal_key(item) not in was_keys]
        if new_signals:
            first = new_signals[0]
            changes.append({
                "id": entry_id,
                "scope": str(entry.get("scope") or ""),
                "short_name": str(entry.get("short_name") or entry.get("title") or entry_id),
                "result": "repealed" if first["kind"] == "repealed" else "amended",
                "was": "",
                "message": signal_text(first),
                "source_url": first.get("url") or watch_url(entry),
                "checked_at": str((check or {}).get("checked_at") or ""),
            })
        result = str((check or {}).get("result") or "")
        if result not in _ANNOUNCE_RESULTS:
            continue
        was = str(((before.get(entry_id) or {}) or {}).get("result") or "")
        if was == result:
            continue
        entry = entries.get(entry_id) or {}
        changes.append({
            "id": entry_id,
            "scope": str(entry.get("scope") or ""),
            "short_name": str(entry.get("short_name") or entry.get("title") or entry_id),
            "result": result,
            "was": was,
            "message": str((check or {}).get("message") or ""),
            "source_url": watch_url(entry),
            "checked_at": str((check or {}).get("checked_at") or ""),
        })
    return changes


# --- что о документе пишут в открытых источниках ----------------------------
#
# Отпечаток страницы отвечает на «страницу по ссылке переписали?» — и это НЕ тот
# вопрос (владелец, 06.09.2026: «искать обновление надо не так»). Страница
# правовой системы меняется от баннера и счётчика, а акт может быть отменён при
# байт-в-байт том же PDF: у файла в библиотеке отпечаток не изменится НИКОГДА —
# то есть именно там, где проверка нужнее всего, она молчит по построению.
#
# Спрашивать надо по ИМЕНИ документа: что о нём пишут — «утратил силу»,
# «недействующая редакция», «внесены изменения». Ответ поисковика не решение, а
# находка: она несёт цитату и ссылку, а реестр правит человек.

_REPEAL_MARKERS = (
    "утратил силу", "утратило силу", "утратила силу", "признан утратившим силу",
    "признано утратившим силу", "признании утратившим силу",
    "недействующая редакция", "не действует",
    "отменено", "отменён", "прекратил действие",
)
# Формы, которыми поправку называет САМ документ, а не пересказ о ней.
# Официальная карточка изменяющего акта озаглавлена отглагольным именем —
# «О внесении изменений в…», — а в описании стоит «Изменения вносятся в…».
# Список знал только личные формы («внесены изменения»), и 1080-ПП от
# 01.09.2026 находился поиском, опознавался якорем 713/30 и отбрасывался
# здесь: ни один из пяти маркеров в заголовок не попадал. Докстринг
# `find_repeal_signals` при этом обещал ровно этот случай — обещание
# расходилось со списком, по которому оно исполняется.
#
# «признать утратившим силу» в повелительной форме в набор отмены НЕ идёт
# намеренно: так отменяют абзац внутри поправки («абзац тринадцатый признать
# утратившим силу»), а не сам акт, и ложная тревога «акт отменён» — худшая из
# возможных.
_AMEND_MARKERS = ("о внесении изменений", "внесении изменений",
                  "внесении изменения",
                  "изменения вносятся", "вносятся изменения",
                  "внесены изменения", "внесено изменение", "в редакции от",
                  "изложен в новой редакции", "новая редакция")


def watch_query(entry: dict[str, Any]) -> str:
    """Запрос строится из реквизитов самого акта, а не из его ссылки.

    Ссылка отвечает за «где лежит», а спрашиваем мы «что с ним стало».
    """
    name = str(entry.get("short_name") or "").split("—")[0].strip()
    if not name:
        name = str(entry.get("title") or "")[:60]
    return f"{name} утратил силу или внесены изменения"


def act_kind(entry: dict[str, Any]) -> str:
    """Вид акта словами его заголовка: «постановление Правительства Московской области».

    Берётся до даты или номера, как в заголовке, — вид акта в реестре уже
    есть, и второй его экземпляр полем разошёлся бы с первым молча.
    """
    title = str(entry.get("title") or "").strip()
    head = re.split(r"\s+от\s+\d|\s*№", title, maxsplit=1)[0].strip()
    return head[:1].lower() + head[1:] if head else ""


def amendment_query(entry: dict[str, Any]) -> str:
    """Второй вопрос — так, как озаглавлена САМА поправка.

    Первый запрос спрашивает пересказ о судьбе акта и приносит Гарант, Главбух
    и проекты: на проде по 713/30 он не принёс ни 774-ПП, ни 1080-ПП. Карточка
    поправки озаглавлена «О внесении изменений в постановление … № 713/30» —
    и ищется своими словами, по дате. Без вида акта или номера запроса нет:
    «О внесении изменений в …» без реквизитов нашёл бы чужие поправки.
    """
    kind = act_kind(entry)
    match = re.search(r"№\s*([0-9][^\s,«»]*)", str(entry.get("title") or ""))
    number = match.group(1).rstrip(".,;") if match else ""
    if not kind or not number:
        return ""
    return f"О внесении изменений в {kind} № {number}"


def watch_queries(entry: dict[str, Any]) -> list[dict[str, Any]]:
    """Все вопросы поиска об акте — одним списком, в порядке задавания.

    Второй — по дате: поправка новее базового акта, и ранжирование по
    релевантности ставит выше сам акт и пересказы о нём.
    """
    queries = [{"query": watch_query(entry), "sort_by_date": False}]
    amendment = amendment_query(entry)
    if amendment:
        queries.append({"query": amendment, "sort_by_date": True})
    return queries


def _sentences(text: str) -> list[str]:
    return [part.strip() for part in re.split(r"(?<=[.!?;])\s+|\n", str(text or "")) if part.strip()]


def _self_named_markers(entry: dict[str, Any], markers: tuple[str, ...]) -> tuple[str, ...]:
    """Маркеры, стоящие в САМОМ имени акта: для него они не улика.

    214-ФЗ зовётся «Об участии в долевом строительстве … и о внесении
    изменений в некоторые законодательные акты Российской Федерации», а
    1745-ПП области — «О внесении изменений в Порядок…». Процитируй заголовок
    — и «внесении изменений» найдётся в нём всегда, то есть находка была бы
    вечной и пустой. Прочие маркеры у таких актов работают: отмену их имя не
    называет.
    """
    name = act_name(entry).lower()
    return tuple(marker for marker in markers if name and marker in name)


def act_date_forms(entry: dict[str, Any]) -> tuple[str, ...]:
    """Дата принятия акта всеми написаниями, которыми её печатают базы.

    Номер без даты акт не опознаёт: «449-ПП» есть у Москвы и у Оренбургской
    области, «127-ФЗ» — у закона о банкротстве 2002 года и у поправки 2021
    года о спорте, «1160-ПП» — у парков Москвы и у оплаты труда в области.
    Все три пришли владельцу 25.10.2026 тревогами о «новой редакции».
    """
    raw = str(entry.get("adopted_at") or "").strip()
    match = re.fullmatch(r"(\d{4})-(\d{2})-(\d{2})", raw)
    if not match:
        return ()
    year, month, day = match.groups()
    words = _MONTHS_GENITIVE[int(month) - 1]
    return (f"{day}.{month}.{year}", f"{int(day)} {words} {year}",
            f"{day} {words} {year}")


def find_repeal_signals(entry: dict[str, Any], docs: list[dict[str, Any]],
                        ) -> list[dict[str, Any]]:
    """Находки о судьбе акта — только там, где рядом назван САМ акт.

    Иначе сниппет про соседний акт заберёт находку себе: ровно этим у нас уже
    отдавались чужие адреса и чужие застройщики в модуле рынка.

    Якорь бывает двух видов. Номер — жёсткий, и он обязан стоять в том же
    предложении, что и слова об изменении или отмене. Для официальных карточек
    поправок принимается и строгий двухчастный случай: маркер в заголовке +
    номер базового акта в тексте того же результата (заголовок «О внесении
    изменений...», а 713/30 — в первом пункте; так 1080-ПП от 01.09.2026 был
    найден поиском, но отброшен парсером).

    Второй якорь — собственное ИМЯ акта, сверенное по корням и непрерывным
    отрезком почти во всё имя: акт, переиздающий абзац, номера базового акта в
    заголовке может не называть вовсе. У 945-ПП Москвы с областным 713/30
    совпадают пять слов из шести как множество и только четыре подряд, и порог
    отрезка эту подмену отсекает. Находка по имени слабее находки по номеру и
    помечена `anchored_by`.
    """
    anchors = [str(term).strip().lower() for term in (entry.get("watch_terms") or [])
               if str(term).strip()]
    anchors = [a for a in anchors if any(ch.isdigit() for ch in a)]
    words = name_stems(entry)
    if not anchors and not words:
        return []

    # Legal databases spell the same number as 713/30, № 713/30 or N 713/30.
    # Match the stable numeric token, not the typography of the number prefix.
    anchor_numbers = [re.sub(r"^(?:№|n|no)\s*", "", a, flags=re.IGNORECASE).strip() for a in anchors]
    anchor_numbers = [a for a in anchor_numbers if a]

    dates = act_date_forms(entry)

    def has_anchor(text: str, doc_text: str = "") -> bool:
        # Номер — якорь, только если в том же результате стоит дата САМОГО
        # акта: номера переиспользуются из года в год и из региона в регион.
        if not (anchor_numbers and any(anchor in text for anchor in anchor_numbers)):
            return False
        return not dates or any(date in (doc_text or text) for date in dates)

    # Маркер, стоящий в собственном имени акта, для него не улика.
    self_amend = _self_named_markers(entry, _AMEND_MARKERS)
    repeal = tuple(m for m in _REPEAL_MARKERS
                   if m not in _self_named_markers(entry, _REPEAL_MARKERS))
    amend = tuple(m for m in _AMEND_MARKERS if m not in self_amend)

    def kind_of(low: str) -> str:
        if any(marker in low for marker in repeal):
            return "repealed"
        if any(marker in low for marker in amend):
            return "amended"
        return ""

    found: list[dict[str, Any]] = []
    seen_urls: set[str] = set()
    for doc in docs or []:
        title = str(doc.get("title") or "")
        body = " ".join(str(doc.get(key) or "") for key in ("snippet", "text"))
        whole = f"{title} {body}".lower()

        hit: tuple[str, str, str] | None = None
        for sentence in _sentences(f"{title}\n{body}"):
            low = sentence.lower()
            anchored_by = ""
            if has_anchor(low, whole):
                anchored_by = "номер"
            elif words and name_recognised(sentence, entry, NAME_SIGNAL_RUN_SHARE):
                anchored_by = "имя"
            if not anchored_by:
                continue
            kind = kind_of(low)
            if kind:
                hit = (kind, sentence, anchored_by)
                break

        title_low = title.lower()
        title_kind = kind_of(title_low)
        if (not title_kind and not self_amend
                and "внесени" in title_low and "изменени" in title_low):
            title_kind = "amended"
        # Типичная карточка изменяющего акта: действие — в заголовке, номер
        # базового акта — в описании. Оба должны быть в ОДНОМ search result.
        if hit is None and title_kind and has_anchor(whole, whole):
            hit = (title_kind, title, "номер")
        # Цитата — то, что читает владелец. «Изменения вносятся в … 713/30» из
        # описания не говорит, КАКИМ актом: номер изменяющего акта стоит в
        # заголовке карточки. Если заголовок сам говорит о том же действии,
        # цитируем его. Решение о находке это не расширяет: якорь уже найден.
        if hit is not None and title_kind == hit[0] and hit[1] != title:
            hit = (title_kind, title, hit[2])

        if hit is None:
            continue
        url = str(doc.get("url") or "")
        if url and url in seen_urls:
            continue
        if url:
            seen_urls.add(url)
        kind, quote, anchored_by = hit
        found.append({
            "kind": kind,
            # Чем найдено — часть ответа: находка по имени слабее находки
            # по номеру, и читатель обязан видеть, какая из двух перед ним.
            "anchored_by": anchored_by,
            "quote": quote[:400],
            "url": url,
            "source": title[:200],
        })
    # Отмена важнее правки: если сказано и то и другое, показываем худшее первым.
    found.sort(key=lambda item: 0 if item["kind"] == "repealed" else 1)
    return found[:5]


def _search_client() -> Any:
    """Поиск берётся у движка, а не заводится второй.

    У рыночного модуля он уже есть — с ключом, кэшем и своей ценой. Второй
    клиент значил бы второй счёт за те же запросы и вторую жизнь у настроек.
    """
    try:
        from market_search.yandex_search import YandexSearchClient
    except Exception:                                # noqa: BLE001
        return None
    try:
        client = YandexSearchClient(_ROOT / "data")
    except Exception:                                # noqa: BLE001
        return None
    return client if getattr(client, "configured", False) else None


# Платон дочитывает находку до конкретного акта. Вопрос задаёт движок
# (`install` кладёт сюда вызов модели ядра), ответ — по схеме: без номера и даты
# изменяющего акта находка новостью не станет (`signal_is_concrete`).
_ASK: Any = None

PLATO_SPECIFY_INSTRUCTIONS = (
    "Ты — Платон, проверяешь нормативную базу сервиса DevelopAid. Тебе дают "
    "карточку акта (название, учтённая редакция) и находки поиска о нём: заголовок, "
    "фрагмент, адрес. Для каждой находки найди КОНКРЕТНЫЙ акт, который изменил или "
    "отменил этот акт: вид и орган, дату, номер, и одной фразой — что он меняет. "
    "Можно искать в интернете. Пиши только то, что видно в источнике; если номера и "
    "даты изменяющего акта не нашёл — concrete=false и причина в reason. Если "
    "находка говорит о другом акте с тем же номером или о редакции, уже названной "
    "в карточке, — concrete=false и это в reason. Отвечай по-русски, без домыслов."
)

PLATO_SPECIFY_SCHEMA: dict[str, Any] = {
    "type": "object",
    "additionalProperties": False,
    "required": ["items"],
    "properties": {"items": {"type": "array", "items": {
        "type": "object",
        "additionalProperties": False,
        "required": ["index", "concrete", "kind", "act", "act_number", "act_date",
                     "what", "effective_from", "url", "reason"],
        "properties": {
            "index": {"type": "integer"},
            "concrete": {"type": "boolean"},
            "kind": {"type": "string", "enum": ["amended", "repealed", "none"]},
            "act": {"type": "string"},
            "act_number": {"type": "string"},
            "act_date": {"type": "string"},
            "what": {"type": "string"},
            "effective_from": {"type": "string"},
            "url": {"type": "string"},
            "reason": {"type": "string"},
        },
    }}},
}


def plato_specify(entry: dict[str, Any], signals: list[dict[str, Any]],
                  ask: Any = None) -> list[dict[str, Any]]:
    """Платон называет по каждой находке изменяющий акт — или говорит, что не нашёл.

    Находка без ответа Платона остаётся как была: без номера она новостью не
    станет и так. Сбой вызова записывается в находку причиной, а не глотается.
    """
    ask = ask or _ASK
    if not signals or ask is None:
        return signals
    brief = {
        "act": {"title": str(entry.get("title") or ""),
                "short_name": str(entry.get("short_name") or ""),
                "accounted_edition": _accounted_text(entry)[:1500]},
        "findings": [{"index": i, "kind": item.get("kind"), "title": item.get("source"),
                      "quote": item.get("quote"), "url": item.get("url")}
                     for i, item in enumerate(signals)],
    }
    model = (os.getenv("OPENAI_NORMATIVES_MODEL")
             or os.getenv("OPENAI_AGENT_MODEL", "gpt-5.6")).strip() or "gpt-5.6"
    payload = {"model": model, "instructions": PLATO_SPECIFY_INSTRUCTIONS,
               "input": [{"role": "user", "content": json.dumps(brief, ensure_ascii=False)}],
               "tools": [{"type": "web_search"}],
               "text": {"format": {"type": "json_schema", "name": "normative_change",
                                   "strict": True, "schema": PLATO_SPECIFY_SCHEMA}},
               "max_output_tokens": 4000, "store": False}
    try:
        answer = json.loads(ask(payload))
    except Exception as exc:                             # noqa: BLE001
        reason = str(getattr(exc, "detail", "") or exc)[:200]
        return [{**item, "plato": {"status": "failed", "reason": reason}} for item in signals]
    by_index = {int(row.get("index", -1)): row for row in (answer.get("items") or [])
                if isinstance(row, dict)}
    out = []
    for i, item in enumerate(signals):
        row = by_index.get(i)
        if not row:
            out.append({**item, "plato": {"status": "silent"}})
            continue
        fresh = dict(item)
        fresh["plato"] = {"status": "concrete" if row.get("concrete") else "not_found",
                          "reason": str(row.get("reason") or "")[:300]}
        if row.get("concrete") and row.get("kind") in ("amended", "repealed"):
            fresh.update({
                "kind": row["kind"],
                "act": str(row.get("act") or "")[:200],
                "act_number": str(row.get("act_number") or "")[:40],
                "act_date": str(row.get("act_date") or "")[:20],
                "what": str(row.get("what") or "")[:300],
                "effective_from": str(row.get("effective_from") or "")[:20],
            })
            url = str(row.get("url") or "")
            if url.startswith("http"):
                fresh["url"] = url
        out.append(fresh)
    return out


def _search_signals(entry: dict[str, Any], client: Any) -> dict[str, Any]:
    """Что об акте пишут в открытых источниках.

    Поиск платный, поэтому запрос один на акт. По умолчанию он идёт раз в сутки
    вместе с плановой проверкой; интервал можно увеличить через NORMATIVES_SEARCH_HOURS. Пустой ответ — это «не нашли», а не
    «действует»: разницу называем вслух, иначе молчание читается как
    подтверждение актуальности.
    """
    if client is None:
        return {"asked": False, "reason": "поиск не настроен"}
    # Вопросов два (см. `watch_queries`), выдачи складываются: один адрес —
    # одна строка, и находка ищется по объединённой выдаче. Сколько запросов
    # ушло и что каждый принёс — часть ответа: «запрос один и он не находит
    # поправок» снаружи выглядело как «поправок нет».
    asked_queries: list[dict[str, Any]] = []
    rows: list[dict[str, Any]] = []
    seen_urls: set[str] = set()
    for item in watch_queries(entry):
        query = str(item["query"])
        try:
            docs = client.search(query, groups_on_page=10,
                                 sort_by_date=bool(item["sort_by_date"]))
        except Exception as error:                   # noqa: BLE001
            asked_queries.append({**item, "asked": False,
                                  "reason": f"поиск не ответил: {error}"})
            continue
        got = 0
        for doc in docs or []:
            row = {"title": getattr(doc, "title", "") or "",
                   "snippet": getattr(doc, "snippet", "") or "",
                   "url": getattr(doc, "url", "") or ""}
            got += 1
            key = row["url"].strip().lower()
            if key and key in seen_urls:
                continue
            if key:
                seen_urls.add(key)
            rows.append(row)
        asked_queries.append({**item, "asked": True, "checked": got})
    query = str(watch_queries(entry)[0]["query"])
    if not any(q["asked"] for q in asked_queries):
        return {"asked": False, "query": query, "queries": asked_queries,
                "reason": str(asked_queries[0].get("reason") or "поиск не ответил")}
    signals = find_repeal_signals(entry, rows)
    # Находку, которая не называет нового акта сама, Платон дочитывает до
    # конкретного изменяющего акта. Уже учтённые и чужие ему не отдаём.
    unclear = [i for i, item in enumerate(signals)
               if not signal_is_accounted(item, entry)
               and not signal_names_other_act(item, entry)]
    if unclear:
        specified = plato_specify(entry, [signals[i] for i in unclear])
        for i, item in zip(unclear, specified):
            signals[i] = item
    # Немой отказ чинить нечем. «Спросили, принесено десять, наш акт не назван
    # ни в одном» и «поиск не ответил» снаружи выглядят одним нулём находок, а
    # чинятся по-разному: первое — вопрос к запросу, второе — к поиску. Поэтому
    # заголовки того, что принесли, лежат рядом с числом; это публичная выдача,
    # секретов в ней нет.
    return {"asked": True, "asked_at": _now_iso(), "query": query,
            "queries": asked_queries,
            "checked": len(rows), "signals": signals,
            "seen": [{"title": row["title"][:160], "url": row["url"]} for row in rows[:5]]}


def _run_check(search: bool = False) -> dict[str, Any]:
    old = _load_state().get("checks")
    old = old if isinstance(old, dict) else {}
    checks: dict[str, Any] = {}
    entries: dict[str, dict[str, Any]] = {}
    client = _search_client() if search else None
    for entry in _load_registry():
        entry_id = str(entry.get("id") or "")
        entries[entry_id] = entry
        was = old.get(entry_id) or {}
        checks[entry_id] = _probe(entry, was)
        if entry_id == "mo-713-30" and entry.get("amendment_chain"):
            checks[entry_id]["parking_proof"] = normative_parameters.parking_proof(entry)
            checks[entry_id]["verified_pdf"] = normative_parameters.mo_publications(entry)
        if search:
            # Два разных вопроса — два разных ответа рядом: «ссылка жива и не
            # переписана» и «что об акте пишут». Свести их в один результат
            # значит потерять тот, который важнее.
            checks[entry_id]["sources"] = _search_signals(entry, client)
    if not search:
        for entry_id, check in checks.items():
            previous_sources = (old.get(entry_id) or {}).get("sources")
            if isinstance(previous_sources, dict):
                check["sources"] = previous_sources

    state = {"last_run_at": _now_iso(), "checks": checks, "last_error": ""}
    if search:
        # Отметка платного захода своя: иначе ежедневная проверка ссылки
        # сдвигала бы срок недельного поиска и он не наступал бы никогда.
        state["last_search_at"] = state["last_run_at"]
    else:
        was = str(_load_state().get("last_search_at") or "")
        if was:
            state["last_search_at"] = was
    changes = _changes_between(old, checks, entries)
    with _PARAMETER_LOCK:
        if _ENGINE is not None and any(e.get("impact") in ("money", "tep") for e in entries.values()):
            previous = _load_state().get("parameters", {})
            state["parameters"], events = normative_parameters.run(
                _ENGINE, previous, state["last_run_at"], entries.values(), checks)
            changes.extend(events)
        _update_queue(lambda rows: rows.extend(changes), state=state)
    state["changes"] = changes
    return state


def _li(values: Any) -> str:
    return "".join(f"<li>{html.escape(str(value))}</li>" for value in (values or []))


def _verification_html(entry: dict[str, Any], admin: bool = False) -> str:
    """Чем сверено: пункт, дословная цитата и адрес, по которому её проверить.

    «Сверено» без цитаты — то же утверждение, что «требует ревизии», только
    уверенное. Цитата и ссылка показываются всем: кто пришёл за основанием
    под числом, проверяет нас по ним. Почему акт НЕ подтверждён и что для
    этого нужно — рабочий контур, его видит администратор.
    """
    parts = []
    ver = entry.get("verification") if isinstance(entry.get("verification"), dict) else {}
    if ver:
        items = "".join(
            "<li><b>%s</b><span>«%s»</span>%s</li>" % (
                html.escape(str(item.get("point") or "")),
                html.escape(str(item.get("quote") or "")),
                ("<small>%s</small>" % html.escape(str(item.get("used_by"))))
                if item.get("used_by") else "",
            )
            for item in ver.get("provisions") or [] if isinstance(item, dict))
        links = " ".join(
            '<a href="%s" target="_blank" rel="noopener">%s ↗</a>'
            % (html.escape(str(src.get("url") or ""), quote=True),
               html.escape(str(src.get("label") or "источник")))
            for src in ver.get("sources") or []
            if isinstance(src, dict) and str(src.get("url") or "").startswith("http"))
        parts.append(
            "<details class='history'><summary>Сверено %s: %s</summary>"
            "<ul>%s</ul><small>%s</small></details>" % (
                html.escape(_fmt_date(ver.get("checked_at"))),
                html.escape(str(ver.get("edition") or "")),
                items, links))
    gaps = [str(x) for x in ver.get("discrepancies") or [] if str(x).strip()] if ver else []
    if admin and gaps:
        parts.append("<div class='news'><h3>Расхождения кода с текстом акта — "
                     "вопрос владельцу</h3><ul>%s</ul></div>" % _li(gaps))
    if admin and str(entry.get("status") or "") == "not_confirmed":
        parts.append(
            "<div class='probe'><span>Не подтверждено: %s</span>"
            "<small>Что нужно, чтобы подтвердить: %s</small></div>" % (
                html.escape(str(entry.get("unconfirmed_reason") or "—")),
                html.escape(str(entry.get("to_confirm") or "—"))))
    return "".join(parts)


def _latest_amendment_links(entry: dict[str, Any]) -> str:
    """Публикация названной поправки — у её упоминания, из той же карточки акта."""
    references = entry.get("latest_amendment_ids") or []
    if not isinstance(references, list) or not references:
        return ""
    by_id = {row.get("id"): row for row in _load_registry()}
    links = []
    for identity in references:
        amendment = by_id.get(identity) if isinstance(identity, str) else None
        if not amendment:
            continue
        source = str(amendment.get("source_url") or "").strip()
        if not source.startswith("https://"):
            continue
        label = ("Официальный текст поправки: "
                 + str(amendment.get("short_name") or amendment.get("title") or identity))
        links.append(f'<a href="{html.escape(source, quote=True)}" '
                     f'target="_blank" rel="noopener">{html.escape(label)} ↗</a>')
    return ('<div class="amendment-sources">' + "<br>".join(links) + "</div>") if links else ""


def _card(entry: dict[str, Any], admin: bool = False) -> str:
    check = entry.get("check") if isinstance(entry.get("check"), dict) else {}
    check_result = str(check.get("result") or "")
    label, badge = _reader_label(entry, check)
    # Наша очередь сверки и HTTP-код источника — рабочий контур, а не сведения
    # для читателя. Показываем их тому, кто может по ним что-то сделать.
    admin_badge = ""
    if admin:
        inner_label, inner_badge = _status_label(str(entry.get("status") or ""))
        admin_badge = ('<span class="badge %s">%s</span>'
                       % (inner_badge, html.escape(inner_label)))

    usage = "".join(
        "<li><b>%s</b><span>%s</span></li>"
        % (
            html.escape(str(row.get("module") or "")),
            html.escape(str(row.get("usage") or "")),
        )
        for row in entry.get("engine_usage", [])
        if isinstance(row, dict)
    )
    counts = chain_counts(entry)
    chain_html = ""
    if counts["all"]:
        rows = []
        for step in chain_steps(entry):
            if step.get("file"):
                where = "файл в библиотеке"
            elif step.get("text_file"):
                link = str(step.get("file_url") or "")
                where = "распознанный текст в библиотеке" + (
                    ' · <a href="%s" target="_blank" rel="noopener">официальный PDF ↗</a>'
                    % html.escape(link, quote=True) if link.startswith("http") else "")
            else:
                where = html.escape(str(step.get("reason") or "файла нет"))
            rows.append(
                "%s № %s — %s · %s"
                % (
                    html.escape(str(step.get("act_date") or "—")),
                    html.escape(str(step.get("number") or "—")),
                    html.escape(str(step.get("status") or "—")),
                    where,
                )
            )
        chain_html = (
            "<details class='history'><summary>Ряд поправок — %d, из них в библиотеке %d,"
            " разобрано %d, не получено %d</summary><ul>%s</ul></details>"
            % (counts["all"], counts["in_library"], counts["studied"],
               counts["missing"], "".join("<li>%s</li>" % r for r in rows))
        )

    history = entry.get("amendment_history") or []
    history_html = ""
    if history:
        history_html = (
            "<details class='history'><summary>Цепочка учтённых изменений — %d"
            "</summary><ul>%s</ul></details>" % (len(history), _li(history))
        )

    # Сообщение пробы и HTTP-код — тоже рабочий контур: читателю «HTTP 200»
    # не говорит ничего, а «источник не отвечает» он узнает из подписи выше.
    check_html = ""
    target = watch_target(entry)
    if admin:
        # Какой адрес сверял отпечаток — часть «проверено»: публикация поправки
        # и действующий текст отвечают на разные вопросы, и без подписи
        # «не изменилось» про замороженную страницу читается как про редакцию.
        watched = (
            "<small>Отпечаток снят с: <a href=\"%s\" target=\"_blank\" rel=\"noopener\">%s ↗</a></small>"
            % (html.escape(target["url"], quote=True), html.escape(target["label"]))
            if target["url"] else "<small>Отпечаток снять не с чего: адреса нет</small>")
        check_html = (
            "<div class='probe'><span>%s</span><small>Проверено: %s · HTTP %s</small>%s</div>"
            % (
                html.escape(str(check.get("message") or "")),
                html.escape(str(check.get("checked_at") or "—").replace("T", " ")),
                html.escape(str(check.get("http_status") or "—")),
                watched,
            )
        ) if check else (
            "<div class='probe'><span>Техническая проверка источника "
            "ещё не запускалась.</span></div>"
        )

    # Находка о судьбе акта — новость, и место у неё на карточке, а не только
    # в очереди боту: сообщение отвечает тому, кто не открывал страницу, а
    # страницу открывает тот, кто пришёл за основанием под числом.
    news_html = ""
    all_signals = source_signals(check)
    signals = source_signals(check, entry)
    # «Уже учтено» — только наша учтённая редакция; находка о чужом акте с тем
    # же номером не учтена, а неверна, и не показывается вовсе.
    vague = vague_signals(check, entry)
    accounted = [item for item in all_signals if item not in signals
                 and item not in vague and not signal_names_other_act(item, entry)]
    if not signals and accounted:
        # Молча выброшенная находка читается как её отсутствие, поэтому она
        # называется — но тоном «это уже учтено», а не тревогой.
        news_html = ("<div class='news calm'><h3>Что об акте пишут в открытых "
                     "источниках</h3><ul><li><b>Названа редакция, которая у нас "
                     "уже учтена</b><span>%s</span></li></ul></div>"
                     % html.escape(str(accounted[0].get("quote") or ""))[:400])
    if signals:
        rows = []
        for item in signals[:2]:
            title = ("Акт утратил силу" if item.get("kind") == "repealed"
                     else "Акт изменён")
            # Что именно вышло — изменяющий акт, его дата и что он меняет. Это
            # и есть новость; заголовок поиска без номера ею не был.
            text = signal_text(item)
            if item.get("effective_from"):
                text += f" Действует с {item['effective_from']}."
            link = str(item.get("url") or "")
            # Чем найдено — часть ответа, и сказать это надо по-русски:
            # значение поля («имя», «номер») в строку не подставляется, у него
            # своя форма.
            found_by = ("Платоном по находке поиска"
                        if (item.get("plato") or {}).get("status") == "concrete" else
                        {"имя": "по имени акта", "номер": "по номеру акта"}.get(
                            str(item.get("anchored_by") or ""), ""))
            rows.append(
                "<li><b>%s</b><span>%s</span>%s%s</li>" % (
                    html.escape(title),
                    html.escape(text[:400]),
                    (' <em>найдено %s</em>' % html.escape(found_by)) if found_by else "",
                    (' <a href="%s" target="_blank" rel="noopener">источник ↗</a>'
                     % html.escape(link, quote=True)) if link.startswith("http") else "",
                ))
        asked_at = str((check.get("sources") or {}).get("asked_at") or "")
        news_html = (
            "<div class='news'><h3>Что об акте пишут в открытых источниках</h3>"
            "<ul>%s</ul><small>Это находка поиска, а не решение: реестр правит "
            "человек после сверки редакции%s.</small></div>" % (
                "".join(rows),
                (" · спрошено " + html.escape(_fmt_date(asked_at.split("T")[0])))
                if asked_at else "",
            ))

    if vague and admin:
        # Посетителю это не новость: изменяющий акт не назван. Администратор
        # видит, что принёс поиск и почему Платон не нашёл конкретики.
        items = []
        for item in vague[:3]:
            plato = item.get("plato") or {}
            why = {"not_found": "Платон не нашёл изменяющего акта",
                   "failed": "Платон не ответил",
                   "silent": "Платон не ответил по этой находке"}.get(
                       str(plato.get("status") or ""), "Платона не спрашивали")
            reason = str(plato.get("reason") or "")
            items.append("<li><b>%s</b><span>%s</span></li>" % (
                html.escape(why + (": " + reason if reason else "")),
                html.escape(str(item.get("quote") or ""))[:300]))
        news_html += ("<div class='news calm'><h3>Находки без названного акта "
                      "(видит только администратор)</h3><ul>%s</ul><small>Посетителю "
                      "это не показывается: без номера и даты изменяющего акта "
                      "новостью находка не считается.</small></div>" % "".join(items))

    notes = html.escape(str(entry.get("notes") or ""))
    # Ссылка на несуществующее — такая же ложь, как подпись под чужим числом:
    # `href="#"` выглядит источником и никуда не ведёт. Источник бывает и не
    # адресом (первичный текст акта на руках, PDF в docs/normative), и тогда
    # подпись говорит это словами, а ссылки нет вовсе.
    source_raw = str(entry.get("source_url") or "").strip()
    source_label = html.escape(str(entry.get("source_label") or "Источник"))
    if source_raw:
        source_link = (f'<a href="{html.escape(source_raw, quote=True)}" '
                       f'target="_blank" rel="noopener">{source_label} ↗</a>')
    else:
        source_link = f'<span class="nomuted">{source_label}</span>'
    # Публикация РЕДАКЦИИ и страница САМОГО акта — разные адреса, и второй
    # спросили прямо: «сам 713/30 лежит вообще у нас где-то?» (владелец,
    # 19.09.2026). Публикация поправки заморожена днём выхода и
    # консолидированного текста не содержит; страница акта на портале региона
    # ведёт к нему и к приложениям. Пока ссылка была одна, ответить на «где
    # взять сам акт» карточка не могла.
    act_page = str(entry.get("act_page_url") or "").strip()
    if act_page.startswith("http"):
        act_label = html.escape(str(entry.get("act_page_label") or "Страница акта"))
        source_link += (f' <a href="{html.escape(act_page, quote=True)}" '
                        f'target="_blank" rel="noopener">{act_label} ↗</a>')
    # Действующий (консолидированный) текст — третий адрес, когда он назван:
    # по нему сторож снимает отпечаток, и читателю он нужен тем же — там
    # редакция, а не публикация одной поправки.
    if target["field"] == WATCH_FIELD_CONSOLIDATED and target["url"].startswith("http"):
        source_link += (f' <a href="{html.escape(target["url"], quote=True)}" '
                        f'target="_blank" rel="noopener">{html.escape(target["label"])} ↗</a>')
    # Тринадцать развёрнутых карточек — стена, которую не читают (владелец,
    # 07.09.2026: «вся информация должна быть свернута и при необходимости
    # только открыта из списка»). Свёрнутая строка отвечает на «что это и на
    # что влияет», раскрытая — на всё остальное. Порог тот же, что у списков
    # карточки КРТ: длинный список сворачивается, и в заголовке стоит суть, а
    # не одно имя, иначе закрытый список читается как отсутствующий.
    verification_html = _verification_html(entry, admin=admin)
    affects = [str(x) for x in (entry.get('affects') or []) if str(x).strip()]
    gist = affects[0] if affects else str(entry.get('title') or '')
    impact = str(entry.get("impact") or "")
    impact_html = (f'<div class="impact {html.escape(impact)}">{html.escape(IMPACT_LABELS[impact])}</div>'
                   if impact in IMPACT_LABELS else "")
    return f"""
<details class="ncard" data-scope="{html.escape(str(entry.get('scope') or ''))}">
  <summary class="nhead">
    <div><div class="eyebrow">{html.escape(str(entry.get('scope') or ''))}</div>
    <h2>{html.escape(str(entry.get('short_name') or ''))}</h2>
    <div class="gist">{html.escape(gist)}</div>{impact_html}</div>
    <span class="badge {badge}">{html.escape(label)}</span>{admin_badge}
  </summary>
  <p class="full-title">{html.escape(str(entry.get('title') or ''))}</p>
  <div class="meta">
    <div><b>Принят</b><span>{_fmt_date(entry.get('adopted_at'))}</span></div>
    <div><b>Учтён с</b><span>{_fmt_date(entry.get('effective_from'))}</span></div>
    <div><b>Реестр актуален на</b><span>{_fmt_date(entry.get('current_as_of'))}</span></div>
  </div>
  <div class="amend"><b>Текущая учтённая редакция</b>
    <span>{html.escape(str(entry.get('latest_amendment') or '—'))}</span>
    {_latest_amendment_links(entry)}</div>
  {news_html}
  {verification_html}
  {history_html}
  {chain_html}
  <div class="twocol">
    <section><h3>На что влияет</h3><ul>{_li(entry.get('affects'))}</ul></section>
    <section><h3>Где используется в движке</h3><ul class="usage">{usage}</ul></section>
  </div>
  <div class="source-row">
    {source_link}
    {check_html}
  </div>
  {f'<p class="notes">{notes}</p>' if notes else ''}
</details>"""


def guide_reference_html(css_prefix: str = "gnorm") -> str:
    """Справочник нормативной базы для руководства: три колонки по уровням.

    Состав берётся из САМОГО реестра, а не переписывается в руководство: копию
    негде обновлять, а разошедшись, она пообещала бы читателю основание,
    которого под числом нет. У каждой позиции — к чему относится и ссылка на
    оригинальный исходник; проверить нас можно только по нему.

    Реестр не прочитался — это говорится вслух. Пустой блок и отсутствующий
    выглядят одинаково, а значат разное.
    """
    try:
        rows = _merged_registry()
    except Exception as error:                       # noqa: BLE001 - причина важнее типа
        return (f'<p class="{css_prefix}-fail">Справочник нормативной базы не собран: '
                f'{html.escape(str(error))}.</p>')
    if not rows:
        return (f'<p class="{css_prefix}-fail">Справочник нормативной базы пуст — '
                'реестр не прочитан.</p>')

    columns: list[tuple[str, list[dict[str, Any]]]] = []
    for scope in ("Москва", "Московская область", "Общие для РФ"):
        got = [row for row in rows if row.get("scope") == scope]
        if got:
            columns.append((scope, got))
    # Уровень, которого нет в перечислении, не пропадает молча: он встаёт своей
    # колонкой под собственным именем.
    known = {scope for scope, _ in columns}
    for row in rows:
        scope = str(row.get("scope") or "").strip() or "Прочее"
        if scope not in known:
            known.add(scope)
            columns.append((scope, [r for r in rows if str(r.get("scope") or "") == scope]))

    parts = []
    for scope, items in columns:
        cells = []
        for row in items:
            name = html.escape(str(row.get("short_name") or row.get("title") or ""))
            url = str(row.get("source_url") or "").strip()
            title = html.escape(str(row.get("title") or ""))
            affects = [str(x) for x in (row.get("affects") or []) if str(x).strip()]
            what = html.escape("; ".join(affects[:2])) if affects else ""
            amendment = html.escape(str(row.get("latest_amendment") or "").split(";")[0].strip())
            link = (f'<a href="{html.escape(url)}" target="_blank" rel="noopener">исходник</a>'
                    if url else '<span class="{0}-nolink">ссылки на исходник нет</span>'.format(css_prefix))
            cells.append(
                f'<li><b title="{title}">{name}</b>'
                + (f'<span>{what}</span>' if what else "")
                + (f'<em>в редакции: {amendment}</em>' if amendment else "")
                + f'<span class="{css_prefix}-src">{link}</span></li>')
        parts.append(f'<div class="{css_prefix}-col"><h4>{html.escape(scope)}</h4>'
                     f'<ul>{"".join(cells)}</ul></div>')
    return f'<div class="{css_prefix}-grid">{"".join(parts)}</div>'


def _watch_note(watch: dict[str, Any]) -> str:
    """Строка «что сделал сторож» — под кнопками, там, где на неё смотрят.

    Без неё «изменений не приходило» неотличимо от «сторож не заходил», «поиск
    не настроен» и «находки лежат в очереди, а забрать их некому».
    """
    if not watch.get("enabled"):
        return ('<div class="watchnote">Сторож выключен '
                '(<code>NORMATIVES_WATCH=0</code>): проверка сама не заходит.</div>')
    parts: list[str] = []
    # `_fmt_date` на пустом значении отдаёт прочерк, а прочерк читается как
    # «не знаем». Здесь ответ другой и он известен: проверка не заходила ни разу.
    def when(key: str) -> str:
        return _fmt_date(watch.get(key)) if str(watch.get(key) or "").strip() else "ни разу"

    parts.append("Ссылки сверены: " + when("last_run_at"))
    if watch.get("search_available"):
        parts.append("открытые источники спрошены: " + when("last_search_at"))
        if int(watch.get("searched") or 0):
            parts.append("запросов поиска за заход: %d" % int(watch.get("search_queries") or 0))
    else:
        parts.append("открытые источники не спрашиваются — поиск не настроен")
    signals = int(watch.get("signals") or 0)
    # Ноль находок при нуле спрошенных и ноль находок при пятнадцати
    # спрошенных — разные ответы, и оба выглядели молчанием.
    if int(watch.get("searched") or 0):
        parts.append(f"находок о судьбе актов: {signals}" if signals
                     else "находок о судьбе актов нет")
    queued = int(watch.get("queued") or 0)
    # Ноль в очереди — это ответ, а не пустая строка: он и означает «переходов
    # с прошлой проверки не было», то есть сообщать боту нечего.
    parts.append(f"в очереди боту: {queued}" if queued
                 else "в очереди боту пусто — переходов с прошлой проверки не было")
    return '<div class="watchnote">' + html.escape(" · ".join(parts)) + "</div>"


def _legal_footer() -> str:
    """Подвал документов ИП: состав разбирается из `PAGE`, копии здесь нет.

    Движок берётся модулем, а не переданным `core`: у страницы он бывает
    подставным, а подвал обязан быть тем же, что на остальных поверхностях.
    """
    import guide
    import main_legacy

    return guide.legal_footer_html(main_legacy)


def _page(request: Request, core: Any) -> str:
    admin = _is_admin(request, core)
    rows = _merged_registry()
    # Плитки и кнопки отбора — те же разделы, что и на странице, в том же
    # порядке: иначе сверху «Москва» первой, а ниже первыми федеральные законы.
    sections = page_sections(rows, admin=admin)
    cover = coverage(rows)
    tiles = "".join("<div><b>%d</b><span>%s</span></div>"
                    % (len(section["rows"]), html.escape(section["title"]))
                    for section in sections if section["key"] != "attention")
    filters = "".join('<button data-filter="%s">%s</button>'
                      % (html.escape(section["key"]), html.escape(section["title"]))
                      for section in sections if section["key"] != "attention")
    # Существительное стоит ПЕРЕД числом: «поправок в ней 54» верно при любом
    # числе, а «54 поправок» ломается на 1, 2 и 21 — русское склонение здесь
    # обошлось бы своей функцией, а её негде объявить один раз.
    cover_line = (
        "Актов в реестре %d: подтверждено %d, не подтверждено (с причиной) %d, "
        "требует сверки %d. "
        "Актов с объявленной цепочкой поправок %d; поправок в ней %d, "
        "из них в библиотеке (текстом или файлом) %d."
        % (cover["acts"], cover["verified"], cover["not_confirmed"], cover["review"],
           cover["chained"], cover["steps"], cover["steps_in_library"])
    )
    cards = _sections_html(rows, admin=admin)

    footer = _legal_footer()

    adminbar = ""
    if admin:
        # Две кнопки, потому что вопроса два и цена у них разная. «Проверить
        # ссылки» отвечает на «страницу переписали?» — отпечаток, бесплатно.
        # «Спросить об отмене» ходит в открытые источники: только он видит,
        # что акт утратил силу или вышел в новой редакции, и он платный.
        # Одна кнопка на оба вопроса обещала бы ответ, которого не давала.
        watch = watch_state()
        search_btn = (
            '<button id="searchBtn" onclick="checkAll(true)">'
            'Спросить об отмене и редакциях (платный поиск)</button>'
            if watch.get("search_available") else
            '<span class="nomuted">Поиск по открытым источникам не настроен — '
            'отмену акта спросить нечем</span>'
        )
        adminbar = (
            '<div class="adminbar"><b>Режим администратора DevelopAid</b>'
            '<button id="checkBtn" onclick="checkAll(false)">Проверить ссылки</button>'
            + search_btn +
            '<span id="checkMsg"></span></div>'
            + _watch_note(watch)
        )

    return f"""<!doctype html><html lang="ru"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Нормативная база — DevelopAid</title>
<style>
.watchnote{{margin-top:8px;font-size:13px;color:#6d7480;line-height:1.5}}
.nomuted{{font-size:13px;color:#6d7480}}
:root{{--bg:#f5f6f8;--paper:#fff;--ink:#17191d;--muted:#6d7480;--line:#e2e5e9;
--accent:#20252b;--ok:#166534;--okbg:#ecfdf3;--warn:#92400e;--warnbg:#fff7ed;
--bad:#991b1b;--badbg:#fef2f2}}
*{{box-sizing:border-box}}body{{margin:0;background:var(--bg);color:var(--ink);
font:15px/1.5 -apple-system,BlinkMacSystemFont,"Segoe UI",sans-serif}}a{{color:inherit}}
.shell{{max-width:1180px;margin:auto;padding:28px 22px 64px}}
.brandbar{{padding:4px 0 0}}.brandbar img{{display:block;width:min(360px,58vw);height:auto;mix-blend-mode:multiply}}.brandline{{height:8px;background:#050505;margin-top:12px}}
.legal-footer{{display:flex;gap:18px;flex-wrap:wrap;padding:14px 0 4px;font-size:11px;color:var(--muted);border-top:1px solid var(--line)}}.legal-footer a{{color:var(--muted)}}
.top{{display:flex;justify-content:space-between;align-items:center;gap:16px;margin-bottom:26px}}
.brand{{font-weight:800}}.top a{{text-decoration:none;border:1px solid var(--line);
padding:9px 14px;border-radius:10px;background:#fff}}h1{{font-size:34px;line-height:1.1;margin:0 0 8px}}
.lead{{color:var(--muted);max-width:900px;margin:0 0 22px}}
.summary{{display:grid;grid-template-columns:repeat(auto-fit,minmax(170px,1fr));gap:12px;margin:18px 0 10px}}
.coverline{{color:var(--muted);font-size:13px;margin:0 0 20px}}
.summary div{{background:#fff;border:1px solid var(--line);border-radius:14px;padding:16px}}
.summary b{{font-size:28px;display:block}}.summary span{{color:var(--muted)}}
.filters{{display:flex;gap:8px;flex-wrap:wrap;margin-bottom:18px}}
.filters button{{border:1px solid var(--line);background:#fff;border-radius:999px;padding:8px 12px;cursor:pointer}}
.filters button.active{{background:var(--accent);color:#fff;border-color:var(--accent)}}
.ncard{{background:#fff;border:1px solid var(--line);border-radius:18px;padding:22px;margin-bottom:14px;overflow-wrap:anywhere}}
.ncard>summary{{cursor:pointer;list-style:none}}
.ncard>summary::-webkit-details-marker{{display:none}}
.ncard[open]>summary{{border-bottom:1px solid var(--line);padding-bottom:14px;margin-bottom:4px}}
.gist{{color:var(--muted);margin-top:6px;font-size:13px}}
.nhead{{display:flex;justify-content:space-between;align-items:flex-start;gap:14px}}
.eyebrow{{text-transform:uppercase;letter-spacing:.08em;font-size:11px;color:var(--muted);font-weight:700}}
h2{{font-size:21px;margin:4px 0 0}}.full-title{{color:#454b55;margin:12px 0 16px}}
.badge{{white-space:nowrap;border-radius:999px;padding:6px 9px;font-size:12px;font-weight:700}}
.badge.ok{{color:var(--ok);background:var(--okbg)}}.badge.warn{{color:var(--warn);background:var(--warnbg)}}
.badge.bad{{color:var(--bad);background:var(--badbg)}}.badge.muted{{color:var(--muted);background:#f3f4f6}}
.meta{{display:grid;grid-template-columns:repeat(3,1fr);gap:10px;margin:12px 0}}
.meta div,.amend{{border:1px solid var(--line);border-radius:12px;padding:12px}}
.meta b,.amend b{{display:block;font-size:11px;text-transform:uppercase;letter-spacing:.05em;color:var(--muted);margin-bottom:4px}}
.news{{margin:12px 0 0;border:1px solid var(--warn);background:var(--warnbg);border-radius:12px;padding:12px 14px}}
.news h3{{margin:0 0 6px}}.news li b,.news li span{{display:block}}.news li span{{color:#454b55;font-size:13px}}
.news small{{display:block;margin-top:8px;color:var(--muted);font-size:12px}}
.news.calm{{border-color:var(--line);background:#fff}}
.history{{margin:10px 0 0;border:1px solid var(--line);border-radius:12px;padding:9px 12px}}
.history summary{{cursor:pointer;font-weight:700;font-size:13px}}
.twocol{{display:grid;grid-template-columns:1fr 1fr;gap:20px;margin-top:18px}}
h3{{font-size:14px;margin:0 0 8px}}ul{{margin:0;padding-left:19px}}li{{margin:5px 0}}
.usage li b,.usage li span{{display:block}}.usage li span{{color:var(--muted);font-size:13px}}
.source-row{{display:flex;justify-content:space-between;gap:16px;align-items:flex-start;
border-top:1px solid var(--line);padding-top:16px;margin-top:18px}}
.source-row>a{{font-weight:700;text-decoration:none}}.probe{{text-align:right;color:var(--muted)}}
.probe span,.probe small{{display:block}}.notes{{font-size:13px;color:var(--muted);margin:12px 0 0}}
.adminbar{{position:sticky;top:10px;z-index:5;display:flex;align-items:center;gap:10px;
background:#17191d;color:#fff;border-radius:12px;padding:12px 14px;margin-bottom:18px;
box-shadow:0 8px 30px rgba(0,0,0,.12)}}.adminbar button{{border:0;border-radius:8px;padding:9px 12px;cursor:pointer}}
#checkMsg{{font-size:13px;opacity:.8}}.foot{{color:var(--muted);font-size:13px;margin-top:26px}}
.hidden{{display:none!important}}
.nsection{{margin:0 0 26px}}.sechead{{font-size:20px;margin:6px 0 12px;cursor:default}}
.sechead span{{color:var(--muted);font-weight:400;font-size:15px;margin-left:6px}}
.seclead{{color:var(--muted);font-size:13px;margin:-4px 0 12px}}
.nsection[data-section="attention"] .sechead{{color:var(--warn)}}
details.history>summary{{cursor:pointer;color:var(--muted)}}
.impact{{display:inline-block;margin-top:8px;font-size:12px;font-weight:700;border-radius:999px;padding:3px 9px}}
.impact.money{{color:var(--ink);background:#eef2ff}}.impact.reference{{color:var(--muted);background:#f3f4f6}}
@media(max-width:760px){{.summary,.meta,.twocol{{grid-template-columns:1fr}}
.nhead,.source-row,.top{{display:block}}.badge{{display:inline-block;margin-top:10px}}
.probe{{text-align:left;margin-top:10px}}h1{{font-size:28px}}.adminbar{{position:static;display:block}}
.adminbar>*{{margin:4px 0;max-width:100%}}}}
</style></head><body><div class="shell">
<div class="brandbar"><a href="/" title="DevelopAid"><img src="/guide/assets/logo.webp" alt="ПЛАТО"></a><div class="brandline"></div></div>
<div class="top"><div class="brand">Нормативная база</div>
<a href="/">Вернуться в DevelopAid</a></div>
<h1>Нормативная документация движка</h1>
<p class="lead">Рабочая карта нормативных зависимостей: какая редакция учтена,
на какое правило или число она влияет и в каком модуле DevelopAid применяется.</p>
{adminbar}
{normative_parameters.render(_load_state().get("parameters", {}))}
<div class="summary">{tiles}</div>
<p class="coverline">{cover_line}</p>
<div class="filters"><button class="active" data-filter="all">Все</button>
{filters}</div>
<div id="cards">{cards}</div>
<p class="foot">«Реестр актуален на» — дата содержательной сверки карточки.
Кнопка администратора проверяет доступность и изменение источника, но не подменяет
юридическую проверку консолидированной редакции.</p>
{footer}</div>
<script>
document.querySelectorAll('.filters button').forEach(btn=>btn.addEventListener('click',()=>{{
 document.querySelectorAll('.filters button').forEach(x=>x.classList.remove('active'));
 btn.classList.add('active');const f=btn.dataset.filter;
 // Отбор по разделу: «Требует внимания» остаётся видным при любом отборе.
 document.querySelectorAll('.nsection').forEach(s=>s.classList.toggle('hidden',
  f!=='all'&&s.dataset.section!==f&&s.dataset.section!=='attention'));
 const h=document.querySelector('details.history');if(h&&f==='history')h.open=true;
}}));
async function checkAll(search){{
 const ids=['checkBtn','searchBtn'].map(i=>document.getElementById(i)).filter(Boolean);
 const m=document.getElementById('checkMsg');
 ids.forEach(b=>b.disabled=true);
 // Кнопка называет, что делает ИМЕННО она: «проверяю источники» на обеих
 // читалось бы как один и тот же вопрос, а вопроса два.
 m.textContent=search?'Спрашиваю открытые источники об отмене и редакциях…'
                     :'Сверяю ссылки реестра…';
 try{{const r=await fetch('/api/normatives/check'+(search?'?search=1':''),{{method:'POST'}});
 if(!r.ok){{
  // Ответ разбирают, зная, что он может быть не ответом: причина отказа
  // приезжает текстом, и «HTTP 503» вместо неё — поломка разбора, а не ответ.
  let why='HTTP '+r.status;
  try{{const t=await r.text();const j=JSON.parse(t);why=j.detail||why;}}catch(_){{}}
  throw new Error(why);
 }}
 m.textContent='Готово. Обновляю…';location.reload();}}
 catch(e){{m.textContent='Ошибка: '+e.message;ids.forEach(b=>b.disabled=false);}}
}}
</script></body></html>"""


def install(app: Any, core: Any) -> None:
    @app.get("/normatives", response_class=HTMLResponse, include_in_schema=False)
    @app.get("/normatives/", response_class=HTMLResponse, include_in_schema=False)
    async def normatives_page(request: Request) -> HTMLResponse:
        return HTMLResponse(_page(request, core), headers=_HEADERS)

    @app.get("/api/normatives", include_in_schema=False)
    def normatives_api() -> JSONResponse:
        state = _load_state()
        return JSONResponse(
            {"items": _merged_registry(), "last_run_at": state.get("last_run_at"),
             "inputs": normative_parameters.inventory(), "parameters": state.get("parameters", {})},
            headers=_HEADERS,
        )

    # Платон дочитывает находки поиска тем же маршрутом модели, что и в окне.
    global _ASK, _ENGINE
    _ENGINE = core
    if callable(getattr(core, "_openai_responses_request", None)):
        def _ask(payload: dict[str, Any]) -> str:
            return core._extract_openai_text(core._openai_responses_request(payload, 180.0))
        _ASK = _ask

    # Очередь находок забирает движок (`/internal/normatives/announcements`):
    # у него общая с ботом подпись, а до api.telegram.org с ядра не дойти.
    app.state.normatives_announcements_take = take_announcements
    app.state.normatives_delivery = announcement_delivery

    @app.get("/api/normatives/watch", include_in_schema=False)
    def normatives_watch() -> JSONResponse:
        """Состояние сторожа: измеримо со стороны, без ключа и без адресатов.

        «Молчащая проверка неотличима от отсутствующей» — счётчик молчания и
        отвечает на «мне ничего не пришло»: заходил ли сторож, когда, что
        нашёл и сколько находок ждёт бота.
        """
        return JSONResponse(watch_state(), headers=_HEADERS)

    @app.post("/api/normatives/check", include_in_schema=False)
    def normatives_check(request: Request, search: str = "") -> JSONResponse:
        """Проверка источников. `search=1` — платный вопрос об отмене акта.

        Вопроса два, и они разные: «страницу переписали?» отвечает отпечаток
        ссылки (бесплатно, каждый заход), «акт отменён или вышла новая
        редакция?» — поиск по открытым источникам, и он платный. Кнопка,
        обещавшая второе и делавшая первое, отвечала на не тот вопрос:
        владелец просил проверять, что документы «не получили изменений
        редакции или вовсе отменены», а отмену отпечаток не видит по
        построению — акт отменяют, не трогая нашу страницу.
        """
        if not _is_admin(request, core):
            raise HTTPException(status_code=403, detail="Только администратор DevelopAid")
        wanted = str(search or "").strip().lower() in {"1", "true", "yes", "on"}
        if wanted and _search_client() is None:
            # Отказ называет причину: молча пройдя без поиска, кнопка второй
            # раз пообещала бы ответ, которого не давала.
            raise HTTPException(
                status_code=503,
                detail="Поиск по открытым источникам не настроен — отмену акта спросить нечем.")
        return JSONResponse({"ok": True, "searched": wanted, **_run_check(search=wanted)},
                            headers=_HEADERS)

    # Проверка по расписанию: кнопка отвечает тому, кто открыл страницу, а
    # сообщение — тому, кто не открывал. Раз в сутки, воркеров два — работу
    # берёт один по возрасту состояния. Выключается NORMATIVES_WATCH=0;
    # расписание, зависящее от календаря, иначе срабатывает в прогоне тестов
    # ровно в тот день, когда его никто не ждёт.
    if os.getenv("NORMATIVES_WATCH", "1").strip() not in {"0", "false", "no"}:
        threading.Thread(target=_watch_loop, name="normatives-watch", daemon=True).start()


def _watch_due(hours: float, key: str = "last_run_at") -> bool:
    """Пора ли проверять. Пустое состояние — пора: мы ещё ни разу не смотрели."""
    stamp = str(_load_state().get(key) or "").strip()
    if not stamp:
        return True
    try:
        was = datetime.fromisoformat(stamp.replace("Z", "+00:00"))
    except Exception:
        return True
    return (datetime.now(timezone.utc) - was).total_seconds() >= hours * 3600.0


def _watch_loop() -> None:
    """Ссылку и открытые источники по умолчанию смотрим раз в сутки.

    Поиск платный, и вопросы у них разные: отпечаток отвечает «страницу
    переписали?», поиск — «что с актом стало». Второе меняется медленно, а
    стоит денег, поэтому и спрашивается реже.
    """
    hours = max(1.0, float(os.getenv("NORMATIVES_WATCH_HOURS", "24") or 24))
    search_hours = max(hours, float(os.getenv("NORMATIVES_SEARCH_HOURS", "24") or 24))
    while True:
        try:
            if _watch_due(hours):
                _run_check(search=_watch_due(search_hours, key="last_search_at"))
        except Exception as exc:                         # noqa: BLE001
            try:
                state = _load_state()
                state["last_attempt_at"] = _now_iso()
                state["last_error"] = f"{type(exc).__name__}: {exc}"[:500]
                _save_state(state)
            except (OSError, ValueError, KeyError):
                import logging
                logging.exception("Не удалось записать состояние обхода, повтор через 30 минут")
        time.sleep(1800)
