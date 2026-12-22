"""Текст потребности не превращает оценку, unknown или missing в норматив/ноль."""
import ast
from copy import deepcopy
import hashlib
import json
from pathlib import Path
import re
import sys

import pytest
import page_blocks
from scripts import normative_coverage as coverage
from scripts import social_inputs

ROOT = Path(__file__).parents[1]
CARD_PATH = ROOT / "docs/normative/parking-input-qualifier-carrier-transition-20261222.json"
CARD_SHA = "ca21a18bb6ccb8591652feaf83b140b2add5c8a56c25b34effd43ccbcfcd367f"
CARD = json.loads(CARD_PATH.read_text())
METHODS = [True, False, None, 0, 1, "false", "undefined", "absent"]


@pytest.fixture(scope="module")
def notes():
    # Display-consumer unit controls. The canonical browser file separately
    # checks real normal getters, input writers and rendered visible hints.
    cases = []
    for method in METHODS:
        for spaces in (20, 0, None):
            for manual in (False, True):
                cases.append(dict(method=method, spaces=spaces, manual=manual))
    extra = [dict(method=False, spaces=value, manual=False)
             for value in (False, "0", -1, float("nan"), float("inf"))]
    cases += extra
    setup = """
let inputs={underground_manual_spaces:700}, requirement=null, hand=false;
const PROJECT_PARKING_KEY='underground';
function parkingRequirement(){return requirement;}
function parkingByHand(){return hand;}
function withoutHousing(){return false;}
function undergroundAreaPerSpace(){return 35;}
function num(value){return String(value);}
"""
    script = "const cases=" + json.dumps(cases) + ";const output=[];"
    script += """
for(const c of cases){
 hand=c.manual;requirement={spaces:c.spaces,gns:c.spaces===0?0:700};
 if(c.method!=='absent')requirement.estimate=c.method==='undefined'?undefined:c.method;
 const before=JSON.stringify(inputs),p=JSON.stringify(requirement),count=requirement.spaces;
 const result=undergroundFieldNote();
 if(before!==JSON.stringify(inputs)||p!==JSON.stringify(requirement)||!Object.is(count,requirement.spaces))throw Error('display mutated inputs');
 output.push(result);
}
console.log(JSON.stringify(output));
"""
    return cases, page_blocks.run_json(setup, script)


@pytest.mark.parametrize("method_index", range(len(METHODS)))
@pytest.mark.parametrize("manual", [False, True])
def test_strict_method_metadata_and_explicit_zero_survive(notes, method_index, manual):
    cases, actual = notes
    method = METHODS[method_index]
    for spaces in (20, 0, None):
        index = next(i for i, case in enumerate(cases)
                     if case["method"] is method and case["spaces"] is spaces and case["manual"] is manual)
        note = actual[index]
        text = note["text"]
        if manual:
            assert text.startswith("Задано руками: 700 машино-мест")
        if spaces is None:
            assert "Потребность не определена" in text
            assert re.search(r"(?<!\d)0 машино-мест", text) is None
            assert "По нормативу нужно" not in text
            continue
        assert "Потребность не определена" not in text
        if method is True:
            assert f"Оценка потребности: {spaces} машино-мест" in text
            assert "норматив" not in text and "нормы" not in text
            comparison = "оценки потребности"
        elif method is False:
            assert f"По нормативу нужно {spaces} машино-мест" in text
            comparison = "нормы"
        else:
            assert f"Расчётный ориентир (метод неизвестен): {spaces} машино-мест" in text
            assert "норматив" not in text and "нормы" not in text
            comparison = "расчётного ориентира (метод неизвестен)"
        if manual:
            assert f"на {700-spaces} больше {comparison}" in text
            assert "вернётся автоматический расчёт" in text
        assert note["short"] is False


def test_invalid_count_is_neither_numeric_zero_nor_a_norm(notes):
    cases, actual = notes
    for case, note in zip(cases[-5:], actual[-5:]):
        assert "Потребность не определена" in note["text"]
        assert "По нормативу нужно" not in note["text"]
        assert re.search(r"(?<!\d)0 машино-мест", note["text"]) is None


def _validate_transition(raw, bindings, card=CARD):
    assert card["old"]["id"] not in bindings
    hits = dict(coverage.candidates(card["path"], raw))
    assert card["old"]["id"] not in hits
    current = card["new"]
    assert bindings.get(current["id"]) == "technical"
    assert current["id"] in hits
    line = raw.decode().splitlines()[hits[current["id"]]-1].strip()
    assert line == current["text"]
    assert hashlib.sha256(line.encode()).hexdigest() == current["line_sha256"]
    assert current["owner"] == "renderTep" and current["kind"] == "ui-caption-carrier"
    assert line in page_blocks.function("renderTep", raw.decode())
    instruction = card["instruction_transition"]
    assert card["old"]["text"].replace(instruction["from"], instruction["to"], 1) == line
    assert card["old"]["numeric_literals"] == current["numeric_literals"] == re.findall(r"(?<!\w)\d+(?:[.,_]\d+)*\b", line)


def test_exact_caption_transition_preserves_history_without_freezing_unrelated_bindings():
    assert hashlib.sha256(CARD_PATH.read_bytes()).hexdigest() == CARD_SHA
    raw = (ROOT / CARD["path"]).read_bytes()
    bindings = json.loads((ROOT / "reference_data/normative_sites.json").read_text())
    _validate_transition(raw, bindings)
    # A legitimate unrelated classification cannot break historical proof.
    unrelated_path = "management_shell.py"
    unrelated_id = "management_shell.py:8a4c6ef9af3d28057d8d:1"
    other_raw = (ROOT / unrelated_path).read_bytes()
    other_line = dict(coverage.candidates(unrelated_path, other_raw))[unrelated_id]
    assert "height:26px;width:auto;max-width:100%" in other_raw.decode().splitlines()[other_line-1]
    baseline = dict(bindings)
    baseline.pop(unrelated_id, None)  # memory only, even after legitimate future review
    _validate_transition(raw, baseline)
    baseline[unrelated_id] = "technical"
    _validate_transition(raw, baseline)
    # Historical line coordinates/file hashes in the card are receipts:
    # inserting an ordinary comment never forces their history to be edited.
    _validate_transition(b"# ordinary later comment\n" + raw, bindings)


@pytest.mark.parametrize("damage", ["business-literal", "owner", "typed-method"])
def test_caption_carrier_guard_detects_new_value_owner_or_method(damage):
    raw = (ROOT / CARD["path"]).read_bytes()
    if damage == "business-literal":
        changed = raw.replace(CARD["new"]["text"].encode(),
                              (CARD["new"]["text"] + "+PROJECT_VAT_RATE*0.21").encode(), 1)
    elif damage == "owner":
        changed = raw.replace(b"function renderTep(", b"function unreviewedTep(", 1)
    else:
        changed = raw.replace(CARD["new"]["text"].encode(),
                              CARD["new"]["text"].replace("estimate===true", "estimate!==false").encode(), 1)
    assert changed != raw
    bindings = json.loads((ROOT / "reference_data/normative_sites.json").read_text())
    with pytest.raises(AssertionError):
        _validate_transition(changed, bindings)


def test_old_caption_reactivation_is_stale_in_the_stock_main(monkeypatch, capsys):
    real_read = Path.read_text
    bindings = json.loads((ROOT / "reference_data/normative_sites.json").read_text())
    bindings[CARD["old"]["id"]] = "technical"
    def read(path, *args, **kwargs):
        return json.dumps(bindings) if path == ROOT / "reference_data/normative_sites.json" else real_read(path, *args, **kwargs)
    monkeypatch.setattr(Path, "read_text", read)
    monkeypatch.setattr(sys, "argv", ["normative_coverage.py", "--strict"])
    assert coverage.main() == 1
    assert CARD["old"]["id"] in capsys.readouterr().out


def test_two_bounded_input_consumers_keep_the_existing_four_ui_seals():
    assert social_inputs.UI_FUNCTIONS == {"engine/page_js_calc.py": (
        "undergroundMethodQualifier", "undergroundFieldNote")}
    read = lambda path: (ROOT / path).read_text()
    code, _ = social_inputs.boundary(read)
    assert all(path in code for path in social_inputs.UI)
    for name in social_inputs.UI_FUNCTIONS["engine/page_js_calc.py"]:
        block = social_inputs.ui_function_source(read("engine/page_js_calc.py"), name)
        assert block == page_blocks.function(name)
        assert code["engine/page_js_calc.py:" + name] == hashlib.sha256(block.encode()).hexdigest()
        def altered(path):
            raw = read(path)
            return raw.replace(block, block.replace("{", "{const NEW_BUSINESS_RATE=0.21;", 1), 1) if path == "engine/page_js_calc.py" else raw
        mutated, _ = social_inputs.boundary(altered)
        assert mutated["engine/page_js_calc.py:" + name] != code["engine/page_js_calc.py:" + name]


@pytest.mark.parametrize("damage", ["missing", "duplicate"])
def test_bounded_ui_selector_cannot_pick_another_function(damage):
    source = (ROOT / "engine/page_js_calc.py").read_text()
    block = social_inputs.ui_function_source(source, "undergroundFieldNote")
    changed = source.replace(block, "", 1) if damage == "missing" else source + "\n" + block
    with pytest.raises(ValueError):
        social_inputs.ui_function_source(changed, "undergroundFieldNote")


def test_static_field_hint_has_a_bounded_seal_without_evaluating_dynamic_siblings():
    path = "engine/inputs.py"
    spec = ("_FIELD_GROUPS_LITERAL", "Подземный паркинг", 1, "underground_manual_spaces")
    assert social_inputs.UI_FIELD_HINTS == {path: spec}
    read = lambda name: (ROOT / name).read_text()
    code, _ = social_inputs.boundary(read)
    key = path + ":_FIELD_GROUPS_LITERAL.underground_manual_spaces.hint"
    assert code[key] == hashlib.sha256(social_inputs.ui_field_hint_ast(read(path), *spec).encode()).hexdigest()
    def changed(name):
        text = read(name)
        return text.replace("вернётся расчётное число", "вернётся число по нормативу", 1) if name == path else text
    mutated, _ = social_inputs.boundary(changed)
    assert mutated[key] != code[key]


@pytest.mark.parametrize("damage", ["duplicate", "moved-group", "moved-position"])
def test_static_field_hint_selector_rejects_duplicate_or_moved_field(damage):
    path = "engine/inputs.py"
    spec = social_inputs.UI_FIELD_HINTS[path]
    tree = ast.parse((ROOT / path).read_text())
    owner = next(node for node in tree.body if isinstance(node, ast.Assign)
                 and any(isinstance(target, ast.Name) and target.id == spec[0] for target in node.targets))
    group = next(node for node in owner.value.elts if isinstance(node, ast.List)
                 and isinstance(node.elts[0], ast.Constant) and node.elts[0].value == spec[1])
    fields = group.elts[1].elts
    if damage == "duplicate":
        fields.append(deepcopy(fields[spec[2]]))
    elif damage == "moved-position":
        fields[spec[2]], fields[spec[2]+1] = fields[spec[2]+1], fields[spec[2]]
    else:
        field = fields.pop(spec[2])
        target = next(node for node in owner.value.elts if node is not group and isinstance(node, ast.List)
                      and len(node.elts) == 2 and isinstance(node.elts[1], ast.List))
        target.elts[1].elts.append(field)
    with pytest.raises(ValueError):
        social_inputs.ui_field_hint_ast(ast.unparse(tree), *spec)
