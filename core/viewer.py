"""One window opens the first page immediately; preserves the parent modal grab."""
import math
import tkinter as tk
from tkinter import ttk
from PIL import Image,ImageTk
from core import theme
from core.geometry import decode
from core.image_store import cached_rgb
from core.view_zoom import bind_navigation, bounded_zoom, page_raster_size, resize_centered, viewport


def scanned_sheets(fronts,backs,reverse=False):
    """Keep empty sheets out of the viewer without renumbering paper slots."""
    from core.batching import pairing_columns
    fronts,backs=pairing_columns(fronts,backs,reverse)
    return [(f'{i+1:03d}',[(side,page) for side,page in (('正面',front),('背面',back)) if page is not None])
            for i,(front,back) in enumerate(zip(fronts,backs)) if front is not None or back is not None]


class PageViewer(tk.Toplevel):
    def __init__(self,root,pages,title='纸张查看',*,sheets=None,start=0,page_transform=None,modal=True):
        self.previous_grab=root.grab_current() if modal else None
        owner=self.previous_grab or root
        super().__init__(owner);self.pages=pages;self.index=0
        self.title(title);self.geometry('950x800')
        if modal:self.transient(owner)
        bar=ttk.Frame(self,padding=6);bar.pack(fill='x')
        self.sheets=sheets;self.sheet_index=start
        self.page_transform=page_transform
        self.zoom="page";self._page=None;self._image_item=None;self._raster=None
        self._tile=None;self._paint_id=None
        if self.sheets:
            ttk.Button(bar,text='上一份',command=lambda:self.move_sheet(-1)).pack(side='left')
            ttk.Button(bar,text='下一份',command=lambda:self.move_sheet(1)).pack(side='left',padx=(2,12))
            self.pages=[p for _,p in sheets[start][1]]
        ttk.Button(bar,text='上一面',command=lambda:self.move(-1)).pack(side='left')
        ttk.Button(bar,text='下一面',command=lambda:self.move(1)).pack(side='left')
        self.label=tk.StringVar();ttk.Label(bar,textvariable=self.label).pack(side='left',padx=12)
        ttk.Button(bar,text='关闭',command=self.close).pack(side='right')
        controls=ttk.Frame(self,padding=6);controls.pack(side='bottom',fill='x')
        for label,mode in (('适合整页','page'),('适合宽度','width'),('100%',1.)):
            ttk.Button(controls,text=label,command=lambda z=mode:self.set_zoom(z)).pack(side='left',padx=(0,5))
        self.percent=tk.StringVar(self)
        ttk.Label(controls,textvariable=self.percent).pack(side='left',padx=7)
        frame=ttk.Frame(self);frame.pack(fill='both',expand=True)
        self.can=tk.Canvas(frame,bg=theme.CANVAS_BG,highlightthickness=0)
        xs=ttk.Scrollbar(frame,orient='horizontal',command=self.can.xview);xs.pack(side='bottom',fill='x')
        ys=ttk.Scrollbar(frame,command=self.can.yview);ys.pack(side='right',fill='y')
        def scroll(bar,first,last):
            bar.set(first,last)
            self.schedule_paint()
        self.can.configure(yscrollcommand=lambda *args:scroll(ys,*args),
                           xscrollcommand=lambda *args:scroll(xs,*args))
        self.can.pack(fill='both',expand=True)
        self.can.bind('<Configure>',lambda e:self.draw())
        bind_navigation(self.can,self.wheel_zoom,wheel_zooms=True,left_pan=True)
        self.protocol('WM_DELETE_WINDOW',self.close);self.bind('<Escape>',lambda e:self.close())
        if modal:self.grab_set()
        self.lift();self.focus_set();self.after_idle(self.draw)
    def move(self,n):
        self.index=max(0,min(len(self.pages)-1,self.index+n));self.can.xview_moveto(0);self.can.yview_moveto(0);self.draw()
    def move_sheet(self,n):
        dest=self.sheet_index+n
        if not 0<=dest<len(self.sheets):return
        side=self.sheets[self.sheet_index][1][self.index][0]
        self.sheet_index=dest;items=self.sheets[dest][1]
        self.pages=[p for _,p in items]
        self.index=next((i for i,(label,_) in enumerate(items) if label==side),0)
        self.can.xview_moveto(0);self.can.yview_moveto(0);self.draw()

    def set_zoom(self,zoom):
        self.zoom=zoom
        self.draw()
        self.can.xview_moveto(0);self.can.yview_moveto(0)

    def wheel_zoom(self,factor,point):
        if self._raster is None:return
        scale=self._raster[0]/self.image.width
        # Fit may be below 30% for a very large scan. Let the first wheel
        # step leave that view smoothly before entering the ordinary range.
        proposed=scale*factor
        target=proposed if scale<.30 and factor>1 and proposed<.30 else bounded_zoom(scale,factor)
        if scale<.30 and factor<1:return
        if self.zoom==target:return
        self.zoom=target
        resize_centered(self.can,lambda:self._raster,self.draw,point)

    def draw(self):
        if not self.pages:return
        p=self.pages[self.index]
        if self._page is not p:
            self.image=(Image.fromarray(self.page_transform(decode(p))) if self.page_transform else cached_rgb(p))
            self._page=p;self._raster=None
        w,h=page_raster_size(self.image.size,viewport(self.can),self.zoom)
        if self._raster!=(w,h):
            self.can.configure(scrollregion=(0,0,w,h));self._raster=w,h;self._tile=None
        self.schedule_paint()
        self.percent.set(f'{w/self.image.width:.0%}')
        if self.sheets:
            label,items=self.sheets[self.sheet_index]
            self.label.set(f'{self.sheet_index+1}/{len(self.sheets)}　{label} · {items[self.index][0]}')
        else:self.label.set(f'{self.index+1}/{len(self.pages)}  '+p.get('name','扫描页'))
    def schedule_paint(self):
        if self._raster and self._paint_id is None:
            self._paint_id=self.after_idle(self.paint_visible)

    def paint_visible(self):
        self._paint_id=None
        w,h=self._raster
        can=self.can
        x=max(0,min(w-1,math.floor(can.canvasx(0))))
        y=max(0,min(h-1,math.floor(can.canvasy(0))))
        u=min(w,x+can.winfo_width());v=min(h,y+can.winfo_height())
        if self._tile:
            l,t,r,b=self._tile
            if l<=x and t<=y and r>=u and b>=v:return
        # Keep one screen-sized raster with room to pan. At 400% this
        # avoids allocating a bitmap for the full zoomed scan.
        x=max(0,x-160);y=max(0,y-160);u=min(w,u+160);v=min(h,v+160)
        iw,ih=self.image.size
        pixels=self.image.resize((u-x,v-y),Image.Resampling.BILINEAR,
                                 box=(x*iw/w,y*ih/h,u*iw/w,v*ih/h))
        self.photo=ImageTk.PhotoImage(pixels)
        if self._image_item is None:
            self._image_item=can.create_image(x,y,anchor='nw',image=self.photo)
        else:
            can.coords(self._image_item,x,y)
            can.itemconfigure(self._image_item,image=self.photo)
        self._tile=x,y,u,v

    def close(self):
        if self._paint_id is not None:self.after_cancel(self._paint_id)
        prior=self.previous_grab;self.grab_release();self.destroy()
        if prior and prior.winfo_exists():prior.grab_set();prior.lift()
