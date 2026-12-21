"""Per-teacher display and print settings. No changes to stored results."""
from core import dialog_ui
import tkinter as tk
from tkinter import ttk, messagebox

from core.marks import mark_options, wrong_symbol, check_points, partial_slash_points, cross_lines
from core import theme
from core.marks import STYLES, symbol_box


def show(app):
    win=tk.Toplevel(app.root)
    win.title('批改符号')
    win.transient(app.root)
    body=dialog_ui.form(win,18)
    opts=mark_options(app.mark_options)
    wrong=tk.StringVar(win,value=opts['wrong'])
    hide=tk.BooleanVar(win,value=opts['hide_correct'])
    ttk.Label(body,text='批改符号',style='Title.TLabel').pack(anchor='w')
    ttk.Label(body,text='立即应用于本机所有新旧作业，无需重新批改。').pack(anchor='w',pady=(4,12))
    row=ttk.Frame(body)
    row.pack(fill='x')
    ttk.Label(row,text='错误题').pack(side='left',padx=(0,18))
    preview=tk.Canvas(body,width=360,height=90,background='white',highlightthickness=0)
    tick=tk.StringVar(win,value=opts.get('tick','沿用原勾形'))
    good=tk.StringVar(win,value=str(opts.get('check_pct',100)))
    bad=tk.StringVar(win,value=str(opts.get('wrong_pct',100)))
    def values():
        return mark_options(dict(wrong=wrong.get(),hide_correct=hide.get(),tick=tick.get(),
                                 check_pct=int(good.get()),wrong_pct=int(bad.get())))
    def draw(event=None):
        preview.delete('all')
        cur_opts=values()
        for i,text in enumerate(('正确','半对','错误')):
            x=60+i*120
            preview.create_text(x,74,text=text,fill=theme.TEXT)
            if i==2 and wrong.get()=='cross':
                # Show dashed writing-box outline + fixed-size cross anchored at its bottom-right corner (matching checkmarks)
                preview.create_rectangle(x-34,16,x+32,44,outline='#cbd5e1',dash=(3,2))
                raw_box=[x+4,20,x+32,44]
            else:
                raw_box=[x-32,17,x+32,43] if i==2 else [x-14,20,x+14,44]
            box=symbol_box(raw_box,('correct','partial','incorrect')[i],cur_opts)
            if i==2:
                if wrong.get()=='circle':preview.create_oval(*box,outline=theme.INK_RED,width=2)
                else:
                    for a,b in cross_lines(box):preview.create_line(*a,*b,fill=theme.INK_RED,width=2,capstyle='round')
            elif i==0 and hide.get():preview.create_text(x,30,text='不留痕',fill=theme.TEXT)
            else:
                for stroke in ([check_points,partial_slash_points] if i else [check_points]):
                    preview.create_line(*stroke(cur_opts.get('tick','轻快勾'),box),fill=theme.INK_RED,width=2)
    for label,value in [('○ 画圈','circle'),('× 打叉','cross')]:
        ttk.Radiobutton(row,text=label,variable=wrong,value=value,command=draw).pack(side='left',padx=8)
    ttk.Checkbutton(body,text='正确题不留痕（半对仍画半勾）',variable=hide,command=draw).pack(anchor='w',pady=10)
    for title,var,choices in [('正确与半对勾形',tick,['沿用原勾形',*STYLES]),
                              ('勾大小（%）',good,range(50,151,5)),
                              ('错题符号大小（%）',bad,range(50,151,5))]:
        line=ttk.Frame(body)
        line.pack(fill='x',pady=3)
        ttk.Label(line,text=title).pack(side='left')
        cb=ttk.Combobox(line,textvariable=var,values=list(choices),state='readonly',width=16)
        cb.pack(side='right')
        cb.bind('<<ComboboxSelected>>',draw)
    ttk.Label(body,text='100% 时错题画圈贴合整个答题框；对勾与错题打叉大小固定、位于答题框右下角。').pack(pady=4)
    preview.pack(pady=5)
    draw()
    ttk.Label(body,text='已导出的 PDF 不会改变，请重新导出。\n若正确题不留痕，套印时请关闭打印机的「跳过空白页」。',
              style='Muted.TLabel').pack(anchor='w',pady=10)
    def save():
        settings=values()
        try:app.local_preferences.save_marks(settings)
        except (ValueError,OSError) as e:
            messagebox.showerror('批改符号未保存',str(e),parent=win)
            return
        app.mark_options=settings
        win.destroy()
        pane=app.reviewpane
        pane.btn_err.configure(text=wrong_symbol(settings)+' 错误 (2)')
        if pane.selected is not None:pane.update_selection_info(pane.selected)
        pane.draw()
        app.update_print_status()
        app.status.set('批改符号已保存。需要新的 PDF 时，请重新导出。')
    foot=dialog_ui.action_bar(win)
    ttk.Button(foot,text='取消',command=win.destroy).pack(side='left')
    ttk.Button(foot,text='保存到本机',command=save,style='Primary.TButton').pack(side='right')
    win.grab_set()
    win.focus_set()
