"""ГлавАПУ доверяет общему набору CA и сохраняет проверку имени сервера.

Цепочка полностью принадлежит тесту. TLS идёт через MemoryBIO, без TCP, DNS и
запросов к поставщику. Сервер отдаёт только лист, системно доверен только корень,
а недостающий промежуточный сертификат лежит в штатном каталоге extra CA.
"""
from __future__ import annotations

import io
import json
import shutil
import socket
import ssl
import subprocess
import urllib.error
import urllib.parse
from pathlib import Path

import pytest
from fastapi import HTTPException

import document_processing
import main as wrapper
import trusted_roots

core = wrapper.core
NUMBER = "77:01:0002014:6331"
HOST = "genplan.mos.ru"
PAYLOAD = {
    "cadZU": {"square": 1.0, "features": [
        {"properties": {"cad_num": NUMBER, "square": 1.0}},
    ]},
    "insideMSC": True,
}


def _openssl(where: Path, *args: str) -> None:
    subprocess.run(("openssl",) + args, cwd=where, check=True, capture_output=True)


@pytest.fixture
def owned_chain(tmp_path, monkeypatch):
    assert shutil.which("openssl"), "Проверке нужен установленный openssl"
    _openssl(tmp_path, "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "2",
             "-keyout", "root.key", "-out", "root.pem", "-subj", "/CN=Owned Test Root",
             "-addext", "basicConstraints=critical,CA:TRUE",
             "-addext", "keyUsage=critical,keyCertSign,cRLSign")
    _openssl(tmp_path, "req", "-newkey", "rsa:2048", "-nodes", "-keyout", "sub.key",
             "-out", "sub.csr", "-subj", "/CN=Owned Test Intermediate")
    (tmp_path / "sub.cnf").write_text(
        "basicConstraints=critical,CA:TRUE\nkeyUsage=critical,keyCertSign,cRLSign\n")
    _openssl(tmp_path, "x509", "-req", "-in", "sub.csr", "-CA", "root.pem", "-CAkey",
             "root.key", "-CAcreateserial", "-days", "2", "-extfile", "sub.cnf",
             "-out", "sub.pem")
    for label, host in (("leaf", HOST), ("other-host", "other.example")):
        _openssl(tmp_path, "req", "-newkey", "rsa:2048", "-nodes", "-keyout", label + ".key",
                 "-out", label + ".csr", "-subj", "/CN=" + host)
        (tmp_path / (label + ".cnf")).write_text(
            "basicConstraints=critical,CA:FALSE\nkeyUsage=critical,digitalSignature,keyEncipherment\n"
            "extendedKeyUsage=serverAuth\nsubjectAltName=DNS:" + host + "\n")
        _openssl(tmp_path, "x509", "-req", "-in", label + ".csr", "-CA", "sub.pem",
                 "-CAkey", "sub.key", "-CAcreateserial", "-days", "2", "-extfile",
                 label + ".cnf", "-out", label + ".pem")
    certs = tmp_path / "extra-certs"
    certs.mkdir()
    (certs / "owned-intermediate.pem").write_bytes((tmp_path / "sub.pem").read_bytes())
    monkeypatch.setenv("SSL_CERT_FILE", str(tmp_path / "root.pem"))
    monkeypatch.setattr(trusted_roots, "EXTRA_CA_DIR", str(certs))
    return tmp_path, certs


def _server_context(where: Path, label: str = "leaf") -> ssl.SSLContext:
    server = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    server.load_cert_chain(str(where / (label + ".pem")), str(where / (label + ".key")))
    return server


def _handshake(client: ssl.SSLContext, server: ssl.SSLContext, hostname: str = HOST) -> None:
    client_in, client_out = ssl.MemoryBIO(), ssl.MemoryBIO()
    server_in, server_out = ssl.MemoryBIO(), ssl.MemoryBIO()
    client_ssl = client.wrap_bio(client_in, client_out, server_hostname=hostname)
    server_ssl = server.wrap_bio(server_in, server_out, server_side=True)
    client_done = server_done = False
    for _ in range(32):
        if not client_done:
            try:
                client_ssl.do_handshake()
                client_done = True
            except ssl.SSLWantReadError:
                pass
        server_in.write(client_out.read())
        if not server_done:
            try:
                server_ssl.do_handshake()
                server_done = True
            except ssl.SSLWantReadError:
                pass
        client_in.write(server_out.read())
        if client_done and server_done:
            return
    raise AssertionError("OWNED MemoryBIO handshake did not finish in its fixed step budget")


def _owned_urlopen(server, calls):
    def answer(request, timeout, *, context=None):
        assert request.full_url == "https://genplan.mos.ru/calc/api/analysis"
        assert request.get_method() == "POST"
        assert json.loads(request.data) == {"mode": "zu", "cad_numbers": [NUMBER]}
        assert dict(request.header_items()) == {"Accept": "application/json",
            "Content-type": "application/json; charset=utf-8", "User-agent": core.USER_AGENT}
        calls.append(context)
        _handshake(context if context is not None else ssl.create_default_context(), server,
                   urllib.parse.urlsplit(request.full_url).hostname)
        return io.BytesIO(json.dumps(PAYLOAD).encode())
    return answer


def test_native_analysis_uses_the_shared_missing_intermediate(owned_chain, monkeypatch):
    where, _ = owned_chain
    server = _server_context(where)
    # Контрпример: этот же сервер без extra CA не проходит проверку.
    with pytest.raises(ssl.SSLCertVerificationError):
        _handshake(ssl.create_default_context(), server)
    calls = []
    monkeypatch.setattr(core.urllib.request, "urlopen", _owned_urlopen(server, calls))
    assert core._glavapu_analysis_payload([NUMBER]) == PAYLOAD
    assert len(calls) == 1 and isinstance(calls[0], ssl.SSLContext)
    assert calls[0].verify_mode == ssl.CERT_REQUIRED and calls[0].check_hostname is True


def test_native_analysis_does_not_trust_a_missing_intermediate(owned_chain, monkeypatch):
    where, certs = owned_chain
    (certs / "owned-intermediate.pem").unlink()
    calls = []
    monkeypatch.setattr(core.urllib.request, "urlopen", _owned_urlopen(_server_context(where), calls))
    with pytest.raises(HTTPException) as failure:
        core._glavapu_analysis_payload([NUMBER])
    assert failure.value.status_code == 502
    assert "не удалось проверить сертификат HTTPS" in failure.value.detail
    assert str(where) not in failure.value.detail and "Owned Test" not in failure.value.detail
    assert len(calls) == 1 and isinstance(calls[0], ssl.SSLContext)


def test_native_analysis_still_checks_the_hostname(owned_chain, monkeypatch):
    where, _ = owned_chain
    calls = []
    monkeypatch.setattr(core.urllib.request, "urlopen",
                        _owned_urlopen(_server_context(where, "other-host"), calls))
    with pytest.raises(HTTPException) as failure:
        core._glavapu_analysis_payload([NUMBER])
    assert failure.value.status_code == 502
    assert "не удалось проверить сертификат HTTPS" in failure.value.detail
    assert "other.example" not in failure.value.detail and str(where) not in failure.value.detail
    assert len(calls) == 1


def test_document_budget_keeps_its_existing_bounded_transport(monkeypatch):
    calls = []

    def bounded(request, timeout):
        calls.append((request, timeout))
        return json.dumps(PAYLOAD).encode()

    def ordinary(*args, **kwargs):
        raise AssertionError("Document operation must not call ordinary urllib")

    monkeypatch.setattr(document_processing, "post_bytes", bounded)
    monkeypatch.setattr(core.urllib.request, "urlopen", ordinary)
    with document_processing.operation(seconds=30):
        assert core._glavapu_analysis_payload([NUMBER], timeout=7) == PAYLOAD
    assert len(calls) == 1 and calls[0][1] == 7
    assert calls[0][0].full_url == "https://genplan.mos.ru/calc/api/analysis"
    assert json.loads(calls[0][0].data) == {"mode": "zu", "cad_numbers": [NUMBER]}


@pytest.mark.parametrize("wrapped", [False, True])
@pytest.mark.parametrize(("error", "visible"), [
    (ssl.SSLCertVerificationError(1, "private certificate path"), "не удалось проверить сертификат HTTPS"),
    (socket.gaierror(-2, "private DNS address"), "не удалось определить сетевой адрес сервиса"),
    (TimeoutError("private timeout"), "истекло время ожидания ответа"),
    (ConnectionRefusedError("private refused address"), "сервер отклонил сетевое соединение"),
    (OSError("private unknown socket"), "Сервис ГлавАПУ временно недоступен."),
])
def test_typed_network_reasons_are_closed_and_never_a_territory_verdict(monkeypatch, wrapped,
                                                                     error, visible):
    calls = []

    def fail(*args, **kwargs):
        calls.append(1)
        raise urllib.error.URLError(error) if wrapped else error

    monkeypatch.setattr(core.urllib.request, "urlopen", fail)
    with pytest.raises(HTTPException) as failure:
        core._glavapu_analysis_with_diagnosis([NUMBER])
    assert failure.value.status_code == 502
    assert visible in failure.value.detail
    assert "private" not in failure.value.detail and "не получены" in failure.value.detail
    assert not core._glavapu_is_territory_refusal(failure.value)
    assert len(calls) == 1


def test_strings_that_look_like_tls_errors_are_not_classified_by_their_text(monkeypatch):
    def fail(*args, **kwargs):
        raise urllib.error.URLError("private CERTIFICATE_VERIFY_FAILED SSL name or service not known")

    monkeypatch.setattr(core.urllib.request, "urlopen", fail)
    with pytest.raises(HTTPException) as failure:
        core._glavapu_analysis_payload([NUMBER])
    assert failure.value.status_code == 502
    assert failure.value.detail == (
        "Сервис ГлавАПУ временно недоступен. Сведения об участке не получены. Повторите попытку позже.")
