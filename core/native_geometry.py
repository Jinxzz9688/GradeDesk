"""Read printable answer geometry directly from PDF characters and vector paths."""
import re
from collections import defaultdict

import fitz
from core.row_geometry import NUMBERED as NUMBER, PARENS

BLANK = re.compile(r'[_＿]{2,}|'+PARENS)
HEADING = re.compile(r'^\s*[一二三四五六七八九十]+[、.．]')
SLOT_KINDS = ('underline', 'parentheses', 'vector_line', 'cell')


def union(boxes):
    return [min(b[0] for b in boxes), min(b[1] for b in boxes),
            max(b[2] for b in boxes), max(b[3] for b in boxes)]


def text_rows(pg):
    rows = []
    for block in pg.get_text('rawdict')['blocks']:
        for line in block.get('lines', ()):
            if line.get('dir', (1,0))[0] < .95:
                continue
            chars = [c for span in line['spans'] for c in span['chars']]
            if chars:
                rows.append(dict(text=''.join(c['c'] for c in chars), chars=chars,
                                 box=union([c['bbox'] for c in chars])))
    return sorted(rows,key=lambda r:(r['box'][1],r['box'][0]))


def joined_bracket_rows(rows):
    """Reconnect split PDF fragments only where their punctuation proves a slot."""
    remaining=list(rows);out=[]
    while remaining:
        row=remaining.pop(0); b=row['box'];cy=(b[1]+b[3])/2
        same=[row]+[r for r in remaining if abs((r['box'][1]+r['box'][3])/2-cy)
                    <= max(2.5,(b[3]-b[1])*.30)]
        same.sort(key=lambda r:r['box'][0]);i=same.index(row)
        merged=False
        for left in range(max(0,i-2),i+1):
            for right in range(i+1,min(len(same),left+4)+1):
                comb=same[left:right]
                if len(comb)<2:continue
                if any(not -1<=z['box'][0]-a['box'][2]<=max(29,(b[3]-b[1])*2.2) for a,z in zip(comb,comb[1:])):continue
                text=''.join(r['text'] for r in comb)
                m=NUMBER.match(text)
                if not m or not re.search(PARENS,text):continue
                offset=0;extra_number=False
                for r in comb:
                    if NUMBER.match(r['text']) and offset>=m.end():extra_number=True
                    offset+=len(r['text'])
                if extra_number:continue
                # Existing complete numbered rows must not absorb other columns.
                if any(NUMBER.match(r['text']) and re.search(PARENS,r['text']) for r in comb):continue
                chars=[c for r in comb for c in r['chars']]
                out.append(dict(text=text,chars=chars,box=union([r['box'] for r in comb])))
                for r in comb:
                    if r is not row:remaining.remove(r)
                merged=True;break
            if merged:break
        if not merged:out.append(row)
    return sorted(out,key=lambda r:(r['box'][1],r['box'][0]))


def path_lines(pg):
    """Recover lines from strokes and thin filled rectangles (Word underlines)."""
    h,v = [],[]
    def segment(x,y,u,w):
        if abs(y-w)<=.7 and abs(x-u)>=7:h.append(((y+w)/2,min(x,u),max(x,u)))
        if abs(x-u)<=.7 and abs(y-w)>=6:v.append(((x+u)/2,min(y,w),max(y,w)))
    for drawing in pg.get_drawings():
        for item in drawing['items']:
            op = item[0]
            if op=='l':
                a,b=item[1:3];segment(a.x,a.y,b.x,b.y)
            elif op=='re':
                b=item[1]
                if b.height<1.6:segment(b.x0,(b.y0+b.y1)/2,b.x1,(b.y0+b.y1)/2)
                elif b.width<1.6:segment((b.x0+b.x1)/2,b.y0,(b.x0+b.x1)/2,b.y1)
                else:
                    for y in (b.y0,b.y1):segment(b.x0,y,b.x1,y)
                    for x in (b.x0,b.x1):segment(x,b.y0,x,b.y1)
            elif op=='qu':
                q=item[1]
                for a,b in ((q.ul,q.ur),(q.ur,q.lr),(q.lr,q.ll),(q.ll,q.ul)):
                    segment(a.x,a.y,b.x,b.y)
    def merge(lines):
        groups=[]
        for axis,a,b in sorted(lines):
            if not groups or axis-groups[-1][0]>.8:
                groups.append((axis,[]))
            groups[-1][1].append((a,b))
        out=[]
        for axis,segments in groups:
            joined=[]
            for a,b in sorted(segments):
                if joined and a<=joined[-1][1]+1.25:
                    joined[-1][1]=max(b,joined[-1][1])
                else:joined.append([a,b])
            out.extend((axis,a,b) for a,b in joined)
        return out
    return merge(h),merge(v)


def ruled_cells(horizontal,vertical):
    # Connect ruled lines; evaluate each rectangle only between adjacent column
    # rules and adjacent measured horizontal rules, not an inferred row pitch.
    by_x=defaultdict(list)
    for x,t,b in vertical:by_x[x].append((t,b))
    cols=sorted(by_x)
    if len(cols)>180 or len(horizontal)>2500:
        return []
    cells=set()
    for y,a,b in horizontal:
        xs=[x for x in cols if a-1.3<=x<=b+1.3 and any(t-1.3<=y<d-2 for t,d in by_x[x])]
        for l,r in zip(xs,xs[1:]):
            if r-l<8:continue
            for end,c,d in horizontal:
                if end-y<6 or c>l+1.3 or d<r-1.3:continue
                if all(any(t-1.3<=y and bot+1.3>=end for t,bot in by_x[x]) for x in (l,r)):
                    cells.add((l,y,r,end))
                break
    return sorted(cells,key=lambda c:(c[1],c[0],c[3]))


def table_fields(cells,rows):
    def contains(box,x,y):return box[0]<x<box[2] and box[1]<y<box[3]
    content=defaultdict(list)
    for row in rows:
        groups=defaultdict(list)
        for ch in row['chars']:
            b=ch['bbox'];x=(b[0]+b[2])/2;y=(b[1]+b[3])/2
            choices=[i for i,box in enumerate(cells) if contains(box,x,y)]
            if len(choices)==1:groups[choices[0]].append(ch['c'])
        for i,chars in groups.items():content[i].append(''.join(chars))
    by_row=defaultdict(list);by_col=defaultdict(list)
    for i,b in enumerate(cells):
        by_row[(b[1],b[3])].append(i);by_col[(b[0],b[2])].append(i)
    fields=[]
    for i,b in enumerate(cells):
        text=' '.join(content[i]).strip()
        if text and not BLANK.fullmatch(text):continue
        # Follow contiguous cells leftwards; this also supports tables with
        # three or more response columns and irregular widths.
        row=None;edge=b[0]
        for j in sorted(by_row[(b[1],b[3])],key=lambda j:cells[j][0],reverse=True):
            if cells[j][0]>=b[0]:continue
            if abs(cells[j][2]-edge)>1.5:break
            edge=cells[j][0]
            label=' '.join(content[j]).strip()
            if label and not BLANK.fullmatch(label):row=j
        if row is None:continue
        above=[j for j in by_col[(b[0],b[2])] if cells[j][3]<=b[1]+1 and cells[j][1]<b[1]-2]
        edge=b[1];header=None
        for j in sorted(above,key=lambda j:cells[j][3],reverse=True):
            if abs(edge-cells[j][3])>1.5:break
            label=' '.join(content[j]).strip()
            if label and not BLANK.fullmatch(label):
                header=label;break
            edge=cells[j][1]
        row_text=' '.join(content[row]).strip()
        if not header or not row_text or BLANK.fullmatch(row_text):continue
        # Keep an inner border clearance, in PDF points.
        field=[b[0]+.75,b[1]+.6,b[2]-.75,b[3]-.6]
        fields.append(dict(kind='table_cell',label=row_text,row_text=row_text,
                           column_text=header,table_row_key=f'{cells[row][0]:.2f}:{b[1]:.2f}:{b[3]:.2f}',prompt=f'{row_text} · {header}',
                           number_bbox=None,lines=[field],slot_kinds=['cell']))
    return fields


def extract(pg):
    rows=joined_bracket_rows(text_rows(pg))
    horizontal,vertical=path_lines(pg)
    cells=ruled_cells(horizontal,vertical)
    table=table_fields(cells,rows)
    fields=[];heading=''
    active=None
    for row in rows:
        text=row['text'];box=row['box'];chars=row['chars']
        m=NUMBER.match(text)
        if HEADING.match(text):heading=text;active=None
        if m:
            digits=m.span(1 if m.group(1) else 2)
            active=dict(kind='question',label=m.group(1) or m.group(2),section=heading,
                        prompt=BLANK.sub(' ',text[m.end():]).strip(),
                        number_bbox=union([c['bbox'] for c in chars[digits[0]:digits[1]]]),
                        prompt_bbox=box,lines=[],slot_kinds=[])
            fields.append(active)
        if active is None:continue
        # Combine detached text spans only when physically on this question's
        # line or a nearby answer-only line. Never continue over another heading.
        anchor=active['prompt_bbox'];same=abs((box[1]+box[3]-anchor[1]-anchor[3])/2)<6
        for blank in BLANK.finditer(text):
            if not same and (not BLANK.fullmatch(text.strip()) or box[1]-anchor[3]>54):continue
            cb=[c['bbox'] for c in chars[blank.start():blank.end()]]
            b=union(cb)
            parent=blank.group()[0] in '（('
            if parent:
                left,right=cb[0][2],cb[-1][0]
                if right-left>=1.4:b[0],b[2]=left,right
                else:
                    center=(cb[0][0]+cb[-1][2])/2
                    b[0],b[2]=center-1.1,center+1.1
            if b[2]-b[0]<1.4:continue
            active['lines'].append(b)
            active['slot_kinds'].append('parentheses' if parent else 'underline')
    # Drawn underlines can share a baseline with a question, or sit on its
    # immediately following line. Reject table strokes, separator rules and ties.
    for y,a,b in horizontal:
        if b-a>pg.rect.width*.85 or any(abs(y-k)<1.4 and a<=r+1 and b>=l-1
                                       for l,t,r,d in cells for k in (t,d)):continue
        candidates=[]
        for f in fields:
            p=f['prompt_bbox'];height=p[3]-p[1]
            if p[1]<=y<=p[3]+3 and a>=p[0]+8:
                candidates.append((abs(y-p[3]),f))
            elif p[3]+3<y<=p[3]+min(39,height*2.7) and abs(a-p[0])<35:
                candidates.append((y-p[3]+3,f))
        candidates.sort(key=lambda c:c[0])
        if not candidates or (len(candidates)>1 and candidates[1][0]-candidates[0][0]<4):continue
        f=candidates[0][1];p=f['prompt_bbox'];height=p[3]-p[1]
        if any(abs(old[0]-a)<4 and abs(old[2]-b)<4 and old[1]-3<=y<=old[3]+3 for old in f['lines']):continue
        if any(r['box'][0]<b-3 and r['box'][2]>a+3 and
               r['box'][1]<=y<=r['box'][3] and
               not BLANK.fullmatch(r['text'].strip()) and
               r['box'][0]>p[0]+8 and r['box'][0]<a+3 for r in rows):continue
        f['lines'].append([a,max(0,y-height*.84),b,y+2])
        f['slot_kinds'].append('vector_line')
    result=[]
    for i,f in enumerate(fields+table,1):
        f['field_id']=f'F{i:04d}'
        ordered=sorted(zip(f['lines'],f['slot_kinds']),
                       key=lambda a:(round(a[0][1]/6),a[0][0]))
        f['lines']=[b for b,_ in ordered];f['slot_kinds']=[k for _,k in ordered]
        # The extracted coordinates are unrotated; the rendered image is not.
        if pg.rotation:
            def rot(b):return list(fitz.Rect(b)*pg.rotation_matrix)
            f['lines']=[rot(b) for b in f['lines']]
            for key in ('number_bbox','prompt_bbox'):
                if f.get(key):f[key]=rot(f[key])
        result.append(f)
    return result
