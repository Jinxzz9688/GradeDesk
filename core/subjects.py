"""Data-only rubric presets. Existing projects without a preset retain their grading rules."""
import json
import re
from pathlib import Path

def preset(name, rule):
    return dict(schema=1,name=name,version='1.0',rule=rule)

PRIMARY_CHINESE_RULE=(
    '1. 忠实转录：照学生原笔迹逐字转录，严禁自动纠正错别字、漏笔多笔、偏旁误写（如呵/喝、的/地、哗误写三点水）或错误声调；划改处只取最终保留作答，多处未划掉或字迹难辨设 uncertain 交教师复核。\n'
    '2. 字词与默写类（看拼音写词语、同音字辨析、古诗文默写、按原文填空）：必须无错别字、书写完全正确且符合题干；生造词或缺漏偏旁笔画判错。\n'
    '3. 字音与拼音类：严格核对声母、韵母、声调及标调位置，声调或标调位置错误判错。\n'
    '4. 允许多答案与开放表达类（形近字组词、按要求写句子、阅读理解问答）：不死扣参考答案字面措辞，作答符合题干要求、表意准确且无错别字即得分；句中出现明显错别字判错；难以判定合理性的替代答案交教师核对。'
)

BUILTINS=[preset('小学语文',PRIMARY_CHINESE_RULE),
          preset('语文','区分默写与阅读理解。默写逐字核对，阅读按要点接受合理同义表达。'),
          preset('英语',''),
          preset('数学','区分结果题与过程题。接受等值表达，核对单位和题目要求，不确定等价性时交教师。'),
          preset('通用','按题干要求和教师标准判分，不额外要求英文拼写。')]

def validate(obj):
    if (not isinstance(obj,dict) or set(obj)!={'schema','name','version','rule'} or
        type(obj['schema']) is not int or obj['schema']!=1 or
        not all(isinstance(obj[k],str) for k in ('name','version','rule')) or
        not re.fullmatch(r'[\w· -]{1,32}',obj['name']) or not obj['name'].strip() or
        not re.fullmatch(r'\d{1,4}(?:\.\d{1,4}){1,2}',obj['version']) or
        len(obj['rule'])>1200 or any(ord(c)<32 and c!='\n' for c in obj['rule'])):
        raise ValueError('学科包格式错误，请使用版本 1 的规则模板。')
    return obj.copy()

def load(path):
    with Path(path).open('rb') as f:
        raw=f.read(16385)
    if len(raw)>16384:raise ValueError('学科规则包不能超过 16 KB。')
    return validate(json.loads(raw.decode('utf-8-sig')))

def hint(project):
    pack=project.get('subject_pack')
    if not pack:return ''
    obj=validate(pack)
    return ('\n学科规则（服从本题教师要求）：'+obj['name']+' · '+obj['rule']) if obj['rule'] else ''

def apply_rules(project,questions):
    extra=hint(project)
    if not extra:return questions
    return [dict(q,rubric=(q.get('rubric') or '')+extra) for q in questions]

def title(pack):
    return pack['name']+' v'+pack['version']


def list_packs(extra_packs=None, subjects_dir=None):
    """Return deduplicated validated subject packs from BUILTINS, subjects/*.gradedesk-subject.json, and user-imported packs."""
    packs={title(p):p.copy() for p in BUILTINS}
    folder=Path(subjects_dir) if subjects_dir else Path(__file__).resolve().parent.parent/'subjects'
    if folder.is_dir():
        for fp in sorted(folder.glob('*.gradedesk-subject.json')):
            try:
                p=load(fp)
                packs.setdefault(title(p),p)
            except (OSError,ValueError):
                continue
    for raw in (extra_packs or ()):
        try:
            p=validate(raw)
            packs[title(p)]=p
        except ValueError:
            continue
    return list(packs.values())

def mount(app,parent):
    from tkinter import ttk,filedialog,messagebox
    from core.local_preferences import _read_dict
    opts=_read_dict(app.local_preferences.path)
    packs={title(p):p for p in BUILTINS}
    for p in opts.get('subject_packs',[]) if isinstance(opts.get('subject_packs'),list) else []:
        try:packs.setdefault(title(validate(p)),p)
        except ValueError:continue
    default=opts.get('default_subject')
    if not isinstance(default,str) or default not in packs:default=title(BUILTINS[0])
    row=ttk.Frame(parent);row.pack(fill='x',pady=4)
    ttk.Label(row,text='本次学科').pack(side='left')
    box=ttk.Combobox(row,state='readonly',width=23)
    box.pack(side='left',padx=8)
    def refresh(new=False):
        if new:app.project['subject_pack']=packs[default].copy()
        p=app.project.get('subject_pack')
        box.configure(values=list(packs))
        box.set(title(p) if p else '原项目规则')
    def choose(p):
        nonlocal default
        if app.locked() or app.project.get('questions') or app.project.get('runs'):
            refresh()
            messagebox.showinfo('学科已锁定','为保留已有答案和批改结果，请在新作业识别前选择学科。')
            return
        key=title(p)
        if key in packs and packs[key]!=p:raise ValueError('同名同版本已有不同规则，请提高版本号。')
        saved={**packs,key:p}
        app.local_preferences._update(default_subject=key,subject_packs=[x for x in saved.values() if x not in BUILTINS])
        default=key
        packs.update(saved)
        refresh(True)
        if app.path:app.checkpoint()
    def select(event):
        try:choose(packs[box.get()])
        except (OSError,ValueError) as exc:
            refresh();messagebox.showerror('学科设置失败',str(exc))
    def import_pack():
        path=filedialog.askopenfilename(filetypes=[('学科包','*.gradedesk-subject.json')])
        if not path:return
        try:
            p=load(path)
            if messagebox.askyesno('核对规则后导入',title(p)+'\n'+p['rule']+'\n规则将用于联网判分。设为默认学科？'):choose(p)
        except (OSError,ValueError) as exc:messagebox.showerror('导入失败',str(exc))
    box.bind('<<ComboboxSelected>>',select)
    ttk.Button(row,text='导入学科规则',command=import_pack).pack(side='left')
    app.refresh_subject=refresh
    refresh(True)
