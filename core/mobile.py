"""Temporary upload-only receiver for a trusted private network."""
import ipaddress
import secrets
import socket
import threading
import tempfile
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
import cv2
import numpy as np
from PIL import Image

HTML = """<!doctype html><meta charset=utf-8><meta name=viewport content="width=device-width,initial-scale=1">
<title>纸羽作业上传</title><style>body{font:18px sans-serif;margin:8%;color:#0e232b}input,button{font-size:18px;max-width:100%}button{background:#0f766e;color:white;border:none;padding:16px}</style>
<h2>纸羽 · 作业上传</h2>仅选择教师手写答案时将教师卷排第一，否则只传学生卷。双面请交替选择正面和背面。<p>
<input id=f type=file accept="image/jpeg,image/png" multiple><p><button id=b>发送到电脑</button><p id=s></p>
<script>
const file=document.querySelector('#f'),button=document.querySelector('#b'),statusLine=document.querySelector('#s');
button.onclick=async()=>{
button.disabled=true;
try{for(const image of file.files){
statusLine.textContent='正在发送 '+image.name;
const response=await fetch(location.pathname,{method:'POST',body:image});
if(!response.ok)throw Error();
statusLine.textContent='电脑已收到 '+await response.text()+' 面';
}}catch(e){statusLine.textContent='上传中断，请检查电脑上的数量。仅支持 20 MB 以内 JPEG/PNG。'}
finally{button.disabled=false;file.value=''}
}
</script>"""


def correct_photo(rgb,paper):
    gray=cv2.cvtColor(rgb,cv2.COLOR_RGB2GRAY)
    h,w=gray.shape
    edges=cv2.Canny(cv2.GaussianBlur(gray,(5,5),0),40,130)
    contours,_=cv2.findContours(cv2.dilate(edges,None),cv2.RETR_EXTERNAL,cv2.CHAIN_APPROX_SIMPLE)
    for contour in sorted(contours,key=cv2.contourArea,reverse=True)[:3]:
        quad=cv2.approxPolyDP(contour,.02*cv2.arcLength(contour,True),True)
        if len(quad)!=4 or not cv2.isContourConvex(quad) or cv2.contourArea(quad)<.42*w*h:continue
        pts=quad[:,0].astype('float32')
        pts=np.roll(pts,-pts.sum(axis=1).argmin(),axis=0)
        if pts[1,0]<pts[-1,0]:pts=pts[[0,3,2,1]]
        width,height=np.linalg.norm(pts[1]-pts[0]),np.linalg.norm(pts[3]-pts[0])
        if abs(width/height-paper[0]/paper[1])>.17:continue
        y=min(3200,round(float(height)))
        x=round(y*paper[0]/paper[1])
        transform=cv2.getPerspectiveTransform(pts,np.float32([[0,0],[x-1,0],[x-1,y-1],[0,y-1]]))
        rgb=cv2.warpPerspective(rgb,transform,(x,y))
        break
    small=cv2.resize(cv2.cvtColor(rgb,cv2.COLOR_RGB2GRAY),(80,100),interpolation=cv2.INTER_AREA)
    light=cv2.GaussianBlur(cv2.dilate(small,np.ones((5,5),np.uint8)),(9,9),0)
    gain=cv2.resize(np.clip(245/np.maximum(light.astype('float32'),1),1,1.45),rgb.shape[1::-1])
    return np.clip(rgb*gain[:,:,None],0,255).astype('uint8')


class Receiver(HTTPServer):
    def __init__(self,ip,folder):
        self.folder=Path(folder)
        self.route='/'+secrets.token_urlsafe(24)
        self.files=[]
        self.total=0
        super().__init__((ip,0),Upload)
        self.url=f'http://{ip}:{self.server_port}{self.route}'


class Upload(BaseHTTPRequestHandler):
    def log_message(self,*args):pass

    def setup(self):
        super().setup()
        self.connection.settimeout(12)

    def respond(self,data):
        self.send_response(200)
        self.send_header('Content-Type','text/html; charset=utf-8')
        self.send_header('Cache-Control','no-store')
        self.send_header('Referrer-Policy','no-referrer')
        self.end_headers()
        self.wfile.write(data.encode())

    def do_GET(self):
        if self.path!=self.server.route:return self.send_error(404)
        self.respond(HTML)

    def do_POST(self):
        server=self.server
        if self.path!=server.route:return self.send_error(404)
        try:size=int(self.headers.get('Content-Length','0'))
        except ValueError:return self.send_error(400)
        if not 0<size<=20*1024**2 or server.total+size>512*1024**2 or len(server.files)>=160:
            return self.send_error(413)
        path=server.folder/f'{len(server.files):03}.jpg'
        try:
            data=self.rfile.read(size)
            if len(data)!=size:raise ValueError()
            path.write_bytes(data)
            with Image.open(path,formats=['JPEG','PNG']) as im:
                if im.width*im.height>64000000:raise ValueError()
                im.load()
        except (OSError,ValueError,Image.DecompressionBombError):return self.send_error(400)
        server.files.append(path)
        server.total+=size
        self.respond(str(len(server.files)))


def receive(app,duplex,callback,teacher=True):
    import tkinter as tk
    from tkinter import ttk,messagebox
    from PIL import ImageTk
    from core.platform_utils import lan_ipv4
    try:
        ip=lan_ipv4()
        folder=tempfile.TemporaryDirectory(prefix='paper_')
        server=Receiver(ip,folder.name)
    except (OSError,StopIteration):
        messagebox.showerror('无法连接','请连接局域网，或将照片复制到电脑后导入。')
        return
    win=tk.Toplevel(app.root)
    win.title('手机扫码上传')
    win.transient(app.root)
    win.grab_set()
    qr=cv2.QRCodeEncoder_create().encode(server.url)
    win.qr=ImageTk.PhotoImage(Image.fromarray(qr).resize((320,320),Image.Resampling.NEAREST))
    ttk.Label(win,image=win.qr).pack()
    ttk.Label(win,text=f'手机与电脑连接同一可信网络 · {ip}\n局域网 HTTP 明文传输，关闭窗口后地址失效。').pack()
    count=ttk.Label(win)
    count.pack(pady=8)
    threading.Thread(target=server.serve_forever,args=(.15,),daemon=True).start()
    def refresh():
        count.configure(text=f'已接收 {len(server.files)} 面 · 手机提示发送完成后再导入')
        win.after(350,refresh)
    refresh()
    def close(importing=False):
        if importing and (len(server.files)<(2 if duplex else 1)*(2 if teacher else 1) or duplex and len(server.files)%2):
            messagebox.showinfo('检查张数','请按电脑所选答案来源上传完整作业，双面需为偶数面。',parent=win)
            return
        server.shutdown()
        server.server_close()
        win.destroy()
        if importing:callback(server.files,folder)
        else:folder.cleanup()
    win.protocol('WM_DELETE_WINDOW',close)
    foot=ttk.Frame(win,padding=(12,10))
    foot.pack(side='bottom',fill='x',before=win.pack_slaves()[0])
    ttk.Button(foot,text='取消',command=close).pack(side='left')
    ttk.Button(foot,text='完成上传并导入',style='Primary.TButton',command=lambda:close(True)).pack(side='right')
