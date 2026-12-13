"""Measured table cells and inline gaps; no worksheet-specific text or coordinates."""
import re,copy
import numpy as np,cv2
from core.geometry import decode
from core.pdf_reference import normalized_text

def merged_rows(rows):
    groups=[]
    for r in sorted(rows,key=lambda r:(r['box'][1]+r['box'][3])/2):
        cy=(r['box'][1]+r['box'][3])/2
        g=next((g for g in groups if abs(g[0]-cy)<.006),None)
        if g is None:g=[cy,[]];groups.append(g)
        g[1].append(r)
    result=[]
    for _,rs in groups:
        rs=sorted(rs,key=lambda r:r['box'][0]);b=[min(r['box'][0] for r in rs),min(r['box'][1] for r in rs),max(r['box'][2] for r in rs),max(r['box'][3] for r in rs)]
        result.append({'text':' '.join(r['text'] for r in rs),'score':min(r['score'] for r in rs),'box':b,'parts':rs})
    return result

def key(s):return normalized_text(re.sub(r'^\s*\d+[.．、]?\s*','',s).replace('→',''))

def anchor_text(q):return q.get('prompt','').split('→')[0]

def verticals(page):
    a=decode(page);h,w=a.shape[:2];gray=cv2.cvtColor(a,cv2.COLOR_RGB2GRAY);mask=cv2.threshold(gray,210,255,cv2.THRESH_BINARY_INV)[1]
    ls=cv2.HoughLinesP(mask,1,np.pi/720,40,minLineLength=int(h*.09),maxLineGap=12);out=[]
    if ls is not None:
        for x,y,u,v in ls.reshape(-1,4):
            if abs(x-u)/w>.006:continue
            out.append([(x+u)/2/w,min(y,v)/h,max(y,v)/h])
    return out

def repair_page_numbers(qs,allrows):
    for q in qs:
        if q.get('layout_source') in ('manual','table_cell_v090','native_pdf_v084','ocr_print_anchor_v095'):continue
        target=key(anchor_text(q))
        if len(target)<8:continue
        matches=[side for side,rows in enumerate(allrows,1) if any(key(r['text'])==target for r in rows)]
        if len(matches)==1 and q['page']!=matches[0]:
            q['previous_model_page']=q['page'];q['page']=matches[0];q['layout_source']=None

def locate(qs,page,rows,lines):
    out=copy.deepcopy(qs);vs=verticals(page);merged=merged_rows(rows)
    for q in out:
        if q.get('native_binding_conflict') or q.get('layout_source') in ('manual','native_pdf_v084','table_cell_v090','ocr_print_anchor_v095','ocr_parentheses_v096','ocr_short_lane_v096'):continue
        target=key(anchor_text(q));found=[r for r in merged if key(r['text'])==target and r['score']>=.8];box=None;parts=[]
        # A unique short label inside a ruled table anchors the row, even if LLM expands the prompt.
        cells=[]
        for r in rows:
            word=r['text'].strip();b=r['box'];cy=(b[1]+b[3])/2
            if not re.fullmatch(r'[A-Za-z][A-Za-z -]{1,25}',word) or not re.search(r'(?<![A-Za-z])'+re.escape(word)+r'(?![A-Za-z])',q.get('prompt',''),re.I):continue
            xs=[]
            for x,y,y1 in sorted(vs):
                if y<=cy<=y1 and not any(abs(x-old)<.01 for old in xs):xs.append(x)
            right=[x for x in xs if x>b[2]];left=[x for x in xs if x<b[0]]
            if not left:
                left=[l[0] for l in lines if l[0]<b[0] and l[2]-l[0]>.5 and abs(l[1]-cy)<.025]
            if not left or len(right)<2:continue
            edges=sorted({round(l[1],4) for l in lines if l[0]<=max(left)+.025 and l[2]>=right[1]-.025})
            top=max((y for y in edges if y<cy),default=None);bottom=min((y for y in edges if y>cy),default=None)
            if top is not None and bottom is not None and .01<bottom-top<.08:cells.append([right[0]+.003,top+.002,right[-1]-.003,bottom-.002])
        if len(cells)==1:box=cells[0]
        elif len(found)==1:
            r=found[0];b=r['box']
            if re.search(r'[（(]\s*[)）]',r['text']):
                q['write_box']=b[:];q['bbox']=b[:];q['layout_source']='ocr_prompt_only';q['auto_layout_note']='已定位题干，但括号内作答空间需确认';continue
            cy=(b[1]+b[3])/2
            if '→' in q.get('prompt',''):
                nextrows=[rr for rr in merged if rr['box'][1]>b[3]-.002 and rr['box'][1]<b[3]+.04]
                rr=next((rr for rr in nextrows if '→' in rr['text']),None)
                if rr:b=rr['box'];cy=(b[1]+b[3])/2
            parts=[l for l in lines if l[0]>=b[0]-.01 and l[2]<=b[2]+.02 and cy<=l[1]<=b[3]+.008 and l[2]-l[0]>.055]
            if parts:
                box=[min(l[0] for l in parts),min(l[1] for l in parts)-max(.014,b[3]-b[1]),max(l[2] for l in parts),max(l[1] for l in parts)+.005]
        if box:
            q['write_box']=[max(0,min(1,float(x))) for x in box];q['bbox']=q['write_box'][:];q['layout_source']='local_structure_v086';q.pop('auto_layout_note',None)
            q['read_region']=[max(0,box[0]-.015),max(0,box[1]-.012),min(1,box[2]+.015),min(1,box[3]+.012)]
    return out
