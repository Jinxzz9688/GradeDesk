"""Read enrolled students' headers, then match the closed roster locally."""
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from functools import lru_cache
import re
import unicodedata

import cv2

from core.scan_alignment import roster_front
from core.spending import SpendingStop, init_request_runtime


_SOUND_GROUPS = ('子梓紫仔', '轩宣萱暄', '宇羽雨禹', '妍言颜严', '晨辰宸', '欣心昕馨',
                 '佳嘉家', '怡仪宜依', '涵含晗', '琪琦祺', '洋阳扬')
_HEADER_FIELDS = re.compile(r'姓名|名字|学号|座号|考号|班级')
_HEADER_PROMPT = (
    '只转录这一张卷头裁图。先找学号／座号栏，抄录完整手写原文，例如 05、05号、No.12；'
    '区分班级号、日期和印刷数字，勿补猜。再找姓名栏，抄录姓名的全部手写字符，勿纠错、勿增加姓氏。'
    '可分别确认两栏；看不清或空白的字段填空。只返回 JSON '
    '{"raw_name":"","raw_student_no":"","name_confidence":"high|medium|low",'
    '"number_confidence":"high|medium|low","confidence":"high|medium|low"}。'
)


def _normal(value):
    return unicodedata.normalize('NFKC',str(value if value is not None else '')).strip().casefold()


def _number(value):
    digits=''.join(c for c in _normal(value) if c in '0123456789')
    return (digits.lstrip('0') or '0') if digits else ''


def _name(value):
    text=_normal(value)
    text=re.sub(r'^(?:姓名|名字|学生|班级)\s*[:：]?\s*','',text)
    text=re.sub(r'[0-9]+(?:号)?$','',text)
    return re.sub(r'[\s·•._\-:,，。、;；!！?？()（）\[\]【】]+','',text)


@lru_cache(maxsize=1024)
def _sounds(char):
    try:
        from pypinyin import lazy_pinyin
    except ImportError:
        return next((group for group in _SOUND_GROUPS if char in group),char)
    return lazy_pinyin(char)[0]


def _similarity(a, b):
    if not a or not b:
        return 0
    if a==b:
        return 100
    if len(a)==len(b)>=2:
        sa,sb=tuple(map(_sounds,a)),tuple(map(_sounds,b))
        if sa==sb:return 88
        exact_or_py=sum(x==y or px==py for x,y,px,py in zip(a,b,sa,sb))
        if len(a)>=3 and exact_or_py>=len(a)-1:
            return 78
        if len(a)==2 and sum(x==y for x,y in zip(a,b))==1:
            return 52
    if abs(len(a)-len(b))==1 and min(len(a),len(b))>=2:
        short,long=sorted((a,b),key=len)
        if any(short==long[:i]+long[i+1:] for i in range(len(long))):
            return 76
        ss,sl=tuple(map(_sounds,short)),tuple(map(_sounds,long))
        if any(ss==sl[:i]+sl[i+1:] for i in range(len(sl))):
            return 70
    return 0


def _number_hits(number, students):
    if not number:
        return set()
    hits=set()
    for student in students:
        enrolled=_number(student.get('number'))
        # Long IDs can encode a two- or three-digit seat suffix. Use two
        # digits even for a single-digit seat to avoid treating 15 as 5.
        suffix=(len(enrolled)>=4 and len(number)<=3
                and _number(enrolled[-max(2,len(number)):])==number)
        if enrolled==number or suffix:
            hits.add(student['id'])
    return hits


def _scored(reading, students, number_hits=()):
    name=_name(reading.get('raw_name'))
    scores={}
    for student in students:
        sid=student['id']
        score=_similarity(name,_name(student['name']))
        if sid in number_hits:score=100
        if score:scores[sid]=score
    return scores


def _maximize(scores):
    """Rectangular Hungarian assignment with one dummy column per paper."""
    n = len(scores)
    if not n:
        return []
    m = len(scores[0])
    u,v,p,way = [0]*(n+1),[0]*(m+1),[0]*(m+1),[0]*(m+1)
    for i in range(1,n+1):
        p[0] = i
        j = 0
        used, slack = [False]*(m+1), [float('inf')]*(m+1)
        while True:
            used[j] = True
            row = p[j]
            for k in range(1,m+1):
                if not used[k]:
                    reduced = -scores[row-1][k-1] - u[row] - v[k]
                    if reduced < slack[k]:
                        slack[k],way[k] = reduced,j
            best = min((k for k in range(1,m+1) if not used[k]),key=slack.__getitem__)
            delta = slack[best]
            for k in range(m+1):
                if used[k]:
                    u[p[k]] += delta
                    v[k] -= delta
                else:
                    slack[k] -= delta
            j = best
            if not p[j]:
                break
        while j:
            previous = way[j]
            p[j] = p[previous]
            j = previous
    assigned = [None]*n
    for j in range(1,m+1):
        if p[j]:
            assigned[p[j]-1] = j-1
    return assigned


def _name_matches(readings, students, reserved, margin=8, min_score=68):
    """Resolve clear matches globally, then reconsider the remaining roster."""
    open_ids=[s['id'] for s in students if s['id'] not in reserved]
    scores={key:{sid:sc for sid,sc in _scored(value,students).items() if sc>=min_score}
            for key,value in readings.items()}
    confirmed={}
    while open_ids and scores:
        keys=list(scores)
        cols=_maximize([[scores[k].get(sid,0) for sid in open_ids]+[0]*len(keys) for k in keys])
        clear={}
        for key,col in zip(keys,cols):
            if col is None or col>=len(open_ids):
                continue
            sid=open_ids[col]
            score=scores[key].get(sid,0)
            runner_up=max((scores[key].get(other,0) for other in open_ids if other!=sid),default=0)
            rival=max((options.get(sid,0) for k,options in scores.items() if k!=key),default=0)
            if score>=min_score and score-max(runner_up,rival)>=margin:
                clear[key]=sid
        if not clear:
            break
        confirmed.update(clear)
        for key in clear:scores.pop(key)
        assigned=set(clear.values())
        open_ids=[sid for sid in open_ids if sid not in assigned]
    return confirmed


def match_roster(readings, students, reserved=()):
    reserved=set(reserved)
    numbers={key:_number(reading.get('raw_student_no')) for key,reading in readings.items()}
    hits={key:_number_hits(number,students) for key,number in numbers.items()}
    same_number=Counter(number for number in numbers.values() if number)
    same_student=Counter(next(iter(ids)) for ids in hits.values() if len(ids)==1)
    roster_names={s['id']:_name(s['name']) for s in students}
    result={}
    fallback={}
    fixed=set(reserved)
    for key,reading in readings.items():
        name=_name(reading.get('raw_name'))
        sid=next(iter(hits[key])) if len(hits[key])==1 else None
        state='pending'
        exact={sid_ for sid_,value in roster_names.items() if name and value==name}
        if numbers[key] and (same_number[numbers[key]]>1 or (sid and (same_student[sid]>1 or sid in reserved))):
            # Break a number collision when this paper's exact name points to a DIFFERENT open student
            # (e.g. student/OCR miswrote someone else's seat number), not a possible duplicate sheet.
            exact_sid=next(iter(exact)) if len(exact)==1 else None
            if exact_sid and exact_sid not in fixed and exact_sid not in hits[key]:
                sid=exact_sid;state='matched';fixed.add(sid)
            else:
                state='number_conflict'
        elif sid:
            confidence=reading.get('name_confidence') or reading.get('confidence')
            if len(exact)==1 and sid not in exact and confidence=='high':
                state='identity_conflict'
            else:
                state='matched'
                fixed.add(sid)
        elif name:
            fallback[key]=reading
        else:
            state='unnamed'
        result[key]={'student_id':sid if state=='matched' else None,'status':state,'candidates':[]}

    contested={sid for key,row in result.items() if row['status'] in ('number_conflict','identity_conflict')
               for sid in hits[key]}
    for key,sid in _name_matches(fallback,students,fixed|contested).items():
        result[key].update(student_id=sid,status='matched')
        fixed.add(sid)
    for key,row in result.items():
        scores=_scored(readings[key],students,hits[key])
        if row['status']=='pending':
            scores={sid:score for sid,score in scores.items() if sid not in fixed}
        elif row['student_id']:
            scores={row['student_id']:scores.get(row['student_id'],100)}
        row['candidates']=sorted(scores.items(),key=lambda item:-item[1])[:3]
    return result


def local_read(header):
    from core.auto_layout import ocr_rows
    lines = ocr_rows(dict(header))
    values = {}
    for line in lines:
        text = unicodedata.normalize('NFKC',line['text'])
        fields = list(_HEADER_FIELDS.finditer(text))
        for i,match in enumerate(fields):
            label = match.group()
            if label == '班级':
                continue
            stop = fields[i+1].start() if i+1 < len(fields) else len(text)
            body = text[match.end():stop].strip(' :_：')
            is_name = label in ('姓名','名字')
            pattern = r'[\u3400-\u9fff]{2,5}' if is_name else r'[0-9]{1,12}'
            confidence = line['score']
            if not body and not i and len(fields) == 1:
                # OCR often gives the printed label and handwriting separate boxes.
                l,t,r,b = line['box']
                next_label = min((other['box'][0] for other in lines if other is not line
                                  and other['box'][0] > r and _HEADER_FIELDS.search(other['text'])
                                  and abs((other['box'][1]+other['box'][3]-t-b)/2) <= max(.04,.7*(b-t))),default=1.0)
                near = [(other['box'][0]-r,other) for other in lines if other is not line
                        and -.005 <= other['box'][0]-r <= min(.18,max(.07,next_label-r-.005))
                        and abs((other['box'][1]+other['box'][3]-t-b)/2) <= max(.038,.65*(b-t))]
                if near:
                    gap,candidate = min(near,key=lambda item:item[0])
                    body = unicodedata.normalize('NFKC',candidate['text']).strip()
                    if len(near)>1 and min(d for d,o in near if o is not candidate)-gap<.015:
                        confidence = min(confidence,.90)
                    confidence = min(confidence,candidate['score'])
            if is_name:
                body = re.sub(r'[\s·•._-]+','',body)
            else:
                body = re.sub(r'^(?:no\.?|#)\s*','',body,flags=re.I)
                body = re.sub(r'(?:号|\.)+$','',body).strip()
            if re.fullmatch(pattern,body) and not _HEADER_FIELDS.search(body):
                key = 'raw_name' if is_name else 'raw_student_no'
                values.setdefault(key,{}).setdefault(body,confidence)
    unique = {key:next(iter(candidates.items())) for key,candidates in values.items() if len(candidates)==1}
    result = {k:v for k,(v,_) in unique.items()}
    result['confidence'] = ('high' if unique and len(unique)==len(values) and
                            min(score for _,score in unique.values()) >= .92 else 'low')
    return result


def read_headers(entries, template, questions, aligned, *, local_ocr=local_read, remote=None, record=lambda _:None):
    from core import engine
    from core.privacy import diagnostics

    if remote is not None:
        # Named crops and raw OCR outputs are never written to the project cache or audit.
        remote = {k:v for k,v in remote.items() if not k.startswith('_')}
        init_request_runtime(remote)
    def one(entry):
        key,sub = entry
        try:
            header = roster_front(template,sub,questions,aligned.get(key))
        except (ValueError, OSError, cv2.error):
            return key,({},None)
        reading=None
        if remote is not None:
            try:
                raw,log = engine.call_model({**remote,'_system_prompt':_HEADER_PROMPT,'stream':False},
                                            '抄录卷头学号／座号与姓名。',[header])
                clean, = diagnostics([log])['records']
                with remote['_request_lock']:
                    record({**clean,'stage':'名单识别'})
                data=engine.parse_json(raw,log)
                if isinstance(data,dict) and any(isinstance(data.get(k),str) and data[k].strip()
                                                  for k in ('raw_name','raw_student_no')):
                    reading={k:data[k] for k in ('raw_name','raw_student_no','confidence','name_confidence','number_confidence')
                             if isinstance(data.get(k),str) and len(data[k])<=32}
            except (ValueError,OSError,SpendingStop):
                pass
        if reading is None:
            try:
                reading=local_ocr(header) or {}
            except (RuntimeError,ValueError,OSError,ImportError,cv2.error):
                reading={}
        return key,(reading,header)
    with ThreadPoolExecutor(max_workers=6,thread_name_prefix='gradedesk-roster') as pool:
        return dict(pool.map(one,entries))


def pairing_locked(sub):
    return sub.get('student_binding_locked',bool(sub.get('student_id') and sub.get('student_match_status') != 'matched'))


def roster_entries(project, batch_id):
    return [(i,s) for i,s in enumerate(project['submissions'])
            if s.get('batch_id') == batch_id and not s.get('excluded')]


PAIR_FIELDS = ('student_id','student_name','student_binding_locked','student_match_status','student_candidates')


def apply_roster_results(project,batch,classroom,readings,*,refresh_unlocked=False):
    entries = roster_entries(project,batch['id'])
    selected = [(i,s) for i,s in entries if i in readings and not pairing_locked(s)
                and (refresh_unlocked or not s.get('student_id'))]
    ids = {i for i,_ in selected}
    students = {s['id']:s for s in classroom['students']}
    reserved = {s['student_id'] for i,s in entries if i not in ids and s.get('student_id')}
    reserved.update(batch.get('absent_student_ids',()))
    matches = match_roster({i:readings[i] for i,_ in selected},list(students.values()),reserved)
    for i,sub in selected:
        match = matches[i]
        for key in PAIR_FIELDS:
            sub.pop(key,None)
        sub.update(student_match_status=match['status'],student_candidates=match['candidates'])
        if sid := match['student_id']:
            sub.update(student_id=sid,student_name=students[sid]['name'],student_binding_locked=False)
    return matches
