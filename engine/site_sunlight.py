"""Explicit background shadow screening for the current TEP massing window.

Executed by main_legacy in the engine namespace. Calculations and source DTOs
live in a pure module. This route never calculates or changes project finance.
"""
import developaid_site_sunlight as site_sunlight
from starlette.concurrency import run_in_threadpool as _sunlight_threadpool

_SITE_SUNLIGHT_SERVICE = None
_SITE_SUNLIGHT_SERVICE_LOCK = threading.Lock()


def _site_sunlight_nspd_layer(bounds,layer,timeout=8):
    west,south,east,north=bounds
    min_x,min_y=site_sunlight.lonlat_to_mercator(west,south)
    max_x,max_y=site_sunlight.lonlat_to_mercator(east,north)
    params=urllib.parse.urlencode({
        'REQUEST':'GetFeatureInfo','SERVICE':'WMS','VERSION':'1.3.0','INFO_FORMAT':'application/json',
        'FORMAT':'image/png','STYLES':'','TRANSPARENT':'true','QUERY_LAYERS':layer,'LAYERS':layer,
        'WIDTH':1,'HEIGHT':1,'I':0,'J':0,'CRS':'EPSG:3857','BBOX':f'{min_x},{min_y},{max_x},{max_y}',
        'FEATURE_COUNT':'501',
    })
    response=_land_fetch_json(f'{_NSPD_BASE_URL}/api/aeggis/v3/{layer}/wms?{params}',
        service='НСПД: объекты окружения',timeout=timeout,
        headers={'Referer':f'{_NSPD_BASE_URL}/map?thematic=Default&zoom=17&baselayerid=235&active_layers={layer}'})
    return [_normalize_nspd_feature(f) for f in _nspd_features(response)]


def _site_sunlight_nspd(bounds):
    return _site_sunlight_nspd_layer(bounds,36049)


def _site_sunlight_land(bounds):
    return _site_sunlight_nspd_layer(bounds,36048)


def _site_sunlight_osm(bounds):
    west,south,east,north=bounds
    bbox=f'{south},{west},{north},{east}'
    # One fixed provider URL and a numeric, validated server-built bbox. Tags,
    # relations and full member geometry are all required, unlike out tags geom.
    query=('[out:json][timeout:25][maxsize:8388608];('
        f'way["building"]({bbox});relation["building"]({bbox});'
        f'way["building:part"]({bbox}););out body geom 501;')
    data=urllib.parse.urlencode({'data':query}).encode('utf-8')
    deadline=time.monotonic()+32
    try:
        return _land_fetch_json('https://overpass-api.de/api/interpreter',service='OpenStreetMap: здания окружения',
            data=data,timeout=32,headers={'Content-Type':'application/x-www-form-urlencoded'})
    except HTTPException as exc:
        # Access refusals and rate limits are not retried through another API.
        if exc.status_code<500 or time.monotonic()>=deadline:raise
        import developaid_site_osm_map as osm_map
        try:return osm_map.fetch_map(bounds,deadline=deadline,user_agent=USER_AGENT)
        except osm_map.MapProblem as fallback:
            raise HTTPException(502,str(exc.detail)[:180]+' '+str(fallback)) from None


def _site_sunlight_land_point(lat,lng):
    # The legacy point helper intentionally swallows provider exceptions for
    # other callers. A source witness needs a distinct failure/empty contract.
    x,y=site_sunlight.lonlat_to_mercator(lng,lat)
    search_error=None
    try:
        found=[_normalize_nspd_feature(f) for f in _nspd_search_features(f'{lat} {lng}',timeout=4)]
    except HTTPException as exc:
        found=[];search_error=str(exc.detail)
    matched=[]
    for r in found:
        if r.get('kind')!='land':continue
        try:rings=site_sunlight._rings(r.get('contour_merc'),total=3000,per_ring=1500)
        except site_sunlight.SunlightProblem:continue
        if site_sunlight.point_in_rings((x,y),rings):matched.append(r)
    if matched:return matched
    # Text search may be genuinely empty or identify only the building at the
    # point. The explicit LAND request must succeed before empty is a witness.
    delta=.5/math.cos(math.radians(lat))
    west,south=site_sunlight.mercator_to_lonlat(x-delta,y-delta)
    east,north=site_sunlight.mercator_to_lonlat(x+delta,y+delta)
    try:
        return _site_sunlight_nspd_layer((west,south,east,north),36048,timeout=4)
    except HTTPException as exc:
        detail='Не удалось проверить земельный участок в контрольной точке: '+str(exc.detail)
        if search_error:detail+='; поиск по координатам также не ответил: '+search_error
        raise HTTPException(exc.status_code,detail) from None


def _site_sunlight_collect(request):
    return site_sunlight.collect_neighbors(request,_site_sunlight_nspd,_site_sunlight_osm,
                                           _site_sunlight_land,_site_sunlight_land_point)


def _site_sunlight_service():
    global _SITE_SUNLIGHT_SERVICE
    with _SITE_SUNLIGHT_SERVICE_LOCK:
        if _SITE_SUNLIGHT_SERVICE is None:
            _SITE_SUNLIGHT_SERVICE=site_sunlight.Service(
                Path(os.getenv('DEVELOPAID_DATA_DIR') or 'data')/'site-sunlight',_site_sunlight_collect)
    return _SITE_SUNLIGHT_SERVICE


def _site_sunlight_admit(payload):
    url=_core_api_url('/site-massing/sunlight/build')
    if url:
        site_sunlight.normalize_request(payload)
        return _core_post(url,payload,15)
    return _site_sunlight_service().build(payload)


@app.post('/site-massing/sunlight/build')
async def site_sunlight_build_route(request: Request):
    # Bound the raw body before decoding, including chunked requests.
    raw=bytearray()
    async for piece in request.stream():
        if len(piece)>site_sunlight.MAX_REQUEST_BYTES-len(raw):
            raise HTTPException(413,'Параметры анализа превышают 256 КБ.')
        raw.extend(piece)
    try:
        payload=json.loads(raw)
        result=await _sunlight_threadpool(_site_sunlight_admit,payload)
        return JSONResponse(result,headers={'Cache-Control':'private, no-store'})
    except (json.JSONDecodeError,UnicodeError,RecursionError):
        raise HTTPException(400,'Нужны корректные JSON-параметры анализа.') from None
    except site_sunlight.SunlightProblem as exc:
        raise HTTPException(exc.status,exc.detail) from None


@app.get('/site-massing/sunlight/{key}')
def site_sunlight_poll_route(key: str):
    try:
        if not re.fullmatch(r'[0-9a-f]{40}',key or ''):
            raise site_sunlight.SunlightProblem('Неверный номер анализа солнца и теней.')
        url=_core_api_url('/site-massing/sunlight/'+key)
        result=_land_fetch_json(url,service='Анализ солнца и теней',timeout=15) if url else _site_sunlight_service().poll(key)
        return JSONResponse(result,headers={'Cache-Control':'private, no-store'})
    except site_sunlight.SunlightProblem as exc:
        raise HTTPException(exc.status,exc.detail) from None
