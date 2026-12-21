"""Conservative display hold on an inherited original chart. No signature decision."""
import datetime as dt
import hashlib
import re

import developaid_contract_identity_store as namespace


def _approved(record):
    evidence = record.get('signature_evidence') or {}
    marks = evidence.get('observations') or []
    if evidence.get('method') != 'visible_edo_text' or len(marks) != 1:
        return
    mark = marks[0]
    if not (mark.get('sent_mark') and mark.get('approved_mark')):
        return
    parts = mark['quote'].split('УТВЕРЖДЕНО')
    if len(parts) != 2 or 'ОТПРАВЛЕНО' not in parts[0]:
        return
    dates = [re.findall(r'\b\d\d\.\d\d\.\d\d \d\d:\d\d\b', part) for part in parts]
    if all(len(group) == 1 for group in dates):
        try:
            sent, approved = [dt.datetime.strptime(group[0], '%d.%m.%y %H:%M') for group in dates]
        except ValueError:
            return
        if sent <= approved:
            return approved.date().isoformat()


def _page(record, folders, index=0):
    import pymupdf
    sha = record['sha256']
    if not re.fullmatch('[a-f0-9]{64}', sha):
        return ''
    for folder in folders:
        pdf = folder / (sha + '.pdf')
        if pdf.is_file():
            raw = namespace.read_bytes(pdf, 20 * 1024 * 1024)
            if raw and hashlib.sha256(raw).hexdigest() == sha:
                with pymupdf.open(stream=raw, filetype='pdf') as doc:
                    return ' '.join(doc[index].get_text().split()) if index < len(doc) else ''
    return ''


def review_amendment(records, folders, state):
    """Flag a conditional withdrawal of the selected amended chart, without accepting it."""
    source = state.get('source') or {}
    edition = source.get('edition') or {}
    contract = source.get('contract') or {}
    if (not state.get('schedule') or edition.get('kind') != 'agreement'
            or not str(edition.get('number') or '').isdigit()
            or not contract.get('number') or not namespace.day(contract.get('date'))
            or not namespace.day(edition.get('date')) or not namespace.day(state.get('cut'))):
        return
    charts = [r for r in records if not r.get('removed_at') and r.get('sha256') == source.get('sha256')
              and r.get('contract') == contract and (r.get('schedule') or {}).get('lines')]
    prior = {k: edition[k] for k in ('date', 'number')}
    if len(charts) != 1 or charts[0].get('agreement') != prior:
        return
    label = 'Приложение № 2 «График производства работ»'
    date = '.'.join(reversed(prior['date'].split('-')))
    clause = (f'Стороны пришли к соглашению {label} исключить из состава приложений к Договору, '
              f'при этом, {label} в редакции Дополнительного соглашения № {prior["number"]} '
              f'от {date} утрачивает силу с даты подписания настоящего Соглашения.')
    found = []
    for body in records:
        agreement = body.get('agreement') or {}
        if (body.get('removed_at') or body.get('act') or body.get('scan') is not None
                or body.get('contract') != contract or body.get('estimates') or body.get('schedule')
                or not str(agreement.get('number') or '').isdigit() or not namespace.day(agreement.get('date'))
                or not prior['date'] < agreement['date'] <= state['cut'] or body.get('pages') != 2
                or not (body.get('terms') or {}).get('changes_deadline')):
            continue
        text = _page(body, folders, 1)
        match = re.search(r'(?:^| )(\d+)\. ' + re.escape(clause) + r'(?= |$)', text)
        if not match or text.count('График производства работ') != 2:
            continue
        note = (f"Пункт {match[1]} ДС № {agreement['number']} (стр. 2) исключает ГПР по ДС № "
                f"{prior['number']} с даты подписания. Проверьте подписи обеих сторон и дату. "
                "Сравнение с прежним графиком требует проверки.")
        found.append(dict(source=body['sha256'], chart=source['sha256'], page=2,
                          quote=match[0].strip(), note=note))
    if len(found) == 1:
        return found[0]


def amended_scope(records, folders, cut, price):
    """Project the signed replacement for this cut only. Never write into the document store."""
    from developaid_contract_files import _schedule_identity, _record, MAX_BYTES
    if not namespace.day(cut) or not price:
        return
    chart = _schedule_identity(records, cut)
    if not chart or not chart.get('agreement') or chart.get('gpr_status') != 'accepted':
        return
    prior, contract = chart['agreement'], chart.get('contract')
    state = dict(cut=cut, schedule=chart['schedule'], source=dict(sha256=chart['sha256'],
                 contract=contract, edition=dict(kind='agreement', **prior)))
    review = review_amendment(records, folders, state)
    if not review:
        return
    body = next(r for r in records if r['sha256'] == review['source'])
    agreement = body['agreement']
    if (price.get('source') or {}).get('sha256') != review['source']:
        from developaid_contract_price import resolve
        price = resolve(records, agreement['date'])
    if price.get('state') != 'known' or (price.get('source') or {}).get('sha256') != review['source']:
        return
    approved = _approved(body)
    if not approved or not agreement['date'] <= approved <= cut:
        return
    peers = [r for r in records if r is not body and not r.get('act') and not r.get('removed_at')
             and (r.get('agreement') or {}).get('date') == agreement['date']]
    if len(peers) != 1:
        return
    annex = peers[0]
    if (sum(r.get('sha256') == annex['sha256'] for r in records) != 1
            or annex.get('agreement') != agreement or annex.get('contract') != contract
            or annex.get('scan') is not None or annex.get('schedule') or _approved(annex) != approved):
        return
    label = 'Приложение № 1 «Расчет договорной стоимости»'
    date = '.'.join(reversed(prior['date'].split('-')))
    clause = (f'Стороны пришли к соглашению {label} к Договору изменить и изложить в новой редакции, '
              f'прилагаемой к настоящему Соглашению, при этом {label} к Договору в редакции '
              f'Дополнительного соглашения № {prior["number"]} от {date} утрачивает силу с даты подписания настоящего Соглашения.')
    if _page(body, folders).count(clause) != 1:
        return
    sha = annex['sha256']
    if not re.fullmatch('[a-f0-9]{64}', sha):
        return
    paths = [folder / (sha+'.pdf') for folder in folders if (folder / (sha+'.pdf')).is_file()]
    raw = namespace.read_bytes(paths[0], MAX_BYTES) if len(paths) == 1 else None
    if not raw or hashlib.sha256(raw).hexdigest() != sha:
        return
    try:
        fresh = _record(sha, annex['filename'], raw, annex['uploaded_at'], native_only=True, revised_annex=True)
    except (ValueError, RuntimeError, OSError):
        return
    estimates = fresh.get('estimates') or []
    if (fresh.get('schedule') or fresh.get('agreement') != agreement or fresh.get('contract') != contract or _approved(fresh) != approved
            or len(estimates) != 1 or estimates[0].get('scope') != 'full'
            or estimates[0].get('edition') != agreement or not estimates[0].get('positions')
            or estimates[0].get('additional_only') or fresh.get('estimate_composition')):
        return
    totals = [t for t in estimates[0]['totals'] if t.get('kind') == 'overall']
    if (len(totals) != 1 or totals[0].get('checked') is not True or not price.get('amount')
            or totals[0].get('amount') != price['amount']):
        return
    if estimates[0].get('annex') != '1':
        return
    chart['withdrawal_observed'] = approved
    annex.pop('estimate_discovery', None)
    annex['warnings'] = list(fresh.get('warnings') or [])
    annex['estimates'] = estimates
    annex['schedule_withdrawal'] = dict(source=body['sha256'], approved=approved, page=2, quote=review['quote'],
        note=f"ДС № {agreement['number']} заменило РДС и исключило ГПР по ДС № {prior['number']}. "
             f"Дата утверждения по отметкам ЭДО — {'.'.join(reversed(approved.split('-')))}. "
             "Отставание по прежнему графику не рассчитывается.")
    return sha


def original_scope(records, folders, cut, price):
    """Only one original chart and one dated amendment with its own full RDS."""
    active = [r for r in records if not r.get('removed_at') and not r.get('act')]
    charts = [r for r in active if (r.get('schedule') or {}).get('lines')]
    amendments = [r for r in active if r.get('agreement')]
    if len(charts) != 1 or len(amendments) != 2:
        return
    chart = charts[0]
    body, annex = sorted(amendments, key=lambda r: bool(r.get('estimates')))
    contract = chart.get('contract') or {}
    agreement = body['agreement']
    if (not namespace.day(cut) or chart.get('gpr_status') != 'accepted'
            or price.get('state') != 'known' or not price.get('amount')
            or (price.get('source') or {}).get('sha256') != body['sha256']
            or not namespace.day(contract.get('date')) or not namespace.day(agreement.get('date'))
            or chart.get('agreement') or not contract.get('number') or not contract.get('date')
            or any(r.get('scan') is not None or r.get('contract') != contract for r in amendments + charts)
            or agreement != annex['agreement'] or not agreement.get('number')
            or not agreement.get('date') or body.get('pages') != 1 or body.get('estimates')
            or [e.get('scope') for e in annex.get('estimates') or []] != ['full']):
        return
    approved = _approved(body)
    if not approved or approved != _approved(annex) or not contract['date'] < agreement['date'] <= approved <= cut:
        return
    estimate, = annex['estimates']
    totals = [t for t in estimate.get('totals') or [] if t.get('kind') == 'overall']
    if (estimate.get('annex') != '1' or estimate.get('additional_only') or annex.get('estimate_composition')
            or len(totals) != 1 or totals[0].get('checked') is not True
            or totals[0].get('amount') != price['amount']):
        return
    date = '.'.join(reversed(contract['date'].split('-')))
    name = 'Приложение № 2 «График производства работ»'
    clause = (f'Стороны пришли к соглашению {name} исключить из состава приложений к Договору, '
              f'при этом, {name} в редакции от {date} утрачивает силу с даты подписания настоящего Соглашения.')
    text = _page(body, folders)
    label = 'Приложение № 1 «Расчет договорной стоимости»'
    replacement = (f'Стороны пришли к соглашению {label} к Договору изменить и изложить в новой редакции, '
                   f'прилагаемой к настоящему Соглашению, при этом, {label} в редакции от {date} '
                   'утрачивает силу с даты подписания настоящего Соглашения.')
    if text.count(replacement) != 1:
        return
    match = re.search(r'(?:^| )(\d+)\. ' + re.escape(clause) + r'(?= |$)', text)
    if not match or text.count('График производства работ') != 2:
        return
    header = f"Приложение № 2 к Договору подряда № {contract['number']} от {date}"
    if not re.search(re.escape(header) + r'(?= |$)', _page(chart, folders)) or not _page(annex, folders):
        return
    chart['withdrawal_observed'] = approved
    annex['schedule_withdrawal'] = {
        'source': body['sha256'], 'page': 1, 'quote': match[0].strip(), 'approved': approved,
        'note': f"Пункт {match[1]} ДС № {agreement['number']} (стр. 1) исключает ГПР от {date}. "
                "Его даты не перенесены в новую РДС. Основание проверки — видимые отметки ЭДО, "
                "электронные подписи не проверены."}
    # Display evidence only. Never project contract dates onto schedule rows.
    intervals = re.findall(
        r'«2\.4\. Сроки выполнения Работ: - начало Работ [–—-] (\d{2}\.\d{2}\.\d{4}); '
        r'- окончание Работ [–—-] (\d{2}\.\d{2}\.\d{4})\.', text, re.I)
    if len(intervals) == 1:
        start, finish = ('-'.join(reversed(value.split('.'))) for value in intervals[0])
        deadline = (body.get('terms') or {}).get('deadline') or {}
        if (namespace.day(start) and namespace.day(finish) and start <= finish
                and deadline.get('value') == finish and deadline.get('clause') == '2.4'):
            annex['schedule_withdrawal']['contract_period'] = dict(start=start, finish=finish, clause='2.4')



def _act_price_warning(text):
    """Flag conflicting orders of magnitude only. Never infer a corrected amount."""
    import unicodedata
    field = ' '.join(unicodedata.normalize('NFKC', text).lower().split())
    match = re.match(
        r'(\d{1,3}(?: \d{3}){1,4}|\d{4,15})([,.]\d{2})? '
        r'\(([а-яё ]{2,240})\) руб(?:ль|ля|лей)\b', field)
    if not match:
        return ''
    digits, decimal, words = match.groups()
    scales = {'тысяча': 1, 'тысячи': 1, 'тысяч': 1, 'миллион': 2, 'миллиона': 2,
              'миллионов': 2, 'миллиард': 3, 'миллиарда': 3, 'миллиардов': 3,
              'триллион': 4, 'триллиона': 4, 'триллионов': 4}
    tokens = words.split()
    if not tokens or any(word not in scales and word not in _NUMERALS for word in tokens):
        return ''
    order = max(scales.get(word, 0) for word in tokens)
    if int(digits.replace(' ', '')) and order != (len(digits.replace(' ', '').lstrip('0')) - 1) // 3:
        return (f' На стр. 1 сумма цифрами «{digits}{decimal or ""}» не совпадает с суммой прописью. '
                'Сверьте итоговый акт с КС-3.')
    return ''


_NUMERALS = frozenset("""
ноль один одна два две три четыре пять шесть семь восемь девять десять одиннадцать двенадцать
тринадцать четырнадцать пятнадцать шестнадцать семнадцать восемнадцать девятнадцать двадцать
тридцать сорок пятьдесят шестьдесят семьдесят восемьдесят девяносто сто двести триста четыреста
пятьсот шестьсот семьсот восемьсот девятьсот
""".split())


def completion_review(records, folders, plan, cut):
    """A dated full-scope statement can qualify a balance, never replace KS evidence."""
    from developaid_contract_documents import _date, _shown
    editions = [e for e in plan.get('editions') or [] if e.get('in_force')]
    if len(editions) != 1 or plan.get('cut') != cut:
        return
    edition = editions[0]
    estimates = [r for r in records if r.get('sha256') == edition.get('estimate_sha256')]
    if len(estimates) != 1 or estimates[0].get('removed_at') or not estimates[0].get('estimates'):
        return
    contract = estimates[0].get('contract') or {}
    if not contract.get('number') or not contract.get('date'):
        return
    candidates = [r for r in records if r.get('contract') == contract and not r.get('removed_at')
                  and r.get('pages') == 1 and not any(r.get(k) for k in
                  ('scan', 'estimates', 'act', 'agreement', 'schedule')) and _approved(r)]
    found = []
    for record in candidates:
        approved = _approved(record)
        if approved > cut:
            continue
        try:
            text = _page(record, folders)
        except (ValueError, RuntimeError, OSError):
            continue
        title = re.match(r'Договор подряда № (\S+) от (\d{2}\.\d{2}\.\d{4}) ИТОГОВЫЙ АКТ '
                         r'г\. .{1,60}? «(\d{1,2})» ([а-я]+ \d{4}) года 1\. ', text)
        if (not title or title[1] != contract['number'] or _date(title[2]) != contract['date']
                or text.count('ИТОГОВЫЙ АКТ') != 1 or text.count('Фактические сроки окончания работ') != 1
                or 'Подрядчик выполнил в полном объеме Работы, а именно:' not in text
                or 'Фактические сроки окончания работ' not in text
                or 'Замечания отсутствуют 2. Настоящий Итоговый Акт' not in text):
            continue
        dates = re.findall(r'\b\d{1,2} [а-я]+ \d{4} года', text.split('Фактические сроки окончания работ', 1)[1]
                           .split('Замечания отсутствуют', 1)[0])
        day = _date(title[3]+' '+title[4])
        if (not day or len(dates) != 1 or _date(dates[0][:-5]) != day
                or not max(contract['date'], edition.get('date') or '', edition.get('start') or '') <= day <= approved):
            continue
        if any(day < ((other.get('agreement') or {}).get('date') or '') <= cut
               for other in records if not other.get('removed_at') and other.get('contract') == contract):
            continue
        note = (f"В итоговом акте от {_shown(day)} указано полное выполнение. "
                "Расхождения РДС и КС сами по себе не определяют остаток работ.")
        price_field = text.split('Фактические сроки окончания работ', 1)[1].split('Замечания отсутствуют', 1)[0]
        note += _act_price_warning(price_field.partition(dates[0])[2])
        found.append(dict(source=record['sha256'], page=1, date=day, approved=approved, note=note))
    if len(found) == 1:
        return found[0]
