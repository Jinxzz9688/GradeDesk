"""Check duplex pairs against the teacher's two different printed faces."""
import cv2
import numpy as np

from core.image_store import image_bytes


def _features(page):
    raw=image_bytes(page)
    gray=cv2.imdecode(np.frombuffer(raw,np.uint8),cv2.IMREAD_GRAYSCALE)
    if gray is None:
        from io import BytesIO
        from PIL import Image, UnidentifiedImageError
        try:
            with Image.open(BytesIO(raw)) as im:
                gray=np.array(im.convert('L'))
        except (OSError, UnidentifiedImageError):
            gray=None
    if gray is None:raise ValueError('无法读取扫描页，请检查进纸。')
    preview=cv2.resize(gray,(690,950),interpolation=cv2.INTER_AREA)
    points,desc=cv2.ORB_create(nfeatures=2200).detectAndCompute(preview,None)
    return np.float32([pt.pt for pt in points]),desc


def _support(src,dst):
    if any(d is None or len(d)<24 for _,d in (src,dst)):return 0
    matches=cv2.BFMatcher(cv2.NORM_HAMMING).knnMatch(src[1],dst[1],k=2)
    pairs=[m for m,n in matches if m.distance<.72*n.distance]
    if len(pairs)<24:return 0
    a=np.array([src[0][m.queryIdx] for m in pairs])
    b=np.array([dst[0][m.trainIdx] for m in pairs])
    matrix,inliers=cv2.estimateAffinePartial2D(a,b,ransacReprojThreshold=3)
    if matrix is None or not .90<np.linalg.norm(matrix[:,0])<1.1:return 0
    supported=a[inliers.ravel()>0]
    if len(supported)<24 or len(supported)<.50*len(a):return 0
    if min(np.ptp(supported,axis=0)/[690,950])<.32:return 0
    return len(supported)


def check_stack_order(pages,progress):
    """No global reshuffling; only swap when BOTH opposite matches are unique."""
    if len(pages)<4 or len(pages)%2:return pages
    from core.scan_size import scan_problem
    start=next((i for i in range(0,len(pages),2) if not scan_problem(pages[i:i+2],teacher=True)),None)
    if start is None:return pages
    templates=[_features(p) for p in pages[start:start+2]]
    out=pages[:]
    def reversed_pair(index):
        if scan_problem(pages[index:index+2]):return False
        a=_features(pages[index])
        if _support(templates[0],a) or not _support(templates[1],a):return False
        b=_features(pages[index+1])
        return not _support(templates[1],b) and _support(templates[0],b)
    from concurrent.futures import ThreadPoolExecutor
    indices=range(start+2,len(pages),2)
    with ThreadPoolExecutor(max_workers=3) as pool:
        for index,swap in zip(indices,pool.map(reversed_pair,indices)):
            progress(f'核验双面页序 · {index//2}/{len(pages)//2-1}')
            if swap:
                out[index:index+2]=[dict(p,duplex_swapped=True) for p in (pages[index+1],pages[index])]
    return out
