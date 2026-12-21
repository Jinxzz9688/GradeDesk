"""Independently check printed anchors and correct smooth ADF feed distortion."""
import cv2
import numpy as np

from core.geometry import decode,encode,print_gray,warp_registered
from core.marks import valid_box


def band_offsets(knots, coefficients, x, y, w, h):
    offset=np.asarray(coefficients)
    yn=y/h
    xn=(x/w-.5)
    return tuple(np.interp(yn,knots,offset[:,i])+xn*np.interp(yn,knots,offset[:,i+2])
                 for i in range(2))


def print_matches(reference,scan,*,radius=None,dense=False):
    h,w=reference.shape
    dx,dy=max(11,round(w*.035)),max(8,round(h*.014))
    reach=radius or round(.050*min(h,w))
    if dense:
        # Sparse cards have narrow number labels and widely separated rows.
        # Keep patches disjoint and limit search to avoid matching repeated cells.
        dx,dy=max(7,round(w*.018)),max(5,round(h*.008))
        reach=radius or round(.015*min(h,w))
    points=[]; shifts=[]; held=[]
    for row,cy in enumerate(np.linspace(.065*h,.95*h,52 if dense else 25).astype(int)):
        for col,cx in enumerate(np.linspace(.082*w,.918*w,22 if dense else 12).astype(int)):
            x,y=cx-dx,cy-dy
            patch=reference[y:cy+dy,x:cx+dx]
            if (patch<165).mean()<.035 or patch.std()<26:continue
            ax,ay=max(0,x-reach),max(0,y-reach)
            window=scan[ay:cy+dy+reach,ax:cx+dx+reach]
            scores=cv2.matchTemplate(window,patch,cv2.TM_CCOEFF_NORMED)
            _,score,_,(u,v)=cv2.minMaxLoc(scores)
            if score<.64:continue
            scores[max(0,v-5):v+6,max(0,u-5):u+6]=-1
            if score-scores.max()<.055:continue
            points.append((cx,cy))
            shifts.append((ax+u-x,ay+v-y))
            held.append((row+2*col)%3==1)
    return np.asarray(points,np.float64).reshape(-1,2),np.asarray(shifts,np.float64).reshape(-1,2),np.asarray(held,bool)


def fit_bands(points, shifts,w,h):
    # Piecewise linear y displacement, with a modest across-page slope.
    knots=np.linspace(.06,.95,10)
    weights=np.column_stack([np.interp(points[:,1]/h,knots,v) for v in np.eye(len(knots))])
    design=np.column_stack((weights,weights*(points[:,0]/w-.5)[:,None]))
    smooth=np.diff(np.eye(len(knots)),2,axis=0)
    zeros=np.zeros_like(smooth)
    penalty=np.block([[smooth*.8,zeros],[zeros,smooth*1.8]])
    penalty=np.vstack((penalty,np.diag([.02]*len(knots)+[.58]*len(knots))))
    good=np.ones(len(points))
    for _ in range(5):
        weight=np.sqrt(good)[:,None]
        fit=np.linalg.lstsq(np.vstack((design*weight,penalty)),np.vstack((shifts*weight,np.zeros((len(penalty),2)))),rcond=None)[0]
        # This narrow product can raise spurious matmul warnings on macOS.
        predicted=np.einsum('ij,jk->ik',design,fit)
        err=np.linalg.norm(predicted-shifts,axis=1)
        good=np.minimum(1,2.6/np.maximum(err,.01))**2
    return knots,np.column_stack((fit[:len(knots)],fit[len(knots):]))


def validate_tiles(points,shifts,held,questions,w,h):
    scale=max(.65,min(2,w/1106))
    error=np.linalg.norm(shifts,axis=1)
    good=error<=3.8*scale
    test=held & good
    if len(points)<15 or test.sum()<5 or good.mean()<.73 or test.sum()<.70*held.sum():
        return None
    xy=points[test]/[w,h]
    if np.ptp(xy[:,0])<.27 or np.ptp(xy[:,1])<.27:return None
    checked=[]
    for q in questions:
        boxes=[b for b in (q.get('write_box') or q.get('bbox'),q.get('number_bbox'),q.get('prompt_bbox')) if valid_box(b)]
        if not boxes:continue
        for x,y,u,v in boxes:
            close=(xy[:,0]>=x-.32)&(xy[:,0]<=u+.32)&(xy[:,1]>=y-.060)&(xy[:,1]<=v+.060)
            if not close.any():return None
        checked.append(q['id'])
    return dict(tiles_matched=len(points),tiles_verified=int(good.sum()),heldout_tiles=int(test.sum()),
                heldout_p95_px=float(np.percentile(error[test],95)),verified_questions=checked)


def _correct_feed(points,shifts,held,w,h):
    if len(points)<24 or (~held).sum()<18:raise ValueError('可独立验证的试题印刷匹配不足')
    knots,fit=fit_bands(points[~held],shifts[~held],w,h)
    # Reject local folds, excessive feed changes and edge extrapolation.
    yy,xx=np.meshgrid(np.linspace(0,h,80),[0,w/2,w])
    dx,dy=band_offsets(knots,fit,xx,yy,w,h)
    if (np.abs(dx).max()>.054*w or np.abs(dy).max()>.051*h
        or np.abs(np.diff(dx,axis=1)).max()>.17*h/79
        or np.abs(np.diff(dy,axis=1)).max()>.21*h/79
        or np.abs(np.diff(dx,axis=0)).max()>.047*w):
        raise ValueError('局部形变超出可验证范围')
    px,py=band_offsets(knots,fit,points[:,0],points[:,1],w,h)
    return knots,fit,shifts-np.column_stack((px,py))


def refine_alignment(template,scan,reg,questions,*,arrays=None,raw=False,dense=False):
    """Fit on training tiles and accept only with independent, distributed print."""
    a,b=arrays if arrays is not None else (decode(template),decode(scan))
    h,w=a.shape[:2]
    coarse=warp_registered(b,reg,(w,h),border=(255,255,255))
    source=cv2.GaussianBlur(print_gray(a),(3,3),.65)
    target=cv2.GaussianBlur(print_gray(coarse),(3,3),.65)
    points,shifts,held=print_matches(source,target,dense=dense)
    if not dense:
        report=validate_tiles(points,shifts,held,questions,w,h)
        if report:return (coarse if raw else encode(coarse)),{**reg,**report}
    knots,fit,residual=_correct_feed(points,shifts,held,w,h)
    report=validate_tiles(points,residual,held,questions,w,h)
    # A handwritten answer can obscure the only coarse holdout near a box.
    # Retry only after the page-wide check passed. Fit a fresh grid so the
    # new holdouts never participate in the transform they verify.
    if (not report and not dense and reg.get('inliers',0)>=30
            and not any(q.get('omr_boxes') for q in questions)
            and validate_tiles(points,residual,held,(),w,h)):
        points,shifts,held=print_matches(source,target,dense=True)
        knots,fit,residual=_correct_feed(points,shifts,held,w,h)
        report=validate_tiles(points,residual,held,questions,w,h)
    if not report:raise ValueError('校正后仍有试题缺少独立一致的印刷定位')
    result={**reg,**report,'feed_bands':[knots.tolist(),fit.tolist()],'mode':'printed_feed_bands',
            'global_tile_p95_px':float(np.percentile(np.linalg.norm(shifts,axis=1),95))}
    aligned=warp_registered(b,result,(w,h),border=(255,255,255))
    return (aligned if raw else encode(aligned)),result
