"""A source-backed contract view, not another financial register.

Contracts explicitly identified by uploaded cumulative headers or labelled
closing-summary sections belong to this view. RSS can enrich an exact identity;
the RSS closing/payment column never supplies cumulative completion.
Yearly book totals never become a full contract price. Authenticate first.
"""
from __future__ import annotations

from developaid_reports_cache_events import after_source_write

import datetime as dt
import hashlib
import importlib
import json
import math
import os
import re
import tempfile
from pathlib import Path
from typing import Any

import developaid_actuals as actuals
import developaid_monitor as monitor
import developaid_monitor_contract_risk as contract_risk
import developaid_contract_stage_profile as stage_profile
import developaid_contract_match_cache as match_cache
from developaid_contract_comparison import _building_section
from developaid_monitor_ledgers import amount_basis as _amount_basis
from developaid_monitor_ledgers import basis_metadata_current as _basis_metadata_current


class ContractProblem(ValueError):
    """A controlled, safe message that may be returned to an authenticated user."""


def physical_sections(items: list[dict]) -> list[dict]:
    """Use the plan/fact object reader; an ambiguous scope never inherits its neighbour."""
    return [{**item, 'physical_section': _building_section([str(item.get('scope') or '')])}
            for item in items]


def _date(value: Any) -> str | None:
    if isinstance(value, dt.datetime):
        return value.date().isoformat()
    if isinstance(value, dt.date):
        return value.isoformat()
    if not isinstance(value, str):
        return None
    try:
        return dt.date.fromisoformat(value).isoformat()
    except ValueError:
        parsed = actuals._date(value)
        return parsed.isoformat() if parsed else None


def _cut(value: str) -> str:
    value = value or dt.date.today().isoformat()
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
        raise ContractProblem("Дата среза нужна в виде ГГГГ-ММ-ДД.")
    try:
        return dt.date.fromisoformat(value).isoformat()
    except ValueError:
        raise ContractProblem("Проверьте дату среза.") from None


def _number(value: Any) -> float | None:
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, str):
        value = value.replace("\xa0", "").replace(" ", "").replace(",", ".")
        if not value or value.startswith(("=", "#")):
            return None
    try:
        result = float(value)
    except (ValueError, TypeError, OverflowError):
        return None
    return result if math.isfinite(result) else None


def _norm(value: Any) -> str:
    value = str(value or "").casefold().replace("ё", "е")
    return re.sub(r"\s+", " ", re.sub(r'[«»“”"]', "", value)).strip()


def _contract_number(value: Any, *, reference: bool = False) -> str:
    # Strip only explicit decoration. Punctuation within a number is identity:
    # 12/3 and 123 must not silently become the same contract.
    value = re.split(r"\s+от\s+", str(value or ""), maxsplit=1, flags=re.I)[0]
    if reference and "№" in value:
        # «Договор подряда № 12/3» and «№12/3» name the same number: the number
        # is what follows the sign, whatever words describe the document.
        value = value.split("№", 1)[1]
    value = re.sub(r"^\s*(?:договор\b\s*)?№?\s*", "", value, flags=re.I)
    return re.sub(r"\s+", "", value).casefold().replace("ё", "е")


# Full and abbreviated legal forms are one party; nothing else is merged.
_LEGAL_FORMS = (
    ("общество с ограниченной ответственностью", "ооо"),
    ("публичное акционерное общество", "пао"),
    ("открытое акционерное общество", "оао"),
    ("закрытое акционерное общество", "зао"),
    ("непубличное акционерное общество", "ао"),
    ("акционерное общество", "ао"),
    ("индивидуальный предприниматель", "ип"),
)


@match_cache.scalar('party')
def _party_norm(value: Any) -> str:
    text = _norm(value)
    for full, short in _LEGAL_FORMS:
        text = re.sub(r"(?<![а-я])" + full + r"(?![а-я])", short, text)
    text = re.sub(r"\s+", " ", text).strip()
    words = text.split()
    forms = {short for _, short in _LEGAL_FORMS}
    # The source register also uses «НУР ООО». Move an explicit suffix only
    # when no leading form exists: a final word inside an already qualified
    # company name must remain part of that name. Persisted ids use _base_key.
    if len(words) > 1 and words[0] not in forms and words[-1] in forms:
        text = ' '.join([words[-1], *words[:-1]])
    return text


def _base_key(item: dict) -> tuple[str, str, str]:
    # Persisted contract ids own manual deadlines and work links. Keep the
    # original header identity stable; RSS comparison rules must not rekey or
    # silently merge existing cumulative contracts.
    return (_norm(item.get("customer")), _norm(item.get("contractor")),
            _contract_number(item.get("contract")))


def _reference_key(item: dict) -> tuple[str, str, str]:
    """Compare external references without changing cumulative identity."""
    def original():
        return (_party_norm(item.get("customer")), _party_norm(item.get("contractor")),
                _contract_number(item.get("contract"), reference=True))
    if type(item) is not dict:
        return original()
    values = tuple(item.get(field) for field in ('customer', 'contractor', 'contract'))
    if not match_cache.strings(values):
        return original()
    return match_cache.remember('reference', values, lambda: (
        _party_norm(values[0]), _party_norm(values[1]),
        _contract_number(values[2], reference=True)))


def _source(value: Any, label: str = "") -> dict:
    source = dict(value) if isinstance(value, dict) else {}
    if label:
        source.setdefault("label", label)
    return source


def _observed_source(item: dict, label: str = '') -> dict:
    source = _source(item.get('source'), label)
    source.update(snapshot_id=item.get('archive_snapshot_id'), file_sha256=item.get('file_sha256'),
                  source_date=item.get('source_date'))
    return source


def _warnings(values) -> list[str]:
    out = []
    for value in values or []:
        if isinstance(value, dict):
            value = value.get("message") or value.get("detail") or value.get("code")
        if isinstance(value, str) and value and value not in out:
            out.append(value)
    return out


def _basis(value: Any) -> str:
    return value if value in {"with_vat", "without_vat"} else "unspecified"


def _ledgers_module():
    try:
        return importlib.import_module("developaid_monitor_ledgers")
    except ModuleNotFoundError as exc:
        if exc.name != "developaid_monitor_ledgers":
            raise
        return None


def _archive(project: str, cut: str) -> dict | None:
    ledgers = _ledgers_module()
    if ledgers is None:
        return None
    snapshot = ledgers.latest_snapshot(project, cut)
    if not snapshot:
        return snapshot
    return _prepared(ledgers, project, snapshot)


@stage_profile.stage('archive_select')
def _archives(project: str, cut: str, cache: dict | None = None) -> list[dict]:
    """The newest archive up to the cut, then every earlier one, read like ``_archive``.

    ``cache`` is private to one register build and its history: the prepared
    earlier snapshots are read-only, header decisions are applied per cut later.
    """
    newest = _archive(project, cut)
    if not newest:
        return []
    out = [newest]
    for brief in _ledgers_module().list_snapshots(project):
        identifier = brief["snapshot_id"]
        if str(brief.get("taken_at") or "") >= str(newest.get("taken_at") or "") or identifier == newest.get("snapshot_id"):
            continue
        prepared = (cache or {}).get(identifier)
        if prepared is None:
            # One archive per date: the archive of that date is read exactly as
            # the register would read it on that day.
            prepared = _archive(project, str(brief.get("taken_at") or ""))
            if not prepared or prepared.get("snapshot_id") != identifier:
                raise ContractProblem("Прежний архив накопительных не прочитан по своей дате; "
                                      "реестр не собран из части архивов.")
            if cache is not None:
                cache[identifier] = prepared
        out.append(prepared)
    return out


def _prepared(ledgers, project: str, snapshot: dict) -> dict:
    if snapshot.get("identity_schema") == 4 and all(
            re.fullmatch(r"[0-9a-f]{64}", str(x.get("file_sha256") or ""))
            and isinstance(x.get("identity_source"), dict)
            and isinstance(x.get("party_evidence"), dict) for x in snapshot.get("ledgers") or []):
        return snapshot
    # Previously imported archives remain usable without a second upload.
    # Re-read their immutable, hash-verified original bytes with the fixed
    # header parser; do not rewrite snapshots, dates, financial data or GPR.
    identifier = str(snapshot.get("snapshot_id") or "")
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}-[0-9a-f]{64}", identifier):
        try:
            parsed = ledgers.verified_archive(project, identifier, snapshot.get("filename") or "")
        except ledgers.LedgerProblem as exc:
            raise ContractProblem(str(exc)) from None
        if parsed is not None:
            return {**snapshot, **parsed, "identity_schema": 4}
    safe_ledgers = []
    for item in snapshot.get("ledgers") or []:
        if isinstance(item.get("party_evidence"), dict):
            safe_ledgers.append(item)
            continue
        # The earlier parser chose the last party label. Without the original
        # bytes we cannot establish whether it hid contradictory candidates.
        evidence = {field: [{"raw": str(item[field]), "value": str(item[field]),
                             "origin": "unverified_saved_header",
                             "source": (item.get("identity_source") or {}).get(field)
                                       or item.get("source") or {}}] if item.get(field) else []
                    for field in ("customer", "contractor")}
        safe_ledgers.append({**item, "customer": "", "contractor": "",
            "party_evidence": evidence, "identity_warnings": [*(item.get("identity_warnings") or []),
                "Исходный ZIP недоступен: повторяющиеся поля сторон в сохранённой шапке не проверены. Стороны договора не подтверждены."]})
    return {**snapshot, "ledgers": safe_ledgers, "warnings": [*(snapshot.get("warnings") or []),
        "Сохранённый исходный ZIP недоступен: точная привязка уточнения шапки к файлу не подтверждена; отпечаток не выдуман."]}


@stage_profile.stage('rss_projection')
def _read_rss(project: str, cut: str) -> tuple[list[dict], str | None, list[str]]:
    path = monitor._latest(project, "estimate", ".xlsx", cut)
    if path is None:
        return [], None, []
    day = path.stem
    try:
        parsed = actuals.read_contracts(path, _with_source_rows=True)
        # The legacy reader deliberately converts empty monetary cells to 0.
        # Restore availability from its very same source cells for this view.
        raw = parsed['_source_rows']
    except (KeyError, ValueError, OSError):
        return [], day, ["Реестр договоров в выбранном снимке РСС не прочитан."]
    source_rows = []
    for row_number, row in enumerate(raw, 1):
        if row_number < actuals._CONTRACTS_FIRST_ROW:
            continue
        get = lambda index: row[index] if index < len(row) else None
        if not str(get(1) or "").strip() and not actuals._money(get(7)):
            continue
        source_rows.append((row_number, row))
    if len(source_rows) != len(parsed.get("rows") or []):
        return [], day, ["Строки реестра договоров РСС неоднозначны; денежные значения не объединены."]
    # A column keeps every label of every header row: the production sheet has
    # a group row above the labels and a column-number row (1, 2, 3, …) below
    # them, and a last-row-wins map lost «Дата договора» to the number «4».
    header: dict[int, set[str]] = {}
    for r in raw[:actuals._CONTRACTS_FIRST_ROW-1]:
        for i, v in enumerate(r):
            if v is not None and str(v).strip():
                header.setdefault(i, set()).add(_norm(v))
    deadline_cols = [i for i, texts in header.items()
                     if texts & {"срок исполнения", "срок договора", "срок выполнения работ",
                                 "дата исполнения", "дата окончания работ", "срок окончания работ",
                                 "дата завершения работ", "окончание работ"}]
    date_cols = [i for i, texts in header.items() if texts & {"дата договора", "дата заключения договора"}]
    customers = {}
    for header_row in raw[:actuals._CONTRACTS_FIRST_ROW-1]:
        for index, value in enumerate(header_row):
            text = str(value or "").strip()
            labelled = re.match(r"^(?:заказчик|генподрядчик)\s*:\s*(.+)$", text, re.I)
            candidate = labelled.group(1) if labelled else (
                str(next((v for v in header_row[index+1:] if v is not None and str(v).strip()), ""))
                if _norm(value) in {"заказчик", "генподрядчик"} else "")
            if candidate:
                customers[_norm(candidate)] = candidate
    customer = next(iter(customers.values())) if len(customers) == 1 else ""
    # «Not found» and «several different» are different facts: an unknown
    # customer may be completed by the other attributes, a contradictory
    # header may not.
    customer_conflict = sorted(customers.values()) if len(customers) > 1 else []
    amount_header = " ".join(str(row[7] or "") for row in raw[:8] if len(row) > 7)
    closing_header = " / ".join(str(row[11] or "") for row in raw[:8] if len(row) > 11)
    full_price_labelled = bool(re.search(r"(?:сумма|стоимость|цена).*догов", _norm(amount_header)))
    notes = []
    if not full_price_labelled:
        notes.append("Колонка H листа «Реестр договоров» РСС подписана «" + (amount_header.strip() or "без подписи")
                     + "», а не «сумма договора»; полная сумма договора из РСС не взята.")
    if not date_cols:
        notes.append("В листе «Реестр договоров» РСС нет колонки «Дата договора»; дата берётся только из текста "
                     "«№ … от ДД.ММ.ГГГГ» в колонке договора.")
    if customer_conflict:
        notes.append("В шапке листа «Реестр договоров» РСС названы разные заказчики: "
                     + ", ".join(customer_conflict) + "; строки РСС к договорам не присоединяются.")
    elif not customer:
        notes.append("В шапке листа «Реестр договоров» РСС заказчик не указан; строки РСС сопоставляются "
                     "по подрядчику, номеру и дате договора.")
    out = []
    for item, (row_number, raw_row) in zip(parsed.get("rows") or [], source_rows):
        if _norm(item.get("contractor")).startswith(("итого", "всего")):
            continue
        row = dict(item, kind="rss", customer=customer, source_date=day,
                   customer_conflict=bool(customer_conflict))
        row["amount"] = _number(raw_row[7]) if len(raw_row) > 7 and full_price_labelled else None
        row["completed"] = _number(raw_row[11]) if len(raw_row) > 11 else None
        row["amount_basis"] = _amount_basis(" ".join(str(r[7] or "") for r in raw[:8] if len(r) > 7))
        row["completed_basis"] = _amount_basis(" ".join(str(r[11] or "") for r in raw[:8] if len(r) > 11))
        row["contract_date"] = (_date(raw_row[date_cols[0]]) if len(date_cols) == 1
                                and len(raw_row) > date_cols[0] else None)
        if not row["contract_date"] and re.search(r"\sот\s", row.get("contract", ""), re.I):
            row["contract_date"] = _date(row["contract"])
        row["deadline"] = (_date(raw_row[deadline_cols[0]]) if len(deadline_cols) == 1
                           and len(raw_row) > deadline_cols[0] else None)
        row["source"] = {"label": "Реестр договоров РСС", "filename": path.name,
                         "sheet": actuals._CONTRACTS_SHEET, "row": row_number,
                         "amount_cell": f"H{row_number}", "completed_cell": f"L{row_number}",
                         "amount_header": amount_header, "completed_header": closing_header,
                         "completed_label": "Показатель столбца L реестра РСС; вид закрывающего документа не подтверждён"}
        out.append(row)
    return out, day, notes


def _groups(entries: list[dict], project: str) -> list[tuple[str, list[dict]]]:
    buckets: dict[tuple, list[dict]] = {}
    for ordinal, item in enumerate(entries):
        base = _base_key(item)
        # Missing identity does not authorize a join, even if names coincide.
        key = base if base[1] and base[2] else (*base, "unresolved", ordinal)
        buckets.setdefault(key, []).append(item)
    result = []
    for base, items in buckets.items():
        partitions = {}
        for item in items:
            # A known date is always part of identity, even when the old and
            # reissued contracts occur in two different source snapshots.
            date = _date(item.get("contract_date")) or _source_date_key(item)
            partitions.setdefault(date, []).append(item)
        for date, grouped in partitions.items():
            if not grouped:
                continue
            identity = json.dumps([monitor._resolved_slug(project), base, date],
                                  ensure_ascii=False, separators=(",", ":"))
            identifier = hashlib.sha256(identity.encode()).hexdigest()
            if len(partitions) > 1:
                grouped = [dict(item, warnings=_warnings(item.get("warnings")) + [
                    "Даты одноимённых договоров различаются или отсутствуют; записи не объединены."])
                    for item in grouped]
            result.append((identifier, grouped))
    return result


DOCUMENT_SCOPE_VERSION = 1


def document_families(owners: list[dict], pdf_sources: list[dict]) -> list[dict]:
    """Pure ordered raw/PDF document families, without a financial source choice.

    `pdf_sources` must already have passed the registry metadata validation.
    Raw owner precedes PDF source folders, preserving _all_records SHA precedence.
    PDF-only owners are added sequentially just as native attach has always done.
    """
    result=[]
    for owner in owners:
        identifier=owner.get('id')
        if not isinstance(identifier,str) or not re.fullmatch(r'[0-9a-f]{64}',identifier):
            raise ContractProblem('Исходная карточка документов не подтверждена.')
        if any(family['owner_id']==identifier for family in result):
            raise ContractProblem('Исходная карточка документов повторяется.')
        result.append({'owner_id':identifier,'identity':_identity(owner),
            'document_source_ids':[],'folder_ids':[identifier],'source_sha256s':[]})
    for source in pdf_sources:
        identity=_identity(source['evidence']['identity'])
        if identity is None:
            raise ContractProblem('Реквизиты PDF-источника не подтверждены.')
        matches=[family for family in result if family['identity']==identity]
        if len(matches)>1:
            raise ContractProblem('PDF подходит нескольким исходным карточкам; принадлежность требует уточнения.')
        if matches:
            family=matches[0]
        else:
            identifier=source['contract_id']
            if any(family['owner_id']==identifier for family in result):
                raise ContractProblem('Идентичность карточки PDF-источника изменилась.')
            family={'owner_id':identifier,'identity':identity,'document_source_ids':[],
                'folder_ids':[identifier],'source_sha256s':[]}
            result.append(family)
        identifier=source['contract_id']
        if identifier not in family['document_source_ids']:family['document_source_ids'].append(identifier)
        if identifier not in family['folder_ids']:family['folder_ids'].append(identifier)
        family['source_sha256s'].append(source['source_sha256'])
    return result


def _rss_money(items: list[dict], warnings: list[str]) -> tuple[float | None, float | None, str, str]:
    rows = [x for x in items if x.get("kind") == "rss"]
    # Exact duplicates, including the article, do not multiply a contract.
    unique = {}
    for row in rows:
        key = json.dumps({k: row.get(k) for k in
                          ("amount", "completed", "estimate_code", "subject", "article_name",
                           "amount_basis", "completed_basis")},
                         ensure_ascii=False, sort_keys=True)
        unique[key] = row
    rows = list(unique.values())
    if len(rows) > 1:
        totals = [r for r in rows if re.search(r"итого\s+по\s+договору|всего\s+по\s+договору",
                                             str(r.get("subject") or ""), re.I)]
        rows = totals if len(totals) == 1 else rows
    if len(rows) > 1:
        warnings.append("Договор разбит на несколько строк РСС. Полная сумма и выполнение требуют сверки; строки не сложены.")
        return None, None, "unspecified", "unspecified"
    if not rows:
        return None, None, "unspecified", "unspecified"
    amount, completed = _number(rows[0].get("amount")), _number(rows[0].get("completed"))
    if amount is not None and amount < 0:
        warnings.append("Отрицательная сумма договора в РСС требует проверки.")
        amount = None
    return amount, completed, _basis(rows[0].get("amount_basis")), _basis(rows[0].get("completed_basis"))


def _summary_money(items: list[dict], cut: str, warnings: list[str]) -> tuple[float | None, float | None, str, str]:
    rows = [r for r in items if r.get("kind") == "summary"]
    if not rows:
        return None, None, "unspecified", "unspecified"
    amount_rows = []
    for row in rows:
        if any(_date(version.get('date')) and _date(version.get('date')) > cut
               for version in row.get('reported_amount_versions') or []):
            warnings.append('Итоговая цена сводной включает допсоглашение позже среза; текущая полная сумма не подтверждена.')
            amount_rows.append({'amount': None, 'amount_date': None,
                                'amount_scope': 'full_contract', 'amount_basis': row.get('amount_basis')})
            continue
        versions = row.get("amount_versions") or []
        if versions:
            for version in versions:
                amount_rows.append({"amount": version.get("amount"),
                                    "amount_date": version.get("date"),
                                    "amount_scope": version.get("scope"),
                                    "amount_basis": version.get("amount_basis")})
        else:
            amount_rows.append(row)
    candidates = [r for r in amount_rows if not _date(r.get("amount_date"))
                  or _date(r.get("amount_date")) <= cut]
    dated = [r for r in candidates if _date(r.get("amount_date"))]
    if dated and len(dated) == len(candidates):
        latest = max(_date(r.get("amount_date")) for r in dated)
        candidates = [r for r in dated if _date(r.get("amount_date")) == latest]
    values = {_number(r.get("amount")) for r in candidates}
    amount = next(iter(values)) if len(values) == 1 else None
    price_bases = {_basis(r.get("amount_basis")) for r in candidates}
    explicit_price_bases = price_bases - {"unspecified"}
    amount_basis = ("conflicting" if len(explicit_price_bases) > 1 or any(r.get('amount_basis') == 'conflicting' for r in candidates) else
                    next(iter(explicit_price_bases)) if explicit_price_bases else "unspecified")
    if amount_basis == "conflicting":
        warnings.append("В источниках суммы договора различаются базы НДС; денежный процент требует сверки.")
    # An amendment amount with unknown semantics invalidates the current full
    # price. It must not disappear from the candidates and revive an old price.
    if any(r.get("amount_scope") not in {None, "", "full_contract"} for r in candidates):
        amount = None
        warnings.append("Сумма допсоглашения не подтверждена как полная новая цена договора; действующая сумма требует сверки.")
    if len(values) > 1:
        warnings.append("В сводной несколько несогласованных сумм договора; сумма не выбрана автоматически.")
    if amount is not None and amount < 0:
        amount = None
        warnings.append("Отрицательная сумма договора в сводной требует проверки.")
    acts = [act for row in rows for act in row.get("acts") or []]
    if not acts:
        return amount, None, amount_basis, "unspecified"
    by_key = {}
    uncertain = False
    for act in acts:
        date, value = _date(act.get("date")), _number(act.get("amount"))
        if date and date > cut:
            continue
        if date is None or value is None:
            uncertain = True
            continue
        number = _norm(act.get("number"))
        source = act.get("source") or {}
        key = (number, date) if number else ("source", date, json.dumps(source, sort_keys=True))
        evidence = (value, 'conflicting' if act.get('amount_basis') == 'conflicting' else _basis(act.get("amount_basis")))
        if key in by_key and by_key[key] != evidence:
            uncertain = True
        by_key[key] = evidence
    if uncertain:
        warnings.append("Акты без даты, суммы или с конфликтующими значениями требуют сверки; выполнение не посчитано.")
        return amount, None, amount_basis, "unspecified"
    act_bases = {basis for _, basis in by_key.values() if basis != "unspecified"}
    if len(act_bases) > 1 or 'conflicting' in act_bases:
        warnings.append("В актах смешаны суммы с НДС и без НДС; они не сложены в единое выполнение.")
        return amount, None, amount_basis, "unspecified"
    completed_basis = next(iter(act_bases)) if act_bases else "unspecified"
    return amount, sum(value for value, _ in by_key.values()), amount_basis, completed_basis


def _summary_observation(items: list[dict], cut: str) -> dict:
    """One qualified financial reading of the uploaded closing summary.

    This is a source observation, not natural readiness or an execution date.
    A printed final section total can establish zero without inventing act rows.
    """
    rows = [row for row in items if row.get('kind') == 'summary']
    result = {'state': 'unknown', 'ratio': None, 'planned': None, 'completed': None,
        'basis': 'closing_summary_contract', 'basis_label': 'суммы КС-2 по сводной',
        'origin': 'closing_summary_statement', 'scope_fingerprint': None,
        'basis_signature': None, 'requires_reconciliation': False,
        'why': 'В сводной не подтверждены сопоставимые план и итог КС-2.'}
    if not rows:
        return result
    if any(_date(act.get('date')) and _date(act.get('date')) > cut
           for row in rows for act in row.get('acts') or []):
        return dict(result, why='Итог сводной содержит акты позже выбранного среза; общий итог не использован.')
    if any(_date(version.get('date')) and _date(version.get('date')) > cut
           for row in rows for version in row.get('reported_amount_versions') or []):
        return dict(result, why='Итог цены сводной включает допсоглашение позже среза; процент требует сверки.')
    totals = [row.get('reported_total') for row in rows]
    if any(not isinstance(total, dict) for total in totals):
        return result
    basis = lambda value: value if value in {'with_vat', 'without_vat', 'unspecified'} else 'conflicting'
    values = {(_number(total.get('planned')), _number(total.get('completed')),
               basis(total.get('planned_amount_basis')), basis(total.get('completed_amount_basis')))
              for total in totals}
    if len(values) != 1:
        return dict(result, why='Сводные дают разные общие итоги договора; процент не выбран.')
    planned, completed, first_basis, second_basis = next(iter(values))
    if planned is None or planned <= 0:
        return dict(result, completed=completed, planned=planned,
                    why='В сводной не подтверждена положительная полная сумма договора; денежный процент не определён.')
    if completed is None:
        return dict(result, planned=planned, why='В сводной не подтверждён общий итог КС-2.')
    if ('conflicting' in {first_basis, second_basis}
            or first_basis != 'unspecified' and second_basis != 'unspecified' and first_basis != second_basis):
        return dict(result, why='План и итог КС-2 сводной имеют разные основания НДС; процент не рассчитан.')
    acts = {}
    for row in rows:
        source_acts = set()
        for act in row.get('acts') or []:
            key = _norm(act.get('number')), _date(act.get('date'))
            if key in source_acts:
                return dict(result, why='В одном разделе сводной повторяется номер и дата акта; итог требует сверки.')
            source_acts.add(key)
            if key in acts and acts[key] != _number(act.get('amount')):
                return dict(result, why='В сводной конфликтуют суммы одного акта; итог требует сверки.')
            acts[key] = _number(act.get('amount'))
    identity = _source_identity(rows[0])
    if not identity:
        return dict(result, why='У денежного итога сводной не подтверждена договорная идентичность.')
    digest = lambda value: hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True,
        separators=(',', ':')).encode()).hexdigest()
    return dict(result, state='known', ratio=completed/planned, planned=planned, completed=completed,
        planned_amount_basis=first_basis, completed_amount_basis=second_basis,
        scope_fingerprint=digest(['closing_summary_contract', identity]),
        basis_signature=digest(['closing_summary_contract', planned, first_basis, second_basis]),
        requires_reconciliation=completed < 0 or completed > planned,
        source=_source(totals[0].get('source')),
        why='Денежное закрытие по итогам КС-2 из сводной; не физическая готовность и не объёмы КС-6а.')


def _physical(item: dict, ledger: dict, cut: str, *, _duplicates=None) -> dict:
    import developaid_monitor_ledgers as ledgers
    from developaid_monitor_ledger_lifetime import valid_scope, SCOPE, PROFILE
    lifetime = valid_scope(ledger)
    invalid_lifetime = (ledger.get('period_scope') == SCOPE or ledger.get('source_profile') == PROFILE) and not lifetime
    result = {k: item.get(k) for k in
              ("position", "name", "scope", "unit", "plan_quantity", "planned_amount",
               "section_path", "context_headings", "parent_row", "is_group", "planned_work_amount",
               "planned_material_amount", "planned_cost_split", "planned_work_amount_basis", "planned_cost_method",
               "completed_amount_derivation", "duplicate_of", "duplicate_proof", "duplicate_note",
               "duplicate_source_fingerprint")}
    witness = item.get('reported_component_amounts')
    if (isinstance(witness, dict) and witness.get('schema') == 'ks6-annual-source-components-v1'
            and witness.get('basis') == 'labelled_annual_work_material_columns'):
        result['reported_component_amounts'] = {key: witness[key] for key in (
            'schema', 'basis', 'split', 'year', 'work', 'material', 'work_cell', 'material_cell') if key in witness}
    if _duplicates is None:
        _duplicates = ledgers.verified_duplicate_sources(ledger.get('items') or []) if item.get('is_duplicate') else {}
    result['is_duplicate'] = ledgers._duplicate_key(dict(item, period_year=ledger.get('period_year'))) in _duplicates
    result["source"] = _source(item.get("source") or ledger.get("source"), "Накопительная ведомость работ")
    result["source"].update(snapshot_id=ledger.get("archive_snapshot_id"),
                            file_sha256=ledger.get("file_sha256"), source_date=ledger.get("source_date"))
    if 'reported_component_amounts' in result:
        result['reported_component_amounts']['source'] = {
            'source_date': result['source'].get('source_date'),
            'snapshot_id': result['source'].get('snapshot_id'),
            'file_sha256': result['source'].get('file_sha256'), 'source': dict(result['source'])}
    for field in ("object_scope", "system_scope", "site_scope"):
        result["ledger_"+field] = ledger.get(field) or ""
    result["period_year"] = ledger.get("period_year")
    if lifetime:
        result['period_scope'] = SCOPE
    result["warnings"] = _warnings(item.get("warnings"))
    result["snapshot_date"] = _date(ledger.get("source_date"))
    from developaid_contract_period_stream import normalize as period_origin
    periods = [period_origin(period, result['source']) for period in item.get('periods') or []]
    period_year = ledger.get("period_year")
    future_year = type(period_year) is int and period_year > int(cut[:4])
    year_conflict = type(period_year) is int and any(
        _date(period.get('date_start')) and _date(period.get('date_end'))
        and not int(period['date_start'][:4]) <= period_year <= int(period['date_end'][:4])
        and any((_number(period.get(field)) or 0) != 0 for field in ('quantity', 'material_quantity', 'amount'))
        for period in periods)
    month_proof = ledger.get('cross_year_sum') if ledger.get('source_complete') is True else None
    if (ledger.get('source_complete') is False and ledger.get('cross_year_blank_checked') is True
            and not item.get('is_group') and _number(item.get('completed_quantity')) is not None
            and any(_number(p.get('quantity')) is not None for p in periods)):
        month_proof = ledger.get('cross_year_populated_sum')
    month_sum = (len(periods) == 2
                 and ledger.get('cross_year_checked') is True
                 and month_proof == [[p.get('date_start'), p.get('date_end')] for p in periods])
    if year_conflict and month_sum:
        year_conflict = False
        result["warnings"].append("Заголовок итога указывает один год. Формулы объёма и суммы "
                                  "складывают два месяца разных лет. Использованы даты месяцев.")
    included = [p for p in periods if not future_year and _date(p.get("date_end"))
                and _date(p["date_end"]) <= cut
                and (not _date(p.get("date_start"))
                     or _date(p["date_start"]) <= _date(p["date_end"]))]
    # A period ending after cut is never returned as a fact for the cut.
    # The second slot may be blank on a line fully accounted for by the
    # other month. Leave the immutable source intact, including explicit zeros.
    if month_sum and len(included) == 2:
        for missing, actual in (included, included[::-1]):
            if (missing.get('quantity') is None and missing.get('amount') == 0
                    and not missing.get('invalid_fields') and not missing.get('amount_split')
                    and all(missing.get(k) is None for k in ('work_amount', 'material_amount', 'material_quantity'))
                    and all((_number(actual.get(k)) or 0) > 0
                            and actual[k] == item.get('completed_'+k) for k in ('quantity', 'amount'))):
                included = [actual]
                break
    result["periods"] = included
    # Periods named by an act only («КС-2 № 2»): the contract card may date them by the act itself.
    result["undated_periods"] = [] if future_year else [p for p in periods if not _date(p.get("date_end"))]
    result["quantity_date"] = max((_date(p["date_end"]) for p in included), default=None)
    result["quantity_cut"] = cut
    has_future_values = future_year or any(_date(p.get("date_end")) and _date(p["date_end"]) > cut
                            and any((_number(p.get(key)) or 0) != 0
                                    for key in ("quantity", "material_quantity", "amount"))
                            for p in periods)

    def asof(field: str, annual_field: str) -> tuple[float | None, str]:
        if invalid_lifetime:
            return None, 'Не подтверждено исходное основание накопления с начала строительства.'
        if lifetime and any(field in (period.get('invalid_fields') or []) for period in periods):
            return None, 'В периодах не прочитано числовое значение; оно не заменено нулём.'
        if year_conflict:
            return None, 'Даты выполнения не относятся к указанному году ведомости; требуется сверка исходника.'
        if future_year:
            return None, "Год ведомости позже выбранного среза; итог не использован как текущее выполнение."
        annual = _number(item.get(annual_field))
        if annual is None:
            return None, "Накопительный итог не подтверждён числом."
        if not any(_date(p.get("date_end")) for p in periods):
            return None, "Накопительный итог без дат выполнения; доступен только справочно."
        values = [(p, _number(p.get(field))) for p in periods]
        if any(value not in (None, 0) and not _date(p.get("date_end")) for p, value in values):
            return None, "Есть выполнение без даты периода; итог на дату среза не определён."
        if any(value not in (None, 0) and _date(p.get("date_start"))
               and _date(p.get("date_end")) and _date(p["date_start"]) > _date(p["date_end"])
               for p, value in values):
            return None, "Начало периода позже его окончания; итог на дату среза не определён."
        if any(value not in (None, 0) and _date(p.get("date_end")) > cut
               and (not _date(p.get("date_start")) or _date(p["date_start"]) <= cut)
               for p, value in values if _date(p.get("date_end"))):
            return None, "Период выполнения пересекает дату среза; делить его объём по дням нельзя."
        total = sum(value for _, value in values if value is not None)
        tolerance = max(1e-6, math.ulp(total)*4, math.ulp(annual)*4) if lifetime else max(1e-6, abs(annual)*1e-7)
        if abs(total-annual) > tolerance:
            return None, "Накопительный итог не сходится с объёмами периодов; требуется сверка."
        fact = sum(_number(p.get(field)) or 0 for p in included)
        return fact, "По датированным периодам, завершённым не позднее даты среза."

    fact, basis = asof("quantity", "completed_quantity")
    material, _ = asof("material_quantity", "material_quantity")
    amount, _ = asof("amount", "completed_amount")
    result["completed_amount"] = amount
    if lifetime:
        work, _ = asof('work_amount', 'completed_work_amount')
        material_amount, _ = asof('material_amount', 'completed_material_amount')
        result['completed_work_amount'] = work
        result['completed_material_amount'] = material_amount
        result['amount_split'] = (work is not None and material_amount is not None and amount is not None
                                  and math.isclose(work+material_amount, amount, rel_tol=0, abs_tol=0.005))
        witness = item.get('reported_lifetime_component_amounts')
        if (isinstance(witness,dict) and witness.get('schema') == 'ks6-lifetime-source-components-v1'
                and witness.get('basis') == 'labelled_lifetime_work_material_columns'):
            result['reported_lifetime_component_amounts'] = {
                **{key:witness[key] for key in ('schema','basis','work','material','total','work_cell','material_cell','total_cell') if key in witness},
                'period_scope':SCOPE,'cut':cut,'work_asof':work,'material_asof':material_amount,
                'source':dict(result['source'])}
    result["material_quantity"] = material
    result["quantity_basis"] = basis
    result["dated_completed_quantity"] = sum(_number(p.get("quantity")) or 0 for p in included) if included else None
    # Undated source totals remain explicitly separate reference values. An
    # annual total known to contain future periods is not exposed in this cut.
    for field in ("completed_quantity", "material_quantity", "completed_amount"):
        result["reported_"+field] = (_number(item.get(field)) if fact is None
                                     and not has_future_values else None)
    reported = result["reported_completed_quantity"]
    reported_plan = _number(result["plan_quantity"])
    result["reported_completion_ratio"] = (reported / reported_plan if reported is not None
                                           and reported_plan is not None and reported_plan > 0 else None)
    result["reported_quantity_basis"] = ("Итог ведомости, дата выполнения не подтверждена; не факт на дату среза."
        if not any(_date(p.get("date_end")) for p in periods) else
        "Справочный итог ведомости; как факт на дату среза не подтверждён.")
    result["future_periods_excluded"] = has_future_values
    if fact is None:
        result["warnings"].append(basis)
    if has_future_values:
        result["warnings"].append("Выполнение периодов позже даты среза исключено.")
    plan = _number(result["plan_quantity"])
    result["plan_quantity"], result["completed_quantity"] = plan, fact
    result["completion_ratio"] = fact / plan if plan is not None and plan > 0 and fact is not None else None
    if plan is None or plan <= 0:
        result["warnings"].append("Нет положительного полного объёма этой позиции; процент не определён.")
    if fact is not None and fact < 0:
        result["warnings"].append("Отрицательное выполнение требует проверки.")
    if result["completion_ratio"] is not None and result["completion_ratio"] > 1.000001:
        result["warnings"].append("Выполнение превышает объём позиции; требуется сверка.")
    return ledgers.stamp_duplicate_view(result)


def _terms_path(project: str) -> Path:
    return monitor._project_dir(project) / "cumulative_terms.json"


def _read_terms(project: str) -> dict:
    try:
        data = json.loads(_terms_path(project).read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}
    except (ValueError, OSError):
        raise ContractProblem("Сохранённые сроки договоров не прочитаны; проверьте хранилище проекта.") from None
    if not isinstance(data, dict):
        raise ContractProblem("Сохранённые сроки договоров имеют неверный формат.")
    return data


def _identity(item: dict) -> tuple | None:
    base, date = _reference_key(item), _date(item.get("contract_date"))
    return (*base, date) if all(base) and date else None


def _source_date_key(item: dict) -> str:
    """Keep an unparsed source date as evidence, never invent a calendar year."""
    supplied = item.get("source_date_key")
    if isinstance(supplied, str) and re.fullmatch(r'(?:raw-date|unverified-source):[0-9a-f]{64}', supplied):
        return supplied
    dates = sorted({_norm(entry.get("raw")) for entry in
                    (item.get("contract_date_evidence") or item.get("date_evidence") or [])
                    if isinstance(entry, dict) and _norm(entry.get("raw"))})
    source = item.get("source") or {}
    value = dates if dates else [item.get("file_sha256"), source.get("filename"), source.get("sheet")]
    digest = hashlib.sha256(json.dumps(value, ensure_ascii=False, separators=(',', ':')).encode()).hexdigest()
    return ('raw-date:' if dates else 'unverified-source:') + digest


def _source_identity(item: dict) -> tuple | None:
    """Source work identity; strict _identity still owns RSS/payment joins."""
    exact = _identity(item)
    if exact is not None:
        return exact
    base = _reference_key(item)
    return (*base, _source_date_key(item)) if all(base) else None


def _reference_differences(identity: tuple, entry: dict) -> list[str]:
    """Which identity attributes of a reference row (РСС, сводная) differ.

    An attribute the reference does not state at all is unknown, not a
    mismatch, only for the customer of the project's own RSS register, whose
    sheet may not name the customer. Every other attribute must be equal."""
    customer, contractor, number, date = identity
    other = _reference_key(entry)
    other_date = _date(entry.get("contract_date"))
    out = []
    if other[1] != contractor:
        out.append("подрядчик")
    if other[2] != number:
        out.append("номер договора")
    if not other_date:
        out.append("дата договора не указана")
    elif other_date != date:
        out.append("дата договора")
    if entry.get("customer_conflict"):
        out.append("в шапке РСС названы разные заказчики")
    elif other[0] and other[0] != customer:
        out.append("заказчик")
    elif not other[0] and entry.get("kind") != "rss":
        out.append("заказчик не указан")
    return out


def _physical_key(item: dict) -> tuple:
    from developaid_contract_detail_history import normalize_unit, work_identity
    base = tuple(_norm(item.get(field)) for field in ('position', 'name', 'scope')) + (normalize_unit(item.get('unit')),)
    return (*base, work_identity(item))


def _cumulative_money(physical: list[dict], warnings: list[str],
                      parts: dict | None = None, dated: list | None = None) -> tuple[float | None, str]:
    """Sum dated, nonduplicated work-period evidence, never RSS closing or payments.

    ``parts`` receives works (СМР) and materials money of the same periods when
    every period carries both labelled halves; otherwise they stay unknown.
    ``dated`` receives (start, end, total, works or None) of the same periods for
    the deadline pace; no second reading."""
    if parts is not None:
        parts.update(works=None, materials=None, split=False)
    if not physical:
        return None, "unspecified"
    periods, ranges, bases = {}, {}, set()
    uncertain = False
    import developaid_monitor_ledgers as ledgers
    for item in ledgers.aggregation_members(physical):
        from developaid_contract_period_stream import blocked
        if blocked(item):
            uncertain = True
            continue
        if item.get('detail_history_state') == 'unknown':
            uncertain = True
        work = _physical_key(item)
        if item.get("completed_amount") is None:
            uncertain = True
        for period in item.get("periods") or []:
            # An empty cell group is not an execution record. Only omit it
            # after _physical has reconciled this item's monetary total;
            # never turn a missing price for a stated quantity into zero.
            if (item.get("completed_amount") is not None
                    and all(period.get(field) is None
                            for field in ("amount", "quantity", "material_quantity"))):
                continue
            first, last = _date(period.get("date_start")), _date(period.get("date_end"))
            amount = _number(period.get("amount"))
            if not first or not last or amount is None or first > last:
                uncertain = True
                continue
            key = (*work, first, last)
            evidence = (amount, _number(period.get("quantity")), _number(period.get("material_quantity")),
                        _number(period.get("work_amount")) if period.get("amount_split") else None,
                        _number(period.get("material_amount")) if period.get("amount_split") else None)
            if key in periods and periods[key] != evidence:
                uncertain = True
            periods[key] = evidence
            for previous_first, previous_last in ranges.setdefault(work, set()):
                if (first, last) != (previous_first, previous_last) and first <= previous_last and previous_first <= last:
                    uncertain = True
            ranges[work].add((first, last))
            if period.get("amount_basis") == "conflicting":
                uncertain = True
            basis = _basis(period.get("amount_basis"))
            if basis != "unspecified":
                bases.add(basis)
    if len(bases) > 1:
        uncertain = True
        warnings.append("В загруженных накопительных различаются базы НДС выполнения; суммы не сложены.")
    if uncertain or not periods:
        warnings.append("Сумма выполнения по загруженным накопительным на срез не подтверждена: проверьте даты, пересечения периодов, сохранённые суммы и повторяющиеся позиции.")
        return None, "unspecified"
    split = all(v[3] is not None and v[4] is not None for v in periods.values())
    if parts is not None and split:
        parts.update(works=sum(v[3] for v in periods.values()),
                     materials=sum(v[4] for v in periods.values()), split=True)
    if dated is not None:
        dated.extend((dt.date.fromisoformat(key[-2]), dt.date.fromisoformat(key[-1]), value[0],
                      value[3] if split else None)
                     for key, value in periods.items())
    return sum(value[0] for value in periods.values()), next(iter(bases)) if bases else "unspecified"


def _qualify(snapshot: dict, cut: str) -> tuple[list[dict], list[dict], list[dict], dict]:
    """One archive's contracts and header notes, each tagged with its own archive."""
    archive_day, identifier = snapshot.get("fact_date") or snapshot.get("taken_at"), snapshot.get("snapshot_id")
    owners: dict[int, dict] = {}
    primary, unresolved = [], []
    for original in snapshot.get("ledgers") or []:
        from developaid_monitor_ledgers import statement_fact_date
        fact_day = statement_fact_date(snapshot, original)
        ledger = dict(original, kind="ledger", source_date=fact_day, archive_snapshot_id=identifier)
        missing = [label for field, label in (("customer", "заказчик"), ("contractor", "контрагент"),
                   ("contract", "номер договора"), ("contract_date", "действительная дата договора"))
                   if not (_date(ledger.get(field)) if field == "contract_date" else str(ledger.get(field) or "").strip())]
        if not missing and _date(ledger["contract_date"]) > cut:
            missing.append("дата договора не позже среза")
        if missing:
            unresolved.append({"source": _source(ledger.get("source"), "Накопительная ведомость работ"),
                "contractor": ledger.get("contractor") or "", "contract": ledger.get("contract") or "",
                "contract_date": ledger.get("contract_date"),
                "date_evidence": _date_evidence(snapshot, ledger),
                "identity_warnings": ledger.get("identity_warnings") or [],
                "party_evidence": ledger.get("party_evidence") or {},
                "date_confirmation": ledger.get("date_confirmation"),
                "snapshot_id": identifier, "source_date": fact_day, "file_sha256": ledger.get("file_sha256"),
                "reason": "В шапке не подтверждены: " + ", ".join(missing) + ". Источник не потерян и не объединён по догадке."})
            if missing == ["действительная дата договора"]:
                # Known contractor + number are enough to display the source
                # and its quantities. Date qualification stays explicit and
                # cannot enrich RSS, payments or dated legal assertions.
                ledger["contract_date_unverified"] = True
                unresolved[-1]["included_in_register"] = True
                owners[id(unresolved[-1])] = ledger
                primary.append(ledger)
            continue
        primary.append(ledger)
    summary_sources = [dict(item, kind='summary', source_date=archive_day, archive_snapshot_id=identifier)
                       for item in snapshot.get('summary_contracts') or []]
    for summary in summary_sources:
        if summary.get('document_form') != 'closing_summary':
            continue  # Unqualified saved/RSS projections do not expand the universe.
        missing = [label for field, label in (('customer', 'заказчик'), ('contractor', 'подрядчик'),
                   ('contract', 'номер договора')) if not str(summary.get(field) or '').strip()]
        if missing:
            unresolved.append({'source': _source(summary.get('source'), 'Сводная по КС-2'),
                'contractor': summary.get('contractor') or '', 'contract': summary.get('contract') or '',
                'source_kind': 'closing_summary', 'snapshot_id': identifier, 'source_date': archive_day,
                'reason': 'В сводной не подтверждены: ' + ', '.join(missing) + '.'})
            continue
        identity = _identity(summary)
        if identity and any(_identity(ledger) and not _reference_differences(_identity(ledger), summary)
                            for ledger in primary):
            continue  # Enrich the existing cumulative id, never create a copy.
        if _date(summary.get('contract_date')) and _date(summary['contract_date']) > cut:
            continue
        if not _date(summary.get('contract_date')):
            unresolved.append({'source': _source(summary.get('source'), 'Сводная по КС-2'),
                'contractor': summary.get('contractor') or '', 'contract': summary.get('contract') or '',
                'source_kind': 'closing_summary', 'included_in_register': True,
                'snapshot_id': identifier, 'source_date': archive_day,
                'reason': 'В сводной не подтверждена дата договора; денежный источник сохранён отдельно.'})
            owners[id(unresolved[-1])] = summary
        primary.append(summary)
    return primary, summary_sources, unresolved, owners


def qualified_sources(snapshot: dict | None, cut: str) -> tuple[list, list, list]:
    """Read-only compatibility for the accepted source-bound identity seam.

    Archive composition still owns qualification, notes and raw source tags.
    The identity seam consumes the same three source collections without
    changing the register's raw carry/grouping or any source/binding bytes.
    """
    primary, summaries, unresolved, _ = _qualify(snapshot or {}, cut)
    return primary, summaries, unresolved


def _carry(item: dict, newer: dict[tuple, set]) -> str:
    """Whether a contract of an earlier archive is absent from every newer one.

    A newer archive owns the whole contract: its figures are cumulative, so an
    earlier observation is never added to it. A shared number with a different
    confirmed date is another contract; without a date on either side the match
    is not decided by a guess, the earlier record is withheld and named.
    """
    dates = newer.get(_base_key(item))
    if dates is None:
        return "carry"
    date = _date(item.get("contract_date"))
    if date and date in dates:
        return "superseded"
    return "carry" if date and None not in dates else "unmatched"


@stage_profile.stage('archive_composition')
def _composition(project: str, cut: str, cache: dict | None = None, *, _verified_archives=None) -> dict:
    """Keep detailed KS history and choose closing-summary editions separately.

    Missing books/periods in an incremental upload are not cancellations.
    Detailed observations retain their archive; the period projector resolves
    duplicates and revisions before any monetary aggregation.
    """
    warnings, archives = [], []
    for candidate in (_verified_archives if _verified_archives is not None else _archives(project, cut, cache)):
        if not _date(candidate.get("taken_at")) or _date(candidate.get("taken_at")) > cut:
            warnings.append("Дата накопительного архива не подтверждена или позже среза; архив не включён в этот срез.")
            continue
        import developaid_monitor_ledgers as ledgers
        try:
            archives.append(ledgers.effective_snapshot(project, cut, snapshot=candidate))
        except ledgers.LedgerProblem as exc:
            raise ContractProblem(str(exc)) from None
    primary, summaries, unresolved, carried = [], [], [], []
    newest_ids = set()
    newest_identities = set()
    newer_summaries: dict[tuple, set] = {}
    newer_details: dict[tuple, set] = {}
    for position, archive in enumerate(archives):
        items, sources, notes, owners = _qualify(archive, cut)
        if not position:
            newest_ids = {identifier for identifier, _ in _groups(items, project)}
            newest_identities = {_identity(item) for item in [*items, *sources]} - {None}
        if position:
            decisions = {}
            for item in [*items, *sources]:
                decision = _carry(item, newer_details if item.get('kind') == 'ledger' else newer_summaries)
                # A dated detailed revision supplements the same contract's
                # history. An unconfirmed contract identity does not authorize
                # merging two sets of money or creating another legal contract.
                decisions[id(item)] = ('carry' if item.get('kind') == 'ledger' and decision == 'superseded'
                                       else decision)
            day = _date(archive.get("taken_at"))
            for item in items:
                if decisions[id(item)] == "unmatched":
                    unresolved.append({"source": _source(item.get("source"), "Накопительная ведомость работ"),
                        "contractor": item.get("contractor") or "", "contract": item.get("contract") or "",
                        "contract_date": _date(item.get("contract_date")),
                        "snapshot_id": archive.get("snapshot_id"), "source_date": item.get("source_date") or day,
                        'file_sha256': item.get('file_sha256'),
                        'date_evidence': _date_evidence(archive, item),
                        'identity_warnings': item.get('identity_warnings') or [],
                        'party_evidence': item.get('party_evidence') or {},
                        "reason": f"Договор из архива от {_ru_date(day)} не перенесён в реестр: в более новом архиве "
                                  "есть договор того же подрядчика с тем же номером, но дата договора не подтверждена "
                                  "в одной из шапок. Чтобы договор не задвоился, показаны данные нового архива."})
            items = [item for item in items if decisions[id(item)] == "carry"]
            sources = [item for item in sources if decisions[id(item)] == "carry"]
            kept = {id(item) for item in [*items, *sources]}
            # Header problems remain attached to their own retained source.
            # A similarly named file in another archive is not its identity.
            notes = [note for note in notes if (id(note) in owners and id(owners[id(note)]) in kept)
                     or id(note) not in owners]
            if items:
                carried.append({"snapshot_id": archive.get("snapshot_id"), "taken_at": day,
                                "warnings": _warnings(archive.get("warnings"))})
        primary.extend(items)
        summaries.extend(sources)
        unresolved.extend(notes)
        for item in sources:
            newer_summaries.setdefault(_base_key(item), set()).add(_date(item.get("contract_date")))
        for item in items:
            if item.get('kind') == 'ledger':
                newer_details.setdefault(_base_key(item), set()).add(_date(item.get('contract_date')))
    # A fresh summary enriches the existing detailed card. It never claims
    # that an older detailed ledger disappeared or becomes a second card.
    detailed = [item for item in primary if item.get("kind") == "ledger"]
    detailed_identities = {_identity(item) for item in detailed} - {None}
    primary = detailed + [item for item in primary if item.get("kind") != "ledger"
                          and (_identity(item) is None or _identity(item) not in detailed_identities)]
    # A summary may use a supported full/short legal-form equivalent while
    # the detailed card retains its original persisted id. Count its presence
    # only when the canonical identity points to exactly one retained card.
    canonical_ids = {}
    for identifier, items in _groups(primary, project):
        for item in items:
            canonical_ids.setdefault(_identity(item), set()).add(identifier)
    for identity in newest_identities:
        matches = canonical_ids.get(identity, set())
        if len(matches) == 1:
            newest_ids.update(matches)
    snapshot = archives[0] if archives else None
    dates = sorted(set(((snapshot or {}).get('fact_dates') or {}).values()))
    latest_fact = dates[-1] if dates else (snapshot or {}).get("fact_date") or (snapshot or {}).get("taken_at")
    return {"snapshot": snapshot, "source_date": latest_fact,
            "source_date_range": [dates[0], dates[-1]] if len(dates) > 1 else None,
            "by_snapshot": {archive.get("snapshot_id"): archive for archive in archives},
            "primary": primary, "summaries": summaries, "unresolved": unresolved,
            "carried": carried, "warnings": warnings, "reduced_sheets": {}, 'newest_ids': newest_ids}


def _source_place(source: Any) -> tuple[str, str]:
    source = source if isinstance(source, dict) else {}
    return (str(source.get("filename") or ""), str(source.get("sheet") or ""))


def _ru_date(value: Any) -> str:
    day = _date(value)
    return ".".join(reversed(day.split("-"))) if day else "неизвестной даты"


@stage_profile.stage('register_build')
def _build_raw(project: str, cut: str = "", *, include_history: bool = True,
               _archive_cache: dict | None = None) -> dict:
    """The universe is the contracts explicitly present in uploaded documents."""
    cut = _cut(cut)
    if not str(project or "").strip():
        raise ContractProblem("Выберите проект.")
    if include_history and _archive_cache is None:
        _archive_cache = {}
    composition = _composition(project, cut, _archive_cache)
    import developaid_contract_ownership as ownership
    ownership.capture(composition)
    snapshot, archive_day = composition["snapshot"], composition["source_date"]
    by_snapshot = composition["by_snapshot"]
    warnings = list(composition["warnings"])
    primary, unresolved = composition["primary"], composition["unresolved"]
    import developaid_contract_pdf_intake as pdf_intake
    pdf_sources = pdf_intake.sources(project, cut)
    summary_sources = composition["summaries"]
    rss, rss_day = [], None
    if primary:
        rss, rss_day, rss_warnings = _read_rss(project, cut)
        warnings.extend(rss_warnings)
    extras = [*rss, *summary_sources]
    terms, rows = (_read_terms(project) if primary else {}), []
    groups = _groups(primary, project)
    families = {family['owner_id']: family for family in document_families(
        [{**items[0], 'id': identifier} for identifier, items in groups], pdf_sources)}
    claims: dict[int, int] = {}
    for _, ledger_items in groups:
        identity = _identity(ledger_items[0])
        for entry in extras:
            if identity and not _reference_differences(identity, entry):
                claims[id(entry)] = claims.get(id(entry), 0) + 1
    ambiguous = sum(1 for count in claims.values() if count > 1)
    if ambiguous:
        warnings.append(f"{ambiguous} строк РСС или сводной подходят сразу к нескольким договорам из накопительных "
                        "по подрядчику, номеру и дате; они не присоединены ни к одному.")
    for identifier, ledger_items in groups:
        first = ledger_items[0]
        # Identity follows the newest detailed header. Each observation below
        # retains its own archive; a summary never replaces detailed KS.
        row_snapshot = by_snapshot.get(first.get("archive_snapshot_id")) or snapshot or {}
        identity = _identity(first)
        pdf_source_ids = families[identifier]['document_source_ids']
        matched = [entry for entry in extras if entry not in ledger_items and identity and not _reference_differences(identity, entry)
                   and claims.get(id(entry), 0) == 1]
        items = ledger_items + matched
        rss_candidates = [entry for entry in extras if entry.get("kind") == "rss" and identity
                          and entry not in matched
                          and (_reference_key(entry)[1] == identity[1] or _reference_key(entry)[2] == identity[2])]
        rss_items = [x for x in items if x.get("kind") == "rss"]
        summary_items = [x for x in items if x.get("kind") == "summary"]
        row_warnings = _warnings([v for x in items for v in [*(x.get("warnings") or []), *(x.get("identity_warnings") or [])]])
        if identity in composition["reduced_sheets"]:
            row_warnings.append(composition["reduced_sheets"][identity])
        rss_amount, rss_completed, rss_amount_basis, rss_completed_basis = _rss_money(items, row_warnings)
        summary_amount, summary_completed, summary_amount_basis, summary_completed_basis = _summary_money(items, cut, row_warnings)
        amount, amount_basis = (summary_amount, summary_amount_basis) if summary_items else (rss_amount, rss_amount_basis)
        amount_source = ("Сводная: полная сумма договора" if summary_amount is not None else
                         "РСС: полная сумма договора" if rss_amount is not None else "Полная сумма договора не подтверждена")
        from developaid_contract_files import document_prices, ContractFilesProblem
        try:
            amount_documents = document_prices(project, identifier, cut, source_ids=pdf_source_ids)
        except ContractFilesProblem as exc:
            amount_documents = None
            row_warnings.append(str(exc))
        if summary_amount is not None and rss_amount is not None and abs(summary_amount-rss_amount) > .01:
            amount = None
            row_warnings.append("РСС и сводная дают разные полные суммы договора; " +
                ("действующая цена взята из договора или ДС." if amount_documents and amount_documents['state'] == 'known'
                 else "действующая цена не выбрана автоматически."))
        if amount_documents:
            row_warnings.extend(amount_documents['warnings'])
            if amount_documents['history']:
                old_amount = amount
                amount, amount_basis = amount_documents['amount'], amount_documents['amount_basis']
                amount_source = ((amount_documents['source'] or {}).get('label') or
                                 'Полная цена действующего договора или ДС не прочитана')
                if old_amount is not None and amount is not None and abs(old_amount-amount) > .005:
                    row_warnings.append('Полная цена из действующего договора или ДС отличается от суммы '
                                        'в сводной или РСС. В расчёте использована цена договора; источник сохранён для сверки.')
        import developaid_contract_execution_books as execution_books
        execution_ledgers, execution_choice = execution_books.select_sources(project, identifier, cut, ledger_items)
        physical_sources = []
        for ledger in execution_ledgers:
            if ledger.get('kind') != 'ledger':
                continue
            import developaid_monitor_ledgers as ledgers
            from developaid_monitor_ledger_lifetime import work_projection
            archive = by_snapshot.get(ledger.get('archive_snapshot_id')) or {}
            native = ledger
            ledger = work_projection(native, archive.get('customer_material_blocks') or [])
            if ledger is not native:
                count = len(native['items']) - len(ledger['items']) - 1
                row_warnings.append(f'Давальческие материалы ({count} поз.) сохранены отдельно от выполнения работ.')
            duplicates = ledgers.verified_duplicate_sources(ledger.get('items') or [])
            with stage_profile.measure('physical_projection'):
                physical_sources.append((ledger, [_physical(item, ledger, cut, _duplicates=duplicates)
                                                  for item in ledger.get('items') or []]))
        physical = [item for _, views in physical_sources for item in views]
        detail_history = None
        mixed_temporal_scope = (any(ledger.get('period_scope') == 'construction_lifetime' for ledger, _ in physical_sources)
            and any(type(ledger.get('period_year')) is int for ledger, _ in physical_sources))
        if len({ledger.get('archive_snapshot_id') for ledger, _ in physical_sources}) > 1 or mixed_temporal_scope:
            from developaid_contract_detail_history import compose
            from developaid_monitor_statement_sources import statement_family_map
            detail_history = compose(physical_sources, cut,
                                     statement_families=statement_family_map(physical_sources))
            physical = detail_history['items']
            row_warnings.extend(detail_history['warnings'])
        money_parts: dict = {}
        dated_money: list = []
        completed, completed_basis = _cumulative_money(physical, row_warnings, money_parts, dated_money)
        from developaid_monitor_ledger_lifetime import valid_scope as lifetime_scope, SCOPE as LIFETIME_SCOPE
        lifetime_financial_valid = all(lifetime_scope(ledger) and ledger.get('financial_source_complete') is True
            for ledger, _ in physical_sources if ledger.get('period_scope') == LIFETIME_SCOPE)
        if not lifetime_financial_valid:
            # Readable line observations remain visible, but a contradictory or
            # unread full source total cannot certify contract cash or pace.
            completed, completed_basis = None, 'unspecified'
            money_parts.update(works=None, materials=None, split=False)
            dated_money.clear()
            row_warnings.append('Общий денежный итог накопительной не подтверждён: напечатанный итог требует сверки. Значения исходных строк сохранены отдельно; процент и темп договора не рассчитаны.')
        if amount is None:
            row_warnings.append("Нет подтверждённой полной суммы договора. Итог года или отдельной ведомости не использован как цена всего договора.")
        comparable = (amount_basis != "conflicting" and completed_basis != "conflicting"
                      and not (amount_basis != "unspecified" and completed_basis != "unspecified"
                               and amount_basis != completed_basis))
        if amount_documents and amount_documents['history']:
            # A new denominator needs an established basis on both sides.
            # Existing source observations retain their earlier qualification.
            comparable = amount_basis == completed_basis and amount_basis in {'with_vat', 'without_vat'}
            if not comparable and physical_sources:
                row_warnings.append('Для процента по новой полной цене договора нужно подтвердить базу НДС '
                                    'этой цены и выполнения. Прежний показатель источника сохранён справочно.')
        if not comparable and not (amount_documents and amount_documents['history']):
            row_warnings.append("Полная сумма договора и выполнение по накопительным имеют разные базы НДС; процент и остаток не рассчитаны.")
        ratio = completed / amount if comparable and amount is not None and amount > 0 and completed is not None else None
        if ratio is not None and (ratio < 0 or ratio > 1.000001):
            row_warnings.append("Выполнение по загруженным накопительным выходит за пределы полной суммы договора; требуется сверка.")
        deadlines = {_date(x.get("deadline")) for x in items if _date(x.get("deadline"))}
        deadline = next(iter(deadlines)) if len(deadlines) == 1 else None
        deadline_source = {"label": "Срок из источника"} if deadline else None
        if len(deadlines) > 1:
            row_warnings.append("В источниках указаны разные сроки договора; срок не выбран автоматически.")
        # A condition explicitly amended by a dated agreement supersedes its
        # earlier text. An agreement changing only prices does not erase it.
        from developaid_contract_files import document_terms, ContractFilesProblem
        try:
            deadline_documents = document_terms(project, identifier, cut, source_ids=pdf_source_ids)
        except ContractFilesProblem as exc:
            deadline_documents = None
            row_warnings.append(str(exc))
        if deadline_documents and deadline_documents['history']:
            deadline = deadline_documents['deadline']
            deadline_source = deadline_documents['source']
        if deadline_documents:
            row_warnings.extend(deadline_documents['warnings'])
        manual = terms.get(identifier)
        manual_reference = None
        if isinstance(manual, dict) and _date(manual.get("deadline")):
            updated = str(manual.get("updated_at") or "")
            updated_day = _date(updated[:10])
            manual_reference = {"deadline": _date(manual["deadline"]), "note": str(manual.get("note") or ""),
                                "updated_at": manual.get("updated_at"), "label": "Текущий ручной срок",
                                "applicable_to_cut": bool(updated_day and updated_day <= cut)}
            if updated_day and updated_day <= cut:
                deadline = manual_reference["deadline"]
                deadline_source = {"label": "Указан вручную", "note": manual_reference["note"],
                                   "updated_at": manual.get("updated_at")}
            else:
                row_warnings.append("Ручной срок введён позже даты среза или дата ввода неизвестна; он показан только как текущая справка.")
        financial = []
        if rss_items:
            financial.append({"label": "РСС — справочная сверка", "amount": rss_amount,
                "completed": rss_completed, "completed_label": ("Столбец L РСС: «" +
                    str((rss_items[0].get("source") or {}).get("completed_header") or "заголовок не подтверждён") +
                    "»; показатель источника, не выполнение по накопительным"),
                "source": _source(rss_items[0].get("source")), "source_date": rss_day,
                "amount_basis": rss_amount_basis, "completed_basis": rss_completed_basis})
        if summary_items:
            financial.append({"label": "Сводная — справочная сверка", "amount": summary_amount,
                "completed": summary_completed, "completed_label": "Сумма актов сводной; не подмена выполнения по накопительным",
                "source": _source(summary_items[0].get("source")), "source_date": summary_items[0].get("source_date"),
                "amount_basis": summary_amount_basis, "completed_basis": summary_completed_basis,
                "acts": [{"number": act.get("number"), "date": _date(act.get("date")), "amount": _number(act.get("amount")),
                          "source": _source(act.get("source"))}
                         for summary in summary_items for act in summary.get("acts") or []]})
        references = []
        for ledger, views in physical_sources:
            ledger_snapshot = by_snapshot.get(ledger.get('archive_snapshot_id')) or row_snapshot
            source_items = ledgers.aggregation_members(ledger.get('items') or [])
            values = [_number(item.get("completed_amount")) for item in source_items]
            planned_values = [_number(item.get("planned_amount")) for item in source_items]
            future_excluded = any(item.get("future_periods_excluded") for item in views)
            from developaid_monitor_ledger_lifetime import valid_scope as lifetime_scope, SCOPE as LIFETIME_SCOPE
            lifetime = lifetime_scope(ledger)
            monetary_views = ledgers.aggregation_members(views)
            lifetime_values = [_number(item.get('completed_amount')) for item in monetary_views]
            lifetime_cut_proven = (lifetime and bool(lifetime_values)
                and all(v is not None for v in lifetime_values)
                and all(item.get('period_scope') == LIFETIME_SCOPE and item.get('quantity_cut') == cut for item in monetary_views))
            reported_completed = (sum(values) if not future_excluded and values
                                  and all(v is not None for v in values) else None)
            if lifetime:
                reported_completed = math.fsum(lifetime_values) if lifetime_cut_proven else None
            reported_planned = (sum(planned_values) if planned_values
                                and all(v is not None for v in planned_values) else None)
            planned_bases = {item.get("planned_amount_basis") for item in source_items} - {None, "", "unspecified"}
            completed_bases = ({item.get("completed_amount_basis") for item in source_items}
                               | {p.get("amount_basis") for item in source_items for p in item.get("periods") or []}) - {None, "", "unspecified"}
            statement_comparable = (_basis_metadata_current(ledger_snapshot)
                                    and "conflicting" not in planned_bases | completed_bases
                                    and len(planned_bases) <= 1 and len(completed_bases) <= 1
                                    and not (planned_bases and completed_bases and planned_bases != completed_bases))
            split_items = monetary_views if lifetime else source_items
            source_split = bool(split_items) and all(item.get("amount_split")
                and _number(item.get("completed_work_amount")) is not None
                and _number(item.get("completed_material_amount")) is not None for item in split_items)
            financial_complete = bool(source_items) and all(
                _number(item.get(field)) is not None for item in source_items
                for field in ('planned_amount', 'completed_amount')) and not ledger.get('unread_rows_count')
            if lifetime:
                financial_complete = (financial_complete and lifetime_cut_proven
                    and ledger.get('financial_source_complete') is not False)
            natural_complete = bool(source_items) and all(item.get('unit') and all(
                _number(item.get(field)) is not None for field in ('plan_quantity', 'completed_quantity'))
                for item in source_items)
            planned_split = bool(source_items) and all(item.get('planned_cost_split') is True and all(
                _number(item.get(field)) is not None for field in ('planned_work_amount', 'planned_material_amount'))
                and _number(item.get('planned_amount')) is not None
                and abs(_number(item.get('planned_work_amount'))+_number(item.get('planned_material_amount'))
                        -_number(item.get('planned_amount'))) <= max(.01, abs(_number(item.get('planned_amount')))*1e-7)
                for item in source_items)
            planned_works = sum(_number(item.get('planned_work_amount')) for item in source_items) if planned_split else None
            planned_materials = sum(_number(item.get('planned_material_amount')) for item in source_items) if planned_split else None
            completed_works = (sum(_number(item.get('completed_work_amount')) for item in split_items)
                               if source_split and reported_completed is not None else None)
            completed_materials = (sum(_number(item.get('completed_material_amount')) for item in split_items)
                                   if source_split and reported_completed is not None else None)
            part_bases = {item.get('planned_work_amount_basis') for item in source_items} - {None, '', 'unspecified'}
            parts_comparable = (planned_split and source_split and financial_complete and _basis_metadata_current(ledger_snapshot)
                and 'conflicting' not in part_bases | completed_bases and len(part_bases) <= 1
                and len(completed_bases) <= 1 and not (part_bases and completed_bases and part_bases != completed_bases)
                and all(_number(item.get(field)) >= 0 for item in source_items
                        for field in ('planned_work_amount', 'planned_material_amount')))
            reference_source = _source(ledger.get("source"), "Накопительная ведомость")
            reference_source.update(snapshot_id=ledger.get('archive_snapshot_id'),
                                    file_sha256=ledger.get('file_sha256'), source_date=ledger.get('source_date'))
            references.append({"source": reference_source,
                "period_year": ledger.get("period_year"), "source_date": ledger.get("source_date"),
                "completed": reported_completed,
                "planned": reported_planned,
                "completion_ratio": (reported_completed / reported_planned
                                     if reported_completed is not None
                                     and reported_planned is not None and reported_planned > 0
                                     and statement_comparable else None),
                "monetary_comparable": statement_comparable,
                'financial_complete': financial_complete, 'natural_complete': natural_complete,
                "source_complete": bool(ledger.get("source_complete")) and all(
                    _number(item.get(field)) is not None for item in source_items
                    for field in ("plan_quantity", "planned_amount", "completed_quantity", "completed_amount")),
                "unread_rows_count": ledger.get("unread_rows_count", 0),
                "incomplete_rows_count": ledger.get("incomplete_rows_count", 0),
                "planned_amount_basis": ("conflicting" if len(planned_bases) > 1 else
                                         next(iter(planned_bases)) if planned_bases else "unspecified"),
                "completed_amount_basis": ("conflicting" if len(completed_bases) > 1 else
                                           next(iter(completed_bases)) if completed_bases else "unspecified"),
                "amount_scope": "statement",
                "stated_contract_amount": _number(ledger.get("contract_amount")),
                "works_materials_split": source_split,
                'planned_cost_split': planned_split,
                'planned_works': planned_works, 'planned_materials': planned_materials,
                'completed_works': completed_works, 'completed_materials': completed_materials,
                'parts_monetary_comparable': parts_comparable,
                'works_completion_ratio': (completed_works/planned_works if parts_comparable
                    and planned_works is not None and planned_works > 0 and completed_works is not None else None),
                'materials_completion_ratio': (completed_materials/planned_materials if parts_comparable
                    and planned_materials is not None and planned_materials > 0 and completed_materials is not None else None),
                "period_dates_known": bool(ledger.get("period_dates_known")),
                "future_periods_excluded": future_excluded,
                "label": "Сумма сохранённых итогов позиций этой ведомости; справочно, период закрытия не установлен"})
            if lifetime:
                references[-1].update(period_scope=LIFETIME_SCOPE, native_lifetime_scope=True,
                    monetary_cut_proven=lifetime_cut_proven, quantity_cut=cut,
                    financial_source_valid=ledger.get('financial_source_complete') is True,
                    footer_evidence=ledger.get('footer_evidence') or [],
                    label='Накопление с начала строительства по датированным периодам на дату среза. Годовой итог не выводился.')
        from developaid_monitor_statement_sources import unique_statement_sources
        references = unique_statement_sources(references, physical_sources)
        physical = physical_sections(physical)
        summary_only = not any(ledger.get('kind') == 'ledger' for ledger in ledger_items)
        row = {"id": identifier, "contractor": str(first.get("contractor") or ""),
               'source_kind': 'closing_summary' if summary_only else 'cumulative',
               "customer": str(first.get("customer") or ""), "contract": str(first.get("contract") or ""),
               "contract_date": _date(first.get("contract_date")),
               "source_date_key": _source_date_key(first),
               "contract_identity_kind": ('closing_summary_date_unverified' if not _date(first.get('contract_date')) else 'closing_summary')
                   if summary_only else "source_header_date_unverified" if not _date(first.get("contract_date")) else "header",
               "identity_source": first.get("identity_source") or {},
               "date_confirmation": first.get("date_confirmation"),
               "date_confirmations": [x["date_confirmation"] for x in ledger_items if x.get("date_confirmation")],
               "date_evidence": [e for x in ledger_items for e in _date_evidence(by_snapshot.get(x.get("archive_snapshot_id")) or row_snapshot, x)],
               "subject": str(next((x.get("subject") for x in items if x.get("subject")), "")),
               "amount": amount, "amount_source_label": amount_source,
               "completed": completed, "completion_ratio": ratio,
               **({"lifetime_financial_sources_valid": lifetime_financial_valid} if any(ledger.get("period_scope") == LIFETIME_SCOPE for ledger, _ in physical_sources) else {}),
               # Works (СМР) and materials supply are separate facts; delivery is
               # not construction. Unknown when the books do not label both halves.
               "completed_works": money_parts.get("works"),
               "completed_materials": money_parts.get("materials"),
               "works_materials_split": bool(money_parts.get("split")),
               "works_materials_note": ("" if money_parts.get("split") or completed is None else
                   "В накопительных этого договора суммы работ (СМР) и материалов не разделены; "
                   "показано общее выполнение."),
               "amount_basis": amount_basis, "completed_basis": completed_basis,
               "monetary_comparable": comparable,
               "remaining": amount-completed if comparable and amount is not None and completed is not None else None,
               "deadline": deadline, "deadline_source": deadline_source,
               "manual_deadline_reference": manual_reference, "deadline_passed": bool(deadline and deadline < cut),
               "source": _source(first.get("source"), 'Договор из сводной КС-2' if summary_only else "Договор из шапки накопительной"),
               "source_date": first.get("source_date"), "source_snapshot_id": row_snapshot.get("snapshot_id"),
               "warnings": _warnings(row_warnings),
               "requires_reconciliation": bool(row_warnings), "physical_items": physical,
               "sources": [_observed_source(x) for x in ledger_items],
               "financial_sources": financial,
               "rss_match": _rss_match(identity, rss_items, rss_candidates, rss_day),
               "scope": sorted({str(item.get("scope") or "") for item in physical if item.get("scope")}),
               "performance_basis": ('Денежное закрытие по КС-2 из сводной; не физическая готовность и не объёмы КС-6а'
                   if summary_only else "Денежное выполнение только по загруженным накопительным и завершённым датированным периодам; не оплата и не физическая готовность"),
               "performance_source_count": len(references), "reported_performance_sources": references}
        if execution_choice is not None:
            row['execution_book_choice'] = execution_choice
            if execution_choice['state'] == 'stale':
                row['warnings'] = _warnings([*row['warnings'], execution_choice['reason']])
        if summary_items:
            latest_summary = max(summary_items, key=lambda item: str(item.get('source_date') or ''))
            row['summary_source_date'] = latest_summary.get('source_date')
            row['summary_source_snapshot_id'] = latest_summary.get('archive_snapshot_id')
            # A percentage using the current summary's price is an observation
            # of both inputs, not a retroactive change to the older KS date.
            if (ratio is not None and summary_amount is not None and amount == summary_amount
                    and not (amount_documents and amount_documents['history'])):
                observation = max([first, *summary_items], key=lambda item: str(item.get('source_date') or ''))
                row['financial_observation_date'] = observation.get('source_date')
                row['financial_observation_snapshot_id'] = observation.get('archive_snapshot_id')
        if detail_history is not None:
            row['detail_history'] = {
                'source_count': len(physical_sources),
                'state': 'unknown' if detail_history.get('source_selection') or any(item.get('detail_history_state') == 'unknown' for item in physical) else 'known',
                'source_dates': sorted({item.get('source_date') for item, _ in physical_sources if item.get('source_date')}),
                'note': 'Сохранённые КС объединены по работам и периодам. Отсутствие ведомости в новой загрузке не отменяет прежние данные.',
            }
            if detail_history.get('source_selection'):
                row['source_selection'] = detail_history['source_selection']
        if snapshot and row_snapshot.get("snapshot_id") != snapshot.get("snapshot_id"):
            # Not a source warning: the figures are complete for their own date.
            row_day = row.get('source_date') or row_snapshot.get('fact_date') or row_snapshot.get('taken_at')
            admission = snapshot.get('taken_at')
            row["carried_from_archive"] = {"snapshot_id": row_snapshot.get("snapshot_id"),
                "taken_at": row_day, "newest_taken_at": admission,
                "text": (f"Подробные КС на {_ru_date(row_day)}. "
                         f"Сводная обновлена на {_ru_date(row.get('summary_source_date'))}; прежние ведомости сохранены."
                         if row.get('summary_source_date') and row['summary_source_date'] > str(row_day or '')
                         else ("Сводная по закрытию" if summary_only else "Накопительная КС-6а")
                              + f" на {_ru_date(row_day)}. "
                              + f"Загрузка КС от {_ru_date(admission)} не обновила эти данные.")}
        if deadline_documents and deadline_documents['history']:
            row['deadline_documents'] = deadline_documents
        if amount_documents and amount_documents['history']:
            row['amount_documents'] = amount_documents
            row['amount_source'] = amount_documents['source']
        if summary_only:
            row['summary_progress'] = _summary_observation(summary_items, cut)
            if amount_documents and amount_documents['history']:
                from developaid_contract_price import rebase_summary
                row['summary_progress'] = rebase_summary(row['summary_progress'], amount_documents)
        else:
            from developaid_monitor_statement_union import statement_union
            if detail_history is not None and row['detail_history']['state'] == 'unknown':
                row['statement_progress'] = {'state': 'unknown', 'ratio': None,
                    'why': 'В истории КС есть неполные или противоречивые наблюдения. Общий процент не выбран автоматически.'}
            elif detail_history is not None:
                # Qualify the base sources of projected rows, including older
                # immutable bindings represented by one identical statement.
                from developaid_monitor_statement_union import _source as source_key
                from developaid_monitor_statement_sources import statement_source_keys
                active = {source_key(item.get('source')) for item in physical}
                row['statement_progress'] = statement_union(dict(row,
                    reported_performance_sources=[ref for ref in references if statement_source_keys(ref) & active]))
            else:
                row["statement_progress"] = statement_union(row)
        row["risk"] = contract_risk.forecast(
            amount=amount, completed=completed, comparable=comparable, periods=dated_money,
            cut=dt.date.fromisoformat(cut), deadline=dt.date.fromisoformat(deadline) if deadline else None,
            works=row["completed_works"] if row["works_materials_split"] else None,
            materials=row["completed_materials"] if row["works_materials_split"] else None)
        rows.append(row)
    rows.sort(key=lambda r: (_norm(r["contractor"]), _norm(r["customer"]), _norm(r["contract"]), r["id"]))
    note = ("Договоры из загруженных КС-6а и подписанных разделов сводной КС-2 показаны с источниками показателей. "
            "Общий реестр РСС не расширяет этот список; разные реквизиты не объединяются автоматически.")
    newest_id = (snapshot or {}).get("snapshot_id")
    used_ledgers = [*((snapshot or {}).get("ledgers") or []), *(x for x in primary if x.get("kind") == "ledger"
                                                                 and x.get("archive_snapshot_id") != newest_id)]
    carried = [{"snapshot_id": item["snapshot_id"], "taken_at": item["taken_at"],
                "contracts": sum(row["source_snapshot_id"] == item["snapshot_id"] for row in rows)}
               for item in composition["carried"]]
    for item in composition["carried"]:
        warnings.extend(f"Архив от {_ru_date(item['taken_at'])}: {text}" for text in item["warnings"])
    result = {"cut": cut, "source_date": archive_day, "rows": rows,
            "source_coverage": {"files": (snapshot or {}).get("files") or [],
                "cumulative_sheets": len(used_ledgers),
                "source_complete": bool(snapshot) and all(ledger.get("source_complete") is True
                                       for ledger in used_ledgers),
                "incomplete_rows": sum(ledger.get("incomplete_rows_count") or 0
                                       for ledger in used_ledgers)},
            "unresolved_sources": unresolved,
            "counts": {"contracts_from_cumulative": sum(row.get('source_kind') == 'cumulative' for row in rows), "cumulative_sheets": len(used_ledgers),
                       "contracts_from_newest_archive": sum(row['id'] in composition['newest_ids'] for row in rows),
                       "contracts_carried": sum(row["source_snapshot_id"] != newest_id for row in rows),
                       "unresolved_headers": len(unresolved)},
            "scope_note": note, "empty_reason": ("Загрузите архив накопительных: без него списка договоров нет." if not snapshot else
                                                   "В загруженных документах пока нет распознанных договоров." if not rows else ""),
            "snapshots": {"rss": rss_day, "cumulative": archive_day, "cumulative_id": newest_id,
                          "carried": carried},
            "warnings": _warnings(warnings + _warnings((snapshot or {}).get("warnings"))),
            "performance_basis": "Выполнение по загруженным накопительным; реестр РСС и оплата не подменяют выполнение КС.",
            "risk_summary": contract_risk.summary(rows),
            "risk_basis": ("Прогноз окончания — по денежному темпу накопительных за последние 90 дней; "
                           "это показатель выполнения, а не физическая готовность. Оплаты — «Реестр платежей» РСС "
                           "по точному номеру и имеющимся реквизитам полного реестра проекта; "
                           "отсутствующая дата договора не мешает однозначной привязке. "
                           "Распределение L/M/N показано отдельно и не является второй банковской оплатой.")}
    if composition.get('source_date_range'):
        result['source_date_range'] = composition['source_date_range']
        result['snapshots']['cumulative_admission'] = snapshot.get('taken_at')
    if any(item.get('document_form') == 'closing_summary' for item in summary_sources):
        result['counts']['contracts_from_documents'] = len(rows)
        result['counts']['contracts_from_closing_summary_only'] = sum(row['source_kind'] == 'closing_summary' for row in rows)
        result['source_coverage']['closing_summary_sections'] = len(summary_sources)
    result = pdf_intake.attach(project, cut, result)
    # PDF-only owners can compete with the ledger owners. Resolve against the
    # complete raw roster once, before history or operational ownership folding.
    paid_rows = None
    if result['rows']:
        paid_rows, payment_warnings = contract_risk.payments(
            monitor._latest(project, "estimate", ".xlsx", cut), dt.date.fromisoformat(cut))
        result['warnings'] = _warnings(result['warnings'] + payment_warnings)
    payment_context = (project, monitor._resolved_slug(project), cut)
    attributions = contract_risk.payment_attributions(result['rows'], paid_rows,
        project=payment_context[0], namespace=payment_context[1], cut=cut, reference_key=_reference_key)
    for row in result['rows']:
        row['advance'] = contract_risk.advance(row, paid_rows, reference_key=_reference_key,
            completed_basis=row.get('completed_basis') or 'unspecified',
            attributions=attributions, payment_context=payment_context)
    result['risk_summary'] = contract_risk.summary(result['rows'])
    unresolved_payments = [p for p in attributions['observations'] if p['payment_match']['state'] != 'assigned']
    result['payment_attribution'] = {'context': attributions['context'],
        'scope': 'Банковская оплата и распределение — разные уровни одной исходной строки; не складываются.',
        'unresolved_count': len(unresolved_payments),
        'unresolved': [{'amount': p.get('amount'), 'source': p.get('source'),
                        'match': contract_risk._payment_match_evidence(p['payment_match'])}
                       for p in unresolved_payments[:contract_risk._PAYMENT_PURPOSE_ENTRY_LIMIT]],
        'omitted_unresolved': max(0, len(unresolved_payments) - contract_risk._PAYMENT_PURPOSE_ENTRY_LIMIT)}
    if include_history:
        import developaid_monitor_contract_history as progress_history
        with ownership.raw_history():
            return progress_history.enrich(project, cut, result,
                build_register=lambda previous_cut: build(project, previous_cut, include_history=False,
                                                          _archive_cache=_archive_cache))
    return result


def raw_rows(register: dict) -> list[dict]:
    """All original source cards, never a canonical number/key rewrite."""
    import developaid_contract_ownership as ownership
    return ownership.raw_rows(register)


def raw_view(register: dict) -> dict:
    import developaid_contract_ownership as ownership
    return ownership.raw_view(register)


def find_raw_row(register: dict, contract_id: str) -> dict | None:
    import developaid_contract_ownership as ownership
    return ownership.find_raw_row(register, contract_id)


@stage_profile.stage('contracts_build')
@match_cache.scoped
def build(project: str, cut: str = "", *, include_history: bool = True,
          _archive_cache: dict | None = None) -> dict:
    """Raw archive observations first; only confirmed ownership can fold them."""
    import developaid_contract_ownership as ownership
    day = _cut(cut)
    if not str(project or '').strip():
        raise ContractProblem('Выберите проект.')
    import developaid_contract_execution_books as execution_books
    try:
        with ownership.read_scope(project, day) as context, execution_books.read_scope(project):
            result = _build_raw(project, day, include_history=include_history, _archive_cache=_archive_cache)
            return result if ownership.is_raw_history() else ownership.apply(result, context)
    except (ownership.OwnershipProblem, execution_books.BookProblem) as exc:
        raise ContractProblem(str(exc)) from None


def archive_summary(project: str, cut: str) -> dict:
    """How the register is composed on an archive date, for the upload result."""
    composition = _composition(project, _cut(cut))
    newest = (composition["snapshot"] or {}).get("snapshot_id")
    groups = _groups(composition["primary"], project)
    own = sum(identifier in composition['newest_ids'] for identifier, _ in groups)
    carried = sum(items[0].get('archive_snapshot_id') != newest for _, items in groups)
    return {"cut": _cut(cut), "snapshot_id": newest, "contracts_in_archive": own,
            "contracts_carried": carried}


def _date_evidence(snapshot: dict, ledger: dict) -> list[dict]:
    """Header date cells with the exact binding the page sends back to clarify."""
    if ledger.get('kind') == 'summary':
        return [dict(evidence) for evidence in ledger.get('contract_date_evidence') or []]
    import developaid_monitor_header_confirmations as confirmations
    return [dict(evidence, binding=confirmations.binding(snapshot, ledger, evidence))
            for evidence in ledger.get("contract_date_evidence") or []]


def _rss_match(identity: tuple | None, matched: list[dict], candidates: list[dict],
               rss_day: str | None) -> dict:
    """Why RSS did or did not complete this contract, attribute by attribute."""
    if rss_day is None:
        return {"status": "no_rss", "text": "РСС на дату среза не загружен.", "candidates": []}
    if matched:
        return {"status": "matched", "text": "Строка РСС совпала по подрядчику, номеру и дате договора.",
                "candidates": []}
    rows = [{"source": _source(entry.get("source")), "contractor": str(entry.get("contractor") or ""),
             "contract": str(entry.get("contract") or ""), "contract_date": _date(entry.get("contract_date")),
             "differences": _reference_differences(identity, entry) if identity else []}
            for entry in candidates[:3]]
    if not rows:
        return {"status": "not_found", "candidates": [],
                "text": "В РСС нет строки с тем же подрядчиком или номером договора."}
    return {"status": "differs", "candidates": rows,
            "text": "В РСС есть похожие строки, но не совпало: " + "; ".join(
                f"{row['contract'] or 'без номера'} — {', '.join(row['differences']) or 'подходит к нескольким договорам'}"
                for row in rows) + "."}


def confirm_header_date(project: str, cut: str, snapshot_id: str, **fields) -> dict:
    """The HTTP caller must authenticate before entering this operation."""
    import developaid_monitor_header_confirmations as confirmations
    # The register shows contracts of earlier archives too; a date is
    # clarified in the very archive whose header the page showed.
    snapshot = next((item for item in _archives(project, _cut(cut))
                     if item.get("snapshot_id") == snapshot_id), None)
    if not snapshot:
        raise ContractProblem("Выбранный архив накопительных не найден; уточнение даты не перенесено на другой снимок.")
    try:
        return confirmations.confirm(project, snapshot, **fields)
    except confirmations.ConfirmationProblem as exc:
        raise ContractProblem(str(exc)) from None


@after_source_write(project_position=0, project_keyword='project')
def set_term(project: str, contract_id: str, deadline: str, note: str = "", *, _locked_raw_row=None) -> dict:
    """Save one explicit contractual deadline, independently of GPR dates."""
    if not re.fullmatch(r"[0-9a-f]{64}", str(contract_id or "")):
        raise ContractProblem("Выберите договор из списка.")
    if not str(project or "").strip():
        raise ContractProblem("Выберите проект.")
    if not isinstance(deadline, str) or (deadline and (
            _date(deadline) != deadline or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", deadline))):
        raise ContractProblem("Срок договора нужен в виде ГГГГ-ММ-ДД.")
    if not isinstance(note, str) or len(note) > 500:
        raise ContractProblem("Пояснение к сроку должно быть не длиннее 500 символов.")
    if _locked_raw_row is None:
        if find_raw_row(build(project), contract_id) is None:
            raise ContractProblem("Договор не найден в текущих данных выбранного проекта.")
    else:
        import developaid_contract_identity_store as identity_store
        if (_locked_raw_row.get('id') != contract_id
                or str(_terms_path(project).with_suffix('.lock')) not in identity_store._HELD_NATIVE_LOCKS.get()):
            raise ContractProblem('Привязка срока к исходной карточке не подтверждена.')
    path = _terms_path(project)
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    import fcntl
    fd = os.open(path.with_suffix(".lock"), os.O_RDWR | os.O_CREAT, 0o600)
    with os.fdopen(fd, "a+b") as handle:
        import developaid_contract_identity_store as identity_store
        if str(path.with_suffix(".lock")) not in identity_store._HELD_NATIVE_LOCKS.get():
            fcntl.flock(handle, fcntl.LOCK_EX)
        data = _read_terms(project)
        if deadline:
            record = {"deadline": deadline, "note": note,
                      "updated_at": dt.datetime.now(dt.timezone.utc).isoformat()}
            data[contract_id] = record
        else:
            data.pop(contract_id, None)
            record = {"deadline": None, "note": ""}
        temp_fd, temporary = tempfile.mkstemp(prefix=".terms-", dir=path.parent)
        try:
            with os.fdopen(temp_fd, "w", encoding="utf-8") as output:
                json.dump(data, output, ensure_ascii=False, allow_nan=False)
                output.flush()
                os.fsync(output.fileno())
            os.replace(temporary, path)
        finally:
            Path(temporary).unlink(missing_ok=True)
    return {"contract_id": contract_id, **record}
