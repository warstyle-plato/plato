"""Shared presentation for internal pages; no authentication or engine imports."""
from __future__ import annotations

from html import escape

import management_contour

HEADER = '__DEVELOPAID_MANAGEMENT_HEADER__'
NAVIGATION = '__DEVELOPAID_MANAGEMENT_NAVIGATION__'
TITLE = '__DEVELOPAID_MANAGEMENT_TITLE__'
LOGO = '/guide/assets/logo.webp'

_DESTINATIONS = {str(link['href']): (str(link['name']), str(link['note']))
                 for role in management_contour.ROLES for link in role['links']}
_PAGES = {
    **_DESTINATIONS,
    '/cabinet': ('Кабинет DevelopAid', 'Внутренний раздел. Числа лицензионные — наружу не публикуются.'),
    '/monitor': (_DESTINATIONS['/monitor'][0], 'Работы по ГПР, сроки и деньги проекта.'),
    '/report': (_DESTINATIONS['/report'][0], 'Сводка показывает состояние стройки, продаж, финансирования и бюджета за выбранную неделю или месяц.'),
    '/auctions': ('Торги · Москва', 'Официальные ЭТП → проверка лота → документы КРТ → DevelopAid'),
    '/statistics': ('Себестоимость: свод источников', _DESTINATIONS['/statistics'][1]),
    '/cabinet/price-hint': ('Как посчитана рекомендация цены', ''),
    '/auctions/krt-card': ('КРТ · инвестиционный разбор', ''),
    '/krt/site': ('КРТ площадка · объекты и правообладатели', 'Состав территории — документы лота, контуры — ЕГРН'),
}

STYLE = """
/* shared-management-shell */
.management-page-header{box-sizing:border-box;width:100%;max-width:none;margin:0;background:#fff;border:0;border-bottom:1px solid #dde5ed;padding:14px 22px;color:#16202b;font:15px/1.55 __MANAGEMENT_FONT__}
.management-page-header .management-brand{display:block;margin:0 0 10px;line-height:0;width:max-content;max-width:100%}
.management-page-header .management-brand img{display:block;height:26px;width:auto;max-width:100%;mix-blend-mode:multiply}
.management-page-header .management-title{font:700 17px/1.55 __MANAGEMENT_FONT__;color:#16202b;margin:0;padding:0;letter-spacing:normal;overflow-wrap:anywhere}
.management-page-header .management-sub{font:400 13px/1.55 __MANAGEMENT_FONT__;color:#5b6b7d;margin:2px 0 0;overflow-wrap:anywhere}
.management-page-header .management-back{display:inline-block;margin:7px 0 0;color:#1367AE;font:400 13px/1.55 __MANAGEMENT_FONT__;text-decoration:none}
.management-page-header .management-back:hover{text-decoration:underline}
.management-page-header a:focus-visible{outline:2px solid #1367AE;outline-offset:3px}
.management-nav-shell{box-sizing:border-box;width:100%;max-width:none;margin:0;padding:22px 22px 0;display:flow-root}
.management-nav-shell>.contour{margin:0 0 16px;width:100%}
.management-nav-shell+main,.monitor-host>.wrap{padding-top:0}
@media(max-width:640px){.management-page-header{padding-left:14px;padding-right:14px}.management-nav-shell{padding-left:14px;padding-right:14px}}
@media print{.management-page-header,.management-nav-shell{display:none!important}}
@media print{.management-page-header.management-print-title{display:block!important;padding:0;margin:0 0 10px;background:transparent;border:0}.management-print-title .management-brand,.management-print-title .management-back{display:none!important}}
""".replace('__MANAGEMENT_FONT__', management_contour.FONT_STACK)


def page_title(current: str) -> str:
    return _PAGES[current][0]


def header_markup(current: str, *, version: str = '', compact: bool = False,
                  title_id: str = '', note_id: str = '', back: str = '', brand_href: str = '/',
                  print_title: bool = False) -> str:
    title, note = _PAGES[current]
    if version:
        note = note.rstrip('. ') + ('. ' if note else '') + 'Версия ' + str(version)
    identity = lambda value: f' id="{escape(value, quote=True)}"' if value else ''
    target = ' target="_top"' if compact else ''
    sub = f'<div class="management-sub"{identity(note_id)}>{escape(note)}</div>' if note or note_id else ''
    previous = (f'<a class="management-back" href="{escape(back, quote=True)}"{target}>'
                f'← {escape(page_title(back))}</a>') if back else ''
    return ('<header class="management-page-header' + (' management-compact' if compact else '') +
            (' management-print-title' if print_title else '') + '">'
            f'<a class="management-brand" href="{escape(brand_href, quote=True)}" title="DevelopAid"{target}>'
            f'<img src="{LOGO}" alt="ПЛАТО" height="26"></a>'
            f'<h1 class="management-title"{identity(title_id)}>{escape(title)}</h1>{sub}{previous}</header>')


def navigation(current: str) -> str:
    return '<div class="management-nav-shell">' + management_contour.markup(current) + '</div>'


def apply(page: str, current: str, *, version: str = '', show_navigation: bool = True,
          compact: bool = False, title_id: str = '', note_id: str = '', back: str = '',
          brand_href: str = '/', print_title: bool = False) -> str:
    if '/* shared-management-shell */' not in page:
        page = page.replace('</style>', STYLE + '\n</style>', 1)
    document_title = page_title(current)
    if 'DevelopAid' not in document_title:
        document_title = 'DevelopAid · ' + document_title
    return (page.replace(TITLE, escape(document_title))
            .replace(HEADER, header_markup(current, version=version, compact=compact,
                        title_id=title_id, note_id=note_id, back=back, brand_href=brand_href,
                        print_title=print_title))
            .replace(NAVIGATION, navigation(current) if show_navigation else ''))
