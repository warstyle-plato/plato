"""One official public-share alias; provider origins and credentials stay closed."""
import hashlib
import json
from urllib.parse import parse_qs, urlsplit

import pytest

import developaid_contract_disk_source as disk
from test_contract_disk_source import setup, Client, URL, source
from test_contract_disk_source_transport import Response

ALIAS = 'https://disk.360.yandex.ru/d/fixture-source'


@pytest.mark.parametrize('url', [URL, URL+'/', ALIAS, ALIAS+'/', ' '+ALIAS+' '])
def test_official_share_forms_have_one_canonical_source(url):
    assert disk.source_url(url) == URL


@pytest.mark.parametrize('url', [
    'http://disk.360.yandex.ru/d/fixture-source',
    'https://DISK.360.YANDEX.RU/d/fixture-source',
    'https://disk.360.yandex.ru./d/fixture-source',
    'https://disk.360.yandex.ru:443/d/fixture-source',
    'https://user@disk.360.yandex.ru/d/fixture-source',
    'https://user:password@disk.360.yandex.ru/d/fixture-source',
    'https://disk.360.yandex.ru@evil.test/d/fixture-source',
    'https://disk.360.yandex.ru.evil.test/d/fixture-source',
    'https://other.disk.360.yandex.ru/d/fixture-source',
    'https://disk.other.yandex.ru/d/fixture-source',
    'https://dіsk.360.yandex.ru/d/fixture-source',
    'https://disk。360.yandex.ru/d/fixture-source',
    'https://%64isk.360.yandex.ru/d/fixture-source',
    ALIAS+'?password=private', ALIAS+'#fragment', ALIAS+'/extra',
    'https://disk.360.yandex.ru/d/fixture%2Fsource',
    'https://disk.360.yandex.ru/d/../fixture-source',
])
def test_alias_does_not_admit_other_origins_or_share_shapes(url):
    with pytest.raises(disk.DiskSourceProblem):
        disk.source_url(url)


def test_alias_and_canonical_scan_keep_identical_source_revision_and_history(setup):
    class Observed(Client):
        def metadata(self, url, path='/', offset=0):
            assert url == URL
            return super().metadata(url, path, offset)
    first = disk.scan('Fixture', URL, '2026-11-25', client=Observed(source()))
    second = disk.scan('Fixture', ALIAS, '2026-11-25', client=Observed(source()))
    stored = disk.load(disk.folder('Fixture')/'catalogs'/(second['revision']+'.json'))
    assert stored['source'] == URL
    assert disk.load(disk.folder('Fixture')/'latest.json')['source'] == URL
    assert first['revision'] == second['revision']
    assert first['entries'] == second['entries']
    assert not second['missing_previous_files']


@pytest.mark.parametrize('url', [URL, ALIAS])
def test_public_metadata_and_download_api_receive_only_the_canonical_share(url):
    raw, calls = b'original-source-bytes', []
    client = disk.Client()
    def open_(request, **kwargs):
        calls.append(request.full_url)
        headers = {k.lower(): v for k, v in request.header_items()}
        assert not {'authorization', 'cookie', 'proxy-authorization', 'x-api-key'} & headers.keys()
        target = urlsplit(request.full_url)
        if target.netloc == 'cloud-api.yandex.net':
            assert parse_qs(target.query)['public_key'] == [URL]
            value = {'href': 'https://downloader.disk.yandex.ru/fixture'} if target.path.endswith('/download') else {'type': 'dir'}
            return Response(json.dumps(value).encode())
        assert request.full_url == 'https://downloader.disk.yandex.ru/fixture'
        return Response(raw)
    client.opener = type('Opener', (), {'open': staticmethod(open_)})()
    assert client.metadata(url) == {'type': 'dir'}
    assert client.download(url, '/file.xlsx', hashlib.sha256(raw).hexdigest(), len(raw)) == raw
    assert len(calls) == 3 and all('disk.360.yandex.ru' not in request for request in calls)


@pytest.mark.parametrize('download', [False, True])
def test_alias_is_not_a_new_provider_or_download_origin(download):
    client = disk.Client()
    client.opener = type('Opener', (), {'open': lambda *a, **k: pytest.fail('unapproved origin')})()
    with pytest.raises(disk.DiskSourceProblem):
        client.read(ALIAS, 100, download=download)
