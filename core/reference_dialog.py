"""Step 1: optional electronic original and direct or already-scanned 16K pages."""
from pathlib import Path
import tkinter as tk
from tkinter import ttk, filedialog, messagebox

from core.engine import load_pages
from core.reference_pair import (PAPER_16K, build_student_templates, build_templates, physical_scan,
                                 reusable_blank_scans, same_template_images,
                                 student_reference_scans)
from core.viewer import PageViewer


def _short(text,limit=58):
    return text if len(text)<=limit else text[:limit-16]+'…'+text[-15:]


class ReferenceDialog(tk.Toplevel):
    def __init__(self,app,student_reference=False):
        super().__init__(app.root)
        self.app=app
        self.student_reference=student_reference
        self.title('电子 PDF＋学生原卷' if student_reference else '联合建模板')
        self.transient(app.root)
        self.geometry('740x460' if student_reference else '685x415')
        self.minsize(590,375)
        self.grab_set()
        self.protocol('WM_DELETE_WINDOW',self.close)
        self.bind('<Escape>',lambda e:self.close())
        self.active=False
        self.pdf=''
        self.pages=[] if student_reference else list(reusable_blank_scans(app.project['blank']))
        self.reused=bool(self.pages)
        self.confirmed=tk.BooleanVar(self,value=False)
        self.pdf_label=tk.StringVar(self)
        self.scan_label=tk.StringVar(self)
        self.hint=tk.StringVar(self)
        self.progress_trace=app.progress_text.trace_add('write',self.show_progress)
        self.columnconfigure(0,weight=1)
        self.rowconfigure(0,weight=1)

        # Footer always gets its own grid row. File names never push it down.
        view=ttk.Frame(self);view.grid(row=0,column=0,sticky='nsew')
        scroll=ttk.Scrollbar(view,orient='vertical')
        canvas=tk.Canvas(view,highlightthickness=0,background=ttk.Style(self).lookup('TFrame','background'),
                         yscrollcommand=scroll.set)
        scroll.configure(command=canvas.yview)
        scroll.pack(side='right',fill='y');canvas.pack(side='left',fill='both',expand=True)
        body=ttk.Frame(canvas,padding=(12,10))
        inner=canvas.create_window((0,0),window=body,anchor='nw')
        canvas.bind('<Configure>',lambda e:canvas.itemconfigure(inner,width=e.width))
        body.bind('<Configure>',lambda e:canvas.configure(scrollregion=canvas.bbox('all')))
        from core.platform_utils import scroll_canvas
        self.bind('<MouseWheel>',lambda e:scroll_canvas(canvas,e))
        footer=ttk.Frame(self,padding=(12,8));footer.grid(row=1,column=0,sticky='ew')
        self.status=ttk.Label(footer,textvariable=self.hint,wraplength=390)
        self.status.pack(side='left',fill='x',expand=True,padx=(0,8))
        self.ok=ttk.Button(footer,text='确定并建模板',command=self.build)
        self.ok.pack(side='right',padx=(6,0))
        ttk.Button(footer,text='关闭',command=self.close).pack(side='right')

        ttk.Label(body,text='扫描件固定为 16K（195 × 270 mm）；电子 PDF 可用原有尺寸。双面先扫正面，再翻纸扫背面。',
                  wraplength=550).pack(anchor='w',pady=(0,8))
        pdf=ttk.LabelFrame(body,text='干净电子 PDF（必选，用来生成答案）' if student_reference else '电子 PDF（可选）',padding=7)
        pdf.pack(fill='x',pady=(0,8))
        self.actions=[]
        row=ttk.Frame(pdf);row.pack(fill='x')
        self.action(row,'选择电子 PDF',self.pick_pdf)
        self.action(row,'清除',self.clear_pdf)
        ttk.Label(pdf,textvariable=self.pdf_label,wraplength=540).pack(anchor='w',pady=(4,0))
        self.pdf_selection=tk.StringVar(self)
        if student_reference:
            row=ttk.Frame(pdf);row.pack(fill='x',pady=(4,0))
            ttk.Label(row,text='只用 PDF 指定页（可留空，例如 2 或 2,3）：').pack(side='left')
            entry=ttk.Entry(row,textvariable=self.pdf_selection,width=9);entry.pack(side='left')
            self.actions.append(entry)

        scans=ttk.LabelFrame(body,text='学生原卷（必选，只用来确定纸面位置）' if student_reference else '实物空白卷（可选）',padding=7)
        scans.pack(fill='x')
        row=ttk.Frame(scans);row.pack(fill='x')
        self.front=self.action(row,'扫描正面',lambda:self.scan_side(0))
        self.back=self.action(row,'扫描背面',lambda:self.scan_side(1))
        self.preview=self.action(row,'查看已扫',self.view_scans)
        self.clear=self.action(row,'清除扫描',self.clear_scans)
        ttk.Label(scans,textvariable=self.scan_label,wraplength=540).pack(anchor='w',pady=(4,3))
        if student_reference and app.project['submissions'] and len(app.project['blank']) in (1,2):
            self.action(row,'用第3步选中的原卷',self.use_submission)
        self.check=ttk.Checkbutton(scans,text=('已确认是与学生同批印制的原卷，扫描保留四边，页序与 PDF 一致'
                    if student_reference else '已确认是印好的空白卷，保留四边、没有手写'),variable=self.confirmed,command=self.sync)
        self.check.pack(anchor='w')
        extra=ttk.Frame(body);extra.pack(fill='x',pady=(6,0))
        self.action(extra,'扫描设备设置',self.device_setup)
        self.action(extra,'导入已有扫描文件（备用）',self.pick_scans)
        self.sync()

    def action(self,parent,label,command):
        b=ttk.Button(parent,text=label,command=command)
        b.pack(side='left',padx=(0,5))
        self.actions.append(b)
        return b

    def sync(self):
        self.pdf_label.set('已选：'+_short(Path(self.pdf).name) if self.pdf else
                           ('请选择未填写的同一套电子 PDF' if self.student_reference else '未选（也可以只扫空白卷）'))
        self.scan_label.set(('已就绪：正面'+('、背面' if len(self.pages)==2 else '')+
                            (('（复用已有学生原卷）' if self.student_reference else '（复用第 1 步扫描）') if self.reused else ''))
                            if self.pages else ('未扫描学生原卷' if self.student_reference else '未扫描（也可以只用电子 PDF）'))
        for b in self.actions+[self.ok,self.check]:
            b.state(['disabled' if self.active else '!disabled'])
        if not self.active:
            for b in (self.back,self.preview,self.clear,self.check):
                if not self.pages:b.state(['disabled'])
            if self.student_reference and not (self.pdf and self.pages):
                self.ok.state(['disabled'])
                self.hint.set('选择干净电子 PDF，并扫描同一套学生原卷。')
            elif not (self.pdf or self.pages):
                self.ok.state(['disabled'])
                self.hint.set('先选择电子 PDF 或扫描正面。')
            elif self.pages and not self.confirmed.get():
                # Let the visible button explain what still needs confirming.
                self.hint.set('核对原卷后勾选，再点「确定并建模板」。')
            else:
                self.hint.set('可以建模板。')

    def close(self):
        if not self.active:self.destroy()

    def destroy(self):
        self.app.progress_text.trace_remove('write',self.progress_trace)
        super().destroy()

    def show_progress(self,*args):
        if self.active:self.hint.set(self.app.progress_text.get())

    def pick_pdf(self):
        path=filedialog.askopenfilename(parent=self,filetypes=[('电子 PDF','*.pdf')])
        if path:self.pdf=path;self.sync()

    def clear_pdf(self):
        self.pdf='';self.pdf_selection.set('');self.sync()

    def clear_scans(self):
        self.pages=[];self.reused=False;self.confirmed.set(False);self.sync()

    def view_scans(self):
        if self.pages:PageViewer(self.app.root,self.pages,'查看实物扫描（按正、背顺序）')

    def use_submission(self):
        try:
            selected=self.app.stree.selection()
            original=self.app.project['submissions'][int(selected[0])] if selected else None
            self.pages=student_reference_scans(original,len(self.app.project['blank']))
        except ValueError as exc:
            messagebox.showerror('不能使用这份原卷',str(exc),parent=self);return
        self.reused=True;self.confirmed.set(False);self.sync()

    def device_setup(self):
        # The legacy settings window is non-modal. Keep it reachable while the
        # template dialog is open, then restore this dialog's modal grab.
        self.app.device_setup(owner=self)

    def run_local(self,task,callback,label):
        if self.active or self.app.locked():return
        self.active=True;self.sync();self.hint.set(label)
        def work():
            try:return True,task()
            except Exception as exc:return False,str(exc)
        def done(result):
            self.active=False;self.sync()
            ok,value=result
            if not ok:
                self.hint.set('操作未完成，可以修改选项后重试。')
                messagebox.showerror('操作未完成',value,parent=self)
                return
            callback(value)
        self.app.worker(work,done)

    def scan_side(self,index):
        if index==1 and not self.pages:return
        if self.pages and index==0 and not messagebox.askyesno(
            '重扫正面','重扫成功后将替换正面，并清除原背面，以免混入另一张纸。继续？',parent=self):return
        settings=self.app.device_settings()
        def task():
            pages=self.app.scan_pages(settings,PAPER_16K)
            if len(pages)!=1:raise ValueError('每次只放一张原卷，扫描配置请选择单面。')
            page=physical_scan(pages[0],PAPER_16K)
            page['template_scan_source']='device'
            return page
        def done(page):
            self.pages=[page] if index==0 else [self.pages[0],page]
            if index==0:self.reused=False
            self.confirmed.set(False);self.sync()
        self.run_local(task,done,'正在扫描'+('正面' if index==0 else '背面')+'…')

    def pick_scans(self):
        paths=filedialog.askopenfilenames(parent=self,filetypes=[('扫描 PDF 或图片','*.pdf *.png *.jpg *.jpeg')])
        if not paths:return
        if self.pdf in paths:
            messagebox.showerror('文件重复','电子原稿和实物扫描请选择不同文件。',parent=self);return
        def task():
            pages=[page for path in paths for page in load_pages(path)]
            if not 1<=len(pages)<=2:raise ValueError('请选择一张纸的正、背面，按正、背顺序。')
            return [physical_scan(page,PAPER_16K) for page in pages]
        def done(pages):
            self.pages=pages;self.reused=False;self.confirmed.set(False);self.sync()
        self.run_local(task,done,'正在读取原卷扫描…')

    def build(self):
        if self.pages and not self.confirmed.get():
            prompt=('请先核对是与 PDF 同一套、同批印制的原卷，并保留四边，然后勾选。' if self.student_reference
                    else '请先核对已扫页确实没有手写，然后勾选。')
            messagebox.showinfo('确认原卷',prompt,parent=self)
            return
        path=self.pdf;scans=self.pages[:];selection=self.pdf_selection.get()
        project=self.app.project
        retain=self.student_reference and bool(project['blank'] and
                                               (project['questions'] or project['submissions'] or project['runs']))
        if retain and not messagebox.askyesno('更新当前项目的纸面',
                '仅用于同一套试题。核对通过后，保留原答案、学生扫描和判分，重新换算已有批注的位置。'
                '\n如在做另一套试题，请取消并新建项目。继续？',parent=self):return
        def task():
            electronic=load_pages(path) if path else []
            if len(electronic)>2 and not self.student_reference:
                raise ValueError('联合模板支持一张纸的正、背两面。多页原稿请用普通导入。')
            progress=lambda text:self.app.events.put(('progress',text))
            pages=(build_student_templates(electronic,scans,progress,selection) if self.student_reference
                   else build_templates(electronic,scans,PAPER_16K,progress))
            if retain:
                from core.reference_migration import migrate_student_reference
                return pages,migrate_student_reference(project,pages,PAPER_16K,progress)
            return pages,None
        self.run_local(task,lambda result:self.finish(result[0],bool(scans),result[1]),'正在读取 PDF 并对齐纸面…')

    def finish(self,pages,has_scans,migration=None):
        project=self.app.project
        if migration is not None:
            questions,runs,failed=migration
            self.app.commit_reference_pair(pages,True,has_scans,migration=(questions,runs))
            self.destroy()
            text=f'已将 {len(runs)} 份已有批注换算到学生原卷纸面，保留原判分与审核状态。'
            if failed:text+=f'\n另有 {failed} 份旧批注无法安全换算；原扫描保留，请到第3步处理。'
            text+='\n请到第4步查看首份位置，确认后到第5步重新生成批注。'
            messagebox.showinfo('纸面基准已更新',text,parent=self.app.root)
            return
        keep=same_template_images(project['blank'],pages)
        has_work=bool(project['questions'] or project['submissions'] or project['runs'])
        if keep and has_work and not messagebox.askyesno('保留当前项目',
                '纸面图片未变，将保留答案和学生卷。新的模板定位需要重新批改和确认打印位置。继续？',parent=self):return
        if not keep and has_work and not messagebox.askyesno('替换当前试卷',
                '纸面已经变化。应用新模板会清空当前题目、学生卷和批改结果。如要保留，请关闭窗口后先另存项目。确定替换？',parent=self):return
        self.app.commit_reference_pair(pages,keep,has_scans)
        self.destroy()
        n=sum(bool(p.get('paper_reference')) for p in pages)
        text=(f'模板共 {len(pages)} 面，已按 16K 学生原卷的纸面定位；下一步用电子 PDF 生成答案。'
              if self.student_reference else f'模板共 {len(pages)} 面，其中 {n} 面使用 16K 实物空白扫描。')
        if n<len(pages):text+='\n未扫描的面仍用电子稿定位，不启用本地笔迹差分。'
        if not self.student_reference:
            text+='\n下一步请核对原答案后重新批改。' if keep and has_work else '\n下一步请生成或识别参考答案。'
        messagebox.showinfo('模板已准备好',text,parent=self.app.root)
