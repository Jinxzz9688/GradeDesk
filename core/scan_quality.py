"""WebScan acquisition and ordered, reversible colour enhancement."""
from concurrent.futures import ThreadPoolExecutor
import cv2
import numpy as np
from core.geometry import decode,encode
from core.scan_control import check

def enhance(page):
    rgb=decode(page)
    gray=cv2.cvtColor(rgb,cv2.COLOR_RGB2GRAY)
    # Random scanner noise is strong even on clear paper. Preserve coloured strokes.
    sample=gray[::3,::3].copy()
    noisy=np.percentile(cv2.absdiff(sample,cv2.medianBlur(sample,3)),65)>16
    base=cv2.medianBlur(rgb,3) if noisy else rgb
    if noisy:
        base=cv2.GaussianBlur(base,(5,5),1.05)
    r,g,b=cv2.split(base)
    chroma=cv2.subtract(cv2.max(r,cv2.max(g,b)),cv2.min(r,cv2.min(g,b)))
    white=195 if noisy else 232
    lut=np.clip((np.arange(256)-32)*255/(white-32),0,255).astype('uint8')
    result=cv2.LUT(base,lut)
    cv2.copyTo(base,cv2.compare(chroma,54 if noisy else 28,cv2.CMP_GT),result)
    if not noisy:return dict(page,image=encode(result)['image'],scan_source='Hanvon WebScan SDK',scan_enhanced=True,raw_scan=dict(page))
    import base64
    ok,jpg=cv2.imencode('.jpg',cv2.cvtColor(result,cv2.COLOR_RGB2BGR),[cv2.IMWRITE_JPEG_QUALITY,95])
    if not ok:raise ValueError('扫描增强编码失败')
    data=dict(image=base64.b64encode(jpg).decode(),image_mime='image/jpeg')
    return dict(page,image=data['image'],image_mime=data.get('image_mime','image/png'),
                scan_source='Hanvon WebScan SDK',scan_enhanced=True,raw_scan=dict(page))

def enhanced_scan(scan,directory,paper,duplex,progress,notify,cancel):
    progress('汉王 WebScan SDK · 彩色增强 · 300 DPI')
    pending=[];ready=[]
    with ThreadPoolExecutor(max_workers=2) as pool:
        def enqueue(pages):
            check(cancel)
            for page in pages[len(pending):]:pending.append(pool.submit(enhance,page))
            while len(ready)<len(pending) and pending[len(ready)].done():
                ready.append(pending[len(ready)].result())
                if notify:notify(ready)
        pages=scan(directory,paper,duplex,progress,enqueue,driver_ui=False,cancel=cancel)
        enqueue(pages)
        if len(pending)!=len(pages):raise ValueError('增强前后面数不一致，请核对进纸。')
        for f in pending[len(ready):]:
            check(cancel)
            ready.append(f.result())
            if notify:notify(ready)
        progress(f'汉王 SDK 已增强 {len(ready)} 面，原始图像已保留')
        return ready
