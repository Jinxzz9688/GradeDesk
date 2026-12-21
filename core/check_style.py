"""Use a filled selection square while keeping native checkbutton behavior."""
import tkinter as tk
from tkinter import ttk


from core import theme

def install_check_style(root):
    style = ttk.Style(root)
    name = 'GradeDesk.check_indicator'
    if name in style.element_names():
        return

    side = max(13, round(root.winfo_fpixels('11p')))
    edge = max(1, round(side / 13))
    inset = edge + max(1,round(side / 10))
    images = {}
    for disabled in (False, True):
        outline = theme.SECONDARY_BORDER if disabled else theme.MUTED
        center = theme.DOT_IDLE if disabled else theme.TEXT
        background = theme.SECONDARY_HOVER if disabled else theme.PANEL
        for state in ('empty','selected','alternate'):
            img = images[disabled,state] = tk.PhotoImage(master=root,width=side+4,height=side)
            img.put(outline,to=(0,0,side,side))
            img.put(background,to=(edge,edge,side-edge,side-edge))
            if state=='selected':
                img.put(center,to=(inset,inset,side-inset,side-inset))
            elif state=='alternate':
                img.put(center,to=(inset,side//2-1,side-inset,side//2+1))
    style.element_create(name,'image',images[False,'empty'],
                         ('disabled','alternate',images[True,'alternate']),
                         ('disabled','selected',images[True,'selected']),
                         ('disabled',images[True,'empty']),
                         ('alternate',images[False,'alternate']),
                         ('selected',images[False,'selected']),border=0)

    def replace(layout):
        return [(name if element.rsplit('.',1)[-1]=='indicator' else element,
                 {**opts,'children':replace(opts['children'])} if 'children' in opts else opts)
                for element,opts in layout]
    style.layout('TCheckbutton',replace(style.layout('TCheckbutton')))
    root._gradedesk_check_images = images
