"""Воспроизводимая проверка приложения 8. Файлы со ссылок в docs/normative-moscow-money.md."""
import hashlib
import html
from pathlib import Path
import re
import subprocess
import sys

PDF_SHA = "b3e619eb0c87fd3e9583250b3cbe3e467a090743398a73f67465412a968ebf87"
QUARTER = r"77:\d{2}:\d{7}"


def official(text):
    result = {}
    for match in re.finditer(r"^(" + QUARTER + ")$", text, re.M):
        key = match[1]
        cells = text[match.end():match.end() + 180].strip().splitlines()
        # ИЖС в PDF содержит пробел тысяч, pdftotext отдаёт его как разрыв строки.
        tail = cells[7] + cells[8] if cells[7].isdigit() else cells[7]
        values = tuple(v.replace(".", ",") for v in cells[:7] + [tail])
        if key in result or not all(re.fullmatch(r"-|\d+,\d{2}", v) for v in values):
            raise ValueError((key, values))
        result[key] = values
    return result


def verify(pdf, consolidated):
    if hashlib.sha256(pdf.read_bytes()).hexdigest() != PDF_SHA:
        raise ValueError("Нужен выпуск № 51 за 2024 год, проверить редакцию и отпечаток")
    text = subprocess.check_output(["pdftotext", "-raw", str(pdf), "-"]).decode()
    pi = official(text)
    other, rent = {}, {}
    for line in html.unescape(re.sub("<[^>]+>", " ", consolidated.read_text())).splitlines():
        fields = line.split()
        if len(fields) < 3 or not fields[0].isdigit() or not re.fullmatch(QUARTER, fields[1]):
            continue
        key = fields[1]
        table = rent if len(fields) == 3 else other
        if key in table:
            raise ValueError("Дубль " + key)
        table[key] = tuple(fields[2:])
    if len(pi) != 3120 or pi != other:
        raise ValueError("Изменилась таблица 1 или разметка")
    if (len(rent) != 3122 or pi.keys() - rent.keys()
            or rent.keys() - pi.keys() != {"77:04:0005001", "77:09:0006001"}
            or rent["77:07:0008006"] != ("0,1161",)):
        raise ValueError("Проверить таблицу 2")
    print("Pi", len(pi), "Кр (сводный текст)", len(rent), "без Pi", sorted(rent.keys() - pi.keys()))


if __name__ == "__main__":
    verify(*map(Path, sys.argv[1:]))
