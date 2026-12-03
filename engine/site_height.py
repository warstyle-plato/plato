"""Readonly joint height/count/placement exploration over native geometry.

Executed in the core namespace. Does not call calculate, Platon, providers,
project saves or plan lookup. Public input is never legal verification.
"""
# ruff: noqa
import developaid_site_height as site_height


def _site_height_hash(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False,
                                    separators=(",", ":"), allow_nan=False).encode()).hexdigest()


def site_height_legal_context(x, metadata, screening=None):
    """Evidence DTO; saved/client data may identify a risk, never certify law."""
    cads = sorted(set(metadata.get('site_cadastral_numbers') or []))
    mapped = metadata.get('site_rings_merc') or []
    rings = mapped or metadata.get('schematic_rings_m') or []
    own = [r for r in (x.get('_land_lookup') or {}).get('results', []) if isinstance(r, dict)]
    uses = [{'cadastral_number': r.get('cadastral_number'), 'permitted_use': r.get('permitted_use'),
             'source_url': r.get('map_url'), 'source_date': ((x.get('_land_lookup') or {}).get('source') or {}).get('requested_at')}
            for r in own if r.get('cadastral_number') in cads]
    unknowns = ['Не установлены применимые к этим участкам предельные параметры по правилам землепользования и застройки или градостроительному плану.',
                'Не проверены режим охраняемых территорий, подъезды, пожарные проезды и обеспеченность парковками.',
                'Не установлены нормативная граница соседней индивидуальной или садовой застройки, применимость переходных ограничений и допустимая высота у этой границы.',
                'Не проверена нормативная инсоляция: нужны высоты соседних зданий и расположение окон.']
    risks = []
    for r in uses:
        use = str(r.get('permitted_use') or '').lower()
        if any(s in use for s in ('подсобн', 'малоэтаж', 'индивидуаль', 'садов')):
            risks.append('Назначение участка ' + str(r['cadastral_number']) + ': ' + str(r.get('permitted_use')) + '. Возможность многоквартирного строительства не подтверждена.')
    findings = []
    for p in (screening or {}).get('parcels', []) if isinstance(screening, dict) else []:
        if not isinstance(p, dict) or p.get('cadastral_number') not in cads:continue
        for f in p.get('findings') or []:
            if isinstance(f, dict):findings.append({'cadastral_number': p.get('cadastral_number'), **f})
    if findings:
        risks.append('В переданной проверке участков есть ограничения. Их границы и режим нужно проверить по документам; сравнение ниже остаётся исследованием геометрии.')
    return {'status': 'unknown', 'permission': 'not_assessed', 'verification': 'unverified',
            'scope': {'cadastral_numbers': cads, 'geometry_sha256': _site_height_hash(rings),
                      'ring_count': len(rings), 'geometry_basis': 'mapped_merc' if mapped else 'schematic_m', 'complete': False},
            'source': {'kind': 'saved_project_evidence', 'url': None, 'edition': None, 'date': None},
            'limits': {'max_floors': None, 'max_height_m': None}, 'conflicts': [], 'unknowns': unknowns,
            'risks': risks, 'own_land_uses': uses, 'screening_findings': findings,
            'assumptions': ['Незаполненный предел 25 этажей и доля застройки 30% — допущения расчёта, а не разрешённые параметры.',
                            'Наличие индивидуальных домов рядом само по себе не устанавливает единый предел этажности всего участка.']}


def _site_height_verified_limits(context, scope):
    """Only a complete server-resolved, document-bound envelope can constrain.

    Public route never accepts this argument. Partial points, a user checkbox,
    a missing document edition or a different geometry are not verification.
    Spatial transition constraints are intentionally not invented here.
    """
    if not isinstance(context, dict) or context.get('verification') != 'verified':return None
    s = context.get('scope') or {}; doc = context.get('source') or {}; limits = context.get('limits') or {}
    if (not scope['cadastral_numbers'] or scope.get('geometry_basis') != 'mapped_merc'
            or s.get('complete') is not True or sorted(s.get('cadastral_numbers') or []) != scope['cadastral_numbers']
            or s.get('geometry_sha256') != scope['geometry_sha256'] or context.get('conflicts')
            or context.get('unknowns') or doc.get('kind') not in ('pzz', 'gpzu')
            or not str(doc.get('url') or '').startswith('https://') or not doc.get('edition') or not doc.get('date')):
        return None
    try:
        floors, height = float(limits['max_floors']), float(limits['max_height_m'])
        if not (math.isfinite(floors) and math.isfinite(height) and floors > 0 and height > 0):return None
    except (KeyError, ValueError, TypeError):return None
    return {'max_floors': floors, 'max_height_m': height}


def site_height_assessment(payload, *, verified_context=None):
    """Pure result: copies actual program, evaluates at most8×4 native layouts."""
    x = copy.deepcopy(DEFAULT_INPUTS); x.update(copy.deepcopy(payload['inputs']))
    t = copy.deepcopy(payload['tep']); ph = copy.deepcopy(payload['phasing'])
    if without_housing(x):raise site_sunlight.SunlightProblem('Сравнение этажности сейчас доступно для проекта с жильём.')
    gns = residential_above_gns(x, t)
    if not 0 < gns <= 5_000_000:raise site_sunlight.SunlightProblem('Для сравнения нужна жилая площадь не более 5 млн м².')
    count = int(ph.get('phase_count') or 1)
    per, _ = _phase_tep_product_rows(t, ph, count)
    phases = [{'phase': i + 1, 'above_gns_sqm': residential_above_gns(x, row)} for i, row in enumerate(per)]
    baseline = site_massing(x, t); metadata = {}
    base_site = _layout_site(x, baseline, site_metadata=metadata)
    if not base_site:raise site_sunlight.SunlightProblem('Не удалось получить форму текущего участка.')
    metadata['schematic_rings_m'] = base_site[0]
    legal = site_height_legal_context(x, metadata, payload.get('screening'))
    limits = _site_height_verified_limits(verified_context, legal['scope'])
    if limits:
        legal['applied_document_limits'] = copy.deepcopy(verified_context)
        # A document height envelope alone is still not construction permission.
        legal['unknowns'] = legal['unknowns'][1:]
    cases = []
    for requested in payload['candidates']:
        candidate = copy.deepcopy(x)
        candidate['residential_storeys_typical'] = requested
        m = site_massing_fitted(candidate, t, phases)
        site_data = _layout_site(candidate, m)
        rings, frame, origin, notes, map_note, north = site_data
        inner = [r for r in (inset_ring(r, m['setback_m']) for r in rings) if len(r) >= 3]
        site = inner or rings
        corpora = _layout_corpora(candidate, m, phases, m['footprint_sqm'], m['storeys_limit'])
        homes = [c for c in corpora if c['phase'] > 0]
        drawn = sorted(set(c['storeys_shown'] for c in homes))
        target_met = requested == 0 or bool(drawn) and all(n == requested for n in drawn)
        maximum = max((float(c.get('storeys_shown') or 0) for c in corpora), default=0)
        exceeds = bool(limits and (maximum > limits['max_floors'] or maximum * LAYOUT_STOREY_HEIGHT_M > limits['max_height_m']))
        variants = {}; chosen = None
        if 0 < len(corpora) <= LAYOUT_MAX_DRAWN_CORPORA:
            axis = massing_strip_axis(site); blocks = massing_blocks(site, axis); parts = massing_parts(site, axis)
            _engine_layout_cached(corpora, site, blocks, axis)
            variants = massing_variants_cached(corpora, site, blocks, axis, north, parts, copy.deepcopy(corpora))
            passing = {k: v for k, v in variants.items() if v['metrics'].get('checks_pass')}
            if passing:chosen = massing_variant_pick(passing)
        valid = chosen is not None and not exceeds
        reason = ('Высота превышает подтверждённый документом предел.' if exceeds else
                  'Число зданий превышает предел подробной геометрической проверки (40).' if len(corpora) > LAYOUT_MAX_DRAWN_CORPORA else
                  'Ни один вариант не прошёл проверку размещения и расчётных разрывов.' if not chosen else '')
        cases.append({'id': 'height-' + str(requested), 'requested_storeys': requested,
                      'realized_average_storeys': m['average_storeys'], 'drawn_home_storeys': drawn,
                      'target_met': bool(target_met), 'homes_count': len(homes), 'other_buildings_count': len(corpora) - len(homes),
                      'residential_gns_sqm': m['residential_gns_sqm'], 'footprint_sqm': m['footprint_sqm'],
                      'estimated_max_height_m': maximum * LAYOUT_STOREY_HEIGHT_M,
                      'height_basis': 'Высота для схемы оценена по этажности; это не измерение здания.',
                      'footprint_origin': m['footprint_origin'], 'free_ground_sqm': massing_land_balance(m)['free_sqm'],
                      'selected_variant': chosen, 'geometry_status': 'passed_heuristics' if valid else 'needs_revision',
                      'reason': reason, 'target_note': '' if target_met else 'Цель не достигнута: фактическая этажность отличается из-за заданного пятна, доли застройки или размещения.',
                      'variants': {k: v['metrics'] for k, v in variants.items()},
                      'can_apply': bool(valid and target_met and requested > 0), 'permission': 'not_assessed',
                      'change': {'field': 'residential_storeys_typical', 'before': x.get('residential_storeys_typical', 0), 'after': requested},
                      'assumptions': {'coverage_pct': m['coverage_pct'], 'coverage_origin': m['coverage_origin'],
                                      'computational_max_storeys': m['storeys_limit'], 'max_storeys_origin': m['storeys_limit_origin']}})
    passing = [c for c in cases if c['geometry_status'] == 'passed_heuristics' and c['target_met']]
    # Pareto set, not a purported legal or investment recommendation.
    shortlist = [c['id'] for c in passing if not any(
        o['homes_count'] <= c['homes_count'] and o['free_ground_sqm'] >= c['free_ground_sqm']
        and o['estimated_max_height_m'] <= c['estimated_max_height_m']
        and (o['homes_count'] < c['homes_count'] or o['free_ground_sqm'] > c['free_ground_sqm']
             or o['estimated_max_height_m'] < c['estimated_max_height_m']) for o in passing)]
    return {'schema': site_height.SCHEMA, 'input_fingerprint': _site_height_hash(payload),
            'legal_context': legal, 'cases': cases, 'shortlist': shortlist,
            'permission': 'not_assessed', 'financial_calculation': False,
            'summary': 'Сравниваем ту же жилую площадь при разной целевой этажности. Размещение и разрывы проверены по допущениям схемы; допустимость строительства не установлена.',
            'manual_footprint_sqm': float(x.get('building_footprint_sqm') or 0),
            'scope': legal['scope']}


_SITE_HEIGHT_SERVICE = None
_SITE_HEIGHT_SERVICE_LOCK = threading.Lock()


def _site_height_service():
    global _SITE_HEIGHT_SERVICE
    with _SITE_HEIGHT_SERVICE_LOCK:
        if _SITE_HEIGHT_SERVICE is None:
            _SITE_HEIGHT_SERVICE = site_height.Service(
                Path(os.getenv('DEVELOPAID_DATA_DIR') or 'data') / 'site-height', site_height_assessment)
    return _SITE_HEIGHT_SERVICE


@app.post('/site-massing/heights/build')
async def site_height_build_route(request: Request):
    raw = bytearray()
    async for piece in request.stream():
        if len(piece) > site_height.MAX_REQUEST_BYTES - len(raw):raise HTTPException(413, 'Параметры сравнения превышают 256 КБ.')
        raw.extend(piece)
    try:
        payload = json.loads(raw)
        return JSONResponse(await _sunlight_threadpool(_site_height_service().build, payload), headers={'Cache-Control': 'private, no-store'})
    except (json.JSONDecodeError, UnicodeError, RecursionError):raise HTTPException(400, 'Нужны корректные JSON-параметры проекта.') from None
    except site_sunlight.SunlightProblem as exc:raise HTTPException(exc.status, exc.detail) from None


@app.get('/site-massing/heights/{key}')
def site_height_poll_route(key: str):
    try:return JSONResponse(_site_height_service().poll(key), headers={'Cache-Control': 'private, no-store'})
    except site_sunlight.SunlightProblem as exc:raise HTTPException(exc.status, exc.detail) from None
