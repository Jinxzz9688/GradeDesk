"""Screen-bounded dialogs with a scrollable form and independent pinned action bar."""
import tkinter as tk
from tkinter import ttk


def bounds(win):
    width, height = win.winfo_screenwidth(), win.winfo_screenheight()
    return max(1, width - 48), max(1, height - 112)


def _sync_and_fit(win, *, allow_grow_only=False):
    if not win.winfo_exists() or win.overrideredirect() or win.state() != 'normal':
        return
    for fn in getattr(win, '_dialog_layouts', ()):
        try:
            fn()
        except tk.TclError:
            return
    win.update_idletasks()
    w, h = bounds(win)
    mw, mh = win.minsize()
    win.minsize(min(w, mw), min(h, mh))
    cur_w, cur_h = win.winfo_width(), win.winfo_height()
    req_w, req_h = win.winfo_reqwidth(), win.winfo_reqheight()
    auto_sized = getattr(win, '_auto_sized', False)
    if allow_grow_only:
        if not auto_sized:
            return
        width = min(w, max(cur_w, req_w))
        height = min(h, max(cur_h, req_h))
        if width <= cur_w and height <= cur_h:
            return
    elif auto_sized:
        width = min(w, max(cur_w, req_w))
        height = min(h, max(cur_h, req_h))
    else:
        width = min(w, cur_w)
        height = min(h, cur_h)
        if width == cur_w and height == cur_h:
            return
    x, y = win.winfo_x(), win.winfo_y()
    if x < 0 or x + width > w + 24:
        x = max(0, (w + 48 - width) // 2)
    if y < 0 or y + height > h + 24:
        y = max(0, (h + 32 - height) // 2)
    win.geometry(f'{width}x{height}+{x}+{y}')


def install(root):
    def mapped(event):
        win = event.widget
        if not isinstance(win, tk.Toplevel) or getattr(win, '_fitted', False):
            return
        if win.overrideredirect() or win.state() != 'normal':
            return
        win._fitted = True
        if not hasattr(win, '_auto_sized'):
            win._auto_sized = (win.wm_geometry() == '')

        def fit():
            _sync_and_fit(win)

        win.after_idle(fit)

    root.bind_class('Toplevel', '<Map>', mapped, add='+')


def form(win, padding=0, *, request=True):
    top = win.winfo_toplevel()
    if isinstance(win, tk.Toplevel) and not hasattr(win, '_auto_sized'):
        win._auto_sized = (win.wm_geometry() == '')

    host = ttk.Frame(win)
    host.pack(fill='both', expand=True)
    host.columnconfigure(0, weight=1)
    host.rowconfigure(0, weight=1)
    bg = ttk.Style(win).lookup('TFrame', 'background') or '#F7F8F7'
    view = tk.Canvas(host, width=1, height=1, highlightthickness=0, borderwidth=0, background=bg)
    view.grid(row=0, column=0, sticky='nsew')
    x = ttk.Scrollbar(host, orient='horizontal', command=view.xview)
    y = ttk.Scrollbar(host, command=view.yview)
    view.configure(xscrollcommand=x.set, yscrollcommand=y.set)
    body = ttk.Frame(view, padding=padding)
    item = view.create_window(0, 0, anchor='nw', window=body)
    last = None
    prev_req = (0, 0)

    def layout(event=None):
        nonlocal last, prev_req
        if not body.winfo_exists() or not host.winfo_exists():
            return
        rw, rh = body.winfo_reqwidth(), body.winfo_reqheight()
        w, h = host.winfo_width(), host.winfo_height()
        state = (rw, rh, w, h)
        if state == last:
            return
        last = state
        if request:
            mw, mh = bounds(win)
            # Subtract any already-packed non-host bars (such as pinned action_bar / title header)
            chrome_h = sum(
                s.winfo_reqheight() for s in win.pack_slaves() if s is not host
            ) if isinstance(win, (tk.Toplevel, ttk.Frame, tk.Frame)) else 0
            avail_h = max(80, mh - chrome_h - 8)
            view.configure(width=min(mw, rw), height=min(avail_h, rh))
        for _ in range(2):
            if rw > w:
                h = host.winfo_height() - x.winfo_reqheight()
            if rh > h:
                w = host.winfo_width() - y.winfo_reqwidth()
        if rw > w:
            x.grid(row=1, column=0, sticky='ew')
        else:
            x.grid_remove()
        if rh > h:
            y.grid(row=0, column=1, sticky='ns')
        else:
            y.grid_remove()
        width, height = max(rw, w), max(rh, h)
        view.itemconfigure(item, width=width if width > rw else 0, height=height if height > rh else 0)
        view.configure(scrollregion=(0, 0, width, height))

        if request and isinstance(win, tk.Toplevel) and getattr(win, '_fitted', False) and getattr(win, '_auto_sized', False):
            if rw > prev_req[0] or rh > prev_req[1]:
                prev_req = (rw, rh)
                win.after_idle(lambda: _sync_and_fit(win, allow_grow_only=True))
        else:
            prev_req = (rw, rh)

    if isinstance(top, tk.Toplevel):
        top._dialog_layouts = (*getattr(top, '_dialog_layouts', ()), layout)

    host.bind('<Configure>', layout)
    body.bind('<Configure>', layout)
    host.after_idle(layout)

    def changed(event):
        if getattr(event.widget, 'master', None) is body:
            layout()

    for sequence in ('<Map>', '<Configure>', '<Unmap>'):
        top.bind(sequence, changed, add='+')

    def wheel(event):
        widget = event.widget
        while widget is not body:
            if isinstance(widget, (tk.Text, tk.Canvas, tk.Listbox, ttk.Treeview, ttk.Combobox)):
                return
            widget = getattr(widget, 'master', None)
            if widget is None:
                return
        if y.winfo_ismapped():
            view.yview_scroll(-1 if getattr(event, 'delta', 0) > 0 or getattr(event, 'num', 0) == 4 else 1, 'units')
            return 'break'

    for key in ('<MouseWheel>', '<Button-4>', '<Button-5>'):
        top.bind(key, wheel, add='+')
    return body


def action_bar(win, *, padding=(14, 10)):
    """Pin an action button bar to the bottom of a dialog so content never pushes buttons out of view."""
    slaves = win.pack_slaves()
    bar = ttk.Frame(win, padding=padding)
    if slaves:
        bar.pack(side='bottom', fill='x', before=slaves[0])
    else:
        bar.pack(side='bottom', fill='x')
    return bar
