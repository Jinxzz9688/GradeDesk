"""Align each sheet against printed template content before sending any image."""
import cv2
import numpy as np

from core.geometry import decode
from core.ink import _supported
from core.marks import valid_box
from core.reference_pair import STUDENT_REFERENCE


def check_coverage(template, aligned, reg, questions):
    reference=template if isinstance(template,np.ndarray) else decode(template)
    if (aligned if isinstance(aligned,np.ndarray) else decode(aligned)).shape!=reference.shape:
        raise ValueError('对齐图尺寸与空白模板不一致')
    coverage=_supported(reference,reg)>0
    if coverage.all():return
    import math
    h,w=coverage.shape
    covered=cv2.dilate(coverage.astype('uint8'),None)>0
    dark=cv2.cvtColor(reference,cv2.COLOR_RGB2GRAY)<160
    missing=[]
    def region(box,pad=0):
        x,y,u,v=box
        return np.s_[max(0,math.floor((y-pad)*h)):min(h,math.ceil((v+pad)*h)),
                     max(0,math.floor((x-pad)*w)):min(w,math.ceil((u+pad)*w))]
    for q in questions:
        label=q.get('label') or q['id']
        box=q.get('write_box') or q.get('bbox')
        if valid_box(box) and not covered[region(box,.0015)].all():
            missing.append(f'{label} 答题区')
        for key in ('number_bbox','prompt_bbox'):
            if not valid_box(q.get(key)):continue
            roi=region(q[key])
            printed=dark[roi]
            absent=(printed & ~covered[roi]).sum()
            if absent>max(2,printed.sum()*.008) or (not printed.any() and not covered[roi].all()):
                missing.append(f'{label} '+('题号' if key=='number_bbox' else '题干'))
    if missing:
        raise ValueError('题目超出扫描范围：'+'、'.join(missing)+'。请保留题区后重扫')
    reg['alignment_note']='部分题区之外的纸边超出扫描范围，已核对全部题目和答题区'


def register_print_tiles(template, scan):
    """Recover small feed offsets from distinctive printed patches across the page."""
    import numpy as np
    from core.geometry import encode
    a,b=decode(template),decode(scan)
    h,w=a.shape[:2];sh,sw=b.shape[:2]
    if abs((sw/sh)/(w/h)-1)>.05:raise ValueError('纸面比例不一致')
    def gray(im):return cv2.cvtColor(im,cv2.COLOR_RGB2GRAY)
    src=gray(a);dst=cv2.resize(gray(b),(w,h))
    points=[];matches=[]
    for cy in np.linspace(.08*h,.94*h,13).astype(int):
        for cx in np.linspace(.09*w,.91*w,11).astype(int):
            dx,dy=round(w*.049),round(h*.022)
            x,y=cx-dx,cy-dy;patch=src[y:cy+dy,x:cx+dx]
            if (patch<155).mean()<.035 or patch.std()<30:continue
            ax=max(0,x-round(w*.065));ay=max(0,y-round(h*.055))
            search=dst[ay:cy+dy+round(h*.055),ax:cx+dx+round(w*.065)]
            scores=cv2.matchTemplate(search,patch,cv2.TM_CCOEFF_NORMED)
            _,score,_,(u,v)=cv2.minMaxLoc(scores)
            if score<.68:continue
            scores[max(0,v-5):v+6,max(0,u-5):u+6]=-1
            if score-scores.max()<.055:continue
            points.append([cx,cy]);matches.append([ax+u+dx,ay+v+dy])
    def reject():raise ValueError('未能在全页独立验证印刷图块')
    if len(points)<10:reject()
    pts=np.float32(points);targets=np.float32(matches)
    check=np.arange(len(pts))%3==1
    # A feeder can introduce slight perspective. Both transforms must predict
    # independently matched print in every vertical third of the page.
    corners=np.float32([[0,0],[w,0],[w,h],[0,h]])
    for perspective in (False,True):
        if perspective:
            M,_=cv2.findHomography(pts[~check],targets[~check],cv2.RANSAC,3)
            transform=cv2.perspectiveTransform
        else:
            M,_=cv2.estimateAffine2D(pts[~check],targets[~check],method=cv2.RANSAC,ransacReprojThreshold=3)
            transform=cv2.transform
        if M is None:continue
        displacement=(transform(corners[None],M)[0]-corners)/[w,h]
        if not np.isfinite(displacement).all() or np.max(np.abs(displacement))>.08:continue
        errors=np.linalg.norm(transform(pts[None],M)[0]-targets,axis=1)
        good=errors<3.5;held=check & good
        if (held.sum()<4 or held.sum()<.75*check.sum() or good.sum()<.75*len(pts) or
            np.ptp(pts[good,0])<.45*w or np.ptp(pts[good,1])<.60*h or np.ptp(pts[held,1])<.45*h):continue
        if any((held & (pts[:,1]>=low*h) & (pts[:,1]<high*h)).sum()<2
               for low,high in ((0,1/3),(1/3,2/3),(2/3,1))):continue
        reg=dict(source_size=[w,h],target_size=[sw,sh],inliers=int(good.sum()),
                 heldout_p95_px=float(np.percentile(errors[held],95)),mode='printed_tiles')
        if perspective:
            M=np.diag([sw/w,sh/h,1])@M
            reg['homography']=M.tolist()
            aligned=cv2.warpPerspective(b,np.linalg.inv(M),(w,h),borderValue=(255,255,255))
        else:
            M=np.diag([sw/w,sh/h])@M
            reg['matrix']=M.tolist()
            aligned=cv2.warpAffine(b,cv2.invertAffineTransform(M),(w,h),borderValue=(255,255,255))
        return encode(aligned),reg
    reject()


def prepare_submission(templates,submission,questions,progress=lambda _:None):
    from core.pdf_reference import fit_reference,register_clean
    from core.alignment_refinement import refine_alignment
    from core.local_alignment import refine_print_near_answers
    from core.geometry import register,encode
    mapping=submission['mapping']
    pages=submission['pages']
    from core.scan_size import scan_problem,dimensions
    if issue:=scan_problem(templates,teacher=True):raise ValueError('教师卷'+issue)
    if issue:=scan_problem(pages):raise ValueError('待补扫：'+issue)
    if not mapping or len(mapping)!=len(pages) or len(set(mapping))!=len(mapping) or any(not 1<=p<=len(templates) for p in mapping):
        raise ValueError('扫描页和模板页未正确配对，请核对正反面及张数')
    if submission.get('batch_id') and set(mapping)!=set(range(1,len(templates)+1)):
        raise ValueError('此批次未扫齐模板对应的正反面，整份未发送给模型')
    prepared={}
    for side,scan in zip(mapping,pages):
        template=templates[side-1];basis=template.get('clean_reference') or template
        description='学生原卷纸面' if template.get('reference_kind')==STUDENT_REFERENCE else '空白模板'
        progress(f'第{side}面：对齐并裁到{description}')
        relevant=[q for q in questions if q['page']==side]
        arrays=decode(basis),decode(scan)
        coverage_basis=arrays[0] if template.get('teacher_layout') or basis is template else template
        def feed_align(basis,scan):
            a,b=arrays
            h,w=a.shape[:2];sh,sw=b.shape[:2]
            reasons=[]
            def approved_candidate(reg):
                aligned,checked=refine_alignment(basis,scan,reg,relevant,arrays=arrays,raw=True)
                check_coverage(coverage_basis,aligned,checked,relevant)
                return aligned,checked
            # Same paper dimensions give a second rough seed when a distorted
            # band happens to dominate the global feature fit.
            seeds=[]
            try:
                _,reg,_=fit_reference(basis,scan,provisional=True,arrays=arrays)
                seeds.append(reg)
            except (ValueError,cv2.error) as exc:reasons.append(str(exc))
            if abs(sw/w-1)<.035 and abs(sh/h-1)<.035:
                seeds.append(dict(matrix=[[sw/w,0,0],[0,sh/h,0]],source_size=[w,h],target_size=[sw,sh]))
            for reg in seeds:
                try:return approved_candidate(reg)
                except (ValueError,cv2.error) as exc:reasons.append(str(exc))
            try:
                _,reg,_=fit_reference(basis,scan,provisional=True,rotation=180,arrays=arrays)
                return approved_candidate(reg)
            except (ValueError,cv2.error) as exc:reasons.append(str(exc))
            raise ValueError(next((r for r in reasons if '超出扫描范围' in r),
                                  next((r for r in reasons if '试题' in r),reasons[0])))
        faults=[]
        for method in (register_clean,register,register_print_tiles,feed_align):
            try:
                aligned,reg=method(basis,scan,arrays=arrays) if method is register_clean else method(basis,scan)
                if method in (register_clean,register) and reg.get('heldout_p95_px',reg.get('residual_px',0))>2.5 and relevant:
                    # When broad feature evidence shows a borderline fit, try
                    # to substantiate/localize the offset with printed tiles.
                    aligned,reg=refine_alignment(basis,scan,reg,relevant,arrays=arrays,raw=True)
                check_coverage(coverage_basis,aligned,reg,relevant)
                improved,candidate=refine_print_near_answers(basis,scan,aligned,reg,relevant,arrays=arrays)
                if candidate is not reg:
                    try:
                        check_coverage(coverage_basis,improved,candidate,relevant)
                    except ValueError:
                        pass  # Keep the previously verified transform.
                    else:
                        aligned,reg=improved,candidate
                if isinstance(aligned,np.ndarray):aligned=encode(aligned)
                reg['mode']=reg.get('mode','registered')
                reg['accepted']=True
                reg['alignment_checked']=True
                if scan.get('scan_mm'):
                    reg['scan_mm']=scan['scan_mm'][:]
                    if scan.get('scan_policy') in ('fit','verify'):
                        reg['alignment_note']=(reg.get('alignment_note','')+' 实扫 '+dimensions(scan)+'，已按模板印刷内容对齐。').strip()
                if template.get('reference_kind')==STUDENT_REFERENCE:reg['reference_kind']=STUDENT_REFERENCE
                aligned['name']=f'第{side}面 · 已对齐并裁到{description}'
                aligned['pdf_mm']=template.get('pdf_mm')
                prepared[side]=(aligned,reg)
                break
            except (ValueError,cv2.error) as exc:faults.append(str(exc))
        else:
            why=next((f for f in faults if '超出扫描范围' in f or '缺少模板印刷内容' in f),faults[-1])
            detail=('实扫 '+dimensions(scan)+'。') if scan.get('scan_mm') else ''
            raise ValueError(f'第{side}面对齐未通过，整份未发送给模型。{detail}{why}；请核对本面页序、纸边和进纸方向。')
    return prepared


def roster_front(template, submission, questions, aligned=None):
    """Use verified template coordinates if available; raw front is a local fallback."""
    from core.geometry import encode
    from core.marks import valid_box

    if 1 not in submission.get('mapping', ()):
        raise ValueError('缺少原卷正面')
    raw = submission['pages'][submission['mapping'].index(1)]
    if raw.get('scan_policy')=='rescan':
        raise ValueError('正面尺寸异常，补扫后再识别卷头')
    if aligned is None and template:
        try:
            aligned, _ = prepare_submission([template], {'mapping':[1], 'pages':[raw]},
                                            [q for q in questions if q['page'] == 1])[1]
        except (ValueError, cv2.error):
            pass
    box = (template or {}).get('header_box') if aligned is not None else None
    if not valid_box(box):
        box = [0,0,1,.14]
    image = decode(aligned if aligned is not None else raw)
    h,w = image.shape[:2]
    x,y,u,v = box
    return encode(image[int(y*h):max(int(y*h)+1,round(v*h)),
                        int(x*w):max(int(x*w)+1,round(u*w))], '卷头姓名与学号')
