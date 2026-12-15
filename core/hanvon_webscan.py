"""Optional Hanvon WebScan capture. Local service only; no OCR or upload."""
import base64
from contextlib import contextmanager
import hashlib
import io
import json
from pathlib import Path
import time

from PIL import Image

from core.hanvon_stack import TWAIN_DEVICE

PROFILE = '汉王 HW-3125（WebScan 试用）'
_ERRORS = {2:'内存不足',3:'找不到设备',5:'操作中断',6:'参数无效',9:'协议错误',
           10:'参数值无效',11:'设备忙',13:'设备不支持参数',16:'本地保存目录不可用',
           20:'扫描仪卡纸',21:'检测到重张',23:'扫描仪离线',24:'设备锁未打开',29:'输稿器无纸'}
_MAX = 48*1024*1024


@contextmanager
def _connection():
    try:
        from websockets.sync.client import connect
        from websockets.exceptions import WebSocketException
    except ImportError as exc:
        raise ValueError('缺少 WebScan 连接组件，请更新纸羽或选用汉王直连。') from exc
    try:
        with connect('ws://127.0.0.1:18596',proxy=None,open_timeout=3,close_timeout=1,
                     ping_interval=None,max_size=_MAX,max_queue=2,compression=None) as ws:
            yield ws
    except (WebSocketException,OSError) as exc:
        raise ValueError('本机 WebScan 服务未连接或已中断。请启动汉王 WebScanner，或改选汉王直连。') from exc


def _message(ws, deadline):
    remaining=deadline-time.monotonic()
    if remaining<=0:raise ValueError('汉王扫描响应超时，请检查进纸和服务状态。')
    raw=ws.recv(timeout=min(90,remaining))
    if isinstance(raw,bytes):
        if raw.startswith(b'\x89PNG'):return 'image',raw
        raw=raw.decode('utf-8')
    if raw.startswith('$@$'):
        return 'image',base64.b64decode(raw[3:],validate=True)
    for tag,key in [('@HWDevice@','devices'),('@HWPathInfo@','path'),('@HWNum@','count'),
                    ('@HWStateInfo@','state'),('@|@','log')]:
        if raw.startswith(tag):
            value=raw[len(tag):].strip()
            if key=='state' and value not in ('0','1','-1'):
                raise ValueError(_ERRORS.get(int(value),'汉王服务错误')+'，状态码 '+value+'。请核对整叠纸张后重新扫描。')
            return key,value
    raise ValueError('汉王服务返回了未识别的消息，已停止导入。')


def _device(ws):
    ws.send(json.dumps({'command':'GetDeviceList'}))
    deadline=time.monotonic()+5
    while True:
        key,value=_message(ws,deadline)
        if key=='devices':
            if TWAIN_DEVICE not in [s.strip() for s in value.split('&&')]:
                raise ValueError('WebScan 未列出 HW-3100 系列驱动，请确认设备、驱动及 USB 连接。')
            return TWAIN_DEVICE


def probe():
    with _connection() as ws:
        return _device(ws)


def _page(data, paper, index):
    if len(data)>_MAX:raise ValueError('单面扫描文件过大。')
    with Image.open(io.BytesIO(data)) as im:
        if im.format!='PNG' or im.mode not in ('RGB','RGBA') or im.n_frames!=1:
            raise ValueError('WebScan 未返回单页彩色 PNG，请检查驱动设置。')
        if im.width*im.height>40_000_000 or any(abs(px*25.4/300-mm)>3 for px,mm in zip(im.size,paper)):
            raise ValueError(f'第 {index} 面图像尺寸与纸型不符，请确认驱动纸型、300 DPI 并关闭自动裁边。')
        im.verify()
    return {'name':f'汉王扫描第 {index} 面','image':base64.b64encode(data).decode(),
            'pdf_mm':list(paper)}


def _read_scan(ws,directory,paper,duplex,progress):
    folder=Path(directory).resolve()
    device=_device(ws)
    command=dict(command='scan',device=device,showui=0,scannerdefaultsettings=0,
                 resolution=300,pixeltype=2,rotation=0,duplex=int(duplex),typefile=1,
                 multidoc=0,storepath=str(folder),headfile='GradeDesk')
    ws.send(json.dumps(command,ensure_ascii=False))
    start=time.monotonic()
    pages=[];paths=[];counts=[];seen=set()
    first=None
    while True:
        key,value=_message(ws,start+1200)
        if key=='state' and value=='-1':break
        if key=='count':
            counts.append(int(value))
        elif key=='path':
            path=Path(value)
            if (not path.is_absolute() or path.parent!=folder or path.suffix.lower()!='.png'
                or not path.name.startswith('GradeDesk') or ':' in path.name or path in seen):
                raise ValueError('扫描文件路径异常或重复，已停止导入以免错配。')
            seen.add(path);paths.append(path)
        elif key=='image':
            pages.append(_page(value,paper,len(pages)+1))
        else:continue
        if max(len(paths),len(pages))>200:raise ValueError('请分批扫描，每批最多 200 面。')
        elapsed=time.monotonic()-start
        if first is None and key in ('image','path'):first=elapsed
        progress(f'汉王扫描 · 已收到 {max(len(pages),len(paths))} 面 · {elapsed:.1f} 秒')
    # Never concatenate path and image streams or deduplicate identical blank backs.
    if pages and paths and len(paths)!=len(pages):
        raise ValueError('路径与图像面数不一致，请核对正反面。')
    images_received=bool(pages)
    for i,path in enumerate(paths,1):
        if not path.is_file() and images_received:continue
        if path.resolve().parent!=folder or path.is_symlink() or path.stat().st_size>_MAX:
            raise ValueError('扫描文件不在本次临时目录中或文件过大。')
        data=path.read_bytes()
        if not images_received:pages.append(_page(data,paper,i))
        elif hashlib.sha256(data).digest()!=hashlib.sha256(base64.b64decode(pages[i-1]['image'])).digest():
            raise ValueError('回传图像与落盘文件顺序或内容不一致，已停止导入。')
    if not pages or (duplex and len(pages)%2):
        raise ValueError('未收到完整扫描页，请保留空白背面后重新扫描。')
    if counts and counts[-1] not in (len(pages),len(pages)//(2 if duplex else 1)):
        raise ValueError('扫描仪报告数量与图像数量不符，请核对是否缺页。')
    progress(f'汉王扫描完成 · {len(pages)} 面 · 首面通知 {first:.1f} 秒 · 共 {time.monotonic()-start:.1f} 秒')
    return pages


def scan_web(directory,paper,duplex,progress):
    with _connection() as ws:
        return _read_scan(ws,directory,paper,duplex,progress)
