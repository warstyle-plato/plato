"""Finite XLSX display carriers; other API/business/source decisions stay outside."""
import ast
from copy import deepcopy
import hashlib
import io
import json
from pathlib import Path
import re

import openpyxl
from openpyxl.utils import get_column_letter
import pytest

import main
from auction_search import api
from scripts.normative_coverage import candidates

ROOT = Path(__file__).parents[1]
REVIEW = json.loads((ROOT / "docs/normative/auction-xlsx-fixed-layout-review-20261222.json").read_text())
BINDINGS = json.loads((ROOT / "reference_data/normative_sites.json").read_text())
PATH = "auction_search/api.py"


def _sha(value):
    return hashlib.sha256(value if isinstance(value, bytes) else value.encode()).hexdigest()


def _blob(raw):
    return hashlib.sha1(b"blob " + str(len(raw)).encode() + b"\0" + raw).hexdigest()


def _dump(node):
    return ast.dump(node, include_attributes=False)


def _fp(node):
    return _sha(_dump(node))


def _constants(node, line=None):
    values = [n for n in ast.walk(node) if isinstance(n, ast.Constant)
              and (type(n.value) in (int, float, bool) or isinstance(n.value, str))
              and (line is None or n.lineno == line)]
    return sorted(values, key=lambda n: (n.lineno, n.col_offset))


def _nodes(raw):
    tree = ast.parse(raw.decode())
    owners = [n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "_xlsx"]
    assert len(owners) == 1
    owner = owners[0]
    branch = next(n for n in owner.body if isinstance(n, ast.If) and ast.unparse(n.test) == "kind == 'krt'")
    fills = [n for n in owner.body if isinstance(n, ast.FunctionDef) and n.name == "fill_sheet"]
    assert len(fills) == 1
    fill = fills[0]
    def assign(target):
        found = [n for n in fill.body if isinstance(n, ast.Assign)
                 and any(ast.unparse(t) == target for t in n.targets)]
        assert len(found) == 1
        return found[0]
    width = next(n for n in fill.body if isinstance(n, ast.For) and isinstance(n.iter, ast.Call)
                 and isinstance(n.iter.func, ast.Name) and n.iter.func.id == "enumerate"
                 and n.iter.args and ast.unparse(n.iter.args[0]) == "sheet_columns")
    header = next(n for n in fill.body if isinstance(n, ast.For) and ast.unparse(n.iter) == "ws[1]")
    table = next(n for n in fill.body if isinstance(n, ast.If)
                 and any(isinstance(c, ast.Call) and isinstance(c.func, ast.Name) and c.func.id == "Table"
                         for c in ast.walk(n)))
    color = next(n for n in fill.body if isinstance(n, ast.Assign)
                 and any(isinstance(t, ast.Name) and t.id == "header_fill" for t in n.targets))
    consumers = {"width": width, "autofilter": assign("ws.auto_filter.ref"), "header-fill": color,
                 "header-row": header, "header-height": assign("ws.row_dimensions[1].height"),
                 "width-loop-start": width, "table-present-data": table,
                 "print-fit": assign("ws.page_setup.fitToWidth")}
    table_ref, style = table.body[0], table.body[1]
    contexts = {"freeze-panes": assign("ws.freeze_panes"), "table-range": table_ref, "table-style": style}
    return owner, branch, fill, consumers, contexts


def _semantic_checks(owner, fill, consumers):
    width, auto, table = (consumers[k] for k in ("width", "autofilter", "table-present-data"))
    assert ast.unparse(width.target) == "(index, (_, _, width))"
    assert ast.unparse(width.iter) == "enumerate(sheet_columns, start=1)"
    assert len(width.body) == 1 and isinstance(width.body[0], ast.Assign)
    assert ast.unparse(width.body[0].targets[0]) == "ws.column_dimensions[get_column_letter(index)].width"
    assert ast.unparse(width.body[0].value) == "width"
    calls = [n for n in ast.walk(owner) if isinstance(n, ast.Call)
             and isinstance(n.func, ast.Name) and n.func.id == "fill_sheet"]
    assert len(calls) == 2 and sorted(ast.unparse(n.args[1]) for n in calls) == ["columns", "obligation_columns"]
    primary = next(n for n in calls if ast.unparse(n.args[1]) == "columns")
    obligations = next(n for n in calls if ast.unparse(n.args[1]) == "obligation_columns")
    assert ast.unparse(primary.args[0]) == "wb.active"
    assert _dump(obligations.args[0]) == _dump(ast.parse('wb.create_sheet("Обязательства")', mode="eval").body)
    rows = [n for n in fill.body if isinstance(n, ast.For) and isinstance(n.target, ast.Name)
            and n.target.id == "source_row" and isinstance(n.iter, ast.Subscript)
            and ast.unparse(n.iter.value) == "rows"]
    assert len(rows) == 1
    assert any(isinstance(n, ast.Call) and ast.unparse(n.func) == "ws.append"
               and n.args and ast.unparse(n.args[0]) == "values" for n in ast.walk(rows[0]))
    assert fill.body.index(rows[0]) < fill.body.index(auto) < fill.body.index(table)
    expected = ast.parse('ws.auto_filter.ref = f"A1:{last_column}{max(1, ws.max_row)}"').body[0]
    assert _dump(auto) == _dump(expected)
    assert ast.unparse(table.test) == "ws.max_row >= 2" and not table.orelse
    assert len(table.body) == 3
    make, style, add = table.body
    assert isinstance(make, ast.Assign) and ast.unparse(make.targets[0]) == "table"
    assert isinstance(make.value, ast.Call) and ast.unparse(make.value.func) == "Table"
    assert not make.value.args and [k.arg for k in make.value.keywords] == ["displayName", "ref"]
    assert ast.unparse(make.value.keywords[0].value) == "table_name"
    assert _dump(make.value.keywords[1].value) == _dump(ast.parse('f"A1:{last_column}{ws.max_row}"', mode="eval").body)
    assert isinstance(style, ast.Assign) and ast.unparse(style.targets[0]) == "table.tableStyleInfo"
    assert isinstance(style.value, ast.Call) and ast.unparse(style.value.func) == "TableStyleInfo"
    assert not style.value.args and {k.arg for k in style.value.keywords} == {
        "name", "showFirstColumn", "showLastColumn", "showRowStripes", "showColumnStripes"}
    assert all(isinstance(k.value, ast.Constant) for k in style.value.keywords)
    assert isinstance(add, ast.Expr) and isinstance(add.value, ast.Call)
    assert ast.unparse(add.value) == "ws.add_table(table)"


def _joined_layout_refs(consumers, contexts):
    auto=consumers["autofilter"].value
    make=contexts["table-range"].value
    refs=[k.value for k in make.keywords if k.arg=="ref"]
    assert len(refs)==1
    return (("autofilter",auto),("table-range",refs[0]))


def _lexical_columns(raw, consumers, contexts):
    """Two exact layout fragments: source UTF8 columns, not parser guesses.

    Python3.11 gives a Constant its whole JoinedStr span. Python3.12 gives
    this first literal fragment its own span. Require either coherent schema;
    preserve every non-fragment column and all actual AST values/types.
    """
    lines=raw.splitlines()
    columns={}
    for role,joined in _joined_layout_refs(consumers,contexts):
        assert type(joined) is ast.JoinedStr and len(joined.values)==3
        literal=joined.values[0]
        assert type(literal) is ast.Constant and type(literal.value) is str and literal.value=="A1:"
        assert all(type(n) is ast.FormattedValue for n in joined.values[1:])
        assert joined.lineno==joined.end_lineno
        source=lines[joined.lineno-1][joined.col_offset:joined.end_col_offset]
        assert source.startswith(b'f"A1:{') and source.endswith(b'"')
        start=joined.col_offset+len(b'f"')
        end=start+len(literal.value.encode("utf-8"))
        assert lines[joined.lineno-1][start:end]==literal.value.encode("utf-8")
        fragment=(joined.lineno,start,joined.lineno,end)
        whole=(joined.lineno,joined.col_offset,joined.end_lineno,joined.end_col_offset)
        actual=(literal.lineno,literal.col_offset,literal.end_lineno,literal.end_col_offset)
        assert actual in (fragment,whole),(role,actual,fragment,whole)
        assert len(source)==joined.end_col_offset-joined.col_offset
        cursor=end
        for wrapper in joined.values[1:]:
            value=wrapper.value
            assert wrapper.conversion==-1 and wrapper.format_spec is None
            assert value.lineno==value.end_lineno==joined.lineno
            left,right=value.col_offset-1,value.end_col_offset+1
            assert left==cursor and lines[joined.lineno-1][left:left+1]==b"{"
            assert lines[joined.lineno-1][right-1:right]==b"}"
            expected=whole if actual==whole else (joined.lineno,left,joined.lineno,right)
            observed=(wrapper.lineno,wrapper.col_offset,wrapper.end_lineno,wrapper.end_col_offset)
            assert observed==expected,(role,observed,expected)
            cursor=right
        assert cursor==joined.end_col_offset-1
        columns[id(literal)]=start
    assert len(columns)==2
    return columns


def _literal_column(node, lexical):
    return lexical.get(id(node),node.col_offset)


def _facts(raw):
    owner, branch, fill, consumers, contexts = _nodes(raw)
    _semantic_checks(owner, fill, consumers)
    lexical = _lexical_columns(raw, consumers, contexts)
    byline = {line: key for key, line in candidates(PATH, raw)}
    rows = []
    for name, count in (("columns", 24), ("obligation_columns", 14)):
        node = next(n for n in branch.body if isinstance(n, ast.Assign)
                    and any(isinstance(t, ast.Name) and t.id == name for t in n.targets))
        assert isinstance(node.value, ast.List) and len(node.value.elts) == count
        for index, item in enumerate(node.value.elts, 1):
            assert isinstance(item, ast.Tuple) and len(item.elts) == 3
            assert all(isinstance(n, ast.Constant) for n in item.elts)
            key, label, value = [n.value for n in item.elts]
            assert type(key) is str and type(label) is str and type(value) in (int, float)
            role = "width:" + name + ":" + str(index) + ":" + key
            rows.append(dict(id=byline[item.lineno], owner="_xlsx", kind="xlsx-column-width", role=role,
                             value=value, literals_on_line=[[type(n.value).__name__, n.value, _literal_column(n, lexical)]
                                                          for n in _constants(item)],
                             fingerprint=_sha(json.dumps({"owner": "_xlsx", "role": role, "tuple": _dump(item),
                                                          "consumer": _fp(consumers["width"])},
                                                         ensure_ascii=False, sort_keys=True))))
    for name in ("autofilter", "header-fill", "header-row", "header-height", "width-loop-start", "table-present-data", "print-fit"):
        node = consumers[name]
        literal_root = node.iter if name in ("header-row", "width-loop-start") else node.test if name == "table-present-data" else node
        selected = [n for n in _constants(literal_root) if type(n.value) in (int, float)
                    or isinstance(n.value, str) and re.search(r"\d", n.value)]
        role = "layout:" + name
        rows.append(dict(id=byline[node.lineno], owner="_xlsx.fill_sheet", kind="xlsx-layout", role=role,
                         value=[n.value for n in selected],
                         literals_on_line=[[type(n.value).__name__, n.value, _literal_column(n, lexical)]
                                           for n in _constants(node, node.lineno)],
                         fingerprint=_sha(json.dumps({"role": role, "ast": _dump(node),
                                                      "literals": [(type(n.value).__name__, n.value) for n in selected]},
                                                     ensure_ascii=False, sort_keys=True))))
    return rows, consumers, contexts


def _validate(raw, review, bindings):
    assert _sha(raw) == review["source"]["sha256"] and _blob(raw) == review["source"]["git_blob"]
    actual, consumers, contexts = _facts(raw)
    assert len(actual) == len({r["id"] for r in actual}) == len(review["sites"]) == 45
    expected = {r["role"]: r for r in review["sites"]}
    for row in actual:
        record = expected[row["role"]]
        for key in ("id", "owner", "kind", "role", "value", "literals_on_line", "fingerprint"):
            assert row[key] == record[key], (row["role"], key)
        assert bindings.get(row["id"]) == "technical"
    assert sum(len(row["literals_on_line"]) for row in actual) == 124
    numeric = sum(type(value) in (int, float) for r in actual for kind, value, col in r["literals_on_line"])
    digit_strings = sum(isinstance(value, str) and bool(re.search(r"\d", value))
                        for r in actual for kind, value, col in r["literals_on_line"])
    assert (numeric, digit_strings) == (45, 2)  # 47 selected literals on 45 candidate lines
    assert len(review["financial_header_ids"]) == 7
    financial_fields = {"entry_capacity_rub_per_sqm", "entry_capacity_mln", "project_llcr_x",
                        "weakest_phase_llcr_x", "margin_pct", "surrounding_price_rub_sqm",
                        "surrounding_sales_units_per_month"}
    assert set(review["financial_header_ids"]) == {
        r["id"] for r in actual if r["kind"] == "xlsx-column-width" and r["role"].split(":")[-1] in financial_fields}
    for name, node in consumers.items():
        assert _fp(node) == review["semantic_consumers"][name]["ast_sha256"]
    owner = _nodes(raw)[0]
    calls = sorted((n for n in ast.walk(owner) if isinstance(n, ast.Call)
                    and isinstance(n.func, ast.Name) and n.func.id == "fill_sheet"), key=lambda n: n.lineno)
    assert [_fp(n) for n in calls] == [n["ast_sha256"] for n in review["semantic_consumers"]["width"]["callers"]]
    assert len(review["noncandidate_context"]) == 3
    byline = {line: key for key, line in candidates(PATH, raw)}
    lexical = _lexical_columns(raw, consumers, contexts)
    lines = raw.decode().splitlines()
    for context in review["noncandidate_context"]:
        node = contexts[context["ref"]]
        assert _fp(node) == context["fingerprint"] and context["scanner_candidate_id"] is None
        digit = [n for n in _constants(node) if isinstance(n.value, str) and re.search(r"\d", n.value)]
        assert len(digit) == 1 and digit[0].value == context["value"]
        assert type(digit[0].value).__name__ == context["literal"]["kind"]
        assert _literal_column(digit[0], lexical) == context["literal"]["column_utf8"]
        assert lines[digit[0].lineno-1].strip() == context["source_line"]
        assert digit[0].lineno not in byline
    seen = {key for key, _ in candidates(PATH, raw)}
    assert all(key in seen for key in bindings if key.startswith(PATH + ":"))


def _bookkeeping(raw, review):
    changed = deepcopy(review)
    changed["source"].update(sha256=_sha(raw), git_blob=_blob(raw))
    try:
        owner, branch, fill, consumers, contexts = _nodes(raw)
        for name, node in consumers.items():
            changed["semantic_consumers"][name]["ast_sha256"] = _fp(node)
        for record in changed["noncandidate_context"]:
            record["fingerprint"] = _fp(contexts[record["ref"]])
    except (AssertionError, StopIteration, KeyError, IndexError):
        pass
    return changed


def test_exact_45_display_carriers_and_all_on_line_literals():
    _validate((ROOT / PATH).read_bytes(), REVIEW, BINDINGS)


@pytest.mark.parametrize("before,after", [
    (b"ws.column_dimensions[get_column_letter(index)].width = width", b"ws.cell(row=1, column=index, value=width)"),
    (b"max(1, ws.max_row)", b"max(2, ws.max_row)"),
    (b"if ws.max_row >= 2:", b"if ws.max_row >= 3:"),
    (b"if ws.max_row >= 2:", b"if business_eligibility >= 2:"),
    (b"ws.add_table(table)", b"ws.delete_rows(2)"),
    (b"ws.add_table(table)", b"ws.cell(row=2, column=1, value=999)"),
    (b"if ws.max_row >= 2:", b"if ws.max_row >= 2:\n            NEW_BUSINESS_GATE = 0.21"),
])
def test_repurposed_consumers_rejected_after_source_and_consumer_hash_refresh(before, after):
    raw = (ROOT / PATH).read_bytes()
    assert raw.count(before) == 1
    changed = raw.replace(before, after, 1)
    # This rejects the semantic repurpose independently of source fingerprints
    # or the old line ID disappearing after the edit.
    with pytest.raises((AssertionError, StopIteration, KeyError, IndexError)):
        owner, branch, fill, consumers, contexts = _nodes(changed)
        _semantic_checks(owner, fill, consumers)
    with pytest.raises((AssertionError, StopIteration, KeyError, IndexError)):
        _validate(changed, _bookkeeping(changed, REVIEW), BINDINGS)


@pytest.mark.parametrize("kind", ["business", "row-cap", "formats", "date", "links", "access", "TTL"])
def test_unreviewed_values_never_inherit_display_admission(kind):
    raw = (ROOT / PATH).read_bytes()
    if kind == "row-cap":
        changed = raw.replace(b"rows[:2000]", b"rows[:2001]", 1)
    elif kind == "formats":
        changed = raw.replace(b"    formats = {", b'    formats = {\n        "new_business_rate": "0.21%",', 1)
    elif kind == "date":
        changed = raw.replace(b'"DD.MM.YYYY"', b'"YYYY-MM-DD"', 1)
    else:
        marker = ("    UNREVIEWED_" + kind.upper() + "_VALUE = 0.21\n").encode()
        while marker in raw:
            marker = marker.replace(b"_VALUE", b"_EXTRA_VALUE", 1)
        changed = raw.replace(b'    if kind == "krt":', marker + b'    if kind == "krt":', 1)
    assert changed != raw
    old_ids, new_ids = set(dict(candidates(PATH, raw))), set(dict(candidates(PATH, changed)))
    added = new_ids - old_ids
    assert added and not added & {r["id"] for r in REVIEW["sites"]}
    isolated = dict(BINDINGS)
    for key in old_ids ^ new_ids:
        isolated.pop(key, None)  # memory-only; legitimate future classifications are not frozen
    _validate(changed, _bookkeeping(changed, REVIEW), isolated)
    assert all(isolated.get(key) is None for key in added)


@pytest.mark.parametrize("before,after", [
    ('("name", "Проект КРТ", 48)', '("name", "Проект КРТ", 49)'),
    ('("name", "Проект КРТ", 48)', '("name", "Проект КРТ", {"default_price": 48})'),
    ('ws.freeze_panes = "A2"', 'ws.freeze_panes = "A5"'),
    ('name="TableStyleMedium2"', 'name="TableStyleMedium9"'),
])
def test_fixed_values_and_noncandidate_contexts_do_not_follow_hash_refresh(before, after):
    raw = (ROOT / PATH).read_bytes()
    changed = raw.replace(before.encode(), after.encode(), 1)
    assert changed != raw
    with pytest.raises((AssertionError, StopIteration, KeyError, IndexError)):
        _validate(changed, _bookkeeping(changed, REVIEW), BINDINGS)


def test_filter_cannot_move_ahead_of_source_cell_writes():
    raw = (ROOT / PATH).read_bytes()
    statement = b'        ws.auto_filter.ref = f"A1:{last_column}{max(1, ws.max_row)}"\n'
    changed = raw.replace(statement, b"", 1).replace(b"        for source_row in rows[:2000]:", statement + b"        for source_row in rows[:2000]:", 1)
    assert changed != raw
    with pytest.raises(AssertionError):
        owner, branch, fill, consumers, contexts = _nodes(changed)
        _semantic_checks(owner, fill, consumers)
    with pytest.raises((AssertionError, StopIteration, KeyError, IndexError)):
        _validate(changed, _bookkeeping(changed, REVIEW), BINDINGS)


def test_identical_line_id_cannot_transfer_to_an_unreviewed_owner():
    raw = (ROOT / PATH).read_bytes()
    other = ('def _unreviewed_business():\n    columns = [\n'
             '        ("name", "Проект КРТ", 48),\n    ]\n\n\n').encode()
    changed = raw.replace(b"def _xlsx(", other + b"def _xlsx(", 1)
    assert changed != raw
    with pytest.raises((AssertionError, StopIteration, KeyError, IndexError)):
        _validate(changed, _bookkeeping(changed, REVIEW), BINDINGS)


@pytest.mark.parametrize("mutation", ["missing", "wrong-class", "phantom"])
def test_binding_guard_detects_missing_reclassified_or_phantom_api_site(mutation):
    isolated = dict(BINDINGS)
    key = REVIEW["sites"][0]["id"]
    if mutation == "missing":
        isolated.pop(key)
    elif mutation == "wrong-class":
        isolated[key] = "user"
    else:
        isolated[PATH + ":not-a-source-line:1"] = "technical"
    with pytest.raises(AssertionError):
        _validate((ROOT / PATH).read_bytes(), REVIEW, isolated)


@pytest.mark.parametrize("same_api_file", [False, True])
def test_fully_virtual_valid_extra_classification_does_not_freeze_live_map(same_api_file):
    raw = (ROOT / PATH).read_bytes()
    virtual_css = b'_VIRTUAL_API_DISPLAY = "<style>.virtual_api_extra{padding:9px}</style>"\n'
    while virtual_css in raw:
        virtual_css = virtual_css.replace(b"_DISPLAY", b"_EXTRA_DISPLAY", 1)
    if same_api_file:
        changed = raw + b"\n" + virtual_css
        keys = set(dict(candidates(PATH, changed))) - set(dict(candidates(PATH, raw)))
        review = _bookkeeping(changed, REVIEW)
    else:
        changed, review = raw, REVIEW
        keys = set(dict(candidates("virtual_display_module.py", virtual_css)))
    assert len(keys) == 1
    # Remove only from a memory baseline, then classify the actual virtual
    # candidate. No real file/carrier is required to remain unchanged/unknown.
    isolated = {key:value for key,value in BINDINGS.items() if key not in keys}
    _validate(changed, review, isolated)
    isolated.update({key:"technical" for key in keys})
    _validate(changed, review, isolated)


@pytest.mark.parametrize("count", [0, 1, 2])
def test_actual_unchanged_api_workbook_has_layout_and_unchanged_business_values(count):
    assert main.core is not None
    rows = []
    for index in range(count):
        row = {"name": "=synthetic_" + str(index), "okrug": "synthetic", "district": "synthetic",
               "status": "fixture", "traffic_light": "synthetic", "krt_kind": "synthetic",
               "krt_city_needs": "synthetic quotation", "krt_operator": "synthetic",
               "url": "https://example.invalid/synthetic/" + str(index)}
        for site in REVIEW["sites"]:
            if site["kind"] == "xlsx-column-width" and site["field"] not in row:
                row[site["field"]] = 100.25 + index
        rows.append(row)
    original = deepcopy(rows)
    workbook_bytes = api._xlsx(rows, kind="krt")
    assert rows == original
    book = openpyxl.load_workbook(io.BytesIO(workbook_bytes), data_only=False)
    try:
        assert book.sheetnames == ["КРТ", "Обязательства"]
        for sheet_name, definition in (("КРТ", "columns"), ("Обязательства", "obligation_columns")):
            sheet = book[sheet_name]
            specs = sorted((s for s in REVIEW["sites"] if s.get("definition") == definition), key=lambda s: s["column_1based"])
            end = get_column_letter(len(specs))
            assert sheet.max_row == count + 1 and sheet.max_column == len(specs)
            assert sheet.freeze_panes == "A2" and sheet.auto_filter.ref == f"A1:{end}{count+1}"
            assert sheet.row_dimensions[1].height == 38
            assert sheet.page_setup.fitToWidth == 1 and sheet.sheet_properties.pageSetUpPr.fitToPage
            assert sheet.page_setup.orientation == "landscape"
            assert len(sheet.tables) == int(count > 0)
            if count:
                table = next(iter(sheet.tables.values()))
                assert table.ref == f"A1:{end}{count+1}" and table.tableStyleInfo.name == "TableStyleMedium2"
            for col, spec in enumerate(specs, 1):
                assert sheet.column_dimensions[get_column_letter(col)].width == spec["value"]
                assert sheet.cell(1, col).value == spec["literals_on_line"][1][1]
                header = sheet.cell(1, col)
                assert header.fill.fgColor.rgb[-6:] == "171717" and header.font.bold
                assert header.alignment.wrap_text
                for position, row in enumerate(rows, 2):
                    cell = sheet.cell(position, col)
                    expected = row[spec["field"]]
                    assert cell.value == expected
                    if spec["field"] == "name":
                        assert cell.data_type == "s"
                    if spec["field"] == "url":
                        assert cell.hyperlink is not None and cell.hyperlink.target == expected
    finally:
        book.close()


@pytest.mark.parametrize("scenario", ["normal", "zero", "none", "blank"])
def test_all_38_business_positions_are_preserved_for_two_synthetic_rows(scenario):
    # This is consumer regression coverage, not technical admission of values,
    # status semantics, links, financial formats or their source completeness.
    definitions = [(name, sorted((site for site in REVIEW["sites"]
                                  if site.get("definition") == definition),
                                 key=lambda site:site["column_1based"]))
                   for name,definition in (("КРТ","columns"),("Обязательства","obligation_columns"))]
    text_fields = {"name", "okrug", "district", "status", "traffic_light", "krt_kind",
                   "krt_city_needs", "krt_operator", "url"}
    fields = list(dict.fromkeys(site["field"] for name,specs in definitions for site in specs))
    rows, expected = [], []
    for number in range(2):
        row, wanted = {}, {}
        for position, field in enumerate(fields):
            if scenario != "normal":
                value = {"zero":0,"none":None,"blank":""}[scenario]
                answer = 0 if scenario == "zero" and field not in text_fields else None
            elif field == "status":
                value, answer = [("PUBLISHED","Опубликован"),
                                 ("APPLICATIONS_SUBMISSION","Приём заявок")][number]
            elif field == "url":
                value = answer = "https://example.invalid/synthetic-consumer/"+str(number)
            elif field in text_fields:
                value = answer = ("=" if field == "name" else "")+"synthetic_"+field+"_"+str(number)
            else:
                answer = 200.5 + position + number
                value = str(answer) if number else answer
            row[field], wanted[field] = value, answer
        row["synthetic_not_exported"] = "preserved-source-only-"+str(number)
        rows.append(row)
        expected.append(wanted)
    before = deepcopy(rows)
    book = openpyxl.load_workbook(io.BytesIO(api._xlsx(rows,kind="krt")),data_only=False)
    checked = 0
    try:
        assert book.sheetnames == [name for name,specs in definitions]
        for name,specs in definitions:
            sheet = book[name]
            assert (sheet.max_row,sheet.max_column) == (3,len(specs))
            assert sheet.auto_filter.ref == "A1:"+get_column_letter(len(specs))+"3"
            for column, spec in enumerate(specs,1):
                assert sheet.column_dimensions[get_column_letter(column)].width == spec["value"]
                field = spec["field"]
                for index,wanted in enumerate(expected,2):
                    cell = sheet.cell(index,column)
                    answer = wanted[field]
                    assert cell.value == answer,(scenario,name,index,field,cell.value,answer)
                    if answer is not None:
                        assert cell.data_type == ("s" if field in text_fields else "n")
                    if field == "url":
                        href = cell.hyperlink.target if cell.hyperlink is not None else None
                        assert href == (answer if scenario == "normal" else None)
                    checked += 1
        assert checked == 76
        assert rows == before
    finally:
        book.close()


def _set_layout_schema_for_test(joined, schema):
    whole=(joined.lineno,joined.col_offset,joined.end_lineno,joined.end_col_offset)
    start=joined.col_offset+len(b'f"')
    spans=[(joined.lineno,start,joined.lineno,start+len(joined.values[0].value.encode()))]
    spans += [(joined.lineno,n.value.col_offset-1,joined.lineno,n.value.end_col_offset+1) for n in joined.values[1:]]
    for value,fragment in zip(joined.values,spans):
        value.lineno,value.col_offset,value.end_lineno,value.end_col_offset=whole if schema=="whole-token" else fragment


@pytest.mark.parametrize("schema",["fragment","whole-token"])
def test_source_lexical_anchors_accept_exact_local312_and_observed311_locations(schema, monkeypatch):
    original=_nodes
    def parse(raw):
        result=original(raw)
        for role,joined in _joined_layout_refs(result[3],result[4]):
            _set_layout_schema_for_test(joined,schema)
        return result
    monkeypatch.setitem(globals(),"_nodes",parse)
    _validate((ROOT/PATH).read_bytes(),REVIEW,BINDINGS)


@pytest.mark.parametrize("mutation",["value","type","fragment-shape","offset","hybrid","line","wrapper-offset","wrapper-hybrid","expression-offset"])
def test_fragment_anchor_rejects_wrong_value_type_fragment_and_arbitrary_positions(mutation):
    raw=(ROOT/PATH).read_bytes();result=_nodes(raw)
    joined=result[3]["autofilter"].value
    _set_layout_schema_for_test(joined,"fragment")
    literal=joined.values[0]
    if mutation=="value": literal.value="B1:"
    elif mutation=="type": literal.value=1
    elif mutation=="fragment-shape": joined.values.append(ast.Constant(value=""))
    elif mutation=="offset": literal.col_offset+=1
    elif mutation=="hybrid": literal.col_offset=joined.col_offset
    elif mutation=="wrapper-offset": joined.values[1].col_offset+=1
    elif mutation=="wrapper-hybrid":
        joined.values[1].lineno,joined.values[1].col_offset=joined.lineno,joined.col_offset
        joined.values[1].end_lineno,joined.values[1].end_col_offset=joined.end_lineno,joined.end_col_offset
    elif mutation=="expression-offset": joined.values[1].value.col_offset+=1
    else: literal.end_lineno+=1
    with pytest.raises(AssertionError): _lexical_columns(raw,result[3],result[4])


def test_plain_literal_columns_are_still_exact_and_not_fstring_normalized(monkeypatch):
    original=_nodes
    def parse(raw):
        result=original(raw)
        columns=next(n for n in result[1].body if isinstance(n,ast.Assign) and isinstance(n.targets[0],ast.Name) and n.targets[0].id=="columns")
        columns.value.elts[0].elts[2].col_offset+=1
        return result
    monkeypatch.setitem(globals(),"_nodes",parse)
    with pytest.raises(AssertionError): _validate((ROOT/PATH).read_bytes(),REVIEW,BINDINGS)


@pytest.mark.parametrize("mutation",["duplicate","move-before-writes","wrong-owner"])
def test_actual_fstring_carrier_must_stay_unique_and_in_its_real_consumer(mutation):
    raw=(ROOT/PATH).read_bytes()
    line=b'        ws.auto_filter.ref = f"A1:{last_column}{max(1, ws.max_row)}"\n'
    assert raw.count(line)==1
    if mutation=="duplicate": changed=raw.replace(line,line+line,1)
    elif mutation=="move-before-writes":
        changed=raw.replace(line,b"",1).replace(b'        for source_row in rows[:2000]:',line+b'        for source_row in rows[:2000]:',1)
    else:
        changed=raw.replace(b'def _xlsx(',b'def _unreviewed_owner():\n'+line+b'\n\ndef _xlsx(',1)
    assert changed!=raw
    with pytest.raises((AssertionError,KeyError,StopIteration,IndexError)):
        _validate(changed,_bookkeeping(changed,REVIEW),BINDINGS)


def test_lexical_coordinate_check_never_mutates_the_parser_ast():
    raw=(ROOT/PATH).read_bytes();result=_nodes(raw)
    before=[ast.dump(n,include_attributes=True) for role,n in _joined_layout_refs(result[3],result[4])]
    _lexical_columns(raw,result[3],result[4])
    assert before==[ast.dump(n,include_attributes=True) for role,n in _joined_layout_refs(result[3],result[4])]
