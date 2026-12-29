import json
import io
import zipfile
from test_private_layouts import package
import developaid_layouts as api
import pytest


def multi(mapping=None):
    with zipfile.ZipFile(io.BytesIO(package())) as z:
        c = json.loads(z.read('catalog.json'))
    a = c['floors']['01'][0]
    c.update(buildings=[1, 2], floorBuildings=mapping if mapping is not None else {'1-01': 1, '2-01': 2},
             floors={f'{b}-01': [dict(a, id=f'apt-{b}', floor=f'{b}-01')] for b in (1, 2)},
             floorFiles={f'{b}-01': 'floor.svg' for b in (1, 2)})
    return package(extras={'catalog.json': json.dumps(c).encode()})


def test_two_buildings_same_floor(tmp_path, monkeypatch):
    monkeypatch.setenv('DEVELOPAID_LAYOUTS_DATA_DIR', str(tmp_path))
    result = api.activate(multi())
    assert result['floors'] == result['apartments'] == 2
    a, c = api._palette_context(result['sha256'], '1')
    b, d = api._palette_context(result['sha256'], '2')
    assert a != b
    assert list(c['floors']) == ['1-01']
    assert list(d['floors']) == ['2-01']
    with pytest.raises(ValueError):
        api._palette_context(result['sha256'], '3')


@pytest.mark.parametrize('mapping', [{}, {'1-01': 2, '2-01': 1}, {'1-01': True, '2-01': 2}])
def test_invalid_building_mapping(mapping):
    with pytest.raises(ValueError):
        api._validate_zip(multi(mapping))


def test_local_clipping_only():
    raw = b'<svg xmlns="http://www.w3.org/2000/svg"><defs><clipPath id="crop1"><path d="M0 0Z"/></clipPath></defs><g clip-path="url(#crop1)"/></svg>'
    api._svg_safe(raw)
    for target in (b'#crop2', b'https://example.org/#crop1', b'data:foo', b'javascript:x'):
        with pytest.raises(ValueError):
            api._svg_safe(raw.replace(b'#crop1', target))


@pytest.mark.parametrize('extra', [
    '<g id="crop1"/>', '<path id="crop1" d="M0 0Z"/>',
    '<script/>', '<g onclick="invalid"/>', '<foreignObject/>',
    '<g href="https://example.invalid/"/>', '<path fill="url(https://example.invalid/)"/>',
    '<path stroke="url(#crop1)"/>', '<g style="fill:url(#crop1)"/>',
    '<g clip-path="url(#crop1) none"/>', '<g fill="bad\\\\value"/>',
    '<clipPath id="crop1"><path d="M1 1Z"/></clipPath>',
    '<clipPath id="crop2"><g/></clipPath>',
])
def test_reject_ambiguous_or_active_svg(extra):
    data = ('<svg xmlns="http://www.w3.org/2000/svg"><defs>'
            '<clipPath id="crop1"><path d="M0 0Z"/></clipPath></defs>'
            + extra + '<g clip-path="url(#crop1)"/></svg>')
    with pytest.raises(ValueError):
        api._svg_safe(data.encode())


def test_svg_encoding_and_processing_instructions():
    data = '<svg xmlns="http://www.w3.org/2000/svg"/>'
    api._svg_safe(data.encode('utf-8-sig'))
    for raw in (data.encode('utf-16'), ('<?xml-stylesheet href="example.css"?>'+data).encode()):
        with pytest.raises(ValueError):
            api._svg_safe(raw)


def test_clip_definitions_survive_object_replacement(tmp_path, monkeypatch):
    monkeypatch.setenv('DEVELOPAID_LAYOUTS_DATA_DIR', str(tmp_path))
    with zipfile.ZipFile(io.BytesIO(package())) as z:
        base = z.read('apt.svg')
        library = json.loads(z.read('furniture.json'))
    defs = b'<defs><clipPath id="crop1"><path d="M0 0H1V1Z"/></clipPath></defs>'
    block = b'<g id="test-furniture"><g clip-path="url(#crop1)"><rect width="1" height="1"/></g></g>'
    svg = base.replace(b'<g id="test-furniture"/>', block)
    safe = svg.replace(b'<g id="Floor">', defs + b'<g id="Floor">')
    nested = svg.replace(block, block.replace(b'<g clip-path', defs + b'<g clip-path'))
    api.activate(package(extras={'floor.svg': safe, 'apt.svg': safe}))
    pointer = tmp_path / 'active.json'
    active = pointer.read_bytes()
    library[0]['svg'] = safe.decode()
    for extra in ({'floor.svg': nested, 'apt.svg': nested},
                  {'furniture.json': json.dumps(library).encode()}):
        with pytest.raises(ValueError):
            api.activate(package(extras=extra))
        assert pointer.read_bytes() == active
