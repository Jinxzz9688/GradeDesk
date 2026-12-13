"""Independent, overlapping read windows and optional ruled-table calibration."""
import copy
import cv2
import numpy as np
from core.marks import valid_box
from core.geometry import decode


def read_box(q):
    if valid_box(q.get('read_region')):return q['read_region'][:]
    b=q['write_box'];px,py=q.get('read_padding',[.03,.025])
    return [max(0,b[0]-px),max(0,b[1]-py),min(1,b[2]+px),min(1,b[3]+py)]


def limit_horizontal(q, peers, slot, region):
    """Keep horizontal search out of another answer on the same printed row."""
    if q.get('answer_slot'):
        return [slot[0],region[1],slot[2],region[3]]
    left,top,right,bottom=region
    for peer in peers:
        if peer['id']==q['id'] or peer.get('page')!=q.get('page'):continue
        box=peer.get('choice_slot_box') or peer.get('write_box')
        if not valid_box(box):continue
        overlap=min(slot[3],box[3])-max(slot[1],box[1])
        if overlap < .30*min(slot[3]-slot[1],box[3]-box[1]):continue
        if box[2]<=slot[0]:left=max(left,(slot[0]+box[2])/2)
        if box[0]>=slot[2]:right=min(right,(slot[2]+box[0])/2)
    return [left,top,right,bottom]


def section(q):
    return (q['page'],q['id'].rsplit('-',1)[0])


def table_proposal(questions,selected,page):
    """Only propose complete regular sequences; caller previews before saving."""
    qs=[q for q in questions if section(q)==section(selected) and valid_box(q.get('write_box'))]
    rows=[]
    for q in sorted(qs,key=lambda q:q['write_box'][1]):
        y=q['write_box'][1]
        if not rows or abs(y-rows[-1][0]['write_box'][1])>.008:rows.append([])
        rows[-1].append(q)
    if len(rows)<3 or max(map(len,rows))<2:raise ValueError('本组不是可确认的多列表格，请直接拖框调整；不会猜测行距。')
    a=decode(page);h,w=a.shape[:2];g=cv2.cvtColor(a,cv2.COLOR_RGB2GRAY);ys=[]
    binary=cv2.threshold(g,225,255,cv2.THRESH_BINARY_INV)[1]
    for length,gap,votes in [(int(w*.29),12,90),(int(w*.6),35,90),(int(w*.6),25,120)]:
        lines=cv2.HoughLinesP(binary,1,np.pi/720,votes,minLineLength=length,maxLineGap=gap)
        if lines is None:continue
        for x,y,u,v in lines[:,0]:
            if u==x or abs((v-y)/(u-x))>.025:continue
            ys.append(float(y+(w/2-x)*(v-y)/(u-x))/h)
    clusters=[]
    for y in sorted(ys):
        if not clusters or y-clusters[-1][-1]>.004:clusters.append([])
        clusters[-1].append(y)
    ys=[float(np.median(c)) for c in clusters];n=len(rows);candidates=[]
    for start in range(len(ys)-n):
        distance=abs(ys[start]-rows[0][0]['write_box'][1])
        if distance>.08:continue
        for second in range(start+1,min(start+4,len(ys))):
            pitch=ys[second]-ys[start]
            if not .015<pitch<.07:continue
            bounds=[ys[start],ys[second]]
            for step in range(2,n+1):
                choices=[y for y in ys if y>bounds[-1]+pitch*.5 and abs(y-(ys[start]+step*pitch))<pitch*.14]
                if not choices:break
                bounds.append(min(choices,key=lambda y:abs(y-(ys[start]+step*pitch))))
            if len(bounds)!=n+1:continue
            d=np.diff(bounds)
            if np.std(d)/np.mean(d)>.10:continue
            candidates.append((distance+float(np.std(d)),bounds))
    if not candidates:raise ValueError('没有检测到本组完整、规则的表格线。原框保持不变，请拖框调整。')
    candidates.sort();bounds=candidates[0][1];out=copy.deepcopy(questions);byid={q['id']:q for q in out}
    for i,row in enumerate(rows):
        for old in row:
            q=byid[old['id']];b=q['write_box'];q['write_box']=[b[0],max(0,bounds[i]-.003),b[2],min(1,bounds[i+1]+.003)]
            q['bbox']=q['write_box'][:];q['layout_confirmed']=False
            q['anchor']=[(b[0]+b[2])/2,(bounds[i]+bounds[i+1])/2]
            if valid_box(q.get('number_bbox')):
                b=q['number_bbox'];cy=(bounds[i]+bounds[i+1])/2;hh=min((b[3]-b[1])/2,(bounds[i+1]-bounds[i])*.35)
                q['number_bbox']=[b[0],cy-hh,b[2],cy+hh]
    return out,len(qs)
