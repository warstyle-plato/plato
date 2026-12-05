"""An alternate OSM transport must preserve topology, unknowns and source bounds."""
import ast
import io
import math
import ssl
from functools import lru_cache
from types import SimpleNamespace
import urllib.error
import urllib.parse

import pytest

import developaid_site_osm_map as m
import developaid_site_sunlight as s
from tests.engine_source import engine_source
from tests.test_site_sunlight import payload


def xml(body):
    return ('<osm version="0.6">'+body+'</osm>').encode()


NODES = ''.join(f'<node id="{i}" lon="{lon}" lat="{lat}"/>' for i, (lon, lat) in enumerate([
    (37.6002, 55.7502), (37.6008, 55.7502), (37.6008, 55.7508), (37.6002, 55.7508),
    (37.6004, 55.7504), (37.6006, 55.7504), (37.6006, 55.7506), (37.6004, 55.7506)], 1))


def way(ident=10, refs=(1, 2, 3, 4, 1), tags='<tag k="building" v="yes"/>'):
    return f'<way id="{ident}">' + ''.join(f'<nd ref="{r}"/>' for r in refs) + tags + '</way>'


def relation(inner=11, role='inner'):
    return ('<relation id="20"><member type="way" ref="10" role="outer"/>'
            f'<member type="way" ref="{inner}" role="{role}"/>'
            '<tag k="type" v="multipolygon"/><tag k="building" v="yes"/></relation>')


def normalized(data):
    return s.normalize_osm(m.parse_map(data), s.normalize_request(payload())['site'])


def test_official_map_keeps_real_height_estimated_height_and_missing_height_distinct():
    data = xml(NODES + way(tags='<tag k="building" v="yes"/><tag k="height" v="21"/>') +
               way(11, tags='<tag k="building" v="yes"/><tag k="building:levels" v="4"/>') + way(12))
    bs = normalized(data)['buildings']
    assert [(b['height_m'], b['height_estimated']) for b in bs] == [(21, False), (12, True), (None, False)]
    assert normalized(data)['complete'] is False


def test_unrelated_roads_and_explicit_nonbuildings_do_not_use_the_building_limit():
    data = xml(NODES + way(1, tags='<tag k="highway" v="service"/>') +
               way(2, tags='<tag k="building" v="no"/>') + way(3))
    assert [b['id'] for b in normalized(data)['buildings']] == ['osm:way:3']


@pytest.mark.parametrize('refs', [(1, 2, 3, 4), (1, 2, 99, 4, 1)])
def test_missing_nodes_or_unclosed_ways_are_never_bridged_or_closed(refs):
    assert normalized(xml(NODES + way(refs=refs)))['buildings'] == []


def test_multipolygon_hole_is_preserved_and_tagged_outer_way_is_not_a_second_building():
    bs = normalized(xml(NODES + way() + way(11, (5, 6, 7, 8, 5), tags='') + relation()))['buildings']
    assert len(bs) == 1 and bs[0]['id'] == 'osm:relation:20'
    assert len(bs[0]['polygons']) == 1 and len(bs[0]['polygons'][0]['holes']) == 1
    center = s.lonlat_to_mercator(37.6005, 55.7505)
    site = s.normalize_request(payload())['site']
    local = [(center[i]-site['origin_merc'][i])*site['meters_per_merc'] for i in range(2)]
    assert not s.point_in_rings(local, bs[0]['rings'])


@pytest.mark.parametrize('extra', [relation(inner=99), relation(role='unrecognized')])
def test_incomplete_or_ambiguous_relation_cannot_publish_its_outer_without_the_hole(extra):
    assert normalized(xml(NODES + way() + way(11, (5, 6, 7, 8, 5), tags='') + extra))['buildings'] == []


def test_objects_still_pass_the_existing_500m_spatial_check():
    data = xml(NODES.replace('37.600', '38.600') + way())
    assert normalized(data)['buildings'] == []


@pytest.mark.parametrize('data', [b'<!DOCTYPE osm [<!ENTITY x "a">]><osm/>',
    b'<html/>', b'<osm><a><b><c><d/></c></b></a></osm>',
    xml('<node id="1" lon="37" lat="55"/><node id="1" lon="38" lat="56"/>'),
    b'\xff\xfe<\x00o\x00s\x00m\x00/\x00>\x00', b'<osm>'])
def test_malformed_or_ambiguous_xml_is_rejected(data):
    with pytest.raises(m.MapProblem):
        m.parse_map(data)


def test_parser_byte_cap_is_checked_before_xml_parsing(monkeypatch):
    monkeypatch.setattr(m.ET, 'iterparse', lambda *a, **k: pytest.fail('oversize parsed'))
    with pytest.raises(m.MapProblem):
        m.parse_map(b' '*(m.MAX_BYTES+1))


def test_point_budget_does_not_truncate_a_ring(monkeypatch):
    monkeypatch.setattr(s, 'MAX_SOURCE_POINTS', 4)
    result = m.parse_map(xml(NODES + way()))
    assert result['map_api_limited'] and result['elements'][0]['geometry'] == []


def test_object_budget_keeps_overflow_evidence(monkeypatch):
    monkeypatch.setattr(s, 'MAX_SOURCE_OBJECTS', 1)
    result = m.parse_map(xml(NODES + way(1) + way(2) + way(3)))
    assert len(result['elements']) == 2 and result['map_api_limited']


@pytest.mark.parametrize('bounds', [(math.nan, 55, 38, 56), (True, 55, 38, 56),
                                  (38, 55, 37, 56), (37, 55, 38, 56), ('37', 55, 38, 56)])
def test_map_url_accepts_only_small_finite_numeric_bounds(bounds):
    with pytest.raises(m.MapProblem):
        m.map_url(bounds)


def test_map_url_uses_only_the_official_fixed_https_origin():
    url = urllib.parse.urlsplit(m.map_url((37.60, 55.75, 37.61, 55.76)))
    assert (url.scheme, url.netloc, url.path) == ('https', 'api.openstreetmap.org', '/api/0.6/map')
    assert set(urllib.parse.parse_qs(url.query)) == {'bbox'}


@lru_cache(maxsize=1)
def engine_function():
    tree = ast.parse(engine_source())
    fn = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == '_site_sunlight_osm')
    return compile(ast.Module(body=[fn], type_ignores=[]), '<native-sunlight-osm>', 'exec')


class HTTPProblem(Exception):
    def __init__(self, status, detail='OWNED provider failure'):
        self.status_code, self.detail = status, detail


def run_engine(fetch, clock=lambda: 0):
    ns = {'urllib': SimpleNamespace(parse=urllib.parse), 'HTTPException': HTTPProblem,
          '_land_fetch_json': fetch, 'time': SimpleNamespace(monotonic=clock), 'USER_AGENT': 'OWNED'}
    exec(engine_function(), ns)
    return ns['_site_sunlight_osm']((37.60, 55.75, 37.61, 55.76))


def test_native_adapter_falls_back_once_on_502_with_the_remaining_original_budget(monkeypatch):
    calls = []
    def failure(*args, **kwargs):
        calls.append(kwargs)
        raise HTTPProblem(502)
    monkeypatch.setattr(m, 'fetch_map', lambda bounds, **kwargs: {'approved': bounds, **kwargs})
    ticks = iter([100, 103])
    result = run_engine(failure, lambda: next(ticks))
    assert len(calls) == 1 and calls[0]['timeout'] == 32
    assert result['deadline'] == 132 and result['user_agent'] == 'OWNED'


@pytest.mark.parametrize('status', [400, 401, 403, 404, 429])
def test_native_adapter_does_not_retry_access_or_rate_limit_refusals(monkeypatch, status):
    monkeypatch.setattr(m, 'fetch_map', lambda *a, **k: pytest.fail('access refusal retried'))
    def failure(*args, **kwargs):
        raise HTTPProblem(status)
    with pytest.raises(HTTPProblem) as failure_result:
        run_engine(failure)
    assert failure_result.value.status_code == status


def test_native_adapter_preserves_a_successful_empty_overpass_response(monkeypatch):
    monkeypatch.setattr(m, 'fetch_map', lambda *a, **k: pytest.fail('empty response retried'))
    assert run_engine(lambda *a, **k: {'elements': []}) == {'elements': []}


def test_native_adapter_does_not_extend_an_exhausted_network_budget(monkeypatch):
    monkeypatch.setattr(m, 'fetch_map', lambda *a, **k: pytest.fail('deadline extended'))
    ticks = iter([0, 33])
    def failure(*args, **kwargs):
        raise HTTPProblem(502)
    with pytest.raises(HTTPProblem):
        run_engine(failure, lambda: next(ticks))


def test_transport_does_not_follow_redirects():
    assert m._NoRedirect().redirect_request(None, None, 302, '', {}, 'https://other.invalid/') is None


def test_conflicting_source_tags_are_not_silently_overwritten():
    with pytest.raises(m.MapProblem):
        m.parse_map(xml(NODES + way(tags='<tag k="building" v="yes"/>'
            '<tag k="height" v="10"/><tag k="height" v="20"/>')))


class Response:
    status = 200
    def __init__(self, data):
        self.body = io.BytesIO(data)
        self.timeouts = []
        self.fp = SimpleNamespace(raw=SimpleNamespace(_sock=SimpleNamespace(settimeout=self.timeouts.append)))
    def __enter__(self):
        return self
    def __exit__(self, *args):
        self.body.close()
    def read1(self, size):
        return self.body.read(size)


def install_transport(monkeypatch, response, *, clock=lambda: 0):
    seen = []
    def open_owned(request, timeout):
        seen.append((request, timeout))
        if isinstance(response, Exception):
            raise response
        return response
    import trusted_roots
    monkeypatch.setattr(trusted_roots, 'trust_context', lambda: None)
    monkeypatch.setattr(m, 'time', SimpleNamespace(monotonic=clock))
    monkeypatch.setattr(m.urllib.request, 'build_opener', lambda *args: SimpleNamespace(open=open_owned))
    return seen


def test_transport_uses_one_request_and_closes_the_stream(monkeypatch):
    response = Response(xml(NODES + way()))
    seen = install_transport(monkeypatch, response)
    result = m.fetch_map((37.60, 55.75, 37.61, 55.76), deadline=12, user_agent='OWNED')
    assert len(result['elements']) == 1 and len(seen) == 1 and seen[0][1] == 12
    assert seen[0][0].full_url.startswith('https://api.openstreetmap.org/api/0.6/map?')
    assert not any('authorization' in name.lower() for name, _ in seen[0][0].header_items())
    assert response.body.closed and response.timeouts


def test_transport_stops_at_byte_cap_and_closes_the_stream(monkeypatch):
    monkeypatch.setattr(m, 'MAX_BYTES', 16)
    response = Response(b'x'*17)
    install_transport(monkeypatch, response)
    with pytest.raises(m.MapProblem):
        m.fetch_map((37.60, 55.75, 37.61, 55.76), deadline=12, user_agent='OWNED')
    assert response.body.closed


def test_transport_stops_at_the_original_deadline(monkeypatch):
    ticks = iter([0, 0, 13])
    response = Response(b'<osm/>')
    install_transport(monkeypatch, response, clock=lambda: next(ticks))
    with pytest.raises(m.MapProblem):
        m.fetch_map((37.60, 55.75, 37.61, 55.76), deadline=12, user_agent='OWNED')
    assert response.body.closed


@pytest.mark.parametrize('status', [302, 403, 429, 502])
def test_http_errors_are_closed_without_retry(monkeypatch, status):
    body = io.BytesIO(b'provider failure')
    error = urllib.error.HTTPError('https://api.openstreetmap.org/', status, 'failure', {}, body)
    seen = install_transport(monkeypatch, error)
    with pytest.raises(m.MapProblem, match=str(status)):
        m.fetch_map((37.60, 55.75, 37.61, 55.76), deadline=12, user_agent='OWNED')
    assert len(seen) == 1 and body.closed


def test_transport_uses_the_shared_verified_tls_context(monkeypatch):
    response = Response(xml(NODES + way()))
    install_transport(monkeypatch, response)
    import trusted_roots
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    monkeypatch.setattr(trusted_roots, 'trust_context', lambda: context)
    original = urllib.request.HTTPSHandler
    seen = []
    def handler(*args, **kwargs):
        seen.append(kwargs.get('context'))
        return original(*args, **kwargs)
    monkeypatch.setattr(m.urllib.request, 'HTTPSHandler', handler)
    m.fetch_map((37.60, 55.75, 37.61, 55.76), deadline=12, user_agent='OWNED')
    assert seen == [context] and context.check_hostname and context.verify_mode == ssl.CERT_REQUIRED


def test_previous_adapter_result_is_not_reused_or_deleted(tmp_path):
    service = s.Service(tmp_path, lambda _: {}, clock=lambda: 1000)
    key = 'a'*40
    path = tmp_path / ('job-'+key+'.json')
    service._write(path, {'key': key, 'schema': 'site-sunlight-v2', 'status': 'ready',
                         'created_at': 999, 'cache_until': 2000, 'result': {'old_source': True}})
    before = path.read_bytes()
    with pytest.raises(s.SunlightProblem) as failure:
        service.poll(key)
    assert failure.value.status == 404 and path.read_bytes() == before
