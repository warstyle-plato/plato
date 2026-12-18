"""Frozen 7e02 Source oracle for generated differential checks only.

Original blobs: source a48771685400a7601501c345c9b123db4d91e485;
cash accedca6ab696dc46c3632be5af864787e3d5f9b. No original/user workbook.
"""
import contextlib
import hashlib
import io
import re
import types
import zipfile
import developaid_admin_expenses_source as current_source
from developaid_admin_expenses_source import (MAX_EXPANDED, MAX_ROWS, MAX_COLUMNS,
    MAX_HEADER_ROWS, MAX_LEAVES, FIELDS, _UNIT, _HeaderEvidence, _raw, SourceProblem)
from developaid_admin_expenses_cash import number, scalar, total, FACTOR

def _cells(data, *, observe_units=False):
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
        evidence = _HeaderEvidence(sheet.max_column)
        for index, cells in enumerate(sheet.iter_rows(max_row=min(sheet.max_row, MAX_HEADER_ROWS)), 1):
            evidence.add(index, cells)  # Bound strings before normalising header labels.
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
        items, all_codes, observed_cells = [], [], {}
        for row, cells in enumerate(sheet.iter_rows(min_row=header+1, max_col=max(2, *columns.values())+1),
                                    header+1):
            code = str(cells[2].value or "").strip().rstrip(".")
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
    return leaves, {key: f"{get_column_letter(column+1)}{header}" for key, column in columns.items()}, units

source = types.SimpleNamespace(_cells=_cells, _raw=_raw, SourceProblem=SourceProblem)

def fm_budget(data, meta=None):
    from openpyxl import load_workbook
    from openpyxl.utils.cell import coordinate_from_string,column_index_from_string
    leaves,headers,units=source._cells(data)
    import developaid_finance_units as finance_units
    resolved=finance_units.resolve(units,meta,hashlib.sha256(data).hexdigest())
    declaration=(meta if isinstance(meta,dict) else {}).get('money_unit')
    declared=(isinstance(declaration,dict) and declaration.get('basis')=='owner_declaration'
              and declaration.get('source_sha256')==hashlib.sha256(data).hexdigest()
              and isinstance(declaration.get('unit'),str) and declaration['unit'] in finance_units.UNITS)
    if declared and resolved.get('state')!='observed':raise source.SourceProblem('unit_ambiguous')
    factor=int(finance_units.UNITS[resolved['recognized_unit']]) if declared else FACTOR
    basis='owner_declaration' if declared else 'existing_native_finmodel_contract'
    sums={k:total(number(r['cells'][k]['cached_value']) for r in leaves) for k in ('total','fact','plan')}
    columns={k:column_index_from_string(coordinate_from_string(ref)[0])-1 for k,ref in headers.items()}
    parent=None;tax=[];all_tax_codes=[]
    with contextlib.closing(load_workbook(io.BytesIO(data),read_only=True,data_only=True,keep_links=False)) as book:
        sheet=book['cf_1_new']
        for index,cells in enumerate(sheet.iter_rows(max_col=max(2,*columns.values())+1),1):
            code=str(cells[2].value or '').strip().rstrip('.')
            if code!='2.4' and not(code=='2.4.5' or code.startswith('2.4.5.')):continue
            row={'code':code,'row':index,'cells':{k:f'{coordinate_from_string(headers[k])[0]}{index}' for k in columns},
                 **{k:scalar(number(source._raw(cells[c])['cached_value'])*factor) if number(source._raw(cells[c])['cached_value']) is not None else None for k,c in columns.items()}}
            if code=='2.4':
                if parent is not None:raise source.SourceProblem('codes_ambiguous')
                parent=row
            else:tax.append(row);all_tax_codes.append(code)
    tax_leaves=[r for r in tax if not any(c.startswith(r['code']+'.') for c in all_tax_codes)]
    tax_known=len(set(all_tax_codes))==len(all_tax_codes)
    taxes={k:(scalar(total(number(r[k]) for r in tax_leaves)) if tax_leaves else 0.0) if tax_known else None for k in sums}
    normalized={k:scalar(v*factor) if v is not None else None for k,v in sums.items()}
    all_children={k:scalar(number(normalized[k])+number(taxes[k])) if normalized[k] is not None and taxes[k] is not None else None for k in sums}
    differences={k:scalar(number(parent[k])-number(all_children[k])) if parent and parent[k] is not None and all_children[k] is not None else None for k in sums}
    return {'budget':normalized['total'],'fm_columns_context_only':normalized,'taxes_separate':taxes,
        'parent_2_4':parent,'all_child_leaf_sum_including_tax':all_children,'parent_minus_all_children':differences,
        'parent_minus_non_tax_leaves':{k:scalar(number(parent[k])-number(normalized[k])) if parent and parent[k] is not None and normalized[k] is not None else None for k in sums},
        'leaf_count':len(leaves),'cells':{k:[r['cells'][k]['cell'] for r in leaves] for k in sums},
        'factor_to_rubles':factor,'unit_basis':basis,'raw_unit_evidence':units,'unit_evidence':resolved,
        'budget_definition':'non-tax leaf2.4; parent is diagnostic only; financing excluded'}
