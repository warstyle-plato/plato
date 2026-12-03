"""Эмблема не носит с собой белый прямоугольник.

«В кабинете эмблема с фоном выделяется цветом» (владелец, 31.08.2026).
Картинка — чёрное на белом, без прозрачности: она одна на все поверхности и
лежит в `PAGE`, копии с альфой негде обновлять. На белой шапке это незаметно, а
на светло-серой странице «Статистика строительства» вокруг букв виден белый
прямоугольник.

Снимается наложением: multiply оставляет буквы и растворяет белое в любой
светлой подложке. Проверяется НАСТОЯЩИМ браузером по пикселю рядом с буквами —
строка в CSS доказывает только то, что строка есть.

Запуск: python3 -m pytest tests/test_the_emblem_has_no_white_box.py -q
"""

from __future__ import annotations

import base64
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))


def test_the_emblem_itself_is_opaque_white_backed() -> None:
    """Если картинка однажды станет прозрачной, эта проверка скажет об этом."""
    from PIL import Image
    import io

    import guide
    import main_legacy

    raw = guide.brand_logo(main_legacy)
    assert raw, "эмблема не вынулась из PAGE"
    image = Image.open(io.BytesIO(raw))
    assert image.mode == "RGB", "у эмблемы появилась альфа — наложение больше не нужно"


def test_the_shared_emblem_has_one_blending_rule() -> None:
    import management_shell
    assert management_shell.STYLE.count('mix-blend-mode:multiply') == 1
    for path in ('developaid_statistics_page.py', 'auction_search/ui.py',
                 'market_search/cabinet.py', 'developaid_monitor_navigation.py'):
        assert 'management_shell' in (ROOT / path).read_text()


@pytest.mark.parametrize('blend', [True, False])
def test_the_page_background_shows_through(tmp_path, blend) -> None:
    """Production header blends on a tinted host; removing multiply fails it."""
    pw = pytest.importorskip('playwright.sync_api')
    from PIL import Image
    import browser_launch
    import guide
    import main_legacy
    import management_shell

    logo = base64.b64encode(guide.brand_logo(main_legacy)).decode()
    style = management_shell.STYLE
    if not blend:
        style = style.replace('mix-blend-mode:multiply', 'mix-blend-mode:normal')
    header = management_shell.header_markup('/statistics').replace(
        management_shell.LOGO, 'data:image/webp;base64,' + logo)
    html = ('<!doctype html><html><head><meta charset="utf-8"><style>' + style +
            'body{margin:0}.management-page-header{background:#e7eef5}' +
            '</style></head><body>' + header + '</body></html>')
    shot = tmp_path / 'brand.png'
    with pw.sync_playwright() as play:
        browser = browser_launch.launch(play)
        try:
            tab = browser.new_page(viewport={'width': 900, 'height': 260})
            tab.set_content(html, wait_until='load')
            tab.wait_for_function('document.querySelector(".management-brand img").complete')
            box = tab.locator('.management-brand img').bounding_box()
            assert box and box['height'] == 26
            tab.screenshot(path=str(shot))
        finally:
            browser.close()
    image = Image.open(shot).convert('RGB')
    # At 26 px high the left corner is antialiased against the first letter.
    # The upper-right corner is an opaque white part of the same source image.
    sample = image.getpixel((int(box['x'] + box['width']) - 2, int(box['y']) + 2))
    background = image.getpixel((890, 16))
    matches = max(abs(a - b) for a, b in zip(sample, background)) <= 6
    assert matches is blend, (blend, sample, background)
    if not blend:
        assert sample == (255, 255, 255), 'Контрпример обязан показать белый фон исходника'
