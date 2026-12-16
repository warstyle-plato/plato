"""Private, disk-backed management-report jobs shared by application workers.

The caller authenticates every admission/poll and supplies an opaque owner
binding. Tickets are identifiers, never access credentials. No request key,
session or exception detail is persisted in job metadata. An opt-in server
context may bind a resolved source namespace and generation; it contains no
request credentials or uploaded bytes.
"""
from __future__ import annotations

import contextlib
import base64
import gzip
import hashlib
import hmac
import json
import logging
import os
import re
import secrets
import tempfile
import threading
import time
from pathlib import Path
from typing import Callable

TICKET = re.compile(r"^[0-9a-f]{32}$")
TTL_SECONDS = 3600
MAX_ACTIVE = 2
MAX_RETAINED = 64
MAX_RESULT_BYTES = 16 * 1024 * 1024
MAX_EXTENDED_RESULT_BYTES = 64 * 1024 * 1024
RESULT_PART_BYTES = 256 * 1024
FAILURE_CODES = frozenset({"builder_failed", "serialization_failed", "result_too_large",
                           "storage_failed", "interrupted", "source_changed", "calculation_changed"})
FAILED = "Не удалось собрать сводку. Повторите запрос."
SOURCE_CHANGED_DETAIL = ("Состав архивов изменился. Обновите данные проекта; "
                         "повторная загрузка файлов не требуется.")
CALCULATION_CHANGED_DETAIL = ("Расчёт договоров обновлён. Нажмите «Обновить договоры» "
                              "и откройте карточку снова. Загруженные файлы сохранены.")
RESULT_REVISION = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9_.:-]{0,127}$")
MISSING = "Сборка сводки не найдена или срок её хранения истёк. Запросите сводку снова."


class JobProblem(Exception):
    def __init__(self, status: int, detail: str, *, code: str = ""):
        super().__init__(detail)
        self.status, self.detail = status, detail
        self.code = code if code in FAILURE_CODES else ""


def _claim(handle, *, wait: bool = True):
    # Keep ordinary imports usable by the Windows client. The production job
    # service requires POSIX locks; unavailable platforms fail closed on use.
    try:
        import fcntl
    except ImportError:
        raise JobProblem(503, "Фоновая сборка сводки недоступна в этой среде.") from None
    fcntl.flock(handle, fcntl.LOCK_EX | (0 if wait else fcntl.LOCK_NB))


def owner_binding(secret: str, session: str, profile: str) -> str:
    """A rotation invalidates both admission rights and old job ownership."""
    if not secret:
        raise JobProblem(403, "Доступ к сводке закрыт.")
    value = json.dumps(["management-report-v1", session, profile], ensure_ascii=False)
    return hmac.new(secret.encode(), value.encode(), hashlib.sha256).hexdigest()


class Store:
    def __init__(self, root: Path, *, context_validator: Callable[[dict | None], None] | None = None,
                 max_active: int | None = None, max_retained: int | None = None):
        self.root = root
        self.context_validator = context_validator
        self._max_active = max_active
        self._max_retained = max_retained
        if (type(self.max_active) is not int or not 1 <= self.max_active <= MAX_ACTIVE
                or type(self.max_retained) is not int or not 1 <= self.max_retained <= MAX_RETAINED):
            raise ValueError('invalid server job capacity')

    @property
    def max_active(self) -> int:
        # Legacy stores keep reading the current server policy at admission.
        # Only an explicitly supplied per-store policy freezes this limit.
        return MAX_ACTIVE if self._max_active is None else self._max_active

    @property
    def max_retained(self) -> int:
        return MAX_RETAINED if self._max_retained is None else self._max_retained

    def _path(self, ticket: str, suffix: str) -> Path:
        if not TICKET.fullmatch(ticket):
            raise JobProblem(404, MISSING)
        path = (self.root / f"{ticket}.{suffix}").resolve()
        if path.parent != self.root.resolve():
            raise JobProblem(404, MISSING)
        return path

    def _open_lock(self, path: Path):
        fd = os.open(path, os.O_RDWR | os.O_CREAT, 0o600)
        return os.fdopen(fd, "a+b")

    @contextlib.contextmanager
    def _locked(self):
        self.root.mkdir(parents=True, exist_ok=True, mode=0o700)
        with self._open_lock(self.root / ".lock") as handle:
            _claim(handle)
            yield

    def _write(self, path: Path, data: bytes):
        fd, temp = tempfile.mkstemp(prefix=".write-", dir=self.root)
        try:
            with os.fdopen(fd, "wb") as handle:
                handle.write(data)
            os.replace(temp, path)
        finally:
            Path(temp).unlink(missing_ok=True)

    def _meta(self, ticket: str) -> dict | None:
        try:
            return json.loads(self._path(ticket, "json").read_text())
        except FileNotFoundError:
            return None

    def _save(self, meta: dict):
        self._write(self._path(meta["ticket"], "json"), json.dumps(meta).encode())

    def _busy(self, ticket: str) -> bool:
        with self._open_lock(self._path(ticket, "run")) as handle:
            try:
                _claim(handle, wait=False)
            except BlockingIOError:
                return True
        return False

    def _entries(self) -> list[dict]:
        entries = []
        for path in self.root.glob("*.json"):
            if not TICKET.fullmatch(path.stem):
                continue
            meta = self._meta(path.stem)
            if meta is not None:
                entries.append(meta)
        return entries

    def _delete(self, meta: dict):
        for suffix in ("json", "result", "gzip", "run"):
            self._path(meta["ticket"], suffix).unlink(missing_ok=True)

    def _sweep(self, now: float) -> list[dict]:
        for path in self.root.iterdir():
            # Interrupted atomic writes have no manifest; expire their private
            # bytes too. A live writer/claim is never collected.
            if now - path.stat().st_mtime <= TTL_SECONDS:
                continue
            if path.name.startswith(".write-"):
                path.unlink(missing_ok=True)
            elif (path.suffix in (".run", ".result", ".gzip") and TICKET.fullmatch(path.stem)
                  and self._meta(path.stem) is None and not self._busy(path.stem)):
                path.unlink(missing_ok=True)
        kept = []
        for meta in self._entries():
            if now - meta["created"] > TTL_SECONDS and not self._busy(meta["ticket"]):
                self._delete(meta)
            else:
                kept.append(meta)
        # Active workers retain their lock/slot, even after the response TTL.
        # Never delete a lock held by another process and create a second inode.
        for meta in sorted(kept, key=lambda item: item["created"]):
            if len(kept) < self.max_retained:
                break
            if not self._busy(meta["ticket"]):
                self._delete(meta)
                kept.remove(meta)
        return kept

    def _state(self, meta: dict, *, include_result: bool = True, compact_bytes: bytes | None = None) -> dict:
        if self.context_validator is not None:
            self.context_validator(meta.get("context"))
        ticket = meta["ticket"]
        import developaid_contract_document_delivery as delivery
        docs = meta.get('profile') == delivery.PROFILE
        if docs and meta.get('result_revision') != delivery.current_revision():
            raise JobProblem(409, CALCULATION_CHANGED_DETAIL, code='calculation_changed')
        if docs or 'delivery_purpose' in meta or 'document_delivery' in meta:
            try:
                delivery.check_policy(meta, done=meta.get('state') == 'done')
            except (ValueError, TypeError):
                raise JobProblem(500, FAILED, code='storage_failed') from None
        import developaid_contract_wire as wire
        if (meta.get('profile') == wire.PROFILE or meta.get('result_codec')) and (
                meta.get('profile') != wire.PROFILE or meta.get('result_codec') != wire.FORMAT):
            raise JobProblem(500, FAILED, code="storage_failed")
        extended = meta.get("result_limit_bytes", MAX_RESULT_BYTES) > MAX_RESULT_BYTES
        if time.time() - meta["created"] > TTL_SECONDS:
            raise JobProblem(404, MISSING)
        if meta["state"] == "done":
            if not include_result:
                return {"pending": False, "ticket": ticket, "result_ready": True}
            try:
                if meta.get('result_codec') or docs:
                    bound = delivery.MAX_JSON_BYTES if docs else wire.MAX_PACKED_BYTES
                    if type(compact_bytes) is not bytes or not 0 < len(compact_bytes) <= bound:
                        raise ValueError('unbound compact result bytes')
                    result = json.loads(compact_bytes)
                else:
                    result = json.loads(self._path(ticket, "result").read_text())
            except (OSError, ValueError):
                if extended:
                    raise JobProblem(500, FAILED, code="storage_failed") from None
                raise
            if meta.get('result_codec'):
                import developaid_contract_wire as wire
                try:
                    if meta['result_codec'] != wire.FORMAT or meta['profile'] != wire.PROFILE:
                        raise ValueError('invalid compact profile')
                    result = wire.check_result(wire.unpack(result))
                except (ValueError, TypeError, RecursionError, OverflowError):
                    raise JobProblem(500, FAILED, code="storage_failed") from None
            if docs:
                try:
                    delivery.check_metadata_result(meta['document_delivery'], result)
                except (ValueError, TypeError):
                    raise JobProblem(500, FAILED, code='storage_failed') from None
            if self.context_validator is not None:
                self.context_validator(meta.get("context"))
            return {"pending": False, "ticket": ticket, **result}
        if meta["state"] == "error" or not self._busy(ticket):
            code = meta.get("failure_code", "interrupted") if extended else ""
            raise JobProblem(500, FAILED, code=code)
        return {"pending": True, "ticket": ticket,
                "detail": "Собираю сводку. Можно оставить страницу открытой."}

    def poll(self, ticket: str, owner: str, profile: str, *, required_result_sha256: str = "",
             _document_metadata: bool = False) -> dict:
        if type(required_result_sha256) is not str or (required_result_sha256 and not re.fullmatch('[a-f0-9]{64}',required_result_sha256)):
            raise ValueError('invalid required result digest')
        import developaid_contract_document_delivery as delivery
        if _document_metadata and profile != delivery.PROFILE:
            raise ValueError('document metadata requires reserved profile')
        with self._locked():
            meta = self._meta(ticket)
            if meta is None or not hmac.compare_digest(meta["owner"], owner) or meta["profile"] != profile:
                raise JobProblem(404, MISSING)
            if required_result_sha256 and meta.get('result_sha256') != required_result_sha256:
                raise JobProblem(409, CALCULATION_CHANGED_DETAIL, code='calculation_changed')
            docs = profile == delivery.PROFILE
            if (not meta.get('result_codec') and not docs) or meta.get('state') != 'done':
                state = self._state(meta)
                return (state, None) if _document_metadata else state
            # Capture the artifact under the SAME owner/profile lock. Retention
            # may unlink a completed ticket and another owner may reuse its id;
            # reopening by path after unlocking would read the wrong artifact.
            import developaid_contract_wire as wire
            self._state(meta, include_result=False)
            bound = delivery.MAX_JSON_BYTES if docs else wire.MAX_PACKED_BYTES
            try:
                with self._path(ticket, "result").open('rb') as handle:
                    size = os.fstat(handle.fileno()).st_size
                    if not 0 < size <= bound or docs and size != meta['result_bytes']:
                        raise ValueError('invalid compact result size')
                    captured = handle.read(bound+1)
                if (not 0 < len(captured) <= bound or
                        not re.fullmatch('[a-f0-9]{64}',str(meta.get('result_sha256')or'')) or
                        not hmac.compare_digest(hashlib.sha256(captured).hexdigest(),meta['result_sha256'])):
                    raise ValueError('invalid compact result artifact')
            except (OSError, ValueError):
                raise JobProblem(500, FAILED, code="storage_failed") from None
            completed = dict(meta)
        # Only decoding is outside the lock. _state validates current source
        # context before and after restoring these owner-bound captured bytes.
        state = self._state(completed, compact_bytes=captured)
        return (state, completed['document_delivery']) if _document_metadata else state

    def poll_document(self, ticket: str, owner: str, *, required_result_sha256: str = ""):
        """Capture the native card and its producer seal under one ownership lock."""
        import developaid_contract_document_delivery as delivery
        return self.poll(ticket, owner, delivery.PROFILE,
                         required_result_sha256=required_result_sha256, _document_metadata=True)

    def context(self, ticket: str, owner: str, profile: str) -> dict | None:
        """Capture small owner-bound server context; no full result decoding."""
        with self._locked():
            meta = self._meta(ticket)
            if meta is None or not hmac.compare_digest(meta['owner'], owner) or meta['profile'] != profile:
                raise JobProblem(404, MISSING)
            # Capture even a failed job's small context: the outer caller must
            # validate Source BEFORE choosing source_changed vs builder failure.
            # No live Source validator or whole result work runs under this lock.
            if time.time() - meta['created'] > TTL_SECONDS:
                raise JobProblem(404, MISSING)
            return meta.get('context')

    def poll_part(self, ticket: str, owner: str, profile: str, offset: int = 0, *,
                  accept_gzip: bool = False, required_result_revision: str = "") -> dict:
        """Read an immutable result in bounded pieces, authenticating each read.

        No JSON decoding or full-file read is needed while holding the shared
        job lock. Retrying the same offset never runs the builder again.
        """
        if type(offset) is not int or not 0 <= offset <= MAX_EXTENDED_RESULT_BYTES:
            raise JobProblem(400, "Неверная часть результата.")
        if type(required_result_revision) is not str or (required_result_revision and
                not RESULT_REVISION.fullmatch(required_result_revision)):
            raise ValueError("invalid required result revision")
        with self._locked():
            meta = self._meta(ticket)
            if meta is None or not hmac.compare_digest(meta["owner"], owner) or meta["profile"] != profile:
                raise JobProblem(404, MISSING)
            # The producer binds this small policy before persistence. Check it
            # on EVERY piece, including a direct middle-piece request, without
            # decoding a potentially 64 MiB DTO or changing old job metadata.
            if required_result_revision and meta.get("result_revision") != required_result_revision:
                raise JobProblem(409, CALCULATION_CHANGED_DETAIL, code="calculation_changed")
            import developaid_contract_wire as wire
            if ((profile == wire.PROFILE) != (meta.get('result_codec') == wire.FORMAT)):
                raise JobProblem(500, FAILED, code="storage_failed")
            state = self._state(meta, include_result=False)
            if state["pending"]:
                return state
            if meta.get('result_codec') and not re.fullmatch('[a-f0-9]{64}',str(meta.get('result_sha256')or'')):
                raise JobProblem(500, FAILED, code='storage_failed')
            import developaid_contract_document_delivery as delivery
            docs = profile == delivery.PROFILE
            if docs and (type(accept_gzip) is not bool or offset >= delivery.MAX_JSON_BYTES):
                raise JobProblem(400, "Неверная часть результата.")
            part_bytes = delivery.PART_BYTES if docs else RESULT_PART_BYTES
            compressed = accept_gzip and meta.get("gzip_result") is True
            try:
                with self._path(ticket, "gzip" if compressed else "result").open("rb") as handle:
                    size = os.fstat(handle.fileno()).st_size
                    if (not 0 < size <= meta.get("result_limit_bytes", MAX_RESULT_BYTES)
                            or docs and not compressed and size != meta["result_bytes"]):
                        raise OSError("invalid result size")
                    if offset >= size:
                        raise JobProblem(400, "Неверная часть результата.")
                    handle.seek(offset)
                    data = handle.read(part_bytes)
                    if len(data) != min(part_bytes, size - offset):
                        raise OSError("incomplete result")
            except OSError:
                raise JobProblem(500, FAILED, code="storage_failed") from None
            json_bytes = meta.get("result_bytes") if compressed else size
            if type(json_bytes) is not int or not 0 < json_bytes <= meta.get("result_limit_bytes", MAX_RESULT_BYTES):
                raise JobProblem(500, FAILED, code="storage_failed")
            if self.context_validator is not None:
                self.context_validator(meta.get("context"))
            return {"pending": False, "ticket": ticket, "result_part": {
                "offset": offset, "total_bytes": size,
                "encoding": "gzip" if compressed else "identity", "json_bytes": json_bytes,
                "content_base64": base64.b64encode(data).decode("ascii"),
                **({'purpose': delivery.PURPOSE, 'json_sha256': meta['result_sha256']} if docs else {}),
                **({'wire_format': meta['result_codec'], 'wire_sha256': meta['result_sha256']} if meta.get('result_codec') else {})}}

    def start(self, owner: str, profile: str, params: dict,
              builder: Callable[[], dict], ticket: str = "", *,
              result_limit_bytes: int = MAX_RESULT_BYTES,
              include_result: bool = True, compress_result: bool = False,
              context: dict | None = None, result_revision: str = "", result_codec: str = "",
              result_metadata: Callable[[], dict] | None = None) -> dict:
        # Server policy only: request payloads never select this budget. An
        # existing ticket retains its admitted metadata, including legacy 16 MiB.
        import developaid_contract_document_delivery as delivery
        docs = profile == delivery.PROFILE
        if docs:
            if (params.get('operation') not in delivery.OPERATIONS
                    or result_limit_bytes != delivery.MAX_JSON_BYTES or include_result is not False
                    or compress_result is not True or result_codec or context is None
                    or result_revision != delivery.current_revision() or not callable(result_metadata)):
                raise ValueError('invalid document delivery admission')
        elif result_metadata is not None:
            raise ValueError('metadata provider requires reserved document profile')
        if type(result_limit_bytes) is not int or not 1 <= result_limit_bytes <= MAX_EXTENDED_RESULT_BYTES:
            raise ValueError("invalid job result limit")
        if type(result_codec) is not str:
            raise ValueError('invalid compact register policy')
        import developaid_contract_wire as wire
        if profile == wire.PROFILE and result_codec != wire.FORMAT:
            raise ValueError('invalid compact register policy')
        if result_codec:
            if (result_codec != wire.FORMAT or profile != wire.PROFILE or params.get('operation') != 'view'
                    or result_limit_bytes != MAX_EXTENDED_RESULT_BYTES or include_result is not False):
                raise ValueError('invalid compact register policy')
        if type(compress_result) is not bool:
            raise ValueError("invalid result compression policy")
        if type(result_revision) is not str or (result_revision and not RESULT_REVISION.fullmatch(result_revision)):
            raise ValueError("invalid result revision")
        if context is not None and (not isinstance(context, dict)
                or len(json.dumps(context, ensure_ascii=False, allow_nan=False).encode()) > 4096):
            raise ValueError("invalid server job context")
        if ticket and not TICKET.fullmatch(ticket):
            raise JobProblem(400, "Неверный номер сборки сводки.")
        bound_params = {"params": params, "source_context": context} if context is not None else params
        if result_codec:
            bound_params = {'request': bound_params, 'result_codec': result_codec}
        # Revision is an admitted OUTPUT policy, like the byte budget. Do not
        # change a saved mutation's request identity merely because the server
        # gained this policy: a lost acknowledgement must remain idempotent.
        # Contract view/card input fingerprints already bind their method.
        fingerprint = hashlib.sha256(json.dumps(bound_params, sort_keys=True, ensure_ascii=False).encode()).hexdigest()
        if self.context_validator is not None:
            self.context_validator(context)
        with self._locked():
            if ticket:
                meta = self._meta(ticket)
                if meta is not None:
                    if not hmac.compare_digest(meta["owner"], owner) or meta["profile"] != profile:
                        raise JobProblem(404, MISSING)
                    if self.context_validator is not None:
                        self.context_validator(meta.get("context"))
                    if meta["request"] != fingerprint:
                        raise JobProblem(409, "Эта сборка относится к другому запросу сводки.")
                    return self._state(meta, include_result=include_result)
            now = time.time()
            entries = self._sweep(now)
            active = [meta for meta in entries if self._busy(meta["ticket"])]
            for meta in active:
                if (meta["state"] == "pending" and meta["owner"] == owner and meta["profile"] == profile
                        and meta["request"] == fingerprint and now - meta["created"] <= TTL_SECONDS):
                    return self._state(meta, include_result=include_result)
            if len(active) >= self.max_active or len(entries) >= self.max_retained:
                raise JobProblem(429, "Сервер уже собирает сводки. Повторите запрос чуть позже.")
            ticket = ticket or secrets.token_hex(16)
            run_lock = self._open_lock(self._path(ticket, "run"))
            _claim(run_lock, wait=False)
            meta = {"ticket": ticket, "owner": owner, "profile": profile,
                    "request": fingerprint, "created": now, "state": "pending"}
            if docs:
                meta.update(delivery_purpose=delivery.PURPOSE, delivery_operation=params['operation'],
                            delivery_include_result=False)
            if result_codec:
                meta['result_codec'] = result_codec
            if context is not None:
                meta["context"] = context
            if result_revision:
                meta["result_revision"] = result_revision
            if result_limit_bytes != MAX_RESULT_BYTES:
                meta["result_limit_bytes"] = result_limit_bytes
            if compress_result:
                meta["compress_result"] = True
            failure_code = "storage_failed"
            try:
                self._save(meta)
                failure_code = "interrupted"
                threading.Thread(target=self._build, args=(meta, builder, run_lock, result_metadata),
                                 name="management-report", daemon=True).start()
            except Exception:
                run_lock.close()
                meta["state"] = "error"
                code = failure_code if result_limit_bytes > MAX_RESULT_BYTES else ""
                if code:
                    meta["failure_code"] = code
                try:
                    self._save(meta)
                except Exception:
                    if not code:
                        raise
                    logging.getLogger(__name__).error("Cannot persist management report job failure")
                raise JobProblem(503, FAILED, code=code) from None
            return {"pending": True, "ticket": ticket,
                    "detail": "Собираю сводку. Можно оставить страницу открытой."}

    def _build(self, meta: dict, builder: Callable[[], dict], run_lock, result_metadata=None):
        limit = meta.get("result_limit_bytes", MAX_RESULT_BYTES)
        extended = limit > MAX_RESULT_BYTES
        failure_code = "builder_failed"
        try:
            result = builder()
            import developaid_contract_document_delivery as delivery
            docs = meta.get('profile') == delivery.PROFILE
            if docs:
                delivery.check_result(result)
                meta['document_delivery'] = delivery.check_metadata_result(result_metadata(), result)
            failure_code = "serialization_failed"
            if meta.get('result_codec'):
                import developaid_contract_wire as wire
                if meta['result_codec'] != wire.FORMAT or meta['profile'] != wire.PROFILE:
                    raise ValueError('invalid compact register policy')
                result = wire.pack(wire.check_result(result))
                data = json.dumps(result, ensure_ascii=False, allow_nan=False, separators=(',', ':')).encode()
            else:
                data = json.dumps(result, ensure_ascii=False, allow_nan=False).encode()
            failure_code = "result_too_large"
            if len(data) > limit:
                raise ValueError("report result too large")
            failure_code = "serialization_failed"
            compressed = gzip.compress(data, compresslevel=5, mtime=0) if meta.get("compress_result") else None
            if compressed is not None and len(compressed) >= len(data):
                compressed = None
            failure_code = "storage_failed"
            with self._locked():
                self._write(self._path(meta["ticket"], "result"), data)
                if docs:
                    meta['result_bytes'] = len(data)
                if meta.get('result_codec') or docs:
                    meta['result_sha256'] = hashlib.sha256(data).hexdigest()
                if compressed is not None:
                    self._write(self._path(meta["ticket"], "gzip"), compressed)
                    meta.update(gzip_result=True, result_bytes=len(data))
                meta["state"] = "done"
                self._save(meta)
        except Exception as exc:
            if (isinstance(exc, JobProblem) and isinstance(exc.code, str)
                    and exc.code in FAILURE_CODES):
                failure_code = exc.code
            # Exceptions can contain source paths, client names or financial data.
            logging.getLogger(__name__).error("Management report job failed (%s)",
                                             failure_code if extended else type(exc).__name__)
            try:
                with self._locked():
                    meta["state"] = "error"
                    if extended:
                        meta["failure_code"] = failure_code
                    self._save(meta)
            except Exception:
                # Even a failed disk must not cause threading's traceback hook
                # to publish the original exception's private source details.
                logging.getLogger(__name__).error("Cannot persist management report job failure")
        finally:
            with contextlib.suppress(OSError):
                run_lock.close()
