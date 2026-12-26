from __future__ import annotations

import management_shell

import json
from html import escape


AUCTIONS_PAGE = r'''<!doctype html>
<html lang="ru">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>__DEVELOPAID_MANAGEMENT_TITLE__</title>
<style>
/* Палитра, шрифт и формы — те же, что у DevelopAid: сервис один, и страница
   торгов не должна выглядеть чужой. Прямые углы, тонкая серая линия, чёрная
   кнопка, системный шрифт (замечание владельца, 23.08.2026). */
:root{--bg:#f2f2ef;--panel:#fff;--text:#171717;--muted:#6b6b6b;--line:#dedede;--soft:#f7f7f5;--accent:#111;--ok:#1f6b3b;--warn:#8a5a00;--bad:#a33}

*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--text);font:14px/1.45 -apple-system,BlinkMacSystemFont,"Segoe UI",Arial,sans-serif}.shell{max-width:1540px;margin:0 auto;background:var(--panel);min-height:100vh}.content{padding:24px 34px 40px}.badge{display:inline-flex;align-items:center;border:1px solid var(--line);border-radius:0;padding:6px 10px;font-size:12px;background:var(--panel)}.filters{display:grid;grid-template-columns:repeat(3,minmax(0,1fr)) minmax(0,1.5fr) auto;gap:9px;margin-bottom:14px}.filters.wide{grid-template-columns:minmax(0,2fr) repeat(4,minmax(0,1fr))}select,input,button{min-width:0;max-width:100%;text-overflow:ellipsis;min-height:42px;border:1px solid var(--line);border-radius:0;background:var(--panel);color:var(--text);padding:0 11px;font:inherit}button{cursor:pointer;font-weight:700;border-color:#111}button.primary{background:var(--accent);color:#fff}button:disabled{opacity:.45;cursor:not-allowed}.filter-actions{grid-column:1/-1;display:flex;gap:9px;justify-content:flex-end;flex-wrap:wrap}
.krt-actions{align-items:center;justify-content:space-between;border-top:1px solid var(--line);padding-top:10px}
.krt-actions-left,.krt-actions-right{display:flex;gap:8px;align-items:center;flex-wrap:wrap}
.krt-actions button{min-height:42px;padding:0 14px}
#krtRatingBtn{background:#111;color:#fff;border-color:#111}
.krt-rating-target{display:flex;flex-direction:column;gap:3px;font-size:10px;font-weight:700;text-transform:uppercase;letter-spacing:.035em;color:var(--muted)}
.krt-rating-input{display:flex;align-items:center;gap:6px;text-transform:none;letter-spacing:0;font-size:12px;font-weight:500}
.krt-rating-input input{width:126px;min-height:36px;height:36px;padding:0 8px;font-weight:700;color:var(--text)}
.krt-action-note{font-size:11px;color:var(--muted);max-width:265px;line-height:1.3}
@media(max-width:950px){.krt-actions{justify-content:flex-start}.krt-actions-left,.krt-actions-right{width:100%}}
@media(max-width:640px){.krt-actions-left,.krt-actions-right{display:grid;grid-template-columns:1fr;width:100%}.krt-actions button{width:100%}.krt-action-note{max-width:none}}.stats{display:grid;grid-template-columns:repeat(4,1fr);gap:9px;margin-bottom:14px}.stat{border:1px solid var(--line);border-radius:0;background:var(--panel);padding:12px}.stat b{font-size:22px;display:block}.stat span{font-size:12px;color:var(--muted)}.coverage{display:none}.layout{display:grid;grid-template-columns:minmax(0,1.7fr) minmax(360px,.8fr);gap:12px}.tablewrap,.side{border:1px solid var(--line);background:var(--panel);border-radius:0;overflow:hidden}.tablecol{min-width:0;display:flex;flex-direction:column}.scrolltop{overflow-x:auto;overflow-y:hidden;height:14px;margin-bottom:-1px;border:1px solid var(--line);border-bottom:0;background:var(--panel)}.scrolltop>div{height:1px}.scrolltop[hidden]{display:none}.tablewrap{overflow:auto;min-height:420px}table{border-collapse:collapse;width:100%;min-width:900px}table.wide{min-width:1600px;table-layout:fixed}
.coverage{overflow-wrap:anywhere}.coverage-details .foldbody{max-height:22rem;overflow:auto}.coverage-details .foldbody>div+div{margin-top:9px}
#krtReconciliation{min-width:0;max-width:100%;overflow-wrap:anywhere}.krt-reconciliation-table{max-width:100%;overflow-x:auto;margin-top:10px}.krt-reconciliation-table table{min-width:0;table-layout:fixed}.krt-reconciliation-table th,.krt-reconciliation-table td{white-space:normal;overflow-wrap:anywhere;padding:9px 8px}.krt-reconciliation-table th:first-child{width:40%}.krt-reconciliation-table tbody tr{cursor:default}

#krtTableWrap th,#krtTableWrap td{padding:8px 7px}
#krtTableWrap th{font-size:10px;letter-spacing:.025em}
#krtTableWrap .lotname{max-width:none;line-height:1.25;margin:0}
#krtPanel .layout{grid-template-columns:minmax(0,1fr)}
.livemap{position:relative;height:340px;overflow:hidden;background:#eeeee9;border:1px solid var(--line);touch-action:none;cursor:grab;user-select:none}.livemap:active{cursor:grabbing}.lm-tiles,.lm-shapes{position:absolute;left:0;top:0}.lm-tile{position:absolute;width:256px;height:256px;max-width:none;pointer-events:none}.lm-shapes{pointer-events:none;overflow:visible}.lm-land{fill:#c03b32;fill-opacity:.16;stroke:#c03b32;stroke-width:3}.lm-building{fill:#555;fill-opacity:.3;stroke:#333;stroke-width:1.5}.lm-point{fill:#c03b32;stroke:#fff;stroke-width:3}.lm-ctl{position:absolute;right:8px;top:8px;display:flex;flex-direction:column;gap:4px;z-index:2}.lm-ctl button{width:34px;height:34px;min-height:34px;padding:0;font-size:18px;line-height:1;background:#fff}.lm-attr{position:absolute;right:0;bottom:0;background:rgba(255,255,255,.8);font-size:10px;padding:1px 4px}
@media(max-width:640px){.livemap{height:280px}}
.viewswitch{display:flex;flex-wrap:wrap;gap:6px;margin-bottom:10px}.viewswitch button{min-height:34px}.viewswitch button.active{background:var(--ink,#171717);color:#fff;border-color:var(--ink,#171717)}
.sheetwrap{min-height:200px;max-width:100%;max-height:78vh}table.sheet{min-width:0;table-layout:fixed;font-size:12px}table.sheet th{position:sticky;top:0;z-index:2;background:#171717;color:#fff;cursor:pointer;vertical-align:bottom;white-space:normal}table.sheet td{white-space:normal;overflow-wrap:anywhere}
@media(min-width:641px){table.sheet td.k-name{position:sticky;left:0;z-index:1;background:var(--panel,#fff);border-right:1px solid var(--line)}table.sheet th.k-name{left:0;z-index:3}}table.sheet th .arrow{opacity:.7}table.sheet td{vertical-align:top}
table.sheet td .clip{display:-webkit-box;-webkit-line-clamp:3;-webkit-box-orient:vertical;overflow:hidden}table.sheet td.days.past,table.sheet td.status.past{color:#a33}table.sheet tr.sheetrow{cursor:pointer}
table.sheet tr.sheetrow.sel td{background:#f6f6f3}
.krt-proto-shell.lot-shell{width:min(980px,calc(100vw - 44px));overflow:auto}.lot-modal-body{padding:22px 26px}.lot-modal-body .side{border:0;overflow:visible;padding:0}.lot-modal-body .lotnote{margin-bottom:14px;padding-bottom:12px;border-bottom:1px solid var(--line)}.lot-modal-body .lotnote .muted{color:var(--muted)}.lot-modal-body .lotnote div{white-space:pre-wrap}
@media(max-width:700px){.krt-proto-shell.lot-shell{width:100vw}.lot-modal-body{padding:52px 14px 18px}}
.sheet .cmhint{display:none;color:var(--muted);font-size:11px;margin-top:4px}
@media(max-width:640px){table.sheet th.k-plato_comment,table.sheet td.k-plato_comment{display:none}.sheet .cmhint{display:block}}
#krtSide{display:none!important}
#krtTableWrap .krt-tags{display:flex;flex-wrap:wrap;gap:4px;margin-top:5px}
#krtTableWrap .krt-tags .tag{margin:0;padding:3px 5px;font-size:10px}
#krtTableWrap table.wide th:nth-child(1),#krtTableWrap table.wide td:nth-child(1){width:25%}
#krtTableWrap table.wide th:nth-child(2),#krtTableWrap table.wide td:nth-child(2){width:8%}
#krtTableWrap table.wide th:nth-child(3),#krtTableWrap table.wide td:nth-child(3){width:9%}
#krtTableWrap table.wide th:nth-child(4),#krtTableWrap table.wide td:nth-child(4){width:12%}
#krtTableWrap table.wide th:nth-child(5),#krtTableWrap table.wide td:nth-child(5){width:7%}
#krtTableWrap table.wide th:nth-child(6),#krtTableWrap table.wide td:nth-child(6){width:7%}
#krtTableWrap table.wide th:nth-child(7),#krtTableWrap table.wide td:nth-child(7){width:11%}
#krtTableWrap table.wide th:nth-child(8),#krtTableWrap table.wide td:nth-child(8){width:6%}
#krtTableWrap table.wide th:nth-child(9),#krtTableWrap table.wide td:nth-child(9){width:7.5%}
#krtTableWrap table.wide th:nth-child(10),#krtTableWrap table.wide td:nth-child(10){width:7.5%}th{position:sticky;top:0;background:var(--panel);z-index:1;color:var(--muted);font-size:11px;text-transform:uppercase;letter-spacing:.045em;text-align:left;padding:11px 12px;border-bottom:1px solid var(--line)}td{padding:13px 12px;border-bottom:1px solid var(--line);vertical-align:top}tbody tr{cursor:pointer}tbody tr:hover{background:var(--soft)}.lotname{font-weight:700;margin-bottom:4px;max-width:360px}.cad{font:12px ui-monospace,SFMono-Regular,Menlo,monospace;color:var(--muted)}.tag{display:inline-flex;padding:4px 7px;border-radius:0;background:var(--soft);font-size:11px;font-weight:700}.tag.ok{color:var(--ok)}.tag.warn{color:var(--warn)}.tag.new{background:var(--accent);color:#fff;margin-left:7px;vertical-align:2px}
__DEVELOPAID_PLATO_DRAWER_CSS__
.askcard h2{font-size:16px;margin:0 0 6px}.askhint{color:var(--muted);font-size:12px;margin-bottom:10px}.chips{display:flex;flex-wrap:wrap;gap:7px;margin-bottom:10px}.chips button{min-height:34px;font-weight:500;font-size:12px;padding:0 10px;border-color:var(--line)}#askText{width:100%;min-height:74px;padding:9px 11px;resize:vertical;font:inherit}#askOut{margin-top:10px}.plato-answer{border-left:3px solid var(--accent);background:var(--soft);padding:11px 13px;font-size:13px;line-height:1.55;white-space:pre-wrap}details.fold{border:1px solid var(--line);margin-top:10px}details.fold>summary{cursor:pointer;padding:9px 11px;font-size:12px;font-weight:750;color:var(--muted);list-style:none;display:flex;justify-content:space-between;gap:10px}details.fold>summary::-webkit-details-marker{display:none}details.fold>summary:after{content:'развернуть';font-weight:500}details.fold[open]>summary:after{content:'свернуть'}details.fold>summary:hover{background:var(--soft)}.foldbody{padding:0 11px 11px}.ratio-row{display:grid;grid-template-columns:1fr auto;gap:7px;margin-bottom:7px}.brand{display:block;line-height:0}.legal-footer{display:flex;gap:18px;flex-wrap:wrap;margin:0 34px;padding:14px 0 22px;font-size:11px;color:var(--muted);border-top:1px solid var(--line)}.legal-footer a{color:var(--muted)}.plato-footer{margin:0;padding:0 34px;line-height:0}.plato-footer img{width:100%;height:auto;display:block}tr.family>td:first-child{border-left:3px solid var(--accent)}tr.family>td{background:var(--panel)}tr.sub>td:first-child{padding-left:30px}tr.sub>td{background:var(--soft)}.famcount{display:inline-flex;padding:3px 6px;margin-left:7px;background:var(--accent);color:#fff;font-size:11px;font-weight:700;vertical-align:2px}.money{font-weight:750;white-space:normal;overflow:hidden}.money>b,.money>.fit{white-space:nowrap;display:block}.money .source{white-space:normal;overflow-wrap:anywhere;line-height:1.25}.pbatt{position:relative;display:block;height:14px;margin-top:4px;border:1px solid var(--line);border-radius:0;background:var(--soft);overflow:hidden}.pbatt-fill{position:absolute;left:0;top:0;height:100%}.pbatt-pct{position:absolute;left:5px;top:0;font-size:10px;font-weight:750;color:#18202a;text-shadow:0 0 3px #fff,0 0 3px #fff}.side{padding:16px;min-height:420px;position:sticky;top:12px;align-self:start;max-height:calc(100vh - 24px);overflow:auto;scrollbar-gutter:stable;scrollbar-width:thin;scrollbar-color:#b4b8be var(--soft)}.side::-webkit-scrollbar{width:11px}.side::-webkit-scrollbar-track{background:var(--soft)}.side::-webkit-scrollbar-thumb{background:#b4b8be;border:2px solid var(--soft)}.side h2{font-size:18px;margin:0 0 4px}.side .sub{color:var(--muted);font-size:12px;margin-bottom:14px}.empty{display:grid;place-items:center;color:var(--muted);min-height:360px;text-align:center;padding:25px}.kv{display:grid;grid-template-columns:145px 1fr;gap:7px 10px;padding:10px 0;border-bottom:1px solid var(--line)}.kv div:nth-child(odd){color:var(--muted)}.actions{display:flex;gap:8px;flex-wrap:wrap;margin:14px 0}.actions.minor{margin-top:-6px}.actions.minor button{min-height:34px;font-weight:500;font-size:12px;padding:0 10px;border-color:var(--line)}.notice{border-radius:0;padding:10px 11px;background:var(--soft);font-size:12px;margin:10px 0}.notice.warn{color:var(--warn)}.section{margin-top:16px}.section h3{font-size:13px;margin:0 0 7px}.askcard h2{font-size:16px;margin:0 0 6px}.askhint{color:var(--muted);font-size:12px;margin-bottom:10px}.chips{display:flex;flex-wrap:wrap;gap:7px;margin-bottom:10px}.chips button{min-height:34px;font-weight:500;font-size:12px;padding:0 10px;border-color:var(--line)}#askText{width:100%;min-height:74px;padding:9px 11px;resize:vertical;font:inherit}#askOut{margin-top:10px}.plato-answer{border-left:3px solid var(--accent);background:var(--soft);padding:11px 13px;font-size:13px;line-height:1.55;white-space:pre-wrap}details.fold{border:1px solid var(--line);margin-top:10px}details.fold>summary{cursor:pointer;padding:9px 11px;font-size:12px;font-weight:750;color:var(--muted);list-style:none;display:flex;justify-content:space-between;gap:10px}details.fold>summary::-webkit-details-marker{display:none}details.fold>summary:after{content:'развернуть';font-weight:500}details.fold[open]>summary:after{content:'свернуть'}details.fold>summary:hover{background:var(--soft)}.foldbody{padding:0 11px 11px}.ratio-row{display:grid;grid-template-columns:1fr auto;gap:7px;margin-bottom:7px}.brand{display:block;line-height:0}.legal-footer{display:flex;gap:18px;flex-wrap:wrap;margin:0 34px;padding:14px 0 22px;font-size:11px;color:var(--muted);border-top:1px solid var(--line)}.legal-footer a{color:var(--muted)}.plato-footer{margin:0;padding:0 34px;line-height:0}.plato-footer img{width:100%;height:auto;display:block}tr.family>td:first-child{border-left:3px solid var(--accent)}tr.family>td{background:var(--panel)}tr.sub>td:first-child{padding-left:30px}tr.sub>td{background:var(--soft)}.famcount{display:inline-flex;padding:3px 6px;margin-left:7px;background:var(--accent);color:#fff;font-size:11px;font-weight:700;vertical-align:2px}.money{font-weight:750;white-space:nowrap}.pbatt{position:relative;display:block;height:14px;margin-top:4px;border:1px solid var(--line);border-radius:0;background:var(--soft);overflow:hidden}.pbatt-fill{position:absolute;left:0;top:0;height:100%}.pbatt-pct{position:absolute;left:5px;top:0;font-size:10px;font-weight:750;color:#18202a;text-shadow:0 0 3px #fff,0 0 3px #fff}.side{padding:16px;min-height:420px;position:sticky;top:12px;align-self:start;max-height:calc(100vh - 24px);overflow:auto;scrollbar-gutter:stable;scrollbar-width:thin;scrollbar-color:#b4b8be var(--soft)}.side::-webkit-scrollbar{width:11px}.side::-webkit-scrollbar-track{background:var(--soft)}.side::-webkit-scrollbar-thumb{background:#b4b8be;border:2px solid var(--soft)}.side h2{font-size:18px;margin:0 0 4px}.side .sub{color:var(--muted);font-size:12px;margin-bottom:14px}.empty{display:grid;place-items:center;color:var(--muted);min-height:360px;text-align:center;padding:25px}.kv{display:grid;grid-template-columns:145px 1fr;gap:7px 10px;padding:10px 0;border-bottom:1px solid var(--line)}.kv div:nth-child(odd){color:var(--muted)}.actions{display:flex;gap:8px;flex-wrap:wrap;margin:14px 0}.actions.minor{margin-top:-6px}.actions.minor button{min-height:34px;font-weight:500;font-size:12px;padding:0 10px;border-color:var(--line)}.notice{border-radius:0;padding:10px 11px;background:var(--soft);font-size:12px;margin:10px 0}.notice.warn{color:var(--warn)}.section{margin-top:16px}.section h3{font-size:13px;margin:0 0 7px}.krtgroup{margin:18px -16px 0;border-top:1px solid var(--line)}.krtgroup-head{display:flex;align-items:baseline;gap:9px;padding:9px 16px;background:#e6e6e0;border-bottom:1px solid var(--line)}.krtgroup-head b{font-size:13px}.krtgroup-step{display:inline-flex;flex:0 0 auto;width:19px;height:19px;align-items:center;justify-content:center;background:var(--accent);color:#fff;font-size:11px;font-weight:750}.krtgroup-note{font-size:11px;color:var(--muted);margin-left:auto;text-align:right}.krtgroup-body{padding:2px 16px 16px}.krtgroup.g2 .krtgroup-head{background:#e2e9ee}.krtgroup.g3 .krtgroup-head{background:#ece7dd}.krtgroup-body>.section:first-child{margin-top:12px}.items{display:grid;gap:6px}.item{border:1px solid var(--line);border-radius:0;padding:8px 9px;font-size:12px}.item b{display:block;margin-bottom:2px}.source{font-size:11px;color:var(--muted);margin-top:4px}.source.warn{color:var(--warn)}.status{font-size:12px;color:var(--muted);margin-left:auto}.spinner{display:inline-block;width:13px;height:13px;border:2px solid var(--line);border-top-color:var(--text);border-radius:50%;animation:spin .7s linear infinite;vertical-align:-2px;margin-right:5px}@keyframes spin{to{transform:rotate(360deg)}}@media(max-width:950px){.filters,.filters.wide{grid-template-columns:repeat(2,minmax(0,1fr))}.stats{grid-template-columns:1fr 1fr}.layout{grid-template-columns:1fr}.side{min-height:0;position:static;max-height:none;overflow:visible}.brandbar{padding:14px 16px 0}.head{padding:14px 16px 10px}.tabs{padding:0 16px;gap:18px}.content{padding:16px 16px 28px}.plato-footer{padding:0 16px}.legal-footer{margin:0 16px}}
@media(max-width:640px){.filters,.filters.wide{grid-template-columns:minmax(0,1fr)}.stats{grid-template-columns:minmax(0,1fr)}.filter-actions{justify-content:stretch}.filter-actions button{flex:1 1 100%}.kv{grid-template-columns:minmax(0,1fr)}.kv div:nth-child(odd){padding-top:4px}}
.tabs{display:flex;gap:28px;padding:0 34px;border-bottom:1px solid var(--line);overflow:auto;background:var(--panel)}.tabs .tab{border:0;background:none;min-height:0;padding:15px 0 12px;font-size:14px;font-weight:620;color:#777;white-space:nowrap;border-bottom:3px solid transparent}.tabs .tab.active{color:#000;border-color:#000}.hidden{display:none!important}.fit{display:inline-flex;align-items:center;gap:6px;font-weight:750;white-space:nowrap}.fit .light{width:10px;height:10px;border-radius:50%;background:var(--muted);}.fit.ok{color:var(--ok)}.fit.ok .light{background:var(--ok)}.fit.warn{color:var(--warn)}.fit.warn .light{background:var(--warn)}.fit.bad{color:var(--bad)}.fit.bad .light{background:var(--bad)}
.multi{position:relative;min-width:0}.multi-toggle{width:100%;text-align:left;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;padding-right:30px;position:relative}.multi-toggle:after{content:'⌄';position:absolute;right:11px;font-size:16px;line-height:1}.multi-toggle[aria-expanded="true"]:after{content:'⌃'}.multi-menu{position:absolute;z-index:20;top:calc(100% + 6px);left:0;width:max-content;min-width:100%;max-width:min(320px,80vw);padding:8px;border:1px solid var(--line);border-radius:0;background:var(--panel);}.multi-head{display:flex;align-items:center;justify-content:space-between;gap:14px;padding:2px 4px 7px;font-size:12px;font-weight:750;color:var(--muted)}.multi-clear{min-height:28px;padding:0 7px;border:0;background:transparent;color:var(--muted);font-size:12px}.multi-options{display:grid;gap:2px;max-height:310px;overflow:auto}.multi-option{display:flex;align-items:center;gap:9px;min-height:36px;padding:5px 7px;border-radius:0;cursor:pointer}.multi-option:hover{background:var(--soft)}.multi-group{font-weight:600}.multi-child{padding-left:30px}.filters-extra{display:flex;flex-wrap:wrap;gap:9px;align-items:center;margin:-4px 0 14px}.filters-extra label{display:inline-flex;align-items:center;gap:7px;min-height:42px;font-size:13px}.filters-extra #landMinHa{width:84px}.filters-extra input[type=checkbox]{width:17px;height:17px;min-height:0;margin:0;padding:0;accent-color:var(--accent)}.noise-sep td{background:var(--soft);color:var(--muted,#666);font-weight:600;cursor:default}.multi-option input{flex:0 0 auto;width:17px;height:17px;min-height:0;margin:0;padding:0;accent-color:var(--accent)}
.krt-proto-modal{position:fixed;inset:0;z-index:120;background:rgba(18,24,30,.48);padding:22px;display:grid;place-items:center}
.krt-proto-shell{position:relative;width:min(1540px,calc(100vw - 44px));height:calc(100vh - 44px);background:#fff;border:1px solid var(--line)}
.krt-proto-shell iframe{width:100%;height:100%;border:0;background:#f4f5f6}
.krt-proto-close{position:absolute;z-index:3;right:12px;top:12px;width:38px;height:38px;min-height:38px;padding:0;border-radius:50%;background:#fff;border:1px solid #c9ced3;font-size:24px;line-height:1}
body.krt-modal-open{overflow:hidden}
@media(max-width:700px){.krt-proto-modal{padding:0}.krt-proto-shell{width:100vw;height:100vh;border:0}.krt-proto-close{right:8px;top:8px}}
__DEVELOPAID_CONTOUR_STYLE__
</style>
</head>
<body>
__DEVELOPAID_MANAGEMENT_HEADER__
__DEVELOPAID_MANAGEMENT_NAVIGATION__
<div class="shell">
  <div class="tabs"><button id="tabAuctions" class="tab active">Текущие торги</button><button id="tabKrt" class="tab">Проекты КРТ Москвы</button></div>
  <div class="content">
  <div class="badge" style="margin-bottom:12px">primary-source only</div>
  <div id="krtPanel" class="hidden">
    <div class="filters wide">
      <input id="krtSearch" placeholder="Название КРТ или район">
      <div class="multi" id="krtOkrug">
        <button type="button" class="multi-toggle" id="krtOkrugToggle" aria-haspopup="true" aria-expanded="false" aria-controls="krtOkrugMenu">Все округа</button>
        <div class="multi-menu hidden" id="krtOkrugMenu">
          <div class="multi-head"><span>Выберите округа</span><button type="button" class="multi-clear" id="krtOkrugClear">Сбросить</button></div>
          <div class="multi-options" id="krtOkrugOptions"></div>
        </div>
      </div>
      <div class="multi" id="krtStageBox" title="Одна ось вместо трёх. «Статус», «Шаг» и «Торги» спорили между собой: площадка бывает «Планируемой» по слову города и «Занятой» по публикации разом, и выбор одного прятал её из другого. Здесь стадия отвечает на одно — где площадка в воронке города. Занятость и реновация стоят своими осями: они про другое.">
        <button type="button" class="multi-toggle" id="krtStageToggle" aria-haspopup="true" aria-expanded="false" aria-controls="krtStageMenu">Любая стадия</button>
        <div class="multi-menu hidden" id="krtStageMenu">
          <div class="multi-head"><span>Стадия по городу</span><button type="button" class="multi-clear" id="krtStageClear">Сбросить</button></div>
          <div class="multi-options" id="krtStageOptions"></div>
        </div>
      </div>
      <div class="multi" id="krtEntryBox" title="Можно ли ещё войти. «Занята» — площадка в реализации, назван застройщик или оператор, заключён договор о КРТ либо уже продаётся ЖК. «Не знаем» — источники о ней молчат или не спрошены вовсе: у площадки без карточки каталога карточки города не существует. Молчание источника — не «свободна».">
        <button type="button" class="multi-toggle" id="krtEntryToggle" aria-haspopup="true" aria-expanded="false" aria-controls="krtEntryMenu">Вход: любой</button>
        <div class="multi-menu hidden" id="krtEntryMenu">
          <div class="multi-head"><span>Можно ли войти</span><button type="button" class="multi-clear" id="krtEntryClear">Сбросить</button></div>
          <div class="multi-options" id="krtEntryOptions"></div>
        </div>
      </div>
      <div class="multi" id="krtRenoBox" title="Метры Программы реновации — часть цены входа, уплаченная метрами: они строятся, но не продаются. Признак ставится только вместе с цитатой источника, а «не знаем» — отдельный ответ и в «не найдена» не складывается.">
        <button type="button" class="multi-toggle" id="krtRenoToggle" aria-haspopup="true" aria-expanded="false" aria-controls="krtRenoMenu">Реновация: любая</button>
        <div class="multi-menu hidden" id="krtRenoMenu">
          <div class="multi-head"><span>Городские нужды</span><button type="button" class="multi-clear" id="krtRenoClear">Сбросить</button></div>
          <div class="multi-options" id="krtRenoOptions"></div>
        </div>
      </div>
      <div class="multi" id="krtPurposeBox" title="Назначение по ТЭП источника: у площадки без карточки они из её проекта решения, у остальных из каталога. Выбрать можно несколько — площадка со смешанным объёмом попадёт в каждое. Выбранное ОДНО «Общественно-деловое» задаёт и меру балла.">
        <button type="button" class="multi-toggle" id="krtPurposeToggle" aria-haspopup="true" aria-expanded="false" aria-controls="krtPurposeMenu">Любое назначение</button>
        <div class="multi-menu hidden" id="krtPurposeMenu">
          <div class="multi-head"><span>Назначение</span><button type="button" class="multi-clear" id="krtPurposeClear">Сбросить</button></div>
          <div class="multi-options" id="krtPurposeOptions"></div>
        </div>
      </div>
      <input id="krtMinHousing" type="number" min="0" step="10000" placeholder="Жильё от, м²"
             title="Мелкие площадки отсекаются по объёму жилья. Площадка, у которой объём жилья не указан, при непустом пороге прячется — она не «маленькая», она неизвестная, и сколько таких скрыто, написано под таблицей.">
      <input id="krtMinPrice" type="number" min="0" step="10000" placeholder="Цена окружения от, ₽/м²"
             title="Текущая оценка цены за м² окружения из того же рыночного отчёта / Пульса продаж. Введите порог, например 600000, чтобы оставить площадки с оценкой строго выше него. Нет данных — отдельный ответ, такие строки скрываются только при включённом пороге.">
      <div class="filter-actions krt-actions">
        <div class="krt-actions-left">
          <button id="krtRefresh" class="primary">Обновить каталог</button>
          <button id="krtRankBtn">Оценить отобранные моделью</button>
          <button id="krtPressBtn" title="Читает публикации и каналы по всем планируемым площадкам и площадкам с проектом решения.">Прочитать публикации</button>
          <button id="krtExport">Выгрузить Excel</button>
        </div>
        <div class="krt-actions-right">
          <label class="krt-rating-target" for="krtRatingTarget">
            <span>Ориентир рейтинга</span>
            <span class="krt-rating-input"><input id="krtRatingTarget" type="number" min="1" max="10000000" step="10000" value="600000"><span>₽/м²</span></span>
          </label>
          <div class="krt-action-note" id="krtRatingTargetNote">Уровень каталога задаёт владелец сервиса. Своё число считается только для вас: каталог по нему не переписывается.</div>
          <button id="krtRatingBtn" title="Пересчитывает рейтинг площадкам вне статуса «В реализации». Уровень каталога это поле не меняет: другое число считается личным сценарием.">Пересчитать рейтинги</button>
        </div>
      </div>
    </div>
    <div class="stats"><div class="stat"><b id="krtCount">—</b><span id="krtCountNote">проектов</span></div><div class="stat"><b id="krtArea">—</b><span>га территории</span></div><div class="stat"><b id="krtHousing">—</b><span>м² жилья</span></div><div class="stat"><b id="krtGfa">—</b><span>м² всего</span></div></div>
    <details class="fold" id="krtMapFold"><summary id="krtMapSummary">Карта КРТ Москвы — официальные границы площадок</summary>
      <div class="foldbody"><div id="krtMapBody"><div class="notice">Открой, и карта построится.</div></div></div>
    </details>
    <div id="krtFilterNote" class="source" style="margin:6px 2px"></div>
    <div id="krtSnapshot" class="source" style="margin:6px 2px"></div>
    <div id="krtRankStatus" class="notice" style="display:none"></div>
    <div id="krtDecisions" class="notice" style="display:none"></div>
    <div id="krtTenderNote" class="source" style="display:none;margin-top:8px"></div>
    <div class="layout"><div class="tablecol"><div class="scrolltop" id="krtScrollTop"><div></div></div><div class="tablewrap" id="krtTableWrap"><table class="wide"><thead><tr>
<th data-sort="name">Проект КРТ</th>
<th data-sort="decided" title="Дата раннего сигнала либо публикации проекта решения о КРТ.">Сигнал / решение</th>
<th data-sort="investment_rating" title="Инвестиционный рейтинг КРТ по действующей методике. Старый rank.score не используется.">Рейтинг</th>
<th data-sort="ceiling" title="Предельная цена входа при LLCR 1,20x">Потолок входа</th>
<th data-sort="llcr">LLCR</th>
<th data-sort="margin">Маржа</th>
<th data-sort="market_price">Цена окружения</th>
<th data-sort="area">га</th>
<th data-sort="total">Всего</th>
<th data-sort="housing">Жильё</th></tr></thead><tbody id="krtRows"></tbody></table><div id="krtEmpty" class="empty">Открываю официальный каталог krt.mos.ru…</div></div></div><aside class="side" id="krtSide"><div class="empty">Выберите проект КРТ.<br>ТЭП берутся из каталога krt.mos.ru и проектов решений на mos.ru, рынок считает существующий движок DevelopAid.</div></aside></div>
  </div>
  <div id="lotModal" class="krt-proto-modal hidden" role="dialog" aria-modal="true" aria-label="Карточка лота"><div class="krt-proto-shell lot-shell" id="lotModalShell"><button type="button" class="krt-proto-close" id="lotModalClose" aria-label="Закрыть">×</button><div class="lot-modal-body"><div id="lotModalNote"></div><div id="lotModalSlot"></div></div></div></div>
  <div id="krtPrototypeModal" class="krt-proto-modal hidden" role="dialog" aria-modal="true" aria-label="Инвестиционный разбор КРТ">
   <div class="krt-proto-shell">
    <button type="button" class="krt-proto-close" id="krtPrototypeClose" aria-label="Закрыть">×</button>
    <iframe id="krtPrototypeFrame" title="Инвестиционный разбор КРТ"></iframe>
   </div>
  </div>
  <div class="filters" id="auctionFilters">
    <select id="source"><option value="all">Все официальные источники</option><option value="investmoscow">Торги Москвы → ЭТП</option><option value="lot_online">РАД / Lot-online</option><option value="roseltorg">Росэлторг</option><option value="torgi_gov">ГИС Торги</option><option value="etp_gpb">ЭТП ГПБ</option><option value="etp_rf">ЭТП РФ</option><option value="sberbank_ast">Сбербанк-АСТ</option><option value="nistp">НИС</option><option value="efrsb">ЕФРСБ</option></select>
    <select id="origin" title="Городские торги и банкротные — разные рынки: у города цена не снижается, у банкротного лота она ползёт от начальной к минимальной по графику"><option value="all">Все торги</option><option value="city">Городские</option><option value="bankruptcy">Банкротные</option><option value="seized">Арест и ИП</option><option value="other">Прочие</option></select>
    <div class="multi" id="auctionKindBox">
      <button type="button" class="multi-toggle" id="auctionKindToggle" aria-haspopup="true" aria-expanded="false" aria-controls="auctionKindMenu">Все типы</button>
      <div class="multi-menu hidden" id="auctionKindMenu">
        <div class="multi-head"><span>Выберите типы</span><button type="button" class="multi-clear" id="auctionKindClear">Сбросить</button></div>
        <div class="multi-options" id="auctionKindOptions"></div>
      </div>
    </div>
    <select id="noise"><option value="0">Интересные · данные заполнены</option><option value="1">Интересные + неполные и шум</option></select>
    <input id="search" placeholder="Адрес / кадастр / лот">
    <button id="refresh" class="primary">Обновить</button><button id="auctionExport">Выгрузить Excel</button>
  </div>
  <div class="filters-extra" id="auctionExtraFilters">
    <label class="areamin">Участок от <input id="landMinHa" type="text" inputmode="decimal" placeholder="любой" aria-label="Площадь участка не меньше, га"> га</label>
    <button type="button" id="landHalfHa" title="Оставить участки от 0,5 гектара">От 0,5 га</button>
    <label class="check"><input type="checkbox" id="showFinished"> Показать завершённые торги</label>
    <label class="asof">за 3 месяца до <input type="date" id="finishedAsOf" aria-label="Дата, до которой искать завершённые торги"></label>
  </div>
  <div id="auctionFilterNote" class="notice" style="display:none"><span id="auctionFilterSummary"></span> <button type="button" id="auctionFilterReset">Сбросить фильтры</button></div>
  <div id="areaNote" class="notice" style="display:none"></div>
  <div id="finishedNote" class="notice" style="display:none"></div>
  <div class="stats" id="auctionStats">
    <div class="stat"><b id="sCount">—</b><span>лотов в выборке</span></div>
    <div class="stat"><b id="sKrt">—</b><span>КРТ</span></div>
    <div class="stat"><b id="sLand">—</b><span>земельных участков (продажа и аренда)</span></div>
    <div class="stat"><b id="sDeadline">—</b><span>ближайший дедлайн</span></div>
  </div>
  <div id="coverage" class="notice coverage"></div>
  <div id="krtReconciliation" class="notice" style="display:none"></div>
  <div id="foldNote" class="notice" style="display:none"></div>
  <div class="viewswitch" id="auctionViewSwitch" role="tablist"><button type="button" id="viewSheet" class="active" role="tab">Таблица как в Excel</button><button type="button" id="viewPick" role="tab">Подборка: балл и карточка лота</button></div>
  <div class="sheetview" id="auctionSheet">
    <div class="notice" id="sheetNote">Колонки и значения — те же, что в выгрузке Excel. Нажмите на строку — откроется карточка лота с комментарием Платона, картой и разбором.</div>
    <div class="tablewrap sheetwrap" id="sheetWrap"><table class="sheet" id="sheetTable"><thead id="sheetHead"></thead><tbody id="sheetRows"></tbody></table><div id="sheetEmpty" class="empty">Нажмите «Обновить», чтобы получить текущую выборку с официальных площадок.</div></div>
  </div>
  <div class="layout hidden" id="auctionLayout">
    <div class="tablewrap"><table><thead><tr><th>Лот</th><th title="Балл лота: соответствие девелоперскому профилю за вычетом названных снижений. Считается арифметикой DevelopAid, Платон в нём не участвует">Балл лота</th><th>Тип</th><th>Площадь</th><th>Текущая цена</th><th>Заявка до</th><th>Документы</th></tr></thead><tbody id="rows"></tbody></table><div id="tableEmpty" class="empty">Нажмите «Обновить», чтобы получить текущую выборку с официальных площадок.</div></div>
    <template id="offerSourceTemplate"><div>Источник цены</div><div><a href="https://bankrot.vertrades.ru/showTrades?id=700876722" target="_blank" rel="noopener noreferrer">Вердиктъ · график торгов</a></div></template>
    <aside class="side" id="side"><div class="empty">Выберите лот.<br>Карточка справа показывает только данные ЭТП; аналитика DevelopAid появляется после разбора.</div></aside>
  </div>

  <!-- Разговор с Платоном там же, где смотрят на список: уводить человека на
       другую страницу, чтобы спросить про то, что у него перед глазами, —
       значит заставить его переписать вопрос по памяти. Числа он не считает:
       в вопрос кладётся то, что уже посчитано.
       Оболочка — тот же ящик справа, что на расчёте (владелец, 04.09.2026:
       «может Платон будет так же расположен во всех блоках кабинета, как на
       основном расчете? всплывающим справа для диалога?»). Разметка не
       копируется: её строит `plato_question.drawer_markup`, стили берутся из
       `PAGE`. -->
__DEVELOPAID_PLATO_LAUNCHER__
__DEVELOPAID_PLATO_DRAWER__

  </div>
  <footer class="plato-footer">
    <img src="/assets/platon-quote.webp" alt="Платон Сергеевич Федоскин: «Хорошие дома начинаются с правильных вопросов»" loading="lazy">
  </footer>
  __DEVELOPAID_LEGAL_FOOTER__
</div>
__DEVELOPAID_LAND_MAP_DIALOG__
<script>
__DEVELOPAID_LAND_MAP_KIT__
const state={lots:[],filtered:[],families:[],openFamilies:new Set(),coverage:[],quality:{},selected:null,ingested:null,auctionKinds:new Set(),krt:[],krtFiltered:[],krtOkrugs:new Set(),krtModels:{},krtScreening:{},krtReports:{},krtRequirements:{},krtNew:0,krtNewDays:30,krtPolls:0,krtTimer:null,krtRank:{},krtRules:0,krtRankProgress:null,krtSchedule:null,krtRankTimer:null,krtPress:{},krtCards:{},krtTenderLinks:{},krtOrderBySite:{},krtTenders:{},krtOrders:[],krtOrphanLots:[],krtSort:{key:'name',dir:1},krtHidden:{small:0,unknown:0},krtPick:{stage:new Set(),entry:new Set(),renovation:new Set(),purpose:new Set()},egrnStore:null};
const KRT_OKRUGS=['ЦАО','САО','СВАО','ВАО','ЮВАО','ЮАО','ЮЗАО','ЗАО','СЗАО','НАО','ТАО','ЗелАО'];
// «ТиНАО» — общая метка Новой Москвы: город пишет её в части решений и
// списков КРТ, не уточняя округ (лот 28 «Родники»). В Новой Москве два
// округа — Новомосковский и Троицкий, — и угадывать, какой из них, нельзя.
// Поэтому такая площадка проходит фильтр при выборе любого из двух: строгое
// сравнение прятало её и при НАО, и при ТАО.
const KRT_OKRUG_JOINT={'ТиНАО':['НАО','ТАО']};
function krtOkrugPass(okrug,selected){
 if(!selected||!selected.size)return true;
 if(selected.has(okrug))return true;
 return (KRT_OKRUG_JOINT[okrug]||[]).some(x=>selected.has(x));
}
// Типы лота — дерево, а не плоский список: «Земля» и «Объекты» — группы, под
// ними их виды. Плоский список ставил группу и её же вид на один уровень
// («Земля», потом снова «Продажа земли»), и владелец читал это как повтор
// (27.09.2026). Состав групп — тот же, что `LAND_KINDS`/`BUILDING_KINDS`
// сервера (поле `subject`); в выборе хранятся только конечные виды.
const AUCTION_KIND_TREE=[
 ['land','Земля',[['land_sale','Продажа земли'],['land_lease','Аренда земли'],['krt','КРТ']]],
 ['building','Объекты',[['property_complex','ЗИК'],['unfinished','Незавершёнка']]],
 ['equity_stake','Доля в юрлице',[]],
 ['other','Прочее',[]]
];
const AUCTION_KIND_OPTIONS=AUCTION_KIND_TREE.flatMap(([value,name,kids])=>kids.length?kids:[[value,name]]);
const $=id=>document.getElementById(id);
const KRT_EARLY_ONLY=new URLSearchParams(location.search).get('early')==='1';
// Ноль и «цены нет» — разные вещи. Number(null) равен нулю, и лот без
// опубликованной цены показывался бесплатным: у ГИС Торгов ценового поля
// может не быть вовсе (9 карточек из 10 на живой выдаче 24.08.2026).
const fmtMoney=n=>(n===null||n===undefined||n==='')?'—'
 :Number.isFinite(Number(n))?new Intl.NumberFormat('ru-RU',{maximumFractionDigits:1}).format(Number(n)/1e6)+' млн ₽':'—';
const fmtArea=n=>n!==null&&n!==undefined&&n!==''&&Number.isFinite(Number(n))?new Intl.NumberFormat('ru-RU',{maximumFractionDigits:0}).format(Number(n))+' м²':'—';
const fmtMln=n=>n!==null&&n!==undefined&&Number.isFinite(Number(n))?new Intl.NumberFormat('ru-RU',{maximumFractionDigits:1}).format(Number(n))+' млн ₽':'—';
__DEVELOPAID_PLATO_PACK__
const esc=s=>String(s??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const kindLabel=k=>({krt:'КРТ',land_sale:'Продажа земли',land_lease:'Аренда земли',property_complex:'ЗИК',equity_stake:'Доля в юрлице',unfinished:'Незавершёнка',other:'Другое'})[k]||k||'—';
// Русскую запись дня браузер разбирает американским порядком: у V8
// `new Date('09.10.26 15:00')` это 10 сентября, а у Safari — Invalid Date, и
// строка печаталась как есть. Верным при этом оказывался запасной путь, и
// одна и та же карточка на компьютере и на телефоне показывала разные даты
// (владелец, 08.09.2026). Момент считает сервер и кладёт его в `*_iso`; сюда
// приходит уже он, а строка площадки печатается как написана.
// Час срока печатается по Москве и назван по Москве. Зона — часть величины:
// площадка объявляет «09.10.26 15:00» московским временем, а без пришпиленной
// зоны один и тот же лот показывает 15:00 в Москве и 12:00 в Лондоне, и ни
// один из двух не совпадает с тем, что написано на самой площадке. Это про
// СРОК ПЛОЩАДКИ; наши собственные отметки времени (возраст снимка, «спрошено»)
// остаются в зоне зрителя — там его часы и есть верная рамка.
// Зона названа ОДИН раз и живёт внутри функции: объявленная рядом константа
// стенду на node не видна (он берёт куски по скобкам), и копия литерала в
// соседнем месте разошлась бы с этой молча.
function moscowFormat(opts){
 return new Intl.DateTimeFormat('ru-RU',Object.assign({timeZone:'Europe/Moscow'},opts));
}
function shortDate(iso,raw){
 if(iso){const d=new Date(iso);if(!Number.isNaN(d.getTime()))
  return moscowFormat({day:'2-digit',month:'2-digit',year:'2-digit',hour:'2-digit',minute:'2-digit'}).format(d)+' МСК'}
 return raw?String(raw).slice(0,16):'—';
}
// Срок лота — один ответ на «когда заявка»: сперва момент сервера, потом
// строка площадки. Своего разбора даты у страницы нет вовсе.
function lotDeadline(l){return shortDate(l&&l.application_deadline_iso,l&&l.application_deadline)}
// Предмет лота — «земля или уже построенное» — считает сервер полем subject.
// Своей копии правила на странице нет: разойдись они, один и тот же лот попадал
// бы в разные группы на экране и в выгрузке.
const ORIGIN_LABEL={city:'Городские',bankruptcy:'Банкротные',seized:'Арест и ИП',other:'Прочие'};
function lotMatchesKind(lot,wanted){
 if(wanted==='all')return true;
 if(wanted==='other')return !AUCTION_KIND_OPTIONS.some(([value])=>value!=='other'&&value===lot.lot_kind);
 return lot.lot_kind===wanted;
}
// Подпись кнопки: целиком выбранная группа называется группой, а не списком видов.
function auctionKindPicked(){
 return AUCTION_KIND_TREE.flatMap(([value,name,kids])=>{
  if(!kids.length)return state.auctionKinds.has(value)?[name]:[];
  const on=kids.filter(([kid])=>state.auctionKinds.has(kid));
  return on.length===kids.length?[name]:on.map(([,kidName])=>kidName);
 });
}
function updateAuctionKindLabel(){
 const button=$('auctionKindToggle'),labels=auctionKindPicked();
 button.textContent=!labels.length?'Все типы':labels.length<=3?labels.join(', '):`${labels.slice(0,2).join(', ')} +${labels.length-2}`;
 button.title=labels.length?labels.join(', '):'Все типы';
 $('auctionKindClear').disabled=!labels.length;
}
function syncAuctionKindBoxes(){
 $('auctionKindOptions').querySelectorAll('input').forEach(input=>{
  const kids=(input.dataset.kids||'').split(',').filter(Boolean);
  if(!kids.length){input.checked=state.auctionKinds.has(input.value);return}
  const on=kids.filter(kid=>state.auctionKinds.has(kid)).length;
  input.checked=on===kids.length;input.indeterminate=on>0&&on<kids.length;
 });
}
function populateAuctionKinds(){
 const options=$('auctionKindOptions');options.innerHTML='';
 const row=(value,name,kids,child)=>{
  const label=document.createElement('label'),input=document.createElement('input'),text=document.createElement('span');
  label.className='multi-option'+(child?' multi-child':kids.length?' multi-group':'');
  input.type='checkbox';input.value=value;if(kids.length)input.dataset.kids=kids.map(([kid])=>kid).join(',');
  text.textContent=name;
  input.onchange=()=>{
   (kids.length?kids.map(([kid])=>kid):[value]).forEach(kid=>input.checked?state.auctionKinds.add(kid):state.auctionKinds.delete(kid));
   syncAuctionKindBoxes();updateAuctionKindLabel();filter();
  };
  label.append(input,text);options.appendChild(label);
 };
 AUCTION_KIND_TREE.forEach(([value,name,kids])=>{
  row(value,name,kids,false);
  kids.forEach(([kid,kidName])=>row(kid,kidName,[],true));
 });
 syncAuctionKindBoxes();updateAuctionKindLabel();
}
function closeAuctionMenus(){
 document.querySelectorAll('#auctionFilters .multi-menu').forEach(menu=>menu.classList.add('hidden'));
 document.querySelectorAll('#auctionFilters .multi-toggle').forEach(button=>button.setAttribute('aria-expanded','false'));
}
function bindAuctionKindFilter(){
 const button=$('auctionKindToggle'),menu=$('auctionKindMenu'),clear=$('auctionKindClear');
 button.onclick=event=>{event.stopPropagation();const open=menu.classList.contains('hidden');closeAuctionMenus();menu.classList.toggle('hidden',!open);button.setAttribute('aria-expanded',String(open))};
 menu.onclick=event=>event.stopPropagation();
 clear.onclick=()=>{state.auctionKinds.clear();syncAuctionKindBoxes();updateAuctionKindLabel();filter()};
 document.addEventListener('click',closeAuctionMenus);
 document.addEventListener('keydown',event=>{if(event.key==='Escape'){closeAuctionMenus();button.focus()}});
}
// Фильтр «участок от N га» смотрит только на площадь УЧАСТКА. Лот, у которого
// площадка её не сообщила, не выбрасывается: отсутствие числа — не ноль. Он
// уходит в конец списка с пометкой «площадь участка не указана».
function landMinSqm(){
 const raw=String($('landMinHa').value||'').replace(/\s/g,'').replace(',','.');
 if(!raw)return null;
 const ha=Number(raw);
 return Number.isFinite(ha)&&ha>0?ha*10000:NaN;
}
function landAreaKnown(l){const v=l&&l.land_area_sqm;return v!==null&&v!==undefined&&v!==''&&Number.isFinite(Number(v))&&Number(v)>0}
// Лот, чья площадь известна не по всем участкам, фильтр по площади не
// выкидывает: сумма части участков меньше площади лота.
function landAreaUnsure(l,min){return !landAreaKnown(l)||(!!l.land_area_partial&&Number(l.land_area_sqm)<min)}
const fmtHa=sqm=>new Intl.NumberFormat('ru-RU',{maximumFractionDigits:2}).format(sqm/10000)+' га';
function renderAreaNote(){
 const box=$('areaNote'),a=state.areaFilter||{};
 if(a.min===null||a.min===undefined){box.style.display='none';box.textContent='';box.className='notice';return}
 box.style.display='block';
 if(Number.isNaN(a.min)){box.className='notice warn';box.textContent='Площадь участка не распознана. Введите число гектаров, например 0,5.';return}
 box.className='notice'+(a.unknown?' warn':'');
 box.textContent=`Участки от ${fmtHa(a.min)}: подходит ${a.matched} лот(ов).`
  +(a.hidden?` Ещё ${a.hidden} лот(ов) от ${fmtHa(a.min)} скрыты другими фильтрами (${a.hiddenKinds.join(', ')}): чтобы их увидеть, добавьте этот тип или сбросьте поиск.`:'')
  +(a.unknown?` Ещё у ${a.unknown} лот(ов) площадь участка неизвестна или известна не по всем участкам лота. Мы не можем ни отсеять их, ни оставить по площади, поэтому они показаны в конце списка с пометкой. Площадь, которой нет у площадки, мы постепенно берём из НСПД по кадастровым номерам, а у зданий ищем участок под ними.`:'')
  +(a.noParcel?` Лоты, в которых участок не продаётся и не сдаётся в аренду (${a.noParcel}), при фильтре по площади участка не показываются: это доли в обществах, помещения, аренда помещений и прочее.`:'');
 if(a.hidden&&!a.matched)box.className='notice warn';
}
// Single row identity for mixed live/finished catalogue, selection and modal.
// A source URL can name multiple lots; different rights must not collide.
function auctionRowKey(l){
 const source=l?.source||{};
 return source.platform&&source.external_lot_id?JSON.stringify([source.platform,source.external_lot_id,l.lot_kind||'']):String(source.lot_url||l?.url||'');
}
function allAuctionLots(){
 const f=state.finished||{};
 if(!f.on||!(f.lots||[]).length)return state.lots;
 const seen=new Set(state.lots.map(auctionRowKey));
 return state.lots.concat(f.lots.filter(l=>!seen.has(auctionRowKey(l))));
}
// Отбор «участок от N га»: что показать, что пометить и что скрыто другими
// фильтрами. Одна функция без страницы — её и зовёт `filter`, и проверка.
function areaSelection(all,list,min){
 if(min===null||Number.isNaN(min))return {list,unknown:new Set(),summary:{min}};
 const big=l=>landInDeal(l)&&landAreaKnown(l)&&Number(l.land_area_sqm)>=min;
 const known=list.filter(big),unknown=list.filter(l=>!big(l)&&landAreaUnsure(l,min)&&landInDeal(l));
 // Лоты от N га, которые спрятал другой фильтр (тип, вид торгов, поиск), —
 // называются: «подходит 0», когда восемь площадок КРТ скрыты выбором типа,
 // читалось как «таких участков нет» (владелец, 19.10.2026).
 const shown=new Set(list);
 const hidden=all.filter(l=>big(l)&&!shown.has(l));
 return {list:known.concat(unknown),unknown:new Set(unknown),summary:{min,matched:known.length,
  unknown:unknown.length,noParcel:list.filter(l=>!landInDeal(l)).length,
  hidden:hidden.length,hiddenKinds:[...new Set(hidden.map(l=>kindLabel(l.lot_kind)))]}};
}
// Участок — предмет лота: решает сервер полем land_in_deal (у аренды и
// продажи помещения участок под домом — справка о здании, а не то, что
// получает победитель). Нет поля — значит, не знаем, и тогда отвечает вид
// лота: у доли в обществе и прочего участка нет по существу.
const NO_PARCEL_KINDS=new Set(['equity_stake','other']);
function landInDeal(l){
 const v=l&&l.land_in_deal;
 return v===true||v===false?v:!NO_PARCEL_KINDS.has(l&&l.lot_kind);
}
function filter(){const q=$('search').value.trim().toLowerCase(),kinds=[...state.auctionKinds],o=$('origin').value;
 const all=allAuctionLots();
 let list=all.filter(l=>(!kinds.length||kinds.some(k=>lotMatchesKind(l,k)))
  &&(o==='all'||(l.origin||'other')===o)
  &&(!q||JSON.stringify([l.title,l.address,l.cadastral_numbers,l.source?.external_lot_id]).toLowerCase().includes(q)));
 const min=landMinSqm();
 state.beforeArea=new Set(list);
 const pick=areaSelection(all,list,min);
 state.areaUnknown=pick.unknown;state.areaFilter=pick.summary;list=pick.list;
 state.filtered=list;
 renderAuctionFilterNote(all.length, state.beforeArea.size, list.length);
 state.families=lotFamilies(state.filtered,state.areaUnknown);
 renderAreaNote();renderFinishedNote();renderRows();stats();loadSheet()}
function renderAuctionFilterNote(received,beforeArea,visible){
 const box=$('auctionFilterNote'),summary=$('auctionFilterSummary'),btn=$('auctionFilterReset');
 if(!box||!summary||!btn)return;
 const active=state.auctionKinds.size>0||$('origin').value!=='all'||!!$('search').value.trim()||!!$('landMinHa').value.trim();
 box.style.display=active?'block':'none';
 box.className='notice'+(active&&received>0&&!visible?' warn':'');
 summary.textContent='Сервер передал '+received+' лот(ов). После типа, вида торгов и поиска: '+beforeArea+
  '. После площади: '+visible+'.'+(received>0&&!visible?' Ноль в таблице вызван фильтрами, а не отсутствием лотов.':'');
}
function resetAuctionFilters(){
 state.auctionKinds.clear();$('origin').value='all';$('search').value='';$('landMinHa').value='';
 syncAuctionKindBoxes();updateAuctionKindLabel();filter();
}
// Завершённые торги: что с ними стало и по какой цене, если площадка это сказала.
function finishedLine(l){
 if(!l||!l.finished)return '';
 const price=l.result_price_rub;
 const tail=price!==null&&price!==undefined&&Number.isFinite(Number(price))
  ?` Итоговая цена — ${fmtMoney(price)}. Победителя площадка в выдаче не называет, он указан в протоколе на карточке лота.`
  :' Итоговую цену и победителя площадка в выдаче не сообщает, они указаны в протоколе на карточке лота.';
 return `<div class="source finished">Торги завершены: ${esc(l.status||'статус площадка не назвала')}.${esc(tail)}</div>`;
}
function areaUnknownLine(l){
 if(!(state.areaUnknown&&state.areaUnknown.has(l)))return '';
 const why=landAreaKnown(l)?'Площадь участка известна не по всем участкам лота'
  :Number(l.land_area_pending)>0?'Площадь участка не указана, уточняем её в НСПД по кадастровому номеру'
  :'Площадь участка не указана';
 return `<div class="source warn">${why}</div>`;
}
const isoDay=iso=>String(iso||'').split('-').reverse().join('.');
function moscowTodayIso(){const p=Object.fromEntries(moscowFormat({year:'numeric',month:'2-digit',day:'2-digit'}).formatToParts(new Date()).map(x=>[x.type,x.value]));return `${p.year}-${p.month}-${p.day}`}
state.finished={on:false,lots:[],coverage:[],quality:{},window:null,error:'',loading:false,cached:null,seq:0};
function renderFinishedNote(){
 const box=$('finishedNote'),f=state.finished;
 if(!f.on){box.style.display='none';box.textContent='';box.className='notice';return}
 box.style.display='block';box.className='notice';box.textContent='';
 const line=(text,cls)=>{const d=document.createElement('div');if(cls)d.className=cls;d.textContent=text;box.appendChild(d)};
 if(f.loading){line(`Ищу завершённые торги за три месяца до ${isoDay($('finishedAsOf').value||moscowTodayIso())}. Это может занять до минуты, текущие торги уже показаны.`);return}
 if(f.error){box.className='notice warn';line(`Завершённые торги не получены: ${f.error}. Текущие торги показаны как обычно.`);return}
 const w=f.window||{};
 // Счёт — по тому, что реально на экране после всех фильтров: «показаны»
 // при скрытых фильтром площади лотах было неправдой (владелец, 20.10.2026).
 const total=f.lots.length,shownSet=new Set(state.filtered||[]),pre=state.beforeArea||new Set();
 const inAll=new Set(allAuctionLots()),a=state.areaFilter||{},hasMin=a.min!==null&&a.min!==undefined&&!Number.isNaN(a.min);
 const shown=f.lots.filter(l=>shownSet.has(l)).length;
 if(shown===total){line(`Завершённые торги с ${isoDay(w.since)} по ${isoDay(w.until)}: найдено ${total}. Они показаны вместе с текущими и помечены «Торги завершены».`)}
 else{
  let small=0,noParcel=0,other=0,dups=0;
  f.lots.forEach(l=>{
   if(shownSet.has(l))return;
   if(!inAll.has(l))dups++;
   else if(!pre.has(l))other++;
   else if(hasMin&&!landInDeal(l))noParcel++;
   else small++;
  });
  const hidden=total-shown;
  line(`Завершённые торги с ${isoDay(w.since)} по ${isoDay(w.until)}: найдено ${total}, под выбранные фильтры подходит ${shown}.`
   +(shown?' Подходящие показаны вместе с текущими и помечены «Торги завершены».':''));
  const why=[small&&hasMin?`у ${small} площадь участка меньше ${fmtHa(a.min)}`:'',
   noParcel?`у ${noParcel} участок не входит в лот`:'',
   other?`${other} не подходят по выбранному типу, виду торгов или поиску`:'',
   dups?`${dups} уже показаны среди текущих торгов`:''].filter(Boolean).join('; ');
  line((hidden===total?`Не показан ни один из ${total}: `:`Не показаны ${hidden} из ${total}: `)+why+'.'
   +(small&&hasMin?' Чтобы их увидеть, уменьшите площадь в фильтре или очистите это поле.':''),'source warn');
  box.className='notice warn';
 }
 line('Дата торгов берётся из карточки лота, а если её там нет — дата окончания приёма заявок.','source');
 // Сколько площадка отдала и сколько осталось после отбора «интересные».
 // Без этого «найдено 0» читалось как «торгов не было», хотя площадка отдала
 // 48 завершённых лотов и все они не прошли допуск.
 const q=f.quality||{},seen=Number(q.seen)||0;
 if(seen>f.lots.length){
  const why=[q.incomplete?`не хватает данных у ${q.incomplete}`:'',q.outside_profile?`ниже профиля сделок ${q.outside_profile}`:'',q.noise?`не относятся к девелопменту ${q.noise}`:''].filter(Boolean).join(', ');
  line(`Площадка отдала ${seen} завершённых лот(ов) за это окно, в основную подборку прошло ${Number(q.accepted)||0}${why?': '+why:''}. Чтобы увидеть все, выберите вверху «Интересные + неполные и шум».`,'source warn');
  box.className='notice warn';
 }
 // Прочитано не всё — называем, сколько из скольких и почему, будь то
 // предел листания или оборвавшийся запрос: крупный участок мог оказаться
 // в непрочитанных извещениях.
 (f.coverage||[]).forEach(r=>(r.filters||[]).forEach(x=>{
  if(!(x.total_elements&&x.cards<x.total_elements))return;
  const limit=x.stopped&&/предел/.test(x.stopped);
  if(!limit&&!x.reason)return;
  const cause=limit?'дальше мы не листаем'
   :/timed out|timeout|тайм-аут/i.test(x.reason)?'площадка не ответила вовремя, и чтение прервалось'
   :/по времени/.test(x.reason)?'закончилось время, отведённое на поиск'
   :`чтение прервалось: ${x.reason}`;
  line(`${r.source}, ${x.filter}: просмотрены только самые новые извещения, ${x.cards} из ${x.total_elements} — ${cause}. Более старые не читались, поэтому часть завершённых торгов, в том числе крупные участки, могла не попасть в список.`,'source warn');
  box.className='notice warn';
 }));
 if(f.cached!==null&&f.cached!==undefined)line(`Это сохранённый ответ ${Math.max(1,Math.round(f.cached/60))} мин назад: площадки повторно не опрашивались.`,'source');
 let warn=false;
 (f.coverage||[]).forEach(r=>{
  if(r.finished_available===false){line(`${r.source}: по этой площадке завершённые торги недоступны. Её архив нельзя прочитать одним запросом.`,'source');return}
  const c=coverageLine(r);if(c.why)warn=true;
  line(c.name+(c.said?' — '+c.said:'')+(c.why?'. Не всё получено: '+c.why:''),c.why?'source warn':'source');
  const early=Number(r.outside_window_before)||0,late=Number(r.outside_window_after)||0;
  if(early||late)line(`Не вошли в окно: ${early} лот(ов) закончились раньше, у ${late} дата торгов позже выбранной даты — обычно это отменённые торги, у которых в карточке остался будущий срок.`,'source');
 });
 if(warn)box.className='notice warn';
}
async function loadFinished(){
 const f=state.finished,seq=++f.seq;
 if(!f.on){f.lots=[];f.coverage=[];f.error='';f.loading=false;renderFinishedNote();filter();return}
 f.loading=true;f.error='';renderFinishedNote();
 try{
  const qs=new URLSearchParams({source:$('source').value,include_noise:$('noise').value==='1'?'true':'false',as_of:$('finishedAsOf').value||''});
  const d=await askJson('/auctions/finished?'+qs);
  if(seq!==f.seq)return;
  f.lots=(d.lots||[]).map(l=>({...l,finished:true}));f.coverage=d.coverage||[];f.quality=d.quality||{};f.window=d.window||null;f.cached=d.cached?Number(d.cached_age_seconds)||0:null;
 }catch(e){if(seq!==f.seq)return;f.lots=[];f.coverage=[];f.quality={};f.error=String(e.message||e)}
 finally{if(seq===f.seq){f.loading=false;renderFinishedNote();filter()}}
}
// Батарейка снижения цены. У банкротного лота публичное предложение идёт по
// графику: цена ползёт от начальной к минимальной, и «дешевле» тут часто значит
// «дошло до последнего шага», а не «выгодно». Полная батарейка — торги только
// объявлены, пустая — дальше снижать некуда.
//
// Оболочка и пороги те же, что у батареек Монитора: вторая визуальная азбука в
// одном продукте читается как два разных смысла.
function priceCharge(lot){
 if(lot.current_price_rub==null||lot.verification_state==='stale')return null;
 const start=Number(lot.start_price_rub||0), now=Number(lot.current_price_rub??lot.start_price_rub??0),
       min=Number(lot.min_price_rub||0);
 if(!(start>0)||!(min>0)||min>=start)return null;   // снижения нет — мерить нечего
 const left=Math.max(0,Math.min(1,(now-min)/(start-min)));
 return {left, now, start, min};
}
function priceBattery(lot){
 const c=priceCharge(lot);
 if(!c)return '';
 const color=c.left<=0.05?'#a02418':c.left<0.35?'#bf8f00':'#2f66b3';
 const title=`Публичное предложение: сейчас ${fmtMoney(c.now)}, начальная ${fmtMoney(c.start)}, минимальная ${fmtMoney(c.min)}`;
 return `<span class="pbatt" title="${esc(title)}"><span class="pbatt-fill" style="width:${(c.left*100).toFixed(0)}%;background:${color}"></span>`
  +`<span class="pbatt-pct">${(c.left*100).toFixed(0)}%</span></span>`;
}
// Балл лота — тем же правилом, что у КРТ: база от того, что лот собой
// представляет, и названные снижения за то, чего у него нет. Поднимать балл
// нечем: у лота нет своей экономики, пока его не разобрали в модель.
// Доля в юрлице — потенциал средний: за ней бывает та же площадка, но
// покупается общество с его историей, и проверка тут длиннее.
const LOT_BASE_BY_KIND={krt:45,land_sale:40,land_lease:30,property_complex:25,equity_stake:30};
// Что стоит за долей — одной строкой под видом лота. Размер доли и активы:
// «доля не названа» и «активы не описаны» говорятся вслух, потому что молчание
// источника читается как его отрицательный ответ.
function equityNote(l){
 const eq=l.equity||{};
 if(!eq.is_equity)return '';
 const bits=[eq.share_label||''];
 if(eq.assets&&(eq.assets.real_estate||eq.assets.land))
  bits.push('активы: '+[eq.assets.real_estate?'недвижимость':'',eq.assets.land?'земля':'']
    .filter(Boolean).join(' и '));
 else if(eq.assets&&!eq.assets.probed)bits.push('карточка лота не прочитана');
 else if(eq.assets&&eq.assets.mentioned)bits.push('активы без недвижимости и земли');
 else bits.push('активы в карточке не описаны');
 return `<div class="source" title="${esc((eq.why||[]).join('. '))}">${esc(bits.filter(Boolean).join(' · '))}</div>`;
}
function lotDeadlineDays(l){
 // Считаем по моменту сервера. Пока считали по строке площадки, «02.10.26»
 // читалось как 10 февраля — то есть срок в ПРОШЛОМ, и балл снимался на 60%
 // за «срок подачи заявки истёк» у лота с открытым приёмом заявок.
 const at=Date.parse(l&&l.application_deadline_iso||'');
 if(!Number.isFinite(at))return null;
 return Math.round((at-Date.now())/86400000);
}
function lotScore(l){
 // Масштаб у лота бывает двумя полями. У ЭТП городского имущества метры стоят
 // в площади УЧАСТКА, а у ГИС Торгов структурирована площадь ЗДАНИЯ — метров
 // участка там часто нет вовсе. Пока балл смотрел только на участок, гараж
 // 26 м² и имущественный комплекс 190 000 м² получали одинаковую прибавку —
 // ноль: поле, которого нет в карте, молча остаётся мусором.
 const s=l.screening||{}, area=Number(l.land_area_sqm)||0;
 const build=Number(l.building_area_sqm)||0;
 const docs=(l.documents||[]).length, cads=(l.cadastral_numbers||[]).length;
 const price=l.verification_state==='stale'?null:l.current_price_rub??l.start_price_rub;
 let base=LOT_BASE_BY_KIND[l.lot_kind]??15;
 base+=area>=50000?25:area>=10000?20:area>=3000?14:area>0?8:0;
 if(!area&&build)base+=build>=20000?20:build>=5000?14:build>=1000?8:0;
 if(s.ready_for_financial_model)base+=15;
 if(docs)base+=10;
 if(price!==null&&price!==undefined)base+=5;
 base=Math.max(0,Math.min(100,Math.round(base)));

 const cuts=[], days=lotDeadlineDays(l);
 if(days!==null&&days<0)cuts.push({label:'срок подачи заявки истёк',points:60});
 else if(days!==null&&days<=7)cuts.push({label:`до конца приёма заявок ${days} дн.`,points:20});
 if(!cads)cuts.push({label:'кадастровый номер не опубликован',points:25});
 if(!docs)cuts.push({label:'документы лота не получены',points:20});
 if(price===null||price===undefined)cuts.push({label:'цена не опубликована',points:15});
 if(s.requires_krt_terms&&!docs)cuts.push({label:'нужны условия КРТ, а документов нет',points:20});
 if(s.ready_for_financial_model===false)cuts.push({label:'данных для модели не хватает',points:10});
 // Лот, который нечем разобрать, до модели не доходит вовсе. Это снижение, а
 // не изгнание из списка: он остаётся видимым и называет причину.
 if(l.analysis&&l.analysis.available===false)cuts.push({label:'этот лот нечем разобрать: '+String(l.analysis.reason||'источник не поддержан'),points:30});
 // Не площадка под девелопмент — это СНИЖЕНИЕ, а не фильтр: лот остаётся в
 // списке и называет причину, потому что молча убранный лот читается как его
 // отсутствие.
 //
 // Порог здесь больше не наш. Прежде стояло «меньше 500 м² — не площадка»,
 // придуманное на глаз; в реестре сделок владельца четверть — участки до
 // 1 109 м², то есть порог отсекал то, что он покупал. Теперь границу задаёт
 // измеренный эталон сделок, и считает соответствие сервер (`fit`).
 //
 // Граница односторонняя: снизу. «Крупнее лучше! просто тогда таких сделок не
 // было» (владелец, 26.08.2026) — за верхний край не снижаем вовсе.
 const fit=l.fit||{};
 if(fit.fit!==null&&fit.fit!==undefined&&fit.fit<1){
   const why=(fit.misses||[]).join('; ')||'лот мельче профиля сделок';
   cuts.push({label:'не дотягивает до профиля сделок: '+why, points:Math.round((1-fit.fit)*60)});
 }
 // Доля в юрлице: пороги владельца и доп. критерий активов. Считает их
 // сервер (`equity`), экран только показывает — второй счёт того же однажды
 // разошёлся бы с первым, и обе строки выглядели бы верными.
 const eq=l.equity||{};
 if(eq.is_equity){
  if(eq.price_ok===false)
   cuts.push({label:'стартовая цена ниже порога: '+(eq.why||[])[0],points:60});
  if(eq.asset_match===false&&eq.assets&&eq.assets.mentioned)
   cuts.push({label:'активы общества названы, но недвижимости и земли среди них нет',points:40});
  // Не описаны — это «не знаем», а не «их нет»: снижение маленькое и названное.
  // А непрочитанная карточка — вообще не про лот, это наш пробел: за него балл
  // лота не снижаем, снижение за неполученные документы уже стоит выше.
  if(eq.assets&&eq.assets.probed&&!eq.assets.mentioned)
   cuts.push({label:'в карточке лота активы общества не описаны — проверить по выписке',points:15});
 }
 const concerns=(s.concerns||[]).length;
 if(concerns)cuts.push({label:`замечаний скрининга: ${concerns}`,points:Math.min(15,concerns*5)});
 // Арест и исполнительное производство почти не доходят до сделки: в реестре
 // владельца из пятнадцати таких лотов с прошедшими торгами продался один.
 // Это единственное, что реестр показывает уверенно, — остальные доли считаны
 // на знаменателе, где «нет цены победителя» значит и «не продалось», и «ещё
 // идёт», а различить их в файле нечем. Поэтому одно названное снижение, а не
 // веса по всем происхождениям.
 if(l.origin==='seized')cuts.push({
   label:'арест или исполнительное производство: в реестре продался 1 лот из 15',
   points:35});

 const cut=Math.min(95,cuts.reduce((sum,c)=>sum+c.points,0));
 const score=Math.max(0,Math.min(100,Math.round(base*(1-cut/100))));
 const tone=score>=75?'ok':score>=50?'warn':'bad';
 const label=score>=75?'Высокое':score>=50?'Среднее':'Низкое';
 return {score,base,cut,cuts,tone,label,days};
}
function lotScoreNote(sc){
 if(!sc.cut)return 'Лот '+sc.base+' · ничего не снято';
 return 'Лот '+sc.base+' · снято '+sc.cut+'%: '+sc.cuts.map(c=>c.label).join(', ');
}
// Повтор в списке — это одно извещение, разложенное на много лотов. Тридцать
// гаражей одного ГСК приезжают тридцатью карточками: у каждой свой кадастровый
// номер и свой номер бокса, а человеку это одна строка «гаражи, 30 лотов».
// Пока их тридцать, полезный лот рядом не виден вовсе.
//
// Схлопывается ТОЛЬКО совпавшее по всем признакам сразу: площадка, вид,
// происхождение, день окончания приёма заявок, название без чисел И порядок
// величины площади и цены. Порядок величины в ключе не для красоты: без него
// участок за 1,1 млрд встал бы в одну семью с участками за 0,1 млн — название
// «Аукцион в отношении земельного участка с КН …» после чистки чисел у них
// одинаковое.
//
// Ничто не пропадает молча: строка называет число лотов, раскрывается по
// клику, а под таблицей стоит, сколько групп и сколько строк убрано. Балл
// семьи — балл ЛУЧШЕГО её лота: иначе хороший лот спрятался бы за плохими
// соседями, и схлопывание стало бы фильтром, которого никто не просил.
const FAMILY_MIN=3;
function lotFamilySignature(l){
 return String(l.title||l.address||'').toLowerCase()
  .replace(/\b\d{2}:\d{2}:\d{6,7}:\d+\b/g,' ')
  .replace(/[0-9]+([.,][0-9]+)?/g,' ')
  .replace(/[^a-zа-яё]+/g,' ')
  .trim();
}
function lotMagnitude(v){
 const n=Number(v);
 return (Number.isFinite(n)&&n>0)?String(Math.floor(Math.log10(n))):'—';
}
function lotFamilyKey(l){
 const day=String(l.application_deadline||'').slice(0,10);
 const area=Number(l.land_area_sqm)||Number(l.building_area_sqm)||0;
 return [l.source?.platform||'',l.lot_kind||'',l.origin||'other',l.verification_state||'',l.current_price_rub!=null?'current':'initial',day,
  lotFamilySignature(l),lotMagnitude(l.current_price_rub??l.start_price_rub),
  lotMagnitude(area)].join('|');
}
function lotFamilies(list,areaUnknown){
 const by=new Map(),order=[];
 (list||[]).forEach((l,i)=>{
  const sig=lotFamilySignature(l);
  // Название не разобралось — семьи нет: складывать лоты по одному пустому
  // ключу значит объявить их одинаковыми, ничего о них не зная.
  const key=sig?lotFamilyKey(l):'one|'+i;
  if(!by.has(key)){by.set(key,{key,lots:[]});order.push(key)}
  by.get(key).lots.push(l);
 });
 return order.map(k=>by.get(k)).map(f=>{
  const scores=f.lots.map(lotScore);
  let best=0;
  for(let i=1;i<scores.length;i++)if(scores[i].score>scores[best].score)best=i;
  const prices=f.lots.map(l=>Number(l.current_price_rub??l.start_price_rub)).filter(v=>Number.isFinite(v));
  const areas=f.lots.map(l=>Number(l.land_area_sqm)||Number(l.building_area_sqm)||0).filter(v=>v>0);
  return {key:f.key,lots:f.lots,count:f.lots.length,collapsed:f.lots.length>=FAMILY_MIN,
   areaUnknown:!!areaUnknown&&f.lots.every(l=>areaUnknown.has(l)),
   // Основная подборка — решение сервера (`main_selection`); нет поля — не
   // «шум», а «не сказано», и лот остаётся наверху.
   main:f.lots.some(l=>l.main_selection!==false),
   lead:f.lots[best],score:scores[best],
   priceMin:prices.length?Math.min.apply(null,prices):null,
   priceMax:prices.length?Math.max.apply(null,prices):null,
   areaMin:areas.length?Math.min.apply(null,areas):null,
   areaMax:areas.length?Math.max.apply(null,areas):null,
   docs:f.lots.reduce((sum,l)=>sum+((l.documents||[]).length),0)};
 }).sort((a,b)=>(a.areaUnknown-b.areaUnknown)||(b.main-a.main)||b.score.score-a.score.score||b.count-a.count);
}
function lotRange(min,max,fmt){
 if(min===null||min===undefined)return '—';
 return min===max?fmt(min):fmt(min)+' … '+fmt(max);
}
function expireOffer(l,now){
 const period=l.current_period;
 if(!period)return Infinity;
 const until=Math.min(Date.parse(period.ends_at),Date.parse(period.provenance?.fetched_at)+300000);
 if(l.verification_state!=='stale'&&now<until)return until;
 Object.assign(l,{current_price_rub:null,deposit_rub:null,current_period:null,next_period:null,
  price_schedule:[],offer_period:null,price_basis:'start_price_rub'});
 return 0;
}
function checkOfferTimes(refreshed=false){
 // The open detail belongs to the previous response. Never transfer its
 // confirmation to another observation or reopen it over unsaved edits.
 if(refreshed&&state.selected?.current_period&&!state.lots.includes(state.selected)){
  state.selected.verification_state='stale';
 }
 clearTimeout(state.offerTimer);
 let next=Infinity,changed=false;
 const now=Date.now();
 for(const l of new Set([...state.lots,state.selected].filter(Boolean))){
  const until=expireOffer(l,now);
  if(until===0){
   changed=true;
   if(l===state.selected&&$('offerBasis')){
    $('offerBasis').textContent=lotPriceBasis(l);
    $('offerMoney').textContent=fmtMoney(l.start_price_rub);
   }
  }else next=Math.min(next,until);
 }
 if(Number.isFinite(next))state.offerTimer=setTimeout(()=>{if(checkOfferTimes())filter()},next-now);
 return changed;
}
function lotPriceBasis(l){
 if(l.current_period&&l.verification_state!=='stale'){
  const money=n=>Number(n).toLocaleString('ru-RU')+' ₽';
  const formatter=moscowFormat({dateStyle:'short',timeStyle:'medium'});
  const date=t=>formatter.format(new Date(t))+' МСК';
  const current=l.current_period,next=l.next_period;
  return ['Цена пакета · период №'+l.offer_period+' до '+date(current.ends_at),
   'Задаток '+money(current.deposit_rub),'Начальная '+money(l.start_price_rub),
   next?'При продолжении торгов с '+date(next.starts_at)+' до '+date(next.ends_at)+
    ' — '+money(next.price_rub)+', задаток '+money(next.deposit_rub):'',
   'Проверено '+date(current.provenance.fetched_at),l.package_note].filter(Boolean).join(' · ');
 }
 const b=l.price_basis||(l.current_price_rub!=null?'current_price_rub':l.start_price_rub!=null?'start_price_rub':'unspecified');return (l.verification_state==='stale'?'Ранее: ':'')+(b==='current_price_rub'?'текущая по источнику':b==='start_price_rub'?'начальная (текущая не подтверждена)':l.current_price_rub!=null||l.start_price_rub!=null?'вид цены не подтверждён':'не указана')}
function lotRowHtml(l){
 const sc=lotScore(l);
 const parse=lotAnalysis(l);
 const quality=l.quality||{}, qualityNote=(quality.reasons||[]).join(' · ');
 return `<td><div class="lotname">${esc(l.title||l.address||'Лот')}</div>${l.verification_state==='stale'?'<div class="source warn">Актуальность не подтверждена</div>':''}<div class="source">Почему здесь: ${esc(l.screening?.why_here||l.selection_reasons?.slice(0,4).join(' · ')||'требуется проверка')}</div>${quality.accepted===false?`<div class="source warn">${esc(quality.label||'Не входит в основную подборку')}: ${esc(qualityNote)}</div>`:''}${parse.available?'':`<div class="source warn">Разбор недоступен: ${esc(parse.reason)}</div>`}${(quality.notes||[]).map(n=>`<div class="source">${esc(n[0].toUpperCase()+n.slice(1))}.</div>`).join('')}${finishedLine(l)}<div class="cad">${esc((l.cadastral_numbers||[]).join(', ')||l.source?.external_lot_id||'')}</div></td>`
  +`<td><span class="fit ${sc.tone}" title="${esc('Потенциал лота '+sc.base+'; снято '+sc.cut+'%')}"><span class="light"></span>${sc.score} · ${esc(sc.label)}</span><div class="source">${esc(lotScoreNote(sc))}</div></td>`
  +`<td><span class="tag ${l.lot_kind==='krt'?'ok':''}">${esc(kindLabel(l.lot_kind))}</span>${equityNote(l)}${(l.origin&&l.origin!=='city')?`<div class="source">${esc(ORIGIN_LABEL[l.origin]||l.origin)}</div>`:''}</td>`
  +`<td>${areaLine(l)}${areaUnknownLine(l)}</td>`
  +`<td class="money">${fmtMoney(l.current_price_rub??l.start_price_rub)}<div class="source">${esc(lotPriceBasis(l))}</div>${priceBattery(l)}</td>`
  +`<td>${esc(lotDeadline(l))}</td><td>${l.documents?.length||0}</td>`;
}
function familyRowHtml(f){
 const l=f.lead,sc=f.score,open=state.openFamilies.has(f.key);
 return `<td><div class="lotname">${esc(l.title||l.address||'Лот')}<span class="famcount">${f.count} лотов</span></div>`
  +`<div class="source">Повторы одного извещения: ${f.count} лот(ов) одного вида, с одним днём подачи и одним порядком цены. Показан лучший по баллу.</div>`
  +`<div class="source">${open?'Нажмите, чтобы свернуть':'Нажмите, чтобы раскрыть все '+f.count}</div>`
  +`<div class="cad">${esc((l.cadastral_numbers||[]).join(', ')||l.source?.external_lot_id||'')}${f.count>1?' и ещё '+(f.count-1):''}</div></td>`
  +`<td><span class="fit ${sc.tone}" title="${esc('Балл лучшего лота группы; остальные не выше')}"><span class="light"></span>${sc.score} · ${esc(sc.label)}</span><div class="source">${esc('Лучший из '+f.count+'. '+lotScoreNote(sc))}</div></td>`
  +`<td><span class="tag ${l.lot_kind==='krt'?'ok':''}">${esc(kindLabel(l.lot_kind))}</span>${equityNote(l)}${(l.origin&&l.origin!=='city')?`<div class="source">${esc(ORIGIN_LABEL[l.origin]||l.origin)}</div>`:''}</td>`
  +`<td>${esc(lotRange(f.areaMin,f.areaMax,fmtArea))}</td>`
  +`<td class="money">${esc(lotRange(f.priceMin,f.priceMax,fmtMoney))}<div class="source">${esc(lotPriceBasis(l))}</div></td>`
  +`<td>${esc(lotDeadline(l))}</td><td>${f.docs}</td>`;
}
function toggleFamily(key){
 if(state.openFamilies.has(key))state.openFamilies.delete(key);else state.openFamilies.add(key);
 renderRows();
}
function renderFoldNote(){
 // Схлопнутое называется вслух. Молча убранная с экрана строка читается как
 // её отсутствие — то же правило, по которому пустой ответ НСПД не выдаётся
 // за отрицательный.
 const box=$('foldNote');if(!box)return;
 const folded=(state.families||[]).filter(f=>f.collapsed);
 if(!folded.length){box.style.display='none';box.textContent='';return}
 const hidden=folded.reduce((sum,f)=>sum+f.count,0)-folded.length;
 box.style.display='block';
 box.textContent=`Повторы схлопнуты: ${folded.length} групп(ы), ${hidden} строк(и) убрано с экрана — `
  +folded.slice(0,3).map(f=>{const t=String(f.lead.title||'лот');return `«${t.length>44?t.slice(0,44)+'…':t}» ${f.count}`}).join('; ')
  +(folded.length>3?` и ещё ${folded.length-3}`:'')
  +'. Ни один лот не потерян: нажмите на строку с числом лотов, чтобы раскрыть группу.';
}
function renderRows(){
 const body=$('rows'),empty=$('tableEmpty'),fams=state.families||[];
 body.innerHTML='';
 empty.style.display=fams.length?'none':'grid';
 // «С шумом» добавляет лоты к интересным, а не заменяет их: интересные идут
 // первыми, добавленные — под чертой со своим числом (владелец, 27.09.2026:
 // в общем списке по баллу интересные терялись среди ста шумных).
 // Лоты без площади участка при фильтре по площади — своей группой в конце,
 // и шум внутри каждой группы отделён своей чертой.
 const count=list=>list.reduce((sum,f)=>sum+f.count,0);
 let marked=false,unknownMarked=false;
 fams.forEach(f=>{
  if(f.areaUnknown&&!unknownMarked){
   unknownMarked=true;marked=false;
   const sep=document.createElement('tr');sep.className='noise-sep area-sep';
   sep.innerHTML=`<td colspan="99">Площадь участка не указана: ${count(fams.filter(x=>x.areaUnknown))}. Площадка её не сообщила, проверьте площадь в карточке лота.</td>`;
   body.appendChild(sep);
  }
  if(!f.main&&!marked){
   marked=true;
   const group=fams.filter(x=>x.areaUnknown===f.areaUnknown);
   const sep=document.createElement('tr');sep.className='noise-sep';
   sep.innerHTML=`<td colspan="99">Вне основной подборки — неполные и шум: ${count(group.filter(x=>!x.main))}. Выше — ${count(group.filter(x=>x.main))} интересных.</td>`;
   body.appendChild(sep);
  }
  if(!f.collapsed){
   f.lots.forEach(l=>{const tr=document.createElement('tr');tr.innerHTML=lotRowHtml(l);tr.onclick=()=>selectLot(l);body.appendChild(tr)});
   return;
  }
  const tr=document.createElement('tr');
  tr.className='family';
  tr.innerHTML=familyRowHtml(f);
  tr.onclick=()=>toggleFamily(f.key);
  body.appendChild(tr);
  if(state.openFamilies.has(f.key))f.lots.forEach(l=>{
   const sub=document.createElement('tr');sub.className='sub';sub.innerHTML=lotRowHtml(l);sub.onclick=()=>selectLot(l);body.appendChild(sub);
  });
 });
 renderFoldNote();renderAskContext();
}
function stats(){const a=state.filtered.filter(x=>x.verification_state!=='stale');$('sCount').textContent=a.length;$('sKrt').textContent=a.filter(x=>x.lot_kind==='krt').length;$('sLand').textContent=a.filter(x=>['land_sale','land_lease'].includes(x.lot_kind)).length;const now=Date.now(),ds=a.map(x=>new Date(x.application_deadline_iso||'')).filter(x=>!Number.isNaN(x.getTime())&&x.getTime()>=now).sort((a,b)=>a-b);$('sDeadline').textContent=ds.length?moscowFormat({day:'2-digit',month:'2-digit'}).format(ds[0]):'—'}
// Строки выгрузки и таблицы «как в Excel» — одна сборка: книга и экран
// получают от страницы одно и то же и готовятся сервером одним кодом.
function exportPayload(rows,kind){return rows.map(r=>{const rank=kind==='krt'?krtFreshRank(r.slug):{},intent=kind==='krt'?(krtIntent(r)||{}):{},score=kind==='krt'?krtScore(r):lotScore(r),duties=krtRequirementTotals(state.krtRequirements[r.slug]||rank.requirements||{});return{section:kind==='krt'?'КРТ':'Торги',name:r.name||r.title||'',okrug:r.okrug||'',district:r.district||'',address:r.address||'',cadastre:(r.cadastral_numbers||[]).join(', '),type:kind==='krt'?'КРТ':kindLabel(r.lot_kind),land_area_sqm:r.land_area_sqm??'',building_area_sqm:r.building_area_sqm??'',krt_area_ha:kind==='krt'?(r.area_ha??''):((r.lot_kind==='krt'&&Number.isFinite(Number(r.land_area_sqm)))?Number(r.land_area_sqm)/10000:(r.krt_area_ha??'')),total_gfa_sqm:r.total_gfa_sqm??'',housing_gfa_sqm:r.housing_gfa_sqm??'',nonresidential_gfa_sqm:r.nonresidential_gfa_sqm??'',business_gfa_sqm:r.business_gfa_sqm??'',jobs:r.jobs??'',price:r.current_price_rub??r.start_price_rub??'',price_basis:kind==='krt'?'':lotPriceBasis(r),source_platform:r.source?.platform||'',external_lot_id:r.source?.external_lot_id||'',verification_state:r.verification_state||'',score:score.score,traffic_light:rank.traffic_light?.label||score.label||'',saleable_sqm:rank.saleable_sqm??'',entry_capacity_rub_per_sqm:rank.entry_capacity_rub_per_sqm??'',entry_capacity_mln:rank.entry_capacity_mln??'',project_llcr_x:rank.project_llcr_x??'',weakest_phase_llcr_x:rank.weakest_phase_llcr_x??'',margin_pct:rank.margin_pct??'',surrounding_price_rub_sqm:rank.surrounding_price_rub_sqm??'',surrounding_sales_units_per_month:rank.surrounding_sales_units_per_month??'',demolition_objects:duties.demolition.count||'',demolition_area_sqm:duties.demolition.area||'',conditional_objects:duties.conditional.count||'',conditional_area_sqm:duties.conditional.area||'',reconstruction_objects:duties.reconstruction.count||'',reconstruction_area_sqm:duties.reconstruction.area||'',preservation_objects:duties.preservation.count||'',preservation_area_sqm:duties.preservation.area||'',resettlement_mentions:duties.resettlement||'',application_start:r.application_start||'',application_deadline:r.application_deadline||'',application_deadline_iso:r.application_deadline_iso||'',auction_date:r.auction_date||'',status:r.verification_state==='stale'?'Актуальность не подтверждена':r.status||'',krt_kind:kind==='krt'?(intent.kind||''):'',krt_city_needs:kind==='krt'?krtIntentCell(intent,'city_needs'):'',krt_operator:kind==='krt'?krtIntentCell(intent,'operator'):'',url:r.source?.lot_url||r.url||''}})}
// Таблица «как в Excel». Колонки и клетки готовит сервер (`/auctions/table`)
// тем же кодом, что книгу: список колонок здесь не повторяется, иначе колонка,
// добавленная в книгу, опять не доехала бы до экрана. Комментарий Платона —
// из фонового разбора; модель запросом страницы не зовётся.
state.auctionView='sheet';state.sheet={columns:[],rows:[],seq:0,openUrl:null,sort:null,mayRequest:false};
function applyAuctionView(){const krt=!!state.krtTab,sheet=state.auctionView==='sheet';
 $('auctionSheet').classList.toggle('hidden',krt||!sheet);$('auctionLayout').classList.toggle('hidden',krt||sheet);
 $('viewSheet').classList.toggle('active',sheet);$('viewPick').classList.toggle('active',!sheet)}
function setAuctionView(v){state.auctionView=v;applyAuctionView();renderAskContext()}
async function loadSheet(){const rows=state.filtered||[],seq=++state.sheet.seq,empty=$('sheetEmpty');
 if(!rows.length){state.sheet.columns=state.sheet.columns||[];state.sheet.rows=[];renderSheet();return}
 empty.style.display='grid';empty.textContent='Готовлю таблицу: те же колонки, что в Excel…';
 try{const d=await askJson('/auctions/table',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({rows:exportPayload(rows,'auctions'),kind:'auctions'})});
  if(seq!==state.sheet.seq)return;
  state.sheet.columns=d.columns||[];state.sheet.rows=(d.rows||[]).map((r,i)=>({...r,lot:rows[i],rowKey:auctionRowKey(rows[i]||r)}));state.sheet.mayRequest=!!d.may_request_notes;renderSheet()}
 catch(e){if(seq!==state.sheet.seq)return;state.sheet.rows=[];renderSheet();empty.style.display='grid';empty.textContent='Таблица не построена: '+String(e.message||e)}}
function sheetCellHtml(c,cell){const t=esc(cell.text??'—');
 if(cell.href)return `<a href="${esc(cell.href)}" target="_blank" rel="noopener" onclick="event.stopPropagation()">${t}</a>`;
 return (c.kind==='comment'||c.kind==='long')?`<div class="clip">${t}</div>`:t}
function sheetSorted(){const rows=state.sheet.rows.slice(),s=state.sheet.sort;if(!s)return rows;
 const key=r=>{const cell=r.cells[s.key]||{};return cell.value??null};
 return rows.sort((a,b)=>{const x=key(a),y=key(b);let d;
  if(x!==null||y!==null){if(x===null)return 1;if(y===null)return -1;d=x-y}
  else d=String(a.cells[s.key]?.text||'').localeCompare(String(b.cells[s.key]?.text||''),'ru');
  return s.dir*d})}
// Ширина колонки — из той же записи, что ширина в книге (символы Excel → пиксели).
function sheetColPx(c){return Math.round((c.width||12)*6.6)}
function renderSheet(){const cols=state.sheet.columns||[],head=$('sheetHead'),body=$('sheetRows'),empty=$('sheetEmpty');
 const phone=window.matchMedia&&matchMedia('(max-width:640px)').matches;
 $('sheetTable').style.width=cols.reduce((sum,c)=>sum+(phone&&c.kind==='comment'?0:sheetColPx(c)),0)+'px';
 head.innerHTML='<tr>'+cols.map(c=>{const s=state.sheet.sort,arrow=s&&s.key===c.key?(s.dir>0?' ▲':' ▼'):'';
  return `<th class="k-${esc(c.key)}" data-key="${esc(c.key)}" style="width:${sheetColPx(c)}px">${esc(c.title)}<span class="arrow">${arrow}</span></th>`}).join('')+'</tr>';
 head.querySelectorAll('th').forEach(th=>th.onclick=()=>{const k=th.dataset.key,s=state.sheet.sort;state.sheet.sort={key:k,dir:s&&s.key===k?-s.dir:1};renderSheet()});
 body.innerHTML='';
 const rows=sheetSorted();empty.style.display=rows.length?'none':'grid';
 if(!rows.length)empty.textContent=(state.lots||[]).length?'В текущей выборке нет строк.':'Нажмите «Обновить», чтобы получить текущую выборку с официальных площадок.';
 rows.forEach(r=>{const tr=document.createElement('tr'),sel=state.sheet.openUrl===(r.rowKey||r.url);tr.className='sheetrow'+(sel?' sel':'');
  const days=r.cells.days_to_deadline||{},past=typeof days.value==='number'&&days.value<0;
  tr.innerHTML=cols.map(c=>{const cell=r.cells[c.key]||{text:'—'},cls=['k-'+c.key,c.kind==='days'?'days':'',c.key==='status'?'status':'',past&&(c.kind==='days'||c.key==='status')?'past':''].filter(Boolean).join(' ');
   return `<td class="${cls}">${sheetCellHtml(c,cell)}${c.key==='name'?finishedLine(r.lot)+areaUnknownLine(r.lot)+'<div class="cmhint">▸ Карточка и комментарий Платона</div>':''}</td>`}).join('');
  tr.onclick=()=>openLotModal(r);
  body.appendChild(tr);
 })}
// Карточка лота — окном поверх таблицы, как у КРТ. В окне та же карточка,
// что в подборке (`selectLot` рисует в #side): узел переезжает в окно и
// возвращается на место, второй копии карточки нет. Первым блоком —
// комментарий Платона из той же клетки, что в таблице и книге.
function lotModalNoteHtml(r){const cols=state.sheet.columns||[],cm=r.cells.plato_comment||{text:'—'},days=(r.cells.days_to_deadline||{}).value,live=!(typeof days==='number'&&days<0);
 const title=k=>(cols.find(c=>c.key===k)||{}).title||'';
 return `<div class="section lotnote"><h3>${esc(title('plato_comment'))}</h3><div class="${cm.ready?'':'muted'}">${esc(cm.text||'—')}</div>${(!cm.ready&&cm.request_available!==false&&live&&state.sheet.mayRequest)?'<div class="actions"><button type="button" class="askNote">Заказать комментарий Платона</button></div>':''}</div>`}
function renderLotModalNote(){const r=(state.sheet.rows||[]).find(x=>(x.rowKey||x.url)===state.sheet.openUrl),box=$('lotModalNote');if(!r||!box)return;
 box.innerHTML=lotModalNoteHtml(r);const ask=box.querySelector('.askNote');if(ask)ask.onclick=()=>requestSheetNote(r,ask)}
function openLotModal(r){if(!r||!r.lot)return;const side=$('side'),modal=$('lotModal');
 if(!state.lotSideHome){state.lotSideHome=document.createComment('side');side.parentNode.insertBefore(state.lotSideHome,side)}
 $('lotModalSlot').appendChild(side);
 state.sheet.openUrl=r.rowKey||r.url;renderLotModalNote();selectLot(r.lot);
 modal.classList.remove('hidden');document.body.classList.add('krt-modal-open');$('lotModalShell').scrollTop=0;
 // «Назад» на телефоне закрывает окно, а не уходит со страницы.
 if(!state.lotModalPushed){try{history.pushState({lotModal:1},'');state.lotModalPushed=true}catch(_){}}
 renderSheet()}
function closeLotModal(fromHistory){const modal=$('lotModal');if(!modal||modal.classList.contains('hidden'))return;
 modal.classList.add('hidden');document.body.classList.remove('krt-modal-open');
 if(state.lotSideHome){state.lotSideHome.parentNode.insertBefore($('side'),state.lotSideHome)}
 state.sheet.openUrl=null;renderSheet();
 if(state.lotModalPushed){state.lotModalPushed=false;if(!fromHistory)try{history.back()}catch(_){}}}
async function requestSheetNote(r,btn){btn.disabled=true;btn.innerHTML='<span class="spinner"></span>Ставлю в очередь';
 try{await askJson('/auctions/lot-notes/request',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({rows:exportPayload([r.lot],'auctions'),kind:'auctions'})});await loadSheet();renderLotModalNote()}
 catch(e){btn.disabled=false;btn.textContent='Не поставлено: '+String(e.message||e)}}
async function exportRows(rows,kind){if(kind!=='krt'&&checkOfferTimes())filter();if(!rows.length){alert('В текущей выборке нет строк для выгрузки.');return}const payload=exportPayload(rows,kind);const res=await fetch('/auctions/export.xlsx',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({rows:payload,kind})});if(!res.ok){let why='';try{why=(await res.json()).detail||''}catch(_){}throw new Error('Не удалось подготовить Excel ('+res.status+(why?': '+why:'')+')')}const blob=await res.blob(),a=document.createElement('a');a.href=URL.createObjectURL(blob);a.download=kind==='krt'?'developaid-krt.xlsx':'developaid-auctions.xlsx';a.click();URL.revokeObjectURL(a.href)}
function coverageLine(r){
 // Каждый источник говорит за себя. Числа у читателей разной формы: у
 // ИнвестМосквы карточки города и подтверждённые лоты, у остальных страницы,
 // карточки и оставленные. Печатаем то, что источник прислал, и не выдумываем
 // недостающее: пропуск и ноль — разные ответы.
 const name=String(r.source||r.catalogue||'источник');
 const bits=[];
 if(r.verified_lots!==undefined){
  bits.push(`подтверждено ${r.verified_lots||0} из ${r.city_cards||0} карточек города`);
  if(r.unresolved_city_cards) bits.push(`без подтверждённой ЭТП ${r.unresolved_city_cards}`);
  const unsupported=(r.unsupported_etp_hosts||[]).join(', ');
  if(unsupported) bits.push('нужны адаптеры: '+unsupported);
 }else{
  if(r.kept!==undefined) bits.push(`лотов ${r.kept||0}`);
  // Сколько из них КРТ — иначе «лотов 9» не отвечает на вопрос «а где КРТ»:
  // который источник принёс единственную площадку, по строке охвата не видно
  // вовсе (владелец, 02.09.2026).
  if(r.kept_krt!==undefined&&r.kept) bits.push(`из них КРТ ${r.kept_krt}`);
  if(r.cards) bits.push(`из ${r.cards} карточек`);
  // Сколько КРТ обещал сам раздел заголовками — иначе «из них КРТ 1» не
  // отличить от «КРТ там один»: карточки читаются в срок каталога, и до
  // непрочитанных очередь не доходит (владелец, 02.09.2026: «в торгах так и
  // остался один КРТ, хотя их там вагон»).
  if(r.krt_titles) bits.push(`КРТ по заголовкам раздела ${r.krt_titles}`);
  // Непрочитанная карточка — «не знаем», а не «лота нет»: сбор ограничен общим
  // сроком, и на этом молча терялись лоты (владелец, 02.09.2026).
  if(r.unread_cards) bits.push(`не прочитано ${r.unread_cards}`);
  // Сколько КРТ дочитано и на чём отсеяны остальные. Без этого «из них КРТ 1»
  // не отвечает, закрыты ли прочие торги или мы их потеряли: владелец видел
  // единицу и после правки порядка чтения (02.09.2026).
  if(r.krt_read!==undefined&&r.krt_read) bits.push(`КРТ дочитано ${r.krt_read}`);
  Object.entries(r.krt_dropped||{}).forEach(([why,count])=>
    bits.push(`КРТ отсеяно — ${why}: ${count}`));
  // Раздел имущества «Развитие территории» — отдельный вход, и молчит он
  // по-своему: пустой раздел и неотвеченный выглядят одинаково, пока не
  // сказано, сколько ссылок он дал.
  // Городская приватизация берётся только стоящая (решение владельца,
  // 02.11.2026), и отсев называет причину: молча убранный гараж неотличим от
  // ненайденного здания.
  if(r.privatization_seen) bits.push(`приватизация и продажа городской земли: в выборке ${r.privatization_kept||0} из ${r.privatization_seen}`);
  Object.entries(r.privatization_dropped||{}).forEach(([why,count])=>
    bits.push(`не взято, потому что ${why}: ${count}`));
  Object.entries(r.privatization_listing_dropped||{}).forEach(([why,count])=>
    bits.push(`не открывали карточку, потому что ${why}: ${count}`));
  (r.privatization_lists||[]).forEach(s=>bits.push(
    s.reason?`список «${s.name}» не ответил: ${s.reason}`
            :`список «${s.name}» — карточек к чтению ${s.procedure_links||0}`
             +(s.empty_pages?`, пустых ответов площадки ${s.empty_pages}`:'')));
  (r.sections||[]).forEach(s=>bits.push(
    s.reason?`раздел «${s.name}» не ответил: ${s.reason}`
            :`раздел «${s.name}» — ссылок ${s.procedure_links||0}`));
  if(r.pages) bits.push(`страниц ${r.pages}`);
  if(r.total_elements) bits.push(`всего в выдаче ${r.total_elements}`);
  if(r.outside_region) bits.push(`вне Москвы ${r.outside_region}`);
  if(r.outside_profile) bits.push(`не девелоперские ${r.outside_profile}`);
  if(r.inactive) bits.push(`неактуальные ${r.inactive}`);
  if(r.invalid) bits.push(`неполные ${r.invalid}`);
  if(r.duplicates) bits.push(`повторы ${r.duplicates}`);
  if(r.skipped&&!r.outside_region&&!r.outside_profile&&!r.inactive&&!r.invalid)
   bits.push(`отсеяно после проверки ${r.skipped}`);
 }
 const why=String(r.reason||'').trim();
 const errors=(r.errors||[]).join('; ');
 return {name, said:bits.join(' · '), why:why||errors};
}
function renderCoverage(){
 const box=$('coverage'), rows=state.coverage||[];
 box.replaceChildren();
 if(!rows.length){box.style.display='none';return}
 box.style.display='block';
 const lines=rows.map(coverageLine), incomplete=lines.filter((x,i)=>{
  const r=rows[i];
  return x.why||Number(r.unread_cards)>0
   ||[...(r.sections||[]),...(r.privatization_lists||[])].some(s=>s.reason);
 });
 box.className='notice coverage'+(incomplete.length?' warn':'');
 const appendLine=(parent,text)=>{
  const line=document.createElement('div');line.textContent=text;parent.appendChild(line);
 };
 const q=state.quality||{};
 const stale=(state.lots||[]).filter(r=>r.verification_state==='stale').length;
 if(stale)appendLine(box,`Сохранено ${stale} ранее известных лотов; актуальность не подтверждена, в число текущих не входят.`);
 if(q.seen!==undefined)
  appendLine(box,`В основную подборку включено ${q.accepted||0} из ${q.seen||0} проверенных лотов.`);
 if(q.krt_seen!==undefined&&q.krt_seen>0)
  appendLine(box,`Из ${q.krt_seen} проверенных площадок КРТ в подборку включено ${q.krt_accepted||0}.`);
 if(incomplete.length)
  appendLine(box,'Сбор неполный. Не удалось полностью проверить источники: '+incomplete.map(x=>x.name).join(', ')+'. Причины указаны в подробностях.');
 const details=document.createElement('details');
 details.className='fold coverage-details';
 const summary=document.createElement('summary');
 summary.textContent='Подробности проверки источников';details.appendChild(summary);
 const body=document.createElement('div');body.className='foldbody';details.appendChild(body);
 if(q.seen!==undefined)
  appendLine(body,`Из проверенных лотов: неполных ${q.incomplete||0}, ниже профиля сделок ${q.outside_profile||0}, прочих ${q.noise||0}.`);
 const dropped=(q.krt_dropped||[]).map(x=>`${x.reason} — ${x.count}`).join('; ');
 if(dropped)appendLine(body,'Причины исключения площадок КРТ: '+dropped+'.');
 lines.forEach(x=>appendLine(body,x.name+(x.said?' — '+x.said:'')+(x.why?' · '+x.why:'')));
 const markets=rows.map(x=>x&&x.market).filter(Boolean);
 if(markets.length)appendLine(body,'Что в выдаче: '+markets.join('; '));
 box.appendChild(details);
}
function areaLine(l){
 // Два разных числа под одним именем никто не заметит: у лота с торгов бывает
 // структурирована площадь ЗДАНИЯ, а метры участка стоят только в тексте.
 const land=Number(l.land_area_sqm)||0, build=Number(l.building_area_sqm)||0;
 if(land&&build) return fmtArea(land)+' участка · '+fmtArea(build)+' здания';
 if(build) return fmtArea(build)+' здания';
 return fmtArea(l.land_area_sqm);
}
// Можно ли разобрать лот целиком, решает СЕРВЕР — тем же `_adapter_for`,
// который потом и разбирает. Своей копии списка площадок на странице нет: она
// разошлась бы с сервером, и кнопка обещала бы разбор там, где его нет.
// Старого поля в присланном лоте не оказалось — значит источник ещё не отвечает
// на этот вопрос, и «не знаем» здесь честнее запрета: кнопка остаётся живой,
// а отказ, если он будет, придёт с сервера с причиной.
function lotAnalysis(l){
 const a=l&&l.analysis;
 if(!a||typeof a.available!=='boolean')return {available:true,reason:''};
 // Причина ставится в предложение рядом с подсказкой: без точки на конце они
 // склеиваются в одну строку и читаются как одна мысль.
 const why=String(a.reason||'источник не назвал причину').trim();
 return {available:a.available,partial:!!a.partial,reason:/[.!?]$/.test(why)?why:why+'.'};
}
function lotCaveats(l){
 // Оговорки источника — на экран. Пустая строка «Минимальная цена: —» читается
 // как «отсечки нет», хотя на деле сервис отдал одно ценовое поле без смысла.
 const flags=(l.relevance_flags||[]).filter(Boolean);
 if(!flags.length) return '';
 return `<div class="items">${flags.map(f=>`<div class="item"><b>Оговорка источника</b>${esc(f)}</div>`).join('')}</div>`;
}
function cadastralMapLink(item){
 const url=String(item?.map_url||'');
 return url?` <a href="${esc(url)}" target="_blank" rel="noopener">карта НСПД</a>`:'';
}
function renderLotCadastre(l){renderLotCadastreBox(l);renderLotLiveMap(l)}
function renderLotCadastreBox(l){
 const box=$('lotCadastre');
 if(!box||state.selected!==l)return;
 const numbers=(l.cadastral_numbers||[]).filter(Boolean);
 if(!numbers.length){
  box.innerHTML='<div class="section"><h3>Проверка НСПД</h3><div class="notice warn">В карточке торгов нет кадастрового номера — автоматически проверить площадь участка нельзя.</div></div>';
  return;
 }
 if(l._cadLoading){
  box.innerHTML='<div class="section"><h3>Проверка НСПД</h3><div class="notice"><span class="spinner"></span>Проверяю КН и площадь участка…</div></div>';
  return;
 }
 if(l._cadError){
  box.innerHTML=`<div class="section"><h3>Проверка НСПД</h3><div class="notice warn">${esc(l._cadError)}</div><button id="cadRetry">Проверить ещё раз</button></div>`;
  $('cadRetry').onclick=()=>loadLotCadastre(l,true);
  return;
 }
 const c=l._cadContext;
 if(!c)return;
 const buildings=c.buildings||[],parcels=c.land_parcels||[],other=c.other_objects||[];
 const buildingRows=buildings.map(x=>{
  const method=x.site_lookup_method==='egrn_relation'?'участок связан с ОКС в ЕГРН'
   :x.site_lookup_method==='building_center'?'участок найден по точке здания'
   :'участок под объектом не найден';
  return `<div class="item"><b>Здание / ОКС · ${fmtArea(x.area_sqm)}</b><span class="cad">${esc(x.cadastral_number||'')}</span>${cadastralMapLink(x)}<div class="source">${esc(method)}${x.address?' · '+esc(x.address):''}</div></div>`;
 }).join('');
 const parcelRows=parcels.map(x=>{
  const under=(x.related_buildings||[]).length>0;
  const byPoint=(x.lookup_methods||[]).includes('building_center');
  const method=under?(byPoint?'под ОКС, найден по точке здания':'под ОКС, связь из ЕГРН'):'КН участка из карточки торгов';
  return `<div class="item"><b>${under?'Участок под ОКС':'Земельный участок'} · ${fmtArea(x.area_sqm)}${x.area_ha?' · '+esc(x.area_ha)+' га':''}</b><span class="cad">${esc(x.cadastral_number||'')}</span>${cadastralMapLink(x)}<div class="source">${esc(method)}${x.permitted_use?' · ВРИ: '+esc(x.permitted_use):''}</div></div>`;
 }).join('');
 const otherRows=other.filter(x=>x.found).map(x=>`<div class="item"><b>${esc(x.kind_label||'Объект ЕГРН')} · ${fmtArea(x.area_sqm)}</b><span class="cad">${esc(x.cadastral_number||'')}</span>${cadastralMapLink(x)}</div>`).join('');
 const warnings=(c.warnings||[]).map(x=>`<div class="source warn">${esc(x)}</div>`).join('');
 const empty=!buildingRows&&!parcelRows&&!otherRows?'<div class="notice warn">По указанным КН НСПД не вернула объект с площадью.</div>':'';
 box.innerHTML=`<div class="section"><h3>Площадь по НСПД / ЕГРН</h3><div class="items">${buildingRows}${parcelRows}${otherRows}</div>${empty}${warnings}</div>`;
}
async function loadLotCadastre(l,force=false){
 const numbers=(l.cadastral_numbers||[]).filter(Boolean);
 if(!numbers.length){renderLotCadastre(l);return}
 if(l._cadLoading||(!force&&l._cadContext)){renderLotCadastre(l);return}
 l._cadLoading=true;l._cadError='';renderLotCadastre(l);
 try{
  l._cadContext=await askJson('/land/lot-context',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({cadastral_numbers:numbers})});
 }catch(e){l._cadError=String(e.message||e)}
 finally{l._cadLoading=false;renderLotCadastre(l)}
}
// Живая карта участка: тянется мышью и пальцем, масштаб колесом, кнопками и
// двойным щелчком. Своей тайловой службы нет: каждый тайл — это серверная
// подложка `/land/basemap` ровно на bbox одного тайла OSM (сервер выбирает тот
// же масштаб и кэширует), а контуры — меркаторные кольца НСПД, которые карточка
// уже получила проверкой `/land/lot-context`. Второй проекции и второго
// источника границ нет.
const LIVE_MAP={zMin:10,zMax:18,tile:256};
function liveMapShapes(c){
 const out=[];
 (c&&c.land_parcels||[]).forEach(x=>(x.contour_merc||[]).length&&out.push({rings:x.contour_merc,kind:'land',label:x.cadastral_number||''}));
 (c&&c.buildings||[]).forEach(x=>(x.contour_merc||[]).length&&out.push({rings:x.contour_merc,kind:'building',label:x.cadastral_number||''}));
 (c&&c.other_objects||[]).filter(x=>x.found).forEach(x=>(x.contour_merc||[]).length&&out.push({rings:x.contour_merc,kind:'building',label:x.cadastral_number||''}));
 return out}
function liveMap(box,shapes,point){
 const st={shapes:shapes||[],point:point||null,tiles:new Map(),z:17,cx:0,cy:0};
 box.innerHTML='<div class="livemap" tabindex="0" aria-label="Карта участка: перетаскивайте, масштаб колесом или кнопками"><div class="lm-tiles"></div><svg class="lm-shapes"></svg>'
  +'<div class="lm-ctl"><button type="button" data-z="1" aria-label="Приблизить">+</button><button type="button" data-z="-1" aria-label="Отдалить">−</button><button type="button" data-fit="1" aria-label="К участку">◎</button></div>'
  +'<div class="lm-attr">© OpenStreetMap</div></div>';
 const el=box.querySelector('.livemap'),layer=el.querySelector('.lm-tiles'),svg=el.querySelector('.lm-shapes');
 const mpp=z=>2*MERC/(LIVE_MAP.tile*Math.pow(2,z));
 const pts=st.shapes.flatMap(s=>s.rings.flat()).concat(st.point?[[st.point.x,st.point.y]]:[]);
 function fit(){
  if(!pts.length)return;
  const xs=pts.map(p=>+p[0]),ys=pts.map(p=>+p[1]),ax=Math.min(...xs),bx=Math.max(...xs),ay=Math.min(...ys),by=Math.max(...ys);
  st.cx=(ax+bx)/2;st.cy=(ay+by)/2;
  const W=el.clientWidth||600,H=el.clientHeight||320,span=Math.max((bx-ax)/W,(by-ay)/H)*1.8;
  let z=LIVE_MAP.zMax;while(z>LIVE_MAP.zMin&&mpp(z)<span)z--;st.z=st.shapes.length?z:17;draw()}
 function draw(){
  const W=el.clientWidth||600,H=el.clientHeight||320,m=mpp(st.z),tw=LIVE_MAP.tile*m;
  const x0=st.cx-W/2*m,y1=st.cy+H/2*m,x1=st.cx+W/2*m,y0=st.cy-H/2*m;
  const want=new Set();
  const n=Math.pow(2,st.z);
  for(let tx=Math.floor((x0+MERC)/tw);tx<=Math.floor((x1+MERC)/tw);tx++)
   for(let ty=Math.floor((MERC-y1)/tw);ty<=Math.floor((MERC-y0)/tw);ty++){
    if(tx<0||ty<0||tx>=n||ty>=n)continue;
    const key=st.z+'/'+tx+'/'+ty;want.add(key);
    let img=st.tiles.get(key);
    const minx=-MERC+tx*tw,maxy=MERC-ty*tw;
    if(!img){img=document.createElement('img');img.alt='';img.draggable=false;img.className='lm-tile';
     img.src='/land/basemap?'+new URLSearchParams({bbox:[minx,maxy-tw,minx+tw,maxy].join(','),width:String(LIVE_MAP.tile)});
     st.tiles.set(key,img);layer.appendChild(img)}
    img.style.left=((minx-x0)/m).toFixed(1)+'px';img.style.top=((y1-maxy)/m).toFixed(1)+'px'}
  st.tiles.forEach((img,key)=>{if(!want.has(key)){img.remove();st.tiles.delete(key)}});
  const px=x=>((x-x0)/m).toFixed(1),py=y=>((y1-y)/m).toFixed(1);
  svg.setAttribute('viewBox','0 0 '+W+' '+H);svg.setAttribute('width',W);svg.setAttribute('height',H);
  svg.innerHTML=st.shapes.map(s=>'<path class="lm-'+s.kind+'" d="'+s.rings.map(r=>'M'+r.map(q=>px(+q[0])+' '+py(+q[1])).join('L')+'Z').join(' ')+'"><title>'+esc(s.label)+'</title></path>').join('')
   +(st.point?'<circle class="lm-point" cx="'+px(st.point.x)+'" cy="'+py(st.point.y)+'" r="7"/>':'')}
 function zoom(dz,ax,ay){
  const z=Math.max(LIVE_MAP.zMin,Math.min(LIVE_MAP.zMax,st.z+dz));if(z===st.z)return;
  const W=el.clientWidth,H=el.clientHeight,m=mpp(st.z);
  // Точка под курсором остаётся под курсором.
  const fx=ax==null?0:ax-W/2,fy=ay==null?0:ay-H/2,gx=st.cx+fx*m,gy=st.cy-fy*m,m2=mpp(z);
  st.cx=gx-fx*m2;st.cy=gy+fy*m2;st.z=z;draw()}
 const down=new Map();let last=null,pinch=0;
 el.addEventListener('pointerdown',e=>{if(e.target.closest('.lm-ctl'))return;el.setPointerCapture(e.pointerId);down.set(e.pointerId,[e.clientX,e.clientY]);last=[e.clientX,e.clientY];pinch=0});
 el.addEventListener('pointermove',e=>{if(!down.has(e.pointerId))return;
  down.set(e.pointerId,[e.clientX,e.clientY]);
  if(down.size===2){const [a,b]=[...down.values()],d=Math.hypot(a[0]-b[0],a[1]-b[1]);
   if(!pinch)pinch=d;else if(d/pinch>1.6||d/pinch<0.62){const r=el.getBoundingClientRect();zoom(d>pinch?1:-1,(a[0]+b[0])/2-r.left,(a[1]+b[1])/2-r.top);pinch=d}return}
  const m=mpp(st.z);st.cx-=(e.clientX-last[0])*m;st.cy+=(e.clientY-last[1])*m;last=[e.clientX,e.clientY];draw()});
 const up=e=>{down.delete(e.pointerId);if(down.size===1)last=[...down.values()][0];if(down.size<2)pinch=0};
 el.addEventListener('pointerup',up);el.addEventListener('pointercancel',up);
 el.addEventListener('wheel',e=>{e.preventDefault();const r=el.getBoundingClientRect();zoom(e.deltaY<0?1:-1,e.clientX-r.left,e.clientY-r.top)},{passive:false});
 el.addEventListener('dblclick',e=>{const r=el.getBoundingClientRect();zoom(1,e.clientX-r.left,e.clientY-r.top)});
 el.querySelectorAll('.lm-ctl button').forEach(b=>b.onclick=e=>{e.stopPropagation();if(b.dataset.fit)fit();else zoom(+b.dataset.z)});
 st.fit=fit;st.draw=draw;st.zoom=zoom;box._liveMap=st;
 // Окно карточки открывается анимацией и меняет ширину на телефоне: кадр
 // подгоняется под настоящий размер, а не под размер в момент вставки.
 if(window.ResizeObserver){const ro=new ResizeObserver(()=>draw());ro.observe(el)}
 fit();return st}
function renderLotLiveMap(l){
 const box=$('lotLiveMap');if(!box||state.selected!==l)return;
 const head='<h3>Карта участка</h3>';
 const numbers=(l.cadastral_numbers||[]).filter(Boolean);
 const done=(html)=>{box.innerHTML='<div class="section">'+head+html+'</div>'};
 if(numbers.length&&(l._cadLoading||(!l._cadContext&&!l._cadError))){done('<div class="notice"><span class="spinner"></span>Получаю границы участка в НСПД…</div>');return}
 const shapes=liveMapShapes(l._cadContext);
 if(shapes.length){
  if(box._liveFor===l)return;box._liveFor=l;
  box.innerHTML='<div class="section">'+head+'<div class="lm-host"></div><div class="source">Границы — НСПД / ЕГРН: красным земельные участки, серым здания. Карту можно двигать и масштабировать.</div></div>';
  liveMap(box.querySelector('.lm-host'),shapes,null);return}
 // Контура нет — назвать почему и поставить точку по адресу, если он есть.
 const why=!numbers.length?'Площадка не указала кадастровый номер — границ нет, точка поставлена по адресу.'
  :l._cadError?'Границы не получены: '+l._cadError+'. Точка поставлена по адресу.'
  :'НСПД не вернула границы по номерам лота. Точка поставлена по адресу.';
 const p=l._addrPoint;
 if(!p){done('<div class="notice"><span class="spinner"></span>'+esc(why.replace(/ Точка поставлена по адресу\.$/,''))+' Ищу точку по адресу…</div>');loadLotAddressPoint(l);return}
 if(p.error){box._liveFor=null;done('<div class="notice warn">'+esc(why.replace(/ Точка поставлена по адресу\.$/,''))+' Точку по адресу найти не удалось: '+esc(p.error)+'.</div>');return}
 if(box._liveFor===l)return;box._liveFor=l;
 box.innerHTML='<div class="section">'+head+'<div class="lm-host"></div><div class="source warn">'+esc(why)+' Адрес: '+esc(p.address)+'.</div></div>';
 liveMap(box.querySelector('.lm-host'),[],p)}
function selectLot(l){
 const offerSource=l.current_period?$('offerSourceTemplate').innerHTML:'';
 state.selected=l;state.ingested=null;state.egrnStore=null;state.egrnGeneration=(state.egrnGeneration||0)+1;
 const sc=lotScore(l),side=$('side');
 side.innerHTML=`<h2>${esc(l.title||'Лот')}</h2><div class="sub">${esc(l.source?.source_name||l.source?.platform||'ЭТП')} · ${esc(l.source?.external_lot_id||'')}</div><div class="notice"><div class="fit ${sc.tone}"><span class="light"></span>Балл лота: ${sc.score}/100 · ${esc(sc.label)}</div><div class="source">Потенциал лота — ${sc.base}. ${sc.cut?`Снято ${sc.cut}%: `+esc(sc.cuts.map(c=>c.label+' −'+c.points+'%').join(', ')):'Снижать нечего.'}</div></div>${sc.cuts.length?`<div class="items">${sc.cuts.map(c=>`<div class="item"><b>Балл снижен на ${c.points}%</b>${esc(c.label)}</div>`).join('')}</div>`:''}<div class="kv"><div>Юр. конструкция</div><div>${esc(kindLabel(l.lot_kind))} · ${esc(ORIGIN_LABEL[l.origin||'other']||'—')}</div><div>Кадастр</div><div class="cad">${esc((l.cadastral_numbers||[]).join(', ')||'—')}</div><div>Площадь по ЭТП</div><div>${areaLine(l)}</div><div id="offerBasis">${esc(lotPriceBasis(l))}</div><div id="offerMoney" class="money">${fmtMoney(l.current_price_rub??l.start_price_rub)}</div>${offerSource}<div>Минимальная цена</div><div>${fmtMoney(l.min_price_rub)}</div><div>Заявка до</div><div>${esc(lotDeadline(l))}</div><div>ВРИ площадки</div><div>${esc(l.permitted_use||'—')}</div></div>${lotCaveats(l)}<div id="lotLiveMap"></div><div id="lotCadastre"></div><div id="egrnBox"></div><div class="actions"><button class="primary" id="ingestBtn"${lotAnalysis(l).available?'':' disabled'}>${lotAnalysis(l).partial?'Сверить выбранный лот':'Разобрать лот'}</button><button id="sourceBtn">Открыть ЭТП</button></div><div id="detailStatus" class="notice${lotAnalysis(l).available?'':' warn'}">${esc(lotAnalysis(l).partial?lotAnalysis(l).reason:lotAnalysis(l).available?'Документы пока только перечислены. Полный разбор запускается по выбранному лоту, чтобы не нагружать ЭТП массовыми скачиваниями.':'Разобрать этот лот нечем: '+lotAnalysis(l).reason+' Карточку можно открыть на самой площадке — кнопка «Открыть ЭТП».')}</div><div id="analysis"></div>`;
 $('ingestBtn').onclick=ingest;
 renderEgrn();loadEgrnStore();
 $('sourceBtn').onclick=()=>window.open(l.source?.lot_url,'_blank','noopener');
 const osm=document.createElement('button');osm.textContent='Открыть карту OSM';osm.onclick=()=>window.open('https://www.openstreetmap.org/search?query='+encodeURIComponent(l.address||((l.cadastral_numbers||[]).join(' '))||l.title||''),'_blank','noopener');$('side').querySelector('.actions').appendChild(osm);
 renderLotCadastre(l);loadLotCadastre(l);renderAskContext();
}
// Выписки ЕГРН: один рисовальщик на оба источника.
//
// Источников у объектов площадки два, и они разные: вложения лота, которые
// скачал загрузчик, и архив, присланный рукой. Свести их в одно число нельзя —
// смешать две выборки значит выдумать третью, — поэтому каждый назван своим
// именем, а рисует их ОДНА функция: две копии однажды показали бы про один
// объект разное, и обе выглядели бы верными.
function egrnKey(l){const key=l?.egrn_store_key,s=l?.source||{};if(typeof key!=='string'||!key.startsWith('lot-v2:'))return '';try{const [p,id,right,...extra]=JSON.parse(key.slice(7));return p&&id&&right&&!extra.length&&p===s.platform&&id===s.external_lot_id&&(right===l.lot_kind||right==='maip')?key:''}catch(e){return ''}}
function egrnOwnerLine(o){
 const bits=[];
 if(o.inn)bits.push('ИНН '+o.inn);
 if(o.ogrn)bits.push('ОГРН '+o.ogrn);
 return `<div class="item"><b>${esc(o.name||'—')}</b>${esc(bits.join(' · '))}<div class="source">объектов ${o.objects||0}${o.area_sqm?' · '+Math.round(o.area_sqm).toLocaleString('ru-RU')+' м²':''}</div></div>`;
}
function egrnBlock(view,title,note){
 if(!view)return `<div class="section"><h3>${esc(title)}</h3><div class="notice">${esc(note||'Выписок по этой площадке ещё не читали.')}</div></div>`;
 const owners=view.owners||[],refused=view.refused||[];
 const counts=[`объектов ${view.records||0}`];
 if(view.lands)counts.push(`участков ${view.lands}`);
 if(view.builds)counts.push(`строений ${view.builds}`);
 // Чем прочитана запись — часть ответа: печатная форма не раскрывает имени
 // правообладателя вовсе, и «владельцев нет» значит при ней другое.
 if(view.from_print_form)counts.push(`из печатной формы ${view.from_print_form}`);
 if(view.recognised)counts.push(`распознано со скана ${view.recognised}`);
 return `<div class="section"><h3>${esc(title)}</h3>`
  +`<div class="source">${esc(counts.join(' · '))}</div>`
  +(owners.length?`<div class="items">${owners.map(egrnOwnerLine).join('')}</div>`
    :`<div class="notice${view.reason?' warn':''}">${esc(view.reason||'Правообладатели по выпискам не названы.')}</div>`)
  +(view.holders_withheld?`<div class="source">Право зарегистрировано, а имени форма не раскрывает: ${view.holders_withheld}. Это свойство вида выписки, а не молчание реестра — лечится своим запросом в ЕГРН.</div>`:'')
  +(view.without_registered_owner?`<div class="source">Право собственности не зарегистрировано: ${view.without_registered_owner}. Так сказано в выписках.</div>`:'')
  +(refused.length?`<div class="items">${refused.map(r=>`<div class="item"><b>${r.kind==='extraction_error'?'Вложение отдано, а мы его не прочитали':'Площадка не отдала вложение'}</b>${esc(r.document||'')}<div class="source">${esc(r.reason||'')}</div></div>`).join('')}</div>`:'')
  +(view.unread?`<div class="notice warn">Не прочитано записей: ${view.unread}. Молча выброшенная выписка читается как отсутствие собственника, поэтому она названа.</div>`:'')
  +(view.companions?`<div class="source">Рядом с выписками лежало ${view.companions} файл(ов) — подписи, таблицы стилей, картинки планов. Это не наш пробел.</div>`:'')
  +(note?`<div class="source">${esc(note)}</div>`:'')
  +`</div>`;
}
function renderEgrn(){
 const box=$('egrnBox'),l=state.selected;
 if(!box||!l)return;
 const lot=(state.ingested||{}).screening||{};
 const store=state.egrnStore&&state.egrnStore.key===egrnKey(l)?state.egrnStore:null;
 const parts=[];
 if(lot.egrn)parts.push(egrnBlock(lot.egrn,'Объекты по вложениям лота',''));
 parts.push(egrnBlock(store&&store.view,'Объекты по присланному архиву',
  store&&store.note||'Зип с выписками можно загрузить руками. Прежние архивы с одним номером не подставляются без точной привязки к лоту.'));
 // Кнопка отказа, о котором сказано заранее, не обещает того, чего не будет:
 // без ключа площадки грузить некуда, и это видно до нажатия.
 const key=egrnKey(l);
 parts.push(`<div class="actions"><input type="file" id="egrnFile" accept=".zip,.xml,.pdf" style="max-width:260px"><button id="egrnUpload"${key?'':' disabled'}>Загрузить зип с выписками</button></div>`
  +`<div id="egrnStatus" class="notice${key?'':' warn'}">${esc(key?'Разбирается тем же кодом, что и вложения лота: машинная выписка XML и печатная форма PDF. Разобранное остаётся на ядре — второй раз грузить не нужно.':'У этого лота нет ни номера, ни адреса карточки — привязать архив к площадке нечем.')}</div>`);
 box.innerHTML=parts.join('');
 const btn=$('egrnUpload');
 if(btn)btn.onclick=uploadEgrn;
}
async function loadEgrnStore(){
 const l=state.selected,key=egrnKey(l),generation=state.egrnGeneration=(state.egrnGeneration||0)+1;
 const current=()=>state.selected===l&&state.egrnGeneration===generation&&egrnKey(state.selected)===key;
 state.egrnStore=null;
 if(!key)return;
 try{
  const d=await askJson('/auctions/egrn/archive?key='+encodeURIComponent(key),{cache:'no-store'});
  if(!current())return;
  const up=(d.uploads||[])[0];
  state.egrnStore={key,view:d.egrn||null,note:up?`Последний архив: ${up.file||'—'} · ${krtWhenExact(Date.parse(up.at)/1000)}`:'',records:d.records||[]};
 }catch(e){
  // «Не проверили» и «не заполнено» — разные ответы: отказ называет причину,
  // а не выдаёт себя за пустой склад.
  if(!current())return;
  state.egrnStore={key,view:null,note:'Склад не прочитан: '+String(e.message||e)};
 }
 if(current())renderEgrn();
}
async function uploadEgrn(){
 const l=state.selected,key=egrnKey(l);
 const input=$('egrnFile'),btn=$('egrnUpload'),status=$('egrnStatus');
 if(!key||!input)return;
 const file=(input.files||[])[0];
 // Раннему возврату без слов верить нельзя: молчание неотличимо от сломанной
 // кнопки.
 if(!file){status.className='notice warn';status.textContent='Файл не выбран: нажмите «Обзор» и укажите зип с выписками.';return}
 const generation=state.egrnGeneration=(state.egrnGeneration||0)+1;
 const current=()=>state.selected===l&&state.egrnGeneration===generation&&egrnKey(state.selected)===key;
 btn.disabled=true;btn.innerHTML='<span class="spinner"></span>Читаю выписки';
 status.className='notice';status.textContent='Разбираю архив: машинные выписки XML и печатные формы PDF.';
 try{
  const d=await askJson('/auctions/egrn/archive?key='+encodeURIComponent(key)
   +'&file='+encodeURIComponent(file.name),
   {method:'POST',body:file}).catch(needLogin);
  if(!current())return;
  const u=d.upload||{};
  state.egrnStore={key,view:d.egrn||null,
   note:`Файл ${d.file||file.name}: записей в архиве ${u.entries||0}, прочитано ${u.read||0}`
    +(u.added?`, новых ${u.added}`:'')+(u.replaced?`, обновлено ${u.replaced}`:'')
    +(u.superseded?`, печатных форм рядом с машинной выпиской ${u.superseded}`:''),
   records:d.records||[]};
  renderEgrn();
  const after=$('egrnStatus');
  if(after){after.className='notice';after.textContent=`Архив прочитан: ${u.read||0} из ${u.entries||0} записей. Разобранное лежит на ядре.`}
 }catch(e){
  if(current()){status.className='notice warn';status.textContent=String(e.message||e)}
 }finally{
  if(current()){const b=$('egrnUpload');if(b){b.disabled=false;b.textContent='Загрузить зип с выписками'}}
 }
}
// Точка по адресу — для лота без кадастрового номера: контура тогда нет, и
// карта ставит метку, называя, откуда точка (адрес, а не ЕГРН).
async function loadLotAddressPoint(l){if(l._addrPoint||l._addrLoading)return;const query=l.address||l.title||'';if(!query){l._addrPoint={error:'у лота нет ни кадастрового номера, ни адреса'};renderLotLiveMap(l);return}
 l._addrLoading=true;renderLotLiveMap(l);
 try{const d=await askJson('/auctions/lot-point',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({query})});const lat=Number(d.latitude),lon=Number(d.longitude);if(!Number.isFinite(lat)||!Number.isFinite(lon))throw new Error('по адресу координаты не найдены');l._addrPoint={x:mercX(lon),y:mercY(lat),address:d.address||query}}
 catch(e){l._addrPoint={error:String(e.message||e)}}
 finally{l._addrLoading=false;if(state.selected===l)renderLotLiveMap(l)}}
// Отказ по входу объясняется одинаково во всех шести местах, где он бывает:
// шесть копий одной фразы разошлись бы, и человек получил бы разный ответ на
// одну причину.
const NEED_LOGIN='Нужен вход в кабинет рынка: откройте /cabinet в соседней вкладке и войдите по ключу.';
function needLogin(e){
 if(e && e.status===401){ const err=new Error(NEED_LOGIN); err.status=401; throw err }
 throw e;
}
// Причина отказа словами. `detail` бывает не строкой: у проверки тела FastAPI
// это СПИСОК замечаний, и `new Error(list)` даёт message «[object Object]» —
// ровно это владелец увидел вместо отказа, нажав «Пересчитать только их»
// (05.09.2026). Ответ разбирают, зная, что он может быть не тем, чего ждали:
// то же правило, из-за которого здесь вообще читается текст, а не `r.json()`.
function askWhy(d,status){
 const detail=d&&d.detail;
 if(typeof detail==='string'&&detail)return detail;
 if(Array.isArray(detail)&&detail.length){
  const said=detail.map(one=>{
   const where=Array.isArray(one&&one.loc)?one.loc.filter(v=>v!=='body').join('.'):'';
   const msg=String((one&&(one.msg||one.message))||'').trim();
   return (where?where+': ':'')+(msg||'значение не принято');
  });
  return `Запрос отклонён проверкой (код ${status}). ${said.slice(0,3).join('; ')}`;
 }
 if(detail&&typeof detail==='object'){
  const msg=String(detail.msg||detail.message||detail.reason||'').trim();
  if(msg)return msg;
 }
 return (d&&d.error)||`Запрос отклонён (код ${status})`;
}
async function askJson(url, init){
 // Ответ бывает не JSON: 502 и 504 приходят HTML-страницей шлюза, и слепой
 // `r.json()` роняет разбор. Safari говорит на это «The string did not match
 // the expected pattern» — ровно эту фразу владелец увидел вместо каталога
 // торгов (27.08.2026). Разбирать вслепую значит показать поломку разбора
 // вместо причины отказа.
 // Сессия входа едет заголовком: экономика каталога открывается тем же
 // решением доступа, что и расчёт, а запросы каталога — GET без тела.
 let sess='';try{sess=localStorage.getItem('developaid_web_session')||''}catch(_){}
 if(sess){init=Object.assign({},init||{});init.headers=Object.assign({},init.headers||{},{'X-Developaid-Session':sess})}
 const r=await fetch(url, init);
 const raw=await r.text();
 let d=null;
 try{ d=JSON.parse(raw) }
 catch(_){
  const head=raw.replace(/<[^>]*>/g,' ').replace(/\s+/g,' ').trim().slice(0,180);
  const why=r.status===504?'шлюз не дождался ответа'
   :r.status===502?'сервер не ответил шлюзу'
   :r.status>=500?'сервер ответил ошибкой'
   :'ответ не разобран';
  // Раньше здесь стояло «Каталог не получен» — сообщение, написанное для
  // каталога и показанное всем: на кнопке публикаций оно называло чужую беду.
  const err=new Error(`Ответ не разобран: ${why} (код ${r.status}).`+(head?' '+head:''));
  err.status=r.status; err.notJson=true; throw err;
 }
 if(!r.ok){
  const err=new Error(askWhy(d,r.status));
  err.status=r.status; err.body=d; throw err;
 }
 return d;
}
async function discover(){if(state.finished.on)loadFinished();const btn=$('refresh');btn.disabled=true;btn.innerHTML='<span class="spinner"></span>Читаю ЭТП';$('tableEmpty').style.display='grid';$('tableEmpty').textContent='Получаю публичный каталог официальной площадки…';try{const qs=new URLSearchParams({source:$('source').value,include_noise:$('noise').value==='1'?'true':'false'});const d=await askJson('/auctions/discover?'+qs);state.catalogueRequest=String(qs);state.lots=d.lots||[];checkOfferTimes(true);state.coverage=d.coverage||[];state.quality=d.quality||{};state.krtReconciliation=d.krt_reconciliation||null;renderKrtReconciliation();renderCoverage();filter();loadKrtTenders();if(!state.lots.length){$('tableEmpty').textContent='Подтверждённых текущих лотов не найдено. Воронка источников показана выше.'}}catch(e){const qs=new URLSearchParams({source:$('source').value,include_noise:$('noise').value==='1'?'true':'false'});state.lots=state.catalogueRequest===String(qs)?state.lots.map(r=>({...r,verification_state:'stale',main_selection:false,status:'Актуальность не подтверждена'})):[];checkOfferTimes(true);state.coverage=[{source:$('source').value,reason:'Сбор не выполнен; сохранённые лоты не подтверждены'}];state.quality={};state.krtReconciliation={error:'Сбор не выполнен: '+String(e.message||e)};renderKrtReconciliation();renderCoverage();filter();loadKrtTenders();if(!state.lots.length){$('tableEmpty').style.display='grid';$('tableEmpty').textContent=String(e.message||e)}}finally{btn.disabled=false;btn.textContent='Обновить'}}
async function ingest(){const l=state.selected;if(!l)return;const b=$('ingestBtn'),status=$('detailStatus');b.disabled=true;b.innerHTML='<span class="spinner"></span>Разбираю';status.textContent=l.lot_kind==='krt'?'Читаю карточку и официальные документы КРТ…':'Повторно сверяю официальную карточку…';try{const d=await askJson('/auctions/ingest',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({url:l.source.lot_url,source_platform:l.source.platform,external_lot_id:l.source.external_lot_id,lot_kind:l.lot_kind,enrich_krt_documents:true,include_raw:false})});
 if(state.selected!==l)return;
 // Перед handoff в ГлавАПУ оставляем только земельные КН. КН здания —
 // отдельный объект ЕГРН, его площадь никогда не является площадью участка.
 // Проверяем связь через тот же НСПД-контур, который уже показан в карточке.
 const cads=(d.lot&&d.lot.cadastral_numbers)||l.cadastral_numbers||[];
 // КРТ здесь был исключением, и зря: в его извещении КН зданий больше всего —
 // их сносят, и они перечислены поимённо. Передача их «участками» заставляет
 // калькулятор принять площадь дома за площадь территории.
 if(cads.length){try{const ctx=await askJson('/land/lot-context',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({cadastral_numbers:cads})});const land=(ctx.land_parcels||[]).map(x=>x.cadastral_number).filter(Boolean);if(land.length){d.project_preset.project.cadastral_numbers=land;d.project_preset.project.cadastral_numbers_input=land.join(', ');d.project_preset.land.cadastral_numbers=land;d.project_preset.land.cadastral_numbers_csv=land.join(', ');d.project_preset.project.cadastral_import.mode=land.length>1?'bulk':'single';d.project_preset.project.cadastral_import.note+=' В КН для расчёта включены только земельные участки; здания/ОКС исключены.';d.developaid_seed.site.cadastral_numbers=land;l._landCadastralNumbers=land}}catch(_){/* карточка остаётся доступной; ручная проверка НСПД не блокирует разбор */}}
 if(state.selected!==l)return;
 state.ingested=d;renderAnalysis(d);renderEgrn()}catch(e){status.className='notice warn';status.textContent=String(e.message||e)}finally{b.disabled=false;b.textContent='Разобрать заново'}}
// Три ответа о вложении, и слить их нельзя: прочитано, площадка не отдала (с
// причиной), не спрашивали намеренно. Считает их сервер рядом с самими
// вложениями (`documents_summary`), страница печатает — второй счёт тех же
// вложений однажды разошёлся бы с первым, и оба выглядели бы верными.
//
// «Документов 26» отвечало не на тот вопрос: четыре из них площадка не
// отдала, и на экране это было неотличимо от разобранных (лот 33444,
// 13.09.2026).
function docsRead(v,total){
 if(!v)return String(total||0);
 const bits=[`прочитано ${v.read} из ${v.total}`];
 const sides=docsRefusalSides(v.refused);
 if(sides.theirs.length)bits.push(`площадка не отдала ${sides.theirs.length}`);
 if(sides.ours.length)bits.push(`мы не прочитали ${sides.ours.length}`);
 const skipped=(v.skipped||[]).length;
 if(skipped)bits.push(`не спрашивали ${skipped}`);
 if(v.from_store)bits.push(`со склада ${v.from_store}`);
 return bits.join(' · ');
}
function docsRefusalKind(k){
 return k==='auth_required'?'нужен вход на ЭТП'
  :k==='temporary'?'площадка отказала временно'
  :'мы не прочитали: скан или картинки';
}
// Чей это пробел — считается ОДИН раз, и читают этот ответ все, кто про
// отказы говорит. Виды разведены давно, а заголовок над ними утверждал
// «Площадка не отдала N» про все три разом: на МКАД, 41 км площадка отдала
// все 27 вложений, а три не прочитали мы — два скана PDF и архив со
// скриншотами. Наш пробел, приписанный источнику, выглядит на экране ровно
// так же уверенно, как его настоящий отказ.
function docsRefusalSides(rows){
 const theirs=[],ours=[];
 (rows||[]).forEach(r=>{(r&&r.kind==='extraction_error'?ours:theirs).push(r);});
 return {theirs:theirs,ours:ours};
}
// Причина стоит у самого числа, а не в журнале: отказ, ушедший только в raw,
// это отказ, которого на экране нет. И «спросим снова» говорится вслух —
// иначе неотданное вложение читается как окончательный ответ площадки, хотя
// прочитанное уже лежит на складе и заново поедет только оно.
function docsRefusalNote(v){
 if(!v)return '';
 const rows=v.refused||[],skipped=v.skipped||[],again=(v.ask_again||[]).length;
 if(!rows.length&&!skipped.length)return '';
 const parts=[];
 const sides=docsRefusalSides(rows);
 const list=(items)=>items.slice(0,8).map(r=>`${esc(r.document||r.url||'вложение')} — ${esc(docsRefusalKind(r.kind))}`).join('; ')
  +(items.length>8?` и ещё ${items.length-8}`:'');
 if(sides.theirs.length)parts.push(`<div><b>Площадка не отдала ${sides.theirs.length}:</b> `+list(sides.theirs)+'</div>');
 // Заново качать нечего: байты уже на складе, и до починки читателя ответ
 // будет тот же — поэтому здесь не обещается «спросим снова».
 if(sides.ours.length)parts.push(`<div><b>Мы не прочитали ${sides.ours.length}:</b> `+list(sides.ours)
  +'. Это наш пробел: вложения отданы, заново качать нечего — нужен читатель.</div>');
 if(again)parts.push(`<div>Спросим снова при следующем разборе: ${again}. Прочитанное лежит на складе — заново поедет только неотданное.</div>`);
 if(skipped.length)parts.push(`<div>Не спрашивали намеренно: `
  +skipped.slice(0,4).map(r=>`${esc(r.document||'вложение')} — ${esc(r.why||'')}`).join('; ')+'</div>');
 return `<div class="notice warn">${parts.join('')}</div>`;
}
function renderAnalysis(d){const s=d.screening||{},l=d.lot||{},a=$('analysis'),status=$('detailStatus');if(s.krt_auth_required){status.className='notice warn';status.textContent='Часть документации требует входа на ЭТП. Лот сохранён, но DevelopAid не считает закрытые документы отсутствующими.'}else if(s.krt_documents_complete===true){status.className='notice';status.textContent='Официальные документы КРТ разобраны без пропусков, обнаруженных загрузчиком.'}else{status.className='notice';status.textContent='Карточка ЭТП сверена. Для обычной земли следующий слой — кадастр/градпроверка DevelopAid.'}
 const program=l.krt_program||[],obs=l.obligations||[],docs=l.documents||[],px=s.platon_explanation||{};
 a.innerHTML=`<div class="section"><h3>Оценка Платона: ${esc(px.rating||s.rating||'—')}</h3><div class="notice"><b>Почему здесь:</b> ${esc(px.why_here||s.why_here||'—')}</div><div class="items">${(px.concerns||[]).map(x=>`<div class="item"><b>Что настораживает</b>${esc(x)}</div>`).join('')}${(px.verify_before_calculation||[]).map(x=>`<div class="item"><b>Что проверить до расчёта</b>${esc(x)}</div>`).join('')}</div></div><div class="section"><h3>Готовность к DevelopAid</h3><div class="kv"><div>Структура сделки</div><div>${esc(kindLabel(s.legal_structure))}</div><div>Требует условий КРТ</div><div>${s.requires_krt_terms?'да':'нет'}</div><div>Вложений</div><div>${docsRead(s.documents,docs.length)}</div><div>Программа КРТ</div><div>${program.length}</div><div>Обязательств</div><div>${obs.length}</div></div>${docsRefusalNote(s.documents)}</div>${program.length?`<div class="section"><h3>Программа застройки из документов</h3><div class="items">${program.slice(0,12).map(x=>`<div class="item"><b>${esc(x.category)} · ${esc(x.area_sqm?fmtArea(x.area_sqm):x.quantity?x.quantity+' '+(x.unit||''):'')}</b>${esc(x.title)}<div class="source">${esc(x.provenance?.source_document||'')}</div></div>`).join('')}</div></div>`:''}${obs.length?`<div class="section"><h3>Обязательства инвестора</h3><div class="items">${obs.slice(0,12).map(x=>`<div class="item"><b>${esc(x.category)}${x.quantity?' · '+x.quantity+' '+(x.unit||''):''}</b>${esc(x.title)}<div class="source">${esc(x.provenance?.source_document||'')}</div></div>`).join('')}</div></div>`:''}<div class="actions"><button id="copySeed">Скопировать seed</button><button id="modelBtn" ${s.ready_for_financial_model?'':'disabled'}>Подготовить в DevelopAid</button></div><div id="modelNote" class="notice">Handoff использует штатный project-preset import; отдельный расчётный движок для торгов не создаётся.</div>`;
 $('copySeed').onclick=async()=>{await navigator.clipboard.writeText(JSON.stringify(d.developaid_seed,null,2));$('copySeed').textContent='Скопировано'};$('modelBtn').onclick=()=>{const note=$('modelNote');note.textContent='Project-preset handoff подключается следующим слоем: цена лота → цена входа, КРТ-ТЭП → planning, обязательства → отдельные cost/constraint lines.'}
}
function switchTab(showKrt){['auctionFilters','auctionFilterNote','auctionStats','coverage','krtReconciliation','auctionViewSwitch'].forEach(id=>$(id).classList.toggle('hidden',showKrt));state.krtTab=!!showKrt;applyAuctionView();$('krtPanel').classList.toggle('hidden',!showKrt);$('tabAuctions').classList.toggle('active',!showKrt);$('tabKrt').classList.toggle('active',showKrt);renderAskContext();if(showKrt&&!state.krt.length)loadKrt()}
// Кнопка «Обновить каталог» до 04.09.2026 не читала источник вовсе: снимок
// живёт сутки, и обход начинался только у ПРОСРОЧЕННОГО — страница
// перерисовывала тот же файл. Опубликованный вчера проект решения ждал ночного
// обхода, а на экране это выглядело как «в источнике его нет» («Так я жал
// обновить, значит вручную не обновляется каталог?» — владелец, 04.09.2026).
// Нажатая рука значит обход обеих половин экрана: каталога и решений mos.ru.
async function loadKrt(force){const b=$('krtRefresh');b.disabled=true;b.innerHTML='<span class="spinner"></span>Читаю krt.mos.ru';try{if(force)state.krtDecisionsLoaded=false;const d=await askJson('/auctions/krt'+(force?'?refresh=true':''),{cache:'no-store'});state.krtTenderSeq=(state.krtTenderSeq||0)+1;state.krtTendersAuthoritative=false;state.krt=d.projects||[];state.krtNew=Number(d.new_count||0);state.krtNewDays=Number(d.new_for_days||30);state.krtUnparsed=d.unparsed||[];state.krtCardsState=d.cards_state||null;state.krtSnapshot={at:Number(d.retrieved_at||0),ttl:Number(d.ttl_seconds||0),refreshing:!!d.refreshing,decisionsRefreshing:!!d.decisions_refreshing,complete:d.complete!==false};state.krtSecondPublications=Number(d.second_publications||0);populateKrtOkrugs();$('krtEmpty').textContent=state.krt.length?'':'Официальный каталог обновляется в фоне. Первые проекты появятся автоматически.';filterKrt();renderKrtSnapshotNote();renderKrtNewNote();renderKrtUnparsedNote();renderKrtCardsNote();loadKrtDecisions();loadKrtTenders();
// Обход идёт фоном, и его конец виден только доспросом: без этого нажавший
// кнопку человек видит прежний список и решает, что обновление не работает.
const busy=(!d.complete)||d.refreshing||d.decisions_refreshing;if(busy&&state.krtPolls<18){state.krtPolls++;clearTimeout(state.krtTimer);state.krtTimer=setTimeout(()=>loadKrt(false),10000)}else state.krtPolls=0}catch(e){$('krtEmpty').style.display='grid';$('krtEmpty').textContent=String(e.message||e)}finally{b.disabled=false;b.textContent='Обновить каталог'}}
// Когда снят снимок — часть ответа. Без даты «263 площадки» читается как
// ответ города сию секунду, хотя снимку могут быть сутки, и новой площадки в
// нём нет по построению.
function renderKrtSnapshotNote(){
 const box=$('krtSnapshot'), st=state.krtSnapshot;
 if(!box)return;
 if(!st){box.textContent='';return}
 const bits=[];
 if(KRT_EARLY_ONLY)bits.push('Ранние проекты: ещё не опубликованы городом; оцениваются тем же рынком, моделью и рейтингом, что планируемые КРТ');
 bits.push(st.at?`Снимок каталога: ${krtWhenExact(st.at)}`:'Снимок каталога ещё не снят');
 if(st.at&&st.ttl)bits.push(`обход раз в ${Math.round(st.ttl/3600)} ч`);
 if(!st.complete)bits.push('выдача дочитана не до конца');
 if(st.refreshing)bits.push('идёт обход каталога');
 if(st.decisionsRefreshing)bits.push('идут решения mos.ru');
 const d=state.krtDecisionsAt||0;
 if(d)bits.push(`снимок решений: ${krtWhenExact(d)}`);
 // Схлопнутое называется числом: молча убранная строка читается как пропавшая
 // площадка. Один и тот же проект решения город публикует и в разделе ДГИ, и
 // в разделе ДИПП — на снимке прода это 38 строк из 298.
 const twice=Number(state.krtSecondPublications||0);
 if(twice)bits.push(`убрано вторых публикаций одного документа: ${twice}`);
 box.textContent=bits.join(' · ')+'. Кнопка «Обновить каталог» читает оба источника заново.';
}
function updateKrtOkrugLabel(){const values=KRT_OKRUGS.filter(x=>state.krtOkrugs.has(x)),button=$('krtOkrugToggle');button.textContent=!values.length?'Все округа':values.length<=3?values.join(', '):`${values.slice(0,2).join(', ')} +${values.length-2}`;button.title=values.length?values.join(', '):'Все округа';$('krtOkrugClear').disabled=!values.length}
function populateKrtOkrugs(){const values=KRT_OKRUGS,options=$('krtOkrugOptions');options.innerHTML='';values.forEach(value=>{const label=document.createElement('label'),input=document.createElement('input'),text=document.createElement('span');label.className='multi-option';input.type='checkbox';input.value=value;input.checked=state.krtOkrugs.has(value);text.textContent=value;input.onchange=()=>{input.checked?state.krtOkrugs.add(value):state.krtOkrugs.delete(value);updateKrtOkrugLabel();filterKrt()};label.append(input,text);options.appendChild(label)});updateKrtOkrugLabel()}

// Якоря шкалы сняты с самого каталога (263 площадки, 01.09.2026): жильё
// 20 600 / 95 550 / 399 180 м² — десятый процентиль, медиана, девяностый;
// деловое 4 944 / 45 225 / 187 340. Прежняя шкала была сложена из постоянных
// прибавок — «профиль +30», «полнота ТЭП ×3», «масштаб +5», — и на живом
// каталоге давала 62% «Высокого» при медиане 92 и двадцати площадках ровно по
// сто: «этот фильтр туфта, они ничего не дают» (владелец, 01.09.2026). Балл,
// который не различает, — не балл.
// Третья шкала — на весь объём застройки: у площадки, где город не разложил
// СПП по назначениям, известен только он. Якоря сняты с самого каталога
// тем же способом, что и остальные: десятый и девяностый процентили по
// 263 строкам с названным объёмом (04.09.2026).
// Четвёртая и пятая шкалы — на те величины, которые называет ПРОЕКТ
// РЕШЕНИЯ, когда СПП по назначениям в нём нет: площадь квартир и нежилая
// наземная. Мерить их шкалой жилья или делового объёма нельзя — это
// другие базы; якоря сняты с самого каталога тем же способом, что и
// прежние три: десятый и девяностый процентили по 51 и 114 строкам с
// названной величиной (замер прода 08.09.2026).
const KRT_SCALE={housing:[20600,399180],business:[4944,187340],total:[18826,437392],flats:[9750,98980],ground:[1365,122819]};
// Логарифм, а не доля от максимума: двухмиллионный проект иначе забирает всю
// шкалу, и весь остальной каталог жмётся к нулю.
function krtVolumeShare(value,[low,high]){
 const v=Number(value)||0;
 if(v<=0)return null;
 if(v<=low)return 0;
 return Math.max(0,Math.min(1,Math.log(v/low)/Math.log(high/low)));
}
// Под какую задачу считать балл, говорит общий фильтр «Назначение»: отдельный
// список «Ищем: …» дублировал его и «Статус» (владелец, 01.09.2026: «убери
// этот фильтр, он дублирует другие — про статус и про назначение»). Два
// органа управления на один вопрос однажды разойдутся, и оба будут выглядеть
// верными. Ничего не выбрано — меряем жильём: это и был прежний смысл.
function krtTaskProfile(){
 // Ось стала флажковой: «деловым» балл меряется, когда выбрано ТОЛЬКО деловое
 // назначение. Выбрано вместе с жильём — меряем жильём: смешать две меры в
 // одном балле значит завести третью, не сравнимую ни с чем.
 const chosen=state.krtPick&&state.krtPick.purpose;
 return chosen&&chosen.size===1&&chosen.has('business')?'business':'housing';
}
function krtFit(x){
 const profile=krtTaskProfile();
 const total=krtNumber(x,'total_gfa_sqm')||0, housing=krtNumber(x,'housing_gfa_sqm')||0;
 const business=krtNumber(x,'business_gfa_sqm')||0, area=krtNumber(x,'area_ha')||0;
 const jobs=krtNumber(x,'jobs')||0;
 const reasons=[], checks=[];
 // Балл меряется тем объёмом, который у площадки ЕСТЬ. Прежде мерой всегда
 // было жильё (или деловое, если так выбрана задача), и площадка без жилья
 // получала «ТЭП не указан» — при названном в источнике объёме: на проде это
 // 406 строк из 580, то есть каталог встречал человека прочерками (владелец,
 // 04.09.2026: «мне надо чтобы каталог для тех кто зашел впервые уже был готов
 // и с баллами»). Порядок: жильё → деловое → весь объём застройки. Чем
 // измерено — часть ответа, поэтому мера называется в подписи и в карточке:
 // балл по жилью и балл по общему объёму — разные утверждения.
 let wanted=profile==='business'?business:housing;
 let scale=profile==='business'?KRT_SCALE.business:KRT_SCALE.housing;
 let what=profile==='business'?'деловой объём':'жильё';
 // Доля под задачу считается только там, где город разложил СПП по
 // назначениям. Мерить долю общего объёма в общем объёме бессмысленно — она
 // единица у всех, и сорок баллов достались бы каждому даром.
 let shareable=true;
 if(!(wanted>0)){
  const other=profile==='business'?housing:business;
  if(other>0){
   wanted=other;
   scale=profile==='business'?KRT_SCALE.housing:KRT_SCALE.business;
   what=profile==='business'?'жильё':'деловой объём';
  }else if(total>0){
   wanted=total; scale=KRT_SCALE.total; what='объём застройки'; shareable=false;
  }else{
   // Последняя ступень — то, что называет сам проект решения. У 18 строк из
   // 598 (замер прода 08.09.2026) это единственная названная величина, а балл
   // писал им «ТЭП не указан» при числах, которые карточка печатает двумя
   // блоками ниже («как это нет данных и сразу есть?», владелец, 08.09.2026).
   // Порядок — по задаче: жилищной ближе площадь квартир, деловой — нежилая
   // наземная. Доля под задачу не считается: обе величины не части общего
   // объёма, и делить их на него значит завести третье число.
   const flats=krtNumber(x,'flats_sqm')||0, ground=krtNumber(x,'nonresidential_ground_sqm')||0;
   const steps=profile==='business'
    ?[[ground,KRT_SCALE.ground,'нежилая наземная площадь'],[flats,KRT_SCALE.flats,'площадь квартир']]
    :[[flats,KRT_SCALE.flats,'площадь квартир'],[ground,KRT_SCALE.ground,'нежилая наземная площадь']];
   const step=steps.find(one=>one[0]>0);
   if(step){ wanted=step[0]; scale=step[1]; what=step[2]; shareable=false }
  }
 }
 // Объём под задачу — шестьдесят баллов, доля под задачу — сорок. Больше в
 // ТЭП каталога ничего и нет: округ, статус и площадь про потенциал не
 // говорят, а статус к тому же уже стоит отдельным снижением.
 const volume=krtVolumeShare(wanted,scale);
 const share=(shareable&&total>0&&wanted>0)?wanted/total:null;
 let score=0;
 if(volume===null){
  // Неизвестный объём — это «не знаем», а не ноль: такая площадка не может
  // быть «Высокой», и причина названа.
  checks.push(what+' в каталоге не указан — потенциал считать не из чего');
 }else{
  score+=60*volume;
  reasons.push(what+' '+fmtArea(wanted));
 }
 if(share===null){
  if(!total)checks.push('общий объём застройки не указан');
  else if(!shareable)checks.push('город не разложил объём по назначениям — '
   +'балл посчитан по всей застройке, доля под задачу в него не вошла');
 }else{
  score+=40*share;
  reasons.push(what+' — '+Math.round(share*100)+'% общего объёма');
 }
 // Профиль «готовое к старту» смотрит на то же жильё, но у планируемой
 // площадки оно ещё продаётся, а у той, что в реализации, инвестор уже есть.
 // Это не прибавка, а отсечка: снижение за «войти нельзя» стоит отдельно.
 if(profile==='housing_ready'&&String(x.status||'').toLowerCase().includes('реализац'))
  checks.push('инвестор определён — войти нельзя');
 if(profile==='business'&&jobs>0)reasons.push('рабочих мест '+jobs);
 if(area>40)checks.push('крупная территория требует поэтапной проверки');
 if(volume===null)score=Math.min(score,45);
 score=Math.max(0,Math.min(100,Math.round(score)));
 // Ни объёма под задачу, ни общего объёма — потенциал не «низкий», а
 // непосчитанный: ноль в колонке читается как «не оценивали», и подпись
 // обязана сказать это словами, а не красить строку в «Низкое».
 const known=volume!==null||share!==null;
 const tone=!known?'':score>=75?'ok':score>=50?'warn':'bad';
 const label=!known?'ТЭП не указан':score>=75?'Высокое':score>=50?'Среднее':'Низкое';
 // Чем измерено — часть ответа: «65 по жилью» и «65 по всей застройке» —
 // разные утверждения об одной площадке.
 return{score,tone,label,known,measure:what,
        reasons:reasons.slice(0,4),checks:checks.slice(0,3)};
}
// Балл площадки: потенциал по ТЭП, из которого маркетинг и движок ВЫЧИТАЮТ.
// Прежде посчитанная модель балл не уточняла, а заменяла собой: в колонке
// вместо «87 · Высокое» появлялось «Модель · Не проходит», и сравнить две
// площадки между собой было уже нечем — у одной число, у другой фраза
// (владелец, 23.08.2026). Теперь число одно и всегда на месте.
//
// Направление одностороннее: расчёт может только снизить. ТЭП говорит, сколько
// здесь потенциально метров; экономика — сколько из них выживает. Поднимать
// балл за хорошую модель нельзя: она посчитана на предпосылках, а не на сметах,
// и «прибавка за уверенность» была бы прибавкой за нашу же догадку.
const KRT_PENALTIES=[
 {key:'llcr', field:'project_llcr_x', max:35, from:1.20, to:0.90, label:'LLCR проекта'},
 {key:'margin', field:'margin_pct', max:25, from:15, to:0, label:'маржинальность'},
 {key:'weakest', field:'weakest_phase_llcr_x', max:10, from:1.00, to:0.80,
  label:'слабейшая очередь'},
];
// Снижение за экономику меряется порогами БАНКА, а не процентилями каталога.
// Относительная шкала (десятый и девяностый процентили посчитанных строк,
// 02.09.2026) красила список в «Низкое» по построению: нулевая точка —
// девяностый процентиль, значит девять площадок из десяти снижены всегда,
// какой бы ни была их экономика; на проде 04.09.2026 «Низкое» стояло у 151
// посчитанной площадки из 155. И балл площадки менялся от того, что
// пересчитали соседей. Вопрос владельца — «хороший ли это КРТ», а не «в
// верхней ли он десятой части»: на него отвечают пороги банка — LLCR 1,20x
// и маржа 15% как цель, 0,90x и ноль как дно. Полимерная ул. с 1,29x и 21%
// не снижается вовсе; Варшавское ш., вл. 37 с 1,01x и 1% теряет четверть.
//
// И снижение одно, а не три: LLCR, маржа и слабейшая очередь — одно явление
// (экономика площадки на общих предпосылках), и сложенные они снимали 60–95%
// у площадки, которая на каждом из трёх лишь чуть ниже цели. Берётся самое
// большое из трёх, остальные два названы в его подписи.
// Чьё это КРТ и не занято ли оно. Читается из проекта решения и карточки —
// разбор на сервере, здесь только показ. Признак приходит вместе с цитатой:
// список слов это поиск, а не утверждение, и «не найдено» это не «нет».
// Воронка КРТ: на каком шаге площадка. Город публикует одно и то же в четырёх
// местах и в разное время, и ГИС Торги — САМОЕ ПОЗДНЕЕ из них: пока лот там
// появится, площадка уже месяцами живёт на mos.ru и krt.mos.ru (владелец,
// 31.08.2026). Шаг считается один раз здесь, и каждый ответ носит своё
// основание: «не знаем» — такой же ответ, как остальные, и выглядит он иначе,
// чем «шага не было».
const KRT_STAGES=[
 {key:'taken',   name:'Занята',             tone:'warn'},
 {key:'bidding', name:'Идёт аукцион',       tone:'ok'},
 {key:'auction', name:'Лот опубликован',    tone:'ok'},
 {key:'upcoming',name:'Объявлено о торгах', tone:'ok'},
 {key:'decision',name:'Проект решения о КРТ', tone:''},
 {key:'early',   name:'Ранний сигнал',      tone:''},
 {key:'unknown', name:'Шаг не определён',   tone:''},
];
// Живой лот на площадку: город выставил право на договор о КРТ, приём заявок
// открыт. Это официальный акт, и он сильнее публикации: пока право на торгах,
// оператора у площадки нет — иначе торговать было бы нечем.
// Лоты площадки — ОДИН ответ на всю страницу. Связку считает сервер, и он же
// её теперь помнит: прежде она жила в памяти вкладки и требовала, чтобы в этой
// же вкладке успели открыть соседнюю «Торги». Не открыли — плашки «торги» нет,
// а правило «живой лот сильнее публикации» не срабатывает вовсе, и на площадке
// с идущим аукционом остаётся застройщик из объявления о продаже соседнего
// дома (владелец, 04.09.2026). Свежий разбор сильнее запомненного, но своего
// второго ответа не заводит — тот же порядок, что у карточки города.
function krtLots(x){
 const fresh=(state.krtTenders||{})[x.slug];
 if(state.krtTendersAuthoritative)return fresh||[];
 return x.tender_lots||[];
}
// Живой лот — тот, у которого срок подачи ЕЩЁ НЕ ПРОШЁЛ. Пока лоты читались
// заново при каждом открытии, хватало наличия срока; у запомненного лота срок
// может быть вчерашним, и «идут торги» на нём — обещание вчерашнего дня.
/*__DEVELOPAID_LIVE_LOT__*/
/*__DEVELOPAID_KRT_TERM__*/
function krtLiveLot(x){return liveTenderLot(krtLots(x))}
function krtStage(x){
 const lots=krtLots(x), press=state.krtPress[x.slug]||null;
 const intent=krtIntent(x), status=String(x.status||'').toLowerCase();
 const why=[];
 // Заявочная кампания видна сроком подачи: лот с открытым приёмом — это уже
 // не «опубликован», а «идёт». И он сильнее «занятости» из публикаций:
 // Варшавское ш., вл. 37 стояло «Занята» с оператором из статьи при живом
 // лоте на torgi.gov.ru с приёмом заявок до 21.09 (владелец, 02.09.2026:
 // «Там торги идут, ты сам нашёл их»). Статус каталога «В реализации» —
 // слово города, его лот не отменяет: противоречие называется, а не решается.
 // Живым лот делает СРОК, а не наличие поля. Правило выведено 08.09.2026 и
 // закрыто было в `krtLiveLot` — а здесь осталось `lots.find(v=>v.deadline)`,
 // то есть запомненная связка с прошедшим сроком по-прежнему рисовала
 // «идёт аукцион». Правило, закрытое в одном месте, соседнее не защищает:
 // `krtLiveLot` звался из пяти мест и мимо того единственного, где решается
 // шаг воронки.
 const open=krtLiveLot(x);
 if(open&&!status.includes('реализац')){
  why.push('лот на торгах, заявки до '+open.deadline);
  if(intent&&intent.taken)why.push('публикация называет оператора, но право на договор ещё на торгах — торги сильнее');
  return {key:'bidding',why};
 }
 if(status.includes('реализац')||(intent&&intent.taken)){
  why.push(status.includes('реализац')?'статус каталога «В реализации»'
   :((intent.operator_name||(intent.operator||[]).length)?'оператор назван в источнике'
     :'в источнике: договор о КРТ уже заключён'));
  if(open)why.push('при этом лот на торгах, заявки до '+open.deadline+' — источники противоречат друг другу');
  return {key:'taken',why};
 }
 if(lots.length){
  // Лот есть, а живого приёма заявок нет: это «торги были», а не «идут».
  // Срок называется — без него строка неотличима от лота без срока вовсе.
  const past=lots.find(v=>v.verification_state==='verified'&&v.last_verified_at&&Date.parse(v.deadline_iso||'')<Date.now());
  const verified=lots.some(v=>v.verification_state==='verified'&&v.last_verified_at);
  const known=lots.some(v=>['verified','stale'].includes(v.verification_state)&&v.last_verified_at);
  why.push(past?('лот на торгах опубликован, приём заявок закончился '+past.deadline)
    :verified?'лот опубликован, срок подачи заявок не подтверждён':'ранее найдена связка, актуальность торгов не подтверждена');
  if(known)return {key:'auction',why};
 }
 const auto=krtCityOrder(x);
 if(auto){
  why.push('распоряжение '+krtOrderName(auto)+(auto.published_at?' от '+krtCityDay(auto.published_at):'')
    +' — адрес распознан в самом документе');
  return {key:'upcoming',why};
 }
 const mark=state.krtTenderLinks[x.slug];
 if(krtMarked(mark)){
  // Отметка человека, открывшего распоряжение. Машине привязать нечем: адреса
  // в распоряжении нет, PDF — скан.
  why.push('отмечено вручную: распоряжение '+krtOrderName(mark)+(mark.published_at?' от '+krtCityDay(mark.published_at):''));
  return {key:'upcoming',why};
 }
 if(status.includes('торг')){why.push('статус каталога «'+esc(x.status)+'»');return {key:'upcoming',why}}
 if(press&&(press.operator_pending||[]).length){
  why.push('в публикации: право выставят на торги');return {key:'upcoming',why};
 }
 if(intent&&intent.decision_read){why.push('прочитан проект решения о КРТ');return {key:'decision',why}}
 if(x.draft_decision_at){
  why.push('проект решения опубликован '+krtCityDay(x.draft_decision_at)
   +(x.no_card?' — карточки в каталоге города пока нет':' — площадка есть и в каталоге города'));
  return {key:'decision',why};
 }
 if(x.early_unpublished){
  why.push('ранний сигнал '+(x.signal_date||'без даты')+' · '+(x.source_label||'предварительный источник'));
  return {key:'early',why};
 }
 return {key:'unknown',why:why.length?why:['ни решения, ни лота не прочитано — это «не знаем», а не «ничего нет»']};
}
// Де-юре площадка остаётся «Планируемой» — это слово города, и трогать его
// нельзя (владелец, 01.09.2026: «планируемой площадка де-юре остаётся, но по
// шагу это уже занятый объект»). Статус отвечает на «начата ли стройка»;
// свободна ли она — вопрос наш, и ответ на него живёт в колонке «Шаг».
//
// Первая правка смешала оба в одной клетке: печатала слово города, а красила
// его нашим суждением. Так на экране выходит третий ответ, которого нет ни у
// кого. Колонка статуса поэтому нейтральна всегда — ни зелёного обещания
// «войти можно», ни нашего оранжевого.
// Полоса прокрутки над таблицей. Нижняя лежит под всеми строками, и чтобы
// дотянуться до неё на пятидесяти семи площадках, надо пролистать таблицу вниз
// и обратно (владелец, 01.09.2026: «скролл в КРТ можно сверху сделать? листать
// 57 лотов вниз тяжело»).
//
// Это зеркало настоящей полосы, а не вторая прокрутка: ширина берётся у самой
// таблицы, а положение синхронизируется в обе стороны. Флаг нужен потому, что
// присвоение scrollLeft само поднимает событие scroll — без него две полосы
// толкали бы друг друга по кругу.
function syncTopScroll(){
 const bar=document.getElementById('krtScrollTop');
 const wrap=document.getElementById('krtTableWrap');
 if(!bar||!wrap)return;
 const inner=bar.firstElementChild, table=wrap.querySelector('table');
 const width=table?table.scrollWidth:0;
 // Прокручивать нечего — полосы нет вовсе: пустая полоска над таблицей
 // читается как поломка вёрстки.
 bar.hidden=!(width>wrap.clientWidth+1);
 if(inner)inner.style.width=width+'px';
 if(bar.dataset.bound)return;
 bar.dataset.bound='1';
 // Круг обрывается сравнением, а не флагом: присвоение scrollLeft само поднимает
 // событие scroll, и одноразовый флаг съедал бы следующее НАСТОЯЩЕЕ движение —
 // полоса переставала отвечать через раз.
 const tie=(from,to)=>from.addEventListener('scroll',()=>{
  if(to.scrollLeft!==from.scrollLeft)to.scrollLeft=from.scrollLeft;
 });
 tie(bar,wrap); tie(wrap,bar);
 window.addEventListener('resize',syncTopScroll);
}
// Вид статуса объявляет СЕРВЕР — `status_kind`. Здесь только запасной путь для
// снимка, снятого прежней версией: выводить вид из слова второй раз значит
// завести второй ответ на тот же вопрос, а он расходится молча.
const KRT_STATUS_KINDS={planned:'Планируемый',running:'В реализации',
 draft:'Проект решения',unparsed:'Карточка не разобрана'};
// Откуда цифры строки. Три ответа, и они разные: каталог города, само
// решение, и «решение ещё не прочитано» — последнее НАШ пробел, а не молчание
// документа. Пустая колонка без этой подписи читается как «в решении цифр
// нет».
// Карточка, чей разбор съехал на поле. Значения там сдвинуты на колонку:
// округом становится статус, статусом хвост адреса, площадью в гектарах —
// метры (26 500 «га» у Мусоргского, снимок прода 04.09.2026). Показывать их
// как разобранные нельзя: съехавшее число выглядит ровно как настоящее.
function krtBroken(x){return !!x.parse_problem}
// Величина съехавшей строки не существует — ни в ячейке, ни в сортировке, ни в
// балле. Прятать её только в ячейке мало: по ней всё равно сортировали, и
// «26 500 га» вставали первой строкой при сортировке по площади, а балл
// считался по чужому объёму. Один ответ на «известна ли величина».
function krtNumber(x,key){
 if(krtBroken(x))return null;
 const raw=x[key];
 // Пропуск — не ноль: `Number(null)` равен нулю и проходит `Number.isFinite`.
 // Различать их стало обязательно с тех пор, как ТЭП приходит из решения: у
 // КРТ под улично-дорожную сеть предельная СПП РАВНА нулю, и это ответ города
 // («строить нельзя»), а не наше незнание.
 if(raw===null||raw===undefined||raw==='')return null;
 const value=Number(raw);
 return Number.isFinite(value)?value:null;
}
function krtBrokenModelNote(x){
 // Экономика съехавшей карточки — это не «пока не считали», а «посчитано не по
 // тем числам»: на «ул. Мусоргского» площадь участка стояла 26 500 «га», и
 // модель выдала на них LLCR 1,10x, маржу 8,7% и балл 55. Прежде посчитанное
 // остаётся в файле до следующего прогона, поэтому блок называет причину, а не
 // рисует числа: правдоподобный вердикт хуже отсутствующего, отличить его на
 // экране не от чего.
 return `<div class="section"><h3>Что это даёт</h3><div class="notice warn">Модель по этой площадке не считается: карточка каталога разобрана со сдвигом — ${esc(x.parse_problem||'значения съехали на поле')}. Числа стоят не в своих колонках, и посчитанное на них не показывается.</div></div>`;
}
function krtUnparsedCell(x){
 return `<span class="source" title="${esc('Карточка каталога разобрана со сдвигом: '+(x.parse_problem||'значения съехали на поле'))}">не разобрано</span>`;
}
function krtTepSourceNote(x){
 if(x&&x.early_unpublished)return 'ТЭП — из раннего сигнала '+(x.source_label||'предварительного источника')+'; неназванные величины остаются неизвестными';
 if(!x.no_card)return 'ТЭП — из карточки каталога krt.mos.ru';
 if(x.tep_source==='decision')
  return 'ТЭП — из самого проекта решения на mos.ru: предельные параметры документа, а не карточка каталога';
 if(x.tep_source==='decision_silent')
  return 'проект решения прочитан, предельных параметров в нём не названо — это ответ документа, а не ноль';
 return 'проект решения ещё не прочитан — ТЭП не «нулевой», а неизвестный';
}
function krtStatusKind(x){
 if(x.status_kind)return x.status_kind;
 const word=String(x.status||'').toLowerCase();
 if(!word)return 'draft';
 if(word.includes('планируем'))return 'planned';
 if(word.includes('реализац'))return 'running';
 return 'unparsed';
}
// Слово статуса объявлено один раз: колонка его печатает, сортировка по нему
// сравнивает. Две копии разошлись бы молча — так и было.
function krtStatusWord(x){
 const kind=krtStatusKind(x);
 if(kind==='unparsed')return 'не разобрана';
 return String(kind==='draft'?'Проект решения':(x.status||KRT_STATUS_KINDS[kind]||''));
}
function krtStatusCell(x){
 const kind=krtStatusKind(x);
 // Съехавший разбор карточки не выдаём за статус: «влд. 13» в колонке
 // «Статус» выглядит ровно как слово города (три такие строки на проде,
 // 04.09.2026). Показывается то, что известно, а причина — в подсказке.
 if(kind==='unparsed')
  return `<span class="tag" title="${esc('Карточка каталога разобрана со сдвигом: '+(x.parse_problem||'значения съехали на поле')+'. Показывать съехавшее значение как статус нельзя')}">не разобрана</span>`;
 const label=esc(krtStatusWord(x)||'—');
 // Подсказка называет ТОТ источник, откуда взято слово: у площадки без
 // карточки статуса krt.mos.ru не существует, у неё есть только документ.
 const why=x&&x.early_unpublished
  ?'Ранний проект из предварительного списка владельца: город ещё не опубликовал его в каталоге КРТ. Для инвестиционной оценки обрабатывается как планируемая площадка.'
  :(x&&x.no_card
    ?'Стадия по документу: город опубликовал проект решения о КРТ для сбора мнений правообладателей — решения ещё нет. Карточки на krt.mos.ru у этой площадки нет. Занятость — в колонке «Шаг»'
    :'Статус krt.mos.ru, де-юре: отвечает на «начата ли стройка», а не на «свободна ли площадка». Занятость — в колонке «Шаг»');
 return `<span class="tag" title="${esc(why)}">${label}</span>`;
}
function krtStageCell(x){
 const stage=krtStage(x), meta=KRT_STAGES.find(s=>s.key===stage.key)||KRT_STAGES[5];
 const announced=krtAnnouncedEntryPriceText(x);
 return `<span class="tag ${meta.tone}" title="${esc(stage.why.join('; '))}">${esc(meta.name)}</span>`
   +(announced?' <div class="source">'+esc(announced)+'</div>':'');
}
function krtIntent(x){
 const rank=state.krtRank[x.slug]||{};
 const req=state.krtRequirements[x.slug]||rank.requirements||{};
 // У площадки без карточки требований нет вовсе — у неё есть только само
 // решение, и оно прочитано вместе с ТЭП тем же документом.
 let intent=req.intent||x.decision_intent||null;
 // Первым — официальный источник: карточка каталога называет застройщика и
 // реновацию сама, бесплатно и без поиска. В решении их нет (измерено на
 // восьми документах), и вывод «источники молчат» был про решение, а не про
 // карточку.
 //
 // Строка каталога несёт её сама (`x.card_facts`): прежде карточка читалась
 // ТОЛЬКО в платном прогоне, и до прогона у площадки с явным оператором в
 // колонке не стояло ничего — «мы не спрашивали» читалось как «оператора нет»
 // (владелец, 01.09.2026). Бесплатный источник не зависит от платного.
 const card=(state.krtCards||{})[x.slug]||x.card_facts||rank.card_facts||null;
 if(card&&card.available&&((card.developers||[]).length||card.renovation)){
  intent=Object.assign({probed:true,decision_read:false,kind:'',city_needs:[],
    operator:[],operator_name:'',taken:false}, intent||{});
  // Застройщик здания — не оператор КРТ. Имя застройщика показывается рядом
  // с названием площадки, но само по себе вход не закрывает.
  if(card.renovation)intent.city_needs=(intent.city_needs||[]).concat(
    card.renovation_quote||'карточка krt.mos.ru: Программа реновации');
 }
 // Публикации отвечают на те же два вопроса и отвечают чаще, чем документ.
 // Прочитанные, они входят в признак наравне с решением — иначе находка
 // видна на карточке и не влияет ни на фильтр, ни на балл.
 // Занятость приезжает прогоном в строке рейтинга и оседает там: платится она
 // один раз на площадку (владелец, 01.09.2026: «может, один раз провести
 // прогон как с моделью, а потом только по требованию?»). Нажатая кнопка
 // отвечает свежее и потому сильнее — но своего второго ответа не заводит.
 const press=state.krtPress[x.slug]||rank.press_facts;
 if(!press||!press.available)return intent;
 const merged=Object.assign({probed:true,decision_read:false,kind:'',city_needs:[],
   operator:[],operator_name:'',agreement:[],selling:[],taken:false}, intent||{});
 merged.city_needs=(merged.city_needs||[]).concat((press.city_needs||[]).map(v=>v.quote));
 merged.operator=(merged.operator||[]).concat(
   (press.operator_named||[]).concat(press.operator_appointed||[]).map(v=>v.quote));
 if(!merged.operator_name&&(press.operator_named||[]).length)
  merged.operator_name=press.operator_named[0].name||'';
 // Заключённый договор о КРТ занимает площадку так же, как названный оператор,
 // и статус каталога об этом молчит: «Планируемая» там значит «стройка не
 // начата». Так Маршала Воробьева, вл. 12 стояла зелёной «войти ещё можно»
 // при подписанном договоре с правообладателями (владелец, 01.09.2026).
 merged.agreement=(merged.agreement||[]).concat((press.agreement||[]).map(v=>v.quote));
 // На площадке уже продаётся ЖК — вход закрыт так же, как заключённым
 // договором, и это самый частый случай: канцелярских слов страница продаж не
 // знает, а «купить квартиру от застройщика» по нашему адресу знает.
 merged.selling=(merged.selling||[]).concat((press.selling_now||[]).map(v=>v.quote));
 merged.taken=!!(merged.operator_name||merged.operator.length
   ||merged.agreement.length||merged.selling.length);
 merged.probed=true;
 return merged;
}
// Число правила в его же единицах: LLCR в иксах, маржа в процентах. Подпись
// без единицы читается как другое число — то же правило, что у удельных.
// Объём городских нужд и его доля в жилье площадки. Считает не экран — доля
// это деление двух прочитанных чисел, и оба названы рядом с ней. Цена, по
// которой Фонд выкупает эти метры, нам неизвестна, поэтому в деньгах эффект не
// считается вовсе: посчитанный по выдуманной ставке, он выглядел бы измеренным.
function krtInt(v){return new Intl.NumberFormat('ru-RU').format(Math.round(Number(v)||0))}
function krtPct(v){return (Math.round(Number(v)*1000)/10).toString().replace('.',',')+'%'}
function krtRenovation(x,rank){
 // Запасной путь обязателен: скрининг кладёт долю в строку рейтинга, и без
 // него признак виден только тому, кто нажал кнопку в этой вкладке —
 // посчитанное на сервере становится неотличимо от непосчитанного.
 const req=(state.krtRequirements||{})[x.slug]||(rank||{}).requirements||{};
 const row=(rank||{}).renovation||{};
 const said=req.renovation||{};
 const area=Number(said.area_sqm||row.spp_sqm||0);
 const housing=Number(x.housing_gfa_sqm||(rank||{}).housing_gfa_sqm||0);
 const share=(area>0&&housing>0)?Math.min(1,area/housing):null;
 // Решение прочитано — это отдельный вопрос от «объём назван». Пока их не
 // различали, строка рейтинга, посчитанная до появления разбора объёма, давала
 // «в документе сказано о городских нуждах, объём не назван» на решении, где
 // он назван прямо: 15 100 м² из 150 940 на Задонском проезде. Наш пробел
 // чтения, выданный за молчание документа, — то же самое, что пустой ответ
 // НСПД, показанный как отсутствие ограничений.
 const read=(said.basis&&said.basis!=='not_read')||Number(row.spp_sqm||0)>0
  ||said.mentioned===true||row.mentioned===true;
 return {area:area,housing:housing,share:share,read:!!read,
  reason:String(said.not_counted_reason||row.not_counted_reason||''),
  quote:said.quote||''};
}
function krtRuleValue(rule,value){
 const v=Number(value);
 if(!Number.isFinite(v))return '—';
 return rule.key==='margin'
  ? (Math.round(v*10)/10).toString().replace('.',',')+'%'
  : (Math.round(v*100)/100).toString().replace('.',',')+'x';
}
function krtPenalty(value,rule,scale){
 if(value===null||value===undefined||!Number.isFinite(Number(value)))return 0;
 const v=Number(value), from=scale?scale.from:rule.from, to=scale?scale.to:rule.to;
 if(v>=from)return 0;
 if(v<=to)return rule.max;
 return Math.round(rule.max*(from-v)/(from-to));
}
// Числа балла — из ОДНОГО источника. Строка рейтинга и сохранённый отчёт
// площадки — две копии одного счёта, и они расходятся, когда одна обновилась,
// а другая нет; список считал по строке, карточка после загрузки отчёта — по
// нему, и одна площадка получала 41 и 59 разом (владелец, 03.09.2026: «а это
// не бред случаем? при 1,23 LLCR»). Берётся тот, что посчитан позже, и для
// списка, и для карточки; отчёт без даты считается не новее строки.
function krtScoreSource(x){
 const model=state.krtModels[x.slug]||null, rank=state.krtRank[x.slug]||{};
 const metrics=model&&model.metrics?model.metrics:null;
 if(!metrics)return {metrics:{},rank:rank,from:'rank'};
 // Строка без чисел модели спорить с отчётом не может: отчёт без даты
 // проигрывал ПУСТОЙ строке, и площадка с посчитанной моделью стояла «не
 // посчитанной». Спор по дате — только когда числа есть у обоих; при равных
 // датах побеждает отчёт: его человек и открыл.
 const rankHasModel=rank.project_llcr_x!==null&&rank.project_llcr_x!==undefined;
 if(!rankHasModel)return {metrics:metrics,rank:rank,from:'report'};
 const modelAt=Number(model.computed_at||0), rankAt=Number(rank.computed_at||0);
 return modelAt>=rankAt?{metrics:metrics,rank:rank,from:'report'}:{metrics:{},rank:rank,from:'rank'};
}
function krtScore(x){
 const fit=krtFit(x), rank=state.krtRank[x.slug]||{};
 const src=krtScoreSource(x), metrics=src.metrics;
 const llcr=metrics.project_llcr_x??rank.project_llcr_x;
 const margin=metrics.margin_pct??rank.margin_pct;
 const weakest=metrics.weakest_phase_llcr_x??rank.weakest_phase_llcr_x;
 const counted=llcr!==null&&llcr!==undefined;
 const cuts=[];
 // Площадка в реализации инвестора уже нашла: войти в неё нельзя, и держать её
 // в одном ряду с теми, куда войти можно, значит сравнивать сделку со справкой
 // (владелец, 25.08.2026). Раньше было ровно наоборот — «В реализации» давало
 // САМУЮ большую прибавку, и верх списка занимало то, что нам недоступно.
 // Это снижение, а не изгнание: справочная ценность у неё есть, и балл с
 // названной причиной честнее вычеркнутой строки.
 if(x.status==='В реализации')
  cuts.push({label:'площадка в реализации: инвестор определён, войти нельзя — остаётся справочной',points:60});
 // Назван тот, кто площадку берёт, — войти нельзя, и это то же самое, что
 // «в реализации», только увиденное раньше. Снижение поэтому такое же.
 // Ставится только при названном имени или цитате: догадка сюда не идёт.
 const intent=krtIntent(x);
 // Живой лот сильнее публикации: право на договор ещё на торгах — значит
 // площадка не занята, и снижения за «оператор назван» нет (владелец,
 // 02.09.2026). Противоречие остаётся видимым в основании шага.
 if(intent&&intent.taken&&x.status!=='В реализации'&&!krtLiveLot(x))
  cuts.push({label:(intent.operator_name||(intent.operator||[]).length
    ?'оператор уже назван'+(intent.operator_name?': '+intent.operator_name:' в проекте решения')
    :((intent.agreement||[]).length
      ?'договор о КРТ уже заключён — площадка развивается правообладателями'
      // Причина названа своя: снижение без верного основания читается как
      // ошибка счёта, а «договор заключён» там, где его никто не видел, — это
      // приписанный факт.
      :'на площадке уже продаётся ЖК'))
   +' — войти нельзя',points:60});
 // Метры Программы реновации — часть ЦЕНЫ ВХОДА, уплаченная метрами (владелец,
 // 03.09.2026), и с 0.21.77 их знает сама модель: они строятся, но не
 // продаются. Значит снижать за них балл ОТДЕЛЬНО больше нельзя — экономика
 // уже посчитана без этой выручки, и второе снижение было бы тем же убытком,
 // посчитанным дважды. Снижение остаётся ровно там, где модель не считалась
 // (тогда вычесть выручку было негде) и где объём не назван (вычитать нечего).
 const reno=krtRenovation(x,rank);
 // Прочитали и не поняли, или ещё не читали, — это НАШ пробел, и балл он не
 // снижает: то же правило, что у неподобранного потолка входа. Место такого
 // пробела в `gaps`, а не в снижениях: «балл снижен на 0%» — не фраза.
 const renoJudged=reno.read&&!reno.reason;
 if(intent&&(intent.city_needs||[]).length&&renoJudged){
  if(reno.share===null)
   cuts.push({label:'в документе сказано о городских нуждах, объём не назван',points:10});
  else if(!counted)
   cuts.push({label:'городские нужды: '+krtInt(reno.area)+' м² из '+krtInt(reno.housing)
    +' м² жилья ('+krtPct(reno.share)+') — Программа реновации, модель не считалась',
    points:Math.min(25,Math.max(1,Math.round(reno.share*100)))});
 }
 if(counted){
  // Одно снижение за экономику — самое большое из трёх; подпись называет
  // порог и своё число (два числа рядом сравнимы, слово «ниже» само по себе —
  // нет), а два остальных показателя стоят в ней же.
  const economics=[[llcr,KRT_PENALTIES[0]],[margin,KRT_PENALTIES[1]],[weakest,KRT_PENALTIES[2]]]
   .map(([v,rule])=>({rule:rule,value:v,points:krtPenalty(v,rule,null)}))
   .sort((a,b)=>b.points-a.points);
  const lead=economics[0];
  if(lead&&lead.points>0){
   const rest=economics.slice(1).filter(e=>e.value!==null&&e.value!==undefined&&Number.isFinite(Number(e.value)))
    .map(e=>e.rule.label+' '+krtRuleValue(e.rule,e.value)).join(', ');
   cuts.push({label:lead.rule.label+' '+krtRuleValue(lead.rule,lead.value)
    +' — ниже цели банка '+krtRuleValue(lead.rule,lead.rule.from)
    +(rest?' (учтено одним снижением: '+rest+')':''),points:lead.points});
  }
  // Пол абсолютный и стоит ОТДЕЛЬНОЙ строкой, а не поднимает относительную.
  // Написанный как `Math.max(points,20)`, он не срабатывал ни разу там, где
  // нужен: у самой плохой площадки относительная шкала уже даёт максимум
  // правила, и пол в него проваливался молча. На проверочном каталоге проект
  // с LLCR 0,72x и убытком получал ровно тот же балл, что худшая площадка
  // каталога с 1,00x и плюсовой маржой, — то есть относительная шкала прятала
  // абсолютно плохое, ради чего пол и писался.
  if(Number.isFinite(Number(llcr))&&Number(llcr)<1)
   cuts.push({label:'LLCR '+krtRuleValue(KRT_PENALTIES[0],llcr)
    +' ниже 1,00x — долг не обслуживается даже при нулевой цене входа',points:15});
  if(Number.isFinite(Number(margin))&&Number(margin)<=0)
   cuts.push({label:'маржинальность '+krtRuleValue(KRT_PENALTIES[1],margin)
    +' — проект в убытке при нулевой цене входа',points:10});
  // Неподобранный потолок входа снижал балл у 147 площадок из 153 — то есть
  // почти у всех, а значит не различал ничего. И главное: это НАШ пробел, а не
  // свойство площадки, а правило уже записано — непосчитанное не снижает
  // ничего, это «не знаем», а не «плохо». Пробел остаётся названным, но в
  // подписи, а не в балле.
 }
 // Штраф — доля, а не вычитание очков. При вычитании площадка со слабым ТЭП
 // и слабой экономикой падала в ноль (78 − 80), и все плохие становились
 // неразличимы между собой: ноль в колонке читается как «не оценивали».
 // Доля сохраняет порядок: 80% снятого от 78 — это 16, а от 100 — 20.
 const cut=Math.min(95,cuts.reduce((sum,c)=>sum+c.points,0));
 const score=Math.max(0,Math.min(100,Math.round(fit.score*(1-cut/100))));
 const tone=fit.known===false?'':score>=75?'ok':score>=50?'warn':'bad';
 const label=fit.known===false?'ТЭП не указан':score>=75?'Высокое':score>=50?'Среднее':'Низкое';
 // Пробел, который не снижает балл, обязан быть виден: молча снятое снижение
 // читается как «всё в порядке», а это «мы не знаем».
 const gaps=[];
 if(intent&&(intent.city_needs||[]).length&&reno.reason)
  gaps.push('объём городских нужд прочитан ненадёжно ('+reno.reason
   +') — это наш пробел, балл он не снижает, но выручка площадки завышена');
 else if(intent&&(intent.city_needs||[]).length&&!reno.read)
  gaps.push('решение о городских нуждах ещё не прочитано — это наш пробел,'
   +' балл он не снижает; объём реновации из выручки не вычтен');
 if(reno.share!==null&&counted)
  gaps.push('метры реновации ('+krtInt(reno.area)+' м², '+krtPct(reno.share)
   +' жилья) строятся, но не продаются — это часть цены входа, уплаченная метрами;'
   +' в выручке модели их нет');
 // Город назвал цену, и она выше того, что проект способен заплатить: по этой
 // цене он не проходит. Прежде обе величины стояли рядом молча, и строка
 // читалась как «проходит» — LLCR 1,21x при потолке 994 млн и заявках на
 // 2 404 млн (владелец, 04.09.2026).
 const asked=krtPriceVerdict(x);
 if(asked&&asked.over)
  cuts.push({label:'цена торгов выше потолка входа: '+asked.text,points:45});
 if(counted&&(rank.entry_capacity_rub_per_sqm===null
   ||rank.entry_capacity_rub_per_sqm===undefined))
  gaps.push('потолок входа не подобран'
   +(rank.entry_capacity_reason&&rank.entry_capacity_reason!=='Потолок цены входа не подобран'
     ?': '+rank.entry_capacity_reason:'')
   +' — это наш пробел, балл он не снижает');
 return {score,base:fit.score,cut,cuts,gaps,tone,label,counted,fit,
         // ТЭП не известен — балла нет, а не ноль. Ноль на экране читается как
         // посчитанная оценка: «пишем в блоке КРТ что 0» (владелец,
         // 04.09.2026) — при том что у площадки просто нечего было считать.
         known:fit.known!==false,
         reason:rank.reason||'',staleReason:rank.recompute_reason||'',
         staleAt:rank.recompute_failed_at||0,countedAt:rank.computed_at||0};
}
// Отказ без причины — это не ответ. Строка «модель не считалась» стояла у всех
// двадцати площадок разом (23.08.2026), а почему — знал только журнал на
// машине, куда с экрана не заглянешь. Причина приходит в строке рейтинга
// (`reason`) и просто не выводилась.
// У снимка важен не день, а час: «снимок от 3 сентября» при суточном сроке не
// отвечает, час ему или двадцать три.
function krtWhenExact(stamp){
 if(!Number(stamp))return '';
 try{return new Date(Number(stamp)*1000).toLocaleString('ru-RU',{day:'numeric',month:'long',hour:'2-digit',minute:'2-digit'})}catch(e){return ''}
}
function krtWhen(stamp){
 if(!Number(stamp))return '';
 try{return new Date(Number(stamp)*1000).toLocaleDateString('ru-RU',{day:'numeric',month:'long',year:'numeric'})}catch(e){return ''}
}
// День ГОРОДСКОГО документа — по Москве, а не по часам зрителя. Отметку ставит
// город, и хранится она полуночью московской: свежайшее распоряжение лежит на
// 02.09 21:00 UTC, то есть 03.09 00:00 МСК. Без пришпиленной зоны один и тот же
// документ показывает 3 сентября в Москве и 2 сентября западнее — «а какое из
// них?» с одним ответом на человека. То же правило, что у срока подачи заявки.
//
// «МСК» рядом не печатается намеренно: здесь величина — ДЕНЬ, и зона решает
// только, какой именно, а не сдвигает час. В колонке дат приписка была бы
// шумом; наши собственные отметки (возраст снимка, «посчитано», «отмечено
// вручную») остаются в зоне зрителя и идут через `krtWhen`.
function krtCityDay(stamp){
 if(!Number(stamp))return '';
 // Зона берётся у `moscowFormat` — она объявлена один раз на страницу, и
 // копия литерала рядом разошлась бы с ней молча.
 try{return moscowFormat({day:'numeric',month:'long',year:'numeric'})
   .format(new Date(Number(stamp)*1000))}catch(e){return ''}
}
// Число балла показывается, только когда есть из чего его считать. «0/100»
// и «оценки нет» — разные ответы, и первый читается как приговор площадке.
function krtScoreNumber(sc){return sc.known?sc.score:'—'}
function krtScoreBoxHtml(sc){
 // Перечень снижений живёт под плашкой раскрытием, и второй раз прозой здесь
 // он не печатается: на площадке с четырьмя снижениями это были одни и те же
 // 350 знаков подряд, сказанные дважды. Плашка отвечает «сколько и почему в
 // целом», список — «чем именно».
 return `<div class="fit ${sc.tone}"><span class="light"></span>Балл площадки: ${krtScoreNumber(sc)}${sc.known?'/100':''} · ${sc.label}</div><div class="source">${sc.known?`Потенциал по официальным ТЭП — ${sc.base}, измерен по: ${esc(sc.fit.measure||'—')}.`:'Потенциал считать не из чего: ни жилья, ни делового объёма, ни общей застройки в источнике не названо. Это «не знаем», а не ноль.'} ${sc.counted?(sc.cut?`Расчёт снял ${sc.cut}% — чем именно, сказано ниже.`:'Расчёт балл не снизил.'):'Модель ещё не считалась — снижать нечем.'}</div>`;
}
// Шапка карточки пересчитывается вместе со списком: иначе список уже с
// новыми числами, а карточка — с теми, что были в момент открытия.
function refreshKrtScoreBox(x){
 const box=document.getElementById('krtScoreBox');
 if(!box||!state.selectedKrt||state.selectedKrt.slug!==x.slug)return;
 box.innerHTML=krtScoreBoxHtml(krtScore(x));
}
function krtScoreNote(sc){
 if(!sc.known)return 'ТЭП площадки неизвестен — считать потенциал не из чего';
 const measured=' (по: '+(sc.fit&&sc.fit.measure||'—')+')';
 if(!sc.counted)return 'ТЭП '+sc.base+measured+' · модель не считалась'+(sc.reason?': '+sc.reason:'');
 const head='ТЭП '+sc.base+measured+(sc.cut?' · расчёт снял '+sc.cut+'%: '+sc.cuts.map(c=>c.label).join(', '):' · расчёт не снизил')
  +((sc.gaps||[]).length?' · '+sc.gaps.join('; '):'');
 if(!sc.staleReason)return head;
 // Числа остались от удавшегося счёта — значит, надо сказать, от какого.
 const when=krtWhen(sc.countedAt);
 return head+' · числа от '+(when||'прошлого счёта')+', пересчёт не удался: '+sc.staleReason;
}
// Площадка, у которой проект решения ещё не прочитан, остаётся в списке при
// любом выборе: «не найдено» — это не «нет», и спрятать непрочитанное как
// заведомо чужое значит выдать молчание источника за его ответ.
// Оси фильтра объявлены ОДНИМ списком: имя оси, подпись и правило каждого
// варианта. Пять отдельных полей — «Статус», «Шаг», «Торги», «Источник» и
// «Чьё угодно» — отвечали на пересекающиеся вопросы и спорили между собой:
// площадка бывает «Планируемой» по слову города и «Занятой» по публикации
// разом, и выбор одного прятал её из другого («фильтры статус шаг и торги
// просто конфликтуют, а источник туфта какая-то и он не нужен», владелец,
// 04.09.2026).
//
// Осей теперь три по смыслу вопроса: ГДЕ площадка в воронке города, МОЖНО ли
// в неё войти и ЗАБИРАЕТ ли город метры; четвёртая — назначение. Внутри оси
// варианты складываются, между осями пересекаются. Варианты не обязаны
// исключать друг друга: площадка «В реализации» с живым лотом попадёт в оба, и
// спор «что сильнее» здесь не нужен вовсе — он и был источником конфликта.
//
// «Не знаем» — свой вариант в каждой оси, а не молчаливая часть «свободна». У
// 298 площадок каталога карточки города нет по построению, и сложить их с
// проверенно свободными значило бы выдать наш пробел за ответ источника.
// Каким полем источник называет объём — список приезжает из движка
// (`krt_screening.MEASURE_FIELDS`), как `VERSION` и доли ТЭП: у одной величины
// полей больше одного (карточка каталога называет жилую СПП, решение — площадь
// квартир), и вторая копия этого списка разошлась бы с гейтом расчёта молча.
const KRT_MEASURE_FIELDS=__DEVELOPAID_KRT_MEASURE_FIELDS__;
function krtMeasureNamed(x,kind){
 return (KRT_MEASURE_FIELDS[kind]||[]).some(key=>krtNumber(x,key)>0);
}
// Назначение названо хоть каким-нибудь объёмом. Ноль здесь бывает двух видов:
// «город назначения не назвал» и «строка не разобрана» — и второй уже отвечает
// своей осью, поэтому здесь они вместе: обе значат «мерить нечем».
function krtPurposeNamed(x){
 return Object.keys(KRT_MEASURE_FIELDS).some(kind=>krtMeasureNamed(x,kind));
}
const KRT_FILTERS=[
 {key:'stage', box:'krtStage', empty:'Любая стадия', options:[
  {value:'early',    name:'Ранний сигнал',        test:x=>!!x.early_unpublished},
  {value:'draft',    name:'Проект решения',       test:x=>!!x.no_card&&!x.early_unpublished},
  {value:'planned',  name:'Планируемая',          test:x=>krtStatusKind(x)==='planned'},
  // «Идёт аукцион» и «торги объявлялись» — РАЗНЫЕ ответы, и одним словом их
  // складывать нельзя. Одним складывалось: 14.09.2026 фильтр показывал 28
  // площадок при одиннадцати живых аукционах, а владелец читал это как вкладку
  // «Торги», где лотов семь. Из 28 семнадцать стояли по распоряжению города
  // 2022–2025 годов, то есть по аукционам, которые давно прошли: у восьми из
  // них площадка уже «В реализации».
  {value:'tender',   name:'Идёт аукцион',         test:x=>!!krtLiveLot(x),
   // Ноль здесь бывает двух видов, и путать их нельзя: «аукционов нет»
   // и «лоты ни разу не собирали». Второй — наш пробел, а выглядит как
   // ответ о рынке: на проде склад связок был пуст при восьми живых
   // аукционах на право договора о КРТ (владелец, 05.09.2026).
   blank:()=>krtTendersKnown()?'':'не собирали'},
  {value:'announced',name:'Торги объявлялись',    test:x=>krtTenderAnnounced(x)},
  {value:'running',  name:'В реализации',         test:x=>krtStatusKind(x)==='running'},
  {value:'unparsed', name:'Карточка не разобрана',test:x=>krtBroken(x)},
 ]},
 {key:'entry', box:'krtEntry', empty:'Вход: любой', options:[
  {value:'free',    name:'Свободна', test:x=>krtEntryKind(x)==='free'},
  {value:'taken',   name:'Занята',   test:x=>krtEntryKind(x)==='taken'},
  {value:'unknown', name:'Не знаем', test:x=>krtEntryKind(x)==='unknown'},
 ]},
 {key:'renovation', box:'krtReno', empty:'Реновация: любая', options:[
  {value:'yes',     name:'Есть реновация', test:x=>krtRenovationKind(x)==='yes'},
  {value:'no',      name:'Не найдена',     test:x=>krtRenovationKind(x)==='no'},
  {value:'unknown', name:'Не знаем',       test:x=>krtRenovationKind(x)==='unknown'},
 ]},
 {key:'purpose', box:'krtPurpose', empty:'Любое назначение', options:[
  {value:'housing',  name:'Жильё',               test:x=>krtMeasureNamed(x,'housing')},
  {value:'business', name:'Общественно-деловое', test:x=>krtMeasureNamed(x,'business')},
  {value:'nonres',   name:'Нежилое',             test:x=>krtMeasureNamed(x,'nonres')},
  // «Не знаем» — свой вариант в каждой оси: у 162 строк из 522 назначение не
  // названо НИ ОДНИМ полем, и без этого варианта они молча исчезали при любом
  // выборе, а «таких площадок в каталоге нет» неотличимо от нашего пробела.
  {value:'unknown',  name:'Не названо',          test:x=>!krtPurposeNamed(x)},
 ]},
];
// Торги — это лот на площадке или объявленное распоряжением намерение. Прежде
// это были три отдельных шага воронки, и на вкладке КРТ все три давали ноль:
// лоты собирает соседняя вкладка. Шаг остался КОЛОНКОЙ — он объясняет, почему
// площадка там, где она есть, — но осью отбора быть перестал.
function krtOnTender(x){
 return krtLots(x).length>0||!!krtCityOrder(x);
}
// Распоряжение, которое ДЕЙСТВУЕТ: город назначил торги и не отменял их.
// Ответ один на всех читателей — шаг воронки, ось отбора и цена входа: у
// распоряжения № 56209 «Об отмене проведения торгов… Волгоградский проспект,
// вл. 32» начальная цена стояла бы ценой входа модели, а шаг говорил бы
// «объявлено о торгах». Слово источника прочитано наоборот — и трижды.
function krtCityOrder(x){
 const order=(state.krtOrderBySite||{})[x.slug];
 if(!order)return null;
 // Решает ДЕЙСТВИЕ, а не подпись. Гейт стоял по номеру, и распоряжение с
 // непрочитанным номером выпадало молча вместе со своей начальной ценой: на
 // проде 15.09.2026 это были две площадки из 25 привязанных — Рубцовская наб.
 // (23,8 млн ₽) и Задонский пр-д / Ясеневая ул. (1 574,8 млн ₽), обе «о
 // проведении торгов». Номер у них в заголовке ЕСТЬ, просто написан через
 // пробел, и образец его не брал; но это чинит разбор, а гейту номер не нужен
 // вовсе — непрочитанная подпись это НАШ пробел, а не отсутствие документа.
 return order.action==='cancel'?null:order;
}
// Как назвать распоряжение читателю. Ответ один на всех — строку воронки,
// цену входа, список выбора и карточку: пять копий «номер или id» разошлись бы,
// а внутренний id mos.ru читателю немой, как «dipp» в адресе публикации.
function krtOrderName(o){
 const number=String((o&&o.number)||'').trim();
 return number?('№ '+number):'без прочитанного номера';
}
// Отметка человека существует, когда он выбрал документ, а не когда у того
// прочитан номер: гейт по номеру прятал ручную поправку ровно там, где её и
// ставят — на распоряжении, которое машина не разобрала.
function krtMarked(mark){
 return !!(mark&&(mark.order_id||mark.number));
}
// Торги объявлялись когда-то: действующее распоряжение города или лот, у
// которого срок подачи уже прошёл. Это не «идёт аукцион» — войти уже нельзя,
// а знать полезно: по той же площадке город объявляет торги повторно.
function krtTenderAnnounced(x){
 if(krtLiveLot(x))return false;
 return (krtLots(x)||[]).length>0||!!krtCityOrder(x);
}
// Можно ли войти. Три ответа, и третий наш: «не знаем» со «свободна» не
// складывается (владелец, 04.09.2026: «Занято, реновация, свободный участок»).
function krtEntryKind(x){
 // Слово города сильнее прочего: «В реализации» значит, что инвестор нашёлся.
 if(krtStatusKind(x)==='running')return 'taken';
 const it=krtIntent(x);
 if(it&&it.taken)return 'taken';
 // Свободной площадку делает ПРОЧИТАННЫЙ источник, который мог бы назвать
 // хозяина и промолчал, — карточка города или публикации. Само решение таким
 // источником не считается: город публикует ПРОЕКТ решения до того, как
 // что-либо решено, оператора в нём не называют почти никогда, и его молчание
 // о хозяине не значит ничего. Пока прочитанное решение шло в зачёт,
 // одинаковые по сути площадки получали разный ответ в зависимости от того,
 // дошёл ли до них фоновый читатель PDF: 23 «свободных» из 298 при том, что
 // спрашивали их об одном и том же и не спросили никого.
 const rank=(state.krtRank||{})[x.slug]||{};
 const card=(state.krtCards||{})[x.slug]||x.card_facts||rank.card_facts||null;
 const press=(state.krtPress||{})[x.slug]||rank.press_facts||null;
 const asked=!!(card&&card.available)||!!(press&&press.available);
 return asked?'free':'unknown';
}
// Забирает ли город метры. Тот же счёт, что у балла (`krtRenovation`), плюс
// признак из карточки и публикаций: второго ответа на этот вопрос не заводим.
function krtRenovationEvidence(x){
 const rank=(state.krtRank||{})[x.slug]||{};
 const req=(state.krtRequirements||{})[x.slug]||rank.requirements||{};
 const said=req.renovation||{};
 const reno=krtRenovation(x,rank);
 const decisionRead=!!(said.basis&&said.basis!=='not_read');
 // Решение сильнее карточки и публикаций. Именно здесь была ошибка по
 // Варшавскому ш., вл. 37: решение реновацию не содержит, но старый кэш
 // карточки/публикации с ключевым словом продолжал красить строку.
 if(decisionRead){
  return {yes:said.mentioned===true||reno.area>0,read:true,source:'decision',
   quote:said.quote||'',reno:reno};
 }
 const card=(state.krtCards||{})[x.slug]||x.card_facts||rank.card_facts||{};
 const press=(state.krtPress||{})[x.slug]||rank.press_facts||null;
 const pressHit=(press&&press.city_needs||[]).find(v=>
   /программ[а-яё]*\s+реновац|фонд\s+реновации/i.test(String((v||{}).quote||'')+' '+String((v||{}).title||'')))||null;
 // Карточочный признак оставляем только для уже реализуемых площадок:
 // сам parser карточек был построен на этой семантике. На планируемой
 // площадке одиночное слово в старом кэше не является основанием плашки.
 const cardYes=x.status==='В реализации'&&card.renovation===true;
 return {yes:!!(reno.area>0||cardYes||pressHit),read:reno.read||!!card.available||!!(press&&press.available),
  source:reno.area>0?'requirements':(cardYes?'card':(pressHit?'press':'none')),
  quote:reno.quote||card.renovation_quote||((pressHit||{}).quote)||'',reno:reno};
}
function krtRenovationKind(x){
 const e=krtRenovationEvidence(x);
 return e.yes?'yes':(e.read?'no':'unknown');
}
// Внутри оси — «или», между осями — «и». Одно правило на весь отбор: пока
// условий было пять, каждое проверялось своей строкой, и спорить им было где.
function krtFilterPass(x){
 if(KRT_EARLY_ONLY&&!x.early_unpublished)return false;
 return KRT_FILTERS.every(axis=>{
  const chosen=state.krtPick[axis.key];
  if(!chosen||!chosen.size)return true;
  return axis.options.some(option=>chosen.has(option.value)&&option.test(x));
 });
}
// Значение строки по колонке. Числа модели лежат в рейтинге, а не в каталоге:
// на экране их не было вовсе, хотя в браузер они приезжают — «в Excel уже есть
// данные расчёта модели, можно ли их тоже выводить» (владелец, 31.08.2026).
// `null` здесь значит «не знаем», и это не ноль: непосчитанная модель при любом
// направлении сортировки уходит вниз, иначе она встаёт впереди худших.
function krtFreshRank(slug){
 const row=state.krtRank[slug]||{};
 if(!row||!Object.keys(row).length)return {};
 if(state.krtRules&&Number(row.rules_version||0)<Number(state.krtRules))return {};
 return row;
}
function krtValue(x,key){
 const rank=krtFreshRank(x.slug);
 switch(key){
  case 'name': return String(x.name||'');
  // По чему сортируется колонка — по тому, что в ней НАПИСАНО. Экран печатал
  // «Проект решения» у 298 строк и «не разобрана» у трёх, а сортировка брала
  // сырое поле: у решений оно пусто (значит «неизвестно» — вниз при любом
  // направлении), а у трёх съехавших карточек в нём лежит кусок адреса, и
  // «вл. 24» вставало отдельным блоком между «В реализации» и «Планируемым»
  // (измерено на проде 05.09.2026). Одна величина, показанная одним словом и
  // сортируемая другим, читается как несработавшая сортировка.
  case 'status': return krtStatusWord(x);
  case 'score': {
   // Балл без ТЭП — «не знаем»: как ноль он вставал бы впереди худших
   // посчитанных при сортировке по возрастанию.
   const sc=krtScore(x); return sc.known?sc.score:null;
  }
  case 'investment_rating': {
   const r=rank.investment_rating||{};
   return r.display_score===null||r.display_score===undefined?null:Number(r.display_score);
  }
  case 'ceiling': return rank.entry_capacity_rub_per_sqm ?? null;
  case 'llcr': return rank.project_llcr_x ?? null;
  case 'margin': return rank.margin_pct ?? null;
  case 'market_price': return rank.surrounding_price_rub_sqm ?? null;
  case 'area': return krtNumber(x,'area_ha');
  case 'total': return krtNumber(x,'total_gfa_sqm');
  case 'housing': return krtNumber(x,'housing_gfa_sqm');
  case 'jobs': return krtNumber(x,'jobs');
  // Площадка без карточки живёт своей датой — решением. У неё нет ни ТЭП, ни
  // балла, и по ним она уходит вниз; по дате она сравнима с остальными
  // новинками.
  case 'decided': return Number(x.draft_decision_at||x.signal_at)||null;
  // Шаг сортируется по своему порядку, а не по алфавиту: «идёт аукцион» и
  // «есть решение» — не соседи по алфавиту, а соседи по времени.
  case 'stage': {
   const at=KRT_STAGES.findIndex(s=>s.key===krtStage(x).key);
   return at<0||KRT_STAGES[at].key==='unknown'?null:KRT_STAGES.length-at;
  }
 }
 return null;
}
// Порядок внутри равных значений. У грубых колонок («Шаг» — три значения на
// 580 строк, «Статус» — четыре) равных большинство, и порядок по алфавиту
// внутри них читается как «сортировка ничего не сделала»: на экране просто
// список по имени (владелец, 04.09.2026: «шаги тоже не сортируют ничего»).
// Внутри равных остаётся порядок списка по умолчанию — по баллу, — и имя
// только последним, чтобы порядок был устойчив.
function krtTieBreak(a,b,key){
 // У «Статуса» и «Шага» равных большинство, и у площадки-решения статуса
 // города нет вовсе — экран печатает всем одно слово. Содержание такой строки
 // и есть её ДАТА: «статус это дата и она не сортируется правильно»
 // (владелец, 05.09.2026). Значит внутри одинакового статуса порядок задаёт
 // дата проекта решения, новые выше, а балл и имя идут после неё.
 if(key==='status'||key==='stage'){
  const da=krtValue(a,'decided'), db=krtValue(b,'decided');
  const ma=da===null||da===undefined, mb=db===null||db===undefined;
  if(!ma&&!mb&&da!==db)return db-da;
  if(ma!==mb)return ma?1:-1;
 }
 const ca=krtValue(a,'ceiling'), cb=krtValue(b,'ceiling');
 const na=ca===null||ca===undefined, nb=cb===null||cb===undefined;
 if(!na&&!nb&&ca!==cb)return cb-ca;
 if(na!==nb)return na?1:-1;
 const pa=krtValue(a,'market_price'), pb=krtValue(b,'market_price');
 const npa=pa===null||pa===undefined, npb=pb===null||pb===undefined;
 if(!npa&&!npb&&pa!==pb)return pb-pa;
 if(npa!==npb)return npa?1:-1;
 return String(a.name||'').localeCompare(String(b.name||''),'ru');
}
function krtCompare(a,b){
 const {key,dir}=state.krtSort, va=krtValue(a,key), vb=krtValue(b,key);
 const na=va===null||va===undefined||va==='', nb=vb===null||vb===undefined||vb==='';
 // Неизвестное — вниз при любом направлении.
 if(na&&nb)return krtTieBreak(a,b,key);
 if(na)return 1;
 if(nb)return -1;
 if(typeof va==='string'||typeof vb==='string')
  return dir*String(va).localeCompare(String(vb),'ru')||krtTieBreak(a,b,key);
 return dir*(va-vb)||krtTieBreak(a,b,key);
}
function krtSortBy(key){
 // Второе нажатие переворачивает. У имени и статуса по умолчанию по возрастанию,
 // у чисел — по убыванию: больше значит интереснее.
 if(state.krtSort.key===key)state.krtSort.dir*=-1;
 else state.krtSort={key,dir:(key==='name'||key==='status')?1:-1};
 filterKrt();
}
function filterKrt(){
 const q=$('krtSearch').value.trim().toLowerCase(),
       minHousing=Number($('krtMinHousing').value)||0,
       minPriceRaw=$('krtMinPrice').value.trim(),
       minPrice=minPriceRaw===''?null:Number(minPriceRaw);
 let small=0, unknown=0, priceBelow=0, priceUnknown=0;
 state.krtFiltered=state.krt.filter(x=>{
  if(q&&![x.name,x.district,x.okrug].join(' ').toLowerCase().includes(q))return false;
  if(!krtOkrugPass(x.okrug,state.krtOkrugs))return false;
  if(!krtFilterPass(x))return false;
  if(minPrice!==null&&Number.isFinite(minPrice)){
   const price=krtValue(x,'market_price');
   if(price===null||price===undefined){priceUnknown++;return false}
   // Порог цены строгий: равное порогу не проходит.
   if(Number(price)<=minPrice){priceBelow++;return false}
  }
  if(minHousing>0){
   // Объём жилья не указан — это «не знаем», а не «мало». Такую площадку порог
   // прячет, но она считается отдельно и названа под таблицей: молча
   // выброшенная читалась бы как маленькая.
   const housing=krtNumber(x,'housing_gfa_sqm');
   if(!Number.isFinite(housing)||housing<=0){unknown++;return false}
   if(housing<minHousing){small++;return false}
  }
  return true;
 }).sort(krtCompare);
 state.krtHidden={small,unknown,priceBelow,priceUnknown};
 markKrtSort();
 renderKrtFilterCounts();
 if(state.krtTenderSummary)renderKrtTenderNote(state.krtTenderSummary);
 renderKrt();
}
// Какая колонка сортирует и в какую сторону — видно на самой колонке. Пока
// метки не было, порядок менялся молча: у половины колонок известны не все
// значения (потолок цены входа знали 6 строк из 580, LLCR — 155), остальные
// уходят вниз и встают по имени, и на экране это неотличимо от «сортировка не
// работает» (владелец, 04.09.2026). Стрелка отвечает на «сработало ли»
// раньше, чем человек начнёт сверять порядок глазами.
function markKrtSort(){
 document.querySelectorAll('#krtTableWrap th[data-sort]').forEach(th=>{
  if(!th.dataset.label)th.dataset.label=th.textContent;
  const on=th.dataset.sort===state.krtSort.key;
  th.textContent=th.dataset.label+(on?(state.krtSort.dir>0?' ▲':' ▼'):'');
  th.setAttribute('aria-sort',on?(state.krtSort.dir>0?'ascending':'descending'):'none');
 });
}
// Сколько строк даст каждый выбор — прямо в самом выборе. Три шага воронки из
// пяти на вкладке КРТ не дают НИ ОДНОЙ строки, потому что считаются по лотам,
// а лоты грузит соседняя вкладка: пустой выбор выглядел как поломка фильтра
// («фильтры наверху не корректируют вообще», владелец, 04.09.2026). Число
// рядом с именем отвечает на это до нажатия, а не после.
// Сколько строк даст выбор — прямо в самом выборе. Пустой выбор без числа
// неотличим от сломанного фильтра: три шага воронки из пяти давали ноль
// всегда, потому что считаются по лотам соседней вкладки, и это читалось как
// «фильтры наверху не корректируют вообще» (владелец, 04.09.2026).
//
// Число считается с учётом ОСТАЛЬНЫХ осей: «Занята (96)» рядом с выдачей из
// трёх строк обещает не то.
function krtFilterCount(axis,option){
 let n=0;
 (state.krt||[]).forEach(x=>{
  if(!option.test(x))return;
  const pass=KRT_FILTERS.every(other=>{
   if(other.key===axis.key)return true;
   const chosen=state.krtPick[other.key];
   if(!chosen||!chosen.size)return true;
   return other.options.some(one=>chosen.has(one.value)&&one.test(x));
  });
  if(pass)n++;
 });
 return n;
}
// Собирали ли мы лоты вообще. Связку «площадка ↔ лот» помнит сервер и отдаёт
// её со строками; пустой склад — это «не спрашивали», а не «торгов нет», и
// подпись варианта обязана это различать. Тот же счётчик молчания, что у
// карточек города.
function krtTendersKnown(){
 if(Object.keys(state.krtTenders||{}).length)return true;
 return (state.krt||[]).some(x=>(x.tender_lots||[]).length||x.tender_lots_seen_at);
}

function renderKrtFilterCounts(){
 KRT_FILTERS.forEach(axis=>{
  const box=$(axis.box+'Options');
  if(!box)return;
  const chosen=state.krtPick[axis.key];
  box.innerHTML='';
  axis.options.forEach(option=>{
   const label=document.createElement('label'),input=document.createElement('input'),
         text=document.createElement('span');
   label.className='multi-option';
   input.type='checkbox';input.value=option.value;input.checked=chosen.has(option.value);
   const blank=typeof option.blank==='function'?option.blank():'';
   text.textContent=option.name+' ('+(blank||krtFilterCount(axis,option))+')';
   input.onchange=()=>{
    input.checked?chosen.add(option.value):chosen.delete(option.value);
    filterKrt();
    // Назначение задаёт МЕРУ балла, а не только отбор: открытая карточка
    // пересчитывается вместе со списком, иначе список уже с новой мерой, а
    // карточка с прежней.
    if(axis.key==='purpose'&&state.selectedKrt)selectKrt(state.selectedKrt);
   };
   label.append(input,text);
   box.appendChild(label);
  });
  const button=$(axis.box+'Toggle'), clear=$(axis.box+'Clear');
  const picked=axis.options.filter(one=>chosen.has(one.value)).map(one=>one.name);
  if(button){
   button.textContent=!picked.length?axis.empty
    :picked.length<=2?picked.join(', '):picked[0]+' +'+(picked.length-1);
   button.title=picked.length?picked.join(', '):axis.empty;
  }
  if(clear)clear.disabled=!picked.length;
 });
}
// Виджет один на все оси: пять копий окружного разошлись бы молча — то же
// правило, по которому у нас нет копии `VERSION`.
function bindKrtFilters(){
 KRT_FILTERS.forEach(axis=>{
  const button=$(axis.box+'Toggle'), menu=$(axis.box+'Menu'), clear=$(axis.box+'Clear');
  if(!button||!menu)return;
  button.onclick=event=>{
   event.stopPropagation();
   const open=menu.classList.contains('hidden');
   closeKrtMenus();
   menu.classList.toggle('hidden',!open);
   button.setAttribute('aria-expanded',String(open));
  };
  menu.onclick=event=>event.stopPropagation();
  if(clear)clear.onclick=()=>{state.krtPick[axis.key].clear();filterKrt()};
 });
}
function closeKrtMenus(){
 document.querySelectorAll('#krtPanel .multi-menu').forEach(menu=>menu.classList.add('hidden'));
 document.querySelectorAll('#krtPanel .multi-toggle').forEach(button=>
  button.setAttribute('aria-expanded','false'));
}
function sumKrt(rows,key,d){const n=rows.reduce((s,x)=>s+(Number(x[key])||0),0);return new Intl.NumberFormat('ru-RU',{maximumFractionDigits:d}).format(n)}
// Новое в каталоге называется вслух: список на сто двадцать строк
// отсортирован по баллу, и площадка, появившаяся на этой неделе, может стоять
// в середине — заметить её глазами нельзя.
// Неразобранная карточка называется вслух. Её значения съехали на поле —
// округом стал статус, статусом хвост адреса, — и такая строка не проходит ни
// один флажок округа: с экрана она пропадает без единого слова. Пропавшую
// площадку читают как отсутствующую, а это бывает самая крупная в каталоге.
function renderKrtUnparsedNote(){
 const box=$('krtRankStatus'), bad=state.krtUnparsed||[];
 if(!box||!bad.length)return;
 const word=bad.length===1?'карточка':(bad.length<5?'карточки':'карточек');
 const names=bad.slice(0,3).map(x=>esc(x.name||x.slug||'—')).join('; ');
 box.style.display='';
 if(!box.innerHTML.includes('не разобрались'))
  box.innerHTML+=`<div class="source">Каталог отдал ${bad.length} ${word}, которые`
   +` не разобрались — их значения съехали на поле, и в списке их нет: ${names}`
   +`${bad.length>3?' и другие':''}.</div>`;
}

// Сколько карточек города прочитано и на чём споткнулись остальные.
// Застройщик и реновация приходят с карточки krt.mos.ru — бесплатно, без
// поиска, — и когда не отвечает НИ ОДНА, на экране это выглядит как «признаков
// реновации нет» (владелец, 02.09.2026: «нет никаких признаков реновации и
// тп»). Отказ каждой карточки ловился по отдельности и молча, поэтому общая
// причина — просроченный корень сертификата, смена адреса — не была видна
// нигде. Молчащая проверка неотличима от отсутствующей.
// Сколько находок ждут перечитывания по новому правилу привязки. Смена версии
// правила снимает признаки СРАЗУ У ВСЕХ — иначе неверная привязка жила бы
// вечно, — и пустая колонка без этой строки читается как «заново
// атрибутировать все каждый раз» (владелец, 02.09.2026). Перечитать надо один
// раз, и кнопка для этого уже есть.
function renderKrtStaleNote(){
 const box=$('krtRankStatus'), n=state.krtStaleRules||0;
 if(!box||!n)return;
 box.style.display='';
 if(!box.innerHTML.includes('прежним правилом'))
  box.innerHTML+=`<div class="source">Находок, прочитанных прежним правилом`
   +` привязки: ${n}. Правило сменилось, и по нему признаки не ставятся —`
   +` это «не знаем», а не «свободна». Перечитать разом — кнопкой «Прочитать`
   +` публикации по планируемым»; повторять при каждом открытии не нужно.</div>`;
}

// Сколько строк посчитаны ПРЕЖНЕЙ методикой. Правка цены, очередей или
// соцобъектов меняет числа сразу у всех, а строка выглядит свежей: `computed_at`
// отвечает «когда», а не «чем», и прогон публикаций обновляет его, не тронув
// модель. Так на Нагатине осталась стартовая цена 477 тыс от 03.09 при правке,
// уехавшей на прод 04.09 (владелец: «почему в Нагатино до сих пор цена для
// расчёта 477»). Число называется вслух, и рядом стоит кнопка, которая
// пересчитывает ровно их — не весь каталог: поход к рынку платный.
//
// Чисел здесь ДВА, и это не педантизм. Кнопка планирует всё, что «не посчитано
// нынешней методикой», то есть и строки БЕЗ модели: на проде 20.09.2026 это
// 5 устаревших против 388 запланированных. Поведение верное — у строки без
// модели пересчитывать тоже есть что, — врала подпись, называвшая одно число
// и обещавшая «только их». Считает оба одно правило на сервере
// (`model_needs_recount`), поэтому подпись не может разойтись с кнопкой.
function renderKrtStaleModelNote(){
 // Сервер не назвал, сколько возьмёт кнопка, — берём хотя бы устаревшие:
 // «не знаем» не повод убрать кнопку, под которой стоит число.
 const box=$('krtRankStatus'), n=state.krtStaleModel||0,
       plan=Math.max(Number(state.krtRecountPlanned||0), n);
 if(!box||(!n&&!plan))return;
 box.style.display='';
 if(box.innerHTML.includes('прежней методикой')||box.innerHTML.includes('Модель не считалась'))return;
 const by=(state.krtStaleEngines||[]).map(e=>`${esc(e.engine)} — ${e.rows}`).join(', ');
 const missing=Math.max(plan-n,0);
 const head=n
  ?`Посчитано прежней методикой: ${n} площадок`
   +` — у них цена, очереди, экономика и балл остались от прошлого правила счёта.`
   +(by?` Посчитаны выпусками: ${by}`+(state.krtEngine?`; сейчас ${esc(state.krtEngine)}`:'')+`.`:'')
  :`Модель не считалась ни разу: ${missing} площадок.`;
 const also=(n&&missing)?` Ещё у ${missing} модели нет вовсе.`:'';
 const btn=plan
  ?` <button type="button" id="krtStaleRun" class="linkish">Пересчитать эти ${plan}</button>`
  :'';
 box.innerHTML+=`<div class="source">${head}${also}${btn}</div>`;
 const run=$('krtStaleRun');
 if(run)run.onclick=()=>startKrtRanking(true);
}

function renderKrtCardsNote(){
 const box=$('krtRankStatus'), st=state.krtCardsState;
 if(!box||!st)return;
 if(!st.failed&&!st.unknown)return;
 const bits=[`Карточки города: прочитано ${st.read||0}`];
 if(st.failed)bits.push(`не ответили ${st.failed}`);
 if(st.unknown)bits.push(`ещё не спрошены ${st.unknown}`);
 const why=Object.entries(st.reasons||{}).map(([r,n])=>`${r} — ${n}`).join('; ');
 box.style.display='';
 if(!box.innerHTML.includes('Карточки города:'))
  box.innerHTML+=`<div class="source">${esc(bits.join(', '))}.`
   +(why?` Причина: ${esc(why)}.`:'')
   +` Пока карточка не прочитана, застройщик и реновация у неё не «отсутствуют»,`
   +` а неизвестны.</div>`;
}

// Решения о КРТ, у которых нет карточки в каталоге. Каталог отвечает на «какие
// площадки город показывает», решения — на «о каких он принял решение», и это
// разные множества: у ручной таблицы владельца шесть площадок с решениями
// 2023–2025 годов не появлялись у нас ни при каком фильтре (31.08.2026).
// Список не заменяет каталог: у этих площадок нет ни ТЭП, ни балла — есть
// адрес, вид КРТ, дата и ссылка на документ.
// Сколько решений прочитано ради их ТЭП. Без этого числа прочерк в колонках
// читается как «в решении цифр нет», а это чаще наш пробел: документы
// дочитываются фоном порциями, по два-три десятка на открытие каталога.
function krtTepStateNote(){
 const st=state.krtTepState;
 if(!st)return '';
 const bits=[];
 if(st.read)bits.push(`ТЭП взят из ${st.read} документов`);
 if(st.silent)bits.push(`${st.silent} прочитано без предельных параметров — так сказал документ`);
 if(st.failed)bits.push(`${st.failed} не открылось (${Object.keys(st.reasons||{}).join(', ')||'источник не ответил'})`);
 if(st.unknown)bits.push(`${st.unknown} ещё не прочитано — дочитываем фоном`);
 return bits.length?' '+bits.join('; ')+'.':'';
}
async function loadKrtDecisions(){
 const box=$('krtDecisions');
 if(!box||state.krtDecisionsLoaded)return;
 state.krtDecisionsLoaded=true;
 try{
  const d=await askJson('/auctions/krt/decisions');
  const rows=d.decisions||[];
  // Дата снимка решений едет в общую строку снимка: два источника одного
  // экрана, и у каждого свой возраст.
  state.krtDecisionsAt=Number(d.retrieved_at||0);
  renderKrtSnapshotNote();
  if(!rows.length&&!d.total)return;
  box.style.display='';
  // Прежде здесь лежала вторая таблица тех же строк: площадки без карточки
  // едут в общий список с меткой «проект решения», и повторённые сворачивалкой
  // они читаются как другое множество — «какого хера карточки с проектами
  // решений остались отдельным свёрнутым списком» (владелец, 01.09.2026).
  // Остаётся счёт: сколько документов прочитано и сколько из них без карточки.
  box.innerHTML=`<div class="source"><b>Проектов решений о КРТ на mos.ru: ${d.total||0}</b>`
   +`, из них с карточкой в каталоге ${d.matched||0}, без карточки ${rows.length}`
   +(rows.length?' — они в таблице выше, с меткой «проект решения».':'.')
   +(d.complete===false?' Выдача дочитана не до конца — список неполон.':'')
   +(d.stale?' Поиск не ответил, показан прежний ответ.':'')
   +' Сопоставление строгое: улица и владение должны совпасть, поэтому «карточки'
   +' не нашли» не значит «новая площадка» — часть решений старые.'
   +krtTepStateNote()
   +'</div>';
 }catch(e){
  // Отказ источника — это ответ, а не пустой список: молчание читалось бы как
  // «решений без карточки нет».
  box.style.display='';
  box.innerHTML=`<div class="source">Решения о КРТ на mos.ru прочитать не удалось: ${esc(String(e.message||e))}. `
   +'Это не значит, что площадок без карточки нет — их не спросили.</div>';
 }
}
function renderKrtNewNote(){
 const box=$('krtRankStatus');
 if(!box||!state.krtNew)return;
 const word=state.krtNew===1?'площадка':(state.krtNew<5?'площадки':'площадок');
 const line=`Новых в каталоге: ${state.krtNew} ${word} за последние ${state.krtNewDays} дней — отмечены плашкой «новое».`;
 box.style.display='';
 if(!box.innerHTML.includes('Новых в каталоге'))box.innerHTML+=`<div class="source">${line}</div>`;
}
function renderKrtFilterNote(){
 const box=$('krtFilterNote');
 if(!box)return;
 const {small,unknown,priceBelow,priceUnknown}=state.krtHidden||{};
 const bits=[];
 // Скрытое считается и называется: молча выброшенная площадка читается как её
 // отсутствие. Отбора по задаче здесь больше нет — его делают «Статус» и
 // «Назначение», и обе причины видны в самих списках.
 if(small)bits.push(`${small} ниже порога по объёму жилья`);
 if(unknown)bits.push(`${unknown} без указанного объёма жилья — это «не знаем», а не «мало»`);
 if(priceBelow)bits.push(`${priceBelow} с оценкой цены за м² окружения не выше порога`);
 if(priceUnknown)bits.push(`${priceUnknown} без оценки цены за м² окружения — это «не знаем», а не ноль`);
 const sorted=state.krtSort.key!=='name'||state.krtSort.dir!==1
  ? `Сортировка: ${esc(KRT_SORT_NAMES[state.krtSort.key]||state.krtSort.key)}`
    +(state.krtSort.dir>0?' по возрастанию':' по убыванию')+'. ' : '';
 box.textContent='';
 box.innerHTML=sorted+(bits.length?'Скрыто фильтром: '+bits.join('; ')+'.':'');
}
const KRT_SORT_NAMES={stage:'по шагу воронки',name:'по названию',investment_rating:'по рейтингу',ceiling:'по потолку входа',
 llcr:'по LLCR',margin:'по марже',market_price:'по цене окружения',status:'по статусу',area:'по площади',
 total:'по общему объёму',housing:'по объёму жилья',jobs:'по рабочим местам',
 decided:'по дате проекта решения'};
// Плашка торгов. Пока право на договор о КРТ на торгах, у площадки нет ни
// оператора, ни застройщика: торговать было бы нечем (правило шага воронки от
// 02.09.2026). В метке этого правила не было, и на Варшавском ш., вл. 37 при
// идущем аукционе строка называла ГК ФСК по объявлениям о продаже ЖК с ТЕМ ЖЕ
// номером дома — «вл. 37» и «д. 37» разные адреса, а номер один (владелец,
// 04.09.2026). Находка не выбрасывается: она названа здесь же, в подсказке —
// молча снятая читалась бы как «в источниках ничего нет».
function krtTenderMark(x){
 const lots=krtLots(x), live=krtLiveLot(x);
 if(!lots.length)return '';
 const staleCount=lots.filter(v=>v.verification_state!=='verified'||!v.last_verified_at||!Number.isFinite(Date.parse(v.deadline_iso||''))).length, stale=staleCount>0;
 const rank=(state.krtRank||{})[x.slug]||{};
 const press=(state.krtPress||{})[x.slug]||rank.press_facts||null;
 const contested=[
  ((press&&press.selling_now||[])[0]?'публикация: на площадке продаётся ЖК':''),
  (((press&&press.developer_named||[])[0]||{}).name
    ?'публикация называет застройщика: '+((press.developer_named||[])[0]||{}).name:''),
 ].filter(Boolean).join('; ');
 const when=(x.tender_lots_seen_at&&!((state.krtTenders||{})[x.slug]||[]).length)
  ? ' Связка с лотом запомнена '+krtWhen(x.tender_lots_seen_at) : '';
 const title=live
  ? 'Право на договор о КРТ ещё на торгах, заявки до '+(live.deadline||'—')
    +'. Значит оператора и застройщика у площадки нет: торговать было бы нечем.'
    +(contested?' Источники говорят иное — '+contested
      +'. Это соседний объект или прошлая стадия, а не эта площадка.':'')+when
  : stale?'Ранее известные лоты не подтверждены последним сбором; проверьте официальную карточку.'+when:
    'Лот на торгах найден, но срок подачи заявок уже прошёл — «идут торги» это не значит.'+when;
 return `<span class="tag ${live?'ok':''}" title="${esc(title)}">${live?'идут торги':stale?'торги не подтверждены':'торги были'}${lots.length-staleCount>1?' ×'+(lots.length-staleCount):''}${staleCount&&live?' · '+staleCount+' не подтверждено':''}</span>`;
}
// Кто назван застройщиком — один ответ на модуль: метка строки и шапка
// карточки читают его отсюда. Две выборки одного имени разошлись бы молча.
function krtBuilderName(x){
 const rank=(state.krtRank||{})[x.slug]||{};
 const card=(state.krtCards||{})[x.slug]||x.card_facts||rank.card_facts||{};
 const press=(state.krtPress||{})[x.slug]||rank.press_facts||null;
 return (card.developers||[])[0]
   ||((press&&press.operator_named||[])[0]||{}).name
   ||((press&&press.developer_named||[])[0]||{}).name||'';
}
function krtMarks(x){
 const card=(state.krtCards||{})[x.slug]||x.card_facts||(state.krtRank[x.slug]||{}).card_facts||{};
 // Прогон кладёт находки публикаций в строку рейтинга и платится за них
 // ОДИН раз на площадку. Таблица читала их только из нажатой в этой
 // вкладке кнопки — то есть посчитанное на сервере на экран не попадало
 // вовсе: у планируемых площадок это 30 находок «городские нужды» и
 // пять «занята», лежащих в рейтинге (измерено на проде 03.09.2026).
 // Карточка города рядом запасной путь имела, публикации — нет: правка
 // была применена наполовину, и выглядела применённой. Тот же порядок,
 // что у `krtIntent`: нажатая кнопка свежее и потому сильнее, но своего
 // второго ответа не заводит.
 const press=(state.krtPress||{})[x.slug]||(state.krtRank[x.slug]||{}).press_facts||null;
 const evidence=krtRenovationEvidence(x),share=evidence.reno;
 const renov=evidence.yes;
 const builder=krtBuilderName(x);
 // На площадке уже продаётся ЖК — вход закрыт, и говорит об этом не канцелярия,
 // а страница продаж. Метка несёт свою цитату по тому же правилу, что реновация.
 const selling=((press&&press.selling_now)||[])[0]||null;
 const renovQuote=evidence.quote||'Прямое упоминание Программы реновации';
 // Доля из решения сильнее упоминания: «реновация» и «реновация — всё жильё»
 // это разные площадки. Сто процентов значит, что девелоперского продукта
 // здесь нет вовсе: Фонд реновации КРТ не торгует, он оператор КРТ и заказывает
 // подрядные работы (владелец, 03.09.2026), — войти можно подрядчиком.
 const whole=share.share!==null&&share.share>=0.99;
 const renovLabel=whole?'100% реновация'
  :(share.share!==null?'реновация '+krtPct(share.share):'реновация');
 const renovTitle=share.share!==null
  ? krtInt(share.area)+' м² СПП из '+krtInt(share.housing)+' м² жилья по решению о КРТ. '
    +'Эти метры строятся, но не продаются: часть цены входа, уплаченная метрами.'
    +(whole?' Девелоперского продукта здесь нет — войти можно подрядчиком.':'')
  : String(card.renovation?'карточка krt.mos.ru: ':'публикация: ')+renovQuote;
 // Пока право на договор о КРТ на торгах, у площадки нет ни оператора, ни
 // застройщика: торговать было бы нечем. Правило уже стояло в шаге воронки
 // (владелец, 02.09.2026) и не стояло здесь — на Варшавском ш., вл. 37 при
 // идущем аукционе метка называла ГК ФСК по объявлениям о продаже ЖК с ТЕМ
 // ЖЕ номером дома: «вл. 37» и «д. 37» — разные адреса, а номер один.
 // Находка не выбрасывается — она переезжает в подсказку торгов: молча
 // снятая читалась бы как «в источниках ничего нет».
 // Плашка торгов у строки одна и рисуется рядом (`krtTenderMark`): вторая
 // с тем же смыслом читается как два разных факта.
 const live=krtLiveLot(x);
 const marks=((renov||share.share!==null)?'<span class="tag warn" title="'
    +esc(renovTitle)+'">'+esc(renovLabel)+'</span>':'')
  +(live?''
   :(selling?'<span class="tag warn" title="'+esc('публикация: '+(selling.quote||''))
      +'">уже продаётся ЖК</span>':'')
    +(builder?'<span class="tag" title="'+esc('Застройщик назван официальной карточкой krt.mos.ru или публикацией про КРТ. '
      +'Вход это само по себе не закрывает: застройщик здания и правообладатель земли — не оператор КРТ, '
      +'его определяют торги. Закрывают вход названный оператор, заключённый договор и продажи на площадке — '
      +'они стоят своими метками.')+'">'
      +esc(builder.length>26?builder.slice(0,24)+'…':builder)+'</span>':''));
 return marks;
}

function krtNameFlags(x){
 const stage=krtStage(x), status=krtStatusWord(x), bits=[];
 if(x&&x.early_unpublished)bits.push('<span class="tag new" title="'+esc(x.source_label||'Предварительный источник')+'">не опубликован</span>');
 if(status)bits.push('<span class="tag" title="Статус города">'+esc(status)+'</span>');
 // Дата проекта решения нужна прямо в списке: одинаково «Планируемыми»
 // выглядят и свежий документ 2026 года, и площадка с решением нескольких
 // летней давности. Поле уже приходит из сопоставления mos.ru и для строк
 // без карточки, и для карточек, к которым решение привязано.
 if(x&&x.draft_decision_at){
  bits.push('<span class="tag" title="'+esc(
    'Проект решения опубликован '+krtCityDay(x.draft_decision_at)
    +(x.draft_decision_url?' · источник mos.ru':'')
  )+'">решение '+esc(krtCityDay(x.draft_decision_at))+'</span>');
 }
 if(stage.key==='taken'){
  bits.push('<span class="tag warn" title="'+esc((stage.why||[]).join('; '))+'">площадка занята</span>');
 }
 return bits.join('');
}

function krtInvestmentRatingCell(slug){
 const rank=(state.krtRank||{})[slug]||{},r=rank.investment_rating||{};
 const coverage=Number(r.coverage_pct);
 const score=r.display_score;
 const names={llcr:'LLCR',price:'цена',absorption:'поглощение',burden:'нагрузка'};
 const imputed=(r.imputed||[]).map(x=>names[x.component]||x.component).filter(Boolean);
 // Отложенная составляющая — та, чьей медианы у каталога не хватает на ответ:
 // балл посчитан по остальным. Не показанная, она читалась бы как полный балл.
 const held=(r.deferred||[]).filter(x=>x&&x.component);
 if(score!==null&&score!==undefined&&Number.isFinite(Number(score))){
  const quality=Number.isFinite(coverage)?' · '+coverage+'% факта':'';
  const estimate=imputed.length?' · медиана: '+esc(imputed.join(', ')):'';
  // Общий ориентир сменили, а строку ещё не пересчитали — её балл посчитан при
  // другой цене и сравнивать его с соседними наравне нельзя.
  const target=Number(rank.investment_rating_target_rub_sqm),now=Number(state.krtRatingTarget);
  const stale=Number.isFinite(target)&&Number.isFinite(now)&&now>0&&Math.abs(target-now)>0.5
   ?' · <span style="color:var(--warn)">при ориентире '+esc(Math.round(target).toLocaleString('ru-RU'))+' ₽/м², ждёт пересчёта</span>':'';
  const waiting=held.length?' · <span title="'+esc(held.map(x=>String(x.reason||'')).join('; '))
   +'">без составляющей: '+esc(held.map(x=>names[x.component]||x.component).join(', '))+'</span>':'';
  return '<b>'+esc(Math.round(Number(score)))+'</b><div class="source">/100'+quality+estimate+waiting+stale+'</div>';
 }
 // Балл прежней методики сервер не выдаёт за нынешний: пусто и названо почему.
 if(r.stale_methodology)return '<b>—</b><div class="source">'+esc(r.reason||'не пересчитано по текущей методике')+'</div>';
 if(Number.isFinite(coverage)&&coverage>0){
  const missing=(r.missing||[]).map(x=>names[x]||x).join(', ');
  return '<b>—</b><div class="source">'+coverage+'% факта'+(missing?' · нет даже медианы: '+esc(missing):'')+'</div>';
 }
 return '<b>—</b><div class="source">ещё не рассчитан</div>';
}
function krtDecisionDateCell(x){
 if(x.early_unpublished){
  const date=esc(x.signal_date||'дата не указана');
  const source=esc(x.signal_source||x.source_label||'предварительный источник');
  return '<b style="white-space:nowrap">'+date+'</b><div class="source" style="margin:2px 0 0;color:var(--warn)" title="'+esc(x.source_label||source)+'">ранний сигнал · '+source+'</div>';
 }
 const at=Number(x.draft_decision_at||0);
 if(!at)return '<span class="source" style="margin:0">—</span>';
 const label=krtCityDay(at);
 const url=String(x.draft_decision_url||'').trim();
 const date='<span style="white-space:nowrap;font-weight:500">'+esc(label)+'</span>';
 return url
  ? '<a href="'+esc(url)+'" target="_blank" rel="noopener" onclick="event.stopPropagation()" title="Открыть проект решения на mos.ru">'+date+'</a>'
  : date;
}

function renderKrt(){const a=state.krtFiltered,body=$('krtRows');body.innerHTML='';renderKrtFilterNote();$('krtEmpty').style.display=a.length?'none':'grid';$('krtCount').textContent=a.length;
 // Плитка показывает ОТОБРАННОЕ, а подписана была просто «проектов»: на экране
 // 58 при 577 в каталоге, и это читается как пропавший каталог (владелец,
 // 01.09.2026: «в КРТ осталось 58 объектов, как так»). Число, названное не тем
 // именем, выглядит посчитанным — и проверить его нечем.
 const whole=(state.krt||[]).length;
 // Схлопнутое называется У ЧИСЛА, которое из-за него упало. Строка снимка под
 // картой это уже говорила, а владелец смотрел на плитку и спросил «куда делись
 // 38 КРТ?» (06.09.2026): ответ был двумя блоками ниже, среди служебных сведений
 // о снимке, и на вопрос, заданный плиткой, не отвечал.
 const twice=Number(state.krtSecondPublications||0);
 const gone=twice?' · схлопнуто '+twice+' вторых публикаций одного документа':'';
 $('krtCountNote').textContent=(whole&&whole!==a.length
   ? 'проектов в отборе · всего в каталоге '+whole : 'проектов')+gone;
 $('krtCountNote').title=twice
   ? 'Проект решения о КРТ город публикует дважды — в разделе ДГИ и в разделе '
     +'ДИПП. Это одна и та же бумага, поэтому строка одна: адрес второй '
     +'публикации стоит в её карточке. Площадки при этом не потеряны.' : '';$('krtArea').textContent=sumKrt(a,'area_ha',1);$('krtHousing').textContent=sumKrt(a,'housing_gfa_sqm',0);$('krtGfa').textContent=sumKrt(a,'total_gfa_sqm',0);a.forEach(x=>{const sc=krtScore(x),model=state.krtModels[x.slug],light=model?.traffic_light,tr=document.createElement('tr');
 const title=sc.counted?`Потенциал по ТЭП ${sc.base}; расчёт снял ${sc.cut}%. ${light?.label||''}`:('Балл по ТЭП; модель ещё не считалась'+(sc.reason?'. '+sc.reason:''));
 const fresh=x.is_new?'<span class="tag new" title="Появилась в каталоге недавно">новое</span>':'';
 // Строка без карточки честно говорит, чего у неё нет: ТЭП, балла и модели.
 // Без метки прочерки в половине колонок читаются как «не посчитали», а это
 // «в каталоге города её ещё нет».
 const tender=krtTenderMark(x);
 // Метка называет документ, а не его отсутствие: «без карточки» — это про наш
 // каталог, а на mos.ru лежит проект решения, и это не решение (владелец,
 // 31.08.2026). Отсутствие карточки — следствие, и оно в подсказке.
 // Реновация и застройщик — с официальной карточки, прочитанной прогоном.
 // Видеть их можно было только внутри открытой площадки: «а где поиск
 // публичной информации и реновация в таблице?» (владелец, 01.09.2026).
 const marks=krtMarks(x);
 // Метка называет и то, откуда взялись цифры: у площадки без карточки они
 // из самого PDF решения на mos.ru — площадь территории, предельная СПП,
 // площадь квартир. Прежде их не было вовсе, и строка стояла с прочерками, а
 // карточка писала «0/100 · ТЭП не указан» при опубликованном документе
 // (владелец, 04.09.2026: «на самом mos.ru уже появилось pdf решения, а мы
 // его не видим и пишем в блоке КРТ что 0»).
 const nocard=x.no_card?'<span class="tag warn" title="'+esc('Проект решения о КРТ опубликован'
  +(x.draft_decision_at?' '+krtCityDay(x.draft_decision_at):'')
  +'. Решение ещё не принято — город собирает мнения правообладателей. Карточки в каталоге krt.mos.ru нет; '
  +krtTepSourceNote(x))+'">только проект решения</span>':'';
 tr.innerHTML=`<td><div class="lotname"><span>${esc(x.name)}</span><div class="krt-tags">${fresh}${krtNameFlags(x)}${tender}${nocard}${marks}</div></div><div class="source">${esc(krtBroken(x)?'разбор карточки съехал на поле — округ и ТЭП не показаны':[x.okrug,x.district].filter(Boolean).join(' · '))}</div></td><td>${krtDecisionDateCell(x)}</td><td class="money">${krtInvestmentRatingCell(x.slug)}</td><td class="money">${krtRankCell(x.slug)}</td><td class="money">${krtModelCell(x.slug,'llcr')}</td><td class="money">${krtModelCell(x.slug,'margin')}</td><td class="money">${krtMarketPriceCell(x.slug)}</td><td>${krtBroken(x)?krtUnparsedCell(x):(x.area_ha?esc(x.area_ha+' га'):'—')}</td><td>${krtBroken(x)?krtUnparsedCell(x):fmtArea(x.total_gfa_sqm)}</td><td>${krtBroken(x)?krtUnparsedCell(x):fmtArea(x.housing_gfa_sqm)}</td>`;tr.onclick=()=>selectKrt(x);body.appendChild(tr)});renderAskContext();syncTopScroll()}
// Балл — потолок цены входа на метр продаваемой (решение владельца,
// 23.08.2026). На метр, а не в абсолюте: потолок в рублях выгоден крупным
// площадкам просто по размеру. Пустая ячейка значит «не посчитали», и это не
// то же самое, что «не выдерживает», — поэтому у неё своя подпись.
// Картинка участка. Границы У БОЛЬШИНСТВА площадок ЕСТЬ: файл карты реестра
// (`map2025.json`) несёт полигон каждой — их рисуем настоящим контуром. Прежняя
// оговорка «каталог границ не публикует» была верна, пока каталог читался
// разметкой, и осталась на экране после смены источника: карточка объявляла
// приближением ровно то, что приехало официальным полигоном. Чего в файле нет
// (35 площадок из 282 на 03.09.2026), то остаётся геокодированной точкой — и
// тогда мы НЕ рисуем фигуру «примерной площади»: квадрат или круг на карте
// читается как контур, и по нему начнут мерить пятно застройки. Подложку отдаёт движковый `/land/basemap` тем же
// меркаторным bbox, в котором мы ставим метку, — совмещать в браузере нечего.
// Кадастровый слой `/land/map-image` для этого масштаба не годится: он верен
// на двухстах метрах карточки участка, а на километре даёт клубок границ ЕГРН
// без улиц и названий.
const MERC=20037508.342789244;
const mercX=lon=>lon*MERC/180;
const mercY=lat=>Math.log(Math.tan((90+lat)*Math.PI/360))*MERC/Math.PI;
// Карта живёт в карточке и появляется сразу при выборе территории: ради одной
// картинки гонять весь отчёт рынка незачем. Точку отдаёт `/auctions/krt/{slug}/point`
// — тот же геокодер движка и тот же кэш.
async function loadKrtPoint(x){
 const box=document.getElementById('krtMapBox');
 if(!box)return;
 try{
  const d=await askJson('/auctions/krt/'+encodeURIComponent(x.slug)+'/point',{cache:'no-store'});
  box.innerHTML=krtSiteMap(d,d.area_ha!=null?d.area_ha:x.area_ha);
  krtOutlineNote(d.geometry_status);
 }catch(e){
  // Не построилась — значит надо сказать, что именно не сработало, и оставить
  // первоисточник. Пустое место читается как «карты тут не бывает».
  box.innerHTML='<div class="section"><h3>Участок на карте</h3>'
   +'<div class="notice warn">Карта не построена: '+esc(e.message||e)
   +'</div>'+krtNspdLink('')+'</div>';
  krtOutlineNote('');
 }
}
// Чем очерчена площадка — ответ маршрута, а не постоянная строка. Оговорка
// «официальный полигон пока не получен» стояла у ВСЕХ площадок и после того,
// как файл карты реестра принёс контуры: она объявляла приближением ровно то,
// что приехало официальным полигоном (правило «оговорка про источник обязана
// пережить смену источника»). Не спросили — так и сказано: «не знаем» и
// «границ нет» на экране не одно и то же.
function krtOutlineNote(status){
 const box=document.getElementById('krtOutlineNote');
 if(!box)return;
 const said={
  official_polygon:['notice','Границы — официальный полигон файла карты реестра КРТ '
   +'(krt.mos.ru). Контур нарисован по нему, приближения здесь нет.'],
  official_centre_only:['notice warn','В файле карты реестра у площадки есть центр, но нет '
   +'полигона границ. Анализ идёт от точки — контура нет.'],
  decision_parcels:['notice','Площадки нет в файле карты реестра. Контур собран из участков '
   +'ЕГРН, перечисленных в проекте решения о КРТ на mos.ru: это состав территории по '
   +'документу, а не официальный полигон её границ. Здания перечня контур не задают.'],
  geocoded_point:['notice warn','Площадки нет в файле карты реестра, а перечня участков в '
   +'проекте решения не нашлось: точка поставлена геокодером по адресу, контура нет. '
   +'Анализ помечает это приближение.'],
  not_published_in_catalogue:['notice warn','Каталог по этой площадке границ не отдал — '
   +'анализ идёт от точки.']
 }[String(status||'')]||['notice','Границы не спрошены: карта не строилась.'];
 box.className=said[0];
 box.textContent=said[1];
}
// Ссылка на публичную карту НСПД. Адрес собирает движок и присылает готовым —
// координаты там в веб-меркаторе, и второй пересчёт здесь разошёлся бы с первым
// молча. Пустой адрес — общая карта, а не выдуманная точка.
function krtNspdLink(url){
 const href=url||'https://nspd.gov.ru/map?thematic=PKK';
 return '<div class="source" style="margin-top:7px">Первоисточник: '
  +'<a href="'+esc(href)+'" target="_blank" rel="noopener">публичная кадастровая карта НСПД</a>'
  +(url?'':' — точка не определена, карта откроется без неё')+'</div>';
}
function krtSiteMap(subject,areaHa){
 const lat=Number(subject&&subject.latitude), lon=Number(subject&&subject.longitude);
 if(!Number.isFinite(lat)||!Number.isFinite(lon))
  return '<div class="section"><h3>Участок на карте</h3>'
   +'<div class="notice warn">Точка участка не определена — карта не построена. '
   +'Геокодер не нашёл адрес территории.</div>'
   +krtNspdLink(subject&&subject.nspd_url)+'</div>';
 // Официальный контур из файла карты реестра — рисуется поверх подложки в тех
 // же метрах меркатора, в которых она склеена: совмещать нечего. Прежде здесь
 // стояла одна метка по геокодированному адресу с оговоркой «полигон не
 // публикуется» — а файл карты несёт полигон каждой площадки (владелец,
 // 02.09.2026).
 const rings=(subject&&Array.isArray(subject.rings_merc)?subject.rings_merc:[]).filter(r=>Array.isArray(r)&&r.length>=3);
 // Меркатор растягивает метры к северу — поправка по широте, иначе кадр
 // окажется уже заявленного и масштабная линейка соврёт.
 const k=1/Math.cos(lat*Math.PI/180);
 let side, cx, cy;
 if(rings.length){
  const pts=rings.flat();
  const xs=pts.map(p=>p[0]), ys=pts.map(p=>p[1]);
  const w=Math.max(...xs)-Math.min(...xs), h=Math.max(...ys)-Math.min(...ys);
  cx=(Math.max(...xs)+Math.min(...xs))/2; cy=(Math.max(...ys)+Math.min(...ys))/2;
  // Кадр — контур с запасом в 1,6 раза по большей стороне, не меньше 600 м.
  side=Math.max(600*k, Math.max(w,h)*1.6)/k;
 }else{
  // Кадр по площади: сторона квадрата такой же площади, с запасом в 2,5 раза,
  // чтобы было видно окружение. Меньше 600 м не берём — на 300 м улиц не видно.
  side=Math.max(600, Math.sqrt(Math.max(1,Number(areaHa)||1)*10000)*2.5);
  cx=mercX(lon); cy=mercY(lat);
 }
 const half=side/2, hx=half*k, hy=half*k;
 const ax=cx-hx, ay=cy-hy, bx=cx+hx, by=cy+hy;
 const bbox=[ax,ay,bx,by].join(',');
 const src='/land/basemap?'+new URLSearchParams({bbox:bbox,width:'900'});
 const scale=Math.round(side/4/50)*50||100;
 const scalePct=(scale/side*100).toFixed(1);
 // Контур в долях кадра: SVG растягивается вместе с картинкой.
 const W=1000, H=1000;
 const px=x=>(x-ax)/(bx-ax)*W, py=y=>(by-y)/(by-ay)*H;
 const outline=rings.length
  ?`<svg viewBox="0 0 ${W} ${H}" preserveAspectRatio="none" style="position:absolute;left:0;top:0;width:100%;height:100%;pointer-events:none">`
    +`<path d="${rings.map(ring=>'M'+ring.map(p=>px(p[0]).toFixed(1)+' '+py(p[1]).toFixed(1)).join('L')+'Z').join(' ')}" fill="#C0392B" fill-opacity="0.22" stroke="#C0392B" stroke-width="3" vector-effect="non-scaling-stroke"/></svg>`
  :'';
 const marker=rings.length?'':`<span style="position:absolute;left:50%;top:50%;width:14px;height:14px;margin:-7px 0 0 -7px;
                border:3px solid #b3261e;border-radius:50%;background:rgba(255,255,255,.65)"></span>`;
 // Живая карта — та же, что у карточки участка (`openLandMap` движка), с этим
 // контуром. Без движка остаётся кадр OpenStreetMap с меткой.
 const liveId='krtSiteLive'+Math.random().toString(36).slice(2,8);
 if(rings.length&&typeof openLandMap==='function'){
  setTimeout(()=>{const b=document.getElementById(liveId);if(!b)return;b.onclick=()=>openLandMap({
   shapes:[{rings:rings,colour:'#C0392B',key:String(subject.slug||''),title:String(subject.address||'')+(areaHa?' — '+areaHa+' га':'')}],
   title:String(subject.address||'Территория КРТ'),
   note:(subject.geometry_status==='decision_parcels'
    ?'Границы — участки ЕГРН из перечня проекта решения о КРТ (mos.ru), не официальный полигон; подложка — OpenStreetMap. Тяните карту, колесо — увеличение.'
    :'Границы — официальный реестр КРТ (файл карты krt.mos.ru), подложка — OpenStreetMap. Тяните карту, колесо — увеличение.')})},0);
 }
 // Чем опознана точка, говорит сам разбор: «по отдельному адресу», «по
 // району», «по запросу каталога». Прежде здесь стояла своя оценка точности
 // геокодера — а точка теперь берётся тем же путём, что и точка отчёта, и
 // объяснение приезжает вместе с ней.
 // Подпись говорит про КАРТИНКУ — площадь по каталогу и размер кадра. ЧЕМ
 // очерчена площадка (официальный полигон реестра, состав территории по
 // документу или одна точка), говорит `krtOutlineNote` — ответ маршрута,
 // стоящий прямо под картой. Пока карта лежала складкой во второй группе, а
 // оговорка в блоке ТЭП, обе строки были нужны; рядом они стали одним и тем
 // же, сказанным дважды подряд.
 const notes=Array.isArray(subject&&subject.notes)?subject.notes:[];
 const delta=Math.max(0.003,side/111000), bboxGeo=[lon-delta,lat-delta,lon+delta,lat+delta].join(',');
 const interactive='https://www.openstreetmap.org/export/embed.html?'+new URLSearchParams({bbox:bboxGeo,layer:'mapnik',marker:lat+','+lon});
 const liveBlock=(rings.length&&typeof openLandMap==='function')
  ?`<div class="source" style="margin:6px 0"><button type="button" id="${liveId}" class="pdfbtn">Открыть живую карту — двигать и приближать</button></div>`
  :`<details open><summary style="cursor:pointer;font-weight:700;padding:8px 0">Раскрыть интерактивную карту</summary>
   <iframe src="${interactive}" title="Интерактивная карта территории КРТ" style="width:100%;height:330px;border:1px solid #e3e3e0" loading="lazy"></iframe>
  </details>`;
 return `<div class="section"><h3>Участок на карте</h3>
  ${liveBlock}
  <div style="position:relative;border:1px solid #e3e3e0;overflow:hidden">
   <img src="${src}" alt="Карта окрестностей участка" style="display:block;width:100%"
        onerror="this.parentNode.innerHTML='<div class=\'empty\' style=\'padding:26px\'>Подложка карты не ответила. Участок виден на НСПД — ссылка ниже.</div>'">
   ${outline}${marker}
   <div style="position:absolute;left:12px;bottom:12px;background:rgba(255,255,255,.9);
               padding:4px 8px;font-size:11px;display:flex;align-items:center;gap:7px">
    <span style="display:block;height:3px;background:#222;width:${scalePct}%;min-width:34px"></span>
    <span>${scale} м</span>
   </div>
  </div>
  <div class="source" style="margin-top:7px">${rings.length
   ?`Контур площадки${areaHa?', по каталогу '+areaHa+' га':''}; кадр ${Math.round(side)} м.`
   :`Метка — геокодированный центр территории, кадр ${Math.round(side)} м. Контур не показан: по метке пятно застройки не мерить.`}</div>
  ${notes.length?`<div class="source" style="margin-top:5px">${notes.map(esc).join('<br>')}</div>`:''}
  ${krtNspdLink(subject&&subject.nspd_url)}
 </div>`;
}
// Число посчитанной модели в таблице. Прочерк — «модель не считалась», и это
// не ноль: строку с прочерком нельзя ставить рядом с настоящим нулём.
// Цена, которую город УЖЕ назвал: начальная цена аукциона из живого лота или
// из распознанного распоряжения. Пока её не было на экране рядом с потолком,
// строка Варшавского ш., вл. 37 читалась как «проходит»: LLCR 1,21x и потолок
// 994 млн — при том что заявки идут на 2 404 млн (владелец, 04.09.2026: «по
// цене чушь полная, при торгах с 2,4 лимит стоит 1»). Числа верны оба, неверно
// было молчание между ними.
function krtAnnouncedEntryPriceText(x){
 const order=krtCityOrder(x);
 const price=order&&Number(order.start_price_rub);
 if(!Number.isFinite(price)||price<=0)return '';
 return 'Начальная цена по распоряжению '+krtOrderName(order)
   +(order.published_at?' от '+krtCityDay(order.published_at):'')
   +': '+new Intl.NumberFormat('ru-RU').format(price)+' ₽ · историческая цена, не текущая цена торгов';
}
function krtAskingPrice(x){
 const now=Date.now(), live=(krtLots(x)||[]).filter(v=>v.verification_state==='verified'&&v.last_verified_at&&Date.parse(v.deadline_iso||'')>=now&&v.price_basis==='current_price_rub'&&typeof v.price_rub==='number'&&Number.isFinite(v.price_rub)&&v.price_rub>0).sort((a,b)=>a.price_rub-b.price_rub)[0];
 if(live)
  return {mln:Number(live.price_rub)/1e6, from:'лот на торгах'+(live.source?' · '+live.source:'')};
 // City order is an archival announced price, not a current auction quote.
 return null;
}
// Потолок посчитан при НУЛЕВОЙ цене входа: модель скрининга ставит
// `purchase_price_mln = 0` и ищет, сколько проект способен заплатить при LLCR
// 1,20x. Значит LLCR и маржа в строке — «при бесплатном участке», и рядом с
// объявленной ценой это надо говорить вслух, а не подразумевать.
function krtPriceVerdict(x){
 const rank=state.krtRank[x.slug]||{};
 const asking=krtAskingPrice(x);
 const ceiling=rank.entry_capacity_mln;
 if(!asking)return null;
 // Цена названа и модель по ней посчитана — тогда и отвечаем ею. Потолок
 // говорит «проходит или нет» по порогу 1,20x и молчит о том, ЧТО выходит по
 // этой цене; сравнение с потолком остаётся ниже, когда второго прогона нет.
 const priced=rank.at_asking_price;
 if(priced&&priced.project_llcr_x!==null&&priced.project_llcr_x!==undefined
    &&Math.abs(Number(priced.exact_price_mln??priced.price_mln)-Number(asking.mln))<0.000001){
  const llcr=Number(priced.project_llcr_x);
  return {asking:asking, ceiling:(ceiling===null||ceiling===undefined?null:Number(ceiling)),
          over:!priced.passes, modelled:true,
          text:'по цене торгов '+fmtMln(priced.price_mln)+' модель даёт LLCR '
               +llcr.toFixed(2)+'x и маржу '+Number(priced.margin_pct||0).toFixed(1)+'%'
               +(priced.passes?' — проходит':' — не проходит порог 1,20x')};
 }
 if(ceiling===null||ceiling===undefined)
  return {asking:asking, ceiling:null, over:false,
          text:'цена торгов '+fmtMln(asking.mln)+' · потолок входа не подобран'};
 const over=asking.mln>Number(ceiling);
 return {asking:asking, ceiling:Number(ceiling), over:over,
         text:'цена торгов '+fmtMln(asking.mln)+' против потолка '+fmtMln(Number(ceiling))
              +(over?' — по этой цене проект не проходит':' — умещается в потолок')};
}

// Съезд разбора решают в одном месте на обе половины экрана: строку рейтинга
// он тоже помечает, и без этого таблица показывала два разных ответа об одной
// площадке — колонки ТЭП «не разобрано», а рядом LLCR 1,10x и маржа 8,7%,
// посчитанные на тех же съехавших числах.
function krtBrokenSlug(slug){
 const row=state.krtRank[slug];
 if(row&&row.parse_problem)return String(row.parse_problem);
 const site=(state.krt||[]).find(one=>one.slug===slug);
 return site&&site.parse_problem?String(site.parse_problem):'';
}
function krtModelCell(slug,key){
 const raw=state.krtRank[slug];
 if(raw&&state.krtRules&&Number(raw.rules_version||0)<Number(state.krtRules))
  return '<span class="source" title="Строка посчитана прежней методикой">нужен пересчёт</span>';
 const row=krtFreshRank(slug);
 if(krtBrokenSlug(slug))
  return `<span class="source" title="${esc('Посчитано на съехавших числах: '+krtBrokenSlug(slug))}">не разобрано</span>`;
 if(!row||!row.available)return '<span class="source">—</span>';
 const value=key==='llcr'?row.project_llcr_x:row.margin_pct;
 if(value===null||value===undefined)return '<span class="source">—</span>';
 if(key==='llcr'){
  const weakest=row.weakest_phase_llcr_x;
  const tone=Number(value)>=1.2?'ok':(Number(value)>=1.0?'warn':'bad');
  const tail=(weakest!==null&&weakest!==undefined&&Number(weakest)<Number(value))
   ? `<div class="source">слабейшая очередь ${Number(weakest).toFixed(2)}x</div>` : '';
  return `<b class="fit ${tone}" style="padding:0">${Number(value).toFixed(2)}x</b>${tail}`
   +'<div class="source">при цене входа 0</div>';
 }
 return `<b>${Number(value).toFixed(1)}%</b>`;
}
function krtMarketPriceCell(slug){
 const raw=state.krtRank[slug];
 if(raw&&state.krtRules&&Number(raw.rules_version||0)<Number(state.krtRules))
  return '<span class="source" title="Старую цену окружения не показываем как текущую">нужен пересчёт</span>';
 const row=krtFreshRank(slug);
 if(!row||!row.available)return '<span class="source">—</span>';
 const value=row.surrounding_price_rub_sqm;
 if(value===null||value===undefined)return '<span class="source" title="Рыночный отчёт не определил текущую цену окружения">н/д</span>';
 return `<b>${new Intl.NumberFormat('ru-RU',{maximumFractionDigits:0}).format(Number(value))}</b><div class="source">₽/м²</div>`;
}
function krtRankCell(slug){
 const raw=state.krtRank[slug];
 if(raw&&state.krtRules&&Number(raw.rules_version||0)<Number(state.krtRules))
  return '<span class="source" title="Строка посчитана прежней методикой">нужен пересчёт</span>';
 const row=krtFreshRank(slug);
 if(krtBrokenSlug(slug))
  return `<span class="source" title="${esc('Посчитано на съехавших числах: '+krtBrokenSlug(slug))}">не разобрано</span>`;
 if(!row)return '<span class="source">не оценён</span>';
 if(!row.available)return `<span class="source" title="${esc(row.reason||'')}">не посчитан</span>`;
 const per=row.entry_capacity_rub_per_sqm;
 if(per===null||per===undefined){
  const upper=row.entry_capacity_upper_bound_rub_per_sqm;
  if(upper!==null&&upper!==undefined){
   const total=row.entry_capacity_upper_bound_mln!=null
    ?`<span class="source">не более ${esc(fmtMln(row.entry_capacity_upper_bound_mln))} до прочих обязательств</span>`:'';
   return `<b title="${esc(row.entry_capacity_reason||'')}">≤ ${new Intl.NumberFormat('ru-RU').format(Number(upper))} ₽/м²</b>${total}`;
  }
  return `<span class="source" title="${esc(row.entry_capacity_reason||'')}">потолок не определён</span>`;
 }
 const total=row.entry_capacity_mln!=null?`<span class="source">всего ${esc(fmtMln(row.entry_capacity_mln))}</span>`:'';
 const site=(state.krt||[]).find(one=>one.slug===slug);
 const verdict=site?krtPriceVerdict(site):null;
 const said=verdict&&verdict.asking
  ? `<div class="source${verdict.over?' warn':''}" title="${esc(verdict.text)}">${verdict.over?'торги выше потолка':'торги в пределах потолка'}</div>` : '';
 return `<b>${new Intl.NumberFormat('ru-RU').format(per)} ₽/м²</b>${total}${said}`;
}
// Ход показывается тем, что есть: сколько посчитано из скольких, что считается
// сейчас, сколько секунд идёт. Ожидание без признака работы читается как
// внезапность, а прогон по каталогу идёт минутами.
// Плановый пересчёт называется отдельной строкой: когда был последний полный,
// когда следующий и почему не прошёл. Дата «оценка от …» меняется от любой
// открытой карточки и на вопрос «пересчитывалось ли по расписанию» не отвечает.
function krtScheduleText(s){
 if(!s)return '';
 const at=v=>v?new Date(v*1000).toLocaleString('ru-RU',{day:'numeric',month:'long',hour:'2-digit',minute:'2-digit'}):'';
 const last=s.last_completed_at?`Последний полный пересчёт по расписанию — ${esc(at(s.last_completed_at))}.`
  :'Полного пересчёта по расписанию ещё не было.';
 const next=`Следующий — ${esc(at(s.next_at))}.`;
 if(!s.due)return `${last} ${next}`;
 const since=`Пересчёт должен был начаться ${esc(at(s.due_since))}`;
 const part=s.total?` Посчитано ${s.done} из ${s.total}`+(s.failed?`, не удалось ${s.failed}`:'')+'.':'';
 const restarts=s.restarts?` Перезапусков сервера во время пересчёта: ${s.restarts}; после каждого счёт продолжался с того места, где остановился.`:'';
 if(s.blocked)return `${last} ${since}, но на этом сервере он не идёт: ${esc(s.blocked)}.`;
 if(s.running)return `${last} Идёт пересчёт по расписанию.${part}${restarts}`;
 if(s.stop_reason)return `${last} ${since}, но остановился. Причина: ${esc(s.stop_reason)}.${part} Повторная попытка — через несколько минут.`;
 if(s.waiting_for_other_run)return `${last} ${since} и ждёт своей очереди: сейчас идёт другой пересчёт или сервер только что перезапустился.${part}`;
 if(s.interrupted)return `${last} ${since}; его прервал перезапуск сервера.${part} Он продолжится с того же места в ближайшие минуты.${restarts}`;
 return `${last} ${since} и начнётся в ближайшие минуты.${part}`;
}
function renderKrtRankStatus(){
 const box=$('krtRankStatus'),p=state.krtRankProgress,sched=krtScheduleText(state.krtSchedule);
 if(!box)return;
 if(!p||(!p.running&&!p.running_elsewhere&&!p.total&&!p.updated_at)){
  if(!sched){box.style.display='none';return}
  box.style.display='';
  const s=state.krtSchedule||{};
  box.className=(s.due&&!s.running)?'notice warn':'notice';
  box.innerHTML=sched;
  return;
 }
 box.style.display='';
 const tail=sched?`<div class="krt-schedule">${sched}</div>`:'';
 // Прогон ведёт один воркер из двух, и ход виден только ему. Второй молчал бы
 // — а молчание после нажатой кнопки читается как поломка.
 if(!p.running&&p.running_elsewhere){
  const when=p.updated_at?new Date(p.updated_at*1000).toLocaleString('ru-RU'):'';
  box.className='notice';
  box.innerHTML='<span class="spinner"></span>Прогон идёт в соседнем процессе — сколько посчитано, отсюда не видно. '
   +'Строки появляются в таблице по мере счёта'+(when?`, обновлено ${esc(when)}`:'')+'.'+tail;
  return;
 }
 if(p.running){
  const left=p.current?` · сейчас: ${esc(p.current)}`:'';
  const failed=p.failed?` · не посчитано: ${p.failed}`:'';
  box.className='notice';
  const how=p.scheduled?'по расписанию':'по вашей кнопке';
  box.innerHTML=`<span class="spinner"></span>Считаю модель ${how}: ${p.done} из ${p.total} · ${p.elapsed_seconds||0} с${left}${failed}`+tail;
  return;
 }
 const when=p.updated_at?new Date(p.updated_at*1000).toLocaleString('ru-RU'):'';
 const failed=p.failed?` Не посчитано: ${p.failed}.`:'';
 box.className=p.stale?'notice warn':'notice';
 // Счёт идёт сам раз в неделю — это надо сказать, иначе кнопку жмут каждый
 // раз и ждут минуты на пустом месте.
 box.innerHTML=`Оценка модели по каталогу от ${esc(when)}.${failed}`
  +' Каталог обновляется и пересчитывается сам раз в неделю; кнопка нужна, '
  +'только если хотите пересчитать отобранное прямо сейчас.'
  +(p.stale?' Данные старше суток.':'')+tail;
 const s=state.krtSchedule||{};
 if(s.due&&!s.running)box.className='notice warn';
}
async function loadKrtRanking(){
 try{
  const d=await askJson('/auctions/krt/ranking',{cache:'no-store'});
  state.krtRatingTarget=Number(d.investment_rating_target_rub_sqm)||null;
  state.krtRank={};(d.rows||[]).forEach(row=>{state.krtRank[row.slug]=row;
   if(row.available&&row.traffic_light)state.krtModels[row.slug]={traffic_light:row.traffic_light}});
  state.krtRankProgress=d.progress||null;state.krtSchedule=d.schedule||null;
  const targetInput=$('krtRatingTarget');
  if(targetInput&&document.activeElement!==targetInput&&d.investment_rating_target_rub_sqm){
   targetInput.value=String(Math.round(Number(d.investment_rating_target_rub_sqm)));
  }
  state.krtRules=Number(d.rules_version||0);state.krtStaleRules=Number(d.stale_rules_count||0);state.krtStaleModel=Number(d.stale_model_count||0);state.krtRecountPlanned=Number(d.recount_planned_count||0);state.krtStaleEngines=Array.isArray(d.stale_model_engines)?d.stale_model_engines:[];state.krtEngine=String(d.engine_version||'');
  // Порядок важен: `renderKrtRankStatus` пишет в узел целиком, то есть
  // сносит всё, что дописали до него. Строка о карточках города
  // добавляется в загрузке каталога — она приходит РАНЬШЕ рейтинга и
  // молча пропадала. Обе приписки идут после того, кто узел переписал.
  renderKrtRankStatus();renderKrt();renderKrtStaleNote();renderKrtStaleModelNote();renderKrtCardsNote();
  clearTimeout(state.krtRankTimer);
  if(d.progress&&(d.progress.running||d.progress.running_elsewhere))state.krtRankTimer=setTimeout(loadKrtRanking,3000);
 }catch(e){const box=$('krtRankStatus');if(box){box.style.display='';box.className='notice warn';box.textContent=String(e.message||e)}}
}
async function startKrtInvestmentRating(){
 const b=$('krtRatingBtn'),box=$('krtRankStatus'),input=$('krtRatingTarget');
 const target=Math.max(1,Number(input&&input.value||600000));
 if(!Number.isFinite(target)||target>10000000){
  if(box){box.style.display='';box.className='notice warn';box.textContent='Укажите ценовой ориентир от 1 до 10 000 000 ₽/м².'}
  return;
 }
 // Уровень каталога это поле НЕ меняет. Прежде кнопка сначала записывала
 // введённое число общей настройкой, и личное «450 000» становилось уровнем
 // всем: каталог целиком оказывался устаревшим и перечитывался чужим
 // ориентиром. Уровень меняет только владелец сервиса, своим ключом; здесь
 // число едет параметром запроса, а сторож `canonical` на сервере не даёт
 // записать в каталог оценку, посчитанную не по уровню каталога.
 const level=Number(state.krtRatingTarget)||0;
 const own=level>0&&Math.abs(target-level)>=0.5;
 // Расхождение называется на экране: молча посчитать «для себя» там, где
 // человек ждал пересчёта каталога, — это ответить не на тот вопрос.
 const scenario=own?' · личный сценарий: уровень каталога '
  +new Intl.NumberFormat('ru-RU').format(Math.round(level))+' ₽/м² не меняется':'';
 // Массово считаем все площадки, куда теоретически ещё можно входить.
 // Статус «В реализации» остаётся справочно и в рейтинг-прогон не входит.
 const source=KRT_EARLY_ONLY?(state.krtFiltered||[]):(state.krt||[]);
 const projects=source.filter(x=>krtStatusKind(x)!=='running'&&x.slug);
 const total=projects.length;
 if(!total){
  if(box){box.style.display='';box.className='notice';box.textContent='Нет площадок вне реализации для расчёта рейтинга.'}
  return;
 }
 b.disabled=true;b.innerHTML='<span class="spinner"></span>Считаю 0/'+total;
 if(box){box.style.display='';box.className='notice';box.textContent='Считаю рейтинг: 0 из '+total+' · ориентир '+new Intl.NumberFormat('ru-RU').format(target)+' ₽/м²'+scenario}
 let done=0,finals=0,estimated=0,partial=0,failed=0,next=0;
 const worker=async()=>{
  while(true){
   const index=next++;if(index>=projects.length)return;
   const x=projects[index];
   try{
    const d=await askJson('/auctions/krt/'+encodeURIComponent(x.slug)+'/investment-score?ensure_model=true&price_target_rub_sqm='+encodeURIComponent(target),{cache:'no-store'}).catch(needLogin);
    const rating=d.rating||d,row=state.krtRank[x.slug]||{slug:x.slug};
    row.investment_rating=rating;
    if(d.absorption){
     row.local_absorption_sqm_month=d.absorption.local_median_sqm_month;
     row.moscow_absorption_sqm_month=d.absorption.moscow_median_sqm_month;
     row.investment_rating_segment=d.absorption.segment;
    }
    state.krtRank[x.slug]=row;
    if(rating&&rating.display_score!==null&&rating.display_score!==undefined){
     finals++;
     if((rating.imputed||[]).length)estimated++;
    }else partial++;
   }catch(e){failed++}
   done++;
   if(done===total||done%4===0){
    b.innerHTML='<span class="spinner"></span>Считаю '+done+'/'+total;
    if(box)box.textContent='Считаю рейтинг: '+done+' из '+total+' · оценок '+finals+' · с медианой '+estimated+' · без оценки '+partial+(failed?' · ошибок '+failed:'');
    renderKrt();
   }
  }
 };
 // Ранние проекты на первом рейтинге сами запускают рынок + модель.
 // Их считаем последовательно: четыре параллельных геокодирования упирались
 // в лимит OSM и оставляли всю пачку с прочерками.
 await Promise.all(Array.from({length:1},()=>worker()));
 renderKrt();
 await loadKrtRanking();
 if(box){
  box.style.display='';box.className=failed?'notice warn':'notice';
  box.textContent=(KRT_EARLY_ONLY?'Ранние проекты: ':'Рейтинг для площадок вне реализации: ')+finals+' оценок, '+estimated+' с медианной подстановкой, '+partial+' без оценки'+(failed?', '+failed+' ошибок':'')+'. Ориентир '+new Intl.NumberFormat('ru-RU').format(target)+' ₽/м².'
   +(own?' Это личный сценарий: в каталоге остался уровень '+new Intl.NumberFormat('ru-RU').format(Math.round(level))+' ₽/м², записанные баллы не менялись.':'');
 }
 b.disabled=false;b.textContent='Пересчитать рейтинги';
}
async function startKrtRanking(onlyStale){
 const b=$('krtRankBtn');b.disabled=true;b.innerHTML='<span class="spinner"></span>Запускаю';
 try{
  // Считаем то, что осталось после фильтра: смотрят перспективные округа и
  // нужный статус, а прогон по всему каталогу — это минуты чужой работы.
  const slugs=(state.krtFiltered||[]).map(v=>v.slug).filter(Boolean);
  const d=await askJson('/auctions/krt/ranking/refresh',{method:'POST',
   headers:{'Content-Type':'application/json'},
   body:JSON.stringify({slugs:slugs,only_stale:!!onlyStale})}).catch(needLogin);
  state.krtRankProgress=d.progress||null;renderKrtRankStatus();loadKrtRanking();
  if(!d.started&&d.reason){const box=$('krtRankStatus');box.style.display='';box.className='notice';box.innerHTML='<span class="spinner"></span>'+esc(d.reason)+'.'}
 }catch(e){const box=$('krtRankStatus');box.style.display='';box.className='notice warn';box.textContent=String(e.message||e)}
 finally{b.disabled=false;b.textContent='Оценить отобранные моделью'}
}
// Пропорции ТЭП. На обычной странице их правят полем во вводных — у человека
// на руках бывает ГПЗУ или АГР со своими долями. До площадки КРТ эта правка не
// доезжала вовсе: скрининг читал умолчания движка напрямую, а в предпосылках
// стояло «по действующей пропорции DevelopAid 65%», как будто выбор сделан.
//
// Формат тот же, что во вводных: «apartments: 90/65» — общая в процентах ГНС,
// продаваемая в процентах общей. Разбирает и отвергает невозможное движок
// (`tep_ratios_applied`), здесь только поле: второй разбор долей разошёлся бы
// с первым, а «общая 120% ГНС» выглядит посчитанной ровно так же, как верная.
function krtRatios(){const el=document.getElementById('krtRatios');return el?el.value.trim():''}
function krtRatioBlock(x){
 const m=state.krtModels[x.slug],r=(m&&m.tep_ratios)||null;
 const raw=r&&r.raw?r.raw:'';
 const now=r?`Сейчас в расчёте: общая ${(r.apartments.total_of_gns*100).toFixed(0)}% ГНС, продаваемая ${(r.apartments.saleable_of_gns*100).toFixed(1)}% ГНС — ${esc(r.apartments.source||'')}.`
             :'Пока не считалось — идут доли DevelopAid: общая 90% ГНС, продаваемая 65% ГНС.';
 const warn=r&&r.warnings&&r.warnings.length
  ?`<div class="notice warn">${r.warnings.map(esc).join('<br>')}</div>`:'';
 const custom=r&&r.custom
  ?'<div class="notice warn">Посчитано на ваших долях. В общий список этот расчёт не попадает: балл там считается по методике, и подменить его разовым допущением значит показать его всем как посчитанный.</div>':'';
 // Раскрытие внутри раскрытия читается как ещё один экран: блок уже лежит
 // внутри «Остальных ТЭП», и второй складки ему не нужно — обычный подзаголовок.
 // Кнопки «Пересчитать» здесь тоже нет: она звала ровно тот же loadKrtMarket,
 // что и «Пересчитать сейчас» выше, то есть два разных имени на одно действие.
 // Доли применяет Enter в поле и та же кнопка — так и написано.
 return `<div id="krtRatioBox"><div class="section"><h3>Пропорции ТЭП${r&&r.custom?' · свои':''}</h3>
  <div class="source" style="margin-bottom:8px">${now}</div>
  <div class="ratio-row"><input id="krtRatios" value="${esc(raw)}" placeholder="apartments: 90/65"></div>
  <div class="source">Общая в % от ГНС, продаваемая в % от общей. Несколько продуктов — через точку с запятой. Пусто — доли DevelopAid. Применяет Enter в поле или кнопка «Пересчитать сейчас» выше.</div>
  ${warn}${custom}</div></div>`;
}
// Одно место, где поле долей связывается с пересчётом: и при первой отрисовке
// карточки, и после каждого пересчёта.
function krtRatioBind(x){
 const inp=document.getElementById('krtRatios');
 if(!inp)return;
 inp.onkeydown=(e)=>{if(e.key==='Enter'){e.preventDefault();loadKrtMarket(x)}};
}
// Числа в блоке — из последнего расчёта, поэтому после пересчёта он
// перерисовывается. Оставь его как есть, и он показывал бы прежние доли рядом
// с новыми числами — обе строки достоверные на вид.
function renderKrtRatios(x){
 const box=document.getElementById('krtRatioBox');
 if(!box)return;
 box.outerHTML=krtRatioBlock(x);
 krtRatioBind(x);
}
function krtRequirementTotals(d){
 const actions=Array.isArray(d?.object_actions)?d.object_actions:[];
 function group(category,countKey,areaKey,knownKey,listKey){
  const selected=actions.filter(v=>v&&v.category===category);
  if(selected.length){const known=selected.filter(v=>Number.isFinite(Number(v.area_sqm))&&Number(v.area_sqm)>0);return{count:selected.length,area:known.reduce((s,v)=>s+Number(v.area_sqm),0),known:known.length}}
  return{count:Number(d?.[countKey]??(d?.[listKey]||[]).length)||0,area:Number(d?.[areaKey])||0,known:Number(d?.[knownKey])||0};
 }
 return{
  demolition:group('demolition','demolition_objects','demolition_area_sqm','demolition_known_area_objects','demolition'),
  conditional:group('demolition_or_reconstruction','conditional_objects','conditional_area_sqm','conditional_known_area_objects','demolition_or_reconstruction'),
  reconstruction:group('reconstruction','reconstruction_objects','reconstruction_area_sqm','reconstruction_known_area_objects','reconstruction'),
  preservation:group('preservation','preservation_objects','preservation_area_sqm','preservation_known_area_objects','preservation'),
  resettlement:Number(d?.resettlement_mentions??(d?.resettlement||[]).length)||0,
 };
}
function krtDutyTotal(v){
 if(!v.count)return 'не найдено';
 const missing=Math.max(0,v.count-v.known),area=v.area>0?fmtArea(v.area)+' известной площади':'площадь не указана';
 return `${v.count} объект(ов) · ${area}${missing?` · без площади: ${missing}`:''}`;
}
function krtRequirementsSummary(d){
 // Одна и та же длинная фраза в трёх строках подряд читается как стена: смысл
 // «не найдено ≠ нет» сказан один раз под таблицей, а в строках стоит короткое.
 const t=krtRequirementTotals(d),res=t.resettlement
  ?`${t.resettlement} упоминани(й) · число квартир и жителей отдельно не опубликовано`
  :'не найдено';
 return `<div class="section"><h3>Сводка обязательств</h3><div class="kv"><div>Снести</div><div>${esc(krtDutyTotal(t.demolition))}</div><div>Снести или реконструировать</div><div>${esc(krtDutyTotal(t.conditional))}</div><div>Реконструировать</div><div>${esc(krtDutyTotal(t.reconstruction))}</div><div>Сохранить</div><div>${esc(krtDutyTotal(t.preservation))}</div><div>Расселить / изъять</div><div>${esc(res)}</div></div><div class="source">«Не найдено» значит «не сказано в опубликованном решении», а не «нет». Площадь суммируется только там, где она указана; непубликуемые значения не считаются нулём.</div></div>`;
}
function renderKrtRequirements(d){
 if(!d.available)return `<div class="section"><h3>Требования КРТ</h3><div class="notice warn">${esc(d.warning||'Официальная карточка временно не ответила.')}</div></div>`;
 const nonHousing=(d.programme||[]).filter(v=>v.category!=='housing_gfa_sqm');
 const programme=nonHousing.length
  ? `<div class="kv">${nonHousing.map(v=>`<div>${esc(v.label)}</div><div>${fmtArea(v.area_sqm)}</div>`).join('')}</div>`
  : '<div class="notice warn">Отдельный объём нежилых объектов в каталоге не опубликован.</div>';
 const cardSource=d.source_url?`<a href="${esc(d.source_url)}" target="_blank" rel="noopener">карточка krt.mos.ru</a>`:'карточка krt.mos.ru';
 const decision=d.decision||{};
 const decisionSource=decision.page_url?` · <a href="${esc(decision.page_url)}" target="_blank" rel="noopener">проект решения mos.ru</a>${decision.pdf_url?` · <a href="${esc(decision.pdf_url)}" target="_blank" rel="noopener">PDF</a>`:''}`:'';
 // Восемь списков подряд открытым текстом — это стена (102 строки на Мира,
 // вл. 122), а восемь плашек «не найдено» подряд — та же стена из молчания.
 // Найденное идёт списками по общему правилу, ненайденное — ОДНОЙ строкой,
 // и она по-прежнему говорит «не опубликовано», а не «нет»: разница та же,
 // что у пустого ответа НСПД.
 const parts=[
  ['Что построить кроме жилья',d.construction],
  ['Что разрешено разместить',d.permitted_uses],
  ['Срок реализации',[krtTermText(d)]],
  ['Что находится на территории сейчас',d.existing],
  ['Что снести',d.demolition],
  ['Что снести или реконструировать',d.demolition_or_reconstruction],
  ['Что реконструировать или сохранить',[...(d.reconstruction||[]),...(d.preservation||[])]],
  ['Расселение и изъятие',d.resettlement]];
 const found=parts.filter(([,v])=>(v||[]).length).map(([t,v])=>krtList(t,v)).join('');
 const silent=parts.filter(([,v])=>!(v||[]).length).map(([t])=>t.toLowerCase());
 const nothing=silent.length
  ? `<div class="source">Не опубликовано в материалах города: ${esc(silent.join('; '))}. Это «не сказано», а не «нет»: договор о КРТ проверяют отдельно.</div>`
  : '';
 return `${krtRequirementsSummary(d)}<div class="section"><h3>Что требуется по КРТ</h3>${programme}</div>
  ${found}${nothing}
  ${d.warning?`<div class="notice warn">${esc(d.warning)}</div>`:''}<div class="source">Источники: ${cardSource}${decisionSource}${d.transport==='read_only_renderer'?' · карточка получена через read-only транспорт':''}</div>`;
}
async function loadKrtRequirements(x){
 const box=document.getElementById('krtRequirementsBox');if(!box)return;
 if(!String(x.status||'').toLowerCase().includes('планируем')){box.innerHTML='';return}
 if(state.krtRequirements[x.slug]){box.innerHTML=renderKrtRequirements(state.krtRequirements[x.slug]);return}
 box.innerHTML='<div class="notice"><span class="spinner"></span>Читаю требования официальной карточки КРТ…</div>';
 try{
  const d=await askJson('/auctions/krt/'+encodeURIComponent(x.slug)+'/requirements',{cache:'no-store'});
  state.krtRequirements[x.slug]=d;
  if(state.selectedKrt&&state.selectedKrt.slug===x.slug)box.innerHTML=renderKrtRequirements(d);
 }catch(e){box.innerHTML=`<div class="notice warn">${esc(e.message||e)}</div>`}
}
// Группа карточки: имя блока и заливка на переходе. Владелец просил «явное
// название блоком и выделение цветом переходов между блоками как заливка в
// таблице экселя» (06.09.2026): без полосы три раздела читались одной лентой,
// в которой вывод, паспорт города и таблицы модели стоят вперемешку.
function krtGroup(step,title,note,body){
 return `<section class="krtgroup g${Number(step)||1}"><header class="krtgroup-head"><span class="krtgroup-step">${Number(step)||1}</span><b>${esc(title)}</b>${note?`<span class="krtgroup-note">${esc(note)}</span>`:''}</header><div class="krtgroup-body">${body}</div></section>`;
}

// Вывод по рынку считает МОДУЛЬ РЫНКА, а не Платон: `analysis.site` собирается
// из соседей арифметикой, и Платон в нём не участвует вовсе. Блок звался
// «Короткий вывод Платона», и рядом с настоящим ответом Платона выходило два
// его мнения об одной площадке, из которых одно посчитано нами (владелец,
// 06.09.2026: «рекомендации одна вверху другая внизу»). Правило то же, что у
// балла: подписан тем, кто считает.
function krtMarketVerdict(d){
 if(!d)return '';
 const peers=d.peers||[],hint=d.price_hint||{},analysis=d.analysis||{},verdict=analysis.site||analysis.overall||{};
 const price=verdict.price_per_sqm||hint.price_per_sqm;
 const headline=verdict.headline||(price?'Рыночный ориентир найден':'Вывод по продукту пока не сложился');
 const summary=verdict.text||(peers.length?'Соседние проекты найдены, но данных об их классе недостаточно для уверенного ответа, что именно здесь строить.':'В выбранном радиусе недостаточно сопоставимых проектов для вывода о продукте и цене.');
 const entry=hint.entry_per_sqm?`Справочно: медиана цен входа соседей (их самые дешёвые лоты) — ${new Intl.NumberFormat('ru-RU').format(hint.entry_per_sqm)} ₽/м². В модель идёт ориентир цены выше, тот же, что рекомендует отчёт о рынке.`:'';
 return `<div class="section"><h3>Что здесь строить и почём</h3><div class="notice"><b>${esc(headline)}</b><div style="margin-top:5px">${esc(summary)}</div>${entry?`<div class="source" style="margin-top:7px">${esc(entry)}</div>`:''}<div class="source" style="margin-top:7px">Считает модуль рынка DevelopAid по соседям — это не ответ Платона.</div></div></div>`;
}

// Светофор модели живёт ЗДЕСЬ, а таблицы — в третьей группе: пока вывод стоял
// над своими же числами, одно и то же говорилось дважды подряд.
function krtModelVerdict(m){
 if(!m||!m.available)
  return `<div class="section"><h3>Предварительный прогон модели</h3><div class="notice warn">${esc(m?.reason||'Модель ещё не рассчитана. «Пересчитать сейчас» посчитает рынок и модель по этой площадке.')}</div></div>`;
 const t=m.traffic_light||{},k=m.metrics||{};
 return `<div class="section"><h3>Предварительный прогон модели</h3><div class="notice"><div class="fit ${esc(t.tone||'warn')}"><span class="light"></span>${esc(m.headline||t.label||'Рассчитано')}</div><div style="margin-top:6px">${esc(m.text||'')}</div><div class="source" style="margin-top:7px">${esc(m.criterion||'')}</div><div class="source">LLCR проекта ${Number.isFinite(Number(k.project_llcr_x))?Number(k.project_llcr_x).toFixed(2)+'x':'—'} · маржа ${Number.isFinite(Number(k.margin_pct))?Number(k.margin_pct).toFixed(1)+'%':'—'}. Числа целиком — в группе 3.</div></div></div>`;
}

// Платон на карточке ОДИН. Блоков с его именем было два: этот и вывод модуля
// рынка выше, — и пустой отвечал рядом с толковым.
function krtPlatoBlock(plato){
 return plato&&plato.text
  ? `<div class="section"><h3>Рекомендация Платона</h3><div class="notice"><div style="white-space:pre-wrap">${esc(plato.text)}</div><div class="source" style="margin-top:7px">Спрошено ${plato.asked_at?new Date(plato.asked_at*1000).toLocaleString('ru-RU'):''} по маркетингу и по модели сразу.</div></div></div>`
  : '<div class="section"><h3>Рекомендация Платона</h3><div class="notice">Не спрошена. Кнопка «Рекомендация Платона» задаёт ему вопрос по этим же числам — маркетингу и модели вместе.</div></div>';
}

// Свежий прогон и сохранённый отчёт приходят разной формой, а рисуются одним
// кодом: две разметки на одни данные расходились уже — свежий прогон рисовал
// вывод по рынку и не рисовал Платона, сохранённый наоборот, и на экране
// выходили два разных ответа об одной площадке.
function krtOutcome(d){
 const stored=('screening' in (d||{}))||('plato' in (d||{}));
 return stored
  ? {model:d.screening||null,market:d.market||null,plato:(d.plato&&d.plato.text)?d.plato:null,when:Number(d.computed_at||0)}
  : {model:(d||{}).model_screening||null,market:d||null,plato:null,when:0};
}
function krtOutcomeHtml(o){
 return krtMarketVerdict(o.market)+krtModelVerdict(o.model)+krtPlatoBlock(o.plato);
}
function krtOutcomeWaiting(){
 return '<div class="section"><h3>Предварительный прогон модели</h3><div class="notice"><span class="spinner"></span>Открываю посчитанный отчёт…</div></div>';
}

function krtPrototypeUrl(x){
 const slug=String((x||{}).slug||'').trim();
 return slug?'/auctions/krt-card/'+encodeURIComponent(slug):'';
}
// Do not reload the iframe or replace model controls.
function syncSelectedKrtTenders(){
 const x=state.selectedKrt;
 if(!x||!state.krtTendersAuthoritative)return;
 x.tender_lots=(state.krtTenders||{})[x.slug]||[];
 const row=(state.krt||[]).find(v=>v.slug===x.slug);
 if(row)row.tender_lots=x.tender_lots;
 const entry=$('krtSelectedEntry'),lots=$('krtSelectedTenders');
 if(entry)entry.innerHTML=krtEntryHead(x);
 if(lots)lots.innerHTML=krtTenderBlock(x);
 const modal=$('krtPrototypeModal'),frame=$('krtPrototypeFrame');
 if(modal&&!modal.classList.contains('hidden')&&frame&&frame.contentWindow)
  frame.contentWindow.postMessage({type:'developaid-krt-tenders-changed',slug:String(x.slug)},location.origin);
}
function openKrtPrototype(x){
 const url=krtPrototypeUrl(x),modal=$('krtPrototypeModal'),frame=$('krtPrototypeFrame');
 if(!url||!modal||!frame)return false;
 state.selectedKrt=x;
 frame.src=url;
 modal.classList.remove('hidden');
 document.body.classList.add('krt-modal-open');
 renderAskContext();
 return true;
}
function closeKrtPrototype(){
 const modal=$('krtPrototypeModal'),frame=$('krtPrototypeFrame');
 if(modal)modal.classList.add('hidden');
 if(frame)frame.src='about:blank';
 document.body.classList.remove('krt-modal-open');
 // Карточка могла записать канонический рейтинг на сервер. Перечитываем
 // общий ranking.json при закрытии, чтобы таблица не оставалась на снимке,
 // который был загружен до открытия карточки.
 loadKrtRanking();
}
function selectKrt(x){state.selectedKrt=x;const prototypeOpened=openKrtPrototype(x);const sc=krtScore(x),fit=sc.fit,cached=state.krtModels[x.slug],planned=String(x.status||'').toLowerCase().includes('планируем');
 // Карточка идёт тремя группами, и порядок назвал владелец (06.09.2026):
 // «сначала выводы общие предварительные, потом данные города что дают, что
 // требуют, потом уже наверное детали предварительного прогона модели и
 // маркетинга по соседям. С явным названием блоком и выделением цветом
 // переходов между блоками как заливка в таблице экселя».
 // Прежде порядок был другой и читался как его отсутствие: паспорт и
 // требования стояли выше экономики, кнопки расчёта — посреди карточки, балл
 // и Платон под ними, а вывод по продукту («что здесь строят и почём») жил
 // третьим блоком в самом низу, у чисел, из которых свёрнут.
 // Внутри групп правила прежние: перечни под раскрытием с числом в заголовке
 // (закрытый список без числа читается как отсутствующий), а одно и то же не
 // говорится дважды — светофор модели и вывод по рынку стоят в первой группе,
 // а таблицы, допущения и соседи — в третьей.
 const speaks=krtDataCheckSpeaks(x);
 const cardSpeaks=krtCardCheckSpeaks(x);
 $('krtSide').innerHTML=`<h2>${esc(x.name)}${x.is_new?'<span class="tag new">новое</span>':''}</h2>`
 +`<div class="sub">${esc(krtSource(x).short)}${[x.okrug,x.district].filter(Boolean).length?' · '+esc([x.okrug,x.district].filter(Boolean).join(' · ')):''}</div>`
 // Карта — не вывод и не данные города, а ответ на «где это вообще»
 // (владелец, 06.09.2026), и он нужен раньше любого суждения. Прежде она
 // лежала складкой во второй группе: чтобы понять, о каком месте речь, надо
 // было сперва прочитать вердикт о нём. Рядом стоит, ЧЕМ очерчено, — у
 // площадки бывает официальный полигон, состав территории по документу или
 // одна точка геокодера, и на картинке они выглядят одинаково уверенно.
 +`<div id="krtMapBox"><div class="notice"><span class="spinner"></span>Строю карту участка…</div></div>`
 +`<div class="notice" id="krtOutlineNote">Границы: читаю файл карты реестра…</div>`
 +krtGroup(1,'Предварительный вывод','что мы про площадку думаем',
   '<div id="krtSelectedEntry">'+krtEntryHead(x)+'</div>'
   +'<div id="krtSelectedTenders">'+krtTenderBlock(x)+'</div>'
   // Громкая проверка данных («сошлось», «расходится») — это вывод, и стоит
   // она ВЫШЕ вердикта: молчащая («сверять не с чем») живёт во второй группе,
   // в «чего не хватает».
   +(speaks?krtDataCheck(x):'')
   // Расхождение двух поверхностей города — громкое: оно про числа, по которым
   // считана модель. Молчащее живёт во второй группе, в «чего не хватает», —
   // постоянная приписка перестаёт читаться.
   +(cardSpeaks?krtCardCheck(x):'')
   +`<div id="krtOutcomeBox">${krtBroken(x)?krtBrokenModelNote(x):(cached?krtOutcomeHtml({model:cached,market:null,plato:null,when:Number(cached.computed_at||0)}):krtOutcomeWaiting())}</div>`
   +`<div class="section"><h3>Насколько этому верить</h3><div class="notice" id="krtScoreBox">${krtScoreBoxHtml(sc)}</div>`
   +`<details class="fold"><summary>Почему такой балл — ${fit.reasons.length+fit.checks.length+sc.cuts.length} пункт(ов)</summary><div class="foldbody"><div class="items">${fit.reasons.map(one=>`<div class="item"><b>Соответствует запросу</b>${esc(one)}</div>`).join('')}${fit.checks.map(one=>`<div class="item"><b>Нужно проверить</b>${esc(one)}</div>`).join('')}${sc.cuts.map(c=>`<div class="item"><b>Балл снижен на ${c.points}%</b>${esc(c.label)}</div>`).join('')}</div></div></details></div>`
   +`<div class="actions minor"><button id="krtPlato">Рекомендация Платона</button><button id="krtShare">Поделиться</button><button id="krtSource">${esc(krtSource(x).open)}</button></div>`
   +`<div id="krtShareNote" class="notice" style="display:none"></div>`)
 +krtGroup(2,'Что дал город','что даёт и что требует',
   `<div class="section"><h3>Что за площадка</h3>${krtPassport(x)}</div>`
   +`${planned?'<div id="krtRequirementsBox"><div class="notice">Ищу проект решения и читаю требования…</div></div>':''}`
   +`<details class="fold"><summary>Что про площадку известно и чего не хватает</summary><div class="foldbody">`
   +(speaks?'':krtDataCheck(x))
   +(cardSpeaks?'':krtCardCheck(x))
   +krtIntentBlock(x)
   +`<div id="krtPressBox"></div>`
   +`<div class="actions"><button id="krtPress">Что пишут об этой площадке</button></div>`
   +`</div></details>`
   +`<details class="fold"><summary>Остальные ТЭП и пропорции</summary><div class="foldbody">${x.early_unpublished?'<div class="source">Дополнительные ТЭП показываются только если они названы в раннем источнике; неназванное не считается нулём.</div>':(x.no_card?'<div class="source">Общественно-делового объёма и рабочих мест проект решения не называет — эти строки есть только у карточки каталога, а её у площадки нет.</div>':`<div class="kv" style="border:0"><div>Общественно-деловое</div><div>${fmtArea(x.business_gfa_sqm)}</div><div>Рабочие места</div><div>${esc(x.jobs??'—')}</div></div>`)}${krtRatioBlock(x)}</div></details>`
   +`<details class="fold"><summary>Служебное: привязка распоряжений города</summary><div class="foldbody">${krtOrderBlock(x)}</div></details>`)
 +krtGroup(3,'Детали прогона','модель по очередям и маркетинг по соседям',
   `<div class="actions"><button class="primary" id="krtHandoff"${krtHandoffBlock(x,cached)?` disabled title="${esc(krtHandoffBlock(x,cached))}"`:''}>${KRT_HANDOFF_LABEL}</button><button id="krtMarket">Пересчитать сейчас</button></div>`
   // Отказ печатается ТАМ, ГДЕ НАЖАЛИ. Прежде причина уезжала в
   // `krtShareNote` первой группы — двумя экранами выше кнопки, — и человек
   // видел только серый «Передаю»: «кнопка передать в девелопэид не активна»
   // (владелец, 08.09.2026).
   +`<div id="krtHandoffNote" class="notice" style="display:none"></div>`
   +`<div id="krtHandoffWhy" class="source"${krtHandoffBlock(x,cached)?'':' style="display:none"'}>${esc(krtHandoffBlock(x,cached))}</div>`
   +`<div id="krtMarketResult">${krtBroken(x)?'':(cached?renderKrtModel(cached):'')}</div>`);
 // Карточка — своё окно прокрутки (`.side` со своим `max-height`), и она
 // помнит, докуда её дочитали. Нажатие на соседнюю строку меняет содержимое,
 // а прокрутку оставляло: новая карточка открывалась серединой, имени
 // площадки в окне не было вовсе, и это читалось как «жму и не могу открыть
 // именно этот КРТ» (владелец, 06.09.2026; замер в Chromium: прокрутка 1552
 // px до нажатия, 159 px после — заголовок на 142 px выше окна). Новую
 // карточку читают с её имени.
 $('krtSide').scrollTop=0;
 $('krtMarket').onclick=()=>loadKrtMarket(x);krtOrderBind(x);$('krtSource').onclick=()=>{
  const url=x.early_unpublished?x.source_url:(x.no_card?(x.draft_decision_url||x.url):x.url);
  if(url){window.open(url,'_blank','noopener');return}
  const note=$('krtShareNote');if(note){note.style.display='';note.textContent=x.source_label||'Источник в карточке не содержит публичной ссылки.'}
 };loadKrtCardFacts(x);$('krtPress').onclick=()=>loadKrtPress(x);krtRatioBind(x);
 $('krtShare').onclick=()=>shareKrt(x);
 $('krtHandoff').onclick=()=>handoffKrt(x);
 $('krtPlato').onclick=()=>askPlatoAboutKrt(x);
 // На узком экране колонка карточки уходит ПОД таблицу, и нажатие на строку
 // выглядит как «ничего не произошло»: карточка открылась там, куда не смотрят
 // (телефон владельца, 23.08.2026). Прокручиваем к ней.
 if(window.matchMedia('(max-width:950px)').matches){
  try{$('krtSide').scrollIntoView({behavior:'smooth',block:'start'})}catch(e){$('krtSide').scrollIntoView()}
 }
 renderAskContext();
 // Полноэкранная карточка — основной интерфейс. Старую боковую карточку всё
 // равно собираем синхронно как запасной/тестируемый слой, но не запускаем
 // второй комплект сетевых запросов за модальным окном.
 if(prototypeOpened)return;
 if(planned)loadKrtRequirements(x);
 loadKrtPoint(x);
 // Отчёт уже посчитан — его показывают, а не считают заново. Прогон по
 // каталогу сходил и к рынку, и к движку; заставлять человека ждать те же
 // минуты второй раз значит выбрасывать сделанную работу.
 loadKrtReport(x);
}

// Готовый отчёт площадки. 404 — это «ещё не считали», а не поломка: так и
// говорится, и рядом остаётся кнопка пересчёта.
async function loadKrtReport(x){
 const out=$('krtMarketResult');
 // Съехавшая карточка отчёт всё равно имеет: он лежит файлом с прошлого
 // прогона и посчитан на её же полях. Гейт стоит здесь, а не только в
 // `selectKrt`: отчёт приходит позже и переписывал бы блок своими числами.
 if(krtBroken(x)){
  const box=$('krtOutcomeBox');
  if(box)box.innerHTML=krtBrokenModelNote(x);
  out.innerHTML='';return}
 if(state.krtReports[x.slug]){renderKrtOutcome(x,state.krtReports[x.slug]);return}
 out.innerHTML='';
 try{
  let d;
  try{ d=await askJson('/auctions/krt/'+encodeURIComponent(x.slug)+'/report',{cache:'no-store'}) }
  catch(e){
   // «Ещё не посчитан» — это состояние, а не отказ: оно объясняется спокойно.
   // Плашка без заголовка читается как обрывок: «Отчёт ещё не посчитан» под
   // ничем неотличимо от сбоя вёрстки. У блока есть имя всегда.
   if(e.status===404){
    // «Ещё не посчитан» — состояние обеих половин карточки: вывод в первой
    // группе тоже не должен остаться крутящимся кружком.
    const box=$('krtOutcomeBox');
    if(box)box.innerHTML=krtOutcomeHtml({model:null,market:null,plato:null,when:0});
    out.innerHTML=`<div class="section"><h3>Числа прогона модели</h3><div class="notice">${esc((e.body||{}).detail||'Отчёт ещё не посчитан.')} Кнопка «Пересчитать сейчас» посчитает рынок и модель по этой площадке.</div></div>`;return}
   throw needLogin(e);
  }
  state.krtReports[x.slug]=d;
  if(d.screening)state.krtScreening[x.slug]=d.screening;
  if(d.screening&&d.screening.available){
   state.krtModels[x.slug]={...d.screening,computed_at:Number(d.computed_at||0)};
   renderKrt();
   refreshKrtScoreBox(x);
  }
  renderKrtOutcome(x,d);
 }catch(e){out.innerHTML=`<div class="section"><h3>Числа прогона модели</h3><div class="notice warn">${esc(e.message||e)}</div></div>`}
}

// Подпись кнопки объявлена ОДИН раз: нарисована она была «Передать в расчёт
// DevelopAid», а `finally` возвращал «Передать в DevelopAid» — после первого
// же нажатия кнопка молча меняла имя. Та же болезнь, что у «Оценить все КРТ
// моделью» и у «Пересчитать сейчас».
const KRT_HANDOFF_LABEL='Передать в расчёт DevelopAid';
// Почему передавать нечего — или пусто, если есть чем. Отказ, о котором
// сказано заранее, — свойство площадки; отказ после клика — поломка (правило
// выведено на кнопке разбора лота). Маршрут отвечает 409 «в проекте решения
// нет жилого объёма» ровно тогда, когда модель не посчитана, — гейт читает
// тот же признак, а не заводит второе правило.
function krtHandoffBlock(x,cached){
 if(krtBroken(x))return 'Карточка каталога разобрана со сдвигом — передавать нечего';
 const model=cached||state.krtModels[x.slug];
 if(model&&model.available!==false)return '';
 const said=state.krtScreening[x.slug]||model||null;
 if(said&&said.available)return '';
 const why=String((said||{}).reason||'').trim();
 return why?('Модель не посчитана: '+why+'. Передавать нечего.')
  :'Модель ещё не посчитана — нажмите «Пересчитать сейчас», тогда будет что передать.';
}
// Передача в DevelopAid: те же вводные, которыми посчитан отчёт. Второй сборки
// модели здесь нет — иначе карточка и калькулятор однажды разошлись бы.
async function handoffKrt(x){
 const b=$('krtHandoff'),note=$('krtHandoffNote');
 const say=t=>{if(note){note.textContent=t;note.style.display=''}};
 if(b){b.disabled=true;b.innerHTML='<span class="spinner"></span>Передаю'}
 try{
  const d=await askJson('/auctions/krt/'+encodeURIComponent(x.slug)+'/handoff',{cache:'no-store'}).catch(needLogin);
  sessionStorage.setItem('developaid.auction.pending.v1',JSON.stringify({
   krt_model:{inputs:d.inputs,tep:d.tep,phasing:d.phasing},
   krt_name:d.name||x.name||'',
   krt_slug:x.slug,
   // Источник едет ВМЕСТЕ с площадкой: у 298 строк из 580 карточки на
   // krt.mos.ru нет вовсе, а подпись площади и шапка PDF читают это имя.
   krt_source:krtSource(x),
   // Участок едет вместе с моделью: только земельные КН, здания ЕГРН уже
   // отделил в контуре. Счёт прочитанного — рядом, иначе пустое поле
   // читается как «участков в документе нет».
   krt_cadastres:d.cadastral_numbers||[],
   krt_cadastre_note:d.cadastral||null
  }));
  location.href='/?krt_import=1';
 }catch(e){say(String(e.message||e))}
 finally{if(b){b.disabled=false;b.textContent=KRT_HANDOFF_LABEL}}
}

async function askPlatoAboutKrt(x){
 const b=$('krtPlato'),note=$('krtShareNote');
 const say=t=>{if(note){note.textContent=t;note.style.display=''}};
 b.disabled=true;b.innerHTML='<span class="spinner"></span>Спрашиваю';
 try{
  // «Работа принята» — не пустой ответ. Маршрут отдаёт номер запуска, и
  // готовое забирается вторым запросом: цепочка ядро → Render → OpenAI одним
  // соединением не держится. Ждём тем же кодом, что и кабинет (`platoAwait`),
  // а ходим в свой маршрут — он же кладёт ответ в отчёт площадки.
  const d=await askJson('/auctions/krt/'+encodeURIComponent(x.slug)+'/plato',{method:'POST'}).catch(needLogin);
  const url='/auctions/krt/'+encodeURIComponent(x.slug)+'/plato?trace_id=';
  const text=await platoAwait(d,stage=>{b.innerHTML='<span class="spinner"></span>'+String(stage);say('Платон думает: '+String(stage))},
   async id=>{
    const r=await fetch(url+encodeURIComponent(id),{method:'POST'});
    if(!r.ok)return null;
    return r.json();
   });
  if(note){note.style.display='none'}
  const stored=state.krtReports[x.slug]||{};
  stored.plato={text:text,asked_at:Math.round(Date.now()/1000)};
  state.krtReports[x.slug]=stored;
  renderKrtOutcome(x,stored);
 }catch(e){say(String(e.message||e))}
 finally{b.disabled=false;b.textContent='Рекомендация Платона'}
}

// Поделиться территорией: ссылка открывает ту же карточку с теми же выводами.
// Отдаём не «посмотри КРТ такой-то», а сам разбор — балл, светофор, класс от
// маркетинга, потолок входа и чего в нём не учтено: без этого получатель видит
// цифру без основания и достраивает основание сам.
// Чьё это КРТ и не занято ли оно — на экране. Каждый признак стоит рядом со
// своей цитатой: без неё это была бы наша оценка, выданная за слова документа.
// Непрочитанный документ и прочитанный, в котором не нашлось, — разные ответы,
// и написаны они по-разному.
// В выгрузке признак — это одна ячейка, и в ней должно быть видно, чем он
// отличается от пустоты: «не найдено» и «документ не прочитан» — разные ответы,
// а пустая клетка читается как «нет».
function krtIntentCell(intent,key){
 if(!intent||!Object.keys(intent).length)return 'документ не прочитан';
 if(key==='operator'&&intent.operator_name)return intent.operator_name;
 const quotes=intent[key]||[];
 if(quotes.length)return String(quotes[0]).slice(0,300);
 if(key==='city_needs')
  return intent.decision_read?'не найдено в проекте решения':'проект решения не прочитан';
 return intent.probed?'не назван ни в карточке, ни в решении':'источник не прочитан';
}
// Что пишут об этой площадке. В самом проекте решения об операторе и городских
// нуждах не сказано почти ничего — проверено на восьми живых документах
// (31.08.2026), — а в публикациях сказано, и именно оттуда их берёт ручная
// таблица владельца. Спрашивается по нажатию: это поход в веб-поиск, и делать
// его на каждую открытую карточку значит платить за него всегда.
// Что поиск ВООБЩЕ принёс. Без этого «не нашли» и «нечего было находить» на
// экране неразличимы: читатель видит пустой блок и не может сказать, промолчал
// источник или промолчали мы. Владелец трижды подряд присылал публикацию,
// которую видно глазами, — и каждый раз разговор начинался с догадок вместо
// выдачи (01.09.2026).
//
// «С якорем» — это документ, где в одном предложении стоит и что-то от самой
// площадки: только такие могут дать признак. Документ без якоря прочитан и
// отброшен намеренно, и это тоже видно.
function krtPressDocs(d){
 const docs=d.documents||[];
 if(!docs.length)return '<div class="notice warn">Поиск не вернул ни одного документа. '
  +'Это про выдачу, а не про площадку: искать было негде.</div>';
 const anchored=docs.filter(v=>v.anchored).length;
 return `<details class="fold"><summary>Что прочитано: ${docs.length} документов, `
  +`с якорем площадки ${anchored}</summary><div class="foldbody"><div class="items">`
  +docs.map(v=>`<div class="item"><b>${esc(v.domain||'источник')}`
   +`${v.anchored?'':' · без якоря площадки'}</b>`
   +`${v.url?`<a href="${esc(v.url)}" target="_blank" rel="noopener">${esc(v.title||v.url)}</a>`
     :esc(v.title||'')}</div>`).join('')
  +'</div><div class="source" style="margin-top:7px">Документ без якоря отброшен намеренно: '
  +'сниппет повторяет слова запроса, и без привязки к самой площадке сюда попал бы любой '
  +'соседний проект.</div></div></details>';
}
function krtPressLines(list,label){
 if(!list||!list.length)return '';
 return list.map(v=>`<div class="item"><b>${esc(label)}${v.official?' · официальный источник':''}${v.telegram?' · телеграм-канал, не издание':''}</b>`
  +`${esc(v.quote)}${v.url?` <a href="${esc(v.url)}" target="_blank" rel="noopener">${esc(v.domain||'источник')}</a>`:''}</div>`).join('');
}
// Карточка каталога называет застройщика и реновацию сама — один запрос без
// поиска. Прогон читает то же и кладёт в строку рейтинга; здесь для площадки,
// которую ещё не считали.
// Публикации по отобранным. Поиск платный, поэтому берётся ровно то, что
// осталось после фильтра, и не больше двадцати пяти за раз — цена названа в
// подсказке кнопки, а не спрятана.
// Публикации по всем планируемым площадкам разом — серверным проходом, а не
// порциями из браузера. Прежде кнопка читала по 25 штук и просила нажать ещё
// раз: на каталоге из 263 площадок это одиннадцать нажатий и одиннадцать
// ожиданий подряд. Ход виден там же, где ход прогона модели: замок у них общий,
// и двум проходам по одному каталогу расходиться негде.
async function readKrtPress(){
 const b=$('krtPressBtn'), box=$('krtRankStatus');
 b.disabled=true;b.innerHTML='<span class="spinner"></span>Запускаю';
 try{
  const d=await askJson('/auctions/krt/press/run',{method:'POST'}).catch(needLogin);
  state.krtRankProgress=d.progress||null;renderKrtRankStatus();loadKrtRanking();
  if(!d.started&&d.reason){box.style.display='';box.className='notice';
   box.innerHTML='<span class="spinner"></span>'+esc(d.reason)+'.'}
  else if(d.started){box.style.display='';box.className='notice';
   box.innerHTML='<span class="spinner"></span>Читаю публикации по '+d.planned
    +' площадкам — планируемым и с проектом решения. Уже спрошенные пропускаются:'
    +' занятая площадка свободной не станет.'
    +(d.no_address?' Не спрошено '+d.no_address+': в заголовке проекта решения нет адреса —'
      +' искать не по чему, и это не «в источниках пусто».':'')}
 }catch(e){box.style.display='';box.className='notice warn';box.textContent=String(e.message||e)}
 finally{b.disabled=false;b.textContent='Прочитать публикации по планируемым'}
}
async function loadKrtCardFacts(x){
 if(state.krtCards[x.slug])return;
 try{
  const d=await askJson('/auctions/krt/'+encodeURIComponent(x.slug)+'/card-facts',{cache:'no-store'});
  state.krtCards[x.slug]=d;
  if(state.selectedKrt&&state.selectedKrt.slug===x.slug){
   const box=document.getElementById('krtIntentBox');
   if(box)box.outerHTML=krtIntentBlock(x);
  }
 }catch(e){/* не ответила карточка — это «не спросили», а не «застройщика нет» */}
}
async function loadKrtPress(x, force){
 const box=document.getElementById('krtPressBox');
 if(!box)return;
 // Прочитанное лежит на сервере, в строке рейтинга: показываем его сразу и
 // второй раз за тот же ответ не платим. Поиск платный, а раньше находка жила
 // в памяти вкладки и пропадала при перезагрузке — «сейчас всё слетает»
 // (владелец, 02.09.2026). Перечитать можно по требованию, кнопкой.
 const kept=state.krtPress[x.slug]||(state.krtRank[x.slug]||{}).press_facts||null;
 // Записанный отказ — это ответ, и он показывается своей причиной. Прежде он
 // уезжал в общий вид «показывать нечем, нажмите „Прочитать публикации“»: у
 // площадки-решения без адреса нажатие ничего бы не изменило, а причина у
 // отказа есть и она названа.
 if(kept&&kept.available===false&&!force){
  box.innerHTML='<div class="notice">Публикации не спрошены: '
   +esc(kept.reason||'причина не названа')+'. Это не значит, что о площадке не пишут.</div>';
  return}
 if(kept&&!force){state.krtPress[x.slug]=kept;showKrtPress(x,kept,true);return}
 box.innerHTML='<div class="notice"><span class="spinner"></span>Читаю публикации об этой площадке…</div>';
 try{
  const d=await askJson('/auctions/krt/'+encodeURIComponent(x.slug)+'/open-sources');
  if(!d.available){
   box.innerHTML=`<div class="notice warn">Публикации не спрошены: ${esc(d.reason||'причина не названа')}. `
    +'Это не значит, что о площадке не пишут.</div>';
   return;
  }
  state.krtPress[x.slug]=d;
  showKrtPress(x,d,false);
  // Найденное входит в фильтр: иначе оно есть на карточке и не влияет ни на что.
  filterKrt();
 }catch(e){
  box.innerHTML=`<div class="notice warn">${esc(String(e.message||e))}</div>`;
 }
}
function showKrtPress(x,d,stored){
 const box=document.getElementById('krtPressBox');
 if(!box)return;
 // Корзины перечисляет СЕРВЕР — тот же список, по которому он их и наполняет.
 // Здесь стояли шесть имён из девяти: застройщик, торги на право договора и
 // роль Фонда приезжали и не рисовались вовсе, и «Страна Девелопмент» на
 // Озёрной, 42-46 была посчитана, но на экране её не было (владелец,
 // 03.09.2026). Перечисление в двух местах расходится молча.
 const buckets=(d.buckets&&d.buckets.length)?d.buckets:[];
 const items=buckets.map(b=>krtPressLines(d[b.key],b.title)).join('');
 // Имя площадки бывает не адресом, а перечнем общих слов — «Магистральные
 // улицы тер. 4, 5, 6». Привязать к ней находку нечем: под такой якорь
 // подходит любая проза о московских магистралях, и в карточку приезжала
 // статья про Москва-Сити (экран владельца, 02.09.2026). Прочитанное
 // показываем, признаков не ставим — и говорим, почему.
 const anchorless=d.anchorless?'<div class="notice warn">Имя площадки в каталоге состоит '
   +'из общих слов, и привязать к ней находку по нему нельзя: под такой якорь подходит '
   +'любая статья о городе. Спрашивали по району; прочитанное ниже, но признаков по нему '
   +'не ставим — иначе чужой текст стал бы фактом об этой площадке.</div>':'';
 // Улица общая с соседней площадкой каталога: под её якорь подходит проза о
 // соседях, и с неё в карточку приезжали чужие реновация и застройщик
 // (владелец, 02.09.2026). Тогда засчитывается только упоминание с нашим
 // номером владения или именем проекта — и это сказано, иначе пустой блок
 // читается как «в источниках ничего нет».
 const strict=d.strict_house?'<div class="notice">На этой улице стоит ещё одна площадка '
   +'каталога, поэтому одного названия улицы мало: засчитаны только упоминания '
   +'с номером владения ('+esc((d.house_numbers||[]).join(', '))+') или с именем проекта. '
   +'Прочитанное ниже — целиком.</div>':'';
 box.innerHTML='<div class="section"><h3>Что пишут об этой площадке</h3>'+anchorless+strict
  +(items||(!buckets.length
    ? '<div class="notice warn">Ответ пришёл без списка корзин — показывать нечем, '
      +'и «ничего не нашли» здесь было бы неправдой. Нажмите «Прочитать публикации».</div>'
    :(d.anchorless?'':'<div class="notice">В прочитанных публикациях об операторе, застройщике '
    +'и продажах не сказано. Это «не нашли», а не «нет»: искали по '+(d.checked||0)+' документам.</div>')))
  +krtPressDocs(d)
  +`<div class="source">Запросы: ${esc((d.queries||[]).join(' · '))}. `
  +'Признак ставится только вместе с цитатой: сниппет поиска повторяет слова запроса, '
  +'и без привязки к самой площадке сюда попал бы любой соседний проект. '
  +(d.telegram_asked
    ? (d.telegram_found
       ? 'Каналы спрошены, из них '+d.telegram_found+' находок — они помечены отдельно: '
         +'канал не издание, опровергать пост никто не обязан.'
       : 'Каналы спрошены — в них об этой площадке ничего не нашлось. Это «не нашли», а не «нет».')
    : 'Каналы не спрошены.')
  +(stored?' Показано прочитанное раньше — оно лежит на сервере и общее для всех.':'')
  +'</div>'
  +'<button type="button" class="pdfbtn" id="krtPressAgain">'
  +(stored?'Перечитать публикации':'Прочитать заново')+'</button></div>';
 const again=document.getElementById('krtPressAgain');
 if(again)again.onclick=()=>loadKrtPress(x,true);
}
// Торги по КРТ. Лоты берутся те, что уже собраны на вкладке «Торги», а
// совпадение считает сервер: правило одно на весь модуль, и вторая его
// реализация на экране однажды сказала бы про площадку другое.
async function loadKrtTenders(){
 if(!state.krt.length)return;
 const seq=state.krtTenderSeq=(state.krtTenderSeq||0)+1;
 try{
  const res=await fetch('/auctions/krt/tenders',{method:'POST',
    headers:{'Content-Type':'application/json'},
    body:JSON.stringify({lots:state.lots.slice(0,2000)})});
  if(!res.ok)return;
  const d=await res.json();
  if(seq!==state.krtTenderSeq)return;
  if(d.links_authoritative){state.krtTenders=d.by_site||{};state.krtTendersAuthoritative=true;}
  state.krtOrders=d.orders||[];
  state.krtOrderBySite=d.orders_by_site||{};
  state.krtOrphanLots=d.unmatched||[];
  if(d.links_authoritative)syncSelectedKrtTenders();
  try{const l=await askJson('/auctions/krt/tender-links');if(seq===state.krtTenderSeq)state.krtTenderLinks=l.links||{}}catch(e){}
  if(seq!==state.krtTenderSeq)return;
  renderKrtTenderNote(d);
  filterKrt();
 }catch(e){ /* торги не спрошены — список площадок от этого не ломается */ }
}
function renderKrtReconciliation(){
 const box=$('krtReconciliation'), d=state.krtReconciliation;
 if(!box)return;
 if(d&&d.error){box.textContent=d.error;box.style.display='';return}
 if(!d||!d.expected){box.innerHTML='';box.style.display='none';return}
 box.style.display='';
 box.innerHTML=`<b>Сверка сохранённых лотов КРТ с последним сбором.</b> В основной подборке ${d.included} из ${d.expected} ранее известных лотов с непросроченным сроком заявок.`
  +'<div>Сохранённый срок не подтверждает, что торги продолжаются. Результат для каждой карточки — в списке ниже.</div>'
  +`<details class="fold krt-reconciliation-details"${d.included<d.expected?' open':''}><summary>Площадки и результаты проверки</summary><div class="foldbody">`
  +'<div class="krt-reconciliation-table"><table><thead><tr><th>Площадка</th><th>Сохранённый срок заявок</th><th>Результат проверки</th></tr></thead><tbody>'
  +(d.rows||[]).map(r=>`<tr><td><a href="${esc(r.url)}" target="_blank" rel="noopener">${esc(r.name)}</a></td><td>${esc(r.saved_deadline||'—')}</td><td>${esc(r.reason)}${r.last_verified_at?' · Последняя проверка '+esc(new Date(r.last_verified_at*1000).toLocaleString('ru-RU')):''}</td></tr>`).join('')
  +'</tbody></table></div></div></details>';
}
function renderKrtTenderNote(d){
 state.krtTenderSummary=d;
 const box=$('krtTenderNote');
 if(!box)return;
 const sites=Object.values(state.krtTenders).filter(lots=>lots.length).length, orphans=(d.unmatched||[]).length;
 const orders=(d.orders||[]).length;
 // Связки в счёт молчания входят тоже: помним одиннадцать, собрали ноль — и
 // подпись молчала бы ровно там, где расхождение и надо назвать.
 if(!sites&&!orphans&&!orders&&!(d.known_links||0)){box.innerHTML='';box.style.display='none';return;}
 const last=(d.orders||[])[0];
 box.style.display='';
 // У числа обязано быть окно и предмет. «Город объявил 55» без них читается
 // как «идёт 55 аукционов» и сравнивается с восемью лотами соседней вкладки
 // (владелец, 09.09.2026) — а это документы города с 2017 года. Считает их
 // сервер: второй счёт тех же строк на экране однажды разошёлся бы с первым.
 const recent=d.orders_recent_12m, addressed=d.orders_with_address||0,
   bound=Object.keys(d.orders_by_site||{}).length;
 // Живой аукцион и «когда-то объявляли» — разные числа, и оба называются:
 // 14.09.2026 фильтр говорил «Торги 28» при одиннадцати живых аукционах, а на
 // вкладке «Торги» их было семь. Меньшее число тут НАШЕ — сбор ограничен
 // сроком, и Росэлторг в нём последний, — а большее считало распоряжения
 // 2022–2025 годов. Считается это по строкам, которые уже на экране: второй
 // счёт тех же площадок разошёлся бы с фильтром.
 const live=(state.krt||[]).filter(x=>krtLiveLot(x)).length;
 const announced=(state.krt||[]).filter(x=>krtTenderAnnounced(x)).length;
 const cancelled=(d.orders||[]).filter(o=>o&&o.action==='cancel').length;
 const axis=KRT_FILTERS.find(a=>a.options.some(o=>o.value==='tender'));
 const inSelection=axis?krtFilterCount(axis,axis.options.find(o=>o.value==='tender')):live;
 box.innerHTML=`<b>Торги по КРТ.</b> `
  +`По сохранённым срокам заявок: ${live} площадок во всём каталоге; ${inSelection} с учётом остальных условий отбора. Текущая проверка лотов — в таблице сверки на вкладке «Торги»`
  +(announced?`, торги объявлялись когда-то — ещё у ${announced}`:'')
  +`. Распоряжений города об аукционе — ${orders} за всё время`
  +(Number.isFinite(recent)?`, из них за последние 12 месяцев ${recent}`:'')
  +(cancelled?`; об ОТМЕНЕ торгов — ${cancelled}, и они за торги не считаются`:'')
  +(last?`; свежайшее ${esc(last.number||'—')} от ${esc(krtCityDay(last.published_at))}`:'')
  +`. Адрес прочитан у ${addressed}, к площадкам привязано ${bound}. `
  +esc(d.orders_note||'')
  +` Собранных сейчас лотов про КРТ — ${d.krt_lots||0}; привязано к площадкам ${sites}`
  +(orphans?`, ещё ${orphans} про КРТ, но площадка не опознана`:'')
  +(Number.isFinite(d.known_links)
    ? `. Связок с площадками помним ${d.known_links}`
      +((d.known_links>(d.krt_lots||0))
        ? ` — больше, чем собрано сейчас: раздел читается не целиком, и это наш `
          +`сбор, а не рынок (непрочитанное названо в строке охвата)`
        : '')
    :'')+'.';
}
// Распоряжение о торгах на карточке площадки. Ставится РУКАМИ: адреса в
// распоряжении нет ни в заголовке, ни в карточке документа, а PDF — скан
// (семь страниц, 199 картинок на первой, текста только регистрационный штамп).
// Привязка по номеру или по дате объявила бы площадку выставленной на торги
// без единого основания, поэтому отметку ставит тот, кто документ открыл, и
// подписана она так же: «отмечено вручную».
function krtOrderBlock(x){
 const mark=state.krtTenderLinks[x.slug]||null, orders=state.krtOrders||[];
 const chosen=mark&&mark.order_id?mark.order_id:'';
 const options=orders.map(o=>`<option value="${esc(o.id)}"${o.id===chosen?' selected':''}>`
   +`${esc(krtOrderName(o))}${o.published_at?' · '+esc(krtCityDay(o.published_at)):''}`
   +`${o.kind?' · '+esc(o.kind):''}</option>`).join('');
 const auto=krtCityOrder(x);
 // Отменённое распоряжение не выбрасывается молча: молча снятое читается как
 // «город об этой площадке ничего не публиковал».
 const cancelled=(state.krtOrderBySite||{})[x.slug]||null;
 const cancelNote=(cancelled&&cancelled.action==='cancel')
   ?`<div class="source">Распоряжение ${esc(krtOrderName(cancelled))}`
     +`${cancelled.published_at?' от '+esc(krtCityDay(cancelled.published_at)):''}`
     +` — об ОТМЕНЕ проведения торгов. За объявленные торги оно не считается, `
     +`и его начальная цена в модель не идёт.</div>`:'';
 const money=v=>v?new Intl.NumberFormat('ru-RU').format(v)+' ₽':'';
 const found=auto?`<div class="item"><b>Объявлены торги</b>Согласно распоряжению ${esc(krtOrderName(auto))}`
   +`${auto.published_at?' от '+esc(krtCityDay(auto.published_at)):''} `
   +`${auto.url?`<a href="${esc(auto.url)}" target="_blank" rel="noopener">открыть документ</a>`:''}`
   +`${auto.start_price_rub?`<div>Начальная цена ${esc(money(auto.start_price_rub))}`
     +`${auto.deposit_rub?' · задаток '+esc(money(auto.deposit_rub)):''}`
     +`${auto.step_rub?' · шаг '+esc(money(auto.step_rub)):''}</div>`:''}`
   +`<div class="source">Адрес и суммы распознаны в самом распоряжении: «${esc(String(auto.address||auto.krt_name||'').slice(0,110))}». `
   +'Цифры подтверждены прописью — не сошлись бы, величина не показывалась бы вовсе.'
   +`${(auto.ocr_notes||[]).length?' '+esc(auto.ocr_notes.join('; ')):''}</div></div>`:'';
 // Три ответа, и первый — найденное машиной. Условие было собрано как
 // `found||krtMarked(mark) ? <ветка про mark> : <не нашлось>`, то есть
 // `(found||mark) ? …`: текст `found` не печатался НИКОГДА, а при найденном
 // распоряжении без ручной отметки ветка читала `mark.number` у null и роняла
 // `selectKrt` — карточка не открывалась вовсе. На проде 15.09.2026 это 22
 // площадки из 25 привязанных, в том числе Варшавское ш., вл. 37.
 const said=found
  ? found
  : krtMarked(mark)
  ? `<div class="item"><b>Объявлены торги</b>Согласно распоряжению ${esc(krtOrderName(mark))}`
    +`${mark.published_at?' от '+esc(krtCityDay(mark.published_at)):''} `
    +`${mark.url?`<a href="${esc(mark.url)}" target="_blank" rel="noopener">открыть документ</a>`:''}`
    +`<div class="source">Отмечено вручную${mark.marked_at?' '+esc(krtWhen(mark.marked_at)):''}: `
    +'адреса в распоряжении нет, машине привязать нечем.</div></div>'
  : '<div class="source">Распоряжения по этой площадке не нашлось. '
    +'Распоряжения ДГП читаются распознаванием скана: адрес берётся из самого документа. '
    +'Если распознать не удалось, привязку можно поставить руками — это поправка, а не основной путь.</div>';
 if(!orders.length&&!mark&&!auto&&!cancelNote)return '';
 return `<div class="section"><h3>Торги по распоряжению города</h3><div class="items">${said}</div>`
  +cancelNote
  +(orders.length?`<div class="row" style="margin-top:8px;display:flex;gap:8px;flex-wrap:wrap">`
    +`<select id="krtOrderPick" style="flex:1 1 260px"><option value="">— выбрать распоряжение —</option>${options}</select>`
    +'<button type="button" id="krtOrderSave">Отметить</button>'
    +(krtMarked(mark)?'<button type="button" id="krtOrderDrop">Снять отметку</button>':'')
    +'</div>':'')
  +'</div>';
}
function krtOrderBind(x){
 const save=document.getElementById('krtOrderSave'), drop=document.getElementById('krtOrderDrop');
 const send=async order=>{
  try{
   const res=await fetch('/auctions/krt/'+encodeURIComponent(x.slug)+'/tender-order',
     {method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({order})});
   if(!res.ok){alert('Отметка не сохранена: '+res.status);return}
   const d=await res.json();
   if(d.link&&d.link.number)state.krtTenderLinks[x.slug]=d.link; else delete state.krtTenderLinks[x.slug];
   selectKrt(x); filterKrt();
  }catch(e){alert(String(e.message||e))}
 };
 if(save)save.onclick=()=>{
  const id=(document.getElementById('krtOrderPick')||{}).value;
  const order=(state.krtOrders||[]).find(o=>o.id===id);
  if(!order){alert('Выберите распоряжение');return}
  send(order);
 };
 if(drop)drop.onclick=()=>send(null);
}
// Первый вопрос инвестора — можно ли войти и до какого числа, а не сколько
// баллов. Прежде «идёт аукцион», цена права и срок подачи были разбросаны по
// таблице, связанному лоту и середине карточки, и наверху стояла оценка —
// вывод раньше вопроса. Здесь строка одна и собрана из уже посчитанного:
// шаг воронки, живой лот и распознанное распоряжение города.
function krtEntryHead(x){
 const stage=krtStage(x), live=krtLiveLot(x), lots=krtLots(x);
 const order=state.krtOrderBySite[x.slug]||null;
 const money=v=>v?new Intl.NumberFormat('ru-RU').format(Math.round(v/1e6))+' млн ₽':'';
 const tone=live?'ok':(stage.key==='taken'?'bad':'warn');
 const byTender=live?'Идёт аукцион — войти можно'
   :(stage.key==='taken'?'Площадка занята'
   :(stage.key==='upcoming'?'Право ещё выставят на торги'
   :'Вход не закрыт — но и торгов пока нет'));
 // Шапка отвечает на «можно ли войти», а метки строки говорили рядом
 // «реновация — всё жильё» и называли застройщика: на одном экране выходили
 // два ответа на один вопрос («как одно и другое не исключают друг друга?
 // вход открыт куда?» — владелец, 06.09.2026). Оба факта у нас были — не
 // сказана была их цена для входа, и читатель складывал её сам.
 //
 // Жильё целиком уходит Программе реновации — девелоперского продукта на
 // площадке нет вовсе: Фонд реновации КРТ не торгует, он оператор и
 // заказывает подрядные работы (владелец, 03.09.2026). Это ответ на «войти
 // куда», и он сильнее состояния торгов: торги остаются строкой ниже.
 const reno=krtRenovation(x,state.krtRank[x.slug]||{});
 const whole=reno.share!==null&&reno.share>=0.99;
 // Застройщик назван — вход это НЕ закрывает (решение владельца, 03.09.2026):
 // застройщик здания и правообладатель земли не оператор КРТ, его определяют
 // торги. Метка это уже говорила подсказкой, шапка молчала.
 const builder=krtBuilderName(x);
 const title=whole?'Войти можно подрядчиком — девелоперского продукта нет':byTender;
 const said=[];
 if(whole)said.push('всё жильё по решению — '+esc(krtInt(reno.area))+' м² — строится для Программы реновации');
 if(whole)said.push('по торгам: '+esc(byTender.toLowerCase()));
 if(builder&&stage.key!=='taken'&&!live)
  said.push('назван застройщик: '+esc(builder)+' — вход это не закрывает: оператора КРТ определяют торги');
 const facts=[];
 if(live&&live.deadline)facts.push('заявки до '+esc(live.deadline));
 const price=(live&&live.price_rub)||0;
 if(price)facts.push((live.price_basis==='current_price_rub'?'текущая цена права ':live.price_basis==='start_price_rub'?'начальная цена; текущая не подтверждена: ':'цена без подтверждённого основания: ')+esc(money(price)));
 if(live&&live.source)facts.push(esc(live.source));
 if(!live&&lots.length)facts.push('ранее найден лот, актуальность не подтверждена');
 const announcedPrice=krtAnnouncedEntryPriceText(x);
 if(announcedPrice)facts.push(esc(announcedPrice));
 const why=(stage.why||[]).slice(0,2).map(esc).join('; ');
 // Объявленная цена против потолка входа — первый вопрос инвестора после
 // «можно ли войти»: цена, по которой не проходит, закрывает разговор.
 const verdict=krtPriceVerdict(x);
 // Потолок называется числом только там, где сама фраза его не назвала:
 // «против потолка 2,4 млрд» и следом «потолок 2,4 млрд» — это одно число,
 // сказанное дважды подряд.
 const priced=verdict?`<div class="source${verdict.over?' warn':''}">${esc(verdict.text)}`
   +(verdict.ceiling!==null
      ? '. Потолок'+(verdict.modelled?' '+esc(fmtMln(verdict.ceiling)):'')
        +' посчитан при нулевой цене входа: столько проект способен заплатить '
        +'при LLCR 1,20x'
      : '')+`</div>`:'';
 return `<div class="notice ${tone}"><b>${esc(title)}</b>`+priced
  +(facts.length?'<div>'+facts.join(' · ')+'</div>':'')
  +said.map(one=>`<div class="source">${one}</div>`).join('')
  +(why?`<div class="source">${why}</div>`:'')
  +'</div>';
}

// Паспорт площадки: цифры и то, откуда они взяты. Ссылка на бумагу стоит
// здесь, а не в колонке таблицы: «на чём посчитано» — часть ответа, и в
// разговоре с городом ссылаться надо на документ, а не на наш экран.
// Сверка «решение ↔ карточка» ДО вердикта: цифры паспорта взяты из двух
// источников, и пока не сказано, сошлись ли они, балл ниже читается как
// посчитанный на проверенном. Ответа три, и «сверять не с чем» — свой,
// отдельный: пустой список расхождений на пустой базе читался бы как
// пройденная проверка. Гектары здесь улика: расходится площадь территории —
// пара «решение ↔ карточка» собрана неверно, и метрам такой пары верить
// нельзя, поэтому расхождение НАЗЫВАЕТСЯ, а каталог собой не подменяет.
// Проверка данных говорит своё место сама. «Сверять не с чем» — это про НАШЕ
// чтение, а не про площадку, и на живом каталоге таких строк 501 из 580: в
// четвёртой позиции карточки она стояла постоянной припиской, которую
// перестают читать. Громкое («сошлось», «расходится») остаётся выше вердикта —
// ради этого правка и делалась; тихое уезжает в «чего не хватает».
// Город отвечает о площадке ДВАЖДЫ: плиткой списка, по которой собран наш
// каталог, и карточкой проекта. На «Дербеневской ул. тер. 2» плитка даёт общий
// объём 153 320 и ОДН 14 400, карточка — 358 100 без ОДН вовсе (замер прода
// 20.09.2026, владелец: «и тут другие цифры»). Числа наши верны — расходятся
// две поверхности источника, и выбирать между ними мы не вправе: считаем
// плиткой и называем расхождение. Молчит проверка ровно в двух случаях, и они
// разные: карточку ещё не читали и карточка прочитана, а сличать нечего.
function krtCardCheckSpeaks(x){
 const check=x&&x.card_tep_check;
 return !!(check&&Array.isArray(check.problems)&&check.problems.length);
}
function krtCardCheck(x){
 if(!x||x.no_card)return '';
 const check=x.card_tep_check;
 if(!check||!Array.isArray(check.compared))
  return '<div class="notice"><b>Карточка и список города: не сверялись</b>'
   +'<div class="source">Карточку площадки ещё не читали — сверять список не с чем. '
   +'Это «не знаем», а не «сошлось».</div></div>';
 const problems=check.problems||[];
 if(!check.compared.length)
  return '<div class="notice"><b>Карточка и список города: сверять не с чем</b>'
   +'<div class="source">'+(check.read
     ? 'Карточка прочитана, но ни одна величина не встретилась в обоих местах сразу.'
     : 'ТЭП на карточке площадки не назван.')
   +'</div></div>';
 if(!problems.length)
  return '<div class="notice ok"><b>Карточка и список города: сошлись</b>'
   +`<div class="source">Обе поверхности krt.mos.ru совпали по ${esc(check.compared.join(', '))} `
   +'(допуск 2%).</div></div>';
 return '<div class="notice warn"><b>Карточка и список города говорят разное</b>'
  +'<div class="items">'+problems.map(one=>`<div class="item">${esc(one)}</div>`).join('')+'</div>'
  +`<div class="source">Сверено: ${esc(check.compared.join(', '))}. Это расхождение САМОГО города: `
  +'наши числа взяты из плитки списка и ей равны. Какое из двух — методика, решает не модель, '
  +'поэтому считаем по списку и называем второе число, а не подменяем им первое.</div></div>';
}
function krtDataCheckSpeaks(x){
 if(!x||x.no_card)return false;
 const check=x.decision_tep_check;
 if(!check||!Array.isArray(check.compared))return false;
 return check.compared.length>0;
}
function krtDataCheck(x){
 if(!x||x.no_card)
  return '<div class="notice"><b>Проверка данных: сверять не с чем</b>'
   +'<div class="source">У площадки нет карточки krt.mos.ru — цифры взяты из одного '
   +'источника, проекта решения. Второго числа, с которым их можно сличить, не существует.</div></div>';
 const check=x.decision_tep_check;
 if(!check||!Array.isArray(check.compared))
  return '<div class="notice"><b>Проверка данных: не проводилась</b>'
   +'<div class="source">Цифр проекта решения по этой площадке нет: документ ещё не прочитан '
   +'или чисел в нём не названо. Это «не знаем», а не «сошлось».</div></div>';
 const problems=check.problems||[];
 if(!check.compared.length)
  return '<div class="notice"><b>Проверка данных: сверять не с чем</b>'
   +'<div class="source">'+(check.read
     ? 'Решение прочитано, но ни одна величина не встретилась в обоих источниках сразу — '
       +'сличать нечего.'
     : 'Цифр проекта решения по этой площадке нет: пара с документом не найдена, документ ещё '
       +'не прочитан или чисел в нём не названо. Это «не знаем», а не «сошлось».')
   +'</div></div>';
 if(!problems.length)
  return '<div class="notice ok"><b>Проверка данных: сошлось</b>'
   +`<div class="source">Решение и карточка города совпали по ${esc(check.compared.join(', '))} `
   +'(допуск 2%). Значит пара собрана верно и метрам можно верить.</div></div>';
 return '<div class="notice warn"><b>Проверка данных: расходится</b>'
  +'<div class="items">'+problems.map(one=>`<div class="item">${esc(one)}</div>`).join('')+'</div>'
  +`<div class="source">Сверено: ${esc(check.compared.join(', '))}. Расходится площадь территории — `
  +'значит пара «решение ↔ карточка» собрана неверно, и метрам такой пары верить нельзя. '
  +'Числа ниже посчитаны по каталогу: решение его собой не подменяет.</div></div>';
}

// Источник у площадки свой. 298 строк каталога из 580 — это площадки, которых
// на krt.mos.ru нет вовсе: они приезжают проектом решения с mos.ru. Подпись под
// именем, кнопка «открыть» и список ссылок говорили им «krt.mos.ru» — три
// утверждения об источнике, неверных больше чем на половине списка. Имя
// объявлено один раз: три копии разошлись бы молча.
const KRT_SOURCE={
 card:{name:'карточка krt.mos.ru',short:'krt.mos.ru',open:'Открыть krt.mos.ru'},
 decision:{name:'проект решения на mos.ru',short:'mos.ru: проект решения',open:'Открыть решение'},
 early:{name:'ранний сигнал',short:'ранний сигнал',open:'Источник сигнала'}};
function krtSource(x){
 if(x&&x.early_unpublished){
  return {name:x.source_label||KRT_SOURCE.early.name,
   short:'ранний сигнал'+(x.signal_date?' · '+x.signal_date:''),
   open:KRT_SOURCE.early.open};
 }
 return x&&x.no_card?KRT_SOURCE.decision:KRT_SOURCE.card
}
// Голый прочерк над названными ниже числами читается как поломка: у площадки
// без карточки жилую СПП решение называет у 29 из 298, а площадь квартир — у 44,
// и две пустые строки подряд стояли прямо над двумя заполненными. Прочерк
// остаётся ответом, но называет причину: «не знаем» и «нет» — разные вещи.
function krtPassportValue(x,key,hint){
 const known=krtNumber(x,key);
 if(known!==null&&known!==undefined)return fmtArea(known);
 const said=x&&x.early_unpublished?'ранний источник не называет'
  :(x&&x.no_card?'решение не называет':'каталог не называет');
 // Прочерк над названным ниже числом читается как «этого нет в системе»
 // («Почему тут нет жилья якобы в системе?», владелец, 21.09.2026, ул.
 // Архитектора Власова, влд. 59: жилой СПП документ не называет, а площадь
 // квартир 15 681 м² печатается двумя строками ниже, и модель считает именно
 // по ней). Подсказка говорит, куда смотреть, — числа она не считает.
 return '<span class="muted">'+esc(said)+(hint?' · '+esc(hint):'')+'</span>';
}
function krtPassport(x){
 // Проект решения называет СВОИ величины, и они не те же: площадь квартир —
 // не жилая СПП (30 304 против 50 400 м² в одном документе), нежилая наземная
 // — не «нежилое назначение». Стоять они обязаны РЯДОМ со своим прочерком, а
 // не двумя строками ниже: прочерк и названное число отвечают на один вопрос,
 // и пока между ними стояла чужая строка, паспорт читался как «жилья нет».
 const flats=krtNumber(x,'flats_sqm'), ground=krtNumber(x,'nonresidential_ground_sqm');
 const rows=[['Статус',krtStatusCell(x)],
  ['Площадь',x.area_ha?esc(x.area_ha+' га'):'—'],
  ['Всего построить',fmtArea(x.total_gfa_sqm)],
  // Модель при этом считает: жилой объём восстанавливается из площади квартир
  // той же долей, которой она считает продаваемую. Прежде об этом говорили
  // только предпосылки модели, десятью блоками ниже.
  ['Жильё',krtPassportValue(x,'housing_gfa_sqm',
    flats?'модель считает по площади квартир — строкой ниже':'')]];
 if(flats)rows.push(['Квартиры по решению',fmtArea(flats)]);
 // «Нежилое» у каталога — СВОЁ поле, а не дополнение жилья: на Варшавском
 // ш., вл. 37 это 52 510 м² при 443 700 всего и 229 490 жилья, то есть
 // 161 700 м² не объяснены источником вовсе. Печатаем обе величины и
 // говорим, что разрыв не наш.
 rows.push([x.early_unpublished?'Нежилое по раннему сигналу':(x.no_card?'Нежилое по решению':'Нежилое по каталогу'),
  krtPassportValue(x,'nonresidential_gfa_sqm',
   ground?'решение называет свою величину — строкой ниже':'')]);
 if(ground)rows.push(['Нежилая наземная',fmtArea(ground)]);
 const total=krtNumber(x,'total_gfa_sqm')||0, housing=krtNumber(x,'housing_gfa_sqm')||0;
 const nonres=krtNumber(x,'nonresidential_gfa_sqm')||0;
 const gap=total-housing-nonres;
 const links=[];
 if(x.url&&!x.no_card)links.push(`<a href="${esc(x.url)}" target="_blank" rel="noopener">карточка krt.mos.ru</a>`);
 if(x.draft_decision_url)links.push(`<a href="${esc(x.draft_decision_url)}" target="_blank" rel="noopener">проект решения на mos.ru</a>`);
 if(x.tep_document_url)links.push(`<a href="${esc(x.tep_document_url)}" target="_blank" rel="noopener">PDF, из которого взяты метры</a>`);
 // Второй публикацией схлопнута строка списка, и назвать её обязательно:
 // документ один, а лежит он у двух ведомств — молча убранная строка читается
 // как пропавшая площадка, а не как та же самая, показанная один раз.
 (x.also_published||[]).forEach(one=>{
  const who=String(one.department||one.section||'другом разделе портала');
  links.push(`<a href="${esc(one.url||'')}" target="_blank" rel="noopener">тот же документ: ${esc(who)}</a>`);
 });
 return '<div class="kv">'+rows.map(([k,v])=>`<div>${esc(k)}</div><div>${v}</div>`).join('')+'</div>'
  +`<div class="source">${esc(krtTepSourceNote(x))}.`
  +(total>0&&nonres>0&&gap>1000
    ?` Всего минус жильё и нежилое оставляет ${esc(fmtArea(gap))} — эту разницу источник не объясняет.`:'')
  +(links.length?'<div>Источник: '+links.join(' · ')+'</div>':'')
  +'</div>';
}

function krtTenderBlock(x){
 // Лоты берутся общим ответом (`krtLots`), а не кэшем вкладки: связку помнит
 // сервер, и блок обязан её видеть так же, как строка таблицы. Иначе «Лоты на
 // торгах» есть только у того, кто в этой же вкладке открыл соседнюю.
 const lots=krtLots(x);
 if(!lots.length)return '';
 return '<div class="section"><h3>Лоты на торгах</h3><div class="items">'
  +lots.map(v=>`<div class="item"><b>${esc(v.source||'торги')}${v.deadline?' · заявки до '+esc(v.deadline):''}</b>`
   +`${v.url?`<a href="${esc(v.url)}" target="_blank" rel="noopener">${esc(v.title||v.address||'лот')}</a>`:esc(v.title||'')}`
   +`${v.verification_state!=='verified'||!v.last_verified_at?'<div class="source warn">Актуальность не подтверждена</div>':''}${v.price_rub?'<div class="source">'+esc((v.verification_state==='verified'?'':'Ранее: ')+(v.price_basis==='current_price_rub'?'текущая цена: ':v.price_basis==='start_price_rub'?'начальная цена: ':'вид цены не подтверждён: ')+fmtMln(Number(v.price_rub)/1e6))+'</div>':''}</div>`).join('')
  +'</div><div class="source">Совпадение по улице и владению или по кадастровому номеру. '
  +'Лот, привязанный неверно, объявил бы площадку проданной, поэтому правило строгое.</div></div>';
}
// Карта КРТ Москвы. Подложка — та же серверная склейка `/land/basemap`, что у
// карточки участка: своей проекции модуль не заводит. Контуры приходят уже в
// метрах меркатора — переводить их в браузере значило бы завести вторую
// проекцию, а перепутанный порядок пары «широта, долгота» молча зеркалит
// полигон: он остаётся правдоподобным и встаёт не туда.
const KRT_MAP={w:1200,h:760,pad:0.02,data:null,busy:false,whole:false};
function krtMapColour(site,lots){
 if(lots)return '#C4581B';                                   // есть лот на торгах
 return String(site.status||'').toLowerCase().includes('реализац')?'#4E9BDE':'#C0392B';
}
// Кадр по основной массе площадок. Общая рамка тянется до Зеленограда и Новой
// Москвы, и город в ней сжимается в пятно: на снимке 263 контура занимали
// пятую часть поля. Берём пятый и девяносто пятый процентиль центров, а
// оставшиеся за кадром называем числом — молча обрезанная площадка читается
// как её отсутствие.
function krtMapFrame(sites,whole){
 const xs=sites.map(s=>s.centre_merc&&s.centre_merc[0]).filter(v=>Number.isFinite(v)).sort((a,b)=>a-b);
 const ys=sites.map(s=>s.centre_merc&&s.centre_merc[1]).filter(v=>Number.isFinite(v)).sort((a,b)=>a-b);
 if(!xs.length||!ys.length)return null;
 const at=(arr,q)=>arr[Math.min(arr.length-1,Math.max(0,Math.round((arr.length-1)*q)))];
 const box=whole?[xs[0],ys[0],xs[xs.length-1],ys[ys.length-1]]
                :[at(xs,0.05),at(ys,0.05),at(xs,0.95),at(ys,0.95)];
 const outside=sites.filter(s=>{const c=s.centre_merc;
   return c&&(c[0]<box[0]||c[0]>box[2]||c[1]<box[1]||c[1]>box[3])}).length;
 return {box,outside};
}
function krtMapPlace(bbox){
 // Кадр с полями и с поправкой на форму окна: растянутый по одной оси кадр
 // увёл бы контуры относительно подложки, а выглядело бы это как неточность
 // источника.
 const [x0,y0,x1,y1]=bbox, padX=(x1-x0)*KRT_MAP.pad, padY=(y1-y0)*KRT_MAP.pad;
 let ax=x0-padX, ay=y0-padY, bx=x1+padX, by=y1+padY;
 const want=KRT_MAP.w/KRT_MAP.h, have=(bx-ax)/(by-ay);
 if(have>want){const need=(bx-ax)/want-(by-ay);ay-=need/2;by+=need/2}
 else{const need=(by-ay)*want-(bx-ax);ax-=need/2;bx+=need/2}
 return {ax,ay,bx,by,
   px:(x)=>(x-ax)/(bx-ax)*KRT_MAP.w,
   py:(y)=>(by-y)/(by-ay)*KRT_MAP.h};
}
async function loadKrtMap(){
 const box=document.getElementById('krtMapBody');
 if(!box||KRT_MAP.busy)return;
 if(KRT_MAP.data){box.innerHTML=krtMapMarkup(KRT_MAP.data);krtMapBind();return}
 KRT_MAP.busy=true;
 box.innerHTML='<div class="notice"><span class="spinner"></span>Читаю реестр КРТ с официальными границами…</div>';
 try{
  const d=await askJson('/auctions/krt/map');
  KRT_MAP.data=d;
  box.innerHTML=krtMapMarkup(d);
  krtMapBind();
  // Число площадок карты — ответ источника, а не подпись: в заголовке стояло
  // зашитое «263 площадки», а файл города к 06.09.2026 нёс уже 277. Пока карту
  // не открыли, числа нет вовсе: «не спрашивали» и «столько-то» — разные ответы.
  const head=document.getElementById('krtMapSummary');
  const seen=Number(d.count||(d.sites||[]).length||0);
  if(head&&seen)head.textContent='Карта КРТ Москвы — '+seen+' площадок с официальными границами';
 }catch(e){
  // Источник не ответил — это ответ, а не пустая карта: пустое поле читалось
  // бы как «площадок нет».
  box.innerHTML=`<div class="notice warn">Карта не построена: ${esc(String(e.message||e))}. `
   +'Это не значит, что площадок нет — реестр не прочитан.</div>';
 }finally{KRT_MAP.busy=false}
}
// Чего на карте НЕТ — числом и причиной. Файл карты города несёт не весь
// реестр, и молча пропущенная площадка читается как её отсутствие: про
// Нагатино владелец спросил трижды, глядя на карту без него (04.09.2026).
// Три состояния разные: нарисовано по решению, перечень ещё не читали (наш
// пробел, дочитывает фон) и спросили — контура нет (ответ документа).
function krtMapCoverage(d,drawn){
 const sup=d.supplement||{}, c=sup.counts||{};
 if(sup.problem)
  return `<div class="notice warn">Полнота карты не проверена: ${esc(String(sup.problem))}. `
   +'Это не значит, что нарисованы все площадки реестра.</div>';
 const missing=(c.drawn||0)+(c.unread||0)+(c.no_outline||0);
 if(!missing)return '';
 const bits=[];
 if(c.drawn)bits.push(`${c.drawn} нарисованы пунктиром — контур собран из участков ЕГРН `
   +'по перечню проекта решения');
 if(c.unread)bits.push(`${c.unread} ещё не прочитаны — перечни решений дочитываются фоном, `
   +'откройте карту снова через минуту');
 if(c.no_outline)bits.push(`${c.no_outline} не нарисованы: в решении нет участков с контуром`);
 const gaps=(sup.gaps||[]).filter(g=>g.kind==='no_outline').slice(0,6)
   .map(g=>`${esc(String(g.name||g.slug||''))} — ${esc(String(g.reason||''))}`).join('; ');
 return `<div class="source" style="margin-top:8px">Из ${c.catalogue||0} площадок каталога `
  +`${c.in_map||0} есть в файле карты города, остальные ${missing}: ${bits.join('; ')}.`
  +(gaps?` Из ненарисованных: ${gaps}.`:'')+'</div>';
}
function krtMapMarkup(d){
 const sites=(d.sites||[]).filter(s=>(s.rings_merc||[]).length);
 if(!sites.length||!d.bbox_merc)
  return '<div class="notice warn">В реестре нет ни одного контура — рисовать нечего.</div>';
 const frame=krtMapFrame(sites,!!KRT_MAP.whole);
 if(!frame)return '<div class="notice warn">У площадок нет ни одной точки — кадр не построить.</div>';
 const place=krtMapPlace(frame.box);
 const src='/land/basemap?'+new URLSearchParams({
   bbox:[place.ax,place.ay,place.bx,place.by].join(','), width:String(KRT_MAP.w)});
 const shapes=sites.map((s,i)=>{
  const lots=(state.krtTenders[s.slug]||[]).length;
  const colour=krtMapColour(s,lots);
  const paths=(s.rings_merc||[]).map(ring=>'M'+ring.map(p=>
    place.px(p[0]).toFixed(1)+' '+place.py(p[1]).toFixed(1)).join('L')+'Z').join(' ');
  // Контур из перечня решения рисуется пунктиром: это состав территории по
  // документу, а не официальный полигон города. Нарисованные одинаково, два
  // источника выглядели бы одним, и приближение читалось бы как граница.
  const guess=s.outline_source==='decision';
  return `<path d="${paths}" fill="${colour}" fill-opacity="${guess?'0.16':'0.34'}" stroke="${colour}"`
   +` stroke-width="1.1"${guess?' stroke-dasharray="4 3"':''} data-i="${i}" class="krtshape"></path>`;
 }).join('');
 const counts={};
 sites.forEach(s=>{const k=s.status||'—';counts[k]=(counts[k]||0)+1});
 const legend=Object.entries(counts).map(([name,n])=>
   `<span style="margin-right:14px;white-space:nowrap"><span style="display:inline-block;width:10px;height:10px;`
   +`background:${String(name).toLowerCase().includes('реализац')?'#4E9BDE':'#C0392B'};margin-right:5px"></span>`
   +`${esc(name)} — ${n}</span>`).join('')
  +'<span style="margin-right:14px;white-space:nowrap"><span style="display:inline-block;width:10px;height:10px;'
  +'background:#C4581B;margin-right:5px"></span>есть лот на торгах</span>'
  +(sites.some(s=>s.outline_source==='decision')
    ? '<span style="margin-right:14px;white-space:nowrap"><span style="display:inline-block;width:10px;height:10px;'
      +'border:1px dashed #555;margin-right:5px"></span>контур по перечню решения, не полигон города</span>' : '');
 // Живая карта — та же, что у карточки участка: тайлы, перетаскивание, колесо,
 // линейка. Печатную картинку она не подменяет (её видно сразу и она уезжает в
 // отчёт), а отвечает на другой вопрос — «что вокруг».
 const live=typeof openLandMap==='function'
  ? `<button type="button" id="krtMapLive" class="pdfbtn">Открыть живую карту — двигать и приближать</button> `
  : '<span>Живая карта не подключена: страница поднята без движка.</span> ';
 const scope=`<div class="source" style="margin:6px 0">${live}<button type="button" id="krtMapWhole" class="pdfbtn">`
   +(KRT_MAP.whole?'Показать город плотно':'Показать всю Москву')+'</button>'
   +(frame.outside?` <span>За кадром ${frame.outside} площадок(и) — Зеленоград и Новая Москва. `
     +'Кадр взят по основной массе: в общей рамке город сжимается в пятно.</span>':'')+'</div>';
 return `${scope}<div class="krtmap" style="position:relative;max-width:100%;overflow:auto">
   <div style="position:relative;width:${KRT_MAP.w}px;height:${KRT_MAP.h}px">
     <img src="${src}" alt="" width="${KRT_MAP.w}" height="${KRT_MAP.h}" id="krtMapShot"
          title="Нажмите, чтобы открыть живую карту"
          style="position:absolute;left:0;top:0;width:100%;height:100%;object-fit:cover;cursor:zoom-in">
     <svg viewBox="0 0 ${KRT_MAP.w} ${KRT_MAP.h}" width="${KRT_MAP.w}" height="${KRT_MAP.h}"
          style="position:absolute;left:0;top:0">${shapes}</svg>
     <div id="krtMapTip" style="position:absolute;display:none;pointer-events:none;z-index:3;
          background:#fff;border:1px solid var(--line);padding:8px 10px;font-size:12px;max-width:320px"></div>
   </div></div>
  <div class="source" style="margin-top:8px">${legend}</div>
  ${krtMapCoverage(d,sites)}
  <div class="source">Границы — официальные полигоны реестра КРТ (${sites.length} площадок).
   Подложка — та же карта улиц, что в карточке участка. Наведите на площадку, чтобы увидеть сводку;
   нажмите на неё, чтобы открыть карточку, а на свободное место — чтобы открыть живую карту.
   Этот кадр неподвижен намеренно: он же уходит в отчёт, и подвижную картинку туда не вставить.</div>`;
}
// Живая карта площадок. Своей проекции и своих тайлов здесь нет — всё берётся
// у движка (`openLandMap`), потому что разошедшиеся проекции кладут контур
// рядом с подложкой, а выглядит это как неточность источника.
function openKrtLiveMap(sites){
 if(typeof openLandMap!=='function')return;
 const shapes=(sites||[]).filter(s=>(s.rings_merc||[]).length).map(s=>({
  rings:s.rings_merc,
  colour:krtMapColour(s,(state.krtTenders[s.slug]||[]).length),
  dashed:s.outline_source==='decision',
  key:s.slug||'',
  title:[s.name,[s.okrug,s.district].filter(Boolean).join(' · '),s.status,
         s.area_ha?s.area_ha+' га':''].filter(Boolean).join(' — '),
 }));
 if(!shapes.length)return;
 // Сколько контуров пришло из перечня решения, а не из файла карты: подпись
 // обязана назвать источник, иначе пунктир читается как та же официальная
 // граница, только тоньше.
 const byDoc=(sites||[]).filter(s=>s.outline_source==='decision'
   &&(s.rings_merc||[]).length).length;
 openLandMap({
  shapes:shapes,
  title:'Площадки КРТ Москвы — '+shapes.length+' контуров',
  note:'Тяните карту мышью или пальцем, колесо — увеличение. Нажмите на площадку, '
   +'чтобы открыть её карточку. Границы — официальный реестр КРТ, подложка — OpenStreetMap.'
   +(byDoc?' Пунктиром — '+byDoc+' площадок, которых в файле карты нет вовсе: '
     +'их контур собран из перечня участков проекта решения о КРТ, это состав территории '
     +'по документу, а не официальный полигон.':''),
  onPick:slug=>{
   const row=state.krt.find(x=>x.slug===slug);
   if(!row){const s=(sites||[]).find(v=>v.slug===slug);if(s&&s.url)window.open(s.url,'_blank','noopener');return}
   closeLandMap(); switchTab(true); selectKrt(row);
   document.getElementById('krtSide')?.scrollIntoView({block:'start'});
  },
 });
}
function krtMapBind(){
 const body=document.getElementById('krtMapBody');
 if(!body||!KRT_MAP.data)return;
 const sites=(KRT_MAP.data.sites||[]).filter(s=>(s.rings_merc||[]).length);
 const tip=document.getElementById('krtMapTip');
 const toggle=document.getElementById('krtMapWhole');
 if(toggle)toggle.onclick=()=>{KRT_MAP.whole=!KRT_MAP.whole;
   body.innerHTML=krtMapMarkup(KRT_MAP.data);krtMapBind()};
 const liveBtn=document.getElementById('krtMapLive');
 if(liveBtn)liveBtn.onclick=()=>openKrtLiveMap(sites);
 // Живая карта была только за кнопкой, и первым человек видел неподвижный
 // кадр — «карта крт статичная и неудобная» (владелец, 01.09.2026). Теперь её
 // открывает сам кадр. Контуры при этом по-прежнему ведут в карточку: они
 // лежат в SVG поверх картинки, и клик по контуру до картинки не доходит, а
 // по пустому месту SVG не ловится вовсе — там нет ни одной фигуры.
 const shot=document.getElementById('krtMapShot');
 if(shot)shot.onclick=()=>openKrtLiveMap(sites);
 body.querySelectorAll('path.krtshape').forEach(node=>{
  const s=sites[Number(node.dataset.i)];
  if(!s)return;
  node.style.cursor='pointer';
  node.addEventListener('mousemove',ev=>{
   if(!tip)return;
   const host=node.closest('div[style*="position:relative"]');
   const rect=host.getBoundingClientRect();
   const lots=(state.krtTenders[s.slug]||[]).length;
   tip.innerHTML=`<b>${esc(s.name)}</b><div class="source">${esc([s.okrug,s.district].filter(Boolean).join(' · '))}</div>`
    +`<div>${esc(s.status||'—')}${lots?' · есть лот на торгах':''}</div>`
    +`<div class="source">${s.area_ha?esc(s.area_ha)+' га':'площадь не указана'}`
    +`${s.total_gfa_sqm?' · '+fmtArea(s.total_gfa_sqm)+' всего':''}`
    +`${s.housing_gfa_sqm?' · жильё '+fmtArea(s.housing_gfa_sqm):''}</div>`;
   tip.style.display='block';
   tip.style.left=Math.min(rect.width-330,Math.max(0,ev.clientX-rect.left+14))+'px';
   tip.style.top=Math.max(0,ev.clientY-rect.top+14)+'px';
  });
  node.addEventListener('mouseleave',()=>{if(tip)tip.style.display='none'});
  node.addEventListener('click',()=>{
   // Площадка карты и площадка каталога — одна и та же, и открывается та же
   // карточка. Каталог её ещё не показывает — честно уводим на портал.
   const row=state.krt.find(x=>x.slug===s.slug);
   if(row){switchTab(true);selectKrt(row);row&&document.getElementById('krtSide')?.scrollIntoView({block:'start'})}
   else window.open(s.url,'_blank','noopener');
  });
 });
}
function krtIntentBlock(x){
 const it=krtIntent(x);
 if(!it)return '<div class="notice">Проект решения ещё не прочитан — чьё это КРТ и есть ли оператор, сказать нечем.</div>';
 const rows=[];
 // Вид КРТ — термин ГОРОДА и про то, что на территории СЕЙЧАС, а не про то,
 // что построят: КРТ нежилой застройки сплошь и рядом строит жильё по
 // программе реновации («почему нежилой застройки в виде КРТ это жилое»,
 // владелец 02.09.2026). Чьё это слово и о чём оно — часть самого слова.
 rows.push(['Вид КРТ по решению города', it.kind
   ?esc(it.kind)+'<div class="source">Слово города: вид КРТ определяется тем, что на '
     +'территории сейчас, а не тем, что на ней построят. В КРТ нежилой застройки жильё '
     +'строят обычно — что именно, сказано строкой ниже и в самом решении.</div>'
   :'<span class="muted">в заголовке решения не назван</span>']);
 rows.push(['Городские нужды', (it.city_needs||[]).length
   ?esc(it.city_needs[0])
   :(it.decision_read?'<span class="muted">в проекте решения не найдено — это не «нет»</span>'
              :'<span class="muted">не найдено. Оборота «городские нужды» на карточках нет вовсе — город называет это Программой реновации, её и ищем</span>')]);
 const who=it.operator_name?esc(it.operator_name):'';
 rows.push(['Оператор', who||((it.operator||[]).length?esc(it.operator[0])
   :(it.probed?'<span class="muted">не назван ни в карточке, ни в решении — это не «нет»</span>'
              :'<span class="muted">источник не прочитан</span>'))]);
 // Блок уже лежит внутри «Что про площадку известно» — своей складки ему не нужно.
 return '<div id="krtIntentBox"><div class="section"><h3>Чьё это КРТ</h3><div class="kv" style="border:0">'
  +rows.map(([k,v])=>`<div>${k}</div><div>${v}</div>`).join('')
  +'</div><div class="source">Читается из карточки krt.mos.ru и проекта решения на mos.ru. '
  +'Признак ставится только вместе с цитатой: список слов — это поиск, а не утверждение.</div></div></div>';
}
function krtShareText(x){
 const r=state.krtRank[x.slug]||{}, m=state.krtModels[x.slug]||{};
 const light=r.traffic_light||m.traffic_light||{};
 const lines=['КРТ · '+(x.name||''), [x.okrug,x.district].filter(Boolean).join(' · ')];
 if(x.area_ha)lines.push('Площадь: '+x.area_ha+' га');
 if(x.total_gfa_sqm)lines.push('Объём: '+fmtArea(x.total_gfa_sqm)+' всего, '+fmtArea(x.housing_gfa_sqm)+' жильё');
 if(light.label)lines.push('Модель DevelopAid: '+light.label);
 if(r.entry_capacity_rub_per_sqm!=null)
  lines.push('Потолок цены входа: '+new Intl.NumberFormat('ru-RU').format(r.entry_capacity_rub_per_sqm)
   +' ₽/м² продаваемой'+(r.entry_capacity_mln!=null?' · '+fmtMln(r.entry_capacity_mln):''));
 if(r.project_llcr_x!=null)lines.push('LLCR проекта: '+Number(r.project_llcr_x).toFixed(2)+'x'
   +(r.weakest_phase_llcr_x!=null?' · слабейшая очередь '+Number(r.weakest_phase_llcr_x).toFixed(2)+'x':''));
 if(r.margin_pct!=null)lines.push('Маржа до неизвестных обязательств: '+Number(r.margin_pct).toFixed(1)+'%');
 if(r.segment)lines.push('Класс от маркетинга: '+r.segment
   +(r.start_price_rub_sqm?' · старт '+new Intl.NumberFormat('ru-RU').format(r.start_price_rub_sqm)+' ₽/м²':''));
 if(r.available===false&&r.reason)lines.push('Не посчитано: '+r.reason);
 lines.push('');
 lines.push('Чего нет в оценке: цена аукциона (в каталоге krt.mos.ru её нет), '
  +'обязательства КРТ сверх опубликованных, границы территории.');
 lines.push('Оценка предварительная, до проверки документов. DevelopAid.');
 lines.push(location.origin+'/auctions#krt='+encodeURIComponent(x.slug));
 return lines.filter(v=>v!==undefined&&v!==null).join('\n');
}
async function shareKrt(x){
 const text=krtShareText(x), note=$('krtShareNote');
 const say=t=>{if(note){note.textContent=t;note.style.display=''}};
 try{
  if(navigator.share){await navigator.share({title:'КРТ · '+(x.name||''),text:text});return}
  await navigator.clipboard.writeText(text);
  say('Разбор скопирован — вставьте в переписку.');
 }catch(e){
  // Отказ бывает и намеренным: человек закрыл окно «Поделиться».
  if(e&&e.name==='AbortError')return;
  say('Скопировать не удалось: '+(e&&e.message?e.message:e));
 }
}
async function loadKrtMarket(x){const b=$('krtMarket'),out=$('krtMarketResult');b.disabled=true;b.innerHTML='<span class="spinner"></span>Рынок → модель';out.innerHTML='<div class="notice"><span class="spinner"></span>Определяю продукт и цену, затем запускаю финансовый движок и автоматические очереди…</div>';try{const q=new URLSearchParams();const rr=krtRatios();if(rr)q.set('tep_ratios',rr);const d=await askJson('/auctions/krt/'+encodeURIComponent(x.slug)+'/market'+(q.toString()?'?'+q:''),{cache:'no-store'}).catch(needLogin);if(d.model_screening)state.krtScreening[x.slug]=d.model_screening;if(d.model_screening?.available){state.krtModels[x.slug]=d.model_screening;renderKrt()}renderKrtRatios(x);delete state.krtReports[x.slug];loadKrtRanking();renderKrtOutcome(x,d)}catch(e){const box=$('krtOutcomeBox');if(box)box.innerHTML=`<div class="section"><h3>Предварительный прогон модели</h3><div class="notice warn">${esc(e.message||e)}</div></div>`;out.innerHTML=''}finally{b.disabled=false;b.textContent='Пересчитать сейчас'}}
// Что дал город и во что это разложено. Три слагаемых карточки — жилое,
// нежилое и общественно-деловое — это его данные; наше здесь только правило
// раскладки, и оно названо у каждой строки. Своей арифметики блок не ведёт:
// числа посчитаны сервером, второй счёт разошёлся бы с первым молча.
function renderKrtProgramme(p){
 if(!p)return '';
 const c=p.city||{},bal=p.balance||{};
 const why={decision:'по решению города',norm:'по нормативу',norm_after_named:'по нормативу — объект в решении назван, мощность нет'};
 const social=(p.social||[]).filter(r=>Number(r.places)>0).map(r=>
  `<div class="item"><b>${esc(r.label)} · ${fmtArea(r.gba_sqm)}</b>${new Intl.NumberFormat('ru-RU').format(Math.round(r.places))} ${r.kind==='clinic'?'пос./смену':'мест'} · ${esc(why[r.source]||r.source)}${(r.quotes||[]).length?`<div class="source">${esc(r.quotes[0])}</div>`:''}</div>`).join('');
 const balance=!bal.total_published
  ? '<div class="notice warn">Общий объём застройки город не опубликовал — сходимость слагаемых проверить не на чем.</div>'
  : (bal.matches
     ? `<div class="source">Слагаемые карточки сходятся с её общим объёмом ${fmtArea(c.total_gfa_sqm)}.</div>`
     : `<div class="notice warn">Слагаемые дают ${fmtArea(bal.declared_sum_sqm)} при общем объёме ${fmtArea(c.total_gfa_sqm)} — разница ${fmtArea(bal.difference_sqm)}. В модель взяты слагаемые.</div>`);
 return `<div class="section"><h3>Что дал город и во что это разложено</h3><div class="kv">`
  +`<div>Территория</div><div>${c.area_ha?new Intl.NumberFormat('ru-RU',{maximumFractionDigits:2}).format(c.area_ha)+' га':'не опубликована'}</div>`
  +`<div>Жилое назначение</div><div>${fmtArea(c.housing_gfa_sqm)}</div>`
  +`<div>Нежилое назначение</div><div>${fmtArea(c.nonresidential_gfa_sqm)}</div>`
  +(Number(c.utility_gfa_sqm)>0
    ? `<div title="Решение задаёт этот объём МИНИМУМОМ и внутри нежилого назначения. Продуктом девелопера он не является: модель его не строит и не оценивает — об этом сказано в «чего нет в расчёте».">Коммунальное, производственное и иное</div><div>${fmtArea(c.utility_gfa_sqm)} · минимум по решению</div>` : '')
  +`<div>Общественно-деловое</div><div>${fmtArea(c.business_gfa_sqm)}</div>`
  +`<div>Население по 33 м² квартир</div><div>${new Intl.NumberFormat('ru-RU').format(p.population||0)} чел.${c.zone_two?' · вторая зона нормирования':''}</div>`
  +`</div>${balance}`
  +(social?`<div class="items">${social}</div>`:'<div class="source">Соцобъекты по нормативу не потребовались.</div>')
  +(p.commercial_negative
    ? `<div class="notice warn">Соцобъекты ${fmtArea(p.social_gba_sqm)} больше всего нежилого объёма города — остатка на ОСЗ и ТЦ нет. Обнулять его молча нельзя: либо город учёл соцобъекты вне нежилого назначения, либо норматив к площадке применяется не целиком.</div>`
    : `<div class="source">Остаток нежилого за вычетом соцобъектов — ${fmtArea(p.commercial_gba_sqm)} ГНС на ОСЗ и ТЦ; общественно-деловое ${fmtArea(p.offices_gba_sqm)} принято офисами.</div>`)
  +`</div>`;
}
// Список в карточке живёт ОДНИМ правилом, и порог назван здесь один раз:
// пусто — ничего или названная причина; коротко — открытым; длинно — складкой
// с числом. Раскрытие ради двух строк заставляет нажимать впустую, а двадцать
// четыре объекта сноса открытым текстом — стена, в которой не видно соседних
// разделов: на Мира, вл. 122 требования давали 102 строки подряд.
// Число в заголовке обязательно: закрытый список без числа читается как
// отсутствующий, а «— 0» — как пустой экран за нажатием.
const KRT_LIST_OPEN_LIMIT=4;
function krtList(title,items,opts){
 const o=opts||{};
 const list=Array.isArray(items)?items.filter(v=>v!==null&&v!==undefined&&v!==''):[];
 if(!list.length)
  return o.missing
   ? `<div class="section"><h3>${esc(title)}</h3><div class="notice warn">${esc(o.missing)}</div></div>`
   : '';
 const row=o.row||(v=>`<div class="item">${esc(v)}</div>`);
 const head=`${esc(title)} — ${list.length}${o.word?' '+esc(o.word):''}`;
 const body=`<div class="items">${list.map(row).join('')}</div>`;
 return list.length<=KRT_LIST_OPEN_LIMIT
  ? `<div class="section"><h3>${head}</h3>${body}</div>`
  : `<details class="fold"><summary>${head}</summary><div class="foldbody">${body}</div></details>`;
}
// Числа прогона. Светофор и вывод стоят выше, в первой группе: пока они
// открывали этот же блок, один и тот же LLCR рассказывался дважды подряд.
function renderKrtModel(m){
 if(!m?.available)return '';
 const t=m.traffic_light||{},market=m.market||{},ph=m.phasing||{},abs=m.absorption||{},k=m.metrics||{},cap=m.entry_capacity,phases=ph.phases||[];
 const pace=abs.available?`${new Intl.NumberFormat('ru-RU',{maximumFractionDigits:1}).format(abs.market_units_per_month)} ДДУ/мес. · ${esc(abs.sellout_months_per_phase)} мес. на очередь`:'не определён';
 return `<div class="section"><h3>Числа прогона модели</h3><div class="kv"><div>Класс из маркетинга</div><div>${esc(market.recommended_segment||'—')}</div><div>Стартовая цена</div><div class="money">${market.start_price_rub_sqm?new Intl.NumberFormat('ru-RU').format(market.start_price_rub_sqm)+' ₽/м²':'—'}</div><div>Темп / реализация</div><div>${pace}</div><div>Очереди</div><div>${esc(ph.count||1)} · автоматически${ph.target_saleable_sqm?', цель '+fmtArea(ph.target_saleable_sqm):''}</div><div>Продаваемая площадь</div><div>${fmtArea(ph.saleable_sqm)}</div><div>LLCR проекта</div><div>${Number.isFinite(Number(k.project_llcr_x))?Number(k.project_llcr_x).toFixed(2)+'x':'—'}</div><div>LLCR слабейшей очереди</div><div>${Number.isFinite(Number(k.weakest_phase_llcr_x))?Number(k.weakest_phase_llcr_x).toFixed(2)+'x':'—'}</div><div>Маржа до неизвестных обязательств</div><div>${Number.isFinite(Number(k.margin_pct))?Number(k.margin_pct).toFixed(1)+'%':'—'}</div><div>Чистая прибыль до цены входа</div><div>${fmtMln(k.net_profit_mln)}</div><div>Резерв при LLCR 1,20x</div><div>${cap?.available?fmtMln(cap.amount_mln):'—'}</div></div>${renderKrtProgramme(m.programme)}${cap?.available?`<div class="notice warn">${esc(cap.meaning)}</div>`:''}${phases.length>1?`<div class="items">${phases.map(p=>`<div class="item"><b>${esc(p.name)} · LLCR ${Number(p.llcr_x||0).toFixed(2)}x</b>${fmtArea(p.saleable_sqm)} продаваемых · маржа ${Number(p.margin_pct||0).toFixed(1)}%</div>`).join('')}</div>`:''}${krtList('Что поставлено в модель',m.assumptions,{word:'допущени(й)'})}${krtList('Что пока не учтено',m.exclusions,{word:'пункт(ов)',row:x=>`<div class="item"><b>Нужно добавить</b>${esc(x)}</div>`})}</div>`
}
// Исход площадки рисуется ОДНИМ кодом для свежего прогона и для сохранённого
// отчёта, и раскладывается по двум местам карточки: вывод — в первую группу,
// числа и соседи — в третью. Пока отрисовщика было два, свежий прогон показывал
// вывод по рынку без Платона, а сохранённый — Платона без вывода.
// Кнопка передачи и строка под ней — один ответ на «есть ли что передавать».
function refreshKrtHandoff(x){
 const b=$('krtHandoff'); if(!b)return;
 const why=krtHandoffBlock(x,state.krtModels[x.slug]);
 b.disabled=!!why; b.title=why||''; b.textContent=KRT_HANDOFF_LABEL;
 const said=$('krtHandoffWhy');
 if(said){ said.textContent=why||''; said.style.display=why?'':'none' }
}
function renderKrtOutcome(x,d){
 const o=krtOutcome(d);
 // Ответ Платона приходит один, без модели и рынка: посчитанное не
 // выбрасывают — модель берётся из состояния, а не гасится пустотой груза.
 if(!o.model&&state.krtModels[x.slug])o.model=state.krtModels[x.slug];
 const box=$('krtOutcomeBox');
 if(box)box.innerHTML=krtOutcomeHtml(o);
 // Ответ приезжает ПОЗЖЕ отрисовки карточки, а кнопка передачи гасится по
 // нему: без этого она осталась бы обещать действие, которого не будет.
 refreshKrtHandoff(x);
 const out=$('krtMarketResult');
 if(!out)return;
 const when=o.when?new Date(o.when*1000).toLocaleString('ru-RU'):'';
 out.innerHTML=(when?`<div class="notice"><b>Отчёт посчитан ${esc(when)}</b><div class="source" style="margin-top:5px">Числа ниже взяты из этого прогона. «Пересчитать сейчас» повторит его с сегодняшним рынком.</div></div>`:'')
  +renderKrtModel(o.model)
  +(o.market?krtMarketBlocks(o.market):'');
}
// Рынок рядом и список соседей рисуются одним куском и для свежего запроса, и
// для сохранённого отчёта: две разметки на одни данные разошлись бы, и человек
// увидел бы про одну площадку два разных списка соседей.
function krtMarketBlocks(d){
 const peers=d.peers||[],hint=d.price_hint||{},c=d.comparison||{},analysis=d.analysis||{},verdict=analysis.site||analysis.overall||{};
 const price=verdict.price_per_sqm||hint.price_per_sqm;
 return `<div class="section"><h3>Рынок рядом</h3><div class="kv"><div>Радиус</div><div>${esc(c.radius_km||3)} км</div><div>Найдено проектов</div><div>${esc(c.found??peers.length)}</div><div>Использовано</div><div>${esc(c.used??peers.length)}</div><div>Ориентир цены</div><div class="money">${price?new Intl.NumberFormat('ru-RU').format(price)+' ₽/м²':'—'}</div></div></div><details class="fold"><summary>Реализуемые проекты рядом — ${peers.length}</summary><div class="foldbody"><div class="items">${peers.length?peers.map(p=>`<div class="item"><b>${esc(p.name)} · ${esc(p.distance_km??'—')} км</b><div>${p.price_per_sqm?new Intl.NumberFormat('ru-RU').format(p.price_per_sqm)+' ₽/м²':'цена не опубликована'}${p.price_per_sqm_min?' · от '+new Intl.NumberFormat('ru-RU').format(p.price_per_sqm_min):''}</div><div class="source">${esc([p.developer,p.segment,p.living_area?'объём '+fmtArea(p.living_area):null,p.remaining_units?'остаток '+p.remaining_units+' лотов':null,p.units_per_month?'темп '+p.units_per_month+' ДДУ/мес':null].filter(Boolean).join(' · '))}</div></div>`).join(''):'<div class="notice">Сопоставимых проектов в выбранном радиусе не найдено.</div>'}</div></div></details>`;
}
// Что Платон видит: то же, что человек на экране. Числа собираются здесь и
// подаются готовыми — модель их не считает, она читает посчитанное.
function askDigest(){
 const head=[], rows=[], chosenLines=[];
 const krtMode=!$('krtPanel').classList.contains('hidden');
 if(krtMode){
  const list=state.krtFiltered||[];
  head.push(`ОТОБРАНО ПЛОЩАДОК КРТ: ${list.length} из ${(state.krt||[]).length} в каталоге.`);
  list.slice(0,12).forEach(x=>{
   const sc=krtScore(x), rank=state.krtRank[x.slug]||{};
   rows.push(`— ${x.name} (${[x.okrug,x.district].filter(Boolean).join(', ')}): балл ${sc.score}`
    +` (потенциал по ТЭП ${sc.base}${sc.counted?`, расчёт снял ${sc.cut}%`:`, модель не считалась${sc.reason?': '+sc.reason:''}`})`
    +`; жильё ${fmtArea(x.housing_gfa_sqm)}, всего ${fmtArea(x.total_gfa_sqm)}, ${x.area_ha||'—'} га`
    +(rank.project_llcr_x!=null?`; LLCR ${Number(rank.project_llcr_x).toFixed(2)}x`:'')
    +(rank.margin_pct!=null?`, маржа ${Number(rank.margin_pct).toFixed(1)}%`:'')
    +(rank.entry_capacity_rub_per_sqm!=null?`, потолок входа ${rank.entry_capacity_rub_per_sqm} ₽/м² продаваемой`:'')
    +(x.is_new?'; появилась в каталоге недавно':''));
  });
  if(list.length>12)rows.push(`(показаны первые 12 из ${list.length})`);
  const chosen=state.selectedKrt;
  if(chosen){
   const sc=krtScore(chosen), model=state.krtModels[chosen.slug];
   chosenLines.push(`ВЫБРАНА: ${chosen.name}. Балл ${sc.score} из потенциала ${sc.base}.`);
   if(sc.cuts.length)chosenLines.push('Снижения: '+sc.cuts.map(c=>`${c.label} −${c.points}%`).join('; ')+'.');
   if(model?.text)chosenLines.push('Модель: '+model.text);
   (model?.exclusions||[]).slice(0,6).forEach(x=>chosenLines.push('НЕ УЧТЕНО: '+x));
  }
 }else{
  // Платону список идёт в том же виде, в каком он на экране: тридцать
  // одинаковых гаражей одной строкой. Отдай ему все тридцать — и половину
  // вопроса займут повторы, а полезный лот в двенадцать строк не влезет.
  const list=state.filtered||[], fams=state.families||[];
  head.push(`ОТОБРАНО ЛОТОВ: ${list.length} из ${(state.lots||[]).length} в выборке`
   +`; строк на экране ${fams.length} — повторы одного извещения схлопнуты в группу.`);
  fams.slice(0,12).forEach(f=>{
   const l=f.lead, sc=f.score;
   rows.push(`— ${l.title||l.address||'лот'} (${kindLabel(l.lot_kind)})`
    +(f.collapsed?`, ГРУППА ПОВТОРОВ: ${f.count} лотов, цена ${lotRange(f.priceMin,f.priceMax,fmtMoney)}, площадь ${lotRange(f.areaMin,f.areaMax,fmtArea)}`:'')
    +`: балл ${sc.score}`
    +` из потенциала ${sc.base}${sc.cut?`, снято ${sc.cut}%`:''}`
    +(f.collapsed?` (балл лучшего в группе)`:`; площадь ${fmtArea(l.land_area_sqm)}, цена ${fmtMoney(l.current_price_rub??l.start_price_rub)}`)
    +`, заявка до ${lotDeadline(l)||'—'}, документов ${(l.documents||[]).length}`
    +(sc.cuts.length?`; снижено за: ${sc.cuts.map(c=>c.label).join(', ')}`:''));
  });
  if(fams.length>12)rows.push(`(показаны первые 12 строк из ${fams.length})`);
  if(state.selected){
   const sc=lotScore(state.selected), sr=state.selected.screening||{};
   chosenLines.push(`ВЫБРАН: ${state.selected.title||state.selected.address}. Балл ${sc.score} из потенциала ${sc.base}.`);
   if(sr.why_here)chosenLines.push('Почему в выборке: '+sr.why_here);
   (sr.concerns||[]).slice(0,6).forEach(x=>chosenLines.push('НАСТОРАЖИВАЕТ: '+x));
   (sr.verify_before_calculation||[]).slice(0,6).forEach(x=>chosenLines.push('ПРОВЕРИТЬ ДО РАСЧЁТА: '+x));
  }
 }
 // Выбранное идёт первым: спрашивают обычно про него, а список — то, среди
 // чего оно выбрано.
 return {head, groups:[{name:'выбранное', lines:chosenLines}, {name:'список', lines:rows}]};
}

// Разделы в порядке важности: что не влезло, названо в самом вопросе.
const ASK_ORDER=['выбранное','список','охват'];

function askMessage(question){
 const parts=askDigest();
 const preamble='Ниже то, что сейчас открыто в модуле торгов DevelopAid. Числа посчитаны '
  +'движком — не пересчитывай их, объясни и ответь по ним. Чего в списке нет, того не '
  +'выдумывай: скажи, что данных нет.\n\n';
 const tail='\n\nВопрос: '+question;
 // Бюджет считается на ВСЁ сообщение: у Платона предел 4000 знаков, и
 // превышение — отказ «вопрос слишком длинный» ровно там, где данных больше
 // всего. Списки тут и раньше резались по двенадцать строк, а общего счёта не
 // было вовсе: один выбранный лот, у которого в названии весь перечень ЗОУИТ,
 // выносил вопрос за предел.
 const room=3900-preamble.length-tail.length;
 return preamble+platoPack(parts.head, parts.groups, {limit: Math.max(400, room),
   order: ASK_ORDER, lineLimit: 240})+tail;
}

// Что Платон видит СЕЙЧАС. Стояло подписью под карточкой внизу страницы;
// карточки больше нет — разговор зовёт всплывающая кнопка, — и подпись переехала
// в шапку самого ящика. Второй такой строки на экране не бывает: два ответа на
// «что он видит» разошлись бы молча.
function renderAskContext(){
 // Спрашивают через `typeof`: вызов стоит выше объявления груза по файлу, и
 // порядок в скрипте на десять тысяч строк глазами не проверить.
 if(typeof AUCTION_SURFACE==='undefined'||!$('krtPanel'))return;
 const krtMode=!$('krtPanel').classList.contains('hidden');
 const count=krtMode?(state.krtFiltered||[]).length:(state.filtered||[]).length;
 const chosen=krtMode?state.selectedKrt:state.selected;
 const what=krtMode?'площадок КРТ':'лотов';
 const none=krtMode?'; ни одна не выбрана':'; ни один не выбран';
 const one=krtMode?' и выбранную — ':' и выбранный — ';
 AUCTION_SURFACE.hint=`Платон видит то, что на экране: ${count} ${what} после фильтра`
  +(chosen?one+(chosen.name||chosen.title||chosen.address):none)
  +'. Числа он не считает — их считает движок, Платон их читает.';
 // Ящик может быть открыт прямо сейчас: подпись в нём обязана догнать экран,
 // иначе она отвечает о прошлом фильтре.
 if(document.querySelector('.ai-drawer.open')) platoOpen(AUCTION_SURFACE);
}
// Разговор о торгах. Один ответ на вопрос — это справка, а уточнить её было
// нечем: Платон сказанного не помнил.
const auctionTalk=platoThread();

// Что кладёт в вопрос страница торгов. Опрос, отрисовка разговора и оболочка
// живут в пакете (`plato_question`): копий у них было три, и расходились они
// молча — здесь, например, не показывалась стадия, и долгий ответ выглядел
// зависанием.
const AUCTION_SURFACE={
 talk: auctionTalk,
 hint: 'Он видит то, что открыто на экране: отобранные лоты и площадки КРТ, '
   +'а с выбранной — её оценку и расчёт. Считает движок, модель ничего не пересчитывает.',
 chips: [
  ['Что смотреть первым?','Что из отобранного стоит смотреть первым и почему?'],
  ['Чем опасна выбранная?','Чем опасна выбранная площадка? Назови три риска по убыванию цены вопроса.'],
  ['Чего не хватает?','Каких данных не хватает, чтобы считать эту площадку всерьёз?'],
  ['Сравни отобранные','Сравни отобранные площадки между собой: где экономика лучше и за счёт чего?']
 ],
 message: question=>askMessage(question),
 // Закрытый кабинет называется своим именем: «Платон не ответил» на 401
 // отправило бы человека искать поломку там, где надо просто войти.
 error: e=>(e&&e.status===401)?NEED_LOGIN:((e&&e.message)||e)
};

// Страница объявляет себя всплывающей кнопке. Блок здесь один — список и
// карточка живут в одной раскладке, — поэтому и название на кнопке одно.
// Вкладок две, и они прячут друг друга классом `hidden`: скрытый блок имеет
// нулевую высоту, поэтому кнопка сама называет ту, что открыта. Груз у обеих
// один — вопрос собирается по тому, что на экране, и вкладку он различает сам.
platoBlock('#auctionLayout', AUCTION_SURFACE, 'о лотах');
platoBlock('#krtPanel', AUCTION_SURFACE, 'о площадках КРТ');


$('krtPrototypeClose').onclick=closeKrtPrototype;
$('krtPrototypeModal').onclick=e=>{if(e.target===$('krtPrototypeModal'))closeKrtPrototype()};$('lotModal').onclick=e=>{if(e.target===$('lotModal'))closeLotModal()};$('lotModalClose').onclick=()=>closeLotModal();window.addEventListener('popstate',()=>closeLotModal(true));
window.addEventListener('message',e=>{
 if(e.origin!==location.origin)return;
 const d=e.data||{};
 if(d.type==='developaid-krt-rating'){
  if(d.canonical!==true)return;
  const slug=String(d.slug||''),rank=(state.krtRank||{})[slug]||{slug};
  rank.investment_rating=d.rating||{};
  state.krtRank[slug]=rank;
  renderKrt();
  return;
 }
 if(d.type!=='developaid-krt-card-action')return;
 const x=state.selectedKrt;
 if(!x||String(x.slug||'')!==String(d.slug||''))return;
 if(d.action==='handoff'){handoffKrt(x);return}
 if(d.action==='plato'){renderAskContext();platoOpen(AUCTION_SURFACE);return}
});
document.addEventListener('keydown',e=>{if(e.key==='Escape'&&!$('krtPrototypeModal').classList.contains('hidden'))closeKrtPrototype()});document.addEventListener('keydown',e=>{if(e.key==='Escape')closeLotModal()});
$('tabAuctions').onclick=()=>switchTab(false);$('tabKrt').onclick=()=>switchTab(true);$('krtRefresh').onclick=()=>loadKrt(true);$('krtRankBtn').onclick=startKrtRanking;$('krtRatingBtn').onclick=startKrtInvestmentRating;$('krtPressBtn').onclick=readKrtPress;$('krtSearch').oninput=filterKrt;bindKrtFilters();document.getElementById('krtMapFold')?.addEventListener('toggle',ev=>{if(ev.target.open)loadKrtMap()});$('krtMinHousing').oninput=filterKrt;$('krtMinPrice').oninput=filterKrt;document.querySelectorAll('th[data-sort]').forEach(th=>{th.style.cursor='pointer';th.title=(th.title?th.title+'. ':'')+'Нажмите, чтобы отсортировать';th.onclick=()=>krtSortBy(th.dataset.sort)});
$('krtOkrugToggle').onclick=e=>{e.stopPropagation();const menu=$('krtOkrugMenu'),open=menu.classList.contains('hidden');closeKrtMenus();menu.classList.toggle('hidden',!open);$('krtOkrugToggle').setAttribute('aria-expanded',String(open))};$('krtOkrugMenu').onclick=e=>e.stopPropagation();$('krtOkrugClear').onclick=()=>{state.krtOkrugs.clear();$('krtOkrugOptions').querySelectorAll('input').forEach(x=>x.checked=false);updateKrtOkrugLabel();filterKrt()};document.addEventListener('click',closeKrtMenus);document.addEventListener('keydown',e=>{if(e.key==='Escape'){closeKrtMenus();$('krtOkrugToggle').focus()}});
loadKrtRanking();
if(KRT_EARLY_ONLY) switchTab(true);
// Ссылка из «Поделиться» открывает ту же территорию: получатель попадает на
// разбор, а не на общий список, где ещё надо искать.
(function openSharedKrt(){
 const m=/[#&]krt=([^&]+)/.exec(location.hash||'');
 if(!m)return;
 const slug=decodeURIComponent(m[1]);
 const tries=[0,1200,3000,6000,10000];
 tries.forEach(delay=>setTimeout(()=>{
  if(state.selectedKrt&&state.selectedKrt.slug===slug)return;
  const found=(state.krt||[]).find(v=>v.slug===slug);
  if(found){switchTab(true);selectKrt(found)}
 },delay));
})();
populateAuctionKinds();bindAuctionKindFilter();$('auctionFilterReset').onclick=resetAuctionFilters;$('refresh').onclick=discover;$('search').oninput=filter;$('origin').onchange=filter;$('landMinHa').oninput=filter;$('landHalfHa').onclick=()=>{$('landMinHa').value='0,5';filter()};$('finishedAsOf').value=moscowTodayIso();$('finishedAsOf').max=moscowTodayIso();$('showFinished').onchange=()=>{state.finished.on=$('showFinished').checked;loadFinished()};$('finishedAsOf').onchange=()=>{if(state.finished.on)loadFinished()};$('source').onchange=discover;$('noise').onchange=discover;
// Отказ выгрузки называется на экране: необработанное исключение видно только
// в консоли, и кнопка выглядела бы просто не сработавшей.
const exportFailed=e=>alert(String((e&&e.message)||e||'Не удалось подготовить Excel'));
$('viewSheet').onclick=()=>setAuctionView('sheet');$('viewPick').onclick=()=>setAuctionView('pick');$('auctionExport').onclick=()=>exportRows(state.filtered||[],'auctions').catch(exportFailed);$('krtExport').onclick=()=>exportRows(state.krtFiltered||[],'krt').catch(exportFailed);
</script>
</body></html>'''

# Правило «идут торги» вставляется в саму константу, а не при сборке страницы:
# её читают и проверки, и соседние поверхности — метка на месте функции у
# любого из них значила бы «liveTenderLot is not defined».
from auction_search.krt_tenders import LIVE_LOT_PLACEHOLDER as _LIVE_LOT_PLACEHOLDER  # noqa: E402
from auction_search.krt_tenders import LIVE_LOT_SCRIPT as _LIVE_LOT_SCRIPT  # noqa: E402

AUCTIONS_PAGE = AUCTIONS_PAGE.replace(_LIVE_LOT_PLACEHOLDER, _LIVE_LOT_SCRIPT)
# Срок реализации КРТ — то же правило, что в карточке (`krtTermText`).
from market_search.krt_requirements import TERM_PLACEHOLDER as _TERM_PLACEHOLDER  # noqa: E402
from market_search.krt_requirements import TERM_SCRIPT as _TERM_SCRIPT  # noqa: E402

AUCTIONS_PAGE = AUCTIONS_PAGE.replace(_TERM_PLACEHOLDER, _TERM_SCRIPT)


LEGAL_FOOTER_PLACEHOLDER = "__DEVELOPAID_LEGAL_FOOTER__"


def auctions_page(core=None, access_scope: str = "") -> str:
    """Страница торгов. Подвал документов подставляется из `PAGE`, копии нет.

    Без движка плейсхолдер убирается, а не остаётся строкой на экране: страница
    поднимается и в проверках, где движка рядом нет.
    """
    from guide import legal_footer_html

    import management_contour
    import plato_question

    from auction_search import krt_screening, land_map

    footer = legal_footer_html(core) if core is not None else ""
    # Ящик Платона: стили и поведение — из `PAGE`, груз — свой. Без движка
    # стили взять неоткуда, и тогда ящик не рисуется вовсе: пустая оболочка без
    # вида читалась бы как поломка страницы.
    drawer = css = ""
    if core is not None:
        # Стили ящика — из `PAGE`; стили всплывающей кнопки — из пакета: на
        # расчёте такой кнопки нет, там Платон стоит в шапке страницы.
        css = plato_question.drawer_css(core) + "\n" + plato_question.launcher_css()
        drawer = plato_question.drawer_markup(plato_question.DRAWER_IDS)
    page = (AUCTIONS_PAGE
            .replace("__DEVELOPAID_KRT_MEASURE_FIELDS__",
                     json.dumps({kind: list(fields) for kind, fields
                                 in krt_screening.MEASURE_FIELDS.items()},
                                ensure_ascii=False))
            .replace(plato_question.PLACEHOLDER, plato_question.script())
            .replace(plato_question.DRAWER_CSS_PLACEHOLDER, css)
            .replace(plato_question.DRAWER_PLACEHOLDER, drawer)
            .replace(plato_question.LAUNCHER_PLACEHOLDER,
                     plato_question.floating_launcher() if core is not None else "")
            .replace(LEGAL_FOOTER_PLACEHOLDER, footer)
            # Живая карта — движковая, объявленная один раз в `PAGE`. Без движка
            # плейсхолдеры убираются, а кнопка на странице говорит об этом
            # вслух: молча отсутствующая кнопка неотличима от сломанной.
            .replace(land_map.PLACEHOLDER, land_map.script(core))
            .replace(land_map.MARKUP_PLACEHOLDER, land_map.markup(core))
            .replace("__DEVELOPAID_CONTOUR_STYLE__", management_contour.STYLE))
    page = management_shell.apply(page, '/auctions', version=str(getattr(core, 'VERSION', '') or ''),
                                  show_navigation=not access_scope, print_title=True,
                                  brand_href='/auctions' if access_scope else '/')
    return scoped_page(page, access_scope)


# Что прячется от браузера с личным ключом области «auctions». Сервер эти
# маршруты всё равно закрывает (`access_keys.scope_problem`); здесь — чтобы
# человек не видел кнопок, которые ему ответят отказом: расчёт модели,
# передача в калькулятор, обновление и разбор данных. Платон открыт (решение
# владельца): вопрос идёт в `/auctions/ask` с лимитом и рамкой темы.
SCOPED_HIDDEN_IDS = (
    "krtHandoff", "krtMarket",
    "krtRankBtn", "krtRatingBtn", "krtPressBtn", "ingestBtn",
)

# Ссылки подвала на справочник и нормативы: ключ торгов их не открывает.
SCOPED_HIDDEN_LINKS = ("/guide", "/normatives")


def scoped_page(page: str, access_scope: str = "") -> str:
    """Страница торгов для ключа «auctions»: без контура, Платона и расчёта."""
    if not access_scope:
        return page
    rule = ",".join([f"#{i}" for i in SCOPED_HIDDEN_IDS]
                    + [f'a[href="{href}"]' for href in SCOPED_HIDDEN_LINKS])
    style = (f'<style id="accessScope">{rule}{{display:none!important}}</style>'
             f'<script>window.DEVELOPAID_ACCESS_SCOPE={json.dumps(access_scope)};'
             f'window.DEVELOPAID_PLATO_ASK_URL="/auctions/ask"</script>')
    return (page
            .replace('<a class="brand" href="/"', '<a class="brand" href="/auctions"', 1)
            .replace("</head>", style + "</head>", 1)
            .replace("<body>", f'<body data-access="{access_scope}">', 1))
