"""Никаких реальных запросов и отправок."""
import hashlib
import io

import pytest

import normative_parameters as audit
import normatives_registry as registry


@pytest.mark.parametrize("case", ["503", "tamper", "unavailable", "url", "quote", "missing", "duplicate"])
def test_only_reviewed_774_may_retry_registered_http(monkeypatch, case):
    entry = next(x for x in registry._load_registry() if x["id"] == "mo-713-30")
    act = next(x for x in entry["amendment_chain"] if x["number"] == "774-ПП")
    payload = b"%PDF-fixture"
    act["sha256"] = hashlib.sha256(payload).hexdigest()
    original = act["file_url"]
    if case == "url":
        act["file_url"] += "1"
    elif case == "quote":
        act["parking_quote"] = act["parking_quote"].replace("30 автомобилей", "31 автомобилей")
    elif case == "missing":
        del act["sha256"]
    elif case == "duplicate":
        entry["amendment_chain"].append(act.copy())
    calls = []

    def fetch(url, **kwargs):
        calls.append(url)
        if case == "unavailable" or len(calls) == 1:
            raise audit.urllib.error.HTTPError(url, 503, "fixture", {}, None)
        if case == "tamper" and len(calls) == 2:
            return io.BytesIO(payload + b"!")
        return io.BytesIO(payload)

    monkeypatch.setattr(audit.urllib.request, "urlopen", fetch)
    result = audit.parking_proof(entry)
    if case == "503":
        assert result == dict(source=original, rate=30, published="2026-07-03")
    else:
        assert result == {}
    if case in ("503", "tamper", "unavailable"):
        assert calls[:2] == [original.replace("http:", "https:"), original]
        assert len(calls) == (3 if case == "unavailable" else 2)
    else:
        assert calls == []
