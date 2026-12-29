"""No owner geometry in this browser regression: all drawings are synthetic."""
from pathlib import Path
import base64
import pytest


def test_saved_furniture_and_labels_on_floor():
    api=pytest.importorskip("playwright.sync_api")
    src=(Path(__file__).resolve().parents[1]/"layouts_editor_ui"/"floor-state.js").read_bytes()
    url="data:text/javascript;base64,"+base64.b64encode(src).decode()
    with api.sync_playwright() as pw:
        try:
            browser=pw.chromium.launch()
        except api.Error as exc:
            pytest.skip(f"Chromium unavailable: {str(exc).splitlines()[0]}")
        try:
            page=browser.new_page()
            result=page.evaluate("""async moduleUrl=>{
              const {renderSavedFloor}=await import(moduleUrl);
              const parse=x=>new DOMParser().parseFromString(x,'image/svg+xml').documentElement;
              const label='<g transform="translate(3 4)"><text>2</text></g>';
              const svg=(furn,rooms=label)=>'<svg xmlns="http://www.w3.org/2000/svg"><g id="Floor"><path d="M0 0H100V100Z"/></g><g id="Wall"><path d="M0 0L100 100"/></g><g id="Furniture">'+furn+'</g><g id="Labels">'+rooms+'</g></svg>';
              const node=(id,x)=>'<g id="'+id+'" transform="translate('+x+' 0)"><rect width="5" height="3"/></g>';
              const floor=()=>parse(svg(node('floorA',0)+node('floorB',10)+node('floorC',20)+node('floorD',30)));
              const apt={id:'a',num:'1',svg:'a.svg',scale:10,objects:{x:{cx:0,cy:0},y:{cx:10,cy:0},w:{cx:20,cy:0}},labels:[{id:'room',name:'',x:3,y:4,area:'2'}]};
              const templates={bed:{cx:0,cy:0,svg:'<g xmlns="http://www.w3.org/2000/svg"><rect id="inner" width="8" height="5"/></g>'}};
              const baseline=svg(node('x',0)+node('y',10)+node('w',20));
              const saved={apartment:'a',changes:{x:{dx:100,dy:50,da:90},y:{dx:0,dy:0,da:0,template:'bed'},w:{dx:0,dy:0,da:0,removed:true},n:{added:true,template:'bed',dx:20,dy:0,da:0,cx:50,cy:40,x:500,y:400}},labelChanges:{room:{existing:true,name:'Entry',x:3,y:4,area:'2'},newlabel:{existing:false,name:'Study',x:20,y:25,area:'4'}}};
              const source=floor(),wall=source.querySelector('#Wall').outerHTML,untouched=source.querySelector('#floorD').outerHTML;
              const res=await renderSavedFloor(source,[apt],()=>saved,()=>Promise.resolve(parse(baseline)),templates);
              const nodes=[...source.querySelectorAll('[data-layout-object]')];
              const info={applied:res.applied,errors:res.errors,items:source.querySelector('#Furniture').childElementCount,
                ids:new Set([...source.querySelectorAll('[id]')].map(e=>e.id)).size===source.querySelectorAll('[id]').length,
                original:source.querySelector('#floorD').outerHTML===untouched,wall:source.querySelector('#Wall').outerHTML===wall,
                moved:nodes.find(n=>n.getAttribute('data-layout-object')==='x')?.getAttribute('transform'),
                added:nodes.find(n=>n.getAttribute('data-layout-object')==='n')?.getAttribute('transform'),
                replaced:nodes.find(n=>n.getAttribute('data-layout-object')==='y')?.querySelector('rect')?.getAttribute('width'),
                oldDeleted:!source.querySelector('#floorC'),labels:[...source.querySelectorAll('[data-layout-label]')].map(n=>n.textContent)};
              const reload=floor();
              await renderSavedFloor(reload,[apt],()=>JSON.parse(JSON.stringify(saved)),()=>Promise.resolve(parse(baseline)),templates);
              info.reload=reload.outerHTML===source.outerHTML;
              const bad=floor(),orig=bad.outerHTML;
              const mismatch=await renderSavedFloor(bad,[apt],()=>saved,()=>Promise.resolve(parse(svg(node('x',999)))),templates);
              info.bad=mismatch.errors.length===1&&bad.outerHTML===orig;
              for(const [key,rooms] of [['missing',''],['ambiguous',label+label]]){
                const target=floor();
                target.querySelector('#Labels').innerHTML=rooms;
                const before=target.outerHTML,state=JSON.stringify(saved);
                const rejected=await renderSavedFloor(target,[apt],()=>saved,()=>Promise.resolve(parse(baseline)),templates);
                info[key]=rejected.applied===0&&rejected.errors.join(',')==='1'&&target.outerHTML===before&&JSON.stringify(saved)===state;
              }
              info.singleArea=source.querySelector('#Labels').textContent==='Entry2Study4';
              return info;
            }""",url)
        finally:
            browser.close()
    assert result=={"applied":1,"errors":[],"items":4,"ids":True,"original":True,"wall":True,
                    "moved":"translate(10 -5) rotate(-90 0 0) translate(0 0)",
                    "added":"translate(2 0) rotate(0 50 40) translate(50 40)",
                    "replaced":"8","oldDeleted":True,"labels":["Entry2","Study4"],"singleArea":True,"missing":True,"ambiguous":True,"reload":True,"bad":True}
