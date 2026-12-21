"""Contract documents read from PDF: «Расчёт договорной стоимости» and the ГПР.

One reader serves the contract and its supplementary agreements (ДС). A table
is read by its ruled grid: rows lie between horizontal rules, columns between
vertical rules. An unrecognised grid, header or row is a warning or an error
with its page, never an empty success. A scan without a text layer gives only
its recognised header, held until the user confirms it (`developaid_contract_scan`). The reader returns positions and schedule lines with the page where each
was seen; it builds neither a plan nor a fact.

Schedule dates come from the start and finish cells. A bar of the chart gives
dates to a line whose cells are empty. A line whose cells disagree with its bar
by more than a day, or end before they start, takes the bar's dates; a group
line whose dates differ from the span of its works takes that span. Each such
correction keeps the original cells and is listed in `corrections` with its
reason — never silently (owner's decision: correct by the bar, show in red).
A number printed on several schedule lines gives the later lines their own code
(«14.1, повтор»); the printed number is kept and the lines are listed in `repeats`.

Estimate checks compare quantity × price, material + work, and every section
and grand total with the document's own totals; a total that cannot be checked
(unread sum, a subsection, no section) carries its reason, and so does an
estimate without a grand total. A printed figure or date the reader cannot take
is named with its printed text, never dropped. A repeated position number is
reported, not merged: such positions need their name and unit to be told apart.
An act of acceptance КС-2 brings no table of the plan: its header gives the
act's number, date, reporting period and the contract, read by position under
the printed labels of the unified form, and its last page the total by act.
The agreement the act names is a reference, not an edition of the contract.
Design and the next steps: docs/contract_schedule_control.md.
"""
from __future__ import annotations

import bisect
import math
import datetime as dt
import re
import hashlib
from math import ceil, floor, fsum
import developaid_contract_estimate_discovery as estimate_discovery

# Raise when reading changes: stored documents are then read again from their PDF.
READER_VERSION = 18
# Schedule geometry has its own cache epoch; it cannot change the approved
# contract/price/terms reader or its historical provenance witness.
GPR_READER_VERSION = 3
MISSING_SCHEDULE = 'График производства работ упомянут, но его таблица не найдена.'
RELATIVE_GPR_READER_VERSION = 2
ESTIMATE_READER_VERSION = 3
ESTIMATE_LAYOUT_READER_VERSION = estimate_discovery.READER_VERSION
MONTHS = {'январь': 1, 'февраль': 2, 'март': 3, 'апрель': 4, 'май': 5, 'июнь': 6, 'июль': 7,
          'август': 8, 'сентябрь': 9, 'октябрь': 10, 'ноябрь': 11, 'декабрь': 12}
_CODE = re.compile(r'^\d+(?:\.\d+)*\.?$')
_DATE = re.compile(r'(\d\d)\.(\d\d)\.(\d{4})')
_GENITIVE = {'января': 1, 'февраля': 2, 'марта': 3, 'апреля': 4, 'мая': 5, 'июня': 6, 'июля': 7,
             'августа': 8, 'сентября': 9, 'октября': 10, 'ноября': 11, 'декабря': 12}
# A date in figures (16.03.2026) or in words («16» марта 2026 г.).
_WHEN = (r'(?:\d\d\.\d\d\.\d{4}|[«"“]?\d{1,2}[»"”]?\s+(?:' + '|'.join(_GENITIVE) + r')\s+\d{4})')
_CONTRACT_HEADER = r'Договор\w*\s+(?:генерального\s+)?подряда\s+№'
# An undated running header must not borrow a later annex's dated reference.
# Keep searching for a complete reference instead of joining two headings.
_CONTRACT = re.compile(_CONTRACT_HEADER + r'\s*((?:(?!' + _CONTRACT_HEADER +
                       r').)+?)\s+(?:от\s+(' + _WHEN + r')|на\s+выполнение)', re.I)
_AGREEMENT = re.compile(r'Дополнительн\w+\s+соглашени\w+\s+№\s*(\d+)(?:\s+от\s+(' + _WHEN + r'))?', re.I)
# The date line under the title («г. Москва «16» марта 2026 г.») follows it closely.
_DATELINE = 400
_ANNEX = re.compile(r'Приложение\s*№\s*(\d+(?:\.\d+)*)')
_ESTIMATE_TITLE = re.compile(r'Расч[её]т\s+договорной\s+стоимости', re.I)
_SCHEDULE_TITLE = re.compile(r'График\s+производства', re.I)
_SCOPES = (('на выполненные и принятые работы', 'accepted'), ('на завершение работ', 'remaining'))
_ESTIMATE_COLUMNS = 10
_ESTIMATE_LAYOUT_LIMITS = {'segments': 4096, 'topology_work': 250000, 'regions': 64,
                           'words': 20000, 'region_word_work': 250000,
                           'rows': 1024, 'columns': 128, 'cells': 65536, 'row_word_work': 250000}
_TOTALS = ('итого', 'всего', 'по разделу')
# Columns 5…9 of the estimate, named in the warning when the cell is printed but is no number.
# A ГПР with money (a cost column, sums printed by months) gives the plan its dates only.
_MONEY_HEAD = re.compile(r'руб|стоимост|сумм', re.I)
# A sum, not a day, a week «2-14», a date or a year: thousands by spaces, four figures and more, or kopecks.
_MONEY = re.compile(r'(?<![\d.,-])(?:\d{1,3}(?:[ \u00a0]\d{3})+|(?!(?:19|20)\d\d(?![\d,]))\d{4,})(?:,\d{1,2})?(?![\d.,-])|(?<![\d.])\d+,\d{2}(?!\d)')
_UNREAD = ('цена материала', 'цена работы', 'цена', 'стоимость материала', 'стоимость работы')
# Electronic-signature stamps of the document operator are printed over the table.
_STAMP = re.compile(r'ДОКУМЕНТ\s+ПОДПИСАН|ОТПРАВЛЕНО|УТВЕРЖДЕНО|Оператор\s+ЭДО|Сертификат|Идентификатор:')
_STAMP_MARGIN = 10.0
_TOLERANCE = 1.0
# The form's title in capitals and its header labels: a contract only mentions such acts in its text.
_ACT_FORM = (re.compile(r'АКТ\s+О\s+ПРИ[ЕЁ]МКЕ\s+ВЫПОЛНЕННЫХ\s+РАБОТ'), re.compile(r'Отч[её]тный\s+период', re.I),
             re.compile(r'Дата\s+составления', re.I))
# The values of the form's header stand on the first line under their labels, each in its label's column;
# a label printed in two lines («№» over «документа») leaves a wider gap.
_ACT_ROW = 14.0
_ACT_BELOW = 30.0
_ACT_COLUMN = 25.0


class ContractHeaderAmbiguity(ValueError):
    """Skipped running headings disagree with the source's dated reference."""


class EstimateLayoutLimit(ValueError):
    """Refuse the current read before returning partial RDS/cache data."""
    def __init__(self, kind, observed, limit):
        self.kind, self.observed, self.limit = kind, observed, limit
        super().__init__('Таблица РДС превышает предел безопасного разбора '
                         f'({kind}: {observed}, предел {limit}). Разбор документа не выполнен.')


def _estimate_layout_bound(kind, observed):
    limit = _ESTIMATE_LAYOUT_LIMITS[kind]
    if observed > limit:
        raise EstimateLayoutLimit(kind, observed, limit)


def _space(text):
    return re.sub(r'\s+', ' ', str(text or '').replace('\xa0', ' ')).strip()


def _date(text):
    text = _space(text)
    match = _DATE.fullmatch(text)
    words = re.fullmatch(r'[«"“]?(\d{1,2})[»"”]?\s+(\w+)\s+(\d{4})', text)
    if words and words[2].lower() in _GENITIVE:
        day, month, year = int(words[1]), _GENITIVE[words[2].lower()], int(words[3])
    elif match:
        day, month, year = int(match[1]), int(match[2]), int(match[3])
    else:
        return None
    try:
        return dt.date(year, month, day).isoformat()
    except ValueError:
        return None


def _shown(iso):
    """An ISO date as people read it in the document: 07.05.2025."""
    return '.'.join(reversed(iso.split('-'))) if iso else '—'


def _amount(text):
    text = re.sub(r'(?:₽|руб\.?)$', '', _space(text).replace(' ', '').replace(',', '.'))
    if not re.fullmatch(r'-?\d+(?:\.\d+)?', text):
        return None
    return float(text)


def _figure(value):
    """A sum as the document prints it: 58 150,00."""
    return f'{value:,.2f}'.replace(',', ' ').replace('.', ',')


def _times(count):
    return f'{count} раза' if count % 10 in (2, 3, 4) and count % 100 not in (12, 13, 14) else f'{count} раз'


def _contract_number(text):
    return re.sub(r'\s*[–—-]\s*', '-', _space(text)).strip(' ,.;')


def _dated(text, start):
    """The first date of the date line after `start`: a title without «от» is dated under it."""
    match = re.search(_WHEN, text[start:start+_DATELINE])
    return _date(match[0]) if match else None


def _check_skipped_contract_headers(text, contract):
    """Only an undated header skipped by the boundary may repeat this reference."""
    previous = list(re.finditer(_CONTRACT_HEADER, text[:contract.start()], re.I))
    if not previous:
        return
    from developaid_monitor_contracts import _contract_number as identity_number
    for index, header in enumerate(previous):
        if _CONTRACT.match(text, header.start()):
            continue  # A complete earlier reference was not skipped by this fix.
        end = previous[index+1].start() if index+1 < len(previous) else contract.start()
        fragment = text[header.end():end]
        number = re.split(r'\bПриложение\s*№|\b(?:Генподрядчик|Подрядчик)\s*[:_]',
                          fragment, maxsplit=1, flags=re.I)[0]
        number = re.sub(r'\s+к\s*$', '', number, flags=re.I).strip()
        if number and identity_number(_contract_number(number), reference=True) != \
                identity_number(_contract_number(contract[1]), reference=True):
            raise ContractHeaderAmbiguity('Реквизиты договора в заголовках документа неоднозначны: номера различаются. '
                                          'Проверьте исходный PDF и загрузите документ одного договора.')


def identity(text):
    """Contract and agreement named on the first page; absent parts stay None.

    «Договор подряда № … на выполнение работ …» and «Дополнительное соглашение
    № 1 к Договору …» carry their own date in the date line below the title,
    after the contract they name."""
    text = _space(text)
    agreement = _AGREEMENT.search(text)
    after = agreement.end() if agreement else 0
    contract = _CONTRACT.search(text, after) or _CONTRACT.search(text)
    if contract:
        _check_skipped_contract_headers(text, contract)
    contract_date = _date(contract[2]) if contract and contract[2] else contract and _dated(text, contract.end())
    if not contract and not agreement:
        # A running header alone is not enough to identify a supply contract.
        lift = r'на поставку и монтаж лифтового оборудования № (\S+)'
        title = re.match(r'Договор № (\S+) от ('+_WHEN+r').{0,250}?Договор '+lift+
                         r' г\. Москва ('+_WHEN+r')', text, re.I)
        annexes = list(re.finditer(r'Приложение № \d+(?:\.\d+)?\.? к Договору '+lift+
                                   r' от ('+_WHEN+r')', text, re.I))
        refs = [(m[1], _date(m[2])) for m in annexes]
        if title:
            refs.extend([(title[1], _date(title[2])), (title[3], _date(title[4]))])
        if refs and all(day for _, day in refs):
            if len(set(refs)) != 1:
                raise ContractHeaderAmbiguity('Реквизиты поставки и монтажа в заголовках различаются.')
            return {'contract': {'number': _contract_number(refs[0][0]), 'date': refs[0][1]}, 'agreement': None}
    agreement_date = None
    if agreement:
        own = agreement[2] and _date(agreement[2])
        # A short title may repeat the base date before the amendment dateline.
        # Do not search past it for a longer reference in the body.
        title = text[after:]
        if not agreement[2] and re.match(r'\s+к Договору\s*№', title, re.I):
            short = re.match(r'\s+к Договору\s*№\s*([^\s,;–—-]+(?:\s*[–—-]\s*[^\s,;–—-]+)*) от ('
                             + _WHEN + r')(?:\s*г\.(?=\s+г\.))?(?=\s|$)', title, re.I)
            if not short:
                raise ContractHeaderAmbiguity('Проверьте номер и дату договора в заголовке соглашения.')
            refs = [(m[1], _date(m[2])) for m in _CONTRACT.finditer(text[:after]) if m[2]]
            if contract:
                refs.append((contract[1], contract_date))
            number, day = _contract_number(short[1]), _date(short[2])
            if not day or any(_contract_number(n).casefold() != number.casefold() or d != day for n, d in refs):
                raise ContractHeaderAmbiguity('В заголовках соглашения различаются реквизиты договора.')
            # «г.» may end the year, so an arbitrary word cannot prove a city.
            dateline = re.match(r'\s+г\.\s*(?:Москва|Санкт-Петербург) (' + _WHEN + r')(?=\s|$)',
                                title[short.end():], re.I)
            agreement_date = _date(dateline[1]) if dateline and contract else None
        else:
            agreement_date = own or _dated(text, contract.end() if contract and contract.start() >= after else after)
    return {'contract': {'number': _contract_number(contract[1]), 'date': contract_date} if contract else None,
            'agreement': {'number': agreement[1], 'date': agreement_date} if agreement else None}


def _merge(values, tolerance=0.8):
    out = []
    for value in sorted(values):
        if not out or value - out[-1] > tolerance:
            out.append(value)
    return out


def _rules(page, *, heavy=False):
    """Horizontal and vertical rules as segments, from lines and thin rectangles."""
    across, down = [], []
    for drawing in page.get_drawings():
        for item in drawing['items']:
            if item[0] == 'l':
                a, b = item[1], item[2]
                if abs(a.y-b.y) < 0.5 and abs(a.x-b.x) > 2:
                    across.append((a.y, min(a.x, b.x), max(a.x, b.x)))
                elif abs(a.x-b.x) < 0.5 and abs(a.y-b.y) > 2:
                    down.append((a.x, min(a.y, b.y), max(a.y, b.y)))
            elif item[0] == 're':
                r = item[1]
                # Some PDF spreadsheets use solid black fills for the outer
                # border and subtotal rules. Only a failed RDS header retries.
                black = heavy and drawing.get('fill') and max(drawing['fill']) == 0
                if black and 1.5 <= r.height <= 2 and r.width > 20:
                    across.append(((r.y0+r.y1)/2, r.x0, r.x1))
                elif black and 1.5 <= r.width <= 2 and r.height > 20:
                    down.append(((r.x0+r.x1)/2, r.y0, r.y1))
                elif r.height < 1.5 and r.width > 2:
                    across.append(((r.y0+r.y1)/2, r.x0, r.x1))
                elif r.width < 1.5 and r.height > 2:
                    down.append(((r.x0+r.x1)/2, r.y0, r.y1))
    return across, down


def _chart_right_border(page, right, header_bottom):
    """One overlapping line/paint border is not an extra calendar column.

    Merge same-colour paint intervals once. Repeated PDF drawing items must
    not create one match per stroke/paint pair or repeat that matching work.
    """
    strokes, paints = [], []
    for drawing in page.get_drawings():
        opacity = lambda key: drawing.get(key, 1.0)
        visible = lambda key: type(opacity(key)) in (int, float) and 0 < opacity(key) <= 1
        for item in drawing['items']:
            if item[0] == 'l' and visible('stroke_opacity'):
                a, b = item[1], item[2]
                color = drawing.get('color')
                if (abs(a.x-b.x) < 0.5 and abs(a.y-b.y) > 2
                        and min(a.y,b.y) < header_bottom-1 <= max(a.y,b.y)
                        and color is not None and abs(a.x-right) <= _TOLERANCE):
                    strokes.append((a.x, tuple(color)))
            elif item[0] == 're' and drawing.get('fill') is not None and visible('fill_opacity'):
                r = item[1]
                if (0 < r.width < 1.5 and r.height > 2 and r.y0 < header_bottom-1 <= r.y1
                        and r.x0 <= right <= r.x1+_TOLERANCE):
                    paints.append((tuple(drawing['fill']), r.x0, r.x1))
    # Native drawing colours are numeric tuples. Sorting avoids both Cartesian
    # pair matching and a hash table on source-controlled colour values.
    colors, bands = [], []
    for color, left, end in sorted(paints):
        if not colors or colors[-1] != color:
            colors.append(color)
            bands.append(([left], [end]))
        else:
            starts, ends = bands[-1]
            if left <= ends[-1]:
                ends[-1] = max(ends[-1], end)
            else:
                starts.append(left)
                ends.append(end)
    best, distance = right, None
    # Original stroke order owns ties, just as min() over the former matches.
    for x, color in strokes:
        group = bisect.bisect_left(colors, color)
        if group == len(colors) or colors[group] != color:
            continue
        starts, ends = bands[group]
        at = bisect.bisect_right(starts, x)-1
        if at >= 0 and x <= ends[at]:
            found = abs(x-right)
            if distance is None or found < distance:
                best, distance = x, found
    return best


def _words(page):
    """Words of the page without the signature stamps laid over the table.

    A stamp shares blocks, lines and even the area of cells with table text, so
    it is cut out character by character: spans of the colour and font family
    that carry at least two different stamp markers, inside the area those
    markers occupy. The body style of the page is never a stamp, so a marker
    word printed in the text («Сертификат соответствия») erases nothing.
    Each word is (x0, y0, x1, y1, text, block, line, word), as in pymupdf."""
    if getattr(page, '_contract_words', None) is None:
        blocks = [block for block in page.get_text('rawdict')['blocks'] if block.get('type') == 0]
        spans = [span for block in blocks for line in block['lines'] for span in line['spans']]
        family = lambda span: (span['font'].split('-')[0].split(',')[0], span['color'])
        text = lambda span: ''.join(char['c'] for char in span['chars'])
        weight = {}
        for span in spans:
            weight[family(span)] = weight.get(family(span), 0) + len(span['chars'])
        body = max(weight, key=weight.get, default=None)
        kinds = {}
        for span in spans:
            for match in _STAMP.finditer(text(span)):
                kinds.setdefault(family(span), set()).add(match[0].split()[0].lower())
        styles = {style for style, found in kinds.items() if len(found) > 1 and style != body}
        markers = [span for span in spans if family(span) in styles and _STAMP.search(text(span))]
        area = (min(s['bbox'][0] for s in markers)-_STAMP_MARGIN, min(s['bbox'][1] for s in markers)-_STAMP_MARGIN,
                max(s['bbox'][2] for s in markers)+_STAMP_MARGIN, max(s['bbox'][3] for s in markers)+_STAMP_MARGIN) \
            if markers else None
        stamp = lambda span: family(span) in styles and \
            area[0] <= (span['bbox'][0]+span['bbox'][2])/2 <= area[2] and \
            area[1] <= (span['bbox'][1]+span['bbox'][3])/2 <= area[3]
        words = []
        for b, block in enumerate(blocks):
            for l, line in enumerate(block['lines']):
                current, n = [], 0
                chars = [dict(char, size=span['size']) for span in line['spans'] if not stamp(span)
                         for char in span['chars']] + [{'c': ' '}]
                for char in chars:
                    # Text placed separately may share a line without a space between.
                    gap = current and 'bbox' in char and char['bbox'][0]-current[-1]['bbox'][2] > char['size']*0.4
                    if not char['c'].isspace() and not gap:
                        current.append(char)
                        continue
                    if current:
                        box = [char['bbox'] for char in current]
                        words.append((min(x[0] for x in box), min(x[1] for x in box),
                                      max(x[2] for x in box), max(x[3] for x in box),
                                      ''.join(char['c'] for char in current), b, l, n))
                        current, n = [], n+1
                    if not char['c'].isspace():
                        current.append(char)
        page._contract_words = words
    return page._contract_words


def _fills(page):
    out = []
    for drawing in page.get_drawings():
        fill = drawing.get('fill')
        if fill and drawing['rect'].width > 1.5 and drawing['rect'].height > 1.5:
            out.append((tuple(round(c, 2) for c in fill), drawing['rect']))
    return out


class _Grid:
    """Cells of one ruled table on one page; `columns` overrides the page's own rules."""

    def __init__(self, page, columns=None, *, rules=None, estimate_limits=False):
        across, down = _rules(page) if rules is None else rules
        self.rules = across, down
        self.words = []
        self.verticals = _merge([x for x, y0, y1 in down if y1-y0 > 5])
        self.columns = list(columns or self.verticals)
        self.rows, self.cells = [], []
        if estimate_limits:
            _estimate_layout_bound('columns', max(len(self.columns)-1, 0))
        if len(self.columns) < 3:
            return
        first = (self.columns[0]+self.columns[1])/2
        # A continuation page may lack the top or bottom border: the left rule
        # of the table still bounds it.
        edge = [(y0, y1) for x, y0, y1 in down if abs(x-self.columns[0]) <= 2 and y1-y0 > 5]
        self.rows = _merge([y for y, x0, x1 in across if x0-0.5 <= first <= x1+0.5]
                           + ([min(y0 for y0, _ in edge), max(y1 for _, y1 in edge)] if edge else []))
        if estimate_limits:
            _estimate_layout_bound('rows', max(len(self.rows)-1, 0))
            _estimate_layout_bound('cells', max(len(self.rows)-1, 0)*max(len(self.columns)-1, 0))
        if len(self.rows) < 2:
            return
        self.words = _words(page)
        if estimate_limits:
            _estimate_layout_bound('words', len(self.words))
            _estimate_layout_bound('row_word_work', max(len(self.rows)-1, 0)*len(self.words))
        cells = {}
        for word in self.words:
            x, y = (word[0]+word[2])/2, (word[1]+word[3])/2
            row, column = bisect.bisect(self.rows, y)-1, bisect.bisect(self.columns, x)-1
            if 0 <= row < len(self.rows)-1 and 0 <= column < len(self.columns)-1:
                cells.setdefault((row, column), []).append(word)
        for row in range(len(self.rows)-1):
            self.cells.append([' '.join(w[4] for w in sorted(cells.get((row, column), []),
                                                             key=lambda w: (w[5], w[6], w[7])))
                               for column in range(len(self.columns)-1)])

    def band(self, row):
        return self.rows[row], self.rows[row+1]


def _labels(cells):
    """Header of the estimate named in words, without a row of column numbers."""
    low = [_space(cell).lower() for cell in cells]
    return (len(low) == _ESTIMATE_COLUMNS and low[0].startswith('№') and low[1].startswith('наименован')
            and low[2].startswith('ед') and low[3].startswith('кол'))


def _estimate_grid(page, columns=None, *, heavy=False):
    """The ruled component supported by an estimate header, not a disjoint stamp.

    Colour and the page's leftmost line are not table ownership. A continuation
    uses the already established column boundaries instead of inventing labels.
    """
    across, down = _rules(page, heavy=True) if heavy else _rules(page)
    _estimate_layout_bound('segments', len(across)+len(down))
    _estimate_layout_bound('topology_work', len(across)*len(down))
    parent = list(range(len(across)+len(down)))
    def root(n):
        while parent[n] != n:
            parent[n] = parent[parent[n]]
            n = parent[n]
        return n
    for h, (y, left, right) in enumerate(across):
        for v, (x, top, bottom) in enumerate(down):
            if left-.8 <= x <= right+.8 and top-.8 <= y <= bottom+.8:
                parent[root(len(across)+v)] = root(h)
    components = {}
    for n, segment in enumerate(across):
        components.setdefault(root(n), ([], []))[0].append(segment)
    for n, segment in enumerate(down, len(across)):
        components.setdefault(root(n), ([], []))[1].append(segment)
    _estimate_layout_bound('regions', len(components))
    words = _words(page)
    _estimate_layout_bound('words', len(words))
    _estimate_layout_bound('region_word_work', len(components)*len(words))
    candidates = []
    for hs, vs in components.values():
        if len(hs) < 2 or len(vs) < 3:
            continue
        left, right = min(h[1] for h in hs), max(h[2] for h in hs)
        top, bottom = min(v[1] for v in vs), max(v[2] for v in vs)
        text = ' '.join(w[4].lower() for w in words
                        if left <= (w[0]+w[2])/2 <= right and top <= (w[1]+w[3])/2 <= bottom)
        labels = ('№', 'наименован', 'ед', 'кол', 'цен')
        supported = (all(any(abs(x-bound) <= 2 for x, _, _ in vs) for bound in columns)
                     if columns else all(label in text for label in labels) and
                     any(label in text for label in ('стоим', 'сумм')))
        if supported:
            candidates.append((hs, vs))
    if len(candidates) > 1:
        return None  # Several independent labelled tables cannot be silently combined.
    return (_Grid(page, columns, rules=candidates[0], estimate_limits=True) if candidates else
            _Grid(page, columns, rules=(across, down), estimate_limits=True))


def _nine_estimate_header(grid, index):
    """Four metadata, two component prices and three component amounts, explicitly labelled."""
    if len(grid.columns) != 10:
        return False
    row = [_space(cell).lower() for cell in grid.cells[index]]
    if not (len(row) == 9 and row[0].startswith('№') and row[1].startswith('наименован')
            and row[2].startswith('ед') and row[3].startswith('кол')):
        return False
    top, bottom = grid.band(index)
    words = [w for w in grid.words if top <= (w[1]+w[3])/2 <= bottom
             and grid.columns[0] <= (w[0]+w[2])/2 <= grid.columns[-1]]
    for label, first, last, expected in (
            ('цен', 4, 6, ('материал', 'работа')),
            ('стоим', 6, 9, ('материал', 'работа', 'всего'))):
        anchors = [w for w in words if w[4].lower().startswith(label)]
        if len(anchors) != 1:
            return False
        anchor, = anchors
        x, y = (anchor[0]+anchor[2])/2, (anchor[1]+anchor[3])/2
        boundaries = sorted({vx for vx, a, b in grid.rules[1] if a-.8 <= y <= b+.8})
        left = max((vx for vx in boundaries if vx <= x), default=None)
        right = min((vx for vx in boundaries if vx > x), default=None)
        if left is None or right is None or abs(left-grid.columns[first]) > .8 or \
                abs(right-grid.columns[last]) > .8:
            return False
        for column, role in zip(range(first, last), expected):
            leaves = [w for w in words if grid.columns[column] < (w[0]+w[2])/2 < grid.columns[column+1]
                      and (w[1]+w[3])/2 > y and w[4].lower() in ('материал', 'работа', 'всего')]
            if len(leaves) != 1 or leaves[0][4].lower() != role:
                return False
    return True


def _subtotal_annex(grid):
    """Single-page, amount-only annex. Require a fully reconciled tree."""
    if len(grid.columns) != 8 or not grid.cells or any(r[0].strip() or r[-1].strip() for r in grid.cells):
        return None
    if [_space(v).lower() for v in grid.cells[0][1:-1]] != [
            'номер по расчету', 'наименование работ', 'ед. изм.', 'кол-во', 'стоимость всего, руб., в т.ч. ндс']:
        return None
    rows, amounts, children = [], {}, {'': []}
    total = None
    for raw in grid.cells[1:]:
        number, name, unit, qty, amount = map(_space, raw[1:-1])
        code = number.rstrip('.')
        value = _amount(amount)
        if not number and name.lower().startswith('в том числе'):
            pass
        elif not number and name.lower() == 'всего по объекту' and not unit and not qty:
            if total is not None or value is None or not math.isfinite(value):
                return None
            total = value
        else:
            parent = code.rpartition('.')[0]
            if (total is not None or not _CODE.fullmatch(number) or code in amounts or not name
                    or value is None or not math.isfinite(value) or parent not in children
                    or (qty and (_amount(qty) is None or not math.isfinite(_amount(qty))))):
                return None
            amounts[code] = value
            children[parent].append(code)
            children[code] = []
        rows.append([number, name, unit, qty, '', '', '', '', '', amount])
    if total is None or not any(children[k] for k in amounts):
        return None
    for key, group in children.items():
        if group and abs(sum(amounts[k] for k in group) - (amounts[key] if key else total)) > .010001:
            return None
    result, subtotals = [], []
    for row in rows:
        code = row[0].rstrip('.')
        if code and children[code]:
            # Preserve the printed subtotal as evidence, never as a second position.
            result.append(row[:9] + [''])
            subtotals.append(row)
        elif code and (not row[2] or _amount(row[3]) is None):
            return None
        else:
            result.append(row)
    return result, subtotals


def _six_header(grid, scope, agreement, *, contract_annex=False):
    """Only explicit total-only headers, with their original scope."""
    if len(grid.columns) != 7:
        return None
    for index, row in enumerate(grid.cells):
        cells = [_space(cell).lower() for cell in row]
        if cells[:4] != ['№ п/п', 'наименование работ и затрат', 'ед. изм.', 'кол-во']:
            continue
        if (scope == 'accepted' and agreement and cells[4:] == [
                'цена за ед. изм., руб., в т. ч. ндс', 'стоимость, руб., в т. ч. ндс']):
            return index
        if (scope == 'full' and contract_annex and cells[4:] == [
                'цена за ед. изм., руб. в т. ч. ндс', 'стоимость., руб., в т. ч. ндс']):
            return index
        if (scope == 'full' and agreement and cells[4:] == [
                'цена за единицу измерения, руб., с ндс', 'общая стоимость, руб., с ндс']):
            return index
        if (scope == 'full' and agreement and cells[4] in ('цена за ед. изм., руб., с ндс', 'цена ед. изм., руб., с ндс')
                and cells[5] == 'стоимость, руб., с ндс'):
            return index
    return None


def _six_rows(grid, first):
    result = []
    for index in range(first, len(grid.cells)):
        row = list(grid.cells[index])
        top, bottom = grid.band(index)
        # Reunite a printed group caption only across missing dividers.
        if not any(abs(x-bound) <= .8 and max(a, top+.8) < min(b, bottom-.8)
                   for bound in grid.columns[2:] for x, a, b in grid.rules[1]):
            if not any(_amount(cell) is not None for cell in row[3:]):
                row[1:] = [_space(' '.join(row[1:])), '', '', '', '']
        if not any(cell.strip() for cell in row[:4]) and _amount(row[4]) is None:
            row[1], row[4] = row[4], ''
        result.append(row[:4] + ['', '', row[4], '', '', row[5]])
    return result


def _estimate_cells(grid, bounds, first=0):
    """Nine printed roles, preserving physical merged captions and a blank total price.

    Only the name cell or a total caption can absorb text from its physically
    merged span. Numeric roles never concatenate into an invented quantity or
    price. Even a partial interior rule is evidence against merging across it.
    """
    if len(bounds) == 7:
        return _six_rows(grid, first)
    if len(bounds) != 10:
        return grid.cells[first:]
    result = []
    for index in range(first, len(grid.cells)):
        row = list(grid.cells[index])
        top, bottom = grid.band(index)
        edges = [0]+[i for i in range(1, 9) if any(abs(x-bounds[i]) <= .8 and
            max(a, top+.8) < min(b, bottom-.8) for x, a, b in grid.rules[1])]+[9]
        for begin, end in zip(edges, edges[1:]):
            if end-begin < 2 or begin not in (0, 1):
                continue
            if begin == 1 and (row[2].strip() and _amount(row[3]) is not None or
                    any(_amount(row[k]) is not None for k in range(max(end, 3), 9))):
                # The labelled roles already contain typed work metadata or
                # separate numeric evidence (including zero). A missing stroke
                # cannot turn that work into a caption and erase its fields.
                continue
            words = sorted((w for w in grid.words if top <= (w[1]+w[3])/2 < bottom and
                bounds[begin] <= (w[0]+w[2])/2 < bounds[end]), key=lambda w: (w[5], w[6], w[7]))
            text = _space(' '.join(w[4] for w in words))
            if not re.search(r'[A-Za-zА-Яа-яЁё]', text) or begin == 0 and not text.lower().startswith(_TOTALS):
                continue
            row[begin:end] = [text]+['']*(end-begin-1)
        result.append(row[:6]+['']+row[6:])
    return result


def _equipment_estimate_bounds(grid, index):
    """Use only the ruled header for the equipment / construction and commissioning layout."""
    if not grid.cells[index][0].strip().startswith('№'):
        return None
    top, bottom = grid.band(index)
    across, down = grid.rules
    splits = [y for y, left, right in across if top+1 < y < bottom-1 and left > grid.columns[0]+1]
    if len(splits) != 1:
        return None
    split, = splits
    def edges(y):
        return _merge([x for x, a, b in down if a <= y <= b])
    bounds = edges((split+bottom)/2)
    if len(bounds) != 10 or bounds[0] != grid.columns[0]:
        return None
    upper = edges((top+split)/2)
    if len(upper) != 7 or any(abs(x-bounds[i]) > .8 for x, i in zip(upper, (0, 1, 2, 3, 4, 6, 9))):
        return None
    if not any(y == split and abs(left-bounds[4]) <= .8 and abs(right-bounds[9]) <= .8
               for y, left, right in across):
        return None
    def label(first, last, start, end):
        words = [w for w in grid.words if start <= (w[1]+w[3])/2 < end
                 and bounds[first] <= (w[0]+w[2])/2 < bounds[last]]
        return ' '.join(w[4].lower() for w in sorted(words, key=lambda w: (round(w[1]), w[0])))
    if [label(i, i+1, top, bottom) for i in range(4)] != [
            '№ п/п', 'наименование работ и затрат', 'ед. изм.', 'кол-во']:
        return None
    prices = label(4, 6, top, split)
    costs = label(6, 9, top, split)
    prefix = 'цена за ед. изм., руб., с ндс'
    if not re.fullmatch(re.escape(prefix) + r' \(\d{1,2}%\)', prices) or (
            costs != 'стоимость всего, руб., с ндс' + prices[len(prefix):]):
        return None
    roles = ['материалы/ оборудование', 'смр, пнр']
    if [label(i, i+1, split, bottom) for i in range(4, 9)] != roles*2 + ['всего']:
        return None
    return bounds


def _estimate_header(grid):
    """Row of the column numbers 1…10, or else of the column names, and the rules bounding those ten columns.

    A stray rule inside a column (a merged name cell, a margin line) joins the
    numbered column to its left instead of shifting every later column."""
    rows = [(index, [(column, cell.strip()) for column, cell in enumerate(row) if cell.strip()])
            for index, row in enumerate(grid.cells)]
    numbers = [str(n) for n in range(1, _ESTIMATE_COLUMNS+1)]
    named = [(index, filled) for index, filled in rows if [cell for _, cell in filled] == numbers] or \
        [(index, filled) for index, filled in rows if _labels([cell for _, cell in filled])]
    for index, filled in named[:1]:
        numbered = [cell for _, cell in filled] == numbers
        bounds = [grid.columns[column] for column, _ in filled] + [grid.columns[filled[-1][0]+1]]
        if not numbered:
            return index, bounds, True
        above = ' '.join(' '.join(cell for column, cell in enumerate(r) if filled[2][0] <= column < filled[4][0])
                         for r in grid.cells[:index]).lower()
        return index, bounds, 'ед' in above and 'кол' in above
    for index, _ in rows:
        if _nine_estimate_header(grid, index):
            return index, list(grid.columns), True
        equipment = _equipment_estimate_bounds(grid, index)
        if equipment:
            return index, equipment, True
    return None, None, False


def _continues(grid, bounds):
    return all(any(abs(x-bound) <= 2 for x in grid.verticals) for bound in bounds)


def _total_kind(label):
    low = label.lower()
    return 'subsection' if 'подраздел' in low else 'section' if 'раздел' in low else 'overall'


def estimate_hierarchy_needs_read(estimate):
    """An old orphan/foreign parent requests a source reread, never a guessed parent."""
    for position in estimate.get('positions') or []:
        number = str(position.get('number') or '').rstrip('.')
        if not _CODE.fullmatch(number) or '.' not in number:
            continue
        group = position.get('group')
        if not group:
            return True
        parent = str(group.get('number') or '').rstrip('.')
        # An unnumbered source caption may legitimately head numbered works.
        if parent and (not _CODE.fullmatch(parent) or not number.startswith(parent+'.')):
            return True
    return False


def _zero_cost_caption(row):
    printed = [c for c in row[4:10] if c.strip()]
    return bool(not row[2].strip() and not row[3].strip() and printed
                and all(_amount(c) == 0 for c in printed))


def _placeholder_costs(row):
    return all(not c.strip() or c.strip() in ('-', '–', '—') for c in row[4:10])


def _scope_placeholder_parent(row):
    return bool(_CODE.fullmatch(row[0].strip().rstrip('.')) and _space(row[1]) and row[2].strip()
                and _amount(row[3]) is not None and _placeholder_costs(row)
                and any(c.strip() for c in row[4:10])
                and not _space(row[1]).lower().startswith(_TOTALS) and not _section_caption(_space(row[1])))


def _section_caption(name):
    return bool(re.match(r'^раздел(?:\s|№|\d|\.|$)', name, re.I))


_UNKNOWN_SECTION = ('Граница раздела не подтверждена: графы цены или стоимости не пусты '
                    'и не содержат только числовые нули. Последующие работы не отнесены к прежнему разделу.')


def _unknown_section_barrier(state, page_number, name, warnings):
    state['section'], state['group'], state['headings'], state['untitled'] = None, None, {}, None
    _zero_heading_section(state)
    warnings.append(f'Стр. {page_number}: «{name[:80]}». '+_UNKNOWN_SECTION)


def _zero_heading(row):
    """A possible coded work caption, after total/section priority is settled."""
    number, name = row[0].strip().rstrip('.'), _space(row[1])
    return bool(_CODE.fullmatch(number) and name and not name.lower().startswith(_TOTALS)
                and not _section_caption(name) and _zero_cost_caption(row))


def _zero_heading_rejected(state, warnings, candidate):
    number = candidate['number']
    state.setdefault('_zero_heading_blocked', set()).add(number)
    state['group'] = None
    if candidate.get('kind') == 'scope_placeholder':
        return  # Its original source-only unknown entry and reason remain visible.
    warnings.append(f'Стр. {candidate["page"]}: заголовок {number} «{candidate["name"][:80]}» '
                    'с нулевой ценой не подтверждён следующей строкой с подчинённым номером; '
                    'родитель работ не определён.')


def _zero_heading_section(state):
    state.pop('_zero_heading_conflicts', None)
    state.pop('_zero_heading_blocked', None)
    state['_zero_heading_section_start'] = len(state['positions'])
    state['_zero_heading_structure_start'] = len(state.get('structure', ()))


def _zero_heading_conflict(state, number, page_number, warnings):
    state.setdefault('_zero_heading_conflicts', set()).add(number)
    state.setdefault('_zero_heading_blocked', set()).add(number)
    state['headings'].pop(number, None)
    state['group'] = None
    for position in state['positions'][state.get('_zero_heading_section_start', 0):]:
        if (position.get('group') or {}).get('number') == number:
            position['group'] = None
    warnings.append(f'Стр. {page_number}: у заголовка {number} разные названия или данные об объёме; '
                    'родитель работ не определён.')


def _resolve_zero_heading(state, row, page_number, row_number, warnings):
    candidate = state.pop('_zero_heading_pending', None)
    if not candidate:
        return
    number = row[0].strip().rstrip('.')
    # The same caption can be repeated at a page break before its first child.
    scoped = candidate.get('kind') == 'scope_placeholder'
    same = (_scope_placeholder_parent(row) and _space(row[2]) == candidate['unit']
            and _amount(row[3]) == candidate['quantity']) if scoped else _zero_heading(row)
    if same and number == candidate['number'] and _space(row[1]) == candidate['name']:
        if scoped:
            candidate.update(page=page_number, row=row_number, cells=list(row[:10]))
        state['_zero_heading_pending'] = candidate
        return
    if number == candidate['number'] and (_space(row[1]) != candidate['name'] or (scoped and not same)):
        _zero_heading_conflict(state, number, page_number, warnings)
    if (not _CODE.fullmatch(number) or not number.startswith(candidate['number']+'.')
            or not _space(row[1]) or _space(row[1]).lower().startswith(_TOTALS)
            or _section_caption(_space(row[1]))
            or not row[2].strip() or _amount(row[3]) is None
            or _amount(row[9]) is None):
        _zero_heading_rejected(state, warnings, candidate)
        return
    group = {'number': candidate['number'], 'name': candidate['name']}
    if scoped:
        group.update(unit=candidate['unit'], quantity=candidate['quantity'], page=candidate['page'])
    state.get('_zero_heading_blocked', set()).discard(group['number'])
    state['group'] = group
    state['headings'][group['number']] = group
    if scoped:
        for source in candidate['entries']:
            entry = state['structure'][source['index']]
            entry.pop('source_only_unknown')
            entry['declared_parent_evidence'] = {
                'cells': source['cells'], 'row': source['row'],
                'child': {'number': number, 'page': page_number, 'row': row_number}}
        return
    state.setdefault('structure', []).append({
        'before_position': candidate['before_position'], **group, 'page': candidate['page'],
        'unit': None, 'quantity': None,
        'zero_heading_evidence': {'cells': candidate['cells'], 'row': candidate['row'],
                                  'child': {'number': number, 'page': page_number, 'row': row_number}}})


def _estimate_rows(cells, page_number, state, warnings, *, retain_notes=False):
    numbers = [str(n) for n in range(1, _ESTIMATE_COLUMNS+1)]
    for row_number, row in enumerate(cells, 1):
        if not any(c.strip() for c in row):
            continue
        if len(row) < _ESTIMATE_COLUMNS:
            pending = state.pop('_zero_heading_pending', None)
            if pending:
                _zero_heading_rejected(state, warnings, pending)
            continue
        number, name, unit = row[0].strip().rstrip('.'), _space(row[1]), _space(row[2])
        quantity = _amount(row[3])
        price = [_amount(c) for c in row[4:7]]
        money = [_amount(c) for c in row[7:10]]
        section_barrier = (_section_caption(name) and not row[2].strip() and not row[3].strip()
            and any(c.strip() for c in row[4:10]) and not _zero_cost_caption(row) and not _placeholder_costs(row))
        label = _space(' '.join(row[:7]))
        # A total caption may be right aligned in a cost column. It belongs
        # to this ruled footer when metadata/price columns are empty. Keep
        # an unread or empty printed amount as an explicit unknown total.
        right_label = _space(' '.join(row[7:9]))
        if not any(c.strip() for c in row[:7]) and right_label.lower().startswith(_TOTALS):
            label = right_label
        # A note under the table may be numbered «1. 2. 3. Примечание: …»; a continuation page repeats the header,
        # in words or as the row of column numbers.
        # A numbered prose note may wrap after «В», leaving «итоговой»
        # at the start of the name cell. It is not another «Итого» row.
        cost_note = (quantity is None and name.lower().startswith('итоговой')
                     and re.match(r'^(?:\d+\.\s*)?в\s+итоговой\s+стоимости\b', label.lower()))
        if cost_note or re.match(r'(?:\d+\.\s*)*(?:в том числе|примечание|ндс)', label.lower()):
            if retain_notes:
                state.setdefault('source_notes', []).append({'page': page_number,
                    'quote': _space(' '.join(row)), 'cells': list(row[:10]),
                    'state': 'untyped_source_note'})
            continue
        if _labels(row) or \
                [_space(c) for c in row[:_ESTIMATE_COLUMNS]] == numbers:
            continue
        _resolve_zero_heading(state, row, page_number, row_number, warnings)
        if _section_caption(name) and _zero_cost_caption(row):
            state.setdefault('structure', []).append({
                'before_position': len(state['positions']), 'number': number if _CODE.fullmatch(number) else '',
                'name': name, 'page': page_number, 'unit': None, 'quantity': None,
                'source_section_evidence': {'cells': list(row[:10]), 'row': row_number}})
            state['section'], state['group'], state['headings'], state['untitled'] = name, None, {}, None
            _zero_heading_section(state)
            continue
        if _zero_heading(row):
            if state['untitled']:
                state['section'], state['headings'] = state['untitled'], {}
                _zero_heading_section(state)
            state['untitled'] = None
            old = state['headings'].get(number)
            conflicts = state.setdefault('_zero_heading_conflicts', set())
            if old and old['name'] != name:
                _zero_heading_conflict(state, number, page_number, warnings)
            candidate = {'number': number, 'name': name, 'page': page_number, 'row': row_number,
                         'cells': list(row[:10]), 'before_position': len(state['positions'])}
            state['group'] = None
            if number in conflicts:
                _zero_heading_rejected(state, warnings, candidate)
            else:
                state.setdefault('_zero_heading_pending', candidate)
            continue
        if label.lower().startswith(_TOTALS) or name.lower().startswith(_TOTALS):
            kind = _total_kind(label)
            state['totals'].append({'label': label, 'amount': money[2], 'material': money[0],
                                    'work': money[1], 'page': page_number, 'kind': kind,
                                    'section': state['section'] if kind == 'section' else None,
                                    'printed': _space(row[9])})
            continue
        if unit and quantity is not None and money[2] is not None:
            if not _CODE.match(number):
                warnings.append(f'Стр. {page_number}: у позиции «{name[:80]}» нет номера.')
            unread = [f'{column} «{_space(text)}»' for column, text, value in zip(_UNREAD, row[4:9], price+money)
                      if _space(text) and value is None]
            if unread:
                warnings.append(f'Стр. {page_number}: у позиции {number} не прочитано: {", ".join(unread)}. '
                                'Сверка по этим графам не выполнена.')
            # Under several headings in a row the position belongs to the one its number is numbered under;
            # a title without a number heads the positions that follow it.
            prefixes = [number.rsplit('.', n)[0] for n in range(1, number.count('.')+1)]
            untitled = state['group'] and not state['group']['number']
            group = state['group'] if untitled else next(
                (state['headings'][p] for p in prefixes if p in state['headings']),
                None if '.' in number else state['group'])
            if any(number.startswith(p+'.') for p in state.get('_zero_heading_blocked', ())):
                group = None
            state['untitled'] = None
            state['positions'].append({'number': number, 'name': name, 'unit': unit, 'quantity': quantity,
                                       'unit_price': {'material': price[0], 'work': price[1], 'total': price[2]},
                                       'amount': {'material': money[0], 'work': money[1], 'total': money[2]},
                                       'section': state['section'], 'group': group, 'page': page_number})
            continue
        if (unit and quantity is not None and name and _CODE.fullmatch(number)
                and all(v is None for v in price+money) and any(c.strip() for c in row[4:10])):
            # Keep the source's known physical scope without treating its
            # dashes/unread costs as zero money or as a parent declaration.
            reason = ('Цена и стоимость в источнике не указаны числом. '
                      'Исходная запись сохранена для сверки; нулевая стоимость не присвоена.')
            state.setdefault('structure', []).append({
                'before_position': len(state['positions']), 'number': number, 'name': name,
                'page': page_number, 'unit': unit, 'quantity': quantity,
                'source_only_unknown': True, 'source_cost_cells': list(row[4:10]), 'unknown_reason': reason})
            entry_index = len(state['structure'])-1
            old = state['headings'].get(number)
            if _scope_placeholder_parent(row) and old and (
                    old['name'] != name or (old.get('unit') is not None and
                    (old['unit'] != unit or old.get('quantity') != quantity))):
                _zero_heading_conflict(state, number, page_number, warnings)
            state.setdefault('_zero_heading_blocked', set()).add(number)
            state['headings'].pop(number, None)
            state['group'] = None
            warnings.append(f'Стр. {page_number}: позиция {number} «{name[:80]}»: '+reason)
            if _scope_placeholder_parent(row) and number not in state.get('_zero_heading_conflicts', ()):
                pending = state.get('_zero_heading_pending')
                source = {'index': entry_index, 'cells': list(row[:10]), 'row': row_number}
                if pending and pending.get('kind') == 'scope_placeholder':
                    pending['entries'].append(source)
                else:
                    state['_zero_heading_pending'] = {'kind': 'scope_placeholder', 'number': number,
                        'name': name, 'unit': unit, 'quantity': quantity, 'page': page_number,
                        'row': row_number, 'cells': list(row[:10]), 'entries': [source]}
            continue
        if (all(v is None for v in price+money) and (not unit and quantity is None or _CODE.match(number))
                and (not _CODE.fullmatch(number) or _placeholder_costs(row))):
            # A numbered heading may give the volume of its works and leave the cost to them.
            title = _space(' '.join(row[1:7]) if not unit else row[1])
            if _CODE.match(number) and state['untitled']:
                state['section'], state['headings'] = state['untitled'], {}
                _zero_heading_section(state)
            old = state['headings'].get(number)
            zero_parent = any(s.get('number') == number and 'zero_heading_evidence' in s
                              for s in state.get('structure', ())[state.get('_zero_heading_structure_start', 0):])
            if number in state.get('_zero_heading_conflicts', ()) or (old and zero_parent and old['name'] != title):
                _zero_heading_conflict(state, number, page_number, warnings)
                continue
            if title:
                entry = {'before_position': len(state['positions']),
                    'number': number if _CODE.match(number) else '', 'name': title,
                    'page': page_number, 'unit': unit or None, 'quantity': quantity}
                if section_barrier:
                    entry.update(source_section_unknown=True, source_cost_cells=list(row[4:10]),
                                 unknown_reason=_UNKNOWN_SECTION)
                state.setdefault('structure', []).append(entry)
            if title.lower().startswith('раздел'):
                state['section'], state['group'], state['headings'] = title, None, {}
                _zero_heading_section(state)
            elif title:
                # A title without a number heads the positions under it, unless numbered groups follow:
                # then it names their section («Корпус 1 …»).
                state['untitled'] = None if _CODE.match(number) else title
                state['group'] = {'number': number if _CODE.match(number) else '', 'name': title}
                if unit and quantity is not None:
                    # A numbered parent may print its physical scope while
                    # prices belong to the operations below it. Keep that
                    # declaration; summing the operations is not its volume.
                    state['group'].update(unit=unit, quantity=quantity, page=page_number)
                if state['group']['number']:
                    state['headings'][number] = state['group']
            if section_barrier:
                _unknown_section_barrier(state, page_number, name, warnings)
            continue
        if _CODE.fullmatch(number):
            # An unread coded row cannot silently reuse an earlier caption
            # with this code for the children that follow it.
            state.setdefault('_zero_heading_blocked', set()).add(number)
            state['headings'].pop(number, None)
            state['group'] = None
        warnings.append(f'Стр. {page_number}: строка «{label[:100]}» не распознана как позиция: '
                        'не хватает единицы, количества или стоимости.')
        if section_barrier:
            _unknown_section_barrier(state, page_number, name, warnings)


def _check_estimate(estimate):
    warnings, pages = estimate['warnings'], {}
    for position in estimate['positions']:
        pages.setdefault(position['number'], []).append(position['page'])
    for number, seen in pages.items():
        if len(seen) > 1:
            warnings.append(f'Номер позиции {number} повторяется в расчёте {_times(len(seen))} '
                            f'(стр. {", ".join(str(n) for n in sorted(set(seen)))}): по одному номеру такие '
                            'позиции не различить, нужны ещё название и единица измерения.')
    for position in estimate['positions']:
        amount, price = position['amount'], position['unit_price']
        if price['total'] is not None:
            expected = position['quantity']*price['total']
            if abs(expected-amount['total']) > max(_TOLERANCE, abs(expected)*0.0005):
                warnings.append(f'Позиция {position["number"]}: количество × цена = {_figure(expected)}, '
                                f'а в графе «Всего» {_figure(amount["total"])}.')
        if amount['material'] is not None and amount['work'] is not None and \
                abs(amount['material']+amount['work']-amount['total']) > _TOLERANCE:
            warnings.append(f'Позиция {position["number"]}: материал и работа не дают графу «Всего».')
    _check_totals(estimate)


def _check_totals(estimate):
    """Each total is compared with the sum of its positions, or carries `reason` why it was not.

    A document may print several overall totals (without and with VAT): one that
    equals the sum of all positions settles the others, which are then only marked."""
    warnings, positions = estimate['warnings'], estimate['positions']
    everything = sum(p['amount']['total'] for p in positions)
    mismatches = []
    for total in estimate['totals']:
        printed = total.pop('printed', '')
        total.update(checked=False, reason=None)
        if total['amount'] is None:
            total['reason'] = (f'сумма итога «{printed}» не прочитана' if printed else
                               'в графе «Всего» у итога нет суммы')
        elif total['kind'] == 'subsection':
            total['reason'] = 'позиции подраздела в расчёте не выделены, итог подраздела со всем разделом не сверяется'
        elif total['kind'] == 'section' and not total['section']:
            total['reason'] = 'над итогом не найдено название раздела'
        else:
            members = [p['amount']['total'] for p in positions
                       if total['kind'] == 'overall' or p['section'] == total['section']]
            total['checked'] = abs(sum(members)-total['amount']) <= _TOLERANCE*max(1, len(members))
            if not total['checked']:
                mismatches.append((total, sum(members)))
        if total['reason']:
            warnings.append(f'{total["label"][:80]}: не сверено — {total["reason"]}.')
    overall = [t for t in estimate['totals'] if t['kind'] == 'overall']
    settled = any(t['checked'] for t in overall)
    for total, members in mismatches:
        if total['kind'] == 'overall' and settled:
            total['reason'] = 'с суммой позиций совпал другой общий итог документа, этот итог посчитан на иной основе'
            continue
        total['reason'] = f'сумма позиций {_figure(members)} не равна итогу {_figure(total["amount"])}'
        warnings.append(f'{total["label"][:80]}: {total["reason"]}.')
    if positions and not overall:
        warnings.append(f'В расчёте не найден общий итог («Всего» или «Итого» по расчёту): сумма позиций '
                        f'{_figure(everything)} не сверена с документом.')


def _transposed_revision(caption, contract, annex):
    """Recognize a single transposed letter pair only in the printed annex heading."""
    title = _ESTIMATE_TITLE.search(caption)
    if (not title or not annex or not contract or not contract.get('date')
            or not re.match(r' на завершение работ\b', caption[title.end():], re.I)):
        return None
    match = re.fullmatch(
        r'Приложение №\s*' + re.escape(annex) + r'\.? к Договору подряда №\s*(\S+) от (\d\d\.\d\d\.\d{4}) '
        r'в редакции Дополнительного осглашения №\s*(\d+) от (\d\d\.\d\d\.\d{4}) ',
        caption[:title.start()], re.I)
    if not match or _contract_number(match[1]) != contract['number'] or _date(match[2]) != contract['date']:
        return None
    day = _date(match[4])
    if day and day >= contract['date'] and match[3].strip('0'):
        return {'number': match[3], 'date': day}


def _estimate_meta(text):
    text = _space(text)
    annex = _ANNEX.search(text)
    edition = re.search(r'в\s+редакции\s+Дополнительного\s+соглашения\s+№\s*(\d+)\s+от\s+(' + _WHEN + ')', text, re.I)
    scope = next((kind for phrase, kind in _SCOPES if phrase in text.lower()), 'full')
    return {'annex': annex[1] if annex else None, 'scope': scope,
            'edition': {'number': edition[1], 'date': _date(edition[2])} if edition else None}


def _calendar(grid, first, page, bottom):
    """Dates of the day columns: the line of day numbers and the month headers above it.

    Header cells are often merged, so the numbers are read as words on one line,
    one per day column, not as cell texts."""
    columns = grid.columns[first:]
    if len(columns) < 8:
        return None, 'Столбцы дней графика не найдены.'
    digits = sorted((w for w in _words(page) if re.fullmatch(r'\d{1,2}', w[4])
                     and columns[0] <= (w[0]+w[2])/2 <= columns[-1] and (w[1]+w[3])/2 <= bottom),
                    key=lambda w: (w[1]+w[3])/2)
    lines, current = [], []
    for word in digits:
        if current and (word[1]+word[3])/2 - (current[-1][1]+current[-1][3])/2 > 1:
            lines.append(current)
            current = []
        current.append(word)
    if current:
        lines.append(current)
    line = max(lines, key=len, default=[])
    days = {}
    for word in line:
        days.setdefault(bisect.bisect(columns, (word[0]+word[2])/2)-1, []).append(int(word[4]))
    if len(days) != len(columns)-1 or any(len(v) != 1 for v in days.values()):
        return None, 'Строка с числами дней графика не найдена.'
    headers = sorted((x, value) for value, x in _month_words(page, grid.rows[0], bottom))
    segments = []
    for column in range(len(columns)-1):
        day = days[column][0]
        if not segments or day != segments[-1][-1][1]+1:
            segments.append([])
        segments[-1].append((first+column, day))
    if len(segments) != len(headers):
        return None, f'Месяцы графика не совпали с числами дней: месяцев {len(headers)}, отрезков дней {len(segments)}.'
    dates = {}
    for segment, (_, (month, year)) in zip(segments, headers):
        for column, day in segment:
            try:
                dates[column] = (dt.date(year, month, day),)*2
            except ValueError:
                return None, f'В шапке графика нет дня {day:02d}.{month:02d}.{year}.'
    return dates, None


def _month_words(page, top, bottom):
    words = sorted((w for w in _words(page) if top-30 <= (w[1]+w[3])/2 <= bottom),
                   key=lambda w: (w[5], w[6], w[7]))
    for i, word in enumerate(words):
        month = MONTHS.get(word[4].lower())
        if month:
            year = next((int(w[4]) for w in words[i+1:i+3] if re.fullmatch(r'20\d\d', w[4])), None)
            if year:
                yield (month, year), word[0]


def _sums(grid, header, rows, first, page_number, warnings):
    """Say that money printed in the ГПР is not read, rather than drop it: the plan stays even by days."""
    heads = [_space(cell) for cell in (grid.cells[header] if header is not None else []) if _MONEY_HEAD.search(cell)]
    codes = [_space(grid.cells[index][0]).rstrip('.') or 'без номера' for index in rows
             if any(_MONEY.search(cell) for cell in grid.cells[index][first:])]
    if not heads and not codes:
        return
    found = []
    if heads:
        found.append(f'в шапке графика есть графа «{heads[0][:60]}»')
    if codes:
        found.append('на диаграмме напечатаны суммы у строк ' + ', '.join(codes[:5]) + (' и других' if len(codes) > 5 else ''))
    warnings.append(f'Стр. {page_number}: {" и ".join(found)}. Помесячные суммы графика не прочитаны: план '
                    'разложен по дням строк равномерно.')


def _month_grid(page, number, schedule):
    """Retain the printed month cells for review. A coloured month supplies no day."""
    grid = _Grid(page)
    if len(grid.cells) < 3 or len(grid.cells) > 250 or len(grid.columns) < 7:
        return False
    header = grid.cells[0]
    duration = re.fullmatch(r'Длительность, месяц \((20\d\d)\s*-\s*(20\d\d)\)', header[3], re.I)
    if not duration or header[:3] != ['№ п/п', 'Наименование работ', '']:
        return False
    labels = [word.lower() for word in header[4:]]
    while labels and not labels[-1]:
        labels.pop()
    months = [MONTHS.get(word) for word in labels]
    if (not all(months) or not 2 <= len(months) <= 12
            or any(b != a % 12 + 1 for a,b in zip(months, months[1:]))
            or int(duration[2]) != int(duration[1]) + int(months[-1] < months[0])):
        return False
    periods = [f'{int(duration[1]) + int(m < months[0])}-{m:02d}' for m in months]
    last = 4 + len(periods)
    if 'Количество рабочих и ИТР' not in grid.cells[-1][:4]:
        return False
    fills = [(color, rect) for color, rect in _fills(page) if max(color)-min(color) > .15]
    if not fills or len(fills) > 2000:
        return False
    lines, warnings, colors = [], [], set()
    for i, row in enumerate(grid.cells[1:-1], 1):
        name = _space(' '.join(row[1:3]))
        if (row[0].rstrip('.') != str(i) or not name or not re.fullmatch('[1-9][0-9]?', row[3])
                or any(row[last:])):
            return False
        top, bottom = grid.band(i)
        marked = []
        for j, period in enumerate(periods, 4):
            left, right = grid.columns[j:j+2]
            hits = [(color, rect) for color, rect in fills
                    if rect.x0 < (left+right)/2 < rect.x1 and rect.y0 < (top+bottom)/2 < rect.y1]
            if not hits and not row[j]:
                continue
            if len(hits) != 1:
                return False
            color, rect = hits[0]
            if rect.x0 > left+1 or rect.x1 < right-1 or rect.y0 > top+1 or rect.y1 < bottom-1:
                return False
            colors.add(color)
            marked.append({'month': period, 'label': row[j]})
        if not marked or len(colors) > 1:
            return False
        line = dict(code=str(i), name=name, page=number, level=1, parent=None,
                    start=None, finish=None, bar=None, corrected=False,
                    cells={'start': None, 'finish': None}, dates_from={})
        line.update(month_cells=marked, duration_printed=int(row[3]), date_precision='month')
        lines.append(line)
        if len(marked) != int(row[3]):
            warnings.append(f'Строка {i}. Длительность по таблице — {row[3]} мес., '
                            f'выделено месяцев — {len(marked)}. Проверьте исходную полосу.')
    schedule.update(lines=lines, calendar_basis='month_review', month_columns=periods,
                    assumption='Показаны выделенные месяцы. Дни начала и окончания не указаны.')
    schedule['warnings'].extend(warnings)
    return True


def _daily_plan_page(page, page_number, schedule, contract, agreement):
    """Unnumbered operations with a day/month and a consecutive day index per column."""
    if not contract or not agreement or not contract.get('date') or not agreement.get('date'):
        return False
    grid = _Grid(page)
    if not grid.cells or len(grid.rows) < 2:
        return False
    edge = grid.rows[1] - 1
    bounds = _merge([x for x, top, bottom in grid.rules[1] if top < edge <= bottom])
    if not 6 <= len(bounds) <= 370:
        return False
    grid = _Grid(page, bounds, rules=grid.rules)
    if not grid.cells or grid.cells[0][:3] != ['Наименование работ', 'Ед.', 'Кол-во']:
        return False
    source = identity(page.get_text())
    if source['contract'] != contract or source['agreement'] != agreement:
        return False
    # The year is absent. Accept only a continuous axis anchored by the
    # contract's own date, including its printed day and month in column one.
    first = dt.date.fromisoformat(contract['date'])
    if not 0 <= (dt.date.fromisoformat(agreement['date']) - first).days < 365:
        return False
    if (dt.date.max - first).days < len(bounds)-5:
        return False
    dates = []
    for i, label in enumerate(grid.cells[0][3:]):
        day = first + dt.timedelta(days=i)
        if label != f'{day.day}.{day.month} {i+1}':
            return False
        dates.append(day)
    from decimal import Decimal
    lines, warnings, section = [], [], None
    def number(text):
        return Decimal(text.replace(',', '.')) if re.fullmatch(r'\d{1,12}(?:[.,]\d{1,8})?', text) else None

    for index, row in enumerate(grid.cells[1:], 1):
        name, unit, quantity = row[:3]
        if index == len(grid.cells)-1 and name.startswith('Генподрядчик Директор') and not unit and number(quantity) is None:
            break
        if name and not any(row[1:]):
            section = name
            continue
        volume = number(quantity)
        entries = [(day, number(text)) for day, text in zip(dates, row[3:]) if text]
        if not name or not unit or volume is None or any(value is None for _, value in entries):
            return False
        segments, previous = [], None
        for day, value in entries:
            if not value:
                continue
            if previous and day == previous + dt.timedelta(days=1):
                segments[-1]['finish'] = day.isoformat()
            else:
                segments.append({'start': day.isoformat(), 'finish': day.isoformat()})
            previous = day
        code = f'стр. {page_number}, ряд {index}'
        if sum(value for _, value in entries) != volume:
            warnings.append(f'{code}: сумма дневных значений отличается от графы количества. '
                            'Проверьте распределение по дням.')
        lines.append({'code': code, 'name': name, 'section': section, 'page': page_number,
                      'level': 1, 'parent': None, 'unit': unit, 'quantity': float(volume),
                      'start': segments[0]['start'] if segments else None,
                      'finish': segments[-1]['finish'] if segments else None,
                      'segments': segments, 'bar': None, 'corrected': False,
                      'daily_plan': {day.isoformat(): float(value) for day, value in entries},
                      'dates_from': {'start': 'daily_plan', 'finish': 'daily_plan'},
                      'cells': {'start': None, 'finish': None}})
    if not lines:
        return False
    schedule['lines'].extend(lines)
    schedule['warnings'].extend(warnings)
    schedule['warnings'].append(f'Стр. {page_number}: сроки взяты по дням с положительным плановым объёмом. '
                                'Год определён по совпадению первого дня с датой договора. '
                                'У работ нет номеров, указаны ряды таблицы.')
    return True


def _dated_line(code, name, page_number, start_text, finish_text, bar=None):
    start, finish = _date(start_text), _date(finish_text)
    line = {'code': code, 'name': name, 'start': start, 'finish': finish,
            'dates_from': {'start': 'cells', 'finish': 'cells'},
            'cells': {'start': start, 'finish': finish}, 'corrected': False,
            'bar': {'start': bar[0], 'finish': bar[1]} if bar else None,
            'level': code.count('.')+1, 'parent': code.rsplit('.', 1)[0] if '.' in code else None,
            'page': page_number}
    # A printed date the reader cannot take (a year of two figures) is kept as printed, never dropped.
    unread = {key: _space(text) for key, text, value in (('start', start_text, start), ('finish', finish_text, finish))
              if _space(text) and value is None}
    if unread:
        line['unread'] = unread
    return line


_DATED_COLUMNS = ['№ п/п', 'наименование работ', 'ед. изм', 'кол-во',
                  'срок начала работ', 'срок окончания работ']


def _quantity_schedule(page, page_number, schedule, previous=None):
    """Six explicit columns, no calendar. Footer rules need not belong to the table."""
    grid = _Grid(page)
    if len(grid.rows) < 2 or not grid.cells:
        return None
    edge = grid.rows[1] - 1
    bounds = _merge([x for x, top, bottom in grid.rules[1] if top < edge <= bottom])
    if len(bounds) != 7 or (previous and any(abs(a-b) > 2 for a, b in zip(previous, bounds))):
        return None
    grid = _Grid(page, bounds, rules=grid.rules)
    rows = grid.cells
    if not rows:
        return None
    if [_space(x).lower().rstrip('.') for x in rows[0]] == _DATED_COLUMNS:
        rows = rows[1:]
        if rows and rows[0] == list('123456'):
            rows = rows[1:]
    elif not previous or not _CODE.fullmatch(rows[0][0]) or not any(
            _date(row[4]) or _date(row[5]) for row in rows):
        return None
    else:
        # The printed page number can straddle the top border. A number
        # printed wholly inside the work name is part of the name.
        prefix = str(page_number) + ' '
        if rows[0][1].startswith(prefix) and any(
                w[4] == str(page_number) and w[1] < grid.rows[0] <= (w[1]+w[3])/2
                and bounds[1] < (w[0]+w[2])/2 < bounds[2] for w in grid.words):
            rows[0][1] = rows[0][1][len(prefix):]
    for number, name, unit, quantity, start, finish in rows:
        code = number.strip().rstrip('.')
        if not _CODE.fullmatch(code) or not name:
            schedule['warnings'].append(f'Стр. {page_number}: строка графика без номера или названия пропущена.')
            continue
        line = _dated_line(code, _space(name), page_number, start, finish)
        line.update(unit=_space(unit) or None, quantity=_amount(quantity))
        if quantity and line['quantity'] is None:
            line['quantity_text'] = quantity
            schedule['warnings'].append(f'Стр. {page_number}: у строки {code} количество «{quantity}» не прочитано.')
        if line['start'] and line['finish'] and line['finish'] < line['start']:
            schedule['warnings'].append(f'Стр. {page_number}: у строки {code} окончание раньше начала.')
        schedule['lines'].append(line)
    return bounds


def _schedule_page(page, page_number, schedule):
    lines, warnings = schedule['lines'], schedule['warnings']
    grid = _Grid(page)
    header = next((i for i, row in enumerate(grid.cells)
                   if 'наименование' in ' '.join(row[:2]).lower() and 'дата' in ' '.join(row[2:4]).lower()), None)
    if header is None:
        return False
    if len(grid.cells[header]) < 4:
        warnings.append(f'Стр. {page_number}: в таблице графика не хватает граф начала и окончания. '
                        'Сроки работ не прочитаны: нужен график с обеими графами дат.')
        return True
    dates, problem = _calendar(grid, 4, page, grid.rows[header+1])
    if problem:
        warnings.append(f'Стр. {page_number}: {problem} Полосы графика не прочитаны.')
    columns = grid.columns
    fills = _fills(page)
    _sums(grid, header, range(header+1, len(grid.cells)), 4, page_number, warnings)
    for index in range(header+1, len(grid.cells)):
        row = grid.cells[index]
        code, name = row[0].strip().rstrip('.'), _space(row[1])
        if not code and not name:
            continue
        if not _CODE.match(code):
            warnings.append(f'Стр. {page_number}: у строки графика «{name[:80]}» нет номера.')
            continue
        start, finish = _date(row[2]), _date(row[3])
        bar = _bar(grid, index, fills, columns, dates, body=grid.rows[header+1])
        line = {'code': code, 'name': name, 'start': start, 'finish': finish,
                'dates_from': {'start': 'cells', 'finish': 'cells'},
                'cells': {'start': start, 'finish': finish}, 'corrected': False,
                'bar': {'start': bar[0], 'finish': bar[1]} if bar else None,
                'level': code.count('.')+1, 'parent': code.rsplit('.', 1)[0] if '.' in code else None,
                'page': page_number}
        if bar:
            line['segments'] = _bar_segments(grid, index, fills, columns, dates, body=grid.rows[header+1])
        # A printed date the reader cannot take (a year of two figures) is kept as printed, never dropped.
        unread = {key: _space(text) for key, text, value in (('start', row[2], start), ('finish', row[3], finish))
                  if _space(text) and value is None}
        if unread:
            line['unread'] = unread
        lines.append(line)
        reversed_dates = bool(start and finish and finish < start)
        if bar and (reversed_dates or (start and _apart(start, bar[0]))
                    or (finish and _apart(finish, bar[1]))
                    or (finish or bar[1]) < (start or bar[0])):
            said = (f'в графах дат {_shown(start)} — {_shown(finish)}' if start and finish else
                    _cells(line['cells'], unread))
            problem = (f'окончание {_shown(finish)} раньше начала {_shown(start)}' if reversed_dates else
                       (f'{said}, а ' if said else '') + f'полоса на диаграмме идёт {_shown(bar[0])} — {_shown(bar[1])}')
            if unread:
                problem = _unread(unread) + '; ' + problem
            _correct(schedule, line, bar[0], bar[1], 'bar',
                     f'Стр. {page_number}: у строки {code} «{name[:60]}» {problem}. '
                     f'Взяты даты полосы: {_shown(bar[0])} — {_shown(bar[1])}.')
        elif bar and (start is None or finish is None):
            used = {'start': start or bar[0], 'finish': finish or bar[1]}
            basis = {key: 'cells' if line['cells'][key] else 'bar' for key in used}
            if unread:
                _correct(schedule, line, used['start'], used['finish'], basis,
                         f'Стр. {page_number}: у строки {code} «{name[:60]}» {_unread(unread)}. '
                         + ('Взята дата полосы: ' if len(unread) == 1 else 'Взяты даты полосы: ')
                         + ' — '.join(_shown(used[key]) for key in unread) + '.')
            else:
                line.update(used, dates_from=basis)
        elif reversed_dates:
            warnings.append(f'Стр. {page_number}: у строки {code} окончание {_shown(finish)} раньше начала '
                            f'{_shown(start)}, а полосы на диаграмме нет: исправить даты нечем.')
    return True


_WEEK = re.compile(r'(?<![\d.])(\d{1,2})\s*-\s*(\d{1,2})(?![\d.])')
_MONTH = re.compile(r'(янв|фев|мар|апр|ма[йя]|июн|июл|авг|сен|окт|ноя|дек)[а-яё]*\.?\s*((?:20)?\d{2})$', re.I)
_SHORT = {'янв': 1, 'фев': 2, 'мар': 3, 'апр': 4, 'май': 5, 'мая': 5, 'июн': 6, 'июл': 7, 'авг': 8, 'сен': 9,
          'окт': 10, 'ноя': 11, 'дек': 12}
WEEKS_ASSUMPTION = ('В графике нет граф с датами, только полосы по неделям: начало работы — первый день первой '
                    'закрашенной недели, окончание — последний день последней. Это допущение, а не даты графика.')

_CHART_DATE = re.compile(r'(?<!\d)(\d{1,2}\.\d{2}\.(?:\d{4}|\d{2}))(?!\d)')
CHART_DATES_ASSUMPTION = (
    'Отдельных граф начала и окончания нет. Границы полос прочитаны по первой и последней '
    'подписанной дате закрашенных столбцов. Точность — до отметок диаграммы; '
    'это оценка по графику, а не отдельно указанные даты начала и окончания работ.')
CHART_INTERVALS_ASSUMPTION = (
    'Отдельных граф начала и окончания нет. Начало работы — первый день первого закрашенного интервала, '
    'окончание — последний день последнего. Месяцы, годы и границы интервалов взяты из шапки диаграммы. '
    'Это оценка по полосам графика, а не отдельно указанные даты начала и окончания работ.')

RELATIVE_ASSUMPTION = ('В исходном ГПР указаны относительные недели или дни. Календарные даты рассчитываются '
                       'только от вручную указанной даты передачи площадки. Границы недель — оценка по '
                       'полосам, а юридический срок и условия начала работ проверяются отдельно.')

RELATIVE_INTERVAL_ASSUMPTION = ('В исходном ГПР указаны интервалы календарных дней от начала работ. '
    'Границы прочитаны из шапки и закрашенных ячеек. Календарные даты требуют подтверждённых оснований '
    'начала и установленного дня отсчёта шкалы. Условия договора и переносы сроков проверяются отдельно.')
RELATIVE_ORIGIN_NOTE = ('В ГПР указаны разные основания начала закупки и СМР; общий день отсчёта календарной '
    'шкалы не установлен. Показаны относительные дни. Для календарных сроков нужно уточнить базу шкалы.')


def relative_interval_cache(schedule):
    """Only this new interval format or a wholly unread legacy weekly chart."""
    return isinstance(schedule,dict) and ('relative_interval_reader_version' in schedule or
        schedule.get('assumption') == RELATIVE_INTERVAL_ASSUMPTION or
        schedule.get('assumption') == WEEKS_ASSUMPTION and bool(schedule.get('lines')) and
        all(not line.get('start') and not line.get('finish') and not line.get('bar')
            for line in schedule['lines']))


def _relative_day_intervals(page, words):
    """Explicit ordinal day ranges, never a guessed month or a missing date."""
    across, down = _rules(page)
    grouped = {}
    for word in words:
        grouped.setdefault(word[5:7], []).append(word)
    captions = [row for row in grouped.values() if re.fullmatch(
        r'календарные\s+дни\s+с\s+даты\s+начала\s+работ',
        _space(' '.join(w[4] for w in sorted(row, key=lambda w: w[0]))), re.I)]
    if not captions:
        return None
    if len(captions) != 1:
        return False
    caption = captions[0]
    caption_bottom = max(w[3] for w in caption)
    candidates = [w for w in words if caption_bottom <= w[1] <= caption_bottom+35
                  and re.fullmatch(r'\d{1,4}\s*[-–—]\s*\d{1,4}', w[4])]
    if len(candidates) < 2:
        return False
    bands = {}
    for word in candidates:
        bands.setdefault(round((word[1]+word[3])/2/8), []).append(word)
    if len(bands) != 1:
        return False
    row = sorted(next(iter(bands.values())), key=lambda w: w[0])
    top, bottom = min(w[1] for w in row), max(w[3] for w in row)
    centers = [(w[0]+w[2])/2 for w in row]
    borders = [(x0,x1) for y,x0,x1 in across if caption_bottom-1 <= y <= top+1
               and x0 < centers[0] and x1 > centers[-1]]
    if not borders:
        return False
    left, right = min(borders, key=lambda pair: pair[1]-pair[0])
    if min(w[0] for w in caption) < left-1 or max(w[2] for w in caption) > right+1:
        return False
    mid = (top+bottom)/2
    bounds = _merge([x for x,y0,y1 in down if y0 <= mid <= y1 and left-1 <= x <= right+1]+[left,right])
    if len(bounds) != len(row)+1:
        return False  # An empty/malformed physical calendar column stays unknown.
    spans, labels = [], []
    for index,(x0,x1) in enumerate(zip(bounds,bounds[1:])):
        cell = sorted([w for w in words if top-1 <= (w[1]+w[3])/2 <= bottom+1
                       and x0 <= (w[0]+w[2])/2 < x1], key=lambda w: w[0])
        literal = _space(' '.join(w[4] for w in cell))
        match = re.fullmatch(r'(\d{1,4})\s*[-–—]\s*(\d{1,4})', literal)
        if not match:
            return False
        begin,end = map(int, match.groups())
        if begin != (spans[-1][1]+1 if spans else 1) or end < begin or end > 3660:
            return False
        spans.append((begin,end,literal))
        labels.append((index+1,(x0+x1)/2,top,bottom))
    return labels,spans,bounds


def _relative_start_conditions(page, page_number):
    conditions = []
    for text in page.get_text().splitlines():
        quote = _space(text)
        if re.fullmatch(r'Срок начала строительно[-–]монтажных Работ:\s*дата подписания Сторонами '
                        r'Акта приема[-–]передачи строительной площадки', quote, re.I):
            conditions.append({'kind':'signed_site_handover','field':'handover_date',
                               'quote':quote,'source':{'page':page_number}})
        if re.fullmatch(r'Начало приобретения оборудования и материалов\s*[-–—]\s*'
                        r'дата оплаты аванса по Договору', quote, re.I):
            conditions.append({'kind':'paid_advance','field':'advance_date',
                               'quote':quote,'source':{'page':page_number}})
    return conditions


def _relative_page(page, page_number, schedule):
    """Ordinal week/day bars, including PDFs whose outer borders are not drawn.

    Read physical coloured cells, not the printed duration or a continuous
    envelope. A resource row retains its own label and category; a combined
    «рабочих и ИТР» number is never silently split into two populations.
    """
    words, grid = _words(page), _Grid(page)
    intervals = _relative_day_intervals(page, words)
    if intervals is False:
        return False
    unit_re = re.compile(r'^(?:недел[яиь]|день|дня|дней)$', re.I)
    groups = {}
    for word in words:
        if unit_re.fullmatch(word[4]):
            peers = [w for w in words if w[5:7] == word[5:7] and re.fullmatch(r'\d{1,3}', w[4])]
            if len(peers) == 1:
                groups.setdefault(('week' if word[4].lower().startswith('недел') else 'day',
                                   round((word[1]+word[3])/2 / 8)), []).append(
                    (int(peers[0][4]), (word[0]+word[2])/2, min(word[1], peers[0][1]),
                     max(word[3], peers[0][3])))
    if intervals:
        labels, spans, bounds = intervals
        unit = 'day'
    else:
        labels = max(groups.values(), key=len, default=[])
        labels.sort(key=lambda value: value[1])
        if len(labels) < 2 or [n for n, *_ in labels] != list(range(1, len(labels)+1)):
            return False
        unit = next(key[0] for key, value in groups.items() if value is labels)
        spans = [(i*(7 if unit == 'week' else 1)+1,(i+1)*(7 if unit == 'week' else 1),
                  f'{i+1} '+('неделя' if unit == 'week' else 'день')) for i in range(len(labels))]
    step = 7 if unit == 'week' else 1
    top, header_bottom = min(v[2] for v in labels), max(v[3] for v in labels)
    across, down = _rules(page)
    # Rules between adjacent centres are authoritative. Page-wide EDO rules
    # outside the table cannot become an extra calendar column.
    centers = [v[1] for v in labels]
    if intervals:
        first,last = bounds[0],bounds[-1]
    else:
        bounds = []
        for left, right in zip(centers, centers[1:]):
            found = [x for x, y0, y1 in down if left < x < right and y0 <= header_bottom and y1 >= top]
            bounds.append(min(found, key=lambda x: abs(x-(left+right)/2)) if found else (left+right)/2)
        first = max((x for x, y0, y1 in down if x < centers[0] and y0 <= header_bottom and y1 >= top),
                    default=centers[0]-(bounds[0]-centers[0]))
        ends = [x1 for y, x0, x1 in across if header_bottom <= y <= header_bottom+80
                and x0 < first and x1 > centers[-1]]
        last = min(ends) if ends else centers[-1]+(centers[-1]-bounds[-1])
        bounds = [first, *bounds, last]
    codes = sorted((w for w in words if _CODE.fullmatch(w[4]) and (intervals or w[4].endswith('.'))
                    and w[2] < first and w[1] >= header_bottom), key=lambda w: w[1])
    if not codes and not intervals and unit == 'week':
        # Bare row numbers are ambiguous with quantities and durations.
        # Require a labelled, physically separated index column.
        header = sorted((w for w in words if top <= (w[1]+w[3])/2 <= header_bottom
                         and w[2] <= first), key=lambda w: w[0])
        if [w[4].lower() for w in header[:4]] == ['№', 'п/п', 'наименование', 'работ']:
            borders = [x for x, y0, y1 in down if header[1][2] <= x < header[2][0]
                       and y0 <= header[0][1] and y1 >= header[0][3]]
            if borders and any(w[4].lower().startswith('длительн') for w in header):
                left, right = header[0][0]-2, min(borders)
                candidates = sorted((w for w in words if w[1] >= header_bottom
                                     and left <= w[0] and w[2] < right and w[4].isdigit()),
                                    key=lambda w: w[1])
                if len(candidates) >= 2 and all(w[4] == str(i) for i, w in enumerate(candidates, 1)):
                    codes = candidates
                    # A thick bottom border above the personnel row may be
                    # a black rectangle rather than a stroked horizontal rule.
                    across = [*across, *((rect.y0, rect.x0, rect.x1) for colour, rect in _fills(page)
                              if max(colour) == 0 and rect.height <= 3 and rect.x0 <= left
                              and rect.x1 >= centers[-1])]
    if not codes:
        return False
    code_x = min(w[0] for w in codes)
    if intervals:
        code_right = min((x for x,y0,y1 in down if code_x < x < first and y0 <= top <= y1),default=first)
        table_bottom = max((y for y,x0,x1 in across if x0 <= code_x <= x1 and x1 >= last-1),default=header_bottom)
        codes = [w for w in codes if w[2] < code_right and w[3] <= table_bottom+1]
        if not codes:
            return False
    # A name column ends before duration. Only its actual header rules are
    # considered, so stray vertical strokes through text do not truncate names.
    duration_words = [w for w in words if re.search(r'длительн', w[4], re.I)
                      and w[2] <= first+1 and w[1] < header_bottom]
    duration_left = min((w[0] for w in duration_words), default=first)
    name_right = max((x for x, y0, y1 in down if x < duration_left and x > code_x
                      and y0 <= header_bottom and y1 >= top), default=duration_left)
    if intervals:
        name_right = first
    fills = _fills(page)
    columns = [{'period': i+1, 'label': literal, 'start_day': begin, 'finish_day': end}
               for i,(begin,end,literal) in enumerate(spans)]
    start_conditions = _relative_start_conditions(page,page_number) if intervals else []
    conditions = {c['kind']:c for c in start_conditions}
    lines = []
    for index, code in enumerate(codes):
        cy = (code[1]+code[3])/2
        row_ends = [y for y, x0, x1 in across if x0 <= code_x+5 <= x1 and y > cy]
        bottom = min(row_ends, default=(codes[index+1][1] if index+1 < len(codes) else code[3]+2))
        row_starts = [y for y, x0, x1 in across if x0 <= code_x+5 <= x1 and header_bottom <= y < cy]
        row_top = max(row_starts, default=header_bottom)
        row_words = [w for w in words if row_top <= (w[1]+w[3])/2 < bottom]
        name = _space(' '.join(w[4] for w in sorted(row_words, key=lambda w: (w[1], w[0]))
                               if code[2]+2 < (w[0]+w[2])/2 < name_right))
        if not name:
            continue
        if intervals and re.search(r'количество|численность',name,re.I) and re.search(r'рабоч|итр',name,re.I):
            continue
        marked = sorted((max(first, rect.x0), min(last, rect.x1)) for colour, rect in fills
                        if min(colour) < .97 and rect.y0-.6 <= cy <= rect.y1+.6
                        and rect.x0 >= first-1 and rect.x1 <= last+2)
        def offset(x):
            near = min(bounds, key=lambda bound: abs(bound-x))
            x = near if abs(near-x) <= 1 else x
            for i, (left, right) in enumerate(zip(bounds, bounds[1:])):
                if x <= right:
                    begin,end,_ = spans[i]
                    return round(begin-1+(x-left)/(right-left)*(end-begin+1), 6)
            return spans[-1][1]
        segments = []
        for left, right in marked:
            begin, end = offset(left), offset(right)
            if end <= begin:
                continue
            if segments and begin <= segments[-1]['end_offset']+.01:
                segments[-1]['end_offset'] = max(end, segments[-1]['end_offset'])
            else:
                segments.append({'start_offset': begin, 'end_offset': end})
        for segment in segments:
            segment.update(start_day=floor(segment['start_offset'])+1, finish_day=ceil(segment['end_offset']))
        duration = [w[4] for w in row_words if name_right <= (w[0]+w[2])/2 < first
                    and re.fullmatch(r'\d+(?:[.,]\d+)?', w[4])]
        number = code[4].rstrip('.')
        lines.append({'code': number, 'name': name, 'start': None, 'finish': None, 'bar': None,
                      'cells': {'start': None, 'finish': None}, 'corrected': False,
                      'dates_from': {'start': 'relative_bar', 'finish': 'relative_bar'},
                      'relative_segments': segments, 'relative_unit': unit,
                      'duration_printed': _amount(duration[0]) if len(duration) == 1 else None,
                      'level': number.count('.')+1, 'parent': number.rsplit('.', 1)[0] if '.' in number else None,
                      'page': page_number, 'source': {'page': page_number, 'row': index+1}})
        if intervals:
            procurement = bool(re.search(r'^приобретени[ея]\s+оборудования\s+и\s+материалов',name,re.I))
            condition = conditions.get('paid_advance' if procurement else 'signed_site_handover')
            lines[-1]['relative_anchor_kind'] = condition['kind'] if condition else 'unknown'
            lines[-1]['relative_anchor_source'] = condition if condition else None
    if not lines:
        return False
    schedule.update(calendar_basis='relative', relative_unit=unit, columns=columns, assumption=RELATIVE_ASSUMPTION)
    if intervals:
        by_code = {line['code']:line for line in lines}
        for line in lines:
            prefix = line['code']
            line['parent'] = None
            while '.' in prefix:
                prefix = prefix.rsplit('.',1)[0]
                if prefix in by_code and not by_code[prefix]['relative_segments']:
                    line['parent'] = prefix
                    break
        schedule.update(assumption=RELATIVE_INTERVAL_ASSUMPTION,start_conditions=start_conditions,
                        relative_interval_reader_version=RELATIVE_GPR_READER_VERSION)
        if len(conditions)>1:
            schedule.update(relative_origin_required=True,relative_origin_note=RELATIVE_ORIGIN_NOTE)
    schedule['lines'].extend(lines)
    schedule['warnings'].append(schedule['assumption'])
    # Resource values are read in their own printed row, not inferred from bars.
    resource_labels = [w for w in words if re.search(r'количество|численность', w[4], re.I)
                       and w[1] >= codes[-1][1]]
    resources = schedule.setdefault('resources', [])
    for label in resource_labels:
        same = [w for w in words if w[5:7] == label[5:7]]
        title = _space(' '.join(w[4] for w in same))
        if not re.search(r'рабоч|итр|персонал|человек', title, re.I):
            continue
        cy = (label[1]+label[3])/2
        values = []
        for i in range(len(labels)):
            found = [w[4] for w in words if abs((w[1]+w[3])/2-cy) <= 8 and
                     bounds[i] <= (w[0]+w[2])/2 < bounds[i+1] and re.fullmatch(r'\d+', w[4])]
            values.append({'period': i+1, 'value': int(found[0]) if len(found) == 1 else None})
        resources.append({'name': title, 'category': 'workers_and_itr' if re.search(r'рабоч', title, re.I)
                          and re.search(r'итр', title, re.I) else 'itr' if re.search(r'итр', title, re.I) else 'workers',
                          'values': values, 'period_basis': 'relative_explicit_period',
                          'source': {'page': page_number}})
    return True


def _dated_bar_page(page, page_number, schedule):
    """A chart with number/name, optional unit/volume, and labelled calendar columns.

    Rebuild the column bounds from the labelled header: a stray rule through
    the name and the signature's right border are not extra data columns.
    Dates are source labels: either point bounds or explicitly printed ranges.
    """
    across, down = _rules(page)
    grid = _Grid(page)
    # Find the header's lower edge over its printed name column first. A
    # footer frame can otherwise split even the metadata labels or move the
    # page-wide grid's left edge before we recognise the header at all.
    for word in _words(page):
        if not word[4].lower().startswith('наименован'):
            continue
        x, y = (word[0]+word[2])/2, (word[1]+word[3])/2
        below = [edge for edge, left, right in across if edge > y and left <= x <= right]
        if not below:
            continue
        edge = min(below)
        columns = _merge([x for x,y0,y1 in down if y0 < edge-1 <= y1])
        candidate = _Grid(page, columns) if len(columns) >= 3 else None
        if candidate and any(len(row) > 1 and _space(row[0]).startswith('№')
                             and _space(row[1]).lower().startswith('наименован')
                             for row in candidate.cells):
            grid = candidate
            break
    for header, row in enumerate(grid.cells):
        filled = [(i, _space(cell)) for i, cell in enumerate(row) if _space(cell)]
        if (len(filled) < 3 or not filled[0][1].startswith('№')
                or not filled[1][1].lower().startswith('наименован')):
            continue
        metadata = (len(filled) >= 5 and filled[2][1].lower().startswith('ед')
                    and filled[3][1].lower().replace('ё', 'е').startswith(('объем', 'кол')))
        first = 4 if metadata else 2
        dated = any(_CHART_DATE.search(cell) for _, cell in filled[first:])
        if not dated and not any(_WEEK.search(cell) for _, cell in filled[first:]):
            continue
        # Keep every physical calendar column, including one without a label.
        # Only the labelled metadata columns may merge stray rules through text.
        # The table's horizontal border excludes a separate signature border.
        first_calendar = filled[first-1][0]+1
        top, bottom = grid.band(header)
        segments = sorted((x0, x1) for y, x0, x1 in across
                          if abs(y-top) <= 1 or abs(y-bottom) <= 1)
        right = grid.columns[0]
        for x0, x1 in segments:
            if x0 <= right+1:
                right = max(right, x1)
        if right <= grid.columns[first_calendar]:
            # With no usable border keep the physical grid; an unread label
            # then makes dates unknown rather than removing calendar columns.
            right = grid.columns[-1]
        # A footer/signature frame can cross the calendar horizontally but
        # does not divide its header. Only rules reaching the header's lower
        # edge can bound calendar columns, including a column with no label.
        physical = [x for x,y0,y1 in down if y0 < bottom-1 <= y1
                    and grid.columns[0]-1 <= x <= right+1]
        right = _chart_right_border(page, right, bottom)
        physical = _merge(physical + [right])
        if len(physical) < first+2:
            continue
        header_grid = _Grid(page, physical)
        labelled = [(i, _space(cell)) for i, cell in enumerate(header_grid.cells[header])
                    if _space(cell)]
        if len(labelled) < first+1:
            continue
        calendar_left = physical[labelled[first-1][0]+1]
        if first == 2:
            # A signature frame below the body can cross both the name and
            # calendar in the page-wide grid. Only rules reaching the header
            # edge belong to this header. Printed column ordinals locate the
            # end of a merged name even when an early date label is missing.
            ordinal = [(i,_space(cell)) for i,cell in enumerate(header_grid.cells[header+1])
                       if _space(cell)] if header+1 < len(header_grid.cells) else []
            numbered = len(ordinal) >= 3 and [v for _,v in ordinal] == [str(i+1) for i in range(len(ordinal))]
            calendar_left = physical[ordinal[2][0]] if numbered else physical[2]
        bounds = [physical[i] for i,_ in labelled[:first]] + [x for x in physical if x >= calendar_left]
        grid = _Grid(page, bounds)
        row = grid.cells[header]
        # A narrow duration header can wrap inside a word. Never skip
        # an unnamed column, even when every other date is readable.
        if (dated and first == 2 and len(row) >= 5
                and re.sub(r"\s+", "", row[2]).lower() == "длительность,недель"):
            first = 3
        calendar = list(range(first,len(bounds)-1))
        assumption = CHART_DATES_ASSUMPTION if dated else CHART_INTERVALS_ASSUMPTION
        if dated:
            # Keep the physical notes column for alignment on continuation pages.
            # Only an explicitly labelled final column can be outside the calendar.
            notes = len(calendar) > 1 and _space(row[-1]).lower() == 'примечание'
            if notes:
                calendar.pop()
            marks = [_CHART_DATE.findall(_space(row[i])) for i in calendar]
            dates, problem = {}, None
            previous = None
            for column, found in enumerate(marks, first):
                if len(found) != 1:
                    problem = 'В шапке графика не прочитана дата календарного столбца.'
                    break
                try:
                    text = found[0]
                    day = dt.datetime.strptime(text, '%d.%m.%Y' if len(text.rsplit('.', 1)[1]) == 4
                                                else '%d.%m.%y').date()
                except ValueError:
                    problem = 'В шапке графика есть недопустимая календарная дата.'
                    break
                if previous is not None and day <= previous:
                    problem = 'Подписанные даты графика не возрастают слева направо.'
                    break
                dates[column] = (day, day)
                previous = day
        else:
            dates, problem = _weeks(_Grid(page, bounds), header, first, page)
        if problem:
            schedule['warnings'].append(f'Стр. {page_number}: {problem} Сроки полос не прочитаны.')
        schedule['warnings'].append(assumption)
        layout = {'bounds': bounds, 'first': first, 'dates': None if problem else dates,
                  'page': page_number, 'body_row': header+1,
                  'assumption': assumption, 'date_precision': 'chart_marks' if dated else 'chart_intervals',
                  'metadata': metadata}
        if dated and notes and header+1 < len(grid.cells):
            # A notes column may retain its old ordinal after columns were hidden.
            ordinal = grid.cells[header+1]
            if (re.fullmatch(r'\d{1,5}', _space(ordinal[-1])) and int(_space(ordinal[-1])) >= len(ordinal)
                    and all(_space(cell) == str(i+1) for i, cell in enumerate(ordinal[:-1]))):
                layout['body_row'] += 1
        return _weekly_page(page, page_number, schedule, layout)
    return None


def _weekly_header(grid):
    """Header of a chart by weeks: «№», «Наименование», «Примечание», then a column per week («5-11»).

    Returns the row, the rules bounding those columns (a stray rule inside the
    name column joins it) and the index of the first week column."""
    for index, row in enumerate(grid.cells):
        filled = [(column, _space(cell)) for column, cell in enumerate(row) if _space(cell)]
        if len(filled) < 5 or not filled[0][1].startswith('№') or \
                not filled[1][1].lower().startswith('наименован') or not _WEEK.search(filled[-1][1]):
            continue
        first = next((i for i, (_, cell) in enumerate(filled) if _WEEK.search(cell)), None)
        if first not in (2, 3):
            continue
        bounds = [grid.columns[column] for column, _ in filled] + [grid.columns[filled[-1][0]+1]]
        return index, bounds, first
    return None, None, None


def _weeks(grid, header, first, page):
    """First and last day of each week column, by the month headers over them.

    The days of the weeks start again in each month; a month header stands over
    its own weeks, so months hidden from the chart are not counted."""
    columns = grid.columns
    weeks = []
    for column in range(first, len(columns)-1):
        found = _WEEK.findall(grid.cells[header][column])
        if not found:
            return None, f'У столбца графика {column-first+1} нет недели в шапке.'
        if len(found) != 1:
            return None, f'У столбца графика {column-first+1} несколько интервалов в шапке.'
        weeks.append((column, int(found[0][0]), int(found[0][1])))
    top, bottom = grid.band(header)
    months = []
    words = _words(page)
    for index, word in enumerate(words):
        x, y = (word[0]+word[2])/2, (word[1]+word[3])/2
        month = _MONTH.fullmatch(word[4])
        if not (top-30 <= y <= bottom and columns[first] <= x <= columns[-1]):
            continue
        if month:
            year = int(month[2])
            months.append((x, _SHORT[month[1].lower()], year+2000 if year < 100 else year, month[0]))
        elif word[4].lower() in MONTHS:
            # A separately printed year belongs to this label's own text line.
            # An undated month must not borrow the next month's year.
            year = next((w for w in words[index+1:index+2]
                         if w[5:7] == word[5:7] and re.fullmatch(r'20\d\d', w[4])), None)
            if year:
                months.append((x, MONTHS[word[4].lower()], int(year[4]), word[4]+' '+year[4]))
    months.sort()
    segments = []
    for week in weeks:
        if not segments or week[1] <= segments[-1][-1][2]:
            segments.append([])
        segments[-1].append(week)
    if len(segments) != len(months):
        return None, f'Месяцы графика не совпали с неделями: месяцев {len(months)}, отрезков недель {len(segments)}.'
    dates = {}
    previous = None
    for segment, (x, number, year, label) in zip(segments, months):
        if not columns[segment[0][0]] - 2 <= x <= columns[segment[-1][0]+1] + 2:
            return None, f'Месяц «{label}» в шапке графика стоит не над своими неделями.'
        for column, start, finish in segment:
            try:
                dates[column] = (dt.date(year, number, start), dt.date(year, number, finish))
            except ValueError:
                return None, f'В шапке графика нет недели {start}-{finish} в месяце {number:02d}.{year}.'
            begin, end = dates[column]
            if end < begin or previous is not None and begin <= previous:
                return None, 'Подписанные интервалы графика не возрастают слева направо.'
            previous = end
    return dates, None


def _weekly_page(page, page_number, schedule, layout=None):
    """A chart by weeks without date cells, its first page or (with `layout`) a page continuing it.

    A line takes the dates of its bars (WEEKS_ASSUMPTION). A numbered line with
    a bar is a work even when deeper lines are numbered under it (4.1 and
    4.1.1 are two works of the estimate); its heading is the nearest line above
    it by the numbering that has no bar. A line without a number is the title
    of the following lines («Корпус 1 этаж 1-9»), or a total that is skipped."""
    lines, warnings = schedule['lines'], schedule['warnings']
    if layout is None:
        grid = _Grid(page)
        header, bounds, first = _weekly_header(grid)
        if header is None:
            return None
        grid = _Grid(page, bounds)
        dates, problem = _weeks(grid, header, first, page)
        if problem:
            warnings.append(f'Стр. {page_number}: {problem} Полосы графика не прочитаны.')
        layout = {'bounds': bounds, 'first': first, 'dates': dates}
        rows = range(header+1, len(grid.cells))
    else:
        grid = _Grid(page, layout['bounds'])
        rows = range(layout.get('body_row', 0) if layout.get('page') == page_number else 0, len(grid.cells))
    body = grid.rows[rows.start] if rows else 0.0
    schedule['assumption'] = layout.get('assumption') or WEEKS_ASSUMPTION
    first, fills = layout['first'], _fills(page)
    _sums(grid, rows.start - 1 if rows.start else None, rows, first, page_number, warnings)
    by_code = {line['code']: line for line in lines}
    for index in rows:
        row = grid.cells[index]
        if all(_space(cell) == str(i+1) for i, cell in enumerate(row)):
            continue  # Printed column numbers are not a work with code1 and name2.
        code, name = re.sub(r'\s+', '', row[0]).rstrip('.'), _space(row[1])
        if code.startswith('№') and name.lower().startswith('наименован'):
            continue  # A continuation can repeat the same labelled header.
        if not code:
            # A merged heading can start in the name or in the calendar.
            # Its number must agree with the following work (checked below).
            if layout.get('metadata') and any(row[2:]):
                title = _space(' '.join(row[1:]))
                heading = re.fullmatch(r'(?:Прил\s+\d+(?:\.\d+)*\s+)?Раздел\s+(\d+)\.\s+.+', title)
                if not heading and not name:
                    heading = re.fullmatch(r'(\d+)\.\s+.+:', title)
                if heading:
                    middle = sum(grid.band(index)) / 2
                    divided = any(grid.columns[1]+1 < x < grid.columns[-1]-1 and y0 < middle < y1
                                  for x, y0, y1 in grid.rules[1])
                    if divided:
                        layout.pop('section_prefix', None)
                        schedule['section'] = None
                    else:
                        layout['section_prefix'] = heading[1] + '.'
                        schedule['section'] = title
                    continue
            if not name:
                continue
            layout.pop('section_prefix', None)
            # A total closes its building: lines after it are not of that building until the next title.
            schedule['section'] = None if name.lower().startswith(_TOTALS) else name
            continue
        if not _CODE.match(code):
            warnings.append(f'Стр. {page_number}: у строки графика «{name[:80]}» нет номера.')
            continue
        if 'section_prefix' in layout and not code.startswith(layout['section_prefix']):
            layout.pop('section_prefix')
            schedule['section'] = None
        bar = _bar(grid, index, fills, grid.columns, layout['dates'], first, body)
        if first == 2 and not bar and any(
                re.sub(r'\s+', '', later[0]).startswith(code+'.') for later in grid.cells[index+1:]):
            top,bottom = grid.band(index)
            middle = (top+bottom)/2
            _,verticals = _rules(page)
            if not any(grid.columns[1]+1 < x < grid.columns[-1]-1 and y0 < middle < y1
                       for x,y0,y1 in verticals):
                # A source group title can span the name and calendar. Its
                # words beyond the name border are still part of that title.
                name = _space(' '.join(row[1:]))
                row = [row[0],name]+['']*(len(row)-2)
        if _resource_row(schedule, row, name, page_number, index, layout):
            continue
        parent, prefix = None, code
        while '.' in prefix:
            prefix = prefix.rsplit('.', 1)[0]
            parent = parent or prefix
            if prefix in by_code and not by_code[prefix]['bar']:
                parent = prefix
                break
        line = {'code': code, 'name': name, 'start': bar and bar[0], 'finish': bar and bar[1],
                'dates_from': {'start': 'bar', 'finish': 'bar'}, 'cells': {'start': None, 'finish': None},
                'corrected': False,
                'bar': {'start': bar[0], 'finish': bar[1]} if bar else None,
                'level': code.count('.')+1, 'parent': parent, 'section': schedule.get('section'),
                'page': page_number}
        if bar:
            line['segments'] = _bar_segments(grid, index, fills, grid.columns, layout['dates'], first, body)
        if layout.get('date_precision'):
            line['date_precision'] = layout['date_precision']
        if layout.get('metadata'):
            line.update(unit=_space(row[2]) or None, quantity=_amount(row[3]))
            if _space(row[3]) and line['quantity'] is None:
                line['quantity_text'] = _space(row[3])
                warnings.append(f'Стр. {page_number}: у строки {code} количество «{line["quantity_text"]}» не прочитано.')
        for column in range(first,len(row)):
            literal = _space(row[column])
            count = re.fullmatch(r'(\d+)\s*[-–—]\s*(\d+)\s*чел\.?',literal,re.I)
            if not count or int(count[1]) > int(count[2]):
                continue
            period = (layout.get('dates') or {}).get(column)
            schedule.setdefault('personnel_annotations',[]).append({
                'literal':literal,'minimum':int(count[1]),'maximum':int(count[2]),
                'category':'people_unspecified','scope':'one_operation_period_unallocated',
                'operation':code,'name':name,'section':schedule.get('section'),
                'start':period[0].isoformat() if period else None,
                'finish':period[1].isoformat() if period else None,
                'source':{'page':page_number,'row':index+1,'column':column+1,
                    'bbox':[grid.columns[column],grid.rows[index],grid.columns[column+1],grid.rows[index+1]]}})
        lines.append(line)
        by_code.setdefault(code, line)
    return layout


def _resource_row(schedule, row, name, page_number, row_index, layout):
    """Resource observations retain literal ticks, ranges and missing cells.

    A preceding work heading is a scope hint, never proof that an object-wide
    ITR row belongs to that work alone. Repeated resource rows remain separate.
    """
    itr = bool(re.search(r'\bитр\b|инженерно[-\s]техническ', name, re.I))
    workers = bool(re.search(r'рабочи[хе]|монтажник[иов]*', name, re.I))
    if not (itr or workers) or not layout.get('dates'):
        return False
    metadata = ' '.join(row[2:layout['first']])
    if not re.search(r'чел|количеств|численност', name+' '+metadata, re.I):
        return False
    category = 'workers_and_itr' if itr and workers else 'itr' if itr else 'workers'
    columns = []
    values = []
    for period, (column, (begin, end)) in enumerate(sorted(layout['dates'].items()), 1):
        raw = _space(row[column]) if column < len(row) else ''
        ranged = re.fullmatch(r'(\d+(?:[.,]\d+)?)\s*[-–—]\s*(\d+(?:[.,]\d+)?)', raw)
        value = ({'min': _amount(ranged[1]), 'max': _amount(ranged[2]), 'raw': raw} if ranged else
                 _amount(raw) if raw else None)
        columns.append({'period': period, 'label': begin.strftime('%d.%m.%Y'),
                        'start': begin.isoformat(), 'finish': end.isoformat()})
        values.append({'period': period, 'value': value, 'raw': raw, 'value_present': bool(raw),
                       'start': begin.isoformat(), 'finish': end.isoformat()})
    if category == 'workers_and_itr' and not any(v['value_present'] for v in values) and not re.search(r'чел', name, re.I):
        schedule.setdefault('resource_headings', []).append({'name': name, 'source': {'page': page_number, 'row': row_index+1}})
        return True
    schedule.setdefault('columns', columns)
    schedule.setdefault('resources', []).append({'name': name, 'category': category, 'values': values,
        'period_basis': 'literal_date' if all(c['start'] == c['finish'] for c in columns) else 'explicit_interval',
        'scope': None, 'scope_hint': schedule.get('section'), 'scope_state': 'requires_confirmation',
        'source': {'page': page_number, 'row': row_index+1}})
    return True


def _apart(cell, bar):
    return abs((dt.date.fromisoformat(cell)-dt.date.fromisoformat(bar)).days) > 1


def _cells(cells, unread):
    """What the date cells of a line hold; an unread date is named by _unread, an empty cell as empty."""
    named = {'start': 'начала', 'finish': 'окончания'}
    said = [f'в графе {named[key]} {_shown(cells[key])}' if cells[key] else f'в графе {named[key]} даты нет'
            for key in ('start', 'finish') if key not in unread]
    return ', '.join(said)


def _unread(unread):
    """The printed dates the reader could not take, named with their text."""
    named = {'start': 'начала', 'finish': 'окончания'}
    if len(unread) == 1:
        ((key, text),) = unread.items()
        return f'дата {named[key]} «{text}» не прочитана: нужна запись вида 01.02.2026'
    return (f'даты начала «{unread["start"]}» и окончания «{unread["finish"]}» не прочитаны: '
            'нужна запись вида 01.02.2026')


def _correct(schedule, line, start, finish, basis, text):
    """Dates of the source replaced by the chart bar or by the works' span.

    The owner chose correction over a bare warning; the original cells stay on
    the line and the correction is listed apart, to be shown in red. `basis` is
    'bar' or 'works', or a mapping of each date to where it came from."""
    dates_from = basis if isinstance(basis, dict) else {'start': basis, 'finish': basis}
    line.update(start=start, finish=finish, dates_from=dates_from, corrected=True)
    replaced = next(value for value in dates_from.values() if value != 'cells')
    record = next((item for item in schedule['corrections'] if item['code'] == line['code']), None)
    if record is None:
        schedule['corrections'].append({'code': line['code'], 'name': line['name'], 'page': line['page'],
                                        'cells': dict(line['cells']), 'used': {'start': start, 'finish': finish},
                                        'basis': replaced, 'text': text, **({'unread': line['unread']}
                                                                            if line.get('unread') else {})})
    else:
        record.update(used={'start': start, 'finish': finish}, basis=replaced, text=record['text']+' '+text)


def _bar(grid, row, fills, columns, dates, first=4, body=0.0):
    """Start and finish of the chart bars in `row`: `dates` give each chart column its first and last day.

    Several bars of one line (stages of one work) give one span, from the first to the last. `body` is
    the top of the table under its header: a fill of the header is never a bar."""
    found = _bar_segments(grid, row, fills, columns, dates, first, body)
    return (found[0]['start'], found[-1]['finish']) if found else None


def _bar_segments(grid, row, fills, columns, dates, first=4, body=0.0):
    """Physical occupied intervals; uncoloured gaps never turn into work days."""
    if not dates:
        return None
    top, bottom = grid.band(row)
    left, right = columns[first], columns[-1]
    # A bar of merged cells is one fill over several rows: it is the bar of each row it covers.
    inside = [(colour, rect) for colour, rect in fills
              if (rect.y0 >= top-0.5 and rect.y1 <= bottom+0.5 or rect.y0 <= top+0.5 and rect.y1 >= bottom-0.5)
              and rect.y0 >= body-0.5 and rect.x1 > left+0.5]
    name = (columns[1]+columns[2])/2
    background = {colour for colour, rect in inside if rect.x0 <= name <= rect.x1}
    marks = [rect for colour, rect in inside
             if colour not in background and min(colour) < 0.97 and rect.x0 >= left-1.0 and rect.x1 <= right+1.0]
    if not marks:
        return None
    covered = sorted((column, *days) for column, days in dates.items() if any(
        rect.x0 <= (columns[column]+columns[column+1])/2 <= rect.x1 for rect in marks))
    segments, previous = [], None
    for column, begin, end in covered:
        if segments and column == previous+1:
            segments[-1] = (segments[-1][0], max(segments[-1][1], end))
        else:
            segments.append((begin, end))
        previous = column
    return [{'start': begin.isoformat(), 'finish': end.isoformat()} for begin, end in segments]


def _repeat_code(number, count):
    return f'{number}, повтор' + (f' {count-1}' if count > 2 else '')


def _separate_repeats(schedule):
    """A number printed on several lines: the later lines get their own code, the number stays in `printed`.

    A line belongs to the nearest heading above it with its parent's number, so the
    works under a repeated heading stay under that heading. Which line a position of
    the estimate means is the owner's choice (decision А), never the first one found.
    """
    count, last, repeats = {}, {}, {}
    for line in schedule['lines']:
        number = line['code']
        count[number] = count.get(number, 0) + 1
        if count[number] > 1:
            line.update(code=_repeat_code(number, count[number]), printed=number)
            repeats.setdefault(number, [last[number]]).append(line)
        if line.get('parent') in last:
            line['parent'] = last[line['parent']]['code']
        last[number] = line
    schedule['repeats'] = [{'number': number, 'lines': [{'code': x['code'], 'name': x['name'], 'page': x.get('page')}
                                                        for x in found]}
                           for number, found in repeats.items()]
    for repeat in schedule['repeats']:
        shown = ' и '.join(f'«{x["code"]}» (стр. {x["page"]})' for x in repeat['lines'])
        schedule['warnings'].append(f'Номер строки графика {repeat["number"]} повторяется: строки показаны как '
                                    f'{shown}. Позиции расчёта с этим номером свяжите со строкой вручную, а '
                                    'подрядчика попросите исправить нумерацию графика.')


def _check_schedule(schedule):
    lines = schedule['lines']
    _separate_repeats(schedule)
    warnings = schedule['warnings']
    # Deepest lines first, so a heading without dates spans its works' spans.
    for line in sorted(lines, key=lambda item: -item['level']):
        children = [c for c in lines if c['parent'] == line['code'] and c['start'] and c['finish']]
        if not children:
            if line.get('unread') and not (line['start'] and line['finish']):
                warnings.append(f'Стр. {line["page"]}: у строки {line["code"]} «{line["name"][:60]}» '
                                f'{_unread(line["unread"])}, а полосы на диаграмме нет: срок взять неоткуда.')
            elif not (line['start'] and line['finish']) and not line.get('month_cells'):
                warnings.append(f'Стр. {line["page"]}: у строки {line["code"]} «{line["name"][:80]}» '
                                'нет дат начала и окончания.')
            continue
        start, finish = min(c['start'] for c in children), max(c['finish'] for c in children)
        if not line['start'] and not line['finish'] and line.get('unread'):
            _correct(schedule, line, start, finish, 'works',
                     f'Строка {line["code"]} «{line["name"][:60]}»: {_unread(line["unread"])}. '
                     f'Взяты сроки входящих в неё работ: {_shown(start)} — {_shown(finish)}.')
        elif not line['start'] and not line['finish']:
            line.update(start=start, finish=finish, dates_from={'start': 'works', 'finish': 'works'})
        elif (start, finish) != (line['start'], line['finish']):
            _correct(schedule, line, start, finish, 'works',
                     f'Строка {line["code"]} «{line["name"][:60]}»: в графике {_shown(line["start"])} — '
                     f'{_shown(line["finish"])}, а входящие в неё работы идут {_shown(start)} — '
                     f'{_shown(finish)}. Взяты сроки работ.')


def _act_words(page):
    """Words of the page once: a PDF printed twice over itself carries every word twice."""
    seen, out = set(), []
    for word in _words(page):
        key = (round(word[0]), round(word[1]), word[4])
        if key not in seen:
            seen.add(key)
            out.append(word)
    return out


def _middle(word):
    return (word[0]+word[2])/2


def _right_of(words, label, test=lambda text: True):
    """The first word to the right of `label` on its line that passes `test`."""
    found = sorted((w for w in words if w[0] > label[2] and abs(w[1]-label[1]) < 3 and test(w[4])),
                   key=lambda w: w[0])
    return found[0] if found else None


def _below(words, label, test):
    """The word under `label` on the nearest line below, nearest to its middle, that passes `test`."""
    found = [w for w in words if label[3]-2 < w[1] < label[3]+_ACT_BELOW
             and abs(_middle(w)-_middle(label)) < _ACT_COLUMN and test(w[4])]
    return min(found, key=lambda w: (round(w[1]), abs(_middle(w)-_middle(label))), default=None)


def _act_total(words):
    """The amount right of «Итого по акту» on its line: the rightmost run of figures."""
    for word in words:
        if word[4].lower().rstrip(':') != 'акту':
            continue
        line = sorted((w for w in words if abs(w[1]-word[1]) < 3), key=lambda w: w[0])
        before = [w[4].lower() for w in line if w[2] <= word[0]]
        if before[-2:] != ['итого', 'по']:
            continue
        runs = []
        for w in (w for w in line if w[0] > word[2]):
            if runs and w[0]-runs[-1][-1][2] < 4:
                runs[-1].append(w)
            else:
                runs.append([w])
        for run in reversed(runs):
            value = _amount(''.join(w[4] for w in run))
            if value is not None:
                return value
    return None


def _final_work_total(page, act):
    """Use a standalone final works footer only when every line corroborates it."""
    if not act['positions'] or act['unread_positions']:
        return None
    words = _act_words(page)
    labels = [w for w in words if w[4].casefold() == 'работ:']
    if len(labels) != 1:
        return None
    label, = labels
    line = sorted((w for w in words if abs(w[1]-label[1]) < 3), key=lambda w: w[0])
    if [w[4].casefold() for w in line[:2]] != ['всего', 'работ:']:
        return None
    printed = ' '.join(w[4] for w in line[2:])
    if not re.fullmatch(r'(?:\d{1,3}(?: \d{3})+|\d+),\d{2}', printed):
        return None
    # Only the isolated footer page with tax explicitly included is supported.
    vat = [w for w in words if w[4].casefold() == 'ндс']
    if len(vat) != 1 or not 3 < vat[0][1]-label[1] < 30:
        return None
    tax_line = sorted((w for w in words if abs(w[1]-vat[0][1]) < 3), key=lambda w: w[0])
    match = re.fullmatch(r'в том числе ндс \(([1-9]\d?)%\):? ((?:\d{1,3}(?: \d{3})+|\d+),\d{2})',
                         ' '.join(w[4].casefold() for w in tax_line))
    if not match:
        return None
    others = [w for w in words if w not in line and w not in tax_line]
    for w in others:
        if not re.search(r'\d', w[4]):
            continue
        row = sorted((t for t in others if abs(t[1]-w[1]) < 3), key=lambda t: t[0])
        if not re.fullmatch(r'страница \d+ из \d+', ' '.join(t[4].casefold() for t in row)):
            return None
    total, rate = _amount(printed), int(match[1])
    if total is None or abs(total*rate/(100+rate)-_amount(match[2])) > 0.005:
        return None
    listed = fsum(p['amount']['total'] for p in act['positions'])
    return total if abs(total-listed) < 0.005 else None


def _act_layout(cells):
    """Columns of the act's table from its row of labels: (row index, columns) or (None, None).

    The form prints «по порядку», «позиции по смете», the name, «Единица измерения»,
    one quantity or two («(материал)», «(СМР)») and then the money: a price and a cost,
    a price of materials and of work and one cost, or both price and cost so split."""
    for index, row in enumerate(cells):
        low = [_space(cell).lower() for cell in row]
        order = next((n for n, cell in enumerate(low) if cell.startswith('по поряд')), None)
        place = next((n for n, cell in enumerate(low) if cell.startswith('позиции по смете')), None)
        unit = next((n for n, cell in enumerate(low) if cell.startswith(('единица', 'ед.'))), None)
        if unit is None and index:
            # A merged header cell can cross the horizontal rule of the order
            # columns: «Единица» lands above it, «измерения» below. Join only
            # those exact labels in the same column of the adjacent row.
            unit = next((n for n, cell in enumerate(low)
                         if cell == 'измерения' and n < len(cells[index-1])
                         and _space(cells[index-1][n]).lower() == 'единица'), None)
        counts = [n for n, cell in enumerate(low) if cell.startswith(('количество', 'кол-во', 'кол.'))]
        if None in (order, place, unit) or not counts or not order < place < unit < counts[0]:
            continue
        money = [n for n in range(counts[-1]+1, len(low)) if low[n]]
        work = next((n for n in counts if 'смр' in low[n]), None)
        material = next((n for n in counts if 'материал' in low[n]), None)
        if len(counts) == 1:
            work, material = counts[0], None
        if len(money) == 5 and counts == [material, work]:
            # Sometimes the first words are printed above the horizontal header rule.
            previous = cells[index-1] if index else []
            labels = [_space((previous[n] if n < len(previous) else '') + ' ' + row[n]).lower()
                      for n in money]
            if labels != ['цена материалов за ед. изм., с ндс, руб.', 'цена смр за ед. изм., с ндс, руб.',
                          'стоимость материалов, с ндс, руб.', 'стоимость смр, с ндс, руб.',
                          'общая стоимость, с ндс, руб.']:
                return index, None
        elif work is None or len(money) not in (2, 3, 4):
            return index, None
        return index, {'order': order, 'number': place, 'name': list(range(place+1, unit)), 'unit': unit,
                       'work': work, 'material': material, 'money': money}
    return None, None


_SECTION_TOTAL = re.compile(r'(?:итого|всего)\s+по\s+(?:под)?(?:раздел|глав)')


def _act_location(page, source=None):
    if source is not None:
        return f'Лист «{source["sheet"]}», строка {source["row"]}'
    return f'Стр. {page}'


def _settle_heading(act, state, number=''):
    """A row with a volume but no cost is a heading only when the next row is numbered inside it (6.1 → 6.1.1)."""
    heading, state['heading'] = state['heading'], None
    if heading is None or (heading['number'] and number.startswith(heading['number'] + '.')):
        return
    if heading.get('zero_cost'):
        warning = (f'{_act_location(heading["page"], heading.get("source"))}: строка № {heading["order"]} акта «{heading["name"][:80]}» '
                   'не распознана как позиция: не хватает единицы, объёма или стоимости.')
        act['warnings'].append(warning)
        act.setdefault('unread_positions', []).append({
            'number': heading['number'], 'name': heading['name'], 'unit': '',
            'page': heading['page'], 'row': int(heading['order']), 'warning': warning,
            'kind': 'incomplete_position', **({'source': heading['source']} if 'source' in heading else {})})
        return
    state['group'] = heading['previous']
    warning = (f'{_act_location(heading["page"], heading.get("source"))}: у строки № {heading["order"]} акта «{heading["name"][:80]}» '
                           'есть единица и объём, но нет цены и стоимости. Это не позиция, и это не заголовок '
                           'группы: следующая строка не входит в неё по номеру. Её объём не учтён.')
    act['warnings'].append(warning)
    act.setdefault('unread_positions', []).append({
        'number': heading['number'], 'name': heading['name'], 'unit': heading.get('unit') or '',
        'page': heading['page'], 'row': int(heading['order']), 'warning': warning,
        'kind': 'unpriced_non_heading', **({'source': heading['source']} if 'source' in heading else {})})


def _act_rows(cells, columns, page_number, act, state, *, source_rows=None):
    """Positions of the act: a row with its number by order, unit, volume and cost; headings name their section."""
    money = columns['money']
    costs = money[len(money)//2:] if len(money) != 3 else money[2:]
    if len(money) == 5:
        costs = money[-1:]
    if source_rows is not None and len(source_rows) != len(cells):
        raise ValueError('Происхождение строк акта не совпало с таблицей.')
    for index, row in enumerate(cells):
        source = source_rows[index] if source_rows is not None else None
        location = _act_location(page_number, source)
        if len(row) <= money[-1] or not any(cell.strip() for cell in row):
            continue
        if state['table_total'] is not None:
            return  # The table of works ends at its total; the list of the customer's materials follows.
        order, label = _space(row[columns['order']]), _space(' '.join(row)).lower()
        filled = [_space(cell) for cell in row if _space(cell)]
        if filled == [str(n) for n in range(1, len(filled)+1)]:
            continue  # The row of column numbers under the labels.
        if not order.isdigit():
            if label.startswith(('итого', 'всего')) and 'в том числе' not in label and not _SECTION_TOTAL.match(label):
                parts = [_amount(row[n]) for n in costs]
                if any(v is not None for v in parts):
                    _settle_heading(act, state)
                    state['table_total'] = fsum(v for v in parts if v is not None)
            elif _SECTION_TOTAL.match(label):
                _settle_heading(act, state)
            elif label.startswith('раздел'):
                # «Итого по разделу» closes a section, not the table; the next section names itself.
                _settle_heading(act, state)
                state['section'], state['group'] = _space(' '.join(cell for cell in row if _space(cell))), None
            continue
        number = _space(row[columns['number']]).rstrip('.')
        name = _space(' '.join(row[n] for n in columns['name']))
        unit = _space(row[columns['unit']])
        work = _amount(row[columns['work']])
        material = _amount(row[columns['material']]) if columns['material'] is not None else None
        values = [_amount(row[n]) for n in money]
        if len(values) == 2:
            price = {'material': None, 'work': None, 'total': values[0]}
            amount = {'material': None, 'work': None, 'total': values[1]}
        elif len(values) == 3:
            parts = [v for v in values[:2] if v is not None]
            price = {'material': values[0], 'work': values[1], 'total': fsum(parts) if parts else None}
            amount = {'material': None, 'work': None, 'total': values[2]}
        elif len(values) == 5:
            price = {'material': values[0], 'work': values[1], 'total': None}
            amount = {'material': values[2], 'work': values[3], 'total': values[4]}
            if (any(v is not None for v in values[2:]) and
                    (None in values[2:] or abs(fsum(values[2:4])-values[4]) > 0.010001)):
                warning = (f'Стр. {page_number}: строка № {order} акта. Проверьте общую стоимость '
                           'и её разбивку на материалы и СМР.')
                act['warnings'].append(warning)
                act.setdefault('unread_positions', []).append({
                    'number': number, 'name': name, 'unit': unit, 'page': page_number,
                    'row': int(order), 'warning': warning, 'kind': 'incomplete_position'})
                continue
        else:
            parts = [v for v in values[2:] if v is not None]
            price = {'material': values[0], 'work': values[1], 'total': None}
            amount = {'material': values[2], 'work': values[3], 'total': fsum(parts) if parts else None}
        quantity = work if work is not None else material
        if (not unit and quantity is None and name and _CODE.match(number)
                and all(value is None for value in values[:len(values)-len(costs)])
                and amount['total'] == 0):
            # A zero-cost structural heading needs the same hierarchical proof
            # as an unpriced heading: a following row numbered inside it.
            # Keep former parsed child fields unchanged; this is not a new work.
            _settle_heading(act, state, number)
            state['heading'] = {'order': order, 'number': number, 'name': name,
                                'page': page_number, 'previous': state['group'], 'zero_cost': True,
                                **({'source': source} if source is not None else {})}
            continue
        if all(v is None and _space(row[n]) in ('', '-') for n, v in zip(money, values)):
            # A heading may give the volume of its works and leave the cost to them.
            _settle_heading(act, state, number)
            previous = state['group']
            if name.lower().startswith('раздел'):
                state['section'], state['group'] = name, None
            elif name:
                state['group'] = name
            if unit or quantity is not None:
                state['heading'] = {'order': order, 'number': number if _CODE.match(number) else '', 'name': name,
                                    'page': page_number, 'previous': previous, 'unit': unit,
                                    **({'source': source} if source is not None else {})}
            continue
        _settle_heading(act, state, number)
        if not unit or quantity is None or amount['total'] is None:
            warning = (f'{location}: строка № {order} акта «{name[:80]}» не распознана как '
                       'позиция: не хватает единицы, объёма или стоимости.')
            act['warnings'].append(warning)
            act.setdefault('unread_positions', []).append({
                'number': number if _CODE.match(number) else '', 'name': name, 'unit': unit,
                'page': page_number, 'row': int(order), 'warning': warning,
                'kind': 'incomplete_position', **({'source': source} if source is not None else {})})
            continue
        if not _CODE.match(number):
            act['warnings'].append(f'{location}: у строки № {order} акта «{name[:80]}» нет номера позиции '
                                   'по смете: с расчётом договорной стоимости её не связать по номеру.')
        act['positions'].append({'row': int(order), 'number': number if _CODE.match(number) else '', 'name': name,
                                 'unit': unit, 'quantity': quantity,
                                 'quantity_basis': 'work' if work is not None else 'material',
                                 'quantity_material': material, 'unit_price': price, 'amount': amount,
                                 'section': state['section'], 'group': state['group'], 'page': page_number,
                                 **({'source': source} if source is not None else {})})


def _act_positions(document, act):
    """The table of the act page by page: a continuation page without labels keeps the columns of the first."""
    state = {'section': None, 'group': None, 'table_total': None, 'heading': None}
    columns, bounds, found = None, None, False
    for index, page in enumerate(document):
        if state['table_total'] is not None:
            break
        # A PDF printed twice over itself carries every word twice: the cells take each word once.
        page._contract_words = _act_words(page)
        grid = _Grid(page)
        header, layout = _act_layout(grid.cells)
        if header is not None:
            found = True
            if layout is None:
                act['warnings'].append(f'Стр. {index+1}: в таблице акта КС-2 не распознаны графы объёма, цены и '
                                       'стоимости: позиции акта не прочитаны.')
                columns = None
                continue
            columns, bounds = layout, grid.columns
            _act_rows(grid.cells[header+1:], columns, index+1, act, state)
        elif columns is not None and _continues(grid, bounds):
            _act_rows(_Grid(page, bounds).cells, columns, index+1, act, state)
        else:
            columns = None
    if not found:
        act['warnings'].append('В акте КС-2 не найдена таблица выполненных работ: позиции и объёмы не прочитаны.')
        return
    _settle_heading(act, state)
    act['table_total'] = state['table_total']
    _validate_act_positions(act)


def _validate_act_positions(act):
    """The same value/total checks for native PDF and spreadsheet act rows."""
    for position in act['positions']:
        price, amount = position['unit_price'], position['amount']
        for part in ('total', 'material', 'work'):
            volume = position['quantity_material'] if part == 'material' else position['quantity']
            if price[part] is None or amount[part] is None or volume is None:
                continue
            expected = volume*price[part]
            if abs(expected-amount[part]) > max(_TOLERANCE, abs(expected)*0.0005):
                act['warnings'].append(f'Строка № {position["row"]} акта (позиция {position["number"] or "без номера"}): '
                                       f'объём × цена = {_figure(expected)}, а в графе стоимости '
                                       f'{_figure(amount[part])}.')
    if act['positions'] and act['table_total'] is not None:
        listed = fsum(p['amount']['total'] for p in act['positions'])
        if abs(listed-act['table_total']) > _TOLERANCE*max(1, len(act['positions'])):
            act['warnings'].append(f'Сумма позиций акта {_figure(listed)} не равна строке «Итого» таблицы '
                                   f'{_figure(act["table_total"])}: проверьте, все ли строки прочитаны.')
    if not act['positions']:
        act['warnings'].append('В таблице акта КС-2 не найдено ни одной позиции с единицей, объёмом и стоимостью.')


def _act(document, text):
    """Number, date, reporting period, total and positions of an act КС-2, or None for another document.

    Each value is read under its label of the form's header: «Номер документа»,
    «Дата составления», «Отчётный период с … по …». A label without its value
    leaves the value None and a warning; nothing is guessed from the file name.
    """
    if not all(pattern.search(_space(text)) for pattern in _ACT_FORM):
        return None
    words = _act_words(document[0])
    named = lambda text: [w for w in words if w[4].lower() == text]
    act = {'number': None, 'date': None, 'start': None, 'finish': None, 'total': None, 'positions': [],
           'unread_positions': [],
           'table_total': None, 'warnings': []}
    contract = None
    for label in named('договор'):
        number = _right_of(words, label, lambda text: not _DATE.fullmatch(text))
        dated = next((w for w in sorted(named('дата'), key=lambda w: w[1]) if 0 < w[1]-label[1] < _ACT_ROW), None)
        when = dated and _right_of(words, dated, lambda text: bool(_DATE.fullmatch(text)))
        if number:
            contract = {'number': _contract_number(number[4]), 'date': when and _date(when[4])}
            break
    is_date = lambda text: bool(_DATE.fullmatch(text))
    for key, label in (('number', 'документа'), ('date', 'составления')):
        for found in named(label):
            value = _below(words, found, (lambda text: not is_date(text) and bool(re.fullmatch(r'[\w/.-]+', text)))
                           if key == 'number' else is_date)
            if value:
                act[key] = value[4] if key == 'number' else _date(value[4])
                break
    composed = next(iter(named('составления')), None)
    if act['number'] is None and composed:
        # Some forms print the label of the number as «№» alone, left of «Дата составления».
        for sign in sorted(named('№'), key=lambda w: composed[0]-w[2]):
            if abs(sign[1]-composed[1]) < _ACT_ROW and 0 < composed[0]-sign[2] < 3*_ACT_COLUMN:
                value = _below(words, sign, lambda text: not is_date(text) and bool(re.fullmatch(r'[\w/.-]+', text)))
                if value:
                    act['number'] = value[4]
                    break
    period = next((w for w in words if w[4].lower() in ('отчетный', 'отчётный')), None)
    until = period and min((w for w in words if w[4].lower() == 'по' and 0 <= w[1]-period[1] < _ACT_BELOW
                            and w[0] > period[0]), key=lambda w: (w[1], w[0]), default=None)
    since = until and max((w for w in words if w[4].lower() == 'с' and abs(w[1]-until[1]) < 3
                           and w[2] <= until[0]), key=lambda w: w[0], default=None)
    for key, label in (('start', since), ('finish', until)):
        value = label and _below(words, label, is_date)
        act[key] = value and _date(value[4])
    for page in document:
        act['total'] = _act_total(_act_words(page))
        if act['total'] is not None:
            break
    _act_positions(document, act)
    if act['total'] is None:
        # Without «Итого по акту» the total row of the act's own table is its total.
        act['total'] = act['table_total']
        if act['total'] is None:
            act['total'] = _final_work_total(document[-1], act)
    elif act['positions'] and (act['table_total'] is None or abs(act['table_total']-act['total']) > _TOLERANCE):
        listed = fsum(p['amount']['total'] for p in act['positions'])
        if act['table_total'] is not None and abs(listed-act['table_total']) <= _TOLERANCE*max(1, len(act['positions'])):
            # Every row is read: the total of the act differs from the table by itself (VAT, coefficients).
            act['warnings'].append(f'Строка «Итого» таблицы акта {_figure(act["table_total"])} не равна строке '
                                   f'«Итого по акту» {_figure(act["total"])}. Позиции прочитаны все; разница '
                                   'может быть налогом или коэффициентом — проверьте акт.')
        elif abs(listed-act['total']) > _TOLERANCE*max(1, len(act['positions'])):
            act['warnings'].append(f'Сумма позиций акта {_figure(listed)} не равна строке «Итого по акту» '
                                   f'{_figure(act["total"])}: проверьте, все ли строки прочитаны.')
    shown = {'number': 'номер документа', 'date': 'дата составления', 'start': 'начало отчётного периода',
             'finish': 'окончание отчётного периода', 'total': 'итог по акту'}
    missing = [shown[key] for key in shown if act[key] is None]
    if missing:
        act['warnings'].append('В акте КС-2 не прочитаны: ' + ', '.join(missing) + '.')
    if act['start'] and act['finish'] and act['start'] > act['finish']:
        act['warnings'].append(f'В акте КС-2 начало отчётного периода {_shown(act["start"])} позже его окончания '
                               f'{_shown(act["finish"])}: период по акту не определён.')
        act['start'] = act['finish'] = None
    return {'contract': contract, 'act': act}


# A contract with all its annexes is tens of pages; a longer file is not read in a shared worker.
MAX_PAGES = 300


def read(data: bytes, *, native_only: bool = False, revised_annex: bool = False) -> dict:
    """Read a contract or agreement PDF. Unreadable documents raise ValueError."""
    import pymupdf
    try:
        document = pymupdf.open(stream=data, filetype='pdf')
    except (RuntimeError, ValueError) as error:
        raise ValueError('Файл не открылся как PDF. Сохраните документ в PDF заново, например выгрузкой из системы '
                         'электронного документооборота, и загрузите ещё раз.') from error
    with document:
        if document.page_count > MAX_PAGES:
            raise ValueError(f'В документе страниц: {document.page_count}, а читается не больше {MAX_PAGES}. '
                             'Загрузите договор, соглашения и акты отдельными файлами.')
        if revised_annex and native_only:
            return _read(document, data, native_only=True, revised_annex=True)
        return _read(document, data, native_only=True) if native_only else _read(document, data)


def _read(document, data: bytes = b'', *, native_only: bool = False, revised_annex: bool = False) -> dict:
    texts = [page.get_text() for page in document]
    if not any(_space(text) for text in texts):
        if native_only:
            raise ValueError('В исходном PDF нет нативного текста. Прежний разбор сохранён; автоматическое OCR не запускалось.')
        import developaid_contract_scan as scan
        return scan.read(data, len(texts))
    accepted = _act(document, texts[0])
    if accepted is not None:
        # The agreement an act names is the one it was signed under, not a new edition.
        return {'contract': accepted['contract'], 'agreement': None, 'act': accepted['act'], 'estimates': [],
                'schedule': None, 'warnings': accepted['act'].pop('warnings'), 'pages': len(texts)}
    import developaid_contract_terms as terms
    import developaid_contract_price as price
    out = dict(identity(texts[0]), estimates=[], schedule=None, warnings=[], pages=len(texts))
    additional_title = False
    estimate, layout, weekly, mentioned = None, None, None, set()
    quantity_bounds = None
    for index, page in enumerate(document):
        number, text = index+1, texts[index]
        if quantity_bounds and not _SCHEDULE_TITLE.search(text):
            quantity_bounds = _quantity_schedule(page, number, out['schedule'], quantity_bounds)
            if quantity_bounds:
                out['schedule']['pages'].append(number)
                continue
        quantity_bounds = None
        if weekly is not None and not _SCHEDULE_TITLE.search(text) and _continues(_Grid(page), weekly['bounds']):
            _weekly_page(page, number, out['schedule'], weekly)
            out['schedule']['pages'].append(number)
            continue
        weekly = None
        if _SCHEDULE_TITLE.search(text):
            schedule = out['schedule'] or {'pages': [], 'lines': [], 'warnings': [], 'corrections': []}
            quantity_bounds = _quantity_schedule(page, number, schedule)
            if (quantity_bounds or _daily_plan_page(page, number, schedule, out.get("contract"), out.get("agreement"))
                    or _schedule_page(page, number, schedule)):
                estimate, out['schedule'] = None, schedule
                schedule['pages'].append(number)
                continue
            if _relative_page(page, number, schedule):
                estimate, out['schedule'] = None, schedule
                schedule['pages'].append(number)
                continue
            weekly = _weekly_page(page, number, schedule) or _dated_bar_page(page, number, schedule)
            if weekly is not None:
                estimate, out['schedule'] = None, schedule
                schedule['pages'].append(number)
                continue
            if len(texts) == 1 and _month_grid(page, number, schedule):
                out['schedule'] = schedule
                schedule['pages'].append(number)
                continue
            mentioned.add('schedule')
        if _ESTIMATE_TITLE.search(text):
            grid = _estimate_grid(page)
            header, bounds, labelled = _estimate_header(grid) if grid is not None else (None, None, False)
            subtotal_rows = None
            if (header is None and grid is not None and len(texts) == 1 and out.get('agreement')
                    and _estimate_meta(text)['scope'] in ('accepted', 'remaining')):
                subtotal_rows = _subtotal_annex(grid)
                if subtotal_rows:
                    header, bounds, labelled = 0, list(grid.columns), True
            recovered_border = False
            if (revised_annex and grid is not None and header is None and len(grid.columns) == 10
                    and out.get('agreement') and len(texts) > 1):
                retry = _estimate_grid(page, heavy=True)
                if retry is not None and len(retry.columns) == 11:
                    index, edges, labels = _estimate_header(retry)
                    if (index is not None and labels and len(edges) == 11
                            and any(row == [str(i) for i in range(1, 11)] for row in retry.cells[:index+2])):
                        grid, header, bounds, labelled = retry, index, edges, labels
                        recovered_border = True
            if header is None and grid is not None and len(grid.columns) == 7:
                meta = _estimate_meta(text)
                if sum(phrase in _space(text).lower() for phrase, _ in _SCOPES) <= 1:
                    header = _six_header(grid, meta['scope'], out.get('agreement'),
                                         contract_annex=bool(out.get('contract') and meta['annex']))
                if header is not None:
                    bounds, labelled = list(grid.columns), True
            if header is None or not labelled:
                # A page of the contract text names the annex; only a ruled table is a broken estimate.
                if grid is None:
                    out['warnings'].append(f'Стр. {number}: несколько отдельных таблиц содержат графы РДС. '
                                           'Границы расчёта неоднозначны; позиции не объединены.')
                elif len(grid.columns) > _ESTIMATE_COLUMNS:
                    out['warnings'].append(f'Стр. {number}: в расчёте договорной стоимости не распознаны графы '
                                           '(номер, наименование, единица, количество, цены, стоимость).')
                mentioned.add('estimate')
                estimate = None
                continue
            if number == 1 and grid is not None and grid.rows and out.get('agreement'):
                # The native text stream may list the footer before the title.
                caption = _space(page.get_text(clip=(0, 0, page.rect.width, grid.rows[0]), sort=True))
                title = _ESTIMATE_TITLE.search(caption)
                additional_title = bool(title and re.match(
                    r' (?:на (?:выполнение )?)?дополнительн(?:ых|ые) работ(?:ы)?\b',
                    caption[title.end():], re.I))
            meta = _estimate_meta(text)
            if (number == 1 and grid is not None and grid.rows and not out.get('agreement')
                    and not meta['edition'] and meta['scope'] == 'remaining'
                    and text.lower().count('осглашения') == 1 and not _AGREEMENT.search(text)
                    and len(list(_CONTRACT.finditer(_space(text)))) == 1):
                caption = _space(page.get_text(clip=(0, 0, page.rect.width, grid.rows[0]), sort=True))
                revision = _transposed_revision(caption, out.get('contract'), meta['annex'])
                if revision:
                    meta['edition'] = revision
                    out['agreement'] = dict(revision)
            estimate = dict(meta, pages=[number], positions=[], structure=[], totals=[], warnings=[],
                            section=None, group=None, headings={}, untitled=None)
            out['estimates'].append(estimate)
            layout = bounds
            if subtotal_rows:
                cells, subtotals = subtotal_rows
                _estimate_rows(cells, number, estimate, estimate['warnings'], retain_notes=True)
                for row in subtotals:
                    estimate.setdefault('source_notes', []).append({'page': number, 'quote': _space(' '.join(row)),
                        'cells': row, 'state': 'untyped_source_note'})
                continue
            _estimate_rows(_estimate_cells(_Grid(page, bounds, rules=grid.rules, estimate_limits=True), bounds, header+1),
                           number, estimate, estimate['warnings'], retain_notes=len(bounds) in (7, 10))
            continue
        if estimate is not None:
            grid = _estimate_grid(page, layout, heavy=True) if recovered_border else _estimate_grid(page, layout)
            if grid is not None and _continues(grid, layout):
                estimate['pages'].append(number)
                _estimate_rows(_estimate_cells(grid, layout), number, estimate, estimate['warnings'],
                               retain_notes=len(layout) in (7, 10))
                continue
            if grid is None:
                out['warnings'].append(f'Стр. {number}: несколько отдельных таблиц могут продолжать РДС. '
                                       'Продолжение расчёта не выбрано.')
            estimate = None
    for item in out['estimates']:
        pending = item.pop('_zero_heading_pending', None)
        if pending:
            _zero_heading_rejected(item, item['warnings'], pending)
        item.pop('_zero_heading_conflicts', None)
        item.pop('_zero_heading_blocked', None)
        item.pop('_zero_heading_section_start', None)
        item.pop('_zero_heading_structure_start', None)
        item.pop('section'), item.pop('group'), item.pop('headings'), item.pop('untitled')
        _check_estimate(item)
        item['reader_version'] = ESTIMATE_READER_VERSION
        if not item['positions']:
            item['warnings'].append('В расчёте не найдено ни одной позиции с единицей, количеством и стоимостью.')
    if out['schedule']:
        out['schedule'].pop('section', None)
        _check_schedule(out['schedule'])
        if relative_interval_cache(out['schedule']):
            out['schedule']['relative_interval_reader_version'] = RELATIVE_GPR_READER_VERSION
        if out['schedule'].get('assumption') in (CHART_DATES_ASSUMPTION, CHART_INTERVALS_ASSUMPTION):
            out['schedule']['reader_version'] = GPR_READER_VERSION
        source_sha = hashlib.sha256(data).hexdigest()
        for annotation in out['schedule'].get('personnel_annotations') or []:
            annotation['source']['sha256'] = source_sha
        if not out['schedule']['lines']:
            out['schedule']['warnings'].append('В графике не найдено ни одной строки работ.')
    if 'estimate' in mentioned and not out['estimates']:
        out['warnings'].append('Расчёт договорной стоимости упомянут, но его таблица не найдена.')
    if 'schedule' in mentioned and not out['schedule']:
        out['warnings'].append(MISSING_SCHEDULE)
    # A PDF's text stream may print an entire date column after its heading.
    # Dates inside the recognised GPR/RDS are work rows, not legal clauses.
    # Keep contract paragraphs outside the table, including on the same page.
    table_pages = set((out['schedule'] or {}).get('pages') or [])
    table_pages.update(n for e in out['estimates'] for n in e['pages'])
    table_pages.update(n for n, text in enumerate(texts, 1)
                       if (_SCHEDULE_TITLE.search(text) or _ESTIMATE_TITLE.search(text))
                       and _Grid(document[n-1]).rows)
    condition_texts = list(texts)
    for number in table_pages:
        page = document[number-1]
        grid = _Grid(page)
        condition_texts[number-1] = ' '.join(w[4] for w in _words(page)
            if grid.rows and not grid.rows[0] <= (w[1]+w[3])/2 <= grid.rows[-1])
    out['terms'] = terms.read(condition_texts)
    # Printed operator stamps are evidence of what is visible in the PDF,
    # never a cryptographic certificate validation.
    observed = []
    for number, text in enumerate(texts, 1):
        if 'ДОКУМЕНТ ПОДПИСАН ЭЛЕКТРОННОЙ ПОДПИСЬЮ' in text.upper():
            stamp = text[text.upper().index('ДОКУМЕНТ ПОДПИСАН ЭЛЕКТРОННОЙ ПОДПИСЬЮ'):]
            observed.append({'page': number, 'quote': stamp[:3500],
                             'sent_mark': bool(re.search(r'ОТПРАВЛЕНО', stamp)),
                             'approved_mark': bool(re.search(r'УТВЕРЖДЕНО', stamp))})
    out['signature_evidence'] = {'method': 'visible_edo_text', 'cryptographically_validated': False,
                                 'state': 'observed' if observed else 'unknown', 'observations': observed}
    out['price'] = price.read(condition_texts)
    import developaid_contract_estimate_composition as composition
    if composition.needs_read(out):
        out['estimate_composition'] = composition.read(condition_texts)
    out['warnings'].extend(out['terms']['warnings'])
    out['warnings'].extend(out['price']['warnings'])
    if not out['estimates'] and not out['schedule'] and not mentioned \
            and not out['terms']['changes_deadline'] and not out['price']['changes_price']:
        out['warnings'].append('В документе нет таблиц расчёта договорной стоимости и графика производства работ: '
                               'он их не меняет, или таблицы не распознаны.')
    out['estimate_layout'] = estimate_discovery.native_coverage(data, len(texts),
        [i for i, text in enumerate(texts, 1) if _ESTIMATE_TITLE.search(text)],
        [page for estimate in out['estimates'] for page in estimate['pages']],
        ESTIMATE_READER_VERSION, composition.READER_VERSION)
    if (additional_title and out.get('agreement') and not out.get('schedule')
            and not out.get('estimate_composition') and len(out['estimates']) == 1
            and out['estimates'][0].get('scope') == 'full' and out['estimates'][0].get('annex')
            and out['estimates'][0].get('pages') == list(range(1, len(texts)+1))):
        out['_additional_work_annex'] = True
    if (out.get('schedule') or {}).get('calendar_basis') == 'relative':
        import developaid_contract_relative_start as relative_start
        out[relative_start.PARSED_FIELD] = relative_start.native_text_operand(texts)
    return out
