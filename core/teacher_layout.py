"""Locate answer slots using printed rows and independently measured teacher ink."""
import copy
from difflib import SequenceMatcher
import re

import cv2
import numpy as np

from core.geometry import decode, encode
from core.marks import valid_box
from core.row_geometry import SHORT, glyph_runs

SOURCE = 'teacher_ink_v119'
NUMBER = re.compile(r'^\s*[()（）\s]*(\d{1,3})\s*[.．、:：)）]\s*')
MIN_SAMPLES = 5


def colour_ink(image):
    r,g,b=image.astype(np.int16).transpose(2,0,1)
    return ((r-np.maximum(g,b)>32)&(r>90)) | ((b-np.maximum(r,g)>32)&(b>85))


def handwritten_boxes(mask):
    h,w=mask.shape
    # Connect letters horizontally, with at most one extra pixel on either row edge.
    radius=max(11,min(24,round(w*.010)))
    spread=cv2.dilate(mask.astype(np.uint8),np.ones((3,2*radius+1),np.uint8))
    _,labels,stats,_=cv2.connectedComponentsWithStats(spread)
    boxes=[]
    for label,(x,y,dw,dh,_) in enumerate(stats[1:],1):
        if not 4<=dh<=max(20,.07*h):continue
        yy,xx=np.nonzero(mask[y:y+dh,x:x+dw] & (labels[y:y+dh,x:x+dw]==label))
        if len(xx)<12 or np.ptp(yy)<3 or np.ptp(xx)<2:continue
        boxes.append([(x+int(xx.min()))/w,(y+int(yy.min()))/h,
                      (x+int(xx.max())+1)/w,(y+int(yy.max())+1)/h])
    return boxes


def synthesize_virtual_blank(aligned_pages):
    """Bright consensus on a common canvas, after normalizing paper brightness."""
    if len(aligned_pages)<MIN_SAMPLES:raise ValueError('黑笔答案卷至少需要 5 张已对齐的学生卷')
    shape=aligned_pages[0].shape
    if any(im.shape!=shape for im in aligned_pages):raise ValueError('学生卷与参考图像的对齐尺寸不同')
    gains=[]
    for im in aligned_pages:
        # A white margin occupies a large area. A percentile resists dark scans
        # and keeps black printed pixels dark.
        light=max(1,float(np.percentile(cv2.cvtColor(im,cv2.COLOR_RGB2GRAY),95)))
        gains.append(255/light)
    # Avoid a stack of full-size float images when scanning at 300 DPI.
    out=np.empty(shape,dtype=np.uint8)
    for y in range(0,shape[0],96):
        stack=[np.minimum(255,np.rint(im[y:y+96].astype(np.float32)*gain)).astype(np.uint8)
               for im,gain in zip(aligned_pages,gains)]
        out[y:y+96]=np.percentile(np.stack(stack),85,axis=0).round().astype(np.uint8)
    return out


def repair_printed_lines(cleared, affected, samples):
    """Restore only broken printed ruling under colour, never copy student text."""
    if len(samples)<MIN_SAMPLES:return cleared
    h,w=cleared.shape[:2]
    length=max(17,round(w*.018))
    line=np.ones((1,length),np.uint8)
    votes=np.zeros((h,w),np.uint8)
    for im in samples[:7]:
        gray=cv2.cvtColor(im,cv2.COLOR_RGB2GRAY)
        lines=cv2.morphologyEx((gray<185).astype(np.uint8),cv2.MORPH_OPEN,line)
        votes+=cv2.dilate(lines,np.ones((3,1),np.uint8))
    gray=cv2.cvtColor(cleared,cv2.COLOR_RGB2GRAY)
    dark=(gray<185).astype(np.uint8)
    # Require visible teacher ruling on both sides of every repaired gap.
    horizontal=cv2.morphologyEx(dark,cv2.MORPH_OPEN,np.ones((1,max(5,length//3)),np.uint8))
    gap=cv2.morphologyEx(horizontal,cv2.MORPH_CLOSE,np.ones((1,length*2+1),np.uint8),
                         borderType=cv2.BORDER_CONSTANT,borderValue=0)
    heal=(gap>0)&(affected>0)&(votes>=min(7,len(samples))-1)&(dark==0)
    repaired=cleared.copy()
    repaired[heal]=cv2.erode(gray,np.ones((1,length*2+1),np.uint8))[heal,None]
    return repaired


def black_ink(teacher,blank):
    a=cv2.cvtColor(teacher,cv2.COLOR_RGB2GRAY)
    b=cv2.cvtColor(blank,cv2.COLOR_RGB2GRAY)
    printed=cv2.dilate((b<190).astype(np.uint8),np.ones((3,3),np.uint8))
    return (a<185)&(b.astype(np.int16)-a>43)&(printed==0)


def is_teacher_page(page):
    return bool(page.get('teacher_layout') or page.get('report_teacher_sheet'))


def detects_coloured_answers(pages):
    for page in pages:
        if page.get('paper_reference') or page.get('reference_kind'):continue
        boxes=handwritten_boxes(colour_ink(decode(page)))
        if len([b for b in boxes if b[1]>=.14 and b[2]-b[0]<.45])>=3:return True
    return False


def prepare_page(page,samples=()):
    image=decode(page)
    if page.get('teacher_layout') in ('colour','consensus') and page.get('clean_reference'):
        clean=page['clean_reference']
        mask=colour_ink(image) if page['teacher_layout']=='colour' else black_ink(image,decode(clean))
        return clean,mask
    mask=colour_ink(image)
    if len(handwritten_boxes(mask))>=2:
        affected=cv2.dilate(mask.astype(np.uint8),np.ones((3,3),np.uint8))
        # Estimate nearby paper brightness without dragging adjacent dark
        # print into the stroke. Preserve existing neutral printed pixels.
        gray=cv2.cvtColor(image,cv2.COLOR_RGB2GRAY)
        affected[(gray<155)&~mask]=0
        nearby=cv2.dilate(image.min(axis=2),np.ones((13,13),np.uint8))
        background=cv2.GaussianBlur(nearby,(5,5),0)
        cleared=image.copy()
        cleared[affected!=0]=background[affected!=0,None]
        cleared=repair_printed_lines(cleared,affected,samples)
        mode='colour'
    elif len(samples)>=MIN_SAMPLES:
        cleared=synthesize_virtual_blank(samples)
        mask=black_ink(image,cleared)
        mode='consensus'
    else:
        page['teacher_layout']='awaiting_samples'
        return None,None
    clean=encode(cleared,'教师卷 · 虚拟空白底图')
    if page.get('pdf_mm'):clean['pdf_mm']=page['pdf_mm']
    page.update(teacher_layout=mode,clean_reference=clean,report_teacher_sheet=True)
    return clean,mask


def centre(b):
    return (b[1]+b[3])/2


def clean_text(s):
    return ''.join(c for c in s.casefold() if c.isalnum())


def choice_question(q):
    from core.choices import has_choice_rubric
    return bool(SHORT.search(q.get('type','')) or has_choice_rubric(q))


def printed_anchor(q,rows):
    prompt=str(q.get('prompt') or '')
    prefix=re.split(r'[_＿]{2,}',prompt,1)[0]
    number=NUMBER.match(str(q.get('label',''))) or NUMBER.match(prompt)
    target=clean_text(NUMBER.sub('',prefix))
    if len(target)<2:return None
    hits=[]
    for r in rows:
        text=r['text'];n=NUMBER.match(text)
        if r.get('score',0)<.72 or (number and (not n or n[1]!=number[1])):continue
        actual=clean_text(NUMBER.sub('',text))
        if len(target)<5 and target!=actual:continue
        sim=SequenceMatcher(None,target,actual).ratio()
        if actual==target:sim=1
        if sim>=.83:hits.append((sim,r))
    hits.sort(key=lambda pair:pair[0],reverse=True)
    if not hits or (len(hits)>1 and hits[0][0]-hits[1][0]<.07):return None
    return hits[0][1]


def slot_from_brackets(gray,printed,ink):
    px,py,pu,pv=printed
    x,y,u,v=ink
    intervals=glyph_runs(gray,[max(0,x-.028),py,min(1,u+.025),pv])
    mid=(x+u)/2
    pairs=[(left,right) for left,right in zip(intervals,intervals[1:])
           if left[1]<=mid<=right[0] and .023<=right[0]-left[1]<=.087
           and max(left[1]-left[0],right[1]-right[0])<=.015]
    if len(pairs)!=1:return None
    left,right=pairs[0]
    return [left[1]-.001,min(y,py)-.002,right[0]+.001,max(v,pv)+.002]


def bind_page(qs,clean,mask):
    from core.auto_layout import answer_lines, ocr_rows
    rows=ocr_rows(clean)
    lines=answer_lines(clean)
    gray=cv2.cvtColor(decode(clean),cv2.COLOR_RGB2GRAY)
    boxes=handwritten_boxes(mask)
    anchored=[(q,r) for q in qs if (r:=printed_anchor(q,rows))]
    proposals={}
    for q,r in anchored:
        if q.get('layout_source')=='manual' or q.get('layout_confirmed'):continue
        px,py,pu,pv=r['box']; h=pv-py
        short=choice_question(q)
        below=not short and not re.search(r'[_＿]{2,}',q.get('prompt',''))
        neighbour=min((s['box'][0] for _,s in anchored if s is not r
                       and s['box'][0]>pu and abs(centre(s['box'])-centre(r['box']))<h*.8),default=1)
        candidates=[]
        for i,(x,y,u,v) in enumerate(boxes):
            cy=(y+v)/2
            if abs(cy-centre(r['box']))>max(.025,1.4*h) or u>neighbour:continue
            if short:
                if not(px-.10<=x<=px+.043) or u>px+.105 or u-x>.085:continue
                score=abs(cy-centre(r['box']))+max(0,x-px)*.15
            elif below:
                if not(pv-.003<=cy and px-.018<=x<=px+.10):continue
                score=abs(cy-pv)+abs(x-px)*.18
            else:
                if x<pu-.014 or x>pu+.115:continue
                score=abs(cy-centre(r['box']))+abs(x-pu)*.22
            # A one-character response is unlikely to own a whole sentence.
            length=len(str(q.get('answer','')).strip())
            if length<=1 and not short:score+=max(0,u-x-.09)
            candidates.append((score,i))
        candidates.sort()
        if candidates and (len(candidates)==1 or candidates[1][0]-candidates[0][0]>=.003):
            proposals[q['id']]=(candidates[0][1],r,below,short,neighbour)
    owners={}
    for i,*_ in proposals.values():owners[i]=owners.get(i,0)+1
    for q in qs:
        if q.get('layout_source')=='manual' or q.get('layout_confirmed'):continue
        q['layout_source']=None
        q['auto_layout_note']='教师墨迹未能与本题印刷题干唯一对应'
        if q['id'] not in proposals:continue
        i,r,below,short,neighbour=proposals[q['id']]
        if owners[i]!=1:continue
        p=r['box'];ink=boxes[i][:]
        if short:
            bound=slot_from_brackets(gray,p,ink)
            if not bound:continue
        else:
            x,y,u,v=ink
            # Rejoin a long answer broken into several components along the
            # same row. Stop at the next printed column and at reserved ink.
            if below:
                for j,b in enumerate(boxes):
                    if j==i or j in owners or not u<=b[0]<=u+.038 or b[2]>neighbour:continue
                    if abs(centre(b)-centre(ink))<.009:
                        y,u,v=min(y,b[1]),b[2],max(v,b[3])
            nearby=[l for l in lines if p[0]-.008<=l[0]<=u+(.045 if below else 0)
                    and l[0]<neighbour and l[2]<=neighbour+.001
                    and y+.004<=l[1]<=v+.009 and l[2]>x+.012
                    and (below or l[0]>=p[2]-.017)]
            measured=min(nearby,key=lambda l:abs(l[1]-v)+abs(l[0]-x)*.25,default=None)
            left=min(x-.004,measured[0]) if measured else x-.007
            right=max(u+.007,measured[2]) if measured else u+.014
            # Respect a printed suffix after an inline blank.
            edge=min((s['box'][0] for s in rows if s is not r and s['box'][0]>=u-.005
                      and abs(centre(s['box'])-centre(p))<.008),default=neighbour)
            # An open response belongs on its measured next row.
            if below:edge=neighbour
            bound=[left,min(y,p[1] if not below else y)-.004,min(right,edge),max(v,measured[1] if measured else v)+.004]
        bound=[float(max(0,min(1,d))) for d in bound]
        if not valid_box(bound):continue
        number=r['box'][:]
        if not below:
            # Fitted from the measured item row, never copied from AI coordinates.
            end=p[0]+min(.019,(p[2]-p[0])*.24)
            if short:end=max(bound[2]+.004,end)
            number[0]=max(p[0],bound[2]+.001) if short else p[0]
            number[2]=min(p[2],max(number[0]+.007,end))
        q.update(write_box=bound,bbox=bound[:],number_bbox=number if valid_box(number) else None,
                 prompt_bbox=p[:],layout_source=SOURCE,layout_confirmed=False,
                 ink_row_y=centre(bound),anchor=[(bound[0]+bound[2])/2,centre(bound)])
        for key in ('read_region','choice_slot_box','auto_layout_note','native_binding_conflict',
                    'native_multi_review','pdf_layout_note'):
            q.pop(key,None)
        if short:q['choice_slot_box']=bound[:]

    from core.printed_choices import numbered_slot
    from core.choices import single_letter
    for q in qs:
        # Layout is established before the teacher confirms the grading rubric.
        if q.get('layout_source') or q.get('layout_confirmed'):continue
        if not (choice_question(q) or single_letter(q.get('answer'))):continue
        located=numbered_slot(q,rows,boxes,gray,lines)
        if not located:continue
        bound,number,p=located
        q.update(write_box=bound,bbox=bound[:],choice_slot_box=bound[:],number_bbox=number,
                 prompt_bbox=p[:],layout_source=SOURCE,layout_confirmed=False,
                 anchor=[(bound[0]+bound[2])/2,centre(bound)],ink_row_y=centre(bound))
        for key in ('read_region','auto_layout_note','native_binding_conflict','native_multi_review','pdf_layout_note'):
            q.pop(key,None)

    # Take the midpoint between independently matched rows in the same
    # lane. The neighboring row must never be part of the core writing slot.
    slots=[(q,q['write_box'][:]) for q in qs if q.get('layout_source')==SOURCE]
    for q,box in slots:
        x,y,u,v=box
        cy=centre(box)
        for other,b in slots:
            if other is q or not (max(x,b[0])<min(u,b[2]) and max(y,b[1])<min(v,b[3])):continue
            mid=(cy+centre(b))/2
            if centre(b)>cy:v=min(v,mid)
            elif centre(b)<cy:y=max(y,mid)
        if (y,v)!=(box[1],box[3]) and v-y>.008:
            new_box=[x,y,u,v]
            q.update(write_box=new_box,bbox=new_box[:],anchor=[(x+u)/2,centre(new_box)],ink_row_y=centre(new_box))
            if q.get('choice_slot_box'):q['choice_slot_box']=new_box[:]


def build_layout(questions,pages,samples,progress):
    from core.answer_location import reliable_question
    out=copy.deepcopy(questions)
    report=[]
    for side,page in enumerate(pages,1):
        qs=[q for q in out if q['page']==side]
        clean,mask=prepare_page(page,samples.get(side,()))
        if clean:
            progress(f'教师答案卷第{side}面：核对印刷题干与手写答案框')
            bind_page(qs,clean,mask)
        else:
            for q in qs:
                if q.get('layout_source')=='manual' or q.get('layout_confirmed'):continue
                q['layout_source']=None
                q['auto_layout_note']='黑笔教师卷须先导入至少 5 张可对齐的学生卷，或手工确认题框'
        report.append({'page':side,'local':sum(reliable_question(q) for q in qs),'total':len(qs)})
    return out,report


def aligned_samples(project,batch_id=None):
    """Gather five distinct, independently aligned student pages per side."""
    from core.scan_alignment import prepare_submission
    pages=project['blank']
    needed={side for side,p in enumerate(pages,1)
            if not (p.get('teacher_layout') in ('colour','consensus') and p.get('clean_reference'))}
    result={side:[] for side in needed}
    if not needed:return result
    subs=project.get('submissions',[])
    if len(subs)<MIN_SAMPLES:return result
    seen={side:set() for side in needed}
    from core.image_store import image_base64_hash
    saved={r['submission']:r for r in project.get('runs',[]) if not r.get('comparison_only')
           and r.get('coordinate_space')=='template'}
    shapes={side:decode(pages[side-1]).shape for side in needed}
    for index,sub in enumerate(subs):
        if not needed:break
        if sub.get('excluded') or (batch_id and sub.get('batch_id')!=batch_id):continue
        sides=needed.intersection(sub.get('mapping',()))
        sides={s for s in sides if image_base64_hash(sub['pages'][sub['mapping'].index(s)]) not in seen[s]}
        if not sides:continue
        run=saved.get(index,{})
        cache=run.get('review_pages',{})
        if any(str(s) not in cache or not run.get('registrations',{}).get(str(s),{}).get('alignment_checked') or
               run.get('registrations',{}).get(str(s),{}).get('print_frame') for s in sides):
            try:cache={str(side):view for side,(view,_) in prepare_submission(pages,sub,[]).items()}
            except (ValueError,cv2.error):continue
        for side in sides:
            im=decode(cache[str(side)])
            if im.shape==shapes[side]:
                result[side].append(im)
                seen[side].add(image_base64_hash(sub['pages'][sub['mapping'].index(side)]))
        needed={side for side in needed if len(result[side])<MIN_SAMPLES}
        if not needed:break
    return result


def overlap(a,b,*,iou=False):
    inter=max(0,min(a[2],b[2])-max(a[0],b[0]))*max(0,min(a[3],b[3])-max(a[1],b[1]))
    aa=(a[2]-a[0])*(a[3]-a[1]);ba=(b[2]-b[0])*(b[3]-b[1])
    return inter/(aa+ba-inter if iou else min(aa,ba))


def validate_template_layout_before_batch(project,pages,questions):
    from core.answer_location import reliable_question
    teacher=project.get('teacher_answer_source') or any(map(is_teacher_page,pages))
    issues={};masks={}
    for side,page in enumerate(pages,1):
        if page.get('teacher_layout') in ('colour','consensus') and page.get('clean_reference'):
            raw=decode(page)
            masks[side]=colour_ink(raw) if page['teacher_layout']=='colour' else black_ink(raw,decode(page['clean_reference']))
    def flag(q, text):
        key=q['id']
        issues.setdefault(key,[]).append(text)
    accepted=[]
    for q in questions:
        box=q.get('write_box')
        if not reliable_question(q):flag(q,'书写区尚未可靠定位')
        if q.get('native_binding_conflict') and q.get('layout_source')!='manual':flag(q,'与印刷题号或题组不符')
        if not valid_box(box):
            flag(q,'缺少有效书写框')
            continue
        number=q.get('number_bbox')
        if valid_box(number) and overlap(box,number,iou=True)>.60:flag(q,'书写框覆盖题号')
        if choice_question(q) and box[2]-box[0]<.02:flag(q,'选项书写框过窄')
        for prev,prior in accepted:
            if q['page']==prev['page'] and overlap(box,prior)>.58:
                flag(q,f'与 {prev.get("label",prev["id"])} 书写框重叠')
                flag(prev,f'与 {q.get("label",q["id"])} 书写框重叠')
        accepted.append((q,box))
        mask=masks.get(q['page'])
        if teacher and mask is None and q.get('layout_source')!='manual' and not q.get('layout_confirmed'):
            flag(q,'未生成可验证的教师墨迹底图')
        if mask is not None and str(q.get('answer') or '').strip():
            h,w=mask.shape;x,y,u,v=box
            n=np.count_nonzero(mask[int(y*h):int(np.ceil(v*h)),int(x*w):int(np.ceil(u*w))])
            if n<max(12,.002*(v-y)*(u-x)*h*w):flag(q,'框内未找到足够教师答案墨迹')
    return [(q.get('label',q['id']),issues[q['id']]) for q in questions if q['id'] in issues]
