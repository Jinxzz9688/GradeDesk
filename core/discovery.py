"""Windows driver inventory. Run off the Tk thread."""
import json
import subprocess
import threading
import queue
from pathlib import Path
from core.hanvon_stack import DEFAULT_CONSOLE

SCRIPT = r"""
[Console]::OutputEncoding=[Text.Encoding]::UTF8
Add-Type -AssemblyName System.Drawing
foreach($name in [Drawing.Printing.PrinterSettings]::InstalledPrinters){
 $p=New-Object Drawing.Printing.PrinterSettings
 $p.PrinterName=$name
 if($p.IsValid){[pscustomobject]@{kind='print';name=$name;color=$p.SupportsColor;duplex=$p.CanDuplex}|ConvertTo-Json -Compress}
}
$manager=New-Object -ComObject WIA.DeviceManager
foreach($info in $manager.DeviceInfos){
 if($info.Type -ne 1){continue}
 $flags=$null
 try{$flags=($info.Connect().Properties | Where-Object PropertyID -eq 3086).Value}catch{}
 [pscustomobject]@{kind='wia';name=($info.Properties | Where-Object PropertyID -eq 7).Value;flags=$flags}|ConvertTo-Json -Compress
}
"""


def detect(exe):
    def lines(args):
        try:
            result=subprocess.run(args,capture_output=True,timeout=18,creationflags=subprocess.CREATE_NO_WINDOW)
            try:return result.stdout.decode('utf-8-sig').splitlines()
            except UnicodeDecodeError:return result.stdout.decode('mbcs',errors='replace').splitlines()
        except (OSError,subprocess.TimeoutExpired):return []
    printers=[]
    scanners=[]
    for line in lines(['powershell.exe','-NoProfile','-NonInteractive','-Command',SCRIPT]):
        try:item=json.loads(line)
        except ValueError:continue
        if item['kind']=='print':
            printers.append((item['name'],('彩色' if item['color'] else '黑白')+(' · 可翻面，默认单面' if item['duplex'] and 'ST313W' not in item['name'].upper() else ' · 单面')))
        else:
            if not item.get('name'):continue
            flags=item['flags']
            note='进纸能力未知' if flags is None else ('输稿器' if flags&1 else '平板')+(' · 双面' if flags&4 else ' · 单面')
            scanners.append(('wia:'+item['name'],note))
    if Path(exe).is_file():
        for name in lines([exe,'--listdevices','--driver','twain']):
            if name.strip():scanners.append(('twain:'+name.strip(),'进纸能力请核对驱动'))
        for name in lines([exe,'--listdevices','--driver','wia']):
            entry='wia:'+name.strip()
            if name.strip() and not any(k==entry for k,_ in scanners):
                scanners.append((entry,'进纸能力未知'))
    return scanners,printers


def picker(app,parent):
    from tkinter import ttk
    devices=app.local_preferences.devices
    exe=devices.get('scanner_exe',DEFAULT_CONSOLE)
    box=ttk.Frame(parent)
    box.pack(fill='x')
    choices=[]
    result=queue.Queue()
    def poll():
        if result.empty():
            parent.after(200,poll)
            return
        for label,items in zip(('扫描仪','打印机'),result.get()):
            if not items:continue
            combo=ttk.Combobox(box,state='readonly',width=45,values=[label+' · 沿用设置']+[f'{n} · {note}' for n,note in items])
            combo.current(0)
            combo.pack(pady=2)
            choices.append((label,combo,items))
        button.configure(text='已检测设备，请选择' if choices else '未检测到设备，可在高级设置手动连接')
    def start():
        button.configure(text='正在检测…',state='disabled')
        threading.Thread(target=lambda:result.put(detect(exe)),daemon=True).start()
        poll()
    button=ttk.Button(box,text='检测并选择本机设备',command=start)
    button.pack()
    def save():
        import os
        selected={}
        for label,combo,items in choices:
            if combo.current()<1:continue
            name=items[combo.current()-1][0]
            if label=='扫描仪':
                if not Path(exe).is_file():raise ValueError('请先安装 NAPS2，再选择扫描仪。')
                selected.update(scanner_profile=name,scanner_exe=exe)
            else:
                paths=[Path(devices.get('print_exe',''))]+[Path(os.environ.get(k,''))/'SumatraPDF/SumatraPDF.exe' for k in ('LOCALAPPDATA','ProgramFiles')]
                path=next((p for p in paths if p.is_file()),None)
                if not path:raise ValueError('请在高级设置中先连接 SumatraPDF。')
                selected.update(printer_name=name,print_exe=str(path))
        if selected:app.local_preferences.save_devices(selected)
    return save
