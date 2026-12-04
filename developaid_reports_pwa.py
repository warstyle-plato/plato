"""Installable reports navigation. Data and access stay with the existing pages."""
from __future__ import annotations

import hashlib
from html import escape
import json
from pathlib import Path
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse, HTMLResponse, Response

import management_contour

ROOT = Path(__file__).resolve().parent
FRONTEND = ROOT / "frontend_reports"
_DESTINATIONS = {str(link["href"]): link for role in management_contour.ROLES
                 for link in role["links"]}
SECTIONS = (
    ("report", "/report", "Сводка", "Сводка руководству", "Ключ администратора"),
    ("gpr", "/monitor", "ГПР", "График производства работ", "Ключ администратора"),
    ("budget", "/report?view=budget", "Бюджет", "Бюджет: план и факт", "Ключ администратора"),
    ("sales", "/cabinet/sales", "Продажи", "Отчёт о продажах", "Ключ кабинета"),
    ("market", "/cabinet/market", "Рынок", "Отчёт о рынке", "Ключ кабинета"),
)
_ICONS = {
    "home": '<path d="m3 10 9-7 9 7v10H3z"/><path d="M9 20v-7h6v7"/>',
    "report": '<path d="M6 3h8l4 4v14H6z"/><path d="M14 3v5h5M9 12h6M9 16h6"/>',
    "gpr": '<path d="M4 4v16h17M8 7h8M8 11h12M8 15h5"/>',
    "sales": '<path d="M4 4v16h17M7 15l4-5 4 2 6-7M17 5h4v4"/>',
    "market": '<path d="M4 20V10h4v10M10 20V4h4v16M16 20V7h4v13M2 20h20"/>',
    "budget": '<rect x="4" y="3" width="16" height="18" rx="2"/><path d="M4 9h16M10 9v12M14 13h3M14 17h3M6 13h1M6 17h1"/>',
    "arrow": '<path d="M6 18 18 6M6 6h12v12"/>',
}
_NO_CACHE = {"Cache-Control": "no-cache", "X-Content-Type-Options": "nosniff"}


def icon(name: str) -> str:
    return ('<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" '
            'stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round" '
            'aria-hidden="true">' + _ICONS[name] + '</svg>')


def app_url(target: str) -> str:
    """Preserve the report selection while adding the application's UI mode."""
    parts = urlsplit(target)
    query = [(key, value) for key, value in parse_qsl(parts.query) if key != 'app']
    query.append(('app', 'reports'))
    return urlunsplit(('', '', parts.path, urlencode(query), parts.fragment))


def navigation(current: str) -> str:
    items = [("home", "/reports/", "Обзор")]
    items.extend((key, app_url(href), label)
                 for key, href, label, _title, _access in SECTIONS)
    links = []
    for key, href, label in items:
        active = key == current
        links.append(f'<a data-reports-section="{key}" href="{escape(href, quote=True)}"'
                     + (' aria-current="page"' if active else '')
                     + f'>{icon(key)}<span>{escape(label)}</span></a>')
    return ('<nav class="reports-nav" aria-label="Разделы приложения" hidden>'
            + ''.join(links) + '</nav>')


def enhance(page: str, current: str) -> str:
    """Only add presentation; the original page still owns login and data."""
    if 'name="developaid-reports-page"' in page:
        return page
    head = (f'<meta name="developaid-reports-page" content="{escape(current)}">'
            '<link rel="manifest" href="/reports/manifest.webmanifest">'
            '<meta name="theme-color" content="#122b47">'
            '<meta name="apple-mobile-web-app-capable" content="yes">'
            '<meta name="apple-mobile-web-app-status-bar-style" content="default">'
            '<meta name="apple-mobile-web-app-title" content="Отчёты">'
            '<link rel="apple-touch-icon" href="/reports/icons/icon-192.png">'
            '<link rel="stylesheet" href="/reports/assets/app.css">'
            '<link rel="stylesheet" href="/reports/assets/workspace.css">'
            + ('<link rel="stylesheet" href="/reports/assets/budget.css">'
               '<script src="/reports/assets/budget.js" defer></script>' if current == 'budget' else '')
            + '<script src="/reports/assets/app.js" defer></script>')
    if '</head>' in page:
        page = page.replace('</head>', head + '</head>', 1)
    else:
        # The existing cabinet login is a short HTML document without head/body.
        page = page.replace('<style>', head + '<style>', 1)
    footer = (navigation(current)
              + '<div class="reports-offline" role="status" hidden>'
                'Нет подключения. Для загрузки отчётов нужен интернет.</div>')
    return (page.replace('</body>', footer + '</body>', 1)
            if '</body>' in page else page + footer)


def index(version: str) -> str:
    cards = []
    for number, (key, href, _label, title, access) in enumerate(SECTIONS, 1):
        note = ('План по БДДС, фактические оплаты по РСС и отклонения по статьям и месяцам.'
                if key == 'budget' else str(_DESTINATIONS[href]['note']))
        cards.append(
            f'<a class="report-card report-card-{key}" href="{escape(app_url(href), quote=True)}">'
            f'<div class="report-card-top"><span class="report-icon">{icon(key)}</span>'
            f'<span class="report-number">0{number}</span></div>'
            f'<h2>{escape(title)}</h2><p>{escape(note)}</p>'
            f'<div class="report-card-bottom"><span>{escape(access)}</span>'
            f'<span class="report-arrow" aria-hidden="true">{icon("arrow")}</span></div></a>')
    page = (FRONTEND / 'index.html').read_text(encoding='utf-8')
    return enhance(page.replace('__REPORT_CARDS__', ''.join(cards))
                   .replace('__REPORT_VERSION__', escape(version)), 'home')


def install(app: FastAPI, core) -> None:
    @app.get('/reports', include_in_schema=False)
    @app.get('/reports/', include_in_schema=False)
    def reports_index() -> HTMLResponse:
        return HTMLResponse(index(core.VERSION), headers=_NO_CACHE)

    @app.get('/reports/manifest.webmanifest', include_in_schema=False)
    def reports_manifest() -> Response:
        manifest = {
            'id': '/reports/', 'name': 'DevelopAid · Отчёты', 'short_name': 'Отчёты',
            'description': 'Сводка руководству, ГПР, бюджет с планом и фактом, продажи и рынок.',
            'start_url': '/reports/', 'scope': '/', 'display': 'standalone',
            'background_color': '#f3f6fa', 'theme_color': '#122b47', 'lang': 'ru',
            'categories': ['business', 'productivity'],
            'icons': [{'src': f'/reports/icons/icon-{size}.png', 'sizes': f'{size}x{size}',
                       'type': 'image/png', 'purpose': 'any'} for size in (192, 512)]
                     + [{'src': '/reports/icons/maskable-512.png', 'sizes': '512x512',
                         'type': 'image/png', 'purpose': 'maskable'}],
            'shortcuts': [{'name': title, 'url': app_url(href)}
                          for _key, href, _label, title, _access in SECTIONS],
        }
        return Response(json.dumps(manifest, ensure_ascii=False),
                        media_type='application/manifest+json', headers=_NO_CACHE)

    @app.get('/reports/assets/{name}', include_in_schema=False)
    def reports_asset(name: str) -> FileResponse:
        types = {'app.js': 'application/javascript', 'app.css': 'text/css',
                 'workspace.css': 'text/css',
                 'budget.js': 'application/javascript', 'budget.css': 'text/css',
                 'offline.html': 'text/html'}
        if name not in types:
            raise HTTPException(404, 'Файл приложения не найден')
        return FileResponse(FRONTEND / name, media_type=types[name], headers=_NO_CACHE)

    @app.get('/reports/icons/{name}', include_in_schema=False)
    def reports_icon(name: str) -> FileResponse:
        if name not in {'icon-192.png', 'icon-512.png', 'maskable-512.png'}:
            raise HTTPException(404, 'Иконка не найдена')
        return FileResponse(ROOT / 'frontend_v2' / 'icons' / name,
                            media_type='image/png', headers=_NO_CACHE)

    @app.get('/reports/sw.js', include_in_schema=False)
    def reports_worker() -> Response:
        # Asset changes also invalidate a local build before the release assigns VERSION.
        digest = hashlib.sha256()
        for name in ('index.html', 'app.js', 'app.css', 'workspace.css', 'budget.js', 'budget.css', 'offline.html', 'sw.js'):
            digest.update((FRONTEND / name).read_bytes())
        source = (FRONTEND / 'sw.js').read_text(encoding='utf-8')
        source = source.replace('__REPORTS_BUILD__', json.dumps(core.VERSION + '-' + digest.hexdigest()[:12]))
        return Response(source, media_type='application/javascript',
                        headers={**_NO_CACHE, 'Service-Worker-Allowed': '/'})
