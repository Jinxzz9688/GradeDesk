"""Explicit, local NAPS2 scan bridge. Never deletes blank pages or guesses duplex order."""
import subprocess, os
from pathlib import Path

def scan(executable,profile,output,paper,*,duplex=False,cancel=None):
    if os.name!='nt':raise ValueError('扫描直连需要Windows；当前环境可导入PDF模拟流程')
    exe=Path(executable)
    if not exe.is_file():raise ValueError('请选择已安装的NAPS2.Console.exe')
    if not profile.strip():raise ValueError('请先在NAPS2建立单面扫描配置并填写配置名称')
    args=[str(exe),'-p',profile,'-o',str(output),'--pagesize',f'{paper[0]}x{paper[1]}mm']
    if duplex:args.extend(["--source","duplex"])
    from core.scan_control import console
    result=console(args,cancel,text=True,timeout=600,creationflags=0x08000000)
    if result.returncode or not Path(output).exists():raise ValueError('扫描未完成，检查设备/纸张/NAPS2配置。'+(result.stderr or result.stdout)[-800:])
    return str(output)

def print_pdf(executable,printer,pdf,paper,mode='simplex'):
    if mode not in ('simplex','duplexlong','duplexshort'):raise ValueError('打印方式无效')
    if os.name!='nt':raise ValueError('自动打印桥接只支持Windows')
    if not Path(executable).is_file() or not printer.strip():raise ValueError('请先设置SumatraPDF.exe路径和Windows打印机名称')
    sheet='A4' if tuple(paper)==(210,297) else f'{paper[0]:g}mm x {paper[1]:g}mm'
    settings=f'noscale,{mode},color,disable-auto-rotation,paper={sheet}'
    result=subprocess.run([str(executable),'-print-to',printer,'-print-settings',settings,str(pdf)],capture_output=True,timeout=180,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
    if result.returncode:raise ValueError('打印桥接返回错误；先查看打印队列，避免重复打印')
