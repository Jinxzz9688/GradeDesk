from core.grading_modes import QWEN_MODELS,FLASH_URL,OFFICIAL
from core.local_preferences import capture_models

STAGES=('初批','复批','审核')

def profiles(app):
    data=capture_models(app)
    result={}
    for section,prefix in [('providers','批改连接'),('reviewers','复核连接')]:
        for provider,values in data[section].items():
            url,model,key=values[:3]
            if key.strip() and model.strip() and url.startswith('https://'):
                result[f'{prefix} · {provider} · {model}']=dict(provider=provider,url=url,model=model,key=key,stream=False)
    return result

def apply(app,c,reviewer,flash):
    mode=app.grading_mode.get()
    stages=[c,reviewer]+([c['_tie_breaker']] if mode=='precise' else [])
    for i,profile in enumerate(stages):
        name=app.grade_routes.get('stage'+str(i))
        if not name:continue
        if name in QWEN_MODELS:
            if not flash:raise ValueError('请配置百炼密钥')
            spec=dict(provider='Qwen（百炼官方）',url=FLASH_URL,model=name,key=flash,stream=False)
        else:
            spec=profiles(app).get(name)
            if not spec:raise ValueError('模型连接已变化，请在批次工具重新选择'+STAGES[i]+'模型。')
        profile.pop('_adaptive_stage',None)
        profile.update(spec)
        from core.dual_review import validate_connection
        validate_connection(profile,STAGES[i])
        if i==0:
            for k in ('tf_primary_model','tf_secondary_model','tf_arbiter_model'):profile.pop(k,None)
    return c,reviewer

def dialog(app):
    import tkinter as tk
    from tkinter import ttk,messagebox
    from core import dialog_ui
    w=tk.Toplevel(app.root)
    w.title('批次工具 · 分阶段选择模型')
    w.transient(app.root)
    foot=dialog_ui.action_bar(w)
    panel=dialog_ui.form(w,18)
    ttk.Label(panel,text='初批和复批用于两种模式，审核仅用于精确模式。').pack(anchor='w')
    options=['自动推荐',*QWEN_MODELS,*profiles(app)]
    boxes=[]
    for i,name in enumerate(STAGES):
        line=ttk.Frame(panel);line.pack(fill='x',pady=6)
        ttk.Label(line,text=name,width=7).pack(side='left')
        box=ttk.Combobox(line,values=options,width=50,state='readonly')
        box.set(app.grade_routes.get('stage'+str(i)) or options[0])
        box.pack(side='left');boxes.append(box)
    ttk.Label(panel,text='其他品牌请先在模型设置中配置支持图片的连接。所选服务商会收到作答裁图。',wraplength=460).pack(anchor='w')
    def save():
        routes={'stage'+str(i):b.get() for i,b in enumerate(boxes) if b.get()!=options[0]}
        try:app.local_preferences.save_grade_routes(routes)
        except OSError as e:messagebox.showerror('保存失败',str(e),parent=w);return
        app.grade_routes=routes
        app.legacy_grade.set(False)
        app.mode_connection.set(OFFICIAL)
        app.status.set('已保存分阶段模型设置。')
        w.destroy()
    ttk.Button(foot,text='其他品牌连接设置',command=lambda:(w.destroy(),app.model_settings())).pack(side='left')
    ttk.Button(foot,text='取消',command=w.destroy).pack(side='right',padx=(6,0))
    ttk.Button(foot,text='保存',style='Primary.TButton',command=save).pack(side='right')
    w.grab_set()
