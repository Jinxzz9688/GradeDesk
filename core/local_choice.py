"""Offline single-glyph reading with a conservative handoff to visual grading."""
from pathlib import Path
from threading import Lock

import cv2
import numpy as np

from core.choices import choice_key,has_choice_rubric
from core.marks import valid_box
from core.ownership import anchor,focused_window,neighbor_owns
from core.answer_location import reliable_question
from core.revisions import rewrite_search_window

_lock=Lock()
_reader=None


def read_glyph(pixels):
    global _reader
    # Two presentations must give the same single character without a dictionary hint.
    views=[cv2.copyMakeBorder(pixels,p,p,p,p,cv2.BORDER_CONSTANT,value=(255,255,255)) for p in (3,8)]
    with _lock:
        if _reader is None:
            import rapidocr
            from rapidocr import RapidOCR
            models=Path(rapidocr.__file__).parent/'models'
            files={kind:list(models.glob('*'+kind+'*.onnx')) for kind in ('rec','det','cls')}
            if any(len(paths)!=1 for paths in files.values()):
                raise OSError('本地 OCR 模型文件不可用')
            paths={kind.capitalize()+'.model_path':str(files[kind][0]) for kind in files}
            _reader=RapidOCR(params={**paths,'EngineConfig.onnxruntime.intra_op_num_threads':2,
                                     'EngineConfig.onnxruntime.inter_op_num_threads':1})
        result=_reader.recognize_txt(views)
    if result.txts is None or result.scores is None or len(result.txts)!=2 or len(result.scores)!=2:return None
    if not all(score>=.985 for score in result.scores):return None
    words=[v.strip().upper() for v in result.txts]
    return words[0] if words[0]==words[1] and words[0] in ('A','B','C','D','T','F') else None


def local_choice(q,peers,ink,scan,ref,rect):
    e=ink.get(q['id'],{});box=e.get('ink_bbox');slot=anchor(q)
    if (not has_choice_rubric(q) or not reliable_question(q) or q.get('auto_layout_note')
        or q.get('native_multi_review') or not valid_box(slot) or not valid_box(box)
        or e.get('ink_state')!='ink' or e.get('ink_recovered') or e.get('ink_review_reason')
        or e.get('ink_core_fraction',0)<.99 or neighbor_owns(box,q,peers,ink)):return None
    x,y,u,v=box
    if not (slot[0]<=x<u<=slot[2] and slot[1]<=y<v<=slot[3]):return None
    # Look beyond the slot for other strokes before reading the isolated glyph.
    area=focused_window(q,rewrite_search_window(q,peers,False),peers,ink,keep_rewrite_margin=True)
    h,w=scan.shape[:2]
    ox,oy,ex,ey=[round(z*(h if i%2 else w)) for i,z in enumerate(area)]
    source=scan[oy:ey,ox:ex].min(axis=2)
    bg=ref[oy:ey,ox:ex].min(axis=2)
    radius=max(2,round(w*.003))
    background=cv2.erode(bg,np.ones((2*radius+1,2*radius+1),np.uint8))
    mask=((background.astype('int16')-source>40)&(source<195)).astype('uint8')
    img=cv2.cvtColor(np.where(mask,source,255).astype('uint8'),cv2.COLOR_GRAY2RGB)
    _,_,stats,_=cv2.connectedComponentsWithStats(mask,connectivity=8)
    strokes=[s for s in stats[1:] if s[4]>=max(6,round(h*w*.000006)) and s[3]>=3]
    if len(strokes)!=1:return None
    a,b,width,height,count=map(int,strokes[0])
    if not (7<=height<=h*.052 and 3<=width<=w*.05 and .15<=width/height<=1.55 and
            .10<=count/(width*height)<=.67):return None
    if max(abs((a+ox)-x*w),abs((a+width+ox)-u*w),abs((b+oy)-y*h),abs((b+height+oy)-v*h))>3:return None
    glyph=read_glyph(img[b:b+height,a:a+width])
    allowed='TF' if choice_key(q) in ('T','F') else 'ABCD'
    if not glyph or glyph not in allowed:return None
    coords=[(z-rect[i%2])/(rect[i%2+2]-rect[i%2]) for i,z in enumerate(box)]
    if not valid_box(coords):return None
    return dict(id=q['id'],transcription=glyph,uncertain=False,is_blank=False,answer_bbox=coords,
                local_choice_ocr=True,note='本地 OCR 两种留白读法一致，笔迹位于本题框内')


def corroborated_choice(q,reading,peers,scan,ref):
    """Recheck a stored transcription against one independently readable in-slot glyph."""
    from core.choices import single_letter
    from core.ownership import separate_choice_ink
    expected=single_letter(reading)
    box=anchor(q)
    if (not expected or not has_choice_rubric(q) or not reliable_question(q) or not valid_box(box)
        or q.get('native_multi_review') or q.get('auto_layout_note')
        or separate_choice_ink(q,peers,scan,ref)):return None
    h,w=scan.shape[:2]
    x,y,u,v=[round(z*n) for z,n in zip(box,(w,h,w,h))]
    if u-x<5 or v-y<7:return None
    src=scan[y:v,x:u].min(axis=2)
    bg=ref[y:v,x:u].min(axis=2)
    radius=max(2,round(w*.003))
    bg=cv2.erode(bg,np.ones((radius*2+1,radius*2+1),np.uint8))
    mask=((bg.astype(np.int16)-src>40)&(src<195)).astype(np.uint8)
    _,_,stats,_=cv2.connectedComponentsWithStats(mask,connectivity=8)
    parts=[tuple(map(int,c)) for c in stats[1:] if c[4]>=5]
    if not parts:return None
    a,b,d,e,n=max(parts,key=lambda c:c[4])
    if (n<.94*sum(c[4] for c in parts) or n<12 or e<7 or not .15<d/e<1.55
        or not .10<n/(d*e)<.67 or a<1 or b<1 or a+d>=u-x or b+e>=v-y):return None
    glyph=np.where(mask,src,255).astype(np.uint8)[b:b+e,a:a+d]
    # Extra closed loops are a common trace of writing over an old letter.
    contours,tree=cv2.findContours((glyph<195).astype(np.uint8),cv2.RETR_CCOMP,cv2.CHAIN_APPROX_SIMPLE)
    holes=sum(node[3]>=0 and cv2.contourArea(c)>=max(2,d*e*.006)
              for c,node in zip(contours,tree[0])) if tree is not None else 0
    if holes>{'A':1,'B':2,'D':1}.get(expected,0):return None
    if read_glyph(cv2.cvtColor(glyph,cv2.COLOR_GRAY2RGB))!=expected:return None
    return [(x+a)/w,(y+b)/h,(x+a+d)/w,(y+b+e)/h]
