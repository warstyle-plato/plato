"""Сопоставить скан Вестника №36 т.1 с текстовой таблицей 2 без подсказки из неё."""
import csv
import hashlib
import subprocess
import sys
import tempfile
from pathlib import Path
import numpy as np
from PIL import Image
import re, html

def scans(folder):
    seq = 0
    for i in range(29):
        a = 1 - np.asarray(Image.open(folder / f'kr-{i:03}.png'), dtype=np.float32) / 255
        for x in (0, 417):
            y = np.where((a[:, x+120:x+462] > .33).sum(1) > 300)[0]
            y = y[np.r_[True, np.diff(y) > 1]]
            top = 3 if not i and not x else 1
            for u, v in zip(y[top:], y[top+1:]):
                seq += 1
                yield seq, i + 490, x, a[u+3:v-2, x:x+474]

def glyph(row, center):
    start = round(center) - 5
    cell = row[:, start:start+10]
    ys, xs = np.where(cell > .4)
    if not len(xs):
        return np.zeros((12, 9))
    crop = cell[min(ys):max(ys)+1,min(xs):max(xs)+1]
    return np.asarray(Image.fromarray(crop).resize((9,12)))

def read(folder):
    rows = list(scans(folder))
    # Цифры учим только по последовательным номерам, не по кварталам и не по Кр.
    train = [[] for _ in range(10)]
    for n, _, _, row in rows:
        for j, digit in enumerate(str(n)):
            center = 152.5 + (j - (len(str(n))-1)/2)*9.95
            train[int(digit)].append(glyph(row,center))
    templates = np.array([np.array(t)[np.linspace(0,len(t)-1,64,dtype=int)] for t in train])
    for n, page, x, row in rows:
        digits = [216.7,226.7,241.5,251.5,266.5,276.5,286.5,296.5,306.5,316.5,326.5,
                  390,404,414,424,434]
        g = np.array([glyph(row, c) for c in digits])
        distances = np.mean((g[:,None,None] - templates)**2,axis=(3,4)).min(axis=2)
        values = ''.join(map(str,np.argmin(distances,axis=1)))
        best, second = np.sort(distances,axis=1)[:,:2].T
        yield n,page,values[:2]+':'+values[2:4]+':'+values[4:11],values[11]+','+values[12:],max(best),min(second-best)

def consolidated(path):
    result = []
    for line in html.unescape(re.sub("<[^>]+>", " ", path.read_text())).splitlines():
        fields = line.split()
        if len(fields)==3 and fields[0].isdigit() and re.fullmatch(r"77:\d{2}:\d{7}",fields[1]):
            result.append(tuple(fields[1:]))
    return result

SCAN_SHA = "2e642e921eadb52161013abf0e76cc976158c0e7dd27cf6e8e92f0e4a76704d2"
HEADER = "row page quarter kr text_quarter text_kr loss margin result".split()


def compare(decoded, expected):
    if len(decoded) != 3122 or len(expected) != len(decoded) or len(dict(expected)) != len(expected):
        raise ValueError("Неполная таблица или повторный квартал")
    for item, (other, rate) in zip(decoded, expected):
        n, page, key, rent, loss, margin = item
        outcome = ("unreadable" if not (loss <= .035 and margin >= .05)
                   else "different" if (key, rent) != (other, rate) else "match")
        yield n, page, key, rent, other, rate, f"{loss:.5f}", f"{margin:.5f}", outcome


def report(folder, text, path):
    results = list(compare(list(read(folder)), consolidated(text)))
    with path.open("w", newline="", encoding="utf-8") as out:
        writer = csv.writer(out, delimiter="\t", lineterminator="\n")
        writer.writerow(HEADER)
        writer.writerows(results)
    problems = [r for r in results if r[-1] != "match"]
    print(f"Совпало {len(results)-len(problems)}/{len(results)}, требуют проверки {len(problems)}")
    return bool(problems)


if __name__ == "__main__":
    pdf, text, path = map(Path, sys.argv[1:])
    if hashlib.sha256(pdf.read_bytes()).hexdigest() != SCAN_SHA:
        raise ValueError("Другой выпуск. Повторно проверить сетку, шрифт и страницы.")
    with tempfile.TemporaryDirectory() as tmp:
        subprocess.run(["pdfimages", "-f", "490", "-l", "518", "-png", str(pdf), tmp + "/kr"], check=True)
        sys.exit(report(Path(tmp), text, path))
