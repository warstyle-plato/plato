"""A legal term may be current independently of a stale selected price.

Inputs are captured by the native PDF reader inside one pinned ownership read.
Only that producer may turn them into a term witness; a saved row alone cannot.
"""
from __future__ import annotations

import copy

import developaid_contract_identity as identity
import developaid_contract_identity_store as store
import developaid_contract_terms as terms

SCHEMA = 'contract-term-admission-v1'
FIELDS = ('document_sha256', 'price_sha256', 'binding_identity_sha256', 'edition_sha256',
          'terms_sha256', 'reader_version_sha256', 'withdrawal_marker_present',
          'withdrawal_status', 'withdrawal_sha256', 'scan_confirmation_sha256',
          'scan_confirmation_status', 'scan_confirmation_present')


def _evidence(record):
    scan = record.get('scan') or {}
    return {**identity.document_evidence(record, record['sha256']),
            'withdrawal_marker_present': bool(record.get('removed_at')),
            'withdrawal_status': identity._time_status(record.get('removed_at'), 'not_marked'),
            'withdrawal_sha256': store.digest(record.get('removed_at')),
            'scan_confirmation_sha256': store.digest(scan.get('confirmed_at')),
            'scan_confirmation_status': identity._time_status(scan.get('confirmed_at'), 'unconfirmed'),
            'scan_confirmation_present': bool(scan.get('confirmed_at'))}


def _context(project, identifier, cut):
    import developaid_contract_ownership as ownership
    context = ownership._CONTEXT.get()
    if context is None or context.project != project.strip() or context.cut != cut:
        return None
    pair = context.pairs.get(identifier)
    if pair not in context.corrections or pair not in context.binding_pins:
        return None
    event = context.active_events.get(pair) or {}
    if event.get('action') != 'correct_sources' or event.get('event_id') != context.corrections[pair]['event_id']:
        return None
    return context


def _key(context, identifier, cut, source_ids):
    pair = context.pairs[identifier]
    return ('native-legal-terms', identifier, cut, tuple(sorted(source_ids)),
            context.head, context.binding_pins[pair])


def capture(project, identifier, cut, source_ids, records, result):
    """Keep ephemeral source facts; never accept a term or mutate a source file."""
    context = _context(project, identifier, cut)
    if context is None:
        return
    source_ids = sorted(set(source_ids or []))
    # External document owners require their own native membership/pin. Do not
    # silently extend a correction family while displaying a date.
    if not {identifier, *source_ids} <= set(context.pairs[identifier]):
        return
    source = result.get('source') or {}
    edition = source.get('edition_date')
    ambiguous = False
    for record in records:
        if record.get('removed_at') or record.get('act'):
            continue
        day = terms._day(terms._edition(record)[1])
        if day and day > cut:
            continue
        if (record.get('terms') or {}).get('changes_deadline') and day is None:
            ambiguous = True
        # A proposed newer legal scan can still contain an unread amendment.
        # An older source does not erase a later, explicit, confirmed clause.
        if (record.get('scan') is not None and not record['scan'].get('confirmed_at')
                and (not day or not edition or day >= edition)):
            ambiguous = True
    witness = {'result': copy.deepcopy(result), 'ambiguous': ambiguous,
               'records': [{**_evidence(record), 'contract': copy.deepcopy(record.get('contract'))}
                           for record in records]}
    key = _key(context, identifier, cut, source_ids)
    if key in context.source_cache:
        if context.source_cache[key] != witness:
            from developaid_contract_ownership import OwnershipProblem
            raise OwnershipProblem('Условия договора изменились во время чтения. Обновите договоры.')
        return  # Repeated reads keep the original immutable input object.
    context.source_cache[key] = witness


def build(project, event, cut, documents, bindings, *, safe_sources, cache):
    """Qualify only an explicit current clause under the active native journal."""
    role = event['payload']['roles']['documents_raw_id']
    context = _context(project, role, cut)
    if context is None or cache is not context.source_cache or not safe_sources or documents.get('id') != role:
        return None
    pair = context.pairs[role]
    if context.active_events[pair]['event_id'] != event['event_id'] or store.digest(bindings) != context.binding_pins[pair]:
        return None
    source_ids = sorted(set(documents.get('document_source_ids') or []))
    inputs = cache.get(_key(context, role, cut, source_ids))
    current = documents.get('deadline_documents') or {}
    source = current.get('source') or {}
    date = terms._day(current.get('deadline'))
    if (not inputs or inputs['ambiguous'] or inputs['result'] != current or current.get('state') != 'known'
            or not date or date != documents.get('deadline') or source != documents.get('deadline_source')
            or source.get('kind') != 'contract_document' or type(source.get('conditional')) is not bool
            or source.get('basis') or not store.HASH.fullmatch(str(source.get('sha256') or ''))
            or type(source.get('page')) is not int or source['page'] < 1
            or not isinstance(source.get('clause'), str) or not source.get('quote')
            or not terms._day(source.get('edition_date')) or source['edition_date'] > cut):
        return None
    owners = {role, *source_ids}
    cards = [card for card in bindings.get('cards') or [] if card.get('raw_id') in owners]
    if {card['raw_id'] for card in cards} != owners:
        return None
    bound = [document for card in cards for document in card.get('documents') or []]
    observed = inputs['records']
    if {d['document_sha256'] for d in bound} != {d['document_sha256'] for d in observed}:
        return None
    for record in observed:
        matches = [d for d in bound if d['document_sha256'] == record['document_sha256']]
        if not matches or any(any(d.get(key) != record[key] for key in FIELDS) for d in matches):
            return None
    origin = next((record for record in observed if record['document_sha256'] == source['sha256']), None)
    if (origin is None or origin['withdrawal_marker_present']
            or origin['withdrawal_status'] != 'not_marked'
            or origin['scan_confirmation_status'] == 'unknown'):
        return None
    import developaid_monitor_contracts as contracts
    header = origin.get('contract') or {}
    header_key = (contracts._contract_number(header.get('number'), reference=True), terms._day(header.get('date')))
    family = {(contracts._contract_number(member['identity'].get('contract'), reference=True),
               terms._day(member['identity'].get('contract_date')))
              for member in event['payload']['members'] if member['source_date'] <= cut}
    if not all(header_key) or header_key not in family or store.digest(header) != origin['binding_identity_sha256']:
        return None
    proof = {'schema': SCHEMA, 'date': date, 'cut': cut, 'decision_id': event['event_id'],
             'documents_raw_id': role, 'member_ids': list(pair), 'source': copy.deepcopy(source),
             'terms_sha256': store.digest(current), 'inputs_sha256': store.digest(inputs),
             'bindings_sha256': context.binding_pins[pair], 'read_guard': store.digest(context.pin())}
    return {**proof, 'proof_sha256': store.digest(proof)}


def admitted_date(row):
    """Validate the sealed producer's term projection, never derive one from a date."""
    try:
        return _admitted_date(row)
    except (TypeError, ValueError, KeyError, AttributeError, store.IdentityProblem):
        return None


def _admitted_date(row):
    choice, owned = row.get('source_correction') or {}, row.get('logical_ownership') or {}
    proof = choice.get('term_admission')
    if not isinstance(proof, dict) or set(proof) != {
            'schema', 'date', 'cut', 'decision_id', 'documents_raw_id', 'member_ids', 'source',
            'terms_sha256', 'inputs_sha256', 'bindings_sha256', 'read_guard', 'proof_sha256'}:
        return None
    if proof['schema'] != SCHEMA or store.digest({k: v for k, v in proof.items() if k != 'proof_sha256'}) != proof['proof_sha256']:
        return None
    if any(not isinstance(proof[key], str) or not store.HASH.fullmatch(proof[key]) for key in (
            'decision_id', 'documents_raw_id', 'terms_sha256', 'inputs_sha256', 'bindings_sha256', 'read_guard')):
        return None
    roles, guard = choice.get('roles') or {}, choice.get('input_guard') or {}
    if (owned.get('resolution_kind') != 'source_correction' or owned.get('financial_acceptance_required') is not False
            or owned.get('decision_id') != choice.get('decision_id') or proof['decision_id'] != choice.get('decision_id')
            or choice.get('source_policy') != 'follow_selected_native_v1'
            or proof['documents_raw_id'] != roles.get('documents_raw_id')
            or proof['documents_raw_id'] != ((choice.get('provenance') or {}).get('documents') or {}).get('raw_id')
            or proof['cut'] != guard.get('cut') or proof['read_guard'] != choice.get('read_guard')
            or proof['read_guard'] != store.digest(guard)
            or proof['member_ids'] != sorted(row.get('raw_member_ids') or [])
            or not any(item.get('member_ids') == proof['member_ids'] and item.get('sha256') == proof['bindings_sha256']
                       for item in guard.get('bindings') or [])):
        return None
    current = row.get('deadline_documents') or {}
    source = current.get('source') or {}
    date = terms._day(proof['date'])
    if (not date or date != row.get('deadline') or date != current.get('deadline') or current.get('state') != 'known'
            or source != proof['source'] or source != row.get('deadline_source')
            or store.digest(current) != proof['terms_sha256'] or source.get('kind') != 'contract_document'
            or type(source.get('conditional')) is not bool or source.get('basis')):
        return None
    return date
