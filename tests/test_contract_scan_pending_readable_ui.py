"""Execute the actual PAGE functions on generated JSON; no app/browser/source."""
import ast
import copy
import html
from html.parser import HTMLParser
import json
from pathlib import Path
import re
import shutil
import subprocess

import pytest

ROOT = Path(__file__).resolve().parents[1]
NODE = shutil.which('node') or '/opt/codex/runtimes/codex-primary-runtime/dependencies/node/bin/node'


def literal(name, filename):
    tree = ast.parse((ROOT/filename).read_text())
    value = next(node.value for node in tree.body if isinstance(node, ast.Assign)
                 and any(isinstance(target, ast.Name) and target.id == name for target in node.targets))
    # The literal PAGE template ends in native static .replace bindings. No
    # app/module installation is executed to obtain these unchanged functions.
    while isinstance(value, ast.Call) and isinstance(value.func, ast.Attribute) and value.func.attr == 'replace':
        value = value.func.value
    return ast.literal_eval(value)


PAGE = literal('MONITOR_PAGE', 'developaid_monitor_page.py')


def function(name):
    start = PAGE.index('function '+name+'(')
    end = PAGE.find('\nfunction ', start+1)
    return PAGE[start:] if end < 0 else PAGE[start:end]


def run(source, tail):
    # Node is only a pure generated-JS evaluator. No PAGE startup/app functions,
    # browser, filesystem/source modules or transport are executed.
    runner = "import vm from 'node:vm';process.stdout.write(JSON.stringify(vm.runInNewContext("+json.dumps(
        source+'\n'+tail, ensure_ascii=False)+",{}, {timeout:1000})));"
    result = subprocess.run([NODE, '--input-type=module', '-e', runner], capture_output=True,
        text=True, timeout=15, env={'PATH': '/usr/bin:/bin'})
    assert result.returncode == 0, result.stderr[:2000]
    return json.loads(result.stdout)


def render(bundle, sha='f'*64):
    esc = next(line for line in PAGE.splitlines() if line.startswith('const esc='))
    return run(esc+'\n'+function('contractScanPendingRdsHtml'),
        'const data='+json.dumps(bundle, ensure_ascii=False)+';const before=JSON.stringify(data);'
        'const rendered=contractScanPendingRdsHtml(data,'+json.dumps(sha)+');'
        '({rendered,unchanged:before===JSON.stringify(data)})')


def fixture():
    roles = ['number', 'name', 'unit', 'quantity', 'unit_price.material', 'unit_price.work',
             'unit_price.total', 'amount.material', 'amount.work', 'amount.total']
    keys = ['state', 'value', 'printed_decimal', 'reason', 'quality', 'catalogue_ref']
    fields = {role: ['unknown', None, None, 'OWNED_unmapped_reason', None, index]
              for index, role in enumerate(roles)}
    fields.update(number=['proposed', 0, None, None, 95, 0],
                  name=['proposed', '<img src=x onerror=alert(1)>', None, None, 95, 1],
                  unit=['unknown', None, None, 'ambiguous_source_labels', None, 2],
                  quantity=['proposed', '0', '0,00', None, 95, 3])
    first = {'row_type': 'candidate_work', 'reason': 'printed_identity_and_measurement_fields',
             'fields': fields, 'source': {'catalogue_ref': 0}, 'financial_adoption': False}
    second = {**copy.deepcopy(first), 'row_type': 'unresolved',
              'reason': 'OWNED_unknown_row_reason', 'source': {'catalogue_ref': 1}}
    component = {'source': {'sha256': 'f'*64, 'page_count': 2},
        'field_summary_keys': keys, 'positions': [first], 'source_bands': [second],
        'source_catalogue': {'kinds': ['row_source'], 'entries': [[0, 1, 12, None], [0, 0, 4, None]],
            'authorities': [{'source_sha256': 'f'*64, 'local_page_zero_based': page} for page in (0, 1)]}}
    return {'schema': 'contract-scan-rds-pending-review-v2',
        'sources': [{'source_sha256': 'f'*64, 'component': component, 'unavailable_reason': None,
                     'OWNED_filename_ignored': 'source999-page888.pdf'}]}


def primary(rendered):
    return html.unescape(re.sub('<[^>]+>', '', re.sub(r'<pre\b[^>]*>.*?</pre>', '', rendered, flags=re.S)))


def test_primary_pending_fields_are_readable_literal_and_keep_zero_unknown_and_every_row():
    result = render(fixture()); rendered = result['rendered']; text = primary(rendered)
    assert result['unchanged']
    for label in ('Номер', 'Наименование', 'Единица измерения', 'Количество', 'Цена материала',
                  'Цена работы', 'Цена всего', 'Стоимость материалов', 'Стоимость работ', 'Стоимость всего'):
        assert text.count(label) == 2
    assert '<dd>0<div' in rendered and '<dd>0,00<div' in rendered
    assert 'Не распознано' in text and 'Заголовок колонки неоднозначен' in text
    assert 'Нужна проверка по документу' in text and 'Предложено, не принято' in text
    assert 'Предварительные позиции (1)' in text and 'Прочие полосы источника (1)' in text
    assert 'Предварительная позиция' in text and 'Нужна проверка' in text
    for code in ('catalogue_ref', 'row_type', 'unit_price', 'ambiguous_source_labels',
                 'OWNED_unknown_row_reason', 'OWNED_unmapped_reason'):
        assert code not in text and code in rendered
    assert rendered.count('<summary>Данные для проверки источника</summary><pre') == 3
    assert '<img ' not in rendered and '&lt;img src=x onerror=alert(1)&gt;' in rendered
    assert 'не принятые в РДС, цену, расчёт или график' in text


def test_file_page_comes_only_from_bound_descriptor_and_authority_never_filename_or_row_ordinal():
    value = fixture(); result = render(value)
    text = primary(result['rendered'])
    assert text.index('Страница загруженного файла: 2') < text.index('Страница загруженного файла: 1')
    assert '888' not in text and '999' not in text and result['unchanged']
    value['sources'][0]['component']['source_catalogue']['authorities'][1]['source_sha256'] = 'a'*64
    text = primary(render(value)['rendered'])
    assert 'Страница загруженного файла: 2' not in text
    assert 'Страница загруженного файла не определена' in text
    assert 'Страница загруженного файла: 1' in text
    assert 'Предварительные позиции (1)' in text and 'Прочие полосы источника (1)' in text


def test_unavailable_reason_is_russian_in_primary_and_exact_only_in_advanced_details():
    value = fixture(); value['sources'][0].update(component=None, unavailable_reason='OWNED_work_limit')
    result = render(value); text = primary(result['rendered'])
    assert result['unchanged'] and 'Предложения строк скана пока недоступны' in text
    assert 'Нужна проверка по документу' in text and 'OWNED_work_limit' not in text
    assert 'OWNED_work_limit' in result['rendered'] and 'Расчёт не изменён' in text
    assert render(value, 'a'*64)['rendered'] == ''


def test_export_predicates_match_backend_capabilities_and_refuse_stale_or_unsealed_bindings():
    schemas = {name: literal('SCHEMA', path) for name, path in {
        'gpr': 'developaid_contract_gpr_export.py', 'review': 'developaid_contract_scan_quote_export.py',
        'rds': 'developaid_contract_comparison_export.py'}.items()}
    assert schemas['rds'] == 'contract-rds-plan-fact-export-v12'
    assert 'contract-rds-plan-fact-export-v11' not in PAGE  # No RDS PAGE schema gate was introduced.
    source = '\n'.join(function(name) for name in ('contractGprExportVersionCurrent',
        'contractGprExportAvailable', 'contractSourceReviewExportAvailable', 'contractGprDownloadBinding'))
    result = run(source, 'const schemas='+json.dumps(schemas)+''';
const active={schema:schemas.gpr,available:true,ticket:'OWNED',mode:'active',draft:false};
const review={schema:schemas.review,mode:'source_review',available:true,financial_available:false,ticket:'OWNED'};
const state={source:{sha256:'OWNED'}};
const valid=contractGprExportAvailable(state,active);
const preview={...active,mode:'preview',draft:true};
const previewValid=contractGprExportAvailable({source:null,preview:{schedule:{}}},preview);
const previewWithActiveSource=contractGprExportAvailable(state,preview);
const stale=[14,13,12,11].map(version=>contractGprExportAvailable(state,{...active,schema:'contract-gpr-performance-xlsx-v'+version}));
const refused=[null,{}, {...active,ticket:''},{...active,available:false},{...active,draft:true}].map(binding=>contractGprExportAvailable(state,binding));
const reviewValid=contractSourceReviewExportAvailable(review);
const reviewRefused=[null,{}, {...review,schema:'contract-scan-source-review-export-v1'},{...review,financial_available:true},{...review,ticket:''},{...review,available:false},{...review,mode:'active'}].map(contractSourceReviewExportAvailable);
let contractGprState=state,contractGprExport=active,contractDocumentsState={sourceReviewExport:{gpr:review}};
const preferred=contractGprDownloadBinding()===active;
contractGprExport={...active,schema:'contract-gpr-performance-xlsx-v14'};
const fallback=contractGprDownloadBinding()===review;
({valid,previewValid,previewWithActiveSource,stale,refused,reviewValid,reviewRefused,preferred,fallback});''')
    assert result['valid'] and result['previewValid'] and result['reviewValid'] and result['preferred'] and result['fallback']
    assert result['previewWithActiveSource'] is False
    assert not any(result['stale']+result['refused']+result['reviewRefused'])


def test_choice_feedback_keeps_review_download_and_rechecks_after_pending_restoration():
    source = '\n'.join(function(name) for name in ('contractGprExportVersionCurrent',
        'contractGprExportAvailable', 'contractSourceReviewExportAvailable',
        'contractGprDownloadBinding', 'syncContractGprChoiceFeedback'))
    result = run(source, '''
const download={disabled:true,isConnected:true}, input={disabled:false,isConnected:true};
const chooser={disabled:false,isConnected:true};
const host={setAttribute(){},querySelectorAll(selector){return selector==='input,button'?[download,input]:[]}};
const review={schema:'contract-scan-source-review-export-v2',mode:'source_review',available:true,
              financial_available:false,ticket:'OWNED'};
const financial={schema:'contract-gpr-performance-xlsx-v15',mode:'active',draft:false,
                 available:true,ticket:'OWNED'};
let contractGprState={source:null},contractGprExport=null;
let contractDocumentsState={sourceReviewExport:{gpr:review}};
let contractGprChoiceFeedback={current:true,host,pending:false,kind:'bad',sha:'OWNED',text:'OWNED',
                              values:new Map(),disabled:new Map()};
function $(id){return id==='contractGprDownload'?download:id==='contractGprChooseSource'?chooser:null}
function contractGprChoiceCurrent(operation){return operation===contractGprChoiceFeedback&&operation.current}
function msg(){} function syncContractDocumentRecovery(){}
syncContractGprChoiceFeedback();
const failedChoiceStillAllowsReview=!download.disabled;
// Restoring the previous disabled state must not override current availability.
download.disabled=true;contractGprChoiceFeedback.pending=true;syncContractGprChoiceFeedback();
const pendingBlocks=download.disabled&&input.disabled&&chooser.disabled;
contractGprChoiceFeedback.pending=false;syncContractGprChoiceFeedback();
const finishedAllowsReview=!download.disabled&&!input.disabled&&!chooser.disabled;
// A binding withdrawn while the operation ran must stay unavailable afterwards.
contractGprChoiceFeedback.pending=true;syncContractGprChoiceFeedback();
contractDocumentsState={sourceReviewExport:{}};
contractGprChoiceFeedback.pending=false;syncContractGprChoiceFeedback();
const withdrawnReviewBlocked=download.disabled;
const refused=[null,{}, {...review,ticket:''},{...review,financial_available:true},
               {...review,schema:'contract-scan-source-review-export-v1'}].map(binding=>{
  contractDocumentsState={sourceReviewExport:{gpr:binding}};syncContractGprChoiceFeedback();
  return download.disabled;
});
contractGprState={source:{sha256:'OWNED'}};contractGprExport=financial;
syncContractGprChoiceFeedback();const financialStillAllowed=!download.disabled;
contractGprExport={...financial,schema:'contract-gpr-performance-xlsx-v14'};
syncContractGprChoiceFeedback();const staleFinancialBlocked=download.disabled;
contractDocumentsState={sourceReviewExport:{gpr:review}};
syncContractGprChoiceFeedback();const staleFinancialAllowsReview=!download.disabled;
contractGprChoiceFeedback.current=false;download.disabled=true;syncContractGprChoiceFeedback();
const obsoleteFeedbackCannotEnable=download.disabled;
({failedChoiceStillAllowsReview,pendingBlocks,finishedAllowsReview,withdrawnReviewBlocked,
  refused,financialStillAllowed,staleFinancialBlocked,staleFinancialAllowsReview,obsoleteFeedbackCannotEnable});
''')
    assert result['failedChoiceStillAllowsReview']
    assert result['pendingBlocks'] and result['finishedAllowsReview']
    assert result['withdrawnReviewBlocked'] and all(result['refused'])
    assert result['financialStillAllowed'] and result['staleFinancialBlocked']
    assert result['staleFinancialAllowsReview'] and result['obsoleteFeedbackCannotEnable']


def inline_script_bodies(source):
    class Scripts(HTMLParser):
        def __init__(self):
            super().__init__(convert_charrefs=False)
            self.current = None
            self.blocks = []

        def handle_starttag(self, tag, attrs):
            if tag == 'script':
                self.current = [] if not any(name == 'src' for name, _ in attrs) else None

        def handle_data(self, data):
            if self.current is not None:
                self.current.append(data)

        def handle_endtag(self, tag):
            if tag == 'script' and self.current is not None:
                self.blocks.append(''.join(self.current))
                self.current = None

    parser = Scripts()
    parser.feed(source)
    parser.close()
    return parser.blocks


def test_inline_script_extraction_keeps_mixed_case_literals_and_skips_external_sources():
    assert inline_script_bodies('<SCRIPT data-label="a>b">let x="&amp;";</ScRiPt>'
        '<script SRC = "owned.js">external body</script>'
        '<script>const y=2;</script>') == ['let x="&amp;";', 'const y=2;']


def test_all_literal_page_inline_scripts_parse_without_app_import_or_execution():
    blocks = inline_script_bodies(PAGE)
    assert blocks
    for block in blocks:
        result = subprocess.run([NODE, '--check'], input=block, capture_output=True, text=True,
            timeout=15, env={'PATH': '/usr/bin:/bin'})
        assert result.returncode == 0, result.stderr[:2000]
