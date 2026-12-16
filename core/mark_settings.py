"""Per-teacher display and print settings. No changes to stored results."""
import tkinter as tk
from tkinter import ttk, messagebox

from core.marks import mark_options, wrong_symbol, check_points, partial_slash_points, cross_lines
from core import theme


def show(app):
    win=tk.Toplevel(app.root)
    win.title('批改符号')
    win.transient(app.root)
    body=ttk.Frame(win,padding=18)
    body.pack(fill='both',expand=True)
    opts=mark_options(app.mark_options)
    wrong=tk.StringVar(win,value=opts['wrong'])
    hide=tk.BooleanVar(win,value=opts['hide_correct'])
    ttk.Label(body,text='批改符号',style='Title.TLabel').pack(anchor='w')
    ttk.Label(body,text='立即应用于本机所有新旧作业，无需重新批改。').pack(anchor='w',pady=(4,12))
    row=ttk.Frame(body)
    row.pack(fill='x')
    ttk.Label(row,text='错误题').pack(side='left',padx=(0,18))
    preview=tk.Canvas(body,width=360,height=90,background='white',highlightthickness=0)
    def draw():
        preview.delete('all')
        for i,text in enumerate(('正确','半对','错误')):
            x=60+i*120
            preview.create_text(x,70,text=text,fill=theme.TEXT)
            box=[x-19,12,x+19,46]
            if i==2:
                if wrong.get()=='circle':preview.create_oval(*box,outline=theme.INK_RED,width=2)
                else:
                    for a,b in cross_lines(box):preview.create_line(*a,*b,fill=theme.INK_RED,width=2)
            elif i==0 and hide.get():preview.create_text(x,30,text='不留痕',fill=theme.TEXT)
            else:
                for stroke in ([check_points,partial_slash_points] if i else [check_points]):
                    preview.create_line(*stroke('轻快勾',box),fill=theme.INK_RED,width=2)
    for label,value in [('○ 画圈','circle'),('× 打叉','cross')]:
        ttk.Radiobutton(row,text=label,variable=wrong,value=value,command=draw).pack(side='left',padx=8)
    ttk.Checkbutton(body,text='正确题不留痕（半对仍画半勾）',variable=hide,command=draw).pack(anchor='w',pady=10)
    preview.pack(pady=5)
    draw()
    ttk.Label(body,text='已导出的 PDF 不会改变，请重新导出。\n若正确题不留痕，套印时请关闭打印机的「跳过空白页」。',
              style='Muted.TLabel').pack(anchor='w',pady=10)
    def save():
        settings=mark_options(dict(wrong=wrong.get(),hide_correct=hide.get()))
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
    ttk.Button(body,text='保存到本机',command=save,style='Primary.TButton').pack(side='right')
    ttk.Button(body,text='取消',command=win.destroy).pack(side='right',padx=8)
    win.grab_set()
    win.focus_set()
