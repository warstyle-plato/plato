"""Only the visible register is used, with no attempt to merge or reprice."""
import copy
import pytest


@pytest.mark.parametrize('width', [390, 1440])
def test_review_different_prefixes_without_linking_or_closing(width):
    from test_monitor_cumulative_controls import browser_page
    with browser_page(width) as (page, response, errors):
        one = response.data['rows'][0]
        one.update(contract='ТТ-0801', customer='Заказчик',
                   contract_date='2026-03-04', source_kind='closing_summary',
                   schedule_control={'documents': 0})
        second = dict(copy.deepcopy(one), id='f'*64, contract='АБ-0801', source_kind='cumulative')
        response.data['rows'] = [one, second]
        page.locator('#contractsTab').click()
        page.locator('.contract-open').first.wait_for()
        assert page.locator('.contract-row').count() == 2
        assert page.locator('.contract-row').filter(has_text='титульном листе').count() == 2
        assert not page.locator('.contract-status-paid').count()
        assert page.evaluate("""() => {
          const [a,b]=contractRegister.rows, before=JSON.stringify(contractRegister);
          const badges=[contractReviewBadge(a).badge,contractReviewBadge(b).badge];
          return badges.some(x=>x.includes('КС-6а указан АБ-0801')) &&
            badges.some(x=>x.includes('сводной указан ТТ-0801')) && before===JSON.stringify(contractRegister);
        }""")
        for change in (dict(customer='Другой'), dict(contractor='Другой'), dict(contract_date='2026-03-05'),
                       dict(contract='АБ-801'), dict(schedule_control={'documents':1}),
                       dict(source_kind='closing_summary')):
            assert not page.evaluate("""change=>{
              const a=contractRegister.rows.find(r=>r.contract==='АБ-0801');
              return contractReviewBadge({...a,...change}).badge.includes('титульном листе')
            }""",change)
        assert not errors


def test_prefix_evidence_is_symmetric_bound_and_read_only():
    from test_monitor_cumulative_controls import browser_page
    with browser_page(390) as (page, response, errors):
        one = response.data['rows'][0]
        src = dict(filename='<b>Book</b>', sheet='Registry', row=11, sha256='3'*64, file_sha256='3'*64)
        one.update(contract='ТТ-0801', customer='Заказчик', contract_date='2026-03-04',
                   amount=125.1, source_kind='closing_summary', schedule_control={'documents': 0})
        second = dict(copy.deepcopy(one), id='f'*64, contract='АБ-0801', source_kind='cumulative',
                      rss_match=dict(status='matched'),
                      financial_sources=[dict(source=src, amount=125.1, completed=125.1)])
        one.update(summary_progress=dict(state='known', completed=125.10000000001),
                   rss_match=dict(status='differs', candidates=[dict(source=src,
                       contractor=one['contractor'], contract='№АБ-0801', contract_date=one['contract_date'],
                       differences=['номер договора'])]))
        response.data['rows'] = [one, second]
        page.locator('#contractsTab').click()
        page.locator('.contract-open').first.wait_for()
        result = page.evaluate("""() => {
          const [a,b]=contractRegister.rows, original=JSON.stringify(contractRegister);
          const render = r => contractCardSummary(r,{contract_id:r.id,documents:[]});
          const both=[render(a),render(b)], untouched=original===JSON.stringify(contractRegister);
          const absent=[contractCardSummary(a,{contract_id:a.id,documents:[]},true),
                        contractPrefixNotice(a,{contract_id:b.id,documents:[]}),
                        contractPrefixNotice(b,{contract_id:b.id,documents:[{}]})];
          for(const change of [{amount:125.11},{source_correction:{}},{contract_date:'2026-03-05'},
              {financial_sources:[]},{rss_match:null},{customer:'Other'}]){
            absent.push(contractPrefixNotice({...b,...change},{contract_id:b.id,documents:[]}));
          }
          const src=b.financial_sources[0].source;
          for(const key of ['sha256','file_sha256']){
            const originalHash=src[key];
            src[key]='8'.repeat(64);
            absent.push(render(a),render(b));
            src[key]=originalHash;
          }
          for(const row of [a,b]){
            contractRegister.rows.push({...row,id:'doc',schedule_control:{documents:1}});
            absent.push(render(a),render(b));
            contractRegister.rows.pop();
          }
          contractRegister.rows.push({...b,id:'third',contract:'ВВ-0801'});
          absent.push(render(a),render(b));
          return {both,untouched,absent}
        }""")
        assert result['untouched']
        for text in result['both']:
            assert 'Возможный дубль' in text and 'строка 11' in text
            assert 'ТТ-0801' in text and 'АБ-0801' in text and '<b>Book</b>' not in text
        assert all('Возможный дубль' not in text for text in result['absent'])
        assert not errors


def test_same_number_and_periods_link_to_document_card_only():
    from test_monitor_cumulative_controls import browser_page
    with browser_page(390) as (page, response, errors):
        one = response.data['rows'][0]
        common = dict(contract='ТСТ-01', customer='ООО «Учебный»', contract_date='2026-01-01',
                      source_date='2026-03-31', source_snapshot_id='snapshot', amount=500)
        acts = [dict(number='1', date='2026-01-31', amount=100),
                dict(number='2', date='2026-02-28', amount=150)]
        one.update(**common, source_kind='closing_summary', schedule_control=dict(documents=0),
                   summary_progress=dict(state='known', completed=250, planned=500),
                   financial_sources=[dict(amount=500, completed=250, acts=acts)])
        source = dict(file_sha256='c'*64, sheet='Sheet', snapshot_id='snapshot')
        periods = [dict(date_end=a['date'], amount=a['amount'],
                        source=dict(source, amount_cell=cell)) for a, cell in zip(acts, ['B1','C1'])]
        book = dict(source=source, financial_complete=True, monetary_comparable=True,
                    planned=500, completed=250, future_periods_excluded=False)
        peer = dict(copy.deepcopy(one), id='e'*64, source_kind='cumulative', contractor='ООО «Учебный монтаж»',
                    schedule_control=dict(documents=2), financial_sources=[],
                    reported_performance_sources=[book], physical_items=[
                        dict(file_sha256='c'*64, archive_snapshot_id='snapshot', periods=periods)])
        response.data['rows'] = [one, peer]
        page.locator('#contractsTab').click()
        page.locator('.contract-open[data-contract="'+one['id']+'"]').first.click()
        notice = page.locator('[data-statement-match]')
        notice.wait_for()
        assert '250 ₽' in notice.inner_text()
        assert page.evaluate("""() => {
          const saved=contractRegister.rows, before=JSON.stringify(saved);
          try {
            for(const change of [
              (a,b)=>{const p=b.physical_items[0].periods;p[0].amount++;p[1].amount--},
              (a,b)=>b.customer='Иной заказчик',
              (a,b)=>b.source_snapshot_id='older',
              (a,b)=>b.source_correction={},
              (a,b)=>b.schedule_control.termination={},
              (a,b)=>b.physical_items[0].periods[0].amount=null,
              (a,b)=>b.physical_items[0].periods[0].source.amount_cell='C1',
              (a,b)=>contractRegister.rows.push({...b,id:'third'})
            ]){
              contractRegister.rows=structuredClone(saved);
              const a=contractRegister.rows.find(x=>x.source_kind==='closing_summary');
              const b=contractRegister.rows.find(x=>x.source_kind==='cumulative');
              change(a,b);
              if(contractStatementPeer(a,{contract_id:a.id,documents:[]}))return false;
            }
            return JSON.stringify(saved)===before;
          } finally {contractRegister.rows=saved}
        }""")
        notice.locator('button').click()
        page.wait_for_function('id=>contractDocumentsState?.id===id', arg=peer['id'])
        assert not errors
