"""Повторяемая ведомость входов. Новый снимок требует просмотра diff в PR."""
import ast
from collections import Counter
from datetime import date
import csv
import hashlib
import json
import math
from pathlib import Path
import re
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from normative_parameters import inventory

REPORT = ROOT / "docs/normative/social-inputs.json"
# Точки расчёта и передачи результата. Изменение даже без числового литерала
# требует повторного анализа. Формулы, сгенерированные динамически, тестируем отдельно.
BOUNDARY = {
    "engine/mo_calc.py": "MO_NORMS_DEFAULT MO_CLUB_COMPONENT_ID MO_PUBLIC_PREMISE_COMPONENT_IDS _mo_public_component_area _mo_norms _mo_ceil mo_social_program mo_calculate MoCalculateRequest _mo_tep_and_inputs",
    "engine/norms.py": "PARKING_2118_PARAMS SOCIAL_NORMS_PER_1000 moscow_parking_band moscow_social_population moscow_permanent_parking_by_average moscow_permanent_parking_2118 moscow_permanent_parking_by_mix underground_parking_requirement tep_derived_norms recalculate_from_glavapu_baseline parking_demand project_parking_requirement parking_provision parking_basis_readiness parking_provision_view PARKING_BASIS_LEGACY_NOTE",
    "engine/vri_tep.py": "vri_tep_quick glavapu_recommended_density _build_glavapu_xlsx_from_rows",
    "engine/glavapu.py": "vri_tep_moscow _glavapu_formula_drift",
    "engine/tep_import_routes.py": "analyze_cadastral_territory",
    "engine/nspd.py": "tep_derived tep_derived_by_site TepDerivedRequest TepBySiteRequest",
    "engine/bot_telegram.py": "_telegram_handle_mo_numbers _telegram_send_tep_review",
    "engine/tep_import.py": "parse_glavapu_xlsx district_zone_two moscow_social_places moscow_social_area_per_place",
    "engine/xlsx_book_v4_social.py": "_v4_landscaping_rows_xml _v4_apply_landscaping_base _v4_social_rows_xml",
    "engine/xlsx_book_v4_sheets.py": "_v4_finance_hints",
    "v4_dashboard.py": "build_data_sheet build_dashboard_sheet",
    "parking_norms.py": "moscow_required mo_required moscow_k1_for_distance moscow_k2_for_district moscow_x2 mixed_use_required MOSCOW_FUNCTIONS MO_RULES MOSCOW_X2_EDITIONS",
    "mo_rngp_reference.py": "PARKING_TEMPORARY_RATE PARKING_PERMANENT_RATE LAND_POPULATION_PER_FLAT_AREA SOCIAL_KINDERGARTEN_PLACES SOCIAL_SCHOOL_PLACES",
}
UI = ["engine/" + name + ".py" for name in (
    "page_js_inputs", "page_js_tep", "page_js_mo_glavapu", "page_build")]
# Только два явно рассмотренных текстовых потребителя нового UI-участка.
# Остальные функции этого файла не получают классификацию или правовой допуск.
UI_FUNCTIONS = {"engine/page_js_calc.py": (
    "undergroundMethodQualifier", "undergroundFieldNote")}
UI_FIELD_HINTS = {"engine/inputs.py": (
    "_FIELD_GROUPS_LITERAL", "Подземный паркинг", 1, "underground_manual_spaces")}


def digest(s):
    return hashlib.sha256(s.encode()).hexdigest()


def ui_function_source(source, name):
    """Явный JS-потребитель от единственного объявления до его внешней скобки.

    Эти функции используют закрывающую скобку в начале строки только для
    внешнего тела. Изменение границы/дубликат не расширяет срез молча.
    """
    starts = list(re.finditer(r"^function " + re.escape(name) + r"\([^\n]*\)\{", source, re.M))
    if len(starts) != 1:
        raise ValueError("Неоднозначный UI-потребитель " + name)
    start = starts[0].start()
    end = re.search(r"^\}\s*$", source[starts[0].end():], re.M)
    if end is None:
        raise ValueError("Не закрыт UI-потребитель " + name)
    return source[start:starts[0].end() + end.start() + 1]


def ui_field_hint_ast(source, owner, group, position, key):
    """Только конкретное поле; остальные динамические элементы не вычисляются."""
    owners = [node for node in ast.parse(source).body if isinstance(node, ast.Assign)
              and any(isinstance(target, ast.Name) and target.id == owner for target in node.targets)]
    if len(owners) != 1 or not isinstance(owners[0].value, ast.List):
        raise ValueError("Неоднозначный владелец UI-поля " + key)
    value = owners[0].value
    fields = [node for node in ast.walk(value) if isinstance(node, ast.List) and node.elts
              and isinstance(node.elts[0], ast.Constant) and node.elts[0].value == key]
    groups = [node for node in value.elts if isinstance(node, ast.List) and len(node.elts) == 2
              and isinstance(node.elts[0], ast.Constant) and node.elts[0].value == group
              and isinstance(node.elts[1], ast.List)]
    if (len(fields) != 1 or len(groups) != 1 or len(groups[0].elts[1].elts) <= position
            or groups[0].elts[1].elts[position] is not fields[0]
            or len(fields[0].elts) != 4
            or not all(isinstance(item, ast.Constant) and type(item.value) is str for item in fields[0].elts)):
        raise ValueError("Изменился контекст UI-поля " + key)
    return ast.dump(fields[0], include_attributes=False)


def boundary(read):
    signatures, technical = {}, []
    for path, names in BOUNDARY.items():
        source = read(path)
        nodes = {}
        for node in ast.parse(source).body:
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                nodes[node.name] = node
            elif isinstance(node, (ast.Assign, ast.AnnAssign)):
                for target in node.targets if isinstance(node, ast.Assign) else [node.target]:
                    if isinstance(target, ast.Name):
                        nodes[target.id] = node
        for name in names.split():
            node = nodes[name]
            key = path + ":" + name
            signatures[key] = digest("\n".join(source.splitlines()[node.lineno-1:node.end_lineno]))
            # Только определённые синтаксические позиции, а не все нули и единицы.
            for item in ast.walk(node):
                if isinstance(item, ast.Subscript) and isinstance(item.slice, ast.Constant) and type(item.slice.value) is int:
                    technical.append([key, item.lineno, "index", item.slice.value])
                if (isinstance(item, ast.Call) and isinstance(item.func, ast.Name)
                        and item.func.id == "round" and len(item.args) == 2
                        and isinstance(item.args[1], ast.Constant)):
                    technical.append([key, item.lineno, "precision-review", item.args[1].value])
                if (isinstance(item, ast.BinOp) and isinstance(item.op, ast.Div)
                        and isinstance(item.right, ast.Constant) and item.right.value in (1000, 10000)
                        and name in ("mo_social_program", "tep_derived_norms")):
                    technical.append([key, item.lineno, "scale-review", item.right.value])
    for file in UI:
        signatures[file] = digest(read(file))
    for file, names in UI_FUNCTIONS.items():
        source = read(file)
        for name in names:
            signatures[file + ":" + name] = digest(ui_function_source(source, name))
    for file, (owner, group, position, key) in UI_FIELD_HINTS.items():
        signatures[file + ":" + owner + "." + key + ".hint"] = digest(
            ui_field_hint_ast(read(file), owner, group, position, key))
    return signatures, sorted(technical)


def apply_review(inputs, sources, rules, read):
    """Сверка выделенных в de229076 входов. Эталон читается отдельно от движка."""
    review = json.loads(read("docs/normative/social-review.json"))
    evidence = review["evidence"]
    cohort = {k for k, v in inputs.items() if v[4] == "source-gap"}
    pending, reviewed = set(review["pending"]), set(review["positions"])
    if len(cohort) != 64 or cohort != pending | reviewed or pending & reviewed:
        raise ValueError(f"Не зарегистрировано изменение входов {sorted(cohort ^ (pending | reviewed))}")
    for act, info in evidence.items():
        if not info["url"].startswith(("https://", "http://")):
            raise ValueError(act)
        if info.get("file") and hashlib.sha256((ROOT/info["file"]).read_bytes()).hexdigest() != info["sha256"]:
            raise ValueError("Изменился материал " + act)
    for key, g in review["groups"].items():
        r = rules[key]
        if (not g["proof"] or not set(g["proof"]) <= evidence.keys()
                or not g["url"].startswith("https://") or not g["clause"].strip()
                or date.fromisoformat(g["since"]) > date.fromisoformat(g["checked"])
                or any(g[k] != r[k] for k in ("act", "clause", "since", "checked"))
                or g["applies"] != r["mode"] or g["consumer"] != r["consumers"]):
            raise ValueError("Неверная карточка " + key)
        sources[key] = [g["act"],g["url"],g["clause"],g["since"],g["checked"]]
    for key, record in review["positions"].items():
        group, status = record["group"], record["level"]
        if group not in review["groups"] or status not in {"primary", "reprint", "conflict"}:
            raise ValueError(key)
        if not record["note"] or (inputs[key][0] != record["expected"]) != (status == "conflict"):
            raise ValueError("Не зарегистрировано расхождение " + key)
        inputs[key][3:] = [group, status, sources[group][3]]
    for key, (value, clause, act) in review["sites"]["grodno"]["legal_inputs"].items():
        if value != inputs[key][0] or act not in evidence or not clause:
            raise ValueError("Не зарегистрировано изменение на Гродненской " + key)
    # Это перенос заключения из карточки, а не получение правового вывода
    # из совпавшего числа. False сохраняется; допуск по-прежнему решает accept.
    records = review.get("acceptance", {})
    if type(records) is not dict:
        raise ValueError("Неверный формат карточек приёмки")
    fields = {"value", "since", "source_id", "consumer", "current", "applicability", "engine_match"}
    acceptance = {}
    for key, proof in records.items():
        row = inputs.get(key)
        group = review["groups"].get(row[3]) if row else None
        if (not row or row[4] != "primary" or not group
                or type(proof) is not dict or set(proof) != fields
                or type(proof["value"]) not in (int, float) or not math.isfinite(proof["value"])
                or proof["value"] != row[0] or proof["since"] != row[5]
                or proof["source_id"] != row[3] or proof["consumer"] != group["consumer"]
                or any(type(proof[field]) is not bool for field in ("current", "applicability", "engine_match"))):
            raise ValueError("Противоречивая карточка приёмки " + key)
        acceptance[key] = dict(proof)
    return digest(json.dumps(review, sort_keys=True)), acceptance


def build(core, read=None):
    import parking_norms as p
    read = read or (lambda name: (ROOT / name).read_text(encoding="utf-8"))
    rules = {r["id"]: r for r in inventory()}
    acts = {r["id"]:r for r in json.loads(read("data/normatives/registry.json"))}
    locations, tech = boundary(read)
    sources, inputs = {}, {}
    def put(key, value, unit, use, group=None, kind="candidate", edition=None):
        if key in inputs:
            raise ValueError(key)
        if group:
            row = rules[group]
            act = acts[row["act"]]
            sources[group] = [act["id"], act["source_url"], row["clause"], row["since"], row["checked"]]
            if not act["source_url"] or not row["clause"].strip("-"):
                raise ValueError(group)
        if kind == "candidate" and not group:
            raise ValueError("Нет источника " + key)
        inputs[key] = [value, unit, use, group, kind, edition]

    for name, value in core.PARKING_2118_PARAMS.items():
        if name == "mo":
            for k, v in value.items():
                if v != core.MO_NORMS_DEFAULT[k]:
                    raise ValueError("UI МО " + k)
            continue
        for subkey, scalar in (value.items() if isinstance(value, dict) else [("", value)]):
            put("msk." + name + ("." + subkey if subkey else ""), scalar,
                {"mix":"мест/кв.", "bands":"м²", "guest_share":"доля", "household":"чел./кв.",
                 "sqm_per_person":"м²/чел.", "per_flat":"мест/кв."}[name], "residential",
                "msk.population" if name=="sqm_per_person" else "msk.parking")
    for kind, by_zone in core.SOCIAL_NORMS_PER_1000.items():
        for zone, value in by_zone.items():
            if value != core.MOSCOW_SOCIAL_PLACES_PER_1000[kind][int(zone)-1]:
                raise ValueError("Расхождение импорта " + kind)
            put("msk." + kind + "." + zone, value, "мест/1000" if kind!="clinic" else "посещений/1000",
                "education", "msk.education" if kind!="clinic" else None,
                "candidate" if kind!="clinic" else "source-gap")
    for name in sorted(core.MOSCOW_ZONE_TWO_DISTRICTS):
        put("msk.zone." + name, 2, "зона", "education", "msk.education")
    for kind, steps in core.MOSCOW_SOCIAL_AREA_PER_PLACE.items():
        for i, (limit, area) in enumerate(steps):
            key = f"msk.{kind}.step{i}"
            if math.isfinite(limit):
                put(key+".through", limit, "мест", "education", "msk.education")
            put(key+".area", area, "м²/место", "education", "msk.education")

    # Проверяем реальное чтение ключей, в том числе в ветках overrides.
    tree = ast.parse(read("engine/mo_calc.py"))
    refs = {}
    for f in tree.body:
        if isinstance(f, ast.FunctionDef):
            for x in ast.walk(f):
                if (isinstance(x, ast.Subscript) and isinstance(x.value, ast.Name)
                        and x.value.id in ("n","norms") and isinstance(x.slice, ast.Constant)):
                    refs.setdefault(x.slice.value, []).append(f.name + ":" + str(x.lineno))
    opts = {"living_space_per_person_sqm": ("mo.population","м²/чел."),
            "parking_permanent_share": ("mo.parking","доля"),
            "parking_permanent_per_1000": ("mo.parking","авто/1000"),
            "parking_temporary_per_1000": ("mo.parking.temporary","авто/1000"),
            "school_places_per_1000": ("mo.education","мест/1000"),
            "kindergarten_places_per_1000": ("mo.education","мест/1000")}
    suffix_units = {
        "_cars_per_1000":"авто/1000", "_seats_per_1000":"мест/1000",
        "_sqm_per_seat":"м²/место", "_sqm_per_visit":"м²/посещение", "_site_ha":"га",
        "_visits_per_1000":"посещений/1000", "_sqm_per_1000":"м²/1000", "_factor":"коэфф.",
        "_sqm_per_person":"м²/чел.", "_beds_per_1000":"коек/1000",
        "_share_of_population":"доля", "_sqm_per_place":"м²/место", "_sqm_per_2000":"м²/2000",
        "_sqm_per_job":"м²/раб. место", "_sqm_per_space":"м²/машино-место",
        "_sqm":"м²", "_places_step":"мест", "_jobs_per_1000":"раб. мест/1000",
    }
    for k,v in core.MO_NORMS_DEFAULT.items():
        group, unit = opts.get(k, (None,next((u for suffix,u in suffix_units.items() if k.endswith(suffix)),None)))
        if not unit:
            raise ValueError("Нет единицы " + k)
        if k not in refs:
            raise ValueError("Нет разобранного потребителя MO_NORMS_DEFAULT." + k)
        model = k in ("school_places_step", "parking_underground_sqm_per_space",
                      "parking_surface_sqm_per_space","gns_apartment_factor","total_area_apartment_factor",
                      "gns_commercial_factor")
        put("mo."+k, v, unit, "mo", group,
            "candidate" if group else "model" if model else "source-gap")
    # Отдельный потребитель п. 5.24. В MO_NORMS_DEFAULT есть только площадь.
    program, = [f for f in tree.body if isinstance(f, ast.FunctionDef) and f.name == "mo_social_program"]
    jobs, = [n.value for n in program.body if isinstance(n, ast.Assign)
             and any(isinstance(t, ast.Name) and t.id == "jobs_rows" for t in n.targets)]
    police, = [row.elts[1] for row in jobs.elts if isinstance(row, ast.Tuple)
               and isinstance(row.elts[0], ast.Constant) and row.elts[0].value == "Отделение полиции"]
    divisor, = [n.right for n in ast.walk(police) if isinstance(n, ast.BinOp)
                and isinstance(n.op, ast.Div) and isinstance(n.left, ast.Name) and n.left.id == "population"]
    if not isinstance(divisor, ast.Constant) or type(divisor.value) not in (int, float) or divisor.value <= 0:
        raise ValueError("Не распознан делитель численности для участкового пункта")
    put("mo.police_people_per_job", divisor.value, "чел./раб. место", "mo", "mo.police")
    for name, v in core.MKD_SPP_SPLIT.items():
        put("msk.split."+name,v,"доля","quick",kind="model")
    for i, (ha,density) in enumerate(core.GLAVAPU_DENSITY_BY_AREA):
        put(f"msk.area{i}",ha,"га","quick",kind="model")
        put(f"msk.density{i}",density,"тыс. м²/га","quick",kind="model")
    for key,v,unit in [("msk.flat",core.AVERAGE_FLAT_MANUAL_SQM,"м²/кв."),
                       ("mo.density",core.MoCalculateRequest().density_sqm_per_ha,"м²/га")]:
        put(key,v,unit,"quick",kind="model")

    for row in csv.DictReader(read("data/moscow_parking_k2.csv").splitlines()):
        for k in ("k2","k2_inside_ttk","k2_outside_ttk"):
            if row[k]:
                for i,number in enumerate(re.findall(r"\d+,\d+|\d+",row[k])):
                    put(f"msk.{k}.{row['district']}.{i}",float(number.replace(",",".")),
                        "коэфф.","transport","msk.attached",edition="3074-ПП")
    for i,(limit,rate,_) in enumerate(p.MOSCOW_K1_STEPS):
        if math.isfinite(limit):
            put(f"msk.k1.{i}.limit",limit,"м","transport","msk.attached")
        put(f"msk.k1.{i}.rate",rate,"коэфф.","transport","msk.attached")
    for edition in p.MOSCOW_X2_EDITIONS:
        for vri, amount in edition["x2"].items():
            put(edition["id"]+"."+vri,amount,edition["unit"],"objects","msk.attached",edition=edition["effective_from"])
        for vri, row in edition.get("ranges",{}).items():
            for k in ("per","min","max"):
                put(edition["id"]+"."+vri+"."+k,row[k],row["unit"] if k=="per" else "мест",
                    "objects","msk.attached",edition=edition["effective_from"])
    for row in p.MO_RULES:
        for k in ("min_denominator","max_denominator"):
            put("mo.object."+row["function"]+"."+k,row[k],row["unit"],"objects",kind="source-gap")
        for n,step in enumerate(row.get("steps",())):
            for field,v in zip(("below","min","max"),step):
                if math.isfinite(v):
                    put(f"mo.object.{row['function']}.{n}.{field}",v,row["unit"],"objects",kind="source-gap")
    for name in ("MOSCOW_BUILT_IN_X2","MOSCOW_FALLBACK_X2","MOSCOW_TRADE_RELIEF_FROM",
                 "MOSCOW_TRADE_RELIEF_TO","MOSCOW_TRADE_RELIEF_FACTOR","MOSCOW_TRADE_SKIP_BELOW",
                 "MOSCOW_SPECIALTY_SHOP_FACTOR","MOSCOW_K_UPPER_EDGE","MO_FALLBACK_DENOMINATOR"):
        is_mo = name.startswith("MO_")
        put(name,getattr(p,name),"коэфф." if name.endswith(("FACTOR","EDGE")) else "м²",
            "objects",None if is_mo else "msk.attached","source-gap" if is_mo else "candidate")

    for key,value,unit,kind in [
        ("flat_share",.65,"доля","model"),("np_share",.9,"доля","model"),
        ("old_parking",90,"м²/место","historical"),("short_home",22100,"м²/место","source-gap"),
        ("short_store",450,"м²/место","source-gap"),("short_max",4,"мест","source-gap"),
        ("clinic_adult",13.2,"посещений/1000","source-gap"),("clinic_child",5.8,"посещений/1000","source-gap")]:
        put("msk."+key,value,unit,"quick",kind=kind)
    # Селекторы интерфейса и данные участка учитываются отдельно от нормативных значений.
    requests = {}
    for cls in (core.TepDerivedRequest, core.TepBySiteRequest, core.MoCalculateRequest):
        for key, value in cls().model_dump(mode="json").items():
            if key in ("upks_rub","sqm_per_job","vri_compensation_rub","vri_kd","market_price_rub_per_sqm","legal","replay"):
                continue
            requests[cls.__name__+"."+key] = [value, "model" if key in
                {"k1","k2","zone_two","inside_moscow","density_sqm_per_ha","social_population_method",
                 "parking_norm_regime"} else "caller"]
    for key in core.MO_NORMS_DEFAULT:
        requests["MoCalculateRequest.norms."+key] = [None, "caller"]
    cases = {
        "msk.area": ["rngp_area","ceil(S / 33)","engine/norms.py:moscow_social_population"],
        "msk.by_count": ["по требованию органа","ceil(квартиры × 2.1)","engine/norms.py:moscow_social_population"],
        "msk.bands": ["число квартир известно","<70, 70..100, >100","engine/norms.py:moscow_parking_band"],
        "msk.keep_import": ["порог совпадения","модуль обеих разниц <0.5","engine/page_js_inputs.py:getGlavapuUnderground"],
        "msk.zone": ["район вне списка или неизвестен","зона 1","engine/tep_import.py:district_zone_two"],
        "msk.ttk": ["внутри ТТК без внутреннего К2","внешний К2","engine/vri_tep.py:vri_tep_quick"],
        "mo.school": ["сценарий вместимости","шаг вверх","engine/mo_calc.py:mo_social_program"],
        "mo.parking": ["обычный МКД","раздельное округление вверх","engine/mo_calc.py:mo_social_program"],
        "mo.overrides": ["только ключи MO_NORMS_DEFAULT","замена из запроса","engine/mo_calc.py:_mo_norms"],
    }
    paths = {
        "residential":"engine/norms.py:PARKING_2118_PARAMS → engine/page_build.py → engine/page_js_inputs.py:permanentByNorm → engine/page_js_tep.py",
        "education":"engine/tep_import.py:district_zone_two,moscow_social_places,moscow_social_area_per_place → engine/norms.py:tep_derived_norms → engine/nspd.py:tep_derived_by_site → /tep/derived-by-site",
        "transport":"data/moscow_parking_k2.csv, parking_norms.py:moscow_k1_for_distance,moscow_k2_for_district → engine/norms.py:parking_demand",
        "objects":"parking_norms.py:moscow_required,mo_required → engine/norms.py:project_parking_requirement",
        "quick":"engine/vri_tep.py:vri_tep_quick → _build_glavapu_xlsx_from_rows → engine/tep_import.py:parse_glavapu_xlsx → engine/glavapu.py:vri_tep_moscow",
        "mo":"engine/mo_calc.py:MoCalculateRequest.norms → _mo_norms → mo_social_program → /mo/calculate → engine/page_js_mo_glavapu.py и engine/bot_telegram.py:_telegram_handle_mo_numbers",
    }
    editions = {a["number"]: {k:a[k] for k in ("act_date","file_url","sha256","eo_number")}
                for a in acts["mo-713-30"]["amendment_chain"]
                if a["number"] in {"762/18","53-ПП","774-ПП","1420-ПП"}}
    primary = {"mo.population":["762/18","53-ПП"], "mo.parking":["774-ПП"],
               "mo.parking.temporary":["774-ПП"], "mo.education":["1420-ПП"]}
    for group, numbers in primary.items():
        sources[group][1] = editions[numbers[-1]]["file_url"]
    review_digest, acceptance = apply_review(inputs, sources, rules, read)
    data = dict(review_sha256=review_digest,primary_chain=primary,publications=editions,columns=["value","unit","path","source","kind","edition"],inputs=inputs,
                counts=dict(Counter(v[4] for v in inputs.values())),sources=sources,paths=paths,
                override_sites={k:sorted(refs[k]) for k in core.MO_NORMS_DEFAULT},
                code=locations,technical=tech,requests=requests,conditions=cases,
                source_columns=["act","registry_url","group_clause","group_since","group_checked"],
                table_clauses={"msk.k1":"945-ПП прил. 6 прим. 1","msk.k2":"945-ПП прил. 3",
                               "945pp":"945-ПП прил. 1","mo.object":"713/30 прил. 10, применять с п. 5.12"},
                mirror_defaults={"engine/page_js_tep.py":[33,2.1],
                                 "engine/page_js_inputs.py:undergroundAreaPerSpace":35})
    if acceptance:
        data["acceptance"] = acceptance
    return data


def check(core, read=None):
    expected = json.loads(REPORT.read_text())
    got = build(core, read)
    for section in expected.keys() | got.keys():
        if got.get(section) != expected.get(section):
            a,b = expected.get(section), got.get(section)
            detail = sorted(k for k in set(a)|set(b) if a.get(k)!=b.get(k)) if isinstance(a,dict) and isinstance(b,dict) else []
            raise ValueError(f"Не зарегистрировано изменение {section} {detail[:12]}")
    return got["counts"]


def district_education(site, on, residents, *, prior_materials=None):
    """Контрольный пример на фиксированном населении, не пересчёт старых смет."""
    if prior_materials is not False or not on or on > site["as_of"]:
        return None
    applicable = [e for e in site["education"] if e["since"] <= on]
    if not applicable:
        return None
    rule = max(applicable, key=lambda e:e["since"])
    return rule["zone"], [math.ceil(residents * r / 1000) for r in rule["rates"]]


def accept(data):
    """Локальная сверка текста не доказывает актуальность и применимость на участке."""
    blockers = {}
    for key, row in data["inputs"].items():
        if row[4] in ("model", "historical"):
            continue
        # Для дальнейшей приёмки нужны результаты проверки редакции и всех
        # условий применения, привязанные к ID, значению и дате этого среза.
        proof = data.get("acceptance", {}).get(key, {})
        if not (row[4] == "primary" and proof.get("value") == row[0]
                and proof.get("since") == row[5] and proof.get("source_id") == row[3]
                and proof.get("current") is True and proof.get("applicability") is True
                and proof.get("engine_match") is True):
            blockers[key] = row[4]
    for status in ("conflict", "source-gap", "reprint", "primary", "candidate"):
        ids = sorted(k for k,v in blockers.items() if v == status)
        print(status, len(ids), ", ".join(ids))
    if blockers:
        raise ValueError(f"Правовая приёмка открыта для {len(blockers)} позиций. Расхождения: " + ", ".join(
            k for k,v in blockers.items() if v == "conflict"))


if __name__ == "__main__":
    import main
    print(check(main.core))
    if "--accept" in sys.argv:
        accept(build(main.core))
