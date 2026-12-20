"""Windows WebView2 host for the same React frontend, plus classic compatibility mode."""
import ctypes, multiprocessing, secrets, sys, threading, time, traceback
from pathlib import Path

def message(text,flags=16):
    return ctypes.windll.user32.MessageBoxW(None,text,'纸羽 GradeDesk 3.0 预览版',flags)

def modern():
    import uvicorn,webview
    from fastapi.staticfiles import StaticFiles
    from server.main import _bind_socket
    from server.app import create_app
    token=secrets.token_urlsafe(32)
    service=create_app(token=token)
    service.mount('/ui',StaticFiles(directory=Path(__file__).parent/'desktop/dist',html=True))
    sock=_bind_socket('127.0.0.1',0)
    url=f'http://127.0.0.1:{sock.getsockname()[1]}/ui/'
    server=uvicorn.Server(uvicorn.Config(service,log_config=None,access_log=False,loop='asyncio'))
    thread=threading.Thread(target=server.run,kwargs={'sockets':[sock]},daemon=True)
    thread.start()
    for _ in range(150):
        if server.started:break
        time.sleep(.05)
    else:raise RuntimeError('本机服务启动超时')
    class Files:
        def choose(self,kind,name):
            if not window.get_current_url().startswith(url):return None
            mode={'folder':webview.FileDialog.FOLDER,'save':webview.FileDialog.SAVE}.get(kind,webview.FileDialog.OPEN)
            value=window.create_file_dialog(mode,allow_multiple=kind=='multiple',save_filename=name)
            if kind=='multiple':return list(value or [])
            return value if isinstance(value,str) else value[0] if value else None
    window=webview.create_window('纸羽 GradeDesk 3.0 · 预览版',url+'#local='+token,js_api=Files(),
                                 width=1180,height=740,min_size=(800,520))
    def closing():
        session=service.state.session
        try:
            with session._lock:
                session._ensure_no_active_project_task('退出')
                if any(t.status in ('pending','running') for t in service.state.tasks._tasks.values()):
                    raise ValueError('后台任务尚未完成，请稍后退出。')
                session._persist_before_switch()
        except Exception as e:
            message(str(e));return False
    window.events.closing+=closing
    try:webview.start(gui='edgechromium')
    finally:
        server.should_exit=True
        thread.join(5)

if __name__=='__main__':
    multiprocessing.freeze_support()
    try:
        answer=message('选择本次使用的界面\n\n是  ·  3.0 新界面（文件导入）\n否  ·  经典界面（扫描仪直连、答题卡及完整功能）\n取消  ·  退出\n\n请避免同时打开同一份项目。',35)
        if answer==6:modern()
        elif answer==7:
            from app import run_classic
            run_classic()
    except Exception:
        message(traceback.format_exc()[-1200:])
