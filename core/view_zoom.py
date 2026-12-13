"""Wheel zoom and panning shared by the paper canvases."""
ZOOM_STEP=1.15


def bounded_zoom(current,factor):
    return max(.30,min(4.,current*factor))


def viewport(canvas):
    return max(1,canvas.winfo_width()-2),max(1,canvas.winfo_height()-2)


def page_raster_size(image,available,zoom,*,relative=False):
    w,h=image
    vw,vh=available
    if zoom=='page':
        factor=min(vw/w,vh/h)
    elif zoom=='width':
        factor=vw/w
    else:
        factor=zoom*(vw/w if relative else 1.)
    return max(1,round(w*factor)),max(1,round(h*factor))


def resize_centered(canvas,size,draw,point):
    w,h=size()
    x,y=point
    nx,ny=canvas.canvasx(x)/w,canvas.canvasy(y)/h
    draw()
    w,h=size()
    canvas.xview_moveto(nx-x/w)
    canvas.yview_moveto(ny-y/h)


def bind_navigation(canvas,zoom,*,wheel_zooms=False,left_pan=False):
    def wheel(event):
        steps=1 if event.num==4 else -1 if event.num==5 else event.delta/120
        low,high=canvas.yview()
        if steps:
            if wheel_zooms or event.state & 0x4 or high-low>=.9999:
                zoom(ZOOM_STEP**max(-8,min(8,steps)),(event.x,event.y))
            else:
                canvas.yview_scroll(-round(steps) if abs(steps)>=1 else (-1 if steps>0 else 1),'units')
        return 'break'

    def begin(event):
        canvas.focus_set()
        canvas.scan_mark(event.x,event.y)
        return 'break'

    def pan(event):
        canvas.scan_dragto(event.x,event.y,gain=1)
        return 'break'

    for event in ('<MouseWheel>','<Button-4>','<Button-5>'):
        canvas.bind(event,wheel)
    for button in ((1,2) if left_pan else (2,)):
        canvas.bind(f'<Button-{button}>',begin)
        canvas.bind(f'<B{button}-Motion>',pan)
