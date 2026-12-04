"""Explicit corpus scope is distinct from adjacent floor numbers.

All descriptions are invented. Reading object names must not accept changed
scope, missing dates or repeated source numbers on the owner's behalf.
"""
import copy
import unittest

import developaid_contract_schedule_links as links


class BuildingScopeLexerTests(unittest.TestCase):
    def test_explicit_corpus_lists_and_ranges(self):
        cases = (
            ("Корпус 4", {"корпус 4"}),
            ("корпуса №4, №5 и №6", {"корпус 4", "корпус 5", "корпус 6"}),
            ("Корпусов 4,5,6", {"корпус 4", "корпус 5", "корпус 6"}),
            ("Корпусами 4 и 5", {"корпус 4", "корпус 5"}),
            ("Корпуса4-6", {"корпус 4", "корпус 5", "корпус 6"}),
            ("Корпуса 4–6 и 9", {"корпус 4", "корпус 5", "корпус 6", "корпус 9"}),
            ("Корпуса 4—6, 9", {"корпус 4", "корпус 5", "корпус 6", "корпус 9"}),
            ("Корпуса 4−6", {"корпус 4", "корпус 5", "корпус 6"}),
            ("Корпус 4 этаж 1-9", {"корпус 4"}),
            ("Корпус5 этаж1-7", {"корпус 5"}),
            ("Надземная часть К4, подземная автостоянка", {"корпус 4", "автостоянка"}),
        )
        for text, expected in cases:
            with self.subTest(text=text):
                self.assertEqual(links.buildings(text), expected)

    def test_floor_after_comma_is_not_another_corpus(self):
        for floor in ("12 этажа", "12-го этажа", "12-ого этажа", "12й этаж",
                      "12–16 этажей", "12-16этажа", "12, 13 и 16 этажей"):
            with self.subTest(floor=floor):
                self.assertEqual(links.buildings(f"Корпуса 4, {floor} корпуса 5"),
                                 {"корпус 4", "корпус 5"})
                self.assertEqual(links.buildings(f"Корпуса 4 и {floor} корпуса 5"),
                                 {"корпус 4", "корпус 5"})

    def test_corpus_range_and_next_floor_range_have_different_scopes(self):
        self.assertEqual(links.buildings("Корпуса 4-6, 12-16 этажа корпуса 5"),
                         {"корпус 4", "корпус 5", "корпус 6"})
        self.assertEqual(links.buildings("Подземный паркинг, корпуса 4, 12-16 этажа корпуса 5"),
                         {"автостоянка", "корпус 4", "корпус 5"})

    def test_floor_without_explicit_corpus_and_non_corpus_words_have_no_scope(self):
        for text in ("12-16 этажи", "Межкорпусный переход 12", "Корпусная мебель 12"):
            with self.subTest(text=text):
                self.assertEqual(links.buildings(text), set())

    def test_large_or_descending_ranges_remain_explicit_without_expanding(self):
        self.assertEqual(links.buildings("Корпуса 4-1000000000"), {"корпус 4-1000000000"})
        self.assertEqual(links.buildings("Корпуса 8-4"), {"корпус 8-4"})

    def test_equivalent_explicit_scopes_link_without_phantom_floor_corpus(self):
        old = "Кладка стен корпусов 4, 12-16 этажа корпуса 5"
        new = "Кладка стен корпусов 4-5, 12-16 этажа корпуса 5"
        result = proposed(old, new)
        self.assertEqual(result["status"], "proposed")
        self.assertEqual([row["code"] for row in result["lines"]], ["1.1"])
        self.assertEqual(result["buildings"], ["корпус 4", "корпус 5"])

    def test_true_changed_corpus_scope_stays_review(self):
        result = proposed("Кладка стен корпусов 4 и 5", "Кладка стен корпусов 4-6")
        self.assertEqual(result["status"], "review")
        self.assertEqual(result["lines"], [])
        self.assertIn("корпус 4, корпус 5», а в расчёте", result["reason"])
        self.assertEqual(result["buildings"], ["корпус 4", "корпус 5", "корпус 6"])

    def test_same_scope_without_dates_still_requires_review(self):
        result = proposed("Кладка стен корпусов 4 и 5", "Кладка стен корпусов 4-5", dated=False)
        self.assertEqual(result["status"], "review")
        self.assertEqual(result["lines"], [])
        self.assertIn("нет дат начала и окончания", result["reason"])

    def test_same_scope_with_repeated_printed_number_still_requires_owner_choice(self):
        result = proposed("Кладка стен корпусов 4 и 5", "Кладка стен корпусов 4-5", repeated=True)
        self.assertEqual(result["status"], "review")
        self.assertEqual(result["lines"], [])
        self.assertIn("выберите строку вручную", result["reason"])


def proposed(schedule_scope, estimate_scope, *, dated=True, repeated=False):
    start, finish = ("2027-01-03", "2027-01-09") if dated else (None, None)
    schedule = {"lines": [
        {"code": "1", "parent": None, "name": schedule_scope, "start": start, "finish": finish},
        {"code": "1.1", "parent": "1", "name": "Устройство стен", "start": start, "finish": finish},
    ]}
    if repeated:
        schedule["lines"].append({"code": "1.1, повтор", "printed": "1.1", "parent": "1",
                                  "name": "Устройство стен", "start": start, "finish": finish})
    estimate = {"positions": [{"number": "1.1", "name": "Устройство стен", "unit": "м3",
                               "quantity": 10.0, "group": {"name": estimate_scope},
                               "amount": {"total": 2500.0, "work": None, "material": None}}]}
    original = copy.deepcopy((estimate, schedule))
    result = links.propose(estimate, schedule, agreement=True)["positions"][0]
    assert (estimate, schedule) == original
    assert result["work_amount"] is None and result["material_amount"] is None
    return result
