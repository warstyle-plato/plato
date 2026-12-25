"""Eleven finite ReportLab typography carriers, not report values or units."""
import ast
from copy import deepcopy
import hashlib
import io
import json
from pathlib import Path
import re

import pytest
import main
from pypdf import PdfReader
from scripts.normative_coverage import candidates

ROOT = Path(__file__).parents[1]
PATH = "engine/report_pdf.py"
REVIEW = json.loads((ROOT / "docs/normative/report-pdf-typography-review-20261222.json").read_text())
BINDINGS = json.loads((ROOT / "reference_data/normative_sites.json").read_text())


def _sha(value):
    return hashlib.sha256(value if isinstance(value, bytes) else value.encode()).hexdigest()


def _blob(raw):
    return hashlib.sha1(b"blob " + str(len(raw)).encode() + b"\0" + raw).hexdigest()


def _dump(node):
    return ast.dump(node, include_attributes=False)


def _contexts(raw):
    tree = ast.parse(raw.decode())
    owners, statements = {}, {}
    for name in ("_phase_comparison_pdf", "_build_developaid_pdf"):
        found = [n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == name]
        assert len(found) == 1
        owners[name] = found[0]
    for ref, record in REVIEW["statements"].items():
        found = [n for n in owners[record["owner"]].body if isinstance(n, ast.Assign)
                 and len(n.targets) == 1 and isinstance(n.targets[0], ast.Name)
                 and n.targets[0].id == record["target"]]
        assert len(found) == 1
        statements[ref] = found[0]
    build = owners["_build_developaid_pdf"]
    adapter, = [n for n in build.body if isinstance(n, ast.FunctionDef) and n.name == "P"]
    returns = [n.value for n in adapter.body if isinstance(n, ast.Return)]
    assert len(returns) == 1
    consumers = {"P-return": returns[0]}
    for label, func in (("phase-call", "_phase_comparison_pdf"),):
        found = [n for n in ast.walk(build) if isinstance(n, ast.Call)
                 and isinstance(n.func, ast.Name) and n.func.id == func]
        assert len(found) == 1
        consumers[label] = found[0]
    builds = [n for n in ast.walk(build) if isinstance(n, ast.Call)
              and isinstance(n.func, ast.Attribute) and isinstance(n.func.value, ast.Name)
              and n.func.value.id == "doc" and n.func.attr == "build"]
    assert len(builds) == 1
    consumers["doc-build"] = builds[0]
    return owners, statements, consumers


def _semantic(owners, statements, consumers, review):
    for name, owner in owners.items():
        for symbol, module in (("ParagraphStyle", "reportlab.lib.styles"),
                               ("Paragraph", "reportlab.platypus")):
            imports = [n for n in ast.walk(owner) if isinstance(n, ast.ImportFrom)
                       and any((a.asname or a.name) == symbol for a in n.names)]
            assert len(imports) == 1 and imports[0].module == module
            assert any(a.name == symbol and a.asname is None for a in imports[0].names)
            assert not any(isinstance(n, ast.Name) and isinstance(n.ctx, ast.Store)
                           and n.id == symbol for n in ast.walk(owner))
    for ref, statement in statements.items():
        expected = review["statements"][ref]
        call = statement.value
        assert isinstance(call, ast.Call) and isinstance(call.func, ast.Name) and call.func.id == "ParagraphStyle"
        assert len(call.args) == 1 and type(call.args[0]) is ast.Constant and type(call.args[0].value) is str
        assert not any(k.arg is None for k in call.keywords)
        assert {k.arg for k in call.keywords} <= {"parent", "fontName", "fontSize", "leading", "alignment", "textColor", "spaceBefore", "spaceAfter"}
        assert _dump(call) == expected["approved_constructor"]
    for key, node in consumers.items():
        assert _dump(node) == review["approved_consumers"][key]


def _service(owners, statements, consumers):
    return {"statements": {k:_sha(_dump(n)) for k,n in statements.items()},
            "consumers": {k:_sha(_dump(n)) for k,n in consumers.items()}}


def _canonical_consumer(node):
    # Approved py-ast-functiondef-empty-type-params-v1, instance-copy only.
    copied=deepcopy(node)
    for part in ast.walk(copied):
        if (type(part) is ast.FunctionDef and "type_params" in part._fields
                and type(getattr(part,"type_params",None)) is list and part.type_params==[]):
            part._fields=tuple(field for field in part._fields if field!="type_params")
    return ast.dump(copied,include_attributes=False)


PROVEN_PRESENTATION_CONSUMERS = {'_object_pdf_sections': '47849246f99eabd2f5187c55eb662475c29325e6553230f344f4c3d16ae3d7e4', '_entry_price_pdf': '6a7b1fb0be37b42835b4cb1fb85effa8dc5509245d8d298b109ca3d179f02845', '_site_massing_scheme_pdf': '9e89ea9a925df25e2c6e76941e34b94d12639afbf91c96a62839f0c5b47a6de7', '_object_pdf_blocks': '4c113dc7da7d19ba887ade18aba467f1f72ec91dd046818e8d5137c8bf84ab98', '_object_pdf_charts': '1777024df65cf70597a930ed3e3ec240d989ea677d755328c72bb32a522aa765', '_strategy_compare_pdf': '036ae3ed461d715c9f4692cfcdce1202a03fa3091b7011603480f8b2e1ac83f8', 'escrow_cover_block': 'cbd92e8210fa4d854250193be3e13eb0443311cd7e451274088ae9f16a5fec8e'}


def _typed_flow(tree, owners):
    """Follow whole style objects through the actual PDF helper bodies."""
    contracts = {"_object_pdf_sections":({5:"h2",6:"small",7:"normal"},3),
        "_entry_price_pdf":({4:"small"},2), "_site_massing_scheme_pdf":({2:"small"},1),
        "_object_pdf_blocks":({5:"small"},3), "_object_pdf_charts":({3:"small"},2),
        "_strategy_compare_pdf":({4:"small"},2), "escrow_cover_block":({3:"heading"},None)}
    functions = {}
    for name in set(owners)|set(contracts)|{"_pdf_count_column_width"}:
        found = [n for n in ast.walk(tree) if isinstance(n,ast.FunctionDef) and n.name == name]
        assert len(found) == 1
        functions[name] = found[0]
    def origin(scope, symbol, module):
        imports = [n for n in ast.walk(scope) if isinstance(n,ast.ImportFrom)
                   and any((a.asname or a.name)==symbol for a in n.names)]
        assert len(imports)==1 and imports[0].module==module
        assert any(a.name==symbol and a.asname is None for a in imports[0].names)
        assert not any(isinstance(n,ast.Name) and isinstance(n.ctx,ast.Store) and n.id==symbol
                       or isinstance(n,(ast.FunctionDef,ast.ClassDef)) and n is not scope and n.name==symbol
                       or isinstance(n,ast.arg) and n.arg==symbol for n in ast.walk(scope))
    for name,scope in functions.items():
        if name == "_pdf_count_column_width":
            origin(scope,"stringWidth","reportlab.pdfbase.pdfmetrics")
            parents={c:p for p in ast.walk(scope) for c in ast.iter_child_nodes(p)}
            for n in ast.walk(scope):
                if isinstance(n,ast.Name) and isinstance(n.ctx,ast.Load) and n.id=="size":
                    p=parents[n]
                    assert isinstance(p,ast.Call) and isinstance(p.func,ast.Name) and p.func.id=="stringWidth"
                    assert len(p.args)==3 and p.args[2] is n
            continue
        parents={c:p for p in ast.walk(scope) for c in ast.iter_child_nodes(p)}
        if name in contracts:
            assert _sha(_canonical_consumer(scope))==PROVEN_PRESENTATION_CONSUMERS[name]
            continue
        styles=set()
        declarations=[n for n in ast.walk(scope) if isinstance(n,ast.Assign) and len(n.targets)==1
                      and isinstance(n.targets[0],ast.Name) and isinstance(n.value,ast.Call)
                      and isinstance(n.value.func,ast.Name) and n.value.func.id=="ParagraphStyle"]
        styles|={n.targets[0].id for n in declarations}
        if name=="_phase_comparison_pdf": styles|={"lab_style","num_style"}
        if declarations or any(isinstance(n,ast.Call) and isinstance(n.func,ast.Name)
                               and n.func.id=="ParagraphStyle" for n in ast.walk(scope)):
            origin(scope,"ParagraphStyle","reportlab.lib.styles")
        def typed(expr, adapter=False):
            if isinstance(expr,ast.Name):
                return (expr.id in styles and expr.id!="heading") or (adapter=="P" and expr.id=="style")
            if isinstance(expr,ast.Subscript):
                return (name=="_build_developaid_pdf" and isinstance(expr.value,ast.Name)
                        and expr.value.id=="styles" and isinstance(expr.slice,ast.Constant)
                        and expr.slice.value in ("BodyText","Title","Heading2"))
            if isinstance(expr,ast.IfExp):
                safe=(ast.Name,ast.Constant,ast.Load,ast.Compare,ast.BoolOp,ast.And,ast.Or,
                      ast.Eq,ast.NotEq,ast.In,ast.NotIn,ast.Tuple,ast.List)
                return (all(isinstance(n,safe) and not(isinstance(n,ast.Name) and n.id in styles)
                            for n in ast.walk(expr.test)) and typed(expr.body,adapter) and typed(expr.orelse,adapter))
            if isinstance(expr,ast.BoolOp):
                return (isinstance(expr.op,ast.Or) and len(expr.values)==2
                        and ((isinstance(expr.values[0],ast.Name) and expr.values[0].id=="heading"
                              and (name=="escrow_cover_block" or adapter=="escrow_cover_block"))
                             or typed(expr.values[0],adapter)) and typed(expr.values[1],adapter))
            if isinstance(expr,ast.Call) and isinstance(expr.func,ast.Name) and expr.func.id=="ParagraphStyle":
                return (len(expr.args)==1 and isinstance(expr.args[0],ast.Constant)
                        and isinstance(expr.args[0].value,str) and not any(isinstance(n,ast.NamedExpr) for n in ast.walk(expr))
                        and all(k.arg is not None and (k.arg!="parent" or typed(k.value,adapter)) for k in expr.keywords))
            return False
        def nearest(node, kind):
            while node in parents:
                node=parents[node]
                if isinstance(node,kind): return node
        origin(scope,"Paragraph","reportlab.platypus")
        if name=="_build_developaid_pdf":
            assert not any(isinstance(n,ast.Name) and isinstance(n.ctx,ast.Store) and n.id=="P"
                           or isinstance(n,ast.ClassDef) and n.name=="P" for n in ast.walk(scope))
            assert len([n for n in ast.walk(scope) if isinstance(n,ast.FunctionDef) and n.name=="P"])==1
            origin(scope,"getSampleStyleSheet","reportlab.lib.styles")
            sheets=[n for n in ast.walk(scope) if isinstance(n,ast.Name) and isinstance(n.ctx,ast.Store) and n.id=="styles"]
            assert len(sheets)==1
            statement=parents[sheets[0]]
            assert isinstance(statement,ast.Assign) and isinstance(statement.value,ast.Call)
            assert isinstance(statement.value.func,ast.Name) and statement.value.func.id=="getSampleStyleSheet"
            assert not statement.value.args and not statement.value.keywords
        for declaration in declarations:
            assert typed(declaration.value)
        for n in ast.walk(scope):
            if isinstance(n,ast.Assign) and len(n.targets)==1 and isinstance(n.targets[0],ast.Name) and n.targets[0].id in styles:
                assert typed(n.value)
            if isinstance(n,ast.Call) and isinstance(n.func,ast.Name):
                if n.func.id in ("P","Paragraph"):
                    adapter=nearest(n,ast.FunctionDef).name
                    args=[k.value for k in n.keywords if k.arg=="style"]
                    value=n.args[1] if len(n.args)>1 else args[0] if args else None
                    assert value is None and n.func.id=="P" or value is not None and typed(value,adapter)
                if n.func.id in contracts:
                    slots,callback=contracts[n.func.id]
                    assert all((n.func.id=="escrow_cover_block" and i==3 and len(n.args)==3) or len(n.args)>i and typed(n.args[i]) for i in slots)
                    if callback is not None: assert isinstance(n.args[callback],ast.Name) and n.args[callback].id=="P"
            if not(isinstance(n,ast.Name) and isinstance(n.ctx,ast.Load) and n.id in styles): continue
            call=nearest(n,ast.Call)
            if call is not None:
                func=call.func.id if isinstance(call.func,ast.Name) else ""
                if func in ("P","Paragraph"):
                    assert len(call.args)>1 and n in ast.walk(call.args[1]) and typed(call.args[1],nearest(call,ast.FunctionDef).name)
                elif func=="ParagraphStyle":
                    assert any(k.arg=="parent" and n in ast.walk(k.value) and typed(k.value) for k in call.keywords)
                elif func in contracts:
                    assert any(len(call.args)>i and n in ast.walk(call.args[i]) and typed(call.args[i]) for i in contracts[func][0])
                elif func=="_pdf_count_column_width":
                    assert len(call.args)==5 and isinstance(call.args[2],ast.Attribute)
                    assert call.args[2].attr=="fontSize" and call.args[2].value is n
                else: raise AssertionError("Style escaped its presentation consumer")
            elif any(isinstance(p,ast.arguments) and n in p.defaults for p in ast.walk(scope)):
                assert n.id=="normal" and nearest(n,ast.FunctionDef).name=="P"
            else:
                assignment=nearest(n,ast.Assign)
                assert assignment is not None and isinstance(assignment.targets[0],ast.Name)
                assert assignment.targets[0].id in styles and typed(assignment.value)


def _scope_bindings(scope, symbol):
    """Bindings in this lexical scope; nested function/class bodies are separate."""
    found=[]
    class Bindings(ast.NodeVisitor):
        def visit_Name(self,n):
            if n.id==symbol and isinstance(n.ctx,(ast.Store,ast.Del)): found.append(("store",n))
        def visit_arg(self,n):
            if n.arg==symbol: found.append(("argument",n))
        def visit_Import(self,n):
            for a in n.names:
                if (a.asname or a.name.split(".")[0])==symbol: found.append(("import",n))
        def visit_ImportFrom(self,n):
            if any(a.name=="*" or (a.asname or a.name)==symbol for a in n.names): found.append(("import",n))
        def visit_FunctionDef(self,n):
            if n.name==symbol: found.append(("definition",n))
            for e in [*n.decorator_list,*n.args.defaults,*[d for d in n.args.kw_defaults if d is not None]]: self.visit(e)
        visit_AsyncFunctionDef=visit_FunctionDef
        def visit_ClassDef(self,n):
            if n.name==symbol: found.append(("class",n))
            for e in [*n.decorator_list,*n.bases,*[k.value for k in n.keywords]]: self.visit(e)
        def visit_Lambda(self,n):
            for e in [*n.args.defaults,*[d for d in n.args.kw_defaults if d is not None]]: self.visit(e)
        def visit_Global(self,n):
            if symbol in n.names: found.append(("global",n))
        def visit_Nonlocal(self,n):
            if symbol in n.names: found.append(("nonlocal",n))
        def visit_ExceptHandler(self,n):
            if n.name==symbol: found.append(("exception",n))
            self.generic_visit(n)
        def visit_MatchAs(self,n):
            if n.name==symbol: found.append(("match",n))
            self.generic_visit(n)
        visit_MatchStar=visit_MatchAs
    visitor=Bindings()
    if isinstance(scope,(ast.FunctionDef,ast.AsyncFunctionDef)): visitor.visit(scope.args)
    for node in scope.body: visitor.visit(node)
    return found


WIDTH_BODY_SEALS = {'_tep_widths': '58eaad886db024db8f3d465f6ed25f868d08d0fead70bf0378075291f20754ce', 'table': '1347dc97e44b204560fbdc1b8fe898ac9d6f34baadc7aa4c998db8f9af578848'}
WIDTH_CALL_SEALS = ['15802478e1e49c5ee110bd3cec4bfbb8b861e478eb30da31dfc65824d20ee976', '1dedeb9049dad3d0d8006a285ce87ad770ce3a3e29b22509800095e9ea6a09f3']


def _width_and_binding_contract(tree):
    build,=[n for n in tree.body if isinstance(n,ast.FunctionDef) and n.name=="_build_developaid_pdf"]
    block,=[n for n in tree.body if isinstance(n,ast.FunctionDef) and n.name=="_object_pdf_blocks"]
    global_helpers=(set(PROVEN_PRESENTATION_CONSUMERS)-{"escrow_cover_block"})|{"_pdf_count_column_width"}
    for symbol in global_helpers:
        definition,=[n for n in tree.body if isinstance(n,ast.FunctionDef) and n.name==symbol]
        bindings=_scope_bindings(tree,symbol)
        assert len(bindings)==1 and bindings[0]==("definition",definition)
        for caller in (build,block): assert not _scope_bindings(caller,symbol)
    nested={}
    for symbol in ("_tep_widths","table","escrow_cover_block"):
        definition,=[n for n in build.body if isinstance(n,ast.FunctionDef) and n.name==symbol]
        bindings=_scope_bindings(build,symbol)
        assert len(bindings)==1 and bindings[0]==("definition",definition)
        nested[symbol]=definition
    for symbol in WIDTH_BODY_SEALS:
        assert _sha(_canonical_consumer(nested[symbol]))==WIDTH_BODY_SEALS[symbol]
    actual=_scope_bindings(build,"Table")
    assert len(actual)==1 and actual[0][0]=="import"
    statement=actual[0][1]
    assert isinstance(statement,ast.ImportFrom) and statement.module=="reportlab.platypus"
    assert any(a.name=="Table" and a.asname is None for a in statement.names)
    assert not _scope_bindings(nested["table"],"Table")
    assert not _scope_bindings(nested["_tep_widths"],"_pdf_count_column_width")
    parents={c:p for p in ast.walk(build) for c in ast.iter_child_nodes(p)}
    uses=[n for n in ast.walk(build) if isinstance(n,ast.Name) and isinstance(n.ctx,ast.Load) and n.id=="_tep_widths"]
    assert len(uses)==2
    actual_calls=[]
    for use in uses:
        call=parents[use]
        assert isinstance(call,ast.Call) and call.func is use
        actual_calls.append(_sha(_dump(call)))
        receiving=parents[call]
        assert isinstance(receiving,ast.Call) and isinstance(receiving.func,ast.Name) and receiving.func.id=="table"
        assert len(receiving.args)==2 and receiving.args[1] is call and not receiving.keywords
        destination=parents[receiving]
        assert isinstance(destination,ast.Call) and isinstance(destination.func,ast.Attribute)
        assert isinstance(destination.func.value,ast.Name) and destination.func.value.id=="story" and destination.func.attr=="append"
        assert len(destination.args)==1 and destination.args[0] is receiving and not destination.keywords
    assert sorted(actual_calls)==WIDTH_CALL_SEALS
    return len(uses)


def _validate(raw, review, bindings):
    assert (_sha(raw), _blob(raw)) == (review["source"]["sha256"], review["source"]["git_blob"])
    owners, statements, consumers = _contexts(raw)
    _width_and_binding_contract(ast.parse(raw.decode()))
    _typed_flow(ast.parse(raw.decode()), owners)
    _semantic(owners, statements, consumers, review)
    assert _service(owners, statements, consumers) == review["context_fingerprints"]
    hits, lines = dict(candidates(PATH, raw)), raw.decode().splitlines()
    assert len(review["sites"]) == len({s["id"] for s in review["sites"]}) == 11
    assert len(statements) == 10
    for record in review["sites"]:
        assert bindings.get(record["id"]) == "technical"
        line = hits[record["id"]]
        statement = statements[record["statement_ref"]]
        assert statement.lineno <= line <= statement.end_lineno
        assert lines[line-1].strip() == record["text"]
        constants = [[type(n.value).__name__, n.value] for n in ast.walk(statement)
                     if isinstance(n, ast.Constant) and n.lineno == line]
        assert constants == record["all_on_line_constants"]
    assert all(key in hits for key in bindings if key.startswith(PATH+":"))


def _bookkeeping(raw):
    review = deepcopy(REVIEW)
    review["source"].update(sha256=_sha(raw), git_blob=_blob(raw))
    try:
        review["context_fingerprints"] = _service(*_contexts(raw))
    except (AssertionError, KeyError, ValueError):
        pass
    return review


def test_eleven_exact_typography_sites_and_ten_actual_paragraph_style_consumers():
    _validate((ROOT/PATH).read_bytes(), REVIEW, BINDINGS)


@pytest.mark.parametrize("before,after", [
    ('from reportlab.lib.styles import ParagraphStyle', 'from business_rules import ParagraphStyle'),
    ('return Paragraph(html.escape(text).replace("\\n", "<br/>"), style)', 'return business_cost(text, style)'),
    ('doc.build(story,onFirstPage=footer,onLaterPages=footer)', 'loan_model(story,onFirstPage=footer,onLaterPages=footer)'),
    ('fontSize=6.8', 'fontSize=6.8 * PROJECT_VAT_RATE'),
    ('fontSize=6.8', 'fontSize=6.9'),
    ('fontSize=6.8', 'fontSize=6.8, business_rate=0.21'),
])
def test_business_constructor_or_consumer_cannot_follow_all_bookkeeping_refresh(before, after):
    raw = (ROOT/PATH).read_bytes()
    changed = raw.replace(before.encode(), after.encode(), 1)
    assert changed != raw
    with pytest.raises((AssertionError, KeyError)):
        _validate(changed, _bookkeeping(changed), BINDINGS)


def test_business_use_of_an_unchanged_style_is_rejected_with_unchanged_eleven_ids():
    raw = (ROOT/PATH).read_bytes()
    changed = raw.replace(b'    def P(value: Any, style=normal):', b'    business_cost = normal.fontSize * 12345\n    def P(value: Any, style=normal):', 1)
    assert {s["id"] for s in REVIEW["sites"]} <= dict(candidates(PATH, changed)).keys()
    with pytest.raises(AssertionError):
        _validate(changed, _bookkeeping(changed), BINDINGS)


@pytest.mark.parametrize("before,after", [
    ('text = str(value if value not in (None, "") else "—")',
     'text = str(value if value not in (None, "") else "—")[:int(normal.fontSize)]'),
    ('    def P(value: Any, style=normal):',
     '    verified_source = normal.fontSize > 0\n    def P(value: Any, style=normal):'),
    ('    def fmt(row: dict[str, Any], value: Any) -> str:',
     '    def fmt(row: dict[str, Any], value: Any) -> str:\n        value = value / cell.fontSize'),
])
def test_unchanged_style_ids_cannot_become_truncation_source_flag_or_financial_divisor(before, after):
    raw = (ROOT/PATH).read_bytes()
    changed = raw.replace(before.encode(), after.encode(), 1)
    assert changed != raw
    assert {s["id"] for s in REVIEW["sites"]} <= dict(candidates(PATH, changed)).keys()
    with pytest.raises(AssertionError):
        _validate(changed, _bookkeeping(changed), BINDINGS)


def test_identical_style_line_moved_to_another_owner_does_not_transfer_admission():
    raw = (ROOT/PATH).read_bytes()
    line = next(s["text"] for s in REVIEW["sites"] if s["statement_ref"] == "_phase_comparison_pdf:num")
    changed = raw.replace(("    "+line+"\n").encode(), b"", 1)
    changed += ("\n\ndef synthetic_business_owner():\n    "+line+"\n").encode()
    assert next(s["id"] for s in REVIEW["sites"] if s["text"] == line) in dict(candidates(PATH, changed))
    with pytest.raises(AssertionError):
        _validate(changed, _bookkeeping(changed), BINDINGS)


@pytest.mark.parametrize("same_file", [False, True])
def test_fully_virtual_valid_growth_is_allowed_without_freezing_the_live_registry(same_file):
    raw = (ROOT/PATH).read_bytes()
    extra = b'VIRTUAL_DISPLAY = "<style>.pdf_virtual{margin-top:9px}</style>"\n'
    while extra in raw:
        extra = extra.replace(b"VIRTUAL_DISPLAY", b"VIRTUAL_EXTRA_DISPLAY", 1)
    changed = raw+b"\n"+extra if same_file else raw
    keys = (set(dict(candidates(PATH, changed))) - set(dict(candidates(PATH, raw))) if same_file else set(dict(candidates("virtual_pdf_display.py", extra))))
    assert len(keys) == 1
    isolated = {key:value for key,value in BINDINGS.items() if key not in keys}
    review = _bookkeeping(changed)
    _validate(changed, review, isolated)
    isolated.update({key:"technical" for key in keys})
    _validate(changed, review, isolated)


def test_new_business_default_stays_outside_the_manifest():
    raw = (ROOT/PATH).read_bytes()
    changed = raw.replace(b'    styles = getSampleStyleSheet()', b'    NEW_PROJECT_DEFAULT = 0.2137\n    styles = getSampleStyleSheet()', 1)
    added = set(dict(candidates(PATH, changed))) - set(dict(candidates(PATH, raw)))
    assert len(added) == 1 and not added & {s["id"] for s in REVIEW["sites"]}
    isolated = {key:value for key,value in BINDINGS.items() if key not in added}
    _validate(changed, _bookkeeping(changed), isolated)
    assert all(isolated.get(key) is None for key in added)


@pytest.mark.parametrize("mutation", ["missing", "wrong-class", "phantom"])
def test_missing_reclassified_or_phantom_pdf_binding_is_rejected(mutation):
    isolated = dict(BINDINGS)
    key = REVIEW["sites"][0]["id"]
    if mutation == "missing":
        isolated.pop(key)
    elif mutation == "wrong-class":
        isolated[key] = "user"
    else:
        isolated[PATH+":not-a-source-line:1"] = "technical"
    with pytest.raises((AssertionError, KeyError)):
        _validate((ROOT/PATH).read_bytes(), REVIEW, isolated)


def _normal(value):
    return " ".join(str(value).replace("\u00a0", " ").split())


def _actual_pdf_case(phased, monkeypatch):
    from reportlab.lib.styles import ParagraphStyle
    core = main.core
    inputs, tep = deepcopy(core.DEFAULT_INPUTS), deepcopy(core.TEP_DEFAULT)
    phasing = {"enabled": True, "phase_count": 2, "phase_gap_months": 12,
               "phases": [{"name":"Synthetic A","start_offset_months":0,"construction_months":24,"products":{}},
                          {"name":"Synthetic B","start_offset_months":12,"construction_months":24,"products":{}}]} if phased else None
    bundle = core._run_authoritative_model(inputs, tep, [], phasing)
    result = bundle["consolidated"]
    payload = {"result":result,"inputs":inputs,"tep":tep,"phasing":phasing,
               "project_name":"Synthetic PDF typography "+("phased" if phased else "single"),
               "source_label":"Synthetic method, no source verification"}
    before = deepcopy((inputs,tep,bundle,payload))
    captured = {}
    original = ParagraphStyle.__init__
    def observe(self, *args, **kwargs):
        original(self, *args, **kwargs)
        if self.name in REVIEW["resolved_styles"]:
            captured[self.name] = {key:getattr(self,key) for key in ("fontSize","leading","alignment","spaceBefore","spaceAfter")}
    monkeypatch.setattr(ParagraphStyle, "__init__", observe)
    payload_bytes = core._build_developaid_pdf(payload)
    assert (inputs,tep,bundle,payload) == before
    reader = PdfReader(io.BytesIO(payload_bytes))
    text = _normal(" ".join(page.extract_text() or "" for page in reader.pages))
    assert payload["project_name"] in text and payload["source_label"] in text
    assert "Источник ТЭП" in text and "м²" in text
    provision = core.parking_provision_view(result.get("parking") or {})
    assert _normal(provision["label"]) in text
    required = {"normal_ru","small_ru","h1_ru","h2_ru"}
    if phased:
        assert bundle["mode"] == "phased" and len(result["comparison"]) == 2
        required.update({"pc_cell","pc_num","pc_strong","pc_strong_num","pc_head","pc_muted"})
        table = core.phase_comparison_table(result)
        assert all(name in text for name in table["columns"])
        money = next(row for block in table["blocks"] for row in block["rows"] if row.get("kind") == "money" and row.get("total"))
        assert _normal(core._pdf_num(float(money["total"])/1_000_000_000,2)+" млрд ₽") in text
        assert _normal(money["label"]) in text
        assert "Удельные показатели" in text and "тыс. ₽" in text
    for name in required:
        assert name in captured
        assert captured[name] == REVIEW["resolved_styles"][name]
    total = result["tep"]["total"]
    assert _normal(core._pdf_num(float(total.get("gns") or 0)+float(total.get("under_gns") or 0),0)) in text
    proof = {"phased":phased,"pages":len(reader.pages),"bytes":len(payload_bytes),
             "styles":sorted(required),"model_payload_unchanged":True,"label_unit_numeric_method_text_retained":True}
    return payload_bytes, proof


@pytest.mark.parametrize("phased", [False, True])
def test_actual_main_core_pdf_retains_model_values_labels_units_and_method(phased, monkeypatch):
    payload, proof = _actual_pdf_case(phased, monkeypatch)
    assert payload.startswith(b"%PDF-") and proof["pages"] > 0

@pytest.mark.parametrize("before,after", [
    ('Paragraph(text(fmt(row, v)), num_style)', 'Paragraph(text(fmt(row, v)), num_style.fontSize)'),
    ('P(str(block["stamp"]), small)', 'P(str(block["stamp"])[:int(small.fontSize)], small)'),
    ('P("DevelopAid",h1)', 'P("DevelopAid",(source_verified := normal))'),
])
def test_unchanged_eleven_ids_reject_scalar_styles_callee_text_caps_and_flag_side_effects(before, after):
    raw=(ROOT/PATH).read_bytes()
    if before.startswith('P(str(block['):
        owner=next(n for n in ast.parse(raw.decode()).body if isinstance(n,ast.FunctionDef) and n.name=="_entry_price_pdf")
        rows=raw.splitlines(keepends=True)
        block=b''.join(rows[owner.lineno-1:owner.end_lineno])
        assert block.count(before.encode())==1
        changed=b''.join(rows[:owner.lineno-1])+block.replace(before.encode(),after.encode(),1)+b''.join(rows[owner.end_lineno:])
    else: changed=raw.replace(before.encode(),after.encode(),1)
    assert changed!=raw
    assert {s["id"] for s in REVIEW["sites"]} <= dict(candidates(PATH,changed)).keys()
    with pytest.raises(AssertionError): _validate(changed,_bookkeeping(changed),BINDINGS)


@pytest.mark.parametrize("record", REVIEW["sites"], ids=lambda r:r["id"])
def test_every_missing_pdf_style_binding_is_detected(record):
    mapping=dict(BINDINGS);mapping.pop(record["id"])
    with pytest.raises((AssertionError,KeyError)): _validate((ROOT/PATH).read_bytes(),REVIEW,mapping)


@pytest.mark.parametrize("kind",["assignment","function"])
def test_targeted_real_constructor_shadow_cannot_keep_its_origin(kind):
    raw=(ROOT/PATH).read_bytes()
    owner=_contexts(raw)[0]["_phase_comparison_pdf"]
    line=next(n.end_lineno for n in owner.body if isinstance(n,ast.ImportFrom) and n.module=="reportlab.lib.styles")
    rows=raw.splitlines(keepends=True)
    code=b'    ParagraphStyle = business_value\n' if kind=="assignment" else b'    def ParagraphStyle(*a, **k):\n        return business_value\n'
    changed=b''.join(rows[:line])+code+b''.join(rows[line:])
    assert {s["id"] for s in REVIEW["sites"]} <= dict(candidates(PATH,changed)).keys()
    with pytest.raises(AssertionError): _validate(changed,_bookkeeping(changed),BINDINGS)


def test_consumer_canonicalization_changes_only_empty_type_params_on_a_copy():
    node=ast.parse("def display():\n    return 7\n").body[0]
    before=ast.dump(node,include_attributes=False)
    base=_canonical_consumer(node)
    assert ast.dump(node,include_attributes=False)==before
    changed=deepcopy(node)
    changed._fields=tuple(k for k in changed._fields if k!="type_params")+("type_params",)
    changed.type_params=[ast.Name(id="T",ctx=ast.Load())]
    assert _canonical_consumer(changed)!=base
    changed.type_params=[]
    assert _canonical_consumer(changed)==base


@pytest.mark.parametrize("caller,symbol",[("module","_entry_price_pdf"),("_build_developaid_pdf","_entry_price_pdf"),("_object_pdf_blocks","_entry_price_pdf"),("_build_developaid_pdf","_pdf_count_column_width"),("_build_developaid_pdf","table"),("_build_developaid_pdf","Table")])
def test_actual_helper_binding_cannot_be_shadowed_after_bookkeeping(caller,symbol):
    raw=(ROOT/PATH).read_bytes()
    if caller=="module": changed=raw+("\n"+symbol+" = business_cost\n").encode()
    else:
        owner=next(n for n in ast.parse(raw.decode()).body if isinstance(n,ast.FunctionDef) and n.name==caller)
        lines=raw.splitlines(keepends=True);line=owner.body[0].lineno-1
        changed=b''.join(lines[:line])+("    "+symbol+" = business_cost\n").encode()+b''.join(lines[line:])
    assert {r["id"] for r in REVIEW["sites"]} <= dict(candidates(PATH,changed)).keys()
    with pytest.raises(AssertionError): _validate(changed,_bookkeeping(changed),BINDINGS)


@pytest.mark.parametrize("mutation",["width-business-sink","receiving-business-wrapper","extra-width-use"])
def test_width_result_only_reaches_the_actual_table_geometry(mutation):
    raw=(ROOT/PATH).read_bytes()
    if mutation=="width-business-sink":
        build=_contexts(raw)[0]["_build_developaid_pdf"]
        helper=next(n for n in build.body if isinstance(n,ast.FunctionDef) and n.name=="_tep_widths")
        line=helper.body[-1].lineno-1;rows=raw.splitlines(keepends=True)
        changed=b''.join(rows[:line])+b'        business_total = count_w * loan_ratio\n'+b''.join(rows[line:])
    elif mutation=="receiving-business-wrapper":
        before=b'_tep_widths(tep_rows,[32*mm,36*mm])'
        assert raw.count(before)==1
        changed=raw.replace(before,b'business_cost('+before+b')',1)
    else:
        changed=raw.replace(b'    if given > 0:',b'    business_total = _tep_widths(tep_rows,[32*mm,36*mm])\n    if given > 0:',1)
    assert changed!=raw and {r["id"] for r in REVIEW["sites"]} <= dict(candidates(PATH,changed)).keys()
    with pytest.raises(AssertionError): _validate(changed,_bookkeeping(changed),BINDINGS)


def test_current_real_width_transport_and_bindings_are_preserved():
    raw=(ROOT/PATH).read_bytes()
    assert _width_and_binding_contract(ast.parse(raw.decode()))==2
    _validate(raw,REVIEW,BINDINGS)


def test_unknown_business_default_growth_does_not_freeze_whole_build():
    raw=(ROOT/PATH).read_bytes()
    marker=b'    VIRTUAL_PROJECT_DEFAULT_V3 = 0.3179\n'
    while marker in raw: marker=marker.replace(b"_V3",b"_V3_EXTRA",1)
    changed=raw.replace(b'    styles = getSampleStyleSheet()',marker+b'    styles = getSampleStyleSheet()',1)
    added=set(dict(candidates(PATH,changed)))-set(dict(candidates(PATH,raw)))
    assert len(added)==1
    baseline={k:v for k,v in BINDINGS.items() if k not in added}
    _validate(changed,_bookkeeping(changed),baseline)
    assert all(k not in baseline for k in added)
