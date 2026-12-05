"""Separate, persistent access to executive results. Never an editor identity."""
from __future__ import annotations

import hashlib
import hmac
import json
import os
from pathlib import Path
import re
import secrets
import time

from agent_access import write_json
from site_chat_access import locked

COOKIE = 'developaid_reports_view'
SCOPE = 'reports:read'
SESSION_SECONDS = 8 * 60 * 60
ITERATIONS = 600_000
TOKEN = re.compile(r'^[A-Za-z0-9_-]{43}$')
HEX32 = re.compile(r'^[a-f0-9]{32}$')
HEX64 = re.compile(r'^[a-f0-9]{64}$')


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


def _config(root: Path) -> dict:
    value = _read(root / 'access.json')
    if (value.get('version') != 1 or value.get('iterations') != ITERATIONS
            or not HEX32.fullmatch(str(value.get('generation', '')))
            or not HEX64.fullmatch(str(value.get('salt', '')))
            or not HEX64.fullmatch(str(value.get('password_hash', '')))):
        return {}
    return value


def configured(root: Path | None = None) -> bool:
    return bool(_config(root or directory()))


def _prepare(root: Path) -> None:
    root.mkdir(parents=True, exist_ok=True, mode=0o700)


def password_bytes(password, *, new: bool = False) -> bytes:
    status, code, detail = ((422, 'password_invalid', 'Задайте отдельный пароль длиной от 12 до 256 символов.')
                            if new else (401, 'unauthorized', 'Пароль не подошёл.'))
    if type(password) is not str or not (12 if new else 1) <= len(password) <= 256:
        raise AccessProblem(status, code, detail)
    try:
        return password.encode('utf-8')
    except UnicodeError:
        raise AccessProblem(status, code, detail) from None


def configure(password: str, root: Path | None = None) -> None:
    """The caller must first admit the current administrator, including setup."""
    encoded = password_bytes(password, new=True)
    root = root or directory()
    _prepare(root)
    salt = secrets.token_bytes(32)
    digest = hashlib.pbkdf2_hmac('sha256', encoded, salt, ITERATIONS).hex()
    with locked(root / 'access.json'):
        write_json(root / 'access.json', {'version': 1, 'iterations': ITERATIONS,
                   'salt': salt.hex(), 'password_hash': digest,
                   'generation': secrets.token_hex(16)})


def rate_limit(client: str, root: Path | None = None) -> None:
    """One bounded admission ledger shared by every worker; no credentials/IPs."""
    root = root or directory()
    _prepare(root)
    now = time.time()
    key = hashlib.sha256(client.encode()).hexdigest()
    with locked(root / 'attempts.json'):
        attempts = _read(root / 'attempts.json')
        stored = attempts.get('rows', [])
        if not isinstance(stored, list):
            stored = []
        rows = [r for r in stored
                if isinstance(r, list) and len(r) == 2 and isinstance(r[1], (int, float))
                and now - 300 < r[1] <= now]
        if len(rows) >= 100 or sum(r[0] == key for r in rows) >= 20:
            raise AccessProblem(429, 'rate_limited', 'Слишком много попыток входа. Повторите через пять минут.')
        rows.append([key, now])
        write_json(root / 'attempts.json', {'rows': rows})


def login(password: str, client: str, root: Path | None = None) -> tuple[str, int]:
    root = root or directory()
    rate_limit(client, root)
    with locked(root / 'access.json'):
        config = _config(root)
        if not config:
            raise AccessProblem(503, 'not_configured', 'Пароль просмотра пока не задан. Попросите администратора настроить доступ.')
        encoded = password_bytes(password)
        digest = hashlib.pbkdf2_hmac('sha256', encoded, bytes.fromhex(config['salt']), ITERATIONS).hex()
        if not hmac.compare_digest(digest, config['password_hash']):
            raise AccessProblem(401, 'unauthorized', 'Пароль не подошёл.')
        cookie = secrets.token_urlsafe(32)
        expires = int(time.time()) + SESSION_SECONDS
        sessions = root / 'sessions'
        sessions.mkdir(exist_ok=True, mode=0o700)
        name = hashlib.sha256(cookie.encode()).hexdigest()
        write_json(sessions / (name + '.json'), {'scope': SCOPE, 'generation': config['generation'], 'expires': expires})
        # Retention is bounded; expiry is still checked on every request.
        for path in list(sessions.glob('*.json'))[:2000]:
            record = _read(path)
            if not isinstance(record.get('expires'), int) or record['expires'] <= time.time():
                path.unlink(missing_ok=True)
        return cookie, expires


def require(cookie: str, root: Path | None = None) -> dict:
    root = root or directory()
    config = _config(root)
    if not config:
        raise AccessProblem(503, 'not_configured', 'Пароль просмотра пока не задан. Попросите администратора настроить доступ.')
    if type(cookie) is not str or not TOKEN.fullmatch(cookie):
        raise AccessProblem(401, 'unauthorized', 'Введите пароль просмотра.')
    name = hashlib.sha256(cookie.encode()).hexdigest()
    record = _read(root / 'sessions' / (name + '.json'))
    if (record.get('scope') != SCOPE or record.get('generation') != config['generation']
            or type(record.get('expires')) is not int or record['expires'] <= time.time()):
        raise AccessProblem(401, 'unauthorized', 'Сеанс завершён. Введите пароль просмотра снова.')
    return {'owner': hashlib.sha256((SCOPE + ':' + name + ':' + config['generation']).encode()).hexdigest(),
            'expires_at': record['expires'], 'generation': config['generation']}


def logout(cookie: str, root: Path | None = None) -> None:
    if type(cookie) is str and TOKEN.fullmatch(cookie):
        name = hashlib.sha256(cookie.encode()).hexdigest()
        ((root or directory()) / 'sessions' / (name + '.json')).unlink(missing_ok=True)
