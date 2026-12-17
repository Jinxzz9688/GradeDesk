"""Conservative layout proposals for paired vocabulary columns followed by a boxed word bank."""
import cv2,numpy as np,re
from core.geometry import decode

def propose(questions,page):
    if not (page.get('image') or page.get('image_ref')):return 0
    groups={}
    for q in questions:
        m=re.search(r'Q(\d+)-(\d+)$',q['id'])
        if not m:return 0
        group=groups.setdefault(m[1],[])
        if int(m[2])!=len(group)+1:return 0
        group.append(q)
    if len(groups)!=3:return 0
    words,gaps,last=groups.values()
    if len(words)%2 or len(words)<4 or len(gaps)<3 or len(last)<3:return 0
    if not all('选择' in q.get('type','') for q in last[:-1]) or not any(k in last[-1].get('type','') for k in ('问答','简答','开放')):return 0
    a=decode(page);h,w=a.shape[:2]
    g=cv2.cvtColor(a,cv2.COLOR_RGB2GRAY)
    mask=cv2.morphologyEx((g<206).astype('uint8'),cv2.MORPH_OPEN,np.ones((1,max(1,int(w*.04))),np.uint8))
    bars=sorted((float(y/h),float(x/w),float((x+l)/w)) for x,y,l,t,n in cv2.connectedComponentsWithStats(mask)[2][1:] if t<h*.006 and .15<y/h<.96)
    wide=[b for b in bars if b[2]-b[1]>.48]
    if len(wide)!=3:return 0
    top,bottom,end=wide
    if not .024<bottom[0]-top[0]<.105 or abs(top[1]-bottom[1])>.012 or abs(top[2]-bottom[2])>.012:return 0
    half=len(words)//2
    short=[b for b in bars if .078<b[2]-b[1]<.36]
    left=[b for b in short if b[0]<top[0] and b[2]<.53]
    right=[b for b in short if b[0]<top[0] and b[1]>.5]
    fill=[b for b in short if bottom[0]<b[0]<end[0]]
    if len(left)!=half or len(right)!=half or len(fill)!=len(gaps):return 0
    if any(abs(l[0]-r[0])>.008 for l,r in zip(left,right)):return 0
    if any(not .014<b[0]-a[0]<.05 for group in [left,right,fill] for a,b in zip(group,group[1:])):return 0
    comps=[(float(x/w),float((y+t/2)/h),float(l/w),float(t/h)) for x,y,l,t,n in cv2.connectedComponentsWithStats((g<165).astype('uint8'))[2][1:] if .006<t/h<.019]
    parens=[]
    for x,y,l,t in comps:
        if not (fill[-1][0]<y<end[0] and abs(x-top[1])<.018 and l<.009 and t>.010):continue
        pair=[u+b for u,v,b,c in comps if .032<u-x<.07 and abs(y-v)<.003 and b<.009 and c>.010]
        if pair:parens.append((y+.009,x,min(pair)))
    parens.sort()
    if len(parens)!=len(last)-1:return 0
    if any(b[0]-a[0]<.025 for a,b in zip(parens,parens[1:])):return 0
    n=0
    for j,(q,(y,x,u)) in enumerate(zip(questions,left+right+fill+parens+[end])):
        if q.get('layout_confirmed') or q.get('layout_source') in ('manual','native_pdf_v084','table_cell_v090') or q.get('answer_slot'):continue
        is_choice=q in last[:-1]
        box=[x,y-.021,u,y+.002]
        q.update(write_box=box,bbox=box[:],ink_row_y=y-.0095,anchor=[(x+u)/2,y-.0095],
                 layout_source='ruled_proposal',layout_confirmed=False,auto_layout_note='根据成组印刷线定位，请核对题目顺序')
        for k in ('number_bbox','choice_slot_box','vision_candidate','read_region'):q.pop(k,None)
        q['read_region']=[max(0,x-(.055 if is_choice else .015)),y-.023,min(1,u+(.085 if q in words else .035)),y+.005]
        if is_choice:q['choice_slot_box']=box[:]
        n+=1
    return n

def refine(qs,pages,report):
    if not isinstance(report,list):return qs,report
    for side,page in enumerate(pages,1):
        items=[q for q in qs if q.get('page')==side]
        if propose(items,page):
            for r in report:
                if r.get('page')==side:r['local']=sum(q.get('layout_source')!='ruled_proposal' for q in items)
    return qs,report
