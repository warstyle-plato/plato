"""Read-only weekly chart comparison from one retained, owner-bound card."""
import hashlib
import io
import subprocess
import threading
import time

class WeeklyProblem(Exception):
    """Keep user-facing OCR errors distinct from stale card/ownership failures."""

    def __init__(self, detail, status=409):
        super().__init__(detail)
        self.status = status

_slot = threading.BoundedSemaphore(1)


def _source(meta, card, sha, page=None):
    import developaid_contract_files as files
    import developaid_contract_identity_store as store

    # Only native card documents. Corrected/merged ownership needs separate resolution.
    docs = card.get('documents') or []
    comparison = card.get('rds_comparison') or {}
    charts = [d for d in docs if d.get('sha256') == sha]
    estimates = [d for d in docs if d.get('sha256') == comparison.get('estimate_sha256')]
    visible = card.get('scan_table_limitation') or {}
    if (card.get('source_correction') or meta.get('scope') != 'all_active_rds'
            or comparison.get('schedule_withdrawn') or meta.get('mode') or not comparison.get('available')
            or visible.get('code') != 'TABLES_NOT_READ'
            or not any(s.get('sha256') == sha for s in visible.get('sources') or [])
            or len(charts) != 1 or len(estimates) != 1 or sha == comparison.get('estimate_sha256')
            or (page is None and (charts[0].get('pages') != 1 or charts[0].get('agreement')))
            or (charts[0].get('scan') or {}).get('card_number_found') is not True
            or not (estimates[0].get('agreement') or {}).get('date')
            or charts[0].get('contract') != estimates[0].get('contract')):
        raise WeeklyProblem('Выберите одностраничный скан этого договора и действующую РДС по ДС.')
    if page is not None:
        chart = charts[0]
        scan = chart['scan']
        contract = chart.get('contract') or {}
        agreement = chart.get('agreement') or {}
        if (type(page) is not int or type(chart.get('pages')) is not int or not 1 <= page <= chart['pages']
                or not contract.get('number') or not contract.get('date')
                or not scan.get('confirmed_at') or scan.get('kind') != 'agreement'
                or not agreement.get('number') or not agreement.get('date')
                or not contract['date'] <= agreement['date'] <= meta['cut']):
            raise WeeklyProblem('Подтвердите реквизиты ДС и выберите страницу графика.')
    try:
        folder = files._directory(meta['project'], meta['contract_id'])
        for digest in (comparison['estimate_sha256'], sha):
            if not any(d.get('sha256') == digest for d in meta['source_documents']):
                raise ValueError
            record = files._preserved_record(folder, digest)
            if files.original_suffix(record) != '.pdf':
                raise ValueError
        raw = store.read_bytes(folder / (sha + '.pdf'), files.MAX_BYTES)
        if not raw or hashlib.sha256(raw).hexdigest() != sha:
            raise ValueError
        return raw
    except (files.ContractFilesProblem, store.IdentityProblem, ValueError, OSError):
        raise WeeklyProblem('Оригиналы скана и РДС не подтверждены. Обновите карточку.') from None


def download(meta, card, sha, page=None):
    from developaid_contract_weekly_scan_audit import audit
    if not _slot.acquire(blocking=False):
        raise WeeklyProblem('Идёт сверка другого скана. Повторите позже.', 429)
    try:
        data = _source(meta, card, sha, page)
        try:
            deadline = time.monotonic() + 35
            if page is None:
                book = audit(card, data, deadline=deadline)
            else:
                import developaid_contract_calendar_scan
                book = developaid_contract_calendar_scan.audit(card, data, sha, page, deadline)
            output = io.BytesIO()
            book.save(output)
        except (OSError, subprocess.SubprocessError, TimeoutError):
            raise WeeklyProblem('Не удалось завершить распознавание скана. Повторите позже.', 503) from None
        except (ValueError, RuntimeError, IndexError):
            if page is not None:
                raise WeeklyProblem('Не удалось прочитать таблицу с датами начала и завершения. Проверьте страницу ДС.') from None
            raise WeeklyProblem('Недельная шкала, коды или длительность не подтверждены. Проверьте выбранный лист.') from None
        _source(meta, card, sha, page)
        return output.getvalue()
    finally:
        _slot.release()
