# DevelopAid · образ для Yandex Cloud Compute
FROM python:3.11-slim

# Сертификаты: НСПД выпускает сертификат национальным УЦ, поэтому в образ
# кладётся системный набор, а корневой сертификат Минцифры при необходимости
# монтируется в /usr/local/share/ca-certificates и подхватывается update-ca-certificates.
# fontconfig и DejaVu — для PDF: в python:3.11-slim нет ни одного шрифта, а
# встроенная в PDF гарнитура Helvetica не содержит кириллицы, поэтому отчёт
# либо не собирается вовсе, либо выходит с пустыми прямоугольниками вместо букв.
# tesseract с русским нужен и сканам торгов по КРТ, и фото ТЭП в v2. Английский
# задаём явно: OCR таблиц запускается как rus+eng, а надеяться на неявную
# зависимость Debian нельзя — зелёный образ без языка распознавания хуже красного.
RUN apt-get update \
 && apt-get install -y --no-install-recommends \
      ca-certificates tzdata curl fontconfig fonts-dejavu-core \
      tesseract-ocr tesseract-ocr-rus tesseract-ocr-eng \
 && command -v tesseract \
 && tesseract --version >/dev/null \
 && tesseract --list-langs | grep -qx 'rus' \
 && tesseract --list-langs | grep -qx 'eng' \
 && rm -rf /var/lib/apt/lists/*

ENV TZ=Europe/Moscow \
    PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1

WORKDIR /app
COPY requirements.txt .
# Сеть на ядре до pypi.org рвётся на чтении: соединение устанавливается, а
# ответ приходит не всегда, и сборка падала на «Read timed out (read
# timeout=15)». Пятнадцати секунд там мало, а повторов по умолчанию пять —
# ждём дольше и упорнее. Зеркало подставляется без правки файла:
# docker build --build-arg PIP_INDEX_URL=<адрес зеркала> .
ARG PIP_INDEX_URL=https://pypi.org/simple
RUN pip install --no-cache-dir --timeout 120 --retries 10 \
      --index-url "$PIP_INDEX_URL" -r requirements.txt

# Chromium для запуска штатного калькулятора ГлавАПУ на сервере: копия его
# методики отставала от города, и расхождение находил человек, а не мы.
# В python:3.11-slim нет ни браузера, ни системных библиотек к нему, поэтому
# ставим их вместе (--with-deps). Образ тяжелеет примерно на 500 МБ; сборка
# без браузера — docker build --build-arg INSTALL_BROWSER=0, тогда расчёт
# останется на серверных формулах, как до перехода.
ARG INSTALL_BROWSER=1
# Браузер тоже качается из сети, и на той же сети скачивание срывается. Три
# попытки вместо одной: пересобирать весь образ из-за одного оборванного
# соединения — двадцать минут на ровном месте.
#
# И сборка обязана падать, если браузера не стало. Прежний цикл после трёх
# неудачных попыток просто шёл дальше: образ уезжал без браузера, CI оставался
# зелёным, а на проде это выходило как «ТЭП посчитан формулами» и «PDF прежнего
# вида» — 20.08.2026 именно так и вышло. Зелёная сборка, не собравшая того, ради
# чего затевалась, хуже красной: красную видно.
#
# Проверка — настоящим запуском, а не наличием файла: именно запуск и падал на
# проде, а файл при этом мог лежать не той сборкой и не в том каталоге.
#
# Сборок две. Playwright при headless запускает не полный Chromium, а отдельный
# `chromium-headless-shell`, и качается он отдельно. В образе стоял только
# полный, и на проде 20.08.2026 всё, что заводит браузер, падало на «Executable
# doesn't exist»: печать PDF откатывалась к диалогу браузера, ТЭП — к серверным
# формулам. Старые версии playwright имени `chromium-headless-shell` не знают,
# поэтому при отказе ставим как раньше — запуск умеет отступать сам.
RUN if [ "$INSTALL_BROWSER" = "1" ]; then \
      for attempt in 1 2 3; do \
        if playwright install --with-deps chromium chromium-headless-shell \
           || playwright install --with-deps chromium; then break; fi; \
        echo "playwright install: попытка $attempt не удалась"; sleep 10; \
      done; \
      python -c "from playwright.sync_api import sync_playwright; \
p=sync_playwright().start(); b=p.chromium.launch(args=['--no-sandbox']); \
print('браузер поднимается:', p.chromium.executable_path); b.close(); p.stop()" \
      && rm -rf /var/lib/apt/lists/*; \
    fi

COPY . .

# A separate pinned Russian model serves only explicit contracts BODY captures.
# Keep Debian's languages and legacy OCR environment unchanged. This build-only
# transport uses the exact official commit URL and verifies bytes/SHA/license.
COPY reference_data/ocr/contracts_body_model.json /usr/share/developaid/ocr/contracts-body/model.json
COPY third_party/licenses/tesseract-tessdata-Apache-2.0.txt /usr/share/developaid/ocr/contracts-body/LICENSE
RUN python scripts/install_contracts_body_ocr_model.py \
      --manifest /usr/share/developaid/ocr/contracts-body/model.json \
      --license /usr/share/developaid/ocr/contracts-body/LICENSE \
 && chmod 444 /usr/share/developaid/ocr/contracts-body/model.json /usr/share/developaid/ocr/contracts-body/LICENSE \
 && chmod 555 /usr/share/developaid/ocr/contracts-body
ENV DEVELOPAID_CONTRACTS_BODY_TESSDATA_DIR=/opt/developaid/ocr/contracts-body/681be2c2bead1bc7bd235df88c44e8e60ae73ae866840c0ad4e3b4c247bd37c2

# Единственный исходный реестр упаковывается вне /app/data: этот каталог
# штатный deploy закрывает постоянным томом с прежним состоянием.
COPY data/normatives/registry.json reference_data/normatives_registry.json
COPY data/mo_market_price.csv data/mo_market_price_379r.csv reference_data/ksr/

# Коммит запекается в образ: по версии не отличить выкаченный образ от
# собранного часом раньше, а выкатка обязана убедиться, что подняла именно то,
# что выпускала. Слой последний — иначе правка кода сбрасывала бы кэш сборки.
ARG APP_COMMIT=""
ENV APP_COMMIT=$APP_COMMIT

# Only native production-image builders opt in. Other builds stay inactive;
# runtime also checks that this process is the local Monitor core.
ARG DEVELOPAID_DISK_WEEKLY_WORKER=0
ENV DEVELOPAID_DISK_WEEKLY_WORKER=$DEVELOPAID_DISK_WEEKLY_WORKER

EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
  CMD curl -fsS http://127.0.0.1:8000/health || exit 1

# Одного воркера мало: выгрузка модели с очередями занимает около 22 секунд и
# блокирует процесс. Два воркера — минимум, чтобы страница отвечала во время выгрузки.
# main_registry импортирует штатный main и добавляет только реестр Telegram-пользователей.
CMD ["uvicorn", "main_registry:app", "--host", "0.0.0.0", "--port", "8000", "--workers", "2", "--timeout-keep-alive", "75"]
