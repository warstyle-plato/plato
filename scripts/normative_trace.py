"""Очередь ручной ревизии от выходов расчётов. Не заменяет защиту по всему дереву."""
import ast
import collections
import json
from pathlib import Path

ROOTS = {
    "engine/economics.py": "calculate _calculate_economics",
    "engine/operating_model.py": "build_operating_model",
    "engine/financing.py": "simulate_financing nonres_overlay hotel_overlay",
    "engine/norms.py": "tep_derived_norms parking_demand vri_manual_payment recalculate_from_glavapu_baseline",
    "engine/nspd.py": "vri_manual",
    "engine/vri_tep.py": "vri_tep_quick",
    "engine/glavapu.py": "cadastral_tep_server",
    "engine/mo_calc.py": "mo_calculate mo_social_program mo_vri_payment",
    "engine/vri_payment.py": "build_vri_schedule",
    "engine/site_massing.py": "site_massing",
    "engine/site_height.py": "site_height_assessment",
    "engine/xlsx_book_v4_build.py": "build_project_workbook",
    "developaid_land_rent.py": "build",
    "mpt_calculator.py": "calculate_mpt_benefit",
    "mo_land_capacity.py": "land_capacity",
    "parking_norms.py": "required_spaces mixed_use_required",
    "education_ncs.py": "rate",
    "developaid_site_sunlight.py": "calculate",
    "vri_benefits.py": "compute",
}
FUNCTIONS = (ast.FunctionDef, ast.AsyncFunctionDef)


def reads(node):
    return {x.id for x in ast.walk(node) if isinstance(x, ast.Name) and isinstance(x.ctx, ast.Load)}


def slice_output(node):
    """Сохраняем все определения читаемых переменных, в том числе из запасных веток."""
    if not isinstance(node, FUNCTIONS):
        yield node
        return
    writers = collections.defaultdict(list)
    work = list(node.args.defaults) + [v for v in node.args.kw_defaults if v]
    for stmt in ast.walk(node):
        if isinstance(stmt, (ast.Return, ast.Yield, ast.YieldFrom)):
            work.append(stmt)
        elif isinstance(stmt, (ast.If, ast.While, ast.Assert)):
            work.append(stmt.test)
        elif isinstance(stmt, (ast.For, ast.AsyncFor)):
            work.append(stmt.iter)
        elif isinstance(stmt, (ast.Assign, ast.AnnAssign, ast.AugAssign)):
            for target in (stmt.targets if isinstance(stmt, ast.Assign) else [stmt.target]):
                for part in ast.walk(target):
                    if isinstance(part, ast.Name):
                        writers[part.id].append(stmt)
        elif isinstance(stmt, ast.Expr) and isinstance(stmt.value, ast.Call):
            call = stmt.value
            if isinstance(call.func, ast.Attribute):
                for name in reads(call.func.value):
                    writers[name].append(stmt)
            # Передача изменяемой книги или словаря вспомогательной функции.
            for arg in call.args:
                if isinstance(arg, ast.Name):
                    writers[arg.id].append(stmt)
    seen = set()
    while work:
        expr = work.pop()
        if expr in seen:
            continue
        seen.add(expr)
        yield expr
        for name in sorted(reads(expr)):
            work.extend(writers[name])


def trace(sources, roots):
    index = collections.defaultdict(list)
    technical = {}
    for path, text in sources.items():
        tree = ast.parse(text, path)
        for stmt in tree.body:
            if isinstance(stmt, FUNCTIONS + (ast.ClassDef,)):
                index[stmt.name].append((path, stmt))
            if isinstance(stmt, (ast.Assign, ast.AnnAssign)):
                for part in ast.walk(stmt):
                    if isinstance(part, ast.Name) and isinstance(part.ctx, ast.Store):
                        index[part.id].append((path, stmt))
        lines = text.splitlines()
        for node in ast.walk(tree):
            if not isinstance(node, FUNCTIONS + (ast.ClassDef, ast.Module)) or not ast.get_docstring(node, clean=False):
                continue
            doc = node.body[0]
            if lines[doc.end_lineno-1].encode()[doc.end_col_offset:].strip():
                continue
            for n in range(doc.lineno, doc.end_lineno + 1):
                technical[path, n] = "AST docstring"
    work = collections.deque()
    for path, names in roots.items():
        for name in names.split():
            hits = [(p, stmt) for p, stmt in index[name] if p == path]
            if not hits:
                raise ValueError(f"Потерян выход {path}:{name}")
            for p, stmt in hits:
                work.append((p, stmt, [f"{p}:{name}"]))
    seen, witness = set(), {}
    while work:
        path, stmt, chain = work.popleft()
        if stmt in seen:
            continue
        seen.add(stmt)
        for expr in slice_output(stmt):
            for part in ast.walk(expr):
                if isinstance(part, (ast.BinOp, ast.BoolOp, ast.Compare, ast.IfExp, ast.Subscript,
                                     ast.Constant, ast.Call, ast.UnaryOp, ast.AugAssign, ast.Name)):
                    witness.setdefault((path, part.lineno), chain)
                if isinstance(part, ast.Attribute):
                    name = part.attr
                elif isinstance(part, ast.Name) and isinstance(part.ctx, ast.Load):
                    name = part.id
                else:
                    continue
                for p, dep in index.get(name, ()):
                    if isinstance(part, ast.Attribute):
                        if not isinstance(part.value, ast.Name) or part.value.id not in {Path(p).stem, "core"}:
                            continue
                    elif p != path and not (path.startswith("engine/") and p.startswith("engine/")):
                        continue
                    if dep not in seen:
                        work.append((p, dep, chain + [f"{p}:{name}"]))
    return witness, technical


def write_report(root, files, rows, report, details):
    sources = {p: (root / p).read_text() for p in files
               if p.endswith(".py") and (p.startswith("engine/") or "/" not in p)}
    witness, technical = trace(sources, ROOTS)
    stats = collections.defaultdict(collections.Counter)
    gaps = collections.defaultdict(list)
    with details.open("w") as out:
        for row in rows:
            path, line = row["file"], row["line"]
            key = (path, line)
            counts = stats[path]
            if key in witness:
                role = "output"
                counts["total"] += 1
                if row["classification"]:
                    counts["bound"] += 1
                elif len(gaps[path]) < 8:
                    gaps[path].append(str(line))
            elif key in technical:
                role = technical[key]
            else:
                role = "pending"
            counts[role] += 1
            print(json.dumps(dict(row, role=role, chain=witness.get(key)), ensure_ascii=False), file=out)
    with report.open("w") as out:
        print("# Трассировка расчётных выходов\n", file=out)
        print("Числитель учитывает классифицированные строки, включая ввод и допущения. "
              "Знаменатель ограничен найденными зависимостями выходов. Это не доля принятых норм. "
              "Полные цепочки и строки доступны в trace.jsonl.\n", file=out)
        print("Модуль | Разобрано / найдено | Первые пробелы | Docstring | Вне трассы, требуют разбора", file=out)
        print("---|---:|---|---:|---:", file=out)
        for path, c in sorted(stats.items()):
            print(f"{path} | {c['bound']}/{c['total']} | {', '.join(gaps[path])} | "
                  f"{c['AST docstring']} | {c['pending']}", file=out)
    print(sum(stats.values(), collections.Counter()))


TABLES = {
    "data/mo_vri_kd.csv": ("mo.kd", "municipality", ["kd"]),
    "data/mo_market_price_379r.csv": ("mo.ksr", "municipality", ["price_rub_per_sqm"]),
    "data/mo_market_price.csv": ("mo.ksr", "municipality", ["price_rub_per_sqm"]),
    "data/moscow_parking_k2.csv": ("msk.attached", "district", ["k2_inside_ttk", "k2_outside_ttk", "k2"]),
    "data/upks_oks_quarters.csv.gz": ("mo.upks", "quarter", ["mkd", "parking", "commercial"]),
}


def table_values(root, tables=TABLES):
    import csv
    import gzip
    import math
    for path, (group, key, columns) in tables.items():
        seen = set()
        opener = gzip.open if path.endswith(".gz") else open
        with opener(root / path, "rt", encoding="utf-8-sig", newline="") as f:
            reader = csv.DictReader(f)
            for row in reader:
                area = row[key].strip()
                if not area or area in seen or None in row:
                    raise ValueError(f"{path}:{reader.line_num} неоднозначная территория {area}")
                seen.add(area)
                for field in columns:
                    raw = row[field].strip()
                    if group == "msk.attached" and "эксклава" in raw:
                        # Две территории в одной ячейке. Нельзя выбрать первое число.
                        yield dict(id=f"{group}/{area}/{field}", group=group, file=path,
                                   line=reader.line_num, value=None, condition=raw,
                                   reference=row["source"], status="требуется выбор территории")
                        continue
                    value = float(raw.replace(",", ".")) if raw else None
                    if value is not None and (not math.isfinite(value) or value < 0):
                        raise ValueError(f"{path}:{reader.line_num} неверное число {field}")
                    yield dict(id=f"{group}/{area}/{field}", group=group, file=path,
                               line=reader.line_num, value=value,
                               reference=row.get("document") or row.get("source"),
                               period=row.get("period"), status="нет данных" if value is None else "не подтверждено")
        if not seen:
            raise ValueError(f"{path} пуст")


def table_report(root, report, known, acts):
    counts = collections.defaultdict(collections.Counter)
    with report.with_name("tables.jsonl").open("w") as out:
        for cell in table_values(root):
            row = known[cell["group"]]
            act = acts[row["act"]]
            cell.update(consumers=row["consumers"], unit=row["unit"], scope=row["mode"],
                        clause=row["clause"], source=act["source_url"], since=row["since"],
                        checked=row["checked"])
            if cell["file"] == "data/mo_market_price_379r.csv":
                edition = acts["mo-379r-market-price"]
                cell.update(id=cell["id"] + "/379-Р", source=edition["source_url"],
                            since=edition["effective_from"], through=edition["district_table"]["through"],
                            checked=edition["verification"]["municipal_price_review"]["checked"])
            if cell["group"] == "mo.upks":
                cell.update(since="2024-01-01", reference="ГКО ОКС 01/2023, первичная таблица не подтверждена",
                            source=None)
            print(json.dumps(cell, ensure_ascii=False), file=out)
            counts[cell["file"]][cell["status"]] += 1
    with report.open("a") as out:
        print("\n## Территориальные таблицы\n", file=out)
        print("Модуль | Подтверждено / заполнено | Пустые ячейки (включая неприменимые) | Условные", file=out)
        print("---|---:|---:|---:", file=out)
        for file, count in counts.items():
            print(f"{file} | 0/{count['не подтверждено']} | {count['нет данных']} | {count['требуется выбор территории']}", file=out)
