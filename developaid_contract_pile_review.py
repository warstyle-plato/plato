"""Explain differences between a daily chart and an estimate without allocating dates."""
from collections import defaultdict
import re

import developaid_contract_plan as plan
import developaid_contract_schedule_links as links


def _key(row, heading):
    name = (row.get('name') or '').strip()
    if (row.get('unit') or '').rstrip('.') != 'шт':
        return None
    if name == 'Полевые контрольные испытания грунтов сваями при строительстве':
        operation, kind = 'Испытание свай', 'испытания'
    elif name.startswith('Вдавливание свай '):
        operation = 'Вдавливание свай'
        marks = name[len(operation):].split(' ГОСТ ')[0].strip()
        if re.fullmatch(r'С\d+\.\d+-\d+(?:(?:…|, )С\d+\.\d+-\d+)*', marks):
            kind = 'вдавливание одиночных свай'
        elif re.fullmatch(r'С\d+\.\d+-Св\.\d+', marks):
            kind = 'вдавливание составных свай'
        else:
            return None
    else:
        return None
    match = re.fullmatch(re.escape(operation) + r'[.]? *Корпус *№? *([0-9]+)', heading or '')
    if match:
        return 'корпус ' + match[1], kind


def _same_marks(items, line):
    """A printed range must have both endpoints and a common section and class."""
    def read(row):
        return re.match(r'^Вдавливание свай (.+?) ГОСТ ([0-9-]+)(?=[, ]|$)', row['name'])

    chart = read(line)
    sources = [read(item) for item in items]
    if not chart or any(not match or match[2] != chart[2] for match in sources):
        return False
    marks = {match[1] for match in sources}
    if '…' not in chart[1]:
        return set(chart[1].split(', ')) == marks
    bounds = chart[1].split('…')
    if len(bounds) != 2 or not set(bounds) <= marks:
        return False
    first, last = bounds
    lengths = []
    for mark in [first, last, *marks]:
        length, _, suffix = mark.partition('.')
        if suffix != first.partition('.')[2] or not re.fullmatch(r'С[0-9]{1,4}', length):
            return False
        lengths.append(int(length[1:]))
    return lengths[0] < lengths[1] and all(lengths[0] <= n <= lengths[1] for n in lengths[2:])


def annotate(positions, sources, chart):
    groups, operations = defaultdict(list), defaultdict(list)
    for item, source in zip(positions, sources, strict=True):
        key = _key(item, (source.get('group') or {}).get('name'))
        if key:
            groups[key].append(item)
    for line in chart['lines']:
        key = _key(line, line.get('section'))
        if key:
            operations[key].append(line)
    bad = links.unfit(chart)
    for key, items in groups.items():
        if len(operations[key]) != 1:
            continue
        line, = operations[key]
        corpus, kind = key
        if kind != 'испытания' and not _same_marks(items, line):
            continue
        if (line['code'] in bad or line.get('corrected') or line.get('parent')
                or any(x['status'] != 'review' or x.get('carry') or x.get('suggested')
                       or x['buildings'] != [corpus] or not x['number']
                       or type(x['quantity']) not in (float, int) or x['quantity'] <= 0
                       or not float(x['quantity']).is_integer() for x in items)):
            continue
        numbers = [x['number'] for x in items]
        segments = links.dated_segments(line)
        if (len(set(numbers)) != len(numbers) or not segments
                or plan._daily_share(line, segments, segments[-1][1], None) != 1):
            continue
        total = sum(x['quantity'] for x in items)
        qty = line['quantity']
        if total == qty or not float(qty).is_integer():
            continue
        note = (f'{corpus.capitalize()}, {kind}. По РДС (поз. {", ".join(numbers)}) {total:g} шт., '
                f'по ГПР ({line["code"]}) {qty:g} шт. Разница {abs(total-qty):g} шт. '
                'Какие позиции и объёмы входят в эту строку графика? Укажите срок для остатка, если он есть.')
        for item in items:
            item['reason'] = note
