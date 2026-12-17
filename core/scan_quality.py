"""WebScan acquisition and ordered, reversible colour enhancement."""
from concurrent.futures import ThreadPoolExecutor
import cv2
import numpy as np
from core.geometry import decode,encode
from core.scan_control import check

def enhance(page):
    rgb=decode(page)
    gray=cv2.cvtColor(rgb,cv2.COLOR_RGB2GRAY)
    h,w=gray.shape
    small=cv2.resize(gray,(max(1,w//12),max(1,h//12)),interpolation=cv2.INTER_AREA)
    bg=cv2.morphologyEx(small,cv2.MORPH_CLOSE,np.ones((9,9),np.uint8))
    bg=cv2.resize(cv2.GaussianBlur(bg,(7,7),0),(w,h))
    # Limit brightening. Never threshold handwriting, move edges or resample the scan.
    lift=cv2.min(cv2.subtract(np.full_like(gray,255),bg),32)
    lift=cv2.multiply(lift,gray,scale=1/255)
    result=cv2.add(rgb,cv2.cvtColor(lift,cv2.COLOR_GRAY2RGB))
    ink=cv2.subtract(rgb.max(axis=2),rgb.min(axis=2))>28
    result=cv2.addWeighted(result,1.32,cv2.GaussianBlur(result,(3,3),.85),-.32,0)
    result[ink]=rgb[ink]
    return dict(page,image=encode(result)['image'],scan_source='Hanvon WebScan SDK',
                scan_enhanced=True,raw_scan=dict(page))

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
