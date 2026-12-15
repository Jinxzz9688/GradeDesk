"""Small residual corrections measured on print, never on student strokes."""
import cv2
import numpy as np

from core.geometry import decode, encode, print_gray, warp_registered
from core.marks import valid_box


def _anchors(reference, student, questions):
    h,w=reference.shape
    # Use disjoint tiles. Ignore writing slots even if they contain ruling or
    # parts of a letter. Do not let a handwritten answer pull its own crop.
    blocked=np.zeros((h,w),np.uint8)
    for q in questions:
        rect=q.get('write_box') or q.get('bbox')
        if not valid_box(rect):continue
        x,y,u,v=np.rint(np.array(rect)*[w,h,w,h]).astype(int)
        blocked[max(0,y-1):v+2,max(0,x-1):u+2]=1
    rx,ry=round(.024*w),round(.010*h)
    radius=max(4,round(.006*w))
    for j,cy in enumerate(np.linspace(.055*h,.945*h,36).astype(int)):
        for i,cx in enumerate(np.linspace(.055*w,.945*w,17).astype(int)):
            x,y,u,v=cx-rx,cy-ry,cx+rx,cy+ry
            if blocked[y:v,x:u].any():continue
            patch=reference[y:v,x:u]
            if patch.std()<32:continue
            scores=cv2.matchTemplate(student[y-radius:v+radius,x-radius:u+radius],
                                     patch,cv2.TM_CCOEFF_NORMED)
            _,peak,_,(a,b)=cv2.minMaxLoc(scores)
            if peak<.77 or min(a,b,2*radius-a,2*radius-b)<1:continue
            scores[b-1:b+2,a-1:a+2]=-1
            if peak-scores.max()<.045:continue
            yield cx/w,cy/h,a-radius,b-radius,(i+2*j)%4==0


def _field(samples, w):
    # Smooth mesh, conservative at the page boundary and in unsupported areas.
    held=samples[:,4].astype(bool)
    train=samples[~held]
    test=samples[held]
    if len(train)<16 or len(test)<6 or min(np.ptp(test[:,:2],axis=0))<.22:return
    yy,xx=np.mgrid[0:1:33j,0:1:17j]
    d=((xx[...,None]-train[:,0])/.115)**2+((yy[...,None]-train[:,1])/.058)**2
    weights=np.exp(-.5*d)
    # Clip isolated mismatches against the local prediction and require
    # multiple nearby anchors. Never bend a row to fit a single glyph.
    offsets=train[:,2:4]
    mean=(weights@offsets)/(weights.sum(2,keepdims=True)+.01)
    error=np.linalg.norm(offsets-mean[:,:,None,:],axis=-1)
    weights*=np.minimum(1,max(1,w/900)/np.maximum(.01,error))**2
    mass=weights.sum(2,keepdims=True)
    grid=(weights@offsets)/np.maximum(2.5,mass)
    if (np.abs(grid).max()>.005*w or np.abs(np.diff(grid,axis=0)).max()>.002*w
            or np.abs(np.diff(grid,axis=1)).max()>.002*w):return
    field=grid.astype(np.float32)
    shift=cv2.remap(field,(test[:,:2]*[16,32]).astype(np.float32)[:,None,:],
                    None,cv2.INTER_LINEAR).reshape(-1,2)
    before=np.linalg.norm(test[:,2:4],axis=1)
    after=np.linalg.norm(test[:,2:4]-shift,axis=1)
    # Do not accept a good average that conceals a large new local error.
    if (before.mean()-after.mean()<max(.12,.10*before.mean())
        or np.percentile(after,95)>=np.percentile(before,95)
        or np.max(after-before)>max(1.,w*.0008)):return
    return field,dict(training=len(train),validation=len(test),
                      before_px=round(float(before.mean()),3),after_px=round(float(after.mean()),3))


def _verify_output(ref, output, held, report):
    # Recheck exactly the same held-out printed patches on the actual warp.
    h,w=ref.shape
    rx,ry=round(.024*w),round(.010*h)
    radius=max(4,round(.006*w))
    errors=[]
    for px,py,dx,dy,_ in held:
        cx,cy=round(px*w),round(py*h)
        x,y,u,v=cx-rx,cy-ry,cx+rx,cy+ry
        scores=cv2.matchTemplate(output[y-radius:v+radius,x-radius:u+radius],
                                 ref[y:v,x:u],cv2.TM_CCOEFF_NORMED)
        _,peak,_,(a,b)=cv2.minMaxLoc(scores)
        dist=float(np.hypot(a-radius,b-radius))
        if peak<.70 or dist>np.hypot(dx,dy)+max(1.45,w*.001):return False
        errors.append(dist)
    report['measured_px']=round(float(np.mean(errors)),3)
    return report['measured_px']<report['before_px']-.05


def refine_print_near_answers(template,scan,aligned,reg,questions,*,arrays=None):
    """Optional last step after global registration and the first coverage gate."""
    if not questions or reg.get('feed_bands') or reg.get('identical'):return aligned,reg
    ref=print_gray(arrays[0] if arrays is not None else decode(template))
    h,w=ref.shape
    if min(h,w)<560:return aligned,reg
    stu=print_gray(aligned if isinstance(aligned,np.ndarray) else decode(aligned))
    anchors=list(_anchors(ref,stu,questions))
    if len(anchors)<22:return aligned,reg
    samples=np.asarray(anchors)
    result=_field(samples,w)
    if result is None:return aligned,reg
    grid,report=result
    updated={**reg,'print_offset_grid':grid.round(4).tolist(),'local_alignment':report}
    # Resample the source once. No change to the template or any mark box.
    output=warp_registered(arrays[1] if arrays is not None else decode(scan),updated,(w,h),border=(255,255,255))
    if not _verify_output(ref,print_gray(output),samples[samples[:,4]>0],report):
        return aligned,reg
    return (output if arrays is not None else encode(output)),updated
