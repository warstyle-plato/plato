import contextvars
from test_contract_disk_source_operational import operational,pair,PROJECT,CUT,apply,disk,main,journal,pdf_for,Client,URL
from test_monitor_cumulative_controls import browser_page


def test_operational_annex_queue_refreshes_before_second_commit(operational):
    from playwright.sync_api import expect
    provider=main.core._monitor_contract_disk_rows
    row,=provider(PROJECT,CUT)
    docs={f'/Юрист/Учебный исполнитель/SOURCE-B/Приложения/Приложение {i}.pdf':pdf_for(disk.native_owner(row),f'Приложение {i}')for i in range(2)}
    mirror=Client(docs)
    history=[]
    with browser_page(390) as (page,response,errors):
        ctx=contextvars.copy_context()
        def handle(route):
            op=route.request.url.split('/')[-1]
            body=route.request.post_data_json
            with journal.namespace(PROJECT):
                if op=='scan':
                    result=disk.scan(PROJECT,URL,CUT,client=mirror,row_provider=provider)
                elif op=='stage':
                    result=disk.stage(PROJECT,body['revision'],body['item_ids'],client=mirror,row_provider=provider)
                else:
                    assert op=='apply'
                    result=apply(body)
            history.append((op,[e['status'] for e in result['entries']]))
            route.fulfill(json=dict(ok=True,pending=False,disk_source=result))
        page.route('**/monitor/contracts/disk/**',lambda route:ctx.run(handle,route))
        page.locator('#dataTab').click()
        page.locator('#contractDiskUrl').fill(URL)
        page.locator('#contractDiskScan').click()
        expect(page.locator('.contract-disk-choice')).to_have_count(2)
        page.locator('#contractDiskSelectVisible').click()
        page.locator('#contractDiskStage').click()
        page.locator('#contractDiskApply').click()
        page.locator('#contractDiskNext').click()
        page.locator('#contractDiskApply').click()
        expect(page.locator('#contractDiskSummary')).to_contain_text('Передан')
        assert [x for op,x in history if op=='apply']==[['imported'],['imported']]
        assert history[3] == ('scan', ['already', 'new'])
        assert not errors
        folder=operational['root']/'contract_documents'/operational['new']
        assert {p.read_bytes()for p in folder.glob('*.pdf')}==set(docs.values())
