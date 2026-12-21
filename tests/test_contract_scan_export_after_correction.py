from test_contract_source_correction import pair,selection,confirm,contracts,CUT,PROJECT,journal
from test_scan_shared_evidence_catalogue import continuation_record
import main
import developaid_contract_gpr_export as gpr
import developaid_contract_scan_quote_export as review
import developaid_contract_scan_rds_review as pending

def test_mutation_without_rds(pair,monkeypatch):
 checked,values=selection(pair)
 values['canonical_source_token']=next(m['source_token'] for m in checked['source_versions'] if m['raw_id']==pair['old'])
 confirm(pair,**values)
 row,=contracts.build(PROJECT,CUT,include_history=False)['rows']
 selected=row['source_correction']
 label={k:row.get(k) or '' for k in ('contract','contractor','contract_date')}
 result={'ok':True,'contract_id':row['id'],'source_correction':dict(selected),'documents':[continuation_record()],'rds_comparison':{'available':False},'gpr':{'guard':'b'*64,'project':PROJECT,'cut':CUT,'contract_id':row['id'],'source':{'sha256':'a'*64},'schedule':{'lines':[{}]}}}
 result[pending.KEY]=pending.prepare(result['documents'])
 result['comparison_export']={'available':False,'detail':'Нет РДС'}
 result['gpr_export']=gpr.bind_snapshot(PROJECT,CUT,row['id'],result,label)
 result['source_review_export']=review.bindings(PROJECT,CUT,row['id'],result,label)
 monkeypatch.setattr(main.core,'_monitor_cumulative_execute_raw',lambda *a:result)
 payload=dict(project=PROJECT,cut=CUT,contract_id=pair['new'],logical_contract_id=pair['old'],view='operational',correction_id=selected['decision_id'],correction_guard=selected['read_guard'],filename='source.pdf')
 output=main.core._monitor_cumulative_execute('document-upload',payload,b'%PDF')
 assert output['ok']
 for item in output['source_review_export'].values():
  assert item['available'] and item['source_correction']==output['source_correction']
  assert item['label']==label
 assert output['gpr_export']['label']==label
