"""Personal Telegram identity and separately revocable reports-only access."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import time

from agent_access import write_json
from site_chat_access import locked

COOKIE = 'developaid_reports_view'
CHALLENGE_COOKIE = 'developaid_reports_login'
SCOPE = 'reports:read'
IDENTITY_SCOPE = 'reports:identity'
SESSION_SECONDS = 30 * 86400
TOKEN = re.compile(r'^[A-Za-z0-9_-]{43}$')
HEX32 = re.compile(r'^[a-f0-9]{32}$')
CODE = re.compile(r'^[a-f0-9]{12}$')


class AccessProblem(Exception):
    def __init__(self, status: int, code: str, detail: str):
        self.status, self.code, self.detail = status, code, detail
        super().__init__(detail)


def directory() -> Path:
    return Path(os.getenv('DEVELOPAID_REPORTS_DIR') or
                str(Path(os.getenv('DEVELOPAID_DATA_DIR') or os.getenv('DATA_DIR') or 'data') / 'reports'))


def _read(path: Path) -> dict:
    try:
        value = json.loads(path.read_text(encoding='utf-8'))
        return value if isinstance(value, dict) else {}
    except (OSError, ValueError):
        return {}


def _prepare(path: Path):
    path.mkdir(parents=True, exist_ok=True, mode=0o700)


def is_personal_account(chat) -> bool:
    return type(chat) is int and 0 < chat < 2**63


def _chat(chat):
    if not is_personal_account(chat):
        raise AccessProblem(422, 'account_invalid', 'Выберите подтверждённый Telegram-аккаунт.')
    return chat


def _person_path(chat, root):
    return root / 'people' / (str(_chat(chat)) + '.json')


def _person(chat, root):
    value = _read(_person_path(chat, root))
    if (value.get('version') != 1 or value.get('chat') != chat
            or type(value.get('allowed')) is not bool
            or not HEX32.fullmatch(str(value.get('generation', '')))):
        return {}
    return value


def account_permission(chat: int, root: Path | None = None):
    value = _person(_chat(chat), root or directory())
    return {'allowed': value.get('allowed') is True, 'updated_at': value.get('updated_at')}


def selected_project(chat: int, root: Path | None = None):
    value = _person(_chat(chat), root or directory()).get('selected_project')
    return value if type(value) is str and len(value) <= 200 else ''


def remember_project(identity: dict, project: str, root: Path | None = None):
    """An account preference, separate from project data and grant generation."""
    if type(project) is not str or not project or len(project) > 200:
        raise AccessProblem(422, 'project_invalid', 'Выберите проект.')
    root = root or directory()
    path = _person_path(identity['chat'], root)
    with locked(path):
        value = _person(identity['chat'], root)
        if not value.get('allowed') or value.get('generation') != identity['generation']:
            raise AccessProblem(401, 'access_revoked', 'Доступ к приложению отозван.')
        if value.get('selected_project') != project:
            value['selected_project'] = project
            write_json(path, value)


def _ensure_person(chat, root):
    path = _person_path(chat, root)
    _prepare(path.parent)
    with locked(path):
        value = _person(chat, root)
        if not value:
            value = {'version': 1, 'chat': chat, 'allowed': False,
                     'generation': secrets.token_hex(16), 'created_at': int(time.time())}
            write_json(path, value)
        return value


def set_account_permission(chat: int, allowed: bool, *, by: int, root: Path | None = None):
    """The native administrator gate and known-user check belong to the caller."""
    chat = _chat(chat)
    if type(allowed) is not bool or type(by) is not int:
        raise AccessProblem(422, 'permission_invalid', 'Укажите право просмотра для выбранного аккаунта.')
    root = root or directory()
    _ensure_person(chat, root)
    path = _person_path(chat, root)
    with locked(path):
        value = _person(chat, root)
        if not value:
            raise AccessProblem(503, 'access_unavailable', 'Не удалось прочитать права аккаунта.')
        if value['allowed'] != allowed:
            if not allowed:
                value['generation'] = secrets.token_hex(16)
            value.update(allowed=allowed, updated_at=int(time.time()), updated_by=by)
            write_json(path, value)
    return account_permission(chat, root)


def rate_limit(client: str, root: Path | None = None):
    root = root or directory()
    _prepare(root)
    now = time.time()
    key = hashlib.sha256(client.encode()).hexdigest()
    with locked(root / 'attempts.json'):
        stored = _read(root / 'attempts.json').get('rows', [])
        rows = [r for r in stored if isinstance(r, list) and len(r) == 2
                and isinstance(r[1], (int, float)) and now - 300 < r[1] <= now] if isinstance(stored, list) else []
        if len(rows) >= 100 or sum(r[0] == key for r in rows) >= 20:
            raise AccessProblem(429, 'rate_limited', 'Слишком много попыток. Повторите через пять минут.')
        rows.append([key, now])
        write_json(root / 'attempts.json', {'rows': rows})


def issue_session(chat: int, root: Path | None = None):
    """Only a consumed, browser-bound native Telegram confirmation calls this."""
    chat = _chat(chat)
    root = root or directory()
    person = _ensure_person(chat, root)
    cookie = secrets.token_urlsafe(32)
    expires = int(time.time()) + SESSION_SECONDS
    name = hashlib.sha256(cookie.encode()).hexdigest()
    folder = root / 'sessions'
    _prepare(folder)
    write_json(folder / (name + '.json'), {'version': 2, 'scope': IDENTITY_SCOPE,
               'chat': chat, 'generation': person['generation'], 'expires': expires})
    for path in list(folder.glob('*.json'))[:2000]:
        record = _read(path)
        if type(record.get('expires')) is not int or record['expires'] <= time.time():
            path.unlink(missing_ok=True)
    return cookie, expires


def identity(cookie: str, root: Path | None = None):
    root = root or directory()
    if type(cookie) is not str or not TOKEN.fullmatch(cookie):
        raise AccessProblem(401, 'unauthorized', 'Войдите через Telegram.')
    name = hashlib.sha256(cookie.encode()).hexdigest()
    record = _read(root / 'sessions' / (name + '.json'))
    if (record.get('version') != 2 or record.get('scope') != IDENTITY_SCOPE
            or type(record.get('chat')) is not int or not 0 < record['chat'] < 2**63
            or type(record.get('expires')) is not int or record['expires'] <= time.time()):
        raise AccessProblem(401, 'unauthorized', 'Сеанс завершён. Войдите через Telegram снова.')
    person = _person(record['chat'], root)
    if not person or record.get('generation') != person.get('generation'):
        raise AccessProblem(401, 'access_revoked', 'Доступ к приложению отозван. Войдите заново после разрешения администратора.')
    return {'chat': record['chat'], 'allowed': person['allowed'], 'expires_at': record['expires'],
            'generation': person['generation'],
            'owner': hashlib.sha256((SCOPE + ':' + name + ':' + str(record['chat']) + ':' + person['generation']).encode()).hexdigest()}


def require(cookie: str, root: Path | None = None):
    value = identity(cookie, root)
    if not value['allowed']:
        raise AccessProblem(403, 'access_denied', 'Аккаунт подтверждён. Администратор ещё не выдал доступ к отчётам.')
    return value


def logout(cookie: str, root: Path | None = None):
    if type(cookie) is str and TOKEN.fullmatch(cookie):
        name = hashlib.sha256(cookie.encode()).hexdigest()
        ((root or directory()) / 'sessions' / (name + '.json')).unlink(missing_ok=True)


def _challenge_path(proof, root):
    if type(proof) is not str or not TOKEN.fullmatch(proof):
        raise AccessProblem(404, 'login_missing', 'Начните вход через Telegram.')
    return root / 'login' / (hashlib.sha256(proof.encode()).hexdigest() + '.json')


def pending(proof, root: Path | None = None):
    root = root or directory()
    value = _read(_challenge_path(proof, root))
    if (not CODE.fullmatch(str(value.get('code', ''))) or type(value.get('expires')) is not int
            or value.get('consumed')):
        raise AccessProblem(404, 'login_missing', 'Начните вход через Telegram.')
    if value['expires'] <= time.time():
        raise AccessProblem(410, 'login_expired', 'Время подтверждения истекло. Начните вход заново.')
    return value


def start(core, client: str, root: Path | None = None):
    root = root or directory()
    rate_limit('telegram:' + client, root)
    proof = secrets.token_urlsafe(32)
    digest = hashlib.sha256(proof.encode()).hexdigest()
    data = core._reports_login_start(digest)
    value = {key: data[key] for key in ('code', 'link', 'display_code', 'ttl_seconds')}
    if not CODE.fullmatch(str(value['code'])) or type(value['ttl_seconds']) is not int or not 1 <= value['ttl_seconds'] <= 300:
        raise AccessProblem(503, 'login_unavailable', 'Вход через Telegram временно недоступен.')
    value['expires'] = int(time.time()) + value['ttl_seconds']
    path = _challenge_path(proof, root)
    _prepare(path.parent)
    with locked(root / 'login-state.json'):
        write_json(path, value)
        for old in list(path.parent.glob('*.json'))[:1000]:
            record = _read(old)
            expires = record.get('retain_until', record.get('expires'))
            if type(expires) is not int or expires <= time.time():
                if CODE.fullmatch(str(record.get('code', ''))):
                    core._reports_login_cancel(record['code'], old.stem)
                old.unlink(missing_ok=True)
    return proof, value


def cancel(core, proof, root: Path | None = None):
    root = root or directory()
    try:
        path = _challenge_path(proof, root)
        if not path.is_file():
            return
        with locked(root / 'login-state.json'):
            value = _read(path)
            # Keep a consumed receipt until the identity cookie expires. A
            # late claim response must never undo a completed logout/cancel.
            issued = value.get('issued_session_sha256')
            if type(issued) is str and re.fullmatch('[a-f0-9]{64}', issued):
                (root / 'sessions' / (issued + '.json')).unlink(missing_ok=True)
            if CODE.fullmatch(str(value.get('code', ''))):
                core._reports_login_cancel(value['code'], hashlib.sha256(proof.encode()).hexdigest())
            path.unlink(missing_ok=True)
    except AccessProblem:
        pass


def claim(core, proof, root: Path | None = None):
    root = root or directory()
    path = _challenge_path(proof, root)
    if not path.is_file():
        raise AccessProblem(404, 'login_missing', 'Начните вход через Telegram.')
    with locked(root / 'login-state.json'):
        value = pending(proof, root)
        confirmed = core._reports_login_claim(value['code'], hashlib.sha256(proof.encode()).hexdigest())
        if not confirmed.get('ready'):
            return {'ready': False}, None
        chat = _chat(confirmed.get('chat_id'))
        cookie, expires = issue_session(chat, root)
        write_json(path, dict(value, consumed=True, retain_until=expires,
                   issued_session_sha256=hashlib.sha256(cookie.encode()).hexdigest()))
        return {'ready': True, 'authorized': account_permission(chat, root)['allowed'],
                'expires_at': expires}, cookie
