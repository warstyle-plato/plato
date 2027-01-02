"""Пользователи бота: анкеты, хранилище проектов, передача проекта,
знакомство, новые площадки КРТ с ядра в бот, рассылки и вход на сайт через бота.

Не самостоятельный модуль. `main_legacy.py` выполняет этот файл в своём
пространстве имён на том месте, где этот код стоял раньше
(`_engine_part("bot_users")`), поэтому здесь видны все имена движка,
а подмены `core.<имя>` из `main.py` и тестов действуют и на этот код.
Отдельно не импортировать: второй импорт поднял бы вторую копию движка.
"""
# ruff: noqa

# --- анкеты и пользователи: то, что должно пережить всё ----------------------
#
# Журнал обращений подметается через `_USAGE_KEEP_DAYS` и живёт на том хосте,
# который обслужил запрос: на Render он кончается вместе с контейнером. Анкета
# и факт «человек пришёл» — самые редкие и самые дорогие записи из всех, что мы
# собираем, и держать их там нельзя. Поэтому они лежат файлами рядом с
# профилями знакомства: на ядре, в смонтированном томе, без срока.
#
# Найдено разбором журнала 23.08.2026: на 711 расчётов пришлись 2 знакомства и
# 1 анкета, а «сколько у нас пользователей» ответить было нечем — вопросы
# Платону писались вовсе без `chat_id`, и 74 живых вопроса легли под нулём.


def _surveys_dir() -> Path:
    return _PROJECTS_DIR.parent / "surveys"


def _users_dir() -> Path:
    return _PROJECTS_DIR.parent / "users"


def survey_store(record: dict[str, Any]) -> str:
    """Одна анкета — один файл, навсегда. Возвращает имя файла или пустую строку.

    Имя несёт время и chat, чтобы файлы сортировались по дате и повторная
    запись той же анкеты не плодила копий: анкета приходит двумя записями
    (оценки и комментарий), и у каждой своё время.
    """
    try:
        at = float(record.get("at") or time.time())
    except (TypeError, ValueError):
        at = time.time()
    stamp = datetime.fromtimestamp(at, tz=timezone.utc).strftime("%Y%m%d-%H%M%S")
    name = f"{stamp}-{int(record.get('chat') or 0)}.json"
    try:
        directory = _surveys_dir()
        directory.mkdir(parents=True, exist_ok=True)
        payload = dict(record)
        payload["at"] = round(at, 3)
        (directory / name).write_text(
            json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    except (OSError, TypeError, ValueError):
        return ""
    return name


def survey_records() -> list[dict[str, Any]]:
    """Все сохранённые анкеты по возрастанию времени."""
    records: list[dict[str, Any]] = []
    try:
        paths = sorted(_surveys_dir().glob("*.json"))
    except OSError:
        paths = []
    for path in paths:
        try:
            record = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if isinstance(record, dict):
            record.setdefault("kind", "survey")
            records.append(record)
    records.sort(key=lambda item: float(item.get("at") or 0))
    return records


def users_touch(chat_id: int, *, surface: str = "", kind: str = "",
                name: str = "") -> None:
    """Отметить живого человека. Молча — учёт не имеет права ронять ответ.

    Зовётся из `usage_track`, то есть из единственного места, где сходятся все
    обращения: ветка, добавленная позже, иначе молча выпадет из счёта. Пишем
    только тех, у кого есть `chat_id`, — вход через телеграм и есть наше
    определение пользователя (решение владельца, 23.08.2026).
    """
    chat = int(chat_id or 0)
    if not chat:
        return
    try:
        directory = _users_dir()
        directory.mkdir(parents=True, exist_ok=True)
        path = directory / f"{chat}.json"
        record: dict[str, Any] = {}
        if path.is_file():
            try:
                loaded = json.loads(path.read_text(encoding="utf-8"))
                if isinstance(loaded, dict):
                    record = loaded
            except (OSError, ValueError):
                record = {}
        now = round(time.time(), 3)
        record["chat"] = chat
        record.setdefault("first_seen", now)
        record["last_seen"] = now
        if name:
            record["name"] = str(name)[:80]
        if surface:
            surfaces = record.get("surfaces")
            record["surfaces"] = sorted({*(surfaces if isinstance(surfaces, list) else []),
                                         str(surface)})
        if kind:
            kinds = record.get("kinds")
            kinds = kinds if isinstance(kinds, dict) else {}
            kinds[str(kind)] = int(kinds.get(str(kind)) or 0) + 1
            record["kinds"] = kinds
        path.write_text(json.dumps(record, ensure_ascii=False), encoding="utf-8")
    except (OSError, TypeError, ValueError):
        return


def users_registry_summary(days: int = 30) -> dict[str, Any]:
    """Сколько у нас пользователей — по входам через телеграм.

    Реестр переживает и выкатку, и подметание журнала: он лежит файлами на
    ядре. «Всего» — это все, кого мы вообще видели; «за окно» — те, кто пришёл
    впервые за последние N суток. Смешивать их в одно число нельзя: первое
    отвечает на «сколько у нас людей», второе на «сколько пришло за неделю».
    """
    people: list[dict[str, Any]] = []
    try:
        paths = sorted(_users_dir().glob("*.json"))
    except OSError:
        paths = []
    for path in paths:
        try:
            record = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if isinstance(record, dict) and int(record.get("chat") or 0):
            people.append(record)
    people.sort(key=lambda item: float(item.get("first_seen") or 0), reverse=True)
    edge = time.time() - max(1, int(days)) * 86400
    fresh = [item for item in people if float(item.get("first_seen") or 0) >= edge]
    active = [item for item in people if float(item.get("last_seen") or 0) >= edge]

    def profile_name(chat: int) -> str:
        try:
            record = profile_read(chat) or {}
        except Exception:
            record = {}
        name = str(record.get("name") or "").strip()
        company = str(record.get("company") or "").strip()
        return f"{name} ({company})" if name and company else name

    return {
        "days": int(days),
        "total": len(people),
        "new_in_window": len(fresh),
        "active_in_window": len(active),
        "recent": [{
            "chat": int(item.get("chat") or 0),
            "name": profile_name(int(item.get("chat") or 0)) or str(item.get("name") or ""),
            "first_seen": float(item.get("first_seen") or 0),
            "last_seen": float(item.get("last_seen") or 0),
            "surfaces": item.get("surfaces") or [],
            "kinds": item.get("kinds") or {},
        } for item in people[:15]],
        "dir": str(_users_dir()),
    }


def usage_admin_ids() -> set[int]:
    """Кому показывать статистику. Пусто — значит никому: список чужих вопросов
    не та вещь, которую отдают по умолчанию."""
    raw = _env_str("DEVELOPAID_ADMIN_IDS", "")
    ids: set[int] = set()
    for piece in re.split(r"[,\s;]+", raw or ""):
        piece = piece.strip()
        if piece.lstrip("-").isdigit():
            ids.add(int(piece))
    return ids


# ---------------------------------------------------------------------------
# Хранилище проектов
#
# Проект живёт в браузере: `localStorage` держит один-единственный набор, и
# второй участок затирает первый. Смотреть площадки подряд можно, вернуться к
# позавчерашней — нет.
#
# Хранится не всё подряд, а то, что явно сохранили: просмотр площадки — это
# черновик, и складывать каждый пересчёт значит завести свалку вместо полки.
#
# Место хранения — ядро на Яндексе, а не Render. Две причины, и обе жёсткие:
# диск Render живёт до следующей выкатки, а привязанные к человеку данные
# россиян по 152-ФЗ (ст. 18.1) обязаны лежать в России. Поэтому Render свои
# запросы пересылает на ядро и у себя не хранит ничего.
#
# С 15.08.2026 (решение владельца) хранилище общее: владельца опознаёт
# подписанная телеграм-сессия — мини-приложения или входа через бота, — и
# каждый chat_id живёт в своём каталоге со своим лимитом. Регистрации нет:
# личность и так выдаёт бот. Данные лежат на ядре в России; текст согласия
# на обработку — на владельце проекта.
# ---------------------------------------------------------------------------

_PROJECTS_DIR = Path(_env_str("DEVELOPAID_PROJECTS_DIR", "").strip()
                     or (Path(__file__).resolve().parent / "data" / "projects"))
_PROJECTS_LIMIT = max(1, int(_env_float("DEVELOPAID_PROJECTS_LIMIT", 200.0)))
_PROJECT_PAYLOAD_LIMIT = 4 * 1024 * 1024


def _projects_remote_url(path: str) -> str:
    """Адрес ядра, если мы не ядро. Пусто — храним у себя."""
    return _core_api_url(path) if _MO_CALC_API_URL else ""


def _project_owner(session: str = "", key: str = "") -> int:
    """Кто сохраняет. Опознаём двумя способами, оба сводятся к «это владелец».

    Подписанная Telegram-сессия — из мини-приложения или входа через бота —
    несёт chat_id: каждый пользователь бота хранит свои проекты в своём
    каталоге (решение владельца, 15.08.2026). Ключ администратора остаётся
    входом без телеграма; не задан — способ выключён, а не открыт всем.
    """
    if session:
        chat_id = int(_telegram_verify_session(session).get("chat_id") or 0)
        demo = globals().get("demo_chat")
        if chat_id and callable(demo) and demo(chat_id):
            # Свои проекты и профиль — раздел «Личный кабинет» демо-ссылки.
            problem = demo_section_problem(chat_id, "cabinet", write=False)
            if problem:
                raise HTTPException(status_code=403, detail=problem)
        if chat_id:
            return chat_id
        raise HTTPException(status_code=403, detail="В сессии нет владельца — войдите заново.")
    admins = usage_admin_ids()
    if not admins:
        raise HTTPException(
            status_code=503,
            detail="Хранилище проектов не настроено: задайте DEVELOPAID_ADMIN_IDS.")
    secret = _env_str("DEVELOPAID_ADMIN_KEY", "").strip()
    # Сравниваем байтами: `compare_digest` отказывается работать со строками,
    # где есть не-ASCII, а ключ владелец задаёт какой захочет.
    if secret and key and hmac.compare_digest(str(key).encode("utf-8"), secret.encode("utf-8")):
        return sorted(admins)[0]
    # Пустой `DEVELOPAID_ADMIN_KEY` отказывал теми же словами, что неверный
    # ключ: человек вводил его снова и снова, а принимать было нечему
    # (замечание владельца, 18.08.2026). Причины разные — и ответы разные.
    if not secret:
        raise HTTPException(
            status_code=403,
            detail=("Ключи на этом сервере не принимаются: DEVELOPAID_ADMIN_KEY "
                    "не задан. Войдите через Telegram — кнопка в «Личном кабинете»."))
    if not key:
        raise HTTPException(
            status_code=403,
            detail=("Войдите через Telegram (кнопка в «Личном кабинете») либо "
                    "введите ключ администратора — иначе сервер не знает, чей "
                    "это проект."))
    raise HTTPException(
        status_code=403,
        detail=("Ключ администратора не подошёл. Проверьте его или войдите "
                "через Telegram — кнопка в «Личном кабинете»."))


def _project_dir(owner: int) -> Path:
    return _PROJECTS_DIR / str(int(owner))


def _project_path(owner: int, project_id: str) -> Path:
    # Имя файла приходит снаружи: всё, кроме нашего же алфавита, — отказ, иначе
    # «../../» уводит запись за пределы каталога владельца.
    if not re.fullmatch(r"[0-9a-f]{12}", str(project_id or "")):
        raise HTTPException(status_code=400, detail="Неверный идентификатор проекта")
    return _safe_child(_project_dir(owner), f"{project_id}.json",
                       http_detail="Неверный идентификатор проекта")


def _project_card(record: dict[str, Any]) -> dict[str, Any]:
    """Строка списка: имя, время и несколько чисел, чтобы узнать проект не открывая."""
    summary = record.get("summary") or {}
    return {
        "id": record.get("id"),
        "name": record.get("name"),
        "saved_at": record.get("saved_at"),
        "version": record.get("version"),
        "cadastral": record.get("cadastral") or [],
        "summary": {key: summary.get(key) for key in
                    ("revenue_mln", "net_profit_mln", "llcr", "purchase_price_mln")},
        # Не сам код, а признак: запись поверх обновляет то, что видит
        # получатель ссылки, и предупредить об этом надо ДО записи. Код в
        # списке был бы выдачей секрета там, где хватает «да/нет».
        "has_share": bool(record.get("share_code")),
    }


def project_save(owner: int, name: str, payload: dict[str, Any],
                 summary: dict[str, Any] | None = None,
                 cadastral: list[str] | None = None,
                 project_id: str = "") -> dict[str, Any]:
    body = json.dumps(payload or {}, ensure_ascii=False)
    if len(body.encode("utf-8")) > _PROJECT_PAYLOAD_LIMIT:
        raise HTTPException(status_code=413, detail="Проект слишком велик для хранилища")
    payload = json.loads(body)
    if isinstance(payload.get("inputs"), dict):
        _reject_mo_physical_preview(payload["inputs"])
        normalize_mo_vri_region(payload["inputs"])
    directory = _project_dir(owner)
    directory.mkdir(parents=True, exist_ok=True)
    existing = sorted(directory.glob("*.json"))
    if not project_id and len(existing) >= _PROJECTS_LIMIT:
        raise HTTPException(
            status_code=507,
            detail=f"В хранилище уже {len(existing)} проектов — удалите ненужные.")
    # Ссылка на проект переживает его правку. Иначе после сохранения код
    # терялся, «Поделиться» выпускало второй, а первый продолжал жить и
    # показывать старые числа: две живые ссылки на один проект, и та, что у
    # получателя, — устаревшая.
    share_code = ""
    if project_id:
        try:
            previous = json.loads(_project_path(owner, project_id).read_text(encoding="utf-8"))
            share_code = str(previous.get("share_code") or "")
        except (OSError, ValueError, HTTPException):
            share_code = ""
    record = {
        "id": project_id or hashlib.sha256(
            f"{owner}:{time.time()}:{name}".encode("utf-8")).hexdigest()[:12],
        "owner": int(owner),
        "name": str(name or "Без названия").strip()[:120] or "Без названия",
        # До миллисекунд: два сохранения подряд попадали в одну секунду, и
        # список сортировался как придётся.
        "saved_at": datetime.now(tz=timezone.utc).isoformat(timespec="milliseconds"),
        "version": VERSION,
        "cadastral": [str(item)[:40] for item in (cadastral or [])][:20],
        "summary": summary or {},
        "payload": payload or {},
    }
    if share_code:
        record["share_code"] = share_code
    path = _project_path(owner, record["id"])
    # Запись через временный файл: воркеров два, и оборванная запись оставила
    # бы битый JSON вместо проекта.
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(record, ensure_ascii=False), encoding="utf-8")
    temporary.replace(path)
    return _project_card(record)


def project_list(owner: int) -> list[dict[str, Any]]:
    directory = _project_dir(owner)
    cards: list[dict[str, Any]] = []
    for path in directory.glob("*.json") if directory.is_dir() else []:
        # Анкета переехала в свой каталог, но у тех, кто заполнил её раньше,
        # файл ещё лежит здесь: список проектов о нём знать не должен.
        if path.name == "profile.json":
            continue
        try:
            cards.append(_project_card(json.loads(path.read_text(encoding="utf-8"))))
        except Exception:
            continue  # битый файл не должен прятать остальные
    cards.sort(key=lambda item: str(item.get("saved_at") or ""), reverse=True)
    return cards


def project_open(owner: int, project_id: str) -> dict[str, Any]:
    path = _project_path(owner, project_id)
    if not path.is_file():
        raise HTTPException(status_code=404, detail="Проект не найден")
    return json.loads(path.read_text(encoding="utf-8"))


# --- передача проекта другому человеку ---------------------------------------
# «А если я другому пользователю хочу скинуть проект, посчитанный мной? Не PDF,
# а именно набор параметров для дальнейшей работы» (владелец, 20.08.2026).
# Решение владельца: ссылку открывает любой, кто её получил, и живёт она
# бессрочно.
#
# Ссылка отдаёт снимок, а не сам проект: получатель видит то, что ему прислали,
# и правки автора задним числом эту картину не меняют. Копия, а не общий
# доступ — два человека, уверенные, что смотрят одно и то же, худший исход для
# финмодели, и изображать совместную работу нельзя.
#
# Раз ссылка вечная и открытая, её обязательно можно отозвать: у публичной
# ссылки без выключателя нет способа передумать. Код у проекта один и тот же —
# повторное «Поделиться» обновляет снимок по прежней ссылке, а не плодит их.
def _shared_dir() -> Path:
    return _PROJECTS_DIR.parent / "shared"


def _shared_path(code: str) -> Path:
    # Код приходит снаружи и превращается в имя файла: всё, кроме нашего
    # алфавита, — отказ, иначе «../../» уводит чтение за пределы каталога.
    if not re.fullmatch(r"[A-Za-z0-9_-]{8,64}", str(code or "")):
        raise HTTPException(status_code=400, detail="Неверная ссылка на проект")
    return _safe_child(_shared_dir(), f"{code}.json",
                       http_detail="Неверная ссылка на проект")


def _shared_author(owner: int) -> str:
    """Кем подписан снимок. Имя — из знакомства, если человек его оставил."""
    try:
        profile = profile_read(owner) or {}
    except Exception:
        return ""
    name = str(profile.get("name") or "").strip()
    company = str(profile.get("company") or "").strip()
    if name and company:
        return f"{name} ({company})"
    return name


def project_share(owner: int, project_id: str) -> dict[str, Any]:
    """Сделать снимок проекта и вернуть код ссылки."""
    record = project_open(owner, project_id)
    code = str(record.get("share_code") or "")
    if not re.fullmatch(r"[A-Za-z0-9_-]{8,64}", code):
        # Ссылка открыта для всех, у кого она есть, — значит, подобрать её быть
        # не должно: код случайный и длинный, а не порядковый номер.
        code = secrets.token_urlsafe(12)
    snapshot = {
        "code": code,
        "shared_at": datetime.now(tz=timezone.utc).isoformat(timespec="seconds"),
        "author": _shared_author(owner),
        "name": record.get("name"),
        "saved_at": record.get("saved_at"),
        "version": record.get("version"),
        "cadastral": record.get("cadastral") or [],
        "summary": record.get("summary") or {},
        "payload": record.get("payload") or {},
    }
    directory = _shared_dir()
    directory.mkdir(parents=True, exist_ok=True)
    path = _shared_path(code)
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(snapshot, ensure_ascii=False), encoding="utf-8")
    temporary.replace(path)

    record["share_code"] = code
    own = _project_path(owner, project_id)
    temporary = own.with_suffix(".tmp")
    temporary.write_text(json.dumps(record, ensure_ascii=False), encoding="utf-8")
    temporary.replace(own)
    return {"code": code, "shared_at": snapshot["shared_at"], "name": snapshot["name"]}


def project_unshare(owner: int, project_id: str) -> dict[str, Any]:
    """Отозвать ссылку. Снимок удаляется, сам проект остаётся."""
    record = project_open(owner, project_id)
    code = str(record.get("share_code") or "")
    if code:
        try:
            _shared_path(code).unlink(missing_ok=True)
        except HTTPException:
            pass
    record.pop("share_code", None)
    path = _project_path(owner, project_id)
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(record, ensure_ascii=False), encoding="utf-8")
    temporary.replace(path)
    return {"unshared": project_id}


def project_shared(code: str) -> dict[str, Any]:
    """Снимок по ссылке. Входа не требует — решение владельца."""
    path = _shared_path(code)
    if not path.is_file():
        raise HTTPException(
            status_code=404,
            detail="Ссылка не найдена: её отозвали или адрес набран с ошибкой.")
    return json.loads(path.read_text(encoding="utf-8"))


def project_delete(owner: int, project_id: str) -> dict[str, Any]:
    path = _project_path(owner, project_id)
    if path.is_file():
        path.unlink()
    return {"deleted": project_id}


class ProjectRequest(BaseModel):
    session: str = ""
    key: str = ""
    id: str = ""
    name: str = ""
    payload: dict[str, Any] = {}
    summary: dict[str, Any] = {}
    cadastral: list[str] = []


def _projects_forward(path: str, req: ProjectRequest) -> dict[str, Any] | None:
    """Render ничего не хранит: его дело — донести запрос до ядра."""
    url = _projects_remote_url(path)
    if not url:
        return None
    return _core_post(url, req.model_dump(), 30.0)


@app.get("/projects/status")
def projects_status() -> dict[str, Any]:
    """Есть ли смысл показывать кнопки: настроено ли хранилище и чем входить."""
    return {
        # Хранилище настроено, когда есть чем опознать владельца: подписью
        # сессии (токен бота) или списком администраторов под ключ.
        "configured": bool(_telegram_token()) or bool(usage_admin_ids()),
        "accepts_key": bool(_env_str("DEVELOPAID_ADMIN_KEY", "").strip()),
        "accepts_login": bool(_telegram_token()) and bool(_web_login_bot_username()),
        "remote": bool(_projects_remote_url("/projects/list")),
        "limit": _PROJECTS_LIMIT,
        # Расчёт экономики за входом. Без токена бота гейт выключен — страница
        # не должна запирать дверь, которую сервер не запирает.
        "calc_requires_login": bool(_telegram_token()),
    }


@app.post("/projects/save")
def projects_save(req: ProjectRequest) -> dict[str, Any]:
    if isinstance(req.payload, dict) and isinstance(req.payload.get("inputs"), dict):
        _reject_mo_physical_preview(req.payload["inputs"])
    forwarded = _projects_forward("/projects/save", req)
    if forwarded is not None:
        return forwarded
    owner = _project_owner(req.session, req.key)
    # Знакомство спрашивают там, где человек оставляет у нас работу, а не на
    # каждом запросе: расчёт открыт, а сохранённый проект уже чей-то. Спрашивают
    # у вошедшего через Telegram; админский ключ — это сам владелец, ему
    # представляться некому.
    if req.session and not profile_complete(profile_read(owner)):
        raise HTTPException(
            status_code=428,
            detail="Заполните знакомство: имя, компания и откуда узнали о нас.")
    return project_save(owner, req.name, req.payload, req.summary, req.cadastral, req.id)


@app.post("/projects/list")
def projects_list(req: ProjectRequest) -> dict[str, Any]:
    forwarded = _projects_forward("/projects/list", req)
    if forwarded is not None:
        return forwarded
    return {"projects": project_list(_project_owner(req.session, req.key))}


@app.post("/projects/open")
def projects_open(req: ProjectRequest) -> dict[str, Any]:
    forwarded = _projects_forward("/projects/open", req)
    if forwarded is not None:
        return forwarded
    return project_open(_project_owner(req.session, req.key), req.id)


@app.post("/projects/delete")
def projects_delete(req: ProjectRequest) -> dict[str, Any]:
    forwarded = _projects_forward("/projects/delete", req)
    if forwarded is not None:
        return forwarded
    return project_delete(_project_owner(req.session, req.key), req.id)


def _class_overrides_path(owner: int) -> Path:
    directory = _PROJECTS_DIR.parent / "class_overrides"
    directory.mkdir(parents=True, exist_ok=True)
    return directory / f"{int(owner)}.json"


def class_overrides_read(owner: int) -> dict[str, dict[str, float]]:
    try:
        raw = json.loads(_class_overrides_path(owner).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return raw if isinstance(raw, dict) else {}


def class_overrides_write(owner: int, payload: Any) -> dict[str, Any]:
    """Личные значения ставок классов — умолчание для НОВЫХ применений класса.

    Решение владельца (24.08.2026): база классов одна и общая, а человек может
    держать личную перекрышку. Поля валидируются по самому пресету — списка-
    копии нет; равное базе значение не хранится, чтобы файл не костенел, когда
    база меняется выпуском.
    """
    overrides: dict[str, dict[str, float]] = {}
    for class_key, fields in (payload or {}).items():
        preset = PROJECT_CLASS_PRESETS.get(str(class_key))
        if not preset or not isinstance(fields, dict):
            continue
        kept: dict[str, float] = {}
        for field, value in fields.items():
            if field == "label" or field not in preset:
                continue
            try:
                number = float(value)
            except (TypeError, ValueError):
                continue
            if not math.isfinite(number) or number <= 0:
                continue
            if abs(number - float(preset[field])) > 1e-9:
                kept[field] = number
        if kept:
            overrides[str(class_key)] = kept
    path = _class_overrides_path(owner)
    if overrides:
        path.write_text(json.dumps(overrides, ensure_ascii=False), encoding="utf-8")
    elif path.exists():
        path.unlink()
    return {"overrides": overrides}


@app.post("/classes/overrides/get", include_in_schema=False)
def classes_overrides_get(req: ProjectRequest) -> dict[str, Any]:
    forwarded = _projects_forward("/classes/overrides/get", req)
    if forwarded is not None:
        return forwarded
    owner = _project_owner(req.session, req.key)
    return {"overrides": class_overrides_read(owner)}


@app.post("/classes/overrides/save", include_in_schema=False)
def classes_overrides_save(req: ProjectRequest) -> dict[str, Any]:
    forwarded = _projects_forward("/classes/overrides/save", req)
    if forwarded is not None:
        return forwarded
    owner = _project_owner(req.session, req.key)
    return class_overrides_write(owner, req.payload)


@app.post("/projects/share")
def projects_share(req: ProjectRequest) -> dict[str, Any]:
    forwarded = _projects_forward("/projects/share", req)
    if forwarded is not None:
        return forwarded
    return project_share(_project_owner(req.session, req.key), req.id)


@app.post("/projects/unshare")
def projects_unshare(req: ProjectRequest) -> dict[str, Any]:
    forwarded = _projects_forward("/projects/unshare", req)
    if forwarded is not None:
        return forwarded
    return project_unshare(_project_owner(req.session, req.key), req.id)


@app.post("/projects/shared")
def projects_shared(req: ProjectRequest) -> dict[str, Any]:
    """Открыть присланный проект. Вход не нужен: ссылку открывает любой, кто её
    получил (решение владельца, 20.08.2026) — иначе её нельзя послать тому, кто
    сервисом ещё не пользовался, а именно так им и делятся."""
    forwarded = _projects_forward("/projects/shared", req)
    if forwarded is not None:
        return forwarded
    return project_shared(req.id)


# ---------------------------------------------------------------------------
# Знакомство: кто зашёл, как зовут, из какой компании и откуда узнал о нас
# (решение владельца, 18.08.2026).
#
# Личность подтверждает Telegram — вход уже доказывает, что за экраном живой
# аккаунт, и даёт chat_id. Анкета добавляет то, что подтвердить нечем и незачем
# делать вид, что подтверждено: имя, компанию, источник. Хранится рядом с
# проектами, тем же владельцем и в том же общем хранилище на ядре.

_PROFILE_FIELD_LIMIT = 200
_PROFILE_SOURCES = (
    "Телеграм-канал", "Рекомендация коллеги", "Поиск в интернете",
    "Конференция или мероприятие", "Соцсети", "Другое",
)


class ProfileRequest(BaseModel):
    session: str = ""
    key: str = ""
    name: str = ""
    company: str = ""
    role: str = ""
    source: str = ""
    contact: str = ""
    consent: bool = False


def _profile_path(owner: int) -> Path:
    # Анкета лежит рядом с проектами, но не среди них: список читает из
    # каталога владельца все *.json, и знакомство показывалось строкой в «Моих
    # проектах» — с именем человека, прочерками и кнопкой «Удалить» (боевая
    # проверка владельца, 18.08.2026).
    return _PROJECTS_DIR.parent / "profiles" / f"{int(owner)}.json"


def _profile_legacy_path(owner: int) -> Path:
    """Где анкета лежала до переезда. Читаем, пока не переписана."""
    return _project_dir(owner) / "profile.json"


def _profile_text(value: Any) -> str:
    # Поле приходит снаружи: режем по длине и убираем перевод строки, чтобы
    # анкета не превращалась в способ прислать нам страницу текста.
    text = re.sub(r"\s+", " ", str(value or "")).strip()
    return text[:_PROFILE_FIELD_LIMIT]


def profile_read(owner: int) -> dict[str, Any]:
    for path in (_profile_path(owner), _profile_legacy_path(owner)):
        if not path.is_file():
            continue
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            return {}
    return {}


def _profile_store(owner: int, record: dict[str, Any]) -> None:
    """Пишет анкету на новое место и убирает её со старого."""
    path = _profile_path(owner)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(record, ensure_ascii=False), encoding="utf-8")
    temporary.replace(path)
    _profile_legacy_path(owner).unlink(missing_ok=True)


def profile_complete(record: dict[str, Any]) -> bool:
    """Заполненной анкета считается, когда есть имя, компания и источник."""
    return all(_profile_text(record.get(key)) for key in ("name", "company", "source"))


def profile_write(owner: int, req: ProfileRequest) -> dict[str, Any]:
    name, company = _profile_text(req.name), _profile_text(req.company)
    source = _profile_text(req.source)
    if not name or not company or not source:
        raise HTTPException(
            status_code=400,
            detail="Заполните имя, компанию и откуда узнали о нас.")
    if not bool(req.consent):
        raise HTTPException(
            status_code=400,
            detail="Без согласия на обработку персональных данных анкету принять нельзя.")
    previous = profile_read(owner)
    record = {
        "chat_id": int(owner),
        "name": name,
        "company": company,
        "role": _profile_text(req.role),
        "source": source,
        "contact": _profile_text(req.contact),
        "telegram_name": _profile_text(previous.get("telegram_name")),
        "consent": True,
        "consent_at": previous.get("consent_at") or datetime.now().isoformat(timespec="seconds"),
        "created": previous.get("created") or datetime.now().isoformat(timespec="seconds"),
        "updated": datetime.now().isoformat(timespec="seconds"),
    }
    _profile_store(owner, record)
    return {"saved": True, "profile": record, "first_time": not bool(previous)}


def _profile_remember_telegram_name(owner: int, name: str) -> None:
    """Имя из Telegram — подсказка для анкеты, а не сама анкета."""
    name = _profile_text(name)
    if not name or not owner:
        return
    record = profile_read(owner)
    if _profile_text(record.get("telegram_name")) == name:
        return
    record["telegram_name"] = name
    record.setdefault("chat_id", int(owner))
    _profile_store(owner, record)


# Объявлена ВЫШЕ маршрутов, которые её принимают, и это не вкусовщина.
# Файл стоит на `from __future__ import annotations`: аннотация — строка, и
# FastAPI разбирает её в момент навешивания декоратора. Пока класс лежал ниже,
# имя в тот момент не существовало, тип не опознавался, и `req` уезжал в
# ПАРАМЕТРЫ СТРОКИ ЗАПРОСА вместо тела: всякий POST с телом получал 422
# «loc: query.req». Так молчали разом все три канала уведомлений — новые
# площадки КРТ, новые регистрации и нормативы; на проде 09.09.2026 в очереди
# ядра лежало 168 новостей, а бот каждые 15 минут получал отказ.
class WebLoginConfirmRequest(BaseModel):
    code: str = ""
    chat_id: int = 0
    sign: str = ""
    name: str = ""


def _profile_forward(path: str, req: ProfileRequest) -> dict[str, Any] | None:
    url = _projects_remote_url(path)
    if not url:
        return None
    return _core_post(url, req.model_dump(), 30.0)


@app.post("/profile/get")
def profile_get(req: ProfileRequest) -> dict[str, Any]:
    """Анкета владельца сессии: заполнена ли и чем подставить поля."""
    forwarded = _profile_forward("/profile/get", req)
    if forwarded is not None:
        return forwarded
    owner = _project_owner(req.session, req.key)
    record = profile_read(owner)
    return {
        "chat_id": owner,
        "complete": profile_complete(record),
        "profile": record,
        "sources": list(_PROFILE_SOURCES),
    }


@app.post("/profile/save")
def profile_save(req: ProfileRequest) -> dict[str, Any]:
    forwarded = _profile_forward("/profile/save", req)
    if forwarded is not None:
        # Ядро до api.telegram.org не достаёт, поэтому о новом знакомстве
        # владельцу сообщает тот хост, у которого есть Telegram.
        if forwarded.get("first_time"):
            _profile_announce(forwarded.get("profile") or {})
        return forwarded
    saved = profile_write(_project_owner(req.session, req.key), req)
    if saved.get("first_time"):
        _profile_announce(saved.get("profile") or {})
    return saved


def _profile_pending_path() -> Path:
    return _PROJECTS_DIR.parent / "profile_announcements.jsonl"


def _profile_remember_announcement(record: dict[str, Any]) -> None:
    """Кладёт знакомство в очередь для того, у кого есть Telegram.

    Анкета сохраняется на ядре, а до api.telegram.org достаёт только Render —
    сообщение «новая регистрация» иначе не ушло бы никуда. Ядро складывает
    знакомство на диск, Render забирает его тем же путём, каким пересылает
    проекты (18.08.2026).
    """
    try:
        path = _profile_pending_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(record, ensure_ascii=False) + "\n")
    except Exception:
        # Очередь — доставка, а не регистрация: анкета уже сохранена.
        pass


def _profile_take_announcements() -> list[dict[str, Any]]:
    """Забирает накопленные знакомства. Забрать может только один: файл
    переименовывается, и второй читатель получает его отсутствие."""
    path = _profile_pending_path()
    taken = path.with_suffix(".taken")
    try:
        path.replace(taken)
    except Exception:
        return []
    records: list[dict[str, Any]] = []
    try:
        for line in taken.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                records.append(json.loads(line))
            except Exception:
                continue
    finally:
        taken.unlink(missing_ok=True)
    return records


@app.post("/internal/profile/announcements")
def profile_announcements(req: WebLoginConfirmRequest) -> dict[str, Any]:
    """Знакомства, которые ещё некому было объявить. Только для своего хоста.

    Подпись — тем же токеном бота, что и подтверждение входа: секрет общий у
    ядра и Render, а посторонний его не знает. Отдаём разом и удаляем: это
    доставка, а не хранилище.
    """
    expected = _web_login_sign("profile-announcements", int(req.chat_id or 0))
    if not hmac.compare_digest(str(req.sign or "").encode("utf-8"),
                               expected.encode("utf-8")):
        raise HTTPException(status_code=403, detail="Подпись не сошлась.")
    return {"announcements": _profile_take_announcements(),
            "notifications": chat_notification_overrides()}


# --- новые площадки КРТ: с ядра в бот ---------------------------------------
# Каталог krt.mos.ru читается на ядре, и новизну решает `first_seen` там же.
# До api.telegram.org с ядра не дойти, поэтому здесь ровно тот же приём, что у
# знакомств: ядро копит, хост с вебхуком забирает по общей подписи и шлёт.
# Второго пути не заводим — он разошёлся бы с первым на первой же правке.
#
# Подписчики живут ТОЖЕ на ядре, рядом с профилями: диск бота на Render
# переживает только до следующей выкатки, и список подписок исчезал бы вместе
# с контейнером — молча, как исчезал журнал.


class SiteChatReportRequest(BaseModel):
    """Отчёт с площадки из группового чата — от бота к ядру.

    Модель объявлена ВЫШЕ своего маршрута намеренно: файл стоит на
    `from __future__ import annotations`, аннотация читается строкой в момент
    навешивания декоратора, и объявленная ниже модель молча уводит тело
    запроса в параметры строки. Это уже стоило нам трёх молчащих каналов
    уведомлений (09.09.2026).
    """

    chat_id: int = 0
    sign: str = ""
    title: str = ""
    text: str = ""
    project: str = ""
    taken_at: str = ""


class SitePhotoRequest(BaseModel):
    """Снимок из чата стройки — от бота к ядру (выше маршрута, см. выше)."""

    chat_id: int = 0
    sign: str = ""
    project: str = ""
    photo_id: str = ""
    data: str = ""
    day: str = ""
    at: str = ""
    author: str = ""
    caption: str = ""
    message_id: int = 0


# Имя проекта из чата становится ИМЕНЕМ КАТАЛОГА на диске (`_project_dir` у
# монитора). Внутри оно чистится, но чистка — это молчаливая правка чужого
# значения: «Гродненская/../../etc» превратилась бы в другое имя, и человек
# увидел бы отчёт не там, где ждал. Поэтому проверка стоит на границе и
# отказывает, а не исправляет. Разделители пути и «..» запрещены прямо.
_SITE_NAME_EXTRA = " -—–.,«»\"'()№"


def _site_project_name(value: Any) -> str:
    """Годное имя проекта или пустая строка. Пустая — это отказ, а не «любое».

    Имя не просто проверяется, а ПЕРЕСОБИРАЕТСЯ из разрешённых знаков и обязано
    совпасть с исходным: совпало — возвращаем собранное, разошлось — отказ. Так
    в путь уезжает строка, построенная нами, а не пришедшая снаружи, и при этом
    молчаливой правки чужого значения нет — её место занимает названный отказ.
    """
    name = str(value or "").strip()
    if not name or len(name) > 64 or ".." in name:
        return ""
    built = "".join(ch for ch in name if ch.isalnum() or ch in _SITE_NAME_EXTRA)
    if built != name:
        return ""
    return built


def _site_chats_path() -> Path:
    """Реестр «чат стройки → проект». На ядре, рядом с профилями.

    Диск бота на Render живёт до следующей выкатки, а привязка обязана её
    пережить: иначе после каждого выпуска отчёты падали бы в никуда, и
    выглядело бы это как «бот перестал читать».
    """
    return _PROJECTS_DIR.parent / "site_chats.json"


def _site_chats() -> dict[str, str]:
    try:
        raw = json.loads(_site_chats_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    if not isinstance(raw, dict):
        return {}
    found: dict[str, str] = {}
    for key, value in (raw.get("chats") or {}).items():
        name = str(value or "").strip()
        try:
            number = int(key)
        except (TypeError, ValueError):
            continue
        safe = _site_project_name(name)
        if number and safe:
            found[str(number)] = safe
    return found


def _site_chat_grants_path() -> Path:
    return _PROJECTS_DIR.parent / "site_chat_grants.json"


def _site_chat_access(chat_id: int, action: str, project: str = ""):
    import site_chat_access

    return site_chat_access.access(_site_chat_grants_path(),
                                  _env_str("DEVELOPAID_ADMIN_KEY", "").strip(),
                                  int(chat_id or 0), action, project)


def _site_chat_project(chat_id: int) -> str:
    """Only a current owner grant is authoritative; legacy metadata is not."""
    import site_chat_access

    try:
        with _site_chat_access(chat_id, "status") as project:
            return project
    except site_chat_access.AccessDenied:
        return ""


class SiteChatAccessRequest(BaseModel):
    secondary_sales: str = ""
    chat_id: int
    project: str
    title: str = ""
    key: str = ""


@app.middleware("http")
async def _site_chat_access_private_response(request: Request, call_next):
    response = await call_next(request)
    if request.url.path in {"/monitor/site-chats/access", "/monitor/site-chats/authorize",
                            "/monitor/site-chats/revoke", "/monitor/sales-followups",
                            "/internal/monitor/sales-followups"}:
        # Custom key headers are not an HTTP cache partition. Include denials
        # and validation responses as well as successful owner operations.
        response.headers["Cache-Control"] = "private, no-store"
    return response


@app.post("/monitor/site-chats/authorize", include_in_schema=False)
def monitor_site_chat_authorize(req: SiteChatAccessRequest) -> dict[str, Any]:
    _require_admin_key(req.key, "Доступ проектной группы")
    name = _site_project_name(req.project)
    if req.chat_id >= 0 or not name:
        raise HTTPException(400, "Укажите проект и отрицательный Telegram ID группы.")
    import site_chat_access

    options = {}
    if req.secondary_sales:
        from market_search import secondary_sales
        import developaid_management_report as management
        pair = secondary_sales.config()
        if (not secondary_sales.available(pair) or pair["chat_id"] != req.chat_id
                or pair["primary"] != name or pair["secondary"] != req.secondary_sales
                or (management.sales_link(name) or {}).get("sales_project") != name
                or _site_chat_project(req.chat_id) != name):
            raise HTTPException(403, "Пара проектов для этой группы не подтверждена.")
        options["sales_pair"] = pair
    site_chat_access.authorize(_site_chat_grants_path(),
                              _env_str("DEVELOPAID_ADMIN_KEY", "").strip(), req.chat_id, name, **options)
    _site_chat_bind(req.chat_id, name, req.title)
    return {"chat_id": req.chat_id, "project": name, "authorized": True}


@app.post("/monitor/site-chats/revoke", include_in_schema=False)
def monitor_site_chat_revoke(req: SiteChatAccessRequest) -> dict[str, Any]:
    _require_admin_key(req.key, "Доступ проектной группы")
    import site_chat_access

    try:
        site_chat_access.revoke(_site_chat_grants_path(), req.chat_id, req.project)
    except site_chat_access.AccessDenied as exc:
        raise HTTPException(409, str(exc)) from exc
    # Preserve metadata, reports and the question/reply journal for reauthorization.
    return {"chat_id": req.chat_id, "project": req.project, "authorized": False}


@app.get("/monitor/site-chats/access", include_in_schema=False)
def monitor_site_chat_access() -> dict[str, Any]:
    _require_admin_key("", "Доступ проектных групп")
    titles = _site_chat_titles()
    chats = _site_chats()
    import site_chat_access

    for entry in site_chat_access.load(_site_chat_grants_path()).values():
        if isinstance(entry, dict) and isinstance(entry.get("grant"), dict):
            grant = entry["grant"]
            chats[str(grant.get("chat_id"))] = str(grant.get("project") or "")
    return {"chats": [{"chat_id": int(chat), "project": name,
                       "title": titles.get(chat, ""),
                       "authorized": _site_chat_project(int(chat)) == name}
                      for chat, name in sorted(chats.items()) if chat.lstrip("-").isdigit()]}


def _site_chat_titles() -> dict[str, str]:
    """Названия привязанных чатов — для /status. Привязки старше этого поля
    названия не имеют, пока из чата не придёт следующий отчёт."""
    try:
        raw = json.loads(_site_chats_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    titles = raw.get("titles") if isinstance(raw, dict) else None
    return {str(k): str(v) for k, v in (titles or {}).items() if str(v or "").strip()}


def _site_chats_write(chats: dict[str, str], titles: dict[str, str]) -> None:
    path = _site_chats_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"chats": chats, "titles": titles}, ensure_ascii=False, indent=1),
                    encoding="utf-8")


def _site_chat_bind(chat_id: int, project: str, title: str = "") -> str:
    """Legacy metadata only. This helper never grants access to project data."""
    chats = _site_chats()
    titles = _site_chat_titles()
    key = str(int(chat_id or 0))
    name = _site_project_name(project)
    if str(project or "").strip() and not name:
        raise HTTPException(400, "Имя проекта не годится для каталога на диске: "
                                 "уберите косые черты и точки подряд.")
    if name:
        chats[key] = name
        if str(title or "").strip():
            titles[key] = str(title).strip()
    else:
        chats.pop(key, None)
        titles.pop(key, None)
    _site_chats_write(chats, titles)
    return name


def _site_chat_title_seen(chat_id: int, title: str) -> None:
    """Название привязанного чата с его же сообщения — пишется, только если
    поменялось: каждое сообщение в реестр не ходит."""
    key = str(int(chat_id or 0))
    title = str(title or "").strip()
    chats = _site_chats()
    if not title or key not in chats:
        return
    titles = _site_chat_titles()
    if titles.get(key) != title:
        titles[key] = title
        _site_chats_write(chats, titles)


def site_chat_bindings(*, authorized_chats: dict[str, str] | None = None) -> list[dict[str, Any]]:
    """Привязки чатов по проектам и когда из них последний раз что-то легло.

    Владелец (24.10.2026, на /status, где был виден только чат продаж): «про
    стройку и монитор ни слова». Счётчик бота живёт в памяти воркера с его
    запуска; привязки и сами отчёты — на ядре, и ответ берётся отсюда.
    """
    import developaid_management_report as management_report
    import developaid_monitor as monitor
    from market_search import sales_store

    titles = _site_chat_titles()
    projects: dict[str, list[str]] = {}
    project_chat_ids: dict[str, list[int]] = {}
    chats = _site_chats() if authorized_chats is None else authorized_chats
    for key in sorted(chats):
        project = (_site_chat_project(int(key)) if authorized_chats is None else chats[key])
        if project:
            projects.setdefault(project, []).append(titles.get(key) or "")
            project_chat_ids.setdefault(project, []).append(int(key))
    out = []
    for project, chats in sorted(projects.items()):
        daily = monitor._project_dir(project) / "daily"
        days = sorted(path.stem for path in daily.glob("*.json")) if daily.is_dir() else []
        sales_project = ((management_report.sales_link(project) or {}).get("sales_project") or "")
        sales_last = ""
        if sales_project:
            kept = sales_store.load(sales_store.default_dir(), sales_project)
            messages = ((((kept.get("sources") or {}).get("salesroom") or {}).get("data") or {})
                        .get("messages") or [])
            sales_last = max((str(m.get("day") or "") for m in messages), default="")
        out.append({"project": project, "chats": chats, "chat_ids": project_chat_ids[project],
                    "site_last": days[-1] if days else "",
                    "sales_project": sales_project, "sales_last": sales_last})
    return out


def _krt_subscribers_path() -> Path:
    return _PROJECTS_DIR.parent / "krt_subscribers.json"


def _krt_subscribers() -> list[int]:
    try:
        raw = json.loads(_krt_subscribers_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    if not isinstance(raw, dict):
        return []
    found: list[int] = []
    for value in raw.get("chat_ids") or []:
        try:
            number = int(value)
        except (TypeError, ValueError):
            continue
        if number and number not in found:
            found.append(number)
    return sorted(found)


def _krt_subscribe(chat_id: int, wanted: bool) -> bool:
    """Включает или выключает подписку. Возвращает состояние ПОСЛЕ правки.

    Возвращаем состояние, а не «сделано»: повторное «подписаться» и настоящая
    подписка на экране обязаны выглядеть одинаково, иначе человек жмёт кнопку
    второй раз, чтобы убедиться, и снимает подписку.
    """
    chat_id = int(chat_id or 0)
    if not chat_id:
        return False
    current = _krt_subscribers()
    if wanted and chat_id not in current:
        current.append(chat_id)
    elif not wanted and chat_id in current:
        current.remove(chat_id)
    path = _krt_subscribers_path()
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"chat_ids": sorted(set(current))},
                                   ensure_ascii=False), encoding="utf-8")
    except OSError as exc:
        raise HTTPException(status_code=503, detail=f"Подписка не сохранена: {exc}")
    return chat_id in current

# --- рассылки бота -----------------------------------------------------------
# Бот пишет в чат сам, без вопроса, по четырём поводам. Выключателя у них не
# было ни одного: «/krt выкл» отвечало «подписка выключена» и владельца при
# этом не трогало вовсе — рассылка шла ему по признаку владельца, мимо
# подписки, — а нормативы, регистрации и ежедневная сводка выключателя не имели
# в принципе. Молчать по просьбе человека обязана КАЖДАЯ рассылка, иначе
# «как сделать, чтобы не писал» отвечается «никак».
#
# Список объявлен один раз: копий у него нет ровно потому же, почему нет копии
# VERSION — их негде обновлять. Отсюда его берут и бот, и его команда, и свод.
NOTIFICATION_CHANNELS = [
    # ключ, имя в чате, кому идёт, пока человек не сказал иначе
    ("krt", "Новые площадки КРТ", "subscribers"),
    ("normatives", "Изменения в нормативной базе", "owner"),
    ("profiles", "Новые регистрации", "owner"),
    ("digest", "Ежедневная сводка обращений", "owner"),
]
NOTIFICATION_CHANNEL_KEYS = [key for key, _title, _who in NOTIFICATION_CHANNELS]


def notification_channel_title(channel: str) -> str:
    for key, title, _who in NOTIFICATION_CHANNELS:
        if key == channel:
            return title
    return channel


def _notifications_path() -> Path:
    return _PROJECTS_DIR.parent / "chat_notifications.json"


def chat_notification_overrides() -> dict[str, dict[str, bool]]:
    """Что человек сказал про рассылки. Ключа нет — он не говорил ничего.

    Три состояния, а не два: «не задано», «включено» и «выключено». Отсутствие
    ключа читать как «выключено» нельзя — тогда первая же выкатка обнулила бы
    подписки; читать как «включено» нельзя тем более — выключенное вернулось бы
    само.
    """
    try:
        raw = json.loads(_notifications_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    chats = raw.get("chats") if isinstance(raw, dict) else None
    if not isinstance(chats, dict):
        return {}
    found: dict[str, dict[str, bool]] = {}
    for chat, value in chats.items():
        if not isinstance(value, dict):
            continue
        state = {key: bool(flag) for key, flag in value.items()
                 if key in NOTIFICATION_CHANNEL_KEYS and isinstance(flag, bool)}
        if state:
            found[str(chat)] = state
    return found


def notification_enabled(channel: str, *, owner: bool = False,
                         subscribed: bool = False,
                         override: dict[str, bool] | None = None) -> bool:
    # `override` — состояние ЭТОГО чата целиком, а не один флаг. Поданный сюда
    # булев флаг читался бы как «человек ничего не говорил»: правило молчало
    # бы верно, а список состояний рядом показывал бы обратное.
    """Получает ли этот чат эту рассылку. Один ответ на оба хоста.

    Решает ядро, а рассылает бот, и файла с решением у бота нет — поэтому
    правило принимает уже прочитанные признаки: ядро подаёт свои файлы, бот —
    карту, полученную вместе с очередью. Две реализации этого правила однажды
    разошлись бы, и обе выглядели бы верными.
    """
    if override is not None and not isinstance(override, dict):
        raise TypeError("override — состояние чата целиком, а не один флаг")
    said = (override or {}).get(channel)
    if said is not None:
        return bool(said)
    who = next((w for key, _title, w in NOTIFICATION_CHANNELS if key == channel), "owner")
    if who == "subscribers":
        # Владелец получает каталог и без подписки: он и есть тот, ради кого
        # тот читается. Но это УМОЛЧАНИЕ, а не признак владельца — сказанное
        # им «выключить» сильнее.
        return bool(subscribed or owner)
    return bool(owner)


def chat_notification_set(chat_id: int, channel: str, wanted: bool) -> bool:
    """Записывает сказанное человеком. Возвращает состояние ПОСЛЕ правки.

    Возвращаем состояние, а не «сделано»: повторное «выключить» и настоящая
    отписка на экране обязаны выглядеть одинаково.
    """
    chat_id = int(chat_id or 0)
    if not chat_id:
        return False
    if channel not in NOTIFICATION_CHANNEL_KEYS:
        raise HTTPException(status_code=400, detail=f"Нет такой рассылки: {channel}")
    chats = chat_notification_overrides()
    state = dict(chats.get(str(chat_id)) or {})
    state[channel] = bool(wanted)
    chats[str(chat_id)] = state
    path = _notifications_path()
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"chats": chats}, ensure_ascii=False, indent=1),
                        encoding="utf-8")
    except OSError as exc:
        raise HTTPException(status_code=503, detail=f"Настройка не сохранена: {exc}")
    return bool(wanted)


def krt_recipients() -> list[int]:
    """Кому идут новинки каталога, кроме владельцев.

    Подписка живёт двумя файлами по историческим причинам: прежний список
    подписчиков и сказанное человеком. Второй сильнее — иначе выключивший
    рассылку продолжал бы её получать, пока лежит в первом.
    """
    overrides = chat_notification_overrides()
    found = {int(chat) for chat in _krt_subscribers()}
    for chat, state in overrides.items():
        said = state.get("krt")
        if said is None:
            continue
        try:
            number = int(chat)
        except (TypeError, ValueError):
            continue
        if said:
            found.add(number)
        else:
            found.discard(number)
    return sorted(number for number in found if number)


class ChatNotificationRequest(BaseModel):
    chat_id: int = 0
    sign: str = ""
    channel: str = ""
    # None — «просто скажи, как сейчас». Узнавать состояние записью нельзя:
    # не дошедший второй запрос оставил бы человека с чужой настройкой.
    on: bool | None = None


class KrtSubscribeRequest(BaseModel):
    chat_id: int = 0
    sign: str = ""
    # None — «просто скажи, подписан ли». Узнавать состояние записью нельзя:
    # переключатель, который сперва отписывает, чтобы прочитать, оставляет
    # человека отписанным, если второй запрос не дошёл.
    on: bool | None = None


@app.post("/internal/krt/announcements")
def krt_announcements(req: WebLoginConfirmRequest) -> dict[str, Any]:
    """Новые площадки КРТ и кому их объявить. Только для своего хоста.

    Отдаём подписчиков тем же ответом, что и новинки: два запроса ради одного
    сообщения — это два места, где список может разъехаться со своей рассылкой.

    Очередь считает тот же `KrtRanking`, что помечает площадки «новыми» на
    экране: второй ответ на вопрос «это новое?» однажды разошёлся бы с первым,
    и в чат приехало бы не то, что видно в каталоге.
    """
    expected = _web_login_sign("krt-announcements", int(req.chat_id or 0))
    if not hmac.compare_digest(str(req.sign or "").encode("utf-8"),
                               expected.encode("utf-8")):
        raise HTTPException(status_code=403, detail="Подпись не сошлась.")
    take = getattr(app.state, "krt_announcements_take", None)
    if take is None:
        # Модуль торгов не установлен — сказать это честно. Пустой список
        # читался бы как «новых площадок нет».
        raise HTTPException(status_code=503,
                            detail="Каталог КРТ на этом хосте не установлен.")
    return {"announcements": take(), "subscribers": krt_recipients(),
            "notifications": chat_notification_overrides()}


@app.post("/internal/normatives/announcements")
def normatives_announcements(req: WebLoginConfirmRequest) -> dict[str, Any]:
    """Изменения в нормативной базе — для хоста с вебхуком. Подпись общая.

    Проверку источников ведёт ядро: до правовых порталов ходит оно. До
    api.telegram.org достаёт только хост с ботом, поэтому ядро копит находки,
    а он их объявляет — тот же путь, что у знакомств и новинок каталога КРТ.
    """
    expected = _web_login_sign("normatives-announcements" + ":" + req.name, int(req.chat_id or 0))
    if not hmac.compare_digest(str(req.sign or "").encode("utf-8"),
                               expected.encode("utf-8")):
        raise HTTPException(status_code=403, detail="Подпись не сошлась.")
    take = getattr(app.state, "normatives_announcements_take", None)
    if take is None:
        # Реестра на этом хосте нет — сказать это честно: пустой список
        # читался бы как «в нормативной базе ничего не менялось».
        raise HTTPException(status_code=503,
                            detail="Нормативный реестр на этом хосте не установлен.")
    command = json.loads(req.name)
    if command["action"] == "inspect":
        return {"pending": len(take()), "notifications": chat_notification_overrides()}
    return app.state.normatives_delivery(command)


# Скрыт из схемы, как и все маршруты монитора: это дорога хост-хост под общей
# подписью, а не публичный метод. Правило держит
# `test_the_routes_are_hidden_and_gated` — оно и поймало пропуск на CI.
@app.post("/internal/monitor/daily", include_in_schema=False)
def internal_monitor_daily(req: SiteChatReportRequest) -> dict[str, Any]:
    """Отчёт из чата стройки: бот на Render принял, ядро сохранило.

    Ядро до api.telegram.org не достаёт, а монитор живёт на ядре — значит
    дорога та же, что у уведомлений: подпись общим токеном бота. Разбор при
    этом один на всех (`store_daily_report`), второго не заводим: он однажды
    разошёлся бы с тем, что читает маршрут загрузки.
    """
    expected = _web_login_sign("monitor-daily", int(req.chat_id or 0))
    if not hmac.compare_digest(str(req.sign or "").encode("utf-8"),
                               expected.encode("utf-8")):
        raise HTTPException(status_code=403, detail="Подпись не сошлась.")
    import site_chat_access

    try:
        with _site_chat_access(req.chat_id, "daily", req.project) as project:
            # Incoming reports never change a binding, even with a signed transport.
            if not req.text:
                return {"bound": project}
            _site_chat_title_seen(req.chat_id, req.title)
            import developaid_monitor_daily as daily

            try:
                stored = daily.store_daily_report(project, req.text, req.taken_at or None)
            except ValueError as exc:
                raise HTTPException(400, str(exc)) from exc
            return {"bound": project, "stored": stored}
    except site_chat_access.AccessDenied as exc:
        raise HTTPException(403, str(exc)) from exc


class SalesChatRequest(BaseModel):
    """Отчёт отдела продаж из группового чата — от бота к ядру.

    Модель — выше маршрута, по той же причине, что у `SiteChatReportRequest`.
    """

    chat_id: int = 0
    sign: str = ""
    title: str = ""
    author: str = ""
    text: str = ""
    taken_at: str = ""
    project: str = ""
    action: str = "report"
    batch_id: str = ""
    message_id: int = 0
    author_id: int = 0
    telegram_date: int = 0
    reply_to_id: int = 0
    reply_text: str = ""
    reply_from_id: int = 0
    reply_is_bot: bool = False


@app.post("/internal/monitor/sales-chat", include_in_schema=False)
def internal_monitor_sales_chat(req: SalesChatRequest) -> dict[str, Any]:
    """Отчёт из чата отдела продаж: бот принял, ядро дописало в источник.

    Чат разрешён владельцем через закрытый кабинет; отчёт ложится в
    проект отчёта о продажах, связанный с ним на странице сводки, — источник
    «чат отдела продаж», тот же, что даёт выгрузка чата. Подпись — своим кодом.
    """
    expected = _web_login_sign("monitor-sales", int(req.chat_id or 0))
    if not hmac.compare_digest(str(req.sign or "").encode("utf-8"),
                               expected.encode("utf-8")):
        raise HTTPException(status_code=403, detail="Подпись не сошлась.")
    import site_chat_access
    from market_search import sales_dialogue, sales_store

    try:
        with _site_chat_access(req.chat_id, "sales:reply" if req.action == "candidate" else "sales:" + req.action, req.project) as project:
            if req.action == "send":
                return {"bound": project, "authorized": True}
            with sales_dialogue.origin_lock(sales_store.default_dir()):
                return _apply_sales_chat(req, project)
    except site_chat_access.AccessDenied as exc:
        raise HTTPException(403, str(exc)) from exc


def _apply_sales_chat(req: SalesChatRequest, project: str) -> dict[str, Any]:
    """Only under the current owner grant and the origin lock."""
    import developaid_management_report as management_report

    sales_project = ((management_report.sales_link(project) or {}).get("sales_project") or "")
    if req.action == "candidate":
        if not sales_project:
            return {"candidate": False}
        from market_search import sales_followups, sales_store
        return sales_followups.ingest(sales_store.default_dir(), sales_project,
            _sales_followup_scope(project, req.chat_id), message_id=req.message_id,
            reply_to_id=0, quoted="", text=req.text, author_id=req.author_id,
            author=req.author, telegram_date=req.telegram_date, candidate=True)
    if req.action == "reply":
        from market_search import sales_dialogue, sales_questions, sales_store

        bot_id = str(_telegram_token() or "").partition(":")[0]
        ours = (bot_id.isdigit() and int(bot_id) == req.reply_from_id and req.reply_is_bot)
        if not ours or req.reply_to_id <= 0 or not sales_dialogue.is_question(req.reply_text):
            return {"reply_saved": False}
        where = sales_store.default_dir()
        # Never search other projects' journals using caller-supplied quotes.
        # Reauthorizing this same scope restores its own durable dialogue.
        batches = (sales_dialogue.load(where, sales_project)["batches"].values()
                   if sales_project else [])
        known, pending = [], []
        for batch in batches:
            if batch["chat_id"] != req.chat_id:
                continue
            if batch["message_id"] == req.reply_to_id:
                known.append(batch)
            elif not batch["message_id"] and batch["text"] == req.reply_text:
                pending.append(batch)
        if len(known or pending) > 1:
            raise HTTPException(409, "Неоднозначный исходный вопрос продаж.")
        origin = sales_project if known or pending else ""
        # Неизвестные исторические вопросы хранятся отдельно, без приписывания
        # нынешнему проекту. Telegram ID сообщения уникален только ВНУТРИ чата.
        target = where if origin else where / "unattributed"
        key = origin or str(req.chat_id)
        followup_error = ""
        receipt_error = ""
        if origin:
            from market_search import sales_followups
            try:
                # Write-ahead event + full Telegram provenance before the raw
                # append: a crash between files cannot silently lose a checkpoint.
                sales_followups.ingest(where, origin, _sales_followup_scope(project, req.chat_id),
                    message_id=req.message_id, reply_to_id=req.reply_to_id, quoted=req.reply_text,
                    text=req.text, author_id=req.author_id, author=req.author, telegram_date=req.telegram_date)
            except (ValueError, RuntimeError) as exc:
                followup_error = str(exc)[:160]
        with sales_questions.lock(target, key):
            saved = sales_dialogue.reply(
                target, key, chat_id=req.chat_id, message_id=req.message_id,
                reply_to_id=req.reply_to_id, quoted=req.reply_text, text=req.text,
                author=req.author, author_id=req.author_id, telegram_date=req.telegram_date,
                allow_legacy=not bool(origin))
        if saved and origin:
            try:
                sales_followups.acknowledge(where, origin, _sales_followup_scope(project, req.chat_id),
                    message_id=req.message_id, reply_to_id=req.reply_to_id, text=req.text,
                    author_id=req.author_id, telegram_date=req.telegram_date)
            except (ValueError, RuntimeError, OSError) as exc:
                receipt_error = str(exc)[:160]
        return {"sales_project": origin, "reply_saved": saved,
                "reply_unattributed": not bool(origin), "followup_error": followup_error,
                "receipt_error": receipt_error}
    _site_chat_title_seen(int(req.chat_id or 0), req.title)
    from market_search import salesroom, sales_store
    if not sales_project:
        # Проект Монитора не связан с отчётом о продажах — дописывать некуда.
        # Это ответ, а не отказ: в /status видно, чего не хватает.
        return {"bound": project, "sales_project": ""}
    where = sales_store.default_dir()
    from market_search import sales_dialogue, sales_questions

    if req.action == "report":
        import site_chat_access
        from market_search import secondary_sales
        # The signed grant was verified under the still-held access lock.
        entry = site_chat_access.load(_site_chat_grants_path()).get(str(req.chat_id)) or {}
        pair = (entry.get("grant") or {}).get("sales_pair")
        if pair:
            if (pair != secondary_sales.config() or pair["chat_id"] != req.chat_id
                    or project != pair["primary"] or sales_project != project
                    or not secondary_sales.available(pair)):
                return {"bound": project, "sales_project": sales_project, "report_scope_mismatch": True}
            target = secondary_sales.destination(pair, req.text)
            if not target:
                return {"bound": project, "sales_project": sales_project, "report_scope_mismatch": True}
            if target == pair["secondary"]:
                # Inbound only. No access to the second project's dialogue or outgoing queue.
                where = secondary_sales.directory()
                with sales_questions.lock(where, target):
                    kept = sales_store.load(where, target)
                    if not secondary_sales.valid_snapshot(kept, target):
                        raise HTTPException(409, "Проверьте источник отчёта.")
                    current = ((kept.get("sources") or {}).get("salesroom") or {}).get("data")
                    updated = salesroom.append_message(current, str(req.taken_at or "")[:10],
                                                       str(req.author or ""), req.text)
                    if updated != current:
                        sales_store.save(where, target, {"salesroom": updated}, "Telegram")
                    return {"bound": project, "sales_project": target, "ask": "", "ask_id": ""}

    # Под одной блокировкой: дописать отчёт, собрать вопросы, записать
    # заданные. Два воркера с двумя отчётами разом не зададут вопрос дважды и
    # не потеряют сообщение друг друга.
    with sales_questions.lock(where, sales_project):
        if req.action == "delivered":
            return {"bound": project, "sales_project": sales_project,
                    "delivered": sales_dialogue.delivered(
                        where, sales_project, req.chat_id, req.batch_id, req.message_id)}
        if req.action != "report":
            raise HTTPException(400, "Неизвестное действие чата продаж.")
        if not salesroom.report_in_scope(req.text, project, sales_project):
            return {"bound": project, "sales_project": sales_project, "report_scope_mismatch": True,
                    "ask": "", "ask_id": ""}
        kept = sales_store.load(where, sales_project)
        current = ((kept.get("sources") or {}).get("salesroom") or {}).get("data")
        day = str(req.taken_at or "")[:10]
        updated = salesroom.append_message(current, day, str(req.author or ""), req.text,
                                           str(req.title or ""))
        sales_store.save(where, sales_project, {"salesroom": updated},
                         f"чат «{req.title or ''}» — бот")
        # Вопросы Платона в чат (владелец, 02.11.2026: «пусть пишет в чат, но
        # коротко и извиняюсь»; «и нельзя повторять вопросы»): только на новый
        # отчёт — повтор доставки Telegram ничего не задаёт, — и каждый вопрос
        # один раз (`sales_questions`).
        ask, ask_error, ask_id = "", "", ""
        if day and len(updated.get("messages") or []) > len((current or {}).get("messages") or []):
            contracting = (kept.get("sources") or {}).get("contracting") or {}
            try:
                payload = contracting.get("data") or {}
                source_day = (payload.get("as_of") if payload.get("as_of_provenance") == "uploader_declared"
                              else contracting.get("at"))
                found = sales_questions.questions(
                    salesroom.scoped_history(updated, project, sales_project),
                    contracting.get("data"), source_day, day,
                    set(sales_questions.load_asked(where, sales_project))
                    | sales_dialogue.asked_keys(where, sales_project),
                    snapshot=((kept.get("sources") or {}).get("chessboard") or {}).get("data"),
                    report_text=req.text)
                ask = sales_questions.message(found)
                if ask:
                    from market_search import sales_followups
                    for item in found:
                        if item.get("baseline"):
                            try:
                                item["baseline"]["source_sha256"] = sales_followups.digest(contracting.get("data"))
                                item["baseline"]["as_of"] = (contracting.get("data") or {}).get("as_of")
                                item["baseline"]["as_of_provenance"] = (contracting.get("data") or {}).get("as_of_provenance")
                            except (ValueError, TypeError):
                                item["baseline"]["source_sha256"] = ""
                    # Сначала записать, потом отправить: несработавшая отправка
                    # потеряет вопрос, а не повторит его.
                    sales_questions.remember(where, sales_project, found, day)
                    ask_id = sales_dialogue.prepare(where, sales_project, req.chat_id, found, day)
            except Exception as exc:  # noqa: BLE001
                # Отчёт уже сохранён; не задать вопрос лучше, чем повторить.
                ask, ask_error = "", str(exc)[:120]
    return {"bound": project, "sales_project": sales_project,
            "messages": len(updated.get("messages") or []), "ask": ask,
            "ask_error": ask_error, "ask_id": ask_id}


def _sales_followup_scope(project: str, chat_id: int) -> dict[str, Any]:
    """Caller already holds _site_chat_access; never reacquire its flock."""
    import site_chat_access
    import developaid_management_report as management
    from market_search import sales_followups
    link = management.sales_link(project) or {}
    sales_project = str(link.get("sales_project") or "")
    if not sales_project:
        raise HTTPException(409, "Проект не связан с отчётом о продажах.")
    grant = (site_chat_access.load(_site_chat_grants_path()).get(str(chat_id)) or {}).get("grant")
    return {"chat_id": chat_id, "monitor_project": project, "sales_project": sales_project,
            "grant_sha256": sales_followups.digest(grant), "link_sha256": sales_followups.digest(link)}


from pydantic import Field as _SalesFollowupField


class SalesFollowupRequest(BaseModel):
    chat_id: int = 0
    project: str = ""
    sales_project: str = ""
    key: str = ""
    sign: str = ""
    action: str = "status"
    details: dict[str, Any] = _SalesFollowupField(default_factory=dict)
    delivery_id: str = ""
    claim_id: str = ""
    attempt_id: str = ""
    message_id: int = 0
    error: str = ""


@app.post("/monitor/sales-followups", include_in_schema=False)
def monitor_sales_followups(req: SalesFollowupRequest) -> Any:
    """Owner metadata only; manager answers schedule checks through Telegram Reply."""
    _require_admin_key(req.key, "Контроль ответов отдела продаж")
    from fastapi.responses import JSONResponse
    import site_chat_access
    from market_search import sales_dialogue, sales_followups, sales_store, sales_questions
    try:
        with _site_chat_access(req.chat_id, "sales:send", req.project) as project:
            scope = _sales_followup_scope(project, req.chat_id)
            where, sales_project = sales_store.default_dir(), scope["sales_project"]
            if req.sales_project and req.sales_project != sales_project:
                raise HTTPException(409, "Связь с проектом продаж изменилась.")
            with sales_dialogue.origin_lock(where):
                if req.action == "attest":
                    value = sales_followups.attest(where, sales_project, req.details)
                elif req.action == "cancel":
                    sales_followups.stop(where, sales_project, req.chat_id)
                    value = {"cancelled": True}
                elif req.action == "status":
                    with sales_questions.lock(where, sales_project):
                        contracts, sha = sales_followups.source(where, sales_project)
                        state = sales_followups.load(where, sales_project)
                        state = dict(state, **{kind: {key: item for key, item in state[kind].items()
                            if item["scope"]["chat_id"] == req.chat_id and item["scope"]["monitor_project"] == project}
                            for kind in ("events", "deliveries")})
                        state["seen"] = [item for item in state["seen"] if item.startswith(str(req.chat_id) + ":")]
                        state["ingestions"] = {key:item for key,item in state["ingestions"].items()
                            if item["scope"]["chat_id"] == req.chat_id and item["scope"]["monitor_project"] == project}
                        value = {"scope": scope, "source_sha256": sha,
                                 "state": state,
                                 "batches": {key: batch for key, batch in sales_dialogue.load(where, sales_project)["batches"].items()
                                             if batch["chat_id"] == req.chat_id},
                                 "source_targets": [sales_followups.identity(row) for row in (contracts or {}).get("rows") or []]}
                else:
                    raise HTTPException(400, "Допустимы status, attest, cancel; ручного создания контроля нет.")
            return JSONResponse(value, headers={"Cache-Control": "private, no-store"})
    except site_chat_access.AccessDenied as exc:
        raise HTTPException(403, str(exc)) from exc
    except (ValueError, RuntimeError) as exc:
        raise HTTPException(409, str(exc)) from exc


@app.post("/internal/monitor/sales-followups", include_in_schema=False)
def internal_monitor_sales_followups(req: SalesFollowupRequest) -> dict[str, Any]:
    expected = _web_login_sign("sales-followups", 0)
    if not hmac.compare_digest(str(req.sign).encode(), expected.encode()):
        raise HTTPException(403, "Подпись не сошлась.")
    import site_chat_access
    from market_search import sales_dialogue, sales_followups, sales_store
    where = sales_store.default_dir()
    if req.action == "poll":
        references, errors = sales_followups.scopes(where)
        out, done = [], set()
        for old_project, old in references:
            scope_id = (old_project, old["chat_id"])
            if scope_id in done:
                continue
            done.add(scope_id)
            try:
                with _site_chat_access(old["chat_id"], "sales:send") as project:
                    current = _sales_followup_scope(project, old["chat_id"])
                    with sales_dialogue.origin_lock(where):
                        if current["sales_project"] != old_project:
                            sales_followups.stop(where, old_project, old["chat_id"], "Связь проекта изменена.")
                        else:
                            out.extend(dict(item, sales_project=old_project) for item in sales_followups.poll(where, old_project, current))
            except (site_chat_access.AccessDenied, HTTPException):
                try:
                    with sales_dialogue.origin_lock(where):
                        sales_followups.stop(where, old_project, old["chat_id"], "Доступ группы отозван или изменён.")
                except (ValueError, RuntimeError):
                    errors.append({"scope_id": sales_followups.digest(list(scope_id)), "error": "Не читается отозванный журнал контроля продаж."})
            except (ValueError, RuntimeError):
                errors.append({"scope_id": sales_followups.digest(list(scope_id)), "error": "Не читается журнал контроля продаж; отправка этого проекта остановлена."})
        return {"items": out, "errors": errors}
    try:
        with _site_chat_access(req.chat_id, "sales:send", req.project) as project:
            scope = _sales_followup_scope(project, req.chat_id)
            if scope["sales_project"] != req.sales_project:
                raise HTTPException(409, "Связь проекта изменилась.")
            with sales_dialogue.origin_lock(where):
                if req.action == "begin":
                    return sales_followups.begin(where, req.sales_project, scope, req.delivery_id, req.claim_id)
                if req.action == "receipt":
                    return {"saved": sales_followups.receipt(where, req.sales_project, scope,
                        req.delivery_id, req.attempt_id, req.message_id, req.error)}
                raise HTTPException(400, "Неизвестное действие контроля.")
    except site_chat_access.AccessDenied as exc:
        raise HTTPException(403, str(exc)) from exc


class SiteChatsRequest(BaseModel):
    """Кто спрашивает привязки чатов — от бота к ядру (выше маршрута, см. выше)."""

    chat_id: int = 0
    sign: str = ""


@app.post("/internal/monitor/site-chats", include_in_schema=False)
def internal_monitor_site_chats(req: SiteChatsRequest) -> dict[str, Any]:
    """Closed status metadata requires the exact current owner group scope."""
    expected = _web_login_sign("monitor-chats", int(req.chat_id or 0))
    if not hmac.compare_digest(str(req.sign or "").encode("utf-8"),
                               expected.encode("utf-8")):
        raise HTTPException(status_code=403, detail="Подпись не сошлась.")
    # A mailing subscription is not authorization to read closed project state.
    import site_chat_access

    try:
        with _site_chat_access(req.chat_id, "status") as project:
            state = site_chat_access.load(_site_chat_grants_path())
            owner_key = _env_str("DEVELOPAID_ADMIN_KEY", "").strip()
            allowed: dict[str, str] = {}
            for chat in _site_chats():
                try:
                    if site_chat_access.project(state, owner_key, int(chat), "status") == project:
                        allowed[chat] = project
                except site_chat_access.AccessDenied:
                    continue
            # Keep the grant lock until the scoped reads finish. Never load
            # other projects and filter them only after reading their data.
            return {"subscriber": True, "authorized": True, "chat_id": req.chat_id,
                    "projects": site_chat_bindings(authorized_chats=allowed)}
    except site_chat_access.AccessDenied:
        return {"subscriber": False, "projects": []}


@app.post("/internal/monitor/photo", include_in_schema=False)
def internal_monitor_photo(req: SitePhotoRequest) -> dict[str, Any]:
    """Снимок из чата стройки: бот на Render скачал, ядро сохранило.

    Подпись — общим токеном бота, как у отчётов (`internal_monitor_daily`),
    но своим кодом: подпись отчёта не должна открывать дорогу файлам.
    """
    expected = _web_login_sign("monitor-photo", int(req.chat_id or 0))
    if not hmac.compare_digest(str(req.sign or "").encode("utf-8"),
                               expected.encode("utf-8")):
        raise HTTPException(status_code=403, detail="Подпись не сошлась.")
    import site_chat_access
    import developaid_site_photos as site_photos

    try:
        with _site_chat_access(req.chat_id, "photo", req.project) as project:
            try:
                data = base64.b64decode(req.data or "", validate=True)
                stored = site_photos.store(project, data, req.photo_id, req.day, req.author,
                                           req.caption, req.at, req.message_id)
            except ValueError as exc:
                raise HTTPException(400, str(exc)) from exc
            return {"bound": project, "stored": {k: v for k, v in stored.items() if k != "data"}}
    except site_chat_access.AccessDenied as exc:
        raise HTTPException(403, str(exc)) from exc


@app.post("/internal/krt/subscribe")
def krt_subscribe(req: KrtSubscribeRequest) -> dict[str, Any]:
    """Подписка на новые площадки КРТ. Подпись — тем же общим токеном."""
    expected = _web_login_sign("krt-subscribe", int(req.chat_id or 0))
    if not hmac.compare_digest(str(req.sign or "").encode("utf-8"),
                               expected.encode("utf-8")):
        raise HTTPException(status_code=403, detail="Подпись не сошлась.")
    chat_id = int(req.chat_id or 0)
    if req.on is None:
        return {"subscribed": notification_enabled(
            "krt", subscribed=chat_id in _krt_subscribers(),
            override=chat_notification_overrides().get(str(chat_id)))}
    # Пишем в общее хранилище настроек, а не в прежний список: два ответа на
    # «получает ли этот чат каталог» однажды разошлись бы, и оба выглядели бы
    # верными. Прежний список остаётся читаемым — подписавшиеся до этой правки
    # не теряют подписку.
    return {"subscribed": chat_notification_set(chat_id, "krt", bool(req.on))}


@app.post("/internal/notifications")
def chat_notifications(req: ChatNotificationRequest) -> dict[str, Any]:
    """Что бот шлёт этому чату сам, без вопроса. Подпись — общим токеном.

    `chat_id=0` — отдать всю карту: бот забирает её раз в круг и решает по ней
    про владельцев, у которых своего файла нет.
    """
    expected = _web_login_sign("chat-notifications", int(req.chat_id or 0))
    if not hmac.compare_digest(str(req.sign or "").encode("utf-8"),
                               expected.encode("utf-8")):
        raise HTTPException(status_code=403, detail="Подпись не сошлась.")
    chat_id = int(req.chat_id or 0)
    if not chat_id:
        return {"chats": chat_notification_overrides()}
    if req.on is not None and req.channel:
        chat_notification_set(chat_id, str(req.channel), bool(req.on))
    return {"chat": chat_notification_overrides().get(str(chat_id)) or {},
            "subscribed": chat_id in _krt_subscribers()}


def _profile_announce(record: dict[str, Any]) -> None:
    """Новое знакомство — в чат владельцу. Молча, если сообщить нечем."""
    # Сказанное человеком сильнее признака владельца и на этом пути тоже:
    # выключатель, действующий только на одной из двух дорог, не выключатель.
    overrides = chat_notification_overrides()
    everyone = usage_admin_ids()
    admins = {chat for chat in everyone
              if notification_enabled("profiles", owner=True,
                                      override=overrides.get(str(chat)))}
    if everyone and not admins:
        # Выключено всеми, кому это шлют. Очередь НЕ копим: отложенное
        # молчание — это та же рассылка, только позже.
        return
    if not admins or not _telegram_token() or not _telegram_webhook_enabled():
        # Telegram здесь недоступен — знакомство ждёт того, у кого он есть.
        _profile_remember_announcement(record)
        return
    _telegram_send_profile_card(record, admins)


def _telegram_send_profile_card(record: dict[str, Any], admins: set[int]) -> None:
    lines = [
        "<b>Новая регистрация</b>",
        f"Имя: {html.escape(str(record.get('name') or '—'))}",
        f"Компания: {html.escape(str(record.get('company') or '—'))}",
    ]
    if record.get("role"):
        lines.append(f"Роль: {html.escape(str(record['role']))}")
    lines.append(f"Узнал(а) о нас: {html.escape(str(record.get('source') or '—'))}")
    if record.get("contact"):
        lines.append(f"Контакт: {html.escape(str(record['contact']))}")
    if record.get("telegram_name"):
        lines.append(f"Telegram: {html.escape(str(record['telegram_name']))}")
    lines.append(f"chat_id: <code>{int(record.get('chat_id') or 0)}</code>")
    for admin in sorted(admins):
        try:
            _telegram_send_message(admin, "\n".join(lines))
        except Exception:
            # Уведомление — не часть регистрации: анкета уже сохранена.
            pass


# ---------------------------------------------------------------------------
# Вход на сайт через телеграм-бота (решение владельца, 15.08.2026).
#
# Личность пользователя уже есть у бота — chat_id: на ней держатся проекты,
# сессии мини-приложения и журнал обращений. Сайт получает ту же личность без
# второй регистрации: страница просит одноразовый код, человек жмёт Start в
# боте по ссылке t.me/<бот>?start=login_<код>, бот подтверждает код, страница
# коротким опросом забирает подписанную сессию — ту же, что у мини-приложения,
# поэтому и проверка одна (`_telegram_verify_session`).
#
# Коды живут на ядре, как и проекты: бот на Render доносит подтверждение
# внутренним вызовом с подписью токеном бота, страница забирает сессию через
# пересылку — тем же путём, что /projects/*. Код одноразовый и короткоживущий,
# сессия входа длинная. Вход мягкий: смотреть и считать можно без него, за
# входом — сохранение проектов, Платон и PDF (они стоят денег или хранят
# данные). Без TELEGRAM_BOT_TOKEN весь механизм честно выключен: проверять
# подпись нечем, и порядок остаётся прежним.
# ---------------------------------------------------------------------------

_WEB_LOGIN_TTL_SECONDS = 300
_WEB_LOGIN_SESSION_SECONDS = 30 * 86400


def _web_login_dir() -> Path:
    directory = _PROJECTS_DIR.parent / "web_login"
    directory.mkdir(parents=True, exist_ok=True)
    return directory


def _web_login_path(code: str) -> Path:
    # Код приходит снаружи: всё, кроме нашего алфавита, — отказ, иначе «../»
    # уводит запись за пределы каталога (то же правило, что у проектов).
    if not re.fullmatch(r"[0-9a-f]{12}", str(code or "")):
        raise HTTPException(status_code=400, detail="Неверный код входа.")
    return _safe_child(_web_login_dir(), f"{code}.json",
                       http_detail="Неверный код входа.")


def _web_login_sign(code: str, chat_id: int) -> str:
    """Подпись внутреннего подтверждения: бот на Render и ядро делят токен."""
    token = _telegram_token()
    if not token:
        raise HTTPException(
            status_code=503,
            detail="TELEGRAM_BOT_TOKEN не задан — вход через бота недоступен.")
    raw = f"web-login:{code}:{int(chat_id)}".encode("utf-8")
    digest = hmac.new(token.encode("utf-8"), raw, hashlib.sha256).digest()[:20]
    return base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")


def _web_login_bot_username() -> str:
    # Ядро до api.telegram.org не достаёт (направление закрыто), getMe там не
    # проходит — имя бота задаётся переменной. На Render его знает getMe.
    return (str(_TELEGRAM_RUNTIME.get("username") or "")
            or _env_str("TELEGRAM_BOT_USERNAME", "").strip())


class WebLoginClaimRequest(BaseModel):
    code: str = ""


class FeedbackRequest(BaseModel):
    role: str = ""
    region: str = ""
    ratings: dict[str, Any] = {}
    problems: dict[str, Any] = {}
    impression: str = ""
    mistakes: str = ""
    projects: list[str] = []
    session: str = ""
    source: str = ""


def _feedback_clean(req: FeedbackRequest) -> dict[str, Any]:
    """Разбор анкеты: наружу выходит только то, о чём спрашивали.

    Поля приходят из браузера, то есть могут быть любыми. Профиль сверяется со
    списком, оценки — целые от одного до пяти, всё остальное режется по длине.
    Пустая оценка — это «не пользовался», и она не единица: непользовавшийся,
    засчитанный единицей, портит средние сильнее, чем отсутствие ответа.
    """
    groups = {group[0] for group in FEEDBACK_GROUPS}
    ratings: dict[str, int] = {}
    for key, value in (req.ratings or {}).items():
        if str(key) not in FEEDBACK_ITEMS:
            continue
        try:
            score = int(value)
        except (TypeError, ValueError):
            continue
        if 1 <= score <= 5:
            ratings[str(key)] = score
    # Комментарий — один на раздел: девять полей ввода это работа, за которую
    # никто не подписывался, а один на раздел человек пишет там, где ему есть
    # что сказать.
    problems = {str(key): str(value).strip()[:_USAGE_TEXT_LIMIT]
                for key, value in (req.problems or {}).items()
                if str(key) in groups and str(value or "").strip()}
    return {
        "role": req.role if req.role in FEEDBACK_ROLES else "",
        "region": req.region if req.region in FEEDBACK_REGIONS else "",
        "ratings": ratings,
        "problems": problems,
        "impression": str(req.impression or "").strip()[:_USAGE_TEXT_LIMIT],
        "mistakes": str(req.mistakes or "").strip()[:_USAGE_TEXT_LIMIT],
        "projects": [str(name).strip()[:80] for name in (req.projects or [])[:20]
                     if str(name or "").strip()],
        "source": _telegram_invite_source(req.source),
    }


@app.post("/feedback")
def feedback_submit(req: FeedbackRequest) -> dict[str, Any]:
    """Анкета обратной связи. Вход не требуется: гейт мягкий, а мнение того,
    кто не вошёл, нужно не меньше — он и бросил, скорее всего, раньше."""
    data = _feedback_clean(req)
    if not (data["ratings"] or data["impression"] or data["mistakes"]):
        raise HTTPException(status_code=400, detail="Анкета пустая.")
    usage_track("survey", surface="site",
                chat_id=_web_identity_chat_id(req.session),
                text=data["impression"], **data)
    return {"ok": True}


class InternalSummaryRequest(BaseModel):
    days: int = 30
    sign: str = ""


class InternalUserRequest(BaseModel):
    chat: int = 0
    name: str = ""
    surface: str = "telegram"
    kind: str = ""
    sign: str = ""


@app.post("/internal/user/touch")
def internal_user_touch(req: InternalUserRequest) -> dict[str, Any]:
    """Человек из бота — в реестр на ядре.

    `usage_track` пишет реестр там, где обслужен запрос, а бот живёт на Render:
    его пользователи обнулялись каждой выкаткой ровно так же, как анкеты
    (замечание владельца, 23.08.2026 — «в боте тоже всё обнуляется, не видно
    никакой истории»). Реестр один и лежит на ядре, рядом с профилями.
    """
    chat = int(req.chat or 0)
    expected = _web_login_sign("user-touch", chat)
    if not hmac.compare_digest(str(req.sign or "").encode("utf-8"),
                               expected.encode("utf-8")):
        raise HTTPException(status_code=403, detail="Подпись не сошлась.")
    if not chat:
        raise HTTPException(status_code=400, detail="Нужен chat.")
    users_touch(chat, surface=str(req.surface or "telegram"),
                kind=str(req.kind or ""), name=str(req.name or ""))
    return {"ok": True}


class InternalUsersListRequest(BaseModel):
    sign: str = ""


@app.post("/internal/users/list")
def internal_users_list(req: InternalUsersListRequest) -> dict[str, Any]:
    """Весь реестр людей — чтобы бот восстановил историю после выкатки.

    Реестр бота лежит в sqlite на Render и умирает вместе с контейнером:
    «в боте тоже всё обнуляется, не видно никакой истории» (владелец,
    23.08.2026). Ядро отдаёт свою копию, и бот на старте наполняет из неё свою
    таблицу — история перестаёт зависеть от того, когда была последняя выкатка.
    """
    expected = _web_login_sign("users-list", 0)
    if not hmac.compare_digest(str(req.sign or "").encode("utf-8"),
                               expected.encode("utf-8")):
        raise HTTPException(status_code=403, detail="Подпись не сошлась.")
    records: list[dict[str, Any]] = []
    try:
        paths = sorted(_users_dir().glob("*.json"))
    except OSError:
        paths = []
    for path in paths:
        try:
            record = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if isinstance(record, dict) and int(record.get("chat") or 0):
            records.append(record)
    return {"users": records}


class InternalSurveyRequest(BaseModel):
    record: dict[str, Any] = {}
    sign: str = ""


@app.post("/internal/survey/save")
def internal_survey_save(req: InternalSurveyRequest) -> dict[str, Any]:
    """Анкета из бота — на хранение к ядру.

    Бот живёт на Render, где диск кончается вместе с контейнером: анкета,
    заполненная в чате, переживала ровно до следующей выкатки. Хранилище одно
    и лежит на ядре, рядом с профилями; подпись — общим токеном бота, как у
    свода: анкета несёт слова человека и посторонним не отдаётся.
    """
    record = req.record if isinstance(req.record, dict) else {}
    chat = int(record.get("chat") or 0)
    expected = _web_login_sign("survey-save", chat)
    if not hmac.compare_digest(str(req.sign or "").encode("utf-8"),
                               expected.encode("utf-8")):
        raise HTTPException(status_code=403, detail="Подпись не сошлась.")
    record.setdefault("kind", "survey")
    name = survey_store(record)
    if not name:
        raise HTTPException(status_code=500, detail="Анкета не сохранена.")
    users_touch(chat, surface=str(record.get("surface") or "telegram"),
                kind="survey", name=str(record.get("name") or ""))
    return {"ok": True, "stored": name}


@app.post("/internal/usage/summary")
def internal_usage_summary(req: InternalSummaryRequest) -> dict[str, Any]:
    """Свод учёта и анкет этого хоста — для того, у кого есть Telegram.

    Журнал пишется там, где обслужен запрос: сайт живёт на ядре, бот на Render,
    и `/survey` в боте видел только свою половину — анкеты, заполненные на
    сайте, не показывались никому (18.08.2026). Подпись — общим токеном бота,
    как у подтверждения входа: свод несёт свободные тексты людей и посторонним
    не отдаётся.
    """
    days = max(1, min(365, int(req.days or 30)))
    expected = _web_login_sign("usage-summary", days)
    if not hmac.compare_digest(str(req.sign or "").encode("utf-8"),
                               expected.encode("utf-8")):
        raise HTTPException(status_code=403, detail="Подпись не сошлась.")
    return {"usage": usage_summary(days), "survey": survey_summary(days),
            # Знакомства лежат здесь же, на ядре: у бота их нет вовсе, а
            # вопрос «сколько зарегистрировалось» задают ему.
            "registry": profile_registry_summary(days),
            # Пользователи — вход через телеграм. Реестр лежит на ядре и
            # переживает выкатку, в отличие от sqlite бота на Render.
            "users": users_registry_summary(days),
            # Сырые события — чтобы выгрузка собиралась из обеих половин, а не
            # из той, что пережила последнюю выкатку.
            "events": usage_events(days)}


@app.get("/auth/telegram/qr", include_in_schema=False)
def web_login_qr(code: str = "") -> Response:
    """QR со ссылкой входа: подтвердить с телефона, когда на компьютере нет
    Telegram.

    На десктопе без приложения ссылка `t.me/…` открывает страницу «поставьте
    Telegram», и вход упирается в тупик (замечание владельца, 18.08.2026).
    Код тот же самый и живёт те же минуты — QR не даёт новых прав, он лишь
    переносит ссылку на другой экран.
    """
    if not re.fullmatch(r"[0-9a-f]{6,64}", str(code or "")):
        raise HTTPException(status_code=400, detail="Код входа не похож на код.")
    username = _web_login_bot_username()
    if not username:
        raise HTTPException(status_code=503, detail="Имя бота неизвестно: задайте TELEGRAM_BOT_USERNAME.")
    try:
        import segno
    except Exception:
        # Образ собран без библиотеки — это не повод ронять вход: страница
        # покажет ссылку, а QR спрячет.
        raise HTTPException(status_code=503, detail="QR на этом сервере не собран.")
    buffer = io.BytesIO()
    segno.make(f"https://t.me/{username}?start=login_{code}", error="m").save(
        buffer, kind="svg", scale=4, border=2, dark="#111111")
    return Response(buffer.getvalue(), media_type="image/svg+xml",
                    headers={"Cache-Control": "no-store"})


@app.post("/auth/telegram/start")
def web_login_start() -> dict[str, Any]:
    """Одноразовый код входа и ссылка на бота."""
    if not _telegram_token():
        raise HTTPException(
            status_code=503,
            detail="Вход через Telegram не настроен на этом сервере.")
    remote = _projects_remote_url("/auth/telegram/start")
    if remote:
        data = _core_post(remote, {}, 30.0)
    else:
        code = hashlib.sha256(os.urandom(32)).hexdigest()[:12]
        path = _web_login_path(code)
        temporary = path.with_suffix(".tmp")
        temporary.write_text(json.dumps({"created": time.time()}), encoding="utf-8")
        temporary.replace(path)
        data = {"code": code}
    username = _web_login_bot_username()
    if not username:
        raise HTTPException(
            status_code=503,
            detail="Имя бота неизвестно: задайте TELEGRAM_BOT_USERNAME.")
    return {
        "code": data["code"],
        "link": f"https://t.me/{username}?start=login_{data['code']}",
        "display_code": _web_login_display(data["code"]),
        "ttl_seconds": _WEB_LOGIN_TTL_SECONDS,
    }


def _web_login_display(code: str) -> str:
    """Код входа так, как его сверяют глазами: на странице и в боте одинаково.

    Сверка нужна, потому что ссылку входа может прислать чужой человек: он
    запросил код у себя, и если бот подтвердит вход молча, сессию заберёт он.
    """
    code = str(code or "").lower()
    return "-".join(code[i:i + 4] for i in range(0, len(code), 4)).upper()


def _web_login_record(code: str) -> tuple[Path, dict[str, Any]]:
    path = _web_login_path(code)
    if not path.is_file():
        raise HTTPException(
            status_code=404,
            detail="Код входа не найден или истёк — запросите вход на сайте заново.")
    try:
        record = json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        record = {}
    if time.time() - float(record.get("created") or 0) > _WEB_LOGIN_TTL_SECONDS:
        path.unlink(missing_ok=True)
        raise HTTPException(
            status_code=410,
            detail="Код входа истёк — запросите вход на сайте заново.")
    return path, record


def _reports_login_binding(binding_sha256: str) -> str:
    if type(binding_sha256) is not str or not re.fullmatch(r"[0-9a-f]{64}", binding_sha256):
        raise HTTPException(status_code=400, detail="Подтверждение браузера недействительно.")
    return binding_sha256


def _reports_login_start(binding_sha256: str) -> dict[str, Any]:
    """Use the bot's native challenge, restricted to this reports browser.

    This helper is server-only. A reports challenge cannot issue the site's
    general Telegram session, even when its link/code becomes visible.
    """
    from agent_access import write_json as reports_write_json
    binding = _reports_login_binding(binding_sha256)
    if not _telegram_token():
        raise HTTPException(status_code=503, detail="Вход через Telegram не настроен.")
    if _projects_remote_url("/auth/telegram/start"):
        raise HTTPException(status_code=503, detail="Откройте отчёты на основном адресе DevelopAid.")
    username = _web_login_bot_username()
    if not username:
        raise HTTPException(status_code=503, detail="Вход через бота сейчас недоступен.")
    code = hashlib.sha256(os.urandom(32)).hexdigest()[:12]
    path = _web_login_path(code)
    reports_write_json(path, {"created": time.time(), "purpose": "reports", "binding_sha256": binding})
    return {"code": code, "link": f"https://t.me/{username}?start=login_{code}",
            "display_code": _web_login_display(code), "ttl_seconds": _WEB_LOGIN_TTL_SECONDS}


def _reports_login_record(code: str, binding_sha256: str) -> tuple[Path, dict[str, Any]]:
    binding = _reports_login_binding(binding_sha256)
    path, record = _web_login_record(code)
    if record.get("purpose") != "reports" or not hmac.compare_digest(
            str(record.get("binding_sha256") or "").encode("utf-8"), binding.encode("ascii")):
        raise HTTPException(status_code=403, detail="Вход относится к другому браузеру.")
    return path, record


def _reports_login_claim(code: str, binding_sha256: str) -> dict[str, Any]:
    """Consume only a bound reports challenge; no general-purpose session."""
    from site_chat_access import locked as reports_locked
    path = _web_login_path(code)
    with reports_locked(path):
        path, record = _reports_login_record(code, binding_sha256)
        chat = record.get("chat_id")
        if type(chat) is not int or chat <= 0:
            return {"ready": False}
        path.unlink()
    # A confirmed, not-yet-authorized person must appear in administration.
    users_touch(chat, surface="reports", kind="login", name=str(record.get("telegram_name") or "")[:80])
    return {"ready": True, "chat_id": chat}


def _reports_login_cancel(code: str, binding_sha256: str) -> None:
    """Best-effort cleanup can never cancel the site's or another browser's login."""
    from site_chat_access import locked as reports_locked
    try:
        path = _web_login_path(code)
        with reports_locked(path):
            path, _ = _reports_login_record(code, binding_sha256)
            path.unlink(missing_ok=True)
    except HTTPException:
        return


def _web_login_confirm(code: str, chat_id: int, name: str = "") -> dict[str, Any]:
    """Связывает код с chat_id. Зовётся ботом — локально или через ядро.

    Имя из Telegram передаётся тем же запросом: анкета знакомства подставляет
    его в поле, чтобы человек правил, а не набирал.
    """
    remote = _projects_remote_url("/auth/telegram/confirm")
    if remote:
        return _core_post(
            remote,
            {"code": code, "chat_id": int(chat_id), "name": str(name or ""),
             "sign": _web_login_sign(code, chat_id)},
            30.0)
    from site_chat_access import locked as reports_locked
    from agent_access import write_json as reports_write_json
    path = _web_login_path(code)
    with reports_locked(path):
        path, record = _web_login_record(code)
        if record.get("purpose") == "reports":
            if chat_id <= 0:
                raise HTTPException(status_code=400, detail="Подтвердите вход личным аккаунтом Telegram.")
            confirmed_chat = record.get("chat_id")
            if confirmed_chat and confirmed_chat != int(chat_id):
                raise HTTPException(status_code=409, detail="Этот вход уже подтверждён другим аккаунтом.")
            record["telegram_name"] = str(name or "")[:80]
        record["chat_id"] = int(chat_id)
        record["confirmed"] = time.time()
        reports_write_json(path, record)
    _profile_remember_telegram_name(int(chat_id), name)
    return {"ok": True}


@app.post("/auth/telegram/confirm")
def web_login_confirm(req: WebLoginConfirmRequest) -> dict[str, Any]:
    """Внутренний приём подтверждения от бота: подпись — токеном бота."""
    expected = _web_login_sign(req.code, req.chat_id)
    # Байтами: `compare_digest` отказывается от строк с не-ASCII, а снаружи
    # может прийти что угодно.
    if not hmac.compare_digest(str(req.sign or "").encode("utf-8"),
                               expected.encode("utf-8")):
        raise HTTPException(status_code=403, detail="Подпись подтверждения не сошлась.")
    if not int(req.chat_id or 0):
        raise HTTPException(status_code=400, detail="Пустой chat_id.")
    return _web_login_confirm(req.code, int(req.chat_id), req.name)


@app.post("/auth/telegram/claim")
def web_login_claim(req: WebLoginClaimRequest) -> dict[str, Any]:
    """Страница забирает сессию по коду. Код сгорает при выдаче."""
    remote = _projects_remote_url("/auth/telegram/claim")
    if remote:
        return _core_post(remote, {"code": req.code}, 30.0)
    from site_chat_access import locked as reports_locked
    path = _web_login_path(req.code)
    with reports_locked(path):
        path, record = _web_login_record(req.code)
        if record.get("purpose") == "reports":
            raise HTTPException(status_code=403, detail="Этот вход предназначен только для приложения отчётов.")
        chat_id = int(record.get("chat_id") or 0)
        if not chat_id:
            return {"ready": False}
        path.unlink(missing_ok=True)
    session = _telegram_session(chat_id, [], lifetime_seconds=_WEB_LOGIN_SESSION_SECONDS)
    profile = profile_read(chat_id)
    return {"ready": True, "session": session, "chat_id": chat_id,
            "profile_complete": profile_complete(profile), "profile": profile}


def _web_identity_chat_id(session: str) -> int:
    """chat_id из сессии входа; 0 — сессии нет или подпись не сошлась."""
    if not str(session or "").strip():
        return 0
    try:
        return int(_telegram_verify_session(session).get("chat_id") or 0)
    except HTTPException:
        return 0


def _web_access_allowed(session: str, key: str) -> bool:
    """Пропуск к платным поверхностям: сессия входа или ключ администратора."""
    if _web_identity_chat_id(session):
        return True
    secret = _env_str("DEVELOPAID_ADMIN_KEY", "").strip()
    return bool(secret and key
                and hmac.compare_digest(str(key).encode("utf-8"), secret.encode("utf-8")))


def team_chat_ids() -> set[int]:
    """Команда владельца: администраторы и явный список `DEVELOPAID_TEAM_IDS`
    (по умолчанию пуст — решение владельца 22.10.2026)."""
    ids = set(usage_admin_ids())
    for piece in re.split(r"[,\s;]+", _env_str("DEVELOPAID_TEAM_IDS", "") or ""):
        if piece.strip().lstrip("-").isdigit():
            ids.add(int(piece.strip()))
    return ids


def team_access_allowed(session: str, key: str) -> bool:
    """«Команда владельца» — отдельный от «вошёл» уровень (торги и т.п.).
    Монитор, сводку и споры она НЕ открывает: там только `admin_key_allowed`.
    Команда — ключ администратора, ключ кабинета рынка или вход
    человека из `team_chat_ids()`. Демо-ссылка — никогда: её просмотр
    разделов решает `demo_section_problem` в `_require_team_access`."""
    secret = _env_str("DEVELOPAID_ADMIN_KEY", "").strip()
    if secret and key and hmac.compare_digest(str(key).encode("utf-8"), secret.encode("utf-8")):
        return True
    team_key = globals().get("_access_team_key")
    if callable(team_key) and team_key():
        return True
    chat = _web_identity_chat_id(session)
    demo = globals().get("demo_chat")
    if not chat or (callable(demo) and demo(chat)):
        return False
    return chat in team_chat_ids()


# Раздел демо-ссылки для каждой проверки команды — явная карта по `what`.
# Чего в карте нет (споры, рассылка без своего раздела), демо закрыто всегда.
_TEAM_DEMO_BLOCKS = {"Монитор проекта": "monitor", "Сводка руководству": "report"}


# Монитор, сводка руководству и споры — только ключ администратора (решение
# владельца 02.11.2026: «убрать доступ к блоку report и monitor для всех кроме
# обладателя ключа администратор»). Ключ кабинета рынка, вход через Telegram
# (команда и админы по chat_id) и демо-ссылки эти разделы не открывают.
ADMIN_KEY_ONLY_SECTIONS = frozenset({"Монитор проекта", "Сводка руководству",
                                     "Споры и претензии"})
ADMIN_KEY_ONLY_DENIED = "Раздел доступен только по ключу администратора."
# Ключ едет полем тела или этим заголовком (GET-маршрутам — чтобы не попасть в адрес).
ADMIN_KEY_HEADER = "x-developaid-admin-key"


def _admin_key_from_request() -> str:
    current = globals().get("_access_request")
    request = current() if callable(current) else None
    if request is None:
        return ""
    return str(request.headers.get(ADMIN_KEY_HEADER) or "")


def admin_key_allowed(key: str) -> bool:
    """ЕДИНСТВЕННОЕ решение «доступ к монитору и сводке»: ключ администратора.
    Не задан `DEVELOPAID_ADMIN_KEY` — закрыто для всех (fail closed)."""
    secret = _env_str("DEVELOPAID_ADMIN_KEY", "").strip()
    if not secret:
        return False
    for candidate in (str(key or "").strip(), _admin_key_from_request().strip()):
        if candidate and hmac.compare_digest(candidate.encode("utf-8"), secret.encode("utf-8")):
            return True
    return False


def admin_key_gate_state() -> dict[str, Any]:
    """Для /health: закрыты ли разделы для всех и почему (сам ключ не выдаётся)."""
    configured = bool(_env_str("DEVELOPAID_ADMIN_KEY", "").strip())
    return {"sections": sorted(ADMIN_KEY_ONLY_SECTIONS), "admin_key_configured": configured,
            "reason": "" if configured else
            "DEVELOPAID_ADMIN_KEY не задан: монитор и сводка закрыты для всех."}


def _admin_gate_refused_via(key: str, session: str = "") -> str:
    try:
        demo = globals().get("demo_session_chat")
        if session and callable(demo) and demo(session):
            return "demo_link"
        if session and _web_identity_chat_id(session):
            return ("team_login" if _web_identity_chat_id(session) in team_chat_ids()
                    else "telegram_login")
        team_key = globals().get("_access_team_key")
        if callable(team_key) and team_key():
            return "market_key"
        current = globals().get("_access_request")
        request = current() if callable(current) else None
        if request is not None and request.cookies.get(globals().get("DEMO_COOKIE", "")):
            return "demo_link"
    except Exception:
        pass
    return "wrong_key" if str(key or "").strip() else "no_key"


def _require_admin_key(key: str, what: str, session: str = "") -> None:
    if admin_key_allowed(key):
        return
    log = logging.getLogger("developaid.access")
    if not _env_str("DEVELOPAID_ADMIN_KEY", "").strip():
        log.warning("admin-key gate closed for everyone: DEVELOPAID_ADMIN_KEY is not set (%s)", what)
    # Кого отрезало — видом пропуска, без chat_id и ключей: владелец видит в журнале,
    # кто ходил в раздел не по ключу администратора.
    log.info("admin-key gate refused %s via=%s", what, _admin_gate_refused_via(key, session))
    raise HTTPException(status_code=403, detail=f"«{what}»: {ADMIN_KEY_ONLY_DENIED}")


def _require_team_access(session: str, key: str, what: str, *, write: bool = True) -> None:
    """Пропуск к данным команды. Без токена бота механизм выключен, как и вход.

    Разделы `ADMIN_KEY_ONLY_SECTIONS` — только ключ администратора, всегда,
    в том числе без токена бота (`_require_admin_key`).

    `write=False` — маршрут только читает: его может открыть демо-ссылка с
    этим разделом (решает `demo_section_problem`). Умолчание — запись: новый
    маршрут закрыт демо, пока его явно не назвали чтением."""
    if what in ADMIN_KEY_ONLY_SECTIONS:
        _require_admin_key(key, what, session)
        return
    if not _telegram_token():
        return
    if team_access_allowed(session, key):
        return
    demo = globals().get("demo_session_chat")
    chat = demo(session) if callable(demo) else 0
    if chat:
        problem = demo_section_problem(chat, _TEAM_DEMO_BLOCKS.get(what, ""), write=write,
                                       what=what)
        if not problem:
            return
        raise HTTPException(status_code=403, detail=problem)
    if _web_identity_chat_id(session):
        raise HTTPException(
            status_code=403,
            detail=(f"{what} — раздел для команды владельца DevelopAid. Вход через Telegram "
                    "открывает расчёт и ваш личный кабинет, а данные проектов команды закрыты. "
                    "Если вы в команде, попросите владельца добавить вас."))
    _require_web_access("", "", what)


def _require_web_access(session: str, key: str, what: str) -> None:
    # Без токена бота проверять подпись нечем — механизм честно выключен, и
    # поведение остаётся прежним (открытым), а не запертым для всех.
    if not _telegram_token():
        return
    if _web_access_allowed(session, key):
        return
    raise HTTPException(
        status_code=401,
        detail=(f"{what} — после входа через Telegram. Нажмите «Войти через "
                "Telegram», подтвердите вход в боте и повторите."))


@app.post("/monitor/sales/recovery-1367", include_in_schema=False)
async def monitor_sales_recovery_1367(request: Request):
    from starlette.concurrency import run_in_threadpool
    from starlette.responses import JSONResponse
    import site_chat_access
    from market_search import sales_recovery

    import json

    key = request.headers.get(ADMIN_KEY_HEADER, "")
    media = request.headers.get("content-type", "").split(";", 1)[0].strip().lower()
    section = "Восстановление журнала продаж"
    if media != "application/json" or key:
        _require_admin_key(key, section)
    raw = bytearray()
    async for chunk in request.stream():
        if len(raw) + len(chunk) > 32768:
            raise HTTPException(413, "Слишком большой архив.")
        raw.extend(chunk)
    # Authenticate JSON like other Monitor routes, but never accept a
    # re-serialized archive or an apply instruction from a JSON envelope.
    if media == "application/json" and not key:
        try:
            payload = json.loads(raw)
        except (ValueError, RecursionError):
            payload = None
        candidate = payload.get("key") if isinstance(payload, dict) else None
        _require_admin_key(candidate if isinstance(candidate, str) else "", section)
    if request.query_params or media != "application/octet-stream" or not key:
        raise HTTPException(400, "Нужен исходный архив и ключ в заголовке.")
    try:
        result = await run_in_threadpool(
            sales_recovery.recover, bytes(raw), request.headers.get("x-confirm-snapshot"),
            key.strip(), _site_chat_grants_path())
    except site_chat_access.AccessDenied:
        raise HTTPException(403, "Нет действующего разрешения группы.") from None
    except (ValueError, KeyError, TypeError, AttributeError, OSError, RuntimeError):
        raise HTTPException(409, "Проверьте архив, привязку и версию журнала.") from None
    return JSONResponse(result, headers={"Cache-Control": "no-store"})
