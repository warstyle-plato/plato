"""Six static print declaration carriers; no HTML/data-state/business exemption."""
import ast
from copy import deepcopy
import hashlib
from html.parser import HTMLParser
import json
from pathlib import Path
import re

import pytest
import main
import developaid_management_report as management
from scripts.normative_coverage import candidates

ROOT = Path(__file__).parents[1]
REVIEW = json.loads((ROOT / "docs/normative/management-print-css6-review-20261222.json").read_text())
BINDINGS = json.loads((ROOT / "reference_data/normative_sites.json").read_text())
PATH = "developaid_management_report.py"
VISUAL_PROPERTIES = {"columns", "column-gap", "margin-bottom", "gap", "margin-top", "padding",
                     "margin", "line-height", "text-transform", "letter-spacing", "table-layout",
                     "width", "max-width", "white-space", "overflow-wrap", "min-width"}


def _sha(value):
    return hashlib.sha256(value if isinstance(value, bytes) else value.encode()).hexdigest()


def _blob(raw):
    return hashlib.sha1(b"blob " + str(len(raw)).encode() + b"\0" + raw).hexdigest()


def _fp(node):
    return _sha(ast.dump(node, include_attributes=False))


def _style_info(raw):
    text = raw.decode()
    tree = ast.parse(text)
    owners = [n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "_tiles_html"]
    assert len(owners) == 1
    owner = owners[0]
    returns = [n for n in owner.body if isinstance(n, ast.Return)]
    assert len(returns) == 1
    first = returns[0].value
    while isinstance(first, ast.BinOp) and isinstance(first.op, ast.Add):
        first = first.left
    # Exact leftmost unconditional static prefix, never a nested Constant in
    # JoinedStr/conditional/source interpolation or another owner's string.
    assert type(first) is ast.Constant and type(first.value) is str
    assert first.value.startswith("<style>")
    assert first.value.count("<style>") == first.value.count("</style>") == 1
    start = first.value.index("<style>")
    end = first.value.index("</style>")
    style = first.value[start+len("<style>"):end]
    print_marker = "@media print{.gpr-explain{display:none}\n"
    assert style.count(print_marker) == 1 and style.endswith("\n}")
    # The new #1338 screen CSS is not part of this finite print review.
    print_start = first.value.index(print_marker)
    bounds = [first.lineno + first.value[:print_start].count("\n"),
              first.lineno + first.value[:end].count("\n")]
    renderer = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "render_html")
    calls = [n for n in ast.walk(renderer) if isinstance(n, ast.Call)
             and isinstance(n.func, ast.Name) and n.func.id == "_tiles_html"]
    assert len(calls) == 1 and not calls[0].keywords
    assert ast.unparse(calls[0]) == "_tiles_html(cover, tiles_footnote(report))"
    return dict(owner=owner, literal=first, style=style, bounds=bounds, consumer=calls[0])


def _visual_rules(line):
    # Deliberately finite grammar for these simple approved declarations,
    # not a general CSS parser or a classification of CSS-looking strings.
    matches = list(re.finditer(r"([^{}]+)\{([^{}]*)\}", line))
    assert matches and "".join(m.group(0) for m in matches) == line
    rules = []
    for match in matches:
        selector = match[1].strip()
        assert not any(token in selector for token in ("[", "]", ":has", ":not", "\\", "@"))
        assert re.fullmatch(r"[A-Za-z0-9._>:(),\s-]+", selector)
        if ":" in selector:
            assert re.sub(r":is\(th,td\)", "", selector).count(":") == 0
        declarations = []
        for part in filter(None, match[2].split(";")):
            name, value = part.split(":", 1)
            name, value = name.strip(), value.strip()
            assert name in VISUAL_PROPERTIES and not name.startswith("--")
            tokens = []
            for token in value.split():
                number = re.fullmatch(r"(\d+(?:\.\d+)?)(px|%)?", token)
                if number:
                    unit = number[2] or ""
                    tokens.append(["number" if not unit else "percentage" if unit == "%" else "dimension", number[1], unit])
                else:
                    assert name in {"text-transform", "table-layout", "white-space", "overflow-wrap"}
                    assert token in {"none", "fixed", "normal", "anywhere"}
                    tokens.append(["ident", token, ""])
            assert tokens
            declarations.append([name, tokens])
        assert len({name for name, tokens in declarations}) == len(declarations)
        rules.append([selector, declarations])
    return rules


def _validate(raw, review, bindings):
    assert _sha(raw) == review["source"]["sha256"] and _blob(raw) == review["source"]["git_blob"]
    info = _style_info(raw)
    assert _sha(info["literal"].value) == review["context"]["literal_sha256"]
    assert _sha(info["style"]) == review["context"]["style_sha256"]
    assert _fp(info["consumer"]) == review["consumer"]["ast_sha256"]
    hits = dict(candidates(PATH, raw))
    lines = raw.decode().splitlines()
    assert len(review["sites"]) == len({row["id"] for row in review["sites"]}) == 6
    numeric, declarations = 0, 0
    for record in review["sites"]:
        assert bindings.get(record["id"]) == "technical"
        line = hits[record["id"]]
        assert info["bounds"][0] < line < info["bounds"][1]
        assert info["owner"].lineno <= line <= info["owner"].end_lineno
        text = lines[line-1].strip()
        assert text == record["text"] and _sha(text) == record["line_sha256"]
        rules = _visual_rules(text)
        assert rules == record["rules"]
        assert _sha(json.dumps({"owner": "_tiles_html", "rules": rules}, ensure_ascii=False, sort_keys=True)) == record["fingerprint"]
        for selector, props in rules:
            declarations += len(props)
            numeric += sum(kind != "ident" for name, values in props for kind, value, unit in values)
    assert (declarations, numeric) == (18, 15)
    assert all(key in hits for key in bindings if key.startswith(PATH + ":"))
    # Excluded existing rules may receive legitimate separate future review;
    # their live classification is intentionally not pinned to unknown here.


def _replace_owner_once(raw, old, new):
    owner = _style_info(raw)["owner"]
    lines = raw.splitlines(keepends=True)
    prefix = b"".join(lines[:owner.lineno-1])
    block = b"".join(lines[owner.lineno-1:owner.end_lineno])
    suffix = b"".join(lines[owner.end_lineno:])
    assert block.count(old) == 1
    return prefix + block.replace(old, new, 1) + suffix


def _bookkeeping(raw, review):
    changed = deepcopy(review)
    changed["source"].update(sha256=_sha(raw), git_blob=_blob(raw))
    try:
        info = _style_info(raw)
        changed["context"].update(literal_sha256=_sha(info["literal"].value), style_sha256=_sha(info["style"]))
        changed["consumer"]["ast_sha256"] = _fp(info["consumer"])
    except (AssertionError, StopIteration, KeyError):
        pass
    return changed


def test_six_exact_static_print_carriers_properties_units_and_consumer():
    _validate((ROOT / PATH).read_bytes(), REVIEW, BINDINGS)


@pytest.mark.parametrize("bad", [
    '.tile .v{content:"profit 123.45 ₽";line-height:1.1}.tile .n{line-height:1.2}',
    '.tile .v{margin:0;line-height:var(--business_price)}.tile .n{line-height:1.2}',
    '.tile .v{margin:0;line-height:1.1;--purchase-price:12345}.tile .n{line-height:1.2}',
    ".tile[data-group='credit_due']:not(.missing){grid-column:span 3}",
])
def test_business_content_interpolation_and_conditional_carrier_cannot_follow_hash_refresh(bad):
    raw = (ROOT / PATH).read_bytes()
    old = REVIEW["sites"][2]["text"]
    changed = _replace_owner_once(raw, old.encode(), bad.encode())
    assert changed != raw
    with pytest.raises((AssertionError, ValueError)):
        _visual_rules(bad)
    with pytest.raises((AssertionError, StopIteration, KeyError)):
        _validate(changed, _bookkeeping(changed, REVIEW), BINDINGS)


@pytest.mark.parametrize("where", ["another-owner", "after-style"])
def test_identical_line_outside_the_actual_owner_style_interval_is_rejected(where):
    raw = (ROOT / PATH).read_bytes()
    line = REVIEW["sites"][0]["text"].encode()
    changed = _replace_owner_once(raw, line+b"\n", b"")
    if where == "another-owner":
        changed += b'\n\ndef _unreviewed_business():\n    return """<style>@media print{\n'+line+b'\n}</style>"""\n'
    else:
        changed = _replace_owner_once(changed, b'}</style>"""', b'}</style>\n'+line+b'\n"""')
    assert REVIEW["sites"][0]["id"] in dict(candidates(PATH, changed))
    with pytest.raises((AssertionError, StopIteration, KeyError)):
        _validate(changed, _bookkeeping(changed, REVIEW), BINDINGS)


def test_style_f_string_is_rejected_even_when_its_css_constants_look_the_same():
    raw = (ROOT / PATH).read_bytes()
    start = raw.index(b'"""<style>', raw.index(b'def _tiles_html('))
    end = raw.index(b'</style>"""', start) + len(b'</style>"""')
    literal = raw[start+3:end-3].replace(b"{", b"{{").replace(b"}", b"}}")
    changed = raw[:start] + b'f"""' + literal + b'"""' + raw[end:]
    ast.parse(changed.decode())
    with pytest.raises(AssertionError):
        _style_info(changed)
    with pytest.raises((AssertionError, StopIteration, KeyError)):
        _validate(changed, _bookkeeping(changed, REVIEW), BINDINGS)


def test_new_business_css_declaration_remains_outside_the_finite_manifest():
    raw = (ROOT / PATH).read_bytes()
    extra = b'.unreviewed_business{--purchase-price:12345}\n'
    while extra in raw:
        extra = extra.replace(b"business", b"extra_business", 1)
    changed = _replace_owner_once(raw, b'@media print{.gpr-explain{display:none}\n', b'@media print{.gpr-explain{display:none}\n'+extra)
    old, new = set(dict(candidates(PATH, raw))), set(dict(candidates(PATH, changed)))
    added = new-old
    assert added and not added & {row["id"] for row in REVIEW["sites"]}
    isolated = {k:v for k,v in BINDINGS.items() if k not in old ^ new}
    _validate(changed, _bookkeeping(changed, REVIEW), isolated)
    assert all(isolated.get(key) is None for key in added)


@pytest.mark.parametrize("same_file", [False, True])
def test_fully_virtual_valid_extra_classification_does_not_freeze_live_registry(same_file):
    raw = (ROOT / PATH).read_bytes()
    extra = '.virtual_print_extra{margin-top:9px}'
    _visual_rules(extra)
    if same_file:
        while extra.encode() in raw:
            extra = extra.replace("extra", "extra_more", 1)
        changed = _replace_owner_once(raw, b'@media print{.gpr-explain{display:none}\n', b'@media print{.gpr-explain{display:none}\n'+extra.encode()+b'\n')
        keys = set(dict(candidates(PATH, changed))) - set(dict(candidates(PATH, raw)))
        review = _bookkeeping(changed, REVIEW)
    else:
        changed, review = raw, REVIEW
        virtual = ('STYLE = """<style>'+extra+'</style>"""\n').encode()
        keys = set(dict(candidates('virtual_print_module.py', virtual)))
    assert keys
    isolated = {k:v for k,v in BINDINGS.items() if k not in keys}
    _validate(changed, review, isolated)
    isolated.update({k:'technical' for k in keys})
    _validate(changed, review, isolated)


@pytest.mark.parametrize("mutation", ["missing", "wrong-class", "phantom"])
def test_missing_reclassified_or_phantom_management_site_is_detected(mutation):
    isolated = dict(BINDINGS)
    key = REVIEW["sites"][0]["id"]
    if mutation == "missing":
        isolated.pop(key)
    elif mutation == "wrong-class":
        isolated[key] = "user"
    else:
        isolated[PATH+':not-a-source-line:1'] = 'technical'
    with pytest.raises((AssertionError, KeyError)):
        _validate((ROOT / PATH).read_bytes(), REVIEW, isolated)


def _items():
    return [dict(label='Synthetic label <L>&', value='Value 12.5 <V>&', note='Synthetic note <N>&',
                 hint='Synthetic hint <H>&"quote"', tone='ok', group='synthetic-a'),
            dict(label='Second label', value='<script>synthetic</script>', note='Second note',
                 hint='Second hint', tone='missing', group='synthetic-b')]


class _Text(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.data, self.hints = [], []
    def handle_data(self, data):
        self.data.append(data)
    def handle_starttag(self, tag, attrs):
        values = dict(attrs)
        if tag == 'span' and values.get('role') == 'note':
            self.hints.append((values.get('title'), values.get('aria-label')))


def test_actual_unchanged_renderer_preserves_all_synthetic_text_values_hints_and_footnote():
    assert main.core is not None
    items = _items()
    before = deepcopy(items)
    footnote = 'Synthetic footnote <F>&123'
    rendered = management._tiles_html(items, footnote)
    parsed = _Text()
    parsed.feed(rendered)
    text = ''.join(parsed.data)
    assert items == before and '<script>' not in rendered
    for item in items:
        for key in ('label', 'value', 'note'):
            assert item[key] in text
    assert parsed.hints == [(item['hint'], item['hint']) for item in items]
    assert footnote in text
