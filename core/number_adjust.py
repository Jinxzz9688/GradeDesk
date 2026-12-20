"""Post-grading paper anchors. Never invalidate a grading revision."""
from core.batching import latest_runs
from core.marks import valid_box


def retained_face(project,old,new,index):
    if not old or not new:return 0
    try:
        src,dst=(project['submissions'][run['submission']] for run in (old,new))
        if src.get('batch_id')==dst.get('batch_id'):
            return dst['mapping'].index(src['mapping'][index])
    except (IndexError,ValueError,KeyError,TypeError):pass
    return 0


def anchor(x,y,paper):
    dx,dy=3.2/paper[0],2.8/paper[1]
    return [x-dx,y-dy,x+dx,y+dy]


def changes(project,bid,boxes):
    qs={q['id']:q for q in project['questions']}
    updates=[]
    for key,box in boxes.items():
        if not valid_box(box) or min(box)<0 or max(box)>1:raise ValueError('题号框超出纸边')
        updates.append((qs[key],dict(number_bbox=box)))
    for run in latest_runs(project,bid).values():
        if run.get('coordinate_space')!='template':continue
        for r in run['results']:
            if r['id'] not in boxes or r['page']!=qs[r['id']]['page']:continue
            box=boxes[r['id']]
            edit=dict(print_number_bbox=box,number_bbox=box)
            if (r['verdict']=='incorrect' and r.get('is_blank') is True and not (r.get('transcription') or '').strip()
                    and not r.get('manual_mark') and not r.get('position_pending') and not r.get('geometry_review')):
                edit.update(mark_box=box,geometry_note='按教师指定的印刷题号落点')
            updates.append((r,edit))
    return updates


def show(pane):
    import tkinter as tk
    from tkinter import ttk,messagebox
    from PIL import ImageTk
    from core.image_store import cached_rgb
    app=pane.app
    if not pane.run or app.locked() or not pane.allowed():return
    project=app.project
    side=pane.sub()['mapping'][pane.page_index]
    bid=pane.sub().get('batch_id')
    qs=[q for q in project['questions'] if q['page']==side]
    if not qs or not bid or pane.run.get('coordinate_space')!='template':
        return messagebox.showinfo('调整题号','请先选择已按模板批改的批次。')
    win=tk.Toplevel(app.root);win.title('调整题号与错题批注 · 本批第 %d 面'%side)
    win.transient(app.root)
    tools=ttk.Frame(win,padding=12);tools.pack(side='right',fill='y')
    ttk.Label(tools,text='选中题目，再点左侧印刷题号中心。\n绿框为书写区，橙框为题号。').pack()
    idx=ttk.Combobox(tools,state='readonly',values=[q['id'] for q in qs],width=28)
    idx.pack(pady=8)
    idx.current(next((i for i,q in enumerate(qs) if q['id']==(pane.selected or {}).get('id')),0))
    boxes={}
    ttk.Label(tools,text='仅移动未作答题的红圈。已作答保留原位。\n保留手动位置、疑点状态和判分。\n题号框由整个项目共用。').pack(pady=8)
    status=tk.StringVar()
    ttk.Label(tools,textvariable=status).pack()
    canvas=tk.Canvas(win,width=min(960,win.winfo_screenwidth()-345),height=min(870,win.winfo_screenheight()-175))
    scroll=ttk.Scrollbar(win,command=canvas.yview)
    scroll.pack(side='right',fill='y');canvas.pack(side='left',expand=True,fill='both')
    raw=cached_rgb(project['blank'][side-1])
    w=int(canvas.cget('width'));h=round(raw.height*w/raw.width)
    canvas.img=ImageTk.PhotoImage(raw.resize((w,h)))
    canvas.create_image(0,0,anchor='nw',image=canvas.img)
    canvas.configure(scrollregion=(0,0,w,h),yscrollcommand=scroll.set)
    from core.platform_utils import scroll_canvas
    canvas.bind('<MouseWheel>',lambda e:scroll_canvas(canvas,e))
    def draw(event=None):
        canvas.delete('guide')
        for i,q in enumerate(qs):
            for b,color in [(q.get('write_box'),'seagreen'),(boxes.get(q['id'],q.get('number_bbox')),'darkorange')]:
                if valid_box(b):
                    canvas.create_rectangle(b[0]*w,b[1]*h,b[2]*w,b[3]*h,outline=color,width=3 if i==idx.current() else 1,tags='guide')
        status.set(f'已调整 {len(boxes)} 题')
        if event:
            b=qs[idx.current()].get('write_box')
            if valid_box(b):canvas.yview_moveto(max(0,b[1]-.22))
    def click(e):
        b=anchor(canvas.canvasx(e.x)/w,canvas.canvasy(e.y)/h,app.paper_size())
        if min(b)<0 or max(b)>1:return
        boxes[qs[idx.current()]['id']]=b
        draw()
    def save():
        if not boxes or app.locked():return
        updates=changes(project,bid,boxes)
        count=sum('mark_box' in v for _,v in updates)
        if not messagebox.askyesno('保存到项目',f'更正 {len(boxes)} 个题号框，移动 {count} 个未作答批注。请重新导出 PDF。继续？',parent=win):return
        before=[(obj,obj.copy()) for obj,v in updates]
        try:
            for obj,v in updates:obj.update(v)
            app.checkpoint()
        except Exception as exc:
            for obj,old in before:obj.clear();obj.update(old)
            messagebox.showerror('保存失败',str(exc),parent=win);return
        pane.history.clear()
        win.destroy();pane.draw()
    idx.bind('<<ComboboxSelected>>',draw)
    canvas.bind('<Button-1>',click)
    ttk.Button(tools,text='保存调整',command=save,style='Primary.TButton').pack(side='bottom',fill='x',pady=(4,0))
    ttk.Button(tools,text='撤回本题调整',command=lambda:(boxes.pop(qs[idx.current()]['id'],None),draw())).pack(side='bottom',fill='x',pady=6)
    draw(True);win.grab_set()
