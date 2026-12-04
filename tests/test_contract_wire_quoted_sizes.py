"""Repeated dictionary text reuses its size, never its expansion charge."""
import copy
import json
import math

import pytest

import developaid_contract_wire as wire


def test_repeated_keys_and_values_are_quoted_once_per_pack(monkeypatch):
    text = 'Окно "А"\n\\этаж\x00 🏗'
    shared = {'название': text, 'части': [text, None, 0, 1.0, -0.0, 2**60]}
    source = {'строки': [shared, shared, copy.deepcopy(shared)], text: text}
    before = copy.deepcopy(source)
    original, calls = wire._quoted_size, []

    def measured(value):
        calls.append(value)
        return original(value)

    with monkeypatch.context() as patched:
        patched.setattr(wire, '_quoted_size', measured)
        first = wire.pack(source)
        assert calls == first['strings']
        second = wire.pack(source)
        assert calls == first['strings'] * 2  # No cache survives a call.
    assert first == second and source == before
    restored = wire.unpack(first)
    assert json.dumps(restored, ensure_ascii=False) == json.dumps(before, ensure_ascii=False)
    assert type(restored['строки'][0]['части'][2]) is int
    assert type(restored['строки'][0]['части'][3]) is float
    assert math.copysign(1, restored['строки'][0]['части'][4]) == -1
    restored['строки'][0]['части'].append('изменение')
    assert restored['строки'][1]['части'] == before['строки'][1]['части']


def test_repeated_text_still_charges_every_expanded_occurrence(monkeypatch):
    source = ['строка "А"\n'] * 40
    packed = wire.pack(source)
    monkeypatch.setattr(wire, 'MAX_EXPANDED_BYTES', packed['expanded_bound'])
    assert wire.pack(source) == packed
    monkeypatch.setattr(wire, 'MAX_EXPANDED_BYTES', packed['expanded_bound'] - 1)
    with pytest.raises(wire.WireProblem):
        wire.pack(source)


def test_repeated_text_dictionary_size_is_unique_but_remains_bounded(monkeypatch):
    text = 'одно и то же'
    size = wire._quoted_size(text)
    monkeypatch.setattr(wire, 'MAX_DICTIONARY_BYTES', size)
    assert wire.unpack(wire.pack([text] * 30)) == [text] * 30
    with pytest.raises(wire.WireProblem):
        wire.pack([text] * 30 + ['другой текст'])


def test_invalid_unicode_is_checked_before_length_and_expansion_caps(monkeypatch):
    monkeypatch.setattr(wire, 'MAX_DICTIONARY_BYTES', 1)
    monkeypatch.setattr(wire, 'MAX_EXPANDED_BYTES', 1)
    with pytest.raises(UnicodeEncodeError):
        wire.pack('\ud800\ud800')


@pytest.mark.parametrize('source', [
    None, True, False, 0, -123, 1.0, -0.0, 2**60, 1.25e-20,
    'Кириллица "А"\n\\\x00 🏗', [], {},
    {'ключ "А"': [None, 0, -0.0, {'слово': 'строка\t'}]},
    [{f'ключ-{i}': f'значение-{i}'} for i in range(130)],
])
def test_packed_budget_matches_exact_compact_bytes_at_boundary(monkeypatch, source):
    packed = wire.pack(source)
    raw = json.dumps(packed, ensure_ascii=False, allow_nan=False, separators=(',', ':')).encode()
    monkeypatch.setattr(wire, 'MAX_PACKED_BYTES', len(raw))
    assert wire.pack(source) == packed
    monkeypatch.setattr(wire, 'MAX_PACKED_BYTES', len(raw)-1)
    with pytest.raises(wire.WireProblem):
        wire.pack(source)


def test_pack_does_not_encode_the_complete_tree_to_count_its_size(monkeypatch):
    original = json.JSONEncoder.iterencode
    headers = []

    def observed(encoder, value, *args, **kwargs):
        if isinstance(value, dict) and value.get('wire_format') == wire.FORMAT:
            headers.append(value)
            assert value['strings'] == [] and value['root'] is None
        return original(encoder, value, *args, **kwargs)

    monkeypatch.setattr(json.JSONEncoder, 'iterencode', observed)
    packed = wire.pack([{'повтор': ['строка', None, 0.0]} for _ in range(100)])
    assert packed['nodes'] > 500 and len(headers) == 1
    assert wire.unpack(packed)[-1] == {'повтор': ['строка', None, 0.0]}
