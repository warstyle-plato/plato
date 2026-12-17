from tests.test_contract_scan_header_is_confirmed import card, ocr  # noqa: F401
import hashlib
from test_contract_documents_are_read_from_their_tables import (
    pymupdf, documents, NUMBERS, HEADER, FIRST_PAGE, SECOND_PAGE, _page, TITLE, _text, COLUMNS, BLUE,
)
import pytest
import developaid_contract_files as files
import developaid_contract_withdrawal as withdrawal


def example(monkeypatch):
    stamp = dict(method='visible_edo_text', observations=[dict(sent_mark=True, approved_mark=True,
        quote='ОТПРАВЛЕНО 02.03.25 08:00 УТВЕРЖДЕНО 03.03.25 09:00')])
    contract = dict(number='TEST', date='2025-01-01')
    chart = dict(sha256='a'*64, contract=contract, schedule={'lines': [1]})
    old = dict(sha256='b'*64, contract=contract, estimates=[{'scope': 'full'}])
    body = dict(sha256='c'*64, contract=contract, agreement=dict(number='2', date='2025-03-01'),
                pages=1, signature_evidence=stamp)
    annex = dict(body, sha256='d'*64, estimates=[{'scope': 'full'}])
    name = 'Приложение № 2 «График производства работ»'
    body['text'] = (f'5. Стороны пришли к соглашению {name} исключить из состава приложений к Договору, '
                    f'при этом, {name} в редакции от 01.01.2025 утрачивает силу с даты подписания настоящего Соглашения.')
    chart['text'] = 'Приложение № 2 к Договору подряда № TEST от 01.01.2025'
    monkeypatch.setattr(withdrawal, '_page', lambda record, folders: record['text'])
    return [chart, old, annex, body]


@pytest.mark.parametrize('case', ['ok', 'missing', 'unsigned', 'earlier', 'other', 'total', 'unchecked',
                                  'ambiguous', 'damaged', 'no_clause', 'old_chart', 'newer', 'partial', 'neutral', 'future'])
def test_revised_chart_and_scope(monkeypatch, tmp_path, case):
    chart, old, annex, body = example(monkeypatch)
    prior = dict(number='1', date='2025-02-01')
    chart.update(agreement=prior, gpr_status='accepted')
    body.update(pages=2, terms=dict(changes_deadline=True))
    label = 'Приложение № 1 «Расчет договорной стоимости»'
    text = (f'Стороны пришли к соглашению {label} к Договору изменить и изложить в новой редакции, '
            f'прилагаемой к настоящему Соглашению, при этом {label} к Договору в редакции '
            'Дополнительного соглашения № 1 от 01.02.2025 утрачивает силу с даты подписания настоящего Соглашения.')
    clause = body['text'].replace('в редакции от 01.01.2025', 'в редакции Дополнительного соглашения № 1 от 01.02.2025')
    monkeypatch.setattr(withdrawal, '_page', lambda record, folders, index=0: clause if index else text)
    raw = b'fixture'
    sha = hashlib.sha256(raw).hexdigest()
    (tmp_path / (sha+'.pdf')).write_bytes(raw if case != 'damaged' else b'changed')
    annex.update(sha256=sha, filename='annex.pdf', uploaded_at='2025-03-03', estimates=[])
    total = dict(kind='overall', amount=123, checked=case != 'unchecked')
    estimate = dict(annex='1', edition=annex['agreement'], scope='remaining' if case == 'partial' else 'full',
                    positions=[{}], totals=[total])
    monkeypatch.setattr(files, '_record', lambda *args, **kwargs: dict(annex, estimates=[estimate]))
    price = dict(state='known', source=dict(sha256=body['sha256']), amount=456 if case == 'total' else 123)
    records = [chart, old, body, annex]
    if case == 'unsigned':
        annex.pop('signature_evidence')
    if case == 'missing':
        records.pop()
    if case == 'other':
        annex['contract'] = dict(number='OTHER', date='2025-01-02')
    if case == 'ambiguous':
        records.append(dict(annex))
    if case in ('neutral', 'future'):
        records.append(dict(sha256='f'*64, agreement=dict(number='3', date='2025-03-04' if case == 'neutral' else '2025-04-04'),
                            gpr_status=None if case == 'neutral' else 'pending_signed_confirmation'))
    if case == 'newer':
        records.append(dict(annex, agreement=dict(number='3', date='2025-03-04')))
    if case == 'no_clause':
        text = ''
    if case == 'old_chart':
        clause = clause.replace('01.02.2025', '11.02.2025')
    result = withdrawal.amended_scope(records, [tmp_path], '2025-03-02' if case == 'earlier' else '2025-03-05', price)
    assert bool(result) == (case in ('ok', 'neutral', 'future'))
    assert bool(annex['estimates']) == (case in ('ok', 'neutral', 'future'))
    assert ('withdrawal_observed' in chart) == (case in ('ok', 'neutral', 'future'))


def test_summary_uses_counted_acts_once_and_no_obsolete_forecast():
    from test_monitor_cumulative_controls import browser_page
    with browser_page(1440) as (page, _, errors):
        result = page.evaluate("""() => {
          const r={id:'one',amount:555};
          const evidence={count:2,total:100,acts:[{number:'1',date:'2025-03-01',total:75},
             {number:'2',date:'2025-03-02',total:25}]};
          const d={contract_id:'one',documents:[],price:{amount:100,state:'known',amount_basis:'with_vat',history:[{}]},
              fact:{act_evidence:evidence,confirmation:{state:'confirmed'}},control:{forecast:{finish:'2026-01-10'}},
              gpr:{},rds_comparison:{schedule_withdrawn:true,estimate_notice:'ГПР исключён',rows:[]}};
          function summary(){const el=document.createElement('div');el.innerHTML=contractCardSummary(r,d);return el.textContent;}
          const complete=summary();
          d.fact.confirmation.missing_acts=['3'];
          const partial=summary();
          if(partial.includes('100 %')||!partial.includes('По загруженным КС-2'))throw Error(partial);
          d.fact.confirmation.missing_acts=[];
          evidence.acts[1].number='1';
          const repeated=summary();
          evidence.acts[1].number='2';
          evidence.total=null;
          const missing=summary();
          evidence.total=0;evidence.acts.forEach(a=>a.total=0);
          return [complete,repeated,missing,summary()];
        }""")
        complete, repeated, missing, zero = result
        assert '100 % цены договора' in complete and 'Учтено актов — 2' in complete
        assert 'учтённый вклад' not in complete and '10.01.2026' not in complete
        assert 'Выполнено по КС-2' not in repeated + missing
        assert 'Выполнено по КС-2' in zero and '100 % цены договора' not in zero
        assert not errors


def _heavy_annex(colour=(0, 0, 0), numbers=NUMBERS, weight=1.7):
    pdf = pymupdf.open()
    for i, rows in enumerate(([HEADER, numbers, *FIRST_PAGE], SECOND_PAGE[:-1])):
        page = _page(pdf)
        if not i:
            for n, line in enumerate(TITLE):
                _text(page, 40, 40+12*n, line)
        top = 100
        for n in range(len(rows)+1):
            page.draw_line((40, top+n*18), (790, top+n*18))
        for x in COLUMNS[:-1]:
            page.draw_line((x, top), (x, top+len(rows)*18))
        page.draw_rect((790-weight/2, top, 790+weight/2, top+len(rows)*18), color=None, fill=colour)
        for n, row in enumerate(rows):
            for x, value in zip(COLUMNS, row):
                if value:
                    _text(page, x+2, top+12+n*18, value)
    return pdf.tobytes()


def test_thick_rds_border_needs_numbered_header_and_black_rule():
    assert not documents.read(_heavy_annex())['estimates']
    estimate, = documents.read(_heavy_annex(), native_only=True, revised_annex=True)['estimates']
    assert estimate['pages'] == [1, 2]
    assert len(estimate['positions']) == 5
    assert estimate['totals'][-1]['checked']
    for data in (_heavy_annex(BLUE), _heavy_annex(weight=3), _heavy_annex(numbers=NUMBERS[:-1])):
        assert not documents.read(data, native_only=True, revised_annex=True)['estimates']


def test_closure_requires_confirmation_and_respects_cut(card, ocr):
    from tests.test_contract_scan_header_is_confirmed import scan_pdf, ROW
    sha = files.store("Учебный", ROW, "скан.pdf", scan_pdf())["sha256"]
    values = dict(contract_number=ROW['contract'], contract_date=ROW['contract_date'])
    def confirm(kind, **extra):
        return files.confirm_scan("Учебный", ROW, sha, kind, dict(values, **extra), '2026-03-04')
    with pytest.raises(files.ContractFilesProblem):
        confirm('termination')
    with pytest.raises(files.ContractFilesProblem):
        confirm('termination', termination_date='2024-01-01')
    result = confirm('termination', termination_date='2026-03-04')
    assert result['control']['termination']['sha256'] == sha
    assert 'termination' not in files.listing("Учебный", ROW['id'], '2026-03-03')['control']
    assert 'termination' not in confirm('contract')['control']


def test_register_marks_unreviewed_and_only_confirmed_closure():
    from test_monitor_cumulative_controls import browser_page
    with browser_page(1440) as (page, response, errors):
        row = response.data['rows'][0]
        row.update(schedule_control={'documents': 0}, completion_ratio=1)
        page.locator('#contractsTab').click()
        page.locator('.contract-open').first.wait_for()
        assert 'Не сверено' in page.locator('.contract-row').first.inner_text()
        assert not page.locator('.contract-status-paid').count()
        page.evaluate('''() => {
          contractRegister.rows[0].schedule_control={documents:1,termination:{date:"2026-03-04"}};
          renderContractRegister();
        }''')
        assert 'Закрыт' in page.locator('.contract-status-paid').inner_text()
        page.evaluate('''() => {
          const id=contractRegister.rows[0].id;
          updateContractActEvidence(id,{contract_id:id,documents:[],control:{}});
        }''')
        assert not page.locator('.contract-status-paid').count()
        assert 'Не сверено' in page.locator('.contract-row').first.inner_text()
        assert not errors


@pytest.mark.parametrize('which', [0, 1])
def test_export_rechecks_both_pdfs_even_with_unchanged_guard(monkeypatch, tmp_path, which):
    import os
    import developaid_contract_gpr as gpr
    import developaid_contract_comparison_export as export
    originals = [b'document', b'appendix']
    hashes = [hashlib.sha256(raw).hexdigest() for raw in originals]
    for sha, raw in zip(hashes, originals):
        (tmp_path / (sha + '.pdf')).write_bytes(raw)
    monkeypatch.setattr(files, '_folders', lambda *args: [tmp_path])
    monkeypatch.setattr(gpr, 'guard', lambda folders: 'same')
    meta = dict(gpr_binding=dict(project='test', contract_id='one', guard='same',
                                source=None, withdrawal_sources=hashes))
    export.require_current_sources(meta)
    path = tmp_path / (hashes[which] + '.pdf')
    before = path.stat()
    path.write_bytes(b'changed!')
    os.utime(path, ns=(before.st_atime_ns, before.st_mtime_ns))
    with pytest.raises(export.ExportProblem):
        export.require_current_sources(meta)
