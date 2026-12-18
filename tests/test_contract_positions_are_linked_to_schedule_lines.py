"""Позиции Расчёта предлагаются строкам ГПР по корпусу, части здания, виду работ и этажу.

Неуверенное соответствие уходит на проверку с причиной, а не угадывается. Расчёт
и график выдуманы: репозиторий публичный, документы владельца в него не попадают.
"""
from __future__ import annotations

import developaid_contract_files as files
import developaid_contract_schedule_links as links


def _line(code, name, start="", finish=""):
    return {"code": code, "name": name, "start": start or None, "finish": finish or None,
            "parent": code.rsplit(".", 1)[0] if "." in code else None}


SCHEDULE = {"lines": [
    _line("1", "Мобилизация", "2026-01-01", "2026-01-05"),
    _line("1.1", "Мобилизация", "2026-01-01", "2026-01-05"),
    _line("2", "Строительство подземной части", "2026-01-06", "2026-02-28"),
    _line("2.1", "Корпус 1", "2026-01-06", "2026-02-28"),
    _line("2.1.1", "Устройство фундаментной плиты", "2026-01-06", "2026-01-20"),
    _line("2.1.2", "Устройство стен подземной части", "2026-01-21", "2026-02-10"),
    _line("2.1.3", "Устройство лестниц", "2026-02-11", "2026-02-28"),
    _line("2.2", "Автостоянка", "2026-01-06", "2026-02-28"),
    _line("2.2.1", "Устройство плиты покрытия", "2026-02-01", "2026-02-28"),
    _line("3", "Строительство надземной части", "2026-03-01", "2026-04-30"),
    _line("3.1", "Монолитные работы К1", "2026-03-01", "2026-04-30"),
    _line("3.1.1", "Возведение вертикальных конструкций 1-ого этажа", "2026-03-01", "2026-03-10"),
    _line("3.1.2", "устройство плиты перекрытия 1-го этажа", "2026-03-11", "2026-03-15"),
    _line("3.1.3", "Возведение вертикальных конструкций 2-ого этажа", "2026-03-16", "2026-03-20"),
    _line("3.1.4", "Устройство лестниц", "2026-03-01", "2026-04-30"),
    # Корпус 2 пронумерован разделом 4, которого в графике нет: часть здания не названа.
    _line("4.1", "Монолитные работы К2", "2026-03-01", "2026-04-30"),
    _line("4.1.1", "Возведение вертикальных конструкций 1-ого этажа", "2026-03-01", "2026-03-10"),
]}
UNDER, OVER = "Корпус 1. Подземная часть", "Корпус 1. Надземная часть (выше отм. 0.000)"


def _position(number, name, section="", group="", total=1000.0):
    return {"number": number, "name": name, "unit": "м3", "section": section,
            "group": {"name": group} if group else None, "amount": {"total": total}}


ESTIMATE = {"positions": [
    _position("1.1", "Мобилизация", "Организация строительной площадки"),
    _position("2.1", "Устройство фундаментной плиты", UNDER),
    _position("3.1", "Устройство стен", OVER, total=1500.0),
    _position("3.2", "Устройство стен 2-го этажа", OVER),
    _position("4.1", "Устройство стен", "Корпус 2. Надземная часть"),
    _position("5.1", "Гидроизоляция фундаментов корпусов 1, 2", "Подземная часть"),
    _position("6.1", "Устройство пандуса", "Автостоянка"),
    _position("7.1", "Прочие работы", UNDER),
    _position("8.1", "Устройство лестниц", "Корпус 1"),
]}


def _by_number(result):
    return {p["number"]: p for p in result["positions"]}


def test_clear_positions_are_proposed_and_a_coarse_one_is_split_by_duration():
    found = _by_number(links.propose(ESTIMATE, SCHEDULE))
    assert [line["code"] for line in found["1.1"]["lines"]] == ["1.1"]
    assert [line["code"] for line in found["2.1"]["lines"]] == ["2.1.1"]
    walls = found["3.1"]
    assert walls["status"] == "proposed" and [line["code"] for line in walls["lines"]] == ["3.1.1", "3.1.3"]
    assert [round(line["share"], 4) for line in walls["lines"]] == [round(10 / 15, 4), round(5 / 15, 4)]
    assert walls["assumption"] == links.SHARE_ASSUMPTION
    floor = found["3.2"]
    assert [line["code"] for line in floor["lines"]] == ["3.1.3"] and floor["assumption"] == ""


def test_an_unsure_position_goes_to_review_with_its_reason():
    found = _by_number(links.propose(ESTIMATE, SCHEDULE))
    assert all(found[n]["status"] == "review" and found[n]["lines"] == [] for n in ("4.1", "5.1", "6.1", "7.1", "8.1"))
    assert found["4.1"]["reason"] == (
        "Строка графика 4.1.1 подходит по объекту «корпус 2» и виду работ, но в графике не сказано, подземная "
        "это часть или надземная: строки пронумерованы под разделом 4, а самого раздела в графике нет.")
    assert "нескольким объектам (корпус 1, корпус 2)" in found["5.1"]["reason"]
    assert found["6.1"]["reason"] == "В графике нет строки «пандус» для объекта «автостоянка» в подземной части."
    assert found["7.1"]["reason"] == "Вид работ по названию позиции не определён."
    assert found["8.1"]["reason"].endswith("для объекта «корпус 1» есть в графике в обеих частях.")


def test_an_agreement_position_without_a_line_is_extra_scope_without_a_term():
    result = links.propose(ESTIMATE, SCHEDULE, agreement=True)
    ramp = _by_number(result)["6.1"]
    assert ramp["status"] == "extra" and ramp["reason"].startswith("Дополнительный объём без срока")
    assert result["counts"] == {"confirmed": 0, "proposed": 4, "review": 4, "extra": 1}


def test_schedule_lines_without_positions_are_listed():
    result = links.propose(ESTIMATE, SCHEDULE)
    assert [line["code"] for line in result["lines_without_positions"]] == [
        "2.1.2", "2.1.3", "2.2.1", "3.1.2", "3.1.4", "4.1.1"]
    nothing = links.propose(ESTIMATE, None)
    assert {p["status"] for p in nothing["positions"]} == {"review"}
    assert nothing["positions"][0]["reason"].startswith("График производства работ этой или прежней редакции")


def test_each_estimate_is_compared_with_the_schedule_in_force_at_its_edition():
    first, second = ({"positions": [_position("3.1", "Устройство стен", OVER)]} for _ in range(2))
    records = [{"title": "Договор № 1 от 01.09.2025", "estimates": [first]},
               {"title": "Дополнительное соглашение № 1 от 01.02.2026", "agreement": {"number": "1"},
                "schedule": SCHEDULE, "estimates": [second]},
               {"title": "Дополнительное соглашение № 2 от 01.03.2026", "agreement": {"number": "2"},
                "estimates": [first]}]
    in_force = [(r["title"][-10:], s and s["title"][-10:]) for r, _, _, s in files._in_force(records)]
    assert in_force == [("01.09.2025", None), ("01.02.2026", "01.02.2026"), ("01.03.2026", "01.02.2026")]


# --- связь по номеру и названию ---------------------------------------------------

def _facade(code, name, section, start="2026-08-01", finish="2027-02-28", parent=None):
    return {**_line(code, name, start, finish), "section": section,
            **({"parent": parent} if parent else {})}


FACADES = {"lines": [
    _facade("4", "Монтаж светопрозрачных конструкций", "Корпус 1", "", ""),
    _facade("4.1", "(В-3) Витраж из алюминиевого профиля", "Корпус 1"),
    # Своя полоса у 4.1 — работа, а не заголовок: 4.1.1 пронумерована под ней, но относится к 4.
    _facade("4.1.1", "Оконный блок витражной системы В-3", "Корпус 1", parent="4"),
    # Шум соседней графы в начале названия строки.
    _facade("4.2", "Х 12 (В-8) Витраж из алюминиевого профиля", "Корпус 1"),
    _facade("6.1", "(В-3) Витраж из алюминиевого профиля", "Корпус 2"),
    _facade("7.1", "(ОГ-4) Ограждение кровли", "Корпус 2"),
    _facade("7.1", "(В-1) Витраж из алюминиевого профиля", "Корпус 2"),
    _facade("8.1", "(Ф1) Облицовка панелями", "Корпус 2", "", ""),
    _facade("5.1", "Устройство стен", "Корпус 1. Надземная часть"),
]}


def _facade_position(number, name, section, group=None):
    return {**_position(number, name, section), "group": group}


GLAZING = {"number": "4.1", "name": "(В-3) Витраж из алюминиевого профиля или аналог"}
FACADE_ESTIMATE = {"positions": [
    _facade_position("4.1", GLAZING["name"], "Корпус 1 этаж 1-9"),
    _facade_position("4.1.1", "Оконный блок витражной системы В-3, поворотно-откидной", "Корпус 1 этаж 1-9"),
    # Этапы под заголовком расчёта 4.1: строки графика с их номерами нет, есть строка заголовка.
    _facade_position("4.1.2", "В-3. Герметизация швов и изоляция", "Корпус 1 этаж 1-9", GLAZING),
    _facade_position("4.2", "(В-8) Витраж из алюминиевого профиля", "Корпус 1 этаж 1-9"),
    # Тот же номер и название, но в графике это другой корпус: не вид работ, а проверка.
    _facade_position("6.1.2", "В-3. Герметизация швов и изоляция", "Корпус 1 этаж 1-9",
                     {"number": "6.1", "name": GLAZING["name"]}),
    _facade_position("7.1", "(В-1) Витраж из алюминиевого профиля", "Корпус 2 этаж 1-7"),
    _facade_position("8.1", "(Ф1) Облицовка панелями", "Корпус 2 этаж 1-7"),
    _facade_position("9.1", "(В-9) Витражная система", "Корпус 2 этаж 1-7"),
    _facade_position("5.1", "Устройство стен", "Корпус 1. Подземная часть"),
]}


def test_a_position_numbered_and_named_like_a_line_gets_that_line():
    found = _by_number(links.propose(FACADE_ESTIMATE, FACADES))
    assert {n: [line["code"] for line in found[n]["lines"]] for n in ("4.1", "4.1.1", "4.1.2", "4.2")} == {
        "4.1": ["4.1"], "4.1.1": ["4.1.1"], "4.1.2": ["4.1"], "4.2": ["4.2"]}
    assert all(found[n]["status"] == "proposed" and found[n]["assumption"] == "" for n in ("4.1", "4.1.1", "4.1.2"))


def test_a_repeated_number_another_building_or_part_or_no_dates_go_to_review_not_to_the_kind_of_work():
    found = _by_number(links.propose(FACADE_ESTIMATE, FACADES))
    assert found["6.1.2"]["status"] == "review" and found["6.1.2"]["lines"] == []
    assert found["6.1.2"]["reason"] == (
        "Строка графика 6.1 совпадает с позицией по номеру и названию, но в графике она относится к объекту "
        "«корпус 2», а в расчёте позиция стоит в разделе объекта «корпус 1».")
    # This old parse has colliding identities, unlike a current reader's unique «…, повтор» codes.
    # A manual choice cannot distinguish these rows until the original PDF is read again.
    assert "повторяются коды строк: 7.1" in found["7.1"]["reason"]
    assert "повторный разбор исходного PDF" in found["7.1"]["reason"]
    assert found["7.1"]["lines"] == [] and found["7.1"]["suggested"] == []
    assert found["8.1"]["reason"] == "У строки графика 8.1 нет дат начала и окончания."
    assert found["5.1"]["status"] == "review" and found["5.1"]["reason"] == (
        "Строка графика 5.1 совпадает с позицией по номеру и названию, но в графике она относится к надземной "
        "части, а в расчёте позиция стоит в подземной части.")
    # Ни номера, ни названия в графике нет, а вида работ среди монолитных нет: на проверку.
    assert found["9.1"]["reason"] == "Вид работ по названию позиции не определён."


def test_a_name_only_starting_alike_is_not_the_same_line():
    assert links._same_name("(В-3) Витраж из алюминиевого профиля",
                            "(В-3) Витраж из алюминиевого профиля")
    assert not links._same_name("(В-3) Витражная система", "(В-8) Витражная система")
    assert not links._same_name("", "Витражная система")


def test_stage_requires_dates_and_unique_heading_and_never_uses_procurement():
    title = 'Раздел 8. Станция охлаждения'
    estimate = {'positions': [_position('20', 'Насос', title)]}
    line = _line('9', title)
    item, = links.propose(estimate, {'lines': [line]})['positions']
    assert item['status'] == 'review' and not item['lines']
    assert item['source_candidates'][0]['code'] == '9'
    dated = _line('9', title, '2026-03-01', '2026-03-20')
    for lines in [[dated, dict(dated, code='10')], [dict(dated, relative_anchor_kind='paid_advance')],
                  [dated, _line('9.1', 'Другая работа')]]:
        item, = links.propose(estimate, {'lines': lines})['positions']
        assert not item['lines'] and not item.get('section_match')
    assert not links.propose(estimate, {'lines': [dated]}, agreement=True)['positions'][0]['lines']


def test_stage_keeps_separate_insulation_work():
    title = 'Раздел 2. Станция охлаждения'
    lines = [_line('3', title, '2026-03-01', '2026-03-20'),
             dict(_line('3.1', 'Теплоизоляционные работы.', '2026-03-15', '2026-03-19'), parent=None)]
    positions = [_position('20', name, title) for name in ('Насос', 'Теплоизоляция', 'Гидроизоляция')]
    items = links.propose({'positions': positions}, {'lines': lines})['positions']
    assert [i['lines'][0]['code'] for i in items[:2]] == ['3', '3.1']
    assert items[2]['status'] == 'review' and not items[2]['lines']


def test_relative_section_describes_printed_days_without_assigning_a_date():
    title = 'Раздел 8. Станция охлаждения'
    estimate = {'positions': [_position('20', 'Насос', title)]}
    bar = {'start_day': 8, 'finish_day': 21}
    line = dict(_line('9', title), relative_anchor_kind='signed_site_handover', relative_segments=[bar])
    schedule = dict(calendar_basis='relative', relative_unit='day', relative_origin_required=True, lines=[line])
    item, = links.propose(estimate, schedule)['positions']
    assert item['status'] == 'review' and not item['lines']
    assert 'Дни 8–21' in item['reason'] and 'Начало общей шкалы не подтверждено' in item['reason']
    for segments in ([], [bar, bar], [dict(bar, finish_day=2)]):
        line['relative_segments'] = segments
        assert 'Дни ' not in links.propose(estimate, schedule)['positions'][0]['reason']


def test_kit_with_extra_component_requires_scope_review():
    name = "Насосная станция в составе: насос и бак - 1 шт."
    line = _line("8", name, "2026-03-10", "2026-03-14")

    def match(description):
        estimate = {"positions": [_position("8", description)]}
        return links.propose(estimate, {"lines": [line]})["positions"][0]

    base = match(name)
    assert "scope_diagnostic" not in base
    assert "scope_diagnostic" not in match(name + " - 1 комплект")
    extra = match(name + " - шкаф управления - 1 шт.")
    assert extra["status"] == "review" and not extra["lines"]
    assert "шкаф управления" in extra["reason"]
    assert extra["kit_review"] is True
    assert "10.03.2026–14.03.2026" in extra["reason"]
    assert not extra["suggested"]
    other = _position("8", name + " - шкаф управления", "Корпус 2")
    mismatch, = links.propose({"positions": [other]}, {"lines": [dict(line, section="Корпус 1")]})["positions"]
    assert mismatch["status"] == "review" and "10.03.2026" not in mismatch["reason"]
    line["segments"] = [dict(start="2026-03-10", finish="2026-03-11"),
                        dict(start="2026-03-13", finish="2026-03-14")]
    assert "10.03.2026–14.03.2026" not in match(name + " - шкаф управления")["reason"]
    line.update(segments=[], finish=None)
    assert "10.03.2026" not in match(name + " - шкаф управления")["reason"]


def test_identical_room_heading_with_different_number_requires_review():
    title = 'Устройство стен (помещение № 21, 22)'
    work = _facade_position('7.4.1', 'Покраска', '', dict(number='7.4', name=title))
    extra = _facade_position('7.2.1', 'Такелаж', '', dict(number='7.2', name='Сопутствующие работы'))
    line = _line('7.2', title, '2026-01-01', '2026-01-15')

    def review(*lines):
        return links.propose({'positions': [work, extra]}, {'lines': list(lines)}, agreement=True)['positions']

    wall, rigging = review(line)
    assert wall['status'] == 'review' and wall['suggested'] == ['7.2'] and not wall['lines']
    assert not rigging['suggested'] and not rigging['lines'] and title in rigging['reason']
    for lines in ([dict(line, name=title.replace('22', '23'))], [line, dict(line, code='7.3')],
                  [dict(line, finish=None)], [line, line]):
        assert not review(*lines)[0]['suggested']


def test_missing_heading_only_suggests_unique_floor_and_keeps_ranges_for_review():
    def check(floor, *extra, side="Надземная", agreement=False):
        pos = _position("91", f"Устройство стен {floor} этажа", f"Корпус 2. {side} часть")
        schedule = {"lines": SCHEDULE["lines"] + list(extra)}
        item = links.propose({"positions": [pos]}, schedule, agreement=agreement)["positions"][0]
        assert item["status"] == "review" and not item["lines"]
        return item

    second = _line("4.1.2", "Устройство стен 2-го этажа", "2026-03-11", "2026-03-20")
    assert check("1-го", second)["suggested"] == ["4.1.1"]
    assert check("1-го", second, agreement=True)["suggested"] == ["4.1.1"]
    assert not check("1-го", dict(second, name="Устройство стен 1-го этажа"))["suggested"]
    assert not check("1-го", side="Подземная")["suggested"]
    assert not check("1-2").get("source_candidates")
    assert not check("1-2", dict(second, finish=None)).get("source_candidates")
    group = check("1-2", second)
    assert not group["suggested"]
    assert [line["code"] for line in group["source_candidates"]] == ["4.1.1", "4.1.2"]
    assert "распределение" in group["reason"]


def test_glazing_joint_insulation_does_not_inherit_facade_waterproofing_dates():
    position = _facade_position("9.2.3", "Изоляция примыканий витража", "Корпус 1",
                                {"number": "9.2", "name": "Витражная система"})
    schedule = {"lines": [_facade("5.3", "Штукатурка фасада с гидроизоляцией", "Корпус 1")]}
    result, = links.propose({"positions": [position]}, schedule)["positions"]
    assert result["lines"] == [] and result["status"] == "review"
    assert "витраж" in result["reason"]
    schedule["lines"].append(_facade("9.2", "Витражная система", "Корпус 1"))
    result, = links.propose({"positions": [position]}, schedule)["positions"]
    assert [line["code"] for line in result["lines"]] == ["9.2"]


def test_renumbered_glazing_group_only_suggests_same_specification_and_section():
    section = "Корпус 8 этаж 2-6"
    title = "(В-9) Витражная система алюминиевая с заполнением 4 -16 мм"
    heading = "Монтаж светопрозрачных конструкций"
    position = dict(number="5.4.2", name="В-9. Остекление рамы", section=section,
                    group=dict(number="5.4", name=title))
    line = dict(_line("7.3", title.replace("-16", "- 16"), "2026-03-01", "2026-03-15"), section=section)

    def review(rows, item=position, parent=heading):
        estimate = {"positions": [item], "structure": [dict(number="5", name=parent, before_position=0)]}
        return links.propose(estimate, {"lines": [_line("7", heading), *rows]})["positions"][0]

    result = review([line])
    assert result["status"] == "review" and result["lines"] == []
    assert result["suggested"] == ["7.3"]
    joint = review([line], dict(position, name="В-9. Изоляция витража"))
    assert joint["kind"] is None and joint["suggested"] == ["7.3"]
    for change in (dict(name=title.replace("16", "18")), dict(section="Корпус 8 этаж 2-7"),
                   dict(section="Корпус 9 этаж 2-6"), dict(finish=None), dict(parent="8")):
        assert not review([{**line, **change}])["suggested"]
    assert not review([line, dict(line, code="7.4")])["suggested"]
    assert not review([line], parent="Монтаж перегородок")["suggested"]
    assert not review([line], dict(position, name="В-9 (блок). Остекление"))["suggested"]
    assert not review([line], dict(position, name="В-90. Остекление"))["suggested"]


def test_window_insulation_needs_a_window_schedule():
    positions = [_facade_position("5.1.2", "Изоляция примыканий", "Корпус 1",
                                  {"number": "5.1", "name": name})
                 for name in ("Оконный блок", "(В-2 окно) Оконная система")]
    schedule = {"lines": [_facade("9.1", "Штукатурка фасада с гидроизоляцией", "Корпус 1")]}
    items = links.propose({"positions": positions}, schedule, agreement=True)["positions"]
    assert all(item["status"] == "review" and not item["lines"] and "окна" in item["reason"]
               for item in items)


def test_floor_range_never_expands_to_the_whole_building_or_the_last_floor():
    import developaid_contract_link_choices as decisions

    def proposal(text, *extra):
        estimate = dict(positions=[_position("91", "Устройство стен " + text, OVER)])
        return links.propose(estimate, dict(lines=SCHEDULE["lines"] + list(extra)))

    third = _line("3.1.5", "Возведение вертикальных конструкций 3-го этажа", "2026-03-22", "2026-03-31")
    schedule = dict(lines=SCHEDULE["lines"]+[third])
    for text in ("2-3 этажа", "2 – 3 этажа", "2 и 3 этажа"):
        result = proposal(text, third)
        item, = result['positions']
        assert [row['code'] for row in item['lines']] == ['3.1.3', '3.1.5']
        assert item['status'] == 'proposed' and item['assumption'] == links.SHARE_ASSUMPTION
        assert abs(sum(row['share'] for row in item['lines'])-1) < 1e-9
        prior = decisions.decide(item, schedule, ['3.1.1','3.1.3','3.1.5'], None, '2026-03-01')
        selected = decisions.apply(proposal(text, third), {item['key']:prior}, schedule)['positions'][0]
        assert selected['status'] == 'confirmed' and len(selected['lines']) == 3
        prior['chosen'] = False
        corrected = decisions.apply(result, {item['key']:prior}, schedule)['positions'][0]
        assert corrected['status'] == 'proposed' and 'этажей' in corrected['carry']
        assert [row['code'] for row in corrected['lines']] == ['3.1.3','3.1.5']
    for result in (proposal('2-3 этажа'), proposal('3-2 этажа', third),
                   proposal('2-3 этажа', third, dict(third, code='3.1.6')),
                   proposal('2-3 этажа', dict(third, finish=None))):
        item, = result['positions']
        assert item['status'] == 'review' and not item['lines']
