"""Read-only visual audits for a trial sheet or high-risk answers in a batch."""
from collections import OrderedDict
from core.batching import latest_runs
from core.choices import is_tf_question
from core.layout import review_issue
from core.marks import valid_box
from core.print_geometry import physical_box


def ungraded(project,bid):
    from core.scan_size import scan_problem
    done=latest_runs(project,bid)
    return [i for i,sub in enumerate(project['submissions'])
            if sub.get('batch_id')==bid and not sub.get('excluded') and not sub.get('teacher_scored') and i not in done
            and not scan_problem(sub.get('pages',[]))]


def trial_remaining(project,run):
    if not run or run.get('revision')!=project['revision']:return []
    i=run['submission']
    if not 0<=i<len(project['submissions']):return []
    bid=project['submissions'][i].get('batch_id')
    if not bid or latest_runs(project,bid).get(i) is not run:return []
    return ungraded(project,bid)


def audit_rows(project,run,*,sheet=False):
    if not run or run.get('revision')!=project['revision'] or run.get('comparison_only'):return []
    i=run['submission']
    sub=project['submissions'][i]
    if sub.get('excluded'):return []
    bid=sub.get('batch_id')
    runs={i:run} if sheet or not bid else latest_runs(project,bid)
    tf={q['id'] for q in project['questions'] if is_tf_question(q,project['questions'])}
    items=[]
    for _,current in sorted(runs.items()):
        for row in current['results']:
            if valid_box(row.get('other_choice_box')):reason='框外笔迹'
            elif row.get('revision_state') in ('ambiguous','replaced','in_place') or row.get('revision') in ('ambiguous','replaced','in_place') or valid_box(row.get('crossed_answer_bbox')):reason='划改'
            elif row['id'] in tf or row.get('tf_reading'):reason='T/F'
            elif sheet:reason='试批'
            else:continue
            items.append((current,row,reason))
    return items


def evidence_boxes(run,row):
    other=row.get('other_choice_box')
    frame=run.get('registrations',{}).get(str(row['page']),{}).get('print_frame')
    if frame and valid_box(other):other=physical_box(other,frame)
    final=row.get('final_answer_bbox')
    if not valid_box(final):final=row.get('answer_bbox')
    return other,final


def show(pane,*,sheet=False):
    import tkinter as tk
    from tkinter import ttk,messagebox
    from PIL import Image,ImageTk
    from core import theme
    from core.review_fast import read_crop
    if not pane.allowed():return
    app=pane.app
    rows=audit_rows(app.project,pane.run,sheet=sheet)
    if not rows:
        messagebox.showinfo('抽查','没有检出改写、框外笔迹或 T/F 题。仍建议抽查其他自动判分。')
        return
    questions={q['id']:q for q in app.project['questions']}
    win=tk.Toplevel(app.root)
    win.title('逐题检查试批' if sheet else '抽查本批改写与 T/F')
    win.transient(app.root)
    win.geometry(f'{min(960,win.winfo_screenwidth()-50)}x{min(600,win.winfo_screenheight()-100)}')
    body=ttk.Frame(win,padding=14)
    body.pack(fill='both',expand=True)
    heading=ttk.Label(body,style='Title.TLabel')
    heading.pack(anchor='w')
    actions=ttk.Frame(body)
    actions.pack(side='bottom',fill='x',pady=6)
    text=ttk.Label(body,wraplength=800)
    text.pack(side='bottom',anchor='w',pady=6)
    canvas=tk.Canvas(body,bg=theme.PANEL,highlightthickness=0)
    canvas.pack(fill='both',expand=True,pady=8)
    cache=OrderedDict()
    index=0
    boxes=tk.BooleanVar(win,value=True)
    def draw(event=None):
        canvas.delete('all')
        run,row,reason=rows[index]
        name=app.project['submissions'][run['submission']]['name']
        q=questions.get(row['id'],{})
        heading.configure(text=f"{index+1}/{len(rows)}   {name} · 第 {row['page']} 面 · {row.get('label',row['id'])}   {reason}")
        prev.configure(state='normal' if index else 'disabled')
        nxt.configure(state='normal' if index<len(rows)-1 else 'disabled')
        verdict={'correct':'正确','incorrect':'错误','partial':'半对'}.get(row.get('verdict'),'待判断')
        if review_issue(row):verdict+='（待核对）'
        answer='未作答' if row.get('is_blank') else row.get('transcription') or '未读出'
        text.configure(text=f"参考答案  {q.get('answer','—')}     当前读法  {answer}     判分  {verdict}")
        w,h=canvas.winfo_width(),canvas.winfo_height()
        if min(w,h)<30:return
        try:
            item=read_crop(app.project,cache,run,row,q)
            other,final=evidence_boxes(run,row)
        except (IndexError,KeyError,ValueError,OSError):item=None
        if not item:
            canvas.create_text(w/2,h/2,text='缺少可靠的局部图，请打开整卷核对。')
            return
        crop,target,(x,y,iw,ih),_=item
        k=min((w-24)/crop.width,(h-24)/crop.height,5)
        photo=ImageTk.PhotoImage(crop.resize((max(1,round(crop.width*k)),max(1,round(crop.height*k))),Image.Resampling.BICUBIC))
        canvas.photo=photo
        canvas.create_image(w/2,h/2,image=photo)
        if not boxes.get():return
        dx,dy=w/2-photo.width()/2-x*k,h/2-photo.height()/2-y*k
        for box,color,dash in [(target,theme.ACCENT_HOVER,()),(other,theme.INK_PENDING,(6,3)),(final,theme.READ_REGION,(3,2))]:
            if valid_box(box):
                a,b,c,d=box
                canvas.create_rectangle(dx+a*iw*k,dy+b*ih*k,dx+c*iw*k,dy+d*ih*k,outline=color,width=2,dash=dash)
    def move(delta):
        nonlocal index
        index=min(len(rows)-1,max(0,index+delta))
        draw()
    def locate():
        run,row,_=rows[index]
        win.destroy()
        pane.focus_issue(run,row)
    prev=ttk.Button(actions,text='← 上一题',command=lambda:move(-1))
    prev.pack(side='left')
    nxt=ttk.Button(actions,text='下一题 →',command=lambda:move(1))
    nxt.pack(side='left',padx=6)
    ttk.Checkbutton(actions,text='绿框题位 / 橙框旁写 / 蓝框读法位置',variable=boxes,command=draw).pack(side='left')
    ttk.Button(actions,text='关闭',command=win.destroy).pack(side='right')
    ttk.Button(actions,text='打开整卷改判',command=locate,style='Primary.TButton').pack(side='right',padx=6)
    canvas.bind('<Configure>',draw)
    win.bind('<Left>',lambda _:move(-1))
    win.bind('<Right>',lambda _:move(1))
    win.bind('<Escape>',lambda _:win.destroy())
    win.grab_set()
    win.focus_set()
    draw()
