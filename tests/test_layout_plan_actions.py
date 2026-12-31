"""Isolated plan actions. Real archive checks stay outside the repository."""
import shutil
import subprocess
from pathlib import Path

import pytest


def test_independent_copy_restore_and_busy_guard():
    node = shutil.which("node")
    if not node:
        pytest.skip("Node unavailable")
    source = (Path(__file__).resolve().parents[1] / "layouts_editor_ui/app.js").read_text()
    script = """
import assert from 'node:assert/strict';
const ui={}, $=id=>ui[id]??={};
let selected='base', drag=null, placing=null, savePending=false, svg={}, snapshots=0;
const apartment={scale:10,viewBox:[0,0,500,500]};
const changes={base:{template:'T',dx:100,dy:200,da:90},other:{dx:1,dy:2,da:0}};
const previous=structuredClone(changes), labelChanges={};
function snapshot(){snapshots++}
function selectRoom(){} function rebuildFurniture(){} function msg(){}
function objectFor(){return {cx:140,cy:100}}
function validateDraft(){}
""" + source[source.index("function chooseBlock("):source.index("$('drawing').addEventListener",source.index("function chooseBlock("))] + """
savePending=true;
$('copyBlock').onclick();
assert.equal(snapshots,0);
savePending=false;
$('copyBlock').onclick();
const id=selected;
assert.ok(id.startsWith('added_'));
assert.deepEqual([changes[id].cx,changes[id].cy,changes[id].da],[200,80,90]);
assert.equal(changes[id].template,'T');
changes[id].removed=true;
$('bringBack').value=id;
$('bringBack').onchange();
assert.ok(!changes[id].removed);
assert.deepEqual(changes.base,previous.base);
selected='base';
$('resetBlock').onclick();
assert.ok(!changes.base);
assert.deepEqual(changes.other,previous.other);
assert.equal(changes[id].da,90);
assert.equal(snapshots,3);
"""
    subprocess.run([node, "--input-type=module", "-e", script], check=True, timeout=30)
