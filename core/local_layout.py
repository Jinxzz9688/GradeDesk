"""Local, group-scoped layout detection; all page conversion stays in code."""
import copy,json,math
from core import engine
from core.geometry import decode,encode
from core.marks import valid_box
from core.regions import section


def group_jobs(questions,ids=None):
    wanted=None if ids is None else set(ids);groups={}
    for q in questions:
        if wanted is None or q['id'] in wanted:groups.setdefault(section(q),[]).append(q)
    return list(groups.values())


def crop_bounds(qs,width,height):
    boxes=[q.get('write_box') or q.get('bbox') for q in qs]
    # Old coordinates are only a rough search hint, never final output/row spacing.
    if not all(valid_box(b) for b in boxes):return [0,0,width,height]
    y0=max(0,math.floor((min(b[1] for b in boxes)-.08)*height))
    y1=min(height,math.ceil((max(b[3] for b in boxes)+.08)*height))
    return [0,y0,width,y1]


def pixel_box_to_page(box,crop,size):
    if box is None:return None
    x,y,x1,y1=crop;w,h=size;cw,ch=x1-x,y1-y
    if not isinstance(box,list) or len(box)!=4 or not all(type(v) in (int,float) and math.isfinite(v) for v in box):raise ValueError('局部坐标格式无效')
    if max(box)<=1:raise ValueError('模型返回了归一化坐标而非像素坐标，原区域保持不变')
    a,b,c,d=box
    if not(0<=a<c<=cw and 0<=b<d<=ch):raise ValueError('局部坐标超出实际图片，保留原区域')
    return [(x+a)/w,(y+b)/h,(x+c)/w,(y+d)/h]


def redetect_groups(config,questions,pages,record,progress,ids=None):
    out=copy.deepcopy(questions);jobs=group_jobs(out,ids);changes={}
    for index,qs in enumerate(jobs,1):
        side=qs[0]['page'];a=decode(pages[side-1]);h,w=a.shape[:2]
        crop=crop_bounds(qs,w,h);x,y,x1,y1=crop;cw,ch=x1-x,y1-y
        pic=encode(a[y:y1,x:x1],f'P{side}本组局部定位');pic['tag']=f'仅本组定位；图像像素宽{cw}高{ch}'
        desc=[{k:q.get(k) for k in ['id','group','label','prompt','type']} for q in qs]
        prompt=f'''只定位指定题组，不生成答案、不转录手写答案。当前图片尺寸：宽{cw}像素，高{ch}像素。
坐标必须是这张裁剪图的像素数，不是0到1归一化坐标，不是原始整页坐标。原点在本图左上角。
先按题干和小题编号确认题目身份，再逐题查看真实位置；大标题的“一二三”不是小题题号。
write_box_px是这道题完整答题空间，包含换行答题空间；number_box_px是对应小题题号的紧致范围。
禁止根据统一行距推算，禁止把所有框等高排列，不同题可重叠。不能以避免重叠为由移动框。
图片可能包含邻组的部分题目，只返回指定ID。不清晰或目标不在图内时该框返回null，切勿猜测。
只输出JSON {{"items":[{{"id":"...","write_box_px":[100,200,600,250],"number_box_px":[50,200,70,220]}}]}}。
题目：'''+json.dumps(desc,ensure_ascii=False)
        progress(f'局部定位 {index}/{len(jobs)}组 · 第{side}面 · {len(qs)}题（一次请求，无自动重试）')
        raw,rec=engine.call_model(config,prompt,[pic]);rec['stage']='题组局部定位';rec['layout_crop_pixels']=crop;record(rec)
        data=engine.parse_json(raw,rec).get('items');expected={q['id'] for q in qs}
        if not isinstance(data,list) or len(data)!=len(qs) or any(not isinstance(t,dict) for t in data) or {t.get('id') for t in data}!=expected:raise ValueError('局部定位返回漏题或重复ID，原模板未改动；可检查输出后重试，缓存不会重复计费。')
        for t in data:
            changes[t['id']]={k:pixel_box_to_page(t.get(src),crop,(w,h)) for k,src in [('write_box','write_box_px'),('number_bbox','number_box_px')]}
            if not all(valid_box(b) for b in changes[t['id']].values()):raise ValueError('有题目未可靠定位，原区域保持不变。请在区域预览中调整该题，避免反复付费重识别。')
    # Commit only after every requested group succeeds; unrelated boxes are untouched.
    for q in out:
        if q['id'] not in changes:continue
        q.update(changes[q['id']]);b=q['write_box'];q['bbox']=b[:];q['anchor']=[(b[0]+b[2])/2,(b[1]+b[3])/2];q['layout_confirmed']=False;q['layout_source']='local_pixels_v083'
    return out
