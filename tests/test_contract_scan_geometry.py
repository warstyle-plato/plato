"""Generated source masks only; no PDF, TSV, OCR, model or private fixtures."""
import hashlib,io,math,time,unittest
from unittest import mock
import numpy as np
from dataclasses import replace
from PIL import Image,ImageDraw,ImageFont
import developaid_contract_scan_geometry as geometry
import developaid_contract_scan_geometry_preview as preview

def fixture(angle=0,merged=False,gap=False):
    image=Image.new('RGB',(900,600),'white');draw=ImageDraw.Draw(image)
    xs=[45,90,130,400,460,520,580,640,700,760,850]
    ys=list(range(60,541,60))
    for y in ys:draw.line((xs[0],y,xs[-1],y),fill='black',width=2)
    for x in xs:
        if merged and x==460:
            draw.line((x,60,x,179),fill='black',width=2);draw.line((x,241,x,540),fill='black',width=2)
        else:draw.line((x,60,x,540),fill='black',width=2)
    for y in ys[:-1]:draw.text((150,y+15),'Owned central name column',fill='black')
    draw.rectangle((535,200,550,220),fill='blue')
    if gap:draw.rectangle((440,297,446,303),fill='white')
    if angle:
        turned=image.rotate(-angle,Image.Resampling.BICUBIC,expand=False,fillcolor='white');image.close();image=turned
    return image

def observed(image,**kw):
    buffer=io.BytesIO();image.save(buffer,format='PNG',dpi=(300,300));data=buffer.getvalue()
    page=geometry.Page('a'*64,1,hashlib.sha256(data).hexdigest(),image.width,image.height,300,90)
    before=hashlib.sha256(data).hexdigest()
    result=geometry.observe_png(data,page,operation_deadline=time.monotonic()+30,**kw)
    assert hashlib.sha256(data).hexdigest()==before
    return result

class FullResolutionTests(unittest.TestCase):
    def test_ruled_ten_columns_and_central_name_region_survive_small_skew(self):
        for angle in (0,0.8,-0.8):
            with self.subTest(angle=angle),fixture(angle) as image:
                result=observed(image)
                self.assertEqual(result['state'],'OBSERVED_RASTER_CANDIDATES_UNACCEPTED',result.get('rejected_hypotheses'))
                self.assertEqual(len(result['regions']),1)
                self.assertEqual(len(result['cells']),80)
                self.assertEqual(len({c['column_slot'] for c in result['cells']}),10)
                outline=result['regions'][0]['native_pixel_outline']
                self.assertLess(min(p[0] for p in outline),130);self.assertGreater(max(p[0] for p in outline),400)
                self.assertTrue(all(c['four_observed_borders'] for c in result['cells']))
                self.assertTrue(result['every_stroke_has_contiguous_original_pixel_support'])
                self.assertFalse(result['quality_pass'] or result['calculation_eligible'] or result['table_or_financial_adoption'])
                self.assertEqual(result['pixel_coordinate_affine'],[1,0,0,1,0,0])
                self.assertLessEqual(result['full_resolution_validation']['charged_geometry_work'],2_000_000)
                self.assertTrue(all(s['fit_anchor_rms']<=.75 and s['fit_anchor_max']<=2 for s in result['strokes']))

    def test_merged_border_is_unknown_and_real_gap_never_joined(self):
        for kind in ('merged','gap'):
            with self.subTest(kind=kind),fixture(**{kind:True}) as image:
                result=observed(image)
                self.assertEqual(len(result['regions']),1)
                self.assertTrue(any(not c['four_observed_borders'] for c in result['cells']))
                self.assertTrue(all(c['content']is None and c['merged_cell_meaning']is None for c in result['cells']))
                self.assertFalse(result['gaps_interpolated'])
                if kind=='gap':
                    self.assertFalse(any(s['family']=='h' and abs(s['intercept']-300)<2 and s['first']<=440 and s['stop']>=447
                                         for s in result['strokes']))

    def test_aligned_neighbour_tables_do_not_merge_across_white_gap(self):
        with Image.new('RGB',(900,600),'white') as image:
            draw=ImageDraw.Draw(image)
            for xs in ((45,140,250,400),(450,550,700,850)):
                for y in range(60,541,60):draw.line((xs[0],y,xs[-1],y),fill='black',width=2)
                for x in xs:draw.line((x,60,x,540),fill='black',width=2)
            result=observed(image)
            self.assertEqual(len(result['regions']),2)
            self.assertTrue(all(not (min(p[0] for p in r['native_pixel_outline'])<425<max(p[0] for p in r['native_pixel_outline']))
                                for r in result['regions']))

    def test_text_crosses_and_open_combs_do_not_become_tables(self):
        for kind in ('text','cross','open'):
            with self.subTest(kind=kind),Image.new('RGB',(900,600),'white') as image:
                draw=ImageDraw.Draw(image)
                if kind=='text':
                    for y in range(40,560,20):draw.text((50,y),'ordinary text and numbers '*10,fill='black')
                elif kind=='cross':
                    draw.line((50,300,850,300),fill='black',width=2);draw.line((450,50,450,550),fill='black',width=2)
                else:
                    for y in range(60,541,60):draw.line((45,y,850,y),fill='black',width=2)
                    draw.line((45,60,45,540),fill='black',width=2)
                    draw.line((850,400,850,540),fill='black',width=2)
                result=observed(image);self.assertFalse(result['quality_pass']);self.assertEqual(result['regions'],[])

    def test_full_resolution_curvature_and_angle_residual_refuse(self):
        dark=np.zeros((600,900),dtype=bool)
        for x in range(40,860):
            y=250+round(10*math_sine(x))
            dark[y:y+2,x]=True
        budget=geometry.Budget(time.monotonic()+5)
        result,reason=geometry._fit_and_support(dark,'h',250,0,0,budget)
        self.assertEqual(result,[])
        self.assertIn(reason,('full_resolution_fit_residual','full_resolution_angle_residual','fragmented_ink_not_a_rule','insufficient_native_consensus','insufficient_final_consensus_original_denominator'))

    def test_equation_crossing_without_shared_source_pixel_is_not_supported(self):
        with fixture() as image:
            result=observed(image);strokes=[geometry.RasterStroke(**s) for s in result['strokes']]
            h=next(s for s in strokes if s.family=='h' and abs(s.intercept-300)<2)
            v=next(s for s in strokes if s.family=='v' and abs(s.intercept-460)<2)
            dark=np.asarray(image.convert('L'))<=112
            hit=geometry._intersection(h,v,dark,geometry.Budget(time.monotonic()+5))
            self.assertIsNotNone(hit)
            x,y=map(round,hit['native_intersection']);dark[y-1:y+2,x-1:x+2]=False
            self.assertIsNone(geometry._intersection(h,v,dark,geometry.Budget(time.monotonic()+5)))

    def test_crossed_row_families_cannot_emit_a_self_intersecting_cell(self):
        def stroke(family,hypothesis,slope,intercept):
            return geometry.RasterStroke(family,hypothesis,slope,intercept,0,900,((0,0),(899,0)),
                900,0,0,0,0,50,0,0)
        strokes=[stroke('h',0,.001,100),stroke('h',1,-.001,101),stroke('v',2,0,100),stroke('v',3,0,800)]
        dark=np.ones((200,900),dtype=bool)
        with self.assertRaisesRegex(geometry.GeometryProblem,'ambiguous_crossing_families'):
            geometry._cell_candidates([{'horizontal_indices':[0,1],'vertical_indices':[2,3]}],strokes,dark,
                                      geometry.Budget(time.monotonic()+5))

    def test_color_rules_are_not_converted_into_black_proof_or_color_semantics(self):
        with Image.new('RGB',(900,600),'white') as image:
            draw=ImageDraw.Draw(image)
            for y in range(60,541,60):draw.line((45,y,850,y),fill='blue',width=2)
            for x in (45,200,400,600,850):draw.line((x,60,x,540),fill='blue',width=2)
            self.assertEqual(observed(image)['regions'],[])
            with image.convert('L') as gray:
                result=observed(gray)
                self.assertEqual(result['color_source_mode'],'L')
                self.assertFalse(result['OCR_or_color_semantics_inferred'])

    def test_conflicting_or_out_of_range_angles_are_refused(self):
        with fixture(3) as image:self.assertNotEqual(observed(image)['state'],'OBSERVED_RASTER_CANDIDATES_UNACCEPTED')
        with fixture(.8) as upper,fixture(-.8) as lower:
            upper.paste(lower.crop((0,300,900,600)),(0,300))
            result=observed(upper);self.assertEqual(result['regions'],[]);self.assertFalse(result['quality_pass'])

    def test_source_digest_resource_deadline_and_unsupported_alpha_caps(self):
        with fixture() as image:
            buffer=io.BytesIO();image.save(buffer,format='PNG');data=buffer.getvalue()
            page=geometry.Page('a'*64,1,hashlib.sha256(data).hexdigest(),900,600,300,90)
            with self.assertRaisesRegex(geometry.GeometryProblem,'page_or_operation_deadline'):
                geometry.observe_png(data,page,operation_deadline=time.monotonic()-1)
            with self.assertRaisesRegex(geometry.GeometryProblem,'operation_deadline_bound'):
                geometry.observe_png(data,page,operation_deadline=time.monotonic()+241)
            with self.assertRaisesRegex(geometry.GeometryProblem,'raster_digest'):
                geometry.observe_png(data+b'X',page,operation_deadline=time.monotonic()+5)
            with mock.patch.object(geometry,'MAX_WORK',1),self.assertRaisesRegex(geometry.GeometryProblem,'geometry_work_bound'):
                geometry.observe_png(data,page,operation_deadline=time.monotonic()+5)
            with mock.patch.object(geometry,'MAX_RULES',1),self.assertRaisesRegex(geometry.GeometryProblem,'rule_bound'):observed(image)
            with mock.patch.object(geometry,'MAX_CELLS',1),self.assertRaisesRegex(geometry.GeometryProblem,'cell_bound'):observed(image)
        with Image.new('RGBA',(10,10),'white') as image:
            with self.assertRaisesRegex(geometry.GeometryProblem,'unsupported_color_or_animation'):observed(image)

def math_sine(x):
    import math
    return math.sin(x/80)

class ExactCorridorTests(unittest.TestCase):
    def budget(self):return geometry.Budget(time.monotonic()+10)

    def test_exact_independent_nearest_and_radius_counterexample(self):
        for family in ('h','v'):
            with self.subTest(family=family):
                dark=np.zeros((120,1) if family=='h' else (1,120),dtype=bool)
                if family=='h':dark[100,0]=dark[102,0]=True
                else:dark[0,100]=dark[0,102]=True
                found,pixel=geometry._sample(dark,family,np.array([0]),np.array([100.51]),1,self.budget())
                self.assertTrue(found[0]);self.assertEqual(int(pixel[0]),100)
                if family=='h':dark[100,0]=False
                else:dark[0,100]=False
                found,_=geometry._sample(dark,family,np.array([0]),np.array([100.51]),1,self.budget())
                self.assertFalse(found[0])

    def test_subpixel_and_integer_ties_match_the_finite_distance_oracle(self):
        # The oracle enumerates actual ink, not the implementation's offset order.
        patterns=([100,102],[100,101],[99,101],[100],[102],list(range(94,108)),[])
        predictions=(100,100.1,100.49,100.5,100.51,100.9,100.999,101,101.5)
        for family in ('h','v'):
            for radius in (0,1,6):
                for ink in patterns:
                    dark=np.zeros((120,1) if family=='h' else (1,120),dtype=bool)
                    for coordinate in ink:
                        if family=='h':dark[coordinate,0]=True
                        else:dark[0,coordinate]=True
                    values=np.asarray(predictions,dtype=float)
                    found,pixels=geometry._sample(dark,family,np.zeros(len(values),dtype=int),values,radius,self.budget())
                    for i,prediction in enumerate(predictions):
                        allowed=[k for k in ink if abs(k-prediction)<=radius]
                        self.assertEqual(bool(found[i]),bool(allowed),(family,radius,ink,prediction))
                        if allowed:
                            expected=min(allowed,key=lambda k:(abs(k-prediction),k))
                            self.assertEqual(int(pixels[i]),expected,(family,radius,ink,prediction))

    def test_coordinate_edges_do_not_use_negative_index_or_outside_ink(self):
        for family in ('h','v'):
            dark=np.ones((4,1) if family=='h' else (1,4),dtype=bool)
            pred=np.asarray([-.1,0.,.5,3.,3.1,-1.01,4.01])
            found,pixels=geometry._sample(dark,family,np.zeros(len(pred),dtype=int),pred,1,self.budget())
            self.assertEqual(found.tolist(),[True,True,True,True,True,False,False])
            self.assertEqual(pixels[:5].tolist(),[0,0,0,3,3])
        budget=self.budget()
        found,_=geometry._sample(np.zeros((1,1),dtype=bool),'h',np.array([0]),np.array([100.51]),1,budget)
        self.assertFalse(found[0]);self.assertEqual(budget.work,3)

    def test_disconnected_secondary_step_splits_even_with_exact_radius_support(self):
        # Independent guard's strict-distance-independent counterexample.
        dark=np.zeros((600,900),dtype=bool)
        dark[300,45:450]=True;dark[302,450:851]=True
        dark[301,np.arange(48,851,16)]=True
        strokes,reason=geometry._fit_and_support(dark,'h',301,0,0,self.budget())
        self.assertIsNone(reason);self.assertEqual([(s.first,s.stop) for s in strokes],[(45,450),(450,851)])
        self.assertTrue(all(s.support_distance_max<=1 for s in strokes))
        self.assertFalse(any(s.first<450<s.stop for s in strokes))
        self.assertEqual(np.flatnonzero(dark[:,449]).tolist(),[300])
        self.assertEqual(np.flatnonzero(dark[:,450]).tolist(),[302])
        for s in strokes:
            primary=np.arange(s.first,s.stop)
            found,pixels=geometry._sample(dark,'h',primary,s.slope*primary+s.intercept,1,self.budget())
            self.assertTrue(found.all());self.assertTrue(np.all(np.abs(np.diff(pixels))<=1))

    def test_runs_preserve_eight_connectivity_without_inventing_gap_paths(self):
        supported=np.ones(8,dtype=bool);pixels=np.array([100,101,102,100,99,99,101,100])
        self.assertEqual(geometry._connected_runs(supported,pixels,self.budget()),[(0,3),(3,6),(6,8)])
        supported[4]=False
        self.assertEqual(geometry._connected_runs(supported,pixels,self.budget()),[(0,3),(3,4),(5,6),(6,8)])
        with self.assertRaisesRegex(geometry.GeometryProblem,'geometry_work_bound'):
            with mock.patch.object(geometry,'MAX_WORK',1):
                geometry._connected_runs(np.ones(3,dtype=bool),np.zeros(3,dtype=int),self.budget())

    def test_thick_connected_native_line_remains_a_single_chain(self):
        dark=np.zeros((200,900),dtype=bool);dark[99:103,45:851]=True
        strokes,reason=geometry._fit_and_support(dark,'h',100.51,0,0,self.budget())
        self.assertIsNone(reason);self.assertEqual([(s.first,s.stop) for s in strokes],[(45,851)])
        self.assertLessEqual(strokes[0].support_distance_max,1)

    def test_independent_large_three_pixel_grid_and_real_gap(self):
        xs=[50,180,400,1320,1600,1900,2150,2400,2600,2790,2940]
        ys=list(range(100,701,100))
        for angle in (0,.6,-.6,1.35,-1.35):
            with Image.new('L',(3000,800),255) as base:
                draw=ImageDraw.Draw(base)
                for y in ys:draw.line((xs[0],y,xs[-1],y),fill=0,width=3)
                for x in xs:draw.line((x,ys[0],x,ys[-1]),fill=0,width=3)
                with base.rotate(-angle,Image.Resampling.BICUBIC,expand=False,fillcolor=255) as image:
                    result=observed(image)
                self.assertEqual(len(result['regions']),1,angle)
                self.assertEqual(len(result['cells']),60,angle)
                self.assertTrue(all(c['four_observed_borders'] for c in result['cells']),angle)
                self.assertTrue(all(s['support_distance_max']<=1 for s in result['strokes']))
                self.assertTrue(result['every_stroke_has_8_connected_selected_source_pixels'])
                self.assertFalse(result['quality_pass'] or result['table_or_financial_adoption'])
                if angle==0:
                    draw.rectangle((1450,298,1450,302),fill=255)
                    gap=observed(base)
                    self.assertFalse(any(s['family']=='h' and abs(s['intercept']-300)<3
                                         and s['first']<1450<s['stop'] for s in gap['strokes']))
                    self.assertEqual(sum(c['four_observed_borders'] for c in gap['cells']),58)



def ragged_fixture(dangling=False):
 im=Image.new('L',(1800,1200),255);d=ImageDraw.Draw(im);xs=(150,400,700,1000,1300,1650);ys=(240,350,460,570,680,790,900)
 for y in ys:d.line((150,y,1650,y),fill=0,width=2)
 for x in xs:d.line((x,240,x,1100 if x>=1000 else 900),fill=0,width=2)
 for y in(1000,1100):d.line((1000,y,1650,y),fill=0,width=2)
 if dangling:d.line((60,350,1650,350),fill=0,width=2);d.line((60,350,60,430),fill=0,width=2)
 return im
class ClosedSubsetTests(unittest.TestCase):
 def test_ragged_body_and_right_only_footer_keep_source_closed_subsets(self):
  rows=[]
  for dangling in(False,True):
   with ragged_fixture(dangling)as im:r=observed(im)
   self.assertEqual(len(r['cells']),34);self.assertEqual(len(r['regions']),2)
   self.assertTrue(all(c['four_observed_borders']for c in r['cells']))
   self.assertTrue(all(len(x['outline_shared_source_pixels'])==4 for x in r['regions']))
   self.assertTrue(all(x['closure_origin']=='measured_closed_subset'for x in r['regions']))
   self.assertTrue(any(x['closed_body_core_at_least_2x2_cells']for x in r['regions']))
   self.assertTrue(all(not x['closed_body_core_at_least_2x2_cells']or len({tuple(p)for p in x['body_grid_source_certificate']['shared_source_pixel_witnesses']})==9 for x in r['regions']))
   self.assertFalse(r['quality_pass']or r['calculation_eligible']or r['table_or_financial_adoption'])
   self.assertLessEqual(r['full_resolution_validation']['charged_geometry_work'],2_000_000)
   rows.append({'dangling':dangling,'cells':len(r['cells']),'regions':len(r['regions']),'work':r['full_resolution_validation']['charged_geometry_work']})
  self.assertEqual(len(rows),2)
 def test_global_corner_only_mutant_rejects_same_source_supported_ragged_component(self):
  with ragged_fixture() as im:
   r=observed(im);dark=np.asarray(im)<=112
  strokes=[geometry.RasterStroke(**s) for s in r['strokes']]
  with mock.patch.object(geometry,'_closed_subsets',return_value=[]):
   before=geometry._components(strokes,dark,geometry.Budget(time.monotonic()+3))
  self.assertEqual(before,[]);self.assertEqual(len(r['cells']),34)
 def test_open_comb_lower_sliver_and_cross_do_not_supply_body_grid_certificate(self):
  with Image.new('L',(900,600),255)as im:
   d=ImageDraw.Draw(im)
   for y in range(60,541,60):d.line((45,y,850,y),fill=0,width=2)
   d.line((45,60,45,540),fill=0,width=2);d.line((850,400,850,540),fill=0,width=2)
   r=observed(im)
  self.assertEqual(r['regions'],[]);self.assertEqual(r['cells'],[])
 def test_equation_crossings_without_source_corner_pixels_cannot_close_a_subset(self):
  dark=np.zeros((600,900),bool);strokes=[]
  for fam,positions in(('h',(200,300,400)),('v',(200,300,400))):
   for at in positions:
    if fam=='h':dark[at,200:401]=True
    else:dark[200:401,at]=True
    strokes.append(geometry.RasterStroke(fam,len(strokes),0,at,200,401,((0,0),(0,0)),201,0,0,0,0,12,0,0))
  for x,y in((200,200),(400,200),(400,400),(200,400)):dark[y-1:y+2,x-1:x+2]=False
  self.assertEqual(geometry._components(strokes,dark,geometry.Budget(time.monotonic()+3)),[])
 def test_native_gap_never_becomes_a_supported_footer_or_body_cell(self):
  with ragged_fixture()as im:
   ImageDraw.Draw(im).line((1125,0,1125,1199),fill=255,width=1);r=observed(im)
  self.assertFalse(any(c['four_observed_borders']and min(x for x,y in c['native_pixel_quad'])<1125<max(x for x,y in c['native_pixel_quad'])for c in r['cells']))
  self.assertFalse(r['gaps_interpolated'])

 def test_connected_neighbor_tables_do_not_bridge_an_open_white_gap(self):
  with Image.new('L',(900,600),255)as im:
   d=ImageDraw.Draw(im)
   for xs in((45,140,250,400),(450,550,700,850)):
    for y in range(60,541,60):d.line((xs[0],y,xs[-1],y),fill=0,width=2)
    for x in xs:d.line((x,60,x,540),fill=0,width=2)
   # One real horizontal bridge connects the graphs, but encloses no gap cell.
   d.line((45,300,850,300),fill=0,width=2);r=observed(im)
  self.assertEqual(len(r['regions']),2)
  self.assertFalse(any(min(x for x,y in c['native_pixel_quad'])<425<max(x for x,y in c['native_pixel_quad'])for c in r['cells']))
  b=geometry.Budget(time.monotonic()+3);a=[[0,0],[10,0],[10,10],[0,10]]
  self.assertFalse(geometry._interiors_overlap(a,[[10,0],[20,0],[20,10],[10,10]],b))
  self.assertTrue(geometry._interiors_overlap(a,[[9,0],[20,0],[20,10],[9,10]],b))

 def test_partial_middle_row_cannot_fake_a_2x2_source_body_certificate(self):
  dark=np.zeros((600,900),bool);strokes=[]
  for y,start in((200,200),(300,300),(400,200)):
   dark[y,start:401]=True;strokes.append(geometry.RasterStroke('h',len(strokes),0,y,start,401,((0,0),(0,0)),401-start,0,0,0,0,12,0,0))
  for x in(200,300,400):
   dark[200:401,x]=True;strokes.append(geometry.RasterStroke('v',len(strokes),0,x,200,401,((0,0),(0,0)),201,0,0,0,0,12,0,0))
  b=geometry.Budget(time.monotonic()+3);edges=[]
  for h in range(3):
   for v in range(3,6):
    point=geometry._intersection(strokes[h],strokes[v],dark,b)
    if point is not None:edges.append((h,v,point))
  self.assertEqual(geometry._closed_subsets(list(range(3)),list(range(3,6)),edges,strokes,dark,b),[])

 def test_repeated_same_pixel_hits_do_not_certify_distinct_body_grid(self):
  dark=np.ones((500,500),bool);strokes=[]
  for family in('h','v'):
   for offset in(200.,200.1,200.2):strokes.append(geometry.RasterStroke(family,len(strokes),0,offset,100,301,((0,0),(0,0)),201,0,0,0,0,12,0,0))
  b=geometry.Budget(time.monotonic()+3);edges=[]
  for h in range(3):
   for v in range(3,6):
    point=geometry._intersection(strokes[h],strokes[v],dark,b)
    if point is not None:edges.append((h,v,point))
  self.assertEqual(len(edges),9);self.assertEqual(len({tuple(p['shared_source_pixel'])for h,v,p in edges}),1)
  self.assertEqual(geometry._closed_subsets(list(range(3)),list(range(3,6)),edges,strokes,dark,b),[])


def affine_fixture(ha=0.,va=0.,size=(3505,2475),line=1,perspective=False):
 w,h=size;im=Image.new('L',size,255);d=ImageDraw.Draw(im);hs=[h*(.2+i*.7/12)for i in range(13)];vs=[w*x for x in(.05,.1,.15,.45,.52,.6,.68,.76,.83,.9,.95)]
 hline=[(math.tan(math.radians(ha+(i-6)*.08 if perspective else ha)),b)for i,b in enumerate(hs)];vline=[(-math.tan(math.radians(va)),b)for b in vs]
 def meet(hh,vv):
  a,b=hh;c,e=vv;x=(c*b+e)/(1-c*a);return(round(x),round(a*x+b))
 for hh in hline:d.line((*meet(hh,vline[0]),*meet(hh,vline[-1])),fill=0,width=line)
 for vv in vline:d.line((*meet(hline[0],vv),*meet(hline[-1],vv)),fill=0,width=line)
 return im


_UNUSED_EVIDENCE={}
def summary(q):return {'status':q['status'],'angles':q['measured_family_peaks'],'reasons':q['reasons'],'size':q['preview_partition']['size'],'work':q['charged_preview_pixel_work'],'residual':q['family_residual_degrees']}
def proposal(im):return preview.propose_from_mask(np.asarray(im)<=112)
class TwoFamilyTests(unittest.TestCase):
 def candidate(self,q,h,v):
  self.assertEqual(q['status'],'unaccepted_family_angles_candidate',summary(q))
  self.assertAlmostEqual(q['family_degrees']['h'],h,delta=.1);self.assertAlmostEqual(q['family_degrees']['v'],v,delta=.1)
  self.assertLessEqual(q['charged_preview_pixel_work'],25_000_000);self.assertLessEqual(q['charged_preview_pixel_work'],q['preview_partition']['planned_work_upper_bound'])
  self.assertEqual(sum(q['charged_work_by_category'].values()),q['charged_preview_pixel_work']);self.assertLessEqual(q['preview_pixels'],250_000)
  self.assertFalse(q['quality_pass']or q['calculation_eligible']or q['full_raster_transformed']or q['native_rule_continuity_inferred'])
 def test_small_shear_both_signs_and_thicknesses_has_two_native_families(self):
  rows=[]
  for h,v,line in((.2,0,1),(-.2,0,1),(.35,.05,1),(-.35,-.05,2),(.4,0,3)):
   with self.subTest(h=h,v=v,line=line),affine_fixture(h,v,line=line)as im:
    q=proposal(im);self.candidate(q,h,v);r=observed(im)
   self.assertEqual(len(r['regions']),1);self.assertEqual(len(r['cells']),120);self.assertTrue(all(c['four_observed_borders']for c in r['cells']))
   self.assertTrue(all(s['support_distance_max']<=1 and s['fit_anchor_rms']<=.75 for s in r['strokes']))
   self.assertFalse(r['quality_pass']or r['calculation_eligible']or r['table_or_financial_adoption'])
   rows.append({'true':[h,v],'line':line,'proposal':summary(q),'native_cells':len(r['cells']),'native_work':r['full_resolution_validation']['charged_geometry_work']})
  _UNUSED_EVIDENCE['sheared_source_supported_candidates']=rows
 def test_rigid_rotations_keep_family_measurements_and_native_corners(self):
  rows=[]
  for a in(0,.6,-.6,1.35,-1.35):
   with affine_fixture(a,a,line=2)as im:q=proposal(im);r=observed(im)
   self.candidate(q,a,a);self.assertEqual(len(r['cells']),120);self.assertTrue(all(c['four_observed_borders']for c in r['cells']));rows.append(summary(q))
  _UNUSED_EVIDENCE['rigid_rotations']=rows
 def test_large_shear_out_of_range_and_measured_regional_conflicts_refuse(self):
  rows=[]
  for h,v in((.75,-.75),(3,3)):
   with affine_fixture(h,v)as im:q=proposal(im)
   self.assertEqual(q['status'],'refused_ambiguous_geometry');rows.append(summary(q))
  with affine_fixture(.6,0)as top,affine_fixture(-.6,0)as bottom:
   top.paste(bottom.crop((0,top.height//2,bottom.width,bottom.height)),(0,top.height//2));q=proposal(top)
  self.assertEqual(q['status'],'refused_ambiguous_geometry');self.assertIn('regional_h_skew_disagreement',q['reasons']);rows.append(summary(q))
  with affine_fixture(0,.6)as left,affine_fixture(0,-.6)as right:
   left.paste(right.crop((left.width//2,0,right.width,right.height)),(left.width//2,0));q=proposal(left)
  self.assertEqual(q['status'],'refused_ambiguous_geometry');self.assertIn('regional_v_skew_disagreement',q['reasons']);rows.append(summary(q))
  _UNUSED_EVIDENCE['conflict_refusals']=rows
 def test_perspective_and_curvature_do_not_gain_source_table_acceptance(self):
  with affine_fixture(.2,0,perspective=True)as im:q=proposal(im);r=observed(im)
  self.assertEqual(q['status'],'refused_ambiguous_geometry');self.assertEqual(r['regions'],[]);_UNUSED_EVIDENCE['perspective_refusal']=summary(q)
  dark=np.zeros((600,900),dtype=bool)
  for x in range(40,860):dark[250+round(10*math.sin(x/80)),x]=True
  lines,reason=geometry._fit_and_support(dark,'h',250,0,0,geometry.Budget(time.monotonic()+3))
  self.assertEqual(lines,[]);self.assertIsNotNone(reason)
 def test_false_text_cross_underlines_and_blank_do_not_gain_two_families(self):
  for kind in('blank','text','cross','underlines'):
   with self.subTest(kind=kind),Image.new('L',(1800,1200),255)as im:
    d=ImageDraw.Draw(im)
    if kind=='text':
     for y in range(100,1100,24):d.text((80,y),'owned words 12345 '*20,fill=0)
    elif kind=='cross':d.line((50,600,1750,600),fill=0);d.line((900,100,900,1100),fill=0)
    elif kind=='underlines':
     for y in range(200,1000,60):d.line((50,y,1750,y+6),fill=0)
    q=proposal(im);r=observed(im)
   self.assertEqual(q['status'],'refused_ambiguous_geometry');self.assertEqual(r['regions'],[])
 def test_native_missing_pixels_are_not_repaired_by_affine_proposal(self):
  with affine_fixture(.2,0)as im:
   # White source column crosses every horizontal rule; no interpolation allowed.
   ImageDraw.Draw(im).line((1750,0,1750,2474),fill=255,width=1);r=observed(im)
  self.assertFalse(any(c['four_observed_borders']and min(x for x,y in c['native_pixel_quad'])<1750<max(x for x,y in c['native_pixel_quad'])for c in r['cells']))
  self.assertFalse(r['gaps_interpolated']);_UNUSED_EVIDENCE['native_gap_cells']=len(r['cells'])
 def test_exact_partition_and_work_derivation_are_not_image_continuity(self):
  dark=np.zeros((11,13),bool);dark[0,0]=dark[-1,-1]=dark[5,7]=True;before=dark.copy();work=preview.Work(lambda:None)
  with mock.patch.object(preview,'MAX_PREVIEW_PIXELS',6):im,meta=preview.preserved_preview(dark,work)
  with im:
   z=np.asarray(im)==0;h,w=z.shape
   for y in range(h):
    for x in range(w):self.assertEqual(bool(z[y,x]),bool(dark[y*11//h:(y+1)*11//h,x*13//w:(x+1)*13//w].any()))
  self.assertTrue(np.array_equal(before,dark));self.assertFalse(meta['native_line_continuity_proven'])
  for h,w in((1,1),(600,900),(2475,3505),(3000,4000),(5000,5000)):
   work=preview.Work(lambda:None)
   try:ph,pw,_=preview._shape(h,w,work)
   except preview.PreviewProblem:self.assertGreater(preview._planned_bound(h,w,1,1),25_000_000)
   else:self.assertLessEqual(preview._planned_bound(h,w,ph,pw),25_000_000)
 def test_actual_scored_brackets_caps_and_cancellation_remain_failclosed(self):
  rows=[{'angle':x,'h_score':s}for x,s in((-.75,20),(-.7,30),(-.65,25))];peak=rows[1]
  self.assertTrue(preview._bracket(peak,'h_score',rows)['peak_not_below_neighbours'])
  for zz in([peak,rows[0]],[peak,rows[2]],[peak,{'angle':-.9,'h_score':1},rows[2]]):self.assertFalse(preview._bracket(peak,'h_score',zz)['peak_not_below_neighbours'])
  with self.assertRaisesRegex(preview.PreviewProblem,'native_mask_bound'):preview.propose_from_mask(np.zeros((1,20001),bool))
  with mock.patch.object(preview,'MAX_SCORE_PIXEL_WORK',1),self.assertRaisesRegex(preview.PreviewProblem,'preview_work_bound'):preview.propose_from_mask(np.zeros((100,100),bool))
  with self.assertRaisesRegex(ValueError,'cancel'):preview.propose_from_mask(np.zeros((100,100),bool),check=lambda:(_ for _ in()).throw(ValueError('cancel')))


class SparseProfileTests(unittest.TestCase):
 def test_dense_owned_source_fits_inside_unchanged_native_budget(self):
  with affine_fixture(0,0,line=2) as im:
   d=ImageDraw.Draw(im)
   # Bundled font at native size; clear source gutters separate text and rules.
   font=ImageFont.load_default(size=32)
   for y in range(510,2180,34):
    d.text((190,y),'OWNED dense synthetic text 1234567890 '*6,font=font,fill=0)
   for i in range(13):
    y=round(im.height*(.2+i*.7/12));d.line((0,y,im.width-1,y),fill=255,width=14)
   with affine_fixture(0,0,line=2) as grid:
    mask=grid.point(lambda x:255-x);im.paste(0,(0,0),mask);mask.close()
   r=observed(im)
  self.assertEqual(len(r['regions']),1);self.assertEqual(len(r['cells']),120)
  self.assertLessEqual(r['full_resolution_validation']['charged_geometry_work'],2_000_000)
  self.assertTrue(all(c['four_observed_borders']for c in r['cells']))

 def test_blank_profile_exact_scan_cost_and_native_cap(self):
  dark=np.zeros((600,900),bool);b=geometry.Budget(time.monotonic()+3)
  candidates,_=geometry._profiles(dark,{'h':0,'v':0},b)
  self.assertEqual(candidates,[])
  self.assertEqual(b.work,64*(600+900)+6*(2*(600+900+2)+1))
  with mock.patch.object(geometry,'MAX_WORK',100),self.assertRaisesRegex(geometry.GeometryProblem,'geometry_work_bound'):
   geometry._profiles(dark,{'h':0,'v':0},geometry.Budget(time.monotonic()+3))

 def test_aliasing_sparse_anchors_cannot_replace_dense_native_support(self):
  dark=np.zeros((600,900),bool);xs=np.arange(64,dtype=np.int64)*899//63;ys=np.arange(64,dtype=np.int64)*599//63
  for y in range(60,541,60):dark[y,xs]=True
  for x in(45,130,460,600,850):dark[ys,x]=True
  b=geometry.Budget(time.monotonic()+3);c,slopes=geometry._profiles(dark,{'h':0,'v':0},b)
  self.assertGreater(len(c),0);lines=[]
  for i,(family,origin,seed_slope,span)in enumerate(c):
   found,_=geometry._fit_and_support(dark,family,origin,slopes[family],i,b,seed_slope=seed_slope,
       primary_span=None if span is None else span['primary_interval']);lines.extend(found)
  self.assertEqual(lines,[])


class FinalConsensusTests(unittest.TestCase):
 def fit(self,p,s,*,length=2475,slope=0.):
  evidence={};budget=geometry.Budget(time.monotonic()+3)
  fit,reason=geometry._final_consensus(np.asarray(p,dtype=float),np.asarray(s,dtype=float),length,slope,budget,evidence)
  return fit,reason,evidence,budget.work

 def test_same_bound_refit_repairs_leverage_false_negative_and_preserves_unknown(self):
  # Generated pixels only: a straight native divider and one off-span glyph.
  mask=np.zeros((2475,80),bool);rows=np.arange(490,2257)
  mask[rows,np.where(rows>=2110,34,35)]=True;mask[352,33]=True;mask[400,36]=True
  anchor=np.unique(np.r_[np.arange(0,2475,16),2474])
  found,pixels=geometry._sample(mask,'v',anchor,np.full(len(anchor),34.86),6,geometry.Budget(time.monotonic()+3))
  p,s=anchor[found].astype(float),pixels[found].astype(float)
  # The former single OLS refit fails max<=2 after initially valid consensus.
  m=(p-p.mean());old_slope=float(np.dot(m,s-s.mean())/np.dot(m,m));old_origin=float(s.mean()-old_slope*p.mean())
  self.assertGreater(float(np.max(np.abs(s-(old_slope*p+old_origin)))),2.)
  evidence={};strokes,reason=geometry._fit_and_support(mask,'v',34.86,0.,0,geometry.Budget(time.monotonic()+3),evidence=evidence)
  self.assertIsNone(reason);self.assertEqual([(x.first,x.stop)for x in strokes],[(490,2257)])
  self.assertEqual(evidence['original_anchor_count'],113);self.assertEqual(evidence['retained_anchor_count'],112)
  self.assertEqual(evidence['excluded_anchor_indices'],[0]);self.assertEqual(evidence['source_anchors_primary_secondary'][0],[352.,33.])
  self.assertEqual(evidence['exclusion_stages'],['outside_final_fit_2px_consensus'])
  self.assertEqual(len(evidence['fits']),2);self.assertLessEqual(len(evidence['fits']),evidence['fit_iteration_bound'])
  self.assertTrue(all(x.fit_anchor_max<=2 and x.fit_anchor_rms<=.75 and x.support_distance_max<=1 for x in strokes))

 def test_parallel_or_text_stems_fail_RMS_without_RMS_trimming(self):
  p=np.arange(0,1600,16);s=np.where(np.arange(len(p))%2,36.,34.)
  fit,reason,evidence,_=self.fit(p,s)
  self.assertIsNone(fit);self.assertEqual(reason,'full_resolution_fit_residual')
  self.assertEqual(evidence['excluded_anchor_indices'],[]);self.assertEqual(len(evidence['fits']),1)

 def test_twenty_percent_parallel_decoys_fail_original_consensus(self):
  fit,reason,evidence,_=self.fit(np.arange(0,1600,16),np.r_[np.zeros(80),np.full(20,5.)])
  self.assertIsNone(fit);self.assertEqual(reason,'insufficient_native_consensus')
  self.assertEqual(evidence['required_original_consensus'],90)

 def test_cumulative_peeling_cannot_shrink_original_denominator(self):
  p=np.r_[352.,400.,496+16*np.arange(100),2304+16*np.arange(10)]
  s=np.r_[0.,0.,np.r_[np.full(90,2.),np.ones(10)],np.full(10,7.)]
  fit,reason,evidence,_=self.fit(p,s)
  self.assertIsNone(fit);self.assertEqual(reason,'insufficient_final_consensus_original_denominator')
  self.assertEqual(evidence['required_original_consensus'],101)
  self.assertGreater(len(evidence['excluded_anchor_indices']),len(p)-101)

 def test_no_anchor_add_back_and_iteration_work_charge_is_explicit(self):
  p=np.arange(0,1600,16);s=np.full(100,35.)
  fit,reason,evidence,work=self.fit(p,s)
  self.assertIsNone(reason);self.assertEqual(work,600) # 3*N robust + 3*N final fit.
  self.assertEqual(len(evidence['fits']),1);self.assertEqual(evidence['excluded_anchor_indices'],[])
  with mock.patch.object(geometry,'MAX_WORK',599),self.assertRaisesRegex(geometry.GeometryProblem,'geometry_work_bound'):
   self.fit(p,s)

 def test_perfect_glyph_anchor_fit_still_fails_dense_source_support(self):
  mask=np.zeros((2475,80),bool);rows=np.unique(np.r_[np.arange(0,2475,16),2474]);mask[rows,35]=True
  strokes,reason=geometry._fit_and_support(mask,'v',35,0,0,geometry.Budget(time.monotonic()+3))
  self.assertEqual(strokes,[]);self.assertEqual(reason,'fragmented_ink_not_a_rule')

 def test_one_pixel_gap_remains_two_unjoined_native_runs(self):
  mask=np.zeros((2475,80),bool);mask[:,35]=True;mask[1200,35]=False
  strokes,reason=geometry._fit_and_support(mask,'v',35,0,0,geometry.Budget(time.monotonic()+3))
  self.assertIsNone(reason);self.assertEqual([(s.first,s.stop)for s in strokes],[(0,1200),(1201,2475)])

 def test_insufficient_span_and_original_angle_gate_remain(self):
  fit,reason,evidence,_=self.fit(np.arange(8)*16,np.zeros(8))
  self.assertIsNone(fit);self.assertEqual(reason,'insufficient_native_anchors')
  self.assertEqual(len(evidence['source_anchors_primary_secondary']),8)
  p=np.arange(0,1600,16);fit,reason,_,_=self.fit(p,p*.01)
  self.assertIsNone(fit);self.assertEqual(reason,'full_resolution_angle_residual')

 def test_duplicate_primary_identity_and_nonfinite_anchors_refuse(self):
  p=np.arange(0,1600,16);p[-1]=p[-2]
  fit,reason,_,_=self.fit(p,np.zeros(100));self.assertIsNone(fit);self.assertEqual(reason,'insufficient_native_anchors')
  fit,reason,_,_=self.fit([*range(9),float('nan')],np.zeros(10))
  self.assertIsNone(fit);self.assertEqual(reason,'insufficient_native_anchors')


class MemoryBoundaryTests(unittest.TestCase):
 def test_png_and_raw_pixels_have_same_unchanged_source_geometry(self):
  for mode in ('L','RGB'):
   with fixture() as rgb,rgb.convert(mode) as image:
    before=np.array(image);p=geometry.Page('a'*64,1,hashlib.sha256(memoryview(before)).hexdigest(),900,600,300,0)
    raw=geometry.observe_raster(before,p,operation_deadline=time.monotonic()+30)
    png=observed(image)
    for key in ('strokes','regions','cells','anchor_fit_evidence','rejected_hypotheses'):
     self.assertEqual(raw[key],png[key],(mode,key))
    self.assertTrue(np.array_equal(before,np.asarray(image)));self.assertIsNone(raw['page']['global_original_page'])
    self.assertEqual(raw['raster_encoding'],'uint8_'+mode.lower())

 def test_typed_context_no_folio_engine_or_filename_inference(self):
  args=dict(source_sha256='a'*64,page=1,raster_sha256='b'*64,width=900,height=600,dpi=300,rotation=0)
  for key,value in (('page',True),('page',0),('width',20001),('dpi',301),('rotation',True),('source_sha256','A'*64),('global_original_page',24)):
   with self.subTest(key=key,value=value),self.assertRaises(geometry.GeometryProblem):geometry.Page(**{**args,key:value})
  page=geometry.Page(**args)
  self.assertFalse(hasattr(page,'engine_sha256'));self.assertFalse(hasattr(page,'language_sha256'))

 def test_raw_dtype_dimension_digest_and_alpha_are_refused(self):
  pixels=np.zeros((600,900),np.uint8)
  p=geometry.Page('a'*64,1,hashlib.sha256(memoryview(pixels)).hexdigest(),900,600,300,0)
  for bad in (pixels.astype(float),pixels.T,np.zeros((600,900,4),np.uint8)):
   with self.assertRaisesRegex(geometry.GeometryProblem,'native_raster_bound'):
    geometry.observe_raster(bad,p,operation_deadline=time.monotonic()+3)
  with self.assertRaisesRegex(geometry.GeometryProblem,'raster_digest'):
   geometry.observe_raster(pixels,replace(p,raster_sha256='c'*64),operation_deadline=time.monotonic()+3)

 def test_cancellation_deadline_overflow_and_output_bound_propagate(self):
  pixels=np.zeros((600,900),np.uint8)
  p=geometry.Page('a'*64,1,hashlib.sha256(memoryview(pixels)).hexdigest(),900,600,300,0)
  for deadline in (True,10**400,float('nan'),float('inf'),time.monotonic()+31):
   with self.assertRaisesRegex(geometry.GeometryProblem,'operation_deadline_bound'):
    geometry.observe_raster(pixels,p,operation_deadline=deadline)
  with self.assertRaisesRegex(ValueError,'cancel'):
   geometry.observe_raster(pixels,p,operation_deadline=time.monotonic()+3,check=lambda:(_ for _ in()).throw(ValueError('cancel')))
  with fixture() as image,mock.patch.object(geometry,'MAX_OUTPUT_BYTES',100):
   with self.assertRaisesRegex(geometry.GeometryProblem,'geometry_output_bound'):observed(image)

 def test_module_has_no_filesystem_source_loader_or_OCR_import(self):
  # Runtime's API cannot reach a source path; any I/O must be performed by owner.
  import ast,inspect
  source=ast.parse(inspect.getsource(geometry))
  imports={node.module or '' for node in ast.walk(source) if isinstance(node,ast.ImportFrom)}
  imports.update(alias.name for node in ast.walk(source) if isinstance(node,ast.Import) for alias in node.names)
  self.assertEqual(imports,{'__future__','hashlib','io','json','math','re','time','dataclasses','numpy','PIL','developaid_contract_scan_geometry_preview'})
  self.assertFalse(any(isinstance(node,ast.Call)and isinstance(node.func,ast.Name)and node.func.id in ('open','exec','eval')for node in ast.walk(source)))


class SourceMutationTests(unittest.TestCase):
 def test_raw_frame_callback_mutation_cannot_change_private_snapshot(self):
  pixels=np.full((600,900),255,np.uint8)
  p=geometry.Page('a'*64,1,hashlib.sha256(memoryview(pixels)).hexdigest(),900,600,300,0)
  def changed(*args,**kw):
   pixels[0,0]=0
   return {'state':'REFUSED_AMBIGUOUS_GEOMETRY'}
  with mock.patch.object(geometry,'_observe_mask',side_effect=changed):
   result=geometry.observe_raster(pixels,p,operation_deadline=time.monotonic()+3)
  self.assertEqual(result['state'],'REFUSED_AMBIGUOUS_GEOMETRY')
  self.assertEqual(pixels[0,0],0)

 def test_blue_RGB_ABA_mutation_has_same_empty_geometry_as_original(self):
  # Same independent counterexample: gray-dark saturated blue is NOT black ink.
  pixels=np.full((600,900,3),255,np.uint8)
  xs=[45,90,130,400,460,520,580,640,700,760,850]
  for y in range(60,541,60):pixels[y:y+2,xs[0]:xs[-1]+1]=(0,0,180)
  for x in xs:pixels[60:541,x:x+2]=(0,0,180)
  original=pixels.copy();digest=hashlib.sha256(memoryview(pixels)).hexdigest()
  p=geometry.Page('a'*64,1,digest,900,600,300,0)
  baseline=geometry.observe_raster(pixels,p,operation_deadline=time.monotonic()+3)
  calls=0
  def aba():
   nonlocal calls
   calls+=1
   if calls==2:pixels[(original[:,:,2]==180)]=0
   if calls==602:pixels[:]=original
  changed=geometry.observe_raster(pixels,p,operation_deadline=time.monotonic()+3,check=aba)
  self.assertGreaterEqual(calls,602)
  self.assertEqual(hashlib.sha256(memoryview(pixels)).hexdigest(),digest)
  for key in ('state','strokes','regions','cells'):
   self.assertEqual(changed[key],baseline[key])
  self.assertEqual(changed['strokes'],[]);self.assertEqual(changed['regions'],[]);self.assertEqual(changed['cells'],[])
  self.assertNotIn('source_frame_unchanged',changed)
  self.assertEqual(changed['raster_source_binding']['kind'],'private_c_order_uint8_snapshot')
  self.assertTrue(changed['raster_source_binding']['snapshot_immutable_during_observation'])
  self.assertFalse(changed['raster_source_binding']['caller_mutable_array_immutability_asserted'])

 def test_first_callback_also_sees_only_a_copied_frame(self):
  pixels=np.full((600,900),255,np.uint8)
  digest=hashlib.sha256(memoryview(pixels)).hexdigest()
  p=geometry.Page('a'*64,1,digest,900,600,300,0)
  calls=0
  def mutate_first():
   nonlocal calls
   calls+=1
   if calls==1:pixels[:]=0
  result=geometry.observe_raster(pixels,p,operation_deadline=time.monotonic()+3,check=mutate_first)
  self.assertEqual(result['strokes'],[]);self.assertTrue(np.all(pixels==0))
  self.assertNotIn('source_frame_unchanged',result)
  self.assertEqual(result['page']['raster_sha256'],digest)

 def test_invalid_raw_shape_refuses_before_callback(self):
  p=geometry.Page('a'*64,1,'b'*64,900,600,300,0)
  callback=mock.Mock()
  with self.assertRaisesRegex(geometry.GeometryProblem,'native_raster_bound'):
   geometry.observe_raster(np.empty((600,900,4),np.uint8),p,operation_deadline=time.monotonic()+3,check=callback)
  callback.assert_not_called()
