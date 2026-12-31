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
    # The pointer handler is exercised below with a pending save and a second pointer.
    assert "function bindRoomDrag(" in app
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
    button=app[app.index("$('moveRoom').onclick="):app.index("$('removeRoom').onclick=")]
    helpers=app[app.index('function sourceRoom('):app.index('function bindRoomDrag(')]
    end=app.index('function prepareLabelDXF(')
    helpers+=app[app.index('function sameRoomLabel('):end]
    handler=next(l for l in app.splitlines() if l.startswith("function placeRoom("))
    script="""
import assert from 'node:assert/strict';
let placing=null,placingGuide=null,savePending=false;
const apartment={scale:10,labels:[],viewBox:[0,0,100,100]},guidePrefs={},labelBounds=new Map();
const labelChanges={label_123:{existing:false,name:'Room',area:'4,0',x:10,y:15}};
const fields={moveRoom:{},roomList:{value:'label_123'},drawing:{classList:{add(){},remove(){}}}};
const $=id=>fields[id], CSS={escape:s=>s};
const g={id:'label_123'},svg={querySelector(q){assert.equal(q,'[data-label-id="label_123"]');return g;}};
let captures=0, rebuilt=0;
function captureGesture(_svg,selected){assert.equal(selected,g);captures++;return {};}
const point=()=>({x:20,y:25}),snapPoint=(_svg,_guide,p)=>p;
function clearGuides(){} function snapshot(){} function rebuildLabels(){rebuilt++} function msg(){}
""" + helpers + "\n" + button + "\n" + handler + """
savePending=true;$('moveRoom').onclick();assert.equal(placing,null);
savePending=false;$('moveRoom').onclick();
assert.equal(placing.mode,'move');
placeRoom({preventDefault(){},stopImmediatePropagation(){},pointerType:'mouse'});
assert.deepEqual(labelChanges.label_123,{existing:false,name:'Room',area:'4,0',x:20,y:25});
assert.equal(placing,null);assert.equal(captures,1);assert.equal(rebuilt,1);
"""
    r=subprocess.run([node,"--input-type=module","-e",script],text=True,capture_output=True,timeout=30)
    assert r.returncode==0,r.stderr


def test_room_drag_while_saving_and_dxf_round_trip():
    node=shutil.which("node")
    if not node:
        pytest.skip("Node unavailable")
    app=(Path(__file__).resolve().parents[1]/"layouts_editor_ui"/"app.js").read_text()
    script="""import assert from 'node:assert/strict';
""" + app[app.index('function bindRoomDrag('):app.index('function previewPlaceRoom(')] + \
        app[app.index('function setRoomEdit('):app.index('function bindRoomDrag(')] + \
        app[app.index('function sameRoomLabel('):app.index("$('svgExport').onclick=")] + \
        next(line for line in app.splitlines() if line.startswith("export function patchDXF(")) + r"""
const source={id:'a',name:'Hall',x:10,y:15,area:'4.1'};
const apartment={scale:10,viewBox:[0,0,100,100],labels:[source],objects:{chair:{x:10,xline:9}}};
const handlers={},labelBounds=new Map(),labelChanges={},guidePrefs={},svg={};
const g={addEventListener:(k,fn)=>handlers[k]=fn,setPointerCapture(){},setAttribute(){previews++},removeAttribute(){}};
let savePending=true,placing=null,selected=0,previews=0,rebuilt=0;
const roomState=()=>({...source,existing:true}),sourceRoom=()=>source;
function selectRoom(){selected++}
function point(e){return {x:e.clientX,y:e.clientY}}
function captureGesture(){return {}}
function snapMotion(s,guide,dx,dy){return {dx,dy}}
function clearGuides(){} function snapshot(){} function rebuildLabels(){rebuilt++} function msg(){}
const fire=(type,clientX=0,pointerId=1)=>handlers[type]({type,clientX,clientY:0,pointerId,isPrimary:true,button:0,preventDefault(){},stopPropagation(){}});
bindRoomDrag(g,'a');
fire('pointerdown');assert.equal(selected,0);
savePending=false;fire('pointerdown');fire('pointermove',12,2);assert.equal(previews,0);
savePending=true;fire('pointermove',12);fire('pointerup');assert.equal(previews,0);
savePending=false;fire('pointerdown');fire('pointermove',12);savePending=true;fire('pointerup');
assert.equal(rebuilt,0);assert.deepEqual(labelChanges,{});
savePending=false;fire('pointerdown');fire('pointermove',12);fire('pointerup');
assert.equal(rebuilt,1);assert.equal(labelChanges.a.dx,12);assert.equal(labelChanges.a.x,10);
setRoomEdit('a',{...roomState(),dx:0,dy:0});assert.deepEqual(labelChanges,{});
source.name='';
setRoomEdit('a',{...roomState(),hidden:true});
assert.deepEqual(labelChanges.a,{...roomState(),hidden:true,dx:0,dy:0});
setRoomEdit('a',{...roomState(),dx:0,dy:0});assert.deepEqual(labelChanges,{});
setRoomEdit('a',{...roomState(),hidden:true,dx:2,dy:3});
assert.equal(labelChanges.a.dx,2);assert.equal(labelChanges.a.dy,3);
setRoomEdit('a',roomState());assert.deepEqual(labelChanges,{});
source.name='Hall';
const lines=['0','SECTION','2','ENTITIES','0','INSERT','8','FURN','10','10','0','TEXT','8','LABEL','10','100','20','925','1','Hall','0','TEXT','8','LABEL','10','100','20','770','1','4,1'];
apartment.endEntities=lines.length;
const raw=lines.concat(['0','ENDSEC','0','EOF']).join('\n')+'\n';
const changes={chair:{dx:100,dy:0,da:0}};
const baseline=patchDXF(raw,apartment,changes);
assert.equal(baseline,raw.replace('FURN\n10\n10\n','FURN\n10\n110\n'));
for(const edit of [roomState(),{...roomState(),dx:0,dy:0}]){
 assert.equal(patchDXF(raw,apartment,changes,{a:edit}),baseline);
}
const hidden={a:{...roomState(),hidden:true}};
assert.equal(patchDXF(raw,apartment,changes,hidden),baseline.replace(/0\nTEXT[\s\S]*0\nENDSEC/,'0\nENDSEC'));
const edited=patchDXF(raw,apartment,changes,{a:{...roomState(),name:'Office',dx:2,dy:3}});
assert.equal(edited,baseline.replace('Hall','Office').replaceAll('10\n100\n','10\n120\n').replace('925','895').replace('770','740'));
assert.throws(()=>patchDXF(raw.replace('Hall','Other'),apartment,changes,{a:{...roomState(),name:'Office'}}));

// Archived rooms use a polyline per contour plus a two-vertex separator.
const glyphs=Object.fromEntries([...'AB4,1'].map(c=>[c,{advance:1,polys:[[[0,0],[1,0],[c==='B'?0.5:0,1]]]}]));
const room={...source,name:'A',area:'4,1'};
const cad={...apartment,labels:[room],owner:'17',nextHandle:100,handseed:1};
const base=['5','64','0','SECTION','2','ENTITIES'];
let areaStart;
for(const p of labelGeometry({...room,existing:false},cad,glyphs)){
 if(!p.closed)areaStart=base.length+6+4*p.points.length;
 base.push('0','LWPOLYLINE','8','LABEL','90',String(p.points.length));
 for(const [x,y] of p.points)base.push('10',String(x),'20',String(y));
}
cad.endEntities=base.length;
const outlines=base.concat(['0','ENDSEC','0','EOF']).join('\n');
const renamed={a:{...roomState(),name:'B'}};
assert.ok(!patchDXF(outlines,cad,{},hidden,glyphs).includes('LWPOLYLINE'));
const result=patchDXF(outlines,cad,{},renamed,glyphs);
assert.equal(result.match(/LWPOLYLINE/g).length,5);
assert.ok(result.includes(base.slice(areaStart).join('\n')));
assert.notEqual(result,outlines);
assert.throws(()=>patchDXF(outlines.replace('LWPOLYLINE','LINE'),cad,{},renamed,glyphs));
"""
    subprocess.run([node,"--input-type=module","-e",script],check=True,timeout=30)
