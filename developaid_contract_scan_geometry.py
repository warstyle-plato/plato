"""Bounded native-pixel rule observations for the contract scan producer.

The producer supplies a source-bound PNG or uint8 raster in memory. Projection
only proposes rules; source-pixel fits, contiguous support and corner witnesses
remain mandatory. This module performs no file, PDF, OCR, model, cache or network
I/O and assigns no text or financial meaning. Call it inside the existing bounded
background worker (2 GiB address space); it does not change process limits.
"""
from __future__ import annotations
import hashlib,io,json,math,re,time
from dataclasses import asdict,dataclass

import numpy as np
from PIL import Image,UnidentifiedImageError
import developaid_contract_scan_geometry_preview as preview

VERSION='native-source-geometry-v3'
MAX_PIXELS=25_000_000
MAX_AXIS=20_000
MAX_PNG_BYTES=16*1024**2
MAX_OUTPUT_BYTES=16*1024**2
MAX_RULES=512
MAX_CELLS=10_000
MAX_WORK=2_000_000
PAGE_SECONDS=30.0
OPERATION_SECONDS=30.0
ANGLE_RESIDUAL=0.15
ANCHOR_STEP=16
ANCHOR_RADIUS=6
SUPPORT_RADIUS=1
MAX_FIT_RMS=0.75
MAX_FIT_ABSOLUTE=2.0
MIN_SUPPORT_FRACTION=0.80
MIN_ANCHOR_CONSENSUS=0.90

class GeometryProblem(ValueError):pass

@dataclass(frozen=True)
class Page:
    """Exact source-file page and unchanged renderer-frame coordinates.

    ``page`` is one-based within this source PDF. A filename cannot establish a
    global folio. ``raster_sha256`` hashes the supplied PNG bytes or, for
    observe_raster, the C-order uint8 pixel bytes (encoding is recorded in output).
    OCR engine/model identity belongs to the separate word observation.
    """
    source_sha256: str
    page: int
    raster_sha256: str
    width: int
    height: int
    dpi: int
    rotation: int
    geometry_version: str = VERSION
    global_original_page: None = None

    def __post_init__(self):
        for value in (self.source_sha256, self.raster_sha256):
            if type(value) is not str or re.fullmatch(r'[0-9a-f]{64}', value) is None:
                raise GeometryProblem('source_digest')
        for value, low, high in ((self.page, 1, 300), (self.width, 1, MAX_AXIS),
                                 (self.height, 1, MAX_AXIS), (self.dpi, 72, 300)):
            if type(value) is not int or not low <= value <= high:
                raise GeometryProblem('page_integer_bound')
        if self.width * self.height > MAX_PIXELS:
            raise GeometryProblem('raster_pixel_bound')
        if type(self.rotation) is not int or self.rotation not in (0, 90, 180, 270):
            raise GeometryProblem('rotation')
        if type(self.geometry_version) is not str or self.geometry_version != VERSION:
            raise GeometryProblem('geometry_version')
        if self.global_original_page is not None:
            raise GeometryProblem('unverified_global_page')


@dataclass(frozen=True)
class RasterStroke:
    family:str
    hypothesis:int
    slope:float
    intercept:float
    first:int
    stop:int
    endpoints:tuple[tuple[float,float],tuple[float,float]]
    observed_samples:int
    support_distance_rms:float
    support_distance_max:float
    fit_anchor_rms:float
    fit_anchor_max:float
    anchor_samples:int
    rejected_anchor_samples:int
    line_angle_degrees:float

def _runs(mask):
    edges=np.flatnonzero(np.diff(np.r_[False,mask,False]))
    return [(int(a),int(b)) for a,b in zip(edges[::2],edges[1::2])]

def _checked_quad(quad,dark,budget):
    budget.charge(4)
    for i,(x,y) in enumerate(quad):
        if not (0<=x<dark.shape[1] and 0<=y<dark.shape[0]):
            raise GeometryProblem('native_quad_outside_frame')
        b,c=quad[(i+1)%4],quad[(i+2)%4]
        if (b[0]-x)*(c[1]-b[1])-(b[1]-y)*(c[0]-b[0])<=0:
            raise GeometryProblem('ambiguous_crossing_families')

class Budget:
    def __init__(self,deadline):self.until=deadline;self.work=0;self.phase='native_unspecified'
    def check(self):
        if time.monotonic()>=self.until:raise GeometryProblem('page_or_operation_deadline')
    def charge(self,count):
        self.work+=int(count)
        if self.work>MAX_WORK:
            error=GeometryProblem('geometry_work_bound');error.native_work=self.work;error.native_phase=self.phase
            raise error
        self.check()

def _profiles(dark,family_angles,budget):
    """Bounded native-coordinate hypotheses, never complete source-line proof.

    At most64 source columns propose H offsets; at most64 rows propose V
    offsets. Every inspected mask position and projected hit is charged. The
    unchanged native fitter subsequently checks all selected-rule pixels.
    """
    height,width=dark.shape;extent=width+height+2
    rh,rv=(math.radians(family_angles[a])for a in('h','v'));ch,sh=math.cos(rh),math.sin(rh);cv,sv=math.cos(rv),math.sin(rv)
    def positions(length):
        n=min(64,length)
        return np.array([0],dtype=np.int64)if n==1 else np.arange(n,dtype=np.int64)*(length-1)//(n-1)
    candidates=[]
    for family,primary,span,c in (('h',positions(width),width,ch),('v',positions(height),height,cv)):
        profile=np.zeros(2*extent+1,dtype=np.int64)
        for at in primary:
            row=dark[:,at]if family=='h'else dark[at,:]
            budget.charge(len(row))
            secondary=np.flatnonzero(row);budget.charge(len(secondary))
            offset=np.rint(-sh*at+ch*secondary)if family=='h'else np.rint(cv*secondary+sv*at)
            np.add.at(profile,offset.astype(np.int64)+extent,1)
        budget.charge(3*len(profile))
        smooth=(profile+np.r_[0,profile[:-1]]+np.r_[profile[1:],0])/3
        # Same1/12 span fraction in sample-observation units. These offsets are
        # hypotheses only; all native anchor/support/corner tolerances unchanged.
        maxima=(smooth>=max(3,len(primary)//12))&(smooth>=np.r_[0,smooth[:-1]])&(smooth>=np.r_[smooth[1:],0])
        for start,stop in _runs(maxima):
            weights=smooth[start:stop];offsets=np.arange(start,stop,dtype=float)-extent
            position=float(np.dot(offsets,weights)/weights.sum())
            origin=position/c;slope=math.tan(rh)if family=='h'else-math.tan(rv)
            # Cheap proposal-only sparse witness screen: text histogram lobes
            # may be numerous. Never spend a full rule fit on an offset with
            # sparse source ink between its first and last observed samples.
            found,measured=_sample(dark,family,primary,slope*primary+origin,ANCHOR_RADIUS,budget)
            x=primary[found].astype(float);y=measured[found].astype(float)
            if len(x)<3 or x[-1]-x[0]<max(24,span//12):continue
            # Proposal-only robust sparse fit. Its own work is charged; the
            # independent dense native anchor fit still remains mandatory.
            budget.charge(3*len(x));half=len(x)//2
            fitted=float(np.median((y[-half:]-y[:half])/(x[-half:]-x[:half])))
            centre=float(np.median(y-fitted*x));keep=np.abs(y-(fitted*x+centre))<=MAX_FIT_ABSOLUTE
            if np.count_nonzero(keep)<max(3,MIN_ANCHOR_CONSENSUS*len(x)):continue
            x,y=x[keep],y[keep];mx,my=float(x.mean()),float(y.mean());var=float(np.dot(x-mx,x-mx))
            if var<=0:continue
            fitted=float(np.dot(x-mx,y-my)/var);origin=my-fitted*mx;residual=y-(fitted*x+origin)
            if(abs(math.degrees(math.atan(fitted))-math.degrees(math.atan(slope)))>ANGLE_RESIDUAL
                    or float(np.sqrt(np.mean(residual**2)))>MAX_FIT_RMS or float(np.max(np.abs(residual)))>MAX_FIT_ABSOLUTE):continue
            found,_=_sample(dark,family,primary,fitted*primary+origin,SUPPORT_RADIUS,budget)
            hits=np.flatnonzero(found)
            if len(hits)<3 or primary[hits[-1]]-primary[hits[0]]<max(24,span//12):continue
            density=float(np.count_nonzero(found[hits[0]:hits[-1]+1]))/int(hits[-1]-hits[0]+1)
            if density>=MIN_SUPPORT_FRACTION:
                candidates.append((family,origin,fitted,None))
            else:
                # A remote coincident glyph must not erase a separate long
                # divider. Each maximal sparse run proposes its OWN native
                # window; it is not a rule until the unchanged dense fit and
                # contiguous source support succeed inside that window.
                budget.charge(len(found))
                for first,last in _runs(found):
                    budget.charge(1)
                    if last-first<3 or primary[last-1]-primary[first]<max(24,span//12):continue
                    window=[int(primary[max(0,first-1)]),int(primary[min(len(primary)-1,last)])+1]
                    candidates.append((family,origin,fitted,{
                        'primary_interval':window,'sparse_support_interval':[int(primary[first]),int(primary[last-1])+1],
                        'rejected_global_support_density':density}))
                    if len(candidates)>MAX_RULES:raise GeometryProblem('rule_bound')
            if len(candidates)>MAX_RULES:raise GeometryProblem('rule_bound')
    return candidates,{'h':math.tan(rh),'v':-math.tan(rv)}

def _sample(dark,family,primary,prediction,radius,budget):
    """Nearest ink within the exact floating secondary-axis radius; lower ties.

    Per-position candidate order follows distance to the fitted float, rather
    than the offset sign around a rounded coordinate. No pixel beyond radius
    may support an anchor or stroke, even if it is near the rounded position.
    """
    height,width=dark.shape
    primary=np.asarray(primary,dtype=np.int64)
    prediction=np.asarray(prediction,dtype=float)
    floor=np.floor(prediction).astype(np.int64);fraction=prediction-floor
    nearest=floor+(fraction>0.5)
    direction=np.where((fraction>0)&(fraction<=0.5),1,-1)
    measured=np.zeros(len(primary),dtype=np.int64);found=np.zeros(len(primary),dtype=bool)
    for distance in range(radius+1):
        for side in ((0,) if distance==0 else (1,-1)):
            remaining=np.flatnonzero(~found)
            if not len(remaining):return found,measured
            perp=nearest[remaining]+side*distance*direction[remaining]
            x,y=(primary[remaining],perp) if family=='h' else (perp,primary[remaining])
            budget.charge(len(remaining))
            inside=(x>=0)&(x<width)&(y>=0)&(y<height)&(np.abs(perp-prediction[remaining])<=radius)
            active=remaining[inside]
            hit=dark[y[inside],x[inside]]
            matched=active[hit];found[matched]=True;measured[matched]=perp[inside][hit]
    return found,measured


def _connected_runs(supported,pixels,budget):
    """Unbroken 8-connected chains of selected original source pixels only.

    Consecutive primary positions differ by one. A secondary-coordinate jump
    above one therefore breaks the selected source chain, even if every primary
    position has some ink inside the fitted corridor. No missing path is filled.
    """
    result=[]
    for start,stop in _runs(supported):
        budget.charge(stop-start)
        cuts=np.flatnonzero(np.abs(np.diff(pixels[start:stop]))>1)+start+1
        ends=[start,*map(int,cuts),stop]
        result.extend(zip(ends[:-1],ends[1:]))
    return result

def _final_consensus(primary, secondary, length, slope, budget, evidence):
    """Monotone same-2px refit; the 90% denominator is always original N.

    Only absolute-distance violations are removed. Stable but noisy/RMS-failing
    sets are refused, never trimmed until they pass. Each nonterminal fit drops
    at least one point, hence at most K-ceil(.9*N)+1 fits. Original anchors and
    every excluded identity remain in evidence as unknown source observations.
    """
    n=len(primary)
    required=max(8,math.ceil(MIN_ANCHOR_CONSENSUS*n))
    evidence.update(original_anchor_count=n,required_original_consensus=required,
                    source_anchors_primary_secondary=[],excluded_anchor_indices=[],
                    exclusion_stages=[],fits=[],excluded_anchors_are_unknown=True)
    if (len(secondary)!=n or n>(MAX_AXIS+ANCHOR_STEP-1)//ANCHOR_STEP+1
            or not np.isfinite(primary).all() or not np.isfinite(secondary).all()
            or not(np.diff(primary)>0).all()):
        return None,'insufficient_native_anchors'
    evidence['source_anchors_primary_secondary']=np.column_stack((primary,secondary)).tolist()
    if n<8 or primary[-1]-primary[0]<max(24,length//12):return None,'insufficient_native_anchors'
    budget.charge(3*n)
    half=n//2
    robust=float(np.median((secondary[-half:]-secondary[:half])/(primary[-half:]-primary[:half])))
    robust_origin=float(np.median(secondary-robust*primary))
    keep=np.abs(secondary-(robust*primary+robust_origin))<=MAX_FIT_ABSOLUTE
    excluded=np.flatnonzero(~keep).tolist()
    evidence['excluded_anchor_indices'].extend(excluded)
    evidence['exclusion_stages'].extend(['initial_robust_consensus']*len(excluded))
    if np.count_nonzero(keep)<required:return None,'insufficient_native_consensus'
    iteration_bound=int(np.count_nonzero(keep))-required+1
    evidence['fit_iteration_bound']=iteration_bound
    for iteration in range(iteration_bound):
        x,y=primary[keep],secondary[keep]
        if x[-1]-x[0]<max(24,length//12):return None,'insufficient_final_anchor_span'
        budget.charge(3*len(x))
        mx,my=float(x.mean()),float(y.mean());variance=float(np.dot(x-mx,x-mx))
        if variance<=0:return None,'degenerate_native_fit'
        fitted=float(np.dot(x-mx,y-my)/variance);origin=my-fitted*mx
        residual=y-(fitted*x+origin)
        rms=float(np.sqrt(np.mean(residual**2)));maximum=float(np.max(np.abs(residual)))
        expected=math.degrees(math.atan(slope));actual=math.degrees(math.atan(fitted))
        bad=np.abs(residual)>MAX_FIT_ABSOLUTE
        dropped=np.flatnonzero(keep)[bad].tolist()
        evidence['fits'].append({'count':len(x),'RMS':rms,'max':maximum,
                                 'new_excluded_anchor_indices':dropped})
        if abs(expected-actual)>ANGLE_RESIDUAL:return None,'full_resolution_angle_residual'
        if not dropped:
            if rms>MAX_FIT_RMS:return None,'full_resolution_fit_residual'
            evidence['retained_anchor_count']=len(x)
            evidence['excluded_anchors_are_unknown']=True
            return (fitted,origin,rms,maximum,n,n-len(x),actual),None
        keep[dropped]=False
        evidence['excluded_anchor_indices'].extend(dropped)
        evidence['exclusion_stages'].extend(['outside_final_fit_2px_consensus']*len(dropped))
        if np.count_nonzero(keep)<required:
            return None,'insufficient_final_consensus_original_denominator'
    return None,'final_consensus_not_stable_within_bound'


def _fit_and_support(dark,family,intercept,slope,hypothesis,budget,*,evidence=None,seed_slope=None,primary_span=None):
    length=dark.shape[1] if family=='h' else dark.shape[0]
    first,stop=(0,length) if primary_span is None else primary_span
    if not(type(first) is int and type(stop) is int and 0<=first<stop<=length):
        raise GeometryProblem('native_hypothesis_span')
    anchor=np.unique(np.r_[first,np.arange(((first+ANCHOR_STEP-1)//ANCHOR_STEP)*ANCHOR_STEP,stop,ANCHOR_STEP),stop-1]).astype(np.int64)
    # Sampling uses the matched local proposal; the original global family
    # reference remains `slope` for the unchanged final-consensus angle gate.
    sample_slope=slope if seed_slope is None else seed_slope
    found,measured=_sample(dark,family,anchor,sample_slope*anchor+intercept,ANCHOR_RADIUS,budget)
    x=anchor[found].astype(float);y=measured[found].astype(float)
    evidence={} if evidence is None else evidence
    fit,reason=_final_consensus(x,y,length,slope,budget,evidence)
    if reason:return [],reason
    fitted,origin,fit_rms,fit_max,anchor_samples,rejected,actual=fit
    primary=np.arange(first,stop,dtype=np.int64)
    predicted=fitted*primary+origin
    supported,pixels=_sample(dark,family,primary,predicted,SUPPORT_RADIUS,budget)
    ranges=_connected_runs(supported,pixels,budget)
    if not ranges:return [],'no_native_pixel_support'
    first,last=ranges[0][0],ranges[-1][1]
    coverage=int(np.count_nonzero(supported[first:last]))/(last-first)
    if coverage<MIN_SUPPORT_FRACTION:return [],'fragmented_ink_not_a_rule'
    result=[]
    # Each retained interval has one selected original pixel at every primary
    # position, and adjacent selected pixels are 8-connected. This is measured
    # raster support, not proof of complete physical or semantic line topology.
    for start,stop in ranges:
        if stop-start<max(24,length//12):continue
        dist=pixels[start:stop]-(fitted*primary[start:stop]+origin)
        begin,end=int(primary[start]),int(primary[stop-1])+1
        ends=((float(begin),fitted*begin+origin),(float(end-1),fitted*(end-1)+origin))
        if family=='v':ends=tuple((y,x) for x,y in ends)
        result.append(RasterStroke(family,hypothesis,fitted,origin,begin,end,ends,stop-start,
            float(np.sqrt(np.mean(dist**2))),float(np.max(np.abs(dist))),fit_rms,fit_max,anchor_samples,rejected,
            actual if family=='h' else -actual))
    return result,None if result else 'no_long_contiguous_supported_stroke'

def _intersection(h,v,dark,budget):
    budget.charge(1);denominator=1-h.slope*v.slope
    if abs(denominator)<0.5:return None
    x=(v.slope*h.intercept+v.intercept)/denominator;y=h.slope*x+h.intercept
    # The rounded equation centre need not be inside both runs: a different
    # pixel in the SAME existing3x3 can be the measured common endpoint. Only
    # the actual witness below must satisfy both ORIGINAL native intervals.
    # Equations crossing is insufficient. A real unchanged source-mask pixel
    # must lie in both independently measured support corridors at this corner.
    for dy in (0,1,-1):
        for dx in (0,1,-1):
            xx,yy=round(x)+dx,round(y)+dy;budget.charge(1)
            if (0<=xx<dark.shape[1] and 0<=yy<dark.shape[0] and dark[yy,xx]
                    and h.first<=xx<h.stop and v.first<=yy<v.stop
                    and abs(yy-(h.slope*xx+h.intercept))<=SUPPORT_RADIUS
                    and abs(xx-(v.slope*yy+v.intercept))<=SUPPORT_RADIUS):
                return {'native_intersection':[x,y],'shared_source_pixel':[xx,yy]}
    return None

def _interiors_overlap(a,b,budget):
    """Convex-quad SAT: touching source boundaries do not duplicate interiors."""
    budget.charge(64)
    for quad in (a,b):
        for i,p in enumerate(quad):
            q=quad[(i+1)%4];nx,ny=-(q[1]-p[1]),q[0]-p[0];norm=math.hypot(nx,ny)
            if norm==0:raise GeometryProblem('ambiguous_closed_subsets')
            nx,ny=nx/norm,ny/norm
            pa=[(x-p[0])*nx+(y-p[1])*ny for x,y in a]
            pb=[(x-p[0])*nx+(y-p[1])*ny for x,y in b]
            # Numerical roundoff only:1e-9 of a source pixel, not a support gap.
            if max(pa)<=min(pb)+1e-9 or max(pb)<=min(pa)+1e-9:return False
    return True

def _closed_subsets(hi,vi,edges,strokes,dark,budget):
    """Fallback enclosures from measured corners, never missing-edge fill.

    Adjacent source-column strips cannot overlap. Equal-height neighboring
    strips merge only with the same actual top/bottom/source boundary strokes.
    Require a closed >=2x2-cell body core before retaining ragged extensions;
    two open combs are not promoted to a table by their lower closed sliver.
    """
    budget.charge(len(hi)+len(vi))
    if len({strokes[i].hypothesis for i in hi})<3:return []
    columns={}
    for i in vi:columns.setdefault(strokes[i].hypothesis,[]).append(i)
    columns=sorted(columns.values(),key=lambda ids:strokes[ids[0]].intercept)
    if len(columns)<3:return []
    budget.charge(len(edges));hit={(h,v):point for h,v,point in edges};strips=[]
    for column in range(len(columns)-1):
        for left in columns[column]:
            for right in columns[column+1]:
                budget.charge(2*len(hi))
                common=[h for h in hi if(h,left)in hit and(h,right)in hit]
                if len({strokes[h].hypothesis for h in common})<2:continue
                top,bottom=common[0],common[-1]
                corners=[hit[pair]for pair in((top,left),(top,right),(bottom,right),(bottom,left))]
                _checked_quad([p['native_intersection']for p in corners],dark,budget)
                strips.append({'top':top,'bottom':bottom,'columns':[column,column+1],'vs':[left,right]})
                if len(strips)>MAX_CELLS:raise GeometryProblem('closed_subset_bound')
    # Same-column strip interiors must not overlap. Overlap is ambiguity, not
    # an invitation to select or duplicate a source cell.
    budget.charge(3*len(strips));ordered=sorted(strips,key=lambda x:(x['columns'][0],strokes[x['top']].intercept))
    for a,b in zip(ordered,ordered[1:]):
        if a['columns'][0]==b['columns'][0] and strokes[a['bottom']].intercept>strokes[b['top']].intercept:
            raise GeometryProblem('ambiguous_closed_subsets')
    groups={}
    for strip in ordered:groups.setdefault((strip['top'],strip['bottom']),[]).append(strip)
    merged=[]
    for rows in groups.values():
        current=None
        for strip in rows:
            budget.charge(1)
            if current is not None and current['columns'][-1]==strip['columns'][0] and current['vs'][-1]==strip['vs'][0]:
                current['columns'][-1]=strip['columns'][-1];current['vs'].extend(strip['vs'][1:])
            else:
                current={k:list(v)if isinstance(v,list)else v for k,v in strip.items()};merged.append(current)
    result=[];body=False
    for rectangle in merged:
        top,bottom=rectangle['top'],rectangle['bottom'];vs=rectangle['vs'];left,right=vs[0],vs[-1]
        budget.charge(len(hi))
        hs=[i for i in hi if strokes[top].intercept<=strokes[i].intercept<=strokes[bottom].intercept]
        corners=[hit[pair]for pair in((top,left),(top,right),(bottom,right),(bottom,left))]
        _checked_quad([p['native_intersection']for p in corners],dark,budget)
        budget.charge(len(hs)+len(vs)+len(edges));ids=set(hs+vs)
        local_edges=[[h,v,p]for h,v,p in edges if h in ids and v in ids]
        certificate=None
        if len(vs)>=3:
            for middle in hs:
                budget.charge(len(vs))
                if strokes[middle].hypothesis in(strokes[top].hypothesis,strokes[bottom].hypothesis):continue
                if(middle,left)not in hit or(middle,right)not in hit:continue
                inside=[v for v in vs[1:-1]if(middle,v)in hit]
                if not inside:continue
                core_h=[top,middle,bottom];core_v=[left,inside[0],right]
                pixels=[hit[(h,v)]['shared_source_pixel']for h in core_h for v in core_v];budget.charge(9)
                if len({tuple(p)for p in pixels})!=9:continue
                certificate={'horizontal_indices':core_h,'vertical_indices':core_v,'shared_source_pixel_witnesses':pixels}
                break
        core=certificate is not None
        body=body or core
        result.append({'stroke_indices':sorted(ids),'horizontal_indices':hs,'vertical_indices':vs,
            'native_pixel_outline':[p['native_intersection']for p in corners],
            'outline_shared_source_pixels':[p['shared_source_pixel']for p in corners],
            'supported_intersections':local_edges,'closure_origin':'measured_closed_subset',
            'closed_body_core_at_least_2x2_cells':core,'body_grid_source_certificate':certificate})
    if not body:return []
    for i,region in enumerate(result):
        for previous in result[:i]:
            if _interiors_overlap(region['native_pixel_outline'],previous['native_pixel_outline'],budget):
                raise GeometryProblem('ambiguous_closed_subsets')
    return result

def _components(strokes,dark,budget,*,junctions=None):
    parent=list(range(len(strokes)));edges=[]
    def root(i):
        while parent[i]!=i:parent[i]=parent[parent[i]];i=parent[i]
        return i
    hs=[i for i,s in enumerate(strokes) if s.family=='h'];vs=[i for i,s in enumerate(strokes) if s.family=='v']
    for hi in hs:
        for vi in vs:
            hit=_intersection(strokes[hi],strokes[vi],dark,budget)
            if hit is not None:parent[root(hi)]=root(vi);edges.append((hi,vi,hit))
    if junctions is not None:junctions.extend(edges)
    groups={}
    for hi,vi,point in edges:
        group=groups.setdefault(root(hi),{'indices':set(),'intersections':[]})
        group['indices'].update((hi,vi));group['intersections'].append((hi,vi,point))
    result=[]
    for group in groups.values():
        hi=sorted((i for i in group['indices'] if strokes[i].family=='h'),key=lambda i:strokes[i].intercept)
        vi=sorted((i for i in group['indices'] if strokes[i].family=='v'),key=lambda i:strokes[i].intercept)
        if len({strokes[i].hypothesis for i in hi})<2 or len({strokes[i].hypothesis for i in vi})<2:continue
        # A mere crossing/two open combs are insufficient: require four measured
        # corners of the outer strokes, not an inferred missing enclosure.
        corners=[_intersection(strokes[h],strokes[v],dark,budget) for h,v in ((hi[0],vi[0]),(hi[0],vi[-1]),(hi[-1],vi[-1]),(hi[-1],vi[0]))]
        if any(point is None for point in corners):
            result.extend(_closed_subsets(hi,vi,group['intersections'],strokes,dark,budget));continue
        _checked_quad([p['native_intersection'] for p in corners],dark,budget)
        result.append({'stroke_indices':sorted(group['indices']),'horizontal_indices':hi,'vertical_indices':vi,
            'native_pixel_outline':[p['native_intersection'] for p in corners],
            'outline_shared_source_pixels':[p['shared_source_pixel'] for p in corners],
            'supported_intersections':[[h,v,p] for h,v,p in group['intersections']],
            'closure_origin':'measured_outer_corners','closed_body_core_at_least_2x2_cells':False,
            'body_grid_source_certificate':None})
    return result

def _source_enclosures(strokes,junctions,cells,dark,budget):
    """Four-border source topology omitted by a flat adjacent-column grid.

    Only consecutive H hypotheses and consecutive COMMON witnessed V lines
    can enclose a parent. Store it separately from flat cells/WORD ownership.
    An enclosure gains no caption or merged-cell meaning. Every cited side is
    one existing contiguous pixel run; no union or missing corner is inferred.
    """
    budget.charge(len(strokes)+len(junctions)+len(cells))
    hit={(h,v):point for h,v,point in junctions};groups={}
    for i,s in enumerate(strokes):
        if s.family=='h':groups.setdefault(s.hypothesis,[]).append(i)
    rows=sorted(groups.values(),key=lambda ids:strokes[ids[0]].intercept)
    flat={tuple(c['side_stroke_indices']) for c in cells if c['four_observed_borders']}
    result=[]
    for upper,lower in zip(rows,rows[1:]):
        for top in upper:
            for bottom in lower:
                budget.charge(len(strokes));common={}
                for v,s in enumerate(strokes):
                    if s.family=='v' and (top,v) in hit and (bottom,v) in hit:
                        common.setdefault(s.hypothesis,[]).append(v)
                columns=sorted(common.values(),key=lambda ids:strokes[ids[0]].intercept)
                for lefts,rights in zip(columns,columns[1:]):
                    budget.charge(1)
                    if len(lefts)!=1 or len(rights)!=1:continue
                    left,right=lefts[0],rights[0];sides=[top,bottom,left,right]
                    if tuple(sides) in flat:continue
                    corners=[hit[p] for p in ((top,left),(top,right),(bottom,right),(bottom,left))]
                    pixels=[p['shared_source_pixel'] for p in corners]
                    if len({tuple(p) for p in pixels})!=4:continue
                    budget.charge(8)
                    spans=[(pixels[0][0],pixels[1][0]),(pixels[3][0],pixels[2][0]),
                           (pixels[0][1],pixels[3][1]),(pixels[1][1],pixels[2][1])]
                    if not all(strokes[i].first<=a<strokes[i].stop and strokes[i].first<=b<strokes[i].stop
                               for i,(a,b) in zip(sides,spans)):continue
                    quad=[p['native_intersection'] for p in corners];_checked_quad(quad,dark,budget)
                    children=[]
                    for index,cell in enumerate(cells):
                        budget.charge(1)
                        if not cell['four_observed_borders'] or cell['side_stroke_indices'][0]!=bottom:continue
                        a,b=cell['native_pixel_quad'][:2]
                        # Same actual shared H boundary and source coordinates;
                        # neither a column ordinal nor absent edge is a witness.
                        if quad[3][0]<=a[0]<b[0]<=quad[2][0]:children.append(index)
                    if len(children)<2:continue
                    result.append({'side_stroke_indices':sides,'native_pixel_quad':quad,
                        'corner_source_pixel_witnesses':corners,'attached_cell_indices':children})
                    if len(result)>MAX_CELLS:raise GeometryProblem('source_enclosure_bound')
    return result

def _cell_candidates(regions,strokes,dark,budget):
    result=[]
    for ri,region in enumerate(regions):
        # Same-hypothesis fragments cannot stand in for distinct row/column lines.
        def family(indices):
            by={}
            for index in indices:by.setdefault(strokes[index].hypothesis,[]).append(index)
            return sorted(by.values(),key=lambda ids:strokes[ids[0]].intercept)
        hs,vs=family(region['horizontal_indices']),family(region['vertical_indices'])
        if (len(hs)-1)*(len(vs)-1)>MAX_CELLS-len(result):raise GeometryProblem('cell_bound')
        def equation_hit(h,v):
            budget.charge(1);den=1-h.slope*v.slope
            if abs(den)<0.5:raise GeometryProblem('ambiguous_crossing_families')
            x=(v.slope*h.intercept+v.intercept)/den;return [x,h.slope*x+h.intercept]
        def side_candidate(ids,first,last):
            # Necessary candidate filter only: each existing3-pixel endpoint
            # search must meet the SAME source run. Never expand its interval
            # or unite fragments; multiple candidates remain ambiguous.
            budget.charge(4*len(ids));a,b=round(first),round(last)
            possible=[i for i in ids if strokes[i].first<=a+1 and a-1<strokes[i].stop
                      and strokes[i].first<=b+1 and b-1<strokes[i].stop]
            return possible[0] if len(possible)==1 else None
        for row in range(len(hs)-1):
            for column in range(len(vs)-1):
                top,bottom,left,right=hs[row],hs[row+1],vs[column],vs[column+1]
                quad=[equation_hit(strokes[h[0]],strokes[v[0]]) for h,v in ((top,left),(top,right),(bottom,right),(bottom,left))]
                _checked_quad(quad,dark,budget)
                a,b,c,d=quad
                sources=[side_candidate(top,a[0],b[0]),side_candidate(bottom,d[0],c[0]),
                         side_candidate(left,a[1],d[1]),side_candidate(right,b[1],c[1])]
                corners=[]
                if all(i is not None for i in sources):
                    ht,hb,vl,vr=sources
                    corners=[_intersection(strokes[h],strokes[v],dark,budget) for h,v in ((ht,vl),(ht,vr),(hb,vr),(hb,vl))]
                supported=len(corners)==4 and all(p is not None for p in corners)
                if supported:
                    # Prove each complete side on ONE specific contiguous
                    # source stroke using its TWO actual corner witnesses.
                    pixels=[p['shared_source_pixel'] for p in corners];budget.charge(8)
                    ends=[(pixels[0][0],pixels[1][0]),(pixels[3][0],pixels[2][0]),
                          (pixels[0][1],pixels[3][1]),(pixels[1][1],pixels[2][1])]
                    supported=all(strokes[i].first<=u<strokes[i].stop and strokes[i].first<=v<strokes[i].stop
                                  for i,(u,v) in zip(sources,ends))
                result.append({'region_index':ri,'row_slot':row,'column_slot':column,'native_pixel_quad':quad,
                    'side_stroke_indices':sources,'corner_source_pixel_witnesses':corners,
                    'four_observed_borders':supported,
                    'content':None,'merged_cell_meaning':None,'calculation_eligible':False})
    return result+_local_source_cells(regions,strokes,dark,budget,result)

def _local_source_cells(regions,strokes,dark,budget,original):
    """Supplement local H adjacency using existing positive native corners.

    A partial rule elsewhere on the page cannot split this V corridor. Skip
    only source runs proved outside its interior (including a measured endpoint
    at its boundary). Interior/open/ambiguous rules block supplementation.
    Original UNKNOWN cell observations keep their indices and values.
    """
    budget.charge(len(original));known={tuple(c['side_stroke_indices']) for c in original if c['four_observed_borders']}
    added=[]
    for ri,region in enumerate(regions):
        def family(indices):
            by={};budget.charge(len(indices))
            for i in indices:by.setdefault(strokes[i].hypothesis,[]).append(i)
            return sorted(by.values(),key=lambda ids:strokes[ids[0]].intercept)
        hs,vs=family(region['horizontal_indices']),family(region['vertical_indices'])
        points=region.get('supported_intersections',[]);budget.charge(len(points))
        hit={(h,v):point for h,v,point in points}
        def outside(h,left,right):
            budget.charge(4);s,l,r=strokes[h],strokes[left],strokes[right]
            def x_at(v):
                den=1-s.slope*v.slope
                if abs(den)<.5:raise GeometryProblem('ambiguous_crossing_families')
                return (v.slope*s.intercept+v.intercept)/den
            a,b=x_at(l),x_at(r)
            if a>=b:return False
            if s.stop-1<a-SUPPORT_RADIUS or s.first>b+SUPPORT_RADIUS:return True
            lp,rp=hit.get((h,left)),hit.get((h,right))
            return ((lp is not None and s.stop-1<=lp['shared_source_pixel'][0])
                    or (rp is not None and s.first>=rp['shared_source_pixel'][0]))
        for column,(lefts,rights) in enumerate(zip(vs,vs[1:])):
            boundaries=[]
            for row,ids in enumerate(hs):
                possible=[]
                for h in ids:
                    for left in lefts:
                        for right in rights:
                            budget.charge(1);a,b=hit.get((h,left)),hit.get((h,right))
                            if a is not None and b is not None and all(strokes[h].first<=x<strokes[h].stop
                                    for x in (a['shared_source_pixel'][0],b['shared_source_pixel'][0])):
                                possible.append((h,left,right,a,b))
                if possible:boundaries.append((row,possible[0] if len(possible)==1 else None))
            for (toprow,top),(bottomrow,bottom) in zip(boundaries,boundaries[1:]):
                budget.charge(1)
                if top is None or bottom is None or bottomrow==toprow+1 or top[1:3]!=bottom[1:3]:continue
                ht,left,right,a,b=top;hb,_,_,d,c=bottom
                if not all(outside(h,left,right) for ids in hs[toprow+1:bottomrow] for h in ids):continue
                sides=[ht,hb,left,right]
                if tuple(sides) in known:continue
                corners=[a,b,c,d];pixels=[p['shared_source_pixel'] for p in corners];budget.charge(8)
                if len({tuple(p) for p in pixels})!=4:continue
                ends=[(pixels[0][0],pixels[1][0]),(pixels[3][0],pixels[2][0]),
                      (pixels[0][1],pixels[3][1]),(pixels[1][1],pixels[2][1])]
                if not all(strokes[i].first<=u<strokes[i].stop and strokes[i].first<=v<strokes[i].stop
                           for i,(u,v) in zip(sides,ends)):continue
                quad=[p['native_intersection'] for p in corners];_checked_quad(quad,dark,budget)
                if len(original)+len(added)>=MAX_CELLS:raise GeometryProblem('cell_bound')
                added.append({'region_index':ri,'row_slot':toprow,'column_slot':column,'native_pixel_quad':quad,
                    'side_stroke_indices':sides,'corner_source_pixel_witnesses':corners,'four_observed_borders':True,
                    'content':None,'merged_cell_meaning':None,'calculation_eligible':False})
                known.add(tuple(sides))
    return added

def _budget(page, operation_deadline, check):
    began=time.monotonic()
    try:
        valid=(type(operation_deadline) in (int,float) and math.isfinite(operation_deadline)
               and operation_deadline<=began+OPERATION_SECONDS)
    except OverflowError:
        valid=False
    if not valid:raise GeometryProblem('operation_deadline_bound')
    if type(page) is not Page:raise GeometryProblem('page_context')
    budget=Budget(min(operation_deadline,began+PAGE_SECONDS))
    if check is not None:
        original_check=budget.check
        def checked():
            original_check();check()
        budget.check=checked
    budget.check()
    return budget


def _native_family_classification(family_angles, *, preview_hypothesis, budget):
    """Classify already fitted families without promoting a preview guess.

    The unchanged native per-family scatter and whole two-family envelope are
    both mandatory. A coarse rigid preview cannot require the later H and V
    measurements to form one rigid family. This function observes no pixels,
    refits no source stroke, and grants no table or financial acceptance.
    """
    budget.phase='native_family_classification';budget.check()
    if (type(family_angles) is not dict or set(family_angles)!={'h','v'}
            or preview_hypothesis not in ('rigid_rotation','bounded_two_family_shear')
            or any(type(values) is not list for values in family_angles.values())):
        raise GeometryProblem('native_family_classification_input')
    count=sum(len(values) for values in family_angles.values())
    if count>MAX_RULES:raise GeometryProblem('rule_bound')
    budget.charge(count+2)
    stats={}
    for family,values in family_angles.items():
        for value in values:
            budget.charge(1)
            if (type(value) not in (int,float)
                    or not -preview.MAX_SKEW_DEGREES-ANGLE_RESIDUAL<=value<=preview.MAX_SKEW_DEGREES+ANGLE_RESIDUAL):
                raise GeometryProblem('native_family_angle_outside_preview_model')
        budget.charge(4*len(values)+1)
        low,high=(min(values),max(values)) if values else (None,None)
        scatter=high-low if values else None
        if scatter is not None and scatter>ANGLE_RESIDUAL:
            raise GeometryProblem('full_resolution_family_angle_disagreement')
        stats[family]={'count':len(values),'minimum':low,'maximum':high,'range':scatter,
            'mean':math.fsum(values)/len(values) if values else None}
    present=[value for value in stats.values() if value['count']]
    span=max(v['maximum'] for v in present)-min(v['minimum'] for v in present) if present else None
    if span is not None and span>preview.MAX_FAMILY_SHEAR:
        raise GeometryProblem('full_resolution_family_shear_outside_model')
    complete=all(value['count'] for value in stats.values())
    kind=('rigid_rotation' if span<=ANGLE_RESIDUAL else 'bounded_two_family_shear') if complete else 'incomplete_native_families'
    return {'preview_hypothesis_kind':preview_hypothesis,'native_hypothesis_kind':kind,
        'fitted_families':stats,'combined_angle_range_degrees':span,
        'family_mean_difference_degrees':abs(stats['h']['mean']-stats['v']['mean']) if complete else None,
        'per_family_range_limit_degrees':ANGLE_RESIDUAL,
        'combined_two_family_range_limit_degrees':preview.MAX_FAMILY_SHEAR,
        'source_strokes_refitted':False,'single_rigid_rotation_asserted':False,
        'calculation_eligible':False,'quality_pass':False,'table_or_financial_adoption':False}


def observe_png(data, page, *, operation_deadline, check=None):
    """Observe supplied PNG bytes; no source loader or semantic adoption.

    The existing background worker owns process memory/CPU containment. The
    caller's finite deadline and optional cancellation check apply throughout.
    """
    budget=_budget(page,operation_deadline,check)
    if type(data) is not bytes or not 0<len(data)<=MAX_PNG_BYTES or not data.startswith(b'\x89PNG\r\n\x1a\n'):
        raise GeometryProblem('png_input_bound')
    if hashlib.sha256(data).hexdigest()!=page.raster_sha256:raise GeometryProblem('raster_digest')
    try:
        with Image.open(io.BytesIO(data)) as image:
            if image.format!='PNG' or image.size!=(page.width,page.height):raise GeometryProblem('raster_dimensions_or_format')
            if image.mode not in ('L','RGB') or getattr(image,'n_frames',1)!=1:raise GeometryProblem('unsupported_color_or_animation')
            image.load();budget.check()
            with image.convert('L') as gray:dark=np.asarray(gray)<=112
            if image.mode=='RGB':
                for y in range(image.height):
                    budget.check()
                    with image.crop((0,y,image.width,y+1)) as crop:row=np.asarray(crop)
                    dark[y]&=(row.max(axis=2).astype(np.int16)-row.min(axis=2).astype(np.int16)<60)[0]
            return _observe_mask(dark,page,budget,source_mode=image.mode,encoding='png',png_dpi=image.info.get('dpi'))
    except (UnidentifiedImageError,Image.DecompressionBombError,OSError):
        raise GeometryProblem('png_decode_failed') from None


def observe_raster(pixels, page, *, operation_deadline, check=None):
    """Observe a private snapshot of a bounded C-contiguous uint8 L/RGB raster.

    Copy and digest verification precede caller callbacks. All pixel reads use
    that private immutable snapshot; a caller-owned array may have mutable
    aliases even when its own writable flag is false. No interpolation, warp or
    implicit dtype conversion occurs. Caller-array immutability is not asserted.
    """
    budget=_budget(page,operation_deadline,None)
    if (type(pixels) is not np.ndarray or pixels.dtype!=np.uint8 or not pixels.flags.c_contiguous
            or pixels.shape not in ((page.height,page.width),(page.height,page.width,3))
            or pixels.nbytes>3*MAX_PIXELS):
        raise GeometryProblem('native_raster_bound')
    snapshot=pixels.copy(order='C')
    if hashlib.sha256(memoryview(snapshot)).hexdigest()!=page.raster_sha256:raise GeometryProblem('raster_digest')
    snapshot.flags.writeable=False
    if check is not None:
        original_check=budget.check
        def checked():
            original_check();check()
        budget.check=checked
    budget.check()
    mode='L' if snapshot.ndim==2 else 'RGB'
    if mode=='L':dark=snapshot<=112
    else:
        # Pillow's integer RGB->L conversion is the PNG path's grayscale owner.
        with Image.fromarray(snapshot) as image:
            with image.convert('L') as gray:dark=np.asarray(gray)<=112
        for y in range(page.height):
            budget.check();row=snapshot[y]
            dark[y]&=row.max(axis=1).astype(np.int16)-row.min(axis=1).astype(np.int16)<60
    result=_observe_mask(dark,page,budget,source_mode=mode,encoding='uint8_'+mode.lower(),png_dpi=None)
    budget.check();return result


def _observe_mask(dark,page,budget,*,source_mode,encoding,png_dpi):
    source_binding={'kind':'immutable_png_bytes'if encoding=='png'else'private_c_order_uint8_snapshot',
                    'raster_sha256':page.raster_sha256,'snapshot_immutable_during_observation':True,
                    'caller_mutable_array_immutability_asserted':False}
    try:proposal=preview.propose_from_mask(dark,check=budget.check)
    except preview.PreviewProblem as exc:raise GeometryProblem(str(exc)) from None
    budget.check()
    if proposal['status']!='unaccepted_family_angles_candidate':
        return {'schema':VERSION,'state':'REFUSED_AMBIGUOUS_GEOMETRY','page':asdict(page),'raster_encoding':encoding,'raster_source_binding':source_binding,'proposal':proposal,'strokes':[],
            'regions':[],'cells':[],'calculation_eligible':False,'quality_pass':False,'table_or_financial_adoption':False}
    budget.phase='native_profiles'
    candidates,slopes=_profiles(dark,proposal['family_degrees'],budget)
    strokes=[];rejections=[];anchor_evidence=[]
    for index,(family,origin,seed_slope,span_proposal) in enumerate(candidates):
        budget.phase='native_rule_fit_support'
        evidence={'hypothesis':index,'family':family}
        if span_proposal is not None:evidence['source_span_proposal']=span_proposal
        found,reason=_fit_and_support(dark,family,origin,slopes[family],index,budget,evidence=evidence,seed_slope=seed_slope,
            primary_span=None if span_proposal is None else span_proposal['primary_interval'])
        evidence['refusal_reason']=reason;anchor_evidence.append(evidence)
        strokes.extend(found)
        if len(strokes)>MAX_RULES:raise GeometryProblem('rule_bound')
        if reason:rejections.append({'hypothesis':index,'family':family,'reason':reason})
    angles=[s.line_angle_degrees for s in strokes]
    family_angles={a:[s.line_angle_degrees for s in strokes if s.family==a]for a in('h','v')}
    native_family_model=_native_family_classification(family_angles,
        preview_hypothesis=proposal['hypothesis_kind'],budget=budget)
    junctions=[]
    budget.phase='native_intersections';regions=_components(strokes,dark,budget,junctions=junctions)
    budget.phase='native_cells';boxes=_cell_candidates(regions,strokes,dark,budget);budget.check()
    budget.phase='native_source_enclosures';enclosures=_source_enclosures(strokes,junctions,boxes,dark,budget)
    result={'schema':VERSION,'state':'OBSERVED_RASTER_CANDIDATES_UNACCEPTED' if regions else 'REFUSED_NO_SUPPORTED_TABLE',
        'page':asdict(page),'proposal':proposal,'strokes':[asdict(s) for s in strokes],'regions':regions,'cells':boxes,
        'rejected_hypotheses':rejections,'anchor_fit_evidence':anchor_evidence,'source_enclosures':enclosures,'raster_source_binding':source_binding,'two_family_candidate_model':True,'single_rigid_rotation_asserted':False,'pixel_coordinate_affine':[1,0,0,1,0,0],
        'color_source_mode':source_mode,'raster_encoding':encoding,'full_resolution_source_mask':{'gray_max':112,'RGB_spread_below':60},
        'PNG_resolution_metadata_DPI':png_dpi,'caller_supplied_DPI':page.dpi,
        'full_resolution_validation':{'source_pixels':page.width*page.height,'charged_geometry_work':budget.work,
            'anchor_step':ANCHOR_STEP,'anchor_radius':ANCHOR_RADIUS,'support_radius':SUPPORT_RADIUS,
            'supported_samples':sum(s.observed_samples for s in strokes),'fitted_rule_angle_range_degrees':None if not angles else [min(angles),max(angles)],'fitted_angle_ranges_by_family':{a:None if not v else[min(v),max(v)]for a,v in family_angles.items()},
            'residual_kind':'full-source-pixel corridor distances and >=90% native-anchor consensus fit; excluded anchors retained as unknown; not vector or semantic proof',
            'native_family_classification':native_family_model},
        'every_stroke_has_contiguous_original_pixel_support':True,
        'every_stroke_has_8_connected_selected_source_pixels':True,'gaps_interpolated':False,
        'full_resolution_source_support_checked':True,
        'original_PDF_affine_reconstructed':False,'OCR_or_color_semantics_inferred':False,
        'calculation_eligible':False,'quality_pass':False,'table_or_financial_adoption':False}
    if encoding=='png':result['source_frame_unchanged']=True
    if len(json.dumps(result,allow_nan=False,separators=(',',':')).encode())>MAX_OUTPUT_BYTES:raise GeometryProblem('geometry_output_bound')
    budget.check();return result
