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


def package(unsafe_svg=False, extras=None):
    svg=b'<svg xmlns="http://www.w3.org/2000/svg"><rect x="0" y="0" width="1" height="1"/></svg>'
    catalog={'datasetId':'synthetic','version':'initial','project':'Synthetic','source':'Synthetic source','building':1,'buildings':[1],
             'floorFiles':{'01':'floor.svg'},'floors':{'01':[{'id':'example-1','svg':'apt.svg','dxf':'apt.dxf','exportDxf':'exp.dxf','labels':[],'objects':{}}]}}
    files={'catalog.json':json.dumps(catalog).encode(),'floor.svg':svg,'apt.svg':svg,
           'apt.dxf':b'DUMMY-DXF','exp.dxf':b'DUMMY-EXPORT','Montserrat-Regular.ttf':b'DUMMY-FONT','OFL.txt':b'LICENSE',
           'furniture.json':json.dumps([{'svg':svg.decode()}]).encode(),'label-glyphs.json':b'{"A":{}}'}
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
        for url in ('/', '/app.js', '/style.css','/upload.js','/assets/catalog.json','/assets/apt.svg','/assets/exp.dxf','/assets/furniture.json','/assets/label-glyphs.json','/assets/Montserrat-Regular.ttf','/palette'):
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


    def test_palette_cabinet_csrf_and_type_validation(self):
        client=self.client
        base='/cabinet/layouts'
        assert client.post(base+'/import',content=package(),headers=ADMIN_HEADERS).status_code==200
        first=client.get(base+'/palette',headers=HEADERS).json()
        assert first['palette'] is None
        assert len(first['revision'])==64
        assert client.post(base+'/palette',json={'palette':PALETTE}).status_code==401
        assert client.post(base+'/palette',json={'palette':PALETTE},headers={**HEADERS,'origin':'https://evil.example'}).status_code==403
        assert client.post(base+'/palette',json={'palette':{**PALETTE,'types':{'other':'two'}}},headers=HEADERS).status_code==400
        assert client.post(base+'/palette',json={'palette':{**PALETTE,'mono':'url(bad)'}},headers=HEADERS).status_code==400
        assert client.post(base+'/palette',json={'palette':PALETTE},headers=HEADERS).status_code==200
        current=client.get(base+'/palette',headers=HEADERS).json()
        assert current['palette']==PALETTE and current['revision']!=first['revision']
        assert client.post(base+'/palette',json={'palette':PALETTE,'revision':first['revision']},headers=HEADERS).status_code==409
        r=client.post(base+'/login',data={'key':CABINET},follow_redirects=False)
        assert r.status_code==303 and 'HttpOnly' in r.headers['set-cookie'] and 'Secure' in r.headers['set-cookie']
        assert client.get(base+'/palette').status_code==200
        assert client.post(base+'/palette',json={'palette':PALETTE}).status_code==403
        assert client.post(base+'/palette',json={'palette':PALETTE},headers={'origin':'https://testserver'}).status_code==200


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
