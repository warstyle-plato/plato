"""Acts КС-2 of the contract card: one act in force per number and the volumes accumulated since the start.

Owner's decisions of 12.11.2026 (see docs/contract_schedule_control.md):

1. The fact of the works is read from the positions of the acts КС-2: each act adds
   its volumes to those of the earlier acts, from the start of the construction.
2. An act number loaded twice with different content: the later act (by the date of
   the act, then by the upload) is in force; the earlier one stays in the card and is
   shown as replaced. When the date of one of them is not read, the order of the acts
   is not known from the documents: the last upload is in force and the note says so.
   The same content in another file is one act, counted once.
3. An act is dated by the end of its reporting period. Without the period it is dated
   by the date of the act, and every result built on it is preliminary.

An act without a read number stands on its own: whether it repeats another is not known.
A position of the act without its number in the estimate stays with its act: whether it
is the same work as a position of another act is not known from its name.
"""
from __future__ import annotations

import re
from math import fsum

PRELIMINARY = "Период выполнения неизвестен; для расчёта использована дата акта."


def number(act: dict | None) -> str | None:
    """The act's number as digits without leading zeros («№ 07» → "7"); None when it was not read."""
    digits = re.findall(r"\d+", str((act or {}).get("number") or ""))
    return digits[-1].lstrip("0") or "0" if digits else None


def edition(act: dict | None) -> str | None:
    """The act's full number, by which its editions are told apart: «№ 01/2026» → "1/2026"; None when not read.

    `number` keeps only the last group of digits to match a KS-6a period label; acts «1/2026» and «2/2026»
    are two acts, not two editions of one.
    """
    text = re.sub(r"^[№#]+", "", "".join(str((act or {}).get("number") or "").split()).lower())
    return re.sub(r"\d+", lambda m: m.group().lstrip("0") or "0", text) or None


_SECTION = re.compile(r"раздел\w*\s*№?\s*(\d+(?:\.\d+)*)", re.I)


def section(text) -> str:
    """The key of a section: its number («Раздел № 5. …» → "5"), its text when it has none, "" when unread.

    The same section is printed with different endings in different acts; its number is what they share.
    """
    match = _SECTION.search(str(text or ""))
    return match.group(1) if match else _name(text)


def _shown(iso):
    return ".".join(reversed(iso.split("-"))) if iso else "—"


def _name(text):
    return " ".join(str(text or "").split()).lower()


def _content(act: dict) -> tuple:
    return (act.get("start"), act.get("finish"), act.get("date"),
            round(act["total"], 2) if act.get("total") is not None else None,
            tuple((p.get("number"), _name(p.get("name")), p.get("unit"), round(p["quantity"], 6),
                   round(p["amount"]["total"], 2)) for p in act.get("positions") or []))


def _label(record: dict) -> str:
    act = record["act"]
    return f"акт КС-2 № {act.get('number') or 'без номера'} от {_shown(act.get('date'))} (файл «{record.get('filename') or ''}»)"


def in_force(records: list[dict], cut: str = '') -> dict:
    """The acts in force and, for every other act of the same number, why it is not.

    Returns {"acts": [record, …], "replaced": {sha256: note}, "copies": {sha256: note},
    "notes": {sha256: note}}: `replaced` names the act that replaced the record, `copies`
    the act in force that the record repeats, `notes` tells the act in force which earlier
    edition it replaced.
    """
    uploaded = lambda r: (r.get("uploaded_at") or "", r.get("sha256") or "")
    groups: dict[str, list[dict]] = {}
    alone = []
    eligible = [r for r in records if r.get('act') and
                (not cut or not _day(r['act'])[0] or _day(r['act'])[0] <= cut)]
    for record in sorted(eligible, key=uploaded):
        n = edition(record["act"])
        if n is None:
            alone.append(record)
        else:
            groups.setdefault(n, []).append(record)
    out = {"acts": list(alone), "replaced": {}, "copies": {}, "notes": {}}
    for n, group in groups.items():
        dated = all(r["act"].get("date") for r in group)
        if dated:
            group.sort(key=lambda r: (r["act"]["date"], *uploaded(r)))
        current = group[-1]
        out["acts"].append(current)
        earlier = []
        for record in group[:-1]:
            if _content(record["act"]) == _content(current["act"]):
                out["copies"][record.get("sha256")] = (
                    f"Тот же акт КС-2 № {n} загружен ещё и файлом «{current.get('filename') or ''}»: "
                    "его объёмы учтены один раз.")
                continue
            earlier.append(record)
            later = "более поздняя редакция" if dated else "загруженная позже редакция"
            out["replaced"][record.get("sha256")] = (
                f"Заменён: в карточке есть {later} акта КС-2 № {n} — {_label(current)}. "
                + ("" if dated else "Дата составления прочитана не у всех редакций, поэтому действующей "
                   "считается загруженная последней; если это не так, загрузите нужную редакцию ещё раз. ")
                + "В накоплении объёмов действует она, этот файл сохранён в карточке.")
        if earlier:
            out["notes"][current.get("sha256")] = (
                f"Действует вместо прежней редакции акта № {n}: " + "; ".join(_label(r) for r in earlier) + "."
                + ("" if dated else " Дата составления прочитана не у всех редакций: действующей считается "
                   "загруженная последней."))
    out["acts"].sort(key=lambda r: (r["act"].get("finish") or r["act"].get("date") or "", r.get("sha256") or ""))
    return out


def _day(act: dict):
    """(date the act's volumes count from, preliminary) or (None, None) when it has no date at all."""
    if act.get("finish"):
        return act["finish"], False
    if act.get("date"):
        return act["date"], True
    return None, None


def accumulated(records: list[dict], cut: str) -> dict:
    """Volumes of the acts in force by position of the act up to `cut`, from the start of the construction.

    An act counts on the end of its reporting period (or the date of the act, preliminary);
    an act that ends after `cut` is not counted on `cut`. A position is one number, name,
    unit and kind of volume (work or materials) in one section of the act: different units
    and different sections are never added together. A position without its number in the
    estimate is not added to the positions of other acts.
    """
    # Choose revisions inside the reporting cut: a later-period edition of
    # the same act number must not erase the act that was valid earlier.
    day_of = lambda record: _day(record.get('act') or {})[0]
    chosen = in_force(records, cut)
    future = in_force([r for r in records if cut and day_of(r) and day_of(r) > cut])
    positions: dict[tuple, dict] = {}
    acts, excluded, evidence, later = [], [], [], len(future['acts'])
    for record in chosen["acts"]:
        act = record["act"]
        day, preliminary = _day(act)
        row = {"number": act.get("number"), "date": act.get("date"), "start": act.get("start"),
               "finish": act.get("finish"), "day": day, "preliminary": bool(preliminary),
               "sha256": record.get("sha256"), "title": record.get("title") or "",
               "filename": record.get("filename") or "", "positions": len(act.get("positions") or [])}
        if day is None:
            excluded.append({**row, "reason": "у акта не прочитаны ни отчётный период, ни дата составления: "
                                              "его объёмы в накопление не вошли"})
            continue
        if not cut or day <= cut:
            evidence.append({**row, 'total': act.get('total'),
                             'unread_positions': act.get('unread_positions'),
                             'warnings': list(record.get('warnings') or [])})
        if not act.get("positions"):
            excluded.append({**row, "reason": "в акте не прочитаны позиции с объёмами: его объёмы в накопление "
                                              "не вошли"})
            continue
        acts.append(row)
        for p in act["positions"]:
            # A numbered position is the estimate's position: a name printed otherwise in one act is named below.
            own = () if p.get("number") else (record.get("sha256"), p.get("row"))
            key = (p.get("number") or "", "" if p.get("number") else _name(p.get("name")), p.get("unit") or "",
                   p.get("quantity_basis") or "work", section(p.get("section")), *own)
            combined = (p.get('source') or {}).get('current_act_group')
            if combined:
                # The section number alone can recur in another building.
                key = (*key[:4], ('combined', _name(p.get('section')), _name(p.get('name'))), *own)
            found = positions.setdefault(key, {
                "number": key[0], "name": p.get("name") or "", "unit": key[2], "basis": key[3],
                "section": p.get("section"), "group": p.get("group"), "parts": []})
            found["parts"].append({"act": act.get("number"), "name": p.get("name") or "", "day": day,
                                   **({'act_section': p.get('section')} if combined else {}),
                                   "start": act.get("start"),
                                   "preliminary": bool(preliminary),
                                   "quantity": p["quantity"], "amount": p["amount"]["total"],
                                   "basis": p.get("quantity_basis") or "work",
                                   "quantity_material": p.get("quantity_material"),
                                   "unit_price": dict(p.get("unit_price") or {}),
                                   "amount_components": dict(p.get("amount") or {}),
                                   "source": {**dict(p.get('source') or {}),
                                              **({'period_source': {key: act['source'][key] for key in ('start', 'finish')
                                                  if key in act['source']}} if act.get('source') else {}),
                                              "sha256": record.get("sha256"), "page": p.get("page"),
                                              "row": (p.get('source') or {}).get('row', p.get("row"))}})
    warnings = []
    for key in [k for k in positions if k[0] and not k[4]]:
        # A position read without its section joins the one section of the card with the same position.
        homes = [k for k in positions if k[:4] == key[:4] and k[4] and not isinstance(k[4], tuple)]
        if len(homes) == 1:
            positions[homes[0]]["parts"] += positions.pop(key)["parts"]
        elif homes:
            item = positions[key]
            warnings.append(f"Позиция {item['number']} «{item['name'][:80]}» в "
                            + ", ".join(f"акте № {x['act'] or 'без номера'}" for x in item["parts"])
                            + " прочитана без раздела, а в карточке она есть в разделах "
                            + ", ".join(sorted(positions[k]["section"] or k[4] for k in homes))
                            + ": к какому разделу отнести её объём, не ясно, он показан отдельно.")
    out = []
    for item in positions.values():
        parts = item["parts"]
        names = {}
        for x in parts:
            names.setdefault(_name(x["name"]), []).append(x["act"] or "без номера")
        if len(names) > 1:
            warnings.append(f"У позиции {item['number']} в актах разное название: "
                            + "; ".join(f"«{next(x['name'] for x in parts if _name(x['name']) == n)[:80]}» — "
                                        + ", ".join(f"№ {a}" for a in acts_of) for n, acts_of in names.items())
                            + ". Объёмы сложены по номеру позиции по смете; проверьте, одна ли это работа.")
        out.append({**item, "quantity": fsum(x["quantity"] for x in parts),
                    "amount": fsum(x["amount"] for x in parts),
                    "preliminary": any(x["preliminary"] for x in parts)})
    preliminary = any(a["preliminary"] for a in acts)
    known_total = fsum(a['total'] for a in evidence if a['total'] is not None)
    return {"cut": cut, "acts": acts, "positions": out, "excluded": excluded, "later": later,
            'evidence': {'acts': evidence, 'count': len(evidence),
                         'total': known_total if evidence and all(a['total'] is not None for a in evidence) else None,
                         'known_total': known_total,
                         'unread_count': sum(not a['positions'] for a in evidence)},
            "replaced": chosen["replaced"], "copies": chosen["copies"], "notes": chosen["notes"], "warnings": warnings,
            "preliminary": preliminary,
            "note": PRELIMINARY if preliminary else ""}
