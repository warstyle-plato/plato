"""Bounded official OSM Map API fallback; geometry stays in the sunlight kernel."""
from __future__ import annotations

import io
import math
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET

import developaid_site_sunlight as sunlight

MAX_BYTES = 8 * 1024 * 1024
MAX_XML_ELEMENTS = 200000
ADAPTER = "osm-map-api-v1"
TAG_KEYS = {"building", "building:part", "height", "building:levels",
            "addr:street", "addr:housenumber", "name", "type"}


class MapProblem(ValueError):
    pass


def map_url(bounds):
    if not isinstance(bounds, (tuple, list)) or len(bounds) != 4:
        raise MapProblem("Неверная рамка запроса OpenStreetMap.")
    if any(isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v)
           for v in bounds):
        raise MapProblem("Неверная рамка запроса OpenStreetMap.")
    west, south, east, north = bounds
    if not (-180 <= west < east <= 180 and -75 <= south < north <= 75
            and (east-west)*(north-south) <= .25):
        raise MapProblem("Рамка запроса OpenStreetMap слишком велика или некорректна.")
    return "https://api.openstreetmap.org/api/0.6/map?" + urllib.parse.urlencode(
        {"bbox": ",".join(str(float(v)) for v in bounds)})


def _id(raw):
    if not isinstance(raw, str) or not raw.isascii() or not raw.isdigit() or len(raw) > 20:
        raise MapProblem("В карте OpenStreetMap некорректный идентификатор.")
    value = int(raw)
    if value <= 0:
        raise MapProblem("В карте OpenStreetMap некорректный идентификатор.")
    return value


def _tags(element):
    out = {}
    for tag in element.findall("tag"):
        key, value = tag.get("k"), tag.get("v", "")[:1000]
        if key in TAG_KEYS:
            if key in out and out[key] != value:
                raise MapProblem("В карте OpenStreetMap противоречивые теги объекта.")
            out[key] = value
    return out


def _building(tags):
    return any(tags.get(k) and tags[k].strip().lower() != "no"
               for k in ("building", "building:part"))


def parse_map(raw):
    """Convert node references without closing, bridging or approximating rings."""
    if not isinstance(raw, bytes) or not raw or len(raw) > MAX_BYTES:
        raise MapProblem("Ответ API карты OpenStreetMap пуст или превышает 8 МБ.")
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeError:
        raise MapProblem("API карты OpenStreetMap вернул некорректный XML.") from None
    if "<!DOCTYPE" in text.upper() or "<!ENTITY" in text.upper():
        raise MapProblem("XML карты OpenStreetMap содержит неподдерживаемые объявления.")
    nodes, ways, relations = {}, {}, {}
    depth = count = 0
    root = None
    try:
        for event, element in ET.iterparse(io.StringIO(text), events=("start", "end")):
            if event == "start":
                depth += 1
                count += 1
                if depth > 4 or count > MAX_XML_ELEMENTS:
                    raise MapProblem("Структура XML карты OpenStreetMap превышает предел обработки.")
                if root is None:
                    root = element
                    if root.tag != "osm":
                        raise MapProblem("API карты OpenStreetMap не вернул карту OSM.")
                continue
            if depth == 2:
                kind = element.tag
                if kind in {"node", "way", "relation"}:
                    ident = _id(element.get("id"))
                    target = {"node": nodes, "way": ways, "relation": relations}[kind]
                    if ident in target:
                        raise MapProblem("В XML карты OpenStreetMap повторяется идентификатор.")
                    if kind == "node":
                        lon, lat = float(element.get("lon", "nan")), float(element.get("lat", "nan"))
                        nodes[ident] = ({"lon": lon, "lat": lat} if math.isfinite(lon) and math.isfinite(lat)
                                        and -180 <= lon <= 180 and -90 <= lat <= 90 else None)
                    elif kind == "way":
                        ways[ident] = {"tags": _tags(element),
                                       "refs": [_id(n.get("ref")) for n in element.findall("nd")]}
                    else:
                        relations[ident] = {"tags": _tags(element), "members": [
                            {"type": m.get("type"), "ref": _id(m.get("ref")), "role": m.get("role", "")}
                            for m in element.findall("member")]}
                root.remove(element)
                element.clear()
            depth -= 1
    except (ET.ParseError, TypeError, OverflowError, ValueError) as exc:
        if isinstance(exc, MapProblem):
            raise
        raise MapProblem("API карты OpenStreetMap вернул некорректный XML.") from None
    elements, used_points, limited = [], 0, False

    def geometry(refs):
        nonlocal used_points, limited
        if not refs or len(refs) > sunlight.MAX_SOURCE_RING_POINTS + 1:
            return []
        if any(nodes.get(ref) is None for ref in refs):
            return []
        if used_points + len(refs) > sunlight.MAX_SOURCE_POINTS:
            limited = True
            return []
        used_points += len(refs)
        return [nodes[ref] for ref in refs]

    # Multipolygons own their members, including incomplete ones. A broken
    # inner ring must not turn its outer way into a building with no hole.
    owned_ways = set()
    eligible = [(ident, r) for ident, r in relations.items()
                if _building(r["tags"]) and r["tags"].get("type") != "building"]
    for _, relation in eligible:
        owned_ways.update(m["ref"] for m in relation["members"] if m["type"] == "way")
    for ident, relation in eligible:
        if len(elements) >= sunlight.MAX_SOURCE_OBJECTS + 1:
            limited = True
            break
        members = []
        unsupported = any(m["role"] not in {"", "outer", "inner"} for m in relation["members"])
        for member in ([] if unsupported else relation["members"]):
            m = dict(member)
            m["geometry"] = geometry((ways.get(m["ref"]) or {}).get("refs", [])) if m["type"] == "way" else []
            members.append(m)
        elements.append({"type": "relation", "id": ident, "tags": relation["tags"], "members": members})
    for ident, way in ways.items():
        if ident in owned_ways or not _building(way["tags"]):
            continue
        if len(elements) >= sunlight.MAX_SOURCE_OBJECTS + 1:
            limited = True
            break
        elements.append({"type": "way", "id": ident, "tags": way["tags"],
                         "geometry": geometry(way["refs"])})
    return {"elements": elements, "source_adapter": ADAPTER, "map_api_limited": limited}


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        # urllib raises HTTPError; fetch_map closes its response explicitly.
        return None


def fetch_map(bounds, *, deadline, user_agent):
    """Fixed HTTPS origin, normal proxy/trust settings, one request, no retries."""
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise MapProblem("Время получения окружения OpenStreetMap истекло.")
    import trusted_roots
    opener = urllib.request.build_opener(_NoRedirect(), urllib.request.HTTPSHandler(
        context=trusted_roots.trust_context()))
    request = urllib.request.Request(map_url(bounds), headers={
        "Accept": "application/xml", "User-Agent": user_agent})
    try:
        with opener.open(request, timeout=remaining) as response:
            if response.status != 200:
                raise MapProblem(f"API карты OpenStreetMap ответил HTTP {response.status}.")
            raw = bytearray()
            while True:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise MapProblem("Время получения окружения OpenStreetMap истекло.")
                sock = getattr(getattr(getattr(response, "fp", None), "raw", None), "_sock", None)
                if sock is not None:
                    sock.settimeout(remaining)
                chunk = response.read1(min(65536, MAX_BYTES + 1 - len(raw)))
                if not chunk:
                    break
                raw.extend(chunk)
                if len(raw) > MAX_BYTES:
                    raise MapProblem("Ответ API карты OpenStreetMap превышает 8 МБ.")
            if time.monotonic() > deadline:
                raise MapProblem("Время получения окружения OpenStreetMap истекло.")
    except urllib.error.HTTPError as exc:
        code = exc.code
        exc.close()
        raise MapProblem(f"API карты OpenStreetMap ответил HTTP {code}.") from None
    except (urllib.error.URLError, TimeoutError, OSError):
        raise MapProblem("API карты OpenStreetMap временно недоступен.") from None
    return parse_map(bytes(raw))
