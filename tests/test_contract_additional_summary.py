from test_monitor_cumulative_controls import browser_page


def test_additional_estimates_reconcile_only_for_display():
    with browser_page(390) as (page, _, errors):
        result = page.evaluate("""() => {
          const contract={number:'TEST',date:'2025-01-01'};
          const first={number:'1',date:'2025-02-01'},second={number:'2',date:'2025-03-01'};
          const estimate=(amount,scope)=>({scope,totals:[{kind:'overall',checked:true,amount}]});
          const doc=(sha256,agreement,estimates=[])=>({contract,sha256,agreement,estimates,signature_evidence:{state:'observed'}});
          const source={label:"Сводная — справочная сверка",source_date:"2025-04-04",amount:130,completed:130,acts:[{number:'1',date:'2025-04-01',amount:130}]};
          const r={id:'one',financial_sources:[source]};
          const d={contract_id:'one',price:{state:'known',amount:100,history:[{}],source:{sha256:'a',agreement:first}},
             documents:[doc('a',first,[estimate(100,'full')]),doc('b',second),doc('c',second)],
             plan:{cut:'2025-05-01',editions:[{in_force:true,estimate_sha256:'a'}]},
             estimate_discoveries:[{state:'pending',financial_adoption:false,source:{sha256:'c'},estimates:[estimate(30,'additional')]}]};
          const before=JSON.stringify([r,d]);
          const html=contractCardSummary(r,d);
          if(before!==JSON.stringify([r,d]))throw Error('mutated input');
          const blocked=[
            (r,d)=>r.financial_sources[0].amount=140,
            (r,d)=>r.financial_sources[0].label='РСС',
            (r,d)=>r.financial_sources[0].source_date='2025-05-02',
            (r,d)=>d.estimate_discoveries.push(d.estimate_discoveries[0]),
            (r,d)=>d.documents[2].signature_evidence.state='unknown',
            (r,d)=>d.documents[2].contract={number:'OTHER',date:contract.date},
            (r,d)=>d.documents[1].agreement={number:'3',date:second.date},
            (r,d)=>d.estimate_discoveries[0].estimates[0].totals[0].checked=false,
            (r,d)=>d.documents.push(doc('new',{number:'3',date:'2025-05-01'})),
            (r,d)=>d.price.source={sha256:'new',agreement:{number:'3',date:'2025-05-01'}},
            (r,d)=>r.source_correction={fresh:false},
          ].every(change=>{const pair=JSON.parse(before);change(...pair);return !contractCardSummary(...pair).includes('data-additional-review');});
          d.plan.cut='2025-02-28';
          if(contractAdditionalReview(r,d)!==null)throw Error('future amendment');
          d.plan.cut='2025-05-01';
          const future={number:'3',date:'2025-06-01'};
          d.documents.push(doc('x',future),doc('y',future));
          d.estimate_discoveries.push({...d.estimate_discoveries[0],source:{sha256:'y'}});
          if(contractCardSummary(r,d)!==html)throw Error('changed history');
          return [html.includes('data-additional-review'),html.includes('130'),html.includes('ДС №2'),
                  !contractCardSummary(r,d,true).includes('data-additional-review'),blocked];
        }""")
        assert result == [True] * 5
        assert not errors
