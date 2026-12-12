import json

from lxml import html

from market_search.market_snapshot import frame


def test_native_market_snapshot_is_read_only_and_treats_report_values_as_data():
    name = '</script><script>unexpected()</script>'
    report = {'subject': {'project_id': '1', 'project_name': name}, 'retrieved_at': '2026-12-06'}
    iframe = html.fragment_fromstring(frame(report))
    assert iframe.tag == 'iframe'
    assert iframe.get('sandbox') == 'allow-scripts'
    assert iframe.get('referrerpolicy') == 'no-referrer'
    page = html.fromstring(iframe.get('srcdoc'))
    assert page.xpath('//meta[@http-equiv="Content-Security-Policy"]/@content')[0].find("connect-src 'none'") >= 0
    data, script = page.xpath('//script')
    assert data.get('type') == 'application/json'
    assert json.loads(data.text) == report
    assert script.get('nonce')
    assert 'function render(d)' in script.text
    assert 'render(data);' in script.text
    assert not page.xpath('//form')
