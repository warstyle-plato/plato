"""Frozen 7e02 full project wrapper for generated differential checks only.
Source blob aed98e8721ef8e2a92c4d50c1091f706b72293ce; no user input files.
"""
from __future__ import annotations
from developaid_credit_repayment import inputs_for, analyse, _sum

def for_project(project: str, sales_project: str = "", sales_dir: Path | None = None,
                stress: dict[str, Any] | None = None, end: Any = None,
                commissioning: dict[str, str] | None = None,
                shift: dict[str, Any] | None = None,
                escrow_plan: dict[str, Any] | None = None) -> dict[str, Any]:
    """Прогноз проекта по уже загруженным данным; чего нет — названо с местом.

    ``commissioning`` — утверждённый срок ввода сводки (к нему раскрытие),
    ``shift`` — прогноз Монитора, если он позже: только строкой допущений,
    ``escrow_plan`` — эскроу по плану финмодели вместо темпа (`sources.collect`).
    """
    inputs = inputs_for(project, sales_project, sales_dir, end, commissioning, shift,
                        escrow_plan)
    # Договоры из отчёта о продажах есть у многих проектов; кредитным проект
    # делает только загрузка данных по кредитам.
    if not inputs.get("preset"):
        return {"state": "missing",
                "reason": f"Условия кредитов проекта «{project}» в системе не заведены: "
                          "разобранных кредитных договоров для него нет, поэтому платежи "
                          "банку не посчитать."}
    result = analyse(inputs, stress)
    result["base"]["gaps"] = [f"Не нашлось: {m}." for m in inputs["missing"]] + \
        result["base"]["gaps"]
    # Статус собран до «Не нашлось»: пустое «Чего нет: » — причина из полного списка.
    if (result.get("status") or {}).get("color") == "unknown":
        result["status"]["reasons"] = ["Чего нет: " + ("; ".join(result["base"]["gaps"][:3])
                                                       or "причина в расчёте не названа")]
    for run in (result["base"], result["stress"]):
        run["assumptions"] = list(inputs["notes"])
    result["preset_id"] = inputs.get("preset") or "kutuzov_city"
    # Отложенное до даты РСС (проценты и плата за отсрочку с первой выдачи):
    # сводке — чтобы отделить его от процентов, начисленных в прогнозе.
    result["opening_deferred"] = {
        key.split(".", 1)[1]: _sum(item["data"].get("deferred"),
                                   item["data"].get("interest_on_deferred"))
        for key, item in (inputs.get("datasets") or {}).items() if key.startswith("deferred.")}
    result["state"] = "ok"
    return result
