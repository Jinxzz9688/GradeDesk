"""Windows WebView2 host for the same React frontend."""
import ctypes, multiprocessing, os, secrets, sys, tempfile, threading, time, traceback
from contextlib import contextmanager
from core.version import APP_VERSION
from pathlib import Path

def message(text,flags=16):
    return ctypes.windll.user32.MessageBoxW(None,text,'纸羽 GradeDesk 3.0 预览版',flags)

class WindowUnavailable(RuntimeError):
    """No desktop window was shown and the backend is safely stopped."""


@contextmanager
def local_server(service):
    import uvicorn
    from server.main import _bind_socket
    sock=_bind_socket('127.0.0.1',0)
    server=uvicorn.Server(uvicorn.Config(service,log_config=None,access_log=False,loop='asyncio'))
    thread=threading.Thread(target=server.run,kwargs={'sockets':[sock]},daemon=True)
    try:
        thread.start()
        for _ in range(150):
            if server.started:break
            if not thread.is_alive():raise RuntimeError('本机服务无法启动')
            time.sleep(.05)
        else:raise RuntimeError('本机服务启动超时')
        yield f'http://127.0.0.1:{sock.getsockname()[1]}/ui/'
    finally:
        server.should_exit=True
        if thread.ident is not None:thread.join(5)
        sock.close()
        if thread.is_alive():raise RuntimeError('本机服务尚未退出，无法安全切换界面')


def modern(check_dir=None):
    from fastapi.staticfiles import StaticFiles
    from server.app import create_app
    try:
        import webview
    except Exception as exc:
        raise WindowUnavailable('桌面运行组件加载失败') from exc
    token=secrets.token_urlsafe(32)
    service=create_app(token=token,data_dir=check_dir)
    service.mount('/ui',StaticFiles(directory=Path(__file__).parent/'desktop/dist',html=True))
    with local_server(service) as url:
        show_window(service,webview,url,token,check_dir)


def show_window(service,webview,url,token,check_dir):
    class Files:
        def choose(self,kind,name):
            if not window.get_current_url().startswith(url):return None
            mode={'folder':webview.FileDialog.FOLDER,'save':webview.FileDialog.SAVE}.get(kind,webview.FileDialog.OPEN)
            value=window.create_file_dialog(mode,allow_multiple=kind=='multiple',save_filename=name)
            if kind=='multiple':return list(value or [])
            return value if isinstance(value,str) else value[0] if value else None
    window=webview.create_window('纸羽 GradeDesk 3.0 · 预览版',url+'#local='+token,js_api=Files(),
                                 width=1180,height=740,min_size=(800,520),hidden=check_dir is not None)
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
    ready=threading.Event()

    def verify_home():
        try:
            if window.events.loaded.wait(20):
                for _ in range(100):
                    if window.evaluate_js("document.body.innerText.includes('作业首页') && typeof window.pywebview?.api?.choose === 'function'"):
                        ready.set()
                        break
                    time.sleep(.1)
        finally:
            window.destroy()

    try:
        if check_dir is None:
            webview.start(gui='edgechromium')
        else:
            webview.start(verify_home,gui='edgechromium',storage_path=str(Path(check_dir)/'browser'))
    except Exception as exc:
        if window.events.shown.is_set() or window.events.loaded.is_set():
            raise
        raise WindowUnavailable('新版窗口未能启动') from exc
    if check_dir is not None and not ready.is_set():
        raise RuntimeError('首页或文件选择接口未就绪')


def explain(exc):
    detail=str(exc.__cause__ or exc).lower()
    if 'python.runtime' in detail or 'pythonnet' in detail or 'clr_loader' in detail:
        return 'GD01', '新版窗口的 .NET 组件未能加载。请使用官方单文件版，或联系学校管理员检查应用限制。'
    if isinstance(exc,WindowUnavailable):
        return 'GD02', '新版窗口未能启动。请检查 Microsoft Edge WebView2 运行组件。'
    return 'GD03', '程序无法正常运行。请先确认目录可写，退出后重试。'


def save_report(exc,folder=None):
    """Keep only code locations, never exception text, student data or session tokens."""
    try:
        folder=Path(folder or os.environ['LOCALAPPDATA'])/'GradeDesk'
        folder.mkdir(parents=True,exist_ok=True)
        code,reason=explain(exc)
        lines=[APP_VERSION,code,reason,time.strftime('%Y-%m-%d %H:%M:%S')]
        if hasattr(sys,'getwindowsversion'):
            lines.append('Windows build '+str(sys.getwindowsversion().build))
        chain=traceback.TracebackException.from_exception(exc)
        while chain:
            lines.append(chain.exc_type.__name__)
            for frame in chain.stack:
                lines.append(f'  {Path(frame.filename).name}:{frame.lineno} {frame.name}')
            chain=chain.__cause__ or chain.__context__
        (folder/'startup-error.txt').write_text('\n'.join(lines),encoding='utf-8-sig')
        return True
    except Exception:
        return False


def run_classic():
    from app import run_classic as start
    start()


def launch():
    if '--classic' in sys.argv:
        run_classic()
        return
    try:
        modern()
    except WindowUnavailable as exc:
        code,reason=explain(exc)
        info='\n诊断已保存到 %LOCALAPPDATA%\\GradeDesk\\startup-error.txt' if save_report(exc) else ''
        if message(f'{code}  {reason}{info}\n\n是否使用经典界面继续？部分新版功能在经典界面中不可用。',0x34)==6:
            run_classic()
        else:
            return 1
    return 0


def main():
    if '--startup-check' in sys.argv:
        try:
            with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
                modern(tmp)
            return 0
        except Exception as exc:
            save_report(exc)
            return 1
    try:
        return launch() or 0
    except Exception as exc:
        code,reason=explain(exc)
        info='\n请将 %LOCALAPPDATA%\\GradeDesk\\startup-error.txt 提供给开发者。' if save_report(exc) else ''
        message(f'{code}  {reason}{info}')
        return 1


if __name__=='__main__':
    multiprocessing.freeze_support()
    sys.exit(main())
