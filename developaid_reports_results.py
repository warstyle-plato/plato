"""Read-only presentation of authoritative report results, with no calculations."""
from __future__ import annotations

import copy
from html import escape
import math
from urllib.parse import urlsplit

from lxml import etree, html

import developaid_management_report as report_renderer

SUMMARY_TILES = {
    'Рабочих в среднем в день', 'Выбрано у банка', 'Остаток лимита банка',
    'Потребность в допфинансировании', 'Потребность в допфинансировании банка',
    'Дефицит на достройку', 'Хватит ли эскроу на погашение кредита',
}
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


def sections(report: dict) -> dict:
    """Split the one native renderer by explicit presentation boundaries."""
    source = html.fragment_fromstring(report_renderer.render_html(report), create_parent='div')
    blocks = {node.get('data-executive-block'): node
              for node in source.xpath('./*[@data-executive-block]')}
    if not set(sum((list(v) for v in GROUPS.values()), [])).issubset(blocks):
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
            cover = report_renderer._tiles_html([c for c in cards if c['label'] in SUMMARY_TILES],
                                                report_renderer.tiles_footnote(report))
        elif key == 'budget':
            cover = ('<section data-budget-panel="overview">' +
                     report_renderer._tiles_html([c for c in cards if c['label'] in BUDGET_TILES]) + '</section>')
        elif key == 'gpr':
            cover = report_renderer._tiles_html([c for c in cards if c.get('group') == 'gpr_readiness'])
        else:
            cover = ''
        content = _fragment(html.fragments_fromstring(cover) + chosen) if cover else _fragment(chosen)
        if key == 'budget':
            # This one fixed in-app destination is added after source HTML has
            # been sanitized; uploaded links never acquire this capability.
            node = html.fragment_fromstring(content, create_parent='div')
            for tile in node.xpath('.//div[contains(concat(" ",normalize-space(@class)," ")," tile ")]'):
                label = tile.xpath('./div[@class="k"]')
                values = tile.xpath('./div[@class="v"]')
                if label and label[0].text_content().strip().startswith('Утверждённый бюджет') and values:
                    link = etree.SubElement(values[0], 'a', {
                        'data-executive-finance-open': '',
                        'href': '/reports/?section=budget&detail=finance',
                        'aria-label': 'Открыть утверждённую финмодель'})
                    link.text, values[0].text = values[0].text, None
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
    """Display ready native market metrics; never derive a comparison here."""
    subject = data.get('subject') or {}
    analysis = data.get('analysis') or {}
    out = ['<h2>Рынок проекта</h2>', '<p>' + escape(str(subject.get('project_name') or subject.get('query') or '')) + '</p>',
           '<p class="source">Актуальный срез рыночного источника: ' + escape(str(data.get('retrieved_at') or 'дата не указана')) +
           '. При выборе прошлой даты проекта рынок показывает свою фактическую дату, а не исторический срез.</p>']
    for key in ('headline', 'text'):
        if analysis.get(key): out.append('<p>' + escape(str(analysis[key])) + '</p>')
    rows = [('Наш проект', subject.get('metrics') or {})] + [
        (str(p.get('name') or 'Проект сравнения'), p) for p in data.get('peers') or []]
    for field, title, unit in (('price_per_sqm', 'Цена метра: проект и окружение', '₽/м²'),
                               ('units_per_month', 'Темп продаж: проект и окружение', 'лотов/мес')):
        out.append(report_renderer.charts.bar_chart(title, [name for name, _ in rows],
            [{'name': unit, 'values': [row.get(field) for _, row in rows]}], unit, digits=1))
    for block in data.get('blocks') or []:
        out.append('<section class="market-result"><h3>' + escape(str(block.get('title') or 'Результат')) + '</h3>')
        finding = (analysis.get('blocks') or {}).get(block.get('code')) or {}
        if finding.get('text'): out.append('<p>' + escape(str(finding['text'])) + '</p>')
        for key, title in (('subject', 'Наш проект'), ('peers', 'Сопоставимые проекты'), ('city', 'Город и класс')):
            rows = _market_values(block.get(key) or {})
            if rows:
                out.append('<h4>' + title + '</h4><table><tbody>' + ''.join(
                    '<tr><th>' + escape(label) + '</th><td>' + escape(value) + '</td></tr>' for label, value in rows) + '</tbody></table>')
        for note in block.get('notes') or []:
            out.append('<p class="source">' + escape(str(note)) + '</p>')
        out.append('</section>')
    return ''.join(out)
