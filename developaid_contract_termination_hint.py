"""Read-only evidence from a confirmed scan. Never a price, payment or KS event."""
import datetime as dt
import re

_AMOUNT = r'(?:[1-9][0-9]{0,2}(?: [0-9]{3}){1,3}|[1-9][0-9]{0,11})'
_DATE = r'[0-9]{2}\.[0-9]{2}\.[0-9]{4}'
_TOTAL = re.compile(
    r'Подрядчиком выполнены и предъявлены, а Генподрядчиком приняты работы на общую сумму '
    rf'({_AMOUNT}) \([а-яё ]{{3,200}}\) рублей ([0-9]{{2}}) копе(?:йка|йки|ек), '
    r'в т\. ч\. НДС ([0-9]{1,2})%, в том числе:', re.I)
_ITEM = re.compile(
    r'- по акту о приемке выполненных работ \(форма № КС-2\) № ([1-9][0-9]{0,4}|\|) '
    rf'от ({_DATE}), справке о стоимости выполненных работ и затрат '
    rf'\(форма № КС-3\) № ([1-9][0-9]{{0,4}}) от ({_DATE}) на сумму '
    rf'({_AMOUNT}),([0-9]{{2}}) рублей, в т\. ч\. НДС ([0-9]{{1,2}})%([;.])', re.I)


def accepted_hint(record):
    scan = record.get('scan') or {}
    text = scan.get('text')
    if (scan.get('kind') != 'termination' or not scan.get('confirmed_at')
            or not isinstance(text, str) or len(text) > 50000 or scan.get('page') != 1):
        return None
    text = ' '.join(text.split())
    clauses = re.split(r'(?<!\S)2\.2\. ', text)
    if len(clauses) != 2:
        return None
    parts = re.split(r' 2\.3[.,] ', clauses[1])
    if len(parts) != 2:
        return None
    total = _TOTAL.match(parts[0])
    if not total:
        return None
    expected = int(total[1].replace(' ', '')) * 100 + int(total[2])
    pos, seen, amount = total.end(), set(), 0
    while pos < len(parts[0]):
        match = _ITEM.match(parts[0], pos + 1)
        if not match or parts[0][pos] != ' ':
            return None
        act, day, certificate, other_day, rubles, kopecks, vat, sep = match.groups()
        # A vertical OCR stroke is tolerated only beside an independent KS-3 No. 1.
        if (act.replace('|', '1') != certificate or certificate in seen or day != other_day
                or vat != total[3] or (sep == '.') != (match.end() == len(parts[0]))):
            return None
        try:
            date = dt.datetime.strptime(day, '%d.%m.%Y').date().isoformat()
            if not record['contract']['date'] <= date <= scan['termination_date']:
                return None
        except (KeyError, TypeError, ValueError):
            return None
        seen.add(certificate)
        amount += int(rubles.replace(' ', '')) * 100 + int(kopecks)
        pos = match.end()
    if amount == expected and len(seen) >= 2:
        return dict(kopecks=amount, count=len(seen), page=1, clause='2.2')
