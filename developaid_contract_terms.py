"""Explicit work-completion terms of a contract and its dated agreements.

A later agreement changes only the conditions it states. Dates of payment,
guarantees and the validity of the contract are not work-completion deadlines.
Every selected date retains its clause, page, quotation and document identity.
"""
from __future__ import annotations

import datetime as dt
import re

_END = (r'(?:срок\s+)?(?:окончани[ея]|завершени[ея])\s+(?:всех\s+)?работ'
        r'(?:\s+по\s+(?:настоящему\s+)?договору)?')
_SEP = (r'\s*(?:[–—:\-]\s*)?(?:(?:установ\w*|определ\w*|продл\w*|перенос\w*|измен\w*)\s+)?'
        r'(?:(?:до|на|не\s+позднее)\s+)?')


def read(texts: list[str]) -> dict:
    """Read explicit clauses, not dates inferred from a neighbouring table."""
    # The PDF reader owns the supported spelling and validity of dates.
    from developaid_contract_documents import _WHEN, _date, _space

    candidates, warnings = [], []
    exact = re.compile(_END + _SEP + '(' + _WHEN + ')', re.I)
    moved = re.compile(_END + r'\s+с\s+(' + _WHEN + r')\s+на\s+(' + _WHEN + ')', re.I)
    for page, raw in enumerate(texts, 1):
        text = _space(raw)
        parsed_starts = set()
        duration = re.compile(_END + r'\s*[–—:\-]?\s*(?:не\s+позднее\s+|в\s+течение\s+|через\s+)?'
                              r'(\d{1,4})\s*(?:\([^)]{1,100}\))?\s*'
                              r'(?:(календарн\w*|рабоч\w*)\s+)?дн(?:ей|я|ь)\s+с\s+дат[ыа]\s+начала\s+работ', re.I)
        for match in duration.finditer(text):
            start = re.search(r'срок\s+начала\s+работ\s*[–—:\-]\s*(\d{2}\.\d{2}\.\d{4}[^.;]{0,490}|[^.;]{1,500})', text, re.I)
            quote = (start[0]+'. ' if start else '') + match[0]
            triggers = []
            dated = start and re.match(r'\d{2}\.\d{2}\.\d{4}', start[1])
            if start and not dated and re.search(r'оплат\w*\s+аванс', start[1], re.I):
                triggers.append('paid_advance')
            if start and not dated and re.search(r'акт\w*\s+передач\w*\s+строительн\w*\s+площадк', start[1], re.I):
                triggers.append('signed_site_handover')
            kind = 'working' if match[2] and match[2].lower().startswith('рабоч') else 'calendar' if match[2] else 'unspecified'
            candidates.append({'value': None, 'page': page, 'clause': '', 'quote': quote,
                               'conditional': True, 'duration_days': int(match[1]), 'days_kind': kind,
                               'start_conditions': triggers, 'start_quote': start[0] if start else ''})
            parsed_starts.add(match.start())
            warnings.append(f'Стр. {page}: срок задан как {match[1]} дней от начала работ. '
                            'Календарный юридический срок не подтверждён без всех условий начала.')
        for match, date_text in ([(m, m[1]) for m in exact.finditer(text)] +
                                 [(m, m[2]) for m in moved.finditer(text)]):
            parsed_starts.add(match.start())
            value = _date(date_text)
            before = text[max(0, match.start()-100):match.start()]
            clauses = [m for m in re.finditer(r'(?<![\d.])(\d+(?:\.\d+)+)\.?\s+', before)
                       if not _date(m[1])]
            clause = clauses[-1][1] if clauses else ''
            quote = text[match.start():min(len(text), match.end()+300)]
            if not value:
                warnings.append(f'Стр. {page}: дата окончания работ «{date_text}» не распознана.')
            candidates.append({'value': value, 'page': page, 'clause': clause, 'quote': quote,
                               'conditional': bool(re.search(r'при\s+условии', quote, re.I))})
        # A later relative condition cannot silently retain an earlier absolute
        # date. Its missing trigger is exposed instead of guessed from upload time.
        reference = re.compile(_END + r'\s*(?:[–—:\-]\s*)?(?:установлен\w*|определ\w*|согласно|'
                               r'в\s+соответствии|по)\b[^.;]{0,90}график\w*\s+производства\s+работ', re.I)
        references = [m for m in reference.finditer(text)
                      if not re.search(r'кажд\w*|корпус\w*|отдельн\w*|этап\w*', m[0], re.I)]
        references.extend(re.finditer(r'сроки\s+выполнения\s+работ\s+(?:установлены|определены)\s+в\s+'
                                     r'графике\s+производства\s+работ(?:\s*\([^)]{0,150}\))?', text, re.I))
        for match in references:
            candidates.append({'value': None, 'page': page, 'clause': '',
                               'quote': text[match.start():min(len(text), match.end()+100)],
                               'conditional': False, 'schedule_reference': True})
        relative = re.compile(_END + r'\s*[–—:\-]\s*((?:через|в\s+течение|согласно|в\s+соответствии|по\s+графику)\b[^;]{0,250})', re.I)
        for match in relative.finditer(text):
            if match.start() not in parsed_starts and not any(r.start() == match.start() for r in references):
                quote = text[match.start():match.end()]
                candidates.append({'value': None, 'page': page, 'clause': '', 'quote': quote,
                                   'conditional': True})
                warnings.append(f'Стр. {page}: окончание работ задано условием; календарная дата '
                                'не рассчитана без указанного основания.')
        known_starts = parsed_starts | {m.start() for m in references} | {
            m.start() for m in relative.finditer(text)}
        for match in re.finditer(_END, text, re.I):
            if match.start() in known_starts:
                continue
            before = text[max(0, match.start()-50):match.start()]
            after = text[match.end():match.end()+80]
            if re.search(r'(?:перенест\w*|измен\w*|продл\w*|установ\w*)\s*$', before, re.I) or \
                    re.match(r'\s*(?:[–—:\-]\s*)?(?:перенос\w*|измен\w*|продл\w*|установ\w*)\b',after,re.I):
                candidates.append({'value': None, 'page': page, 'clause': '',
                                   'quote': text[max(0, match.start()-50):match.end()+200],
                                   'conditional': True})
                warnings.append(f'Стр. {page}: условие окончания работ изменено, но новая '
                                'календарная дата не прочитана; прежний срок не подставлен.')
    dates = {c['value'] for c in candidates if c['value']}
    if len(dates) > 1:
        warnings.append('В тексте документа указаны разные даты окончания работ; срок не выбран автоматически.')
    known = candidates[0] if len(dates) == 1 and all(c['value'] for c in candidates) else None
    return {'deadline': known, 'candidates': candidates, 'changes_deadline': bool(candidates),
            'warnings': warnings}


def _day(value):
    try:
        return dt.date.fromisoformat(value).isoformat()
    except (TypeError, ValueError):
        return None


def _edition(record):
    agreement = record.get('agreement')
    identity = agreement or record.get('contract') or {}
    number = str(identity.get('number') or '')
    return (bool(agreement), identity.get('date') or '', int(number) if number.isdigit() else 0)


def _source(record, value):
    title = record.get('title') or ('Дополнительное соглашение' if record.get('agreement') else 'Договор')
    label = title + f" · стр. {value['page']}" + (f" · п. {value['clause']}" if value['clause'] else '')
    return {'kind': 'contract_document', 'label': label, 'sha256': record['sha256'],
            'page': value['page'], 'clause': value['clause'], 'quote': value['quote'],
            'conditional': value['conditional'], 'edition_date': _edition(record)[1],
            'agreement': record.get('agreement'),
            **{key: value[key] for key in ('duration_days', 'days_kind', 'start_conditions', 'start_quote') if key in value}}


def _referenced_schedule(records, cut):
    """Only an explicit term reference can use the dated annex's end as a deadline."""
    eligible = [r for r in records if not r.get('removed_at') and not r.get('act')
                and not (r.get('scan') and not r['scan'].get('confirmed_at'))
                and _day(_edition(r)[1]) and _edition(r)[1] <= cut
                and (r.get('schedule') or {}).get('lines')]
    if not eligible:
        return None
    latest = max(map(_edition, eligible))
    graphs = [r for r in eligible if _edition(r) == latest]
    # Two annexes of one edition are not resolved by upload order or filename.
    if len(graphs) != 1:
        return None
    graph = graphs[0]
    if graph['schedule'].get('assumption'):
        return None  # Estimated bar/week boundaries cannot become a legal date.
    lines = graph['schedule']['lines']
    if any(not _day(r.get('start')) or not _day(r.get('finish')) or r['start'] > r['finish']
           or r.get('date_precision') == 'chart_marks' for r in lines):
        return None
    return {'value': max(r['finish'] for r in lines), 'sha256': graph['sha256'],
            'pages': graph['schedule'].get('pages') or []}


def resolve(records: list[dict], cut: str) -> dict:
    """Latest explicit term on the cut; unrelated agreements preserve the earlier term."""
    result = {'deadline': None, 'source': None, 'history': [], 'warnings': [], 'state': 'unknown'}
    for record in records:
        if (record.get('terms') or {}).get('changes_deadline') and not _day(_edition(record)[1]) \
                and not record.get('removed_at') and not record.get('act') \
                and not (record.get('scan') and not record['scan'].get('confirmed_at')):
            result['warnings'].append('В документе есть условие окончания работ, но дата договора или ДС '
                                      'не прочитана: его место в редакциях не определено.')
    eligible = [r for r in records if not r.get('removed_at') and not r.get('act')
                and not (r.get('scan') and not r['scan'].get('confirmed_at'))
                and _day(_edition(r)[1]) and _edition(r)[1] <= cut
                and (r.get('terms') or {}).get('changes_deadline')]
    eligible.sort(key=_edition)
    groups = {}
    for record in eligible:
        groups.setdefault(_edition(record), []).append(record)
    for _, current in sorted(groups.items()):
        entries = []
        for record in current:
            terms = record['terms']
            result['warnings'].extend(terms.get('warnings') or [])
            for value in terms.get('candidates') or []:
                source = _source(record, value)
                deadline = value['value']
                if value.get('schedule_reference'):
                    graph = _referenced_schedule(records, cut)
                    if graph:
                        deadline = graph['value']
                        source.update(basis='contract_schedule_reference', schedule_sha256=graph['sha256'],
                                      schedule_pages=graph['pages'])
                    else:
                        result['warnings'].append('Условие окончания работ ссылается на ГПР, но действующее '
                                                  'приложение с однозначными датами не прочитано.')
                entries.append({'deadline': deadline, 'source': source})
        result['history'].extend(entries)
        dates = {e['deadline'] for e in entries}
        if len(dates) == 1 and None not in dates:
            result.update(deadline=entries[0]['deadline'], source=entries[0]['source'], state='known')
        else:
            result.update(deadline=None, source=None, state='unknown' if dates == {None} else 'conflicting')
            result['warnings'].append('В действующей редакции документы дают разные или непрочитанные сроки '
                                      'окончания работ; прежний срок не использован вместо нового.')
    graph = _referenced_schedule(records, cut)
    if result['deadline'] and graph and graph['value'] != result['deadline']:
        result['schedule_comparison'] = {'deadline': result['deadline'], 'schedule_finish': graph['value'],
                                         'schedule_sha256': graph['sha256'], 'schedule_pages': graph['pages']}
        result['warnings'].append('Дата окончания в условии договора отличается от окончания загруженного ГПР. '
                                  'Оба источника сохранены; срок договора не заменён датой графика.')
    result['warnings'] = list(dict.fromkeys(result['warnings']))
    return result


def printed_material_start(text):
    """Only a standalone dated material handover in the weekly chart footer."""
    if len(re.findall(r'срок\s+начала\s+работ', text, re.I)) != 1:
        return None
    match = re.search(
        r'^\s*\*?\s*срок начала работ\s*[-–—:]\s*(\d{2}\.\d{2}\.\d{4}) '
        r'\(дата передачи генподрядчиком подрядчику давальческого материала\)\.?\s*'
        r'\n\s*\*?\s*срок окончания работ\b', text, re.I | re.M)
    if match:
        try:
            return dt.datetime.strptime(match[1], '%d.%m.%Y').date().isoformat()
        except ValueError:
            return None
