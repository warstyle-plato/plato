"""OWN generated PNG/WORD/cells; never actual source or model fixtures."""
import copy
import json
import time

import numpy as np
import pytest
from PIL import ImageDraw

import developaid_contract_scan_geometry as geometry
import developaid_contract_scan_table_candidate as candidate
import developaid_contract_scan_table_observations as tables
import developaid_contract_scan_quotes as quotes
from tests.test_contract_scan_geometry import observed
from tests.test_contract_scan_partial_header import header_image
from tests.test_contract_native_scan_producer import profile,TSV_HEADER
from tests.test_scan_caption_guide_unit_candidate import owned,reseal_words


def source(*,interior=False,missing=False,other_column=False):
    with header_image() as image:
        draw=ImageDraw.Draw(image)
        if interior:draw.line((100,100,850,100),fill=0)
        if missing:draw.rectangle((49,59,51,61),fill=255)
        dark=np.asarray(image).copy()<=112
        measured=json.loads(json.dumps(observed(image),allow_nan=False))
    lines=[TSV_HEADER]
    for block,(text,x,y) in enumerate((('№',100,75),('п/п',300 if other_column else 100,115)),1):
        lines.append('\t'.join(map(str,[5,1,block,1,1,1,x,y,30,12,95,text])))
    p=measured['page']
    quote=quotes.from_native_words({'tsv':('\n'.join(lines)+'\n').encode(),'source_sha256':p['source_sha256'],
        'frame_sha256':p['raster_sha256'],'local_page_zero_based':0,'pixels':[900,600],
        'dpi':300,'rotation':90,'profile':profile()})
    record={'sha256':p['source_sha256'],'pages':1,'scan':{}}
    entry=candidate.construct(quote,measured);candidate.validate(entry,record,quote)
    return quote,measured,entry,dark


def test_remote_and_corner_only_partial_rule_keep_local_closed_header_cells():
    quote,g,entry,dark=source()
    assert geometry.VERSION=='native-source-geometry-v3'
    # Original global-adjacency UNKNOWNs are retained at their original indices.
    assert g['cells'][0]['four_observed_borders'] is False
    assert g['cells'][5]['four_observed_borders'] is False
    composite=entry['proposal']['header_roles']['number']
    assert composite['state']=='unique' and composite['anchor']['raw_quote']=='№ п/п'
    witness=composite['anchor']['composite_caption'];cell=g['cells'][witness['geometry_cell_index']]
    assert cell['side_stroke_indices'][:2]==[0,2]
    assert {w for part in witness['constituents'] for w in part['source_word_ids']}=={w['id'] for w in quote['words']}
    for corner in cell['corner_source_pixel_witnesses']:
        x,y=corner['shared_source_pixel'];assert dark[y,x]
    # Neighboring cell's right boundary is the middle rule's actual start.
    assert any(c['four_observed_borders'] and c['side_stroke_indices'][:2]==[0,2]
        and c['native_pixel_quad'][0][0]==250 and c['native_pixel_quad'][1][0]==500 for c in g['cells'])
    assert all(v is False for k,v in entry.items() if k in ('financial_adoption','calculation_eligible','header_approval'))


def test_original_cell_prefix_and_strokes_are_unchanged_and_cap_cannot_truncate(monkeypatch):
    _,g,_,dark=source();strokes=[geometry.RasterStroke(**s) for s in g['strokes']]
    before=copy.deepcopy(strokes)
    with monkeypatch.context() as local:
        local.setattr(geometry,'_local_source_cells',lambda *args:[])
        original=geometry._cell_candidates(g['regions'],strokes,dark,geometry.Budget(time.monotonic()+5))
    complete=geometry._cell_candidates(g['regions'],strokes,dark,geometry.Budget(time.monotonic()+5))
    assert complete[:len(original)]==original and len(complete)>len(original) and strokes==before
    with monkeypatch.context() as local:
        local.setattr(geometry,'MAX_CELLS',len(complete)-1)
        with pytest.raises(geometry.GeometryProblem,match='cell_bound'):
            geometry._cell_candidates(g['regions'],strokes,dark,geometry.Budget(time.monotonic()+5))


@pytest.mark.parametrize('kind',['interior','missing','other_column'])
def test_interior_partial_missing_corner_or_distinct_column_keeps_number_unknown(kind):
    _,g,entry,_=source(**{kind:True})
    number=entry['proposal']['header_roles']['number']
    assert number['state']=='unknown' and len(number['observations'])==2
    assert number['anchor'] is None
    if kind in ('interior','missing'):
        assert not any(c['four_observed_borders'] and c['side_stroke_indices'][:2]==[0,2]
            and c['native_pixel_quad'][0][0]<100<c['native_pixel_quad'][1][0] for c in g['cells'])


def diagnostic_source():
    quote,g=owned(guide=None)
    for i in (1,5):g['cells'][i]['four_observed_borders']=False
    quote['words'][-1]['text']=' ';reseal_words(quote)
    entry=candidate.construct(quote,g)
    record={'sha256':'a'*64,'pages':1,'scan':{}}
    return quote,g,entry,record


def test_unclosed_diagnostic_indices_are_original_with_interleaved_closed_cells_and_rejected_word():
    q,g,entry,record=diagnostic_source()
    assert entry['proposal']['unresolved'][0]['reason']=='invalid_word_box_or_input_issue'
    refs=[r['geometry_cell_index'] for r in entry['proposal']['unresolved'] if r['reason']=='source_cell_not_closed']
    assert refs==[1,5]
    assert candidate.validate(entry,record,q)==entry


@pytest.mark.parametrize('bad',[0,True,99999,1])
def test_resealed_wrong_closed_bool_outside_or_duplicate_unclosed_ref_is_refused(bad):
    q,g,entry,record=diagnostic_source();proposal=copy.deepcopy(entry['proposal'])
    refs=[r for r in proposal['unresolved'] if r['reason']=='source_cell_not_closed'];refs[-1]['geometry_cell_index']=bad
    wrong=tables._seal(q,g,proposal,_generation=3)
    with pytest.raises(tables.TableProblem,match='table_unclosed_cell_reference'):
        candidate.validate(wrong,record,q)


def test_new_epoch_cannot_drop_an_original_unknown_cell_diagnostic():
    q,g,entry,_=source();proposal=copy.deepcopy(entry['proposal'])
    index=next(i for i,item in enumerate(proposal['unresolved']) if item.get('reason')=='source_cell_not_closed')
    proposal['unresolved'].pop(index)
    wrong=tables._seal(q,g,proposal,_generation=3)
    with pytest.raises(tables.TableProblem,match='table_unclosed_cell_coverage'):
        candidate.validate(wrong,{'sha256':q['provenance']['source_sha256'],'pages':1,'scan':{}},q)
