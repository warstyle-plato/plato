"""Public-safe tests: all drawings below are invented tiny fixtures."""
import io
import json
import zipfile
import hashlib
from pathlib import Path
import unittest
from tempfile import TemporaryDirectory
from unittest.mock import patch
from fastapi.testclient import TestClient
import developaid_layouts as layouts
import main_registry

CABINET='test-cabinet-key'
ADMIN='test-admin-key'
HEADERS={'X-Market-Key':CABINET}
ADMIN_HEADERS={**HEADERS,'x-developaid-admin-key':ADMIN,'content-type':'application/zip'}
PALETTE={'mode':'types','mono':'#ffffff','colors':{k:'#aabbcc' for k in layouts.PALETTE_TYPES},'types':{'example-1':'two'}}


def synthetic_dxf():
    pairs=[(0,'SECTION'),(2,'HEADER'),(9,'$HANDSEED'),(5,'4'),(0,'ENDSEC'),
           (0,'SECTION'),(2,'TABLES'),(0,'BLOCK_RECORD'),(5,'1'),(2,'*Model_Space'),(0,'ENDSEC'),
           (0,'SECTION'),(2,'ENTITIES')]
    start=2*len(pairs)
    pairs.extend([(0,'INSERT'),(5,'2'),(330,'1'),(8,'FURN'),(2,'synthetic'),
                  (10,'1.25'),(20,'2.5'),(30,'0'),(50,'15')])
    end=2*len(pairs)
    obj={'handle':'2','start':start,'end':end,'nameline':start+9,'xline':start+11,
         'yline':start+13,'rline':start+17,'x':1.25,'y':2.5,'rot':15,'cx':0.5,'cy':0.5}
    pairs.extend([(0,'LINE'),(5,'3'),(330,'1'),(8,'WALL'),(10,'0'),(20,'0'),(11,'1'),(21,'1')])
    end_entities=2*len(pairs)
    pairs.extend([(0,'ENDSEC'),(0,'EOF')])
    raw=('\n'.join(str(v) for pair in pairs for v in pair)+'\n').encode()
    return raw,obj,end_entities


def package(unsafe_svg=False, extras=None, apt_patch=None, floor_patch=None, omit=None, version='initial',
            object_patch=None, export_patch=None):
    svg=b'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1 1"><g id="Floor"><path d="M0 0H1V1H0Z"/></g><g id="Furniture"><g id="test-furniture"/></g><g id="Labels"/></svg>'
    dxf,obj,end_entities=synthetic_dxf()
    if object_patch: obj.update(object_patch)
    if export_patch: dxf=export_patch(dxf)
    catalog={'datasetId':'synthetic','version':version,'project':'Synthetic','source':'Synthetic source','building':1,'buildings':[1],
             'floorFiles':{'01':'floor.svg'},'floors':{'01':[{'id':'example-1','svg':'apt.svg','dxf':'apt.dxf','exportDxf':'exp.dxf','labels':[],'objects':{'test-furniture':obj},'floor':'01','num':'1','area':'1,0','scale':1,'viewBox':[0,0,1,1],'hitPaths':['M0 0H1V1H0Z'],'owner':'1','endEntities':end_entities,'handseed':7,'nextHandle':4}]}}
    apt=catalog['floors']['01'][0]
    if apt_patch: apt.update(apt_patch)
    if omit: apt.pop(omit,None)
    files={'catalog.json':json.dumps(catalog).encode(),'floor.svg':svg,'apt.svg':svg,
           'apt.dxf':b'DUMMY-DXF','exp.dxf':dxf,'Montserrat-Regular.ttf':b'DUMMY-FONT','OFL.txt':b'LICENSE',
           'furniture.json':json.dumps([{'svg':svg.decode(),'id':'synthetic','title':'Synthetic block','source':'Synthetic source','w':1,'h':1,'cx':0,'cy':0}]).encode(),'label-glyphs.json':b'{"A":{"advance":1,"polys":[]}}'}
    if floor_patch: files['floor.svg']=floor_patch
    if unsafe_svg: files['apt.svg']=b'<svg xmlns="http://www.w3.org/2000/svg"><script>alert(1)</script></svg>'
    if extras: files.update(extras)
    manifest={'schema':1,'files':{name:hashlib.sha256(raw).hexdigest() for name,raw in files.items()}}
    b=io.BytesIO()
    with zipfile.ZipFile(b,'w') as z:
        for name,raw in files.items(): z.writestr(name,raw)
        z.writestr('manifest.json',json.dumps(manifest))
    return b.getvalue()


class PrivateLayoutsTests(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        env = patch.dict('os.environ',{'MARKET_CABINET_KEY':CABINET,'DEVELOPAID_ADMIN_KEY':ADMIN,'DEVELOPAID_LAYOUTS_DATA_DIR':directory.name})
        env.start()
        self.addCleanup(env.stop)
        self.client = TestClient(main_registry.app,base_url='https://testserver')
        self.addCleanup(self.client.close)

    def test_direct_access_and_upload(self):
        client=self.client
        base='/cabinet/layouts'
        data=package()
        assert client.post(base+'/import',content=data,headers={'content-type':'application/zip'}).status_code==401
        assert client.post(base+'/import',content=data,headers={**HEADERS,'content-type':'application/zip'}).status_code==403
        assert client.post(base+'/import',content=data,headers=ADMIN_HEADERS).status_code==200
        for url in ('/', '/app.js', '/floor-state.js', '/smart-guides.js', '/draft-validation.js', '/style.css','/upload.js','/assets/catalog.json','/assets/apt.svg','/assets/exp.dxf','/assets/furniture.json','/assets/label-glyphs.json','/assets/Montserrat-Regular.ttf','/palette'):
            for variant in ('','?shared=untrusted','?demo=untrusted'):
                r=client.get(base+url+variant)
                assert r.status_code==401,(url,r.status_code)
                assert 'no-store' in r.headers['Cache-Control']
                assert 'DUMMY' not in r.text and 'Synthetic' not in r.text
            r=client.get(base+url,headers=HEADERS)
            assert r.status_code==200,(url,r.status_code,r.text[:200])
            assert r.headers['X-Content-Type-Options']=='nosniff'
            assert 'private' in r.headers['Cache-Control']
        assert client.get(base+'/assets/manifest.json',headers=HEADERS).status_code==404
        assert client.get(base+'/assets/../active.json',headers=HEADERS).status_code==404
        assert client.get(base+'/assets/apt.dxf',headers=HEADERS).content==b'DUMMY-DXF'
        assert 'sandbox' in client.get(base+'/assets/apt.svg',headers=HEADERS).headers['Content-Security-Policy']
        assert client.get(base+'/assets/apt.svg',headers={'x-developaid-admin-key':ADMIN}).status_code==401


    def test_rejected_archives_do_not_replace_active(self):
        client=self.client
        base='/cabinet/layouts'
        assert client.post(base+'/import',content=package(),headers=ADMIN_HEADERS).status_code==200
        for bad in (package(unsafe_svg=True),package(extras={'../outside.json':b'bad'}),package(extras={'extra.json':b'bad'}),b'bad zip'):
            assert client.post(base+'/import',content=bad,headers=ADMIN_HEADERS).status_code==400
            assert client.get(base+'/assets/apt.dxf',headers=HEADERS).content==b'DUMMY-DXF'


    def test_runtime_incompatible_packages_rejected(self):
        client=self.client
        base='/cabinet/layouts'
        assert client.post(base+'/import',content=package(),headers=ADMIN_HEADERS).status_code==200
        for field in ('hitPaths','floor','num','area','scale','viewBox','objects','labels','owner','handseed'):
            assert client.post(base+'/import',content=package(omit=field),headers=ADMIN_HEADERS).status_code==400,field
        for bad in (package(apt_patch={'hitPaths':['M0 0H9V9Z']}),
                    package(apt_patch={'viewBox':[0,0,9,9]}),
                    package(apt_patch={'scale':0}),
                    package(apt_patch={'floor':'02'}),
                    package(floor_patch=b'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1 1"/>'),
                    package(extras={'apt.svg':b'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1 1"><g id="Floor"><path d="M0 0H1V1H0Z"/></g></svg>'})):
            assert client.post(base+'/import',content=bad,headers=ADMIN_HEADERS).status_code==400
        assert client.get(base+'/assets/apt.dxf',headers=HEADERS).content==b'DUMMY-DXF'


    def test_dxf_records_and_group_offsets_cannot_corrupt_export(self):
        client=self.client
        base='/cabinet/layouts'
        raw,obj,end_entities=synthetic_dxf()
        first=client.post(base+'/import',content=package(),headers=ADMIN_HEADERS)
        assert first.status_code==200,first.text
        for bad in (
            {'xline':obj['start']},            # original regression: value at group 0
            {'xline':obj['yline']},            # wrong coordinate group
            {'yline':obj['xline']},
            {'nameline':obj['xline']},
            {'rline':None},                    # hidden existing rotation group
            {'rline':obj['nameline']},
            {'start':obj['start']+2},
            {'end':obj['end']+2},              # would delete neighbouring wall record
            {'end':obj['end']-2},
            {'handle':'3'},                    # points to non-furniture
            {'x':99},
            {'rot':0},
        ):
            r=client.post(base+'/import',content=package(object_patch=bad),headers=ADMIN_HEADERS)
            assert r.status_code==400,(bad,r.text)
        for bad in ({'handseed':obj['xline']},{'endEntities':obj['end']},{'nextHandle':3},{'owner':'9'}):
            r=client.post(base+'/import',content=package(apt_patch=bad),headers=ADMIN_HEADERS)
            assert r.status_code==400,(bad,r.text)
        for old,new in ((b'0\nINSERT',b'0\nLINE'),(b'8\nFURN',b'8\nWALL'),
                        (b'10\n1.25',b'11\n1.25'),(b'5\n2',b'5\n3'),
                        (b'330\n1',b'330\n7')):
            r=client.post(base+'/import',content=package(export_patch=lambda x:x.replace(old,new,1)),headers=ADMIN_HEADERS)
            assert r.status_code==400,(old,new,r.text)
        assert client.get(base+'/assets/exp.dxf',headers=HEADERS).content==raw
        # Never disclose exception content (including attacker-provided markers).
        r=client.post(base+'/import',content=package(export_patch=lambda x:x.replace(b'10\n1.25',b'PRIVATE_MARKER\n1.25',1)),headers=ADMIN_HEADERS)
        assert r.status_code==400 and 'PRIVATE_MARKER' not in r.text and 'invalid literal' not in r.text
        assert client.get(base+'/dataset',headers=HEADERS).json()['dataset']==first.json()['sha256']


    def test_palette_cabinet_csrf_and_type_validation(self):
        client=self.client
        base='/cabinet/layouts'
        assert client.post(base+'/import',content=package(),headers=ADMIN_HEADERS).status_code==200
        first=client.get(base+'/palette',headers=HEADERS).json()
        assert first['palette'] is None
        assert len(first['revision'])==64
        assert client.post(base+'/palette',json={'palette':PALETTE}).status_code==401
        assert client.post(base+'/palette',json={'palette':PALETTE},headers={**HEADERS,'origin':'https://evil.example'}).status_code==403
        assert client.post(base+'/palette',json={'palette':{**PALETTE,'types':{'other':'two'}},'revision':first['revision']},headers=HEADERS).status_code==400
        assert client.post(base+'/palette',json={'palette':{**PALETTE,'mono':'url(bad)'},'revision':first['revision']},headers=HEADERS).status_code==400
        for bad in ({'palette':PALETTE},{'palette':PALETTE,'revision':None},{'palette':PALETTE,'revision':'x'},{'palette':PALETTE,'revision':32}):
            assert client.post(base+'/palette',json=bad,headers=HEADERS).status_code==400
        assert client.get(base+'/palette',headers=HEADERS).json()==first
        assert client.post(base+'/palette',json={'palette':PALETTE,'revision':first['revision']},headers=HEADERS).status_code==200
        current=client.get(base+'/palette',headers=HEADERS).json()
        assert current['palette']==PALETTE and current['revision']!=first['revision']
        assert client.post(base+'/palette',json={'palette':PALETTE,'revision':first['revision']},headers=HEADERS).status_code==409
        r=client.post(base+'/login',data={'key':CABINET},follow_redirects=False)
        assert r.status_code==303 and 'HttpOnly' in r.headers['set-cookie'] and 'Secure' in r.headers['set-cookie']
        assert client.get(base+'/palette').status_code==200
        assert client.post(base+'/palette',json={'palette':PALETTE}).status_code==403
        assert client.post(base+'/palette',json={'palette':PALETTE,'revision':current['revision']},headers={'origin':'https://testserver'}).status_code==200


    def test_dataset_pin_rejects_mixed_versions(self):
        client=self.client
        base='/cabinet/layouts'
        old=client.post(base+'/import',content=package(),headers=ADMIN_HEADERS).json()['sha256']
        catalog=client.get(base+'/assets/catalog.json',headers=HEADERS)
        assert catalog.headers['X-Layouts-Dataset']==old
        revision=client.get(base+'/palette?dataset='+old,headers=HEADERS).json()['revision']
        assert client.get(base+'/dataset?dataset='+old,headers=HEADERS).json()['dataset']==old
        assert client.get(base+'/assets/apt.svg?dataset='+old,headers=HEADERS).status_code==200
        assert client.get(base+'/assets/exp.dxf?dataset='+old,headers=HEADERS).status_code==200
        new=client.post(base+'/import',content=package(version='changed'),headers=ADMIN_HEADERS).json()['sha256']
        assert new!=old
        for url in ('/dataset','/assets/catalog.json','/assets/apt.svg','/assets/exp.dxf','/assets/Montserrat-Regular.ttf','/palette'):
            assert client.get(base+url+'?dataset='+old,headers=HEADERS).status_code==409,url
            assert client.get(base+url+'?dataset='+old).status_code==401,url
            assert client.get(base+url+'?dataset='+new,headers=HEADERS).status_code==200,url
        assert client.post(base+'/palette?dataset='+old,json={'palette':PALETTE,'revision':revision},headers=HEADERS).status_code==409
        assert client.post(base+'/palette?dataset='+new,json={'palette':PALETTE,'revision':revision},headers=HEADERS).status_code==409


    def test_shared_apartment_versions_two_clients_and_history(self):
        a=self.client
        b=TestClient(main_registry.app,base_url='https://testserver')
        self.addCleanup(b.close)
        base='/cabinet/layouts'
        pkg=package()
        d=a.post(base+'/import',content=pkg,headers=ADMIN_HEADERS).json()['sha256']
        url=base+'/versions/example-1?dataset='+d
        floor=base+'/versions?floor=01&dataset='+d
        initial=a.get(url,headers=HEADERS).json()
        stale=b.get(url,headers=HEADERS).json()
        assert initial==stale and initial['number']==0
        assert a.get(floor,headers=HEADERS).json()['versions']=={}
        changes={'added_101':{'added':True,'template':'synthetic','cx':.5,'cy':.5,'x':.5,'y':.5,'rot':0,'dx':100,'dy':0,'da':90}}
        labels={'label_101':{'existing':False,'name':'A','area':'1,0','x':.5,'y':.5}}
        payload={'revision':initial['revision'],'changes':changes,'labelChanges':labels}
        for path in (url,floor,base+'/versions/example-1/history?dataset='+d):
            assert b.get(path).status_code==401
            assert b.get(path+'&shared=untrusted').status_code==401
            assert b.get(path+'&demo=untrusted').status_code==401
        assert b.post(url,json=payload).status_code==401
        assert b.post(url,json=payload,headers={**HEADERS,'origin':'https://evil.example'}).status_code==403
        assert b.post(url,json={**payload,'revision':None},headers=HEADERS).status_code==400
        assert b.get(base+'/versions/missing?dataset='+d,headers=HEADERS).status_code==404
        for change in (
            {'added_101':{**changes['added_101'],'template':'unknown'}},
            {'added_101':{**changes['added_101'],'dx':10000001}},
            {'added_101':{**changes['added_101'],'x':100}},
            {'added_101':{**changes['added_101'],'dx':True}},
            {'unknown':{'dx':0,'dy':0,'da':0}},
        ):
            assert a.post(url,json={**payload,'changes':change},headers=HEADERS).status_code==400
        assert a.post(url,json={**payload,'labelChanges':{'label_101':{**labels['label_101'],'name':'<script>'}}},headers=HEADERS).status_code==400
        saved=a.post(url,json=payload,headers=HEADERS)
        assert saved.status_code==200,saved.text
        v=saved.json()
        assert v['number']==1 and v['parentRevision']==initial['revision'] and v['changes']==changes and v['labelChanges']==labels
        assert b.get(url,headers=HEADERS).json()==v
        assert b.get(floor,headers=HEADERS).json()['versions']['example-1']==v
        assert b.post(url,json={'revision':stale['revision'],'changes':{},'labelChanges':{}},headers=HEADERS).status_code==409
        assert a.get(url,headers=HEADERS).json()==v
        restore=base+'/versions/example-1/restore?dataset='+d
        assert b.post(restore,json={'revision':stale['revision'],'restoreRevision':initial['revision']},headers=HEADERS).status_code==409
        restored=b.post(restore,json={'revision':v['revision'],'restoreRevision':initial['revision']},headers=HEADERS)
        assert restored.status_code==200,restored.text
        v2=restored.json()
        assert v2['number']==2 and v2['changes']=={} and v2['restoredFrom']==initial['revision']
        history=a.get(base+'/versions/example-1/history?dataset='+d,headers=HEADERS).json()['history']
        assert [x['number'] for x in history]==[2,1,0]
        assert [x['revision'] for x in history]==[v2['revision'],v['revision'],initial['revision']]
        assert layouts._active()[0].read_bytes()==pkg
        next_d=a.post(base+'/import',content=package(version='changed'),headers=ADMIN_HEADERS).json()['sha256']
        assert next_d!=d
        assert a.get(url,headers=HEADERS).status_code==409
        assert a.post(url,json=payload,headers=HEADERS).status_code==409
        new=a.get(base+'/versions/example-1?dataset='+next_d,headers=HEADERS).json()
        assert new['number']==0 and new['revision']!=initial['revision']


    def test_room_name_and_visual_offset_preserve_anchors(self):
        rooms=[dict(id='first',name='A',area='4.1',x=10,y=20),
               dict(id='second',name='',area='4.1',x=40,y=50)]
        apt=dict(labels=rooms,objects={},viewBox=[0,0,100,100])
        data={'label-glyphs.json':{'A':{},'B':{}},'furniture.json':[]}
        edit=dict(existing=True,name='B',area='4,1',x=10,y=20,dx=3,dy=-5)
        legacy=dict(existing=True,name='A',area='4,1',x=40,y=50)
        def check(changes):
            return layouts._version_state(apt,data,{},changes)[1]
        self.assertEqual(check({'first':edit,'second':legacy}),{'first':edit,'second':legacy})
        self.assertEqual(check({'second':legacy}),{'second':legacy})
        self.assertEqual(rooms[0]['name'],'A')
        for patch_ in (dict(area='4.11'),dict(x=11),dict(y=21),dict(dx=True),
                       dict(dy=float('nan')),dict(dx=91),dict(existing=False),dict(name='')):
            with self.subTest(patch=patch_),self.assertRaises(ValueError):
                check({'first':{**edit,**patch_}})
        with self.assertRaises(ValueError):
            check({'second':edit})
        with self.assertRaises(ValueError):
            check({'unknown':edit})

    def test_missing_key_fails_closed(self):
        client=self.client
        import os
        os.environ.pop('MARKET_CABINET_KEY',None)
        assert client.get('/cabinet/layouts/assets/catalog.json',headers=HEADERS).status_code==503


    def test_closed_cabinet_navigation(self):
        client=self.client
        from market_search import cabinet
        assert '/cabinet/layouts/' not in cabinet.cabinet_page('home')
        assert '/cabinet/layouts/' in cabinet.cabinet_page('home',allow_layouts=True)
        r=client.get('/cabinet',headers=HEADERS,follow_redirects=True)
        assert r.status_code==200 and '/cabinet/layouts/' in r.text
