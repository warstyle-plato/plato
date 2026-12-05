"""The native comparison never formats an unknown deviation as money zero."""
from __future__ import annotations

import json

import pytest

import developaid_monitor_page as page
from tests import page_blocks


def render(money, source=None):
    output, taken = page_blocks.run(
        'const money=' + json.dumps(money) + ';const before=JSON.stringify(money);',
        'console.log(JSON.stringify({html:contractComparisonMoneyHtml(money),'
        'unchanged:before===JSON.stringify(money)}))',
        page=source or page.MONITOR_PAGE,
    )
    assert 'contractComparisonMoneyHtml' in taken
    result = json.loads(output)
    assert result['unchanged']
    return result['html']


def test_unknown_deviation_stays_unknown_when_fact_is_missing():
    html = render({'planned': 10000, 'fact': None, 'deviation': None, 'partial': True})
    assert 'отклонение не определено' in html
    assert 'отклонение 0' not in html
    assert 'Учтённая стоимость сопоставленных периодов' in html
    assert 'Учтены только сопоставленные периоды.' in html
    assert 'Эти суммы не показывают физическую готовность.' in html
    assert 'Общая физическая готовность не определена' not in html


@pytest.mark.parametrize(('deviation', 'expected'), [(0, '0'), (4000, '+4'), (-4000, '−4')])
def test_known_signed_money_keeps_zero_and_both_directions(deviation, expected):
    html = render({'planned': 10000, 'fact': 10000 + deviation,
                   'deviation': deviation, 'partial': False})
    assert 'отклонение ' + expected in html
    assert 'не определено' not in html
    assert 'Денежный план и факт, включая материалы' in html


@pytest.mark.parametrize(('deviation', 'expected'), [(0, '0'), (4000, '+4'), (-4000, '−4')])
def test_partial_money_does_not_infer_missing_physical_readiness(deviation, expected):
    # A rejected monetary period can make the money scope partial even when
    # the physical quantities have been read. The money label cannot decide
    # whether the contract's physical readiness is known.
    html = render({'planned': 10000, 'fact': 10000 + deviation,
                   'deviation': deviation, 'partial': True})
    assert 'отклонение ' + expected in html
    assert 'Учтённая стоимость сопоставленных периодов' in html
    assert 'Эти суммы не показывают физическую готовность.' in html
    assert 'не определено' not in html
    assert 'Общая физическая готовность не определена' not in html


def test_absent_money_does_not_create_a_block():
    assert render(None) == ''


def test_counterexample_rejects_the_previous_null_to_zero_expression():
    source = page.MONITOR_PAGE.replace(
        "money.deviation==null?'не определено':contractSigned(money.deviation)",
        'contractSigned(money.deviation)',
    )
    assert source != page.MONITOR_PAGE
    html = render({'planned': 10000, 'fact': None, 'deviation': None, 'partial': True}, source)
    assert 'отклонение не определено' not in html
    assert 'отклонение 0' in html
