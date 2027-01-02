"""Private apartment layout editor. No engine calculations or project writes.

The repository contains only the UI and transport; project geometry lives in
an administrator-imported immutable data package on the existing data volume.
This section deliberately does NOT accept report/demo/shared tokens.
"""
from __future__ import annotations

import hashlib
import fcntl
from contextlib import contextmanager
import hmac
import io
import json
import math
from collections import Counter
from datetime import datetime, timezone
import os
import re
import tempfile
import zipfile
from html import escape
from pathlib import Path
from urllib.parse import parse_qs, urlsplit
from xml.etree import ElementTree as ET

from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, Response
from market_search import cabinet

BASE = '/cabinet/layouts'
UI = Path(__file__).resolve().parent / 'layouts_editor_ui'
_STORE = Path(__file__).resolve().parent / 'data' / 'layouts'
MAX_ZIP = 40 * 1024 * 1024
MAX_TOTAL = 150 * 1024 * 1024
MAX_FILE = 8 * 1024 * 1024
MAX_MEMBERS = 500
NAME = re.compile(r'[A-Za-z0-9][A-Za-z0-9._-]{0,99}\.(?:json|svg|dxf|ttf|txt)\Z')
DIGEST = re.compile(r'[0-9a-f]{64}\Z')
REQUIRED = {'catalog.json', 'furniture.json', 'label-glyphs.json', 'Montserrat-Regular.ttf', 'OFL.txt'}
TYPES = {'.json': 'application/json', '.svg': 'image/svg+xml', '.dxf': 'application/dxf',
         '.ttf': 'font/ttf', '.txt': 'text/plain'}
PRIVATE = {
    'Cache-Control': 'private, no-store, max-age=0, must-revalidate',
    'Pragma': 'no-cache', 'X-Content-Type-Options': 'nosniff',
    'Referrer-Policy': 'no-referrer', 'X-Frame-Options': 'DENY',
    'Content-Security-Policy': "default-src 'none'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
                               "img-src 'self' data: blob:; font-src 'self'; connect-src 'self'; "
                               "frame-ancestors 'none'; base-uri 'none'; form-action 'self'; object-src 'none'",
}
SVG_NS = 'http://www.w3.org/2000/svg'
SVG_ELEMENTS = {'defs', 'clipPath', 'svg', 'g', 'path', 'line', 'polyline', 'rect', 'text', 'polygon', 'circle'}
SVG_ATTRIBUTES = {'d', 'style', 'x1', 'y1', 'x2', 'y2', 'fill', 'transform', 'id', 'y', 'points',
                  'width', 'height', 'x', 'rx', 'font-size', 'stroke-width', 'stroke', 'data-area',
                  'stroke-linejoin', 'stroke-linecap', 'cx', 'cy', 'r', 'viewBox', 'font-family',
                  'text-anchor', 'fill-rule'}
STYLES = {'fill', 'stroke', 'stroke-width', 'stroke-miterlimit'}
SAFE_STYLE = re.compile(r'(?:(?:#[0-9a-fA-F]{3,8})|(?:none)|(?:[-+0-9.]+))\Z')


def storage_dir() -> Path:
    # Native production mounts $ROOT/data:/app/data. Nothing is in public assets.
    return Path(os.getenv('DEVELOPAID_LAYOUTS_DATA_DIR') or _STORE)


def sha(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def _svg_safe(raw: bytes, *, template: bool = False) -> None:
    # The XML parser and the editor must see the same UTF-8 document.
    try:
        document = raw.decode('utf-8-sig')
    except UnicodeDecodeError as exc:
        raise ValueError('SVG должен быть в UTF-8') from exc
    if '\x00' in document or re.search(r'<\?(?!xml(?:\s|\?>))', document, re.I):
        raise ValueError('Недопустимая инструкция XML')
    if re.search(rb'<!\s*(?:DOCTYPE|ENTITY)', raw, re.I):
        raise ValueError('Недопустимое XML-объявление')
    try:
        root = ET.fromstring(document)
    except ET.ParseError as exc:
        raise ValueError('Повреждённый SVG') from exc
    ns = '{' + SVG_NS + '}'
    crops = set()
    # Floor edits replace furniture subtrees and strip IDs from cloned templates.
    # A shared clip must outlive any individual object, including its deletion.
    stable_clips = set(root.findall(ns + 'defs/' + ns + 'clipPath'))
    for clip in root.iter(ns + 'clipPath'):
        if template or clip not in stable_clips:
            raise ValueError('Контур обрезки должен быть в корневом defs плана')
        key = clip.get('id', '')
        if (not re.fullmatch(r'crop[0-9]{1,8}', key) or key in crops or len(clip) != 1
                or clip[0].tag != ns + 'path' or set(clip[0].attrib) != {'d'}):
            raise ValueError('Неверный контур обрезки')
        crops.add(key)
    for element in root.iter():
        if element.get('id') in crops and element.tag != ns + 'clipPath':
            raise ValueError('Неоднозначный идентификатор обрезки')
        prefix = '{' + SVG_NS + '}'
        if not isinstance(element.tag, str) or not element.tag.startswith(prefix) or element.tag[len(prefix):] not in SVG_ELEMENTS:
            raise ValueError('Недопустимый элемент SVG')
        for name, value in element.attrib.items():
            if name == 'clip-path' and element.tag == ns + 'g':
                match = re.fullmatch(r'url\(#(crop[0-9]{1,8})\)', value)
                if match and match[1] in crops:
                    continue
            if name in {'fill', 'stroke', 'font-family'} and ('\\' in value or '/*' in value):
                raise ValueError('Недопустимое значение SVG')
            if name not in SVG_ATTRIBUTES or re.search(r'url\s*\(|javascript\s*:|data\s*:|@import', value, re.I):
                raise ValueError('Недопустимый атрибут SVG')
            if name == 'style':
                for item in value.split(';'):
                    if not item.strip():
                        continue
                    k, sep, v = item.partition(':')
                    if not sep or k.strip() not in STYLES or not SAFE_STYLE.fullmatch(v.strip()):
                        raise ValueError('Недопустимый стиль SVG')


def _finite(value) -> bool:
    try:
        return type(value) in (int, float) and math.isfinite(value)
    except OverflowError:
        return False


def _positive(value) -> bool:
    return _finite(value) and value > 0


def _text(value) -> bool:
    return isinstance(value, str) and bool(value.strip())


def _area(value) -> bool:
    try:
        return isinstance(value, str) and _positive(float(value.replace(',', '.')))
    except ValueError:
        return False


def _drawing(raw: bytes) -> tuple[ET.Element, dict, list[float]]:
    _svg_safe(raw)
    root = ET.fromstring(raw)
    prefix = '{' + SVG_NS + '}'
    if root.tag != prefix + 'svg':
        raise ValueError('Ожидается корневой SVG')
    groups = {}
    seen = set()
    for element in root.iter():
        id_ = element.get('id')
        if id_ is not None:
            if id_ in seen:
                raise ValueError('Повторяющийся идентификатор SVG')
            seen.add(id_)
    for element in root:
        if element.tag == prefix + 'g' and element.get('id'):
            groups[element.get('id')] = element
    if not {'Floor','Furniture','Labels'} <= groups.keys():
        raise ValueError('Нет обязательных слоёв SVG')
    if not len(groups['Floor']) or any(e.tag != prefix+'path' or not _text(e.get('d')) for e in groups['Floor']):
        raise ValueError('Нет контура плана')
    try:
        vb = [float(x) for x in root.get('viewBox','').replace(',', ' ').split()]
    except ValueError as exc:
        raise ValueError('Неверные границы SVG') from exc
    if len(vb) != 4 or not all(_finite(x) for x in vb) or not all(_positive(x) for x in vb[2:]):
        raise ValueError('Неверные границы SVG')
    return root, groups, vb


HEX_HANDLE = re.compile(r'[0-9A-Fa-f]{1,16}\Z')


def _dxf_handle(value):
    if not isinstance(value, str) or not HEX_HANDLE.fullmatch(value):
        raise ValueError('Неверный дескриптор DXF')
    return int(value,16)


def _validate_dxf(apt: dict, objects: dict, raw: bytes) -> None:
    """Check exact editable ENTITIES records, not just integer offset bounds."""
    keys=('endEntities','handseed','nextHandle')
    if any(type(apt.get(k)) is not int or apt[k]<0 for k in keys):
        raise ValueError('Нет служебных данных DXF')
    owner = _dxf_handle(apt.get('owner'))
    # Same LF-based position convention as patchDXF in app.js.
    lines=raw.decode('utf-8').rstrip().split('\n')
    if len(lines)%2 or len(lines)<4:
        raise ValueError('Неполные пары DXF')
    try:
        pairs=[(int(lines[i].strip()),lines[i+1].strip()) for i in range(0,len(lines),2)]
    except ValueError as exc:
        raise ValueError('Неверный код группы DXF') from exc
    if pairs[-1] != (0,'EOF'):
        raise ValueError('Нет завершения DXF')
    sections={}
    i=0
    while i<len(pairs)-1:
        if pairs[i]!=(0,'SECTION') or i+1>=len(pairs) or pairs[i+1][0]!=2:
            raise ValueError('Неверная структура секций DXF')
        name=pairs[i+1][1]
        if name in sections:
            raise ValueError('Повторная секция DXF')
        j=i+2
        while j<len(pairs) and pairs[j]!=(0,'ENDSEC'):
            if pairs[j] in ((0,'EOF'),(0,'SECTION')):
                raise ValueError('Незакрытая секция DXF')
            j+=1
        if j==len(pairs):
            raise ValueError('Незакрытая секция DXF')
        sections[name]=(i+2,j)
        i=j+1
    if i!=len(pairs)-1 or not {'HEADER','ENTITIES'}<=sections.keys():
        raise ValueError('Нет обязательных секций DXF')
    hstart,hend=sections['HEADER']
    starts=[i for i in range(hstart,hend) if pairs[i]==(9,'$HANDSEED')]
    if len(starts)!=1:
        raise ValueError('Нет однозначного $HANDSEED DXF')
    h=starts[0]+1
    if h>=hend or pairs[h][0]!=5 or apt['handseed']!=2*h+1 or _dxf_handle(pairs[h][1])!=apt['nextHandle']:
        raise ValueError('Неверная позиция $HANDSEED DXF')
    # Handles for new entities must not collide with any existing handle.
    handles=[_dxf_handle(v) for j,(k,v) in enumerate(pairs) if k in (5,105) and j!=h]
    if len(handles)!=len(set(handles)) or any(v>=apt['nextHandle'] for v in handles):
        raise ValueError('Повторный или занятый дескриптор DXF')
    if 'TABLES' not in sections:
        raise ValueError('Нет таблиц DXF')
    tstart,tend=sections['TABLES']
    model_space=[]
    for i in range(tstart,tend):
        if pairs[i]!=(0,'BLOCK_RECORD'):
            continue
        j=i+1
        while j<tend and pairs[j][0]!=0:
            j+=1
        record=pairs[i+1:j]
        if (2,'*Model_Space') in record:
            model_space.extend(_dxf_handle(v) for k,v in record if k==5)
    if model_space!=[owner]:
        raise ValueError('Владелец мебели не Model_Space DXF')
    estart,eend=sections['ENTITIES']
    if apt['endEntities']!=2*eend:
        raise ValueError('Неверная позиция ENDSEC DXF')
    furniture={}
    i=estart
    while i<eend:
        if pairs[i][0]!=0:
            raise ValueError('Неверная граница сущности DXF')
        j=i+1
        while j<eend and pairs[j][0]!=0:
            j+=1
        record=pairs[i:j]
        # All editable furniture is a top-level INSERT on FURN.
        if (8,'FURN') in record:
            if record[0]!=(0,'INSERT'):
                raise ValueError('Редактируемая мебель не INSERT DXF')
            fields={}
            for pos,(code,value) in enumerate(record[1:],i+1):
                if code in (5,330,8,2,10,20,50):
                    if code in fields:
                        raise ValueError('Неоднозначная группа мебели DXF')
                    fields[code]=(2*pos+1,value)
            if not {5,330,8,2,10,20}<=fields.keys() or not fields[2][1]:
                raise ValueError('Неполная запись мебели DXF')
            handle=_dxf_handle(fields[5][1])
            if handle in furniture or _dxf_handle(fields[330][1])!=owner:
                raise ValueError('Неверный дескриптор или владелец мебели DXF')
            furniture[handle]=(2*i,2*j,fields)
        i=j
    seen=set()
    for o in objects.values():
        if not isinstance(o,dict) or not all(_finite(o.get(k)) for k in ('x','y','rot','cx','cy')):
            raise ValueError('Неверные координаты мебели')
        handle=_dxf_handle(o.get('handle'))
        if handle in seen or handle not in furniture:
            raise ValueError('Неверный или повторный дескриптор мебели')
        seen.add(handle)
        start,end,fields=furniture[handle]
        # Positions must be the value lines of the exact 10/20/2/50 group,
        # not any line within the entity. Deletion covers the exact record.
        expected={'start':start,'end':end,'xline':fields[10][0],
                  'yline':fields[20][0],'nameline':fields[2][0],
                  'rline':fields[50][0] if 50 in fields else None}
        if any(k not in o or (v is not None and type(o[k]) is not int) or o[k]!=v
               for k,v in expected.items()):
            raise ValueError('Неверная позиция или диапазон мебели DXF')
        try:
            values={'x':float(fields[10][1]),'y':float(fields[20][1]),
                    'rot':float(fields[50][1]) if 50 in fields else 0.0}
        except ValueError as exc:
            raise ValueError('Неверное значение координаты мебели DXF') from exc
        if any(not _finite(v) or not math.isclose(o[k],v,rel_tol=1e-8,abs_tol=1e-6) for k,v in values.items()):
            raise ValueError('Координаты каталога не соответствуют DXF')
    if seen!=set(furniture):
        raise ValueError('Каталог не охватывает все FURN INSERT DXF')


def _apt_runtime(apt: dict, floor: str, z: zipfile.ZipFile, floor_groups: dict) -> None:
    if apt.get('floor') != floor or not _text(apt.get('num')) or not _area(apt.get('area')) or not _positive(apt.get('scale')):
        raise ValueError('Неверные сведения о квартире')
    vb = apt.get('viewBox')
    if not isinstance(vb,list) or len(vb)!=4 or not all(_finite(x) for x in vb) or not all(_positive(x) for x in vb[2:]):
        raise ValueError('Неверные границы квартиры')
    _, groups, svg_vb = _drawing(z.read(apt['svg']))
    if any(not math.isclose(x,y,abs_tol=1e-5,rel_tol=1e-7) for x,y in zip(vb,svg_vb)):
        raise ValueError('Границы квартиры не соответствуют SVG')
    paths = apt.get('hitPaths')
    if not isinstance(paths,list) or not paths or not all(_text(x) for x in paths):
        raise ValueError('Нет интерактивного контура квартиры')
    if Counter(paths) != Counter(e.get('d') for e in groups['Floor']) or Counter(paths) - Counter(e.get('d') for e in floor_groups['Floor']):
        raise ValueError('Контур квартиры не соответствует планам')
    objects = apt.get('objects')
    labels = apt.get('labels')
    if not isinstance(objects,dict) or not isinstance(labels,list):
        raise ValueError('Нет данных мебели или подписей')
    furn_ids = [e.get('id') for e in groups['Furniture']]
    if None in furn_ids or len(furn_ids)!=len(set(furn_ids)) or set(furn_ids)!=set(objects):
        raise ValueError('Мебель каталога не соответствует SVG')
    _validate_dxf(apt, objects, z.read(apt['exportDxf']))
    label_ids=set()
    if len(labels)!=len(groups['Labels']):
        raise ValueError('Подписи каталога не соответствуют SVG')
    for l in labels:
        if not isinstance(l,dict) or not _text(l.get('id')) or l['id'] in label_ids or not isinstance(l.get('name'),str) or not _area(l.get('area')) or not all(_finite(l.get(k)) for k in ('x','y')):
            raise ValueError('Неверные сведения о подписи помещения')
        label_ids.add(l['id'])


def _validate_zip(raw: bytes) -> dict:
    """Flat ZIP, checksummed complete dataset, no filesystem extraction."""
    if len(raw) > MAX_ZIP:
        raise ValueError('Архив слишком большой')
    try:
        with zipfile.ZipFile(io.BytesIO(raw)) as z:
            members = z.infolist()
            names = [m.filename for m in members]
            if len(names) != len(set(names)) or len(names) > MAX_MEMBERS:
                raise ValueError('Повторяющиеся имена или слишком много файлов')
            if 'manifest.json' not in names or not REQUIRED <= set(names):
                raise ValueError('Недостаточно данных для редактора')
            if any(not NAME.fullmatch(m.filename) or m.is_dir() or m.file_size > MAX_FILE or m.flag_bits & 1
                   for m in members) or sum(m.file_size for m in members) > MAX_TOTAL:
                raise ValueError('Недопустимое имя, размер или формат файла')
            manifest = json.loads(z.read('manifest.json'))
            if not isinstance(manifest, dict) or manifest.get('schema') != 1:
                raise ValueError('Неподдерживаемая версия пакета')
            hashes = manifest.get('files')
            if not isinstance(hashes, dict) or set(hashes) != set(names) - {'manifest.json'}:
                raise ValueError('Состав пакета не совпадает с манифестом')
            for name, digest in hashes.items():
                data = z.read(name)
                if not isinstance(digest, str) or not DIGEST.fullmatch(digest) or not hmac.compare_digest(digest, sha(data)):
                    raise ValueError('Контрольная сумма файла не совпала')
                if name.endswith('.svg'):
                    _svg_safe(data)
            catalog = json.loads(z.read('catalog.json'))
            if not isinstance(catalog, dict) or not isinstance(catalog.get('floors'), dict) or not catalog['floors']:
                raise ValueError('Неверный каталог планировок')
            if not isinstance(catalog.get('floorFiles'), dict) or set(catalog['floorFiles']) != set(catalog['floors']):
                raise ValueError('Неполный список этажей')
            if not all(isinstance(catalog.get(k), str) and catalog[k] for k in ('datasetId', 'version', 'project', 'source')):
                raise ValueError('Неполные сведения о наборе')
            if type(catalog.get('building')) is not int or not isinstance(catalog.get('buildings'), list) or catalog['building'] not in catalog['buildings']:
                raise ValueError('Неверный список корпусов')
            refs = set(REQUIRED)
            apt_ids = set()
            multi = 'floorBuildings' in catalog
            if multi:
                mapping = catalog['floorBuildings']
                buildings = catalog['buildings']
                if (not isinstance(mapping, dict) or set(mapping) != set(catalog['floors'])
                        or any(type(b) is not int or not 1 <= b <= 999 for b in buildings)
                        or len(set(buildings)) != len(buildings)
                        or any(type(b) is not int for b in mapping.values())
                        or set(mapping.values()) != set(buildings)):
                    raise ValueError('Неверное соответствие корпусов и этажей')
            for floor, apartments in catalog['floors'].items():
                if multi:
                    if not re.fullmatch(str(mapping[floor]) + r'-[0-9]{2,3}', floor):
                        raise ValueError('Этаж не соответствует корпусу')
                elif not isinstance(floor,str) or not re.fullmatch(r'[0-9]{1,3}',floor):
                    raise ValueError('Неверный номер этажа')
                floor_file = catalog['floorFiles'][floor]
                if not isinstance(floor_file, str) or not floor_file.endswith('.svg'):
                    raise ValueError('Неверная схема этажа')
                refs.add(floor_file)
                _, floor_groups, _ = _drawing(z.read(floor_file))
                if not isinstance(apartments, list) or not apartments:
                    raise ValueError('Этаж без квартир')
                for apt in apartments:
                    if not isinstance(apt, dict) or not isinstance(apt.get('id'), str) or apt['id'] in apt_ids:
                        raise ValueError('Неверный идентификатор квартиры')
                    apt_ids.add(apt['id'])
                    for key, suffix in (('svg', '.svg'), ('dxf', '.dxf'), ('exportDxf', '.dxf')):
                        ref = apt.get(key)
                        if not isinstance(ref, str) or not ref.endswith(suffix):
                            raise ValueError('Неверный файл квартиры')
                        refs.add(ref)
                    _apt_runtime(apt,floor,z,floor_groups)
            if refs != set(hashes):
                raise ValueError('Лишние или отсутствующие файлы каталога')
            furniture = json.loads(z.read('furniture.json'))
            if not isinstance(furniture, list) or not furniture:
                raise ValueError('Нет библиотеки мебели')
            furniture_ids=set()
            for item in furniture:
                if not isinstance(item, dict) or not all(_text(item.get(k)) for k in ('id','title','svg','source')) or item['id'] in furniture_ids or not all(_positive(item.get(k)) for k in ('w','h')) or not all(_finite(item.get(k)) for k in ('cx','cy')):
                    raise ValueError('Неверный элемент библиотеки')
                furniture_ids.add(item['id'])
                _svg_safe(item['svg'].encode('utf-8'), template=True)
            glyphs = json.loads(z.read('label-glyphs.json'))
            if not isinstance(glyphs, dict) or not glyphs:
                raise ValueError('Нет глифов подписей')
            for char,g in glyphs.items():
                if not isinstance(char,str) or len(char)!=1 or not isinstance(g,dict) or not _finite(g.get('advance')) or not isinstance(g.get('polys'),list):
                    raise ValueError('Неверная структура глифа')
                for poly in g['polys']:
                    if not isinstance(poly,list) or len(poly)<3 or any(not isinstance(point,list) or len(point)!=2 or not all(_finite(x) for x in point) for point in poly):
                        raise ValueError('Неверная геометрия глифа')
            return {'schema': 1, 'files': hashes, 'apartments': len(apt_ids), 'floors': len(catalog['floors'])}
    except (zipfile.BadZipFile, RuntimeError, TypeError, KeyError, json.JSONDecodeError, UnicodeDecodeError, NotImplementedError) as exc:
        raise ValueError('Повреждённый пакет планировок') from exc


PALETTE_TYPES = {'studio', 'one', 'two', 'three', 'four', 'unknown'}
COLOR = re.compile(r'#[0-9a-fA-F]{6}\Z')


class DatasetChanged(Exception):
    pass


def _palette_context(expected: str | None = None, building: str | None = None) -> tuple[Path, dict]:
    path, active = _active()
    if expected is not None and expected != active['sha256']:
        raise DatasetChanged()
    with zipfile.ZipFile(path) as z:
        raw = z.read('catalog.json')
    if not hmac.compare_digest(sha(raw), active['files']['catalog.json']):
        raise ValueError('Каталог повреждён')
    catalog = json.loads(raw)
    suffix = ''
    if 'floorBuildings' in catalog:
        if building not in {str(b) for b in catalog['buildings']}:
            raise ValueError('Не указан корпус')
        suffix = '-' + building
        catalog['floors'] = {k: v for k, v in catalog['floors'].items()
                             if str(catalog['floorBuildings'][k]) == building}
    return storage_dir() / ('palette-' + active['sha256'] + suffix + '.json'), catalog


def _check_palette(palette: dict, catalog: dict) -> dict:
    if not isinstance(palette, dict) or set(palette) != {'mode','mono','colors','types'}:
        raise ValueError('Неверная структура палитры')
    if palette['mode'] not in ('mono','types'):
        raise ValueError('Неверный режим палитры')
    colors = palette['colors']
    types = palette['types']
    if not isinstance(colors, dict) or set(colors) != PALETTE_TYPES:
        raise ValueError('Неполная палитра типов')
    if any(not isinstance(value, str) or not COLOR.fullmatch(value) for value in [palette['mono'], *colors.values()]):
        raise ValueError('Цвет должен иметь формат #RRGGBB')
    valid_ids = {apt['id'] for apartments in catalog['floors'].values() for apt in apartments}
    if not isinstance(types, dict) or any(key not in valid_ids or not isinstance(value, str) or value not in PALETTE_TYPES
                                          for key, value in types.items()):
        raise ValueError('Неверный тип или идентификатор квартиры')
    return palette


@contextmanager
def _storage_lock():
    directory = storage_dir()
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    fd = os.open(directory / '.layout.lock', os.O_CREAT | os.O_RDWR, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        yield
    finally:
        fcntl.flock(fd, fcntl.LOCK_UN)
        os.close(fd)


def _read_palette(path: Path, catalog: dict) -> tuple[dict | None, str]:
    raw = path.read_bytes() if path.is_file() else b'null'
    return (_check_palette(json.loads(raw), catalog) if raw != b'null' else None,
            sha(path.name.encode() + b':' + raw))


def _write_private(path: Path, raw: bytes) -> None:
    fd, tmp = tempfile.mkstemp(prefix='.upload-', dir=path.parent)
    try:
        with os.fdopen(fd, 'wb') as f:
            f.write(raw)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    finally:
        Path(tmp).unlink(missing_ok=True)


def _same_origin(request: Request) -> bool:
    # Browser writes must originate from the cabinet. Non-browser callers with
    # a real cabinet key header may omit Origin, but cookie-only clients may not.
    origin = request.headers.get('origin')
    if not origin:
        return bool(request.headers.get(cabinet.HEADER_NAME) and cabinet.key_accepted(request.headers[cabinet.HEADER_NAME]))
    parsed = urlsplit(origin)
    return (parsed.scheme in {'http','https'} and not parsed.path and not parsed.query and not parsed.fragment
            and not parsed.username and parsed.netloc == request.headers.get('host'))


# Shared, explicitly saved apartment drafts. Original ZIP never changes.
VERSION_MAX_BODY = 512 * 1024
VERSION_MAX_ADDED = 100
VERSION_MAX_LABELS = 100
VERSION_MAX_HISTORY = 1000
ADDED_ID = re.compile(r'added_[0-9]{1,24}\Z')
LABEL_ID = re.compile(r'label_[0-9]{1,24}\Z')


class UnknownApartment(Exception):
    pass


def _version_context(expected: str | None, *, validation: bool = False):
    path, active = _active()
    dataset = active['sha256']
    if not isinstance(expected,str) or not DIGEST.fullmatch(expected) or expected!=dataset:
        raise DatasetChanged()
    names=['catalog.json','furniture.json','label-glyphs.json'] if validation else ['catalog.json']
    data={}
    with zipfile.ZipFile(path) as z:
        for name in names:
            raw=z.read(name)
            if not hmac.compare_digest(sha(raw),active['files'][name]):
                raise ValueError('Пакет повреждён')
            data[name]=json.loads(raw)
    catalog=data['catalog.json']
    apartments={a['id']:a for aa in catalog['floors'].values() for a in aa}
    return dataset,catalog,apartments,data


def _version_directory(dataset: str, apt_id: str) -> Path:
    return storage_dir() / 'apartment-versions' / dataset / sha(apt_id.encode('utf-8'))


def _original_version(dataset: str, apt_id: str) -> dict:
    token=sha(('original:'+dataset+':'+apt_id).encode('utf-8'))
    return {'apartment':apt_id,'dataset':dataset,'revision':token,'number':0,'savedAt':None,
            'parentRevision':None,'restoredFrom':None,'changes':{},'labelChanges':{}}


def _version_bytes(value: dict) -> bytes:
    return json.dumps(value,ensure_ascii=False,sort_keys=True,separators=(',',':'),allow_nan=False).encode('utf-8')


def _read_version_record(dataset: str, apt_id: str, revision: str) -> dict:
    base=_original_version(dataset,apt_id)
    if revision==base['revision']:
        return base
    if not isinstance(revision,str) or not DIGEST.fullmatch(revision):
        raise ValueError('Неверная ревизия')
    file=_version_directory(dataset,apt_id)/(revision+'.json')
    if not file.is_file() or file.is_symlink() or file.stat().st_size>VERSION_MAX_BODY*2:
        raise ValueError('Повреждённая история')
    record=json.loads(file.read_bytes())
    if not isinstance(record,dict) or record.get('apartment')!=apt_id or record.get('dataset')!=dataset or record.get('revision')!=revision:
        raise ValueError('Повреждённая история')
    payload={k:v for k,v in record.items() if k!='revision'}
    if not hmac.compare_digest(sha(_version_bytes(payload)),revision):
        raise ValueError('Повреждённая история')
    return record


def _latest_version(dataset: str, apt_id: str) -> dict:
    head=_version_directory(dataset,apt_id)/'head.json'
    if not head.exists():
        return _original_version(dataset,apt_id)
    if head.is_symlink() or head.stat().st_size>1024:
        raise ValueError('Повреждённая история')
    pointer=json.loads(head.read_bytes())
    return _read_version_record(dataset,apt_id,pointer['revision'])


def _version_meta(record: dict) -> dict:
    return {k:record[k] for k in ('revision','number','savedAt','parentRevision','restoredFrom')}


def _history(dataset: str, apt_id: str, *, limit: int = 50):
    current=_latest_version(dataset,apt_id)
    records=[]
    seen=set()
    while len(records)<limit:
        revision=current['revision']
        if revision in seen:
            raise ValueError('Повреждённая история')
        seen.add(revision)
        records.append(current)
        if current['parentRevision'] is None:
            break
        current=_read_version_record(dataset,apt_id,current['parentRevision'])
    return records


def _bounded_number(v, limit=100000):
    return _finite(v) and abs(v)<=limit


def _version_state(apt: dict, data: dict, changes, labels) -> tuple[dict,dict]:
    if not isinstance(changes,dict) or not isinstance(labels,dict) or len(changes)>len(apt['objects'])+VERSION_MAX_ADDED or len(labels)>VERSION_MAX_LABELS:
        raise ValueError('Слишком много изменений')
    templates={item['id'] for item in data['furniture.json']}
    glyphs=set(data['label-glyphs.json'])
    view=apt['viewBox']
    def local_position(x,y):
        return (_finite(x) and _finite(y) and view[0]-view[2]<=x<=view[0]+2*view[2]
                and view[1]-view[3]<=y<=view[1]+2*view[3])
    added=0
    for id_,c in changes.items():
        if not isinstance(c,dict) or any(not _bounded_number(c.get(k),36000 if k=='da' else 100000) for k in ('dx','dy','da')):
            raise ValueError('Неверные координаты мебели')
        is_added=c.get('added',False)
        if type(is_added) is not bool or ('removed' in c and type(c['removed']) is not bool):
            raise ValueError('Неверное состояние мебели')
        allowed={'dx','dy','da','removed','template','added'}
        if is_added:
            added+=1
            if (not ADDED_ID.fullmatch(id_) or id_ in apt['objects'] or not all(_bounded_number(c.get(k)) for k in ('x','y','cx','cy','rot'))
                    or not local_position(c.get('cx'),c.get('cy')) or c['rot']!=0 or 'template' not in c
                    or not math.isclose(c['x'],(c['cx']-view[0])*apt['scale'],abs_tol=1e-5,rel_tol=1e-8)
                    or not math.isclose(c['y'],(view[1]+view[3]-c['cy'])*apt['scale'],abs_tol=1e-5,rel_tol=1e-8)):
                raise ValueError('Неверный добавленный блок')
            allowed|={'cx','cy','x','y','rot'}
        elif id_ not in apt['objects']:
            raise ValueError('Неизвестный блок мебели')
        if set(c)-allowed or ('template' in c and (not isinstance(c['template'],str) or c['template'] not in templates)):
            raise ValueError('Неизвестный шаблон мебели')
    if added>VERSION_MAX_ADDED:
        raise ValueError('Слишком много добавленной мебели')
    original={l['id']:l for l in apt['labels']}
    for id_,l in labels.items():
        if (not isinstance(l,dict) or (set(l)-{'hidden'}) not in ({'existing','name','area','x','y'}, {'existing','name','area','x','y','dx','dy'}) or type(l['existing']) is not bool or
                ('hidden' in l and (l['hidden'] is not True or not l['existing'])) or
                not isinstance(l['name'],str) or (not l['name'].strip() and l['name']!='') or len(l['name'].strip())>80 or any(c not in glyphs or c in '<>&\r\n' for c in l['name']) or
                not _area(l['area']) or float(l['area'].replace(',','.'))>1000 or not local_position(l['x'],l['y'])):
            raise ValueError('Неверная подпись помещения')
        if l['existing']:
            source=original.get(id_)
            if (not source or (not l['name'] and (source['name'] or 'dx' not in l))
                    or not _finite(l.get('dx',0)) or not _finite(l.get('dy',0))
                    or float(source['area'].replace(',','.')) != float(l['area'].replace(',','.')) or
                    not math.isclose(source['x'],l['x'],abs_tol=1e-6) or not math.isclose(source['y'],l['y'],abs_tol=1e-6)):
                raise ValueError('Исходная площадь не соответствует плану')
            x,y=source['x']+l.get('dx',0),source['y']+l.get('dy',0)
            left,top,width,height=apt['viewBox']
            if 'dx' in l and not (left<=x<=left+width and top<=y<=top+height):
                raise ValueError('Подпись за пределами плана')
        elif not l['name'] or 'dx' in l or not LABEL_ID.fullmatch(id_) or id_ in original:
            raise ValueError('Неверный идентификатор новой подписи')
    return changes,labels


def _append_version(dataset: str, apt_id: str, previous: dict, changes: dict, labels: dict, restored_from=None) -> dict:
    if previous['number']>=VERSION_MAX_HISTORY:
        raise ValueError('Достигнут предел истории версий')
    payload={'dataset':dataset,'apartment':apt_id,'number':previous['number']+1,
             'savedAt':datetime.now(timezone.utc).isoformat(),'parentRevision':previous['revision'],
             'restoredFrom':restored_from,'changes':changes,'labelChanges':labels}
    revision=sha(_version_bytes(payload))
    record={**payload,'revision':revision}
    directory=_version_directory(dataset,apt_id)
    directory.mkdir(mode=0o700,parents=True,exist_ok=True)
    file=directory/(revision+'.json')
    # Never overwrite history. Crash before pointer switch leaves an unreachable, intact record.
    if file.exists():
        raise ValueError('Повторная ревизия')
    _write_private(file,_version_bytes(record))
    _write_private(directory/'head.json',_version_bytes({'revision':revision}))
    return record


def activate(raw: bytes) -> dict:
    """Validate before switching; an interrupted import leaves previous data intact."""
    info = _validate_zip(raw)
    directory = storage_dir()
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    digest = sha(raw)
    target = directory / (digest + '.zip')
    # All payloads immutable, active pointer updated atomically. No extraction.
    with _storage_lock():
        _write_private(target, raw)
        _write_private(directory / 'active.json', json.dumps({'sha256': digest, **info}, sort_keys=True).encode('utf-8'))
    return {'ok': True, 'sha256': digest, 'apartments': info['apartments'], 'floors': info['floors']}


def _active() -> tuple[Path, dict]:
    directory = storage_dir()
    try:
        record = json.loads((directory / 'active.json').read_text(encoding='utf-8'))
        digest = record.get('sha256')
        if not isinstance(digest, str) or not DIGEST.fullmatch(digest) or record.get('schema') != 1:
            raise ValueError('metadata')
        path = directory / (digest + '.zip')
        if not path.is_file() or path.is_symlink() or not isinstance(record.get('files'), dict):
            raise ValueError('missing')
        return path, record
    except (OSError, ValueError, TypeError, AttributeError) as exc:
        raise FileNotFoundError('Пакет планировок ещё не загружен') from exc


def _letter(status: int, detail: str) -> JSONResponse:
    return JSONResponse({'detail': detail}, status_code=status, headers=PRIVATE)


def _gate(request: Request) -> JSONResponse | None:
    # `page_gate` also accepts demo tokens. That is intentionally not used.
    if not cabinet.cabinet_key() or cabinet.key_problem():
        return _letter(503, 'Закрытый раздел не настроен')
    if not cabinet.authorised(request):
        return _letter(401, 'Требуется ключ закрытого кабинета')
    return None


def _form_page(message: str = 'Введите действующий ключ закрытого кабинета.') -> str:
    return ('<!doctype html><html lang="ru"><meta charset="utf-8"><meta name="viewport" content="width=device-width">'
            '<title>Планировки · DevelopAid</title><style>body{font:16px system-ui;max-width:38em;margin:4em auto;padding:1em}input,button{padding:.7em;font:inherit}</style>'
            '<h1>Планировки · закрытый раздел</h1><p>' + escape(message) + '</p>'
            f'<form method="post" action="{BASE}/login"><label>Ключ <input name="key" type="password" required autocomplete="current-password"></label> '
            '<button>Войти</button></form><p><a href="/cabinet">Кабинет</a></p></html>')


def _upload_page() -> str:
    return ('<!doctype html><html lang="ru"><meta charset="utf-8"><meta name="viewport" content="width=device-width">'
            '<title>Загрузка планировок</title><style>body{font:16px system-ui;max-width:40em;margin:3em auto;padding:1em}label{display:block;margin:1em 0}input,button{padding:.7em;font:inherit}</style>'
            '<h1>Пакет планировок</h1><p>Загрузка отдельного проверенного ZIP-пакета, только администратором. '
            'Предыдущий набор остаётся неизменным, если проверка не прошла.</p><form id="upload">'
            '<label>Проверенный ZIP <input type="file" id="archive" accept=".zip" required></label>'
            '<label>Ключ администратора <input id="admin" type="password" autocomplete="off" required></label>'
            '<button type="submit">Проверить и загрузить</button></form><p id="status" role="status"></p>'
            f'<p><a href="{BASE}/">Редактор</a></p><script src="{BASE}/upload.js" defer></script></html>')


async def _limited_body(request: Request, limit: int) -> bytes:
    result = bytearray()
    async for chunk in request.stream():
        if len(result) + len(chunk) > limit:
            raise ValueError('Слишком большой запрос')
        result.extend(chunk)
    return bytes(result)


def install(app: FastAPI, core) -> None:
    @app.get(BASE, include_in_schema=False)
    async def layouts_root(request: Request):
        denied = _gate(request)
        if denied:
            return HTMLResponse(_form_page('Закрытый раздел не настроен.' if denied.status_code == 503 else 'Введите действующий ключ закрытого кабинета.'), status_code=denied.status_code, headers=PRIVATE)
        return RedirectResponse(BASE + '/', status_code=307, headers=PRIVATE)

    @app.get(BASE + '/', include_in_schema=False)
    async def layouts_page(request: Request):
        denied = _gate(request)
        if denied:
            return HTMLResponse(_form_page('Закрытый раздел не настроен.' if denied.status_code == 503 else 'Введите действующий ключ закрытого кабинета.'), status_code=denied.status_code, headers=PRIVATE)
        try:
            _active()
        except FileNotFoundError:
            return HTMLResponse(_upload_page(), status_code=503, headers=PRIVATE)
        return HTMLResponse((UI / 'index.html').read_text(encoding='utf-8'), headers=PRIVATE)

    @app.post(BASE + '/login', include_in_schema=False)
    async def layouts_login(request: Request):
        if not cabinet.cabinet_key() or cabinet.key_problem():
            return HTMLResponse(_form_page('Закрытый раздел не настроен.'), status_code=503, headers=PRIVATE)
        try:
            fields = parse_qs((await _limited_body(request, 2048)).decode('utf-8'))
        except (ValueError, UnicodeDecodeError):
            return HTMLResponse(_form_page('Ключ не подошёл.'), status_code=401, headers=PRIVATE)
        key = (fields.get('key') or [''])[0]
        if not cabinet.key_accepted(key):
            return HTMLResponse(_form_page('Ключ не подошёл.'), status_code=401, headers=PRIVATE)
        response = RedirectResponse(BASE + '/', status_code=303, headers=PRIVATE)
        # Same employee credential / same cabinet cookie, but never emitted in body.
        response.set_cookie(cabinet.COOKIE_NAME, key, httponly=True, secure=True,
                            samesite='lax', max_age=30*24*3600, path='/')
        return response

    @app.get(BASE + '/import', include_in_schema=False)
    async def layouts_import_page(request: Request):
        denied = _gate(request)
        if denied:
            return denied
        return HTMLResponse(_upload_page(), headers=PRIVATE)

    @app.post(BASE + '/import', include_in_schema=False)
    async def layouts_import(request: Request):
        denied = _gate(request)
        if denied:
            return denied
        if not core.admin_key_allowed(request.headers.get('x-developaid-admin-key', '')):
            return _letter(403, 'Загрузка доступна только администратору')
        if request.headers.get('Content-Type', '').split(';', 1)[0].strip().lower() not in {'application/zip', 'application/octet-stream'}:
            return _letter(415, 'Требуется ZIP-пакет')
        try:
            raw = await _limited_body(request, MAX_ZIP)
            from starlette.concurrency import run_in_threadpool
            result = await run_in_threadpool(activate, raw)
        except ValueError:
            return _letter(400, 'Пакет планировок не прошёл проверку формата и целостности')
        except OSError:
            return _letter(503, 'Не удалось сохранить пакет на диске')
        return JSONResponse(result, headers=PRIVATE)

    @app.get(BASE + '/dataset', include_in_schema=False)
    async def layouts_dataset(request: Request):
        denied = _gate(request)
        if denied:
            return denied
        try:
            _, info = _active()
        except FileNotFoundError:
            return _letter(503, 'Пакет планировок ещё не загружен')
        expected = request.query_params.get('dataset')
        if expected is not None and expected != info['sha256']:
            return _letter(409, 'Пакет планировок изменён. Обновите страницу.')
        return JSONResponse({'dataset':info['sha256']},headers={**PRIVATE,'X-Layouts-Dataset':info['sha256']})

    @app.get(BASE + '/palette', include_in_schema=False)
    async def layouts_palette_get(request: Request):
        denied = _gate(request)
        if denied:
            return denied
        try:
            path, catalog = _palette_context(request.query_params.get('dataset'), request.query_params.get('building'))
            palette, revision = _read_palette(path, catalog)
        except DatasetChanged:
            return _letter(409, 'Пакет планировок изменён. Обновите страницу.')
        except (OSError, ValueError, RuntimeError, KeyError, zipfile.BadZipFile):
            return _letter(503, 'Палитра недоступна')
        return JSONResponse({'palette': palette, 'revision': revision}, headers=PRIVATE)

    @app.post(BASE + '/palette', include_in_schema=False)
    async def layouts_palette_post(request: Request):
        denied = _gate(request)
        if denied:
            return denied
        if not _same_origin(request):
            return _letter(403, 'Запись только из закрытого кабинета')
        if request.headers.get('content-type','').split(';',1)[0].strip().lower() != 'application/json':
            return _letter(415, 'Требуется JSON')
        try:
            payload = json.loads(await _limited_body(request, 64*1024))
            if not isinstance(payload, dict) or 'palette' not in payload or set(payload) - {'palette','revision'}:
                return _letter(400, 'Неверный формат палитры')
            with _storage_lock():
                path, catalog = _palette_context(request.query_params.get('dataset'), request.query_params.get('building'))
                palette = _check_palette(payload['palette'], catalog)
                _, old_revision = _read_palette(path, catalog)
                supplied_revision = payload.get('revision')
                if not isinstance(supplied_revision, str) or not DIGEST.fullmatch(supplied_revision):
                    return _letter(400, 'Для записи требуется revision, полученный с сервера')
                if not hmac.compare_digest(supplied_revision, old_revision):
                    return _letter(409, 'Палитра уже изменена. Обновите страницу перед повторной записью.')
                _write_private(path, json.dumps(palette, sort_keys=True).encode('utf-8'))
                _, revision = _read_palette(path, catalog)
        except DatasetChanged:
            return _letter(409, 'Пакет планировок изменён. Обновите страницу.')
        except (ValueError, UnicodeDecodeError):
            return _letter(400, 'Неверные данные палитры')
        except (OSError, KeyError, RuntimeError, zipfile.BadZipFile):
            return _letter(503, 'Не удалось сохранить палитру')
        return JSONResponse({'palette': palette, 'revision': revision}, headers=PRIVATE)

    @app.get(BASE + '/versions', include_in_schema=False)
    async def layouts_versions_floor(request: Request):
        denied=_gate(request)
        if denied:
            return denied
        try:
            with _storage_lock():
                dataset,catalog,_,_=_version_context(request.query_params.get('dataset'))
                floor=request.query_params.get('floor')
                if floor not in catalog['floors']:
                    return _letter(404,'Этаж не найден')
                versions={}
                for apt in catalog['floors'][floor]:
                    record=_latest_version(dataset,apt['id'])
                    if record['number']:
                        versions[apt['id']]=record
            return JSONResponse({'dataset':dataset,'floor':floor,'versions':versions},headers=PRIVATE)
        except DatasetChanged:
            return _letter(409,'Пакет планировок изменён. Обновите страницу.')
        except (OSError,ValueError,TypeError,KeyError,RuntimeError,zipfile.BadZipFile):
            return _letter(503,'Общие версии этажа недоступны')

    @app.get(BASE + '/versions/{apt_id}', include_in_schema=False)
    async def layouts_version_get(request: Request, apt_id: str):
        denied=_gate(request)
        if denied:
            return denied
        try:
            with _storage_lock():
                dataset,_,apartments,_=_version_context(request.query_params.get('dataset'))
                if apt_id not in apartments:
                    return _letter(404,'Квартира не найдена')
                record=_latest_version(dataset,apt_id)
            return JSONResponse(record,headers=PRIVATE)
        except DatasetChanged:
            return _letter(409,'Пакет планировок изменён. Обновите страницу.')
        except (OSError,ValueError,TypeError,KeyError,RuntimeError,zipfile.BadZipFile):
            return _letter(503,'Общая версия квартиры недоступна')

    @app.get(BASE + '/versions/{apt_id}/history', include_in_schema=False)
    async def layouts_version_history(request: Request,apt_id: str):
        denied=_gate(request)
        if denied:
            return denied
        try:
            with _storage_lock():
                dataset,_,apartments,_=_version_context(request.query_params.get('dataset'))
                if apt_id not in apartments:
                    return _letter(404,'Квартира не найдена')
                history=[_version_meta(r) for r in _history(dataset,apt_id)]
            return JSONResponse({'history':history},headers=PRIVATE)
        except DatasetChanged:
            return _letter(409,'Пакет планировок изменён. Обновите страницу.')
        except (OSError,ValueError,TypeError,KeyError,RuntimeError,zipfile.BadZipFile):
            return _letter(503,'История квартиры недоступна')

    async def version_write(request: Request,apt_id: str,restore=False):
        denied=_gate(request)
        if denied:
            return denied
        if not _same_origin(request):
            return _letter(403,'Запись только из закрытого кабинета')
        if request.headers.get('content-type','').split(';',1)[0].strip().lower()!='application/json':
            return _letter(415,'Требуется JSON')
        try:
            body=json.loads(await _limited_body(request,VERSION_MAX_BODY))
            fields={'revision','restoreRevision'} if restore else {'revision','changes','labelChanges'}
            if not isinstance(body,dict) or set(body)!=fields or not isinstance(body['revision'],str) or not DIGEST.fullmatch(body['revision']):
                return _letter(400,'Для записи нужна актуальная ревизия')
            with _storage_lock():
                dataset,_,apartments,data=_version_context(request.query_params.get('dataset'),validation=True)
                apt=apartments.get(apt_id)
                if apt is None:
                    return _letter(404,'Квартира не найдена')
                current=_latest_version(dataset,apt_id)
                if body['revision']!=current['revision']:
                    return _letter(409,'Общая версия уже изменилась. Черновик не перезаписан.')
                restored=None
                if restore:
                    restored=body['restoreRevision']
                    if not isinstance(restored,str) or not DIGEST.fullmatch(restored):
                        return _letter(400,'Неверная ревизия истории')
                    source=next((v for v in _history(dataset,apt_id,limit=VERSION_MAX_HISTORY+1) if v['revision']==restored),None)
                    if source is None:
                        return _letter(404,'Версия истории не найдена')
                    changes,labels=_version_state(apt,data,source['changes'],source['labelChanges'])
                else:
                    changes,labels=_version_state(apt,data,body['changes'],body['labelChanges'])
                saved=_append_version(dataset,apt_id,current,changes,labels,restored)
            return JSONResponse(saved,headers=PRIVATE)
        except DatasetChanged:
            return _letter(409,'Пакет планировок изменён. Обновите страницу.')
        except (ValueError,UnicodeDecodeError,TypeError):
            return _letter(400,'Версия планировки не прошла проверку')
        except (OSError,KeyError,RuntimeError,zipfile.BadZipFile):
            return _letter(503,'Не удалось сохранить общую версию')

    @app.post(BASE + '/versions/{apt_id}', include_in_schema=False)
    async def layouts_version_save(request: Request,apt_id: str):
        return await version_write(request,apt_id)

    @app.post(BASE + '/versions/{apt_id}/restore', include_in_schema=False)
    async def layouts_version_restore(request: Request,apt_id: str):
        return await version_write(request,apt_id,restore=True)

    @app.get(BASE + '/{ui_name}', include_in_schema=False)
    async def layouts_ui(request: Request, ui_name: str):
        denied = _gate(request)
        if denied:
            return denied
        media = {'app.js': 'text/javascript', 'floor-state.js': 'text/javascript', 'smart-guides.js': 'text/javascript', 'draft-validation.js': 'text/javascript', 'style.css': 'text/css', 'upload.js': 'text/javascript'}.get(ui_name)
        if not media:
            return _letter(404, 'Нет такого файла')
        return Response((UI / ui_name).read_bytes(), media_type=media, headers=PRIVATE)

    @app.get(BASE + '/assets/{name}', include_in_schema=False)
    async def layouts_assets(request: Request, name: str):
        denied = _gate(request)
        if denied:
            return denied
        if not NAME.fullmatch(name) or name == 'manifest.json':
            return _letter(404, 'Нет такого файла')
        try:
            path, info = _active()
        except FileNotFoundError:
            return _letter(503, 'Пакет планировок ещё не загружен')
        requested_dataset = request.query_params.get('dataset')
        if requested_dataset is not None and requested_dataset != info['sha256']:
            return _letter(409, 'Пакет планировок изменён. Обновите страницу.')
        expected = info['files'].get(name)
        if not isinstance(expected, str) or not DIGEST.fullmatch(expected):
            return _letter(404, 'Нет такого файла')
        try:
            with zipfile.ZipFile(path) as z:
                member = z.getinfo(name)
                if member.file_size > MAX_FILE:
                    return _letter(503, 'Пакет повреждён')
                raw = z.read(member)
            if not hmac.compare_digest(sha(raw), expected):
                return _letter(503, 'Пакет повреждён')
        except (OSError, KeyError, RuntimeError, zipfile.BadZipFile):
            return _letter(503, 'Пакет повреждён')
        headers = {**PRIVATE, 'X-Layouts-Dataset': info['sha256']}
        if name.endswith('.svg'):
            headers['Content-Security-Policy'] = "sandbox; default-src 'none'; style-src 'unsafe-inline'; frame-ancestors 'none'"
        return Response(raw, media_type=TYPES[Path(name).suffix], headers=headers)
