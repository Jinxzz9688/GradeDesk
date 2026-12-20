"""Round-trip calibration in normalized sheet coordinates, and physical sheet selection."""
from pathlib import Path
import json,os,uuid
import fitz
import numpy as np
import cv2
from core.print_calibration import inset,output_calibration,validate_profile
from core.print_output import default_print_dir,print_artifact
from core.print_geometry import prepare_print_pdf


def select_sheets(plan,text):
    if not text.strip():return list(plan)
    numbers={p['sheet_no'] for p in plan}
    chosen=set()
    for part in text.replace('，',',').replace('–','-').split(','):
        bounds=part.strip().split('-')
        if len(bounds)>2 or not all(x.strip().isdecimal() and len(x.strip())<=6 for x in bounds):
            raise ValueError('请填写原纸编号，例如 1,3-5')
        a,b=int(bounds[0]),int(bounds[-1])
        if a<1 or a>b or b>max(numbers):raise ValueError('编号超出范围或顺序有误')
        group=set(range(a,b+1))
        if group-numbers:raise ValueError('范围包含已排除的原纸，请分段选择')
        chosen.update(group)
    return [p for p in plan if p['sheet_no'] in chosen]


def combine(front,back,paper,xy,cal,folder,mode):
    lookup={p['submission']:p for p in back}
    paired=[lookup[p['submission']] for p in front]
    if any(a['sheet_no']!=b['sheet_no'] for a,b in zip(front,paired)):
        raise ValueError('正背面纸张编号不匹配')
    (a,rows,_),_=print_artifact(front,1,paper,xy[0],folder,cal[0])
    (b,_,_),_=print_artifact(paired,2,paper,xy[1],folder,cal[1])
    import hashlib
    with fitz.open(a) as f,fitz.open(b) as r,fitz.open() as doc:
        if len(f)!=len(r) or len(f)!=len(front):raise ValueError('正背面页数不符')
        for i in range(len(f)):
            for src in (f,r):doc.insert_pdf(src,from_page=i,to_page=i)
        prepare_print_pdf(doc,paper)
        flip='Long' if mode=='duplexlong' else 'Short'
        doc.xref_set_key(doc.pdf_catalog(),'ViewerPreferences',f'<< /PrintScaling /None /Duplex /DuplexFlip{flip}Edge >>')
        path=Path(folder)/('双面批注_'+uuid.uuid4().hex[:12]+'.pdf')
        doc.save(path)
    return (path,[dict(row,面='双面') for row in rows],hashlib.sha256(path.read_bytes()).hexdigest()),False


def margin(w):return 22 if w>=110 else w*.18

def targets(paper):
    w,h=paper
    x0=margin(w);top=inset(h)
    return [(x,y) for y in (top,h-top) for x in (x0,w-x0)]+[(x0+19,top)]


def ruler_mm(paper):
    return min(100,int(min(paper)*.60))


def make_sheet(paper):
    folder=default_print_dir()
    folder.mkdir(parents=True,exist_ok=True)
    path=folder/('Calibration-'+uuid.uuid4().hex[:10]+'.pdf')
    mm=72/25.4
    w,h=paper
    with fitz.open() as doc:
        pg=doc.new_page(width=w*mm,height=h*mm)
        for x,y in targets(paper):
            pg.draw_circle((x*mm,y*mm),3*mm,color=None,fill=(0,0,0))
        pg.insert_text((min(17,w*.1)*mm,inset(h)*.48*mm),f'GradeDesk   TOP   /   {w:g} x {h:g} mm   /   100%',fontsize=min(10,w/14))
        # Keep the rulers connected and distinct from the five isolated dots.
        length=ruler_mm(paper)
        x,y=w/2,h/2
        def line(a,b,c,d):
            pg.draw_line((a*mm,b*mm),(c*mm,d*mm),width=.65)
        line(x-length/2,y,x+length/2,y)
        line(x,y-length/2,x,y+length/2)
        for sign in (-1,1):
            xx,yy=x+sign*length/2,y+sign*length/2
            line(xx,y-2,xx,y+2)
            line(x-2,yy,x+2,yy)
        pg.insert_text(((x+3)*mm,(y-3)*mm),f'{length} mm',fontsize=9)
        pg.insert_text(((x+3)*mm,(y+length*.35)*mm),f'{length} mm',fontsize=9)
        prepare_print_pdf(doc,paper)
        doc.save(path)
    return path


def measure(rgb,paper):
    w,h=paper
    height,width=rgb.shape[:2]
    if abs(width/height/(w/h)-1)>.035:raise ValueError('纸型或方向不符，请保留整张纸边')
    img=cv2.resize(rgb,(round(w*5),round(h*5)),interpolation=cv2.INTER_AREA)
    mask=(cv2.cvtColor(img,cv2.COLOR_RGB2GRAY)<110).astype('uint8')
    _,_,stats,centers=cv2.connectedComponentsWithStats(mask)
    pts=np.array([pt/5 for pt,(_,_,a,b,n) in zip(centers[1:],stats[1:])
                  if 24<=a<=36 and 24<=b<=36 and .65<n/(a*b)<.88])
    if len(pts)!=5:raise ValueError('需识别五个圆点，请扫描新校准纸，勿用旧十字纸')
    errors=[]
    for pos in targets(paper):
        hits=pts[np.linalg.norm(pts-pos,axis=1)<9]
        if len(hits)!=1:raise ValueError('圆点位置不符，请将双圆点放在左上角，按实际大小打印')
        errors.append(hits[0]-pos)
    top=errors[1]-errors[0]
    bottom=errors[3]-errors[2]
    slope=(top+bottom)/(2*(w-2*margin(w)))
    if np.max(abs(top-bottom))>1.2 or np.max(abs(errors[4]-errors[0]-19*slope))>.65:
        raise ValueError('五点无法匹配同一张平整纸面，请检查折角或斜进纸后重扫')
    shifts=output_calibration(*np.round(np.mean(errors[:2],0),2),*np.round(np.mean(errors[2:4],0),2),paper)
    if np.max(abs(slope))*(w-2*margin(w))>.12:shifts+=np.round(slope,7).tolist()
    return validate_profile(shifts,paper)


def read_calibration(pages,paper):
    from core.geometry import decode
    if not 1<=len(pages)<=2:raise ValueError('请只放一张校准纸')
    if len(pages)==1:return measure(decode(pages[0]),paper)
    valid=[]
    for page in pages:
        try:valid.append(measure(decode(page),paper))
        except ValueError:pass
    if len(valid)!=1:raise ValueError('请仅保留一面带五个圆点的校准纸，另一面留空')
    return valid[0]


def profile(settings,side,paper,values=False):
    path=default_print_dir()/'paper_profiles.json'
    key=json.dumps([settings.get('printer_name',''),settings.get('scanner_profile',''),list(map(float,paper)),side])
    data=json.loads(path.read_text('utf8')) if path.exists() else {}
    if values is not False:
        if values is None:data.pop(key,None)
        else:data[key]=validate_profile(values,paper)
        path.parent.mkdir(parents=True,exist_ok=True)
        tmp=path.with_suffix('.tmp')
        tmp.write_text(json.dumps(data),encoding='utf8')
        os.replace(tmp,path)
    return validate_profile(data[key],paper) if key in data else None
