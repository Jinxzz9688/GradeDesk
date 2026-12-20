"""Long worksheets use explicit page mappings, independent of duplex sheet pairing."""
import time
import uuid


def context_pages(pages, count, target):
    if len(pages)<=8:
        return pages
    # Preserve global page labels. Include neighbours on both sides of a split.
    refs=pages[count:]
    slots=min(len(refs),max(3,8-count))
    width=min(count,8-slots)
    start=max(0,min(target-1-width//2,count-width))
    mid=round((target-1)*(len(refs)-1)/max(1,count-1))
    offset=max(0,min(mid-slots//2,len(refs)-slots))
    return pages[start:start+width]+refs[offset:offset+slots]


def parse_mapping(text,n):
    result=[]
    for token in text.replace('，',',').split(','):
        limits=token.strip().split('-')
        if len(limits)>2 or not all(k.strip().isdigit() for k in limits):
            raise ValueError('页码请按 1-5,7,9-12 的格式填写。')
        a,b=int(limits[0]),int(limits[-1])
        if not 1<=a<=b<=n:raise ValueError(f'页码须在 1 到 {n} 内。')
        result.extend(range(a,b+1))
    if len(set(result))!=len(result):raise ValueError('同一份作业不能重复对应同一模板页。')
    return result


def split_books(files,mapping,n,name):
    if not mapping or not files:raise ValueError('请选择作业和模板页。')
    width=len(mapping)
    batch=dict(id=uuid.uuid4().hex,name=name,duplex=False,reverse_scan=False,booklet=True,booklet_mapping=mapping[:])
    subs=[]
    for label,pages in files:
        if not pages or len(pages)%width:
            raise ValueError(f'{label} 共 {len(pages)} 页，无法按每份 {width} 页完整分组。请检查缺页、空白背面或模板页码。不同页数请分开导入。')
        for pos in range(0,len(pages),width):
            subs.append(dict(id=uuid.uuid4().hex,batch_id=batch['id'],name=f'{name} / {len(subs)+1:03d}',
                pages=pages[pos:pos+width],mapping=mapping[:],paper_confirmed=True,
                confirmed_template_pages=mapping[:] if len(mapping)<n else None))
    batch['count']=len(subs)
    return batch,subs


def import_books(app,scan=False):
    from pathlib import Path
    from tkinter import filedialog,messagebox,simpledialog
    from core.engine import load_pages
    if app.locked():return
    project=app.project
    n=len(project['blank'])
    if not n:
        messagebox.showinfo('先导入试题','请先在第 1 步导入完整模板。');return
    paths=[] if scan else filedialog.askopenfilenames(parent=app.root,title='多页作业 · 每个 PDF 内按学生连续排列，或选一组有序图片',filetypes=[('作业','*.pdf *.png *.jpg *.jpeg')])
    if not scan and not paths:return
    pdf=[p.lower().endswith('.pdf') for p in paths]
    if any(pdf) and not all(pdf):
        messagebox.showinfo('请分开导入','PDF 和图片请分开导入。');return
    text=simpledialog.askstring('多页作业',f'模板共 {n} 页。每位学生实际提交了哪些模板页？按进纸顺序填写。\n例如 1-16 表示每人16页，1-4,6 表示跳过第5页。\n不同页数请分批导入，缺页不会自动判错。',initialvalue=f'1-{n}',parent=app.root)
    if text is None:return
    try:mapping=parse_mapping(text,n)
    except ValueError as e:messagebox.showerror('页码错误',str(e));return
    if scan:
        duplex=messagebox.askyesnocancel('多页扫描','双面进纸吗？是 = 正背交替，否 = 单面连续。请按学生顺序放入，保留空白页。')
        if duplex is None:return
        if duplex and len(mapping)%2:
            messagebox.showerror('请核对页数','双面连续扫描每份须有偶数面。奇数页请用单面扫描或导入已整理的 PDF。');return
        settings=app.device_settings()
        paper=app.paper_size()
    def job():
        files=[(Path(path).name,load_pages(path)) for path in paths]
        if scan:files=[('扫描',app.scan_pages(settings,paper,duplex=duplex))]
        elif not any(pdf):files=[('所选图片',[p for _,pages in files for p in pages])]
        name=time.strftime('多页作业 %m%d_%H%M%S')
        batch,subs=split_books(files,mapping,n,name)
        return batch,subs,files
    def ready(data):
        if project is not app.project:return
        batch,subs,files=data
        from core.viewer import PageViewer
        import tkinter as tk
        from tkinter import ttk
        win=tk.Toplevel(app.root)
        win.title('多页作业 · 确认分组')
        win.geometry('650x430')
        ttk.Label(win,text=f'共 {len(subs)} 份，每份 {len(mapping)} 页。双击预览，核对每份首页和末页。',wraplength=600).pack(pady=10)
        def accept():
            if app.locked() or project is not app.project:return
            first=len(project['submissions'])
            project.setdefault('batches',[]).append(batch)
            project['submissions'].extend(subs)
            try:app.checkpoint()
            except Exception:
                del project['submissions'][first:]
                project['batches'].pop()
                raise
            win.destroy()
            app.refresh()
            app.stree.selection_set(str(first));app.stree.see(str(first))
            app.refresh_batch_class()
        ttk.Button(win,text='已核对页序，导入同一批次',command=accept,style='Primary.TButton').pack(side='bottom',pady=10)
        rows=tk.Listbox(win)
        scroll=ttk.Scrollbar(win,command=rows.yview)
        scroll.pack(side='right',fill='y')
        rows.configure(yscrollcommand=scroll.set)
        rows.pack(fill='both',expand=True)
        for label,pages in files:
            for j in range(0,len(pages),len(mapping)):
                source=pages[j].get('name','') if not any(pdf) and not scan else label
                rows.insert('end',f'{rows.size()+1:03d}  ·  第 {j+1}–{j+len(mapping)} 页  ·  {source}')
        def preview(event):
            if rows.curselection():
                sub=subs[rows.curselection()[0]]
                PageViewer(win,[(f'模板第 {k} 页',p) for k,p in zip(mapping,sub['pages'])])
        rows.bind('<Double-1>',preview)
        win.transient(app.root);win.grab_set()
    app.worker(job,ready)
