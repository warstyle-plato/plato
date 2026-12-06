"""Bounded XLSX delivery from the configured calculation core.

No workbook calculation or openpyxl import belongs in the bot transport.
"""
from __future__ import annotations

import io
import json
import re
import struct
import urllib.error
import urllib.request
import zipfile
import zlib
from email.message import Message
from typing import Any

import document_processing

META_HEADER = 'x-developaid-workbook'
MAX_BYTES = 32 * 1024 * 1024
MAX_UNPACKED_BYTES = 256 * 1024 * 1024
MEDIA_TYPE = 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'


def metadata(meta: dict[str, Any], label: str, caption: str) -> str:
    """Only delivery status crosses the header; no calculation data or reasons."""
    return json.dumps({'version': 1, 'label': label, 'caption': caption,
                       'preliminary': bool(meta.get('preliminary')),
                       'missing_count': len(meta.get('missing') or [])},
                      ensure_ascii=True, separators=(',', ':'))


def _metadata(value: str) -> dict[str, Any]:
    if not value or len(value) > 4096:
        raise ValueError('Сервис не подтвердил состояние Excel-модели.')
    try:
        data = json.loads(value)
    except (ValueError, TypeError):
        raise ValueError('Сервис передал некорректное состояние Excel-модели.') from None
    if (not isinstance(data, dict)
            or set(data) != {'version', 'label', 'caption', 'preliminary', 'missing_count'}
            or type(data['version']) is not int or data['version'] != 1
            or type(data['preliminary']) is not bool
            or type(data['missing_count']) is not int or not 0 <= data['missing_count'] <= 100_000
            or not isinstance(data['label'], str) or not 1 <= len(data['label']) <= 100
            or not isinstance(data['caption'], str) or not 1 <= len(data['caption']) <= 1000
            or any(ord(char) < 32 for char in data['label'] + data['caption'])):
        raise ValueError('Сервис передал некорректное состояние Excel-модели.')
    return data


def _filename(disposition: str) -> str:
    if len(disposition) > 4096 or any(char in disposition for char in '\r\n'):
        raise ValueError('Сервис передал некорректное имя Excel-модели.')
    message = Message()
    message['Content-Disposition'] = disposition
    name = message.get_filename() or 'DevelopAid_model.xlsx'
    name = re.split(r'[/\\]', name)[-1]
    name = ''.join('_' if ord(char) < 32 or ord(char) == 127 or char == '"' else char
                   for char in name).strip(' .')
    if not name.lower().endswith('.xlsx'):
        raise ValueError('Сервис передал файл другого формата вместо Excel-модели.')
    return name[-180:] or 'DevelopAid_model.xlsx'


def _check_xlsx(content: bytes) -> None:
    # ZipFile allocates all central-directory objects on construction. Bound
    # that directory first, so many tiny entries cannot exhaust the bot's RAM.
    end = content.rfind(b'PK\x05\x06', max(0, len(content) - 65_557))
    if end < 0 or end + 22 > len(content) or len(content) > MAX_BYTES:
        raise ValueError('Excel-модель пришла не полностью или повреждена.')
    _, disk, directory_disk, disk_count, count, size, offset, comment = struct.unpack_from(
        '<4s4H2LH', content, end)
    if (disk or directory_disk or disk_count != count or not 1 <= count <= 4096
            or size > 1024 * 1024 or offset + size != end or end + 22 + comment != len(content)):
        raise ValueError('Сервис передал некорректную Excel-модель.')
    try:
        with zipfile.ZipFile(io.BytesIO(content)) as archive:
            entries = archive.infolist()
            names = [entry.filename for entry in entries]
            required = {'[Content_Types].xml', '_rels/.rels', 'xl/workbook.xml'}
            if (not content.startswith(b'PK\x03\x04') or not required.issubset(names)
                    or not any(name.startswith('xl/worksheets/') and name.endswith('.xml') for name in names)
                    or len(entries) > 4096 or len(set(names)) != len(names)
                    or sum(entry.file_size for entry in entries) > MAX_UNPACKED_BYTES
                    or any(entry.flag_bits & 1 or entry.filename.startswith(('/', '\\'))
                           or '..' in entry.filename.replace('\\', '/').split('/') for entry in entries)):
                raise ValueError('Сервис передал некорректную Excel-модель.')
            unpacked = 0
            for entry in entries:
                document_processing.check()
                with archive.open(entry) as part:
                    while chunk := part.read(64 * 1024):
                        unpacked += len(chunk)
                        if unpacked > MAX_UNPACKED_BYTES:
                            raise ValueError('Excel-модель превышает допустимый размер.')
                        document_processing.check()
    except (document_processing.Expired, document_processing.Cancelled):
        raise
    except (zipfile.BadZipFile, RuntimeError, NotImplementedError, zlib.error, EOFError):
        raise ValueError('Excel-модель пришла не полностью или повреждена.') from None


def from_core(url: str, payload: dict[str, Any], timeout: float) -> tuple[bytes, str, dict[str, Any]]:
    request = urllib.request.Request(url, data=json.dumps(payload, ensure_ascii=False,
        allow_nan=False).encode('utf-8'), headers={'Content-Type': 'application/json',
        'Accept': MEDIA_TYPE}, method='POST')
    headers = {'content-type': '', 'content-disposition': '', META_HEADER: ''}
    try:
        with document_processing.operation(seconds=timeout):
            content = document_processing.post_bytes(request, timeout, MAX_BYTES,
                                                     response_headers=headers)
            if headers.get('content-type', '').split(';', 1)[0].strip().lower() != MEDIA_TYPE:
                raise ValueError('Сервис передал ответ другого формата вместо Excel-модели.')
            meta = _metadata(headers.get(META_HEADER, ''))
            filename = _filename(headers.get('content-disposition', ''))
            _check_xlsx(content)
            document_processing.check()
    except urllib.error.HTTPError as exc:
        with exc:
            try:
                detail = json.loads(exc.read(4096).decode('utf-8')).get('detail')
            except (ValueError, UnicodeError, AttributeError):
                detail = None
        if not isinstance(detail, str):
            detail = f'Сервис сборки ответил ошибкой {exc.code}.'
        raise RuntimeError('Excel-модель не получена: ' + detail[:500]) from None
    except (document_processing.Expired, TimeoutError):
        raise RuntimeError('Время сборки Excel-модели истекло. Попробуйте ещё раз.') from None
    except document_processing.Cancelled:
        raise
    except (ValueError, RuntimeError) as exc:
        reason = str(exc).replace('проверки территории', 'сборки Excel-модели')
        raise RuntimeError(reason) from None
    return content, filename, {'_delivery': meta}
