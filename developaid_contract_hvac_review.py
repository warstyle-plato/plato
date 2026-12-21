"""Hints for the existing link editor only. Never feed these into plan.build."""
import re
from collections import Counter, defaultdict

from developaid_contract_schedule_links import leaves, position_key


def _text(value):
    return ' '.join((value or '').lower().replace('ё', 'е').split())


def _target(p):
    section = re.fullmatch(r'раздел (\d+)\. (монтаж системы вентиляции и противодымной защиты|'
                           r'отопление и теплоснабжение)\. (подземная часть|корпус \d+)', _text(p.get('section')))
    group = p.get('group') or {}
    name, title = _text(p.get('name')), _text(group.get('name'))
    number = str(group.get('number') or '')
    location = name
    if re.match(r'(?:кран шаровой|шаровый кран)\b', name):
        location = re.sub(r'\bматериал корпуса латунь(?=,|;|$)', '', name)
    if (not section or not title or not re.fullmatch(section[1]+r'\.\d+', number)
            or not re.fullmatch(re.escape(number)+r'\.\d+', str(p.get('number') or ''))
            or (p.get('quantity') or 0) <= 0 or ((p.get('amount') or {}).get('work') or 0) <= 0
            or re.search(r'корпус|\b[кk]\s*\d|этаж|\bэт\.|кровл|поставк|закупк|демонтаж|без монтажа', title + ' ' + location)):
        return None
    area = 'подземной части' if section[3] == 'подземная часть' else section[3].replace('корпус ', 'корпусе ')
    unit = _text(p.get('unit'))
    if section[2].startswith('монтаж'):
        system = 'систем вентиляции и противодымной защиты'
        rules = (
            (r'клапан противопожарный\b', 'шт', 'установка клапанов противопожарных'),
            (r'клапан противопожарный нормально (?:открытый|закрытый) (?:стеновой|канальный)\b',
             'комплекс', 'установка клапанов противопожарных'),
            (r'клапан постоянного расхода\b.*\bcvd\b', 'шт', 'установка клапанов регулирующих (cvd)'),
            (r'дроссель-клапан\b', 'шт', 'установка клапанов регулирующих (дк)'),
            (r'решетка вентиляционная\b', 'шт', 'установка решеток'),
        )
    else:
        systems = re.findall(r'\b(отоплени[ея]|теплоснабжени[ея])\b', title)
        if len(systems) != 1:
            return None
        system = 'системы ' + systems[0][:-1] + 'я'
        if name.startswith('труба из сшитого полиэтилена') and (
                name != 'труба из сшитого полиэтилена в изоляции'
                or re.search(r'\b(?:без|не)\b|неизолир', title)):
            return None
        rules = (
            (r'труба стальная\b', 'пог. м', 'прокладка трубопроводов стальных'),
            (r'труба из сшитого полиэтилена\b', 'пог. м', 'прокладка трубопроводов из сшитого полиэтилена в изоляции'),
            (r'напольный конвектор\b', 'шт', 'установка конвекторов и радиаторов'),
            (r'(?:кран шаровой|шаровый кран|(?:автоматический|ручной) балансировочный клапан|'
             r'клапан (?:запорный|терморегулирующий))\b', 'шт', 'установка запорной и регулирующей арматуры'),
        )
    for pattern, expected, task in rules:
        if unit == expected and re.match(pattern, name):
            return f'монтаж {system} в {area}', task
    return None


def suggest(estimate, active, headings, chosen):
    lines = active.get('lines') or []
    if not lines or len(lines) != len(headings) or active.get('repeats') or active.get('corrections'):
        return
    if not all(isinstance(line, dict) and line.get('date_precision') == 'chart_marks'
               for line in lines):
        return
    by_task = defaultdict(list)
    allowed = {line['code'] for line in leaves(active)}
    for line, observed in zip(lines, headings):
        # Even a single changed date, title, code, segment or parent invalidates the overlay.
        if dict(observed, section=line.get('section')) != line or line.get('section') not in (None, observed.get('section')):
            return
        header = re.fullmatch(r'(\d+)\. (монтаж .+):', _text(observed.get('section')))
        if (not header or line.get('parent') != header[1] or line.get('corrected')
                or not re.fullmatch(header[1] + r'\.\d+', line['code'])):
            return
        by_task[header[2], _text(line['name'])].append(line)
    items = estimate['links']['positions']
    positions = estimate['positions']
    if len(positions) != len(items):
        return
    keys = Counter(item['key'] for item in items)
    for p, item in zip(positions, items):
        if (item['status'] != 'review' or item.get('lines') or item.get('suggested') or item.get('carry')
                or item.get('source_candidates') or keys[item['key']] != 1
                or item['key'] != position_key(p) or item['key'] in chosen or item.get('fix')):
            continue
        options = by_task.get(_target(p), [])
        if len(options) != 1 or options[0]['code'] not in allowed:
            continue
        line, = options
        item['suggested'] = [line['code']]
        item['reason'] = (f"Проверьте монтаж по строке ГПР {line['code']} «{line['name']}». "
                          "Сверьте раздел в PDF. Дата поставки по нему не определяется.")


def add_hints(result, originals, chosen):
    from developaid_contract_gpr import READ_OBSERVATION, read_observation_current
    gpr = result['gpr']
    sha = (gpr.get('source') or {}).get('sha256')
    current = [e for e in result['plan']['editions'] if e['in_force'] and e['schedule_sha256'] == sha]
    if not sha or len(current) != 1 or gpr.get('pending') or gpr.get('withdrawal_review'):
        return
    sources = [r for r in originals if r['sha256']==sha and not r.get('removed_at')]
    if len(sources) != 1 or not sources[0].get('contract') or not sources[0].get('schedule'):
        return
    source, = sources
    active = source['schedule']
    if (gpr.get('schedule') or {}).get('lines') != active.get('lines'):
        return
    if not active.get('lines') or not all(isinstance(line, dict) and line.get('date_precision') == 'chart_marks'
                                          for line in active['lines']):
        return
    headings = active['lines']
    if READ_OBSERVATION in source:
        if not read_observation_current(source):
            return
        candidate = source[READ_OBSERVATION]['candidate']
        if any(source.get(k) != candidate.get(k) for k in ('contract','agreement','signature_evidence')):
            return
        headings = (candidate.get('schedule') or {}).get('lines') or []
    for doc in result['documents']:
        if doc['sha256'] != current[0]['estimate_sha256'] or doc.get('contract') != source['contract']:
            continue
        for e in doc.get('estimates') or []:
            if e.get('scope') == 'full' and (e.get('links') or {}).get('schedule_sha256') == sha:
                suggest(e, active, headings, chosen)
