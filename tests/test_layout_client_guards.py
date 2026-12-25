"""Synthetic JS regressions: no customer plan data."""
import base64
import shutil
import subprocess
from pathlib import Path
import pytest


def test_smart_guides_and_local_version_validation():
    node=shutil.which("node")
    if not node:
        pytest.skip("Node unavailable")
    ui=Path(__file__).resolve().parents[1]/"layouts_editor_ui"
    def uri(name):
        return "data:text/javascript;base64,"+base64.b64encode((ui/name).read_bytes()).decode()
    script=f"""
import assert from 'node:assert/strict';
import {{snapBox}} from '{uri("smart-guides.js")}';
import {{validateDraftState}} from '{uri("draft-validation.js")}';
const box={{left:0,right:10,top:0,bottom:10}};
const targets={{x:[{{value:20,kind:'furniture'}}],y:[{{value:30,kind:'label'}}]}};
assert.deepEqual(snapBox(box,18.5,28.5,targets,{{x:3,y:3}}),{{dx:20,dy:30,x:20,y:30}});
assert.deepEqual(snapBox(box,13.5,23.5,targets,{{x:1,y:1}}),{{dx:13.5,dy:23.5,x:null,y:null}});
assert.equal(snapBox(box,19,0,{{x:[{{value:20,kind:'wall',min:100,max:120}}],y:[]}},{{x:3,y:3}}).x,null);
assert.equal(snapBox(box,19,0,{{x:[{{value:20,kind:'wall',min:5,max:20}}],y:[]}},{{x:3,y:3}}).x,20);
assert.equal(snapBox(box,9.5,13,{{x:[],y:[]}},{{x:1,y:1}},10).dx,10);
const apt={{viewBox:[0,0,10,10],scale:10,objects:{{chair:{{cx:1,cy:1}}}},labels:[{{id:'room',name:'',area:'5,7',x:2,y:3}}]}};
const templates={{bed:{{}}}}, glyphs={{A:{{}},' ':{{}}}};
const valid={{changes:{{chair:{{dx:100,dy:0,da:90}},added_1:{{added:true,template:'bed',cx:3,cy:4,x:30,y:60,rot:0,dx:0,dy:0,da:0}}}},labelChanges:{{room:{{existing:true,name:'A',area:'5,7',x:2,y:3}},label_1:{{existing:false,name:'A',area:'1',x:3,y:4}}}}}};
assert.deepEqual(validateDraftState(apt,valid,templates,glyphs),valid);
for(const mutate of [
 v=>v.changes.chair.dx=1e308,
 v=>v.changes.added_1.x=999,
 v=>v.changes.chair.added=null,
 v=>v.labelChanges.room.area='999',
 v=>v.labelChanges.room.x=9,
 v=>v.labelChanges.room.name='<script>',
 v=>v.labelChanges.label_1.area='0x10',
 v=>v.labelChanges.label_1.y=1e100,
 v=>v.changes.chair.template='unknown',
]){{const copy=structuredClone(valid);mutate(copy);assert.throws(()=>validateDraftState(apt,copy,templates,glyphs));}}
"""
    r=subprocess.run([node,"--input-type=module","-e",script],text=True,capture_output=True,timeout=30)
    assert r.returncode==0,r.stderr


def test_native_exports_and_busy_canvas_are_guarded():
    """Static wiring guard supplements the actual two-tab browser and pointer test."""
    ui=Path(__file__).resolve().parents[1]/"layouts_editor_ui"
    app=(ui/"app.js").read_text()
    assert "function exportGuard()" in app
    for handler in ("svgExport","dxfExport","jsonExport","pdfExport"):
        line=next(l for l in app.splitlines() if f"$('{handler}').onclick=" in l)
        # PDF may share its line with JSON; inspect its own handler suffix.
        assert "if(!exportGuard())return;" in line.split(f"$('{handler}').onclick=",1)[1]
    assert "$('drawing').style.pointerEvents='none'" in app
    assert "if(savePending||!drag||drag.pointer!==e.pointerId||drag.id!==id)return" in app
    assert "if(savePending||!placing)return" in app
    assert "if(savePending||!ld||ld.pointer!==e.pointerId)return" in app
    assert "if(apartment!==a||token!==navSequence||operation!==op)return" in app
    assert "if(token!==navSequence||apartment!==a||operation!==op)return" in app
    assert "cloned.querySelector('#AlignmentGuides')?.remove()" in app
    assert "data-transient-label-hitbox" in app


def test_move_existing_added_label_via_button():
    """Execute the actual native button and canvas placement handler, rejecting malformed CSS."""
    node=shutil.which("node")
    if not node:
        pytest.skip("Node unavailable")
    ui=Path(__file__).resolve().parents[1]/"layouts_editor_ui"
    app=(ui/"app.js").read_text()
    button=next(l for l in app.splitlines() if l.startswith("$('moveRoom').onclick="))
    handler=next(l for l in app.splitlines() if l.startswith("function placeRoom("))
    script="""
import assert from 'node:assert/strict';
let placing=null,placingGuide=null,savePending=false;
const apartment={scale:10},guidePrefs={};
const labelChanges={label_123:{existing:false,name:'Room',area:'4,0',x:10,y:15}};
const fields={moveRoom:{},roomList:{value:'label_123'},drawing:{classList:{add(){},remove(){}}}};
const $=id=>fields[id], CSS={escape:s=>s};
const g={id:'label_123'},svg={querySelector(q){assert.equal(q,'[data-label-id="label_123"]');return g;}};
let captures=0, rebuilt=0;
function captureGesture(_svg,selected){assert.equal(selected,g);captures++;return {};}
const point=()=>({x:20,y:25}),snapPoint=(_svg,_guide,p)=>p;
function clearGuides(){} function snapshot(){} function rebuildLabels(){rebuilt++} function msg(){}
""" + button + "\n" + handler + """
$('moveRoom').onclick();
assert.equal(placing.mode,'move');
placeRoom({preventDefault(){},stopImmediatePropagation(){},pointerType:'mouse'});
assert.deepEqual(labelChanges.label_123,{existing:false,name:'Room',area:'4,0',x:20,y:25});
assert.equal(placing,null);assert.equal(captures,1);assert.equal(rebuilt,1);
"""
    r=subprocess.run([node,"--input-type=module","-e",script],text=True,capture_output=True,timeout=30)
    assert r.returncode==0,r.stderr
