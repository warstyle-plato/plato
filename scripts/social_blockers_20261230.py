"""Снимок препятствий без записи в реестр и без выдачи юридического допуска."""
import csv
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1] / "docs/normative"


def obstacle(key, group):
    if key == "mo.police_people_per_job":
        return "713/30 п. 5.24, 124/7 с. 5 сн. 2", "Рекомендация. Город 2800–3000 постоянных жителей, село 2800 на участкового. Подтвердить тип территории, население и основания зачёта в рабочие места. Универсальный делитель не установлен."
    if key.startswith("msk.k2"):
        return "945-ПП прил. 3, ред. 3074-ПП", "Сверить строку района после 01.09.2025 и последующие акты. Для разделённых районов требуется сторона ТТК."
    if key.startswith("msk.k1"):
        return "945-ПП прил. 6 прим. 1", "Сверить редакцию и пешеходный путь до допустимой станции, границы 1200 и 2200 м. Радиус по прямой недостаточен."
    if key.startswith("945pp"):
        return ("945-ПП прил. 1, " + ("первоначальная редакция" if "2015" in key else "ред. 2579-ПП") + ", код " + key.split(".", 1)[1],
                "Сверить вид объекта, единицу площади и сноски. " + ("Нужна цепочка промежуточных редакций до 06.11.2025." if "2015" in key else "Проверить применимость на дату проекта с 06.11.2025 и последующие изменения."))
    if key.startswith(("MOSCOW_TRADE", "MOSCOW_SPECIALTY")):
        return "945-ПП прил. 1, 2579-ПП, " + ("примечание о спецмагазинах" if "SPECIALTY" in key else "сноска 4"), "Нужны тип торговли, ННП, режим застройки и основание совместного применения снижений."
    if key in ("MOSCOW_K_UPPER_EDGE", "MOSCOW_FALLBACK_X2"):
        return "Собственная логика, универсальная норма не установлена", "Не подтверждать как норму. Нужны назначение и коэффициенты участка. Отдельно проверить маркировку допущения на всех выходах."
    if key == "MOSCOW_BUILT_IN_X2":
        return "945-ПП прил. 6", "Подтвердить встроенно-пристроенное помещение жилого здания, ННП и редакцию."
    if group == "msk.education":
        check = ("площадь и ступень мощности организации" if ".step" in key else "принадлежность района к зоне на дату проекта" if ".zone." in key else "места на 1000 и зону участка")
        return "2151-ПП табл. 1.4.1–2, 921-ПП и 1762-ПП", "Проверить " + check + ", редакцию с 23.07.2025 и документы по п. 3 № 921-ПП."
    if group == "msk.parking":
        if key == "msk.guest_share":
            return "945-ПП п. 6.2.3.2, 3074-ПП", "Сверить базу гостевых мест и округление отдельно от постоянных."
        return "945-ПП прил. 5, 2118-ПП пп. 1 и 2.2", "Проверить вариант расчёта, состав квартир, документы РНС, АГР, экспертизы и ввод до 2028 для перехода 05.08.2026."
    if group == "msk.population":
        return "2152-ПП табл. 1.4.1, 2579-ПП", "Проверить исключения, расчётную площадь и переход 06.11.2025. Таблица 1.4.2 по 2260-ПП отдельно."
    if group == "mo.education":
        return "713/30 п. 5.18, 1420-ПП с 26.10.2026", "Подтвердить применимость по дате и ранее подготовленным материалам, население и отсутствие последующих изменений. СП не определяет областное число мест."
    if group == "mo.population":
        return "713/30 п. 5.3", "Подтвердить редакцию, режим территории и сумму площадей квартир. Не делить ГНС."
    if group in ("mo.parking", "mo.parking.temporary"):
        return "713/30 п. 5.12, 774-ПП, 1080-ПП", "Проверить действующую редакцию, тип жилья, расчётное население и " + ("временные места отдельно." if group.endswith("temporary") else "режим 90/100 процентов и основания несовместимых снижений.")
    raise ValueError(key)


def rows(d, review):
    cohort = set(review["positions"]) | set(review["pending"])
    assert len(cohort) == 64 and cohort <= d["inputs"].keys()
    for k, (value, unit, path, group, kind, edition) in d["inputs"].items():
        if kind in ("historical", "model"):
            continue
        act, url, clause, since, checked = d["sources"].get(group, [""] * 5)
        if k in review["positions"]:
            pos = review["positions"][k]
            g = review["groups"][group]
            norm = act + " " + clause
            check = pos["note"] + " " + g["applies"]
            if kind == "reprint":
                check += " Нужен подписанный текст " + ("124/7 от 21.02.2017" if group == "mo.police" else "996/41 от 22.12.2020 и сверка с 1480/45") + "."
            if k == "mo.clinic_site_ha":
                check += " При 400 посещениях проверить 0,4 против 0,3 га, профиль и режим здания."
            check += " Проверить последующие редакции и соответствие реализации."
        elif k in review["pending"]:
            norm = {"mo.kindergarten_site_sqm_per_place": "1420-ПП и СП 42.13330.2026 Л.1 стр. 1, сн. 3, 5",
                    "mo.school_site_sqm_per_place": "713/30 прил. 12, 1504/47 исторически",
                    "mo.green_quarter_sqm_per_person": "713/30 или 435/18, строка не определена",
                    "mo.green_public_sqm_per_person": "713/30 табл. 7–32, строка не определена"}.get(k, "Норма пересчёта не установлена, нужно задание или методика")
            check = review["pending"][k]
        else:
            norm, check = obstacle(k, group)
        proofs = review["groups"].get(group, {}).get("proof", [])
        if group == "msk.attached":
            proofs = ["945-ПП", "2579-ПП" if k.startswith(("945pp_2579", "MOSCOW_TRADE")) else "3074-ПП"]
            if k.startswith("945pp_2015"):
                proofs = ["945-ПП"]
        elif group in ("mo.parking", "mo.parking.temporary"):
            proofs = ["774-ПП", "1080-ПП"]
        elif group == "msk.education":
            proofs = ["921-ПП", "1762-ПП"]
        elif group == "msk.population":
            proofs = ["2579-ПП", "2260-ПП"]
        elif group == "msk.parking":
            proofs = ["3074-ПП", "2118-ПП"]
        elif group == "mo.education":
            proofs = ["1420-ПП"]
        elif k == "mo.kindergarten_site_sqm_per_place":
            proofs = ["1420-ПП", "СП42-Л.1", "1238-ПП"]
        elif k == "mo.school_site_sqm_per_place":
            proofs = ["1504/47"]
        if group == "mo.population":
            proofs = ["622/28"]
            check += " С. 2, п. 1 изменений к п. 10 общих положений. Исключить неотапливаемые помещения."
        if group == "mo.jobs":
            proofs = ["623/27", *proofs]
        links = []
        for name in proofs:
            e = review["evidence"][name]
            links.append(name + " " + (e.get("pdf_url") or e["url"]))
        owner = "Проектировщик" if kind in ("source-gap", "conflict") else "Правовая сверка"
        if "Собственная логика" in norm:
            owner = "Владелец модели"
        yield [k, "64" if k in cohort else "добавлено" if k == "mo.police_people_per_job" else "277", kind, value, unit, norm, check, edition or "", since, checked, url, d["paths"].get(path, path), owner, " | ".join(links)]


if __name__ == "__main__":
    data, review = [json.loads((ROOT / ("social-" + name + ".json")).read_text()) for name in ("inputs", "review")]
    result = list(rows(data, review))
    assert len(result) == 342 and len({row[0] for row in result}) == 342
    assert not data.get("acceptance"), "Пересмотреть матрицу после появления доказательств допуска"
    with (ROOT / "social-blockers-20261230.csv").open("w", encoding="utf-8", newline="") as out:
        writer = csv.writer(out, lineterminator="\n")
        writer.writerow(["ID", "Выборка", "Статус источника", "В движке", "Единица", "Акт или пробел", "Осталось проверить", "Редакция входа", "Дата группы", "Сверка группы", "Карточка группы", "Применение", "Первый шаг", "Материалы для сверки"])
        writer.writerows(result)
