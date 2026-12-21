"""Teacher controls for curriculum labels, separate from editing answers."""
import copy
from core import dialog_ui
import tkinter as tk
from tkinter import messagebox, ttk

from core.answers import apply_curriculum_updates, backfill_curriculum
from core.curriculum import ATOM_PREFIX, GRADE_BANDS, TAG_CHOICES, TAG_LABELS, needs_tags, question_metadata


def backfill_dialog(app):
    if app.locked():return
    questions=app.project['questions']
    count=sum(needs_tags(q) for q in questions)
    if not count:
        messagebox.showinfo('课标标签','已有题目均已补标。',parent=app.root)
        return
    win=tk.Toplevel(app.root);win.title('补全课标与知识点标签');win.transient(app.root)
    body=dialog_ui.form(win,16)
    ttk.Label(body,text=f'为 {count} 道题补全英语标签',style='Title.TLabel').pack(anchor='w')
    ttk.Label(body,text='使用题干、参考答案和评分要点，请选择题目适用学段。').pack(anchor='w',pady=(5,8))
    level=ttk.Combobox(body,values=GRADE_BANDS,state='readonly',width=24);level.current(1);level.pack(anchor='w')
    def start():
        try:
            config=app.config()
            from core.dual_review import validate_connection
            validate_connection(config,'课标补标模型')
        except (ValueError,OSError) as exc:
            messagebox.showerror('连接未就绪',str(exc),parent=win);return
        band=level.get()
        win.destroy()
        snapshot=copy.deepcopy(questions)
        def done(updates):
            commit_metadata(app,updates)
            missing=sum(needs_tags(q) for q in questions)
            app.status.set(f'已补标 {len(updates)} 道题，{missing} 道仍可调整。'+
                           (' 当前是旧版项目，点击「保存」后写入标签。' if app.project['version']==1 else ''))
        app.worker(lambda:backfill_curriculum(config,snapshot,app.record,band),done)
        app.task_phase='正在补全英语课标与知识点'
    foot=dialog_ui.action_bar(win)
    ttk.Button(foot,text='取消',command=win.destroy).pack(side='left')
    ttk.Button(foot,text='开始补标',style='Primary.TButton',command=start).pack(side='right')
    win.grab_set()


def commit_metadata(app,updates):
    questions=app.project['questions']
    before={q['id']:{k:q[k] for k in ('curriculum_tags','knowledge_atoms') if k in q}
            for q in questions if q['id'] in updates}
    apply_curriculum_updates(questions,updates)
    try:
        if updates and app.project['version']!=1:
            app.checkpoint()
    except (OSError,ValueError):
        for q in questions:
            if q['id'] in before:
                q.pop('curriculum_tags',None);q.pop('knowledge_atoms',None)
                q.update(before[q['id']])
        raise
    # Refresh the selected question's label without reloading the review pane.
    app.answer_selected()


def edit_selected_curriculum(app):
    if app.locked():return
    selected=app.qtree.selection()
    if len(selected)!=1:
        messagebox.showinfo('选择一道题','选中一道题后即可查看或调整它的标签。',parent=app.root);return
    question=next(q for q in app.project['questions'] if q['id']==selected[0])
    metadata=question_metadata(question)
    win=tk.Toplevel(app.root);win.title('课标与知识点 · '+question['label']);win.transient(app.root)
    body=dialog_ui.form(win,14)
    ttk.Label(body,text=question.get('prompt','')[:260],wraplength=520).pack(anchor='w',pady=(0,8))
    form=ttk.Frame(body);form.pack(fill='x')
    tags={}
    for i,(key,choices) in enumerate(TAG_CHOICES.items()):
        ttk.Label(form,text=TAG_LABELS[key]).grid(row=i//2,column=(i%2)*2,sticky='w',padx=(0,4),pady=3)
        var=tags[key]=tk.StringVar(win,value=metadata.get('curriculum_tags',{}).get(key,''))
        ttk.Combobox(form,values=('',*choices),textvariable=var,width=22,
                     state='readonly' if choices else 'normal').grid(row=i//2,column=(i%2)*2+1,padx=(0,10),sticky='ew')
    atoms=copy.deepcopy(metadata.get('knowledge_atoms',[]))
    row=ttk.Frame(body);row.pack(fill='x',pady=9)
    pick=ttk.Combobox(row,state='readonly',width=37);pick.pack(side='left')
    fields={}
    for label,key in (('类型','atom_type'),('考点键','atom_key'),('名称','label'),
                      ('标准词','target_word'),('中文默写提示','dictation_hint'),('错选项原因','distractor_traps')):
        line=ttk.Frame(body);line.pack(fill='x',pady=2)
        ttk.Label(line,text=label,width=15).pack(side='left')
        var=fields[key]=tk.StringVar(win)
        if key=='atom_type':widget=ttk.Combobox(line,textvariable=var,state='readonly',values=list(ATOM_PREFIX))
        else:widget=ttk.Entry(line,textvariable=var)
        widget.pack(side='left',fill='x',expand=True)
    ttk.Label(body,text='错选项原因可填 A=误用动词原形；C=主谓不一致',style='Muted.TLabel').pack(anchor='w')
    def select(index):
        pick.configure(values=[a['atom_key'] for a in atoms]+['新增一个知识点'])
        pick.current(index)
        value=atoms[index] if index<len(atoms) else {}
        for key,var in fields.items():
            var.set(value.get(key,'') if key!='distractor_traps' else '；'.join(
                f'{k}={v}' for k,v in value.get(key,{}).items()))
    def store():
        index=pick.current()
        value={k:v.get() for k,v in fields.items()}
        value['distractor_traps']=dict(pair.split('=',1) for pair in value['distractor_traps'].split('；') if '=' in pair)
        clean=question_metadata({'knowledge_atoms':[value]})['knowledge_atoms']
        if not clean:
            raise ValueError('请选择类型并填写有效考点键，例如 grammar:past_simple_irregular。')
        if any(a['atom_key']==clean[0]['atom_key'] for i,a in enumerate(atoms) if i!=index):
            raise ValueError('同一题的考点键不能重复。')
        if index==len(atoms):atoms.append(clean[0])
        else:atoms[index]=clean[0]
        select(index)
    def update_atom():
        try:store()
        except ValueError as exc:messagebox.showerror('无法保存考点',str(exc),parent=win)
    def remove():
        i=pick.current()
        if i<len(atoms):del atoms[i]
        select(min(i,len(atoms)))
    def save():
        i=pick.current()
        if i<len(atoms) or any(v.get() for v in fields.values()):
            try:store()
            except ValueError as exc:messagebox.showerror('无法保存考点',str(exc),parent=win);return
        try:
            commit_metadata(app,{question['id']:{'curriculum_tags':{k:v.get() for k,v in tags.items()},'knowledge_atoms':atoms}})
        except (OSError,ValueError) as exc:messagebox.showerror('无法保存标签',str(exc),parent=win);return
        app.status.set('已更新课标与知识点。'+(' 当前是旧版项目，请点击「保存」。' if app.project['version']==1 else ''))
        win.destroy()
    pick.bind('<<ComboboxSelected>>',lambda e:select(pick.current()))
    ttk.Button(row,text='更新考点',command=update_atom).pack(side='left',padx=5)
    ttk.Button(row,text='移除选中',command=remove).pack(side='left')
    foot=dialog_ui.action_bar(win)
    ttk.Button(foot,text='取消',command=win.destroy).pack(side='left')
    ttk.Button(foot,text='保存标签',style='Primary.TButton',command=save).pack(side='right')
    select(0);win.grab_set()
