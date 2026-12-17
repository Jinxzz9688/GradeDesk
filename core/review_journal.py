"""Local review evidence, without credentials, rosters or duplicated page images."""
from pathlib import Path
import json,sqlite3,uuid
from contextlib import closing
from core.layout import review_issue

def db(app):
    con=sqlite3.connect(Path(app.local_preferences.path).with_name('review_history.sqlite3'),timeout=.25)
    con.execute('CREATE TABLE IF NOT EXISTS events(id INTEGER PRIMARY KEY, sample TEXT, action TEXT, created TEXT DEFAULT CURRENT_TIMESTAMP, evidence TEXT, category TEXT, outcome TEXT)')
    return con

def record(app,run,rows,action='pending',before=None):
    if not run or not hasattr(app,'local_preferences'):return
    try:
        project=app.project
        questions={q['id']:q for q in project.get('questions',[])}
        events=[]
        for r in rows:
            if action=='pending' and not review_issue(r):continue
            key=r['id']
            sample=r.get('review_sample') or (before or {}).get('review_sample') or uuid.uuid4().hex
            r['review_sample']=sample
            q=questions.get(key,{})
            audit=run.get('dual_review',{}).get('items',{}).get(key) or {}
            data=dict(project=project.get('project_id'),submission=run.get('submission'),revision=run.get('revision'),
                models=run.get('model_route'),mode=run.get('grading_mode'),question=q,result=r,before=before,
                dual=audit,arbitration=run.get('precision_review',{}).get('items',{}).get(key),
                original=next((x for x in run.get('original_results',[]) if x['id']==key),None))
            category=str(q.get('type') or '未分类')+' · '+str(audit.get('state') or '其他')
            outcome='待核对' if review_issue(r) else ('未答' if r.get('is_blank') else r.get('verdict'))
            events.append((sample,action,json.dumps(data,ensure_ascii=False,default=lambda _:'[项目资源]'),category,outcome))
        if events:
            with closing(db(app)) as con,con:
                con.executemany('INSERT INTO events(sample,action,evidence,category,outcome) VALUES(?,?,?,?,?)',events)
    except (OSError,sqlite3.Error,TypeError,ValueError,AttributeError,KeyError):
        if hasattr(app,'status'):app.status.set('本次复核历史未能写入，请检查本地存储空间。')

def summary(app):
    from tkinter import messagebox
    try:
        with closing(db(app)) as con:
            rows=con.execute("""SELECT category,count(*),sum(outcome='待核对'),sum(outcome='correct'),
                sum(outcome='incorrect'),sum(outcome='partial'),sum(outcome='未答') FROM events
                WHERE id IN (SELECT max(id) FROM events GROUP BY sample)
                GROUP BY category ORDER BY count(*) DESC LIMIT 15""").fetchall()
        labels={'conflict':'结论冲突','missing':'缺少复判','uncertain':'识别存疑','agreed':'读数一致','resolved':'已裁决'}
        text='按题型和复判状态统计，每题取最近一次记录（前15组）\n总数 / 待核对 / 对 / 错 / 半对 / 未答\n'
        for name,*counts in rows:
            for a,b in labels.items():name=name.replace(a,b)
            text+=name+'    '+' / '.join(map(str,counts))+'\n'
        messagebox.showinfo('本机复核统计',text if rows else '还没有复核记录。',parent=app.root)
    except sqlite3.Error as e:messagebox.showerror('无法读取复核记录',str(e),parent=app.root)
