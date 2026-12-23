from __future__ import annotations

import re
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import date, datetime
from typing import Any
from html.parser import HTMLParser
from urllib.parse import (
    parse_qsl, urlencode, urljoin, urlparse, urlsplit, urlunsplit,
)
from zoneinfo import ZoneInfo

from auction_search import deadline as clock
from auction_search import privatization
from auction_search import reading
from auction_search.adapters.base import AuctionPlatformAdapter
from auction_search.classifier import classify_lot, origin_from_evidence
from auction_search.models import (
    AuctionDocument,
    AuctionLot,
    AuctionSource,
    LotKind,
    Provenance,
    SourceKind,
    utc_now_iso,
)
from auction_search.parsing import (
    deadline_is_current,
    cadastral_numbers,
    mentions_moscow,
    normalize_space,
    parse_decimal,
    parse_hectares_sqm,
    parse_money,
)


_MOSCOW = ZoneInfo("Europe/Moscow")


class _RoseltorgHTML(HTMLParser):
    def __init__(self):
        super().__init__()
        self.parts: list[str] = []
        self.links: list[tuple[str, str]] = []
        self._href: str | None = None
        self._anchor: list[str] = []

    def handle_starttag(self, tag, attrs):
        if tag.lower() == "a":
            self._href = dict(attrs).get("href")
            self._anchor = []

    def handle_data(self, data):
        value = data.strip()
        if value:
            self.parts.append(value)
            if self._href is not None:
                self._anchor.append(value)

    def handle_endtag(self, tag):
        if tag.lower() == "a" and self._href is not None:
            self.links.append((self._href, normalize_space(" ".join(self._anchor))))
            self._href = None
            self._anchor = []

    @property
    def text(self) -> str:
        return normalize_space(" ".join(self.parts))


class RoseltorgRefused(RuntimeError):
    """Площадка ответила страницей отказа, а не карточкой.

    Отдельный тип нужен, чтобы охват мог сказать «нас не пустили», а не
    «источник не ответил»: лечится это по-разному, и путать их нельзя.
    """


class RoseltorgAdapter(AuctionPlatformAdapter):
    """Official public Roseltorg search + procedure-card adapter.

    Discovery uses the platform's public tag search (`tags[]`). It deliberately
    avoids participant-cabinet APIs. Search is only candidate discovery: every
    result is re-read from the official public `/procedure/` card and then checked
    for Moscow and the legal structure before it enters DevelopAid.
    """

    USER_AGENT = "DevelopAid-AuctionCollector/0.1 (+https://developaid.ru)"
    SEARCH_URL = "https://www.roseltorg.ru/procedures/search"
    DISCOVERY_TAGS = ("земельный участок", "комплексное развитие")
    DISCOVERY_MAX_PAGES = 3
    # У раздела свой обход: на экране владельца в нём 44 процедуры, а страница
    # отдаёт заметно меньше. Пять страниц с запасом; кончились новые ссылки —
    # обход прекращается сам, не тратя срок.
    SECTION_MAX_PAGES = 5
    # Раздел имущества площадки: там город публикует аукционы КРТ. Адрес
    # прислан владельцем (01.09.2026) вместе с живым лотом на экране —
    # аукцион на право заключения договора о КРТ нежилой застройки Москвы,
    # 14,62 га, 2,4 млрд ₽. Разведка спрашивала только поиск по тегам, то есть
    # этот раздел не спрашивала вовсе.
    #
    # Своего разбора карточек раздела здесь НЕТ и не будет, пока не увидим
    # ответ: со страницы берутся только ссылки на `/procedure/`, а каждая
    # такая карточка читается тем же `fetch_lot`, что и раньше. Ссылок нет —
    # раздел не добавит ни одного лота и скажет это строкой охвата; выдуманный
    # разбор чужой разметки однажды уже приехал на прод гаражами.
    @classmethod
    def _read(cls, url: str, timeout: float, *, attempts: int = 1,
              deadline: float | None = None) -> str:
        """Страница площадки нашими корнями — и отказ, названный отказом.

        Своего `urlopen` здесь больше нет: корни у сервиса объявлены один раз
        (`trusted_roots`), и читатель, ходивший мимо них, получал с ядра
        `CERTIFICATE_VERIFY_FAILED` там, где проба того же хоста в ту же минуту
        получала 200.

        Страница отказа («Web Page Blocked», «403 Forbidden») — это отказ, а не
        пустой раздел: разобранная как обычная, она даёт ноль ссылок, и на
        экране это неотличимо от «лотов нет».

        `attempts` берётся у общей политики повтора (`reading.ATTEMPTS`) и
        только там, где перебой стоит потери целого лота: площадка отвечает
        через раз, и второго вопроса у страницы прежде не было вовсе.
        """
        answer = reading.fetch(url, timeout=timeout, attempts=attempts,
                               deadline=deadline,
                               headers={"User-Agent": cls.USER_AGENT})
        html = answer.text()
        title = ""
        start = html.lower().find("<title")
        if start >= 0:
            head = html[start:start + 400]
            opened = head.find(">")
            closed = head.lower().find("</title>")
            if opened >= 0 and closed > opened:
                title = " ".join(head[opened + 1:closed].split())
        refusal = reading.refusal_reason(title, html[:4_000])
        if refusal:
            raise RoseltorgRefused(
                f"площадка отказала страницей «{title or refusal}» (примета: {refusal})")
        return html

    SECTION_URLS = (
        ("Развитие территории (имущество, Москва)",
         "https://www.roseltorg.ru/imuschestvo/prochee/razvitie-territorii"
         "?sale=5&okato%5B%5D=45000000000&status%5B%5D=5&status%5B%5D=0&status%5B%5D=1"),
    )
    # Раздел городской приватизации (решение владельца 02.11.2026: «добавить с
    # фильтром»). Адреса сверены живыми ответами с ядра 02.11.2026:
    #
    # - доли городских обществ (процедуры `178fz…`) поиск тегов площадки
    #   отдаёт по тегу «продажа доли» — так нашёлся и лот владельца
    #   178fz30102600019 («Фонвизина 8»), и РТЛ-1, РТЛ-2, ТехноГород-4;
    # - земля и здания Московской области — разделы имущества с ОКАТО 46.
    #   Москву здесь НЕ спрашиваем: московская земля и здания 178-ФЗ — те же
    #   извещения ГИС Торгов (номера `2100000500…`), и их читает ГИС Торги.
    #
    # Из списков берутся только процедуры раздела 178-ФЗ: номер `178fz…` или
    # номер извещения ГИС Торгов (цифры). `COM…` — коммерческая секция
    # площадки, не городская приватизация; она считается, а не читается.
    PRIVATIZATION_LISTS = (
        *(("Доли городских обществ (178-ФЗ), тег «" + tag + "»",
           "https://www.roseltorg.ru/search/sale?" + urlencode([("tags[]", tag)]))
          for tag in ("продажа доли", "уставный капитал", "доля в уставном капитале")),
        ("Земельные участки, Московская область",
         "https://www.roseltorg.ru/imuschestvo/nedvizhimost/zemelnye-uchastki"
         "?okato%5B%5D=46000000000&status%5B%5D=5&status%5B%5D=0"),
        ("Коммерческая недвижимость, Московская область",
         "https://www.roseltorg.ru/imuschestvo/nedvizhimost/kommercheskaya-nedvizhimost"
         "?okato%5B%5D=46000000000&status%5B%5D=5&status%5B%5D=0"),
    )
    # Страницы списков имущества нумеруются С НУЛЯ: `page=0` — та же первая
    # страница, `page=1` — вторая (сверено с ядра 02.11.2026: тег «продажа
    # доли» — десять процедур без номера и на `page=0`, четыре новых на
    # `page=1`, пусто на `page=2`). Лот владельца «Фонвизина 8» стоял на
    # второй странице тега «уставный капитал».
    PRIVATIZATION_MAX_PAGES = 3
    _PRIVATIZATION_ID = re.compile(r"(?i)^(?:178fz[0-9a-z]+|\d{15,})$")

    @staticmethod
    def _page_from_zero(url: str, index: int) -> str:
        if index <= 0:
            return url
        parts = urlsplit(url)
        query = [(key, value) for key, value in parse_qsl(parts.query, keep_blank_values=True)
                 if key != "page"]
        query.append(("page", str(index)))
        return urlunsplit(parts._replace(query=urlencode(query)))

    @classmethod
    def _privatization_candidate(cls, url: str) -> bool:
        """Номер процедуры из раздела 178-ФЗ: `178fz…` или номер ГИС Торгов."""
        parts = [part for part in urlparse(url).path.split("/") if part]
        if "procedure" not in parts or parts.index("procedure") + 1 >= len(parts):
            return False
        return bool(cls._PRIVATIZATION_ID.match(parts[parts.index("procedure") + 1]))

    def _discover_privatization(
        self, seen_urls: set[str], titles: dict[str, str], deadline: float | None,
    ) -> list[str]:
        """Кандидаты раздела приватизации и отсев по строке списка — со счётом.

        Страницы читаются ВСЕ до предела и пачкой: площадка отвечает через
        раз, и одна и та же страница приходит то полной, то пустой (02.11.2026,
        тег «уставный капитал»: пусто без номера, десять процедур на второй).
        Пустая страница здесь — не конец списка, а ответ, который считается.
        """
        jobs = [(label, list_url, index)
                for label, list_url in self.PRIVATIZATION_LISTS
                for index in range(self.PRIVATIZATION_MAX_PAGES)]
        pages: dict[tuple[str, int], Any] = {}
        if not clock.expired(deadline):
            with ThreadPoolExecutor(max_workers=6) as pool:
                futures = {
                    pool.submit(self._read, self._page_from_zero(list_url, index),
                                clock.timeout(deadline, 25)): (label, list_url, index)
                    for label, list_url, index in jobs}
                for future in as_completed(futures):
                    label, list_url, index = futures[future]
                    try:
                        pages[(label, index)] = (self._page_from_zero(list_url, index),
                                                 future.result())
                    except Exception as exc:  # noqa: BLE001
                        pages[(label, index)] = exc
        found: list[str] = []
        listing_dropped: dict[str, int] = {}
        rows: list[dict[str, Any]] = []
        for label, _list_url in self.PRIVATIZATION_LISTS:
            row: dict[str, Any] = {"name": label, "procedure_links": 0, "not_178": 0,
                                   "empty_pages": 0}
            failures: list[str] = []
            for index in range(self.PRIVATIZATION_MAX_PAGES):
                answer = pages.get((label, index))
                if answer is None:
                    failures.append(f"страница {index + 1} не спрошена: кончился срок сбора")
                    continue
                if isinstance(answer, Exception):
                    failures.append(f"страница {index + 1}: {type(answer).__name__}: {answer}")
                    continue
                page_url, html = answer
                parser = _RoseltorgHTML()
                parser.feed(html)
                self._remember_titles(page_url, parser.links, titles)
                urls = self._procedure_urls(page_url, parser.links)
                if not urls:
                    row["empty_pages"] += 1
                for url in urls:
                    if url in seen_urls:
                        continue
                    seen_urls.add(url)
                    if not self._privatization_candidate(url):
                        row["not_178"] += 1
                        continue
                    title = titles.get(url, "")
                    problem = privatization.listing_problem(
                        title, self._area_from_text(title))
                    if problem:
                        listing_dropped[problem] = listing_dropped.get(problem, 0) + 1
                        continue
                    found.append(url)
                    row["procedure_links"] += 1
            if failures:
                row["reason"] = "; ".join(failures)
            rows.append(row)
        self.last_report["privatization_lists"] = rows
        if listing_dropped:
            self.last_report["privatization_listing_dropped"] = listing_dropped
        return found

    RELEVANT_KINDS = {
        LotKind.LAND_SALE,
        LotKind.LAND_LEASE,
        LotKind.KRT,
        LotKind.PROPERTY_COMPLEX,
        LotKind.UNFINISHED,
    }

    @property
    def platform_name(self) -> str:
        return "Roseltorg"

    @classmethod
    def _discovery_url(cls, tag: str, page: int = 1) -> str:
        params: list[tuple[str, str]] = [("tags[]", tag)]
        if page > 1:
            params.append(("page", str(page)))
        return cls.SEARCH_URL + "?" + urlencode(params)

    @staticmethod
    def _paged(url: str, page: int) -> str:
        """Тот же адрес со страницей. Первая — как есть, чужие параметры целы.

        Раздел приходит с фильтрами владельца в строке запроса; собирать адрес
        заново значило бы потерять их, а вместе с ними и сам раздел.
        """
        if page <= 1:
            return url
        parts = urlsplit(url)
        query = [(key, value) for key, value in parse_qsl(parts.query, keep_blank_values=True)
                 if key != "page"]
        query.append(("page", str(page)))
        return urlunsplit(parts._replace(query=urlencode(query)))

    @staticmethod
    def _procedure_urls(base_url: str, links: list[tuple[str, str]]) -> list[str]:
        out: list[str] = []
        seen: set[str] = set()
        for href, _title in links:
            absolute = urljoin(base_url, href)
            parsed = urlparse(absolute)
            host = (parsed.hostname or "").lower()
            if not (host == "roseltorg.ru" or host.endswith(".roseltorg.ru")):
                continue
            if not re.match(r"^/procedure/[^/]+(?:/\d+)?/?$", parsed.path):
                continue
            canonical = f"https://www.roseltorg.ru{parsed.path.rstrip('/')}"
            if canonical in seen:
                continue
            seen.add(canonical)
            out.append(canonical)
        return out

    # Заголовок лота стоит прямо в разделе, и по нему видно КРТ, не открывая
    # карточку. Раздел отдаёт 79 ссылок (живая проба владельца, 02.09.2026), а
    # за каждой идёт свой запрос: в общий срок каталога помещается десяток.
    # Пока порядок был случайным, КРТ читались вперемешку с гаражами и
    # автостоянками, и до них очередь не доходила — на экране это выглядело как
    # «фильтр нашёл один КРТ, хотя их там вагон».
    _KRT_TITLE = re.compile(r"(?iu)комплексн\w*\s+развити\w*\s+территор")

    # Место аукциона КРТ город называет в САМОМ имени процедуры, отдельного
    # поля адреса у карточки нет: «…площадью 2,90 га, расположенных по
    # адресам: г. Москва, Куркинское ш., вл. 27-39…». Мы его не читали — и
    # допуск основной подборки честно убирал лот с причиной «нет адреса или
    # кадастрового номера». На проде 03.09.2026 так уходили четыре КРТ из
    # шести: 2,9 га за 110,8 млн, 14,5 га за 87,4 млн, 11,7 га за 3 825,5 млн
    # и 6,6 га за 4,1 млн — при заполненных площади, цене и сроке подачи.
    # Владелец видел это как «как был 1 крт так и остался», и починка сбора
    # (постраничный обход) до экрана не доходила: терялось ниже по цепочке.
    #
    # Форм у города две, и обе — его собственные слова, а не наша догадка:
    # адрес после «по адресу/адресам» и место после «расположенн… в/на».
    # Ни той ни другой нет — адреса нет, и лот остаётся неполным: выдумывать
    # местоположение нельзя, на нём стоит сопоставление с эталоном сделок.
    _ADDRESS_MARKERS = (
        re.compile(r"(?iu)по\s+адрес(?:у|ам)\s*:?\s*"),
        re.compile(r"(?iu)располож\w*\s+(?:в|на)\s+"),
    )

    @classmethod
    def _address_from_title(cls, title: str) -> str:
        """Местоположение из имени процедуры — или пусто, если не названо."""
        text = (title or "").strip()
        if not text:
            return ""
        for marker in cls._ADDRESS_MARKERS:
            found = marker.search(text)
            if not found:
                continue
            tail = text[found.end():].strip(" ,;:")
            if len(tail) < 6:
                continue
            return tail[:400].strip()
        return ""

    @classmethod
    def _looks_like_krt(cls, title: str) -> bool:
        return bool(cls._KRT_TITLE.search(str(title or "")))

    @classmethod
    def _remember_titles(cls, base_url: str, links: list[tuple[str, str]],
                         titles: dict[str, str]) -> None:
        """Подпись ссылки к её карточке. Первая непустая выигрывает."""
        for href, text in links:
            if not text:
                continue
            for url in cls._procedure_urls(base_url, [(href, text)]):
                if not titles.get(url):
                    titles[url] = text

    @classmethod
    def _ordered_candidates(
        cls, urls: list[str], titles: dict[str, str]
    ) -> list[str]:
        """КРТ вперёд: срок кончается раньше, чем список.

        Порядок внутри групп сохраняется — раздел города спрашивается первым, и
        менять это местами нельзя.
        """
        krt = [url for url in urls if cls._looks_like_krt(titles.get(url, ""))]
        rest = [url for url in urls if url not in set(krt)]
        return krt + rest

    @staticmethod
    def _confirmed_moscow(lot: AuctionLot) -> bool:
        # Never inspect the whole page here: every Roseltorg page contains the
        # platform's own Moscow office address in the footer.
        if str(lot.raw.get("lot_region_code") or "") == "77":
            return True
        # Падежи читает общий разбор: своя проверка требовала именительного, и
        # «...застройки города Москвы» — заголовок живого аукциона КРТ —
        # выбрасывалось как немосковское.
        return mentions_moscow(lot.address, lot.title)

    @staticmethod
    def _is_actionable_status(status: str | None) -> bool:
        low = (status or "").lower()
        if not low:
            return True  # public search defaults to active; card markup varies by section
        if any(marker in low for marker in ("отмен", "заверш", "заключение договора", "архив")):
            return False
        return any(marker in low for marker in ("прием заяв", "приём заяв", "ожидани", "работа комиссии", "опублик"))

    @staticmethod
    def _is_asset_disposal(lot: AuctionLot) -> bool:
        """Reject procurement/services that merely mention land in their subject."""
        text = " ".join((lot.title or "", lot.procedure_type or "", str(lot.raw.get("trading_section") or ""))).lower()
        procurement = (
            "223-фз", "коммерческие закупки", "объекты закупки", "услуги по",
            "оказание услуг", "оценка (определение", "оспаривания кадастровой стоимости",
        )
        if any(marker in text for marker in procurement):
            return False
        disposal = (
            "продажа земельного участка", "продажа объекта", "продажа имущества",
            "право на заключение договора аренды", "комплексное развитие территории",
            "реализация имущества", "аукцион по продаже",
        )
        return lot.lot_kind == LotKind.KRT or any(marker in text for marker in disposal)

    def discover_moscow(self, *, deadline: float | None = None) -> list[AuctionLot]:
        # Список страниц ограничен тремя, а вот лотов на них бывает много, и за
        # каждым идёт свой запрос по двадцать пять секунд. Потолок в страницах
        # ограничивает объём, но не время; срок ограничивает время.
        self.last_report = {"source": self.platform_name, "pages": 0,
                            "cards": 0, "kept": 0, "reason": "",
                            # Что источник СОДЕРЖИТ — часть ответа. Молчание о
                            # том, чего мы не спрашиваем, читается как
                            # отсутствие таких лотов на рынке.
                            "market": ("процедуры площадки по тегам «земельный участок» и "
                                       "«комплексное развитие», раздел имущества "
                                       "«Развитие территории» по Москве и городская "
                                       "приватизация: доли обществ, земля и здания "
                                       "Московской области")}
        # Уже известные действующие КРТ проверяем раньше общего каталога.
        # Их отсутствие в поиске не доказывает завершение торгов.
        known = getattr(self, "known_krt_lots", [])
        known = [row for row in known if re.fullmatch(
            r"https://www\.roseltorg\.ru/procedure/[A-Za-z0-9_-]+/\d+/?", str(row.get("url") or ""))][:100]
        read: dict[str, AuctionLot] = {}
        attempts: dict[str, dict[str, Any]] = {}
        if known:
            with ThreadPoolExecutor(max_workers=6) as pool:
                jobs = {pool.submit(self.fetch_lot, row["url"], deadline=deadline): row["url"]
                        for row in known}
                for job in as_completed(jobs):
                    url = jobs[job]
                    try:
                        read[url] = job.result()
                    except Exception as exc:
                        attempts[url] = {"state": "unread", "reason": str(exc)[:300]}
        candidate_urls: list[str] = list(dict.fromkeys(row["url"] for row in known))
        # Память не считается уже просмотренной страницей поиска.
        seen_urls: set[str] = set()
        # Подпись ссылки из раздела: по ней КРТ видно до открытия карточки.
        titles: dict[str, str] = {}
        # Раздел имущества спрашивается ПЕРВЫМ: это адрес, с которого город
        # публикует КРТ, и уступать его тегам, когда срок кончится на середине,
        # было бы решением наоборот.
        section_found = 0
        for label, section_url in self.SECTION_URLS:
            # Раздел читается ПОСТРАНИЧНО. Прежде он спрашивался ровно одной
            # страницей — у тегов обход был, у раздела нет, — и всё, что не
            # уместилось на первой, до нас не доезжало вовсе. На экране
            # владельца в этом разделе 44 процедуры (02.09.2026), а мы видели
            # первую страницу и объясняли недостачу порядком чтения.
            page_found = 0
            failed = ""
            for page in range(1, self.SECTION_MAX_PAGES + 1):
                if clock.expired(deadline):
                    self.last_report["reason"] = (
                        f"остановлено по времени на странице {page} раздела «{label}»")
                    break
                page_url = self._paged(section_url, page)
                try:
                    html = self._read(page_url, clock.timeout(deadline, 25))
                except Exception as exc:  # noqa: BLE001
                    # Неответ раздела — строка охвата, а не отказ всей разведке:
                    # молчание источника нельзя показывать как отсутствие лотов.
                    failed = f"{type(exc).__name__}: {exc}"
                    break
                parser = _RoseltorgHTML()
                parser.feed(html)
                found = [url for url in self._procedure_urls(page_url, parser.links)
                         if url not in seen_urls]
                self._remember_titles(page_url, parser.links, titles)
                if not found:
                    # Страница без единой НОВОЙ ссылки — это конец списка либо
                    # тот же список второй раз: дальше идти незачем.
                    break
                candidate_urls.extend(found)
                seen_urls.update(found)
                page_found += len(found)
            section_found += page_found
            row = {"name": label, "procedure_links": page_found,
                   "krt_titles": sum(
                       1 for url in candidate_urls
                       if self._looks_like_krt(titles.get(url, "")))}
            if failed:
                row["reason"] = failed
            self.last_report.setdefault("sections", []).append(row)

        for tag in self.DISCOVERY_TAGS:
            for page in range(1, self.DISCOVERY_MAX_PAGES + 1):
                if clock.expired(deadline):
                    self.last_report["reason"] = (
                        f"остановлено по времени на странице {page}")
                    break
                search_url = self._discovery_url(tag, page)
                try:
                    html = self._read(search_url, clock.timeout(deadline, 25))
                except Exception as exc:  # noqa: BLE001 — прочитанные карточки не теряем
                    self.last_report["reason"] = f"Поиск по тегу «{tag}», страница {page}: {exc}"
                    break
                parser = _RoseltorgHTML()
                parser.feed(html)
                page_urls = self._procedure_urls(search_url, parser.links)
                # Подписи собираются и здесь: прежде они брались только из
                # раздела, и у карточек с теговых страниц заголовка не было
                # вовсе — порядок чтения их не поднимал, а счётчик «КРТ по
                # заголовкам» их не видел. Правка порядка при этом выглядела
                # применённой.
                self._remember_titles(search_url, parser.links, titles)
                new_urls = [url for url in page_urls if url not in seen_urls]
                if not new_urls:
                    break
                candidate_urls.extend(new_urls)
                seen_urls.update(new_urls)

        # Раздел приватизации — после разделов и тегов: они спрашивались
        # раньше, и их выдачу новый вход не вытесняет.
        privatization_urls = self._discover_privatization(seen_urls, titles, deadline)
        candidate_urls.extend(privatization_urls)
        # Читаем в порядке «сначала то, за чем пришли»: срок кончается раньше,
        # чем список карточек.
        candidate_urls = list(dict.fromkeys(candidate_urls))
        candidate_urls = self._ordered_candidates(candidate_urls, titles)
        lots: list[AuctionLot] = []
        seen_lots: set[str] = set()
        self.last_report["cards"] = len(candidate_urls)
        self.last_report["krt_titles"] = sum(
            1 for url in candidate_urls if self._looks_like_krt(titles.get(url, "")))
        # Карточки читаются пачкой, а не по одной. За каждой идёт свой запрос;
        # по очереди сорок две карточки не умещаются в общий срок каталога
        # (сорок секунд на ВСЕ источники), и сбор обрывался на первых. Владелец
        # видел это как «фильтр нашёл один КРТ, хотя их там чуть ли не десять»
        # (02.09.2026) — и был прав: остальные просто не успели прочитаться.
        #
        # Шесть потоков — не «побыстрее», а ровно столько, чтобы уложиться:
        # больше значит стучаться в чужую площадку без нужды.
        unread = len(attempts)
        if candidate_urls and not clock.expired(deadline):
            with ThreadPoolExecutor(max_workers=6) as pool:
                jobs = {pool.submit(self.fetch_lot, url, deadline=deadline): url
                        for url in candidate_urls if url not in read and url not in attempts}
                for job in as_completed(jobs):
                    try:
                        read[jobs[job]] = job.result()
                    except Exception as exc:
                        attempts[jobs[job]] = {"state": "unread", "reason": str(exc)[:300]}
                        # Одна битая или недоступная процедура не роняет выдачу.
                        unread += 1
        # Отсев называет причину. «Одна карточка КРТ» неотличима от «остальные
        # закрыты», пока не сказано, на каком именно шаге они ушли: владелец
        # видел единицу и после правки порядка чтения (02.09.2026), и ответить
        # «почему» было нечем — счётчики говорили только «карточек N, лотов M».
        dropped: dict[str, int] = {}
        krt_dropped: dict[str, int] = {}
        tally = privatization.Tally()

        def drop(reason: str, is_krt: bool, *, confirmed=False) -> None:
            attempts[lot_url] = {"state": "excluded", "reason": reason}
            if confirmed:
                attempts[lot_url]["confirmed_exclusion"] = True
            dropped[reason] = dropped.get(reason, 0) + 1
            if is_krt:
                krt_dropped[reason] = krt_dropped.get(reason, 0) + 1

        for lot_url in candidate_urls:
            lot = read.get(lot_url)
            if lot is None:
                continue
            # КРТ по заголовку раздела ИЛИ по разбору карточки: подпись бывает
            # обрезана, а вид лота — прочитан.
            is_krt = (lot.lot_kind == LotKind.KRT
                      or self._looks_like_krt(titles.get(lot_url, ""))
                      or self._looks_like_krt(lot.title or ""))
            if privatization.applies(lot):
                # Городская приватизация и продажа городской земли — своё
                # правило: регион Москва или МО, срок подачи идёт, земля от
                # 0,5 га, здание от 1 000 м², доли — по правилу для долей.
                # Вид «доля» и «Продажа доли» прежние шаги отсекали молча.
                if not tally.keep(lot):
                    attempts[lot_url] = {"state": "excluded", "reason": privatization.verdict(lot)}
                    continue
                if lot.canonical_key in seen_lots:
                    drop("дубль", is_krt)
                    continue
                seen_lots.add(lot.canonical_key)
                lot.raw["discovered_via"] = "Roseltorg: раздел приватизации (178-ФЗ)"
                lots.append(lot)
                attempts[lot_url] = {"state": "collected", "reason": "Карточка прочитана"}
                continue
            if lot.lot_kind not in self.RELEVANT_KINDS:
                drop("вид лота не девелоперский", is_krt)
                continue
            if not self._is_asset_disposal(lot):
                drop("не распоряжение имуществом", is_krt)
                continue
            if not self._confirmed_moscow(lot):
                drop("Москва не подтверждена", is_krt)
                continue
            if not self._is_actionable_status(lot.status):
                drop(f"статус «{lot.status or 'не назван'}»", is_krt,
                     confirmed=any(marker in (lot.status or "").lower() for marker in
                                   ("отмен", "заверш", "заключение договора", "архив")))
                continue
            if not deadline_is_current(lot.application_deadline):
                drop("срок подачи прошёл или не назван", is_krt)
                continue
            if lot.canonical_key in seen_lots:
                drop("дубль", is_krt)
                continue
            seen_lots.add(lot.canonical_key)
            lot.raw["discovered_via"] = "Roseltorg public tags[] search"
            lots.append(lot)
            attempts[lot_url] = {"state": "collected", "reason": "Карточка прочитана"}
        for url in candidate_urls:
            attempts.setdefault(url, {"state": "unread", "reason": "Карточка не прочитана до окончания срока сбора"})
        self.last_report["lot_checks"] = attempts
        if dropped:
            self.last_report["dropped"] = dict(
                sorted(dropped.items(), key=lambda pair: -pair[1]))
        if krt_dropped:
            self.last_report["krt_dropped"] = dict(
                sorted(krt_dropped.items(), key=lambda pair: -pair[1]))
        self.last_report["krt_read"] = sum(
            1 for url, lot in read.items()
            if self._looks_like_krt(titles.get(url, ""))
            or lot.lot_kind == LotKind.KRT
            or self._looks_like_krt(lot.title or ""))
        self.last_report["kept"] = len(lots)
        self.last_report.update(tally.report())
        self.last_report["from_section"] = section_found
        if unread:
            # Непрочитанная карточка — «не знаем», а не «лота нет».
            self.last_report["unread_cards"] = unread
            self.last_report["reason"] = (
                self.last_report.get("reason")
                or f"не прочитано карточек {unread} из {len(candidate_urls)}: "
                   "источник не ответил или кончился срок сбора")
        return lots

    def discover_moscow_history(
        self,
        since: date,
        until: date,
        *,
        candidate_urls: tuple[str, ...] = (),
    ) -> list[AuctionLot]:
        """Replay known public procedure cards inside a bounded date window.

        Roseltorg exposes archive selection in its public UI, but its underlying
        request parameter is not a stable documented contract. History therefore
        accepts only explicit official procedure URLs instead of guessing a private
        endpoint or changing the production tag search.
        """
        if since > until:
            raise ValueError("history start date must not be after end date")
        lots: list[AuctionLot] = []
        seen_source_ids: set[str] = set()
        for lot_url in dict.fromkeys(candidate_urls):
            parsed = urlparse(lot_url)
            host = (parsed.hostname or "").lower()
            if not (host == "roseltorg.ru" or host.endswith(".roseltorg.ru")):
                continue
            if "/procedure/" not in parsed.path:
                continue
            # Explicit replay failures are surfaced to the caller. Silently
            # returning an empty historical result would be a false negative.
            lot = self.fetch_lot(lot_url)
            published_at = self._published_at(str(lot.raw.get("page_text") or ""))
            if published_at is None or not (since <= published_at.date() <= until):
                continue
            if lot.lot_kind not in self.RELEVANT_KINDS or not self._confirmed_moscow(lot):
                continue
            if lot.source.external_lot_id in seen_source_ids:
                continue
            seen_source_ids.add(lot.source.external_lot_id)
            lot.raw["published_at"] = published_at.isoformat()
            lot.raw["discovery_mode"] = "history"
            lot.raw["discovered_via"] = "Roseltorg public procedure-card replay"
            lots.append(lot)
        return lots

    def fetch_lot(self, lot_url: str, *, deadline: float | None = None) -> AuctionLot:
        host = (urlparse(lot_url).hostname or "").lower()
        if not (host == "roseltorg.ru" or host.endswith(".roseltorg.ru")):
            raise ValueError("RoseltorgAdapter accepts only official Roseltorg URLs")
        if "/procedure/" not in urlparse(lot_url).path:
            raise ValueError("Roseltorg URL must point to a public /procedure/ card")

        # Карточка спрашивается ПОВТОРНО при перебое: Росэлторг отвечает через
        # раз, и один таймаут стоил целого лота. Измерено с прода 14.09.2026 —
        # 502/502/200/200/502/502 при паузах по сорок секунд; проход за
        # извещениями в тот день получил пять таймаутов подряд и записал пять
        # отказов площадки там, где надо было спросить второй раз. Срок
        # сильнее повтора: пауза, не укладывающаяся в остаток, его прекращает.
        html = self._read(lot_url, clock.timeout(deadline, 20),
                          attempts=reading.ATTEMPTS, deadline=deadline)
        parser = _RoseltorgHTML()
        parser.feed(html)
        text = parser.text
        fetched_at = utc_now_iso()

        path_parts = [p for p in urlparse(lot_url).path.split("/") if p]
        proc_idx = path_parts.index("procedure")
        procedure_id = path_parts[proc_idx + 1] if len(path_parts) > proc_idx + 1 else lot_url
        lot_no = path_parts[proc_idx + 2] if len(path_parts) > proc_idx + 2 else "1"

        title = self._title(text, procedure_id, lot_no)
        procedure_method = self._value(text, "Способ проведения", ("Торговая секция", "Подробнее", "Запрос на разъяснение"))
        section = self._value(text, "Торговая секция", ("Подробнее", "Запрос на разъяснение", "Прием заявок", "Приём заявок"))
        start_price = self._money_near(text, "Начальная цена")
        if start_price is None:
            start_price = self._first_lot_money(text, lot_no)
        deposit = self._money_near(text, "Обеспечение заявки")
        application_start = self._application_start(text)
        deadline = self._deadline(text)
        auction_date, auction_label = self._auction_date(text)
        organizer = self._value(text, "Организатор торгов", ("ФИО", "Телефон", "E-mail", "Способ проведения"))
        seller = self._value(text, "Название организации", ("Юридический адрес продавца", "Почтовый адрес продавца", "Место поставки"))
        status = self._status(text, lot_no)
        lot_region_code = self._lot_region_code(text, lot_no)
        docs = self._documents(lot_url, parser.links, fetched_at)
        cad = cadastral_numbers(title + " " + text)
        area = self._area_from_text(title)
        lot_kind = classify_lot(title, procedure_method or "", [d.title for d in docs])
        published_at = self._published_at(text)

        source = AuctionSource(
            platform=SourceKind.ROSELTORG,
            lot_url=lot_url,
            external_lot_id=f"{procedure_id}/{lot_no}",
            fetched_at=fetched_at,
            source_name="Росэлторг",
        )
        lot = AuctionLot(
            source=source,
            lot_kind=lot_kind,
            title=title,
            cadastral_numbers=cad,
            # Адрес из имени процедуры ставится, только когда своего
            # нет: прочитанный со страницы сильнее выведенного.
            address=self._address_from_title(title) or None,
            land_area_sqm=area,
            seller=seller,
            organizer=organizer,
            procedure_type=procedure_method,
            # Торговая секция — рубрика самой площадки, и она, а не наша
            # посылка «Росэлторг = городские торги», говорит, с какого рынка
            # лот. Не опознали — `OTHER`: неопознанное не выдаётся за городское.
            origin=origin_from_evidence(
                seller=seller, organizer=organizer,
                procedure_type=procedure_method, text=section,
            ),
            start_price_rub=start_price,
            current_price_rub=start_price,
            deposit_rub=deposit,
            application_start=application_start,
            application_deadline=deadline,
            auction_date=auction_date,
            status=status,
            documents=docs,
            raw={
                "trading_section": section,
                "lot_region_code": lot_region_code,
                "page_text": text,
                "published_at": published_at.isoformat() if published_at is not None else None,
            },
        )
        self._read_privatization_fields(lot, text)
        organizer = lot.organizer
        procedure_method = lot.procedure_type
        for field, value in {
            "title": title,
            "cadastral_numbers": ", ".join(cad),
            "land_area_sqm": str(area) if area is not None else None,
            "seller": seller,
            "organizer": organizer,
            "procedure_type": procedure_method,
            "start_price_rub": str(start_price) if start_price is not None else None,
            "deposit_rub": str(deposit) if deposit is not None else None,
            "application_start": application_start,
            "application_deadline": deadline,
            "status": status,
        }.items():
            if value is not None:
                lot.provenance[field] = Provenance(source_url=lot_url, fetched_at=fetched_at, raw_value=value)
        if auction_date:
            lot.provenance["auction_date"] = Provenance(
                source_url=lot_url, fetched_at=fetched_at, raw_value=auction_date,
                source_section=f"карточка, «Этапы»: {auction_label}")
        return lot

    # Поля карточки по подписи, а не по первому вхождению слова. Первое
    # «Организатор торгов» на странице — меню регистрации («…Получает
    # предложения…»), первое «Способ проведения» — разметка для поисковиков
    # (`"name": "Способ проведения", "value": …`). Разбор по первому вхождению
    # клал в лот куски меню площадки (карточка 178fz30102600019, 02.11.2026).
    _CLEAN_METHOD = re.compile(
        r"Способ проведения\s+([^\"{}|]{3,120}?)\s+Торговая секция")
    _CLEAN_SECTION = re.compile(
        r"Торговая секция\s+([^\"{}|]{3,160}?)\s+(?:Подробнее|Запрос на разъяснение)")
    _CLEAN_ORGANIZER = re.compile(
        r"Организатор торгов\s+(?:Название организации\s+)?"
        r"([А-ЯЁ\"«][^|{}]{2,160}?\(ИНН\s*\d{10}\))")
    _LOCATION = re.compile(
        r"Расположение\s+(.{6,300}?)(?=\s+(?:Организатор торгов|Название организации|"
        r"Показать на карте|Продавец|Об объекте|Документ))")
    _LAND_AREA = re.compile(
        r"(?iu)Площадь земельного участка\s*([\d\s\u00a0]+(?:[.,]\d+)?)\s*(?:м²|м2|кв\.?\s*м)")

    @classmethod
    def _read_privatization_fields(cls, lot: AuctionLot, text: str) -> None:
        """Чистые подписи карточки и площадь — для правила приватизации.

        Найденное по подписи заменяет найденное по первому слову; не нашли —
        прежнее значение остаётся, а не стирается в пусто.
        """
        for pattern, setter in (
            (cls._CLEAN_METHOD, lambda value: setattr(lot, "procedure_type", value)),
            (cls._CLEAN_ORGANIZER, lambda value: setattr(lot, "organizer", value)),
            (cls._CLEAN_SECTION, lambda value: lot.raw.__setitem__("trading_section_clean", value)),
            (cls._LOCATION, lambda value: lot.raw.__setitem__("location", value)),
        ):
            found = pattern.search(text)
            if found:
                setter(normalize_space(found.group(1)).strip(" ,;:"))
        if not privatization.is_privatization(lot):
            return
        # У лота приватизации площадь в названии — площадь ПРЕДМЕТА: у здания
        # это метры здания, у участка — метры участка. Отнести её к земле при
        # любом предмете значило бы мерить здание порогом участка.
        land = cls._LAND_AREA.search(text)
        land_area = parse_decimal(land.group(1)) if land else None
        if privatization.subject(lot) == "building":
            if lot.land_area_sqm is not None and lot.building_area_sqm is None:
                lot.building_area_sqm = lot.land_area_sqm
                lot.land_area_sqm = None
            if land_area is not None:
                lot.land_area_sqm = land_area
        elif land_area is not None and lot.land_area_sqm is None:
            lot.land_area_sqm = land_area

    @staticmethod
    def _published_at(text: str) -> datetime | None:
        match = re.search(
            r"Публикация\s+извещения\s*(?:\|)?\s*"
            r"(\d{2}\.\d{2}\.\d{2,4})(?:\s+(\d{2}:\d{2}(?::\d{2})?))?",
            text,
            re.I,
        )
        if not match:
            return None
        raw_date = match.group(1)
        clock = match.group(2) or "00:00:00"
        if len(clock) == 5:
            clock += ":00"
        date_format = "%d.%m.%y" if len(raw_date.rsplit(".", 1)[-1]) == 2 else "%d.%m.%Y"
        return datetime.strptime(f"{raw_date} {clock}", f"{date_format} %H:%M:%S").replace(tzinfo=_MOSCOW)

    @staticmethod
    def _lot_snippet(text: str, lot_no: str, limit: int = 5000) -> str:
        match = re.search(rf"\bЛот\s*(?:№\s*)?{re.escape(lot_no)}\b", text, re.I)
        if not match:
            return text[:limit]
        return text[match.start(): match.start() + limit]

    @staticmethod
    def _lot_region_code(text: str, lot_no: str) -> str | None:
        snippet = RoseltorgAdapter._lot_snippet(text, lot_no, 3500)
        # Region labels on public cards are rendered as e.g. `77. г. Москва`.
        match = re.search(r"\b(\d{2})\.\s*(?:г\.?\s*)?[А-ЯЁ][А-ЯЁа-яё -]{2,60}", snippet)
        return match.group(1) if match else None

    @staticmethod
    def _title(text: str, procedure_id: str, lot_no: str) -> str:
        candidates = (
            rf"Лот\s*{re.escape(lot_no)}\s+(?:Прием заявок|Приём заявок|Опубликован|Ожидание приема заявок|Ожидание приёма заявок|Работа комиссии|Заключение договора|Отменен|Отменён)?\s*(.+?)(?=Теги бета|Обеспечение заявки|Плата за участие|Посмотреть детальную информацию|Показать полностью|Документы|Объекты закупки|Этапы)",
            rf"Лот\s*№\s*{re.escape(lot_no)}\s*[-–—:]?\s*(.+?)(?=Информация по торгам|Этапы|Дополнительная информация|Прием заявок|Приём заявок)",
            rf"Процедура:\s*{re.escape(procedure_id)}\s*(.+?)(?=Организатор торгов|Информация по торгам|Этапы|Дополнительная информация)",
        )
        for pattern in candidates:
            match = re.search(pattern, text, re.I)
            if match:
                value = RoseltorgAdapter._clean_title(match.group(1))
                if len(value) >= 8:
                    return value[:1500]
        procedure_name = RoseltorgAdapter._value(text, "Наименование процедуры", ("Организатор торгов", "ФИО", "Телефон"))
        if procedure_name:
            return procedure_name[:1500]
        return f"Росэлторг {procedure_id}, лот {lot_no}"

    @staticmethod
    def _clean_title(value: str) -> str:
        clean = normalize_space(value)
        clean = re.split(
            r"Показать\s+полностью|\bДокументы\b|Объекты\s+закупки|\bНМЦ\b|Место\s+поставки",
            clean,
            maxsplit=1,
            flags=re.I,
        )[0]
        return normalize_space(clean).strip(" :-")

    @staticmethod
    def _value(text: str, label: str, stops: tuple[str, ...]):
        low = text.lower()
        idx = low.find(label.lower())
        if idx < 0:
            return None
        start = idx + len(label)
        end = len(text)
        tail = low[start:]
        for stop in stops:
            pos = tail.find(stop.lower())
            if pos >= 0:
                end = min(end, start + pos)
        value = normalize_space(text[start:end]).strip(" :-")
        return value[:2000] if value else None

    @staticmethod
    def _money_near(text: str, label: str):
        idx = text.lower().find(label.lower())
        if idx < 0:
            return None
        snippet = text[idx: idx + 250]
        match = re.search(r"([\d\s\u00a0]+(?:[.,]\d+)?)\s*₽", snippet)
        return parse_money(match.group(0)) if match else None

    @staticmethod
    def _first_lot_money(text: str, lot_no: str = "1"):
        snippet = RoseltorgAdapter._lot_snippet(text, lot_no, 2500)
        matches = re.findall(r"(\d[\d\s\u00a0]*(?:[.,]\d+)?)\s*₽", snippet)
        for raw in matches:
            value = parse_money(raw + " ₽")
            if value is not None and value >= 1:
                return value
        return None

    @staticmethod
    def _application_start(text: str):
        # Росэлторг пишет начало кампании несколькими подписями в зависимости
        # от секции и версии карточки. Берём только явно подписанную дату:
        # публикация процедуры сама по себе не означает начало приёма заявок.
        patterns = (
            r"Дата и время начала при[её]ма заявок\s*(?:\||с)?\s*(\d{2}\.\d{2}\.\d{2,4}\s+\d{2}:\d{2}(?::\d{2})?)",
            r"Начало при[её]ма заявок\s*(\d{2}\.\d{2}\.\d{2,4})\s*(?:в|\s)\s*(\d{2}:\d{2}(?::\d{2})?)",
            r"При[её]м заявок\s*с\s*(\d{2}\.\d{2}\.\d{2,4}\s+\d{2}:\d{2}(?::\d{2})?)",
            r"Дата и время начала при[её]ма заявок\s*(?:\||с)?\s*(\d{2}\.\d{2}\.\d{2,4})\b",
            r"Начало при[её]ма заявок\s*(\d{2}\.\d{2}\.\d{2,4})\b",
            r"При[её]м заявок\s*с\s*(\d{2}\.\d{2}\.\d{2,4})\b",
        )
        for pattern in patterns:
            match = re.search(pattern, text, re.I)
            if match:
                return " ".join(group for group in match.groups() if group)
        return None

    # Подпись даты торгов в карточке. Порядок — от точной к общей; дата берётся
    # только ПОСЛЕ своей подписи, а не по положению в тексте: соседние строки
    # «Этапов» — окончание заявок и вскрытие конвертов — тоже даты.
    _AUCTION_LABELS = (
        "Дата и время проведения торгов",
        "Дата и время проведения аукциона",
        "Дата проведения торгов",
        "Дата проведения аукциона",
        "Проведение торгов",
        "Проведение аукциона",
    )

    @classmethod
    def _auction_date(cls, text: str) -> tuple[str | None, str | None]:
        """Дата торгов и подпись, после которой она стоит; нет подписи — (None, None)."""
        for label in cls._AUCTION_LABELS:
            match = re.search(
                re.escape(label) + r"\s*:?\s*(?:\|\s*)?(\d{2}\.\d{2}\.\d{2,4})"
                r"(?:\s+(\d{2}:\d{2}(?::\d{2})?))?", text, re.I)
            if match:
                return " ".join(g for g in match.groups() if g), label
        return None, None

    @staticmethod
    def _deadline(text: str):
        patterns = (
            r"Дата и время окончания при[её]ма заявок\s*(?:\||до)?\s*(\d{2}\.\d{2}\.\d{2,4}\s+\d{2}:\d{2}(?::\d{2})?)",
            r"Окончание при[её]ма заявок\s*(\d{2}\.\d{2}\.\d{4})\s*(?:в|\s)\s*(\d{2}:\d{2}(?::\d{2})?)",
            r"При[её]м заявок\s*до\s*(\d{2}\.\d{2}\.\d{2,4}\s+\d{2}:\d{2}(?::\d{2})?)",
            # Час называют не всегда: «заявки до 21.09.26» — обычная строка
            # извещения города. Эти образцы стоят ПОСЛЕ образцов с часом,
            # чтобы час, если он есть, не потерялся.
            r"Дата и время окончания при[её]ма заявок\s*(?:\||до)?\s*(\d{2}\.\d{2}\.\d{2,4})\b",
            r"При[её]м заявок\s*до\s*(\d{2}\.\d{2}\.\d{2,4})\b",
            r"Окончание при[её]ма заявок\s*(\d{2}\.\d{2}\.\d{2,4})\b",
            r"[Зз]аявк\w*\s+до\s*(\d{2}\.\d{2}\.\d{2,4})\b",
        )
        for pattern in patterns:
            match = re.search(pattern, text, re.I)
            if match:
                return " ".join(group for group in match.groups() if group)
        return RoseltorgAdapter._value(text, "Окончание приема заявок", ("Обеспечение заявки", "Обеспечение контракта", "Организатор торгов"))

    @staticmethod
    def _status(text: str, lot_no: str = "1"):
        snippet = RoseltorgAdapter._lot_snippet(text, lot_no, 650)
        markers = (
            "Ожидание приема заявок",
            "Ожидание приёма заявок",
            "Прием заявок",
            "Приём заявок",
            "Работа комиссии",
            "Опубликован",
            "Отменен",
            "Отменён",
            "Процедура завершена",
            "Заключение договора",
        )
        low = snippet.lower()
        for marker in markers:
            if marker.lower() in low:
                return marker
        return None

    @staticmethod
    def _area_from_text(text: str):
        match = re.search(r"(?:площад(?:ь|ью)\s*)?(\d[\d\s\u00a0]*(?:[.,]\d+)?)\s*(?:кв\.?\s*м|м2|м²)", text, re.I)
        if match:
            return parse_decimal(match.group(1))
        # Город меряет площадки гектарами: «...города Москвы, площадью 14,62 га».
        # Метров при этом нет вовсе, а допуск подборки требует площадь — лот
        # уходил в неполные, не будучи неполным.
        return parse_hectares_sqm(text)

    @staticmethod
    def _own_procedure(base_url: str) -> str:
        """Номер процедуры, чью страницу мы читаем. По нему отличают свои ссылки."""
        match = re.search(r"/procedure/(\d{6,})", urlparse(base_url).path)
        return match.group(1) if match else ""

    @staticmethod
    def _is_attachment(absolute: str, own: str) -> bool:
        """Вложение лота — ФАЙЛ этого лота, а не карточка соседнего аукциона.

        Страница процедуры Росэлторга несёт блок «похожие торги», и ссылки оттуда
        проходили отбор по словам: заголовок соседнего лота — «Аукцион на право
        заключения ДОГОВОРА о комплексном развитии…», а «договор» стоит в
        маркерах. На МКАД, 41 км из 27 «вложений» настоящими файлами были 15, а
        одиннадцать — карточки чужих аукционов (замер 21.09.2026). Их качали,
        разбирали как HTML и засчитывали прочитанными: счёт вложений врал почти
        вдвое, а состав территории искали в том числе в чужих лотах.

        Отличает их адрес, а не заголовок: файл лежит на `/file/get/`, карточка —
        на `/procedure/<номер>`, и чужая от своей отличается номером.
        """
        parsed = urlparse(absolute)
        if "/file/get/" in parsed.path:
            return True
        found = re.search(r"/procedure/(\d{6,})", parsed.path)
        if found:
            # Своя страница остаётся: «Документация по торгам» — это она, и
            # программа КРТ читается в том числе из её текста.
            return bool(own) and found.group(1) == own
        return False

    @staticmethod
    def _documents(base_url: str, links: list[tuple[str, str]], fetched_at: str) -> list[AuctionDocument]:
        out: list[AuctionDocument] = []
        seen: set[str] = set()
        own = RoseltorgAdapter._own_procedure(base_url)
        markers = (
            "договор",
            "документац",
            "гпзу",
            "егрн",
            "выписк",
            "решение",
            "проект",
            "извещ",
            "приказ",
            "приложение",
            ".pdf",
            ".doc",
            ".zip",
        )
        for href, title in links:
            absolute = urljoin(base_url, href)
            low = (title + " " + href).lower()
            if absolute in seen or not any(m in low for m in markers):
                continue
            if not RoseltorgAdapter._is_attachment(absolute, own):
                continue
            seen.add(absolute)
            dtype = "other"
            if "гпзу" in low:
                dtype = "gpzu"
            elif "егрн" in low or "выписк" in low:
                dtype = "egrn"
            elif "решение" in low and "крт" in low:
                dtype = "krt_decision"
            elif "извещ" in low:
                dtype = "notice"
            elif "прилож" in low:
                dtype = "annex"
            elif "договор" in low:
                dtype = "agreement"
            out.append(
                AuctionDocument(
                    title=title or href.rsplit("/", 1)[-1],
                    url=absolute,
                    document_type=dtype,
                    fetched_at=fetched_at,
                )
            )
        return out
