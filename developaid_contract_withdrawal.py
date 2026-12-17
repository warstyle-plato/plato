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
