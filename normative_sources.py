"""Один путь к публичному реестру для страницы, сторожа и знаний Платона."""
import json
from copy import deepcopy
from datetime import date
from functools import lru_cache
from pathlib import Path


def registry_path(root: Path) -> Path:
    # Docker создаёт эту копию из единственного исходного registry.json.
    # /app/data закрыт постоянным томом: файлы нового образа под ним не видны.
    shipped = root / "reference_data" / "normatives_registry.json"
    if shipped.is_file():
        return shipped
    return root / "data" / "normatives" / "registry.json"


@lru_cache(maxsize=1)
def _editions():
    rows = json.loads(registry_path(Path(__file__).resolve().parent).read_text(encoding="utf-8"))
    return tuple(dict(item, document=doc["id"], source=item.get("primary") or doc["source_url"])
                 for doc in rows for item in doc.get("calculation_editions", ()))


def moscow_rule(key, field, at):
    """Числа из образа. Модель не получает вымышленную дату начала действия."""
    moment = date.fromisoformat(str(at)) if at else None
    history = [r for r in _editions() if r["id"] == key]
    if not history or any(r["date_field"] != field for r in history):
        raise ValueError(f"Нет правила {key} для {field}")
    model, = [r for r in history if r["status"] == "model" and r["effective_from"] is None]
    chosen = model
    dates = set()
    for row in history:
        if row is model:
            continue
        if row["status"] != "verified" or not row["source"] or not row.get("checked"):
            raise ValueError(f"Не подтверждена версия {key}")
        start = date.fromisoformat(row["effective_from"])
        if start in dates:
            raise ValueError(f"Две версии {key} с {start}")
        dates.add(start)
        if moment and start <= moment and (chosen is model or row["effective_from"] > chosen["effective_from"]):
            chosen = row
    return dict(deepcopy(chosen), as_of=moment.isoformat() if moment else None)


@lru_cache(maxsize=1)
def _district_versions():
    acts = json.loads(registry_path(Path(__file__).resolve().parent).read_text(encoding="utf-8"))
    return tuple(dict(a["district_table"], start=a["effective_from"], act=a["id"], status=a.get("status"))
                 for a in acts if "district_table" in a)


def district_metadata(act):
    row, = [r for r in _district_versions() if r["act"] == act]
    return {"through": row["through"], "status": row["status"]}


def district_edition(key, at, sha):
    """Срок и отпечаток каждой таблицы независимы. Статус акта проверяется отдельно."""
    rows = [r for r in _district_versions() if r["id"] == key and
            date.fromisoformat(r["start"]) <= at and
            (not r["through"] or at <= date.fromisoformat(r["through"]))]
    if len(rows) != 1 or not sha or rows[0]["sha256"] != sha:
        return None
    return rows[0]["act"]
