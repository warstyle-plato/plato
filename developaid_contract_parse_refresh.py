"""Finite, guarded preparation of derived PDF reads, one PDF per native job.

No identity/source decision is appended and no financial input is imported.
The same bounded source-corpus and fresh-proof phases serve preparation and reads.
"""
from __future__ import annotations

import contextlib
import copy
import hashlib
import os
import re
import stat
import document_processing

import developaid_contract_documents as documents
import developaid_contract_relative_start as relative_start
import developaid_contract_files as files
import developaid_contract_estimate_composition as composition
import developaid_contract_identity as identity
import developaid_contract_identity_store as store
import developaid_contract_ownership as ownership
import developaid_monitor_contracts as contracts
import developaid_monitor_ledgers as ledgers
from developaid_contract_metadata_budget import MetadataBudget


class PreparationChanged(files.ContractFilesProblem):
    pass


def _corpus(project, cut):
    """Native archive bytes, manifest bytes, roster and namespace generation."""
    folder = identity._safe_path(project, 'cumulative')
    entries = list(folder.iterdir()) if folder.exists() else []
    if len(entries) > identity.MAX_ARCHIVES*4+16:
        raise files.ContractFilesProblem('Число файлов архивов превышает предел подготовки.')
    manifest_bytes = 0
    for path in entries:
        if path.is_symlink():
            raise PreparationChanged('Происхождение архива не подтверждено. Обновите договоры.')
        if path.suffix == '.json' and identity.SNAP.fullmatch(path.stem):
            size = path.stat().st_size
            if size > ledgers.MAX_PARSED_BYTES:
                raise files.ContractFilesProblem('Метаданные архива превышают предел подготовки.')
            manifest_bytes += size
    if manifest_bytes > identity.MAX_TOTAL_ARCHIVE_BYTES:
        raise files.ContractFilesProblem('Объём метаданных архивов превышает предел подготовки.')
    snapshots = [item for item in ledgers.list_snapshots(project)
                 if contracts._date(item.get('taken_at')) and item['taken_at'] <= cut]
    roster = sorted(item['snapshot_id'] for item in snapshots)
    if len(roster) > identity.MAX_ARCHIVES or len(set(roster)) != len(roster):
        raise files.ContractFilesProblem('Состав архивов превышает предел подготовки документов.')
    if any(item['snapshot_id'][:10] != item['taken_at'] for item in snapshots):
        raise PreparationChanged('Дата архива изменилась. Обновите договоры.')
    witnesses, total = [], 0
    for sid in roster:
        if not isinstance(sid, str) or not identity.SNAP.fullmatch(sid):
            raise files.ContractFilesProblem('Идентичность архива для подготовки документов не подтверждена.')
        path = identity._safe_path(project, 'cumulative', sid+'.zip')
        raw = store.read_bytes(path, 20*1024*1024)
        total += len(raw or b'')
        if raw is None or hashlib.sha256(raw).hexdigest() != sid[11:]:
            raise PreparationChanged('Исходный архив изменился. Обновите договоры.')
        if total > identity.MAX_TOTAL_ARCHIVE_BYTES:
            raise files.ContractFilesProblem('Объём архивов превышает предел подготовки документов.')
        manifest = store.read_bytes(identity._safe_path(project, 'cumulative', sid+'.json'), ledgers.MAX_PARSED_BYTES)
        if manifest is None:
            raise PreparationChanged('Метаданные архива изменились. Обновите договоры.')
        witnesses.append({'snapshot_id': sid, 'bytes': len(raw), 'sha256': sid[11:],
                          'manifest_sha256': hashlib.sha256(manifest).hexdigest(), 'manifest_bytes': len(manifest)})
    # Two verified archive passes stay within the existing ownership bound.
    if total*2 > ownership.MAX_VERIFIED_READ_BYTES:
        raise files.ContractFilesProblem('Объём повторной проверки архивов превышает предел подготовки.')
    return {'source_context': ledgers.snapshot_job_context(project), 'archives': witnesses}


def _folder_roster(project, identifiers):
    """Identity/absence only; never create a document directory for planning."""
    paths=[store.project_root(project),identity._safe_path(project,'contract_documents')]
    paths.extend(identity._safe_path(project,'contract_documents',value) for value in sorted(identifiers))
    result=[]
    for path in paths:
        try:
            info=path.lstat()
        except FileNotFoundError:
            result.append(None)
            continue
        if not stat.S_ISDIR(info.st_mode) or stat.S_ISLNK(info.st_mode):
            raise PreparationChanged('Происхождение каталога документов не подтверждено. Обновите договоры.')
        result.append((info.st_dev,info.st_ino,stat.S_IMODE(info.st_mode),info.st_uid,info.st_gid))
    return result


@contextlib.contextmanager
def _locked_existing(folder, expected):
    """Lock one already-present directory through its pinned no-follow dirfd."""
    import fcntl
    descriptor=os.open(folder,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW)
    try:
        def same_directory():
            opened=os.fstat(descriptor)
            named=folder.lstat()
            return (stat.S_ISDIR(named.st_mode) and not stat.S_ISLNK(named.st_mode)
                and (opened.st_dev,opened.st_ino,stat.S_IMODE(opened.st_mode),opened.st_uid,opened.st_gid)==expected
                and (named.st_dev,named.st_ino,stat.S_IMODE(named.st_mode),named.st_uid,named.st_gid)==expected)
        if not same_directory():
            raise PreparationChanged('Каталог документов изменился. Обновите договоры.')
        key=str(folder)
        outer_held=files._held.__dict__.get('folders',set())
        if key in outer_held or str(folder/'.lock') in store._HELD_NATIVE_LOCKS.get():
            # Genuine outer native ownership is reentrant; never release its key.
            try:
                yield
            finally:
                if not same_directory():
                    raise PreparationChanged('Каталог документов изменился. Обновите договоры.')
            return
        lock=os.open('.lock',os.O_CREAT|os.O_RDWR|os.O_NOFOLLOW,0o600,dir_fd=descriptor)
        with os.fdopen(lock,'a+b') as handle:
            info=os.fstat(handle.fileno())
            if not stat.S_ISREG(info.st_mode) or info.st_nlink!=1:
                raise PreparationChanged('Блокировка карточки документов не подтверждена.')
            fcntl.flock(handle,fcntl.LOCK_EX)
            named=os.stat('.lock',dir_fd=descriptor,follow_symlinks=False)
            if (named.st_dev,named.st_ino)!=(info.st_dev,info.st_ino) or not same_directory():
                raise PreparationChanged('Блокировка карточки документов изменилась. Обновите договоры.')
            held=files._held.__dict__.setdefault('folders',set())
            key=str(folder)
            held.add(key)
            try:
                yield
                if not same_directory():
                    raise PreparationChanged('Каталог документов изменился. Обновите договоры.')
            finally:
                held.discard(key)
    finally:
        os.close(descriptor)


def _document_scope(project, cut, context, read):
    """Fresh native composition and validated PDF descriptors, without PDF acquisition."""
    import developaid_contract_pdf_intake as pdf_intake
    pdf_metadata=pdf_intake.metadata_sources(project,cut,_read=read.read)
    composed=contracts._composition(project,cut)
    raw_groups=contracts._groups(composed['primary'],project)
    families=contracts.document_families([{**items[0],'id':identifier} for identifier,items in raw_groups],
                                        pdf_metadata['sources'])
    identifiers={identifier for family in families for identifier in family['folder_ids']}
    relevant={context.pairs[identifier] for identifier in identifiers if identifier in context.pairs}
    if len(relevant)>ownership.MAX_RELEVANT_PAIRS:
        raise files.ContractFilesProblem('Слишком много уточнений для ограниченного обновления документов.')
    groups=[(pair,pair in context.corrections,'correction' if pair in context.corrections else 'pair')
            for pair in sorted(relevant)]
    covered={identifier for pair,_,_ in groups for identifier in pair}
    groups.extend(((identifier,),False,'raw') for identifier in sorted(identifiers-covered))
    identifiers.update(covered)
    if len(identifiers)>identity.MAX_FILES:
        raise files.ContractFilesProblem('Число исходных карточек превышает предел подготовки документов.')
    # The full native composition has one set-valued output; canonicalize only that set.
    composition_pin=store.digest({**composed,'newest_ids':sorted(composed['newest_ids'])})
    scope={'pdf_registry':pdf_metadata['registry'],'composition_sha256':composition_pin,
           'raw_groups_sha256':store.digest(raw_groups),'ordered_families':families}
    store.assert_namespace(project)
    return scope,groups,identifiers


def _plan(project, cut, context, groups, read, source_context, selected_documents=None, retry_scan_body=False):
    inventories, stale_by_key, descriptors, selected_found = [], {}, {}, False
    import developaid_contract_gpr as gpr
    import developaid_contract_price_provenance as provenance
    for members, correction, scope_kind in groups:
        inventory = (identity.raw_document_metadata_inventory(project,members[0],_read=read.inventory())
            if scope_kind=='raw' else identity.metadata_inventory(project,list(members),correction=correction,_read=read.inventory()))
        inventories.append({'members':members,'correction':correction,'scope_kind':scope_kind,'bindings':inventory})
        event = context.active_events.get(members) or {}
        price = event.get('payload', {}).get('price_document_evidence') or {}
        price_key = ((event.get('payload', {}).get('roles') or {}).get('price_raw_id'),
                     price.get('document_sha256')) if event.get('action') == 'correct_sources' else None
        for card in inventory['cards']:
            for document in card['documents']:
                key = (card['raw_id'], document['document_sha256'])
                if selected_documents is not None and key not in selected_documents:
                    continue
                selected_found = True
                path = identity._safe_path(project, 'contract_documents', key[0], key[1]+'.json')
                raw = read.read(path)
                if raw is None or hashlib.sha256(raw).hexdigest() != document['metadata']['sha256']:
                    raise PreparationChanged('Документы изменились во время подготовки. Обновите договоры.')
                record = store.strict_json(raw)
                if selected_documents is not None and record.get('removed_at'):
                    raise PreparationChanged('Выбранный исходник убран из карточки. Обновите договор.')
                if not files._requires_selected_refresh(record, selected_documents is not None, retry_scan_body):
                    continue
                reader = record.get('reader')
                if isinstance(reader, bool) or not isinstance(reader, int) or not 0 < reader <= documents.READER_VERSION:
                    raise files.ContractFilesProblem('Версия сохранённого разбора не поддерживается. '
                                                     'Документ не изменён; требуется проверка его версии.')
                schedule = record.get('schedule')
                if schedule is not None and type(schedule) is not dict:
                    raise files.ContractFilesProblem('Сохранённый компонент ГПР повреждён.')
                pending = record.get('gpr_pending')
                if pending is not None and type(pending) is not bool:
                    raise files.ContractFilesProblem('Признак ожидания проверки ГПР не подтверждён.')
                if any((schedule or {}).get(k) is not None and type(schedule[k]) is not int
                       for k in ('reader_version', 'relative_interval_reader_version')):
                    raise files.ContractFilesProblem('Тип версии компонента ГПР не подтверждён.')
                descriptors[key] = {'raw_id': key[0], 'document_sha256': key[1],
                    'metadata_sha256': document['metadata']['sha256'], 'reader': reader,
                    'refresh_kind': ('scan_body' if record.get('scan') is not None else
                        'components' if reader == documents.READER_VERSION
                            and record.get('original_format', 'pdf') == 'pdf' else 'global'),
                    'components': (['scan_body'] if record.get('scan') is not None else
                        sorted(files._component_refresh_fields(record))),
                    'protected_source_sha256': gpr._read_hash(gpr.retained_source(record)),
                    'active_schedule_sha256': gpr._read_hash(gpr.retained_schedule(record)),
                    'price_component_sha256': store.digest(provenance.component(record)),
                    'signature_sha256': store.digest(record.get('signature_evidence')),
                    'schedule': {'present': 'schedule' in record,
                        'lines': len((schedule or {}).get('lines') or []),
                        'reader': (schedule or {}).get('reader_version'),
                        'relative_reader': (schedule or {}).get('relative_interval_reader_version'),
                        'pending_present': 'gpr_pending' in record, 'pending': pending},
                    'approved_price_priority': key == price_key or descriptors.get(key, {}).get('approved_price_priority') is True}
                # Preserve the full human-approved preimage before upgrading
                # any unrelated document in the same source-selection group.
                target = (0 if key == price_key else 1, key, members, correction, scope_kind)
                if key not in stale_by_key or target < stale_by_key[key]:
                    stale_by_key[key] = target
    # Historical groups can overlap after a revocation. A PDF is still read
    # once; an active price approval, if any, owns its first preparation.
    stale = sorted(stale_by_key.values())
    if selected_documents is not None and not selected_found:
        raise PreparationChanged('Выбранный исходник не найден в действующем составе проекта.')
    if len(stale) > identity.MAX_FILES:
        raise files.ContractFilesProblem('Число документов превышает предел отдельного обновления.')
    import developaid_contract_spreadsheet_acts as spreadsheet_acts
    guard = store.digest({'project_scope': store.project_scope(project), 'cut': cut,
        'reader': documents.READER_VERSION, 'gpr_reader': documents.GPR_READER_VERSION,
        'document_scope_version':contracts.DOCUMENT_SCOPE_VERSION,
        'spreadsheet_act_reader': spreadsheet_acts.READER_VERSION,
        'relative_gpr_reader':documents.RELATIVE_GPR_READER_VERSION, 'decision_head': context.head,
        'gpr_read_observation_schema': gpr.READ_SCHEMA, 'gpr_read_observation_reader': gpr.READ_VERSION,
        'relative_start_condition_schema': relative_start.SCHEMA, 'relative_start_condition_reader': relative_start.VERSION,
        'relative_start_native_text_schema': relative_start.WITNESS_SCHEMA,
        'relative_start_native_text_reader': relative_start.WITNESS_VERSION,
        'estimate_composition_reader': composition.READER_VERSION,
        'estimate_reader': documents.ESTIMATE_READER_VERSION,
        'estimate_layout_reader': documents.ESTIMATE_LAYOUT_READER_VERSION,
        'source_context': source_context, 'groups': inventories,
        **({'selected_documents': sorted(selected_documents), 'scan_body_reader': files.scan.BODY_VERSION,
            'retry_scan_body': retry_scan_body}
           if selected_documents is not None else {})})
    details = [descriptors[item[1]] for item in stale]
    counts = {'total': len(details), 'global': sum(d['refresh_kind'] == 'global' for d in details),
              'components': {}, 'recognized_not_pending_schedules': sum(
                  d['schedule']['lines'] > 0 and not d['schedule']['pending'] for d in details)}
    for descriptor in details:
        for field in descriptor['components']:
            counts['components'][field] = counts['components'].get(field, 0)+1
    return guard, stale, inventories, {'documents': details, 'counts': counts,
        'component_counts_overlap': True}


def _sealed(inventories, own_writes, *, after=False):
    observed = copy.deepcopy(inventories)
    for group in observed:
        inventory = group['bindings']
        for key in ('metadata_files_read', 'metadata_bytes_read',
                    'price_source_files_read', 'price_source_bytes_read'):
            inventory.pop(key, None)
        for card in inventory['cards']:
            for index, document in enumerate(card['documents']):
                key = (card['raw_id'], document['document_sha256'])
                if key not in own_writes:
                    continue
                expected, price_witness = own_writes[key]
                if after and ((document.get('metadata') or {}).get('sha256') != expected
                        or price_witness and (document.get('price_reader_provenance') or {}).get('state') != 'verified'):
                    raise PreparationChanged('Документ изменился во время обновления. Обновите договоры.')
                card['documents'][index] = {'document_sha256': key[1], 'own_refresh_sha256': expected}
    return observed


def prepare(project: str, cut: str, expected_guard: str = '', raw_id: str = '', document_sha256: str = '',
            retry_scan_body: bool = False) -> dict:
    with document_processing.operation():
        return _prepare(project, cut, expected_guard, raw_id, document_sha256, retry_scan_body)


def _prepare(project: str, cut: str, expected_guard: str = '', raw_id: str = '', document_sha256: str = '',
             retry_scan_body: bool = False) -> dict:
    """Empty guard plans only; each matching nonempty guard prepares one PDF."""
    if ownership._CONTEXT.get() is not None:
        raise files.ContractFilesProblem('Подготовка документов выполняется до сборки реестра.')
    if not isinstance(expected_guard, str) or expected_guard and not re.fullmatch(r'[0-9a-f]{64}', expected_guard):
        raise files.ContractFilesProblem('Проверка состава документов не подтверждена.')
    if (not isinstance(raw_id, str) or not isinstance(document_sha256, str)
            or bool(raw_id) != bool(document_sha256)
            or raw_id and (not re.fullmatch(r'[0-9a-f]{64}', raw_id)
                          or not re.fullmatch(r'[0-9a-f]{64}', document_sha256))):
        raise files.ContractFilesProblem('Один исходный документ для чтения не выбран.')
    selected = frozenset({(raw_id, document_sha256)}) if raw_id else None
    if type(retry_scan_body) is not bool or retry_scan_body and selected is None:
        raise files.ContractFilesProblem('Для повторного чтения выберите один скан.')
    cut = contracts._cut(cut)
    budget = {'files': 0, 'bytes': 0, 'metadata_files': 0, 'metadata_bytes': 0}
    proof = MetadataBudget(budget)
    with store.locked(project):
        context = ownership.ReadContext(project, cut)
        corpus=_corpus(project,cut)
        before_read=proof.phase()
        scope,groups,identifiers=_document_scope(project,cut,context,before_read)
        roster=_folder_roster(project,identifiers)
        source_context={'corpus':corpus,'document_scope':scope,'document_folders':roster}
        if ledgers.snapshot_job_context(project)!=corpus['source_context']:
            raise PreparationChanged('Источники изменились во время подготовки документов. Обновите договоры.')
        with contextlib.ExitStack() as locks:
            for index,identifier in enumerate(sorted(identifiers),2):
                if roster[index] is not None:
                    locks.enter_context(_locked_existing(identity._safe_path(project,'contract_documents',identifier),roster[index]))
            if _folder_roster(project,identifiers)!=roster:
                raise PreparationChanged('Каталоги документов изменились. Обновите договоры.')
            store.assert_namespace(project)
            guard, stale, before, details = _plan(project, cut, context, groups, before_read, source_context, selected, retry_scan_body)
            if expected_guard and expected_guard != guard:
                raise PreparationChanged('Источники или документы изменились после начала обновления. '
                                         'Обновите договоры; уже прочитанные документы сохранены.')
            processed = 0
            if expected_guard and stale:
                fresh_scope,fresh_groups,fresh_identifiers=_document_scope(project,cut,context,proof.phase())
                if ((fresh_scope,fresh_groups,fresh_identifiers)!=(scope,groups,identifiers)
                        or _folder_roster(project,identifiers)!=roster
                        or ledgers.snapshot_job_context(project)!=corpus['source_context']
                        or store.load(project)['head']!=context.head):
                    raise PreparationChanged('Источники изменились до обновления документов. Обновите договоры.')
                _, key, members, correction, scope_kind = stale[0]
                event = context.active_events.get(members) or {}
                approvals = ({members: event} if event.get('action') == 'correct_sources' else {})
                own_writes = files.refresh_parse_cache(project, [] if scope_kind=='raw' else [(members,correction)],
                    budget, {} if scope_kind=='raw' else approvals, selected_documents=frozenset({key}),
                    _proof_budget=proof,_future_price_passes=1,raw_document_id=members[0] if scope_kind=='raw' else None,
                    _preserve_missing_folders=True, retry_scan_body=retry_scan_body) or {}
                processed = 1
                previous_count = len(stale)
                guard, stale, after, details = _plan(project,cut,context,groups,proof.phase(),source_context,selected)
                if (len(stale) != previous_count-1 or set(own_writes) != {key}
                        or _sealed(before, own_writes) != _sealed(after, own_writes, after=True)):
                    raise PreparationChanged('Состав обновляемых документов изменился. Обновите договоры.')
            final_scope,final_groups,final_identifiers=_document_scope(project,cut,context,proof.phase())
            if (store.load(project)['head']!=context.head or _corpus(project,cut)!=corpus
                    or (final_scope,final_groups,final_identifiers)!=(scope,groups,identifiers)
                    or _folder_roster(project,identifiers)!=roster):
                raise PreparationChanged('Источники изменились во время обновления документов. Обновите договоры.')
            store.assert_namespace(project)
            result = {'guard': guard, 'remaining': len(stale), 'processed': processed,
                    'limit': identity.MAX_FILES, 'reader': documents.READER_VERSION, 'done': not stale,
                    'metadata_plan': details}
            if len(details['documents']) > identity.MAX_FILES or len(store.canonical(result)) > 16*1024*1024:
                raise files.ContractFilesProblem('Результат подготовки документов превышает допустимый размер.')
            return result
