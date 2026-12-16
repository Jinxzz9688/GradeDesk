"""Match complete numbered sequences to printed brackets and inline gaps."""
import re
from collections import defaultdict
import cv2
import numpy as np
from core.geometry import decode


def group(q):
    m=re.match(r'([一二三四五六七八九十]+|\d+)[、.．]',q.get('group',''))
    return m[1] if m else q.get('group','')


def collapse_options(qs):
    banks=defaultdict(list)
    for q in qs:
        key=q.get('label','').strip(' .、')
        if (re.fullmatch('[A-H]',key) and q.get('answer')==key and
                re.match('选项\\s*'+key,q.get('prompt','')) and not q.get('confirmed')):
            banks[group(q),q['page']].append(q)
    drop=set()
    for (g,page),bank in banks.items():
        targets=[q for q in qs if g and group(q)==g and q['page']!=page and re.match(r'^\d+',q.get('label',''))]
        if len(bank)<2 or not targets or not all(re.search('对话|还原|选句',q.get('type','')+q.get('group','')) for q in targets):continue
        for q in targets:
            q['cross_page_options']=[item['prompt'] for item in bank]
        drop.update(id(q) for q in bank)
    return [q for q in qs if id(q) not in drop]


def locate_rows(qs,page,rows):
    if not rows or page.get('native_fields'):return
    from core.row_geometry import label_number, measure_number_bbox
    from core.marks import valid_box
    gray=cv2.cvtColor(decode(page),cv2.COLOR_RGB2GRAY)
    h,w=gray.shape
    bits=(gray<192).astype('uint8')
    comps=cv2.connectedComponentsWithStats(bits)[2][1:]
    sticks=[(x/w,(y+b/2)/h,(x+a)/w) for x,y,a,b,n in comps
            if .007<h**-1*b<.019 and .0018<a/w<.010 and n>14]
    mask=cv2.morphologyEx(bits,cv2.MORPH_CLOSE,np.ones((1,max(2,w//500)),np.uint8))
    lines=cv2.morphologyEx(mask,cv2.MORPH_OPEN,np.ones((1,int(w*.045)),np.uint8))
    bars=[(x/w,y/h,(x+a)/w) for x,y,a,b,n in cv2.connectedComponentsWithStats(lines)[2][1:]
          if a<w*.85 and b<h*.005]
    rr=sorted([((r['box'][1]+r['box'][3])/2,r['box'][0],r['box'][2],r['text'].strip(),r['box']) for r in rows])
    sections=defaultdict(list)
    for q in qs:sections[group(q)].append(q)
    heading_pat=re.compile(r'^(?:[（(]\s*([一二三四五六七八九十]+)\s*[)）]|([一二三四五六七八九十]+|[IVX]+)\s*[、.．])')
    for g,items in sections.items():
        nums=[]
        for q in items:
            n=label_number(q)
            if not n or not n.isdecimal():nums=[];break
            nums.append(int(n))
        # Accept any consecutive numbering sequence (1..5, 6..10, 11..15, etc.) with >=2 items.
        if len(items)<2 or len(nums)!=len(items) or any(b!=a+1 for a,b in zip(nums,nums[1:])):continue
        headings=[]
        for y,x,u,s,_ in rr:
            if x>=.35:continue
            hm=heading_pat.match(s)
            if hm:headings.append((y,hm.group(1) or hm.group(2)))
        start=next((y for y,k in headings if k==g),0)
        end=next((y for y,k in headings if y>start),1)
        region=[r for r in rr if start<r[0]<end]
        matches=[]
        for num,q in zip(nums,items):
            ns=str(num)
            pat=r'(?<!\d)(?:[(（]\s*'+ns+r'\s*[)）]|'+ns+r'\s*[.．、)）])(?!\d)'
            hits=[r for r in region if re.search(pat,r[3])]
            if len(hits)!=1:
                # Fallback: standalone bare number right before an inline underline (e.g. "4")
                bare=[r for r in region if re.fullmatch(ns,r[3].strip())]
                if len(bare)==1:hits=bare
                else:matches.append(None);continue
            y,x,u,s,pbox=hits[0]
            m=re.search(pat,s) or re.search(r'(?<!\d)'+ns+r'(?!\d)',s)
            if re.search(r'[)）]\s*'+ns+r'\s*[.．、)）]?',s) and x<.35:
                possible=[(a,c) for a,b,c in sticks if abs(b-y)<.006 and x-.095<a<x+.075]
                pairs=[(a,d) for a,c in possible for e,d in possible if .024<=d-a<=.095 and abs(e-x)<.070]
                if not pairs:
                    matches.append(None);continue
                a,d=min(pairs,key=lambda pair:abs(pair[1]-x))
                matches.append((a,y,d,True,pbox,s,ns))
            else:
                # Estimate x right after "num." inside merged OCR lines like "It's a flying 4. __(machine)..."
                est_u=x+(u-x)*(m.end()/max(1,len(s))) if m else u
                opts=[(a,b,d) for a,b,d in bars if .002<b-y<.014 and x<a and abs(a-est_u)<=.14 and a>=est_u-.08]
                if not opts:
                    opts=[(a,b,d) for a,b,d in bars if .002<b-y<.014 and x<a and a>=u-.08]
                if not opts and u>.74:
                    opts=[(a,b,d) for a,b,d in bars if .014<b-y<.042 and abs(a-x)<.06]
                if not opts:
                    # Next-line sentence blank directly below the numbered prompt
                    opts=[(a,b,d) for a,b,d in bars if .014<b-y<.045 and abs(a-x)<.06 and d-a>=.12]
                if opts:
                    a,b,d=min(opts,key=lambda z:abs(z[0]-est_u))
                    matches.append((a,b,d,False,pbox,s,ns))
                elif re.fullmatch(ns+r'[.．、]?',s):
                    d=min((a for b,a,_,_,_ in region if abs(b-y)<.006 and a>u+.045),default=0)
                    if not .05<d-u<.22:
                        matches.append(None);continue
                    matches.append((u,pbox[3],d,False,pbox,s,ns))
                else:
                    matches.append(None)
        found=[(q,m) for q,m in zip(items,matches) if m is not None]
        min_needed=len(items) if len(items)==2 else max(3,int(np.ceil(len(items)*.6)))
        if len(found)<min_needed:continue
        if any(b[1]-a[1]<.014 for (_,a),(_,b) in zip(found,found[1:])):continue
        if any(m[3] for _,m in found) and (not all(m[3] for _,m in found) or np.ptp([m[0] for _,m in found])>.018):continue
        for q,(a,y,d,bracket,pbox,s,num_str) in found:
            if q.get('layout_confirmed') or q.get('layout_source') in ('manual','native_pdf_v084','table_cell_v090'):continue
            row_h=max(.014,pbox[3]-pbox[1])
            if bracket:
                y0=max(0.0,min(pbox[1],y-.009)-.0015)
                y1=min(1.0,max(pbox[3],y+.009)+.0015)
                cy=(y0+y1)/2
                box=[float(a),float(y0),float(d),float(y1)]
                read_reg=[max(0.0,a-.035),max(0.0,y0-.002),min(1.0,d+.018),min(1.0,y1+.002)]
            else:
                y0=max(0.0,y-max(.017,row_h*1.12))
                y1=min(1.0,y+.004)
                cy=(y0+y1)/2
                box=[float(a),float(y0),float(d),float(y1)]
                read_reg=[max(0.0,a-.035),max(0.0,y0-.004),min(1.0,d+.020),min(1.0,y1+.004)]
            q.update(write_box=box,bbox=box[:],prompt_bbox=pbox[:],anchor=[float((a+d)/2),float(cy)],ink_row_y=float(cy),
                     read_region=read_reg,
                     layout_source='ocr_parentheses_v096' if bracket else 'ocr_print_anchor_v095')
            q.pop('auto_layout_note',None)
            if bracket:q['choice_slot_box']=box[:]
            num_box=measure_number_bbox(gray,num_str,pbox,box,bracket=bracket,prompt_text=s,after_x=d if bracket else None)
            if valid_box(num_box):q['number_bbox']=num_box
            else:q.pop('number_bbox',None)
