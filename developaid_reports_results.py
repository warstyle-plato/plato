"""Read-only presentation of authoritative report results, with no calculations."""
from __future__ import annotations

import copy
from html import escape
import math
from urllib.parse import urlsplit

from lxml import etree, html

import developaid_management_report as report_renderer

BUDGET_TILES = {'Утверждённый бюджет', 'Лимит банка', 'Оплачено с начала проекта',
                'Осталось по смете после всех оплат'}
DEDICATED_TOPICS = {'Стройка', 'Срок', 'Корпуса', 'Натуральный факт', 'Отстающие работы',
                    'Бюджет месяца', 'Продажи'}
GROUPS = {
    'report': ('main', 'people', 'photos', 'funding', 'credit', 'legal', 'info'),
    'gpr': ('gpr', 'gpr-works'), 'budget': ('budget',), 'sales': ('sales',),
}


def _clean(root) -> None:
    for node in list(root.iterdescendants()):
        if not isinstance(node.tag, str):
            continue
        if node.tag.lower() in {'script', 'iframe', 'object', 'embed', 'form', 'input',
                               'textarea', 'select', 'button', 'meta', 'link'}:
            node.drop_tree()
            continue
        for key in list(node.attrib):
            name, value = key.lower(), node.attrib[key].strip()
            if name.startswith('on') or name in {'srcdoc', 'formaction'}:
                del node.attrib[key]
            elif name == 'src':
                if not value.startswith(('data:image/png;base64,', 'data:image/jpeg;base64,', 'data:image/webp;base64,')):
                    del node.attrib[key]
            elif name.endswith('href'):
                if not value.startswith('#'):
                    if node.tag == 'a':
                        node.drop_tag()
                        break
                    del node.attrib[key]
        # Native report figures sometimes hide alternate display measures;
        # there is no editor's script here, so all source figures remain readable.
        node.attrib.pop('hidden', None)
    for node in root.xpath('.//li[@data-report-topic]'):
        if node.get('data-report-topic') in DEDICATED_TOPICS:
            node.drop_tree()
    for node in root.xpath('.//section[@data-executive-block="main"]'):
        if not node.xpath('.//li[@data-report-topic]'):
            node.drop_tree()


def _fragment(nodes) -> str:
    container = html.Element('div')
    for node in nodes:
        container.append(copy.deepcopy(node))
    _clean(container)
    return ''.join(html.tostring(n, encoding='unicode') for n in container)


def _label_funding_tables(root) -> None:
    """Keep the original cells; add visible labels for the narrow PWA layout."""
    for table in root.xpath('.//section[@data-executive-block="funding"]'
                            '//table[contains(concat(" ", normalize-space(@class), " "), " schedule ")]'):
        rows = table.xpath('./tr')
        if len(rows) < 2:
            continue
        headers = rows[0].xpath('./th')
        labels = [' '.join(cell.text_content().split()) for cell in headers]
        cells = [row.xpath('./td') for row in rows[1:]]
        if not labels or not all(labels) or any(
            len(row) != len(labels) or any(cell.get('colspan') or cell.get('rowspan') for cell in row)
            for row in cells
        ):
            continue
        table.set('data-executive-funding-table', '')
        table.set('role', 'table')
        head = etree.SubElement(table, 'thead', role='rowgroup')
        body = etree.SubElement(table, 'tbody', role='rowgroup')
        head.append(rows[0])
        rows[0].set('role', 'row')
        for header in headers:
            header.set('scope', 'col')
            header.set('role', 'columnheader')
        for row, row_cells in zip(rows[1:], cells):
            body.append(row)
            row.set('role', 'row')
            for index, (cell, text) in enumerate(zip(row_cells, labels)):
                cell.set('role', 'rowheader' if index == 0 else 'cell')
                value = html.Element('span', {'class': 'executive-funding-value'})
                value.text, cell.text = cell.text, None
                for child in list(cell):
                    value.append(child)
                label = etree.SubElement(cell, 'span', {
                    'class': 'executive-funding-label', 'aria-hidden': 'true',
                })
                label.text = text
                cell.append(value)


def _overview_photos(root) -> None:
    """One period preview; keep the other original figures in native details."""
    for gallery in root.xpath('.//section[@data-executive-block="photos"]'
                              '/div[contains(concat(" ",normalize-space(@class)," ")," photos ")]'):
        figures = gallery.xpath('./figure')
        if len(figures) <= 3:
            continue
        note = html.Element('p', {'class': 'note executive-photo-count'})
        note.text = f'В обзоре показаны 3 из {len(figures)} фотографий за выбранный период.'
        gallery.addprevious(note)
        details = html.Element('details', {'class': 'executive-topic executive-photos-all'})
        summary = etree.SubElement(details, 'summary'); summary.text = 'Все фотографии'
        remaining = etree.SubElement(details, 'div', {'class': 'photos'})
        for figure in figures[3:]:
            remaining.append(figure)
        gallery.addnext(details)


def _overview_funding(root, report) -> None:
    """Lead with the native financing result; retain AHR as a later detail."""
    limit = (report.get('funding') or {}).get('limit') or {}
    reconciliation = limit.get('reconciliation') or (limit.get('own_money') or {}).get('reconciliation') or {}
    admin = reconciliation.get('admin_expenses') or {}
    article = admin.get('management_article')
    title = 'АХР' + (f' · управленческая статья {article}' if article else '') + ' в составе бюджета'
    for section in root.xpath('.//section[@data-executive-block="funding"]'):
        parts = section.xpath('./section[contains(concat(" ",normalize-space(@class)," ")," admin-expenses-cash ")]')
        # This is the exact heading produced by the shared renderer for this
        # source object. If its shape changes, leave it readable in place.
        if admin.get('rows'):
            for heading in section.xpath('./h4'):
                if heading.text_content() != title:
                    continue
                table = heading.getnext()
                note = table.getnext() if table is not None else None
                if table is not None and table.tag == 'table' and note is not None and note.tag == 'p':
                    parts.extend([heading, table, note])
        if not parts:
            continue
        details = html.Element('details', {'class': 'executive-topic executive-funding-admin'})
        summary = etree.SubElement(details, 'summary'); summary.text = 'Административные расходы'
        for part in parts:
            details.append(part)
        section.append(details)


def sections(report: dict, *, finance_link: bool = True) -> dict:
    """Split the one native renderer by explicit presentation boundaries."""
    source = html.fragment_fromstring(report_renderer.render_html(report), create_parent='div')
    blocks = {node.get('data-executive-block'): node
              for node in source.xpath('./*[@data-executive-block]')}
    if not set(sum((list(v) for v in GROUPS.values()), [])).union({'cover'}).issubset(blocks):
        raise ValueError('Executive report presentation boundaries are missing')
    cards = report_renderer.tiles(report)
    result = {}
    for key, names in GROUPS.items():
        chosen = [copy.deepcopy(blocks[name]) for name in names]
        if key == 'report':
            # Preserve conclusions and their source qualifications. Unique long
            # topics are available on demand, rather than a second full report.
            for index, name in enumerate(names):
                if name in {'funding', 'credit', 'legal', 'info'}:
                    topic = chosen[index]
                    heading = topic.xpath('./h2|./div/h2')
                    title = heading[0].text_content() if heading else name
                    if heading:
                        heading[0].getparent().remove(heading[0])
                    details = html.Element('details', {'class': 'executive-topic'})
                    summary = etree.SubElement(details, 'summary'); summary.text = title
                    details.append(topic)
                    chosen[index] = details
            # The overview keeps the complete authoritative cover, including
            # every value, qualification and signal in the renderer's order.
            cover = html.tostring(blocks['cover'], encoding='unicode')
        elif key == 'budget':
            cover = ('<section data-budget-panel="overview">' +
                     report_renderer._tiles_html([c for c in cards if c['label'] in BUDGET_TILES]) + '</section>')
        elif key == 'gpr':
            cover = report_renderer._tiles_html([c for c in cards if c.get('group') == 'gpr_readiness'])
        else:
            cover = ''
        content = _fragment(html.fragments_fromstring(cover) + chosen) if cover else _fragment(chosen)
        if key == 'report' or (finance_link and key == 'budget'):
            # This one fixed in-app destination is added after source HTML has
            # been sanitized; uploaded links never acquire this capability.
            node = html.fragment_fromstring(content, create_parent='div')
            if finance_link:
                for tile in node.xpath('.//div[contains(concat(" ",normalize-space(@class)," ")," tile ")]'):
                    label = tile.xpath('./div[@class="k"]')
                    values = tile.xpath('./div[@class="v"]')
                    if label and label[0].text_content().strip().startswith('Утверждённый бюджет') and values:
                        link = etree.SubElement(values[0], 'a', {
                            'data-executive-finance-open': '',
                            'href': '/reports/?section=budget&detail=finance',
                            'aria-label': 'Открыть утверждённую финмодель'})
                        link.text, values[0].text = values[0].text, None
            if key == 'report':
                _overview_photos(node)
                _overview_funding(node, report)
                _label_funding_tables(node)
            content = ''.join(html.tostring(n, encoding='unicode') for n in node)
        if key == 'report':
            content = content.replace(escape(report_renderer.LEGAL_EMPTY), 'Споры в реестр пока не внесены.')
            content = content.replace(escape(report_renderer.LEGAL_UNCHECKED),
                                      '(Карточка внесена по документам; юридическая проверка ещё не завершена.)')
        state = (report.get(key if key != 'gpr' else 'gantt') or {}).get('state', 'ok')
        result[key] = {'html': content, 'state': state}
    return result


MARKET_LABELS = {
    'price_per_sqm': 'Цена, ₽/м²', 'price_min': 'Минимальная цена, ₽/м²',
    'price_max': 'Максимальная цена, ₽/м²', 'observed_at': 'Дата источника',
    'basis': 'Основание', 'units_per_month': 'Темп, лотов в месяц',
    'units_per_month_3m': 'Темп за три месяца, лотов в месяц', 'sales_end_forecast': 'Прогноз завершения продаж',
    'known_sales_for': 'Период данных о продажах', 'remaining_units': 'Осталось лотов',
    'remaining_area': 'Осталось, м²', 'living_units': 'Всего лотов', 'exposure_lots': 'Лотов в экспозиции',
    'exposure_share_pct': 'Доля экспозиции, %', 'months_to_sell': 'До распродажи, месяцев',
    'sold_lot_avg': 'Средний проданный лот, м²', 'project_lot_avg': 'Средний лот проекта, м²',
    'gap_pct': 'Разница, %', 'median': 'Медиана соседей', 'min': 'Минимум соседей',
    'max': 'Максимум соседей', 'count': 'Проектов с данными', 'vs_median_pct': 'Отличие от медианы, %',
    'segment': 'Класс', 'projects': 'Проектов в своде', 'sold_median': 'Медиана продаж',
    'sold_total': 'Продано всего', 'remainder_total': 'Общий остаток',
    'exposure_total': 'Всего лотов в экспозиции', 'exposure_median': 'Медиана экспозиции',
    'subject_share_pct': 'Доля проекта, %', 'area_per_month': 'Темп, м² в месяц',
    'sold_area_per_month': 'Темп, м² в месяц', 'sold_share_pct': 'Доля в продажах, %',
    'rem_share_pct': 'Доля в остатке, %', 'share_pct': 'Доля, %', 'amount': 'Сумма, ₽',
    'units': 'Лотов', 'area': 'Площадь, м²', 'price': 'Цена', 'label': 'Основание',
    'mortgage_pct': 'Ипотека, %', 'cash_pct': 'Полная оплата, %',
    'installment_pct': 'Рассрочка, %', 'total': 'Всего', 'source': 'Источник',
    'families_pct': 'Семьи, %', 'investors_pct': 'Инвесторы, %',
    'rooms': 'Комнатность', 'shares': 'Состав', 'payment': 'Способы оплаты',
    'channels': 'Покупатели', 'mortgage': 'Ипотека', 'cash': 'Полная оплата',
    'installment': 'Рассрочка', 'same_class': 'Тот же класс', 'same_kind': 'Тот же вид жилья',
    'pace_reference': 'Период сравнения', 'peer_count': 'Соседей с данными',
    'peer_total': 'Соседей в выборке', 'kind': 'Вид жилья', 'known': 'Известно',
    'banks': 'Банки', 'banks_deals': 'Ипотечных сделок', 'deals': 'Сделок',
    'company_pct': 'Юридические лица, %', 'person_pct': 'Физические лица, %',
    'resale_deals': 'Переуступок', 'mortgage_median_pct': 'Медианная доля ипотеки, %',
    'programs': 'Программы рассрочки', 'down_payment_pct': 'Первый взнос, %',
    'term_months': 'Срок, месяцев', 'keys_before_payment': 'Ключи до полной оплаты',
    'price_terms': 'Условия цены рассрочки', 'offering': 'Предлагают рассрочку',
    'down_payment': 'Первый взнос', 'term': 'Срок',
    'vs_down_payment_pct': 'Отличие первого взноса, %', 'vs_term_pct': 'Отличие срока, %',
}


def _value(value) -> str:
    if value is None: return '—'
    if isinstance(value, bool): return 'Да' if value else 'Нет'
    if isinstance(value, (int, float)):
        if not math.isfinite(value): return '—'
        return f'{value:,.2f}'.rstrip('0').rstrip('.').replace(',', ' ').replace('.', ',')
    return str(value)


def _market_values(value: dict, prefix: str = '', *, names: bool = False) -> list[tuple[str, str]]:
    rows = []
    for key, item in value.items():
        if key == 'title': continue
        label = MARKET_LABELS.get(key) or (str(key) if names else None)
        if isinstance(item, dict):
            nested_title = item.get('title') or label
            if nested_title:
                rows.extend(_market_values(item, prefix + str(nested_title) + ' · ',
                                           names=key in {'banks', 'rooms', 'price_terms'}))
        elif label and isinstance(item, list):
            for entry in item:
                if isinstance(entry, dict): rows.extend(_market_values(entry, prefix + label + ' · '))
                elif isinstance(entry, str): rows.append((prefix + label, entry))
        elif label and (isinstance(item, (str, int, float, bool)) or item is None):
            rows.append((prefix + label, _value(item)))
    return rows


def market(data: dict) -> str:
    """A read-only snapshot rendered by the exact native Cabinet report."""
    from market_search.market_snapshot import frame
    return frame(data)
