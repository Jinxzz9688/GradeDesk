"""On-demand report-only option locations. Never update answer or mark geometry."""
import re
import cv2
from core.choice_stats import options
from core.marks import valid_box,model_normalized_box
from core.vision_layout import route,_call,decode

PROMPT='只定位印刷选择题的选项标号本身，不解题。按印刷题号和选项顺序逐个输出紧致框，不包含后面的选项文本。只返回JSON {"items":[{"label":"A","bbox_2d":[x0,y0,x1,y1]}]}，label仅字母，不要题号，坐标按当前图片宽高归一化为0到1000整数。'

def anchor(q):
    return next((b for b in (q.get('write_box'),q.get('number_bbox'),q.get('bbox')) if valid_box(b)),None)

def bands(qs,all_q):
    for q in qs:
        b=anchor(q)
        if b:
            end=min([a[1] for peer in all_q if (a:=anchor(peer)) and a[1]>b[1]+.017]+[1,b[1]+.18])
            yield q,b[1]-.006,end-.006

def match(obj,window,regions,rows):
    x,y,u,v=window
    hits={}
    for item in obj.get('items') or obj.get('questions') or []:
        if isinstance(item,dict):
            label=item.get('label')
            raw=item.get('bbox_2d',item.get('bbox'))
        elif isinstance(item,list) and len(item)==6:
            label,raw=item[1],item[2:]
        else:continue
        box=model_normalized_box(raw)
        if not box or not isinstance(label,str):continue
        label=label.strip().upper()
        a,b,c,d=[base+val*scale for base,val,scale in zip((x,y,x,y),box,(u-x,v-y)*2)]
        cy=(b+d)/2
        owners=[q for q,top,end in regions if top<=cy<end and label in options(q)]
        if len(owners)!=1 or c-a>.055 or d-b>.045:continue
        near=[]
        for row in rows:
            r=row.get('box')
            if not valid_box(r) or row.get('score',0)<.75:continue
            if not re.match(r'^\s*'+re.escape(label)+r'(?:[.．、:：)）]|\s|$)',row['text']):continue
            if abs(r[0]-a)<.022 and abs((r[1]+r[3])/2-cy)<.015:
                near.append([r[0],r[1],min(r[0]+.015,r[2]),r[3]])
        if len(near)>1:continue
        hits.setdefault((owners[0]['id'],label),[]).append(near[0] if near else [a,b,c,d])
    result={}
    for q,_,_ in regions:
        keys=options(q)
        if keys and all(len(hits.get((q['id'],k),[]))==1 for k in keys):
            result[q['id']]={k:hits[q['id'],k][0] for k in keys}
    return result

def find(template,qs,all_q,client,record):
    from core.auto_layout import ocr_rows
    source=template.get('clean_reference') or template
    image=decode(source)
    h,w=image.shape[:2]
    regions=list(bands(qs,all_q))
    if not regions:return {}
    top=max(0,int((min(t for _,t,_ in regions)-.014)*h))
    bottom=min(h,int(max(e for _,_,e in regions)*h))
    crop=cv2.resize(image[top:bottom],(1400,max(1,round(1400*(bottom-top)/w))))
    obj=_call(client,'qwen4-max',PROMPT,crop,'讲评卷选项定位',record)
    try:rows=ocr_rows(dict(source))
    except (ImportError,RuntimeError,OSError,ValueError):rows=[]
    return match(obj,(0,top/h,1,bottom/h),regions,rows)

def run(app):
    from tkinter import messagebox
    if app.locked():return
    p=app.project
    chosen=app.qtree.selection()
    qs=[q for q in p['questions'] if options(q) and not q.get('omr_boxes') and anchor(q)
        and (not chosen or q['id'] in chosen)]
    if not qs:
        messagebox.showinfo('定位选项','请在表格中选择已定位答题区的普通选择题，可多选。');return
    pages=sorted({q['page'] for q in qs})
    config=app.config()
    key=app.mode_flash_key.get().strip() or app.layout_key(config)
    if not key:
        messagebox.showinfo('需要百炼连接','请先设置百炼官方 API Key。');return
    if not messagebox.askyesno('讲评卷选项定位',f'将向百炼 Qwen4 Max 发送 {len(pages)} 页中所选题目所在的横向整行区域（含中间内容），可能计费。请确认区域内没有个人信息。只更新讲评位置，不改成绩。继续？'):return
    def work():
        result={}
        client=route(config,key)
        for n in pages:
            result.update(find(p['blank'][n-1],[q for q in qs if q['page']==n],
                               [q for q in p['questions'] if q['page']==n],client,app.record))
        return result
    def done(result):
        if app.project is not p:return
        for q in qs:
            if q['id'] in result:q['option_boxes']=result[q['id']]
        if result:
            app.shell.set_dirty(True)
            app.checkpoint()
        messagebox.showinfo('选项定位完成',f'已更新 {len(result)} / {len(qs)} 题。其余保留原设置。请在第 5 步预览讲评卷。')
    app.worker(work,done)
