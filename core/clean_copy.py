"""Lossless full-resolution scan-to-paper export. Never used by the grading path."""
from pathlib import Path
import tempfile
import numpy as np
import cv2
import fitz
from core.geometry import decode
from core.scan_size import scan_problem


def paper_copy(rgb):
    gray=cv2.cvtColor(rgb,cv2.COLOR_RGB2GRAY)
    # A dark stroke may have pale anti-aliased edges. Keep the neighbourhood
    # of sustained strokes, but not isolated scanner speckles on the sheet.
    blur=cv2.GaussianBlur(gray,(5,5),0)
    dense=(blur<148)|(cv2.boxFilter((gray<105).astype('float32'),-1,(3,3))>=.32)
    saturated=(rgb.max(2)-rgb.min(2)>65)&(gray<210)
    color=cv2.boxFilter(saturated.astype('float32'),-1,(3,3))>=.33
    n,labels,stats,_=cv2.connectedComponentsWithStats((dense|color).astype('uint8'))
    area=stats[:,cv2.CC_STAT_AREA]
    dark=np.bincount(labels[gray<65],minlength=n)
    chroma=np.bincount(labels[saturated],minlength=n)
    keep=(area>=9)&((area>=60)|(dark>=6)|(chroma>=8))
    keep[0]=False
    support=cv2.dilate(keep[labels].astype('uint8'),np.ones((3,3),np.uint8))
    tone=np.clip((gray.astype('float32')-28)*255/155,0,255).astype('uint8')
    out=cv2.cvtColor(tone,cv2.COLOR_GRAY2RGB)
    out[saturated]=rgb[saturated]
    out[support==0]=255
    return out


def export(submissions,paper,path,progress=lambda _:None,*,hide_header=False):
    path=Path(path)
    with fitz.open() as doc:
        for sub in submissions:
            if issue:=scan_problem(sub['pages']):raise ValueError(sub['name']+' '+issue)
            for page in sub['pages']:
                progress('正在清理打印底色 · '+sub['name'])
                a=paper_copy(decode(page))
                if hide_header:a[:round(len(a)*.125)]=255
                h,w=a.shape[:2]
                if abs((w/h)/(paper[0]/paper[1])-1)>.045:
                    raise ValueError('图像与所选纸型不匹配，请检查方向、粘纸或裁边。')
                sheet=doc.new_page(width=paper[0]*72/25.4,height=paper[1]*72/25.4)
                ok,png=cv2.imencode('.png',cv2.cvtColor(a,cv2.COLOR_RGB2BGR))
                if not ok:raise ValueError('生成清晰副本失败')
                sheet.insert_image(sheet.rect,stream=png.tobytes(),keep_proportion=True)
        with tempfile.NamedTemporaryFile(dir=path.parent,delete=False,suffix='.pdf') as f:
            temp=Path(f.name)
        try:
            doc.save(temp,deflate=True)
            temp.replace(path)
        finally:temp.unlink(missing_ok=True)
