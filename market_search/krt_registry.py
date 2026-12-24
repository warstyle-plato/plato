"""Public Moscow KRT catalogue (krt.mos.ru) with a disk-backed snapshot.

The catalogue is discovery evidence, not a source of parcel geometry.  A
project is therefore resolved to an explicitly approximate geocoded point;
official decision geometry can be attached later without changing callers.
"""

from __future__ import annotations

import json
import re
import threading
import time
import sys
from dataclasses import asdict, dataclass, replace
from html.parser import HTMLParser
from pathlib import Path
from typing import Any, Callable, Iterable
from urllib.parse import urljoin

from krt_status import model_cohort, with_last_known_status
from .http import RemoteServiceError, fresh, load_json, request_bytes, save_json
from . import krt_catalogue_observation as _catalogue_observation
from .krt_requirements import (
    decision_intent,
    decision_search_urls,
    document_attachments_url,
    document_detail_url,
    is_planned_project,
    merge_decision_requirements,
    parse_decision_requirements,
    parse_project_requirements,
    pdf_text,
    select_pdf_attachment,
    select_project_decision,
)


BASE_URL = "https://api.krt.mos.ru"
CATALOGUE_URL = BASE_URL + "/projects/"
JINA_PREFIX = "https://r.jina.ai/"
CACHE_SCHEMA_VERSION = 3
# 4: срок реализации — полем `term` (число и пункт решения), а не обрывком фразы.
REQUIREMENTS_CACHE_SCHEMA_VERSION = 4
# Разбор карточки версионируется отдельно: он меняется чаще требований.
# Версия разбора карточки. Поднимается тогда и только тогда, когда меняется
# ОТВЕТ читателя на те же байты: прочитанное лежит на диске сутками, и без
# подъёма починка до прочитанных карточек не доезжает вовсе. 2 — карточка
# понесла свой ТЭП.
CARD_FACTS_SCHEMA_VERSION = 2
# ТЭП, вынутый из PDF проекта решения. Своя версия: разбор правится
# отдельно от разбора карточки, и общая версия обесценивала бы чужое.
# 2 — разбор научился слову перечня «включая» и перечню из нескольких строк.
# Подъём обязателен: у удачного чтения срок месяц, и без него починка до уже
# прочитанных решений не доехала бы вовсе — те же 20 площадок остались бы с
# пустым жильём при названных городом метрах.
DECISION_TEP_SCHEMA_VERSION = 2
# Обязательства из проекта решения: свой файл и своя версия схемы.
# 2: срок реализации — полем `term`; прежние разборы несли обрывок «…о КРТ «ул.».
DECISION_REQUIREMENTS_SCHEMA_VERSION = 2
# Лоты, привязанные к площадке. Считает их сервер, а хранились они только
# в памяти вкладки — и правило «живой лот сильнее публикации» работало
# ровно до перезагрузки.
TENDER_LOTS_SCHEMA_VERSION = 1
# 3 — разбор адреса перестал требовать двоеточия и слова «по»: снимок
# держит УЖЕ РАЗОБРАННЫЙ адрес, и без смены версии пять площадок ждали
# бы суток, чтобы их стало можно спросить.
DECISIONS_CACHE_SCHEMA_VERSION = 3
TENDERS_CACHE_SCHEMA_VERSION = 1
MAP_CACHE_SCHEMA_VERSION = 1
# Поля записи решения — по ним кэш поднимается обратно в объект.
_DECISION_FIELDS = ("id", "title", "url", "address", "okrug", "kind",
                    "published_at", "department")
_SPACE = re.compile(r"\s+")
_NUMBER = re.compile(r"[-+]?\d+(?:[.,]\d+)?")
# Слаг площадки бывает двух видов: каталожный («varshavskoe-shosse-37») и ключ
# площадки-решения («decision:349135220»). Двоеточие в нём законно: у площадки
# без карточки слага в реестре нет вовсе, и ключом ей служит номер документа.
# Образец стоит один на всех, потому что копии, знавшие только каталожный вид,
# отвечали «слаг площадки не задан» ровно там, где слаг задан.
_SITE_SLUG = re.compile(r"[a-zA-Z0-9_-]{2,180}|decision:\d{4,20}")


def is_site_slug(value: Any) -> bool:
    """Годится ли строка идентификатором площадки — каталожным или решением."""
    return bool(_SITE_SLUG.fullmatch(str(value or "").strip()))


def _map_name_key(value: Any) -> str:
    """Имя площадки как ключ: регистр, «ё» и знаки препинания не различают."""
    text = str(value or "").casefold().replace("ё", "е")
    return _SPACE.sub(" ", re.sub(r"[^0-9a-zа-я]+", " ", text)).strip()


# Сокращения адреса: список и карта портала пишут одно владение по-разному
# («Варшавское шоссе, вл. 37» и «Варшавское ш., влд. 37»), и точный ключ не
# совпадал — площадка уходила на геокодер, а на карте стояла чужая точка.
_ADDRESS_ABBREVIATIONS = (
    (r"\bшоссе\b", "ш"), (r"\bулица\b", "ул"), (r"\bпроспект\b", "пр"),
    (r"\bпр\s*кт\b", "пр"), (r"\bпереулок\b", "пер"), (r"\bнабережная\b", "наб"),
    (r"\bпроезд\b", "пр д"), (r"\bбульвар\b", "б р"), (r"\bплощадь\b", "пл"),
    (r"\bвладение\b", "вл"), (r"\bвлд\b", "вл"), (r"\bдом\b", "д"),
    (r"\bкорпус\b", "к"), (r"\bкорп\b", "к"), (r"\bстроение\b", "стр"),
)


def _address_key(value: Any) -> str:
    """Ключ адреса без разницы в сокращениях."""
    key = _map_name_key(value)
    for pattern, short in _ADDRESS_ABBREVIATIONS:
        key = re.sub(pattern, short, key)
    return _SPACE.sub(" ", key).strip()


def _address_parts(value: Any) -> list[str]:
    """Составное имя «адрес, вл. N, адрес, вл. M» — по одному адресу.

    Портал склеивает несколько владений в одно имя площадки; часть разделяет
    запятой, а внутри одного адреса запятая стоит перед номером владения.
    Поэтому режем по запятым и склеиваем «улица + номер» обратно.
    """
    pieces = [piece.strip() for piece in str(value or "").split(",") if piece.strip()]
    parts: list[str] = []
    for piece in pieces:
        # Продолжение предыдущего адреса — указатель владения («вл. 8») либо
        # ГОЛОЕ ЧИСЛО: «стр. 1, 2» и «вл. 4, 6» — это одно владение с двумя
        # строениями, а не второй адрес. Пока голое число становилось своей
        # частью, оно ловило что угодно: «Большой Тишинский пер., влд. 8,
        # стр. 1,2» совпадало по части «2» с «Генерала Алексеева пр-т … 4801
        # пр-д, вл. 4, стр. 1, 2» в Зеленограде — 28 км от места, и контур
        # чужой площадки стоял в карточке под подписью «официальный полигон».
        # Та же ошибка, что у одинокой цифры в разборе публикаций.
        continuation = re.match(
            r"^(вл\.?|влд\.?|владение|д\.?|дом|стр\.?|к\.?|корп\.?|корпус)\s*\S", piece, re.I)
        bare_number = re.fullmatch(r"\d+[а-яa-z]?(?:/\d+[а-яa-z]?)?", piece, re.I)
        if parts and (continuation or bare_number):
            parts[-1] = parts[-1] + ", " + piece
        else:
            parts.append(piece)
    # Ключом совпадения работает только та часть, где названо МЕСТО: слово
    # длиной от трёх букв. «№17» или «2» местом не являются, и совпадение по
    # ним — совпадение по букве, а не по адресу.
    return [_address_key(part) for part in parts
            if _address_key(part) and re.search(r"[а-яёa-z]{3,}", _address_key(part))]


def _map_match(sites: list[dict[str, Any]], clean: str, name: str = "",
               project: dict[str, Any] | None = None) -> dict[str, Any]:
    """Найти площадку в записях файла карты — слагом, именем, адресом, паспортом.

    Правило совпадения одно на обе поверхности: карточка спрашивает про одну
    площадку, обзорная карта — про все 268 сразу, и второе правило разошлось
    бы с первым молча: одна площадка была бы «в файле» на карточке и «нет в
    файле» на карте, обе поверхности выглядели бы верными.
    """
    for site in sites:
        if str(site.get("slug") or "") == clean:
            return {"site": dict(site), "problem": "", "matched": "slug"}
    wanted = _map_name_key(name)
    if wanted:
        for site in sites:
            if _map_name_key(site.get("name")) == wanted:
                return {"site": dict(site), "problem": "", "matched": "name"}
    # Имя одно, записано по-разному: сокращения адреса и составные имена
    # из нескольких владений. У Варшавского ш., вл. 37 имя списка — два
    # адреса через запятую, и точный ключ не совпадал ни с чем (владелец,
    # 03.09.2026: «почему у него единственного нет верного контура»).
    wanted_key = _address_key(name)
    wanted_parts = set(_address_parts(name))
    if wanted_key:
        for site in sites:
            site_key = _address_key(site.get("name"))
            site_parts = set(_address_parts(site.get("name")))
            if site_key == wanted_key or (wanted_parts and site_parts & wanted_parts):
                return {"site": dict(site), "problem": "", "matched": "address"}
    # Последний ключ — паспорт: район, площадь и жилой объём в обоих
    # источниках из одного реестра.
    if project:
        twins = [site for site in sites if _same_territory(site, project)]
        if len(twins) == 1:
            return {"site": dict(twins[0]), "problem": "", "matched": "passport"}
    return {"site": None,
            "problem": f"площадки нет в файле карты реестра ({len(sites)} площадок)"}


def _same_territory(site: dict[str, Any], project: dict[str, Any]) -> bool:
    """Одна площадка по паспорту: район, площадь и жилой объём совпали.

    Имя у списка и у карты может расходиться, а ТЭП в обоих источниках один и
    тот же реестр: совпадение трёх паспортных чисел — не совпадение по
    случайности.
    """
    def num(item: dict[str, Any], key: str) -> float | None:
        try:
            value = float(item.get(key) or 0.0)
        except (TypeError, ValueError):
            return None
        return value if value > 0 else None

    district = _map_name_key(site.get("district"))
    if district and _map_name_key(project.get("district")) and \
            district != _map_name_key(project.get("district")):
        return False
    area, area_p = num(site, "area_ha"), num(project, "area_ha")
    housing, housing_p = num(site, "housing_gfa_sqm"), num(project, "housing_gfa_sqm")
    if not (area and area_p and housing and housing_p):
        return False
    return abs(area - area_p) <= 0.02 * max(area, area_p) and \
        abs(housing - housing_p) <= 0.01 * max(housing, housing_p)


@dataclass(frozen=True)
class KrtTerritory:
    slug: str
    name: str
    url: str
    area_ha: float | None = None
    okrug: str | None = None
    district: str | None = None
    status: str | None = None
    last_known_status_kind: str = ""
    model_status_conflict: bool = False
    total_gfa_sqm: float | None = None
    housing_gfa_sqm: float | None = None
    nonresidential_gfa_sqm: float | None = None
    business_gfa_sqm: float | None = None
    jobs: float | None = None
    source: str = "krt.mos.ru"
    # Чем карточка не разобралась. Пустая строка — разобралась.
    parse_problem: str = ""

    @property
    def query(self) -> str:
        return "krt:" + self.slug

    @property
    def geocode_query(self) -> str:
        return ", ".join(filter(None, ("Москва", self.district, self.name)))

    def to_dict(self) -> dict[str, Any]:
        return {**asdict(self), "query": self.query, "geocode_query": self.geocode_query,
                "geometry_status": "not_published_in_catalogue"}


class _CatalogueParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.rows: list[tuple[str, str, list[str]]] = []
        self._slug: str | None = None
        self._name = ""
        self._parts: list[str] = []
        self._capture_link = False
        self.next_url: str | None = None

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        values = dict(attrs)
        href = values.get("href") or ""
        classes = values.get("class") or ""
        if tag == "a" and re.fullmatch(r"/projects/[^/?#]+/?", href):
            slug = href.rstrip("/").rsplit("/", 1)[-1]
            if self._slug and slug != self._slug:
                self._flush()
            self._slug = slug
            self._capture_link = True
        if "show_more" in classes and values.get("data-url"):
            self.next_url = urljoin(BASE_URL, values["data-url"] or "")

    def handle_endtag(self, tag: str) -> None:
        if tag == "a":
            self._capture_link = False

    def handle_data(self, data: str) -> None:
        text = _SPACE.sub(" ", data).strip()
        if not text or not self._slug:
            return
        if self._capture_link and text.lower() != "подробнее" and not self._name:
            self._name = text
        elif ":" in text:
            self._parts.append(text)

    def close(self) -> None:
        super().close()
        self._flush()

    def _flush(self) -> None:
        if self._slug and self._name:
            self.rows.append((self._slug, self._name, list(dict.fromkeys(self._parts))))
        self._slug, self._name, self._parts = None, "", []


def _number(text: str) -> float | None:
    found = _NUMBER.search(text.replace(" ", ""))
    return float(found.group(0).replace(",", ".")) if found else None


# Округа Москвы так, как их пишет сам каталог: ТАО и НАО там раздельно.
#
# Регистр каталог держит как придётся: Зеленоградский он пишет и «ЗелАО», и
# «ЗелАо». Пока набор сравнивался буква в букву, пять верно разобранных строк
# из восьми объявленных «неразобранными» (снимок прода 05.09.2026) стояли на
# экране с пометкой о съезде — а кричащая зря проверка хуже отсутствующей, её
# перестают читать. Сравнение идёт по свёрнутому регистру; список остаётся
# списком имён, а не образцом.
_OKRUGS = frozenset((
    "ЦАО", "САО", "СВАО", "ВАО", "ЮВАО", "ЮАО", "ЮЗАО", "ЗАО", "СЗАО",
    "ЗелАО", "ТАО", "НАО", "ТиНАО",
))
_OKRUGS_FOLDED = frozenset(name.casefold() for name in _OKRUGS)


def parse_problem(row: KrtTerritory) -> str:
    """Чем разбор карточки не сошёлся сам с собой.

    Значения карточек иногда съезжают на поле: у «2-й Звенигородской» округом
    стал «Планируемый», статусом — хвост адреса «влд. 13», а общий объём вышел
    350 м² при жилье 27 580 (снимок прода, 31.08.2026). Такая строка молча
    доезжала до каталога, до балла и до экрана — и там пропадала, потому что
    её «округ» не проходит ни один флажок.

    Разбор проверяется тем, что известно о нём самом: округ из набора, статус
    из двух, общий объём не меньше жилого. Проверка не чинит съезд — она не
    даёт выдать неразобранное за разобранное.
    """
    problems: list[str] = []
    okrug = (row.okrug or "").strip()
    if okrug and okrug.casefold() not in _OKRUGS_FOLDED:
        problems.append(f"округ «{okrug}» не из московских")
    status = (row.status or "").strip().casefold()
    if status and "планируем" not in status and "реализац" not in status:
        problems.append(f"статус «{row.status}» не опознан")
    total, housing = row.total_gfa_sqm, row.housing_gfa_sqm
    if total is not None and housing is not None and total < housing:
        problems.append("общий объём меньше жилого")
    return "; ".join(problems)


def _checked(row: KrtTerritory) -> KrtTerritory:
    """Строка каталога несёт свой диагноз с собой, а не теряет его по дороге.

    Поле ставится ВСЕГДА, в том числе пустым: диагноз — это ответ правила о
    полях самой строки, и правило меняется чаще, чем обходится каталог. Пока
    прежнее значение оставалось нетронутым, правка правила действовала только
    после следующего обхода — на проде это сутки, — и «пять ложных тревог
    сняты» читалось на экране как «ничего не изменилось».
    """
    history = with_last_known_status(row.to_dict())
    return replace(row, parse_problem=parse_problem(row),
                   last_known_status_kind=str(history.get("last_known_status_kind") or ""))


def tep_from_fields(fields: dict[str, str]) -> dict[str, float | None]:
    """Какая подпись города какая величина — один ответ на все поверхности.

    Подписи у плитки списка и у карточки проекта одни и те же, кроме единицы
    в имени площади («Площадь» против «Площадь, га»), поэтому имя режется по
    запятой. Второй такой карты не заводим: разойдись она, одна поверхность
    читала бы «общественно-деловое назначение», а соседняя молчала бы о нём,
    и обе выглядели бы прочитанными.
    """
    flat = {str(key).split(",", 1)[0].strip().lower(): value
            for key, value in (fields or {}).items()}
    return {
        "area_ha": _number(flat.get("площадь", "")),
        "total_gfa_sqm": _number(flat.get("общий объем застройки", "")),
        "housing_gfa_sqm": _number(flat.get("жилое назначение", "")),
        "nonresidential_gfa_sqm": _number(flat.get("нежилое назначение", "")),
        "business_gfa_sqm": _number(flat.get("общественно-деловое назначение", "")),
        "jobs": _number(flat.get("прирост рабочих мест", "")),
    }


def parse_catalogue(html: str) -> tuple[list[KrtTerritory], str | None]:
    parser = _CatalogueParser()
    parser.feed(html)
    parser.close()
    rows: list[KrtTerritory] = []
    for slug, name, parts in parser.rows:
        fields = {p.split(":", 1)[0].strip().lower(): p.split(":", 1)[1].strip() for p in parts}
        rows.append(_checked(KrtTerritory(
            slug=slug, name=name, url=f"{BASE_URL}/projects/{slug}",
            okrug=fields.get("округ"), district=fields.get("район"), status=fields.get("статус"),
            **tep_from_fields(fields),
        )))
    return rows, parser.next_url


_MARKDOWN_CARD = re.compile(
    r"\[([^\]\n]+?)\s*Подробнее\]\(https?://(?:api\.)?krt\.mos\.ru/projects/([^/?#)]+)\)"
)


def parse_catalogue_markdown(markdown: str) -> list[KrtTerritory]:
    """Parse the official page as rendered by the read-only transport fallback."""
    matches = list(_MARKDOWN_CARD.finditer(markdown))
    rows: list[KrtTerritory] = []
    for index, match in enumerate(matches):
        end = matches[index + 1].start() if index + 1 < len(matches) else len(markdown)
        block = markdown[match.end():end]
        fields: dict[str, str] = {}
        for line in block.splitlines():
            text = _SPACE.sub(" ", line).strip().strip("*")
            if ":" in text:
                key, value = text.split(":", 1)
                fields[key.strip().lower()] = value.strip()
        slug, name = match.group(2), match.group(1).strip()
        rows.append(_checked(KrtTerritory(
            slug=slug, name=name, url=f"{BASE_URL}/projects/{slug}",
            okrug=fields.get("округ"), district=fields.get("район"), status=fields.get("статус"),
            **tep_from_fields(fields),
        )))
    return rows


class KrtRegistry:
    def __init__(self, data_dir: Path, *, fetch: Callable[[str], bytes] | None = None) -> None:
        self.path = Path(data_dir) / "krt" / "catalogue.json"
        self.requirements_dir = Path(data_dir) / "krt" / "requirements"
        # Решения о КРТ на mos.ru — вход со стороны документа. Каталог отвечает
        # на «какие площадки город показывает», решения — на «о каких он принял
        # решение», и это разные множества.
        self.decisions_path = Path(data_dir) / "krt" / "decisions.json"
        self.tenders_path = Path(data_dir) / "krt" / "tender_orders.json"
        self.map_path = Path(data_dir) / "krt" / "map_dataset.json"
        # Разобранная карточка каталога: застройщик и реновация. Лежит рядом с
        # требованиями и по тому же правилу — хранится разобранное, не страница.
        self.card_facts_dir = Path(data_dir) / "krt" / "cards"
        # ТЭП из PDF проекта решения — единственные цифры площадки, у которой
        # карточки в каталоге ещё нет. Хранится разобранное, а не документ: 298
        # решений × полтора мегабайта PDF — это диск, который у нас уже
        # кончался молча.
        self.decision_tep_dir = Path(data_dir) / "krt" / "decision_tep"
        # Обязательства из того же PDF: снос, расселение, городские нужды,
        # названные городом соцобъекты. Лежат отдельно от ТЭП намеренно —
        # ТЭП прочитан у 361 решения, и общая версия схемы заставила бы
        # перечитать их все ради поля, которое нужно тем 29, где есть жильё.
        self.decision_requirements_dir = Path(data_dir) / "krt" / "decision_requirements"
        # Контур площадки, собранный из участков ЕГРН по перечню проекта
        # решения, — для тех, кого нет в файле карты реестра. Участки ЕГРН не
        # двигаются, поэтому срок неделя; неответ ЕГРН помнится полчаса.
        self.outline_dir = Path(data_dir) / "krt" / "outlines"
        self.outline_ttl_seconds = 7 * 24 * 60 * 60
        # Отказ помнится полчаса: см. `card_facts`.
        self.card_facts_failure_ttl_seconds = 30 * 60
        self.tender_links_path = Path(data_dir) / "krt" / "tender_links.json"
        # Лоты по площадкам: то, что посчитал маршрут, переживает вкладку.
        self.tender_lots_path = Path(data_dir) / "krt" / "tender_lots.json"
        self.fetch = fetch or (lambda url: request_bytes(url, timeout=15, retries=1))
        self.ttl_seconds = 24 * 60 * 60
        self._refreshing = False
        self._refresh_lock = threading.Lock()
        self._decisions_refreshing = False
        self._decisions_lock = threading.Lock()
        self._cards_filling = False
        self._outline_fill_lock = threading.Lock()
        self._outline_filling = False
        self._cards_lock = threading.Lock()
        self._tep_filling = False
        self._tep_lock = threading.Lock()
        self._outlines_filling = False
        self._outlines_lock = threading.Lock()

    def projects(self, *, refresh: bool = False, max_pages: int = 100) -> list[KrtTerritory]:
        cached = load_json(self.path)
        if (self._cache_current(cached) and not refresh and fresh(self.path, self.ttl_seconds)
                and cached.get("complete", True)):
            return self._decode(cached)
        observation = _catalogue_observation.start(self.path, bool(cached))
        try:
            return self._projects_walk(cached, max_pages, observation)
        finally:
            _catalogue_observation.note(observation, 'finish', sys.exc_info()[1])

    def _projects_walk(self, cached, max_pages, observation):
        rows: list[KrtTerritory] = []
        previous_rows = cached.get("projects") if isinstance(cached, dict) else None
        previous_statuses = {
            str(raw["slug"]): with_last_known_status(raw)
            for raw in (previous_rows if isinstance(previous_rows, list) else [])
            if isinstance(raw, dict) and raw.get("slug")
        }
        seen_urls: set[str] = set()
        seen_rows: set[tuple[str, str]] = set()

        def unseen(page: list[KrtTerritory]) -> list[KrtTerritory]:
            out = []
            for row in page:
                signature = (row.slug, str(row.status or ""))
                if signature not in seen_rows:
                    out.append(row)
                    seen_rows.add(signature)
            return out
        # Есть ли на диске ПОЛНЫЙ снимок. Пока этого вопроса не было, каждая
        # прочитанная страница переписывала файл усечённым списком: посреди
        # обхода каталог на экране падал с 282 строк до 84, а площадки, чьи
        # карточки ещё не дочитаны, вставали строками «карточки нет» — то есть
        # наш пробел чтения показывался ответом источника. Недособранный обход
        # прежний полный снимок не трогает; он пишется только там, где полного
        # снимка нет вовсе — на первом в жизни обходе, где «пусто» хуже
        # неполного.
        had_complete = bool(self._cache_current(cached)
                            and cached.get("complete")
                            and cached.get("projects"))

        def persist(*, complete: bool) -> None:
            if not rows:
                return
            # Persist the source's last recognized state independently of any
            # model run. A confirmed planned transition must not be forgotten
            # just because the next catalogue refresh has an unparsed value.
            rows[:] = [replace(row, last_known_status_kind=str(
                with_last_known_status(row.to_dict(), previous_statuses.get(row.slug))
                .get("last_known_status_kind") or "")) for row in rows]
            flags = model_cohort([row.to_dict() for row in rows])
            rows[:] = [replace(row, model_status_conflict=bool(flag.get("model_status_conflict")))
                       for row, flag in zip(rows, flags)]
            if not complete and had_complete:
                return
            payload = {
                "schema_version": CACHE_SCHEMA_VERSION,
                "source": CATALOGUE_URL, "retrieved_at": int(time.time()),
                "complete": complete, "projects": [row.to_dict() for row in rows],
            }
            if observation is None:
                save_json(self.path, payload)
            else:
                saved = {}
                returned = False
                try:
                    save_json(self.path, payload, _saved_receipt=saved)
                    returned = True
                finally:
                    replaced = saved.pop('_replaced', False)
                    if returned or replaced:
                        _catalogue_observation.note(observation, 'wrote', saved)

        # The official host is primary. It occasionally drops all TCP traffic;
        # failure then switches the public catalogue only to a read-only page
        # renderer. User requests never wait for either path (see catalogue()).
        direct_complete = False
        try:
            url = CATALOGUE_URL
            for page_ordinal in range(max_pages):
                if not url or url in seen_urls:
                    direct_complete = True
                    break
                seen_urls.add(url)
                with _catalogue_observation.fetch_scope(observation, 'official', page_ordinal + 1) as observed:
                    body = self.fetch(url)
                    _catalogue_observation.note(observed, 'stage', 'decode')
                    document = body.decode("utf-8", errors="replace")
                    _catalogue_observation.note(observed, 'decoded')
                    _catalogue_observation.note(observed, 'stage', 'parse')
                    page, url = parse_catalogue(document)
                    _catalogue_observation.note(observed, 'parsed', len(page))
                    if not page:
                        # Неразобранная страница — не конец каталога. Конец
                        # объявляет сам сайт отсутствием ссылки «показать ещё»;
                        # пустой разбор посреди обхода значит, что страница не
                        # прочиталась, и помечать усечённый список полным нельзя.
                        break
                    new_rows = unseen(page)
                    rows.extend(new_rows)
                    _catalogue_observation.note(observed, 'contributed', len(new_rows))
                    persist(complete=False)
        except (RemoteServiceError, OSError, UnicodeError):
            pass
        if rows and direct_complete:
            persist(complete=True)
            _catalogue_observation.note(observation, 'returned', len(rows), 'existing_direct_termination')
            return rows

        # The renderer preserves the official page text and links. Pagination
        # has no reliable final-page marker, so a repeated page is the stop.
        try:
            previous: list[tuple[str, str]] | None = None
            for page_number in range(1, max_pages + 1):
                suffix = "" if page_number == 1 else f"?PAGEN_1={page_number}"
                with _catalogue_observation.fetch_scope(observation, 'renderer', page_number) as observed:
                    body = self.fetch(JINA_PREFIX + CATALOGUE_URL + suffix)
                    _catalogue_observation.note(observed, 'stage', 'decode')
                    document = body.decode("utf-8", errors="replace")
                    _catalogue_observation.note(observed, 'decoded')
                    _catalogue_observation.note(observed, 'stage', 'parse')
                    page = parse_catalogue_markdown(document)
                    _catalogue_observation.note(observed, 'parsed', len(page))
                    page_keys: list[tuple[str, str]] = [(row.slug, str(row.status or "")) for row in page]
                    # Конец — повтор предыдущей страницы, а не «нет новых
                    # площадок». Прямой путь мог оборваться на середине, и тогда
                    # первая же страница запасного состоит из уже прочитанных:
                    # обход останавливался на ней и объявлял усечённый список
                    # полным. Пустая первая страница — отказ рендерера, а не конец.
                    if page_keys and previous is not None and page_keys == previous:
                        _catalogue_observation.note(observed, 'contributed', 0)
                        persist(complete=True)
                        _catalogue_observation.note(observation, 'returned', len(rows), 'existing_renderer_repeated_page')
                        return rows
                    if not page:
                        if previous is None:
                            break
                        persist(complete=True)
                        _catalogue_observation.note(observation, 'returned', len(rows), 'existing_renderer_empty_page')
                        return rows
                    previous = page_keys
                    new_rows = unseen(page)
                    rows.extend(new_rows)
                    _catalogue_observation.note(observed, 'contributed', len(new_rows))
                    persist(complete=False)
        except (RemoteServiceError, OSError, UnicodeError):
            pass
        persist(complete=False)
        result = rows or (self._decode(cached) if cached else [])
        _catalogue_observation.note(observation, 'returned', len(result),
            'prior_cache_retained' if not rows and cached else 'loop_limit_or_partial')
        return result

    @staticmethod
    def _decode(payload: Any) -> list[KrtTerritory]:
        out = []
        for raw in (payload or {}).get("projects", []):
            clean = {key: raw.get(key) for key in KrtTerritory.__dataclass_fields__}
            try:
                # Снимок хранит поля источника, а диагноз считается при чтении:
                # хранимый — это вторая копия ответа, которая расходится с
                # правилом ровно до следующего обхода.
                out.append(_checked(KrtTerritory(**clean)))
            except (TypeError, ValueError):
                continue
        flags = model_cohort([row.to_dict() for row in out])
        return [replace(row, model_status_conflict=bool(flag.get("model_status_conflict")))
                for row, flag in zip(out, flags)]

    @staticmethod
    def _cache_current(payload: Any) -> bool:
        return bool(
            isinstance(payload, dict)
            and payload.get("schema_version") == CACHE_SCHEMA_VERSION
        )

    def find(self, query: str) -> dict[str, Any] | None:
        text = _SPACE.sub(" ", str(query or "")).strip()
        slug = text[4:] if text.lower().startswith("krt:") else None
        low = text.casefold()
        if slug and slug.startswith("decision:"):
            # Площадка-решение: карточки в каталоге у неё нет, и по каталогу
            # она не найдётся никогда. Пока это не было сказано здесь, ключ
            # `krt:decision:…` доходил до геокодера как адрес человека, а
            # экономика такой площадки не считалась вовсе: отчёт отказывал
            # раньше, чем что-то посчитал.
            return self.find_decision(slug[len("decision:"):])
        cached = load_json(self.path)
        rows = self._decode(cached) if cached else []
        if (not self._cache_current(cached) or not fresh(self.path, self.ttl_seconds)
                or not cached.get("complete", True)):
            self.refresh_in_background()
        for item in rows:
            if (slug and item.slug == slug) or (not slug and item.name.casefold() == low):
                return item.to_dict()
        return None

    def find_decision(self, document_id: str) -> dict[str, Any] | None:
        """Площадка по номеру её проекта решения — с диска, без сети.

        Читается снимок решений, а не разложение `decisions()`: то зовёт
        каталог и сверяет два списка, а здесь нужен один адрес. Разбор
        субъекта зовут из отчёта, и поход в источник оттуда — минуты чужого
        ожидания.

        Имя площадки — её адрес из заголовка решения: им её и ищут. Адреса
        нет — нет и площадки: заголовок «Проект решения о комплексном
        развитии территории» опознаёт документ, а не место, и геокодер по
        нему поставил бы точку куда угодно.
        """
        clean = str(document_id or "").strip()
        if not re.fullmatch(r"\d{4,20}", clean):
            return None
        cached = load_json(self.decisions_path)
        if not isinstance(cached, dict):
            return None
        for one in (cached.get("all") or []):
            if str(one.get("id") or "") != clean:
                continue
            address = " ".join(str(one.get("address") or "").split())
            if not address:
                return None
            okrug = str(one.get("okrug") or "").strip()
            return {
                "slug": "decision:" + clean,
                "name": address,
                "url": one.get("url") or "",
                "okrug": okrug or None,
                "district": None,
                "status": None,
                "query": "krt:decision:" + clean,
                # Округ районом не подменяем: он вшестеро крупнее, и точка по
                # нему стояла бы в чужом квартале с уверенным видом. Адрес
                # решения — единственное, чем эта площадка опознаётся.
                "geocode_query": f"Москва, {address}",
                "source": "mos.ru: проект решения о КРТ",
                "geometry_status": "not_published_in_catalogue",
                "no_card": True,
                # Признак адреса обязателен: маршруты площадки-решения читают
                # ИМЕННО его («нет адреса — точку не поставить»), а не имя.
                # Здесь адрес есть по построению — запись без него не
                # возвращается вовсе (`if not address: return None`), — но
                # ключа в словаре не было, и гейт читал отсутствующее поле как
                # «адреса нет». Карта отказывала у ВСЕХ 247 площадок-решений
                # (замер прода 07.09.2026: шесть слагов подряд, у каждого
                # адрес в заголовке), и надпись винила документ города за наш
                # пропущенный ключ. Второй сборщик той же строки
                # (`_krt_decision_rows_built`) поле кладёт — и до него дело не
                # доходило: `find` отвечает первой.
                "address_known": True,
                "draft_decision_at": one.get("published_at") or 0,
                "draft_decision_url": one.get("url") or "",
            }
        return None

    def suggest(self, query: str, limit: int = 8) -> list[dict[str, Any]]:
        needle = _SPACE.sub(" ", str(query or "")).strip().casefold()
        if len(needle) < 2:
            return []
        cached = load_json(self.path)
        rows = self._decode(cached) if cached else []
        if (not self._cache_current(cached) or not fresh(self.path, self.ttl_seconds)
                or not cached.get("complete", True)):
            self.refresh_in_background()
        ranked = [row for row in rows if needle in row.name.casefold()
                  or needle in (row.district or "").casefold()]
        ranked.sort(key=lambda row: (not row.name.casefold().startswith(needle), row.name))
        return [row.to_dict() for row in ranked[:limit]]

    def catalogue(self, *, refresh: bool = False) -> list[dict[str, Any]]:
        """Return the snapshot immediately; all network work stays off-thread.

        `refresh` — это нажатая человеком кнопка, и она обязана значить обход
        источника. Прежде обход начинался только у ПРОСРОЧЕННОГО снимка, и
        «Обновить каталог» на суточном сроке не читал ничего: страница
        перерисовывала тот же файл, а новая площадка ждала своего часа
        («Так я жал обновить, значит вручную не обновляется каталог?» —
        владелец, 04.09.2026). Кнопка, которая ничего не делает, хуже
        отсутствующей: по ней судят, что источник пуст.
        """
        cached = load_json(self.path)
        rows = self._decode(cached) if cached else []
        if (refresh or not self._cache_current(cached)
                or not fresh(self.path, self.ttl_seconds)
                or not cached.get("complete", True)):
            self.refresh_in_background()
        return [row.to_dict() for row in rows]

    def card_facts(self, slug: str, *, refresh: bool = False) -> dict[str, Any]:
        """Что говорит сама карточка: застройщик и реновация.

        Официальный источник и бесплатный — ни поиска, ни его квоты. Поэтому он
        идёт первым, а публикации остаются вторым слоем: у планируемой площадки
        застройщика ещё нет, и карточка о нём честно молчит.

        Читается для ЛЮБОГО статуса, в отличие от требований: решение читают
        только у планируемых, а имя застройщика ценно как раз у тех, кто уже в
        реализации — оно отвечает «войти нельзя и вот кто вошёл».
        """
        from . import krt_card_facts

        clean = str(slug or "").strip()
        if not re.fullmatch(r"[a-zA-Z0-9_-]{2,180}", clean):
            return {"available": False, "reason": "Неверный идентификатор площадки"}
        path = self.card_facts_dir / f"{clean}.json"
        cached = load_json(path)
        if (not refresh and isinstance(cached, dict)
                and cached.get("schema_version") == CARD_FACTS_SCHEMA_VERSION):
            # У отказа свой, короткий срок: он про минуту, когда источник не
            # ответил, а не про сутки. Держать его сутками значило бы выдать
            # разовый сбой за свойство площадки; не держать вовсе — стучаться
            # в город при каждом открытии каталога.
            ttl = (self.ttl_seconds if cached.get("available")
                   else self.card_facts_failure_ttl_seconds)
            if fresh(path, ttl):
                return cached
        url = f"{BASE_URL}/projects/{clean}"
        try:
            page = self.fetch(url).decode("utf-8", errors="replace")
        except Exception as exc:  # noqa: BLE001
            # Не ответила карточка — это «не спросили», а не «застройщика нет».
            # Отказ ЗАПИСЫВАЕТСЯ, и это важнее, чем кажется: прежде он не
            # сохранялся вовсе, поэтому неотвечающая карточка не становилась
            # «известной» никогда — фоновой добор перечитывал её при каждом
            # открытии каталога, а посчитать, что не отвечает НИ ОДНА, было
            # нечем. Общая причина (просроченный корень, смена адреса) выглядела
            # на экране ровно как «реновации тут нет».
            failure = {"available": False, "slug": clean, "source_url": url,
                       "schema_version": CARD_FACTS_SCHEMA_VERSION,
                       "checked_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                       "reason": f"{type(exc).__name__}: {exc}"}
            save_json(path, failure)
            return failure
        out = krt_card_facts.parse(page)
        # ТЭП карточки — второй ответ города о той же площадке, и он часто НЕ
        # равен плитке списка, по которой собран каталог: у «Дербеневской ул.
        # тер. 2» плитка даёт 153 320 м² и ОДН 14 400, карточка — 358 100 без
        # ОДН (замер 20.09.2026). Величины из подписей собирает общая карта, а
        # выбирать между двумя числами города мы не вправе — их сверяет и
        # называет вызывающий.
        out["tep"] = tep_from_fields(out.pop("tep_fields", {}) or {})
        out.update({"schema_version": CARD_FACTS_SCHEMA_VERSION, "available": True,
                    "slug": clean, "source_url": url})
        save_json(path, out)
        return out

    def card_facts_known(self, slugs: list[str] | tuple[str, ...]) -> dict[str, dict[str, Any]]:
        """Что о карточках УЖЕ прочитано — с диска, без единого запроса.

        Карточка называет застройщика бесплатно, а читалась она только в
        платном прогоне каталога: пока прогона не было, колонка занятости
        пустовала у всех подряд, и «мы не спрашивали» читалось как «оператора
        нет» (владелец, 01.09.2026: «где очевидно что КРТ уже с оператором —
        ничего не стоит»). Бесплатный официальный источник не должен зависеть
        от платного.

        Здесь именно ЗНАЕМ, а не спрашиваем: маршрут каталога не имеет права
        ходить в сеть 263 раза, пока человек ждёт ответа.
        """
        out: dict[str, dict[str, Any]] = {}
        for slug in slugs:
            clean = str(slug or "").strip()
            if not re.fullmatch(r"[a-zA-Z0-9_-]{2,180}", clean):
                continue
            cached = load_json(self.card_facts_dir / f"{clean}.json")
            if (isinstance(cached, dict)
                    and cached.get("schema_version") == CARD_FACTS_SCHEMA_VERSION):
                out[clean] = cached
        return out

    def card_facts_coverage(self, slugs: list[str] | tuple[str, ...]) -> dict[str, Any]:
        """Сколько карточек города прочитано, сколько не ответило и почему.

        Молчащая проверка неотличима от отсутствующей: фоновой добор ловит
        отказ каждой карточки по отдельности и читает дальше — «не ответила
        одна, остальные читаем», — и когда не отвечает НИ ОДНА, на экране это
        выглядит как «реновации и застройщика тут нет». Общая причина (корень
        сертификата, смена адреса) обязана быть названа один раз и вслух.
        """
        read = failed = unknown = 0
        reasons: dict[str, int] = {}
        for slug in slugs:
            clean = str(slug or "").strip()
            if not re.fullmatch(r"[a-zA-Z0-9_-]{2,180}", clean):
                continue
            cached = load_json(self.card_facts_dir / f"{clean}.json")
            if not (isinstance(cached, dict)
                    and cached.get("schema_version") == CARD_FACTS_SCHEMA_VERSION):
                unknown += 1
                continue
            if cached.get("available"):
                read += 1
                continue
            failed += 1
            # Причина сворачивается до вида ошибки: двести строк с разными
            # адресами внутри — это одна причина, а не двести.
            reason = str(cached.get("reason") or "источник не ответил")
            short = reason.split(":")[0].strip() or reason
            reasons[short] = reasons.get(short, 0) + 1
        return {
            "read": read, "failed": failed, "unknown": unknown,
            "reasons": dict(sorted(reasons.items(), key=lambda pair: -pair[1])),
        }

    def _card_facts_stale(self, slug: str) -> bool:
        """Дочитать надо и то, что прочитано ПРЕЖНИМ читателем.

        Свежесть файла на этот вопрос не отвечает: разбор карточки меняется
        чаще, чем сутки срока, и запись вчерашней версии остаётся «свежей»
        навсегда — починка до прочитанного не доезжает вовсе. Ровно это уже
        стоило дня на выписках ЕГРН, где версия правил лежит рядом с ответом.
        """
        path = self.card_facts_dir / f"{slug}.json"
        cached = load_json(path)
        if (not isinstance(cached, dict)
                or cached.get("schema_version") != CARD_FACTS_SCHEMA_VERSION):
            return True
        ttl = (self.ttl_seconds if cached.get("available")
               else self.card_facts_failure_ttl_seconds)
        return not fresh(path, ttl)

    def fill_card_facts_in_background(self, slugs: list[str] | tuple[str, ...],
                                      *, limit: int = 40) -> bool:
        """Дочитать карточки, которых ещё нет, — фоном и порциями.

        Порция намеренно ограничена: каталог из 263 площадок за один заход —
        это 263 запроса подряд к сайту города, и он вправе счесть это налётом.
        Следующее чтение каталога дочитает следующую порцию; через несколько
        открытий колонка заполнена целиком.

        Работу берёт один: воркеров два, память у них раздельная, и без замка
        оба пошли бы читать одно и то же.
        """
        clean = [str(slug or "").strip() for slug in slugs]
        missing = [slug for slug in clean
                   if re.fullmatch(r"[a-zA-Z0-9_-]{2,180}", slug or "")
                   and self._card_facts_stale(slug)]
        if not missing:
            return False
        with self._cards_lock:
            if self._cards_filling:
                return False
            self._cards_filling = True

        def run() -> None:
            try:
                for slug in missing[:max(1, int(limit))]:
                    try:
                        self.card_facts(slug)
                    except Exception:  # noqa: BLE001
                        # Не ответила одна карточка — остальные читаем дальше:
                        # один отказ не должен оставлять колонку пустой у всех.
                        continue
            finally:
                with self._cards_lock:
                    self._cards_filling = False

        threading.Thread(target=run, name="krt-card-facts", daemon=True).start()
        return True

    def _decision_pdf(self, document_id: str) -> dict[str, Any]:
        """PDF проекта решения одним ответом: текст, ссылка и заголовок.

        Дорога до документа одна — карточка документа, её вложения, сам PDF, —
        и читают её двое: ТЭП и обязательства. Второй экземпляр этой дороги
        однажды разошёлся бы с первым (выбрал бы другое вложение), и оба
        выглядели бы верными. Отказ называется своим шагом, а не общим «не
        прочитано»: без шага непонятно, молчит ли документ или молчим мы.
        """

        def remote_json(url: str) -> Any | None:
            try:
                return json.loads(self.fetch(url).decode("utf-8"))
            except Exception:  # noqa: BLE001
                return None

        detail = remote_json(document_detail_url(document_id))
        title = str((detail or {}).get("title") or "")
        institution_id = (detail or {}).get("institution_id")
        if institution_id is None:
            return {"ok": False, "reason": "mos_document_detail: не указан орган публикации"}
        attachments = remote_json(document_attachments_url(document_id, institution_id))
        pdf_url = select_pdf_attachment(attachments)
        if not pdf_url:
            return {"ok": False, "reason": "mos_document_attachments: PDF не опубликован"}
        try:
            data = self.fetch(pdf_url)
            if len(data) > 35 * 1024 * 1024:
                raise RuntimeError("PDF проекта решения превышает 35 МБ")
            text = pdf_text(data)
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "reason": f"mos_decision_pdf: {type(exc).__name__}: {exc}"}
        return {"ok": True, "text": text, "title": title, "pdf_url": pdf_url}

    def decision_requirements(self, document_id: str, *,
                              refresh: bool = False) -> dict[str, Any]:
        """Обязательства площадки, у которой карточки в каталоге нет.

        У площадки с карточкой их читает `requirements` — по слагу каталога.
        У площадки-решения слага нет вовсе, а обязательства те же самые и
        лежат в том же PDF: снос и расселение (это CAPEX), городские нужды
        (эти метры строятся и не продаются) и названные городом соцобъекты.
        Без них модель продаёт всё жильё по рынку — ровно та ошибка, что уже
        ловилась на Задонском проезде.

        Читается по требованию, а не фоном вместе с ТЭП: жильё есть у горстки
        решений, и платить чтением за все триста незачем.
        """
        clean = str(document_id or "").strip()
        if not re.fullmatch(r"\d{4,20}", clean):
            return {"available": False, "reason": "Неверный номер документа"}
        path = self.decision_requirements_dir / f"{clean}.json"
        cached = load_json(path)
        if (not refresh and isinstance(cached, dict)
                and cached.get("schema_version") == DECISION_REQUIREMENTS_SCHEMA_VERSION):
            # Решение опубликовано и не меняется: у удачного чтения срок месяц,
            # у отказа — полчаса, как у карточки города.
            ttl = (self.ttl_seconds * 30 if cached.get("available")
                   else self.card_facts_failure_ttl_seconds)
            if fresh(path, ttl):
                return cached
        document = self._decision_pdf(clean)
        if not document.get("ok"):
            out = {
                "schema_version": DECISION_REQUIREMENTS_SCHEMA_VERSION,
                "document_id": clean,
                "available": False,
                "decision_available": False,
                "checked_at": int(time.time()),
                "reason": str(document.get("reason") or "PDF проекта решения не прочитан"),
                # «Не прочитали» — это наш пробел, а не «город ничего не
                # потребовал»: вызывающий обязан их различать.
                "warning": ("Проект решения не прочитан — обязательства площадки "
                            "неизвестны, а не отсутствуют."),
            }
            save_json(path, out)
            return out
        facts = parse_decision_requirements(document["text"], title=document["title"])
        out = {
            "schema_version": DECISION_REQUIREMENTS_SCHEMA_VERSION,
            "document_id": clean,
            "available": True,
            "decision_available": True,
            "source_level": "official_project_decision",
            "pdf_url": document["pdf_url"],
            "checked_at": int(time.time()),
            "decision": facts,
            "warning": (
                "Прочитан опубликованный проект решения. Это проект, а не заключённый "
                "договор: до утверждения требования могут измениться. Карточки в каталоге "
                "у этой площадки нет — сверить документ с ней не с чем."
            ),
            **{key: facts.get(key) for key in (
                "intent", "renovation", "construction", "volumes", "deadlines", "term",
                "resettlement", "object_actions", "permitted_uses",
                "cadastral_numbers", "cadastral_numbers_source",
                "demolition", "demolition_or_reconstruction", "reconstruction",
                "preservation")},
        }
        save_json(path, out)
        return out

    def decision_tep(self, document_id: str, *, refresh: bool = False) -> dict[str, Any]:
        """ТЭП площадки из PDF проекта решения. У неё других цифр нет вовсе.

        Площадка без карточки приезжает к нам одним заголовком решения, и на
        экране это было «Оценка Платона: 0/100 · ТЭП не указан» — при том что
        в самом решении на mos.ru стоят и площадь территории, и предельная СПП,
        и площадь квартир («на самом mos.ru уже появилось pdf решения, а мы его
        не видим и пишем в блоке КРТ что 0», владелец 04.09.2026).

        Отказ записывается со своим коротким сроком — тем же правилом, что у
        карточки города: неотвеченный документ иначе не становится «известным»
        никогда, и посчитать, что не отвечает НИ ОДИН, нечем.
        """
        from . import krt_decision_tep

        clean = str(document_id or "").strip()
        if not re.fullmatch(r"\d{4,20}", clean):
            return {"available": False, "reason": "Неверный номер документа"}
        path = self.decision_tep_dir / f"{clean}.json"
        cached = load_json(path)
        if (not refresh and isinstance(cached, dict)
                and cached.get("schema_version") == DECISION_TEP_SCHEMA_VERSION):
            ttl = (self.ttl_seconds * 30 if cached.get("available")
                   else self.card_facts_failure_ttl_seconds)
            # Решение — документ опубликованный и неизменяемый: перечитывать
            # его сутками незачем, поэтому у удачного чтения срок месяц.
            if fresh(path, ttl):
                return cached

        def fail(reason: str) -> dict[str, Any]:
            out = {"available": False, "document_id": clean, "reason": reason,
                   "schema_version": DECISION_TEP_SCHEMA_VERSION,
                   "checked_at": int(time.time())}
            save_json(path, out)
            return out

        document = self._decision_pdf(clean)
        if not document.get("ok"):
            return fail(str(document.get("reason") or "PDF проекта решения не прочитан"))
        text, title, pdf_url = document["text"], document["title"], document["pdf_url"]
        parsed = krt_decision_tep.parse(text)
        # Тот же текст отвечает и на «чьё это КРТ»: вид, городские нужды,
        # оператор. Скачивать документ второй раз ради этого незачем, а без
        # него у площадки без карточки карточка писала «проект решения ещё не
        # прочитан» при уже прочитанном решении.
        try:
            intent = decision_intent(text, title=title)
        except Exception:  # noqa: BLE001 — разбор намерения не роняет ТЭП
            intent = None
        out = {
            "schema_version": DECISION_TEP_SCHEMA_VERSION,
            "document_id": clean,
            # Прочитали, но величин не нашлось, — это ответ документа, а не наш
            # отказ, и путать их нельзя: скан без текста и решение под дорогу с
            # нулевой СПП выглядели бы одинаково.
            "available": True,
            "pdf_url": pdf_url,
            "text_length": len(text or ""),
            "checked_at": int(time.time()),
            "intent": intent,
            **parsed,
        }
        save_json(path, out)
        return out

    def decision_tep_known(self, ids: Iterable[str]) -> dict[str, dict[str, Any]]:
        """Что о решениях УЖЕ прочитано — с диска, без единого запроса.

        Маршрут каталога не имеет права ходить в сеть три сотни раз, пока
        человек ждёт ответа: он показывает прочитанное, а недостающее
        дочитывается фоном.
        """
        out: dict[str, dict[str, Any]] = {}
        for one in ids:
            clean = str(one or "").strip()
            if not re.fullmatch(r"\d{4,20}", clean):
                continue
            cached = load_json(self.decision_tep_dir / f"{clean}.json")
            if (isinstance(cached, dict)
                    and cached.get("schema_version") == DECISION_TEP_SCHEMA_VERSION):
                out[clean] = cached
        return out

    def decision_tep_coverage(self, ids: Iterable[str]) -> dict[str, Any]:
        """Сколько решений прочитано, сколько не ответило и сколько не спрошено.

        Молчащий цикл обязан иметь счётчик молчания: пустая колонка ТЭП без
        него читается как «в решении цифр нет», а это чаще наш пробел.
        """
        read = failed = unknown = empty = 0
        reasons: dict[str, int] = {}
        for one in ids:
            clean = str(one or "").strip()
            if not re.fullmatch(r"\d{4,20}", clean):
                continue
            cached = load_json(self.decision_tep_dir / f"{clean}.json")
            if not (isinstance(cached, dict)
                    and cached.get("schema_version") == DECISION_TEP_SCHEMA_VERSION):
                unknown += 1
                continue
            if not cached.get("available"):
                failed += 1
                reason = str(cached.get("reason") or "источник не ответил")
                short = reason.split(":")[0].strip() or reason
                reasons[short] = reasons.get(short, 0) + 1
                continue
            if cached.get("read"):
                read += 1
            else:
                # Документ прочитан, а величин в нём не названо: ответ
                # документа, и он не «не спрашивали».
                empty += 1
        return {"read": read, "failed": failed, "unknown": unknown,
                "silent": empty,
                "reasons": dict(sorted(reasons.items(), key=lambda pair: -pair[1]))}

    def fill_decision_tep_in_background(self, ids: Iterable[str], *,
                                        limit: int = 25) -> bool:
        """Дочитать решения, которых ещё нет, — фоном и порциями.

        Порция ограничена по той же причине, что у карточек города: три сотни
        PDF подряд — это налёт на mos.ru, а не чтение. Следующее открытие
        каталога дочитает следующую порцию.
        """
        missing = [str(one or "").strip() for one in ids]
        missing = [one for one in missing
                   if re.fullmatch(r"\d{4,20}", one or "")
                   and not fresh(self.decision_tep_dir / f"{one}.json",
                                 self.card_facts_failure_ttl_seconds)]
        if not missing:
            return False
        with self._tep_lock:
            if self._tep_filling:
                return False
            self._tep_filling = True

        def run() -> None:
            try:
                for one in missing[:max(1, int(limit))]:
                    try:
                        self.decision_tep(one)
                    except Exception:  # noqa: BLE001
                        continue
            finally:
                with self._tep_lock:
                    self._tep_filling = False

        threading.Thread(target=run, name="krt-decision-tep", daemon=True).start()
        return True

    def requirements(self, slug: str, *, refresh: bool = False) -> dict[str, Any] | None:
        """Read one planned KRT card and its official project-decision PDF."""
        clean_slug = str(slug or "").strip()
        if not re.fullmatch(r"[a-zA-Z0-9_-]{2,180}", clean_slug):
            return None
        project = next(
            (item for item in self.catalogue() if item.get("slug") == clean_slug), None)
        if not project:
            return None
        if not is_planned_project(project):
            return {
                "schema_version": REQUIREMENTS_CACHE_SCHEMA_VERSION,
                "slug": clean_slug,
                "name": project.get("name"),
                "status": project.get("status"),
                "available": False,
                "skipped": True,
                "warning": "Документы читаются только для планируемых КРТ.",
            }
        cache_path = self.requirements_dir / f"{clean_slug}.json"
        cached = load_json(cache_path)
        if (not refresh and fresh(cache_path, self.ttl_seconds)
                and isinstance(cached, dict)
                and cached.get("schema_version") == REQUIREMENTS_CACHE_SCHEMA_VERSION):
            return cached

        source_url = str(project.get("url") or f"{BASE_URL}/projects/{clean_slug}")
        document = ""
        # Не «official_host», а пусто: начальное значение называло удачное
        # чтение официальным хостом и там, где не прочитано НИЧЕГО — оба
        # транспорта отказали. Поле «чем прочитано» обязано уметь сказать
        # «не прочитано», иначе его ответ неотличим от настоящего.
        transport = ""
        errors: list[str] = []
        # Отказ превзойдённого транспорта — не ошибка чтения: значение получено
        # запасным путём. Своим списком он стоит потому, что `errors` обрезается
        # до трёх и отвечает на «почему величины НЕ получилось»; отказ, который
        # всегда первый и всегда неудачный, вытеснял бы оттуда настоящие
        # причины (mos_decision_pdf, mos_document_attachments) и читался бы
        # причиной сам. Ровно так 13.09.2026 был поставлен неверный диагноз:
        # шесть КРТ без перечня участков объявлены молчащими из-за читалки,
        # тогда как у них решения не нашёл поиск mos.ru.
        attempts: list[str] = []
        # Прямой путь идёт ПЕРВЫМ: общие корни (`trusted_roots`) заведены для
        # api.krt.mos.ru в 0.23.30, и замер прода 13.09.2026 по одиннадцати КРТ
        # с живым лотом дал transport=official_host у всех десяти прочитанных,
        # а отказ читалки (HTTP 451 от r.jina.ai) — у всех десяти же. Читатель
        # каталога выше уже ходит этим порядком; здесь он остался обратным, и
        # цена была один заведомо неудачный внешний запрос на каждое чтение.
        # Юридически значимый PDF ниже качается прямо с mos.ru и через читалку
        # не ходит никогда.
        for url, label in ((source_url, "official_host"),
                           (JINA_PREFIX + source_url, "read_only_renderer")):
            try:
                document = self.fetch(url).decode("utf-8", errors="replace")
            except (RemoteServiceError, OSError, UnicodeError) as exc:
                attempts.append(f"{label}: {type(exc).__name__}: {exc}")
                continue
            if document.strip():
                transport = label
                break
            attempts.append(f"{label}: ответ пуст")
        result = parse_project_requirements(document, project)
        result["status"] = project.get("status")

        def remote_json(url: str, label: str) -> Any | None:
            try:
                return json.loads(self.fetch(url).decode("utf-8"))
            except (RemoteServiceError, OSError, UnicodeError, json.JSONDecodeError) as exc:
                errors.append(f"{label}: {type(exc).__name__}: {exc}")
                return None

        decision = None
        for index, search_url in enumerate(decision_search_urls(project), start=1):
            payload = remote_json(search_url, f"mos_search_{index}")
            decision = select_project_decision(payload, project)
            if decision:
                break

        decision_meta: dict[str, Any] | None = None
        if decision:
            document_id = str(decision.get("id") or "").strip()
            detail = remote_json(document_detail_url(document_id), "mos_document_detail")
            institution_id = (detail or {}).get("institution_id")
            if institution_id is not None:
                attachments = remote_json(
                    document_attachments_url(document_id, institution_id),
                    "mos_document_attachments",
                )
                pdf_url = select_pdf_attachment(attachments)
                if pdf_url:
                    try:
                        pdf_data = self.fetch(pdf_url)
                        if len(pdf_data) > 35 * 1024 * 1024:
                            raise RuntimeError("PDF проекта решения превышает 35 МБ")
                        facts = parse_decision_requirements(
                            pdf_text(pdf_data), str(decision.get("title") or ""))
                        decision_meta = {
                            "id": document_id,
                            "title": decision.get("title"),
                            "page_url": decision.get("url"),
                            "pdf_url": pdf_url,
                            "published_at": (detail or {}).get("date_published"),
                        }
                        result = merge_decision_requirements(result, facts, decision_meta)
                    except (RemoteServiceError, OSError, RuntimeError) as exc:
                        errors.append(f"mos_decision_pdf: {type(exc).__name__}: {exc}")
                else:
                    errors.append("mos_document_attachments: PDF не опубликован")
            else:
                errors.append("mos_document_detail: не указан орган публикации")

        if decision_meta is None:
            result["decision_available"] = False
            result["warning"] = (
                "В официальном поиске mos.ru не найден читаемый проект решения для этой "
                "карточки. Показаны только ТЭП и текст krt.mos.ru; отсутствие сведений "
                "о сносе или расселении не означает, что их нет."
            )
        else:
            result["decision_available"] = True
        result.update({
            "schema_version": REQUIREMENTS_CACHE_SCHEMA_VERSION,
            "available": True,
            "retrieved_at": int(time.time()),
            "transport": transport,
            # Чем прочитано — часть ответа, поэтому отвергнутые попытки названы,
            # а не выброшены: молча пропавший отказ читается как «его и не
            # пробовали». Но стоят они своим полем: `errors` отвечает на
            # «почему величины НЕ получилось», и превзойдённый транспорт в этот
            # вопрос не входит.
            "transport_attempts": attempts[:2],
            "errors": errors[:3],
        })
        save_json(cache_path, result)
        return result

    def requirements_for(self, slug: str, *,
                         refresh: bool = False) -> dict[str, Any] | None:
        """Обязательства площадки — одной дверью, каким бы ни был её слаг.

        Документ один и тот же, проект решения о КРТ, а дорога до него разная:
        у площадки каталога через её слаг, у площадки-решения через номер
        документа, потому что слага в реестре у неё нет вовсе. Пока выбор двери
        стоял у каждого вызывающего, часть из них знала только каталожную — и
        площадка-решение получала «не найдено» там, где документ прочитан.
        """
        clean = str(slug or "").strip()
        if clean.startswith("decision:"):
            return self.decision_requirements(clean[len("decision:"):], refresh=refresh)
        return self.requirements(clean, refresh=refresh)

    def decision_meta(self, slug: str,
                      requirements: dict[str, Any] | None) -> dict[str, Any]:
        """Подпись документа, из которого собран перечень, — одной формы у обеих дорог.

        У площадки каталога она лежит готовой в `requirements["decision"]`, у
        площадки-решения под этим ключом стоят сами разобранные факты, а адрес
        страницы документа знает снимок решений. Без приведения к одной форме
        контур площадки-решения был бы подписан пустым заголовком — то есть
        выглядел бы собранным неизвестно откуда.
        """
        clean = str(slug or "").strip()
        if not clean.startswith("decision:"):
            return dict((requirements or {}).get("decision") or {})
        if not (requirements or {}).get("available"):
            return {}
        row = self.find_decision(clean[len("decision:"):]) or {}
        return {"title": str(row.get("name") or ""),
                "page_url": str(row.get("url") or ""),
                "pdf_url": str((requirements or {}).get("pdf_url") or "")}

    def decisions(self, *, refresh: bool = False, max_pages: int = 0,
                  catalogue: list[dict[str, Any]] | None = None) -> dict[str, Any]:
        """Решения о КРТ и разложение их на «карточка есть» и «карточки нет».

        Кэш держит САМИ решения, а разложение считается на каждом чтении. Иначе
        площадка, у которой карточка появилась час назад, до суток стоит в
        списке дважды: строкой каталога и строкой «без карточки» из вчерашнего
        разложения («когда карточка появится, она обновится в списке?» —
        владелец, 31.08.2026). Кэшировать надо ответ источника, а не соединение
        двух списков: второй меняется чаще первого.

        Недособранный список, выданный за полный, читается как «таких решений
        больше нет», поэтому `complete` едет вместе с числами, а не вместо них.

        `catalogue` — тот самый список, который уже прочитал вызывающий. Пока
        его не было, ответ одного экрана собирался ДВУМЯ чтениями каталога:
        маршрут читал снимок для строк, а разложение читало его заново — и
        между двумя чтениями фоновый обход подменял файл. Площадка, попавшая в
        первое чтение и не попавшая во второе, вставала в список ДВАЖДЫ: строкой
        карточки и строкой «проект решения, карточки нет». Замер прода
        09.09.2026 в 00:46: 796 строк вместо 530 — полный каталог 282 плюс все
        514 решений как «без карточки» («Задвоились?», владелец). Правило то же,
        что у балла площадки: одна функция ещё не значит один ответ — ответ
        один, когда один вход.
        """
        from . import krt_decisions

        cached = load_json(self.decisions_path)
        payload: dict[str, Any] | None = None
        if (not refresh and isinstance(cached, dict)
                and cached.get("schema_version") == DECISIONS_CACHE_SCHEMA_VERSION
                and fresh(self.decisions_path, self.ttl_seconds)):
            payload = dict(cached)
        if payload is None:
            # Потолок страниц объявлен один раз — у обхода: источник отдаёт
            # по десять записей на страницу, сколько бы мы ни просили, и
            # второй потолок здесь отставал бы от него молча.
            walk = krt_decisions.collect(
                self.fetch, **({"max_pages": max_pages} if max_pages else {}))
            kept = [one for one in ((cached.get("all") if isinstance(cached, dict)
                                     else None) or []) if isinstance(one, dict)]
            # Три ответа, и слить их нельзя — каждый измерен на живом источнике
            # 15.09.2026, когда бот весь день объявлял новыми одни и те же
            # четыре площадки.
            #
            # **Обход оборвался** (страниц прочитано меньше объявленных, или
            # источник не ответил) — прежний снимок не трогаем вовсе. Прежде
            # защита стояла только на ПУСТОМ ответе, и усечённый список
            # заменял полный: площадка выпадала из снимка, а вернувшись
            # следующим заходом, объявлялась новой.
            #
            # **Страницы дочитаны, а документов меньше объявленного** — это
            # выдача повторила страницу: 580 строк при 579 различных, и один
            # документ не показан ни на одной странице (страница 3 отдала
            # запись, уже прочитанную на первых двух). Какой именно — мы не
            # знаем, поэтому обход ДОПОЛНЯЕТ снимок, а не заменяет его: то же
            # правило, что у склада выписок.
            #
            # **Документов прочитано не меньше объявленного** — это ответ
            # источника целиком, и он вправе забыть: документ, которого в
            # выдаче больше нет, из снимка уходит.
            # Пустой ответ снимок не заменяет НИКОГДА, сколько бы страниц
            # источник ни объявил: 580 записей, стёртые одной пустой выдачей,
            # — это не ответ города. Прежняя защита стояла ровно на этом, и
            # она остаётся рядом с новой, а не вместо неё.
            short_pages = (not walk.items) \
                or (walk.pages_announced and walk.pages < walk.pages_announced)
            if short_pages and kept:
                payload = dict(cached)
                payload["stale"] = True
                payload["stale_reason"] = (
                    f"обход недособран ({walk.shortfall() or 'источник не ответил'}): "
                    f"принесено записей {len(walk.items)}, прежний снимок держит "
                    f"{len(kept)} — снимок оставлен прежним")
            else:
                brought = [one.to_dict() for one in walk.items]
                merged = brought
                skipped = list(walk.unparsed)
                if walk.announced and walk.seen < walk.announced and kept:
                    by_id = {str(one.get("id") or ""): one for one in kept}
                    by_id.update({str(one.get("id") or ""): one for one in brought})
                    merged = sorted(by_id.values(),
                                    key=lambda one: -int(one.get("published_at") or 0))
                    # Неразобранные помнятся тем же слиянием: иначе снимок
                    # объяснит меньше документов, чем объяснял до обхода.
                    was = (cached.get("skipped") if isinstance(cached, dict) else None)
                    skipped = sorted({str(one) for one in (was or []) if one}
                                     | set(walk.unparsed))
                # Полнота — свойство СНИМКА, а не обхода: у нас столько
                # документов, сколько объявил источник, даже если один из них
                # достался прошлому обходу. Иначе снимок замирал бы навсегда
                # на источнике, теряющем запись почти в каждом обходе.
                #
                # **Сравнивается однородное — документы с документами.** Прежде
                # здесь стояло `len(merged) >= walk.announced`, где `merged` —
                # разобранные РЕШЕНИЯ, а `announced` — объявленные ДОКУМЕНТЫ, и
                # это разные величины: живой обход 15.09.2026 дал 578 различных
                # документов из 580 объявленных и 576 решений из них. Плохи обе
                # стороны: union решений может не дорасти до числа документов
                # НИКОГДА — и тогда снимок «недочитан» навсегда, а сторож
                # новостей на неполном списке состав не пишет, то есть новости
                # встают совсем; либо union через несколько обходов число
                # документов перевалит — и снимок объявит себя полным при
                # коротком обходе, а замена уронит строки. Снимок объясняет
                # столько документов, сколько у него записей ПЛЮС названных
                # неразобранных.
                accounted = len(merged) + len(skipped)
                complete = (accounted >= walk.announced if walk.announced
                            else walk.complete)
                payload = {
                    "schema_version": DECISIONS_CACHE_SCHEMA_VERSION,
                    "retrieved_at": int(time.time()),
                    "complete": bool(complete),
                    "stale": False,
                    "all": merged,
                    "skipped": skipped,
                    "query": krt_decisions.MOS_KRT_QUERY,
                    # Чем посчитана полнота — часть ответа: страниц прочитано
                    # из объявленных, документов выдачи из объявленных, сколько
                    # записей снимку досталось от прежнего обхода и сколько
                    # документов он объясняет вместе с неразобранными.
                    "walk": {"pages": walk.pages,
                             "pages_announced": walk.pages_announced,
                             "seen": walk.seen, "announced": walk.announced,
                             "brought": len(brought), "kept": len(merged) - len(brought),
                             "unparsed": len(skipped), "accounted": accounted},
                }
                save_json(self.decisions_path, payload)
        rows = [krt_decisions.KrtDecision(**{key: value for key, value in one.items()
                                             if key in _DECISION_FIELDS})
                for one in (payload.get("all") or [])]
        split = krt_decisions.match_catalogue(
            rows, self.catalogue() if catalogue is None else list(catalogue))
        out = dict(payload)
        # Когда снят снимок решений — часть ответа: без даты «577 решений»
        # читается как ответ источника сию секунду.
        out["ttl_seconds"] = int(self.ttl_seconds)
        out["total"] = split["total"]
        out["matched"] = len(split["matched"])
        out["decisions"] = [one.to_dict() for one in split["unmatched"]]
        # Сопоставленные — не только счёт: у площадки каталога появляется дата
        # её проекта решения и ссылка на документ. Прежде дата была только у
        # тех, у кого карточки нет, и колонка «Проект решения» у остальных
        # стояла пустой, будто документа не существует.
        out["matched_rows"] = [
            {"slug": one.matched_slug, "published_at": one.published_at,
             "url": one.url, "title": one.title, "id": one.id}
            for one in split["matched"] if one.matched_slug]
        # ТЭП из самих документов: у площадки без карточки это её единственные
        # цифры, у площадки с карточкой — самопроверка сопоставления. Читается
        # то, что уже на диске; недостающее дочитывается фоном порциями.
        ids = [one.id for one in rows if one.id]
        out["tep"] = {key: value for key, value in self.decision_tep_known(ids).items()
                      if value.get("available")}
        out["tep_coverage"] = self.decision_tep_coverage(ids)
        # Дочитывание живёт у маршрута, а не здесь: разложение решений на «с
        # карточкой» и «без» считается при каждом чтении, и поход в сеть из
        # него превратил бы дешёвую операцию в дорогую (тест держит это прямо:
        # «разложение считается на месте, без нового похода в источник»).
        out["tep_pending"] = [one for one in ids
                              if one not in out["tep"]]
        return out

    def map_dataset(self, *, refresh: bool = False, step_m: float = 40.0) -> dict[str, Any]:
        """Реестр КРТ картой: 263 площадки с полигонами официальных границ.

        Постраничный список отдаёт 136, наш прежний снимок держал 124 — то есть
        половина каталога до нас не доезжала. Здесь весь реестр одним файлом, и
        у каждой записи есть контур: карточка перестаёт говорить «официальный
        полигон границ пока не получен».
        """
        from . import krt_map_data

        cached = load_json(self.map_path)
        if (not refresh and isinstance(cached, dict)
                and cached.get("schema_version") == MAP_CACHE_SCHEMA_VERSION
                and cached.get("step_m") == step_m
                and fresh(self.map_path, self.ttl_seconds)):
            return cached
        try:
            sites = krt_map_data.read(self.fetch, step_m)
        except Exception as exc:  # noqa: BLE001
            if isinstance(cached, dict) and cached.get("sites"):
                stale = dict(cached)
                stale["stale"] = True
                stale["error"] = f"{type(exc).__name__}: {exc}"
                return stale
            raise
        payload = {
            "schema_version": MAP_CACHE_SCHEMA_VERSION,
            "retrieved_at": int(time.time()),
            "source": krt_map_data.DATASET_URL,
            "step_m": step_m,
            "stale": False,
            "count": len(sites),
            "bbox_merc": krt_map_data.bbox(sites),
            "sites": sites,
        }
        save_json(self.map_path, payload)
        return payload

    def map_lookup(self, slug: str, name: str = "",
                   project: dict[str, Any] | None = None) -> dict[str, Any]:
        """Площадка из файла карты и ПРИЧИНА, если её там не нашлось.

        Прежде отказ был один на два разных случая: файл карты не прочитан
        (сеть, сертификат) и площадки в файле нет. Оба возвращали `None`, и
        карточка писала одно и то же — «площадки нет в файле карты», — а на
        экране это выглядело как чужая точка без объяснения (владелец,
        02.09.2026: «там не то на карте место указано»). Молчание источника
        нельзя показывать как его отрицательный ответ.

        Слаг сверяется первым: он приходит из ссылки портала и в обоих
        источниках один. Не совпал — пробуем имя: у списка и у карты оно
        одинаковой строкой, а слаг портал пишет по-разному
        («varshavskoe-shosse-…» против «varshavskoe-sh-…»), и одна такая
        разница молча уводила карточку на геокодер.
        """
        clean = str(slug or "").strip()
        if not clean:
            return {"site": None, "problem": "слаг площадки не задан"}
        try:
            payload = self.map_dataset()
        except Exception as exc:  # noqa: BLE001 — это не «нет контура», а «нет ответа»
            return {"site": None,
                    "problem": f"файл карты реестра не прочитан: {type(exc).__name__}"}
        return _map_match((payload or {}).get("sites") or [], clean, name, project)

    def map_site(self, slug: str, name: str = "",
                 project: dict[str, Any] | None = None) -> dict[str, Any] | None:
        """Площадка из файла карты: официальный контур и центр."""
        return self.map_lookup(slug, name, project).get("site")

    def decision_outline(self, slug: str, *, lookup: Callable[[list[str]], list[dict[str, Any]]],
                         refresh: bool = False, max_numbers: int = 60) -> dict[str, Any]:
        """Контур площадки из участков ЕГРН по перечню проекта решения.

        Файл карты реестра — не весь реестр: у 35 строк каталога из 268 в нём
        нет записи, и у Варшавского ш., вл. 37 контур не приезжал никаким
        сопоставлением имён (владелец, 04.09.2026: «и что с контуром КРТ
        Нагатино? почему его до сих пор нет»). Проект решения о КРТ при этом
        перечисляет состав территории — участки и здания с кадастровыми
        номерами, — а ЕГРН отдаёт контур каждого участка (`lookup` — путь
        движка `_land_lookup_by_numbers`, второго клиента НСПД здесь нет).

        Ответ подписан своим именем: это состав территории ПО ДОКУМЕНТУ, а не
        официальный полигон границ. Здания контур не задают (их пятна лежат
        внутри участков), ненайденные номера названы числом: молча выброшенный
        участок читается как «его нет в территории».
        """
        clean = str(slug or "").strip()
        if not is_site_slug(clean):
            # Отказ называет, ЧТО с ним не так. Прежний образец не знал ключа
            # площадки-решения, и 240 строк каталога из 522 получали «слаг не
            # задан» при заданном слаге — ровно те, у которых контур собирается
            # только по решению: карточки в реестре у них нет по построению, и в
            # файле карты города их тоже нет.
            problem = ("слаг площадки не задан" if not clean
                       else f"слаг площадки не похож на слаг: {clean[:60]}")
            return {"rings_merc": [], "centre_merc": None, "problem": problem}
        cache_path = self.outline_dir / f"{clean}.json"
        cached = load_json(cache_path)
        if not refresh and isinstance(cached, dict) and cached.get("schema_version") == 1:
            ttl = (self.outline_ttl_seconds if cached.get("rings_merc")
                   else self.card_facts_failure_ttl_seconds)
            if fresh(cache_path, ttl):
                return dict(cached)
        requirements = self.requirements_for(clean)
        numbers = list((requirements or {}).get("cadastral_numbers") or [])
        decision = self.decision_meta(clean, requirements)
        if requirements and requirements.get("skipped"):
            problem = "перечень участков читается из проекта решения, а он есть только у планируемых площадок"
        elif not requirements or not requirements.get("available"):
            # Причина чтения едет наружу: «не читаются» без неё одинаково
            # выглядит и когда документа нет, и когда мы не дошли до него.
            why = str((requirements or {}).get("reason") or "").strip()
            problem = "требования по площадке не читаются" + (f": {why}" if why else "")
        elif not decision:
            problem = "проект решения о КРТ на mos.ru не найден — перечня участков нет"
        elif not numbers:
            problem = "в проекте решения нет кадастровых номеров участков"
        else:
            problem = ""
        result: dict[str, Any] = {
            "schema_version": 1,
            "slug": clean,
            "decision": {key: decision.get(key) for key in ("title", "page_url", "pdf_url")},
            "numbers_source": str((requirements or {}).get("cadastral_numbers_source") or "none"),
            "counts": {"numbers": len(numbers), "asked": 0, "land": 0, "buildings": 0,
                       "missing": 0},
            "parcels": [],
            "rings_merc": [],
            "centre_merc": None,
            "area_ha": None,
            "problem": problem,
            "retrieved_at": int(time.time()),
        }
        if problem:
            save_json(cache_path, result)
            return result
        asked = numbers[:max_numbers]
        result["counts"]["asked"] = len(asked)
        if len(numbers) > max_numbers:
            result["problem"] = (f"в перечне {len(numbers)} номеров, опрошены первые "
                                 f"{max_numbers}: контур неполный")
        try:
            found = list(lookup(asked) or [])
        except Exception as exc:  # noqa: BLE001 — неответ ЕГРН называется, а не молчит
            result["problem"] = f"ЕГРН не ответил: {type(exc).__name__}"
            save_json(cache_path, result)
            return result
        rings: list[list[list[float]]] = []
        area_sqm = 0.0
        for item in found:
            if not isinstance(item, dict) or not item.get("found"):
                result["counts"]["missing"] += 1
                continue
            if str(item.get("kind") or "") != "land":
                result["counts"]["buildings"] += 1
                continue
            contour = [ring for ring in (item.get("contour_merc") or [])
                       if isinstance(ring, list) and len(ring) >= 3]
            if not contour:
                result["counts"]["missing"] += 1
                continue
            result["counts"]["land"] += 1
            rings.extend(contour)
            area = item.get("area_sqm")
            if isinstance(area, (int, float)):
                area_sqm += float(area)
            result["parcels"].append({
                "cadastral_number": str(item.get("cadastral_number") or ""),
                "area_sqm": area if isinstance(area, (int, float)) else None,
            })
        result["rings_merc"] = rings
        if rings:
            points = [point for ring in rings for point in ring]
            xs = [float(p[0]) for p in points]
            ys = [float(p[1]) for p in points]
            result["centre_merc"] = [(min(xs) + max(xs)) / 2.0, (min(ys) + max(ys)) / 2.0]
            result["area_ha"] = round(area_sqm / 10000.0, 2) if area_sqm else None
        elif not result["problem"]:
            result["problem"] = "ни один номер перечня не найден в ЕГРН как участок с контуром"
        save_json(cache_path, result)
        return result

    def outline_cached(self, slug: str) -> dict[str, Any] | None:
        """Контур из решения, если он УЖЕ посчитан. Сеть здесь не трогается.

        Обзорная карта рисует весь каталог сразу, и спрашивать ЕГРН по перечню
        каждой недостающей площадки внутри запроса нельзя — это десятки
        обходов на одно открытие. Поэтому карта показывает прочитанное, а
        дочитывает фон (`fill_outlines_in_background`).

        Просроченный ответ здесь годится: контур участка меняется реже, чем
        живёт кэш, а не нарисовать вовсе — это показать площадку как
        отсутствующую в реестре.
        """
        clean = str(slug or "").strip()
        if not is_site_slug(clean):
            return None
        cached = load_json(self.outline_dir / f"{clean}.json")
        if isinstance(cached, dict) and cached.get("schema_version") == 1:
            return dict(cached)
        return None

    def map_supplement(self, payload: dict[str, Any] | None = None) -> dict[str, Any]:
        """Площадки каталога, которых нет в файле карты города, — и что с ними.

        Файл карты реестра несёт 263 записи, каталог — 268, и совпадают не все:
        у части строк нет соответствия ни слагом, ни именем, ни паспортом. На
        обзорной карте их не было вовсе, и про Нагатино владелец спросил трижды
        (04.09.2026: «На карте крт Нагатино так и нет. Хотя контур в карточке
        верный»). Контур им собирает тот же путь, что уже у карточки, — участки
        ЕГРН по перечню проекта решения; здесь он только читается из кэша.

        Ответ разделяет три состояния, и это главное: **нарисовано по решению**,
        **перечень не спрашивали** (наш пробел, дочитает фон) и **спросили, а
        контура нет** — с причиной документа. Слитые в одно «не нарисовано»,
        они читались бы как отсутствие площадки в реестре.
        """
        try:
            data = payload if isinstance(payload, dict) else self.map_dataset()
        except Exception as exc:  # noqa: BLE001 — неответ файла карты не «нет площадок»
            return {"sites": [], "gaps": [],
                    "counts": {"catalogue": 0, "in_map": 0, "drawn": 0,
                               "unread": 0, "no_outline": 0},
                    "problem": f"файл карты реестра не прочитан: {type(exc).__name__}"}
        sites = list((data or {}).get("sites") or [])
        try:
            rows = list(self.catalogue())
        except Exception as exc:  # noqa: BLE001
            return {"sites": [], "gaps": [],
                    "counts": {"catalogue": 0, "in_map": len(sites), "drawn": 0,
                               "unread": 0, "no_outline": 0},
                    "problem": f"каталог не прочитан: {type(exc).__name__}"}
        extra: list[dict[str, Any]] = []
        gaps: list[dict[str, Any]] = []
        in_map = unread = no_outline = 0
        for row in rows:
            slug = str(row.get("slug") or "").strip()
            if not slug:
                continue
            name = str(row.get("name") or "")
            if _map_match(sites, slug, name, dict(row)).get("site"):
                in_map += 1
                continue
            outline = self.outline_cached(slug)
            if outline is None:
                unread += 1
                gaps.append({"slug": slug, "name": name, "kind": "unread",
                             "reason": "перечень участков решения ещё не читали"})
                continue
            rings = list(outline.get("rings_merc") or [])
            if not rings:
                no_outline += 1
                gaps.append({"slug": slug, "name": name, "kind": "no_outline",
                             "reason": str(outline.get("problem")
                                           or "в решении нет участков с контуром")})
                continue
            centre = outline.get("centre_merc")
            extra.append({
                "slug": slug,
                "url": str(row.get("url") or ""),
                "name": name,
                "status": str(row.get("status") or ""),
                "okrug": str(row.get("okrug") or ""),
                "district": str(row.get("district") or ""),
                "area_ha": row.get("area_ha"),
                "housing_gfa_sqm": row.get("housing_gfa_sqm"),
                "rings_merc": rings,
                "centre_merc": centre,
                # Контур подписан своим происхождением: это состав территории
                # ПО ДОКУМЕНТУ, а не официальный полигон границ, и рисуется он
                # иначе. Одинаково нарисованные, два источника выглядели бы
                # одним, и приближение читалось бы как граница города.
                "outline_source": "decision",
                "outline_area_ha": outline.get("area_ha"),
                "outline_note": str(outline.get("problem") or ""),
            })
        return {
            "sites": extra,
            "gaps": gaps,
            "counts": {"catalogue": len(rows), "in_map": in_map, "drawn": len(extra),
                       "unread": unread, "no_outline": no_outline},
            "problem": "",
        }

    def fill_outlines_in_background(
            self, slugs: list[str] | tuple[str, ...],
            *, lookup: Callable[[list[str]], list[dict[str, Any]]],
            limit: int = 8) -> bool:
        """Дочитать перечни решений тех площадок, которых нет в файле карты.

        Порция мала намеренно: за одним слагом стоит проект решения на mos.ru,
        распознавание скана и до шестидесяти запросов в ЕГРН — десяток таких
        подряд город вправе счесть налётом. Следующее открытие карты дочитает
        следующую порцию.

        Работу берёт один: воркеров два, память у них раздельная, и без замка
        оба пошли бы читать одно и то же.
        """
        clean = [str(slug or "").strip() for slug in slugs]
        missing = [slug for slug in clean
                   if is_site_slug(slug) and self.outline_cached(slug) is None]
        if not missing:
            return False
        with self._outlines_lock:
            if self._outlines_filling:
                return False
            self._outlines_filling = True

        def run() -> None:
            try:
                for slug in missing[:max(1, int(limit))]:
                    try:
                        self.decision_outline(slug, lookup=lookup)
                    except Exception:  # noqa: BLE001
                        # Не ответила одна площадка — читаем остальные: один
                        # отказ не должен оставлять карту без всех контуров.
                        continue
            finally:
                with self._outlines_lock:
                    self._outlines_filling = False

        threading.Thread(target=run, name="krt-decision-outlines", daemon=True).start()
        return True
    def _read_order_details(self, order: dict[str, Any]) -> dict[str, Any]:
        """Распознать скан одного распоряжения. Отказ называется, а не молчит."""
        from . import krt_requirements as requirements
        from . import krt_tender_orders as orders

        blank = {"ocr_done": False, "ocr_notes": []}
        if not orders.ocr_available():
            return {**blank, "ocr_notes": ["в образе нет tesseract — скан не распознать"]}
        try:
            page = json.loads(self.fetch(
                requirements.document_detail_url(str(order.get("id") or ""))).decode("utf-8"))
            files = json.loads(self.fetch(requirements.document_attachments_url(
                str(order.get("id") or ""), page.get("institution_id"))).decode("utf-8"))
            pdf_url = requirements.select_pdf_attachment(files)
            if not pdf_url:
                return {**blank, "ocr_notes": ["у распоряжения нет PDF"]}
            text = orders.ocr(self.fetch(pdf_url))
        except Exception as exc:  # noqa: BLE001
            return {**blank, "ocr_notes": [f"{type(exc).__name__}: {exc}"[:200]]}
        parsed = orders.parse_order(text)
        return {
            "address": parsed.get("address", ""),
            "krt_name": parsed.get("krt_name", ""),
            "start_price_rub": parsed.get("start_price_rub"),
            "step_rub": parsed.get("step_rub"),
            "deposit_rub": parsed.get("deposit_rub"),
            "ocr_notes": parsed.get("notes") or [],
            "ocr_done": True,
        }

    def tender_link(self, slug: str = "") -> dict[str, Any]:
        """Привязки «распоряжение — площадка», проставленные человеком.

        Машине привязать нечем: адреса в распоряжении нет ни в заголовке, ни в
        карточке документа, а PDF — скан (семь страниц, 199 картинок на первой,
        текста только регистрационный штамп). Разложить 53 распоряжения по
        площадкам может только тот, кто их открыл, поэтому отметка ставится
        руками и хранится с датой: это утверждение человека, а не наш вывод, и
        подписано оно так же.
        """
        marks = load_json(self.tender_links_path)
        marks = marks if isinstance(marks, dict) else {}
        return marks.get(str(slug)) or {} if slug else marks

    def mark_tender(self, slug: str, order: dict[str, Any], who: str = "") -> dict[str, Any]:
        """Отметить, что по этой площадке объявлены торги — по такому-то документу."""
        marks = load_json(self.tender_links_path)
        marks = marks if isinstance(marks, dict) else {}
        clean = str(slug or "").strip()
        if not clean:
            raise ValueError("площадка не названа")
        if not order:
            marks.pop(clean, None)
            save_json(self.tender_links_path, marks)
            return {}
        entry = {
            "order_id": str(order.get("id") or "").strip(),
            "number": str(order.get("number") or "").strip(),
            "url": str(order.get("url") or "").strip(),
            "published_at": int(order.get("published_at") or 0),
            "kind": str(order.get("kind") or "").strip(),
            "marked_at": int(time.time()),
            "marked_by": str(who or "").strip(),
        }
        marks[clean] = entry
        save_json(self.tender_links_path, marks)
        return entry

    def remember_tender_lots(self, by_site: dict[str, Any] | None, scan: dict[str, Any] | None = None) -> int:
        """Merge confirmed links, never mistake an incomplete scan for deletion.

        Only server collectors supply scan evidence. Older browser/legacy
        callers can add links but cannot refresh an existing verification or
        remove a confirmed negative. Keep per-link timestamps, not one date
        for all links found on a site.
        """
        from auction_search.krt_reconciliation import (lot_url_key, lot_url, lot_identity,
            lot_store_key, shared_url, sibling_keys, legacy_alias_safe, identity_check)
        from auction_search.parsing import deadline_moment
        import fcntl

        rows = by_site if isinstance(by_site, dict) else {}
        now = int(time.time())
        trusted = isinstance(scan, dict) and isinstance(scan.get("at"), (float, int))
        at = float(scan["at"]) if trusted else None
        checks = {lot_url_key(str(url)): value for url, value in (scan.get("checks") or {}).items()
                  if isinstance(value, dict)} if trusted else {}
        identity_checks = scan.get("identity_checks") or {} if trusted else {}
        all_sources = bool(trusted and scan.get("all_sources") is True)
        self.tender_lots_path.parent.mkdir(parents=True, exist_ok=True)
        with self.tender_lots_path.with_suffix(".lock").open("a+b") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            stored = load_json(self.tender_lots_path)
            if self.tender_lots_path.exists() and not (isinstance(stored, dict) and isinstance(stored.get("sites"), dict)):
                raise ValueError("Сохранённые связи лотов повреждены; перезапись запрещена")
            stored = stored if isinstance(stored, dict) else {}
            sites = stored.get("sites") if isinstance(stored.get("sites"), dict) else {}
            siblings = sibling_keys([lot for group in [*((entry or {}).get("lots") or [] for entry in sites.values()),
                                         *(value or [] for value in rows.values())]
                                     for lot in group if isinstance(lot, dict)])
            slugs = set(sites) | set(rows)
            for slug in slugs:
                clean = str(slug or "").strip()
                if not re.fullmatch(r"[a-zA-Z0-9_:-]{2,180}", clean):
                    continue
                prior = sites.get(clean) or {}
                old_lots = {lot_identity(lot): dict(lot)
                            for lot in prior.get("lots") or [] if isinstance(lot, dict) and lot_url(lot)}
                incoming = {lot_identity(lot): {**lot, "url": lot_url(lot)}
                            for lot in rows.get(slug) or [] if isinstance(lot, dict) and lot_url(lot)}
                # An exact, uniquely addressable current lot can supersede an
                # old browser-only URL row, but EFRSB message URLs never can.
                if trusted:
                    for key, old in list(old_lots.items()):
                        if key in incoming:
                            continue
                        matches = [ident for ident, lot in incoming.items()
                                   if legacy_alias_safe(old, lot, siblings)]
                        if len(matches) == 1 and at >= (old.get("last_checked_at") or 0):
                            old_lots.setdefault(matches[0], old)
                            del old_lots[key]
                # All typed lots get a scoped archive key; never adopt a bare one.
                for lot in incoming.values():
                    lot["store_key"] = lot_store_key(lot)
                negatives = dict(prior.get("confirmed_exclusions") or {})
                if trusted:
                    for key, old in list(old_lots.items()):
                        checked = old.get("last_checked_at") or 0
                        if key in incoming or at < checked:
                            continue
                        due = deadline_moment(old.get("deadline"))
                        negative = identity_check(old, checks, identity_checks, siblings)
                        observed_at = negative.get("last_observed_at")
                        if type(observed_at) in (float, int) and observed_at < (old.get("last_verified_at") or 0):
                            negative = {}
                        if ((due is not None and due.timestamp() < now)
                                or negative.get("confirmed_exclusion") is True):
                            negatives[key] = max(float(negatives.get(key) or 0), float(negative.get("last_observed_at") or at))
                            del old_lots[key]
                        elif all_sources or negative or lot_url(old) in checks or incoming:
                            old.update(verification_state="stale" if old.get("last_verified_at") else "unverified",
                                       last_verified_at=old.get("last_verified_at"),
                                       last_checked_at=at)
                for key, lot in incoming.items():
                    old = old_lots.get(key)
                    tombstone = negatives.get(key)
                    if not shared_url(lot) and len(siblings.get(lot_url(lot), ())) <= 1:
                        tombstone = max(float(tombstone or 0), float(negatives.get(lot_url(lot)) or 0))
                    observed = lot.get("last_verified_at")
                    observed = observed if type(observed) in (float, int) and observed > 0 else at
                    if tombstone and (not trusted or observed <= tombstone):
                        continue
                    checked = (old or {}).get("last_checked_at") or 0
                    if old is not None and (not trusted or at < checked):
                        continue
                    if old is not None and observed is not None and observed < (old.get("last_verified_at") or 0):
                        old.update(verification_state="stale", last_checked_at=at)
                        continue
                    if trusted:
                        # An earlier scan completing after a newer scan is
                        # useful evidence, not a new verification time.
                        newer_scan = at < float(stored.get("last_scan_at") or 0)
                        ambiguous = shared_url(lot) and lot_identity(lot) == lot_url(lot)
                        lot.update(verification_state="stale" if newer_scan else "unverified" if ambiguous else "verified",
                                   last_verified_at=lot.get("last_verified_at") or at, last_checked_at=at)
                    else:
                        # Browser supplied links are not source verification.
                        lot.update(verification_state="unverified", last_verified_at=None,
                                   last_checked_at=None)
                    old_lots[key] = lot
                    negatives.pop(key, None)
                if old_lots or negatives or prior:
                    seen = max(float(prior.get("seen_at") or 0),
                               (at if trusted else now) if incoming else 0)
                    # Preserve older still-relevant links without counting them
                    # as fresh. Keep tombstones against delayed stale scans.
                    sites[clean] = {"lots": list(old_lots.values())[:100], "seen_at": seen}
                    if negatives:
                        sites[clean]["confirmed_exclusions"] = negatives
            payload = {"schema_version": TENDER_LOTS_SCHEMA_VERSION,
                       "updated_at": now, "sites": sites}
            if trusted or stored.get("last_scan_at"):
                payload["last_scan_at"] = max(float(stored.get("last_scan_at") or 0), at or 0)
            save_json(self.tender_lots_path, payload)
        return len(rows)

    def tender_lots_known(self) -> dict[str, Any]:
        """Что о лотах уже известно — с диска, без единого запроса."""
        stored = load_json(self.tender_lots_path)
        if not self.tender_lots_path.exists():
            return {}
        if not (isinstance(stored, dict)
                and stored.get("schema_version") == TENDER_LOTS_SCHEMA_VERSION):
            raise ValueError("Сохранённые связи лотов недоступны")
        sites = stored.get("sites")
        if not isinstance(sites, dict):
            raise ValueError("Сохранённые связи лотов повреждены")
        from auction_search.krt_reconciliation import lot_store_key, lot_identity, lot_url, shared_url
        # Old schema rows may carry seen_at for the whole site; never infer
        # per-lot official verification from it.
        for entry in sites.values():
            for lot in entry.get("lots") or []:
                lot["store_key"] = lot_store_key(lot)
                if (not lot.get("last_verified_at") or shared_url(lot) and lot_identity(lot) == lot_url(lot)):
                    lot.update(verification_state="unverified", last_verified_at=None)
        return sites

    def tender_orders(self, *, refresh: bool = False, max_pages: int = 12) -> dict[str, Any]:
        """Распоряжения ДГП о проведении торгов по КРТ.

        Адреса в них нет — ни в заголовке, ни в карточке документа, а PDF скан.
        Поэтому это факт со ссылкой и датой, а не привязка к площадке.
        """
        from . import krt_decisions

        cached = load_json(self.tenders_path)
        if (not refresh and isinstance(cached, dict)
                and cached.get("schema_version") == TENDERS_CACHE_SCHEMA_VERSION
                and fresh(self.tenders_path, self.ttl_seconds)):
            return self._with_order_actions(cached)
        walk = krt_decisions.collect_tender_orders(self.fetch, max_pages=max_pages)
        found = list(walk.items)
        kept = [one for one in ((cached.get("orders") if isinstance(cached, dict)
                                 else None) or []) if isinstance(one, dict)]
        # Недособранный обход прежний снимок не трогает — то же правило, что у
        # проектов решений: защита стояла только на ПУСТОМ ответе, а усечённая
        # выдача заменяла полную и распоряжение выпадало из оси «Торги» вместе
        # со своей ценой входа.
        short_pages = (not found) \
            or (walk.pages_announced and walk.pages < walk.pages_announced)
        if short_pages and kept:
            stale = dict(cached)
            stale["stale"] = True
            stale["stale_reason"] = (
                f"обход недособран ({walk.shortfall() or 'источник не ответил'}): "
                f"принесено {len(found)}, прежний снимок держит {len(kept)}")
            return self._with_order_actions(stale)
        skipped = list(walk.unparsed)
        if walk.announced and walk.seen < walk.announced and kept:
            # Страницы дочитаны, а документов меньше объявленного — выдача
            # повторила страницу. Какое распоряжение потеряно, мы не знаем,
            # поэтому обход ДОПОЛНЯЕТ снимок, а не заменяет его.
            by_id = {str(one.get("id") or ""): one for one in kept}
            by_id.update({str(one.get("id") or ""): one for one in found})
            found = list(by_id.values())
            was = (cached.get("skipped") if isinstance(cached, dict) else None)
            skipped = sorted({str(one) for one in (was or []) if one}
                             | set(walk.unparsed))
        found.sort(key=lambda one: one.get("published_at") or 0, reverse=True)
        # Адрес площадки лежит в СКАНЕ распоряжения, и другого места у него нет.
        # Распознаётся один раз и кладётся рядом с записью: без этого привязку
        # пришлось бы ставить руками, то есть возвращать работу человеку.
        previous = {str(one.get("id")): one for one in
                    ((cached or {}).get("orders") or []) if isinstance(one, dict)}
        for one in found:
            was = previous.get(str(one.get("id"))) or {}
            if was.get("ocr_done"):
                one.update({key: was[key] for key in
                            ("address", "krt_name", "start_price_rub", "step_rub",
                             "deposit_rub", "ocr_notes", "ocr_done") if key in was})
                continue
            one.update(self._read_order_details(one))
        payload = {
            "schema_version": TENDERS_CACHE_SCHEMA_VERSION,
            "retrieved_at": int(time.time()),
            # Полнота — свойство СНИМКА, а не обхода: у нас столько
            # документов, сколько объявил источник, пусть один и достался
            # прошлому обходу. И сравнивается однородное: документы с
            # документами — записи снимка ПЛЮС названные неразобранные, а не
            # разобранные распоряжения против всех попаданий поиска.
            "complete": bool(len(found) + len(skipped) >= walk.announced
                             if walk.announced else walk.complete),
            "stale": False,
            "orders": found,
            "skipped": skipped,
            "walk": {"pages": walk.pages, "pages_announced": walk.pages_announced,
                     "seen": walk.seen, "announced": walk.announced,
                     "brought": len(walk.items), "unparsed": len(skipped),
                     "accounted": len(found) + len(skipped)},
            "query": krt_decisions.MOS_TENDER_QUERY,
            # Сказать это обязан сам свод: молча непривязанные распоряжения
            # читаются как «торгов по нашим площадкам нет».
            #
            # Прежний текст говорил «привязать распоряжение к площадке нечем» —
            # верно на день, когда он писался, и неверно с тех пор, как адрес
            # достаётся распознаванием скана: на проде 09.09.2026 адрес прочитан
            # у 27 распоряжений из 55, а к площадкам привязано 25. Оговорка «мы
            # этого не умеем» устаревает молча и читается как ответ источника.
            "note": ("Адрес есть только в скане распоряжения — ни в заголовке, "
                     "ни в карточке документа его нет; читаем распознаванием, и "
                     "непрочитанное названо. Распоряжение — документ города о "
                     "будущем аукционе, а не лот: лот на площадке ищется "
                     "отдельно, по торгам."),
        }
        save_json(self.tenders_path, payload)
        return self._with_order_actions(payload)

    @staticmethod
    def _with_order_actions(payload: dict[str, Any]) -> dict[str, Any]:
        """Вид и номер распоряжения — производные ЗАГОЛОВКА, и считаются при чтении.

        Хранить их незачем: правило может измениться, а снимок живёт сутками —
        и тогда «объявлены торги» осталось бы стоять по прежнему правилу (так
        уже было с диагнозом съехавшей карточки каталога). Заодно снимок,
        снятый до правки, получает новое чтение без единого запроса к городу.

        Вид закрыли 14.09.2026, а номер оставили в хранимом — и 0.23.76 научил
        читать «№ ДГП-Р 58/26» через пробел, а на проде у обоих распоряжений
        номер остался пустым при том же заголовке в той же записи. Правило,
        закрытое у одного поля, соседнее не защищает: у каждой производной
        спрашивают, где она считается.
        """
        from . import krt_decisions  # модуль грузится и отдельно от движка

        if not isinstance(payload, dict):
            return payload
        orders = payload.get("orders")
        if not isinstance(orders, list):
            return payload

        def _reread(one: dict[str, Any]) -> dict[str, Any]:
            title = str(one.get("title") or "")
            # Заголовка нет — пересчитывать не из чего, и стирать прочитанное
            # когда-то было бы потерей, а не свежестью.
            if not title.strip():
                return one
            # Разбор один — тот же, что у обхода: второе правило чтения номера
            # разошлось бы с первым молча.
            parsed = krt_decisions.parse_tender_order(
                {"id": one.get("id"), "title": title,
                 "url": one.get("url"), "date": one.get("published_at")})
            number = (parsed or {}).get("number") or ""
            return {**one, "action": krt_decisions.order_action(title),
                    "number": number}

        out = dict(payload)
        out["orders"] = [_reread(one) if isinstance(one, dict) else one
                         for one in orders]
        return out

    def status(self) -> dict[str, Any]:
        """Полнота снимка, ход обхода и КОГДА снимок снят.

        Даты не было, и на экране «577 решений» выглядело как ответ источника
        сию секунду, хотя снимок мог быть суточной давности: новую площадку
        города не видно, а понять это можно только измерением со стороны
        (владелец, 04.09.2026). Возраст снимка — часть ответа, как метод опроса
        у НСПД.
        """
        cached = load_json(self.path)
        stamp = 0
        try:
            stamp = int(self.path.stat().st_mtime)
        except OSError:
            stamp = 0
        # Числа обхода решений — рядом с признаком, которым посчитана их
        # полнота: сторож новостей на неполном списке состав не пишет, и
        # «решения дочитаны не все» без этих чисел снаружи неотличимо от «в
        # источнике столько и есть». Читается то, что уже на диске.
        walk: dict[str, Any] = {}
        decisions = load_json(self.decisions_path)
        if isinstance(decisions, dict) and isinstance(decisions.get("walk"), dict):
            walk = dict(decisions["walk"])
        return {
            "complete": bool(
                self._cache_current(cached) and cached.get("complete", True)
            ),
            "refreshing": self._refreshing,
            "decisions_refreshing": self._decisions_refreshing,
            "retrieved_at": stamp,
            "ttl_seconds": int(self.ttl_seconds),
            "decisions_walk": walk,
        }

    def refresh_in_background(self) -> bool:
        with self._refresh_lock:
            if self._refreshing:
                return False
            self._refreshing = True

        def run() -> None:
            try:
                self.projects(refresh=True)
            finally:
                with self._refresh_lock:
                    self._refreshing = False

        threading.Thread(target=run, name="krt-catalogue-refresh", daemon=True).start()
        return True

    def refresh_decisions_in_background(self) -> bool:
        """Перечитать решения mos.ru, не держа соединение с человеком.

        Обход шестидесяти страниц поиска в срок ответа не укладывается, а
        кнопка обязана ответить сразу: работу принимают, а не держат
        соединением. Ход виден полем `decisions_refreshing` — страница
        доспрашивает, пока обход идёт.
        """
        with self._decisions_lock:
            if self._decisions_refreshing:
                return False
            self._decisions_refreshing = True

        def run() -> None:
            try:
                self.decisions(refresh=True)
            except Exception:  # noqa: BLE001 — отказ источника не роняет процесс
                pass
            finally:
                with self._decisions_lock:
                    self._decisions_refreshing = False

        threading.Thread(target=run, name="krt-decisions-refresh", daemon=True).start()
        return True
