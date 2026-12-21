"""Read-only cross-check of a pending lift estimate against a pending bar chart."""
import datetime as dt
import hashlib
import re


def _same_headers(records, folder, contract):
    import pymupdf
    import developaid_contract_documents as documents
    import developaid_contract_identity_store as store
    from developaid_contract_files import MAX_BYTES
    try:
        for record in records:
            sha = record['sha256']
            if not re.fullmatch('[a-f0-9]{64}', sha):
                return False
            data = store.read_bytes(folder / (sha + '.pdf'), MAX_BYTES)
            if not data or hashlib.sha256(data).hexdigest() != sha:
                return False
            with pymupdf.open(stream=data, filetype='pdf') as pdf:
                if not len(pdf) or len(pdf) != record.get('pages'):
                    return False
                head = documents.identity(' '.join(pdf[0].get_text().split()))
                if head.get('contract') != contract or head.get('agreement'):
                    return False
    except (OSError, store.IdentityProblem, RuntimeError, ValueError, pymupdf.FileDataError):
        return False
    return True


def preview(card, folders):
    from developaid_contract_rds import _lift_scope_review, _platform_scope_review, _operation_question
    state, plan = card['gpr'], card['plan']
    reads, discoveries = state.get('read_observations') or [], card.get('estimate_discoveries') or []
    if (len(reads) != 1 or len(discoveries) != 1 or len(folders) != 1 or plan.get('editions')
            or plan.get('in_force') or state.get('cut') != plan.get('cut')
            or any(state.get(k) for k in ('source', 'schedule', 'preview', 'pending', 'history',
                    'withdrawal_sources', 'withdrawal_review', 'activation_candidate_set'))):
        return []
    read, discovery = reads[0], discoveries[0]
    candidate = read.get('candidate') or {}
    contract = candidate.get('contract') or {}
    estimates = discovery.get('estimates') or []
    if (len(estimates) != 1 or estimates[0].get('annex') != '2.2' or estimates[0].get('scope') != 'full'
            or estimates[0].get('edition') or candidate.get('agreement') or not contract.get('number')
            or read.get('state') != 'pending_source_review' or discovery.get('state') != 'pending'
            or any(v.get('financial_adoption') is not False or v.get('excluded_from_active_calculation') is not True
                   for v in (read, discovery))):
        return []
    try:
        if dt.date.fromisoformat(contract['date']) > dt.date.fromisoformat(plan['cut']):
            return []
    except (ValueError, KeyError, TypeError):
        return []
    docs = card['documents']
    by_hash = {d['sha256']: d for d in docs}
    graph = read.get('source_pdf_sha256')
    estimate = discovery['source']['sha256']
    if (len(docs) != 3 or len(by_hash) != 3 or graph == estimate or graph not in by_hash
            or estimate not in by_hash or read['source']['sha256'] != graph
            or any(d.get('agreement') or d.get('removed_at') or d.get('schedule_withdrawal')
                   or d.get('estimates') or d.get('contract') not in (None, contract)
                   or d.get('schedule') and d['sha256'] != graph for d in docs)):
        return []
    schedule = candidate.get('schedule') or {}
    lines = schedule.get('lines') or []
    positions = estimates[0].get('positions') or []
    if (not lines or not positions or len(positions) > 64
            or any(not isinstance(x, dict) or not isinstance(x.get('code'), str) or not x['code'].strip()
                   or not isinstance(x.get('name'), str) for x in lines)
            or len({x['code'] for x in lines}) != len(lines)
            or not _same_headers(docs, folders[0], contract)):
        return []
    unfit = {x['code']: 'Нет полосы' for x in lines if not x.get('start') or not x.get('finish')}
    chart = dict(schedule, unfit=unfit)
    rows, used, labels = [], set(), set()
    for p in positions:
        steps = _lift_scope_review(p, chart) or _platform_scope_review(p, chart, positions)
        if not steps or p.get('quantity') != 1:
            return []
        label = steps[0].get('lift') or 'Подъёмная платформа'
        codes = {x['code'] for x in steps}
        if label in labels or used & codes:
            return []
        labels.add(label)
        used.update(codes)
        rows.append(dict(number=p['number'], label=label, steps=steps,
                         question=_operation_question(p, steps, chart)))
    return rows
