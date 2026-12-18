"""Bounded source-mask orientation proposals; no source warp or adoption.

Two measured families are separately refined and checked in full-span regions.
The candidate model allows at most0.5deg H/V divergence, not arbitrary perspective.
All source lines/corners still require unchanged native-pixel validation.
"""
import math
import numpy as np
from PIL import Image
MAX_PIXELS=25_000_000
MAX_AXIS=20_000
MAX_PREVIEW_PIXELS=250_000
MAX_SCORE_PIXEL_WORK=25_000_000
MAX_SKEW_DEGREES=2.0
MAX_REGIONAL_RESIDUAL=0.15
MAX_CORRECTED_PREVIEW_RESIDUAL=0.15
MAX_FAMILY_SHEAR=0.5
class PreviewProblem(ValueError):pass
class Work:
 def __init__(self,check):self.check=check;self.total=0;self.categories={}
 def charge(self,kind,count):
  count=int(count);self.total+=count;self.categories[kind]=self.categories.get(kind,0)+count
  if self.total>MAX_SCORE_PIXEL_WORK:raise PreviewProblem('preview_work_bound')
  self.check()
def _planned_bound(height,width,h,w):
 # Full search<=33P; top+bottom<=25P; left+right<=25P; two residuals<=14P.
 # Pool/crops/two corrected constructions<=5P. Histograms<=122(h+w).
 return height*width+height*w+102*h*w+123*(h+w)+42
def _shape(height,width,work):
 scale=min(1.,math.sqrt(MAX_PREVIEW_PIXELS/(height*width)))
 def dims(s):return max(1,int(height*s)),max(1,int(width*s))
 h,w=dims(scale);adjusted=False
 if _planned_bound(height,width,h,w)>MAX_SCORE_PIXEL_WORK:
  low=0.;high=scale;adjusted=True
  for _ in range(40):
   work.charge('dimension_plan_steps',1);s=(low+high)/2;mh,mw=dims(s)
   if _planned_bound(height,width,mh,mw)<=MAX_SCORE_PIXEL_WORK:low=s
   else:high=s
  h,w=dims(low)
 if _planned_bound(height,width,h,w)>MAX_SCORE_PIXEL_WORK:raise PreviewProblem('preview_work_bound')
 return h,w,adjusted
def preserved_preview(dark,work):
 height,width=dark.shape;h,w,adjusted=_shape(height,width,work)
 xs=np.arange(w,dtype=np.int64)*width//w;ys=np.arange(h,dtype=np.int64)*height//h
 work.charge('bin_edge_entries',w+h+2);work.charge('native_OR_reduction_source_pixels',height*width)
 by_x=np.logical_or.reduceat(dark,xs,axis=1);work.charge('native_OR_reduction_intermediate_pixels',height*w)
 pool=np.logical_or.reduceat(by_x,ys,axis=0);work.charge('preview_image_construction_pixels',h*w)
 return Image.fromarray(np.where(pool,0,255).astype(np.uint8)),{'size':[w,h],'scale_axes':[w/width,h/height],
  'area_budget_adjusted':adjusted,'max_preview_pixels':MAX_PREVIEW_PIXELS,'planned_work_upper_bound':_planned_bound(height,width,h,w),
  'aggregation':'ANY already observed native monochrome ink in each complete nonoverlapping floor-partition bin',
  'native_line_continuity_proven':False,'new_interpolated_native_pixels':False}
def _stripe_count(counts,span):
 return int(np.count_nonzero(np.diff(np.r_[False,counts>=max(20,span*.4),False])))//2
def _scores(part,angle,work):
 work.charge('rotated_preview_scoring_pixels',part.width*part.height)
 with part.rotate(angle,Image.Resampling.NEAREST,expand=False,fillcolor=255)as im:
  mask=np.asarray(im)==0;rows=mask.sum(axis=1,dtype=np.int64);cols=mask.sum(axis=0,dtype=np.int64)
 work.charge('score_histogram_bins',len(rows)+len(cols))
 return {'angle':float(angle),'h_score':float(np.dot(rows,rows)),'v_score':float(np.dot(cols,cols)),
  'h_stripes':_stripe_count(rows,part.width),'v_stripes':_stripe_count(cols,part.height)}
def _best(rows,key):return max(rows,key=lambda r:(r[key],-abs(r['angle']),-r['angle']))
def _bracket(row,key,rows):
 left=[r for r in rows if 0<round(row['angle']-r['angle'],6)<=.05]
 right=[r for r in rows if 0<round(r['angle']-row['angle'],6)<=.05]
 a=max(left,key=lambda r:r['angle'])if left else None;b=min(right,key=lambda r:r['angle'])if right else None
 return {'lower_angle':None if a is None else a['angle'],'upper_angle':None if b is None else b['angle'],
  'peak_not_below_neighbours':a is not None and b is not None and row[key]>=max(a[key],b[key])}
def _search(part,work,axes):
 cache={}
 def score(a):
  a=round(float(a),6)
  if a not in cache:cache[a]=_scores(part,a,work)
  return cache[a]
 coarse=[score(n/4)for n in range(-8,9)];centres={};fine={}
 for axis in axes:
  centres[axis]=_best(coarse,axis+'_score')['angle']
  fine[axis]=[round(centres[axis]+n/20,6)for n in range(-4,5)if abs(centres[axis]+n/20)<=MAX_SKEW_DEGREES]
  for a in fine[axis]:score(a)
 rows=list(cache.values());chosen={};brackets={};reasons=[]
 for axis in axes:
  key=axis+'_score';peak=_best(rows,key);other=[r[key]for r in rows if abs(r['angle']-peak['angle'])>=.2]
  ratio=None if not other or max(other)==0 else peak[key]/max(other)
  chosen[axis]={**peak,'peak_ratio':ratio};brackets[axis]=_bracket(peak,key,rows)
  if not brackets[axis]['peak_not_below_neighbours']:reasons.append('local_'+axis+'_angle_peak_not_interior')
 return {'chosen':chosen,'coarse_centres':centres,'fine_angles':fine,'local_peak_brackets':brackets,
  'angles_evaluated':sorted(cache),'refusals':reasons}
def propose_from_mask(dark,*,check=lambda:None):
 if(type(dark)is not np.ndarray or dark.dtype!=np.bool_ or dark.ndim!=2 or min(dark.shape)<=0
    or dark.size>MAX_PIXELS or max(dark.shape)>MAX_AXIS):raise PreviewProblem('native_mask_bound')
 work=Work(check);image,partition=preserved_preview(dark,work)
 if min(image.size)<4:image.close();raise PreviewProblem('insufficient_preview_axes')
 try:
  witnesses={'full':_search(image,work,('h','v'))}
  work.charge('region_crop_pixels',2*image.width*image.height)
  bounds={'top':(0,0,image.width,image.height//2),'bottom':(0,image.height//2,image.width,image.height),
   'left':(0,0,image.width//2,image.height),'right':(image.width//2,0,image.width,image.height)}
  for name,box in bounds.items():
   with image.crop(box)as region:witnesses[name]=_search(region,work,('h',)if name in('top','bottom')else('v',))
  reasons=[s for r in witnesses.values()for s in r['refusals']]
  chosen=witnesses['full']['chosen'];angles={a:chosen[a]['angle']for a in('h','v')}
  rigid=abs(angles['h']-angles['v'])<=MAX_REGIONAL_RESIDUAL
  profile_angles={'h':angles['h'],'v':angles['h']if rigid else angles['v']}
  if abs(angles['h']-angles['v'])>MAX_FAMILY_SHEAR:reasons.append('family_shear_outside_candidate_model')
  if rigid and chosen['h']['v_stripes']<2:reasons.append('insufficient_rigid_V_rules_at_H_peak')
  residual={}
  for axis,regions,minimum in(('h',('top','bottom'),3),('v',('left','right'),2)):
   peak=chosen[axis];angle=peak['angle'];key=axis+'_score'
   if abs(angle)>=MAX_SKEW_DEGREES:reasons.append('skew_at_search_boundary')
   if peak[key]<=0:reasons.append('no_'+axis+'_dark_line_signal')
   if peak[axis+'_stripes']<minimum:reasons.append('insufficient_'+axis+'_independent_long_rules')
   if angle!=0 and(peak['peak_ratio']is None or peak['peak_ratio']<1.02):reasons.append('ambiguous_'+axis+'_projection_peak')
   for name in regions:
    local=witnesses[name]['chosen'][axis]
    if abs(local['angle'])>=MAX_SKEW_DEGREES:reasons.append('skew_at_search_boundary')
    if abs(local['angle']-angle)>MAX_REGIONAL_RESIDUAL:reasons.append('regional_'+axis+'_skew_disagreement')
    if local[axis+'_stripes']<2:reasons.append('insufficient_'+axis+'_regional_long_rules')
   work.charge('corrected_preview_construction_pixels',image.width*image.height)
   with image.rotate(profile_angles[axis],Image.Resampling.NEAREST,expand=False,fillcolor=255)as im:
    rows=[_scores(im,n/20,work)for n in range(-3,4)]
   residual[axis]=_best(rows,key)['angle']
   if abs(residual[axis])>=MAX_CORRECTED_PREVIEW_RESIDUAL:reasons.append('corrected_'+axis+'_preview_residual_too_large')
  reasons=list(dict.fromkeys(reasons))
  return {'schema':'separate-affine-family-preview-v1','status':'unaccepted_family_angles_candidate'if not reasons else'refused_ambiguous_geometry',
   'family_degrees':profile_angles if not reasons else None,'measured_family_peaks':angles,'orientation_witnesses':witnesses,
   'hypothesis_kind':'rigid_rotation'if rigid else'bounded_two_family_shear',
   'rigid_candidate_requirements':'measured H/V consensus<=0.15deg, Vlongrules at Hpeak>=2, both family residuals at Hangle<0.15deg; native across-family range<=0.15deg',
   'family_residual_degrees':residual,'candidate_model':'two globally coherent linear source families; no source transformation',
   'family_shear_candidate_limit_degrees':MAX_FAMILY_SHEAR,'single_rigid_rotation_asserted':False,
   'separate_objectives_share_mask':True,'statistically_independent_observations':False,'full_resolution_residual_still_unverified':True,
   'preview_partition':partition,'preview_scale':min(partition['scale_axes']),'preview_pixels':image.width*image.height,
   'charged_preview_pixel_work':work.total,'charged_work_by_category':work.categories,'max_preview_work':MAX_SCORE_PIXEL_WORK,
   'reasons':reasons,'calculation_eligible':False,'quality_pass':False,'native_rule_continuity_inferred':False,'full_raster_transformed':False}
 finally:image.close()
