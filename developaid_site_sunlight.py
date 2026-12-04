"""Bounded preliminary shadow screening. No financial or permitting decisions.

Coordinates in the public request are Web Mercator. Computation and output use
one local physical-metre frame whose +Y is true north. Solar positions use the
NOAA geometric algorithm, tested against Astral separately. No model supplies
geometry, heights, or a permitting verdict.
"""
from __future__ import annotations

import concurrent.futures
import functools
import hashlib
import json
import logging
import math
import os
import re
import secrets
import threading
import time
import urllib.parse
from contextlib import contextmanager
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable

SCHEMA = "site-sunlight-v3"
EARTH_RADIUS = 6378137.0
MAX_MERCATOR = 20037508.35
MAX_REQUEST_BYTES = 256 * 1024
MAX_SITE_POINTS = 2048
MAX_SOURCE_OBJECTS = 500
MAX_SOURCE_POINTS = 30000
MAX_SOURCE_RING_POINTS = 1500
MAX_JOB_BYTES = 4 * 1024 * 1024
JOB_TTL = 6 * 3600
SOURCE_TTL = 6 * 3600
PENDING_TTL = 240
MAX_ACTIVE = 3
MAX_RETAINED_JOBS = 128
MAX_RETAINED_SOURCES = 64
SOURCE_BUFFER_M = 500


class SunlightProblem(ValueError):
    def __init__(self, detail: str, status: int = 400):
        super().__init__(detail)
        self.detail, self.status = detail, status


def _number(value: Any, name: str, lo: float, hi: float) -> float:
    if isinstance(value, bool):
        raise SunlightProblem(f"{name}: требуется конечное число.")
    try:
        n = float(value)
    except (TypeError, ValueError, OverflowError):
        raise SunlightProblem(f"{name}: требуется конечное число.") from None
    if not math.isfinite(n) or not lo <= n <= hi:
        raise SunlightProblem(f"{name}: значение вне допустимого диапазона.")
    return n


def area(ring: list[list[float]]) -> float:
    if len(ring) < 3:
        return 0.0
    x0, y0 = ring[0]
    return abs(sum((a[0]-x0)*(b[1]-y0)-(b[0]-x0)*(a[1]-y0)
                   for a, b in zip(ring, ring[1:]+ring[:1]))) / 2


def bounds(rings: list[list[list[float]]]) -> tuple[float, float, float, float]:
    points = [p for ring in rings for p in ring]
    return (min(p[0] for p in points), min(p[1] for p in points),
            max(p[0] for p in points), max(p[1] for p in points))


def _cross(a, b, p):
    return (b[0]-a[0])*(p[1]-a[1])-(b[1]-a[1])*(p[0]-a[0])


def _on_segment(a, b, p, eps=1e-7):
    return (abs(_cross(a, b, p)) <= eps*max(1.0, math.dist(a, b))
            and min(a[0], b[0])-eps <= p[0] <= max(a[0], b[0])+eps
            and min(a[1], b[1])-eps <= p[1] <= max(a[1], b[1])+eps)


def segments_intersect(a, b, c, d):
    ab_c, ab_d, cd_a, cd_b = _cross(a, b, c), _cross(a, b, d), _cross(c, d, a), _cross(c, d, b)
    if ((ab_c > 0 > ab_d or ab_d > 0 > ab_c)
            and (cd_a > 0 > cd_b or cd_b > 0 > cd_a)):
        return True
    return any(_on_segment(x, y, z) for x, y, z in ((a,b,c),(a,b,d),(c,d,a),(c,d,b)))


def point_in_ring(p, ring):
    inside = False
    for a, b in zip(ring, ring[1:]+ring[:1]):
        if _on_segment(a, b, p):
            return True
        if (a[1] > p[1]) != (b[1] > p[1]):
            x = a[0] + (p[1]-a[1])*(b[0]-a[0])/(b[1]-a[1])
            if p[0] < x:
                inside = not inside
    return inside


@functools.lru_cache(maxsize=128)
def _topology_indices(frozen):
    rings=[list(map(list,r)) for r in frozen];areas=[area(r) for r in rings]
    bb=[bounds([r]) for r in rings];parents=[]
    for i,r in enumerate(rings):
        candidates=[]
        for j,q in enumerate(rings):
            if i==j or areas[j]<=areas[i]+1e-8:continue
            if not (bb[j][0]<=bb[i][0] and bb[j][1]<=bb[i][1] and bb[j][2]>=bb[i][2] and bb[j][3]>=bb[i][3]):continue
            # Containment is proved geometrically, rather than inferred from
            # position/order/winding. Touching/overlapping outers remain outers.
            if not all(point_in_ring(p,q) for p in r):continue
            if any(segments_intersect(a,b,c,d) for a,b in zip(r,r[1:]+r[:1])
                   for c,d in zip(q,q[1:]+q[:1])):continue
            candidates.append(j)
        parents.append(min(candidates,key=lambda j:areas[j]) if candidates else None)
    def depth(i):
        n=0
        while parents[i] is not None:
            i=parents[i];n+=1
        return n
    return tuple((i,tuple(j for j,p in enumerate(parents) if p==i and depth(j)%2))
                 for i in range(len(rings)) if depth(i)%2==0)


def polygon_topology(rings):
    if len(rings)==1:return [{"outer":rings[0],"holes":[]}]
    ix=_topology_indices(tuple(tuple(tuple(p) for p in r) for r in rings))
    return [{"outer":rings[i],"holes":[rings[j] for j in holes]} for i,holes in ix]


def compound_area(rings):
    polygons=polygon_topology(rings)
    if len(polygons)==1:
        return area(polygons[0]["outer"])-sum(area(r) for r in polygons[0]["holes"])
    boxes=[bounds([p["outer"]]) for p in polygons]
    overlap=any(min(a[2],b[2])-max(a[0],b[0])>1e-7 and min(a[3],b[3])-max(a[1],b[1])>1e-7
                for i,a in enumerate(boxes) for b in boxes[i+1:])
    if not overlap:
        return sum(area(p["outer"])-sum(area(r) for r in p["holes"]) for p in polygons)
    # Exact vertical-slab integration of a union of simple compound polygons.
    # End-point ordering changes only at vertices or edge intersections; the
    # union cross-section length is linear within each resulting slab.
    edges=[];xx=set()
    for i,p in enumerate(polygons):
        for r in [p["outer"],*p["holes"]]:
            for a,b in zip(r,r[1:]+r[:1]):edges.append((i,a,b));xx.add(a[0])
    for n,(i,a,b) in enumerate(edges):
        rx,ry=b[0]-a[0],b[1]-a[1]
        for j,c,d in edges[n+1:]:
            if i==j:continue
            sx,sy=d[0]-c[0],d[1]-c[1];den=rx*sy-ry*sx
            if abs(den)<1e-12:continue
            qx,qy=c[0]-a[0],c[1]-a[1];t=(qx*sy-qy*sx)/den;u=(qx*ry-qy*rx)/den
            if 0<t<1 and 0<u<1:xx.add(a[0]+t*rx)
    def length(x):
        intervals=[]
        for p in polygons:
            yy=[]
            for r in [p["outer"],*p["holes"]]:
                for a,b in zip(r,r[1:]+r[:1]):
                    if (a[0]>x)!=(b[0]>x):yy.append(a[1]+(x-a[0])*(b[1]-a[1])/(b[0]-a[0]))
            yy.sort();intervals.extend(zip(yy[::2],yy[1::2]))
        intervals.sort();total=0.;end=None
        for lo,hi in intervals:
            if end is None or lo>end:total+=hi-lo;end=hi
            elif hi>end:total+=hi-end;end=hi
        return total
    xs=sorted(xx)
    return sum((b-a)*length((a+b)/2) for a,b in zip(xs,xs[1:]))


def point_in_rings(p, rings):
    if len(rings)==1:return point_in_ring(p,rings[0])
    ix=_topology_indices(tuple(tuple(tuple(q) for q in r) for r in rings))
    return any(point_in_ring(p,rings[i]) and not any(point_in_ring(p,rings[j]) for j in holes)
               for i,holes in ix)


def shadow_contains(p, rings, dx, dy):
    """Exact test for a footprint swept by a segment, including concavities/holes.

    A ray from the receiving point toward the sun intersects the solid footprint
    before it rises above the extrusion. There is no convex-hull shortcut.
    """
    if point_in_rings(p, rings):
        return True
    q = (p[0]-dx, p[1]-dy)
    return any(segments_intersect(p, q, a, b)
               for ring in rings for a, b in zip(ring, ring[1:]+ring[:1]))


def sweep_parts(rings, dx, dy):
    """Canonical SVG union pieces for the same exact polygon sweep.

    Each item is a compound polygon (even-odd rings). Draw opaque pieces in a
    mask, then apply opacity to the group once. Overlap never darkens itself.
    """
    out=[]
    for poly in polygon_topology(rings):
        pp=[poly["outer"],*poly["holes"]]
        out.extend([pp,[[[p[0]+dx,p[1]+dy] for p in r] for r in pp]])
    for ring in rings:
        for a, b in zip(ring, ring[1:]+ring[:1]):
            out.append([[list(a), list(b), [b[0]+dx,b[1]+dy], [a[0]+dx,a[1]+dy]]])
    return out


def _simple_ring(ring):
    edges = list(zip(ring, ring[1:]+ring[:1]))
    for i, (a, b) in enumerate(edges):
        if math.dist(a, b) < 1e-7:
            return False
        for j in range(i+1, len(edges)):
            if j == i+1 or (i == 0 and j == len(edges)-1):
                continue
            if segments_intersect(a, b, *edges[j]):
                return False
    return True


def _rings(value, *, total=2048, per_ring=512, mercator=True, simple=False):
    if not isinstance(value, list) or not 1 <= len(value) <= 32:
        raise SunlightProblem("Нужен контур участка или здания из 1–32 колец.")
    out, count = [], 0
    for raw in value:
        if not isinstance(raw, list) or not 3 <= len(raw) <= per_ring:
            raise SunlightProblem("В контуре слишком мало или слишком много точек.")
        ring = []
        for point in raw:
            if not isinstance(point, (list, tuple)) or len(point) != 2:
                raise SunlightProblem("Каждая точка контура должна содержать две координаты.")
            bound = MAX_MERCATOR if mercator else 10000000
            ring.append([_number(point[0], "Координата X", -bound, bound),
                         _number(point[1], "Координата Y", -bound, bound)])
        if ring[0] == ring[-1]:
            ring.pop()
        # Remove consecutive repetitions returned by source polygon closures.
        ring = [p for i, p in enumerate(ring) if i == 0 or p != ring[i-1]]
        count += len(ring)
        if count > total or len(ring) < 3 or area(ring) < 0.01:
            raise SunlightProblem("Контур вырожден или превышает ограничение числа точек.")
        if simple and not _simple_ring(ring):
            raise SunlightProblem("Контур пересекает сам себя. Уточните исходную геометрию.")
        out.append(ring)
    return out


def mercator_to_lonlat(x, y):
    return (math.degrees(x/EARTH_RADIUS),
            math.degrees(2*math.atan(math.exp(y/EARTH_RADIUS))-math.pi/2))


def lonlat_to_mercator(lon, lat):
    if not -180 <= lon <= 180 or not -75 <= lat <= 75:
        raise SunlightProblem("Координаты внешнего источника вне поддерживаемой области.")
    return [EARTH_RADIUS*math.radians(lon),
            EARTH_RADIUS*math.log(math.tan(math.pi/4+math.radians(lat)/2))]


def normalize_request(payload):
    if not isinstance(payload, dict):
        raise SunlightProblem("Нужны параметры текущей посадки.")
    allowed = {"rings_merc", "buildings", "date", "timezone_offset_minutes", "cadastral_numbers", "clear_site", "boundary_note", "boundary_source", "layout_buildings_count", "layout_unplaced_count"}
    if set(payload)-allowed:
        raise SunlightProblem("Переданы неизвестные параметры анализа солнца и теней.")
    if len(json.dumps(payload, ensure_ascii=False, allow_nan=True).encode()) > MAX_REQUEST_BYTES:
        raise SunlightProblem("Параметры анализа превышают 256 КБ.", 413)
    rings = _rings(payload.get("rings_merc"), total=MAX_SITE_POINTS, simple=True)
    bb = bounds(rings)
    ox, oy = (bb[0]+bb[2])/2, (bb[1]+bb[3])/2
    lon, lat = mercator_to_lonlat(ox, oy)
    if abs(lat) > 75:
        raise SunlightProblem("Пробная модель поддерживает широты от −75° до 75°.")
    k = math.cos(math.radians(lat))
    if math.hypot(bb[2]-bb[0], bb[3]-bb[1])*k > 3000:
        raise SunlightProblem("Для одной пробы нужен участок размером не более 3 км.")
    local = [[[round((p[0]-ox)*k, 4), round((p[1]-oy)*k, 4)] for p in r] for r in rings]
    if sum(area(r) for r in local) > 2000000:
        raise SunlightProblem("Для одной пробы поддерживается территория до 200 га.")
    raw_date = payload.get("date")
    if not isinstance(raw_date, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", raw_date):
        raise SunlightProblem("Укажите дату в формате ГГГГ-ММ-ДД.")
    try:
        day = date.fromisoformat(raw_date)
    except ValueError:
        raise SunlightProblem("Указана несуществующая дата.") from None
    if not 2000 <= day.year <= 2100:
        raise SunlightProblem("Выберите дату с 2000 по 2100 год.")
    offset = _number(payload.get("timezone_offset_minutes", 180), "Часовой пояс", -720, 840)
    if int(offset) != offset or offset % 15:
        raise SunlightProblem("Смещение часового пояса должно быть кратно 15 минутам.")
    boundary_source=payload.get("boundary_source","Контур из текущего проекта")
    boundary_note=payload.get("boundary_note","")
    if not isinstance(boundary_source,str) or len(boundary_source)>120 or not isinstance(boundary_note,str) or len(boundary_note)>600:
        raise SunlightProblem("Слишком длинное или некорректное описание происхождения границ.")
    clear = payload.get("clear_site", False)
    if not isinstance(clear, bool):
        raise SunlightProblem("Сценарий освобождения участка должен быть выбран явно.")
    raw_buildings = payload.get("buildings", [])
    if not isinstance(raw_buildings, list) or len(raw_buildings) > 100:
        raise SunlightProblem("В одной пробе поддерживается до 100 проектируемых корпусов.")
    proposed, ids, point_count = [], set(), 0
    for i, b in enumerate(raw_buildings):
        if not isinstance(b, dict) or set(b)-{"id","label","ring_merc","storeys","height_m","height_source"}:
            raise SunlightProblem("Неверные параметры проектируемого корпуса.")
        rid = str(b.get("id") or i+1)[:120]
        if rid in ids:
            raise SunlightProblem("У проектируемых корпусов повторяются идентификаторы.")
        ids.add(rid)
        br = _rings([b.get("ring_merc")], total=256, per_ring=256, simple=True)
        point_count += sum(map(len, br))
        if point_count > 4096:
            raise SunlightProblem("У проектируемых корпусов слишком много точек.")
        local_b = [[[round((p[0]-ox)*k,4), round((p[1]-oy)*k,4)] for p in r] for r in br]
        if any(abs(v) > 2500 for r in local_b for p in r for v in p):
            raise SunlightProblem("Проектируемый корпус находится слишком далеко от участка.")
        h = None if b.get("height_m") is None else _number(b["height_m"], "Высота корпуса", .5, 350)
        n = None if b.get("storeys") is None else _number(b["storeys"], "Этажность корпуса", .5, 100)
        proposed.append({"id":"project:"+rid,"label":str(b.get("label") or f"Корпус {i+1}")[:300],
                         "rings":local_b,"polygons":polygon_topology(local_b),"height_m":h if h is not None else n*3 if n is not None else None,
                         "height_source":"Высота из параметров проекта" if h is not None else
                             "Этажность проекта × 3 м" if n is not None else "Высота не указана",
                         "height_estimated":h is None and n is not None,"proposed":True,"source_url":"","levels":n})
    total=_number(payload.get('layout_buildings_count',len(raw_buildings)),'Полный состав корпусов',len(raw_buildings),1000)
    unplaced=_number(payload.get('layout_unplaced_count',0),'Нерасположенные корпуса',0,1000)
    if int(total)!=total or int(unplaced)!=unplaced:
        raise SunlightProblem('Число корпусов должно быть целым.')
    cadastral = payload.get("cadastral_numbers", [])
    if not isinstance(cadastral, list) or len(cadastral) > 32 or any(
            not isinstance(s,str) or not re.fullmatch(r"\d{1,2}:\d{1,2}:\d{1,7}:\d{1,9}",s) for s in cadastral):
        raise SunlightProblem("Неверный перечень кадастровых номеров.")
    return {"schema":SCHEMA,"date":raw_date,"timezone_offset_minutes":int(offset),"clear_site":clear,
            "layout":{"buildings_count":int(total),"provided_count":len(proposed),"unplaced_count":int(unplaced),
                      "missing_geometry_count":int(total)-len(proposed)},
            "site":{"rings":local,"polygons":polygon_topology(local),"area_sqm":round(compound_area(local),2),
                    "boundary_source":boundary_source,"boundary_note":boundary_note,
                    "origin_merc":[ox,oy],"meters_per_merc":k,"latitude":lat,"longitude":lon,
                    "cadastral_numbers":list(dict.fromkeys(cadastral))},"buildings":proposed}


def solar_position(latitude: float, longitude: float, instant: datetime):
    """NOAA geometric altitude and true clockwise-from-north azimuth, degrees.

    https://gml.noaa.gov/grad/solcalc/calcdetails.html
    Atmospheric refraction is deliberately not included in geometric shadows.
    """
    if instant.tzinfo is None:
        raise ValueError("Solar instant must include its timezone")
    utc = instant.astimezone(timezone.utc)
    jd = utc.timestamp()/86400+2440587.5
    t = (jd-2451545)/36525
    l = (280.46646+t*(36000.76983+t*.0003032)) % 360
    m = 357.52911+t*(35999.05029-.0001537*t)
    e = .016708634-t*(.000042037+.0000001267*t)
    rad = math.radians
    c = (math.sin(rad(m))*(1.914602-t*(.004817+.000014*t))
         +math.sin(rad(2*m))*(.019993-.000101*t)+math.sin(rad(3*m))*.000289)
    omega = 125.04-1934.136*t
    apparent = l+c-.00569-.00478*math.sin(rad(omega))
    mean_obliq = 23+(26+(21.448-t*(46.815+t*(.00059-t*.001813)))/60)/60
    obliq = mean_obliq+.00256*math.cos(rad(omega))
    dec = math.asin(math.sin(rad(obliq))*math.sin(rad(apparent)))
    y = math.tan(rad(obliq)/2)**2
    eq = 4*math.degrees(y*math.sin(2*rad(l))-2*e*math.sin(rad(m))
           +4*e*y*math.sin(rad(m))*math.cos(2*rad(l))
           -.5*y*y*math.sin(4*rad(l))-1.25*e*e*math.sin(2*rad(m)))
    minutes = utc.hour*60+utc.minute+utc.second/60+utc.microsecond/60000000
    ha = rad((minutes+eq+4*longitude) % 1440/4-180)
    lat = rad(latitude)
    z = max(-1.,min(1.,math.sin(lat)*math.sin(dec)+math.cos(lat)*math.cos(dec)*math.cos(ha)))
    altitude = 90-math.degrees(math.acos(z))
    azimuth = (math.degrees(math.atan2(math.sin(ha),math.cos(ha)*math.sin(lat)-math.tan(dec)*math.cos(lat)))+180) % 360
    return altitude, azimuth


def _bbox_overlap(a,b):
    return not (a[2] < b[0] or b[2] < a[0] or a[3] < b[1] or b[3] < a[1])


def sample_points(rings, target=900):
    bb = bounds(rings)
    width, height = bb[2]-bb[0], bb[3]-bb[1]
    step = max(.25,math.sqrt(max(width*height,.01)/target))
    nx, ny = max(1,math.ceil(width/step)), max(1,math.ceil(height/step))
    nx, ny = min(80,nx), min(80,ny)
    points = [[bb[0]+width*(ix+.5)/nx,bb[1]+height*(iy+.5)/ny]
              for ix in range(nx) for iy in range(ny)
              if point_in_rings([bb[0]+width*(ix+.5)/nx,bb[1]+height*(iy+.5)/ny],rings)]
    if not points:
        # Horizontal scanline midpoints recover narrow valid polygons without
        # silently substituting an exterior centroid for an interior point.
        for iy in range(1,20):
            yy=bb[1]+height*iy/20;crossings=[]
            for r in rings:
                for a,b in zip(r,r[1:]+r[:1]):
                    if (a[1]>yy)!=(b[1]>yy):crossings.append(a[0]+(yy-a[1])*(b[0]-a[0])/(b[1]-a[1]))
            crossings.sort()
            for a,b in zip(crossings[::2],crossings[1::2]):
                p=[(a+b)/2,yy]
                if point_in_rings(p,rings):points.append(p)
    return points[:6400], step


def _vector(b, altitude, azimuth):
    h=b.get("height_m")
    if h is None or altitude <= .1:
        return None
    length=h/math.tan(math.radians(altitude));a=math.radians(azimuth)
    return {"building_id":b["id"],"dx":round(-math.sin(a)*length,3),"dy":round(-math.cos(a)*length,3)}


def _shadow_bbox(b,v):
    bb=bounds(b["rings"]);dx,dy=v["dx"],v["dy"]
    return (min(bb[0],bb[0]+dx),min(bb[1],bb[1]+dy),max(bb[2],bb[2]+dx),max(bb[3],bb[3]+dy))


def calculate(request, neighbors):
    """Pure engine result from validated current layout plus retained source DTO."""
    deadline=time.monotonic()+60
    site=request["site"];site_bb=bounds(site["rings"]);warnings=list(neighbors.get("warnings") or [])
    known, estimated, missing, on_site, excluded = 0,0,0,0,0
    surroundings=[]
    for raw in neighbors.get("buildings",[]):
        b=dict(raw);b["proposed"]=False
        pts,_=sample_points(b["rings"],target=16)
        here=bool(pts) and sum(point_in_rings(p,site["rings"]) for p in pts)/len(pts)>=.5
        if here:
            on_site+=1
            if request["clear_site"]:
                excluded+=1;continue
        if b.get("height_m") is None:missing+=1
        elif b.get("height_estimated"):estimated+=1
        else:known+=1
        surroundings.append(b)
    proposed=request["buildings"];buildings=surroundings+proposed;by_id={b["id"]:b for b in buildings}
    layout=request.get('layout') or {'buildings_count':len(proposed),'provided_count':len(proposed),'unplaced_count':0,'missing_geometry_count':0}
    if len(by_id)!=len(buildings):
        raise SunlightProblem("В источнике повторяются идентификаторы зданий.")
    points,step=sample_points(site["rings"])
    samples={b["id"]:sample_points(b["rings"],target=9)[0] for b in surroundings}
    frames=[];affected={};tz=timezone(timedelta(minutes=request["timezone_offset_minutes"]))
    for hour in range(6,21):
        if time.monotonic()>deadline:raise SunlightProblem('Достигнут предел времени расчёта геометрии. Уменьшите размер пробной территории.',503)
        dt=datetime.fromisoformat(request["date"]+f"T{hour:02}:00:00").replace(tzinfo=tz)
        alt,azi=solar_position(site["latitude"],site["longitude"],dt)
        existing=[v for b in surroundings if (v:=_vector(b,alt,azi)) is not None]
        new=[v for b in proposed if (v:=_vector(b,alt,azi)) is not None]
        eb=[(by_id[v["building_id"]],v,_shadow_bbox(by_id[v["building_id"]],v)) for v in existing]
        nb=[(by_id[v["building_id"]],v,_shadow_bbox(by_id[v["building_id"]],v)) for v in new]
        ep=[q for q in eb if _bbox_overlap(q[2],site_bb)];np=[q for q in nb if _bbox_overlap(q[2],site_bb)]
        def shaded(p,bs):
            return any(bb[0]-1e-6<=p[0]<=bb[2]+1e-6 and bb[1]-1e-6<=p[1]<=bb[3]+1e-6
                       and shadow_contains(p,b["rings"],v["dx"],v["dy"]) for b,v,bb in bs)
        old=total=0;affected_frame=[]
        if alt>.1:
            for p in points:
                before=shaded(p,ep);old+=int(before);total+=int(before or shaded(p,np))
            for b in surroundings:
                # This compares the ground projection only, never windows or
                # facade points. Sampling and exact shadow tests are explicit.
                if not any(_bbox_overlap(q[2],bounds(b["rings"])) for q in nb):continue
                others=[q for q in eb if q[0]['id']!=b['id']]
                if any(shaded(p,nb) and not shaded(p,others) for p in samples[b["id"]]):
                    affected_frame.append(b["id"]);affected[b["id"]]=affected.get(b["id"],0)+1
        pct=lambda n:round(n/len(points)*100,1) if points and alt>.1 else None
        frame={"time":f"{hour:02}:00","solar_altitude_deg":round(alt,3),"solar_azimuth_deg":round(azi,3),
               "existing_shadows":existing,"proposed_shadows":new,"site_existing_shadow_pct":pct(old),
               "site_with_project_shadow_pct":pct(total),"site_added_shadow_pct":pct(total-old),
               "neighbor_added_shadow_count":len(affected_frame),"neighbor_compared_count":len(surroundings),
               "neighbor_added_shadow_pct":round(len(affected_frame)/len(surroundings)*100,1) if surroundings and alt>.1 else None,
               "affected_neighbor_ids":affected_frame}
        if 0<alt<=.1:frame["warning"]="Солнце у горизонта; этот кадр не рассчитан."
        frames.append(frame)
    missing_project=sum(b.get("height_m") is None for b in proposed)
    # Known-part geometric estimates remain available explicitly as model_*
    # fields. Unknown heights never become a displayed factual zero shadow.
    for f in frames:
        for field in ('site_existing_shadow_pct','site_with_project_shadow_pct','site_added_shadow_pct'):
            f['model_'+field]=f[field]
        if missing or (not neighbors.get('buildings') and not neighbors.get('complete')):
            f['site_existing_shadow_pct']=None
            f['site_with_project_shadow_pct']=None
            f['site_added_shadow_pct']=None
        f['model_neighbor_added_shadow_count']=f['neighbor_added_shadow_count']
        f['model_neighbor_added_shadow_pct']=f['neighbor_added_shadow_pct']
        if missing_project or layout['missing_geometry_count'] or layout['unplaced_count'] or not proposed:
            f['site_with_project_shadow_pct']=None
            f['site_added_shadow_pct']=None
            f['neighbor_added_shadow_count']=None
            f['neighbor_added_shadow_pct']=None
        if missing or (not neighbors.get('buildings') and not neighbors.get('complete')):
            f['neighbor_added_shadow_count']=None
            f['neighbor_added_shadow_pct']=None
    missing_items=[]
    if not neighbors.get('buildings') and not neighbors.get('complete'):
        missing_items.append('Данные окружающих зданий не получены. Отсутствие теней не установлено.')
    if missing:missing_items.append(f"Неизвестна высота {missing} зданий окружения; их тени не рассчитаны.")
    missing_project=sum(b.get("height_m") is None for b in proposed)
    if missing_project:missing_items.append(f"У {missing_project} проектируемых корпусов не указана высота или этажность.")
    if not neighbors.get("complete"):missing_items.append("Полнота данных об окружающей застройке не подтверждена.")
    layout=request.get('layout') or {'buildings_count':len(proposed),'provided_count':len(proposed),'unplaced_count':0,'missing_geometry_count':0}
    if layout['missing_geometry_count']:
        missing_items.append(f"Для {layout['missing_geometry_count']} корпусов текущей посадки нет положения на карте. Они не учтены в тенях проекта.")
    if layout['unplaced_count']:
        missing_items.append(f"В текущей посадке остаются нерасположенные корпуса: {layout['unplaced_count']}. Анализ не подтверждает размещение всего проекта.")
    if not proposed:missing_items.append("В текущей посадке нет корпусов с контуром на карте; влияние нового строительства не оценено.")
    if not points:missing_items.append("Не удалось выбрать расчётные точки внутри контура участка.")
    regulatory=["Нет расчётных точек в окнах соседних зданий.","Не проверены рельеф, ПЗЗ, ГПЗУ и весь состав ограничений участка."]
    if any(n.startswith('50:') for n in site['cadastral_numbers']):
        regulatory.append("Не проверены границы застройки индивидуальными и садовыми домами и ограничения этажности по п. 1.21 нормативов Московской области.")
    cadastral=neighbors.get('cadastral_neighbors') or {'status':'unavailable','complete':False,'plots':[],
        'candidates_count':None,'warnings':[], 'missing':['Соседние участки по НСПД не проверены.']}
    regulatory.extend(cadastral.get('missing') or [])
    if cadastral.get('status')=='unavailable':
        regulatory.append('Не удалось проверить наличие соседних участков с признаками ИЖС или садоводства по НСПД.')
    findings=[]
    for plot in cadastral.get('plots') or []:
        if plot.get('vri_signal') in {'mentions_izhs','mentions_gardening'}:
            kind='ИЖС' if plot['vri_signal']=='mentions_izhs' else 'садоводства'
            findings.append('В описании ВРИ соседнего участка '+plot['cadastral_number']+' есть признак '+kind+
                            '. Это кадастровый кандидат для проверки, а не подтверждённая граница жилой застройки.')
    for ident,_ in sorted(affected.items(),key=lambda x:-x[1])[:5]:
        findings.append("Проекция добавленной тени попадает на пятно соседнего здания «"+by_id[ident]["label"]+
                        "». Влияние на окна требует отдельной проверки.")
    status="risk_found" if affected else "needs_data" if missing_items or regulatory else "screened"
    title="Найдены места для дополнительной проверки" if affected else "Нужна дополнительная проверка"
    recommendations=[]
    if affected:
        recommendations.extend(["Проверьте окна и фактические высоты названных соседних зданий.",
            "Сравните более низкий корпус или сдвиг посадки в сторону от затрагиваемых соседей."])
    if estimated:recommendations.append("Уточните высоты зданий, которые пока оценены по этажности.")
    if on_site and not request["clear_site"]:
        recommendations.append("Уточните, какие существующие здания на участке сохраняются, а какие предполагается снести.")
    if not proposed:recommendations.append("Добавьте выбранную посадку с контурами корпусов, чтобы сравнить тени до и после строительства.")
    summary=("Это предварительная оценка теней. Общая допустимость строительства не определена; "
             "для вывода по инсоляции нужны окна, подтверждённые высоты и проектная проверка.")
    source_unavailable=not neighbors.get('buildings') and not neighbors.get('complete')
    quality={"source":neighbors.get("source") or "Источник окружения недоступен",
             "status":"unavailable" if source_unavailable else "ready" if neighbors.get("complete") and not missing and not missing_project and not layout['missing_geometry_count'] and not layout['unplaced_count'] else "partial",
             "complete":bool(neighbors.get("complete")) and not missing and not missing_project and not layout['missing_geometry_count'] and not layout['unplaced_count'],
             "objects_count":None if source_unavailable else len(surroundings),
             "height_known":None if source_unavailable else known,"height_estimated":None if source_unavailable else estimated,
             "height_missing":None if source_unavailable else missing,
             "proposed_height_missing":missing_project,"on_site_count":on_site,"on_site_excluded":excluded,
             "warnings":warnings,"missing":missing_items,"fetched_at":neighbors.get("fetched_at"),
             "source_timestamp":neighbors.get("source_timestamp"),"checked_at":neighbors.get("checked_at"),"radius_m":SOURCE_BUFFER_M}
    assumptions=["Для анализа использован контур из текущего проекта; его границы этим расчётом не подтверждаются.",
        "Рельеф принят ровным; высоты отсчитываются от общей поверхности земли.",
        "При отсутствии высоты каждый надземный этаж принят равным 3 м. Это оценка, а не обмер.",
        "Доли затенения участка оценены по сетке с шагом около "+str(round(step,1))+" м; это не нормативная инсоляция комнат.",
        "Проверка соседей относится к наземной проекции тени на пятно здания; окна и фасады на высоте не рассчитаны.",
        "Часовые кадры не определяют непрерывную продолжительность инсоляции.",
        "Неизвестные высоты не равны нулю: тени таких зданий отсутствуют в модели, поэтому солнечные участки могут быть завышены.",
        "За пределами полученной выборки окружающая застройка не проверена."]
    if site.get("boundary_note"):assumptions.append(site["boundary_note"])
    if request["clear_site"]:assumptions.append(f"Участок условно освобождён: из окружения исключено {excluded} существующих строений внутри его контура.")
    else:assumptions.append("Существующие строения на участке сохранены в модели; снос не предполагается автоматически.")
    sources=list(neighbors.get("sources") or [])
    if cadastral.get('plots') and not any(q.get('url')=='https://nspd.gov.ru/' for q in sources):
        sources.append({'name':'НСПД / ЕГРН — соседние земельные участки','url':'https://nspd.gov.ru/'})
    if any(n.startswith('50:') for n in site['cadastral_numbers']):
        sources.append({'name':'Нормативы градостроительного проектирования Московской области, п. 1.21',
         'url':'https://meganorm.ru/mega_doc/dop1/89/reshenie_soveta_deputatov_gorodskogo_okruga_serpukhov_mo_ot_66929/0/postanovlenie_pravitelstva_mo_ot_17_08_2015_N_713_30_red_ot.html'})
    return {"schema":SCHEMA,"date":request["date"],"timezone_offset_minutes":request["timezone_offset_minutes"],
            "site":site,"layout":layout,"buildings":buildings,"frames":frames,"quality":quality,"cadastral_neighbors":cadastral,
            "assessment":{"status":status,"title":title,"summary":summary,"findings":findings,
                          "recommendations":recommendations,"missing":missing_items+regulatory,"general_buildability":"not_assessed"},
            "assumptions":assumptions,"sources":sources,
            "explanation":{"author":"engine","text":summary+(" "+" ".join(findings[:2]) if findings else "")}}


def _height_number(raw):
    if isinstance(raw,bool) or raw is None:
        return None
    text=str(raw).strip().replace(',','.')
    if not re.fullmatch(r"\d+(?:\.\d+)?(?:\s*m)?",text):
        return None
    n=float(text.replace('m','').strip())
    return n if .1 <= n <= 350 else None


def _local_rings(merc_rings,site):
    ox,oy=site["origin_merc"];k=site["meters_per_merc"]
    return [[[round((p[0]-ox)*k,3),round((p[1]-oy)*k,3)] for p in r] for r in merc_rings]


def _in_source_scope(merc_rings,site):
    """Use the same full-site rectangle and physical 500m buffer as the query."""
    west,south,east,north=bounds(site['rings'])
    requested=(west-SOURCE_BUFFER_M,south-SOURCE_BUFFER_M,
               east+SOURCE_BUFFER_M,north+SOURCE_BUFFER_M)
    local=_local_rings(merc_rings,site)
    if not _bbox_overlap(bounds(local),requested):return False
    west,south,east,north=requested
    box=[[west,south],[east,south],[east,north],[west,north]]
    for ring in local:
        if any(west<=x<=east and south<=y<=north for x,y in ring):return True
        if any(segments_intersect(a,b,c,d) for a,b in zip(ring,ring[1:]+ring[:1])
               for c,d in zip(box,box[1:]+box[:1])):return True
    return any(point_in_rings(point,local) for point in box)


def _source_record(ident,label,rings,height,levels,site,url,source):
    if levels is not None and not .5<=levels<=100:
        levels=None
    h=height if height is not None else levels*3 if levels is not None else None
    return {"id":ident,"label":str(label or ident)[:300],"rings":_local_rings(rings,site),"polygons":polygon_topology(_local_rings(rings,site)),
            "height_m":h,"height_source":source+": высота в карточке" if height is not None else
               source+": этажность × 3 м" if levels is not None else source+": высота не указана",
            "height_estimated":height is None and levels is not None,"levels":levels,
            "proposed":False,"source_url":url}


def _nspd_link(record,cadastral,rings):
    raw=record.get('map_url')
    if isinstance(raw,str):
        parsed=urllib.parse.urlsplit(raw)
        if parsed.scheme=='https' and parsed.netloc=='nspd.gov.ru' and parsed.path=='/map':return raw
    bb=bounds(rings);x=(bb[0]+bb[2])/2;y=(bb[1]+bb[3])/2
    params={'thematic':'PKK','theme_id':'1','is_copy_url':'true','coordinate_x':str(x),'coordinate_y':str(y),'zoom':'18'}
    ident,layer=str(record.get('nspd_id') or ''),str(record.get('nspd_layer') or '')
    if ident.isdigit() and layer.isdigit():params['selectedCard']=ident+','+layer+','+cadastral
    return 'https://nspd.gov.ru/map?'+urllib.parse.urlencode(params)


def normalize_nspd(records,site):
    out=[];problems=[];point_count=0;seen=set()
    if not isinstance(records,list):
        raise SunlightProblem("НСПД вернула ответ без перечня зданий.",502)
    truncated=len(records)>=50  # native WMS cap, even if FEATURE_COUNT requests more
    for r in records[:MAX_SOURCE_OBJECTS]:
        if not isinstance(r,dict):continue
        ident=str(r.get("cadastral_number") or "").strip()
        if not re.fullmatch(r"\d{1,2}:\d{1,2}:\d{1,7}:\d{1,9}",ident):
            problems.append("В ответе НСПД есть здание без корректного кадастрового номера.");continue
        try:rings=_rings(r.get("contour_merc"),total=3000,per_ring=MAX_SOURCE_RING_POINTS)
        except SunlightProblem:
            problems.append("НСПД вернула здание без пригодного контура.");continue
        if not _in_source_scope(rings,site):
            problems.append("НСПД вернула здания вне запрошенного окружения; они не использованы.");continue
        if ident in seen:continue
        seen.add(ident)
        point_count+=sum(map(len,rings))
        if point_count>MAX_SOURCE_POINTS:
            truncated=True;break
        lev=_height_number(r.get("floors"))
        out.append(_source_record("nspd:"+ident,r.get("address") or ident,rings,None,lev,site,
                                  _nspd_link(r,ident,rings),"НСПД / ЕГРН"))
    if truncated:problems.append("Выборка НСПД достигла предела ответа; часть окружения могла не попасть в результат.")
    if not out:problems.append("НСПД не вернула пригодные контуры зданий; отсутствие зданий не подтверждено.")
    problems.append("Ответ карты НСПД не подтверждает, что проверены все здания вдоль границ участка.")
    return {"buildings":out,"source":"НСПД / ЕГРН","complete":False,
            "warnings":list(dict.fromkeys(problems)),"sources":[{"name":"НСПД / ЕГРН","url":"https://nspd.gov.ru/"}]}


def _join_member_rings(members):
    """Stitch relation member geometries without inventing a convex envelope."""
    pending=[];done=[];broken=0
    for member in members:
        raw=member.get("geometry")
        if not isinstance(raw,list) or len(raw)<2:broken+=1;continue
        line=[]
        try:
            for p in raw:
                lon=_number(p.get("lon"),"Долгота",-180,180);lat=_number(p.get("lat"),"Широта",-75,75)
                line.append(lonlat_to_mercator(lon,lat))
        except (AttributeError,SunlightProblem):broken+=1;continue
        if len(line)>MAX_SOURCE_RING_POINTS:broken+=1;continue
        pending.append(line)
    while pending:
        line=pending.pop(0);changed=True
        while math.dist(line[0],line[-1])>.05 and changed:
            changed=False
            for i,other in enumerate(pending):
                if math.dist(line[-1],other[0])<=.05:line+=other[1:]
                elif math.dist(line[-1],other[-1])<=.05:line+=list(reversed(other[:-1]))
                elif math.dist(line[0],other[-1])<=.05:line=other[:-1]+line
                elif math.dist(line[0],other[0])<=.05:line=list(reversed(other[1:]))+line
                else:continue
                pending.pop(i);changed=True;break
        if len(line)>=4 and math.dist(line[0],line[-1])<=.05:
            try:done.extend(_rings([line],total=3000,per_ring=MAX_SOURCE_RING_POINTS))
            except SunlightProblem:broken+=1
        else:broken+=1
    return done,broken


def normalize_osm(payload,site):
    if not isinstance(payload,dict) or not isinstance(payload.get("elements"),list):
        raise SunlightProblem("OpenStreetMap вернул ответ без перечня объектов.",502)
    raw=payload["elements"];truncated=len(raw)>MAX_SOURCE_OBJECTS;out=[];problems=[];count=0;seen=set()
    relation_way_ids=set()
    for e in raw:
        if e.get("type")=="relation":
            relation_way_ids.update(m.get("ref") for m in e.get("members",[]) if m.get("type")=="way")
    for e in raw[:MAX_SOURCE_OBJECTS]:
        typ=e.get("type");eid=e.get("id");tags=e.get("tags") or {}
        if typ not in {"way","relation"} or not isinstance(eid,int) or eid<=0 or not isinstance(tags,dict):continue
        if typ=="way" and eid in relation_way_ids:
            # The complete relation is the owner of outer/inner geometry.
            continue
        ident=f"osm:{typ}:{eid}"
        try:
            if typ=="way":
                g=e.get("geometry") or []
                if len(g)<4 or g[0]!=g[-1]:raise SunlightProblem("Незамкнутый контур OSM.")
                rings=_rings([[lonlat_to_mercator(_number(p.get('lon'),'Долгота',-180,180),
                                                  _number(p.get('lat'),'Широта',-75,75)) for p in g]],
                             total=3000,per_ring=MAX_SOURCE_RING_POINTS)
            else:
                members=e.get("members")
                if not isinstance(members,list) or len(members)>128:raise SunlightProblem("Неполная геометрия отношения OSM.")
                outer,bad1=_join_member_rings([m for m in members if m.get("role", "outer") in ("outer","")])
                inner,bad2=_join_member_rings([m for m in members if m.get("role")=="inner"])
                if not outer or bad1 or bad2:raise SunlightProblem("Не удалось собрать все кольца отношения OSM.")
                rings=outer+inner
        except (SunlightProblem,AttributeError,TypeError,KeyError):
            problems.append("У части объектов OpenStreetMap нет пригодного полного контура.");continue
        if not _in_source_scope(rings,site):
            problems.append("OpenStreetMap вернул здания вне запрошенного окружения; они не использованы.");continue
        if ident in seen:continue
        seen.add(ident)
        count+=sum(map(len,rings))
        if count>MAX_SOURCE_POINTS:truncated=True;break
        h=_height_number(tags.get("height"));lev=_height_number(tags.get("building:levels"))
        label=" ".join(str(tags.get(k) or "").strip() for k in ("addr:street","addr:housenumber")).strip()
        b=_source_record(ident,label or tags.get("name") or f"Объект OSM {eid}",rings,h,lev,site,
                         f"https://www.openstreetmap.org/{typ}/{eid}","OpenStreetMap")
        out.append(b)
    if payload.get("map_api_limited") is True:truncated=True
    if payload.get("remark"):
        problems.append("OpenStreetMap сообщил о неполном выполнении запроса.");truncated=True
    if truncated:problems.append("Выборка OpenStreetMap ограничена размером ответа; часть окружения могла не попасть в результат.")
    problems.append("OpenStreetMap не является полной инвентаризацией существующей застройки; полнота окружения не подтверждена.")
    if not out:problems.append("В ответе OpenStreetMap не найдено пригодных контуров; это не подтверждает отсутствие зданий.")
    map_api=payload.get("source_adapter")=="osm-map-api-v1"
    if map_api:problems.append("Контуры получены через официальный API карты OpenStreetMap после отказа основного сервиса окружения.")
    return {"buildings":out,"source":"OpenStreetMap — официальный API карты" if map_api else "OpenStreetMap (резервный источник)","complete":False,
            "warnings":list(dict.fromkeys(problems)),"source_timestamp":(payload.get("osm3s") or {}).get("timestamp_osm_base"),
            "sources":[{"name":"OpenStreetMap contributors / ODbL","url":"https://www.openstreetmap.org/copyright"}]}


def collect_neighbors(request,nspd_fetch,osm_fetch,land_fetch=None,land_point_fetch=None):
    """One bounded NSPD attempt, then a clearly attributed OSM fallback.

    The rectangle includes the ENTIRE site plus a 500m buffer, rather than a
    centroid circle which would lose neighbors of distant cadastral parcels.
    All URLs are constructed by the trusted engine adapter, never by the client.
    """
    s=request["site"];k=s["meters_per_merc"];ox,oy=s["origin_merc"];bb=bounds(s["rings"])
    west,south=mercator_to_lonlat(ox+(bb[0]-SOURCE_BUFFER_M)/k,oy+(bb[1]-SOURCE_BUFFER_M)/k)
    east,north=mercator_to_lonlat(ox+(bb[2]+SOURCE_BUFFER_M)/k,oy+(bb[3]+SOURCE_BUFFER_M)/k)
    query_bounds=(west,south,east,north);fail=[];nspd=None
    try:
        nspd=normalize_nspd(nspd_fetch(query_bounds),s)
        fail.extend(nspd["warnings"])
        if nspd["buildings"]:fail.append("Данных НСПД недостаточно для полной модели высот; проверен резервный источник.")
    except Exception as exc:
        fail.append("Не удалось получить окружение из НСПД: "+str(getattr(exc,'detail',None) or exc)[:180])
    try:
        osm=normalize_osm(osm_fetch(query_bounds),s)
        osm["warnings"]=list(dict.fromkeys(fail+osm["warnings"]))
        osm["fetched_at"]=datetime.now(timezone.utc).isoformat()
        if osm["buildings"]:return _with_cadastral_neighbors(osm,request,query_bounds,land_fetch,land_point_fetch)
        fail.extend(osm["warnings"])
    except Exception as exc:
        fail.append("Не удалось получить окружение из OpenStreetMap: "+str(getattr(exc,'detail',None) or exc)[:180])
    if nspd and nspd["buildings"]:
        nspd["complete"]=False;nspd["warnings"]=list(dict.fromkeys(fail));nspd["fetched_at"]=datetime.now(timezone.utc).isoformat();return _with_cadastral_neighbors(nspd,request,query_bounds,land_fetch,land_point_fetch)
    result={"buildings":[],"complete":False,"source":"Окружение не получено","warnings":list(dict.fromkeys(fail)),
            "fetched_at":None,"checked_at":datetime.now(timezone.utc).isoformat(),"sources":[{"name":"НСПД","url":"https://nspd.gov.ru/"},
                  {"name":"OpenStreetMap contributors / ODbL","url":"https://www.openstreetmap.org/copyright"}]}
    return _with_cadastral_neighbors(result,request,query_bounds,land_fetch,land_point_fetch)


def _vri_signal(vri):
    text=re.sub(r"\s+"," ",vri.lower().replace("ё","е"))
    if any(w in text for w in ("индивидуального жилищного строительства","индивидуальное жилищное строительство","индивидуальных жилых домов")) or re.search(r"(?<![а-яa-z])ижс(?![а-яa-z])",text):
        return "mentions_izhs"
    if any(w in text for w in ("для садоводства","ведения садоводства","ведение садоводства","садовый земельный","садовых домов")):
        return "mentions_gardening"
    return "other_or_unclear"


def normalize_neighbor_parcels(records,request):
    if not isinstance(records,list):raise SunlightProblem("НСПД вернула ответ без перечня соседних участков.",502)
    s=request['site'];own=set(s['cadastral_numbers']);plots=[];seen=set();warnings=[];point_count=0;excluded=0;outside=0
    truncated=len(records)>=50
    for r in records[:MAX_SOURCE_OBJECTS]:
        if not isinstance(r,dict):continue
        cad=str(r.get('cadastral_number') or '').strip()
        if not re.fullmatch(r"\d{1,2}:\d{1,2}:\d{1,7}:\d{1,9}",cad):
            warnings.append("У части участков НСПД нет корректного кадастрового номера.");continue
        try:merc=_rings(r.get('contour_merc'),total=3000,per_ring=MAX_SOURCE_RING_POINTS)
        except SunlightProblem:
            warnings.append("У части участков НСПД нет пригодного контура.");continue
        if not _in_source_scope(merc,s):
            outside+=1
            warnings.append("НСПД вернула участки вне запрошенного окружения; они не использованы.");continue
        if cad in seen:continue
        seen.add(cad)
        if cad in own:excluded+=1;continue
        point_count+=sum(map(len,merc))
        if point_count>MAX_SOURCE_POINTS:truncated=True;break
        rings=_local_rings(merc,s);pts,_=sample_points(rings,target=25)
        if pts and all(point_in_rings(p,s['rings']) for p in pts):
            # Some source parcels have no number in the project metadata but
            # are already represented by one of its current 22/32 contours.
            excluded+=1;continue
        vri=str(r.get('permitted_use') or '')[:1000]
        if not vri:warnings.append('У части соседних участков в ответе отсутствует описание ВРИ.')
        plots.append({'cadastral_number':cad,'rings':rings,'polygons':polygon_topology(rings),
                      'address':str(r.get('address') or '')[:300],'permitted_use':vri,
                      'source_url':_nspd_link(r,cad,merc),
                      'vri_signal':_vri_signal(vri)})
    if truncated:warnings.append("Выборка соседних участков достигла предела ответа НСПД; часть окружения могла не попасть в результат.")
    if not plots:warnings.append("Пригодные внешние участки в ответе не найдены; отсутствие ИЖС или садовых домов этим не подтверждено.")
    missing=["Граница индивидуальной или садовой жилой застройки и исключения из региональных требований не подтверждены."]
    if warnings:missing.append("Полнота кадастровой выборки соседних участков не подтверждена.")
    warnings.append("Ответ карты НСПД не подтверждает полный охват соседних участков по всей границе проекта.")
    if "Полнота кадастровой выборки соседних участков не подтверждена." not in missing:
        missing.append("Полнота кадастровой выборки соседних участков не подтверждена.")
    unavailable=bool(outside and not plots)
    return {'status':'unavailable' if unavailable else 'partial','complete':False,'plots':plots,
            'candidates_count':None if unavailable else sum(p['vri_signal']!='other_or_unclear' for p in plots),
            'own_parcels_excluded':excluded,'outside_scope_count':outside,
            'warnings':list(dict.fromkeys(warnings)),'missing':missing,'source':'НСПД / ЕГРН: соседние земельные участки',
            'fetched_at':None if unavailable else datetime.now(timezone.utc).isoformat(),
            **({'checked_at':datetime.now(timezone.utc).isoformat()} if unavailable else {})}


def exterior_samples(request):
    """Eight support points, 30m outside the envelope of ALL site rings."""
    site=request['site'];points=[p for r in site['rings'] for p in r];out=[]
    ox,oy=site['origin_merc'];k=site['meters_per_merc']
    for i in range(8):
        a=math.radians(i*45);ux,uy=math.sin(a),math.cos(a)
        p=max(points,key=lambda q:q[0]*ux+q[1]*uy)
        q=[p[0]+30*ux,p[1]+30*uy]
        # The support construction is outside every ring even for concave or
        # disconnected sites, rather than stepping into a different own parcel.
        if point_in_rings(q,site['rings']):
            out.append({'index':i+1,'status':'skip','detail':'Не удалось выбрать точку вне всех контуров.'});continue
        lon,lat=mercator_to_lonlat(ox+q[0]/k,oy+q[1]/k)
        out.append({'index':i+1,'point':q,'latitude':lat,'longitude':lon})
    return out


def _with_cadastral_neighbors(result,request,query_bounds,land_fetch,land_point_fetch=None):
    records=[];errors=[];data=None;samples=[]
    try:
        if land_fetch is None:raise SunlightProblem("Кадастровый источник соседних участков не подключён.",503)
        records=land_fetch(query_bounds);data=normalize_neighbor_parcels(records,request);records=list(records)
    except Exception as exc:
        records=[]
        errors.append("Не удалось получить соседние участки рамкой НСПД: "+str(getattr(exc,'detail',None) or exc)[:180])
    if (data is None or not data['complete']) and land_point_fetch is not None:
        def ask(sample):
            if sample.get('status')=='skip':return sample,[]
            try:
                found=land_point_fetch(sample['latitude'],sample['longitude'])
                valid=[];unmatched=0
                for record in found if isinstance(found,list) else []:
                    if not isinstance(record,dict) or record.get('kind') not in (None,'land'):continue
                    try:rings=_local_rings(_rings(record.get('contour_merc'),total=3000,per_ring=MAX_SOURCE_RING_POINTS),request['site'])
                    except SunlightProblem:unmatched+=1;continue
                    if point_in_rings(sample['point'],rings):valid.append(record)
                    else:unmatched+=1
                return {**sample,'status':'error' if unmatched and not valid else 'ok',
                        'records_count':len(valid),'unmatched_count':unmatched,
                        **({'detail':'НСПД вернула участки вне проверяемой точки.'} if unmatched and not valid else {})},valid
            except Exception as exc:
                return {**sample,'status':'error','detail':str(getattr(exc,'detail',None) or exc)[:180]},[]
        with concurrent.futures.ThreadPoolExecutor(max_workers=2,thread_name_prefix='sunlight-parcel') as pool:
            for witness,found in pool.map(ask,exterior_samples(request)):
                samples.append(witness);records.extend(found)
        data=normalize_neighbor_parcels(records,request)
        data['complete']=False;data['status']='partial'
        data['evidence_mode']='point_samples' if errors else 'frame_and_point_samples'
        data['samples']=samples
        data['warnings'].append('Дополнительно проверены до 8 точек снаружи всех контуров участка; это выборка точек, а не полный кадастровый перечень окружения.')
        if any(q['status']!='ok' for q in samples):
            data['warnings'].append('Не все наружные точки удалось проверить по НСПД.')
        data['missing'].append('Полнота кадастрового окружения по точечной выборке не подтверждена.')
        if not data['plots'] and (data.get('outside_scope_count') or all(q['status']!='ok' for q in samples)):
            data['status']='unavailable';data['candidates_count']=None
            data['checked_at']=data.get('fetched_at') or data.get('checked_at') or datetime.now(timezone.utc).isoformat();data['fetched_at']=None
    if data is None:
        data={'status':'unavailable','complete':False,'plots':[],'candidates_count':None,
              'warnings':[],'missing':['Соседние участки и признаки ИЖС/садоводства по НСПД не проверены.'],
              'source':'НСПД / ЕГРН: соседние земельные участки','fetched_at':None,
              'checked_at':datetime.now(timezone.utc).isoformat()}
    data['warnings']=list(dict.fromkeys(errors+data['warnings']))
    result['cadastral_neighbors']=data
    return result


def source_cache_ttl(source):
    return SOURCE_TTL if source and source.get('buildings') and (source.get('cadastral_neighbors') or {}).get('status')!='unavailable' else 300


def source_cache_fresh(source,now,scope_key=None):
    return (bool(source) and (scope_key is None or source.get('_scope_key')==scope_key)
            and now-source.get('_cached_at',0)<source_cache_ttl(source))


class Service:
    """Small disk-backed, bounded, bearer-key jobs shared by both app workers."""
    schema = SCHEMA
    busy_detail = "Сейчас выполняется несколько анализов солнца и теней. Повторите запрос позже."

    def normalize(self, payload):
        return normalize_request(payload)

    def __init__(self,directory: Path,collector: Callable,*,executor=None,clock=time.time):
        self.directory=Path(directory);self.collector=collector;self.clock=clock
        self.executor=executor or concurrent.futures.ThreadPoolExecutor(max_workers=1,thread_name_prefix="site-sunlight")
        self._slots=threading.BoundedSemaphore(MAX_ACTIVE)

    def _read(self,path):
        try:
            if path.stat().st_size>MAX_JOB_BYTES:return None
            d=json.loads(path.read_text(encoding='utf-8'));return d if isinstance(d,dict) else None
        except (OSError,ValueError,RecursionError):return None

    def _write(self,path,data):
        raw=json.dumps(data,ensure_ascii=False,allow_nan=False,separators=(',',':')).encode()
        if len(raw)>MAX_JOB_BYTES:raise SunlightProblem("Результат анализа превышает допустимый размер.",413)
        self.directory.mkdir(parents=True,exist_ok=True)
        temp=path.with_suffix('.'+secrets.token_hex(8)+'.tmp')
        fd=os.open(temp,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600)
        try:
            with os.fdopen(fd,'wb') as f:f.write(raw)
            os.replace(temp,path)
        finally:temp.unlink(missing_ok=True)
        if path.name.startswith('job-'):
            self._write(path.with_name('meta-'+path.name[4:]),
                        {**{k:data[k] for k in ('key','status','created_at') if k in data},'bytes':len(raw)})

    def _metadata(self,path):
        meta=path.with_name('meta-'+path.name[4:]);d=self._read(meta)
        if d:return d
        try:
            stat=path.stat()
            if stat.st_size<=4096:return self._read(path)
            # A retained result without metadata is not decoded in admission.
            # It cannot be an active pending record (those are always tiny).
            return {'status':'ready','created_at':stat.st_mtime}
        except OSError:return None

    def _unlink_job(self,path):
        path.unlink(missing_ok=True)
        path.with_name('meta-'+path.name[4:]).unlink(missing_ok=True)

    @contextmanager
    def _lock(self):
        self.directory.mkdir(parents=True,exist_ok=True)
        lock=self.directory/'admission.lock'
        try:fd=os.open(lock,os.O_CREAT|os.O_EXCL|os.O_WRONLY,0o600)
        except FileExistsError:
            try:
                if self.clock()-lock.stat().st_mtime>30:lock.unlink(missing_ok=True)
            except OSError:pass
            raise SunlightProblem("Другой анализ уже ставится в очередь. Повторите запрос через несколько секунд.",429) from None
        os.close(fd)
        try:yield
        finally:lock.unlink(missing_ok=True)

    def _clean(self):
        now=self.clock();active=0;retained=[]
        for p in self.directory.glob('job-*.json'):
            d=self._metadata(p)
            if d and d.get('status')=='pending':
                if now-d.get('created_at',0)<PENDING_TTL:active+=1
                else:
                    d={**d,'status':'error','detail':'Анализ не завершился за отведённое время. Откройте окно заново.'};self._write(p,d)
            if not d or now-d.get('created_at',0)>JOB_TTL:self._unlink_job(p)
            else:retained.append((d.get('created_at',0),p))
        remaining=len(retained)
        for _,p in sorted(retained):
            if remaining<MAX_RETAINED_JOBS:break
            d=self._metadata(p)
            if d and d.get('status')!='pending':self._unlink_job(p);remaining-=1
        for p in self.directory.glob('meta-*.json'):
            if not p.with_name('job-'+p.name[5:]).exists():p.unlink(missing_ok=True)
        for pattern,limit,ttl in [('source-*.json',MAX_RETAINED_SOURCES,SOURCE_TTL),('input-*.json',MAX_RETAINED_JOBS,JOB_TTL)]:
            ps=[]
            for p in self.directory.glob(pattern):
                try:
                    mt=p.stat().st_mtime
                    if now-mt>ttl:p.unlink(missing_ok=True)
                    else:ps.append((mt,p))
                except OSError:pass
            for _,p in sorted(ps)[:max(0,len(ps)-limit)]:p.unlink(missing_ok=True)
        for p in self.directory.glob('source-*.lock'):
            try:
                if now-p.stat().st_mtime>90:p.unlink(missing_ok=True)
            except OSError:pass
        for p in self.directory.glob('*.tmp'):
            try:
                if now-p.stat().st_mtime>PENDING_TTL:p.unlink(missing_ok=True)
            except OSError:pass
        return active

    def build(self,payload):
        req=self.normalize(payload);raw=json.dumps(req,sort_keys=True,separators=(',',':')).encode()
        digest=hashlib.sha256(raw).hexdigest();now=self.clock()
        with self._lock():
            active=self._clean();index=self.directory/f'input-{digest}.json';old=self._read(index)
            if old and re.fullmatch(r'[0-9a-f]{40}',str(old.get('key') or '')):
                found=self._read(self.directory/f'job-{old["key"]}.json')
                until=(found.get('created_at',0)+PENDING_TTL if found and found.get('status')=='pending'
                       else (found or {}).get('cache_until',0))
                if found and found.get('schema')==self.schema and found.get('status') in {'pending','ready'} and now<until:
                    return self._public(found,reused=True)
            if active>=MAX_ACTIVE:raise SunlightProblem(self.busy_detail,429)
            if not self._slots.acquire(blocking=False):
                raise SunlightProblem('Исполнитель анализа занят. Повторите запрос позже.',429)
            key=secrets.token_hex(20);job={'key':key,'status':'pending','created_at':now,'schema':self.schema}
            try:
                self._write(self.directory/f'job-{key}.json',job);self._write(index,{'key':key,'created_at':now})
                self.executor.submit(self._run,key,req,now)
            except Exception:
                self._slots.release()
                self._write(self.directory/f'job-{key}.json',{**job,'status':'error','detail':'Не удалось запустить фоновый анализ. Повторите запрос.'})
                raise SunlightProblem("Не удалось запустить фоновый анализ.",503) from None
        return {'key':key,'status':'pending'}

    def _run(self,key,req,created):
        path=self.directory/f'job-{key}.json'
        try:
            current=self._read(path)
            if not current or current.get('status')!='pending' or self.clock()-created>PENDING_TTL:return
            s=req['site'];source_key=hashlib.sha256(json.dumps({'rings':s['rings'],'origin':s['origin_merc'],'cadastral':s['cadastral_numbers'],'v':SCHEMA},sort_keys=True,separators=(',',':')).encode()).hexdigest()
            source_path=self.directory/f'source-{source_key}.json';source=self._read(source_path)
            if not source_cache_fresh(source,self.clock(),source_key):
                lock=source_path.with_suffix('.lock');took=False
                try:
                    fd=os.open(lock,os.O_CREAT|os.O_EXCL|os.O_WRONLY,0o600);os.close(fd);took=True
                except FileExistsError:
                    # A different date/layout job can share this source query.
                    # Wait in the worker (not in the HTTP request) for at most
                    # a minute; no second upstream sweep runs concurrently.
                    for _ in range(120):
                        candidate=self._read(source_path)
                        if source_cache_fresh(candidate,self.clock(),source_key):
                            source=candidate;break
                        time.sleep(.5)
                    else:
                        try:
                            if self.clock()-lock.stat().st_mtime>90:lock.unlink(missing_ok=True)
                        except OSError:pass
                        raise SunlightProblem('Другой запрос ещё получает окружение участка. Повторите анализ позже.',503)
                if took:
                    try:
                        source=self.collector(req);source['_cached_at']=self.clock();source['_scope_key']=source_key;self._write(source_path,source)
                    finally:lock.unlink(missing_ok=True)
            result=calculate(req,source);result['key']=key
            current=self._read(path)
            if not current or current.get('status')!='pending':return
            source_until=source.get('_cached_at',created)+source_cache_ttl(source)
            self._write(path,{'key':key,'status':'ready','created_at':created,'result':result,'schema':SCHEMA,
                              'cache_until':min(created+JOB_TTL,source_until),'source_refresh_at':source_until})
        except Exception as exc:
            logging.getLogger(__name__).exception('Background sunlight analysis failed')
            detail=exc.detail if isinstance(exc,SunlightProblem) else 'Не удалось обработать геометрию; повторите запрос или уточните контуры.'
            self._write(path,{'key':key,'status':'error','created_at':created,'schema':SCHEMA,
                             'detail':'Не удалось завершить анализ солнца и теней. '+detail})
        finally:
            self._slots.release()

    def _public(self,d,reused=False):
        out={k:d[k] for k in ('key','status','result','detail') if k in d}
        if d.get('status')=='ready':
            iso=lambda value:datetime.fromtimestamp(value,timezone.utc).isoformat() if isinstance(value,(float,int)) else None
            out['cache']={'reused':reused,'result_expires_at':iso(d.get('cache_until')),
                          'source_refresh_at':iso(d.get('source_refresh_at'))}
        return out

    def poll(self,key):
        if not isinstance(key,str) or not re.fullmatch(r'[0-9a-f]{40}',key):
            raise SunlightProblem("Неверный номер анализа солнца и теней.")
        p=self.directory/f'job-{key}.json';d=self._read(p)
        if not d or d.get('schema')!=self.schema or self.clock()-d.get('created_at',0)>JOB_TTL:
            raise SunlightProblem("Результат анализа истёк или не найден. Откройте окно заново.",404)
        if d.get('status')=='pending' and self.clock()-d.get('created_at',0)>PENDING_TTL:
            d={**d,'status':'error','detail':'Анализ не завершился за отведённое время. Откройте окно заново.'};self._write(p,d)
        return self._public(d)
