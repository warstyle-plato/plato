"""Pinned build/runtime metadata; loading it never discovers native assets."""
from __future__ import annotations

import json
from pathlib import Path
import re

MANIFEST = Path(__file__).parent / 'reference_data' / 'ocr' / 'contracts_body_model.json'
MAX_DOWNLOAD_BYTES = 25 * 1024**2


def load_manifest(path=MANIFEST):
    with Path(path).open('rb') as handle:
        raw = handle.read(64 * 1024 + 1)
    if len(raw) > 64 * 1024:
        raise ValueError('Описание русского словаря слишком велико.')
    value = json.loads(raw)
    try:
        model, license = value['model'], value['license']
        digest = lambda s: isinstance(s, str) and re.fullmatch('[a-f0-9]{64}', s)
        if not (value['schema'] == 'contracts-body-ocr-model-v1'
                and value['scope'] == 'contracts_body'
                and value['environment_selector'] == 'DEVELOPAID_CONTRACTS_BODY_TESSDATA_DIR'
                and model['repository'] == 'tesseract-ocr/tessdata'
                and isinstance(model['commit'], str) and re.fullmatch('[a-f0-9]{40}', model['commit'])
                and model['url'] == 'https://raw.githubusercontent.com/tesseract-ocr/tessdata/'
                    + model['commit'] + '/rus.traineddata'
                and digest(model['sha256']) and type(model['bytes']) is int
                and 0 < model['bytes'] <= MAX_DOWNLOAD_BYTES
                and value['directory'] == '/opt/developaid/ocr/contracts-body/' + model['sha256']
                and license['identifier'] == 'Apache-2.0' and digest(license['sha256'])
                and license['commit'] == model['commit']):
            raise ValueError('Описание русского словаря не подтверждено.')
    except (KeyError, TypeError):
        raise ValueError('Описание русского словаря не подтверждено.') from None
    return value
