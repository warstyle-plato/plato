"""Проверка мест использования и полноты нормативной приёмки. Без сетевых запросов."""
from __future__ import annotations

import argparse
import collections
import hashlib
import json
from datetime import date
from pathlib import Path
import re
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from normative_parameters import inventory

# Широкая выборка, включая встроенные JS и формулы книг. Это очередь разбора,
# никак не доказательство, что каждый литерал является требованием закона.
CANDIDATE = re.compile(r"(?<!\w)\d+(?:[.,_]\d+)*\b|[<>]=?|(?:[*/+-]\s*[\w(])|(?:\bif\b|\belse\b|\.get\()")
SKIP = {"tests", "docs", "scripts", "node_modules", ".github", "third_party"}
EXT = {".py", ".js", ".jsx", ".ts", ".tsx", ".json", ".csv", ".gz", ".yaml", ".yml", ".toml", ".xlsx", ".html"}


def candidates(path, content):
    if Path(path).suffix in {".gz", ".xlsx"}:
        yield path + ":binary:" + hashlib.sha256(content).hexdigest(), 0
        return
    seen = collections.Counter()
    for number, line in enumerate(content.decode("utf-8", errors="replace").splitlines(), 1):
        line = line.strip()
        if not line or line.startswith(("#", "//")) or not CANDIDATE.search(line):
            continue
        token = hashlib.sha256(line.encode()).hexdigest()[:20]
        seen[token] += 1
        yield f"{path}:{token}:{seen[token]}", number


def errors(rows, acts):
    seen = set()
    for row in rows:
        key = row["id"]
        if not key or key in seen:
            yield f"{key}: повтор ID"
        seen.add(key)
        for ref in row["consumers"].split():
            path, _, symbol = ref.partition(":")
            if not (ROOT / path).is_file() or symbol and symbol not in (ROOT / path).read_text():
                yield f"{key}: место не найдено {ref}"
        if row["kind"] in {"норма", "условно", "применимость"}:
            act = acts.get(row["act"], {})
            if not act.get("source_url") or row["clause"] in ("-", ""):
                yield f"{key}: нет источника или пункта"
        if not row["mode"] or not row["unit"]:
            yield f"{key}: нет применимости или единицы"
        for field in ("since", "checked"):
            if row[field] != "-":
                date.fromisoformat(row[field])
    editions = sorted((a for a in acts.values() if "price_k1" in a), key=lambda a:a["effective_from"])
    for index, item in enumerate(editions):
        if (item.get("issuer") != "ДГИ Москвы" or item.get("legal_date") != "application_date"
                or item.get("scope") != "Москва" or not item.get("source_url") or item["price_k1"] <= 0):
            yield item["id"] + ": применимость или источник k1"
        if index:
            prev = editions[index-1]
            if prev.get("superseded_from") != item["effective_from"] or prev["effective_from"] >= item["effective_from"]:
                yield item["id"] + ": разрыв или наложение редакций k1"


def scan(files, classified):
    for path in sorted(files):
        if Path(path).suffix not in EXT or set(Path(path).parts) & SKIP:
            continue
        # Карта классификации не является входом движка. Её собственные
        # идентификаторы рекурсивно менялись бы после каждой регистрации.
        if path == "reference_data/normative_sites.json":
            continue
        if path.startswith(("data/access/", "data/market/", "data/monitor/")):
            continue
        for key, line in candidates(path, (ROOT / path).read_bytes()):
            yield {"id": key, "file": path, "line": line, "classification": classified.get(key)}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--strict", action="store_true")
    parser.add_argument("--base", help="Сравнить новые строки с родителем PR")
    parser.add_argument("--report", type=Path)
    parser.add_argument("--details", type=Path)
    parser.add_argument("--trace", type=Path)
    args = parser.parse_args()
    acts = {x["id"]: x for x in json.loads((ROOT / "data/normatives/registry.json").read_text())}
    rows = inventory()
    problems = list(errors(rows, acts))
    classified = json.loads((ROOT / "reference_data/normative_sites.json").read_text())
    known = {row["id"]: row for row in rows}
    baseline = set()
    changed = set()
    if args.base:
        changed = set(subprocess.check_output(
            ["git", "diff", "--name-only", "--diff-filter=AMCR", "-z", args.base, "HEAD"], cwd=ROOT
        ).decode().split("\0"))
        for path in changed:
            if Path(path).suffix not in EXT or set(Path(path).parts) & SKIP:
                continue
            old = subprocess.run(["git", "show", args.base + ":" + path], cwd=ROOT, capture_output=True)
            if old.returncode == 0:
                baseline.update(key for key, _ in candidates(path, old.stdout))
    seen_sites = set()
    counts = collections.defaultdict(collections.Counter)
    files = subprocess.check_output(["git", "ls-files", "-z"], cwd=ROOT).decode().split("\0")
    stream = args.details.open("w") if args.details else None
    trace_rows = []
    for hit in scan(files, classified):
        if args.trace:
            trace_rows.append(hit)
        if stream:
            print(json.dumps(hit, ensure_ascii=False), file=stream)
        stats = counts[hit["file"]]
        stats["total"] += 1
        bound = hit["classification"]
        if bound is not None:
            seen_sites.add(hit["id"])
        if bound in known:
            stats["linked"] += 1
            if known[bound]["checked"] != "-" and known[bound]["since"] != "-" and known[bound]["checks"] != "-":
                stats["traced"] += 1
        elif bound not in {"project", "user", "technical"}:
            stats["unknown"] += 1
            if hit["file"] in changed and hit["id"] not in baseline:
                problems.append(f'{hit["file"]}:{hit["line"]} не зарегистрировано {hit["id"]}')
    if stream:
        stream.close()
    for key in classified.keys() - seen_sites:
        problems.append(key + ": зарегистрированное место изменилось или исчезло")
    unknown = sum(x["unknown"] for x in counts.values())
    if args.report:
        with args.report.open("w") as out:
            print("Модуль | Строк-кандидатов | Связано с ID | С датами и проверкой | Не разобрано", file=out)
            print("---|---:|---:|---:|---:", file=out)
            for path, c in sorted(counts.items()):
                print(f'{path} | {c["total"]} | {c["linked"]} | {c["traced"]} | {c["unknown"]}', file=out)
    print(f'{len(rows)} групп, {len(counts)} файлов, {unknown} неразобранных кандидатов')
    if args.trace:
        from scripts.normative_trace import table_report, write_report
        write_report(ROOT, files, trace_rows, args.trace, args.trace.with_suffix(".jsonl"))
        table_report(ROOT, args.trace, known, acts)
    if args.strict:
        if unknown:
            problems.append("Не все кандидаты классифицированы. См. отчёт по модулям.")
        for row in rows:
            if row["kind"] not in ("допущение", "ввод", "решение владельца") and any(
                    row[f] == "-" for f in ("act", "checks", "since", "checked")):
                problems.append(row["id"] + ": цепочка не подтверждена")
    for problem in problems[:50]:
        print(problem)
    if len(problems) > 50:
        print("Всего замечаний:", len(problems))
    return int(bool(problems))


if __name__ == "__main__":
    sys.exit(main())
