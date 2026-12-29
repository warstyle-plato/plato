from datetime import date
import pytest
from tests.test_mo_vri_full_page import served, full_page, core, KEY
from fastapi.testclient import TestClient

def test_boundary(served, monkeypatch):
    monkeypatch.setattr(core, '_mo_calendar_day', lambda: date(2026,12,31))
    monkeypatch.setattr(core,'_MO_CALC_API_URL','')
    client=TestClient(core.app)
    with full_page(served,1440) as (page,*_):
        for day in ['2026-12-31','2027-01-01','2026-12-31']:
            body=dict(site_area_ha=1,district='Городской округ Мытищи',application_date=day,scenario_contract=2)
            r=client.post('/mo/calculate',json=body)
            print('API',day,r.status_code,r.json().get('vri',{}).get('market_price_rub_per_sqm'),flush=True)
            with page.expect_response('**/mo/calculate') as resp:
                visible=page.evaluate("""async ([day,d])=>{
                    const field=document.getElementById('moApplicationDate');
                    if(field)field.value=day;
                    await loadMoReference(); document.getElementById('moDistrict').value=d;
                    document.getElementById('moArea').value='1'; await calculateMo('');
                    return [!!field,document.getElementById('moTables').textContent.replace(/\\s/g,'').includes('238052'),document.getElementById('cadastralStatus').textContent.slice(0,80)]
                }""",[day,body['district']])
            print('UI',day,resp.value.status,visible,flush=True)
            assert visible[0] and resp.value.request.post_data_json["application_date"] == day
            if day == "2027-01-01":
                assert r.status_code == 422 and resp.value.status == 200
                partial = resp.value.json()
                assert partial["vri"]["market_price_rub_per_sqm"] == 254672
                assert "379-Р" in page.locator("#moTables").text_content()
                assert page.locator("#moPrice").input_value() == "254672"
                for key in ('social', 'balance', 'tep', 'density_sqm_per_ha'):
                    assert partial[key] == data[key]
                assert partial['physical_preview'] and partial['financial_summary'] is None
                assert page.evaluate("""()=>moPreviewOnly && moResult===null &&
                    document.querySelector('#moPreview .import-actions').style.display==='none' &&
                    document.getElementById('moTables').textContent.includes('Финансовые итоги')""")
                assert page.evaluate("""async()=>{
                    inputs.site_area_ha=1;
                    const old=JSON.stringify([inputs,tep]);
                    try{await applyNormativeTep(30000)}catch(e){
                     return e.message.includes('не подтверждено') && JSON.stringify([inputs,tep])===old
                    }
                    return false;
                }""")
                assert not visible[1] and 'не подтверждено' in visible[2]
                for where in ('inputs','request'):
                    payload=dict(inputs=dict(inp),tep=data['tep'],access_key=KEY)
                    (payload['inputs'] if where=='inputs' else payload)['application_date']=day
                    refused=client.post('/report/workbook',json=payload)
                    assert refused.status_code==422 and 'не подтверждено' in refused.text
                continue
            assert r.status_code == resp.value.status == 200 and visible[1]
            data=r.json()
            assert data['vri']['market_price_rub_per_sqm']==238052
            inp={**core.DEFAULT_INPUTS,**data['inputs'],'_mo_calc':data,'application_date':day}
            book=client.post('/report/workbook',json=dict(inputs=inp,tep=data['tep'],access_key=KEY))
            assert book.status_code==200 and book.content.startswith(b'PK')


def test_expiry_and_replay(monkeypatch):
    client = TestClient(core.app)
    monkeypatch.setattr(core, '_mo_calendar_day', lambda: date(2027, 1, 1))
    monkeypatch.setattr(core, '_MO_CALC_API_URL', '')
    req = dict(site_area_ha=1, district='Городской округ Мытищи')
    for day in [None, '2027-01-01', '2027-02-29', '2026-06-30', '2027-06-30']:
        params = {} if day is None else {'application_date': day}
        ref = client.get('/mo/reference', params=params)
        if day in (None, '2027-01-01', '2027-06-30'):
            assert ref.status_code == 200 and ref.json()["market_price"]["count"] == 56
            assert all(d["upks_land_residential"] is None for d in ref.json()["districts"])
        else:
            assert ref.status_code == 422
        for price in (0, 123456):
            assert client.post('/mo/calculate', json=dict(**req, **params, market_price_rub_per_sqm=price)).status_code == 422
    for day in ['2026-07-01', '2026-12-31']:
        params = dict(application_date=day)
        assert client.get('/mo/reference', params=params).status_code == 200
        vri = client.post('/mo/calculate', json=dict(**req, **params)).json()['vri']
        assert vri['application_date'] == day and vri['market_price_rub_per_sqm'] == 238052
        core._mo_check_saved_day({'_mo_calc': {'vri': vri}})
    with pytest.raises(core.HTTPException):
        core._mo_check_saved_day({'_mo_calc': {'vri': {}}, 'application_date': day})
    monkeypatch.setattr(core, '_mo_market_price_table', lambda: dict(period='2027', document='379-Р'))
    assert client.get('/mo/reference', params=params).status_code == 422


def test_resettlement_checks_each_valuation_day():
    rows = [dict(kind='resettlement', area_sqm=1, district='Мытищи', valuation_date=d)
            for d in ('2026-12-31', '2027-01-01')]
    with pytest.raises(core.HTTPException, match='не подтверждено'):
        core.mo_vri_benefit_estimate(dict(schema=1, rows=rows), {}, {})


def test_old_remote(monkeypatch):
    monkeypatch.setattr(core, '_MO_CALC_API_URL', 'https://example.invalid')
    monkeypatch.setattr(core, '_core_post', lambda *_: {'vri': {}})
    response = TestClient(core.app).post('/mo/calculate', json={'site_area_ha': 1, 'application_date':'2026-12-31'})
    assert response.status_code == 503


def test_preview_is_not_a_financial_model(monkeypatch):
    monkeypatch.setattr(core, '_MO_CALC_API_URL', '')
    monkeypatch.setattr(core, '_mo_calendar_day', lambda: date(2027, 1, 1))
    client = TestClient(core.app)
    body = dict(site_area_ha=1, district='Мытищи', scenario_contract=2,
                allow_physical_preview=True, market_price_rub_per_sqm=238052,
                vri_compensation_rub=1_000_000)
    assert client.post('/mo/calculate', json=dict(body, application_date='2027-02-29')).status_code == 422
    for day in (None, '2027-01-01'):
        r = client.post('/mo/calculate', json=dict(body, application_date=day))
        assert r.status_code == 200
        result = r.json()
        assert result['social']['apartments_sqm'] == 30000
        assert result['upks'] is None and result['financial_summary'] is None
        assert result['vri']['status'] == result['financial_status'] == 'не подтверждено'
        for k in ('market_price_rub_per_sqm', 'payment_used_mln', 'payment_used_rub',
                  'payment_before_compensation_rub', 'compensation_rub', 'upks_target'):
            assert result['vri'][k] is None
        assert result['inputs']['land_rights_cost_mln'] is None
        assert result['inputs']['mo_vri_compensation_mln'] is None
        for endpoint in ('/calculate','/calculate-phased','/report/workbook'):
            payload = dict(inputs=result['inputs'], tep=result['tep'], access_key=KEY)
            blocked = client.post(endpoint, json=payload)
            assert blocked.status_code == 422 and 'не подтверждено' in blocked.text, blocked.text[:150]


def test_preview_rejects_mixed_remote_money(monkeypatch):
    from copy import deepcopy
    monkeypatch.setattr(core, '_MO_CALC_API_URL', '')
    client = TestClient(core.app)
    body = dict(site_area_ha=1, application_date="2027-01-01", scenario_contract=2,
                allow_physical_preview=True)
    preview = client.post('/mo/calculate', json=body).json()
    monkeypatch.setattr(core, 'require_calc_access', lambda *a, **k: None)
    check = client.post('/mo/vri-compensation', json=dict(
        inputs=preview['inputs'], tep=preview['tep'],
        payment_before_compensation_rub=9000000, compensation_rub=2000000))
    assert check.status_code == 422 and 'не подтверждено' in check.text
    monkeypatch.setattr(core, '_MO_CALC_API_URL', 'https://example.invalid')
    for key, value in [('financial_summary', {'total': 0}), ('financial_status', 'ok'),
                       ('mo_vri_compensation_mln', 111), ('land_rights_cost_mln', 0)]:
        amended = deepcopy(preview)
        (amended if key.startswith('financial') else amended['inputs'])[key] = value
        monkeypatch.setattr(core, '_core_post', lambda *_: amended)
        assert client.post('/mo/calculate', json=body).status_code == 503


def test_preview_cannot_be_saved_as_project(monkeypatch):
    def no_forward(*args):
        pytest.fail("preview reached remote project store")
    monkeypatch.setattr(core, '_projects_forward', no_forward)
    payload = {'inputs': {'_mo_physical_preview': '2027-01-01'}, 'tep': {}}
    response = TestClient(core.app).post('/projects/save', json={'name': 'preview', 'payload': payload})
    assert response.status_code == 422 and 'не подтверждено' in response.text
    with pytest.raises(core.HTTPException, match='не подтверждено'):
        core.project_save(1, 'preview', payload)


@pytest.mark.parametrize('district,old,new', [
    ('Одинцовский городской округ', 223135, 232573),
    ('Городской округ Мытищи', 238052, 254672),
    ('Городской округ Красногорск', 251426, 262651),
    ('Городской округ Павловский Посад', 117028, 127819),
])
def test_price_edition_is_independent_of_land(monkeypatch, district, old, new):
    monkeypatch.setattr(core, '_MO_CALC_API_URL', '')
    client = TestClient(core.app)
    for day, expected, act in [('2026-12-31', old, '114-Р'), ('2027-01-01', new, '379-Р'),
                               ('2026-12-31', old, '114-Р')]:
        ref = client.get('/mo/reference', params={'application_date': day}).json()
        row = next(d for d in ref['districts'] if d['name'] == district)
        assert row['market_price_rub_per_sqm'] == expected
        result = client.post('/mo/calculate', json=dict(
            site_area_ha=1, application_date=day, district=district,
            allow_physical_preview=True, scenario_contract=2)).json()
        assert result['vri']['market_price_rub_per_sqm'] == expected
        assert act in result['vri']['market_price_document']
        if day == '2027-01-01':
            assert result['vri']['payment_used_rub'] is None
            assert result['financial_summary'] is None and result['upks'] is None


def test_january_unknown_manual_expired(monkeypatch):
    monkeypatch.setattr(core, '_MO_CALC_API_URL', '')
    client = TestClient(core.app)
    for district, day, manual in [('Неизвестный', '2027-01-01', 0),
                                  ('Одинцово', '2027-01-01', 555555),
                                  ('Мытищи', '2027-07-01', 0)]:
        vri = client.post('/mo/calculate', json=dict(
            site_area_ha=1, application_date=day, district=district,
            market_price_rub_per_sqm=manual, allow_physical_preview=True, scenario_contract=2)).json()['vri']
        assert vri['market_price_rub_per_sqm'] is None and not vri.get('market_price_document')
        if manual:
            assert vri['scenario_price_rub_per_sqm'] == manual
            assert vri['market_price_basis'] == 'ручной сценарий'


def test_preview_district_and_remote_identity(monkeypatch):
    client = TestClient(core.app)
    monkeypatch.setattr(core, '_MO_CALC_API_URL', '')
    cad = '50:17:0010901:426'
    parcel = dict(cadastral_number=cad, area_sqm=10000, address='Московская область, г. Одинцово')
    monkeypatch.setattr(core, '_mo_parcels_from_query', lambda *_: ([parcel.copy()], []))
    monkeypatch.setattr(core, 'land_restrictions', lambda *_: None)
    body = dict(query=cad, application_date='2027-01-01', scenario_contract=2,
                allow_physical_preview=True)
    def calc(**extra):
        return client.post('/mo/calculate', json={**body, **extra})
    assert calc().json()['vri']['market_price_rub_per_sqm'] == 232573
    parcel['address'] = 'Московская область, Павлово-Посадский городской округ'
    stale = calc(district='Мытищи').json()
    assert stale['vri']['market_price_rub_per_sqm'] is None
    assert 'округа не совпадают' in stale['warnings'][0]
    assert stale['social']['apartments_sqm'] == 30000
    result = calc().json()
    assert result['vri']['market_price_rub_per_sqm'] == 127819
    monkeypatch.setattr(core, '_MO_CALC_API_URL', 'https://example.invalid')
    monkeypatch.setattr(core, '_core_post', lambda *_: result)
    assert calc().status_code == 200
    assert calc(query='50:12:0100131:497').status_code == 503
    result['territory']['cadastral_numbers'] = ['50:12:0100131:497']
    assert calc().status_code == 503


def test_future_volume_cannot_replace_undated_december(monkeypatch):
    monkeypatch.setattr(core, '_MO_CALC_API_URL', '')
    monkeypatch.setattr(core, '_mo_calendar_day', lambda: date(2026, 12, 31))
    monkeypatch.setattr(core, '_mo_market_price_table', lambda: core._mo_379_table('2027-01-01'))
    client = TestClient(core.app)
    assert client.get('/mo/reference').status_code == 422
    assert client.post('/mo/calculate', json=dict(site_area_ha=1, district='Мытищи')).status_code == 422
