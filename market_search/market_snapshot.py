"""Present the cabinet's own market report in a read-only opaque frame."""
from __future__ import annotations

import html
import json
import secrets

import plato_question
from .cabinet import CABINET_PAGE


def frame(data: dict) -> str:
    # Only trusted local script source is executed. Report values enter as JSON
    # (with HTML metacharacters escaped), never as source. No editor APIs, key,
    # storage, live map or parent privileges are delegated to the frame.
    css = CABINET_PAGE.split('<style>', 1)[1].split('</style>', 1)[0]
    js = CABINET_PAGE.split('<script>\n__DEVELOPAID_PLATO_PACK__', 1)[1].rsplit('</script>', 1)[0]
    js = plato_question.script() + js.replace('__DEVELOPAID_LAND_MAP_KIT__', '')
    # jsonable_encoder is the same projection sent by the native FastAPI route.
    from fastapi.encoders import jsonable_encoder
    payload = json.dumps(jsonable_encoder(data), ensure_ascii=False, allow_nan=False)
    payload = payload.replace('&', '\\u0026').replace('<', '\\u003c').replace('>', '\\u003e')
    nonce = secrets.token_urlsafe(24)
    policy = (f"default-src 'none'; script-src 'nonce-{nonce}'; style-src 'unsafe-inline'; "
              "img-src data: https://developaid.ru/land/basemap; connect-src 'none'; "
              "object-src 'none'; frame-src 'none'; base-uri 'none'; form-action 'none'")
    boot = """
    const data = JSON.parse(document.getElementById('market-snapshot-data').textContent);
    lastReport = data;
    render(data);
    const out = document.getElementById('out');
    const resize = () => parent.postMessage({type:'developaid-market-height',
      height:Math.max(160, Math.ceil(out.getBoundingClientRect().height + 70))}, '*');
    new ResizeObserver(resize).observe(out);
    resize();
    """
    doc = ('<!doctype html><html lang="ru"><head><meta charset="utf-8">'
           '<meta name="viewport" content="width=device-width,initial-scale=1">'
           '<meta http-equiv="Content-Security-Policy" content="' + html.escape(policy, quote=True) + '">'
           '<meta name="referrer" content="no-referrer">'
           '<style>' + css + '\nbody{margin:0;background:#fff} main{max-width:none;padding:0}'
           ' .headcard,.card{overflow-x:auto} #out{min-height:100px} .tm-form{display:none}</style>'
           '</head><body data-readonly-market-snapshot><main>'
           '<p class="muted">Дата рынка указана в самом отчёте. Дата сводки не подменяет дату источника.</p>'
           '<div id="out"></div></main><div id="tip" role="status"></div>'
           '<script type="application/json" id="market-snapshot-data">' + payload + '</script>'
           '<script nonce="' + nonce + '">' + js + '\n' + boot + '</script></body></html>')
    return ('<iframe data-market-snapshot title="Отчёт о рынке" sandbox="allow-scripts" '
            'referrerpolicy="no-referrer" style="display:block;width:100%;height:650px;border:0" srcdoc="'
            + html.escape(doc, quote=True) + '"></iframe>')
