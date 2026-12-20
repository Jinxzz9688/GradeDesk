import tkinter as tk
from tkinter import ttk,messagebox,filedialog
import os
from core.paper_setup import margin,make_sheet,read_calibration,profile
def details(v,paper):
    if not v or len(v)==4:return ''
    x,y=[n*(paper[0]-2*margin(paper[0])) for n in v[4:]]
    return f'\n右侧相对左侧  X {x:+.2f} mm   Y {y:+.2f} mm（已分开补偿）'

from core.devices import print_pdf
from core.engine import load_pages


def calibrate(app):
    if app.locked():return
    from core.equipment import paper_picker
    win=tk.Toplevel(app.root)
    win.title('首次校准 · 选择实际纸张')
    win.transient(app.root)
    from core import dialog_ui
    frame=dialog_ui.form(win,20)
    ttk.Label(frame,text='请选择要校准的纸型，或自定义宽和高（70–600 mm）。').pack()
    picker=ttk.Frame(frame);picker.pack(fill='x')
    read=paper_picker(picker,app.paper_size())
    def proceed():
        try:size=read()
        except ValueError as e:
            messagebox.showerror('请检查尺寸',str(e),parent=win);return
        win.destroy()
        _calibrate_size(app,size)
    ttk.Label(frame,text='只校准所选尺寸，不改变现有作业纸型。打印时请按实际大小输出。').pack(pady=8)
    foot=dialog_ui.action_bar(win)
    ttk.Button(foot,text='取消',command=win.destroy).pack(side='left')
    ttk.Button(foot,text='下一步 · 生成校准纸',style='Primary.TButton',command=proceed).pack(side='right')
    win.grab_set()

def _calibrate_size(app,paper):
    cfg=app.device_settings()
    win=tk.Toplevel(app.root)
    win.title('首次使用 · 校准纸张')
    win.transient(app.root)
    from core import dialog_ui
    box=dialog_ui.form(win,20)
    printer=cfg.get('printer_name') or '未配置打印机'
    ttk.Label(box,text=f'{printer}  ·  {paper[0]:g} × {paper[1]:g} mm  ·  实际大小 100%',style='Title.TLabel').pack(anchor='w')
    ttk.Label(box,text='请使用与作业相同的纸型和进纸方式。更换设备或纸型后请重新校准。\n默认校准一次，正背面共用。只有背面试印仍偏时才需要单独校准。').pack(pady=10,anchor='w')
    side=tk.IntVar(value=1)
    row=ttk.Frame(box);row.pack(fill='x')
    for i,name in [(1,'正面（默认两面共用）'),(2,'背面单独校准（可选）')]:ttk.Radiobutton(row,text=name,variable=side,value=i).pack(side='left')
    status=tk.StringVar()
    def refresh(*_):
        from core.print_calibration import calibration_source
        source,val=calibration_source(app.device_settings(),side.get(),paper)
        label='本面实测' if source==side.get() else ('沿用正面校准' if source==1 else '沿用背面校准')
        status.set(f'{label} · 当前偏差（毫米）  上方 X/Y {val[0]:g}, {val[1]:g}    下方 X/Y {val[2]:g}, {val[3]:g}'+details(val,paper) if val else '该面尚未校准')
    side.trace_add('write',refresh)
    refresh()
    ttk.Label(box,textvariable=status).pack(anchor='w',pady=8)
    def output(direct):
        if app.locked():return
        path=make_sheet(paper)
        if not direct:
            from core.platform_utils import open_path
            try:open_path(path)
            except OSError:messagebox.showinfo('校准纸 PDF',str(path),parent=win)
            return
        if not messagebox.askokcancel('打印一张校准纸',f'{printer} · 请先放好空白纸。',parent=win):return
        app.worker(lambda:print_pdf(cfg.get('print_exe',''),printer,path,paper),lambda _:app.status.set('校准纸已提交，请等待出纸后再扫描。'))
    def store(n,value):
        if app.device_settings().get('printer_name')!=cfg.get('printer_name'):
            raise ValueError('设备或纸型已变化，请重新校准')
        profile(cfg,n,paper,value)
        if list(app.paper_size())!=paper:
            app.status.set('已更新所选纸型的校准，使用相同尺寸时生效。');return
        app.settings().setdefault('print_geometry',{}).pop(str(n),None)
        for entry in app.project.get('calibrations',{}).values():entry.pop(str(n),None)
        app.checkpoint()
        app.status.set('已更新该面套印校准。请重新生成批注，先试印一张。')
    def read(scan):
        if app.locked():return
        n=side.get()
        from pathlib import Path
        folder=Path('C:/Users/Public/Documents/ScanDoc')
        path=None if scan else filedialog.askopenfilename(parent=win,initialdir=str(folder) if folder.exists() else None,filetypes=[('校准纸','*.pdf *.png *.jpg *.jpeg')])
        if not scan and not path:return
        win.destroy()
        def task():
            pages=app.scan_pages(cfg,paper) if scan else load_pages(path)
            return read_calibration(pages,paper)
        def done(v):
            label='正面' if n==1 else '背面'
            if messagebox.askyesno('保存自动校准',f'{printer} · {label} · 单位 mm\n上方偏差 X {v[0]:+.2f}  Y {v[1]:+.2f}\n下方偏差 X {v[2]:+.2f}  Y {v[3]:+.2f}{details(v,paper)}\n将反向补偿，替换同纸型项目的该面手动校准，并供相同配置复用。\n请勿再叠加相同的批次微调。保存吗？'):
                store(n,v)
        app.worker(task,done)
    def repair():
        from core.hanvon_webscan import repair_listener
        if app.locked():return
        if messagebox.askokcancel('修复汉王连接','确认滚轮已停止且其他程序未扫描。将重启无活动连接的 WebScanner，不会进纸。',parent=win):
            app.worker(repair_listener,lambda name:messagebox.showinfo('驱动已连接',name+'，现在可以扫描。',parent=win))
    for title,items in [
        ('① 打印一张校准纸',[('直接打印一张',lambda:output(True)),('打开校准 PDF',lambda:output(False))]),
        ('② 按平时方式扫描，双圆点在图像左上角',[('导入扫描 PDF 或图片',lambda:read(False)),('扫描校准纸',lambda:read(True)),('修复汉王连接',repair)])]:
        ttk.Label(box,text=title).pack(anchor='w',pady=6)
        line=ttk.Frame(box);line.pack(fill='x')
        for label,fn in items:ttk.Button(line,text=label,command=fn).pack(side='left',padx=4)
    def reset():
        if app.locked():return
        if messagebox.askyesno('清除','清除本面校准？若另一面有校准记录，将自动沿用。',parent=win):
            store(side.get(),None);refresh()
    ttk.Label(box,text='③ 保存后，在打印与讲评中选择「仅试印第一张」核对。').pack(anchor='w',pady=12)
    foot=dialog_ui.action_bar(win)
    ttk.Button(foot,text='清除该面校准',command=reset).pack(side='left')
    ttk.Button(foot,text='更换纸型',command=lambda:(win.destroy(),calibrate(app))).pack(side='left',padx=6)
    ttk.Button(foot,text='关闭',command=win.destroy).pack(side='right',padx=(6,0))
    if list(app.paper_size())==paper:ttk.Button(foot,text='手动校准',command=lambda:(win.destroy(),app.print_calibration_dialog())).pack(side='right')
    win.grab_set()
