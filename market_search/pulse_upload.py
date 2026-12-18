"""Private, append-only imports of the monthly Pulse workbook."""
from __future__ import annotations

import fcntl
import json
import logging
import re
import shutil
import stat
import tempfile
import threading
import time
import uuid
import zipfile
from contextlib import contextmanager
from copy import copy
from pathlib import Path
from xml.etree.ElementTree import ParseError

from fastapi import HTTPException, Request

from . import pulse_report_import as reader
from .cards import ProjectCards
from .dynamics import DealsSummary, SalesDynamics
from .market_reference import MoscowMarket
from .registry import ProjectRegistry

MIB = 1024 * 1024
MAX_BYTES = 320 * MIB
CHUNK_BYTES = 8 * MIB
JOB_TTL = 2 * 60 * 60
MONTH = re.compile(r"20\d\d-(0[1-9]|1[0-2])")
JOB = re.compile(r"[0-9a-f]{32}")
ARTIFACTS = ("moscow", "moscow-cards", "moscow-dynamics", "moscow-market",
             "moscow-deals", "moscow-unmeasured")
log = logging.getLogger(__name__)


def _save(directory: Path, state: dict) -> None:
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=directory,
                                     prefix=".state-", delete=False) as file:
        path = Path(file.name)
        json.dump(state, file, ensure_ascii=False)
    path.replace(directory / "state.json")


def _layout(path: Path) -> None:
    with zipfile.ZipFile(path) as book:
        items = book.infolist()
        if (len(items) > 1024 or sum(i.file_size for i in items) > 4 * 1024 * MIB
                or len({i.filename for i in items}) != len(items)
                or any(i.flag_bits & 1 or stat.S_ISLNK(i.external_attr >> 16) for i in items)):
            raise reader.PulseWorkbookRejected("Книга превышает лимит распаковки или имеет неподдерживаемый формат.")
        # These parts are read into memory by the existing workbook parser.
        for name in ("xl/workbook.xml", "xl/_rels/workbook.xml.rels"):
            if book.getinfo(name).file_size > MIB:
                raise reader.PulseWorkbookRejected("Служебные файлы книги слишком велики.")
        if "xl/sharedStrings.xml" in book.namelist() and book.getinfo("xl/sharedStrings.xml").file_size > 256 * MIB:
            raise reader.PulseWorkbookRejected("Справочник строк книги слишком велик.")
        sheets = reader._sheet_paths(book)
        missing = [sheet for sheet in (reader.SHEET_REPORT, reader.SHEET_PROJECTS,
                   reader.SHEET_UNMEASURED, reader.SHEET_DEALS) if sheet not in sheets]
        if missing:
            raise reader.PulseWorkbookRejected("Выгрузка неполная. Нет листов: " + ", ".join(missing))


class Imports:
    def __init__(self, base: Path, bundled_month: str):
        self.base = base / "pulse-monthly"
        self.jobs = self.base / "jobs"
        self.snapshots = self.base / "published"
        self.bundled_month = bundled_month

    def published(self) -> tuple[Path, ...]:
        if not self.snapshots.is_dir():
            return ()
        return tuple(sorted(p for p in self.snapshots.iterdir()
                            if MONTH.fullmatch(p.name) and p.is_dir()
                            and all((p / f"{stem}-{p.name}.json").is_file() for stem in ARTIFACTS)))

    def current_month(self) -> str:
        return max((self.bundled_month, *(p.name for p in self.published())))

    @contextmanager
    def lock(self):
        self.jobs.mkdir(parents=True, mode=0o700, exist_ok=True)
        with (self.base / ".lock").open("a") as file:
            fcntl.flock(file, fcntl.LOCK_EX)
            yield

    def start(self, month: str, size: int) -> dict:
        if not MONTH.fullmatch(month):
            raise HTTPException(422, "Выберите месяц отчёта.")
        if not 0 < size <= MAX_BYTES:
            raise HTTPException(413, "Нужен непустой XLSX не больше 320 МБ.")
        with self.lock():
            if month <= self.current_month():
                raise HTTPException(409, "Этот месяц уже загружен или старше действующего отчёта.")
            for folder in self.jobs.iterdir():
                if not JOB.fullmatch(folder.name) or not folder.is_dir():
                    continue
                try:
                    record = self.status(folder.name)
                except HTTPException:
                    continue
                if time.time() - record["updated"] > JOB_TTL:
                    shutil.rmtree(folder)
                elif record["status"] in {"uploading", "processing"}:
                    raise HTTPException(409, "Уже есть незавершённая загрузка. Дождитесь её результата.")
            token = uuid.uuid4().hex
            folder = self.jobs / token
            folder.mkdir(mode=0o700)
            state = {"id": token, "month": month, "size": size, "received": 0,
                     "status": "uploading", "updated": time.time()}
            _save(folder, state)
            return state

    def status(self, token: str) -> dict:
        if not JOB.fullmatch(token):
            raise HTTPException(404, "Загрузка не найдена.")
        try:
            return json.loads((self.jobs / token / "state.json").read_text(encoding="utf-8"))
        except FileNotFoundError as exc:
            raise HTTPException(404, "Загрузка не найдена.") from exc

    def cancel(self, token: str) -> dict:
        with self.lock():
            state = self.status(token)
            if state["status"] == "uploading":
                state.update(status="cancelled", updated=time.time())
                folder = self.jobs / token
                (folder / "report.xlsx").unlink(missing_ok=True)
                _save(folder, state)
            return state

    def chunk(self, token: str, offset: int, data: bytes) -> dict:
        with self.lock():
            state = self.status(token)
            if state["status"] != "uploading" or offset != state["received"]:
                raise HTTPException(409, "Часть файла пришла не по порядку. Повторите загрузку.")
            size = offset + len(data)
            if not data or len(data) > CHUNK_BYTES or size > state["size"]:
                raise HTTPException(413, "Размер части файла не совпадает с заявленным.")
            with (self.jobs / token / "report.xlsx").open("ab") as file:
                file.write(data)
            state.update(received=size, updated=time.time(),
                         status="processing" if size == state["size"] else "uploading")
            _save(self.jobs / token, state)
            return state

    def process(self, token: str) -> None:
        state = self.status(token)
        folder = self.jobs / token
        month = state["month"]
        book = folder / "report.xlsx"
        try:
            _layout(book)
            with tempfile.TemporaryDirectory(dir=folder, prefix="validate-") as work:
                staged = Path(work) / month
                result = reader.main([str(book), "--out", str(staged), "--months", "36",
                                      "--expected-moscow-month", month])
                if result or not all((staged / f"{stem}-{month}.json").is_file() for stem in ARTIFACTS):
                    raise reader.PulseWorkbookRejected("Книга не прошла проверку покрытия. Данные не изменены.")
                with self.lock():
                    if month <= self.current_month():
                        raise reader.PulseWorkbookRejected("К моменту проверки уже опубликован такой же или более свежий месяц.")
                    self.snapshots.mkdir(mode=0o700, exist_ok=True)
                    staged.rename(self.snapshots / month)
            state.update(status="ready")
        except reader.PulseWorkbookRejected as exc:
            state.update(status="error", error=str(exc))
        except (KeyError, ValueError, ParseError, EOFError, zipfile.BadZipFile):
            state.update(status="error", error="Не удалось прочитать книгу Excel. Данные не изменены.")
        except Exception as exc:
            log.warning("Pulse workbook import failed (%s)", type(exc).__name__)
            state.update(status="error", error="Не удалось сохранить выгрузку. Данные не изменены.")
        finally:
            book.unlink(missing_ok=True)
            state["updated"] = time.time()
            _save(folder, state)


class SnapshotReader:
    """Pin one coherent snapshot per call, even across a concurrent import."""
    def __init__(self, service, imports: Imports):
        self.base = service
        self.imports = imports
        self._paths: tuple[Path, ...] = ()
        self._snapshot = service
        self._lock = threading.Lock()

    def get(self):
        paths = self.imports.published()
        if not paths or paths[-1].name < self.imports.bundled_month:
            return self.base
        with self._lock:
            paths = self.imports.published()
            if not paths or paths[-1].name < self.imports.bundled_month:
                return self.base
            if paths != self._paths:
                active = paths[-1]
                prior = self.base
                service = copy(prior)  # keeps engine callbacks and the configured live clients
                service.registry = ProjectRegistry.load(
                    ProjectRegistry.bundled_directory(), self.imports.base.parent / "registry",
                    *(p / f"moscow-{p.name}.json" for p in paths),
                )
                service.dynamics = SalesDynamics.bundled(active)
                service.cards = ProjectCards.bundled(active)
                service.deals = DealsSummary.bundled(active)
                service.city = MoscowMarket.bundled(active)
                service.markets = type(prior.markets)(
                    service.city, self.imports.base.parent / "pulse-regions",
                    explain=prior.region_market.explain,
                )
                self._snapshot = service
                self._paths = paths
            return self._snapshot


async def read_chunk(request: Request) -> bytes:
    body = bytearray()
    async for piece in request.stream():
        if len(body) + len(piece) > CHUNK_BYTES:
            raise HTTPException(413, "Часть файла больше 8 МБ.")
        body.extend(piece)
    return bytes(body)
