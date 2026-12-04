"""Repeated decoded drawing items do not multiply border matching work."""
import random
from types import SimpleNamespace

import pytest

import developaid_contract_documents as documents


BLACK = (0.0, 0.0, 0.0)
BLUE = (0.0, 0.0, 1.0)


def page(strokes, paints):
    drawings = []
    for x, color in strokes:
        drawings.append({'items': [('l', SimpleNamespace(x=x, y=0),
                                   SimpleNamespace(x=x, y=200))], 'color': color})
    for left, end, color in paints:
        rect = SimpleNamespace(x0=left, x1=end, y0=0, y1=200,
                               width=end-left, height=200)
        drawings.append({'items': [('re', rect)], 'fill': color})
    return SimpleNamespace(get_drawings=lambda: drawings)


def reference(strokes, paints, right=100.0):
    """Exhaustive witness oracle for these small, otherwise valid shapes."""
    candidates = [(abs(x-right), index, x) for index, (x, color) in enumerate(strokes)
                  if color is not None and abs(x-right) <= documents._TOLERANCE
                  and any(fill is not None and tuple(color) == tuple(fill)
                          and left <= right <= end+documents._TOLERANCE and left <= x <= end
                          for left, end, fill in paints)]
    return min(candidates)[2] if candidates else right


class ColorBudget(list):
    def __init__(self, value, counter):
        super().__init__(value)
        self.counter = counter

    def __iter__(self):
        self.counter['used'] += 1
        assert self.counter['used'] <= self.counter['maximum'], 'Cartesian color decoding'
        return super().__iter__()


@pytest.mark.parametrize('distinct_intervals', [False, True])
def test_many_overlapping_paints_decode_colors_once_per_input_item(distinct_intervals):
    n = 1500
    budget = {'used': 0, 'maximum': 2*n}
    color = ColorBudget(BLACK, budget)
    strokes = [(99.5+i*.0001 if distinct_intervals else 99.5, color) for i in range(n)]
    paints = [(99.2+i*.0001 if distinct_intervals else 99.2,
               100.1+i*.0001 if distinct_intervals else 100.1, color) for i in range(n)]
    expected = strokes[-1][0] if distinct_intervals else 99.5
    assert documents._chart_right_border(page(strokes, paints), 100.0, 100.0) == expected
    assert budget['used'] == 2*n


def test_many_distinct_colors_do_not_scan_every_paint_for_each_stroke():
    n = 1000
    budget = {'used': 0, 'maximum': 2*n}
    colors = [ColorBudget((i/n, .2, .4), budget) for i in range(n)]
    strokes = [(99.5, color) for color in colors]
    paints = [(99.2, 100.2, color) for color in colors]
    assert documents._chart_right_border(page(strokes, paints), 100.0, 100.0) == 99.5
    assert budget['used'] == 2*n


def test_disjoint_same_color_intervals_do_not_fill_the_gap_between_them():
    strokes = [(99.1, BLACK), (99.5, BLACK)]
    paints = [(99.0, 99.2, BLACK), (99.8, 99.9, BLACK)]
    assert documents._chart_right_border(page(strokes, paints), 100.0, 100.0) == 99.1


@pytest.mark.parametrize('strokes', [[(100.5, BLACK), (99.5, BLACK)],
                                    [(99.5, BLACK), (100.5, BLACK)]])
def test_equal_distance_keeps_the_first_original_stroke(strokes):
    paints = [(99.4, 100.6, BLACK)]
    assert documents._chart_right_border(page(strokes, paints), 100.0, 100.0) == strokes[0][0]


def test_a_nearer_stroke_of_another_color_cannot_use_the_paint():
    strokes = [(99.9, BLUE), (99.5, BLACK), (100.0, None)]
    paints = [(99.2, 100.2, BLACK)]
    assert documents._chart_right_border(page(strokes, paints), 100.0, 100.0) == 99.5


def test_sorted_union_matches_exhaustive_witnesses_on_owned_small_inputs():
    randomizer = random.Random(1275)
    colors = [BLACK, BLUE, (.25,), (.1, .2, .3, .4), None]
    for _ in range(600):
        strokes = [(100+randomizer.randrange(-6, 7)/4, randomizer.choice(colors))
                   for _ in range(randomizer.randrange(9))]
        paints = []
        for _ in range(randomizer.randrange(9)):
            left = 100+randomizer.randrange(-6, 3)/4
            paints.append((left, left+randomizer.choice([.25, .5, 1.0]), randomizer.choice(colors)))
        assert documents._chart_right_border(page(strokes, paints), 100.0, 100.0) == reference(strokes, paints)
