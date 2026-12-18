"""Bounded, source-faithful presentation of the saved ОТЧЕТ worksheet.

No workbook calculation, scenario selection or financial unit conversion.
"""
from __future__ import annotations

import colorsys
import datetime
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP, localcontext
from html import escape
import io
import math
import posixpath
import re
import unicodedata
import zipfile

from lxml import etree
from openpyxl import load_workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill
from openpyxl.styles.colors import COLOR_INDEX as COLOR_INDEXED, Color
from openpyxl.utils.cell import coordinate_to_tuple, get_column_letter, range_boundaries

MAX_SOURCE_BYTES = 32 * 1024 * 1024
MAX_XML_BYTES = 8 * 1024 * 1024
MAX_ROWS, MAX_COLUMNS = 1000, 128
MAIN = 'http://schemas.openxmlformats.org/spreadsheetml/2006/main'
REL = 'http://schemas.openxmlformats.org/officeDocument/2006/relationships'
PKG = 'http://schemas.openxmlformats.org/package/2006/relationships'
DRAW = 'http://schemas.openxmlformats.org/drawingml/2006/main'
FORMAT_NOTE = 'Формат ячейки не распознан однозначно; показано сохранённое значение.'


def _name(value):
    return re.sub(r'\s+', ' ', unicodedata.normalize('NFC', str(value)).strip()).casefold().replace('ё', 'е')


def _missing(reason):
    return {'state': 'missing', 'reason': reason, 'sheet': None, 'rows': [], 'columns': [], 'merges': []}


def _xml(raw):
    if len(raw) > MAX_XML_BYTES:
        raise ValueError('XML limit')
    parser = etree.XMLParser(resolve_entities=False, no_network=True, load_dtd=False, huge_tree=False)
    node = etree.fromstring(raw, parser=parser)
    if node.getroottree().docinfo.doctype:
        raise ValueError('XML declarations are not allowed')
    return node


def _part(archive, name, limit=MAX_XML_BYTES):
    info = archive.getinfo(name)
    if info.file_size > limit:
        raise ValueError('XML limit')
    with archive.open(info) as member:
        raw = member.read(limit + 1)
    if len(raw) > limit:
        raise ValueError('XML limit')
    return _xml(raw)


def _rich_runs(container):
    """Keep source-order text and the supported run-font overrides only."""
    if not any(child.tag == '{' + MAIN + '}r' for child in container): return []
    result = []
    for node in container:
        if node.tag == '{' + MAIN + '}t':
            result.append({'text': node.text or '', 'font': {}}); continue
        if node.tag != '{' + MAIN + '}r': continue
        font = {}; properties = node.find('{' + MAIN + '}rPr')
        if properties is not None:
            for name in ('b', 'i'):
                flag = properties.find('{' + MAIN + '}' + name)
                if flag is not None:
                    value = flag.get('val', '1')
                    if value not in {'0', '1', 'true', 'false', 'on', 'off'}: raise ValueError('Invalid rich-text font flag')
                    font[name] = value in {'1', 'true', 'on'}
            size = properties.find('{' + MAIN + '}sz')
            if size is not None:
                value = _finite(size.get('val'), 6, 48, None)
                if value is None: raise ValueError('Invalid rich-text font size')
                font['size'] = value
            color = properties.find('{' + MAIN + '}color')
            if color is not None:
                if any(key not in {'rgb', 'indexed', 'theme', 'tint', 'auto'} for key in color.attrib):
                    raise ValueError('Unsupported rich-text color')
                kind = [key for key in ('rgb', 'indexed', 'theme', 'auto') if key in color.attrib]
                if len(kind) != 1: raise ValueError('Ambiguous rich-text color')
                key = kind[0]; value = color.get(key)
                if key == 'rgb' and not re.fullmatch(r'(?:[0-9a-fA-F]{2})?[0-9a-fA-F]{6}', value or ''):
                    raise ValueError('Invalid rich-text RGB')
                if key in {'indexed', 'theme'}:
                    value = int(value)
                    if not 0 <= value < (len(COLOR_INDEXED) if key == 'indexed' else 12): raise ValueError('Invalid rich-text palette')
                if key == 'auto':
                    if value not in {'0', '1', 'true', 'false'}: raise ValueError('Invalid rich-text automatic color')
                    value = value in {'1', 'true'}
                tint = _finite(color.get('tint', '0'), -1, 1, None)
                if tint is None: raise ValueError('Invalid rich-text tint')
                font['color'] = {key: value, 'tint': tint}
        text = ''.join(child.text or '' for child in node if child.tag == '{' + MAIN + '}t')
        result.append({'text': text, 'font': font})
    return result


def _layout(raw, name):
    with zipfile.ZipFile(io.BytesIO(raw)) as archive:
        workbook = _part(archive, 'xl/workbook.xml', 1024 * 1024)
        matches = workbook.xpath('./m:sheets/m:sheet[@name=$name]', namespaces={'m': MAIN}, name=name)
        if len(matches) != 1:
            raise ValueError('Sheet relationship is ambiguous')
        sheet_index = matches[0].getparent().index(matches[0])
        print_areas = [item.text or '' for item in workbook.xpath('./m:definedNames/m:definedName', namespaces={'m': MAIN})
                       if item.get('name') == '_xlnm.Print_Area' and item.get('localSheetId') == str(sheet_index)]
        rid = matches[0].get('{' + REL + '}id')
        rels = _part(archive, 'xl/_rels/workbook.xml.rels', 1024 * 1024)
        links = rels.xpath('./r:Relationship[@Id=$rid]', namespaces={'r': PKG}, rid=rid)
        if (len(links) != 1 or links[0].get('TargetMode') == 'External'
                or links[0].get('Type') != REL + '/worksheet'):
            raise ValueError('Sheet relationship is invalid')
        target = links[0].get('Target') or ''
        path = posixpath.normpath(target.lstrip('/') if target.startswith('/') else posixpath.join('xl', target))
        if not path.startswith('xl/') or '\\' in path or ':' in path:
            raise ValueError('Sheet relationship is invalid')
        sheet = _part(archive, path)
        rich_text, shared = {}, {}
        for cell in sheet.iter('{' + MAIN + '}c'):
            coordinate = cell.get('r') or ''
            inline = cell.find('{' + MAIN + '}is')
            if inline is not None:
                runs = _rich_runs(inline)
                if runs: rich_text[coordinate] = runs
            elif cell.get('t') == 's':
                value = cell.find('{' + MAIN + '}v')
                if value is None or value.text is None: raise ValueError('Missing shared-string index')
                index = int(value.text)
                if not 0 <= index <= 1000000: raise ValueError('Invalid shared-string index')
                shared[coordinate] = index
        if shared:
            string_links = rels.xpath('./r:Relationship[@Type=$kind]', namespaces={'r': PKG}, kind=REL + '/sharedStrings')
            if len(string_links) != 1 or string_links[0].get('TargetMode') == 'External': raise ValueError('Invalid shared-string relationship')
            target = string_links[0].get('Target') or ''
            path = posixpath.normpath(target.lstrip('/') if target.startswith('/') else posixpath.join('xl', target))
            if not path.startswith('xl/') or '\\' in path or ':' in path: raise ValueError('Invalid shared-string path')
            strings = _part(archive, path)
            wanted, found = set(shared.values()), {}
            for index, item in enumerate(strings.iterfind('{' + MAIN + '}si')):
                if index in wanted: found[index] = _rich_runs(item)
            if set(found) != wanted: raise ValueError('Shared string is missing')
            for coordinate, index in shared.items():
                if found[index]: rich_text[coordinate] = found[index]
    occupied, formulas, styled, seen = set(), set(), set(), set()
    for cell in sheet.iter('{' + MAIN + '}c'):
        coordinate = cell.get('r') or ''
        row, col = coordinate_to_tuple(coordinate)
        if not 1 <= row <= MAX_ROWS or not 1 <= col <= MAX_COLUMNS:
            raise ValueError('Report dimensions exceed limits')
        if (row, col) in seen: raise ValueError('Duplicate source cell')
        seen.add((row, col))
        if cell.get('s'):
            styled.add((row, col))
        if cell.find('{' + MAIN + '}f') is not None:
            formulas.add((row, col)); occupied.add((row, col))
        elif any((child.tag == '{' + MAIN + '}v' and child.text is not None)
                 or (child.tag == '{' + MAIN + '}is' and any(child.itertext())) for child in cell):
            occupied.add((row, col))
    merges, merged_positions = [], set()
    for merged in sheet.iter('{' + MAIN + '}mergeCell'):
        ref = merged.get('ref') or ''
        c1, r1, c2, r2 = range_boundaries(ref)
        if not (1 <= r1 <= r2 <= MAX_ROWS and 1 <= c1 <= c2 <= MAX_COLUMNS):
            raise ValueError('Report merge exceeds limits')
        for row in range(r1, r2 + 1):
            for col in range(c1, c2 + 1):
                if (row, col) in merged_positions: raise ValueError('Overlapping source merges')
                merged_positions.add((row, col))
        merges.append({'range': ref, 'min_row': r1, 'max_row': r2, 'min_col': c1, 'max_col': c2})
    widths, hidden_columns, heights, hidden_rows, outline = {}, set(), {}, set(), {}
    for column in sheet.iter('{' + MAIN + '}col'):
        first, last = int(column.get('min', '0')), int(column.get('max', '0'))
        if first < 1 or last < first: raise ValueError('Invalid source columns')
        first, last = max(1, first), min(MAX_COLUMNS, last)
        for col in range(first, last + 1):
            if column.get('width') is not None:
                widths[col] = _finite(column.get('width'), 1, 200, 8.43)
            if column.get('hidden') == '1': hidden_columns.add(col)
    for row in sheet.iter('{' + MAIN + '}row'):
        index = int(row.get('r', '0'))
        if not 1 <= index <= MAX_ROWS:
            raise ValueError('Report row exceeds limits')
        if row.get('ht') is not None: heights[index] = _finite(row.get('ht'), 1, 600, 15)
        if row.get('hidden') == '1': hidden_rows.add(index)
        outline[index] = int(row.get('outlineLevel', '0'))
        if not 0 <= outline[index] <= 7: raise ValueError('Invalid source outline')
    return {'occupied': occupied, 'formulas': formulas, 'styled': styled, 'merges': merges,
            'widths': widths, 'heights': heights, 'hidden_columns': hidden_columns, 'hidden_rows': hidden_rows,
            'print_areas': print_areas, 'outline': outline, 'rich_text': rich_text}


def _finite(value, low, high, default):
    try:
        number = float(value)
        return number if math.isfinite(number) and low <= number <= high else default
    except (ValueError, TypeError, OverflowError):
        return default


def _theme(book):
    if not book.loaded_theme:
        return []
    try:
        root = _xml(book.loaded_theme)
        scheme = root.find('.//{' + DRAW + '}clrScheme')
        result = []
        for name in ('lt1', 'dk1', 'lt2', 'dk2', 'accent1', 'accent2', 'accent3', 'accent4', 'accent5', 'accent6', 'hlink', 'folHlink'):
            node = scheme.find('{' + DRAW + '}' + name) if scheme is not None else None
            child = node[0] if node is not None and len(node) else None
            result.append((child.get('val') if child.tag.endswith('srgbClr') else child.get('lastClr')) if child is not None else None)
        return result
    except (ValueError, etree.XMLSyntaxError):
        return []


def _color(color, theme):
    if color is None: return None
    value = None
    if color.type == 'rgb': value = color.rgb
    elif color.type == 'indexed' and 0 <= color.indexed < len(COLOR_INDEXED): value = COLOR_INDEXED[color.indexed]
    elif color.type == 'theme' and 0 <= color.theme < len(theme): value = theme[color.theme]
    if not isinstance(value, str) or not re.fullmatch(r'(?:[0-9a-fA-F]{2})?[0-9a-fA-F]{6}', value): return None
    value = value[-6:]
    tint = _finite(color.tint, -1, 1, 0)
    if tint:
        rgb = tuple(int(value[i:i + 2], 16) / 255 for i in (0, 2, 4))
        h, light, sat = colorsys.rgb_to_hls(*rgb)
        light = light * (1 + tint) if tint < 0 else light * (1 - tint) + tint
        value = ''.join(f'{round(part * 255):02X}' for part in colorsys.hls_to_rgb(h, light, sat))
    return '#' + value.upper()


def _resolved_runs(runs, value, style, theme):
    if not runs: return [], ''
    if not isinstance(value, str) or ''.join(run['text'] for run in runs) != value:
        return [], 'Оформление частей текста не подтверждено; показано сохранённое значение.'
    result = []
    for run in runs:
        font = run['font']
        resolved = {key: style[key] for key in ('font_weight', 'font_style', 'font_size_pt', 'color')}
        if 'b' in font: resolved['font_weight'] = 700 if font['b'] else 400
        if 'i' in font: resolved['font_style'] = 'italic' if font['i'] else 'normal'
        if 'size' in font: resolved['font_size_pt'] = font['size']
        if 'color' in font: resolved['color'] = _color(Color(**font['color']), theme) or resolved['color']
        result.append({'text': run['text'], 'style': resolved})
    return result, ''


def _format_sections(fmt):
    sections = [[]]; colors = [None]; quoted = False; i = 0
    while i < len(fmt):
        char = fmt[i]
        if char == '\\':
            if i + 1 >= len(fmt): return None
            sections[-1].append((fmt[i + 1], True)); i += 2; continue
        if char == '"': quoted = not quoted
        elif quoted: sections[-1].append((char, True))
        elif char == '[':
            end = fmt.find(']', i + 1)
            if end < 0: return None
            content = fmt[i + 1:end]
            if re.match(r'\s*[<>=]', content): return None
            palette = {'black': '#000000', 'white': '#FFFFFF', 'red': '#FF0000', 'green': '#008000',
                       'blue': '#0000FF', 'yellow': '#FFFF00', 'magenta': '#FF00FF', 'cyan': '#00FFFF'}
            if content.casefold() in palette:
                colors[-1] = palette[content.casefold()]
            elif content.startswith('$'):
                currency = re.fullmatch(r'\$([^\[\]\\;"\s-]{0,8})(?:-([0-9A-Fa-f]{3,8}))?', content)
                if (currency is None or currency[1] not in {'', '$', '€', '£', '¥', '₽', 'руб.', 'р.', 'USD', 'EUR', 'RUB'}
                        or (currency[2] is not None and currency[2].casefold() not in {'409', '419'})):
                    return None
                sections[-1].extend((letter, True) for letter in currency[1])
            else:
                return None
            i = end
        elif char == ']': return None
        elif char in '_*':
            if i + 1 >= len(fmt): return None
            i += 1
        elif char == ';': sections.append([]); colors.append(None)
        else: sections[-1].append((char, False))
        i += 1
    return None if quoted or len(sections) > 4 else (sections, colors)


def _plain(value):
    return str(value).removesuffix('.0').replace('.', ',')


def format_saved(value, number_format):
    """Apply supported display formats only; never convert financial units."""
    if value is None: return {'text': '', 'note': ''}
    if isinstance(value, bool): return {'text': 'Да' if value else 'Нет', 'note': ''}
    if isinstance(value, (datetime.date, datetime.datetime, datetime.time)):
        # Keep the complete saved timestamp when a date format is unfamiliar.
        fmt = str(number_format or '').lower()
        if isinstance(value, datetime.time): return {'text': value.isoformat(), 'note': FORMAT_NOTE}
        known = {'dd.mm.yyyy': '%d.%m.%Y', 'dd/mm/yyyy': '%d/%m/%Y', 'dd.mm.yy': '%d.%m.%y',
                 'yyyy-mm-dd': '%Y-%m-%d', 'yyyy-mm-dd h:mm:ss': '%Y-%m-%d %H:%M:%S'}
        if fmt in known: return {'text': value.strftime(known[fmt]), 'note': ''}
        day = value.strftime('%d.%m.%Y')
        if isinstance(value, datetime.datetime) and value.time() != datetime.time(): day += ' ' + value.time().isoformat()
        return {'text': day, 'note': FORMAT_NOTE}
    if type(value) not in (int, float): return {'text': str(value), 'note': ''}
    if not math.isfinite(value): return {'text': 'Нет данных', 'note': 'Сохранённое число не является конечным.'}
    fmt = str(number_format or 'General')
    if fmt.lower() in {'general', '@'}: return {'text': _plain(value), 'note': ''}
    parsed = _format_sections(fmt)
    if parsed is None: return {'text': _plain(value), 'note': FORMAT_NOTE}
    sections, colors = parsed
    index = 1 if value < 0 and len(sections) >= 2 else 2 if value == 0 and len(sections) >= 3 else 0
    tokens = sections[index]
    slots = [i for i, (char, literal) in enumerate(tokens) if not literal and char in '0#?']
    if not slots:
        return {'text': ''.join(char for char, _ in tokens), 'note': '', 'color': colors[index]}
    first, last = slots[0], slots[-1]
    numeric = tokens[first:last + 1]
    if any((literal and not char.isspace()) or (not literal and char not in '0#., ') for char, literal in numeric):
        return {'text': _plain(value), 'note': FORMAT_NOTE}
    pattern = ''.join(char for char, _ in numeric)
    if pattern.count('.') > 1: return {'text': _plain(value), 'note': FORMAT_NOTE}
    integer, _, fractional = pattern.partition('.')
    places = sum(char in '0#' for char in fractional)
    if places > 12: return {'text': _plain(value), 'note': FORMAT_NOTE}
    percent = sum(char == '%' and not literal for char, literal in tokens)
    if percent > 1: return {'text': _plain(value), 'note': FORMAT_NOTE}
    suffix = tokens[last + 1:]; commas = 0
    while suffix and suffix[0] == (',', False): commas += 1; suffix = suffix[1:]
    if commas > 3: return {'text': _plain(value), 'note': FORMAT_NOTE}
    try:
        with localcontext() as context:
            context.prec = 340
            number = Decimal(str(abs(value) if index == 1 else value))
            number = number * (100 if percent else 1) / (1000 ** commas)
            number = number.quantize(Decimal(1).scaleb(-places), rounding=ROUND_HALF_UP)
            grouping = ',' in integer or ' ' in integer
            text = format(number, (',' if grouping else '') + '.' + str(places) + 'f')
    except (InvalidOperation, ValueError, OverflowError): return {'text': _plain(value), 'note': FORMAT_NOTE}
    optional = len(fractional) - len(fractional.rstrip('#'))
    if optional and '.' in text:
        for _ in range(optional):
            if text.endswith('0'): text = text[:-1]
        text = text.rstrip('.')
    text = text.replace(',', '\u202f').replace('.', ',')
    prefix = ''.join(char for char, _ in tokens[:first])
    tail = ''.join(char for char, _ in suffix)
    return {'text': prefix + text + tail, 'note': '', 'color': colors[index]}


def _style(cell, theme):
    font, fill, alignment, border = cell.font or Font(), cell.fill or PatternFill(), cell.alignment or Alignment(), cell.border or Border()
    result = {'font_weight': 700 if font.b else 400, 'font_style': 'italic' if font.i else 'normal',
              'font_size_pt': _finite(font.sz, 6, 48, 11), 'color': _color(font.color, theme) or '#000000',
              'background': _color(fill.fgColor, theme) if fill.patternType == 'solid' else '#FFFFFF',
              'horizontal': alignment.horizontal or ('right' if type(cell.value) in (int, float) else 'left'),
              'vertical': alignment.vertical or 'bottom', 'indent': _finite(alignment.indent, 0, 20, 0),
              'wrap': bool(alignment.wrap_text), 'borders': {}}
    for side in ('left', 'right', 'top', 'bottom'):
        line = getattr(border, side)
        if line and line.style: result['borders'][side] = {'style': line.style, 'color': _color(line.color, theme) or '#000000'}
    return result


def saved_report(raw, *, book=None):
    """Pure source model for the unique report sheet, with bounded metadata."""
    if len(raw) > MAX_SOURCE_BYTES: return _missing('Размер исходной финмодели превышает допустимый предел.')
    owned = book is None
    if owned: book = load_workbook(io.BytesIO(raw), read_only=True, data_only=True)
    try:
        names = [name for name in book.sheetnames if _name(name) == 'отчет']
        if len(names) != 1:
            return _missing('В книге несколько листов «ОТЧЕТ»/«ОТЧЁТ»; основной свод неоднозначен.' if names else
                            'В исходной книге нет листа «ОТЧЕТ»/«ОТЧЁТ».')
        name = names[0]
        layout = _layout(raw, name)
        if not layout['occupied']: return _missing('Лист «' + name + '» не содержит сохранённых данных или формул.')
        positions = set(layout['occupied']) | layout['styled']
        for merged in layout['merges']:
            positions.add((merged['min_row'], merged['min_col'])); positions.add((merged['max_row'], merged['max_col']))
        r1, r2 = min(r for r, _ in positions), max(r for r, _ in positions)
        c1, c2 = min(c for _, c in positions), max(c for _, c in positions)
        merges = [item for item in layout['merges'] if r1 <= item['min_row'] <= item['max_row'] <= r2 and c1 <= item['min_col'] <= item['max_col'] <= c2]
        covered, anchors = {}, {}
        for merged in merges:
            anchor = (merged['min_row'], merged['min_col'])
            anchors[anchor] = merged
            for r in range(merged['min_row'], merged['max_row'] + 1):
                for c in range(merged['min_col'], merged['max_col'] + 1):
                    if (r, c) != anchor:
                        if (r, c) in covered or (r, c) in layout['occupied']:
                            raise ValueError('Overlapping or occupied covered merge cell')
                        covered[(r, c)] = get_column_letter(anchor[1]) + str(anchor[0])
        rows, theme = [], _theme(book)
        for index, row in enumerate(book[name].iter_rows(min_row=r1, max_row=r2, min_col=c1, max_col=c2), r1):
            cells = []
            for col, cell in enumerate(row, c1):
                coordinate = get_column_letter(col) + str(index)
                if (index, col) in covered:
                    cells.append({'cell': coordinate, 'covered_by': covered[(index, col)], 'value': cell.value,
                                  'number_format': cell.number_format or 'General', 'style': _style(cell, theme),
                                  'style_id': getattr(cell, 'style_id', 0) or 0,
                                  'rich_text_runs': [], 'rich_text_note': ''}); continue
                formatted = format_saved(cell.value, cell.number_format)
                source_style = _style(cell, theme)
                rich_runs, rich_note = _resolved_runs(layout['rich_text'].get(coordinate), cell.value, source_style, theme)
                formula = (index, col) in layout['formulas']
                missing_formula = formula and cell.value in (None, '')
                merged = anchors.get((index, col), {})
                cells.append({'cell': coordinate, 'text': 'Нет сохранённого значения' if missing_formula else formatted['text'],
                              'value': cell.value, 'number_format': cell.number_format or 'General', 'style': source_style,
                              'style_id': getattr(cell, 'style_id', 0) or 0,
                              'format_color': formatted.get('color'),
                              'rich_text_runs': rich_runs, 'rich_text_note': rich_note,
                              'formula': formula, 'missing_formula': missing_formula, 'error': cell.data_type == 'e',
                              'note': 'Формула без сохранённого результата.' if missing_formula else formatted['note'],
                              'rowspan': merged.get('max_row', index) - index + 1,
                              'colspan': merged.get('max_col', col) - col + 1, 'covered_by': None})
            rows.append({'row': index, 'height_pt': layout['heights'].get(index), 'hidden_in_source': index in layout['hidden_rows'],
                         'outline_level': layout['outline'].get(index, 0), 'cells': cells})
        columns = [{'column': get_column_letter(col), 'width': layout['widths'].get(col, 8.43),
                    'hidden_in_source': col in layout['hidden_columns']} for col in range(c1, c2 + 1)]
        return {'state': 'ok', 'sheet': name, 'rows': rows, 'columns': columns, 'merges': merges, 'print_areas': layout['print_areas'],
                'bounds': {'min_row': r1, 'max_row': r2, 'min_col': c1, 'max_col': c2}}
    except (ValueError, KeyError, TypeError, zipfile.BadZipFile, etree.XMLSyntaxError, OverflowError):
        return _missing('Не удалось однозначно прочитать ограниченную таблицу листа «ОТЧЕТ»/«ОТЧЁТ».')
    finally:
        if owned: book.close()


def _css(style):
    horizontal = style['horizontal'] if style['horizontal'] in {'left', 'right', 'center', 'justify'} else 'left'
    vertical = {'center': 'middle', 'top': 'top', 'bottom': 'bottom'}.get(style['vertical'], 'bottom')
    rules = [f'font-weight:{style["font_weight"]}', 'font-style:' + style['font_style'],
             f'font-size:{style["font_size_pt"]}pt', 'color:' + style['color'],
             'background-color:' + (style['background'] or '#FFFFFF'), 'text-align:' + horizontal,
             'vertical-align:' + vertical, 'white-space:' + ('normal' if style['wrap'] else 'nowrap'),
             f'padding:2px 4px 2px {4 + 12 * style["indent"]}px', 'border:0']
    for side, line in style['borders'].items():
        width = 3 if line['style'] in {'thick', 'double'} else 2 if line['style'].startswith('medium') else 1
        kind = 'double' if line['style'] == 'double' else 'dotted' if line['style'] in {'dotted', 'hair'} else 'dashed' if 'dash' in line['style'].lower() else 'solid'
        rules.append(f'border-{side}:{width}px {kind} {line["color"]}')
    return ';'.join(rules)


def render_report(model):
    if model.get('state') != 'ok':
        return '<p class="missing">' + escape(model.get('reason') or 'Основной свод финмодели недоступен.') + '</p>'
    out = ['<section class="executive-finance-primary" data-source-sheet="' + escape(model['sheet'], quote=True) + '">',
           '<div class="executive-table-scroll" tabindex="0" role="region" aria-label="Сводная таблица финмодели, прокрутка по горизонтали">',
           '<table class="executive-approved-report"><caption>Утверждённая финмодель · лист «' + escape(model['sheet']) + '»</caption><colgroup>']
    out.extend('<col style="width:' + str(col['width']) + 'ch" data-source-column="' + col['column'] + '">' for col in model['columns'])
    out.append('</colgroup><tbody>')
    for row in model['rows']:
        out.append('<tr data-source-row="' + str(row['row']) + '"' + (' style="height:' + str(row['height_pt']) + 'pt"' if row['height_pt'] else '') + '>')
        header = any(_name(cell.get('value') or '') == 'показатель' for cell in row['cells'])
        for cell in row['cells']:
            if cell['covered_by']: continue
            tag = 'th' if header else 'td'
            display_style = dict(cell['style'])
            if cell['format_color']: display_style['color'] = cell['format_color']
            attrs = (' data-source-cell="' + cell['cell'] + '" data-source-number-format="' + escape(cell['number_format'], quote=True)
                     + '" style="' + _css(display_style) + '" rowspan="' + str(cell['rowspan']) + '" colspan="' + str(cell['colspan']) + '"')
            content = escape(cell['text']).replace('\n', '<br>')
            if cell['rich_text_runs']:
                content = ''.join('<span data-source-rich-run="' + str(index) + '" style="font-weight:'
                                  + str(run['style']['font_weight']) + ';font-style:' + run['style']['font_style']
                                  + ';font-size:' + str(run['style']['font_size_pt']) + 'pt;color:' + run['style']['color'] + '">'
                                  + escape(run['text']).replace('\n', '<br>') + '</span>' for index, run in enumerate(cell['rich_text_runs']))
            out.append('<' + tag + attrs + (' scope="col"' if header else '') + '>' + content
                       + ('<small class="executive-finance-cell-note">' + escape(cell['note']) + '</small>' if cell['note'] else '')
                       + ('<small class="executive-finance-cell-note">' + escape(cell['rich_text_note']) + '</small>' if cell['rich_text_note'] else '') + '</' + tag + '>')
        out.append('</tr>')
    out.append('</tbody></table></div></section>')
    return ''.join(out)
