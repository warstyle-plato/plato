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
_REPORT_ICON_FILES = {size: f'reports-v1-{size}.png' for size in (180, 192, 512)}
# Keep the old fixed URLs usable by browsers with the previous installed shell.
_REPORT_ICON_ALIASES = {'icon-192.png': _REPORT_ICON_FILES[192],
                        'icon-512.png': _REPORT_ICON_FILES[512],
                        'maskable-512.png': _REPORT_ICON_FILES[512]}
# Build paths only from this server-owned inventory, before reading any request.
_REPORT_ICON_PATHS = {name: FRONTEND / 'icons' / name
                      for name in _REPORT_ICON_FILES.values()}
_REPORT_ICON_PATHS.update({alias: _REPORT_ICON_PATHS[target]
                           for alias, target in _REPORT_ICON_ALIASES.items()})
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
            '<meta name="theme-color" content="#171a20">'
            '<meta name="apple-mobile-web-app-capable" content="yes">'
            '<meta name="apple-mobile-web-app-status-bar-style" content="default">'
            '<meta name="apple-mobile-web-app-title" content="Отчёты">'
            '<link rel="apple-touch-icon" sizes="180x180" href="/reports/icons/reports-v1-180.png">'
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
    from developaid_management_report import REPORT_STYLE
    page = (FRONTEND / 'executive.html').read_text(encoding='utf-8')
    return page.replace('__REPORT_VERSION__', escape(version)).replace('__REPORT_STYLE__', REPORT_STYLE)


def install(app: FastAPI, core) -> None:
    if getattr(app.state, '_reports_pwa_installed', False):
        return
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
            'background_color': '#ffffff', 'theme_color': '#171a20', 'lang': 'ru',
            'categories': ['business', 'productivity'],
            'icons': [{'src': f'/reports/icons/{_REPORT_ICON_FILES[size]}', 'sizes': f'{size}x{size}',
                       'type': 'image/png', 'purpose': 'any'} for size in (192, 512)]
                     + [{'src': f'/reports/icons/{_REPORT_ICON_FILES[512]}', 'sizes': '512x512',
                         'type': 'image/png', 'purpose': 'maskable'}],
            'shortcuts': [{'name': title, 'url': '/reports/?section=' + key}
                          for key, _href, _label, title, _access in SECTIONS],
        }
        return Response(json.dumps(manifest, ensure_ascii=False),
                        media_type='application/manifest+json', headers=_NO_CACHE)

    @app.get('/reports/assets/{name}', include_in_schema=False)
    def reports_asset(name: str) -> FileResponse:
        types = {'app.js': 'application/javascript', 'app.css': 'text/css',
                 'workspace.css': 'text/css',
                 'executive.js': 'application/javascript', 'executive.css': 'text/css',
                 'budget.js': 'application/javascript', 'budget.css': 'text/css',
                 'offline.html': 'text/html'}
        if name not in types:
            raise HTTPException(404, 'Файл приложения не найден')
        return FileResponse(FRONTEND / name, media_type=types[name], headers=_NO_CACHE)

    @app.get('/reports/icons/{name}', include_in_schema=False)
    def reports_icon(name: str) -> FileResponse:
        path = _REPORT_ICON_PATHS.get(name)
        if path is None:
            raise HTTPException(404, 'Иконка не найдена')
        return FileResponse(path, media_type='image/png', headers=_NO_CACHE)

    @app.get('/reports/sw.js', include_in_schema=False)
    def reports_worker() -> Response:
        # Asset changes also invalidate a local build before the release assigns VERSION.
        digest = hashlib.sha256()
        for name in ('executive.html', 'executive.js', 'executive.css', 'app.js', 'app.css', 'workspace.css', 'budget.js', 'budget.css', 'offline.html', 'sw.js'):
            digest.update((FRONTEND / name).read_bytes())
        for name in _REPORT_ICON_FILES.values():
            digest.update((FRONTEND / 'icons' / name).read_bytes())
        source = (FRONTEND / 'sw.js').read_text(encoding='utf-8')
        source = source.replace('__REPORTS_BUILD__', json.dumps(core.VERSION + '-' + digest.hexdigest()[:12]))
        return Response(source, media_type='application/javascript',
                        headers={**_NO_CACHE, 'Service-Worker-Allowed': '/'})

    from developaid_reports_executive import install as install_executive
    install_executive(app, core)
    app.state._reports_pwa_installed = True
