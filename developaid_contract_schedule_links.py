"""Proposed links from positions of the «Расчёт договорной стоимости» to ГПР lines.

A position and a schedule line are compared by three signs read from their
names: the building (корпус, автостоянка), the part (под- or надземная) and the
kind of work (вертикальные конструкции, плиты перекрытия, лестницы …). A line
inherits building and part from its headings; a position from its group and
section, when its own name is silent. A floor named by the position narrows
the lines to that floor.

A position numbered and named like a line of the schedule (4.1 «(В-3) Витражная
система …» in both) gets that line; so does a position under a heading of the
estimate numbered and named like a line. Such a match decides alone: a number
repeated in the schedule, or a line of another building or part, is a review item, not
a link by the kind of work. A repeated number is linked by the owner's hand, the line
named alike ticked in advance; a line of another building carries the schedule's object
as a `fix` the owner may take for the whole estimate at once. Otherwise a position whose signs are all read gets
every leaf line with the same signs.
Spread over several lines, its cost is divided by their duration, and this is
labelled as an assumption (owner's decision 2А). Anything less certain is a
review item with its reason, never a guess: several buildings, an unread kind,
no line. A position of a supplementary agreement with clear signs and no line
is additional scope without a term (3А) and stays outside the accumulated plan.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import re
from collections import Counter

NO_SCHEDULE_REASON = ("График производства работ этой или прежней редакции не загружен: "
                      "сопоставить позицию не с чем.")

# Order matters: the first kind found in the name wins.
_KINDS = (
    ("piles", "оголовки свай", r"свай"),
    ("preparation", "бетонная подготовка", r"бетонн\w*\s+подготовк"),
    ("screed", "стяжка", r"стяжк"),
    ("insulation", "гидроизоляция", r"изоляц"),
    ("foundation", "фундаментная плита", r"фундаментн\w*\s+плит|ростверк|армирование\s+фп"),
    ("stairs", "лестницы", r"лестни"),
    ("ramp", "пандус", r"пандус"),
    ("vertical", "стены, колонны и пилоны", r"вертикальн\w*\s+конструкц|\bстен|колонн|пилон"),
    ("slab", "плиты перекрытия и покрытия", r"плит\w*\s+(?:перекр|перект|покрыт)|перекрыти|перектыти"),
    ("crane", "башенные краны", r"башенн\w*\s+кран"),
    ("site", "организация площадки", r"мобилизац|организаци\w*\s+строительн"),
)
_PART = ((r"надземн|выше\s+отм", "above"), (r"подземн|ниже\s+отм|автостоянк|паркинг", "below"))
_BUILDING_LIST = re.compile(r"(?<!\w)корпус(?:ами|ах|ов|ом|а|у|е|ы)?(?![А-яЁё])\s*", re.I)
_BUILDING_NUMBER = re.compile(r"(?:№\s*)?(\d+)(?:\s*[-−–—]\s*(\d+))?")
_BUILDING_MORE = re.compile(r"\s*(?:,\s*(?:и\s*)?|и\s*)", re.I)
_FLOOR_AFTER_NUMBER = re.compile(r"\s*(?:[-−–—]\s*)?(?:ого|го|ый|ой|й)?\s*этаж", re.I)
_BUILDING_SHORT = re.compile(r"(?<![\wА-яЁё])К\s?(\d+)(?![\wА-яЁё])")
_FLOOR = re.compile(r"(?<![-−–\d])(\d+)\s*-?\s*(?:ого|го|ый|ой|й)?\s+этаж", re.I)
_FLOOR_NUMBER = r"\d+(?:\s*[-−–—]\s*\d+)?(?:\s*[-−–—]?\s*(?:ого|го|ый|ой|й))?"
_FLOOR_WORD = r"этаж(?:ами|ах|ам|ей|ом|а|е|и)?(?![А-яЁё])"
_FLOOR_SCOPE = re.compile(r"(?<![\w−–—-])(" + _FLOOR_NUMBER + r"(?:\s*(?:,|и)\s*" +
                          _FLOOR_NUMBER + r")*)\s*(" + _FLOOR_WORD + r")\s*", re.I)
_FLOOR_SCOPE_AFTER_NOUN = re.compile(r"(" + _FLOOR_WORD + r")\s*(" + _FLOOR_NUMBER +
                                   r"(?:\s*(?:,|и)\s*" + _FLOOR_NUMBER + r")*)\s*", re.I)
# Work of the whole site: a position and a line that both name no building belong together.
_SITE_WIDE = {"site"}
_SIDE = {"above": "надземной", "below": "подземной"}
UNKNOWN_WORK = "Вид работ по названию позиции не определён."
SHARE_ASSUMPTION = ("Стоимость позиции разделена между строками графика пропорционально их длительности: "
                    "это допущение, а не данные расчёта.")


def _text(value):
    return re.sub(r"\s+", " ", str(value or "")).strip()


def kind(name):
    low = _text(name).lower()
    return next(((key, label) for key, label, pattern in _KINDS if re.search(pattern, low)), (None, None))


def _corpus_list(text, cursor):
    numbers, found = [], set()
    while number := _BUILDING_NUMBER.match(text, cursor):
        if numbers and _FLOOR_AFTER_NUMBER.match(text, number.end()):
            # The floor noun also qualifies a preceding numeric list.
            # Only its first term was explicitly qualified as a corpus.
            numbers = numbers[:1]
            break
        numbers.append(number.groups())
        more = _BUILDING_MORE.match(text, number.end())
        if not more:
            break
        cursor = more.end()
    for first, last in numbers:
        if last is None:
            found.add(f"корпус {first}")
        elif len(first) <= 6 and len(last) <= 6 and 0 <= int(last)-int(first) < 100:
            found.update(f"корпус {n}" for n in range(int(first), int(last)+1))
        else:
            # Do not silently truncate or allocate an unbounded range.
            found.add(f"корпус {first}-{last}")
    return found


def buildings(name):
    """Explicit corpus numbers, stopping before a floor qualified number.

    A comma after «корпуса 1» can introduce «8–12 этажа корпуса 2», rather
    than another corpus. A range immediately after the corpus noun does name
    corpora; expand only short ascending ranges and keep other ranges literal.
    """
    text = _text(name)
    found = set()
    for match in _BUILDING_LIST.finditer(text):
        found.update(_corpus_list(text, match.end()))
    found |= {f"корпус {n}" for n in _BUILDING_SHORT.findall(text)}
    if re.search(r"автостоянк|паркинг", text, re.I):
        found.add("автостоянка")
    return found


def part(name):
    low = _text(name).lower()
    return next((value for pattern, value in _PART if re.search(pattern, low)), None)


def floors(name):
    return {int(n) for n in _FLOOR.findall(_text(name))}


_CORPUS_FLOOR_PAIR = re.compile(r"корпус\s+№?\s*(\d{1,6})\s+этаж\s+(\d{1,6})", re.I)


def _paired_floors(text, inherited):
    """Only complete, individually labelled pairs. Parking has no implied floor."""
    parts = re.split(r"\s*,\s*(?:и\s+)?|\s+и\s+", text, flags=re.I)
    parking = parts[0].casefold() in ("подземная автостоянка", "автостоянка")
    if parking:
        parts = parts[1:]
    if len(parts) < 2:
        return None
    by_corpus = {}
    for clause in parts:
        pair = _CORPUS_FLOOR_PAIR.fullmatch(clause)
        if not pair:
            return None
        place, floor = "корпус " + pair[1], int(pair[2])
        if place in by_corpus:
            return None
        by_corpus[place] = [(floor, floor)]
    if set(by_corpus) | ({"автостоянка"} if parking else set()) != inherited:
        return None
    return {"known": True, "by_corpus": by_corpus}


def _floor_scope(names, inherited):
    """First explicit floor statement, by corpus; unread wording stays unknown.

    This guard does not change the broad kind/duration allocation rule. It
    prevents an exact printed-number match from overriding different floors
    explicitly named by the two documents.
    """
    for name in names:
        text = _text(name)
        words = list(re.finditer(_FLOOR_WORD, text, re.I))
        if not words:
            continue
        if len(words) > 1 and (paired := _paired_floors(text, inherited)):
            return paired
        after_noun = list(_FLOOR_SCOPE_AFTER_NOUN.finditer(text))
        noun_starts = {match.start(1) for match in after_noun}
        mentions = [(match[2], match.start(1), match.end(), match.start(2), False) for match in after_noun]
        mentions.extend((match[1], match.start(2), match.end(), match.start(1), True)
                        for match in _FLOOR_SCOPE.finditer(text) if match.start(2) not in noun_starts)
        intervals, unknown = {}, False
        for word in words:
            if not any(word_start == word.start() for _, word_start, _, _, _ in mentions):
                unknown = True
        for literal, _, end, number_start, before_noun in mentions:
            numbers = re.split(r"\s*(?:,|и)\s*", literal, flags=re.I)
            # «Корпуса 4, 12–16 этажа» starts with an object number.
            if before_noun and any(prefix.end() == number_start
                                   for prefix in _BUILDING_LIST.finditer(text, 0, number_start)):
                numbers = numbers[1:]
            corpus = _BUILDING_LIST.match(text, end)
            places = _corpus_list(text, corpus.end()) if corpus else inherited
            if not numbers or not places or any("-" in place for place in places):
                unknown = True
                continue
            if not corpus and len(places) != 1:
                unknown = True
                continue
            for number in numbers:
                plain = re.sub(r"\s*[-−–—]?\s*(?:ого|го|ый|ой|й)$", "", number, flags=re.I)
                parsed = _BUILDING_NUMBER.fullmatch(plain)
                if not parsed or any(len(n) > 6 for n in parsed.groups() if n is not None):
                    unknown = True
                    continue
                first, last = parsed.groups()
                begin, end = int(first), int(last or first)
                if end < begin:
                    unknown = True
                    continue
                for place in places:
                    intervals.setdefault(place, []).append((begin, end))
        normalized = {}
        for place, values in intervals.items():
            merged = []
            for begin, end in sorted(values):
                if merged and begin <= merged[-1][1] + 1:
                    merged[-1] = (merged[-1][0], max(end, merged[-1][1]))
                else:
                    merged.append((begin, end))
            normalized[place] = merged
        return {"known": bool(normalized) and not unknown, "by_corpus": normalized}
    return None


def _floor_scope_label(scope):
    return "; ".join(place + ": " + ", ".join(str(begin) if begin == end else f"{begin}–{end}"
                    for begin, end in ranges) for place, ranges in sorted(scope["by_corpus"].items()))


def _floor_scope_reason(position, schedule, code):
    if position is None and schedule is None:
        return ""
    if ((position is not None and not position["known"])
            or (schedule is not None and not schedule["known"])):
        return (f"Строка графика {code} совпадает по номеру и названию, но состав этажей не сопоставлен: "
                "в одном из документов запись этажей не прочитана полностью. Проверьте исходники.")
    if position is None or schedule is None:
        return ""
    if position["by_corpus"] != schedule["by_corpus"]:
        return (f"Строка графика {code} совпадает по номеру и названию, но состав этажей различается: "
                f"в графике «{_floor_scope_label(schedule)}», в расчёте «{_floor_scope_label(position)}». "
                "Проверьте объём работ и график этой редакции.")
    return ""


def _floor_scope_diagnostic(position, schedule):
    if (position is None) == (schedule is None):
        return ""
    explicit = position or schedule
    if not explicit["known"]:
        return ""
    source = "расчёте" if position is not None else "графике"
    return (f"Состав этажей указан только в {source}: {_floor_scope_label(explicit)}. "
            "Второй документ отдельный состав этажей не задаёт; соответствие этажей отдельно не подтверждено.")


def _first(read, *names):
    """The first non-empty sign, from the most specific name to the broadest."""
    for name in names:
        value = read(name)
        if value:
            return value
    return None


def _days(line):
    segments = dated_segments(line)
    if segments:
        return sum((finish-start).days+1 for start, finish in segments)
    try:
        start, finish = dt.date.fromisoformat(line["start"]), dt.date.fromisoformat(line["finish"])
    except (KeyError, TypeError, ValueError):
        return 0
    return max(0, (finish - start).days + 1)


def dated_segments(line):
    """Union of occupied source days, preserving real gaps between bars."""
    result = []
    for segment in line.get('segments') or []:
        try:
            begin, end = dt.date.fromisoformat(segment['start']), dt.date.fromisoformat(segment['finish'])
        except (KeyError, TypeError, ValueError):
            return []
        if end < begin:
            return []
        result.append((begin, end))
    merged = []
    for begin, end in sorted(result):
        if merged and begin <= merged[-1][1]+dt.timedelta(days=1):
            merged[-1] = (merged[-1][0], max(merged[-1][1], end))
        else:
            merged.append((begin, end))
    return merged


def duration_shares(lines):
    days = [_days(line) for line in lines]
    if not days or any(value <= 0 for value in days):
        raise ValueError("У строки графика нет корректного срока: проверьте даты начала и окончания.")
    return [value / sum(days) for value in days]


def position_key(position):
    """One position in every edition: its number, name and unit, not its place in a file."""
    identity = [_text(position.get("number")), _text(position.get("name")).casefold(),
                _text(position.get("unit")).casefold()]
    return hashlib.sha256(json.dumps(identity, ensure_ascii=False).encode("utf-8")).hexdigest()


def leaves(schedule):
    """Dated work lines of the schedule: headings sum their works and take no position."""
    lines = (schedule or {}).get("lines") or []
    parents = {line.get("parent") for line in lines}
    bad = unfit(schedule)
    return [line for line in lines if line["code"] not in parents and line["code"] not in bad]


def unfit(schedule):
    """Lines of the schedule no position can be linked to, by code, with the reason.

    The one rule behind `leaves`: the page, a stored choice and a refusal read it
    here, so «строки нет» is never said of a line that is there with a bad term
    or a repeated number.
    """
    lines = (schedule or {}).get("lines") or []
    parents = {line.get("parent") for line in lines}
    repeated = _repeated_codes(lines)
    ambiguous = _ambiguous_codes(lines)
    reasons = {}
    for line in lines:
        code = line["code"]
        if code in repeated:
            reasons[code] = (f"номер {code} повторяется в графике, и связь по нему неоднозначна: "
                             "нужен повторный разбор исходного PDF")
        elif code in ambiguous:
            reasons[code] = (f"строка {code} входит в раздел, номер которого повторяется в графике, "
                             "и связь по ней неоднозначна: нужен повторный разбор исходного PDF")
        elif code not in parents and _days(line) <= 0:
            reasons[code] = (f"у строки {code} нет корректного срока: "
                             "проверьте даты начала и окончания")
    return reasons


def summary(positions, schedule):
    """Lines no position is linked to and the count of every status."""
    used = {line["code"] for p in positions if p["status"] in ("confirmed", "proposed") for line in p["lines"]}
    unlinked = [{"code": s["line"]["code"], "name": s["line"]["name"]}
                for s in _line_signs((schedule or {}).get("lines") or []) if s["line"]["code"] not in used]
    counts = {status: sum(1 for p in positions if p["status"] == status)
              for status in ("confirmed", "proposed", "review", "extra")}
    return {"lines_without_positions": unlinked, "counts": counts}


def _codes(signs, shown=4):
    codes = [s["line"]["code"] for s in signs]
    rest = len(codes) - shown
    return ", ".join(codes[:shown]) + (f" и ещё {rest}" if rest > 0 else "")


def _words(name):
    return re.findall(r"[0-9a-zа-я]+", _text(name).casefold().replace("ё", "е"))


def _kit_note(position, line, *, show_dates=True):
    """Report a trailing component missing from an otherwise identical kit description."""
    if printed(line) != _text(position.get("number")).rstrip("."):
        return
    name = _text(position.get("name"))
    if not re.search(r"\bв составе\s*:", name, re.I):
        return
    schedule = _words(line["name"])
    for marker in re.finditer(r"\s+[-–—]\s+(?=[а-яёa-z])", name, re.I):
        if _words(name[:marker.start()]) == schedule:
            extra = name[marker.end():]
            label = extra
            if len(extra) > 60:
                label = (extra[:60].rsplit(" ", 1)[0] or extra[:60]).rstrip(" -–—,") + "…"
            period = ""
            if show_dates and not line.get("segments") and _days(line):
                begin, end = (dt.date.fromisoformat(line[k]) for k in ("start", "finish"))
                period = f" ({begin:%d.%m.%Y}–{end:%d.%m.%Y})"
            return (f"В РДС есть «{label}». В строке {line['code']} ГПР этот компонент "
                    f"не указан. Входит ли он в срок всего комплекта{period}?")


def _same_name(one, other, words=6):
    """The first words of the shorter name run on in the other: a schedule cuts long names short."""
    one, other = _words(one), _words(other)
    short, long = sorted((one, other), key=len)
    head = short[:words]
    return bool(head) and any(long[i:i + len(head)] == head for i in range(len(long) - len(head) + 1))


def _repeated_section_hint(position, same, numbered, where, side, own_floors):
    """Explain one section-backed choice. Repeated numbers still require owner review."""
    if len(same) != 1 or len(where) != 1:
        return None
    sign = same[0]
    line = sign["line"]
    section = _text(position.get("section"))
    if (not section or _text(line.get("section")) != section or buildings(section) != where
            or sign["buildings"] != where or (side and sign["part"] and side != sign["part"])
            or _floor_scope_reason(own_floors, sign["floor_scope"], line["code"])
            or not line.get("start") or not line.get("finish") or _days(line) <= 0):
        return None
    for other in numbered:
        if other["code"] == line["code"]:
            continue
        places = buildings(other.get("section") or "")
        if not places or places & where or buildings(other.get("name") or "") & where:
            return None
    page = line.get("page")
    location = f" на стр. {page}" if type(page) is int and page > 0 else ""
    return (f"Номер {printed(line)} повторяется. В РДС и ГПР совпадает раздел «{section}». "
            f"Проверьте строку «{line['code']}»{location} "
            f"перед подтверждением. Проверьте нумерацию с подрядчиком.")


def _numbered(position, signs, lines):
    """Leaf lines numbered and named like the position, else like the heading it is numbered under.

    Returns those lines and how many lines of the schedule carry that number; nothing when
    neither the position nor its heading is in the schedule by number and name.
    """
    group = position.get("group") or {}
    for number, name in ((position.get("number"), position.get("name")), (group.get("number"), group.get("name"))):
        number = _text(number).rstrip(".")
        found = [s for s in signs if number and printed(s["line"]) == number and _same_name(s["line"]["name"], name)]
        if found:
            return found, [line for line in lines if printed(line) == number]
    return [], []


def printed(line):
    """The number printed in the schedule: a repeated one gets its own code from the reader."""
    return line.get("printed") or line["code"]


def _places(where):
    return ", ".join(sorted(where))


def _repeated_codes(lines):
    return {code for code, count in Counter(line["code"] for line in lines).items() if count > 1}


def _ambiguous_codes(lines):
    """Legacy parses can reuse an identity; neither it nor its children are safe links.

    Do not renumber a saved parse without its PDF: existing owner choices use
    these identities, and a repeated heading's child cannot recover its parent.
    """
    repeated = _repeated_codes(lines)
    while True:
        children = {line["code"] for line in lines if line.get("parent") in repeated}
        if children <= repeated:
            return repeated
        repeated.update(children)


def _line_signs(lines):
    ambiguous = _ambiguous_codes(lines)
    by_code = {line["code"]: line for line in lines if line["code"] not in ambiguous}
    parents = {line["parent"] for line in lines if line.get("parent")}
    signs = []
    for line in lines:
        if line["code"] in parents or line["code"] in ambiguous:
            continue
        chain, code, seen = [], line["code"], set()
        while code in by_code and code not in seen:
            seen.add(code)
            chain.append(by_code[code]["name"])
            code = by_code[code].get("parent")
        # A schedule by buildings names the building in an unnumbered title over its lines.
        chain.append(line.get("section"))
        where = _first(buildings, *chain) or set()
        signs.append({"line": line, "kind": kind(line["name"])[0], "buildings": where,
                      "part": _first(part, *chain), "floors": floors(line["name"]),
                      "floor_scope": _floor_scope(chain, where),
                      # A heading named by the numbering but absent from the schedule (4.1 without 4).
                      "missing": code})
    return signs


def _section_targets(lines, signs):
    """Exact numbered headings only. A dated section may have a separate insulation bar."""
    targets = {}
    leaves = {id(sign["line"]) for sign in signs}
    names = Counter(_text(line["name"]) for line in lines)
    for line in lines:
        name = _text(line["name"])
        if (not re.match(r"^Раздел \d+\. \S", name) or names[name] != 1
                or id(line) not in leaves or line.get("parent") or printed(line) != line["code"]
                or line.get("section") or line.get("relative_anchor_kind") == "paid_advance"):
            continue
        children = [child for child in lines if child["code"].startswith(line["code"] + ".")]
        if children and (len(children) != 1 or id(children[0]) not in leaves
                         or _text(children[0]["name"]).casefold().rstrip(".") != "теплоизоляционные работы"
                         or children[0].get("section") or children[0].get("parent")
                         or children[0].get("relative_anchor_kind") == "paid_advance"):
            continue
        targets[name] = (line, children[0] if children else None)
    return targets


def _water_scope_review(position, schedule):
    """Offer the matching T3 operation for comparison only, never allocate T4."""
    group = position.get('group') or {}
    code = group.get('number') or ''
    name = group.get('name') or ''
    if (schedule.get('unfit') or not re.fullmatch(r'\d+\.\d+', code)
            or not re.fullmatch(re.escape(code) + r'\.\d+', position.get('number') or '')
            or not re.fullmatch(r'(?:Оборудование|Трубопроводная арматура|(?:Изоляция|Крепление|Фитинги) трубопроводов|Трубопровод) Т3 и Т4', name)):
        return []
    parent = code.split('.')[0]
    section = (position.get('section') or '').rstrip(' -')
    if not re.fullmatch(r'Раздел ' + parent + r'\. Монтаж системы внутреннего водоснабжения\. (?:Подземная часть|Корпус \d+)', section):
        return []
    title = name.removesuffix(' и Т4') + ' (Поставка и монтаж)'
    lines = schedule.get('lines') or []
    candidates = [line for line in lines if line.get('parent') == parent and line.get('name') == title]
    if len(candidates) != 1:
        return []
    line = candidates[0]
    try:
        begin, end = (dt.date.fromisoformat(line[k]) for k in ('start', 'finish'))
    except (ValueError, KeyError, TypeError):
        return []
    if (end < begin or (line.get('segments') and dated_segments(line) != [(begin, end)])
            or line.get('code') != code or line.get('printed', code) != code
            or sum(x.get('code') == code for x in lines) != 1
            or line.get('section') and line['section'].rstrip(' -') != section
            or any(x.get('parent') == parent and re.search(r'[ТT]\s*-?\s*4\b', x.get('name') or '') for x in lines)
            or _days(line) <= 0
            or line.get('bar') != {'start': line['start'], 'finish': line['finish']}
            or line.get('corrected') or len(line.get('segments') or []) > 1):
        return []
    return [dict(code=code, share=None, status='scope_review', name=title,
                 start=line['start'], finish=line['finish'], partial_system='Т3',
                 date_precision=line.get('date_precision'))]


def _relative_section_note(schedule, target):
    """Describe the printed bar only. Its origin may differ from the start of works."""
    parts = target.get("relative_segments") or []
    if (schedule.get("calendar_basis") != "relative" or schedule.get("relative_unit") != "day"
            or target.get("relative_anchor_kind") != "signed_site_handover"
            or target.get("start") or target.get("finish") or len(parts) != 1):
        return ""
    start, end = parts[0].get("start_day"), parts[0].get("finish_day")
    if type(start) is not int or type(end) is not int or not 1 <= start <= end:
        return ""
    note = f" Дни {start}–{end} по шкале ГПР. Это период этапа, срок позиции требует сверки."
    if schedule.get("relative_origin_required"):
        note += " Для начала СМР указан акт передачи площадки. Начало общей шкалы не подтверждено."
    return note


def _floor_range_matches(scope, where, found):
    """Require one unambiguous work per requested floor, without expanding arbitrary ranges."""
    if not scope['known'] or set(scope['by_corpus']) != where:
        return []
    intervals = scope['by_corpus'][next(iter(where))]
    count = sum(end - begin + 1 for begin, end in intervals)
    if not count or count > len(found):
        return []
    by_floor = {}
    for sign in found:
        target = sign['floor_scope']
        if not target or not target['known'] or set(target['by_corpus']) != where:
            return []
        spans = target['by_corpus'][next(iter(where))]
        if not any(a <= end and b >= begin for a, b in spans for begin, end in intervals):
            continue
        n = spans[0][0]
        if spans != [(n, n)] or n in by_floor or sign['missing']:
            return []
        by_floor[n] = sign
    return [by_floor[n] for n in sorted(by_floor)] if len(by_floor) == count else []


def _missing_heading_floors(item, signs, key, where):
    """Review only. A missing parent cannot establish above-ground dates."""
    if (item["part"] != "above" or key not in {"vertical", "slab"} or len(where) != 1
            or not next(iter(where)).startswith("корпус ")):
        return
    scope = _floor_scope([item["name"]], where)
    if not scope or not scope["known"] or set(scope["by_corpus"]) != where:
        return
    intervals = scope["by_corpus"][next(iter(where))]
    if len(intervals) != 1:
        return
    first, last = intervals[0]
    if first < 1 or last - first >= len(signs):
        return
    matched = {}
    for sign in signs:
        if sign["kind"] != key or sign["buildings"] != where or sign["part"] == "below":
            continue
        line = sign["line"]
        own = _floor_scope([line["name"]], where)
        if not own or not own["known"] or set(own["by_corpus"]) != where:
            return
        ranges = own["by_corpus"][next(iter(where))]
        if all(end < first or start > last for start, end in ranges):
            continue
        n = ranges[0][0]
        if (ranges != [(n, n)] or n in matched or sign["part"] or not sign["missing"]
                or _days(line) <= 0):
            return
        matched[n] = sign
    if len(matched) != last - first + 1:
        return
    ordered = [matched[n] for n in sorted(matched)]
    lines = [sign["line"] for sign in ordered]
    item["reason"] = (f"Проверьте, относятся ли строки ГПР {_codes(ordered)} "
                      f"к надземной части ({next(iter(where))}). В графике отсутствует заголовок раздела.")
    if first == last:
        item["suggested"] = [lines[0]["code"]]
    else:
        item["source_candidates"] = [{k: line[k] for k in ("code", "name", "start", "finish")} for line in lines]
        item["reason"] += f" Уточните распределение объёма по этажам {first}–{last}."


def _glazing_review(position, estimate, index, signs, lines):
    """Match a renumbered specification for review only, never by mark alone."""
    group = position.get("group") or {}
    code = _text(group.get("number"))
    section = _text(position.get("section"))
    if (not re.fullmatch(r"\d+(?:\.\d+){1,2}", code)
            or not re.fullmatch(re.escape(code) + r"\.\d+", _text(position.get("number")))
            or not re.fullmatch(r"Корпус \d+ этаж \d+(?:-\d+)?", section, re.I)):
        return None
    title = _text(group.get("name"))
    system = re.match(r"\((В-\d+)\) Витражная система ", title)
    door = re.match(r"Дверной блок \(витражной системы (В-\d+)\) ", title)
    if not (system or door):
        return None
    prefix = (system or door)[1] + (" (блок). " if door else ". ")
    if not _text(position.get("name")).startswith(prefix):
        return None

    def specification(value):
        return re.sub(r" - (?=\d)", " -", _text(value))

    matches = [s["line"] for s in signs if _text(s["line"].get("section")) == section
               and specification(s["line"]["name"]) == specification(title)]
    if len(matches) != 1:
        return None
    line = matches[0]
    parent = code.split(".")[0]
    if (not line.get("parent") or line["parent"] == parent or _days(line) <= 0
            or sum(printed(row) == printed(line) for row in lines) != 1):
        return None
    headings = [_text(row.get("name")) for row in estimate.get("structure") or []
                if row.get("number") == parent and type(row.get("before_position")) is int
                and 0 <= row["before_position"] <= index]
    parents = [_text(row["name"]) for row in lines if row["code"] == line["parent"]]
    if len(headings) == 1 and headings == parents and headings[0].startswith("Монтаж светопрозрачных конструкций"):
        return line
    return None


def _daily_work_matches(position, line, where):
    """Only a review suggestion. Preserve every mark and joint of a trial pile."""
    name = _text(position.get('name')).casefold()
    printed = _text(line['name']).casefold()
    unit = _text(position.get('unit')).lower().rstrip('.')
    given = _text(line.get('unit')).lower().rstrip('.')
    if not name or not unit or not given:
        return False
    if name == printed:
        return unit == given or (name.startswith('мобилизация комплекса ')
                                 and {unit, given} == {'комплекс', 'компл'})
    if name.startswith('вдавливание свай '):
        # A composite pile mark identifies the installation, never a separate
        # drilling or supply line. Only suggest a balanced daily operation.
        mark = re.match(r'вдавливание свай с\d+\.\d+-св\.\d+ гост \d+-\d{4}', name)
        if unit != 'шт' or given != unit or len(where) != 1 or not mark:
            return False
        tail = 'доставку, выгрузку и подачу свай в зону работы сву'
        return bool(re.fullmatch(
            r', включая э/э, ' + tail + r' ?\( без документов \(протоколов\) о контроле качества сварных соединений\)',
            name[mark.end():]) and re.fullmatch(
            re.escape(mark.group()) + r',? в т\.ч лидерное бурение скважин ø\d+мм, '
            r'без уборки и вывоза выбуренного грунта, включая э/э, '
            r'додавливание голов свай ниже существующей отметки грунта, ' + tail, printed))
    if (unit != 'шт' or given != unit or len(where) != 1
            or not re.match(r'погружение (?:удлиненных )?пробных свай ', name)):
        return False
    # The daily operation can explicitly include preparation, priced separately
    # in the estimate. Never drop a second pile mark or a qualification.
    base, separator, extra = printed.partition(', в т.ч ')
    suffix = ' с существующей отметки грунта'
    drilling = (r'лидерное бурение скважин ø\d+ ?мм'
                r'(?:, разбуривание устья лидерной скважины ø\d+ ?мм на глубину балл?астного слоя грунта, '
                r'без уборки и вывоза выбуренного грунта)?')
    return bool(separator and re.fullmatch(drilling, extra)
                and name.endswith(suffix)
                and base.replace(',' + suffix, suffix) == name.replace(',' + suffix, suffix))


def propose(estimate, schedule, *, agreement=False):
    """Links of every position of `estimate` to leaf lines of `schedule`."""
    lines = [line for line in (schedule or {}).get("lines") or []]
    daily = [line for line in lines if 'daily_plan' in line]
    signs = _line_signs(lines)
    sections = {} if agreement else _section_targets(lines, signs)
    ambiguous = _ambiguous_codes(lines)
    repeated = _repeated_codes(lines)
    inner = ambiguous - repeated
    ambiguous_reason = ("В сохранённом разборе графика повторяются коды строк: "
                        + ", ".join(sorted(repeated))
                        + (" (с ними неоднозначны и строки их разделов: " + ", ".join(sorted(inner)) + ")"
                           if inner else "")
                        + ". Связь по этим кодам неоднозначна: нужен повторный разбор исходного PDF. "
                        "Прежние связи с такими строками не применяются.") if ambiguous else ""
    positions = []
    for index, position in enumerate(estimate.get("positions") or []):
        group = (position.get("group") or {}).get("name")
        names = (position.get("name"), group, position.get("section"))
        key, label = kind(position.get("name"))
        # "Стеновой" describes the damper mounting, not a structural wall.
        if re.match(r"^клапан противопожарный\b", _text(position.get("name")).lower()):
            key, label = None, None
        elif key is None:
            key, label = kind(group)
        where = _first(buildings, *names) or set()
        side = _first(part, *names)
        floor = floors(position.get("name"))
        item = {"index": index, "key": position_key(position), "number": position.get("number"),
                "name": position.get("name"), "unit": position.get("unit"), "section": position.get("section"),
                "amount": (position.get("amount") or {}).get("total"), "quantity": position.get("quantity"),
                "work_amount": (position.get("amount") or {}).get("work"),
                "material_amount": (position.get("amount") or {}).get("material"),
                "kind": label, "buildings": sorted(where), "part": side, "lines": [], "status": "review",
                "reason": "", "assumption": "", "suggested": [], "fix": None}
        positions.append(item)
        if not lines:
            item["reason"] = NO_SCHEDULE_REASON
            continue
        numbers = {_text(position.get("number")).rstrip("."),
                   _text((position.get("group") or {}).get("number")).rstrip(".")}
        if any(line["code"] in ambiguous and printed(line) in numbers for line in lines):
            item["reason"] = ambiguous_reason
            continue
        if daily:
            # There are no printed position numbers. A broad work kind can
            # combine delivery, drilling and installation into one period.
            matches = [line for line in daily if line.get('start') and line.get('finish')
                       and not ambiguous and _daily_work_matches(position, line, where)
                       and isinstance(line['daily_plan'], dict) and line['daily_plan']
                       and all(type(q) in (int, float) and q >= 0 for q in line['daily_plan'].values())
                       and (line.get('quantity') or 0) > 0
                       and abs(sum(line['daily_plan'].values()) - line['quantity']) < 1e-8
                       and line.get('quantity') == position.get('quantity')
                       and (_first(buildings, line['name'], line.get('section')) or set()) == where]
            if len(matches) == 1:
                item['suggested'] = [matches[0]['code']]
                item['reason'] = ('Проверьте марку и корпус. Дневная операция включает также бурение.'
                                  if ' в т.ч лидерное бурение' in matches[0]['name'].lower() else
                                  'Совпадают название, единица и объём. Проверьте связь с ненумерованной строкой ГПР.')
            else:
                item['reason'] = 'В дневном ГПР нет однозначной связи с позицией. Сверьте работу и её объём.'
            continue
        partial = _water_scope_review(position, schedule or {})
        if partial:
            op = partial[0]
            period = '–'.join(dt.date.fromisoformat(op[k]).strftime('%d.%m.%Y') for k in ('start', 'finish'))
            basis = ("по отметкам диаграммы" if op['date_precision'] == 'chart_marks' else "по графику")
            item['reason'] = (f"РДС объединяет Т3 и Т4. В строке ГПР {op['code']} указана только Т3. "
                              f"Период {basis} — {period}. Действует ли он для Т4? "
                              "Если нет, укажите отдельный срок Т4.")
            item['source_candidates'] = partial
            continue
        same, numbered = _numbered(position, signs, lines)
        if not same and not ambiguous:
            group_no = _text((position.get("group") or {}).get("number")).rstrip(".")
            if group_no and _text(position.get("number")).startswith(group_no + "."):
                at_number = [line for line in lines if printed(line) == group_no]
                if (_text(group).casefold() == "сопутствующие работы" and len(at_number) == 1
                        and not _same_name(at_number[0]["name"], group)):
                    item["reason"] = (f"В РДС {group_no} — сопутствующие работы. В ГПР {group_no} — "
                                      f"«{at_number[0]['name']}». Укажите отдельную строку ГПР или согласованный срок.")
                    continue
                if not at_number and re.search(r"помещени[ея]\s*№\s*\d", _text(group), re.I):
                    exact = [s for s in signs if _text(s['line']['name']).casefold() == _text(group).casefold()]
                    if len(exact) == 1:
                        candidate = exact[0]['line']
                        if (candidate.get('start') and candidate.get('finish') and _days(candidate) > 0
                                and not (side and exact[0]['part'] and side != exact[0]['part'])
                                and not _floor_scope_reason(_floor_scope(names, where), exact[0]['floor_scope'], candidate['code'])
                                and printed(candidate).rpartition('.')[0] == group_no.rpartition('.')[0]
                                and not (where and exact[0]['buildings'] and where != exact[0]['buildings'])):
                            item['suggested'] = [candidate['code']]
                            item['reason'] = (f"Название и помещения совпадают, номера различаются. "
                                              f"Сверьте раздел РДС {group_no} со строкой ГПР {printed(candidate)}.")
                            continue
        if same:
            line = same[0]["line"]
            there = same[0]["buildings"]
            own_floors = _floor_scope(names, where)
            diagnostic = _floor_scope_diagnostic(own_floors, same[0]["floor_scope"])
            if diagnostic:
                item["scope_diagnostic"] = diagnostic
            kit = None
            if len(numbered) == 1:
                conflict = ((where and there and where != there)
                            or (side and same[0]["part"] and side != same[0]["part"])
                            or _floor_scope_reason(own_floors, same[0]["floor_scope"], line["code"]))
                kit = _kit_note(position, line, show_dates=not conflict)
            if kit:
                item["reason"] = kit
                item["kit_review"] = True
                item["source_candidates"] = [{k: line.get(k) for k in ("code", "name", "start", "finish")}]
                continue
            copies = len(numbered)
            if copies > 1:
                # Owner's decision А: the owner picks the line; the line named alike is only ticked in advance.
                lines_word = "строки" if copies % 10 in (2, 3, 4) and copies % 100 not in (12, 13, 14) else "строк"
                alike = [s["line"]["code"] for s in same]
                item["suggested"] = alike
                hint = _repeated_section_hint(position, same, numbered, where, side, own_floors)
                if hint:
                    item["reason"] = hint
                    continue
                item["reason"] = (f"В графике {copies} {lines_word} с номером {printed(line)}: "
                                  + "; ".join(f"«{x['code']}» {_text(x['name'])[:60]}" for x in numbered)
                                  + ". По номеру связь не определить: выберите строку вручную"
                                  + (f" — по названию подходит «{alike[0]}»" if len(alike) == 1 else "")
                                  + ". Подрядчика попросите исправить нумерацию графика.")
            elif where and there and where != there:
                item["reason"] = (f"Строка графика {line['code']} совпадает с позицией по номеру и названию, но в "
                                  f"графике она относится к объекту «{_places(there)}», а в расчёте позиция стоит "
                                  f"в разделе объекта «{_places(where)}».")
                # Which object is right is the owner's answer: one button takes the schedule's object.
                if _days(line) > 0:
                    item["fix"] = {"lines": [line["code"]], "object": _places(there), "estimate": _places(where)}
            elif side and same[0]["part"] and side != same[0]["part"]:
                item["reason"] = (f"Строка графика {line['code']} совпадает с позицией по номеру и названию, но в "
                                  f"графике она относится к {_SIDE[same[0]['part']]} части, а в расчёте позиция стоит "
                                  f"в {_SIDE[side]} части.")
            elif floor_reason := _floor_scope_reason(own_floors, same[0]["floor_scope"], line["code"]):
                item["reason"] = floor_reason
            elif not (line.get("start") and line.get("finish")):
                item["reason"] = f"У строки графика {line['code']} нет дат начала и окончания."
            elif _days(line) <= 0:
                item["reason"] = (f"У строки графика {line['code']} нет корректного срока: "
                                  "проверьте даты начала и окончания.")
            else:
                item.update(status="proposed", lines=linked([line]))
            continue
        if not ambiguous and (candidate := _glazing_review(position, estimate, index, signs, lines)):
            item["kind"] = None  # Joint insulation is not a waterproofing work package.
            item["suggested"] = [candidate["code"]]
            item["reason"] = (f"Совпали описание конструкции, корпус и этажи. Номера различаются "
                              f"(РДС {position['group']['number']}, ГПР {printed(candidate)}). "
                              "Проверьте объём и сроки новой редакции.")
            continue
        if key == "insulation" and any(
                re.search(r"\b(?:витраж|оконн(?:ая система|ый блок))", _text(name), re.I) for name in names[:2]):
            item["kind"] = None
            item["reason"] = ("Для изоляции окна или витража не найдена соответствующая строка остекления. "
                              "Проверьте график и выберите строку вручную.")
            continue
        section = sections.get(_text(position.get("section")))
        if section and not where and not side and not floor and not ambiguous and not floors(group or ""):
            target, insulation = section
            description = " ".join(_text(x) for x in names[:2]).casefold()
            if insulation and re.search(r"изол|термочех", description):
                if (not re.search(r"\b(?:теплоизоляц|термочех|(?:монтаж|устройство) изоляции)", description)
                        or re.search(r"гидроизол|звукоизол|электроизол|огнезащит", description)):
                    item["reason"] = "Уточните вид изоляции и срок отдельного этапа."
                    continue
                target = insulation
            if not target.get("start") or not target.get("finish") or _days(target) <= 0:
                item["source_candidates"] = [{k: target.get(k) for k in ("code", "name", "start", "finish")}]
                item["reason"] = (f"Раздел РДС совпал с этапом ГПР № {target['code']} «{target['name']}». "
                                  "У этапа нет подтверждённых календарных дат." + _relative_section_note(schedule, target))
                continue
            item.update(status="proposed", lines=linked([target]), kind=target["name"],
                        section_match=True,
                        assumption="План по этапу ГПР «" + target["name"] + "». Отдельный срок позиции не указан.")
            continue
        if key is None:
            item["reason"] = UNKNOWN_WORK
            continue
        if not where and key not in _SITE_WIDE:
            item["reason"] = "Корпус или автостоянка в позиции не названы."
            continue
        if len(where) > 1:
            item["reason"] = ("Позиция относится к нескольким объектам (" + ", ".join(sorted(where))
                              + "): как разделить её между ними, расчёт не говорит.")
            continue
        scope = _floor_scope([item["name"]], where) if side == "above" and key in ("vertical", "slab") and where else None
        if scope and (not scope["known"] or not floor or any(
                len(spans) > 1 or spans[0][0] != spans[0][1] for spans in scope["by_corpus"].values())):
            floor = set()  # A numeric list must not collapse to its last floor.
            item["floor_range"] = True
        alike = [s for s in signs if s["kind"] == key and s["buildings"] == where
                 and (not floor or s["floors"] & floor)]
        found = [s for s in alike if s["part"] == side] if side else alike
        unsure = [s for s in alike if s["part"] is None] if side else []
        place = next(iter(where), "вся площадка")
        if side and not found and unsure:
            headings = sorted({s["missing"] for s in unsure if s["missing"]})
            item["reason"] = (("Строки графика {} подходят" if len(unsure) > 1 else "Строка графика {} подходит")
                              .format(_codes(unsure)) + " по объекту "
                              f"«{place}» и виду работ, но в графике не сказано, подземная это часть или надземная"
                              + (f": строки пронумерованы под разделом {', '.join(headings)}, а самого раздела в графике нет" if headings
                                 else "") + ".")
            if not ambiguous:
                _missing_heading_floors(item, signs, key, where)
            continue
        if item.get("floor_range"):
            found = _floor_range_matches(scope, where, found) if not ambiguous and not unsure else []
            if not found:
                item["reason"] = "Не удалось однозначно сопоставить каждый этаж РДС со строкой ГПР. Проверьте этажи и вид работ."
                continue
        if not side and len({s["part"] for s in found}) > 1:
            item["reason"] = (f"Позиция не говорит, подземная это часть или надземная, а строки «{label}» "
                              f"для объекта «{place}» есть в графике в обеих частях.")
            continue
        if not found:
            if ambiguous:
                item["reason"] = ambiguous_reason
            elif agreement:
                item.update(status="extra", reason="Дополнительный объём без срока: в графике нет строки "
                                                   "для этой работы, в накопленный план позиция не входит.")
            else:
                item["reason"] = (f"В графике нет строки «{label}» для объекта «{place}»"
                                  + (f" в {_SIDE[side]} части" if side else "") + ".")
            continue
        if any(_days(s["line"]) <= 0 for s in found):
            item["reason"] = (f"У строк графика {_codes(found)} нет корректного срока: "
                              "проверьте даты начала и окончания.")
            continue
        item["status"] = "proposed"
        item["lines"] = linked([s["line"] for s in found])
        if len(found) > 1:
            item["assumption"] = SHARE_ASSUMPTION
    for item in positions:
        if item['status'] != 'review' or item['lines'] or item['suggested'] or item.get('source_candidates'):
            continue
        numbered = [sign['line'] for sign in signs if printed(sign['line']) == _text(item.get('number')).rstrip('.')]
        if len(numbered) == 1 and not _same_name(numbered[0]['name'], item['name']):
            candidate = numbered[0]
            item['source_candidates'] = [{key:candidate.get(key) for key in ('code','name','start','finish')}]
            item['reason'] = (f"В ГПР есть строка с тем же полным номером {printed(candidate)}, но описание отличается: "
                f"РДС «{item['name']}»; ГПР «{candidate['name']}». "
                "Связь и объём работ требуют проверки; совпадение номера не подменяет сопоставление. "
                + item['reason'])
    return {"positions": positions, **summary(positions, schedule)}


def linked(lines, shares=None):
    shares = duration_shares(lines) if shares is None else shares
    return [{"code": line["code"], "name": line["name"], "start": line["start"], "finish": line["finish"],
             "share": share} for line, share in zip(lines, shares)]
