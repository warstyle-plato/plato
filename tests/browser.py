"""Где взять браузер для проверок, которые решает браузер.

Геометрия, `let`-состояние страницы, порядок объявлений, дубль картинок — всё
это в исходнике выглядит одинаково у верного кода и у сломанного, и проверяет
это настоящий Chromium. Такие проверки есть, и на CI они не шли **ни разу**:
`tests-on-pr.yml` ставит зависимости и не ставит браузер, а тесты искали его по
зашитому пути и на его отсутствии делали `pytest.skip`. Снаружи «прошло» и «не
запускалось» выглядят одинаково — то самое «молчащая проверка неотличима от
отсутствующей».

Ответов на «где chromium» в наборе было СЕМЬ форм в двадцати двух местах, и все
они расходились. Одни держали НОМЕР СБОРКИ — величину playwright, которая
меняется с каждым его обновлением: в песочнице сейчас 1194, в образе прода уже
1234. Другие номер переживали, но держали каталог `/opt/pw-browsers`, а в образе
браузер лежит под `~/.cache/ms-playwright`. И все семь держали имя папки
`chrome-linux`, которое у свежего playwright уже `chrome-linux64`.

Своей восьмой копии здесь нет: у сервиса такой путь **уже есть** —
`browser_launch.executable_paths()`. Он ищет по имени файла, а не по пути
(`chromium-*/*/chrome`), то есть переживает и переименование папки; знает все
каталоги, где playwright держит браузеры; проверяет исполняемость. Написан он
был по настоящей поломке прода 20.08.2026, и повторять его хуже — значит
завести число, за которое никто не отвечает.

И главное, без чего первое не стоит ничего: **отсутствие браузера там, где он
обязан быть, — это падение, а не пропуск.** На CI и в образе он ставится,
значит его отсутствие означает сломанную установку, а пропуск об этом
промолчит и вернёт нас ровно туда, откуда пришли. Решает `REQUIRE_BROWSER`: она
взводится рядом с шагом установки в самом workflow, чтобы установка и
требование стояли в одном месте и не разошлись.

Запуск проверок этого файла:
python3 -m pytest tests/test_the_browser_is_found_not_remembered.py -q
"""

from __future__ import annotations

import contextlib
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import browser_launch  # noqa: E402


def chromium_path() -> Path | None:
    """Полный Chromium этой машины — или `None`, если его тут нет.

    Сначала проверяется явно заданный сервису полный браузер, затем первый
    `chrome` из его перебора. Headless shell не подходит: проверки страницы
    должны выполняться полным браузером с геометрией окна.
    """
    configured = os.environ.get("CHROMIUM_EXECUTABLE_PATH") or ""
    if configured:
        path = Path(configured)
        if (path.name in {"chrome", "chromium", "chromium-browser"}
                and path.is_file() and not path.is_symlink()
                and os.access(path, os.X_OK)):
            return path
    for path in browser_launch.executable_paths():
        if os.path.basename(path) == "chrome":
            return Path(path)
    return None


def browser_required() -> bool:
    """Обязан ли браузер быть на этой машине.

    Взводится в workflow рядом с установкой браузера. Пусто — машина человека
    или песочница, и пропуск там честен; взведено — установка обязана была
    сработать, и её несрабатывание должно быть видно красным.
    """
    said = (os.environ.get("REQUIRE_BROWSER") or "").strip().lower()
    return said not in ("", "0", "false", "no")


def _where_we_looked() -> str:
    """Что лежит в каталогах браузеров — словами.

    Пустой перебор и пустой образ выглядят одинаково («не нашли»), а причины у
    них разные: в первом случае промахнулись шаблоном, во втором установка не
    сработала. Сервис умеет отвечать на это (`cache_contents`), и отказ здесь
    говорит его ответом, а не своим пересказом.
    """
    try:
        contents = browser_launch.cache_contents()
    except Exception as exc:  # noqa: BLE001
        return f"перечислить каталоги не удалось: {exc}"
    return "; ".join(f"{root}: {', '.join(items) or 'пусто'}"
                     for root, items in contents.items())


def chromium_or_skip() -> Path:
    """Путь к chromium, либо пропуск с причиной, либо падение — смотря где мы.

    Зовётся из тела теста: `pytest.skip` и `pytest.fail` работают только оттуда.
    """
    import pytest

    try:
        import playwright.sync_api  # noqa: F401
    except Exception as exc:  # noqa: BLE001
        if browser_required():
            pytest.fail("браузер объявлен обязательным (REQUIRE_BROWSER), "
                        f"а пакет playwright не импортируется: {exc}")
        pytest.skip(f"playwright недоступен — {exc}")
    chrome = chromium_path()
    if chrome is None:
        if browser_required():
            pytest.fail(
                "браузер объявлен обязательным (REQUIRE_BROWSER), а полного "
                "chromium не нашлось. Значит `playwright install chromium` не "
                "сработала — и молчаливый пропуск здесь вернул бы набор в "
                "состояние, когда браузерные проверки не шли вовсе. "
                f"В каталогах браузеров лежит: {_where_we_looked()}")
        pytest.skip(f"chromium не найден. В каталогах браузеров: {_where_we_looked()}")
    return chrome


def _shutdown_server(server, thread, port: int) -> None:
    # Закрытая страница ещё не означает, что её /strategy-compare закончен.
    # Пока запрос жив, он читает общие provider/path/env следующей проверки.
    # Дожидаемся своего сервера и явно отказываем, если он не завершился.
    server.should_exit = True
    thread.join(timeout=60)
    if thread.is_alive():
        raise RuntimeError(f"сервер проверок на порту {port} не завершил свои запросы")


@contextlib.contextmanager
def serve(app, port: int):
    """Поднять приложение на 127.0.0.1:port и отдать адрес его корня.

    Страницу проверяют на том адресе, по которому её открывает человек.
    Открытая с диска (`file://`), она живёт в другом мире: её собственные
    запросы к `/tep/...` становятся `file:///tep/...`, и держались они на том,
    что Chromium такой запрос вообще выпускает, а playwright его перехватывает.
    В сборке 1194 это работало, в 151.0.7922.34 (playwright 1234) перестало —
    и две проверки покраснели на верном коде при первом же прогоне с браузером
    на CI. Схемы `file://` у продукта нет нигде: он отвечает по http, и
    проверять надо то, что видно.

    Пятнадцать проверок поднимают сервер своей копией этих строк — они
    остаются, пока их не свели сюда одной правкой; новой копии заводить незачем.
    """
    import threading
    import time

    import uvicorn

    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port,
                                           log_level="error"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    for _ in range(400):
        if server.started:
            break
        time.sleep(0.05)
    if not server.started:
        _shutdown_server(server, thread, port)
        raise RuntimeError(f"сервер проверок не поднялся на порту {port}")
    try:
        yield f"http://127.0.0.1:{port}"
    finally:
        _shutdown_server(server, thread, port)


# ---------------------------------------------------------------------------
# Ожидание итога расчёта — одно на все стенды страницы.
#
# Расчёт страницы (`calculate`) асинхронный и нумерованный: каждая правка
# поля и каждая загрузка зовут его заново, и ответ старшего номера
# отбрасывается. После `domcontentloaded` страница ещё грузится — ключевая
# ставка, расчёт, справочники, запуск из Telegram, — и на медленном раннере
# пауза «на глаз» (1,5 с) кончалась раньше первого ответа: проба читала
# `lastResult.tep` у null, а падение выглядело как сломанная страница.
# Проба, зовущая `calculate()` сама, получала null, если её перебивал расчёт
# загрузки, и отчёт рисовался по чужим вводным.
#
# Ответ страницы на «расчёт закончился» один: загрузка дошла до конца
# (`__developaidBooted`), расчёта в пути нет (`calcIdle`), итог есть
# (`lastResult`). Стенд ждёт его, а не время.
# ---------------------------------------------------------------------------

# Состояние расчёта словами — для отказа: «не дождались» без того, ЧЕГО не
# дождались, заставляет лезть в браузер.
CALC_STATE_JS = """() => {
  const box = document.getElementById('calcLocked');
  const locked = !!box && box.style.display !== 'none' && !!box.innerHTML;
  return {
    booted: window.__developaidBooted === true,
    run: typeof calcRun === 'undefined' ? null : calcRun,
    settled: typeof calcSettled === 'undefined' ? null : calcSettled,
    result: typeof lastResult !== 'undefined' && !!lastResult,
    locked: locked ? (box.textContent || '').trim().slice(0, 160) : '',
  };
}"""

# Признак готовности. Строка, а не булево: экономика за входом — тоже конец
# ожидания, но с другим ответом, и ждать её 60 с незачем.
RESULT_READY_JS = """() => {
  const box = document.getElementById('calcLocked');
  if (box && box.style.display !== 'none' && box.innerHTML) return 'locked';
  const ready = window.__developaidBooted === true
    && typeof calcIdle === 'function' && calcIdle()
    && typeof lastResult !== 'undefined' && !!lastResult;
  return ready ? 'ready' : '';
}"""

# `settledCalculate` для проб, которые зовут расчёт сами: тот же `calculate`,
# но ответ ждётся по признаку, а не по порядку вызовов. Перебил ли его
# расчёт, запущенный следом (загрузка проекта, `onchange` перерисованного
# поля), — неважно: возвращается итог последнего, посчитанный по текущим
# вводным. Ставится на окно вместе с ожиданием (`wait_for_result`).
SETTLED_CALCULATE_JS = """(limitMs) => {
  window.settledCalculate = async function () {
    const sleep = ms => new Promise(r => setTimeout(r, ms));
    const deadline = Date.now() + limitMs;
    await calculate();
    while (!(calcIdle() && lastResult)) {
      const box = document.getElementById('calcLocked');
      if (box && box.style.display !== 'none' && box.innerHTML)
        throw new Error('расчёт закрыт входом: ' + (box.textContent || '').trim().slice(0, 160));
      if (Date.now() > deadline)
        throw new Error('расчёт не ответил за ' + limitMs + ' мс: запущено ' + calcRun
                        + ', ответило ' + calcSettled + ', итог ' + (lastResult ? 'есть' : 'нет'));
      await sleep(50);
    }
    return (phaseBundle && phaseBundle.consolidated) || lastResult;
  };
}"""


def wait_for_result(page, timeout_ms: int = 60_000) -> None:
    """Дождаться конца расчёта страницы: загрузка завершена, расчёт ответил, итог есть.

    Зовётся после `goto`, после правки поля и после `calculate()` из пробы —
    везде, где прежде стояла пауза. Экономика за входом (`calcLocked`) —
    отказ сразу, а не по таймауту; таймаут — отказ с состоянием расчёта.
    Заодно ставит на окно `settledCalculate` для проб (см. выше).
    """
    from playwright.sync_api import TimeoutError as PlaywrightTimeout

    try:
        page.wait_for_function(RESULT_READY_JS, timeout=timeout_ms)
    except PlaywrightTimeout:
        state = page.evaluate(CALC_STATE_JS)
        raise AssertionError(
            f"расчёт страницы не закончился за {timeout_ms / 1000:g} с: "
            f"загрузка {'дошла' if state['booted'] else 'не дошла'} до конца, "
            f"запущено расчётов {state['run']}, ответило {state['settled']}, "
            f"итог {'есть' if state['result'] else 'нет'}") from None
    if page.evaluate(RESULT_READY_JS) == "locked":
        state = page.evaluate(CALC_STATE_JS)
        raise AssertionError(f"расчёт закрыт входом: {state['locked']}")
    page.evaluate(SETTLED_CALCULATE_JS, timeout_ms)


def open_vri(page):
    """Открыть вкладку ВРИ так, как её открывает человек на этой поверхности.

    Прод ставит на корень слой IA, и он прячет прежние вкладки: туда ведёт
    «Экономика → ВРИ». Прежний вид — /classic с вкладкой ВРИ. Какой интерфейс
    проверяется, решает параметр поверхности, а не порядок сбора тестов.
    """
    import re

    if page.locator("body.ia-on").count():
        page.locator(".ia-nav").get_by_role("button", name="Экономика", exact=True).click()
        page.locator("#iaSub").get_by_role("button", name=re.compile(r"^ВРИ")).click()
    else:
        page.locator("button[data-tab='vri']").click()


def expand_gantt(page) -> None:
    """Раскрыть свёрнутый по умолчанию график Монитора обработчиком самой
    страницы: нажатие на каждый свёрнутый корпус и этап. Нажатие на строку
    открывает и карточку подробностей; если она открылась, помощник закрывает
    её кнопкой «✕», как сделал бы человек, чтобы вернуться к графику.
    Видимость строк проверяют сами тесты; помощник только раскрывает."""
    if page.locator('#gprCalendar').count():
        page.locator('#gprCalendar').evaluate('(box)=>box.open=true')
    collapsed = page.locator('#gantt .g-row:is(.lvl-corpus,.lvl-stage)',
                             has=page.locator('.chev', has_text='▸'))
    clicked = False
    while collapsed.count():
        collapsed.first.dispatch_event('click')
        clicked = True
    if clicked and page.locator('#detailCard:not(.hidden)').count():
        page.locator('#detailClose').dispatch_event('click')


def open_ks_calculation(page) -> None:
    """Раскрыть блок «Как посчитан процент выполнения (по КС)» под графиком
    нажатием на его заголовок, как сделал бы человек. До нажатия блок обязан
    быть свёрнут, а его содержимое — невидимо; после — открыт и видим."""
    box = page.locator('#ksSharedBox')
    assert box.is_visible(), 'блок расчёта по КС не показан'
    assert box.get_attribute('open') is None, 'блок расчёта по КС раскрыт без нажатия'
    assert not page.locator('#ksSharedGroups').is_visible(), 'содержимое свёрнутого блока видно'
    box.locator(':scope > summary').click()
    assert box.get_attribute('open') is not None
    assert page.locator('#ksSharedGroups').is_visible()
