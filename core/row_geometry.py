"""Printed-row geometry for short fields, independent of worksheet content."""
import re
from difflib import SequenceMatcher

import cv2
import numpy as np

from core.marks import valid_box
from core.regions import read_box,section

PARENS=r'[（(][\s\u3000]*[）)]'
NUMBERED=re.compile(r'^\s*(?:'+PARENS+r'\s*)?(?:[（(]\s*(\d+)\s*[）)]|(\d+)\s*(?:[.．、:：)）]|(?=[_＿]{2,})))')
SHORT=re.compile(r'选择|判断|正误|对错|multiple\s*choice|true\s*(?:/|or|and)\s*false|^(?:choice|tf)$',re.I)


def numbered(text):
    m=NUMBERED.match(text)
    return m.group(1) or m.group(2) if m else None


def normalized_prompt(text):
    from core.pdf_reference import normalized_text
    return normalized_text(re.sub(PARENS,' ',NUMBERED.sub('',text)).split('→',1)[0])


def label_number(q):
    m=re.search(r'(\d+)\s*[)）\]】.．、]?\s*$',str(q.get('label','')))
    return m[1] if m else None


def glyph_runs(gray,box):
    """Horizontal spans of actual ink in a single OCR row, in page fractions."""
    h,w=gray.shape
    x,y,u,v=int(box[0]*w),int(box[1]*h),min(w,int(box[2]*w)+1),min(h,int(box[3]*h)+1)
    mask=(gray[y:v,x:u]<190)
    if not mask.size:return []
    col=np.count_nonzero(mask,axis=0)>=2
    edges=np.flatnonzero(np.diff(np.r_[False,col,False]))
    return [(float((x+a)/w),float((x+b)/w)) for a,b in zip(edges[::2],edges[1::2])]


def ocr_short_field(q,row,gray,peers):
    text=row['text'];p=row['box'];height=p[3]-p[1]
    m=NUMBERED.match(text)
    if not .004<height<.055:return None
    blanks=list(re.finditer(PARENS,text))
    if len(blanks)==1:
        match=blanks[0]; head=not text[:match.start()].strip();tail=not text[match.end():].strip()
        if head and tail:return None
        # OCR does not report per-character coordinates. For a bracket at
        # either edge, identify its two ink traces in the actual blank scan.
        padded=[max(0,p[0]-.004),p[1],min(1,p[2]+.004),p[3]]
        if head or tail:
            padded[1]+=.13*height;padded[3]-=.13*height
        runs=glyph_runs(gray,padded)
        pairs=list(zip(runs,runs[1:]))
        if tail:pairs=pairs[::-1]
        if not(head or tail):
            expected=p[0]+(p[2]-p[0])*(match.start()+match.end())/(2*len(text))
            pairs.sort(key=lambda pair:abs((pair[0][1]+pair[1][0])/2-expected))
        for a,b in pairs[:(3 if head or tail else 4)]:
            gap=b[0]-a[1]; width_limit=max(.012,height*.62)
            if not (.023<=gap<=.085 and max(a[1]-a[0],b[1]-b[0])<=width_limit):continue
            if head and a[0]-p[0]>.015 or tail and p[2]-b[1]>.015:continue
            if not(head or tail) and abs((a[1]+b[0])/2-expected)>.026:continue
            return ([a[1]-.001,max(0,p[1]-.003),b[0]+.001,min(1,p[3]+.003)],'ocr_parentheses_v096')
        # If punctuation was seen but could not be measured, use a short
        # edge-anchored band rather than the entire OCR text box.
        if head or tail:
            span=min(.045,max(.018,height*1.9))
            x,u=(p[0],min(p[2],p[0]+span)) if head else (max(p[0],p[2]-span),p[2])
            return ([x,max(0,p[1]-.004),u,min(1,p[3]+.004)],'ocr_short_lane_v096')
    if m and not blanks and SHORT.search(q.get('type','')):
        # Unknown left/right arrangement is a candidate only. Prefer the
        # narrow blank immediately after the printed statement, before peers.
        y=(p[1]+p[3])/2
        edge=min((r['box'][0] for r in peers if r is not row and r['box'][0]>=p[2]-.002
                  and abs((r['box'][1]+r['box'][3])/2-y)<height*.6),default=.95)
        x,u=p[2]+.007,min(edge-.003,p[2]+max(.035,height*2.4),.975)
        if u-x<.018:
            edge=max((r['box'][2] for r in peers if r is not row and r['box'][2]<p[0]
                      and abs((r['box'][1]+r['box'][3])/2-y)<height*.6),default=.025)
            u,x=p[0]-.006,max(edge+.003,p[0]-max(.035,height*2.4))
        if u-x>=.017:return ([x,max(0,p[1]-.003),u,min(1,p[3]+.004)],'ocr_short_lane_v096')
    return None


def locate_short_rows(questions,page,rows):
    """Match by printed text plus question number; ignore old AI coordinates."""
    from core.answer_location import reliable_question
    from core.geometry import decode
    gray=None; used=set()
    for q in questions:
        if q.get('native_binding_conflict') or q.get('native_multi_review') or (reliable_question(q) and
           (q.get('layout_source')=='manual' or q.get('answer_slot') or q.get('pdf_geometry_kind') in ('parentheses','underline','cell'))):continue
        target=normalized_prompt(q.get('prompt',''));label=label_number(q)
        if not label or len(target)<5:continue
        ranks=[]
        for i,row in enumerate(rows):
            if i in used or row['score']<.74 or numbered(row['text'])!=label:continue
            actual=normalized_prompt(row['text'])
            if not actual:continue
            similarity=SequenceMatcher(None,target,actual).ratio()
            if similarity>=.86:ranks.append((similarity,i,row))
            if not SHORT.search(q.get('type','')) or re.search(PARENS,row['text']):continue
            a=row['box'];height=a[3]-a[1]
            # A wrapped statement ends in a separate OCR row. Require a
            # measured horizontal continuation and a matching full statement.
            below=[(j,z) for j,z in enumerate(rows) if j not in used and j!=i and z['score']>=.74
                and not numbered(z['text']) and re.search(PARENS,z['text'])
                and -.002<=z['box'][1]-a[3]<=min(.026,max(.011,height*1.35))
                and a[0]-.015<=z['box'][0]<=a[0]+.10 and z['box'][2]<=a[2]+.04]
            for j,z in below:
                score=SequenceMatcher(None,target,actual+normalized_prompt(z['text'])).ratio()
                if score>=.90 and score>similarity+.015:ranks.append((score+.12,j,z))
        ranks.sort(key=lambda t:t[0],reverse=True)
        if not ranks or (len(ranks)>1 and ranks[0][0]-ranks[1][0]<.08):continue
        _,i,row=ranks[0]
        if gray is None:gray=cv2.cvtColor(decode(page),cv2.COLOR_RGB2GRAY)
        res=ocr_short_field(q,row,gray,rows)
        if not res:continue
        b,source=res
        if not valid_box(b):continue
        p=row['box']
        q.update(write_box=b,bbox=b[:],prompt_bbox=p[:],layout_source=source,
                 ink_row_y=(b[1]+b[3])/2,anchor=[(b[0]+b[2])/2,(b[1]+b[3])/2])
        q.pop('read_region',None)
        if source=='ocr_parentheses_v096':
            if SHORT.search(q.get('type','')):q['choice_slot_box']=b[:]
            q.pop('auto_layout_note',None)
        else:q['auto_layout_note']='已找到印刷题干；未测到明确答题符号，位置是候选'
        used.add(i)
    return questions


def tighten_rows(questions):
    """Separate overlapping automatic core boxes without narrowing read windows."""
    from core.answer_location import ink_row_center,reliable_question
    originals={q['id']:q['write_box'][:] for q in questions if valid_box(q.get('write_box'))}
    measured=[]
    for q in questions:
        b=originals.get(q['id']);p=q.get('prompt_bbox')
        if not b or not valid_box(p) or q.get('answer_slot') or q.get('layout_source')=='manual' or not reliable_question(q):continue
        center=ink_row_center(q)
        measured.append((q,b,center))
    for q,b,center in measured:
        lo,hi=b[1],b[3]
        for other,c,cy in measured:
            if q is other or section(q)!=section(other) or not .005<abs(center-cy)<.095:continue
            if min(b[2],c[2])-max(b[0],c[0])<.3*min(b[2]-b[0],c[2]-c[0]):continue
            if min(b[3],c[3])<=max(b[1],c[1]):continue
            mid=(center+cy)/2
            if cy>center:hi=min(hi,mid)
            else:lo=max(lo,mid)
        q['ink_row_y']=center
        if hi-lo>=.004 and (lo!=b[1] or hi!=b[3]):
            old=read_box(q)
            q['read_region']=[min(old[0],b[0]),min(old[1],b[1]-.004),max(old[2],b[2]),max(old[3],b[3]+.004)]
            q['read_region']=[max(0,min(1,x)) for x in q['read_region']]
            q['write_box']=[b[0],lo,b[2],hi];q['bbox']=q['write_box'][:]
            q['anchor']=[(b[0]+b[2])/2,(lo+hi)/2]
            q['ink_row_y']=ink_row_center(q)
    return questions
