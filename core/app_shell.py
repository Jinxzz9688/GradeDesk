"""Desktop workspace around the existing five workflow views."""
from pathlib import Path
import sys
import tkinter as tk
from tkinter import messagebox, ttk

from PIL import Image, ImageTk

from core import theme as t
from core.project_store import has_content
from core.app_state import (DONE, NOT_STARTED, STEPS, compute_step_states, project_name,
                            read_recent_projects, remember_project, working_class_index)


class AppShell:
    def __init__(self,app,assets):
        self.app=app
        self.root=app.root
        self.widgets=t.custom_widgets(self.root)
        self.dpi=self.root.winfo_fpixels("1i")
        self.recent_path=app.class_register.path.with_name('recent_projects.json')
        self.home=True
        self.dirty=False
        self.steps=[]
        self._step_display=None
        self._recent_display=None
        self.root.rowconfigure(0,weight=1)
        self.root.columnconfigure(1,weight=1)
        sidebar=tk.Frame(self.root,bg=t.BRAND,width=t.dpi_pixels(t.SIDEBAR_WIDTH,self.dpi))
        sidebar.grid(row=0,column=0,sticky='ns')
        sidebar.pack_propagate(False)
        self._brand(sidebar,Path(assets)/'logo.png')
        rules=tk.Frame(sidebar,height=1,bg=t.NAV_HOVER)
        rules.pack(fill='x',padx=12,pady=(0,8))
        self._nav_button(sidebar,'作业首页',self.show_welcome,padx=12,pady=6).pack(fill='x',padx=8,pady=(0,6))
        for index,name in enumerate(STEPS):
            row=tk.Frame(sidebar,bg=t.BRAND,height=t.dpi_pixels(42,self.dpi))
            row.pack(fill='x',padx=8,pady=2)
            row.pack_propagate(False)
            dot=tk.Label(row,text='○',font=(t.FAMILY,10),width=2,bg=t.BRAND,fg=t.NAV_MUTED)
            dot.pack(side='left',padx=(6,2))
            badge=tk.Label(row,bg=t.GOLD_BG,fg=t.GOLD_TEXT,font=(t.MONO,10,'bold'),padx=4)
            label=self._nav_button(row,f'{index+1}  {name}',lambda i=index:self.activate(i))
            label.pack(side='left',fill='both',expand=True)
            dot.bind('<Button-1>',lambda _,i=index:self.activate(i))
            badge.bind('<Button-1>',lambda _,i=index:self.activate(i))
            self.steps.append((row,dot,label,badge))
        tools=tk.Frame(sidebar,bg=t.BRAND);tools.pack(side='bottom',fill='x',padx=8,pady=12)
        self._nav_menu(tools,'⚙  设置与高级维护',app.maintenance_actions)
        self._nav_menu(tools,'班级与学情',lambda:[
            ('班级名单',app.open_classrooms),('班级讲评与个人学情',app.open_learning)])
        self.work=ttk.Frame(self.root);self.work.grid(row=0,column=1,sticky='nsew')
        self.work.columnconfigure(0,weight=1);self.work.rowconfigure(1,weight=1)
        self._header()
        deck=ttk.Frame(self.work);deck.grid(row=1,column=0,sticky='nsew')
        deck.columnconfigure(0,weight=1);deck.rowconfigure(0,weight=1)
        self.welcome=ttk.Frame(deck,padding=(24,24))
        self.tabs=ttk.Notebook(deck,style='Workspace.TNotebook',takefocus=False)
        self._welcome()
        self._footer()
        self.show_welcome()

    def _brand(self,sidebar,path):
        brand=tk.Frame(sidebar,bg=t.BRAND)
        brand.pack(fill='x',padx=14,pady=(20,18))
        try:
            with Image.open(path) as supplied:
                if self.widgets:
                    self.logo=self.widgets.CTkImage(light_image=supplied.copy(),size=(38,38))
                    label=self.widgets.CTkLabel(brand,image=self.logo,text='',fg_color=t.BRAND)
                    label.pack(side='left')
                else:
                    sz=t.dpi_pixels(38,self.root.winfo_fpixels('1i'))
                    self.logo=ImageTk.PhotoImage(supplied.resize((sz,sz),Image.Resampling.LANCZOS),master=self.root)
                    tk.Label(brand,image=self.logo,bg=t.BRAND,bd=0).pack(side='left')
                self.icon=ImageTk.PhotoImage(supplied.resize((128,128),Image.Resampling.LANCZOS),master=self.root)
                self.root.iconphoto(True,self.icon)
        except (OSError,ValueError,tk.TclError):
            tk.Label(brand,text='羽',fg=t.PANEL,bg=t.NAV_ACTIVE,font=(t.FAMILY,14,'bold'),padx=7,pady=4).pack(side='left')
        ttk_label=tk.Label(brand,text='纸羽 · GradeDesk',fg=t.PANEL,bg=t.BRAND,font=(t.FAMILY,11,'bold'),anchor='w')
        ttk_label.pack(side='left',padx=(7,0))

    def _nav_button(self,parent,text,command,**kw):
        if sys.platform=='darwin':
            label=tk.Label(parent,text=text,relief='flat',bd=0,highlightthickness=0,
                           bg=t.BRAND,fg=t.NAV_TEXT,anchor='w',font='TkDefaultFont',cursor='hand2',**kw)
            base_bg=[t.BRAND]
            orig_configure=label.configure
            def configure(*args,**cfg):
                if 'bg' in cfg:base_bg[0]=cfg['bg']
                elif 'background' in cfg:base_bg[0]=cfg['background']
                return orig_configure(*args,**cfg)
            label.configure=configure
            label.config=configure
            label.bind('<Button-1>',lambda _:command())
            label.bind('<Enter>',lambda _:orig_configure(bg=t.NAV_HOVER,fg=t.PANEL))
            label.bind('<Leave>',lambda _:orig_configure(bg=base_bg[0],fg=t.PANEL if base_bg[0]==t.NAV_ACTIVE else t.NAV_TEXT))
            return label
        return tk.Button(parent,text=text,command=command,relief='flat',bd=0,highlightthickness=0,
                         bg=t.BRAND,fg=t.NAV_TEXT,activebackground=t.NAV_HOVER,activeforeground=t.PANEL,
                         anchor='w',font='TkDefaultFont',cursor='hand2',**kw)

    def _nav_menu(self,parent,text,actions):
        menu=tk.Menu(parent,tearoff=False)
        def post():
            menu.delete(0,'end')
            for label,command in actions():menu.add_command(label=label,command=command)
            try:menu.tk_popup(button.winfo_rootx(),button.winfo_rooty()-menu.winfo_reqheight())
            finally:menu.grab_release()
        button=self._nav_button(parent,text,post,padx=10,pady=6)
        button.pack(side='bottom',fill='x',pady=2)

    def _header(self):
        bar=ttk.Frame(self.work,style='Top.TFrame',height=t.dpi_pixels(t.HEADER_HEIGHT,self.dpi),padding=(16,7))
        bar.grid(row=0,column=0,sticky='ew')
        bar.columnconfigure(0,weight=1)
        info=tk.Frame(bar,bg=t.PANEL);info.grid(row=0,column=0,sticky='ew')
        self.project_label=tk.Label(info,bg=t.PANEL,fg=t.TEXT,font=(t.FAMILY,11,'bold'),anchor='w')
        self.project_label.pack(side='left')
        self.save_indicator=tk.Label(info,bg=t.PANEL,font=(t.FAMILY,9),anchor='w')
        self.save_indicator.pack(side='left',padx=(10,4))
        for i,(title,command) in enumerate((('打开',self.app.open),('保存',self.app.save),('另存为',self.app.save_as)),1):
            ttk.Button(bar,text=title,style='Compact.TButton',command=command).grid(row=0,column=i,padx=(0,5))
        if self.widgets:
            self.connection=self.widgets.CTkButton(bar,command=self.app.open_model_indicator,
                width=94,height=27,corner_radius=14,hover_color=t.SECONDARY_BORDER,font=(t.FAMILY,12))
        else:
            self.connection=tk.Button(bar,command=self.app.open_model_indicator,relief='flat',bd=0,padx=10,pady=5,
                                      activebackground=t.ACCENT_LIGHT,activeforeground=t.ACCENT_HOVER,
                                      font=(t.FAMILY,9),cursor='hand2')
        self.connection.grid(row=0,column=4,padx=(5,0))
        bar.bind('<Configure>',self._fit_header_name)

    def _fit_header_name(self,event=None):
        name=project_name(self.app.path) if self.app.path else '未命名项目'
        width=self.work.winfo_width()*96/self.dpi
        limit=25 if width>=1050 else 15 if width>=800 else 9
        self.project_label.configure(text=name if len(name)<=limit else name[:limit-1]+'…')

    def _welcome(self):
        page=self.welcome
        page.columnconfigure((0,1),weight=1,uniform='cards')
        ttk.Label(page,text='作业首页',style='Title.TLabel').grid(row=0,column=0,columnspan=2,sticky='w',pady=(2,8))
        from core.paper_ui import calibrate
        ttk.Button(page,text='首次使用请校准纸张  →',style='Primary.TButton',command=lambda:calibrate(self.app)).grid(row=0,column=1,sticky='e')
        class_bar=ttk.Frame(page)
        class_bar.grid(row=1,column=0,columnspan=2,sticky='ew',pady=(0,16))
        ttk.Label(class_bar,text='常用班级').pack(side='left',padx=(0,8))
        self.class_picker=ttk.Combobox(class_bar,state='readonly',width=18)
        self.class_picker.pack(side='left')
        self.class_picker.bind('<<ComboboxSelected>>',self._choose_class)
        self.class_count=ttk.Label(class_bar,style='Muted.TLabel')
        self.class_count.pack(side='left',padx=10)
        ttk.Button(class_bar,text='班级名单',command=self.app.open_classrooms).pack(side='left')
        ttk.Button(class_bar,text='设备与纸张',command=self.app.equipment_dialog).pack(side='right')
        self._welcome_card(page,0,'批改新作业','导入 PDF、照片或扫描作业，自动保存进度。','开始新作业',self.app.start_assignment,True)
        self._welcome_card(page,1,'继续已有作业','打开历史作业，继续批改、核对或导出。','打开作业',self.app.open,False)
        ttk.Label(page,text='最近作业',style='Title.TLabel').grid(row=3,column=0,columnspan=2,sticky='w',pady=(24,8))
        card=t.rounded_card(page,self.widgets);card.grid(row=4,column=0,columnspan=2,sticky='ew')
        self.recent_list=ttk.Frame(card,style='Top.TFrame',padding=(10,7))
        self.recent_list.pack(fill='x',padx=2,pady=2)

    def _welcome_card(self,parent,side,title,note,action,command,primary):
        card=t.rounded_card(parent,self.widgets);card.grid(row=2,column=side,sticky='nsew',padx=(0,7) if side==0 else (7,0))
        content=ttk.Frame(card,style='Top.TFrame',padding=(15,13))
        content.pack(fill='both',expand=True,padx=3,pady=3)
        ttk.Label(content,text=title,style='CardTitle.TLabel').pack(anchor='w')
        desc=ttk.Label(content,text=note,style='Mode.TLabel',wraplength=260)
        desc.pack(anchor='w',pady=(6,12))
        content.bind('<Configure>',lambda e:desc.configure(wraplength=max(140,e.width-30)))
        if self.widgets:
            button=self.widgets.CTkButton(content,text=action,command=command,corner_radius=t.RADIUS,
                height=t.BUTTON_HEIGHT,fg_color=t.ACCENT if primary else t.PANEL,
                text_color=t.PANEL if primary else t.SECONDARY_TEXT,
                hover_color=t.ACCENT_HOVER if primary else t.SECONDARY_HOVER,
                border_width=0 if primary else 1,border_color=t.SECONDARY_BORDER,
                font=(t.FAMILY,t.BODY_PX))
        else:button=ttk.Button(content,text=action,command=command,style='Primary.TButton' if primary else 'TButton')
        button.pack(anchor='w')

    def refresh_classes(self):
        self.classes=self.app.active_classes()
        preferred=self.app.local_preferences.working_class_id()
        index=working_class_index(self.classes,preferred)
        self.class_picker.configure(values=['不选班级']+[c['name'] for c in self.classes])
        self.class_picker.current(index)
        self._show_class_count(index)

    def _show_class_count(self,index):
        label=f"{len(self.classes[index-1]['students'])} 人" if index else ''
        self.class_count.configure(text=label)

    def _choose_class(self,_event):
        index=max(0,self.class_picker.current())
        try:
            self.app.local_preferences.set_working_class_id(self.classes[index-1]['id'] if index else '')
        except OSError as exc:
            self.refresh_classes()
            messagebox.showerror('无法保存常用班级',str(exc),parent=self.root)
            return
        self._show_class_count(index)

    def _footer(self):
        footer=ttk.Frame(self.work,padding=(12,4));footer.grid(row=2,column=0,sticky='ew')
        ttk.Label(footer,textvariable=self.app.status,style='Muted.TLabel').pack(side='left',fill='x',expand=True)
        self.app.progress_text=tk.StringVar(value='就绪')
        progress=ttk.Frame(footer);progress.pack(side='right',padx=(6,0))
        ttk.Label(progress,textvariable=self.app.progress_text,style='Muted.TLabel',wraplength=290).pack(anchor='e')
        self.app.progress_bar=ttk.Progressbar(progress,mode='indeterminate',length=110)
        footer.bind('<Configure>',lambda e:self._size_footer(footer,e.width))

    @staticmethod
    def _size_footer(footer,width):
        footer.winfo_children()[0].configure(wraplength=max(110,width-315))

    def refresh_recent(self):
        from core.app_state import history
        rows=history(self.recent_path)
        if rows==self._recent_display:return
        self._recent_display=rows
        for child in self.recent_list.winfo_children():child.destroy()
        tree=ttk.Treeview(self.recent_list,columns=('class','time'),show='tree headings',height=5,selectmode='browse')
        tree.column('#0',width=0,stretch=False)
        tree.heading('class',text='班级与作业（点击打开）')
        tree.heading('time',text='保存时间')
        tree.column('time',width=165,stretch=False)
        bar=ttk.Scrollbar(self.recent_list,command=tree.yview)
        tree.configure(yscrollcommand=bar.set)
        bar.pack(side='right',fill='y');tree.pack(fill='both',expand=True)
        for i,row in enumerate(rows):tree.insert('','end',iid=str(i),values=(row['name'],row['saved_at']))
        def click(e):
            item=tree.identify_row(e.y)
            if item and tree.identify_region(e.x,e.y)=='cell':self.app.open_project(rows[int(item)]['path'])
        tree.bind('<ButtonRelease-1>',click)

    def remember(self,path):
        try:remember_project(self.recent_path,path)
        except (OSError,ValueError,OverflowError):pass

    def set_dirty(self,dirty):
        self.dirty=dirty
        self.refresh_title()

    def refresh_title(self):
        self._fit_header_name()
        if self.dirty:label='有未保存修改'
        elif self.app.path:label='已保存'
        else:label='本机草稿' if has_content(self.app.project) else '未保存'
        self.save_indicator.configure(text='● '+label,fg=t.GOLD_TEXT if self.dirty else t.ACCENT_HOVER if self.app.path else t.MUTED)

    def refresh_connection(self,*_):
        configured=self.app.model_is_configured()
        foreground=t.ACCENT_HOVER if configured else t.MUTED
        background=t.ACCENT_LIGHT if configured else t.SECONDARY_HOVER
        colors={'text_color':foreground,'fg_color':background} if self.widgets else {'fg':foreground,'bg':background}
        self.connection.configure(text='● 模型已就绪' if configured else '● 模型未配置',**colors)

    def show_welcome(self):
        self.home=True
        self.tabs.grid_remove()
        self.welcome.grid(row=0,column=0,sticky='nsew')
        self.refresh_classes()
        self.refresh_recent()
        self.refresh_navigation()

    def activate(self,index):
        self.home=False
        self.welcome.grid_remove()
        self.tabs.grid(row=0,column=0,sticky='nsew')
        self.tabs.select(index)
        self.refresh_navigation()

    def refresh_navigation(self):
        state=compute_step_states(self.app.project)
        selected=self.tabs.index('current') if not self.home and self.tabs.tabs() else None
        pending=state['pending_review']
        display=(state['states'],pending,selected)
        if display==self._step_display:return
        self._step_display=display
        for i,((row,dot,label,badge),status) in enumerate(zip(self.steps,state['states'])):
            bg=t.NAV_ACTIVE if i==selected else t.BRAND
            row.configure(bg=bg)
            label.configure(bg=bg,fg=t.PANEL if i==selected else t.NAV_TEXT)
            dot.configure(bg=bg,text='✓' if status==DONE else '○' if status==NOT_STARTED else '●',
                          fg=t.ACCENT if status==DONE else t.GOLD if status!=NOT_STARTED else t.NAV_MUTED)
            if i==3 and pending:
                badge.configure(text=str(pending));badge.pack(side='right',padx=5,before=label)
            else:badge.pack_forget()
