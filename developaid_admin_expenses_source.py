"""Fixed, private source proof for AHR cached cells; no finance calculation/export.

Only cf_1_new leaf codes2.4 (excluding tax2.4.5) and the three cached money
cells are projected. No caller chooses files, sheets, ranges or formulas.
"""
from __future__ import annotations

import contextlib
import datetime as dt
import hashlib
import io
import json
import math
import os
import re
import stat
import zipfile

import developaid_cached_source_audit as audit

PURPOSE = "ahr_cached_cells_v1"
SAVED_PURPOSE = "ahr_raw_saved_snapshot_cells_v1"
MAX_SOURCE = 16 * 1024 * 1024
MAX_EXPANDED = 128 * 1024 * 1024
MAX_ROWS = 20000
MAX_COLUMNS = 1000
MAX_LEAVES = 400
MAX_OUTPUT = 256 * 1024
MAX_HEADER_ROWS = 80
MAX_HEADER_CELL_CHARS = 32768
MAX_HEADER_CHARS = 65536
MAX_HEADER_CELLS = MAX_HEADER_ROWS * MAX_COLUMNS
MAX_UNIT_TOKENS = 64
FIELDS = (("total", "итого"), ("fact", "факт"), ("plan", "план"))
_UNIT = re.compile(r"(?<![\w])(?:(?P<scale>тыс\.?|тысяч(?:ах|и|а)?|млн\.?|миллион(?:ах|ов|а|ы)?)"
                   r"\s{0,8})?(?:руб(?:лей|лях|ля|ль|ли|\.)?|р\.|₽)(?![\w])", re.I)
_NUMERIC_TEXT = re.compile(r"[+-]?(?:[0-9]+(?:[.,][0-9]*)?|[.,][0-9]+)(?:[eE][+-]?[0-9]+)?\Z")
_QUANTITY = (r"(?:[+-]?[0-9]{1,12}(?:[ \u00a0\u202f][0-9]{3}){0,6}"
             r"(?:[.,][0-9]{1,6})?(?:\s{0,8}/\s{0,8}[0-9]{1,8})?"
             r"|[¼½¾]|один|одно|одну|одного|одной)")
_QUANTITY_SCALE = r"(?:(?:тыс|млн)\.?\s{0,8})?"
_METRE = r"(?:(?:[кдс]?м|m|cm|km)(?:[²³23]|\s{0,4}\^\s{0,4}[23])?\.?|метр[а-я]{0,8})"
_AREA_VOLUME_PLACE = (r"(?:(?:кв\.?|куб\.?|квадратн[а-я]{0,8}|кубическ[а-я]{0,8})\s{0,8}" + _METRE +
    r"|(?:[кдс]?м|m|cm|km)(?:[²³23]|\s{0,4}\^\s{0,4}[23])\.?"
    r"|метр[а-я]{0,8}|площад(?:ь|и|ью|ей|ям|ями|ях)|га|гектар[а-я]{0,6}|сотк[а-я]{0,4}"
    r"|(?:машино[- ]?)?мест(?:о|а|у|ом|е|ам|ами|ах)?)")
_MEASURE = (r"(?:" + _AREA_VOLUME_PLACE + "|" + _METRE +
    r"|л|литр[а-я]{0,6}|тонн[а-я]{0,6}|т\.?|кг|грамм[а-я]{0,6}|г\.?|шт\.?|штук[а-я]{0,4}"
    r"|ед\.?|единиц[а-я]{0,6}|чел\.?|человек[а-я]{0,6}|номер[а-я]{0,6}|квартир[а-я]{0,6}"
    r"|час[а-я]{0,6}|ч\.?|сут(?:ки|ок)|день|дня|дней|дн\.?|смен[а-я]{0,4}"
    r"|мес\.?|месяц[а-я]{0,6}|год[а-я]{0,4}|лет)")
_SPECIFIC_WORD = (r"(?:килограмм[а-я]{0,6}|тонн[а-я]{0,6}|литр[а-я]{0,6}|штук[а-я]{0,6}"
    r"|человек[а-я]{0,6}|человеко[- ]?час[а-я]{0,6}|сут(?:ки|ок)|час(?:а|ов)?|день|дня|дней)")
_MEASURED_CONTEXT = re.compile(
    r"(?<![A-Za-zА-Яа-яЁё_])(?:" + _AREA_VOLUME_PLACE + "|" + _SPECIFIC_WORD + r")(?!\w)"
    r"|(?<!\w)" + _QUANTITY + r"\s{0,8}" + _QUANTITY_SCALE + _MEASURE + r"(?!\w)"
    r"|(?<!\w)(?:(?:на|за)(?=\s|[0-9])|в(?=\s|[0-9])(?!\s{1,8}т\.\s{0,8}ч\.))"
    r"\s{0,8}(?:" + _QUANTITY + r"\s{0,8})?" +
    _QUANTITY_SCALE + _MEASURE + r"(?!\w)", re.I)
_RELATIVE_CONTEXT = re.compile(r"(?<!\w)(?:на|за|per)(?=\s|[0-9+.,\-¼½¾])", re.I)
_RELATIVE_AFTER = re.compile(r"[.,;:]?\s{0,32}(?:[/\\]|(?:на|за|в|из|per)(?=\s|[0-9+.,\-¼½¾]))", re.I)
_DIVIDED_BEFORE = re.compile(r"[/\\]\s{0,32}\Z")
_VAT_AFTER = re.compile(r"[.,;:]?\s{0,32}в\s{1,8}(?:том\s{1,8}числе|т\.\s{0,8}ч\.)"
                        r"\s{0,8}ндс[.,;:)\s]{0,8}\Z", re.I)
_LONG_UNIT_GAP = re.compile(r"[.,;:]?\s{33}")


class SourceProblem(ValueError):
    def __init__(self, code):
        super().__init__(code)
        self.code = code


def _copy(project):
    try:
        import fcntl
    except ImportError:
        raise SourceProblem("environment_unsupported") from None
    import developaid_monitor as monitor

    reader = aliases_reader = None
    folder = lock = None
    try:
        # Use the native namespace/one-hop alias rules without _project_dir:
        # that convenience function creates missing project directories.
        base = monitor._SNAPSHOT_DIR.absolute()
        aliases_reader = audit.Reader(base, "aliases")
        aliases = aliases_reader.read(".aliases.json")
        mapping = {}
        if aliases is not None:
            value = audit._json(aliases[0])
            if not isinstance(value, dict) or not isinstance(value.get("aliases"), dict):
                raise SourceProblem("project_identity_invalid")
            mapping = value["aliases"]
        original = audit._namespace(monitor._slug(project))
        selected = audit._namespace(mapping.get(original, original))
        if selected in mapping and mapping[selected] != selected:
            raise SourceProblem("project_identity_invalid")
        reader = audit.Reader(base / selected, "finance")
        folder = reader._directory("baseline")
        if folder is None:
            raise SourceProblem("source_missing")
        # Pin the validated directory: a symlink must not redirect even the
        # sidecar lock outside this existing project's baseline.
        before = os.fstat(folder)
        lock = os.open(".schedule_versions.lock", os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW,
                       0o600, dir_fd=folder)
        found = os.fstat(lock)
        if not stat.S_ISREG(found.st_mode) or found.st_nlink != 1:
            raise SourceProblem("unsafe_lock")
        fcntl.flock(lock, fcntl.LOCK_EX)
        finance = reader.read("baseline/finance.xlsx", max_bytes=MAX_SOURCE)
        metadata = reader.read("baseline/finance_meta.json", max_bytes=65536)
        if finance is None:
            raise SourceProblem("source_missing")
        meta = audit._json(metadata[0]) if metadata else {}
        if not isinstance(meta, dict):
            raise SourceProblem("metadata_invalid")
        if "source_sha256" in meta and meta["source_sha256"] != finance[1]["sha256"]:
            raise SourceProblem("source_pair_mismatch")
        current = reader._directory("baseline")
        try:
            after = os.fstat(current) if current is not None else None
            if after is None or (before.st_dev, before.st_ino) != (after.st_dev, after.st_ino):
                raise SourceProblem("source_changed")
        finally:
            if current is not None:
                os.close(current)
        reader.check_identity()
        aliases_after = aliases_reader.read(".aliases.json")
        if (aliases[1] if aliases else None) != (aliases_after[1] if aliases_after else None):
            raise SourceProblem("source_changed")
        return finance[0], meta, {"sha256": finance[1]["sha256"], "bytes": finance[1]["bytes"],
            "metadata_sha256": metadata[1]["sha256"] if metadata else None,
            "aliases_sha256": aliases[1]["sha256"] if aliases else None,
            "namespace_sha256": hashlib.sha256(selected.encode()).hexdigest(),
            "metadata_bound_to_bytes": "source_sha256" in meta}
    except (audit.AuditError, OSError, ValueError) as exc:
        if isinstance(exc, SourceProblem):
            raise
        raise SourceProblem("source_unavailable") from None
    finally:
        if lock is not None:
            os.close(lock)
        if folder is not None:
            os.close(folder)
        if reader is not None:
            reader.close()
        if aliases_reader is not None:
            aliases_reader.close()


def _value_hash(value):
    text = value if isinstance(value, str) else str(value)
    digest = hashlib.sha256()
    for start in range(0, len(text), 4096):
        digest.update(text[start:start+4096].encode())
    return digest.hexdigest()


def _raw(cell):
    value = cell.value
    if value is None:
        return {"cached_value": None, "value_type": "missing"}
    if isinstance(value, bool):
        kind = "boolean"
    elif isinstance(value, (int, float)):
        try:
            finite = math.isfinite(value)
        except OverflowError:
            finite = False
        if finite:
            return {"cached_value": value, "value_type": "number"}
        kind = "invalid_nonfinite"
    elif isinstance(value, str):
        if len(value) > 128:
            kind = "text_too_long"
        else:
            compact = value.strip().replace(" ", "").replace("\xa0", "").replace("\u202f", "")
            if cell.data_type != "e" and _NUMERIC_TEXT.fullmatch(compact) \
                    and math.isfinite(float(compact.replace(",", "."))):
                return {"cached_value": value, "value_type": "numeric_text"}
            kind = "error" if cell.data_type == "e" else "text"
    elif isinstance(value, (dt.datetime, dt.date, dt.time)):
        kind = "date"
    else:
        kind = "unsupported"
    # Monetary columns are not an arbitrary-text export channel. Types and
    # hashes preserve the reason for unknown without exposing cached text.
    return {"cached_value": None, "value_type": kind, "value_sha256": _value_hash(value)}


class _HeaderEvidence:
    """Scan a bounded header, retaining only a fixed number of token records."""
    def __init__(self, column_count):
        self.column_count = column_count
        self.tokens, self.sample, self.kinds = [], [], set()
        self.found = self.nonempty = self.characters = self.cells = self.last_row = 0

    def add(self, row, cells):
        if row > MAX_HEADER_ROWS:
            raise SourceProblem("header_size_limit")
        self.last_row = row
        for cell in cells:
            self.cells += 1
            if self.cells > MAX_HEADER_CELLS:
                raise SourceProblem("header_size_limit")
            if cell.value is None:
                continue
            text = cell.value if isinstance(cell.value, str) else str(cell.value)
            self.characters += len(text)
            if len(text) > MAX_HEADER_CELL_CHARS or self.characters > MAX_HEADER_CHARS:
                raise SourceProblem("header_size_limit")
            self.nonempty += 1
            if len(self.sample) < 24:
                self.sample.append({"cell": cell.coordinate, "type": cell.data_type,
                                    "value_sha256": _value_hash(text)})
            if not isinstance(cell.value, str) or "://" in cell.value:
                continue
            measured = _MEASURED_CONTEXT.search(cell.value) is not None \
                or _RELATIVE_CONTEXT.search(cell.value) is not None
            for match in _UNIT.finditer(cell.value):
                # Quantities share one lexical grammar: grouped numbers,
                # decimals, fractions and optional thousand/million labels.
                # An unfamiliar "на/за/..." context is unknown, never a
                # fallback global scale because its denominator was unparsed.
                if measured or _DIVIDED_BEFORE.search(cell.value[max(0, match.start()-34):match.start()]) \
                        or _LONG_UNIT_GAP.match(cell.value, match.end()) \
                        or (_RELATIVE_AFTER.match(cell.value, match.end())
                            and not _VAT_AFTER.fullmatch(cell.value, match.end())):
                    continue
                scale = (match["scale"] or "").lower()
                unit = "тыс. руб." if scale.startswith("тыс") else "млн руб." if scale else "руб."
                self.found += 1
                self.kinds.add(unit)
                if len(self.tokens) < MAX_UNIT_TOKENS:
                    self.tokens.append({"cell": cell.coordinate, "raw_token": match[0], "recognized_unit": unit})

    def result(self):
        return {"state": "missing" if not self.kinds else "observed" if len(self.kinds) == 1 else "ambiguous",
                "recognized_unit": next(iter(self.kinds)) if len(self.kinds) == 1 else None,
                "tokens": self.tokens, "tokens_found": self.found,
                "omitted_tokens": self.found-len(self.tokens),
                "context": {"sheet": "cf_1_new", "first_row": 1, "last_row": self.last_row,
                    "column_count": self.column_count, "nonempty_cells": self.nonempty,
                    "cell_hash_sample": self.sample}}


def _unit_evidence(rows, column_count):
    collector = _HeaderEvidence(column_count)
    for row, cells in rows:
        collector.add(row, cells)
    return collector.result()


def _parent_tax_code(cells):
    if len(cells) < 3:
        return None
    code = str(cells[2].value or "").strip().rstrip(".")
    return code if code == "2.4" or code == "2.4.5" or code.startswith("2.4.5.") else None


def _parent_tax_row(row, cells, columns, code):
    from openpyxl.utils import get_column_letter

    return {"code": code, "row": row,
            "cells": {key: {"cell": f"{get_column_letter(column+1)}{row}", **_raw(cells[column])}
                      for key, column in columns.items()}}


def _cells(data, *, observe_units=False, include_parent_tax=False):
    from openpyxl import load_workbook
    from openpyxl.utils import get_column_letter

    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        if sum(item.file_size for item in archive.infolist()) > MAX_EXPANDED:
            raise SourceProblem("workbook_size_limit")
    with contextlib.closing(load_workbook(io.BytesIO(data), read_only=True, data_only=True,
                                         keep_links=False)) as book:
        if "cf_1_new" not in book.sheetnames:
            raise SourceProblem("sheet_missing")
        sheet = book["cf_1_new"]
        if sheet.max_row > MAX_ROWS or sheet.max_column > MAX_COLUMNS:
            raise SourceProblem("worksheet_size_limit")
        header, columns, header_cells = None, None, None
        preheader_parent_tax = []
        evidence = _HeaderEvidence(sheet.max_column)
        for index, cells in enumerate(sheet.iter_rows(max_row=min(sheet.max_row, MAX_HEADER_ROWS)), 1):
            evidence.add(index, cells)  # Bound strings before normalising header labels.
            if include_parent_tax:
                code = _parent_tax_code(cells)
                if code is not None:
                    preheader_parent_tax.append((index, cells, code))
            labels = [str(c.value or "").strip().lower().replace("ё", "е") for c in cells]
            if all(name in labels for _, name in FIELDS):
                if any(labels.count(name) != 1 for _, name in FIELDS):
                    raise SourceProblem("columns_ambiguous")
                header = index
                header_cells = cells
                columns = {key: labels.index(label) for key, label in FIELDS}
                break
        if columns is None:
            raise SourceProblem("columns_missing")
        units = evidence.result()
        parent_tax = [_parent_tax_row(row, cells, columns, code)
                      for row, cells, code in preheader_parent_tax]
        items, all_codes, observed_cells = [], [], {}
        for row, cells in enumerate(sheet.iter_rows(min_row=header+1, max_col=max(2, *columns.values())+1),
                                    header+1):
            code = str(cells[2].value or "").strip().rstrip(".")
            if include_parent_tax:
                auxiliary_code = _parent_tax_code(cells)
                if auxiliary_code is not None:
                    parent_tax.append(_parent_tax_row(row, cells, columns, auxiliary_code))
            if not re.fullmatch(r"2\.4(?:\.\d+)*", code):
                continue
            if len(code) > 96:
                raise SourceProblem("code_size_limit")
            all_codes.append(code)
            if code == "2.4.5" or code.startswith("2.4.5."):
                continue
            items.append({"code": code, "row": row, "raw_code": _raw(cells[2]),
                "cells": {key: {"cell": f"{get_column_letter(column+1)}{row}", **_raw(cells[column])}
                          for key, column in columns.items()}})
            if observe_units and columns == {'total': 8, 'fact': 9, 'plan': 10}:
                observed_cells[row] = cells
        if len({item["code"] for item in items}) != len(items):
            raise SourceProblem("codes_ambiguous")
        leaves = [item for item in items if not any(code.startswith(item["code"]+".") for code in all_codes)]
        if len(leaves) > MAX_LEAVES:
            raise SourceProblem("projection_size_limit")
        if not leaves:
            raise SourceProblem("rows_missing")
        if observe_units:
            from developaid_admin_expenses_unit_observability import observe
            units['_observability'] = observe(leaves, observed_cells, header_cells, columns, _UNIT)
    # A cached None stays distinguishable from an uncalculated formula; the
    # formula's text, references and external links are never returned.
    by_row = {item["row"]: item for item in leaves}
    with contextlib.closing(load_workbook(io.BytesIO(data), read_only=True, data_only=False,
                                         keep_links=False)) as book:
        for row, cells in enumerate(book["cf_1_new"].iter_rows(min_row=header+1, max_row=max(by_row),
                                      max_col=max(columns.values())+1), header+1):
            if row in by_row:
                for key, column in columns.items():
                    by_row[row]["cells"][key]["formula"] = cells[column].data_type == "f"
                for sample in units.get('_observability', {}).get('row_unit_samples', []):
                    if sample['row'] == row:
                        column = ord(sample['cell'][0]) - ord('A')
                        sample['formula'] = cells[column].data_type == 'f'
    result = (leaves, {key: f"{get_column_letter(column+1)}{header}" for key, column in columns.items()}, units)
    # Default projections retain their three-item contract and observability.
    # The cash reader alone requests cached auxiliary rows. Validation and
    # arithmetic remain in that consumer, after the original source checks.
    return (*result, parent_tax) if include_parent_tax else result


def capture(project, cut, *, runtime):
    """Project/cut choose one existing source; no source selectors are supported."""
    try:
        if not isinstance(project, str) or not isinstance(cut, str):
            raise ValueError()
        day = dt.date.fromisoformat(cut)
        if day.isoformat() != cut or not project.strip() or len(project) > 200:
            raise ValueError()
    except (ValueError, TypeError):
        raise SourceProblem("request_invalid") from None
    data, meta, source = _copy(project)
    try:
        version = dt.date.fromisoformat(meta.get("taken_at"))
    except (TypeError, ValueError):
        version = None
    source.update(sheet="cf_1_new", version_date=version.isoformat() if version else None)
    result = {"purpose": PURPOSE, "schema": 1, "captured_at": dt.datetime.now(dt.timezone.utc).isoformat(),
              "runtime": {key: str(runtime.get(key) or "")[:64] for key in ("version", "commit")},
              "cut": cut, "source": source, "rows": [], "header_cells": {},
              "unit_evidence": {"state": "not_read", "recognized_unit": None, "tokens": []},
              "values_are_raw_cached_cells": True, "financial_acceptance": False}
    result["nonnumeric_values_redacted"] = True
    if version is None:
        result["state"] = "source_date_unknown"
    elif version > day:
        result["state"] = "source_after_cut"
    else:
        try:
            result["rows"], result["header_cells"], result["unit_evidence"] = _cells(data)
        except SourceProblem:
            raise
        except Exception:
            raise SourceProblem("workbook_unreadable") from None
        import developaid_finance_units as finance_units
        result['unit_evidence'] = finance_units.resolve(result['unit_evidence'], meta, source['sha256'])
        result["state"] = "ok"
    _, again_meta, again_source = _copy(project)
    if any(source[key] != again_source[key] for key in ("sha256", "namespace_sha256", "aliases_sha256")) \
            or meta != again_meta:
        raise SourceProblem("source_changed")
    if len(json.dumps(result, ensure_ascii=False, allow_nan=False).encode()) > MAX_OUTPUT:
        raise SourceProblem("projection_size_limit")
    return result


def capture_saved_snapshot(project, *, runtime):
    """Inspect current saved cells explicitly, without a historical cut claim.

    A missing effective date is not repaired, inferred from mtime/upload time,
    or waived by the historical capture path. This separate diagnostic scope
    only exposes the same bounded leaf/header projection for primary review.
    """
    if not isinstance(project, str) or not project.strip() or len(project) > 200 \
            or any(char in project for char in ('/', '\\', '\0')):
        raise SourceProblem('request_invalid')
    data, meta, source = _copy(project.strip())
    try:
        version = dt.date.fromisoformat(meta.get('taken_at'))
    except (TypeError, ValueError):
        version = None
    source.update(sheet='cf_1_new', version_date=version.isoformat() if version else None,
        selection_basis='current_stored_bytes_not_a_historical_cut')
    try:
        rows, headers, units = _cells(data, observe_units=True)
    except SourceProblem:
        raise
    except Exception:
        raise SourceProblem('workbook_unreadable') from None
    observation = units.pop('_observability', None)
    import developaid_finance_units as finance_units
    units = finance_units.resolve(units, meta, source['sha256'])
    result = {'schema': 1, 'purpose': SAVED_PURPOSE, 'scope': 'raw_saved_snapshot',
        'state': 'raw_saved_snapshot_read', 'captured_at': dt.datetime.now(dt.timezone.utc).isoformat(),
        'runtime': {key: str(runtime.get(key) or '')[:64] for key in ('version', 'commit')},
        'source': source, 'source_date_state': 'unknown' if version is None else 'declared_in_metadata',
        'historical_cut': None, 'historical_eligibility_evaluated': False,
        'financial_acceptance': False, 'values_are_raw_cached_cells': True,
        'nonnumeric_values_redacted': True, 'source_files_written': False,
        'rows': rows, 'header_cells': headers, 'unit_evidence': units}
    _, again_meta, again_source = _copy(project.strip())
    identity = ('sha256', 'namespace_sha256', 'aliases_sha256', 'metadata_sha256')
    if meta != again_meta or any(source[key] != again_source[key] for key in identity):
        raise SourceProblem('source_changed')
    if len(json.dumps(result, ensure_ascii=False, allow_nan=False).encode()) > MAX_OUTPUT:
        raise SourceProblem('projection_size_limit')
    if observation is not None:
        from developaid_admin_expenses_unit_observability import MAX_DIAGNOSTIC_BYTES
        observation.update(source_sha256=source['sha256'], metadata_sha256=source['metadata_sha256'])
        candidate = {**result, 'unit_observability': observation}
        if (len(json.dumps(observation, ensure_ascii=False, allow_nan=False).encode()) <= MAX_DIAGNOSTIC_BYTES
                and len(json.dumps(candidate, ensure_ascii=False, allow_nan=False).encode()) <= MAX_OUTPUT):
            return candidate
        # Diagnostics must never make an otherwise valid raw projection fail.
        minimal = {'state': 'bounded_incomplete', 'raw_unit_state': 'unknown',
                   'raw_storage_unit': None, 'money_factor': None,
                   'gaps': ['unit_observability_output_omitted']}
        candidate = {**result, 'unit_observability': minimal}
        if (len(json.dumps(minimal, ensure_ascii=False, allow_nan=False).encode()) <= MAX_DIAGNOSTIC_BYTES
                and len(json.dumps(candidate, ensure_ascii=False, allow_nan=False).encode()) <= MAX_OUTPUT):
            return candidate
    return result
