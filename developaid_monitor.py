"""DevelopAid Project Monitor: fixed baseline + weekly RSS 6.1.2.

The operating workflow is intentionally small:

1. A project baseline is loaded once. It is the prepared PM/GPR workbook with
   RSS codes (or the Project Control workbook containing ``BASELINE ГПР``).
   If the same workbook contains ``CF ПЛАН-ФАКТ``, its Plan series is the
   payment baseline.
2. Every reporting week only a fresh RSS 6.1.2 workbook is uploaded.
3. Accepted construction works from RSS are mapped to baseline GPR rows by RSS
   code and produce plan/fact progress, recent pace and forecast finish.
4. ``Реестр платежей`` from the same RSS workbook is payment fact. It is
   compared with the fixed payment baseline when one is available.

RSS production programme, sales files and ad-hoc recovery proposals are not
baseline sources. Legacy storage functions remain for API compatibility, but
``build`` and ``gantt`` deliberately ignore them.
"""

from __future__ import annotations

from developaid_reports_cache_events import after_source_write

import datetime
import contextvars
import functools
import io
import json
import os
import re
from pathlib import Path
from typing import Any

import developaid_actuals as actuals

_ROOT = Path(__file__).resolve().parent
_SNAPSHOT_DIR = Path(
    os.getenv("DEVELOPAID_MONITOR_DIR", "").strip()
    or (_ROOT / "data" / "monitor")
)
_APPROVED_SCHEDULE_READ = contextvars.ContextVar('approved_schedule_read', default=None)
_HISTORICAL_TREND_READ = contextvars.ContextVar('historical_trend_read', default=False)


class ApprovedScheduleMissing(FileNotFoundError):
    """No approved GPR is selected; an unreadable selected file is an error."""


def approved_schedule_read(function):
    """One immutable source choice per project/cut throughout a single read."""
    @functools.wraps(function)
    def read(*args, **kwargs):
        if _APPROVED_SCHEDULE_READ.get() is not None:
            return function(*args, **kwargs)
        token = _APPROVED_SCHEDULE_READ.set({})
        try:
            return function(*args, **kwargs)
        finally:
            _APPROVED_SCHEDULE_READ.reset(token)
    return read


# Разобранные РСС снимков кладутся рядом со снимками (`.parsed/`): каталог
# спрашивается при обращении — проверки подменяют `_SNAPSHOT_DIR`.
actuals.DISK_CACHE_ROOTS.append(lambda: _SNAPSHOT_DIR)


def _slug(name: str) -> str:
    cleaned = re.sub(r"[^0-9a-zA-Zа-яА-ЯёЁ _-]+", "", str(name or "")).strip()
    cleaned = re.sub(r"\s+", "-", cleaned).strip("-.")
    return cleaned[:64] or "project"


# Псевдонимы проектов: один проект, загруженный под двумя именами, сводится
# к одному каталогу (`developaid_monitor_merge`). Старое имя остаётся рабочим —
# чат стройки, бот и ссылки, знающие его, попадают в главный каталог, — потому
# что подмена стоит в единственной двери к данным проекта, `_project_dir`.
_ALIASES_FILE = ".aliases.json"
_ALIAS_CACHE: dict[str, Any] = {"key": None, "map": {}}


def _aliases() -> dict[str, str]:
    """Каталог-псевдоним → главный каталог; перечитывается, когда файл изменился."""
    path = _SNAPSHOT_DIR / _ALIASES_FILE
    try:
        stat = path.stat()
    except FileNotFoundError:
        return {}
    key = (str(path), stat.st_mtime_ns, stat.st_size)
    if _ALIAS_CACHE["key"] != key:
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
        except ValueError:
            raw = {}
        _ALIAS_CACHE.update(key=key, map={str(name): str(main) for name, main in
                                          ((raw or {}).get("aliases") or {}).items()})
    return _ALIAS_CACHE["map"]


def _resolved_slug(project: str) -> str:
    name = _slug(project)
    return _aliases().get(name, name)


def _project_dir(project: str) -> Path:
    # Имя каталога чистит `_slug`, и чистит честно: из «../../etc/passwd»
    # выходит «etcpasswd», из «..» — «project». Но защита эта регулярочная, а
    # CodeQL регулярку санитайзером не считает и зовёт путь «уязвимым» —
    # четыре находки высокой важности на PR #417, все ниже этой двери
    # (`_daily_dir`, `store_daily_report`). Кричащая зря проверка хуже
    # отсутствующей, а спорить с ней нечем: доказательство «подстрока не
    # пройдёт» живёт в голове читателя, а не в коде. Поэтому рядом стоит
    # замок, который проверяет РЕЗУЛЬТАТ: имя проекта — один сегмент прямо
    # под каталогом снимков, и никак иначе. Он же переживёт ослабление
    # `_slug`: у всякого замка спрашивают, сколько путей ведёт мимо него, —
    # здесь мимо не ведёт ни один, `_project_dir` единственная дверь на
    # десять читателей в пяти модулях.
    #
    # Форма замка выбрана не на вкус. Первая редакция сравнивала
    # `Path.resolve().parent` с базой — утверждение то же и даже строже, но
    # CodeQL этой формы не знает: находок стало ПЯТЬ вместо четырёх, замок
    # разделил одну надвое. Ниже ровно та форма, которую называет справка
    # самого запроса, — `normpath` и `startswith`, — плюс наше более узкое
    # утверждение «ровно один сегмент» (`dirname`). Разделитель в конце базы
    # обязателен: без него `/data/monitor-чужое` проходит как «внутри».
    base = os.path.normpath(_SNAPSHOT_DIR)
    target = os.path.normpath(os.path.join(base, _resolved_slug(project)))
    if not target.startswith(base + os.sep) or os.path.dirname(target) != base:
        raise ValueError(
            f"Имя проекта не годится для каталога на диске: {project!r}")
    path = Path(target)
    path.mkdir(parents=True, exist_ok=True)
    return path


def _inside(folder: Path, name: str) -> Path:
    """Файл ``name`` строго внутри ``folder`` — одним сегментом, не выше.

    `_project_dir` запирает имя проекта, но дальше к нему дописывается дата
    из запроса (`f"{day}.xlsx"`), а она — второй вход в путь. Большинство
    записей проверяют дату регуляркой, но не все (`store_programme`,
    `store_proposal` берут её как есть), и CodeQL регулярку санитайзером не
    считает. Поэтому у каждого имени файла тот же замок, что у каталога
    проекта: `normpath` + `startswith` по базе с разделителем, плюс «ровно
    один сегмент» — дата с «/» внутри не должна создавать подкаталоги.
    Возвращается именно проверенное значение: его и надо писать на диск.
    """
    base = os.path.normpath(folder)
    target = os.path.normpath(os.path.join(base, str(name)))
    if not target.startswith(base + os.sep):
        raise ValueError(f"Имя файла выходит за каталог проекта: {name!r}")
    if os.path.dirname(target) != base:
        raise ValueError(f"Имя файла не одним сегментом: {name!r}")
    return Path(target)


def _iso(value: Any) -> str:
    if isinstance(value, (datetime.date, datetime.datetime)):
        return value.strftime("%Y-%m-%d")
    return str(value or "")


def _plain(value: Any) -> Any:
    if isinstance(value, dict):
        return {(_iso(k) if isinstance(k, (datetime.date, datetime.datetime)) else str(k)):
                _plain(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_plain(item) for item in value]
    if isinstance(value, set):
        return sorted(str(item) for item in value)
    if isinstance(value, (datetime.date, datetime.datetime)):
        return _iso(value)
    return value


def _day(value: Any) -> datetime.date | None:
    if isinstance(value, datetime.datetime):
        return value.date()
    if isinstance(value, datetime.date):
        return value
    text = str(value or "").strip()
    try:
        return datetime.date.fromisoformat(text[:10])
    except (ValueError, TypeError):
        return None


@after_source_write(project_position=0, project_keyword='project')
def store_retention(project: str, data: bytes, taken_at: Any,
                    filename: str = "") -> dict[str, Any]:
    """Положить реестр гарантийных удержаний снимком на его дату.

    ГУ в лимите РСС стоят полной стоимостью договора, а выплачиваются после
    погашения ПФ — то есть в стройке потрачены не будут. Это скрытый резерв, и
    чтобы его показать, реестр надо где-то держать.

    Файл проверяется до записи: разобранный ноль строк и неразобранный файл на
    диске выглядят одинаково.
    """
    import developaid_monitor_retention as retention

    day = _iso(taken_at)
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", day):
        raise ValueError("дата реестра ГУ нужна в виде ГГГГ-ММ-ДД")
    parsed = retention.read_retention(data)
    folder = _project_dir(project) / "retention"
    folder.mkdir(parents=True, exist_ok=True)
    _inside(folder, f"{day}.xlsx").write_bytes(data)
    _inside(folder, f"{day}.json").write_text(json.dumps({
        "taken_at": day,
        "filename": filename,
        "rows": len(parsed.get("rows") or []),
        "loaded_at": datetime.datetime.now(datetime.timezone.utc).isoformat(),
    }, ensure_ascii=False), encoding="utf-8")
    return {"taken_at": day, "contracts": len(parsed.get("rows") or [])}


def latest_retention(project: str) -> dict[str, Any] | None:
    """Последний загруженный реестр ГУ. Нет — это `None`, а не пустой реестр."""
    import developaid_monitor_retention as retention

    folder = _project_dir(project) / "retention"
    if not folder.exists():
        return None
    files = sorted(folder.glob("*.xlsx"))
    if not files:
        return None
    try:
        parsed = retention.read_retention(files[-1].read_bytes())
    except retention.RetentionUnreadable:
        # Лежащий и нечитаемый файл — не «реестра нет»: причина называется там,
        # где реестр показывают.
        return {"known": False, "taken_at": files[-1].stem,
                "reason": "реестр ГУ не разобрался"}
    parsed["taken_at"] = files[-1].stem
    return parsed


@after_source_write(project_position=0, project_keyword='project')
def store_estimate(project: str, data: bytes, taken_at: Any,
                   filename: str = "") -> dict[str, Any]:
    """Store one immutable weekly RSS 6.1.2 snapshot."""
    day = _iso(taken_at)
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", day):
        raise ValueError("дата среза РСС нужна в виде ГГГГ-ММ-ДД")
    folder = _project_dir(project) / "estimate"
    folder.mkdir(parents=True, exist_ok=True)
    path = _inside(folder, f"{day}.xlsx")
    if path.exists():
        raise FileExistsError(f"снимок РСС на {day} уже загружен")
    path.write_bytes(data)
    # Проверка того единственного файла, что двигает недельное обновление, —
    # чтением с диска: разбор ложится в кэш снимка, и первый срез после
    # загрузки не разбирает РСС заново. Не прочитался — снимка нет.
    try:
        actuals.read_estimate(path)
        actuals.read_payments(path)
        actuals.read_completed_works(path)
    except (KeyError, ValueError) as exc:
        path.unlink(missing_ok=True)
        raise ValueError(f"это не полная выгрузка РСС 6.1.2: {exc}") from exc
    try:
        actuals.read_contracts(path)  # только прогрев кэша; срез без него живёт
    except (KeyError, ValueError):
        pass
    _inside(folder, f"{day}.json").write_text(json.dumps({
        "taken_at": day,
        "filename": filename,
        "bytes": len(data),
        "loaded_at": datetime.datetime.now(datetime.timezone.utc).isoformat(),
    }, ensure_ascii=False), encoding="utf-8")
    return {"taken_at": day, "path": str(path), "bytes": len(data)}


def _has_sheet(data: bytes | Path, name: str) -> bool:
    from openpyxl import load_workbook
    source = io.BytesIO(data) if isinstance(data, bytes) else data
    wb = load_workbook(source, read_only=True, data_only=True)
    try:
        return name in wb.sheetnames
    finally:
        wb.close()


@after_source_write(project_position=0, project_keyword='project')
def store_schedule(project: str, gpr: bytes, pm: bytes | None,
                   taken_at: Any) -> dict[str, Any]:
    """Store the first GPR and compatible payment baseline under the source lock."""
    import developaid_finance_allocations as allocations
    with allocations.source_lock(project):
        return _store_schedule_locked(project, gpr, pm, taken_at)


def _store_schedule_locked(project: str, gpr: bytes, pm: bytes | None,
                           taken_at: Any) -> dict[str, Any]:
    """Create the fixed project baseline once.

    ``gpr`` may be either the prepared cleaned GPR (sheet ``ГПР``) or our
    Project Control workbook (sheet ``BASELINE ГПР``). ``pm`` is retained as a
    compatibility argument and can carry a separate workbook with the payment
    baseline. It is never a weekly source of actual dates.
    """
    day = _iso(taken_at)
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", day):
        raise ValueError("дата baseline нужна в виде ГГГГ-ММ-ДД")
    # Validate schedule before committing it as immutable baseline.
    import developaid_schedule_versions as versions
    versions.digest(gpr)
    parsed_gpr = _read_baseline_gpr_bytes(gpr)
    if parsed_gpr.get('source_format') == 'corpus-gpr-v1':
        fact_days = {work.get('progress_date') for work in parsed_gpr['works'] if work.get('progress_date')}
        if any(fact_day > day for fact_day in fact_days):
            raise ValueError('Дата версии раньше даты факта в шапке ГПР.')
    folder = _project_dir(project) / "baseline"
    folder.mkdir(parents=True, exist_ok=True)
    with versions.lock(folder):
        path = folder / "gpr.xlsx"
        if path.exists() or _legacy_baseline_file(project) is not None:
            raise FileExistsError("baseline проекта уже загружен; новую версию нужно проверить и явно утвердить")
        versions._atomic(path, gpr)
        if pm:
            _write_finance_pair(folder, pm, day, "")
        versions._atomic(folder / "meta.json", json.dumps({
            "taken_at": day,
            "created_at": datetime.datetime.now(datetime.timezone.utc).isoformat(),
        }, ensure_ascii=False).encode())
    plan = _payment_baseline(project)
    return {
        "taken_at": day,
        "baseline": True,
        "works": len(_read_baseline_gpr(project)["works"]),
        "payment_plan": bool(plan["known"]),
    }



def _read_baseline_gpr_bytes(data: bytes) -> dict[str, Any]:
    import developaid_gpr_corpus as corpus_gpr
    corpus = corpus_gpr.read(data)
    if corpus is not None:
        return corpus_gpr.as_schedule(corpus)
    if _has_sheet(data, "ГПР"):
        return actuals.read_schedule(io.BytesIO(data))
    if _has_sheet(data, "BASELINE ГПР"):
        return _read_control_baseline(io.BytesIO(data))
    raise ValueError("в baseline-файле нет листа «ГПР» или «BASELINE ГПР»")


def _read_control_baseline(source: Any) -> dict[str, Any]:
    """Read the compact GPR baseline from DevelopAid Project Control."""
    from openpyxl import load_workbook
    wb = load_workbook(source, read_only=True, data_only=True)
    try:
        ws = wb["BASELINE ГПР"]
        rows: list[dict[str, Any]] = []
        header: dict[str, int] = {}
        aliases = {
            "wbs": "wbs", "раздел": "section", "объект": "object",
            "работа": "name", "код рсс": "estimate_code",
            "план начало": "start", "план конец": "finish",
            "% в гпр на срез": "progress", "комментарий мэппинга": "basis",
        }
        for values in ws.iter_rows(values_only=True):
            norm = [str(v or "").strip().lower().replace("ё", "е") for v in values]
            if not header and "wbs" in norm and "работа" in norm:
                for idx, value in enumerate(norm):
                    if value in aliases:
                        header[aliases[value]] = idx
                continue
            if not header:
                continue
            def cell(key: str) -> Any:
                idx = header.get(key, -1)
                return values[idx] if 0 <= idx < len(values) else None
            wbs = str(cell("wbs") or "").strip()
            name = str(cell("name") or "").strip()
            if not wbs or not name:
                continue
            start = actuals._date(cell("start"))
            finish = actuals._date(cell("finish"))
            if not start or not finish:
                continue
            rows.append({
                "id": wbs,
                "wbs": wbs,
                "section": str(cell("section") or "").strip(),
                "object": str(cell("object") or "").strip(),
                "name": name,
                "kind": "Работа",
                "is_work": True,
                "progress": actuals._schedule_progress(cell("progress")),
                "start": start,
                "finish": finish,
                "status": "",
                "overdue": False,
                "duration": (finish - start).days + 1,
                "predecessors": "",
                "estimate_code": str(cell("estimate_code") or "").strip().rstrip("."),
                "estimate_name": "",
                "basis": str(cell("basis") or "").strip(),
            })
        works = [row for row in rows if row["is_work"]]
        if not works:
            raise ValueError("на листе «BASELINE ГПР» не найдено работ")
        return {"rows": rows, "works": works, "overdue": [],
                "without_code": [r for r in works if not r["estimate_code"]]}
    finally:
        wb.close()


def _legacy_baseline_file(project: str) -> Path | None:
    modern = _project_dir(project) / "baseline" / "gpr.xlsx"
    if modern.exists():
        return modern
    # Backward-compatible migration from Claude's dated schedule snapshots:
    # freeze the earliest stored schedule rather than following later uploads.
    old = _project_dir(project) / "schedule"
    items = sorted(p for p in old.glob("*.xlsx") if not p.name.endswith(".pm.xlsx")) if old.exists() else []
    return items[0] if items else None


def _baseline_state(project: str, cut: Any = "") -> dict[str, Any]:
    import developaid_schedule_versions as versions
    folder = _project_dir(project)/'baseline'
    effective_cut = _iso(cut) or versions._now().date().isoformat()
    read = _APPROVED_SCHEDULE_READ.get()
    key = str(folder), effective_cut
    if read is not None and key in read:
        return read[key]
    legacy = _legacy_baseline_file(project)
    selected = versions.state(folder, legacy, effective_cut)
    if selected['revision']:
        taken_at = selected['effective_from']
    else:
        try:
            meta = json.loads((folder/'meta.json').read_text(encoding='utf-8'))
            taken_at = meta.get('taken_at') or '' if isinstance(meta, dict) else ''
        except (OSError, ValueError, TypeError):
            taken_at = legacy.stem if legacy and _day(legacy.stem) else ''
    result = dict(selected, taken_at=taken_at)
    if read is not None:
        read[key] = result
    return result


def _baseline_file(project: str, cut: Any = "") -> Path | None:
    return _baseline_state(project, cut)['path']


def _working_baseline_state(project: str, cut: Any = '') -> dict[str, Any]:
    """One active remaining plan; factual origin still uses _baseline_state."""
    current = _baseline_state(project)
    return current if current.get('baseline_scope') == 'remaining_work' else _baseline_state(project, cut)


def _working_baseline_file(project: str, cut: Any = '') -> Path | None:
    return _working_baseline_state(project, cut)['path']


@approved_schedule_read
def schedule_version_preview(project: str, data: bytes, effective_from: str, *,
                             owner_rnv_date=None, owner_rnv_note=None, baseline_scope=None,
                             audit_cut=None) -> dict[str, Any]:
    import developaid_schedule_versions as versions
    if not str(project or '').strip():
        raise ValueError('Выберите проект.')
    sha = versions.digest(data)
    day = versions._day(effective_from).isoformat()
    if audit_cut is not None:
        versions._day(audit_cut)
    if owner_rnv_date is not None:
        versions._day(owner_rnv_date)
        if not isinstance(owner_rnv_note, str) or not owner_rnv_note.strip() or len(owner_rnv_note) > 1000:
            raise ValueError('Укажите основание плановой даты РНВ владельца (до 1000 знаков).')
    elif owner_rnv_note is not None:
        raise ValueError('Для решения владельца нужна плановая дата РНВ.')
    if baseline_scope is not None and baseline_scope not in {'full_schedule','remaining_work'}:
        raise ValueError('Укажите полный план или план оставшихся работ.')
    if day < versions._now().date().isoformat():
        raise ValueError('Новая версия может действовать с сегодняшней или будущей даты; прежние срезы сохраняются.')
    import developaid_monitor_ledgers as ledgers
    ledgers._xlsx_bounds(data)
    parsed = _read_baseline_gpr_bytes(data)
    if not parsed.get('works'):
        raise ValueError('В выбранном файле нет применимых работ утверждённого ГПР.')
    if any(str(work.get('progress_date') or '') > day for work in parsed['works']):
        raise ValueError('Дата версии раньше даты факта в шапке ГПР.')
    selected = _baseline_state(project)
    result = {'source_sha256': sha, 'expected_previous_sha256': selected['latest_source_sha256'],
            'active_source_sha256': selected['source_sha256'],
            'approved_previous_sha256': (selected['versions'][-1]['previous_source_sha256']
                                         if selected['versions'] else None),
            'latest_source_revision': len(selected['versions']),
            'effective_from': day, 'works': len(parsed['works']),
            'source_format': parsed.get('source_format') or 'gpr',
            'current_revision': selected['revision'],
            'owner_rnv_revision': selected['owner_rnv_revision'],
            'owner_rnv': selected['owner_rnv'],
            'proposed_owner_rnv': ({'date': owner_rnv_date, 'source': 'owner_decision',
                'note': owner_rnv_note.strip(), 'effective_from': day} if owner_rnv_date is not None else None),
            'baseline_scope': baseline_scope or selected['latest_baseline_scope'],
            'requires_initial_baseline': selected['path'] is None,
            'already_approved': sha == selected['latest_source_sha256'],
            'approved_effective_from': selected['latest_effective_from'] or selected['taken_at'],
            'message': 'Прежние версии и ручные связи сохранятся. Связи другой версии требуют отдельной проверки.'}
    result['capabilities'] = {'owner_rnv_v1': True, 'remaining_plan_v1': True, 'historical_fact_audit_v1': True}
    if audit_cut is not None:
        from developaid_schedule_audit import projection
        result['audit'] = projection(project, audit_cut)
    return result


@after_source_write(project_position=0, project_keyword='project', success=lambda result: not result.get('unchanged', False))
def approve_schedule_version(project: str, data: bytes, effective_from: str, *,
                             expected_previous_sha256: str, expected_source_sha256: str,
                             author: str = '', owner_rnv_date=None, owner_rnv_note=None,
                             expected_owner_rnv_revision=None, baseline_scope=None,
                             expected_revision=None) -> dict[str, Any]:
    import developaid_schedule_versions as versions
    preview = schedule_version_preview(project, data, effective_from, owner_rnv_date=owner_rnv_date,
                                      owner_rnv_note=owner_rnv_note, baseline_scope=baseline_scope)
    saved = versions.approve(_project_dir(project)/'baseline', _legacy_baseline_file(project), data,
                             expected_previous_sha256=expected_previous_sha256,
                             expected_source_sha256=expected_source_sha256,
                             effective_from=preview['effective_from'], author=author,
                             owner_rnv_date=owner_rnv_date, owner_rnv_note=owner_rnv_note,
                             expected_owner_rnv_revision=expected_owner_rnv_revision, baseline_scope=baseline_scope,
                             expected_revision=expected_revision)
    return {key: saved[key] for key in ('revision', 'source_sha256', 'effective_from', 'approved_at',
                                       'unchanged', 'owner_rnv_revision', 'owner_rnv', 'baseline_scope')}


def _fact_matches_baseline(project: str, cut: str, fact_day: str, source_sha256: str = '', *, archival=False) -> bool:
    import developaid_schedule_versions as versions
    return versions.accepts_fact(_project_dir(project)/'baseline', _legacy_baseline_file(project),
                                 cut, fact_day, source_sha256,
                                 selected=(_baseline_state(project, cut) if archival else _working_baseline_state(project, cut)),
                                 origin=_baseline_state(project, fact_day) if not source_sha256 else None)


def _schedule_fact_matches_baseline(project: str, path: Path, cut: str) -> bool:
    metadata = path.with_suffix('.source.json')
    source_sha = ''
    if metadata.exists():
        try:
            source_sha = json.loads(metadata.read_text(encoding='utf-8'))['source_sha256']
        except (OSError, ValueError, KeyError, TypeError):
            return False
    return _fact_matches_baseline(project, cut, path.stem, source_sha)


@after_source_write(project_position=0, project_keyword='project')
def store_schedule_fact(project: str, data: bytes, taken_at: Any, *, expected_source_sha256: str = '') -> dict[str, Any]:
    """Положить еженедельный ГПР-факт снимком: проценты и статусы поверх baseline.

    План проекта зафиксирован baseline и не меняется; меняется выполнение.
    Прораб проставляет проценты в тот же файл ГПР и присылает его раз в
    неделю — вместе с РСС. Каждый снимок хранится отдельно: переписанное
    прошлое видно только парой снимков.
    """
    day = _iso(taken_at)
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", day):
        raise ValueError("дата ГПР-факта нужна в виде ГГГГ-ММ-ДД")
    # Пустое имя ведёт в безымянный каталог «project», где утверждённого ГПР
    # нет, и отказ звучал как «baseline не загружен» — про чужую причину.
    if not str(project or "").strip():
        raise ValueError("Не указан проект: впишите название проекта в поле «Проект» вверху "
                         "страницы и загрузите файл ещё раз.")
    # Wide corpus GPR is a separate source snapshot, never a WBS percentage
    # overlay. In particular it must not replace the latest ordinary fact file.
    import developaid_gpr_corpus as corpus_gpr
    corpus = corpus_gpr.read(data)
    if corpus is not None:
        saved = corpus_gpr.store(project, data, day, corpus)
        active = _working_baseline_state(project, day)
        review = {}
        if active.get('path') and active.get('taken_at') and day >= active['taken_at']:
            from developaid_corpus_facts import review_source
            review = review_source(project, saved, active, '')
        if active.get('baseline_scope') == 'remaining_work':
            shown = corpus_gpr.for_view(project, day, baseline_sha256=active['source_sha256'])
            return {'taken_at': day, 'works': 0, 'completed': 0, 'corpus_gpr': shown,
                    'corpus_gpr_html': corpus_gpr.render_overview(shown, day),
                    'archived_source_sha256': saved['sha256'],
                    'message': 'Исходник сохранён для проверки. Действующий утверждённый план не изменён.',
                    **review}
        return {"taken_at": day, "works": 0, "completed": 0,
                "corpus_gpr": saved, "corpus_gpr_html": corpus_gpr.render(saved),
                "message": saved["reason"], **review}
    selected = _baseline_state(project, day)
    if ((selected['revision'] and not expected_source_sha256)
            or (expected_source_sha256 and expected_source_sha256 != selected['source_sha256'])):
        raise ValueError('Утверждённый план изменился. Обновите срез перед загрузкой ГПР-факта.')
    try:
        parsed = _read_baseline_gpr_bytes(data)
    except ValueError:
        parsed = {"works": []}
    packages = None
    if not parsed["works"]:
        # Укрупнённый ГПР по пакетам («Раздел / пакет», «Факт <дата>»): работ
        # в нём нет, процент пакета разносится на работы утверждённого ГПР.
        packages = _schedule_packages(project, data, day)
        if packages is None:
            import developaid_gpr_packages as gpr_packages

            raise ValueError(
                "Это не график работ: в файле нет ни листа «ГПР» со строками типа «Работа», "
                "ни таблицы пакетов с колонками «Раздел / пакет» и «Факт <дата>». "
                f"{gpr_packages.describe(data)} Справки по договорам и спорам загружают в "
                "блок «Споры и претензии» на странице сводки.")
    if selected['revision'] and packages is None:
        approved = _read_baseline_gpr(project, day)
        def definitions(works):
            return {str(work.get('id') or work.get('wbs') or ''):
                    tuple(_iso(work.get(key)) for key in ('name','object','section','wbs','start','finish'))
                    for work in works}
        if definitions(parsed['works']) != definitions(approved['works']):
            raise ValueError('ГПР-факт относится к другому составу работ или плану. Загрузите файл текущей утверждённой версии.')
    folder = _project_dir(project) / "schedule_fact"
    folder.mkdir(parents=True, exist_ok=True)
    path = _inside(folder, f"{day}.xlsx")
    import developaid_schedule_versions as versions
    with versions.lock(_project_dir(project)/'baseline'):
        if selected['source_sha256'] != _baseline_state(project, day)['source_sha256']:
            raise versions.ScheduleVersionConflict('Утверждённый план изменился во время загрузки. Обновите срез.')
        if path.exists():
            raise FileExistsError(
                f"ГПР-факт на {_dotted(day)} уже загружен{_stored_fact_words(project, day)}. "
                "Загруженный снимок не заменяется: уберите его кнопкой «Убрать ГПР-факт на эту "
                "дату» или поставьте вверху страницы другую дату.")
        versions._atomic(_inside(folder, f'{day}.source.json'), json.dumps({
            'source_sha256': selected['source_sha256']}, ensure_ascii=False).encode())
        versions._atomic(path, data)
    works = packages["works"] if packages else parsed["works"]
    out = {
        "taken_at": day,
        "works": len(works),
        "completed": sum(1 for row in works
                         if "заверш" in str(row.get("status") or "").lower()
                         or (row.get("progress") or 0) >= 0.999),
    }
    if packages:
        out["packages"] = {key: packages[key] for key in (
            "fact_day", "packages", "matched_packages", "unmatched", "ambiguous", "no_fact")}
    return out


@after_source_write(project_position=0, project_keyword='project')
def withdraw_schedule_fact(project: str, taken_at: Any, author: str = "") -> dict[str, Any]:
    """Убрать ГПР-факт на дату из расчёта: файл уходит в архив, не удаляется.

    Владелец, 30.10.2026, о ГПР по пакетам: «этот файл не подходит», процент
    целого пакета на каждой работе дал паркинг 60% при плане 49%. Снимок
    остаётся в `schedule_fact/withdrawn/` с записью, кто и когда его убрал:
    переписанное прошлое должно быть видно.
    """
    day = _iso(taken_at)
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", day):
        raise ValueError("дата ГПР-факта нужна в виде ГГГГ-ММ-ДД")
    if not str(project or "").strip():
        raise ValueError("Не указан проект: впишите название проекта в поле «Проект» вверху "
                         "страницы.")
    folder = _project_dir(project) / "schedule_fact"
    path = _inside(folder, f"{day}.xlsx") if folder.exists() else None
    if path is None or not path.exists():
        loaded = sorted(item.stem for item in folder.glob("*.xlsx")) if folder.exists() else []
        raise FileNotFoundError(
            f"ГПР-факта на {_dotted(day)} в проекте «{project}» нет. "
            + (f"Загружены: {', '.join(_dotted(item) for item in loaded)}." if loaded
               else "ГПР-факт в этом проекте ещё не загружали."))
    archive = folder / "withdrawn"
    archive.mkdir(parents=True, exist_ok=True)
    stamp = datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%d%H%M%S")
    target = archive / f"{day}-{stamp}.xlsx"
    path.rename(target)
    (archive / f"{day}-{stamp}.json").write_text(json.dumps(
        {"taken_at": day, "withdrawn_at": stamp, "author": author}, ensure_ascii=False),
        encoding="utf-8")
    return {"taken_at": day, "withdrawn": True}


def _dotted(day: str) -> str:
    return ".".join(reversed(day.split("-")))


def _stored_fact_words(project: str, day: str) -> str:
    """Что лежит в уже загруженном ГПР-факте: по отказу видно, тот ли это файл."""
    try:
        stored = latest_schedule_fact(project, day)
    except Exception:  # noqa: BLE001 — отказ о дубле важнее подробностей
        return ""
    if not stored or stored.get("taken_at") != day:
        return ""
    packages = stored.get("packages")
    if packages:
        on = f", факт на {_dotted(packages['fact_day'])}" if packages.get("fact_day") else ""
        return (f": это ГПР по пакетам (пакетов {packages.get('packages', 0)}{on}, "
                f"с работами утверждённого ГПР сопоставлено "
                f"{packages.get('matched_packages', 0)})")
    return f": в нём работ ГПР — {len(stored.get('works') or [])}"


def _schedule_packages(project: str, data: bytes, cut: str = '') -> dict[str, Any] | None:
    """ГПР-факт по пакетам → строки работ утверждённого ГПР; не пакеты — None."""
    import developaid_gpr_packages as gpr_packages

    found = gpr_packages.read(data)
    if found is None:
        return None
    try:
        baseline = _read_baseline_gpr(project, cut).get("works") or []
    except FileNotFoundError:
        baseline = []
    if not baseline:
        raise ValueError(f"ГПР-факт по пакетам разносится на работы утверждённого ГПР, а в "
                         f"проекте «{project}» он в Мониторе не загружен. Проверьте название "
                         "проекта вверху страницы или сначала загрузите утверждённый ГПР.")
    return dict(gpr_packages.apply(found["packages"], baseline), fact_day=found["fact_day"])


@after_source_write(project_position=0, project_keyword='project')
def replace_finance_baseline(project: str, data: bytes,
                             taken_at: Any, file_name: str = "") -> dict[str, Any]:
    import developaid_finance_allocations as allocations
    with allocations.source_lock(project):
        return _replace_finance_baseline_locked(project, data, taken_at, file_name)


def _replace_finance_baseline_locked(project: str, data: bytes,
                                     taken_at: Any, file_name: str = "") -> dict[str, Any]:
    """Заменить финансовый baseline утверждённым пересчётом.

    Финкнигу пересчитывают решением — например, когда потребность фасадов
    переводят на согласованный график. Прежняя книга не выбрасывается, а
    уходит снимком в историю: переписанное прошлое должно быть видно.
    """
    day = _iso(taken_at)
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", day):
        raise ValueError("дата пересчёта нужна в виде ГГГГ-ММ-ДД")
    from openpyxl import load_workbook
    import io as _io
    try:
        wb = load_workbook(_io.BytesIO(data), read_only=True)
    except Exception:
        raise ValueError("файл не читается как книга Excel")
    try:
        import developaid_monitor_dashboard as dashboard
        if not any(name in wb.sheetnames for name in dashboard.FINANCE_SHEETS):
            raise ValueError(dashboard.finance_sheets_reason())
    finally:
        wb.close()
    folder = _project_dir(project) / "baseline"
    import developaid_schedule_versions as versions
    with versions.lock(folder):
        path = folder / "finance.xlsx"
        if path.exists():
            history = _project_dir(project) / "finance_history"
            history.mkdir(parents=True, exist_ok=True)
            stamp = datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%d%H%M%S")
            versions._atomic(history / f"replaced-{stamp}.xlsx", path.read_bytes())
        meta = _write_finance_pair(folder, data, day, file_name)
    return {"taken_at": day, "replaced": True, "file_name": meta["file_name"]}



def _write_finance_pair(folder: Path, data: bytes, day: str, file_name: str) -> dict:
    """Publish a source-bound pair while the caller holds the baseline file lock.

    Metadata goes first and carries the new source hash. If a writer stops
    before replacing the book, a reader rejects the mismatched pair instead
    of presenting a new book under the previous source's date and filename.
    """
    import hashlib
    import developaid_schedule_versions as versions
    # Книга хранится под общим именем, поэтому исходное имя файла и время
    # загрузки записываются рядом: подсказка плитки «Утверждённый бюджет»
    # называет источник (владелец, 02.11.2026). Пустое имя — так и пишется:
    # «нет данных», а не выдуманное.
    # Браузер на Windows может прислать путь с «\», имя — последняя часть.
    meta = {"file_name": re.split(r"[\\/]", str(file_name or "").strip())[-1],
            "uploaded_at": datetime.datetime.now(datetime.timezone.utc).isoformat(),
            "taken_at": day, "source_sha256": hashlib.sha256(data).hexdigest()}
    versions._atomic(folder / FINANCE_META, json.dumps(meta, ensure_ascii=False).encode("utf-8"))
    versions._atomic(folder / "finance.xlsx", data)
    return meta


# Имя исходного файла финансовой базы и время её загрузки.
FINANCE_META = "finance_meta.json"


def finance_baseline_meta(project: str) -> dict[str, Any]:
    """Что известно об источнике финансовой базы; нет записи — пустой словарь."""
    path = _project_dir(project) / "baseline" / FINANCE_META
    if not path.exists():
        return {}
    try:
        stored = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}
    except (OSError, ValueError):
        import developaid_reports_build_state as build_state
        build_state.technical_failure('finance_metadata')
        return {}
    if not isinstance(stored, dict):
        import developaid_reports_build_state as build_state
        build_state.technical_failure('finance_metadata')
    return stored if isinstance(stored, dict) else {}


@after_source_write(project_position=0, project_keyword='project')
def store_work_fact(project: str, rows: list[dict[str, Any]],
                    taken_at: Any, *, expected_source_sha256: str = '') -> dict[str, Any]:
    """Точечный факт по работам ГПР — процент и статус, введённые со страницы.

    В акте РСС нет имени работы — только статья, поэтому автоматически акт
    в работу не превращается. Точечный процент вводится в Ганте и хранится
    снимком; поздний снимок перекрывает раннюю запись той же работы, а
    незатронутые работы живут по актам и baseline.
    """
    day = _iso(taken_at)
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", day):
        raise ValueError("дата факта нужна в виде ГГГГ-ММ-ДД")
    cleaned = []
    for row in rows or []:
        tid = str(row.get("id") or "").strip()
        if not tid:
            continue
        try:
            progress = max(0.0, min(1.0, float(row.get("progress"))))
        except (TypeError, ValueError):
            continue
        cleaned.append({"id": tid, "progress": progress,
                        "status": str(row.get("status") or "")})
    if not cleaned:
        raise ValueError("ни в одной строке нет id и процента")
    folder = _project_dir(project) / "work_fact"
    folder.mkdir(parents=True, exist_ok=True)
    import developaid_schedule_versions as versions
    with versions.lock(_project_dir(project)/'baseline'):
        selected = _baseline_state(project, day)
        if ((selected['revision'] and not expected_source_sha256)
                or (expected_source_sha256 and expected_source_sha256 != selected['source_sha256'])):
            raise ValueError('Утверждённый план изменился. Обновите срез перед записью процента.')
        suffix = f".{selected['source_sha256']}" if selected['revision'] else ''
        path = _inside(folder, f"{day}{suffix}.json")
        stored = []
        if path.exists():
            stored = json.loads(path.read_text(encoding="utf-8")).get("rows", [])
        merged = {row["id"]: row for row in stored}
        merged.update({row["id"]: row for row in cleaned})
        versions._atomic(path, json.dumps({'taken_at': day, 'rows': list(merged.values()),
                                         'source_sha256': selected['source_sha256']}, ensure_ascii=False).encode())
    return {"taken_at": day, "works": len(cleaned)}


# Монолитный цикл: работы, которые физически не могут быть не сделаны, когда
# объект стоит в бетоне до верха. Правило выведено на Кутузове: тендерный
# график держал нули на котловане при статусе стройки «под фасад».
_MONOLITH_CYCLE = re.compile(
    r"котлован|бетонн[а-я]* подготов|гидроизоляц|стяжк|фундамент|монолит"
    r"|несущ|перекрыт|колонн|каркас|армирован|арматур|балк|ростверк|шпунт"
    r"|земляны|свай|обратн[а-я]* засыпк|распределительн[а-я]* балк",
    re.IGNORECASE)

# Поэтажный монолит («5-й этаж верт констр», «тех этаж ПП») закрывается только
# при явно названном объекте: по всему проекту разом его закрывать нельзя —
# у корпуса 3 верхние этажи ещё в опалубке, и «сотня на всё» соврала бы.
_FLOOR_MONOLITH = re.compile(
    r"верт[\s.]*констр|\bпп\b|тех[\s.]*этаж|\d+\s*-?\s*[ыои]{0,2}й?\s*этаж",
    re.IGNORECASE)


def close_completed_stage(project: str, object_query: str,
                          taken_at: Any, *, expected_source_sha256: str = '') -> dict[str, Any]:
    """Экспертная разметка: закрыть сотней монолитный цикл объекта.

    Проценты пишутся точечными фактами поверх графика — сам baseline не
    трогается, и разметку видно снимком: кто, когда и что закрыл.
    """
    baseline = _read_baseline_gpr(project, _iso(taken_at))
    query = str(object_query or "").strip().lower()
    rows = []
    for work in baseline["works"]:
        status = str(work.get("status") or "").lower()
        if "заверш" in status or (work.get("progress") or 0) >= 0.999:
            continue
        haystack = f"{work.get('object') or ''} {work.get('section') or ''}".lower()
        if query and query not in haystack:
            continue
        name = str(work.get("name") or "")
        if not (_MONOLITH_CYCLE.search(name)
                or (query and _FLOOR_MONOLITH.search(name))):
            continue
        rows.append({"id": str(work.get("id")), "progress": 1.0,
                     "status": "Завершено (экспертная разметка)"})
    if not rows:
        return {"taken_at": _iso(taken_at), "works": 0}
    return store_work_fact(project, rows, taken_at, expected_source_sha256=expected_source_sha256)


def work_facts(project: str, upto: str = "", *, archival=False) -> dict[str, dict[str, Any]]:
    """Все точечные факты по работам, поздние поверх ранних."""
    folder = _project_dir(project) / "work_fact"
    if not folder.exists():
        return {}
    out: dict[str, dict[str, Any]] = {}
    items = sorted(folder.glob("*.json"))
    if upto:
        items = [item for item in items if item.stem.split('.', 1)[0] <= upto]
    for path in items:
        payload = json.loads(path.read_text(encoding='utf-8'))
        if not _fact_matches_baseline(project, upto or datetime.date.today().isoformat(),
                                      path.stem.split('.', 1)[0], payload.get('source_sha256') or '', archival=archival):
            continue
        for row in payload.get("rows", []):
            # The file name is the decision date; keep it as the value's origin.
            out[str(row.get("id"))] = dict(row, recorded_day=path.stem.split(".", 1)[0])
    return out


def latest_schedule_fact(project: str, upto: str = "") -> dict[str, Any] | None:
    """Свежайший снимок ГПР-факта, не позднее `upto`. Нет снимка — None."""
    path = _latest(project, "schedule_fact", ".xlsx", upto)
    if path is None:
        return None
    data = path.read_bytes()
    try:
        parsed = _read_baseline_gpr_bytes(data)
    except ValueError:
        parsed = {"works": []}
    if not parsed["works"]:
        packages = _schedule_packages(project, data, upto)
        if packages is not None:
            parsed = {"works": packages.pop("works"), "packages": packages}
    parsed["taken_at"] = path.stem
    return parsed


def _read_baseline_gpr(project: str, cut: Any = "") -> dict[str, Any]:
    path = _baseline_file(project, cut)
    if path is None:
        raise FileNotFoundError("не загружен baseline ГПР")
    data = path.read_bytes()
    return _read_baseline_gpr_bytes(data)


def _read_working_baseline_gpr(project: str, cut: Any = '') -> dict[str, Any]:
    path = _working_baseline_file(project, cut)
    if path is None:
        raise ApprovedScheduleMissing('не загружен действующий ГПР')
    return _read_baseline_gpr_bytes(path.read_bytes())


def _latest(project: str, kind: str, suffix: str, upto: str = "") -> Path | None:
    folder = _project_dir(project) / kind
    if not folder.exists():
        return None
    items = sorted(folder.glob(f"*{suffix}"))
    if upto:
        items = [item for item in items if item.stem <= upto]
    return items[-1] if items else None


def _codes(expr: Any) -> list[str]:
    text = str(expr or "")
    out: list[str] = []
    for token in re.findall(r"\d+(?:\.\d+)+", text):
        token = token.rstrip(".")
        if token not in out:
            out.append(token)
    return out


def _descendants(estimate: dict[str, Any], roots: list[str]) -> set[str]:
    children: dict[str, set[str]] = {}
    for row in estimate["rows"]:
        parent = str(row.get("parent") or "")
        if parent:
            children.setdefault(parent, set()).add(row["code"])
    selected: set[str] = set()
    stack = list(roots)
    while stack:
        code = stack.pop()
        if code in selected:
            continue
        selected.add(code)
        stack.extend(children.get(code, ()))
    return selected


def _rss_metrics(estimate: dict[str, Any], works: dict[str, Any], expr: Any,
                 cut: datetime.date) -> dict[str, Any]:
    roots = _codes(expr)
    if not roots:
        return {"known": False, "codes": [], "eac": 0.0, "accepted": 0.0,
                "progress": None, "rate_3m": None, "last_act": None}
    matched = _descendants(estimate, roots)
    # EAC is read from the declared root rows. Summing descendants would double
    # count RSS hierarchy rows.
    eac = sum(float((estimate["by_code"].get(code) or {}).get("estimate") or 0.0)
              for code in roots)
    selected = [row for row in works["rows"]
                if row.get("construction") and row.get("code") in matched
                and row.get("date") and row["date"] <= cut]
    accepted = sum(float(row.get("amount") or 0.0) for row in selected)
    window = cut - datetime.timedelta(days=92)
    recent = sum(float(row.get("amount") or 0.0) for row in selected
                 if row["date"] > window)
    progress = accepted / eac if eac > 0 else None
    rate = recent / eac / 3.0 if eac > 0 else None
    last_act = max((row["date"] for row in selected), default=None)
    return {"known": eac > 0, "codes": roots, "eac": eac,
            "accepted": accepted, "progress": progress,
            "rate_3m": rate, "last_act": last_act}


def _plan_progress(start: datetime.date, finish: datetime.date,
                   cut: datetime.date) -> float:
    if cut < start:
        return 0.0
    if cut >= finish:
        return 1.0
    duration = max(1, (finish - start).days)
    return max(0.0, min(1.0, (cut - start).days / duration))


def _forecast_finish(cut: datetime.date, progress: float | None,
                     rate_3m: float | None, baseline_finish: datetime.date,
                     last_act: datetime.date | None) -> datetime.date | None:
    if progress is None:
        return None
    if progress >= 1.0:
        return last_act or cut
    if rate_3m and rate_3m > 1e-9:
        months = max(0.0, (1.0 - max(0.0, progress)) / rate_3m)
        return cut + datetime.timedelta(days=round(months * 30.4375))
    return None


def _undated_works(baseline: dict[str, Any]) -> list[dict[str, Any]]:
    """Works of the approved GPR the calendar cannot place, with the reason.

    Schedule rows require both plan dates; a work left out of them must stay
    visible with its own source cell instead of silently leaving the Gantt."""
    return [{"id": item.get("id", ""), "wbs": item.get("wbs", ""), "name": item.get("name", ""),
             "object": item.get("object", ""), "section": item.get("section", ""),
             "level": "task", "plan_start": _iso(item.get("start")), "plan_finish": _iso(item.get("finish")),
             "construction_work": item.get("construction_work"), "source_cells": item.get("source_cells"),
             "source_format": item.get("source_format") or baseline.get("source_format") or "",
             "reason": item.get("date_problem") or "в утверждённом ГПР нет даты начала или окончания"}
            for item in baseline.get("works") or [] if not item.get("start") or not item.get("finish")]


def _schedule_reason(baseline: dict[str, Any], rows: list[dict[str, Any]]) -> str:
    """Why the GPR calendar is empty — the one phrase every surface shows.

    Both schedule paths (plan only and plan with the RSS) set it; the page
    prints it as is instead of composing its own wording."""
    if rows:
        return ""
    if baseline.get("works"):
        return "В ГПР нет полных корректных дат. Работы и известные проценты доступны; плановые полосы пока построить нельзя."
    return "Утверждённый график работ не загружен."


def _schedule_plan_fact(project: str, rss_path: Path, cut: Any) -> dict[str, Any]:
    cut_date = _day(cut) or _day(rss_path.stem)
    if cut_date is None:
        raise ValueError("не задана дата среза")
    try:
        baseline = _read_working_baseline_gpr(project, cut_date)
    except ApprovedScheduleMissing:
        return {"cut": cut_date, "rows": [], "risks": 0,
                "baseline_end": None, "forecast_end": None, "undated_works": [],
                "reason": "Утверждённый график работ не загружен."}
    estimate = actuals.read_estimate(rss_path)
    works = actuals.read_completed_works(rss_path)
    rows = []
    for item in baseline["works"]:
        start, finish = item.get("start"), item.get("finish")
        if not start or not finish:
            continue
        plan = _plan_progress(start, finish, cut_date)
        metrics = _rss_metrics(estimate, works, item.get("estimate_code"), cut_date)
        fact = metrics["progress"]
        rate = metrics["rate_3m"]
        forecast = _forecast_finish(cut_date, fact, rate, finish, metrics["last_act"])
        remaining_months = max((finish - cut_date).days / 30.4375, 0.0)
        required_rate = ((1.0 - max(0.0, fact or 0.0)) / remaining_months
                         if fact is not None and remaining_months > 0 else None)
        if cut_date < start:
            status = "ПО ПЛАНУ: НЕ НАЧАТО"
        elif fact is None:
            status = "НЕТ ДАННЫХ РСС"
        elif fact >= 1.0:
            status = "ЗАВЕРШЕНО"
        elif (not rate or rate <= 1e-9) and fact + 1e-9 < plan:
            status = "НЕТ ТЕМПА / РИСК"
        elif forecast and forecast > finish:
            status = "ОТСТАВАНИЕ"
        elif fact + 1e-9 >= plan:
            status = "В СРОК"
        else:
            status = "ОТСТАВАНИЕ"
        duration = max(1, (finish - start).days)
        fact_date = (start + datetime.timedelta(days=round(duration * min(max(fact or 0.0, 0.0), 1.0)))
                     if fact is not None else None)
        rows.append({
            "id": item.get("id", ""), "wbs": item.get("wbs", ""),
            "section": item.get("section", ""), "object": item.get("object", ""),
            "name": item.get("name", ""), "code": item.get("estimate_code", ""),
            "basis": item.get("basis", ""), "construction_work": item.get("construction_work") is True,
            "source_format": item.get("source_format") or "", "source_cells": item.get("source_cells"),
            "plan_start": start, "plan_finish": finish,
            "plan_progress": plan, "actual_progress": fact,
            "actual_equivalent_date": fact_date,
            "accepted": metrics["accepted"], "eac": metrics["eac"],
            "rate_3m": rate, "required_rate": required_rate,
            "forecast_finish": forecast,
            "delta_days": ((forecast - finish).days if forecast else None),
            "status": status,
        })
    risks = [r for r in rows if r["status"] in {"ОТСТАВАНИЕ", "НЕТ ТЕМПА / РИСК"}]
    forecast_end = max((r["forecast_finish"] for r in rows if r["forecast_finish"]), default=None)
    baseline_end = max((r["plan_finish"] for r in rows), default=None)
    return {"cut": cut_date, "rows": rows, "risks": len(risks),
            "source_format": baseline.get("source_format") or "",
            "baseline_end": baseline_end, "forecast_end": forecast_end,
            "reason": _schedule_reason(baseline, rows), "undated_works": _undated_works(baseline)}


def _payment_baseline_from_file(path: Path) -> dict[str, Any]:
    from openpyxl import load_workbook
    wb = load_workbook(path, read_only=True, data_only=True)
    try:
        if "CF ПЛАН-ФАКТ" not in wb.sheetnames:
            return {"known": False, "series": {}, "source": ""}
        ws = wb["CF ПЛАН-ФАКТ"]
        rows = list(ws.iter_rows(values_only=True))
        plan_row = None
        date_row = None
        total_row = None
        for i, row in enumerate(rows):
            normalized = [str(v or "").strip().lower().replace("ё", "е") for v in row]
            if normalized.count("план") >= 2:
                plan_row = i
                # date row is usually two rows above, but find nearest preceding
                # row carrying at least two Excel dates.
                for j in range(i - 1, max(-1, i - 5), -1):
                    if sum(isinstance(v, (datetime.date, datetime.datetime)) for v in rows[j]) >= 2:
                        date_row = j
                        break
            if normalized and normalized[0] in {"итого проект", "итого"}:
                # In the four-column layout this row itself carries Plan values;
                # prefer the last matching total row before alternate series.
                total_row = i
        if plan_row is None or date_row is None:
            return {"known": False, "series": {}, "source": "CF ПЛАН-ФАКТ"}
        # Pick the explicit ИТОГО ПРОЕКТ row if present.
        for i, row in enumerate(rows):
            if str(row[0] or "").strip().lower() == "итого проект":
                total_row = i
                break
        if total_row is None:
            return {"known": False, "series": {}, "source": "CF ПЛАН-ФАКТ"}
        dates_by_col: dict[int, datetime.date] = {}
        last_date = None
        for col, value in enumerate(rows[date_row]):
            if isinstance(value, datetime.datetime):
                last_date = value.date().replace(day=1)
            elif isinstance(value, datetime.date):
                last_date = value.replace(day=1)
            if last_date is not None:
                dates_by_col[col] = last_date
        series: dict[str, float] = {}
        for col, label in enumerate(rows[plan_row]):
            if str(label or "").strip().lower() != "план":
                continue
            month = dates_by_col.get(col)
            if month is None:
                continue
            value = actuals._money(rows[total_row][col] if col < len(rows[total_row]) else None)
            series[month.isoformat()] = value * (1e6 if abs(value) < 100_000 else 1.0)
        return {"known": bool(series), "series": series, "source": "CF ПЛАН-ФАКТ"}
    finally:
        wb.close()


def _payment_baseline(project: str) -> dict[str, Any]:
    folder = _project_dir(project) / "baseline"
    for name in ("finance.xlsx", "gpr.xlsx"):
        path = folder / name
        if path.exists():
            parsed = _payment_baseline_from_file(path)
            if parsed["known"]:
                return parsed
    return {"known": False, "series": {}, "source": ""}


def _payment_plan_fact(project: str, rss_path: Path, cut: Any) -> dict[str, Any]:
    payments = actuals.read_payments(rss_path)
    fact: dict[str, float] = {}
    for row in payments["rows"]:
        date = row.get("date")
        if not date:
            continue
        month = date.replace(day=1).isoformat()
        fact[month] = fact.get(month, 0.0) + float(row.get("amount") or 0.0)
    baseline = _payment_baseline(project)
    months = sorted(set(fact) | set(baseline["series"]))
    rows = []
    for month in months:
        plan = float(baseline["series"].get(month, 0.0)) if baseline["known"] else None
        actual = float(fact.get(month, 0.0))
        rows.append({"month": month, "plan": plan, "fact": actual,
                     "delta": (actual - plan if plan is not None else None)})
    return {"known": baseline["known"], "source": baseline["source"],
            "rows": rows, "plan_total": (sum(baseline["series"].values()) if baseline["known"] else None),
            "fact_total": sum(fact.values()), "last_fact": _iso(payments.get("last"))}


def build(project: str, cut: Any, programme: dict[str, Any] | None = None,
          upto: str = "") -> dict[str, Any]:
    """Build current control view from fixed baseline + one latest RSS snapshot.

    ``programme`` is accepted only for backward call compatibility and ignored.
    """
    rss_path = _latest(project, "estimate", ".xlsx", upto)
    if rss_path is None:
        raise FileNotFoundError("нет ни одного снимка РСС")
    effective_cut = _day(cut) or _day(rss_path.stem)
    if effective_cut is None:
        raise ValueError("не задана дата среза")
    estimate = actuals.read_estimate(rss_path)
    works = actuals.read_completed_works(rss_path)
    payments = actuals.read_payments(rss_path)
    contracts = actuals.read_contracts(rss_path)
    schedule = _schedule_plan_fact(project, rss_path, effective_cut)
    cash = _payment_plan_fact(project, rss_path, effective_cut)
    total = estimate.get("total") or {}
    return _plain({
        "cut": effective_cut,
        "source": {"estimate": rss_path.stem, "baseline": _iso((_project_dir(project) / "baseline" / "meta.json").exists())},
        "money": {
            "estimate": float(total.get("estimate") or 0.0),
            "contracted": float(total.get("contracted") or 0.0),
            "paid": float(total.get("paid") or payments.get("total") or 0.0),
            "accepted": float(total.get("completed") or works.get("total") or 0.0),
            "payment_fact": float(payments.get("total") or 0.0),
            "contracts": len(contracts.get("rows") or []),
        },
        "schedule": schedule,
        "payments": cash,
        "by_code": schedule["rows"],
    })


def gantt(project: str, cut: Any, upto: str = "") -> dict[str, Any]:
    """Gantt bars: fixed plan + RSS-derived actual progress + forecast."""
    rss_path = _latest(project, "estimate", ".xlsx", upto)
    if rss_path is None:
        raise FileNotFoundError("нет ни одного снимка РСС")
    report = _schedule_plan_fact(project, rss_path, cut)
    bars = [{
        "id": r["id"], "wbs": r["wbs"], "name": r["name"],
        "section": r["section"], "object": r["object"], "code": r["code"],
        "baseline": [r["plan_start"], r["plan_finish"]],
        "plan": [r["plan_start"], r["plan_finish"]],
        # This is a cost-weighted position inferred from RSS acts, not a PM
        # actual-start/actual-finish claim.
        "fact": [r["plan_start"], r["actual_equivalent_date"]] if r["actual_equivalent_date"] else [None, None],
        "forecast_finish": r["forecast_finish"], "slip_days": r["delta_days"],
        "progress": r["actual_progress"], "plan_progress": r["plan_progress"],
        "rate_3m": r["rate_3m"], "status": r["status"],
        "overdue": r["status"] in {"ОТСТАВАНИЕ", "НЕТ ТЕМПА / РИСК"},
        "done": r["status"] == "ЗАВЕРШЕНО",
        "running": bool((r["actual_progress"] or 0) > 0 and r["status"] != "ЗАВЕРШЕНО"),
    } for r in report["rows"]]
    return _plain({
        "cut": report["cut"], "bars": bars, "by_code": report["rows"],
        "works": len(bars), "overdue": report["risks"],
        "baseline_end": report["baseline_end"], "forecast_end": report["forecast_end"],
        "source": {"schedule": "fixed-baseline", "estimate": rss_path.stem,
                   "with_baseline": True},
        "baseline": {"matched": len(bars), "total": len(bars)},
    })


def snapshots(project: str) -> dict[str, list[str]]:
    folder = _project_dir(project)
    def dates(kind: str, suffix: str) -> list[str]:
        path = folder / kind
        if not path.exists():
            return []
        return sorted(item.stem for item in path.glob(f"*{suffix}"))
    baseline = _baseline_file(project)
    return {
        "estimate": dates("estimate", ".xlsx"),
        "baseline": ["fixed"] if baseline else [],
        # Legacy keys kept so old clients do not break.
        "sales": dates("sales", ".json"),
        "schedule": [baseline.stem] if baseline else [],
        "programme": dates("programme", ".xlsx"),
        "proposal": sorted({item.split(".", 1)[0] for item in dates("proposal", ".json")}),
    }


def projects() -> list[dict[str, Any]]:
    """Проекты, по которым в Мониторе что-то лежит, и что именно.

    Каталог создаётся и при чтении (`_project_dir`), поэтому проект — это
    каталог хотя бы с одним непустым разделом, а не просто каталог. Имя на
    диске прошло `_slug`: пробелы стали «-». Для списка они возвращаются
    пробелами, если такое имя ведёт в тот же каталог; иначе имя — как на диске.
    """
    if not _SNAPSHOT_DIR.exists():
        return []
    out = []
    for folder in sorted(_SNAPSHOT_DIR.iterdir(), key=lambda item: item.name.lower()):
        if not folder.is_dir() or folder.name.startswith("."):
            continue
        # Lock files can be created by a read or baseline replacement. They
        # are operational metadata, not a saved source or allocation decision.
        kinds = sorted(part.name for part in folder.iterdir()
                       if part.is_dir() and any(not item.name.startswith(".")
                                                for item in part.iterdir()))
        if not kinds:
            continue
        label = folder.name.replace("-", " ")
        out.append({"project": label if _slug(label) == folder.name else folder.name,
                    "data": kinds})
    return out


@approved_schedule_read
def trend(project: str, cut: Any, programme: dict[str, Any] | None = None) -> list[dict[str, Any]]:
    points = []
    cutoff = _day(cut)
    for day in snapshots(project)["estimate"]:
        if cutoff is not None and (_day(day) is None or _day(day) > cutoff):
            continue
        # Trend returns only money/schedule points, never the AHR card.
        token = _HISTORICAL_TREND_READ.set(True)
        try:
            point = build(project, cut=day, upto=day)
        except Exception:
            continue
        finally:
            _HISTORICAL_TREND_READ.reset(token)
        points.append({
            "snapshot": day,
            "paid": point["money"]["paid"],
            "accepted": point["money"]["accepted"],
            "payment_fact": point["money"]["payment_fact"],
            "risks": point["schedule"]["risks"],
            "forecast_end": point["schedule"].get("forecast_end"),
        })
    return points


def moved_between_snapshots(project: str, first: str, second: str) -> dict[str, Any]:
    """Audit whether prior-month accepted works were rewritten between RSS snapshots."""
    def monthly(day: str) -> dict[str, float]:
        path = _inside(_project_dir(project) / "estimate", f"{day}.xlsx")
        if not path.exists():
            raise FileNotFoundError(f"нет снимка РСС на {day}")
        out: dict[str, float] = {}
        for row in actuals.read_completed_works(path)["rows"]:
            if row["construction"] and row["date"]:
                key = row["date"].strftime("%Y-%m")
                out[key] = out.get(key, 0.0) + row["amount"]
        return out
    before, after = monthly(first), monthly(second)
    months = sorted(set(before) | set(after))
    moved = [{"month": month, "before": before.get(month, 0.0),
              "after": after.get(month, 0.0),
              "delta": after.get(month, 0.0) - before.get(month, 0.0)}
             for month in months]
    return {"first": first, "second": second, "rows": moved,
            "rewritten": [r for r in moved if r["before"] > 0 and abs(r["delta"]) > 1e6]}


# ---------------------------------------------------------------------------
# Legacy write endpoints. They remain callable so a deployed older page does
# not fail during a rolling release, but their data no longer affects Monitor.
# ---------------------------------------------------------------------------

@after_source_write(project_position=0, project_keyword='project')
def store_sales(project: str, rows: list[dict[str, Any]], taken_at: Any) -> dict[str, Any]:
    """Продажи строками — то, чего книга ещё не знает.

    Книга обновляется раз в месяц и отстаёт; «в августе продано 4 лота»
    приходит словами задолго до выгрузки. Месяц из строк перекрывает тот же
    месяц книги в срезе.
    """
    day = _iso(taken_at)
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", day):
        raise ValueError("дата продаж нужна в виде ГГГГ-ММ-ДД")
    cleaned = []
    for row in rows or []:
        month = actuals._as_month(row.get("month"))
        if month is None:
            continue
        cleaned.append({
            "month": _iso(month)[:7],
            "units": float(row.get("units") or 0),
            "area": float(row.get("area") or 0),
            "revenue": float(row.get("revenue") or 0),
        })
    if not cleaned:
        raise ValueError("ни в одной строке нет месяца")
    folder = _project_dir(project) / "sales"
    folder.mkdir(parents=True, exist_ok=True)
    _inside(folder, f"{day}.json").write_text(json.dumps(
        {"taken_at": day, "rows": cleaned}, ensure_ascii=False), encoding="utf-8")
    return {"taken_at": day, "months": len(cleaned)}


def store_sales_file(project: str, data: bytes, taken_at: Any) -> dict[str, Any]:
    return store_sales(project, [], taken_at)


@after_source_write(project_position=0, project_keyword='project')
def store_programme(project: str, data: bytes, start: Any, taken_at: Any) -> dict[str, Any]:
    day = _iso(taken_at)
    folder = _project_dir(project) / "programme"
    folder.mkdir(parents=True, exist_ok=True)
    _inside(folder, f"{day}.xlsx").write_bytes(data)
    return {"taken_at": day, "ignored_by_monitor": True}


@after_source_write(project_position=0, project_keyword='project')
def store_proposal(project: str, data: bytes, sheet: str, start: Any,
                   code: str, taken_at: Any) -> dict[str, Any]:
    day = _iso(taken_at)
    folder = _project_dir(project) / "proposal"
    folder.mkdir(parents=True, exist_ok=True)
    slug = re.sub(r"[^0-9-]", "-", str(code))
    _inside(folder, f"{day}.{slug}.json").write_text(json.dumps({
        "taken_at": day, "code": code, "ignored_by_monitor": True,
    }, ensure_ascii=False), encoding="utf-8")
    return {"taken_at": day, "code": code, "ignored_by_monitor": True}
