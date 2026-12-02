"""Explicit, source-bound RDS parts of one contract-price declaration.

A directory, upload order or a coincidentally matching sum never declares a
composition. All independently named annexes and their checked printed totals
must be present in the same native contract and legal edition.
"""
from __future__ import annotations

import copy
from decimal import Decimal
import math
import re

READER_VERSION = 1
_COMPOSITION = re.compile(r'складывается\s+из\s*:', re.I)
_PART = re.compile(r'Расч[её]т[уыа]?\s+договорной\s+стоимости\s*№\s*(\d+)\s*'
                   r'\(\s*Приложени[ея]\s*№\s*(\d+(?:\.\d+)*)\s+к\s+Договору\s*\)\s*'
                   r'в\s+размере\s+', re.I)


def needs_read(record):
    return bool(record.get('scan') is None and not record.get('act') and any(
        _COMPOSITION.search(candidate.get('quote') or '')
        for candidate in (record.get('price') or {}).get('candidates') or []))


def _money(value):
    return type(value) in (int, float) and math.isfinite(value)


def _equal(left, right):
    return _money(left) and _money(right) and abs(Decimal(str(left))-Decimal(str(right))) <= Decimal('.005')


def read(texts):
    from developaid_contract_documents import _space
    from developaid_contract_price import _DECLARATION, _MONEY, _value, _tax_context
    from developaid_monitor_ledgers import amount_basis
    found = []
    for page, raw in enumerate(texts, 1):
        text = _space(raw)
        for declaration in _DECLARATION.finditer(text):
            full = _MONEY.match(text, declaration.end())
            if full is None:
                continue
            marker = _COMPOSITION.search(text, full.end(), min(len(text), full.end()+180))
            if marker is None:
                continue
            # The quoted replacement clause owns this list. Later clauses
            # naming annexes cannot supply missing amounts to it.
            close = text.find('»', marker.end())
            tail = text[marker.end():close if close >= 0 else len(text)]
            references = list(_PART.finditer(tail))
            total, problem = _value(full)
            basis = amount_basis(_tax_context(text, full.end()))
            parts = []
            for index, reference in enumerate(references):
                segment = tail[reference.end():references[index+1].start() if index+1<len(references) else len(tail)]
                amount = _MONEY.match(segment)
                value, reason = _value(amount)
                tax = _tax_context(segment, amount.end()) if amount else ''
                parts.append({'estimate_number': reference[1], 'annex': reference[2], 'amount': value,
                              'amount_basis': amount_basis(tax), 'quote': tail[reference.start():reference.end()]+segment})
                problem = problem or reason
            if not 2 <= len(parts) <= 8:
                problem = problem or 'В условии состава РДС не прочитаны все самостоятельные приложения.'
            elif len({p['annex'] for p in parts}) != len(parts) or len({p['estimate_number'] for p in parts}) != len(parts):
                problem = problem or 'В условии состава повторяется номер приложения или расчёта.'
            elif basis not in {'with_vat', 'without_vat'} or any(p['amount_basis'] != basis for p in parts):
                problem = problem or 'Общая база НДС цены и частей РДС не подтверждена.'
            elif not all(_money(p['amount']) for p in parts) or not _equal(sum(p['amount'] for p in parts), total):
                problem = problem or 'Суммы названных приложений не совпали с полной ценой условия.'
            found.append({'page': page, 'quote': text[declaration.start():close+1 if close >= 0 else len(text)],
                          'total': total, 'amount_basis': basis, 'parts': parts,
                          'state': 'unknown' if problem else 'known', 'reason': problem})
    return {'reader_version': READER_VERSION, 'declarations': found}


def _identity(record):
    from developaid_contract_documents import _contract_number
    from developaid_contract_terms import _day, _edition
    contract = record.get('contract') or {}
    if not contract.get('number') or not _day(contract.get('date')) or not _day(_edition(record)[1]):
        return None
    return (_contract_number(contract['number']), contract['date'], _edition(record))


def resolve(records):
    """Return trigger/source projections; original document records stay intact."""
    groups = {}
    for record in records:
        identity = _identity(record)
        if identity is not None:
            groups.setdefault(identity, []).append(record)
    triggers, suppressed = {}, set()
    for group in groups.values():
        declarations = [(record, value) for record in group
                        for value in (record.get('estimate_composition') or {}).get('declarations') or []]
        pending = [record for record in group if needs_read(record) and
                   (record.get('estimate_composition') or {}).get('reader_version') != READER_VERSION]
        if not declarations and not pending:
            continue
        reason = ''
        declarer, condition = declarations[0] if declarations else (pending[0], {})
        if pending:
            reason = 'Условие полного состава РДС требует обновления разбора исходного PDF.'
        elif len(declarations) != 1 or condition.get('state') != 'known':
            reason = condition.get('reason') or 'Условие полного состава РДС неоднозначно.'
        wanted = condition.get('parts') or []
        candidates = {}
        for record in group:
            for index, estimate in enumerate(record.get('estimates') or []):
                candidates.setdefault(estimate.get('annex'), []).append((record,index,estimate))
        members, estimates = [], []
        if not reason:
            if set(candidates) != {part['annex'] for part in wanted}:
                reason = 'Не все названные приложения РДС представлены однозначно; полный план не выбран.'
            for part in wanted:
                matches = candidates.get(part['annex']) or []
                if len(matches) != 1:
                    reason = reason or 'Приложение РДС отсутствует или представлено несколькими исходниками.'
                    continue
                record, index, estimate = matches[0]
                totals = [t for t in estimate.get('totals') or [] if t.get('kind') == 'overall']
                from developaid_monitor_ledgers import amount_basis
                if (estimate.get('scope') != 'full' or not estimate.get('positions')
                        or estimate.get('edition') not in (None, record.get('agreement'))
                        or len(totals) != 1 or totals[0].get('checked') is not True
                        or not _equal(totals[0].get('amount'), part['amount'])
                        or amount_basis(totals[0].get('label') or '') != condition.get('amount_basis')):
                    reason = reason or 'Полный состав, редакция или проверенный итог приложения РДС не совпал с условием договора.'
                    continue
                source = {'sha256':record['sha256'], 'title':record['title'], 'filename':record.get('filename') or '',
                          'estimate_index':index, 'annex':part['annex']}
                members.append(source)
                estimates.append({**copy.deepcopy(estimate), 'source_document':source})
        proof = {'state':'unknown' if reason else 'known', 'reason':reason,
                 'declaration_sha256':declarer['sha256'], 'declaration_page':condition.get('page'),
                 'declaration_quote':condition.get('quote'), 'declared_total':condition.get('total'),
                 'amount_basis':condition.get('amount_basis'), 'sources':members,
                 'declared_annexes':[part['annex'] for part in wanted]}
        source = {**declarer, 'title':declarer['title']+' · полный состав РДС',
                  'estimates':estimates if not reason else [], 'estimate_composition':proof}
        triggers[group[-1]['sha256']] = source
        suppressed.update(record['sha256'] for record in group if record.get('estimates'))
        # A foreign contract/date is never a fallback for a missing named
        # part of this legal edition. Native ownership normally rejects it
        # before this projection; retained mixed metadata must fail closed too.
        from developaid_contract_terms import _edition
        suppressed.update(record['sha256'] for record in records
                          if record.get('estimates') and _edition(record) == _edition(declarer))
    return triggers, suppressed


def document(current, documents):
    """An ephemeral comparison view, with every original per-part identity."""
    composition = current.get('estimate_composition')
    if composition is None:
        return documents.get(current.get('estimate_sha256'))
    if composition.get('state') != 'known':
        return None
    anchor = documents.get(composition.get('declaration_sha256'))
    if anchor is None:
        return None
    estimates = []
    for source in composition.get('sources') or []:
        record = documents.get(source['sha256'])
        if record is None or not 0 <= source['estimate_index'] < len(record.get('estimates') or []):
            return None
        estimate = record['estimates'][source['estimate_index']]
        if estimate.get('annex') != source['annex']:
            return None
        estimates.append({**estimate,'source_document':source})
    return {**anchor,'title':current.get('estimate') or anchor['title'],'estimates':estimates,
            'estimate_composition':composition}


def source(estimate, fallback):
    return (estimate.get('source_document') or {}).get('sha256') or fallback
