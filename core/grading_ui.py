"""Mode selection and connection setup for the daily grading workspace."""
import tkinter as tk
from tkinter import ttk

from core.api_pool import parse_keys
from core.grading_modes import MODE_HELP, MODE_LABELS, OFFICIAL, RELAY

def action_menu(parent, title, actions=()):
    button=ttk.Menubutton(parent,text=title)
    menu=tk.Menu(button,tearoff=False)
    button.configure(menu=menu)
    for label,command in actions:
        menu.add_command(label=label,command=command)
    return button,menu


def maintenance_menu(parent,actions):
    return action_menu(parent,'高级设置 / 维护',actions)


def mode_cards(parent,app):
    row=ttk.Frame(parent)
    row.pack(fill='x',pady=(10,13))
    cards=[]
    for col,(mode,label) in enumerate(MODE_LABELS.items()):
        row.columnconfigure(col,weight=1,uniform='mode')
        card=ttk.Frame(row,padding=(14,10),style='Mode.TFrame')
        card.grid(row=0,column=col,sticky='nsew',padx=(0,6) if col==0 else (6,0))
        radio=ttk.Radiobutton(card,text=label,variable=app.grading_mode,value=mode,style='Mode.TRadiobutton',
                              command=lambda:app.legacy_grade.set(False))
        radio.pack(anchor='w')
        description=ttk.Label(card,text=MODE_HELP[mode],style='Mode.TLabel',wraplength=400)
        description.pack(anchor='w',pady=(6,3))
        def choose(_,m=mode):
            app.grading_mode.set(m);app.legacy_grade.set(False)
        for widget in (card,description):widget.bind('<Button-1>',choose)
        cards.append((mode,card,radio,description))
    def refresh(*_):
        for mode,card,radio,label in cards:
            official=app.mode_connection.get()==OFFICIAL
            label.configure(text=('初批后复批疑点' if mode=='fast' else '快速批改后，再用审核模型处理疑点') if official else MODE_HELP[mode])
            style='SelectedMode' if mode==app.grading_mode.get() and not app.legacy_grade.get() else 'Mode'
            card.configure(style=style+'.TFrame');radio.configure(style=style+'.TRadiobutton');label.configure(style=style+'.TLabel')
    app.mode_connection.trace_add('write',refresh)
    app.grading_mode.trace_add('write',refresh)
    app.legacy_grade.trace_add('write',refresh)
    refresh()



class KeyEntries(ttk.Frame):
    """One masked entry per credential, backed by the existing saved setting."""
    def __init__(self,parent,value,*,width=38,initial_rows=1,test_key=None):
        super().__init__(parent)
        self.value=value
        self.width=width
        self.initial_rows=initial_rows
        self.test_key=test_key
        self.rows=[]
        self.writing=False
        self.fields=ttk.Frame(self)
        self.fields.pack(fill='x')
        self.validate=(self.register(self._one_key),'%P')
        ttk.Button(self,text='＋ 添加 Key',command=lambda:self._add(focus=True)).pack(anchor='w',pady=(3,0))
        self._restore()
        self.trace=value.trace_add('write',self._restore)
        self.bind('<Destroy>',self._destroy,add='+')

    @staticmethod
    def _one_key(proposed):
        return not any(c.isspace() or c in ',，' for c in proposed.strip())

    def _add(self,value='',*,focus=False):
        row=ttk.Frame(self.fields)
        row.pack(fill='x',pady=(0,3))
        number=ttk.Label(row,width=2)
        number.pack(side='left')
        key=tk.StringVar(row,value=value)
        entry=ttk.Entry(row,textvariable=key,show='•',width=self.width,
                        validate='key',validatecommand=self.validate)
        entry.pack(side='left',fill='x',expand=True,padx=(2,6))
        if self.test_key:
            status=ttk.Label(row,width=15,anchor='w',style='Muted.TLabel')
            def test():
                supplied=key.get().strip()
                if not supplied:
                    status.configure(text='请填写 Key')
                    return
                def report(text):
                    if row.winfo_exists() and key.get().strip()==supplied:
                        status.configure(text=text)
                self.test_key(supplied,report)
            ttk.Button(row,text='测试连接',command=test).pack(side='left',padx=(0,4))
            status.pack(side='right',padx=(6,0))
            key.trace_add('write',lambda *_:status.configure(text=''))
        remove=ttk.Button(row,text='移除',width=5,command=lambda:self._remove(row))
        remove.pack(side='left')
        self.rows.append((row,number,key,remove))
        key.trace_add('write',self._write)
        self._number_rows()
        if focus:entry.focus_set()

    def _remove(self,row):
        for i,entry in enumerate(self.rows):
            if entry[0] is row:
                self.rows.pop(i)
                row.destroy()
                break
        self._number_rows()
        self._write()

    def _number_rows(self):
        for i,(_,label,_,remove) in enumerate(self.rows,1):
            label.configure(text=str(i))
            remove.configure(state='normal' if len(self.rows)>1 else 'disabled')

    def _restore(self,*_):
        if self.writing:return
        for row,_,_,_ in self.rows:row.destroy()
        self.rows.clear()
        keys=parse_keys(self.value.get())
        for value in (*keys,*('' for _ in range(max(0,self.initial_rows-len(keys))))):
            self._add(value)

    def _write(self,*_):
        keys=dict.fromkeys(key.get().strip() for _,_,key,_ in self.rows if key.get().strip())
        self.writing=True
        try:self.value.set('\n'.join(keys))
        finally:self.writing=False

    def _destroy(self,event):
        if event.widget is self:self.value.trace_remove('write',self.trace)

def show_connections(app):
    previous=getattr(app,'daily_model_window',None)
    if previous and previous.winfo_exists():previous.lift();return
    win=tk.Toplevel(app.root);app.daily_model_window=win
    win.title('批改连接');win.transient(app.root)
    frame=ttk.Frame(win,padding=20);frame.pack(fill='both',expand=True)
    frame.columnconfigure(1,weight=1)
    ttk.Label(frame,text='批改连接',style='Title.TLabel').grid(row=0,column=0,columnspan=2,sticky='w')
    from core.platform_utils import is_macos
    note='设置对本机所有项目生效，密钥由当前 macOS 钥匙串加密。' if is_macos() else '设置对本机所有项目生效，密钥由当前 Windows 账户加密。'
    ttk.Label(frame,text=note,style='Muted.TLabel').grid(row=1,column=0,columnspan=2,sticky='w',pady=(5,10))
    source=ttk.Combobox(frame,state='readonly',textvariable=app.mode_connection,values=(OFFICIAL,RELAY),width=28)
    source.grid(row=2,column=0,columnspan=2,sticky='w',pady=(0,4))
    relay_fields=[]
    for row,label,var,secret in [(3,'百炼 API Key',app.mode_flash_key,True),
                                 (4,'Luna / Terra 地址',app.mode_relay_url,False),
                                 (5,'Luna / Terra API Key',app.mode_relay_key,True)]:
        caption=ttk.Label(frame,text=label);caption.grid(row=row,column=0,sticky='nw',pady=6,padx=(0,15))
        role='official' if row==3 else 'relay'
        entry=(KeyEntries(frame,var,initial_rows=2,test_key=lambda key,report,role=role:
                          app.test_single_key(role,key,report)) if secret
               else ttk.Entry(frame,textvariable=var,width=49))
        entry.grid(row=row,column=1,sticky='ew',pady=6)
        if row>3:relay_fields.extend((caption,entry))
    def update(event=None):
        for field in relay_fields:
            if app.mode_connection.get()==OFFICIAL:field.grid_remove()
            else:field.grid()
    update();source.bind('<<ComboboxSelected>>',update)
    ttk.Label(frame,text='每个输入框填写一把 Key。需要更多时点「添加 Key」。',style='Muted.TLabel').grid(row=6,column=0,columnspan=2,sticky='w')
    bar=ttk.Frame(frame);bar.grid(row=7,column=0,columnspan=2,sticky='ew',pady=(12,0))
    finish=lambda:app.finish_model_settings(win)
    win.protocol('WM_DELETE_WINDOW',finish)
    ttk.Button(bar,text='保存到本机',style='Primary.TButton',command=finish).pack(side='right')
