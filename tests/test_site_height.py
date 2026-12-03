"""Readonly geometry, evidence boundaries, safe selection and shared job storage."""
import copy

import pytest
from fastapi.testclient import TestClient

import main as wrapper
import developaid_site_height as h

core = wrapper.core


def project(**values):
    inputs = copy.deepcopy(core.DEFAULT_INPUTS)
    inputs.update(site_area_ha=8, residential_storeys_typical=0, max_storeys_allowed=0,
                  building_footprint_sqm=0, site_coverage_max_pct=0)
    inputs.update(values)
    return {'inputs': inputs, 'tep': copy.deepcopy(core.TEP_DEFAULT),
            'phasing': {'enabled': True, 'phase_count': 3,
                        'phases': [{'name': 'One'}, {'name': 'Two'}, {'name': 'Three'}]},
            'candidates': [0, 4, 12, 18]}


def test_native_assessment_is_readonly_and_never_calls_finance_or_platon(monkeypatch):
    payload = project(); before = copy.deepcopy(payload)
    for name in ('calculate', 'calculate_phased', 'site_massing_plan_lookup', '_openai_responses_request', 'land_screening'):
        monkeypatch.setattr(core, name, lambda *a, **k: pytest.fail('readonly assessment called a side-effect owner'))
    result = core.site_height_assessment(h.normalize_request(payload))
    assert payload == before
    assert result['financial_calculation'] is False and result['permission'] == 'not_assessed'
    assert result['legal_context']['limits'] == {'max_floors': None, 'max_height_m': None}
    assert result['legal_context']['status'] == 'unknown'
    for case in result['cases']:
        assert case['permission'] == 'not_assessed'
        if case['selected_variant']:
            assert case['variants'][case['selected_variant']]['checks_pass'] is True
        if not case['target_met']:assert not case['can_apply']


@pytest.mark.parametrize('spot', [5000, 9000])
def test_explicit_footprint_and_manual_origin_survive_every_height(spot):
    p = project(building_footprint_sqm=spot, _field_origin={'building_footprint_sqm': 'manual'})
    before = copy.deepcopy(p)
    result = core.site_height_assessment(h.normalize_request(p))
    assert p == before and result['manual_footprint_sqm'] == spot
    assert all(c['footprint_origin'] == 'manual' and c['footprint_sqm'] == spot for c in result['cases'])
    assert all(not c['can_apply'] for c in result['cases'] if not c['target_met'])


def test_gap_failure_never_outranks_a_passing_variant_or_reaches_platon():
    good = {'metrics': {'checks_pass': True, 'unplaced': 0, 'empty_share': .3, 'reach_m': 200}}
    bad = {'metrics': {'checks_pass': False, 'unplaced': 0, 'empty_share': 0, 'reach_m': 10}}
    v = {'perimeter': good, 'mixed': bad}
    assert core.massing_variant_pick(v) == 'perimeter'
    assert core.massing_variant_check(v, 'mixed') is not None
    assert core.massing_variant_check(v, 'perimeter') is None
    assert 'встаёт меньше домов' in core.massing_variant_check({
        'perimeter': {'metrics': {'unplaced': 0}}, 'mixed': {'metrics': {'unplaced': 1}}}, 'mixed')


def test_verified_limits_require_matching_scope_document_and_both_units():
    scope = {'cadastral_numbers': ['50:00:0000000:1'], 'geometry_sha256': 'a' * 64, 'geometry_basis': 'mapped_merc'}
    c = {'verification': 'verified', 'scope': {**scope, 'complete': True},
         'source': {'kind': 'gpzu', 'url': 'https://official.example/document', 'edition': '1', 'date': '2026-01-01'},
         'limits': {'max_floors': 4, 'max_height_m': 16}, 'unknowns': [], 'conflicts': []}
    assert core._site_height_verified_limits(c, scope) == {'max_floors': 4, 'max_height_m': 16}
    for path, value in [(('scope', 'complete'), False), (('scope', 'geometry_sha256'), 'b' * 64),
                        (('source', 'edition'), ''), (('source', 'date'), ''), (('source', 'url'), 'javascript:x'),
                        (('limits', 'max_height_m'), None), (('limits', 'max_floors'), None)]:
        broken = copy.deepcopy(c); broken[path[0]][path[1]] = value
        assert core._site_height_verified_limits(broken, scope) is None


def test_lph_and_vri_change_cannot_grant_permission_or_four_floor_cap():
    x = {'vri_required': True, '_land_lookup': {'results': [
        {'cadastral_number': '50:00:0000000:1', 'permitted_use': 'Для личного подсобного хозяйства'}]}}
    c = core.site_height_legal_context(x, {'site_cadastral_numbers': ['50:00:0000000:1'], 'site_rings_merc': []})
    assert c['permission'] == 'not_assessed' and c['limits']['max_floors'] is None
    assert c['risks'] and c['unknowns']


def test_source_bound_floor_and_metre_limits_reject_taller_realized_geometry():
    p = project(); p['candidates'] = [12]
    p['inputs']['_land_lookup'] = {'results': [{'found': True, 'cadastral_number': '50:00:0000000:1',
        'contour_merc': [[[4180000,7500000],[4180500,7500000],[4180500,7500500],[4180000,7500500]]]}]}
    req = h.normalize_request(p); result = core.site_height_assessment(req)
    c = {'verification': 'verified', 'scope': {**result['scope'], 'complete': True},
         'source': {'kind': 'gpzu', 'url': 'https://official.example/document', 'edition': '1', 'date': '2026-01-01'},
         'limits': {'max_floors': 100, 'max_height_m': 1}, 'unknowns': [], 'conflicts': []}
    limited = core.site_height_assessment(req, verified_context=c)
    assert 'applied_document_limits' in limited['legal_context']
    assert not limited['cases'][0]['can_apply'] and 'подтверждённый' in limited['cases'][0]['reason']
    c['limits'] = {'max_floors': 1, 'max_height_m': 1000}
    assert not core.site_height_assessment(req, verified_context=c)['cases'][0]['can_apply']
    c['scope']['geometry_sha256'] = 'b' * 64
    assert 'applied_document_limits' not in core.site_height_assessment(req, verified_context=c)['legal_context']


class Deferred:
    def submit(self, fn, *args):self.job = (fn, args)
    def run(self):self.job[0](*self.job[1])


def test_disk_jobs_are_bounded_deduplicated_and_shared_between_workers(tmp_path):
    executor = Deferred(); calls = []
    a = h.Service(tmp_path, lambda p: calls.append(p) or {'cases': [], 'permission': 'not_assessed'}, executor=executor)
    b = h.Service(tmp_path, lambda p: pytest.fail('second worker duplicated a job'), executor=Deferred())
    p = project(); first = a.build(p)
    assert first['status'] == 'pending' and b.build(p)['key'] == first['key']
    executor.run()
    assert b.poll(first['key'])['status'] == 'ready' and len(calls) == 1
    assert b.build(p)['key'] == first['key']
    assert not list(tmp_path.glob('source-*.json'))


def test_public_route_rejects_self_attested_law_and_large_or_bad_requests(tmp_path, monkeypatch):
    service = h.Service(tmp_path, lambda p: {'cases': []}, executor=Deferred())
    monkeypatch.setattr(core, '_site_height_service', lambda: service)
    client = TestClient(core.app)
    p = project(); p['legal_context'] = {'verification': 'verified', 'limits': {'max_floors': 90}}
    assert client.post('/site-massing/heights/build', json=p).status_code == 400
    assert client.post('/site-massing/heights/build', content=b'x' * (h.MAX_REQUEST_BYTES + 1)).status_code == 413
    assert client.post('/site-massing/heights/build', content=b'{').status_code == 400
    assert client.get('/site-massing/heights/invalid').status_code == 400
    assert client.post('/site-massing/heights/build', json=project()).status_code == 200


def test_native_route_initializes_its_own_shared_job_store(tmp_path, monkeypatch):
    import time

    monkeypatch.setenv('DEVELOPAID_DATA_DIR', str(tmp_path))
    monkeypatch.setattr(core, '_SITE_HEIGHT_SERVICE', None)
    monkeypatch.setattr(core, 'site_height_assessment', lambda payload: {'cases': [], 'financial_calculation': False})
    payload = project(); before = copy.deepcopy(payload)
    client = TestClient(core.app)
    try:
        response = client.post('/site-massing/heights/build', json=payload)
        assert response.status_code == 200 and response.headers['content-type'].startswith('application/json')
        key = response.json()['key']
        service = core._site_height_service()
        assert service.directory == tmp_path / 'site-height'
        deadline = time.monotonic() + 5
        while True:
            answer = client.get('/site-massing/heights/' + key)
            assert answer.status_code == 200
            if answer.json()['status'] != 'pending':break
            assert time.monotonic() < deadline
            time.sleep(.01)
        assert answer.json()['status'] == 'ready'
        assert answer.json()['result']['financial_calculation'] is False
        assert payload == before
    finally:
        if core._SITE_HEIGHT_SERVICE is not None:
            core._SITE_HEIGHT_SERVICE.executor.shutdown(wait=True)


@pytest.mark.parametrize('field,value', [('candidates', [1]*9), ('candidates', [61]), ('candidates', [True]),
                                        ('candidates', [4.1]), ('candidates', ['NaN'])])
def test_admission_bounds_candidates(field, value):
    p = project();p[field] = value
    with pytest.raises(h.SunlightProblem):h.normalize_request(p)
