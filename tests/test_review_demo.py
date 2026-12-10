"""Публичные «Тарифы» и «Контакты» и демо-доступ по ссылке (клиенту, партнёру, ЮKassa).

Решение владельца 22.10.2026: проверяющему магазина нужно видеть без входа цены,
оферту, политику возврата и реквизиты, а в кабинете — как клиент входит и где
платит. Здесь закреплено:

- публичные страницы открываются без входа, реквизиты — из одного источника;
- демо-ссылка выдаётся и отзывается только администратором; отзыв гасит и
  уже выданную сессию;
- демо-пользователь — новый клиент: своих проектов нет, чужих не видит,
  админка закрыта;
- уведомление тестового магазина (`test: true`) перечитывается его ключами;
- оплата в демо не берёт денег: тестовый магазин ЮKassa или пояснение, а
  тестовый платёж не открывает доступ настоящему человеку;
- ссылка с расчётом и кабинетом не открывает монитор и сводку (разделы ссылки
  проверяет `tests/test_demo_scope.py`);
- кнопка «Скопировать» кладёт адрес ссылки в буфер, адрес на странице один;
- в браузере ссылка ведёт в кабинет на «Тарифы и доступ».

Запуск: python3 -m pytest tests/test_review_demo.py -q
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import main as _wrapper  # noqa: E402

core = _wrapper.core
client = TestClient(core.app)
OWNER = 777


@pytest.fixture(autouse=True)
def env(monkeypatch):
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "123456:review-demo-test-token")
    monkeypatch.setenv("DEVELOPAID_ADMIN_IDS", str(OWNER))
    monkeypatch.setenv("DEVELOPAID_ADMIN_KEY", "kluch")
    monkeypatch.delenv("YOOKASSA_TEST_SHOP_ID", raising=False)
    monkeypatch.delenv("YOOKASSA_TEST_SECRET_KEY", raising=False)
    monkeypatch.setattr(core, "_MO_CALC_API_URL", "")
    core._DEMO_ALIVE_CACHE.clear()
    monkeypatch.setattr(core.developaid_monitor, 'projects', lambda: [{'project': 'проверка'}])
    yield


def invite() -> str:
    answer = client.post("/access/admin/demo/create",
                         json={"key": "kluch", "note": "ЮKassa", "days": 5,
                               "blocks": ["calc", "cabinet"]})
    assert answer.status_code == 200, answer.text
    return answer.json()["code"]


def claim(code: str) -> str:
    answer = client.post("/demo/claim", json={"code": code})
    assert answer.status_code == 200, answer.text
    return answer.json()["session"]


# --- публичные страницы ---------------------------------------------------------

def test_the_public_pages_open_without_login():
    tariffs = client.get("/tariffs")
    assert tariffs.status_code == 200
    text = tariffs.text
    assert "10 000 ₽" in text and "100 000 ₽" in text
    assert "в том числе НДС 5" in text and "30 дней" in text
    assert 'href="/offer"' in text and 'href="/refund"' in text and 'href="/contacts"' in text
    assert "свидетельство № 2026691589" in text
    contacts = client.get("/contacts").text
    seller = core.seller_info()
    for value in (seller["inn"], seller["ogrnip"], seller["email"], seller["name"]):
        assert value and value in contacts


def test_the_footer_leads_to_the_tariffs_and_contacts():
    page = core.PAGE
    footer = page[page.index("<footer"):page.index("</footer>")]
    assert 'href="/tariffs"' in footer and 'href="/contacts"' in footer


# --- демо-доступ ---------------------------------------------------------------

def test_only_an_admin_issues_and_revokes_a_demo_link():
    stranger = core._telegram_session(5050, [])
    assert client.post("/access/admin/demo/create", json={"session": stranger}).status_code == 403
    code = invite()
    assert client.post("/access/admin/demo/revoke",
                       json={"session": stranger, "code": code}).status_code == 403


def test_a_demo_link_opens_a_new_client_cabinet_without_the_admin():
    session = claim(invite())
    me = client.post("/access/me", json={"session": session}).json()
    assert me["signed_in"] and me["demo"] and not me["is_admin"]
    assert me["status"]["free_left"] == 1, "демо — новый клиент"
    assert client.post("/access/admin/overview", json={"session": session}).status_code == 403
    assert client.post("/access/admin/demo/list", json={"session": session}).status_code == 403


def test_a_demo_user_does_not_see_other_projects():
    core.project_save(OWNER, "Проект владельца", {"inputs": {}})
    assert core.project_list(OWNER), "чужой проект на месте"
    session = claim(invite())
    listed = client.post("/projects/list", json={"session": session})
    assert listed.status_code == 200
    assert listed.json()["projects"] == []


def test_a_revoked_link_closes_the_session_too():
    code = invite()
    session = claim(code)
    assert core._web_identity_chat_id(session)
    client.post("/access/admin/demo/revoke", json={"key": "kluch", "code": code})
    assert core._web_identity_chat_id(session) == 0
    refused = client.post("/demo/claim", json={"code": code})
    assert refused.status_code == 410 and "отозвана" in refused.json()["detail"]
    assert client.post("/access/me", json={"session": session}).json()["signed_in"] is False


def test_demo_payment_shows_the_form_without_charging():
    session = claim(invite())
    answer = client.post("/payments/create", json={"session": session, "kind": "plot",
                                                   "cadastral": ["50:20:0010101:1"],
                                                   "email": "check@yookassa.ru"})
    assert answer.status_code == 200, answer.text
    data = answer.json()
    assert data["preview"] is True and "деньги не списываются" in data["message"]
    assert "10 000 ₽" in data["message"]


def test_with_test_keys_the_demo_pays_in_the_test_shop(monkeypatch):
    monkeypatch.setenv("YOOKASSA_TEST_SHOP_ID", "test-shop")
    monkeypatch.setenv("YOOKASSA_TEST_SECRET_KEY", "test-secret")
    calls: list[tuple] = []

    def fake_call(method, path, body=None, idempotence_key="", test=False):
        calls.append((method, test, body))
        return {"id": "2f6c1a2b-000f-5000-8000-1a2b3c4d5e6f", "status": "pending",
                "confirmation": {"confirmation_url": "https://yoomoney.ru/test"}}

    monkeypatch.setattr(core, "_yookassa_call", fake_call)
    session = claim(invite())
    answer = client.post("/payments/create", json={"session": session, "kind": "subscription",
                                                   "email": "check@yookassa.ru"})
    assert answer.status_code == 200, answer.text
    assert calls and calls[0][1] is True, "демо платит только тестовым магазином"
    assert calls[0][2]["metadata"]["demo"] == "1"


def test_a_test_shop_notification_is_read_in_the_test_shop(monkeypatch):
    """Уведомление с `test: true` перечитывается ключами тестового магазина —
    даже когда боевых ключей на сервере ещё нет — и открывает демо-доступ."""
    monkeypatch.setenv("YOOKASSA_TEST_SHOP_ID", "test-shop")
    monkeypatch.setenv("YOOKASSA_TEST_SECRET_KEY", "test-secret")
    monkeypatch.delenv("YOOKASSA_SHOP_ID", raising=False)
    monkeypatch.delenv("YOOKASSA_SECRET_KEY", raising=False)
    session = claim(invite())
    chat = core._web_identity_chat_id(session)
    pay_id = "2f6c1a2b-000f-5000-8000-1a2b3c4d5e6f"
    calls: list[tuple] = []

    def fake_call(method, path, body=None, idempotence_key="", test=False):
        calls.append((method, path, test))
        return {"id": pay_id, "status": "succeeded", "paid": True, "test": True,
                "amount": {"value": "100000.00", "currency": "RUB"},
                "metadata": {"chat": str(chat), "kind": "subscription", "days": "30",
                             "price": "100000", "demo": "1"}}

    monkeypatch.setattr(core, "_yookassa_call", fake_call)
    answer = TestClient(core.app, client=("185.71.76.5", 50000)).post(
        "/payments/yookassa/webhook",
        json={"type": "notification", "event": "payment.succeeded",
              "object": {"id": pay_id, "status": "succeeded", "paid": True, "test": True}})
    assert answer.status_code == 200, answer.text
    assert answer.json()["granted"] is True
    assert calls == [("GET", f"/payments/{pay_id}", True)], "перечитан не в тестовом магазине"
    assert core.access_status(chat)["subscription_active"]


def test_a_test_payment_never_opens_a_real_client():
    paid = {"id": "x", "status": "succeeded", "paid": True,
            "amount": {"value": "100000.00", "currency": "RUB"},
            "metadata": {"chat": "4242", "kind": "subscription", "days": "30",
                         "price": "100000", "demo": "1"}}
    result = core.payment_apply(paid)
    assert result["granted"] is False and "демо" in result["reason"]
    assert not core.access_status(4242)["subscription_active"]


@pytest.mark.parametrize("path", ["/monitor/report", "/monitor/legal", "/monitor/notes",
                                  "/monitor/budget", "/monitor/report/projects", "/monitor/merge"])
def test_a_demo_link_without_the_section_does_not_see_the_team_data(path, monkeypatch):
    session = claim(invite())
    chat = core._web_identity_chat_id(session)
    # Даже ошибочно вписанный в команду демо-номер команды не открывает.
    monkeypatch.setenv("DEVELOPAID_TEAM_IDS", str(chat))
    answer = TestClient(core.app, raise_server_exceptions=False).post(path, json={
        "project": "проверка", "session": session, "sources": [], "target": "проверка",
        "source": "проверка", "taken_at": "2026-10-22", "content_base64": ""})
    assert answer.status_code == 403, answer.text
    detail = answer.json()["detail"]
    # Монитор и сводка — только по ключу администратора (02.11.2026).
    assert core.ADMIN_KEY_ONLY_DENIED in detail, detail


# --- на отрисованной странице -----------------------------------------------------

def test_the_admin_copies_the_demo_link_with_one_button():
    """Адрес на странице один, кнопка кладёт его в буфер целиком."""
    pytest.importorskip("playwright.sync_api")
    from playwright.sync_api import sync_playwright

    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import browser

    admin = core._telegram_session(OWNER, [])
    path = browser.chromium_or_skip()
    with browser.serve(core.app, 18976) as base, sync_playwright() as pw:
        with pw.chromium.launch(executable_path=str(path)) as engine:
            context = engine.new_context(viewport={"width": 390, "height": 844})
            context.grant_permissions(["clipboard-read", "clipboard-write"], origin=base)
            page = context.new_page()
            page.add_init_script(
                f"localStorage.setItem('developaid_web_session', {json.dumps(admin)})")
            page.goto(base, wait_until="networkidle")
            page.click("#tariffsButton")
            page.click("#cabTabAdmin")
            page.fill("#demoInviteNote", "ЮKassa")
            page.wait_for_selector("#demoInviteBlocks .demo-block")
            page.check("#demoBlockAll")
            page.select_option('#demoInviteProject', 'проверка')
            page.click("#demoInviteDays button:has-text('5 дней')")
            page.wait_for_selector("#demoInviteList button:has-text('Скопировать')")
            expected = f"{base}/demo/" + client.post(
                "/access/admin/demo/list", json={"key": "kluch"}).json()["invites"][0]["code"]
            text = page.inner_text("#accessAdminBox")
            assert text.count("/demo/") == 1, "адрес показан дважды"
            assert "Скопировать" in page.inner_text("#demoInviteStatus")
            page.click("#demoInviteList button:has-text('Скопировать')")
            page.wait_for_function(
                "document.querySelector('#demoInviteList button').textContent === 'Скопировано'")
            assert page.evaluate("navigator.clipboard.readText()") == expected
            page.close()


def test_the_demo_link_leads_into_the_cabinet_in_a_browser():
    pytest.importorskip("playwright.sync_api")
    from playwright.sync_api import sync_playwright

    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import browser

    code = invite()
    path = browser.chromium_or_skip()
    errors: list[str] = []
    with browser.serve(core.app, 18973) as base, sync_playwright() as pw:
        with pw.chromium.launch(executable_path=str(path)) as engine:
            page = engine.new_page(viewport={"width": 1280, "height": 900})
            page.on("pageerror", lambda exc: errors.append(str(exc)))
            # Публичные страницы — без входа, с подвалом.
            page.goto(f"{base}/tariffs")
            assert "Тарифы DevelopAid" in page.inner_text("h1")
            assert page.locator("footer a[href='/contacts']").count() == 1
            page.goto(f"{base}/demo/{code}")
            assert "вход через Telegram" in page.inner_text("body").replace("«Войти через Telegram»", "вход через Telegram")
            page.click("#demoEnter")
            page.wait_for_function(
                "document.getElementById('tariffsBox') && "
                "document.getElementById('tariffsBox').textContent.includes('Это демо-доступ')",
                timeout=60_000)
            assert page.locator("#projectsDialog").is_visible()
            assert not page.locator("#accessAdminBox").is_visible()
            page.fill("#payEmail", "check@yookassa.ru")
            page.check("#payKindSubscription")
            page.click("button:has-text('Оформить подписку')")
            page.wait_for_function(
                "document.getElementById('payStatus').textContent.includes('деньги не списываются')")
            page.close()
    assert not errors, errors
