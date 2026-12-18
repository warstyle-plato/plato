"""An exact number and position name do not override changed floor scope.

Invented headings exercise source-shaped ranges without private documents.
Only proposed links are checked; no source is confirmed or adopted.
"""
import unittest

from tests.test_contract_building_scope_lexer import proposed


class NumberedFloorScopeTests(unittest.TestCase):
    def test_equal_ranges_and_lists_are_the_same_explicit_scope(self):
        value = proposed("Кладка 2, 3 и 4 этажей корпуса 5", "Кладка 2-4 этажа корпуса 5")
        self.assertEqual(value["status"], "proposed")
        self.assertEqual([x["code"] for x in value["lines"]], ["1.1"])

    def test_merged_adjacent_intervals_equal_the_same_range(self):
        value = proposed("Кладка 2-4 этажа корпуса 5, 5-7 этажа корпуса 5",
                         "Кладка 2–7 этажа корпуса 5")
        self.assertEqual(value["status"], "proposed")

    def test_expanded_floors_stay_review_despite_exact_number_and_name(self):
        value = proposed("Кладка 8-12 этажа корпуса 5", "Кладка 2-12 этажа корпуса 5")
        self.assertEqual(value["status"], "review")
        self.assertEqual(value["lines"], [])
        self.assertIn("состав этажей различается", value["reason"])
        self.assertIn("корпус 5: 8–12", value["reason"])
        self.assertIn("корпус 5: 2–12", value["reason"])

    def test_scope_keeps_floors_bound_to_their_own_corpus(self):
        value = proposed("Кладка 1-4 этажа корпуса 4, 5-8 этажа корпуса 5",
                         "Кладка 5-8 этажа корпуса 4, 1-4 этажа корпуса 5")
        self.assertEqual(value["status"], "review")
        self.assertIn("состав этажей различается", value["reason"])

    def test_floor_scope_can_name_a_corpus_range(self):
        value = proposed("Кладка 2-4 этажа корпуса 4, 2-4 этажа корпуса 5",
                         "Кладка 2-4 этажа корпусов 4-5")
        self.assertEqual(value["status"], "proposed")

    def test_missing_floor_statement_preserves_prior_unique_number_rule_with_diagnostic(self):
        for old, new in (("Кладка корпуса 5", "Кладка 2-4 этажа корпуса 5"),
                         ("Кладка 2-4 этажа корпуса 5", "Кладка корпуса 5")):
            with self.subTest(old=old, new=new):
                value = proposed(old, new)
                self.assertEqual(value["status"], "proposed")
                self.assertEqual([x["code"] for x in value["lines"]], ["1.1"])
                self.assertIn("соответствие этажей отдельно не подтверждено", value["scope_diagnostic"])
                self.assertEqual(value["assumption"], "")

    def test_noun_before_floor_range_keeps_corpus_and_reads_real_floors(self):
        value = proposed("Корпус 5 этаж 2-4", "Кладка 2-4 этажа корпуса 5")
        self.assertEqual(value["status"], "proposed")
        self.assertNotIn("scope_diagnostic", value)
        changed = proposed("Корпус 5 этаж 8-12", "Корпус 5 этаж 2-12")
        self.assertEqual(changed["status"], "review")
        self.assertIn("корпус 5: 8–12", changed["reason"])
        self.assertIn("корпус 5: 2–12", changed["reason"])

    def test_unread_or_descending_floor_scope_is_not_ignored(self):
        for scope in ("Кладка верхних этажей корпуса 5", "Кладка 8-2 этажа корпуса 5"):
            with self.subTest(scope=scope):
                value = proposed(scope, "Кладка 2-8 этажа корпуса 5")
                self.assertEqual(value["status"], "review")
                self.assertIn("состав этажей не сопоставлен", value["reason"])

    def test_no_explicit_floor_claim_on_either_side_preserves_the_link(self):
        value = proposed("Кладка корпуса 5", "Кладка корпуса 5")
        self.assertEqual(value["status"], "proposed")

    def test_floor_number_after_corpus_list_is_not_part_of_the_floor_range(self):
        value = proposed("Кладка корпуса 4, 12-16 этажа корпуса 5",
                         "Кладка корпусов 4-5, 12-16 этажа корпуса 5")
        self.assertEqual(value["status"], "proposed")

    def test_equal_floors_do_not_supply_missing_dates_or_accept_repeated_numbers(self):
        for kwargs in ({"dated": False}, {"repeated": True}):
            with self.subTest(kwargs=kwargs):
                value = proposed("Кладка 2-4 этажа корпуса 5", "Кладка 2-4 этажа корпуса 5", **kwargs)
                self.assertEqual(value["status"], "review")
                self.assertEqual(value["lines"], [])

    def test_explicit_corpus_then_floor_pairs_preserve_scope(self):
        heading = "Подземная автостоянка, Корпус 8 этаж 2 и Корпус 9 этаж 3"
        reordered = "Подземная автостоянка, Корпус 9 этаж 3, Корпус 8 этаж 2"
        self.assertEqual(proposed(heading, reordered)["status"], "proposed")
        for change in ("Корпус 8 этаж 3 и Корпус 9 этаж 2",
                       "Корпус 8 этаж 2 и Корпус 9 этаж 4",
                       "Корпус 8 этаж 2 и Корпус 9",
                       "Корпус 8 этаж 2 и Корпус 9 этаж 3 кроме части"):
            with self.subTest(change=change):
                self.assertEqual(proposed(heading, "Подземная автостоянка, " + change)["status"], "review")
        self.assertEqual(proposed(heading, "Корпус 8 этаж 2 и Корпус 9 этаж 3")["status"], "review")
        for options in (dict(dated=False), dict(repeated=True)):
            self.assertEqual(proposed(heading, heading, **options)["status"], "review")
