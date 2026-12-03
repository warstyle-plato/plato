"""Внешняя сеть в прогоне оборвана сразу, а localhost открыт.

Доля CI упиралась в потолок 80 минут без единого упавшего теста: браузерные
проверки поднимают приложение в процессе прогона, сервер ходил в НСПД и ЦБ,
проверка ссылок нормативов — на госсайты, и с раннера они молчали до
таймаута. Запрет объявлен в `tests/conftest.py`; здесь проверяется, что он
действует, — на адресе, который без запрета висел бы до таймаута.

Запуск: python3 -m pytest tests/test_the_tests_do_not_reach_the_internet.py -q
"""

from __future__ import annotations

import os
import socket
import time
import ast
import ipaddress
import inspect
import re
from pathlib import Path
from types import SimpleNamespace

import pytest
import conftest


@pytest.mark.skipif(os.environ.get("TESTS_ALLOW_NETWORK") in {"1", "true", "yes"},
                    reason="сеть включена руками: TESTS_ALLOW_NETWORK")
def test_an_external_address_is_refused_at_once() -> None:
    # Немаршрутизируемый адрес: без запрета соединение ждёт таймаута.
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.settimeout(5)
    started = time.monotonic()
    try:
        with pytest.raises(ConnectionRefusedError, match="внешнюю сеть"):
            sock.connect(("10.255.255.1", 443))
    finally:
        sock.close()
    assert time.monotonic() - started < 1.0, "отказ обязан быть мгновенным"


@pytest.mark.skipif(os.environ.get("TESTS_ALLOW_NETWORK") in {"1", "true", "yes"},
                    reason="сеть включена руками: TESTS_ALLOW_NETWORK")
def test_the_proxy_does_not_carry_the_request_past_the_refusal() -> None:
    for name in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY"):
        assert not os.environ.get(name) and not os.environ.get(name.lower()), name


def test_localhost_stays_open() -> None:
    server = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    server.bind(("127.0.0.1", 0))
    server.listen(1)
    client = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        client.settimeout(2)
        client.connect(server.getsockname())
    finally:
        client.close()
        server.close()


def _instrumented_network_boundary(*, allow_network="", installations=1):
    """Execute the actual conftest boundary with a fake OS resolver/socket.

    Never call the real DNS backend, including when checking the broken old
    boundary. This is source under test, not a copied hostname classifier.
    """
    source = ast.parse(Path(conftest.__file__).read_text())
    nodes = []
    for node in source.body:
        if isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name) and node.target.id == "_EXTERNAL_ATTEMPTS":
            nodes.append(node)
        elif nodes:
            if isinstance(node, ast.FunctionDef) and node.name == "pytest_terminal_summary":
                break
            nodes.append(node)
    assert nodes
    calls, marker = [], object()

    class OS_Socket:
        family = socket.AF_INET

        def connect(self, address):
            calls.append(("connect", address))

        def connect_ex(self, address):
            calls.append(("connect_ex", address))
            return 0

    def os_lookup(*args, **kwargs):
        calls.append(("resolver", args, kwargs))
        return marker

    original_lookup = getattr(conftest, "_socket_getaddrinfo", socket.getaddrinfo)
    os_lookup.__signature__ = inspect.signature(original_lookup)

    facade = SimpleNamespace(socket=OS_Socket, getaddrinfo=os_lookup, inet_aton=socket.inet_aton,
        AF_INET=socket.AF_INET, AF_INET6=socket.AF_INET6, gaierror=socket.gaierror, EAI_NONAME=socket.EAI_NONAME)
    environment = {"TESTS_ALLOW_NETWORK": allow_network, "PYTEST_CURRENT_TEST": "dns-boundary-owner (call)",
                   "HTTP_PROXY": "http://synthetic-proxy.invalid", "https_proxy": "http://synthetic-proxy.invalid"}
    code = compile(ast.Module(body=nodes, type_ignores=[]), str(conftest.__file__), "exec")
    for _ in range(installations):
        # Pytest loads `conftest`, while a diagnostic test imports
        # `tests.conftest`: separate globals, the same socket module.
        scope = {"socket": facade, "ipaddress": ipaddress, "inspect": inspect, "re": re, "os": SimpleNamespace(environ=environment)}
        exec(code, scope)
    return facade, scope, calls, marker, environment, os_lookup


def test_another_conftest_module_preserves_resolver_signature_and_forwarding():
    sock, scope, calls, marker, _, backend = _instrumented_network_boundary(installations=2)
    assert inspect.signature(sock.getaddrinfo) == inspect.signature(backend)
    args = ("127.0.0.1", "https", socket.AF_UNSPEC, socket.SOCK_STREAM)
    assert sock.getaddrinfo(*args, flags=socket.AI_CANONNAME) is marker
    assert sock.getaddrinfo(host=None, port=0, flags=socket.AI_PASSIVE) is marker
    assert calls == [("resolver", args, {"flags": socket.AI_CANONNAME}),
                     ("resolver", (), {"host": None, "port": 0, "flags": socket.AI_PASSIVE})]
    with pytest.raises(socket.gaierror):
        sock.getaddrinfo("external-source.example", 443)
    assert len(calls) == 2
    assert len(scope["_EXTERNAL_ATTEMPTS"]) == 1


@pytest.mark.parametrize("args,kwargs", [
    (("outside.example",), {}),
    (("outside.example", 443), {"unknown_flag": 1}),
    (("outside.example", 443), {"host": "duplicate.example"}),
    (("outside.example", 443, 0, 0, 0, 0, 0), {}),
])
def test_nested_guard_binds_malformed_calls_before_classification(args, kwargs):
    sock, scope, calls, _, _, _ = _instrumented_network_boundary(installations=2)
    def classify(_host):
        pytest.fail("nested malformed call reached hostname classification")
    scope["_offline_dns_host"] = classify
    with pytest.raises(TypeError):
        sock.getaddrinfo(*args, **kwargs)
    assert calls == []
    assert scope["_EXTERNAL_ATTEMPTS"] == {}


def test_nested_guard_keeps_mock_backend_typeerror_and_reentrant_calls():
    sock, scope, calls, marker, _, _ = _instrumented_network_boundary(installations=2)
    inner_scope = scope["_socket_getaddrinfo"].__globals__
    def backend(host, *args, **kwargs):
        calls.append(("mock", host, args, kwargs))
        if host is None:
            return sock.getaddrinfo("127.0.0.1", *args, **kwargs)
        if not isinstance(host, str):
            raise TypeError("native mock rejects unsupported host")
        return marker
    inner_scope["_socket_getaddrinfo"] = backend
    assert sock.getaddrinfo(None, 0, flags=socket.AI_PASSIVE) is marker
    assert calls == [("mock", None, (0,), {"flags": socket.AI_PASSIVE}),
                     ("mock", "127.0.0.1", (0,), {"flags": socket.AI_PASSIVE})]
    value = object()
    with pytest.raises(TypeError, match="native mock rejects unsupported host"):
        sock.getaddrinfo(value, 443)
    assert calls[-1] == ("mock", value, (443,), {})


@pytest.mark.parametrize("host", [
    "external-source.example", b"external-source.example", "пример.рф", b"\xffexternal",
    "localhost.evil", "evil.localhost", "127.0.0.1.evil", "127.0.0.1 external.example",
    "127.0.0.1\nexternal.example", "127.0.0.1\x00external.example", "999.999.999.999",
    "127.0.0.1%external.example", "::1%scope external.example", "::1%",
])
def test_external_hostname_never_enters_OS_resolver(host):
    sock, scope, calls, _, _, _ = _instrumented_network_boundary()
    error = None
    try:
        sock.getaddrinfo(host, 443, type=socket.SOCK_STREAM)
    except socket.gaierror as exc:
        error = exc
    assert calls == [], "offline boundary called the external OS resolver before connect"
    assert isinstance(error, socket.gaierror) and error.errno == socket.EAI_NONAME
    assert len(scope["_EXTERNAL_ATTEMPTS"]) == 1
    assert next(iter(scope["_EXTERNAL_ATTEMPTS"].values())) == {"dns-boundary-owner"}


@pytest.mark.parametrize("args,kwargs", [
    (("outside.example",), {}),
    (("outside.example", 443), {"unknown_flag": 1}),
    (("outside.example", 443), {"host": "duplicate.example"}),
    (("outside.example", 443, 0, 0, 0, 0, 0), {}),
], ids=["missing_port", "unknown_keyword", "duplicate_host", "excess_positionals"])
def test_malformed_lookup_shape_keeps_native_TypeError_before_classification(args, kwargs):
    sock, scope, calls, _, _, _ = _instrumented_network_boundary()
    def classify(_host):
        pytest.fail("malformed call must be bound before hostname classification")
    scope["_offline_dns_host"] = classify
    with pytest.raises(TypeError):
        sock.getaddrinfo(*args, **kwargs)
    assert calls == []
    assert scope["_EXTERNAL_ATTEMPTS"] == {}


@pytest.mark.parametrize("host", [None, "", b"", "localhost", b"LOCALHOST", "localhost.",
    "127.0.0.1", b"127.0.0.2", "0.0.0.0", "::", "::1", b"::1", "fe80::1%eth0",
    "93.184.216.34", "2001:db8::1", "127.1", "2130706433", "0x7f000001", "0177.0.0.1"])
def test_local_and_numeric_lookup_preserves_arguments_and_return(host):
    sock, _, calls, marker, _, _ = _instrumented_network_boundary()
    args = (host, "https", socket.AF_UNSPEC, socket.SOCK_STREAM, socket.IPPROTO_TCP, socket.AI_CANONNAME)
    assert sock.getaddrinfo(*args) is marker
    assert calls == [("resolver", args, {})]


def test_invalid_host_type_is_not_coerced_and_keeps_native_typeerror():
    sock, scope, _, _, _, _ = _instrumented_network_boundary()
    class NotAHost:
        def __str__(self):
            pytest.fail("host type must not be coerced to a DNS name")
    value = NotAHost()
    calls = []
    def native_typeerror(host, *args, **kwargs):
        calls.append((host, args, kwargs))
        raise TypeError("native resolver rejects this host type")
    scope["_socket_getaddrinfo"] = native_typeerror
    with pytest.raises(TypeError, match="native resolver rejects"):
        sock.getaddrinfo(value, 443)
    assert calls == [(value, (443,), {})]


def test_numeric_resolution_does_not_open_external_connect_or_change_proxy_guard():
    sock, scope, calls, _, env, _ = _instrumented_network_boundary()
    sock.getaddrinfo("93.184.216.34", 443)
    with pytest.raises(ConnectionRefusedError, match="внешнюю сеть"):
        sock.socket().connect(("93.184.216.34", 443))
    with pytest.raises(ConnectionRefusedError, match="внешнюю сеть"):
        sock.socket().connect_ex(("93.184.216.34", "https"))
    with pytest.raises(socket.gaierror):
        sock.getaddrinfo("external-source.example", "https")
    assert [call[0] for call in calls] == ["resolver"]
    assert "HTTP_PROXY" not in env and "https_proxy" not in env
    assert sorted(scope["_EXTERNAL_ATTEMPTS"]) == ["93.184.216.34:443", "93.184.216.34:https", "DNS:'external-source.example'"]


def test_keyword_lookup_arguments_are_forwarded_unchanged():
    sock, _, calls, marker, _, _ = _instrumented_network_boundary()
    arguments = dict(host=None, port=0, family=socket.AF_INET6, type=socket.SOCK_STREAM, flags=socket.AI_PASSIVE)
    assert sock.getaddrinfo(**arguments) is marker
    assert calls == [("resolver", (), arguments)]


def test_host_subclass_cannot_claim_localhost_through_string_overrides():
    sock, _, calls, _, _, _ = _instrumented_network_boundary()
    class ExternalHost(str):
        def __str__(self):
            return "localhost"
        def lower(self):
            return "localhost"
    with pytest.raises(socket.gaierror):
        sock.getaddrinfo(ExternalHost("external-source.example"), 443)
    assert calls == []


@pytest.mark.parametrize("enabled", ["1", "true", "yes"])
def test_explicit_network_opt_in_keeps_original_resolver_and_proxy_environment(enabled):
    sock, _, _, _, env, original = _instrumented_network_boundary(allow_network=enabled)
    assert sock.getaddrinfo is original
    assert env["HTTP_PROXY"] == "http://synthetic-proxy.invalid"


def test_manual_network_mode_does_not_require_an_offline_saved_backend(monkeypatch):
    original_lookup = getattr(conftest, "_socket_getaddrinfo", socket.getaddrinfo)
    with monkeypatch.context() as patch:
        # Model the public function shape when global network opt-in prevents
        # conftest from installing its offline wrapper. Never call the backend.
        patch.delattr(conftest, "_socket_getaddrinfo", raising=False)
        patch.setattr(socket, "getaddrinfo", original_lookup)
        sock, _, calls, _, _, original = _instrumented_network_boundary(allow_network="1")
        assert sock.getaddrinfo is original
        assert inspect.signature(sock.getaddrinfo) == inspect.signature(original_lookup)
        assert calls == []


def test_installed_offline_guard_checks_before_its_OS_backend(monkeypatch):
    if os.environ.get("TESTS_ALLOW_NETWORK", "").strip() in {"1", "true", "yes"}:
        pytest.skip("network explicitly enabled")
    calls, marker = [], object()
    def backend(*args, **kwargs):
        calls.append((args, kwargs))
        return marker
    monkeypatch.setattr(conftest, "_socket_getaddrinfo", backend)
    with pytest.raises(socket.gaierror):
        socket.getaddrinfo("external-source.example", 443)
    assert calls == []
    assert socket.getaddrinfo(None, 0, flags=socket.AI_PASSIVE) is marker
    assert calls == [((None, 0), {"flags": socket.AI_PASSIVE})]


def test_explicit_fixture_resolver_override_remains_possible(monkeypatch):
    original = socket.getaddrinfo
    result = [(socket.AF_INET, socket.SOCK_STREAM, socket.IPPROTO_TCP, "", ("93.184.216.34", 443))]
    with monkeypatch.context() as patch:
        patch.setattr(socket, "getaddrinfo", lambda *args, **kwargs: result)
        assert socket.getaddrinfo("explicit-fictional-source.example", 443) is result
    assert socket.getaddrinfo is original
