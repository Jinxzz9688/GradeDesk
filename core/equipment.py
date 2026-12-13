"""Local hardware preferences independent of assignment data."""
import re
from pathlib import Path

OPTIONS = [('phone','手机'), ('computer','电脑'), ('mfp','打印扫描一体机'),
           ('scanner','独立扫描仪'), ('printer','独立彩印机')]
PAPERS = {'A4 · 210 × 297 mm':[210,297], '16K · 195 × 270 mm':[195,270],
          'A3 · 297 × 420 mm':[297,420], 'A5 · 148 × 210 mm':[148,210], 'B5 · 176 × 250 mm':[176,250]}


def paper_mm(value):
    for label,size in PAPERS.items():
        if value in (label,label.split()[0]):return size[:]
    parts=re.split('[,，xX×]',value)
    if len(parts)!=2 or not all(s.strip().isdigit() and 70<=int(s)<=600 for s in parts):
        raise ValueError('请选择纸型或输入宽×高，例如 190×260，单位毫米，范围 70–600。')
    return list(map(int,parts))


def paper_label(size):
    return next((label for label,dims in PAPERS.items() if dims==size),'×'.join(f'{n:g}' for n in size))



def preferences(local):
    saved=local.equipment()
    items=['computer']
    if 'scanner_profile' in local.devices:items.append('scanner')
    if 'printer_name' in local.devices:items.append('printer')
    if saved:items=[key for key,_ in OPTIONS if key in saved['items']]
    size=(saved or {}).get('paper')
    try:size=paper_mm('×'.join(map(str,size)))
    except (ValueError,TypeError):size=[210,297]
    return dict(items=items,paper=size)


def can_scan(config):
    return bool({'scanner','mfp'}.intersection(config['items']))


def can_print(config):
    return bool({'printer','mfp'}.intersection(config['items']))


def photo_order(files):
    def key(path):
        return [int(s) if s.isdigit() else s.casefold() for s in re.split(r'([0-9]+)',Path(path).name)]
    return sorted(files,key=key)


def read_photos(files,paper=None):
    from PIL import Image,ImageOps
    from core.geometry import encode
    import numpy as np
    pages=[]
    for i,path in enumerate(files,1):
        with Image.open(path) as image:
            if image.width*image.height>64_000_000:raise ValueError(f'第 {i} 张照片过大，请降低分辨率。')
            image.thumbnail((3600,3600))
            rgb=ImageOps.exif_transpose(image).convert('RGB')
            from core.mobile import correct_photo
            pixels=correct_photo(np.asarray(rgb),paper) if paper else np.asarray(rgb)
            pages.append(encode(pixels,f'照片 {i}'))
    return pages


def update_actions(app):
    if not hasattr(app,'equipment'):return
    config=app.equipment
    label='整叠扫描 · 教师卷在上' if can_scan(config) else (
        '导入照片或整叠 PDF' if 'phone' in config['items'] else '导入整叠 PDF')
    app.stack_button.configure(text=label)
    for _,_,button,pdf in getattr(app,'print_faces',{}).values():
        if can_print(config):
            if not button.winfo_manager():button.pack(side='left',before=pdf,padx=(0,6))
        else:button.pack_forget()


def show(app):
    import tkinter as tk
    from tkinter import ttk,messagebox
    dialog=tk.Toplevel(app.root)
    dialog.title('设备与纸张')
    dialog.transient(app.root)
    body=ttk.Frame(dialog,padding=22)
    body.pack(fill='both',expand=True)
    ttk.Label(body,text='你有哪些设备？可多选',style='Title.TLabel').pack(anchor='w',pady=(0,8))
    values={}
    for key,label in OPTIONS:
        values[key]=tk.BooleanVar(dialog,value=key in app.equipment['items'])
        ttk.Checkbutton(body,text=label,variable=values[key]).pack(anchor='w',pady=3)
    ttk.Label(body,text='常用纸型或自定义宽×高（毫米）').pack(anchor='w',pady=(12,4))
    paper=ttk.Combobox(body,values=list(PAPERS),width=32)
    paper.set(paper_label(app.equipment['paper']))
    paper.pack(fill='x')
    from core.discovery import picker
    save_devices=picker(app,body)
    hint=tk.StringVar(dialog)
    def preview(*_):
        config=dict(items=[k for k,v in values.items() if v.get()])
        modes=['PDF 导入']
        if 'phone' in config['items']:modes.append('手机照片导入')
        if can_scan(config):modes.append('整叠扫描')
        modes.append('原卷套印' if can_print(config) else 'PDF 导出')
        hint.set(' · '.join(modes))
    for v in values.values():v.trace_add('write',preview)
    preview()
    ttk.Label(body,textvariable=hint,wraplength=350,style='Muted.TLabel').pack(anchor='w',pady=12)
    def save():
        items=[k for k,v in values.items() if v.get()]
        try:
            size=paper_mm(paper.get())
            save_devices()
            app.local_preferences.save_equipment(items,size)
        except (OSError,ValueError) as exc:
            messagebox.showerror('无法保存设备',str(exc),parent=dialog)
            return
        app.equipment=dict(items=items,paper=size[:])
        if not app.path and not app.project['blank'] and not app.project['submissions']:
            app.paper.set(','.join(map(str,size)))
        update_actions(app)
        dialog.destroy()
    ttk.Button(body,text='保存并使用',command=save,style='Primary.TButton').pack(fill='x')
    dialog.grab_set()
