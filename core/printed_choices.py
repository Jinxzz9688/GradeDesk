"""Recover separately numbered lines and bracketed option lists on teacher scans."""
from difflib import SequenceMatcher
import re

import cv2
import numpy as np

from core.row_geometry import label_number

_LEAD=re.compile(r'^[\s()（）]*(\d{1,3})\s*[.．、:：)）]\s*(.*)$')
_DIGIT=re.compile(r'^\s*(\d{1,3})[.．、]?\s*$')


def _text(s):
    return ''.join(c for c in s.casefold() if c.isalnum())


def _matches(q,text):
    s=_text(text)
    t=_text(_LEAD.sub(r'\2',q.get('prompt','')))
    return min(len(s),len(t))>=5 and (s in t or SequenceMatcher(None,s,t).ratio()>=.83)


def _bracket(gray,row,ink):
    """Find full-height printed parentheses. Ignore specks and residual red in between."""
    h,w=gray.shape
    mid=(ink[0]+ink[2])/2
    a,b=max(0,int((mid-.052)*w)),min(w,round((mid+.052)*w))
    y,v=int(row[1]*h),round(row[3]*h)
    if v-y<9 or b-a<10:return
    patch=cv2.GaussianBlur(gray[y:v,a:b],(5,5),1.1)
    _,_,stats,_=cv2.connectedComponentsWithStats((patch<150).astype(np.uint8))
    spans=sorted(((x+a)/w,(x+dx+a)/w) for x,_,dx,dy,n in stats[1:]
                 if dy>=(v-y)*.44 and .0015*w<=dx<=.014*w and n>=12)
    left=[u for x,u in spans if u<mid-.009 and u<=ink[0]+.004]
    right=[x for x,u in spans if x>mid+.009 and x>=ink[2]-.004]
    if left and right and .023<=right[0]-left[-1]<=.075:
        return float(left[-1]-.001),float(right[0]+.001)


def numbered_slot(q,rows,boxes,gray,lines):
    """Require printed number + content or option anchors + one same-row teacher mark."""
    label=label_number(q)
    if not label:return
    options=[]
    for r in rows:
        if r.get('score',0)<.76:continue
        text=r['text'].strip()
        p=r['box']
        height=p[3]-p[1]
        cy=(p[1]+p[3])/2
        if not .005<=height<=.045:continue
        def same_line(b):
            return abs((b[1]+b[3])/2-cy)<.55*height
        peers=[s for s in rows if s is not r and s.get('score',0)>=.74 and same_line(s['box'])]
        standalone=_DIGIT.fullmatch(text)
        m=standalone or _LEAD.match(text)
        if not m or m[1]!=label:continue
        if standalone:
            # A numbered underline in a table has a separate printed prompt.
            if not any(_matches(q,s['text']) for s in peers):continue
            spans=[(x,u) for x,y,u in lines if abs(x-p[2])<.012 and .04<u-x<.34
                   and cy-.002<=y<=p[3]+.005]
            if len(spans)!=1:continue
            x,u=spans[0]
            candidates=[b for b in boxes if same_line(b) and x-.005<b[0]<b[2]<u+.005]
            if len(candidates)!=1:continue
            ink=candidates[0]
            number=p[:]
            slot=(x,u)
        else:
            option=bool(re.match(r'A\s*[.．、]',m[2],re.I))
            if option:
                # A cloze passage and its separately printed choice row have
                # different text. Check B and C on this row and the stem number.
                cols=[s for s in peers if s['box'][0]>p[2]]
                marks=[s['text'].strip().upper()[:1] for s in cols
                       if re.match(r'^[BC]\s*[.．、]',s['text'].strip(),re.I)]
                prompt=q.get('prompt','')
                if not ('B' in marks and 'C' in marks and
                        (re.search(r'(?<!\d)'+label+r'\s*[.．)）]?\s*[_＿]{2,}',prompt)
                         or _matches(q,m[2]))):continue
            elif not _matches(q,m[2]):continue
            candidates=[b for b in boxes if same_line(b) and .002<b[2]-b[0]<.055
                        and b[3]-b[1]>=.35*height and p[0]-.075<b[0]<p[0]+.055]
            if len(candidates)!=1:continue
            ink=candidates[0]
            slot=_bracket(gray,p,ink)
            if not slot:continue
            number=[slot[1]+.002,p[1],min(p[2],slot[1]+.024),p[3]]
            if number[2]<=number[0]:continue
        bound=[slot[0],max(0,min(p[1],ink[1])-.0015),
               slot[1],min(1,max(p[3],ink[3])+.0015)]
        options.append((bound,number,p))
    return options[0] if len(options)==1 else None
