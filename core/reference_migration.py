"""Change the paper frame while preserving established grading decisions."""
import copy

import cv2
import numpy as np

from core.answer_location import ink_row_center
from core.geometry import check_box
from core.marks import CHECK_VERDICTS, valid_box
from core.pdf_reference import fit_reference
from core.print_geometry import physical_box
from core.scan_alignment import prepare_submission


def _box(row,key,frame):
    if key in row:row[key]=physical_box(row[key],frame)


def _question(q,frame):
    q=copy.deepcopy(q)
    old_box=q.get('write_box')
    y=ink_row_center(q) if q.get('ink_row_y') is not None else None
    for key in ('bbox','write_box','number_bbox','prompt_bbox','read_region','choice_slot_box'):
        _box(q,key,frame)
    if 'pdf_answer_lines' in q:
        q['pdf_answer_lines']=[b for b in (physical_box(b,frame) for b in q['pdf_answer_lines']) if b]
    q.pop('anchor',None)
    q.pop('ink_row_y',None)
    if y is not None and valid_box(old_box):
        sw,sh=frame['source_size'];_,th=frame['target_size']
        m=np.asarray(frame.get('homography') or frame['matrix'])
        if m.shape==(2,3):m=np.vstack([m,[0,0,1]])
        mapped=m@[(old_box[0]+old_box[2])*sw/2,float(y)*sh,1]
        new_y=float(mapped[1]/mapped[2]/th) if abs(mapped[2])>1e-8 else -1
        q['ink_row_y']=new_y
        q['ink_row_y']=ink_row_center(q)
    q.pop('mark_x',None);q.pop('mark_y',None)
    # IDs are specific to the PDF from which they were first extracted.
    q.pop('field_id',None);q.pop('field_slot',None)
    return q


def _result(row,frame,paper):
    r=copy.deepcopy(row)
    for key in ('answer_bbox','ink_bbox','all_ink_bbox','final_answer_bbox','candidate_bbox','print_number_bbox','number_bbox',
                'template_number_bbox','slot_box','mark_box'):
        _box(r,key,frame)
    # A check retains its physical size and pen stroke after page scaling.
    b=r.get('mark_box')
    old=row.get('mark_box')
    if r.get('verdict') in CHECK_VERDICTS and valid_box(b) and valid_box(old):
        w=paper[0]
        size=(old[2]-old[0])*w
        x,y=(b[0]+b[2])/2,(b[1]+b[3])/2
        r['mark_box']=check_box((x,y),paper,size)
    if not valid_box(r.get('mark_box')):
        r.update(mark_box=None,position_pending=True,geometry_review=True,reviewed=False)
    return r


def migrate_student_reference(project,pages,paper,progress=lambda text:None):
    """Verify same printed pages before making any changes. No model calls."""
    old=project['blank']
    if len(old)!=len(pages):raise ValueError('新旧模板的页数不同，无法沿用旧批改。')
    frames={}
    for i,(before,after) in enumerate(zip(old,pages),1):
        progress(f'第{i}面：核对原模板与新纸面属于同一套题')
        # Use the actual prior display canvas, not a possibly unrelated PDF.
        _,frames[i],_=fit_reference(before,after)
    from core.layout import seed_layout
    questions=seed_layout([_question(q,frames[q['page']]) for q in project['questions']])
    revision=project['revision']
    latest={r['submission']:r for r in project['runs'] if r['revision']==revision and not r.get('comparison_only')}
    runs=[];failed=0
    for i,run in sorted(latest.items()):
        sub=project['submissions'][i]
        if sub.get('excluded'):continue
        progress(f'重新对齐已批改原卷：{len(runs)+failed+1}/{len(latest)}')
        try:
            # A scan-space or previously re-mapped review page cannot use the
            # old-template-to-new-template transformation for its marks.
            if run.get('coordinate_space')!='template' or any(
                run.get('registrations',{}).get(str(side),{}).get('print_frame') or
                run.get('registrations',{}).get(str(side),{}).get('mode')=='ai_local' or
                str(side) not in run.get('review_pages',{}) for side in sub['mapping']):
                raise ValueError('原批注不在旧模板坐标中')
            prepared=prepare_submission(pages,sub,questions)
            runs.append({**run,
                'results':[_result(r,frames[r['page']],paper) for r in run['results']],
                'original_results':[_result(r,frames[r['page']],paper) for r in run.get('original_results',run['results'])],
                'review_pages':{str(side):p for side,(p,_) in prepared.items()},
                'registrations':{str(side):{**reg,'reframed_saved_results':True} for side,(_,reg) in prepared.items()},
                'revision':revision+1})
        except (ValueError,cv2.error):
            failed+=1
    return questions,runs,failed
