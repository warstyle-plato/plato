from test_monitor_cumulative_controls import browser_page


def test_missing_referenced_agreement_review_is_read_only_and_scoped_to_current_act():
    with browser_page(390) as (page, _, errors):
        result = page.evaluate("""() => {
          const date='2025-01-12',agreement={number:'2',date:'2025-01-01'};
          const doc={sha256:'file1',act:{number:'3',agreement_reference:agreement,finish:date}};
          const x={number:'1.2',end:date,quantity:3,unit:'шт',name:'Кран <img src=x>',
                   source:{file_sha256:'file1',current_act_group:'E8',sheet:'Акт',row:15}};
          const review=[x,{...x,quantity:0},{...x,quantity:null},{...x,preliminary:true},
                        {...x,end:'2024-12-31'},{...x,source:{...x.source,file_sha256:'file2'}}];
          const r={id:'one'},d={contract_id:'one',documents:[doc],fact:{source:'ks2',review,cut:date}};
          const initial=JSON.stringify(d);
          const root=document.createElement('div');
          root.innerHTML=contractCardSummary(r,d);
          const panel=root.querySelector('[data-act-scope-review]');
          const hidden=[{documents:[doc,{agreement}]},{contract_id:'two'},
                        {fact:{...d.fact,source:'ks6a'}},{fact:{...d.fact,cut:'2024-12-30'}},
                        {fact:{...d.fact,review:review.slice(1)}}];
          return [!!panel&&!panel.open,panel.querySelectorAll('b').length,
                  panel.innerText.includes('строка 15'),panel.innerText.includes('ДС № 2'),
                  !panel.querySelector('img'),JSON.stringify(d)===initial,
                  hidden.every(v=>!contractActScopeReview(r,{...d,...v})),
                  !contractCardSummary(r,d,true).includes('data-act-scope-review')];
        }""")
        assert result == [True, 1, True, True, True, True, True, True]
        assert not errors
