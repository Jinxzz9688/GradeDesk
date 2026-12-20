"""Teacher-first or student-only stacks share the same physical page order."""
from core.geometry import decode,encode
from core.scan_size import scan_problem


def clean_background(image):
    """Whiten faint bleed-through only on synthetic templates. Preserve thin print."""
    import cv2
    gray=cv2.cvtColor(image,cv2.COLOR_RGB2GRAY)
    local=cv2.GaussianBlur(gray,(5,5),0)
    out=image.copy()
    out[(gray>195)&(local>198)]=255
    return out


def _sheet_sharpness(sheet):
    import cv2
    scores=[]
    for p in sheet:
        if not p.get('image') and not p.get('image_ref'):return 0.0
        try:
            g=cv2.cvtColor(decode(p),cv2.COLOR_RGB2GRAY)
            scores.append(float(cv2.Laplacian(g,cv2.CV_64F).var()))
        except Exception:
            return 0.0
    return sum(scores)/len(scores) if scores else 0.0


def rebuild_consensus_templates(project,progress=lambda _:None):
    """Re-synthesize sharp consensus templates from existing student submissions."""
    from core.teacher_layout import aligned_samples,synthesize_virtual_blank,MIN_SAMPLES
    from core.auto_layout import ocr_rows
    from core.image_store import image_base64_hash
    blanks=project.get('blank') or []
    if not blanks or not any(p.get('student_consensus') for p in blanks):
        return False
    count=len(blanks)
    subs=[s for s in project.get('submissions',[])
          if not s.get('excluded') and len(s.get('pages',[]))==count]
    if len(subs)<MIN_SAMPLES:
        return False
    valid=[s['pages'] for s in subs[:8] if not scan_problem(s['pages'],teacher=True)]
    basis=max(valid,key=_sheet_sharpness) if valid else subs[0]['pages']
    fresh=[]
    for side,(old,bpage) in enumerate(zip(blanks,basis),1):
        tpl=dict(old)
        tpl.pop('image_ref',None)
        tpl['image']=encode(decode(bpage))['image']
        for k in ('local_ocr','clean_reference','native_fields','native_size','paper_reference'):
            tpl.pop(k,None)
        fresh.append(tpl)
    progress('正在重新对齐多份学生卷并合成清晰空白模板')
    samples=aligned_samples(dict(blank=fresh,submissions=subs))
    if any(len(samples.get(side,[]))<MIN_SAMPLES for side in range(1,count+1)):
        return False
    for side,tpl in enumerate(fresh,1):
        raw=synthesize_virtual_blank(samples[side])
        try:rows=ocr_rows(encode(raw))
        except Exception:rows=[]
        tpl['image']=encode(clean_background(raw))['image']
        if rows:
            tpl['local_ocr']=dict(sha256=image_base64_hash(tpl),rows=rows,source='before_whitening')
        tpl['name']=f'试题第{side}面（多卷合成）'
        tpl['student_consensus']=True
        tpl['clean_reference']={k:v for k,v in tpl.items() if k!='clean_reference'}
    blanks[:]=fresh
    return True


def student_stack(pages,duplex,source,progress):
    from core.hanvon_stack import split_stack
    from core.teacher_layout import aligned_samples,synthesize_virtual_blank
    count=2 if duplex else 1
    if not pages or len(pages)%count:
        raise ValueError('请至少导入一份完整学生卷，双面需按正面、背面成对排列。')
    # Select the sharpest usable basis without consuming or reordering any student sheet.
    sheets=[pages[i:i+count] for i in range(0,len(pages),count)]
    valid=[s for s in sheets[:6] if not scan_problem(s,teacher=True)]
    basis=max(valid,key=_sheet_sharpness) if valid else next((s for s in sheets if not scan_problem(s,teacher=True)),sheets[0])
    templates=[dict(p,answer_mode=source,name=f'试题第{i}面（学生样卷）') for i,p in enumerate(basis,1)]
    for p in templates:
        for key in ('native_fields','native_size','paper_reference','clean_reference'):
            p.pop(key,None)
    _,rows=split_stack(templates+pages,duplex)
    if len(rows)>=5 and not scan_problem(templates,teacher=True):
        progress('正在本机提取多份学生卷共有的印刷内容')
        samples=aligned_samples(dict(blank=templates,submissions=rows))
        for side,template in enumerate(templates,1):
            if len(samples.get(side,[]))>=5:
                raw=synthesize_virtual_blank(samples[side])
                # OCR before whitening preserves fine digits and punctuation.
                from core.auto_layout import ocr_rows
                from core.image_store import image_base64_hash
                try:rows=ocr_rows(encode(raw))
                except Exception:rows=[]
                template['image']=encode(clean_background(raw))['image']
                if rows:
                    template['local_ocr']=dict(sha256=image_base64_hash(template),rows=rows,source='before_whitening')
                template['name']=f'试题第{side}面（多卷合成）'
                template['student_consensus']=True
    return templates+pages


def instructions(mode):
    if mode not in ('electronic','ai'):return ''
    rule=('仅按标有「电子参考答案」的资料逐题匹配题号、题干、选项与答案，禁止自行替换答案。'
          '缺失、冲突或无法匹配时留空并标 needs_context=true。' if mode=='electronic'
          else '根据印刷题干和给定材料独立解题生成参考答案。资料不足时留空并标 needs_context=true。')
    return '\n试题页取自学生作业。忽略一切手写答案、批注、残影及涂改，仅识别印刷试题。'+rule


def masked(page,percent):
    image=decode(page).copy()
    image[:round(len(image)*percent/100)]=255
    return dict(encode(image),tag=page['tag'])


def preview(root,pages,count):
    import tkinter as tk
    from tkinter import ttk
    from PIL import Image,ImageTk
    win=tk.Toplevel(root)
    win.title('检查试题页 · 仅遮挡发给模型的副本')
    win.transient(root)
    from core import dialog_ui
    pages=dialog_ui.form(win)
    footer=dialog_ui.action_bar(win)
    ttk.Label(pages,text='调整卷头遮挡，保留题目。确认无姓名、学号后再发送。').pack(padx=14,pady=8)
    out=[]
    for i,page in enumerate(pages[:count]):
        image=Image.fromarray(decode(page))
        image.thumbnail((410,430))
        panel=ttk.Frame(pages)
        panel.pack(side='left',padx=8)
        canvas=tk.Canvas(panel,width=image.width,height=image.height,highlightthickness=0)
        canvas.pack()
        canvas.photo=ImageTk.PhotoImage(image,master=win)
        canvas.create_image(0,0,image=canvas.photo,anchor='nw')
        rect=canvas.create_rectangle(0,0,image.width,0,fill='white',outline='')
        slider=tk.Scale(panel,from_=0,to=50,orient='horizontal',length=280,label=f'第 {i+1} 面卷头遮挡比例（%）',
            command=lambda v,c=canvas,r=rect,w=image.width,h=image.height:c.coords(r,0,0,w,h*float(v)/100))
        slider.pack()
        slider.set(14 if i==0 else 0)
        out.append(slider)
    result=[]
    def accept():
        result.extend(s.get() for s in out)
        win.destroy()
    ttk.Button(footer,text='确认发送\n可能计费',command=accept,style='Primary.TButton').pack(side='right')
    ttk.Button(footer,text='取消',command=win.destroy).pack(side='left')
    win.grab_set()
    root.wait_window(win)
    if not result:return False
    for i,value in enumerate(result):pages[i]=masked(pages[i],value)
    return True
