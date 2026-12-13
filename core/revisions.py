"""Separate handwriting the pupil kept from strokes they crossed out."""
import re

import cv2
import numpy as np

from core.answer_location import intersects,reliable_question,union_box
from core.marks import valid_box
from core.regions import limit_horizontal


READ_REVISIONS=(
    '如发现学生划掉、擦掉或涂掉旧答案，先在同一题的左、右、上、下寻找没有划掉的新答案，'
    '即使写出了原横线或括号也查找；不要拿邻题作答。只转录未划掉的最终内容。'
    '普通答案不用增加字段。发现改写时，返回 revision="replaced"（唯一可辨认的新答案），'
    '"ambiguous"（两个仍保留或无法区分归属），或 "cancelled"（清楚看到全部划掉、没有新答案）。'
    'replaced 必须另给 final_answer_bbox（只框保留的新手写，不包括旧字、划线、印刷字）'
    '和 crossed_answer_bbox（旧字范围，不能确认可填 null）。'
    '这两个框是坐标规则的例外，均以本题指定小图为0到1坐标；若只给了整页，则以学生整页为准。'
    '只在另附的整页才找到、不在对应小图里时，坐标填 null，禁止混用。'
    'ambiguous 设 uncertain=true；cancelled 的 transcription 为空且 is_blank 为 true。'
    '同一单词内仅改单个字母，旁边没有另一个完整作答，返回 revision="in_place"，保留原题整词并设 uncertain=true。'
    '逐字符拼写时，literal_chars 也只抄新答案。答题区原有的水平印刷下划线不是删除线。字母压在横线上是正常书写，不得据此标 in_place。不要把字母横笔或教师批注当划改。'
)
CHOICE_REVISION_RULE = (
    '对单字母选项，笔画不工整或正常的字母横笔不算词内改写。'
    '若唯一未划掉的选项清晰，只转录该字母。叠写难辨或两个不同选项都未划掉时，'
    '标 uncertain=true 并返回 revision="in_place" 或 "ambiguous"。'
)
_CROSS=re.compile(r'(?<!未)(?<!没)划[掉去除]|(?<!未)(?<!没)擦[掉去除]|(?<!未)(?<!没)涂[掉去除]|打叉删除|crossed out|struck out',re.I)


def revision_state(t):
    kind=t.get('revision')
    if kind in ('replaced','ambiguous','cancelled','in_place'):return kind
    # Older providers sometimes describe the correction but omit its box.
    note=' '.join(t.get(k) or '' for k in ('note','reason') if isinstance(t.get(k),str))
    if '教师' in note and not re.search(r'(?:学生|原答|旧答|最终|保留)',note):return None
    note=re.sub(r'(?:未|没有|没)(?:被)?(?:划|擦|涂)[掉去除]','',note)
    if re.search(r'(?:首字母|单个字母|词内|单词中间|(?:first|one) letter).{0,48}(?:划|涂|改|strike|correct)',note,re.I):return 'in_place'
    if _CROSS.search(note):return 'ambiguous' if t.get('uncertain') else 'replaced'
    return None


def revision_window(q,e,base,strict,peers=()):
    """Read a little past the printed blank, including room for a rewrite."""
    b=q.get('choice_slot_box') or q.get('write_box')
    if not valid_box(b) or not valid_box(base):return base
    x,y,u,v=b
    height=v-y
    # Preserve relatively narrow spelling crops. Extend more where real
    # nearby ink runs past the slot; no whole-page references in this pass.
    ebox=e.get('ink_bbox')
    pad=.060 if strict else .075
    grown=[max(0,x-pad),max(0,y-min(.011,height*.45)),
           min(1,u+(.045 if strict else .065)),min(1,v+min(.024,height*.9))]
    if strict and valid_box(ebox):
        # Choose a window around the ink, with room immediately beside it.
        grown=[max(0,min(x-.075,ebox[0]-.022)),max(y-.017,ebox[1]-.015),
               min(1,max(ebox[2]+.160,u+.120)),min(1,max(ebox[3]+.020,v+.024))]
        grown[1]=max(0,grown[1])
    return limit_horizontal(q,peers,b,union_box(base,grown))


def rewrite_search_window(q,peers,strict,*,wide=True):
    """Wider second look; keep adjacent single-letter rows out of the crop."""
    slot=q.get('choice_slot_box')
    b=slot if valid_box(slot) else q.get('write_box')
    if not valid_box(b):return None
    x,y,u,v=b
    h=v-y
    grow=[max(0,x-(.120 if wide else .085)),max(0,y-max(.026,h*.95)),
          min(1,u+((.122 if wide else .070) if valid_box(slot) else .157)),min(1,v+max(.043,h*1.45))]
    if not strict and valid_box(slot):
        from core.answer_location import ink_row_center
        cy=ink_row_center(q) or (y+v)/2
        for other in peers:
            p=other.get('choice_slot_box')
            if other['id']==q['id'] or not valid_box(p) or p[2]<x-.025 or p[0]>u+.025:continue
            py=ink_row_center(other) or (p[1]+p[3])/2
            if .010<cy-py<.07:grow[1]=max(grow[1],(cy+py)/2-.004)
            if .010<py-cy<.07:grow[3]=min(grow[3],(cy+py)/2+.004)
    return limit_horizontal(q,peers,b,grow)


def should_recheck(t,q,e,peers,rect,scan,ref):
    """One second read for unresolved corrections, not for all answers."""
    kind,box=checked_revision(t,q,peers,rect,scan,ref,e.get('ink_bbox'))
    if box:return False
    return (kind in ('replaced','ambiguous','cancelled') or
            (not (t.get('transcription') or '').strip() and valid_box(e.get('ink_bbox'))))


def to_page(box,rect):
    if not valid_box(box):return None
    return [rect[i%2]+v*(rect[i%2+2]-rect[i%2]) for i,v in enumerate(box)]


def _fraction(box,other):
    return (max(0,min(box[2],other[2])-max(box[0],other[0]))*
            max(0,min(box[3],other[3])-max(box[1],other[1]))/
            ((box[2]-box[0])*(box[3]-box[1])))


def _ink_supported(scan,ref,b):
    if scan is None:return False
    h,w=scan.shape[:2]
    x,y,u,v=[round(z*(w if i%2==0 else h)) for i,z in enumerate(b)]
    if u-x<2 or v-y<3:return False
    region=scan[y:v,x:u].min(axis=2)
    foreground=region<190
    if ref is not None and ref.shape==scan.shape:
        # Discard underlines and print already present on the reference.
        a,c=max(0,x-2),max(0,y-2)
        bg=ref[c:v+2,a:u+2].min(axis=2)
        bg=cv2.erode(bg,np.ones((3,3),np.uint8))[y-c:v-c,x-a:u-a]
        foreground &= (bg.astype(np.int16)-region.astype(np.int16))>25
    return int(foreground.sum())>=max(5,round(region.size*.012))


def checked_revision(t,q,peers,rect,scan,ref,all_ink=None):
    """A reported tight box needs nearby real ink and no conflict with old ink/another task."""
    kind=revision_state(t)
    if kind!='replaced':return kind,None
    b=to_page(t.get('final_answer_bbox'),rect)
    old=to_page(t.get('crossed_answer_bbox'),rect)
    anchor=q.get('choice_slot_box') or q.get('write_box')
    if not valid_box(b) or not (t.get('transcription') or '').strip() or t.get('is_blank') or t.get('uncertain'):
        return kind,None
    if old and _fraction(b,old)>.18:return kind,None
    if not old and valid_box(all_ink) and _fraction(all_ink,b)>.70:return kind,None
    if not valid_box(anchor):return kind,None
    x,y,u,v=anchor
    cx,cy=(b[0]+b[2])/2,(b[1]+b[3])/2
    width,height=u-x,v-y
    if not (x-.12<=cx<=u+.18
            and y-max(.026,height)<=cy<=v+max(.040,height) and
            b[2]-b[0]<=min(.76,width+.22) and b[3]-b[1]<=min(.18,max(.038,height*1.85))):
        return kind,None
    allowed=limit_horizontal(q,peers,anchor,[max(0,x-.12),b[1],min(1,u+.18),b[3]])
    if not allowed[0]<=cx<=allowed[2]:return kind,None
    for peer in peers:
        if peer['id']==q['id'] or peer.get('page')!=q.get('page') or not reliable_question(peer):continue
        p=peer.get('choice_slot_box') or peer.get('write_box')
        if valid_box(p) and not intersects(anchor,p) and (_fraction(b,p)>.26 or
                p[0]<=cx<=p[2] and p[1]<=cy<=p[3]):
            return kind,None
    return kind,b if _ink_supported(scan,ref,b) else None


def merge_rechecked_answer(row,new,original=None,*,move_teacher=True,allow_plain=False):
    """Update one question while keeping an explicit teacher's verdict."""
    teacher=row.get('teacher_verdict') or (row.get('reviewed') and original and (
        original['verdict']!=row['verdict'] or original.get('transcription')!=row.get('transcription')))
    if teacher:
        if not move_teacher or not valid_box(new.get('final_answer_bbox')):return False
        # Moving a check to a different reading would contradict the teacher.
        if (row.get('transcription','').strip().casefold()!=new.get('transcription','').strip().casefold()
                or row.get('is_blank')):
            return False
        for k in ('revision_state','final_answer_bbox','ink_bbox','answer_bbox','all_ink_bbox','mapping_note'):
            if k in new:row[k]=new[k]
        return True
    # An ordinary response from a new request is not evidence about an old
    # correction. Do not move its mark back over all the handwriting.
    if not new.get('revision_state') and not allow_plain:
        return False
    if allow_plain and (row.get('reviewed') or (not (new.get('transcription') or '').strip() and new.get('verdict')=='needs_review')):
        return False
    style=row.get('check_style')
    row.clear();row.update(new,reviewed=False)
    if style:row['check_style']=style
    return True
