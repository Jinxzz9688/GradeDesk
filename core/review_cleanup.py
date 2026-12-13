"""Resolve a stale layout warning only when a single printed slot has real ink."""
import re
from core.choices import single_letter
from core.marks import DECIDED, init_mark, valid_box

MULTI_NOTE='此题印刷稿含多个答题位，但未能唯一对应答案；请核对各空'


def single_slot(q):
    lines=q.get('pdf_answer_lines') or []
    if (q.get('native_multi_review') or q.get('answer_slot') or len(lines)!=1 or
            not valid_box(lines[0]) or q.get('pdf_geometry_kind')!='parentheses' or
            not q.get('confirmed') or q.get('needs_context') or not single_letter(q.get('answer'))):
        return None
    if not re.search(r'判断|选择|匹配|正误|对错|配对|单选|choice|match|true.false',q.get('type',''),re.I):
        return None
    if re.search(r'多选|不定项|多项|select all',q.get('type','')+' '+q.get('prompt',''),re.I):
        return None
    return lines[0]


def normalize_question(q):
    b=single_slot(q)
    if b and q.get('auto_layout_note')==MULTI_NOTE:
        q.pop('auto_layout_note')
        q.update(write_box=b[:],bbox=b[:],choice_slot_box=b[:])
        q.pop('read_region',None)
        q['anchor']=[(b[0]+b[2])/2,(b[1]+b[3])/2]
        return True
    return False


def clear_stale_review(q,r):
    b=single_slot(q)
    note=r.get('mapping_note') or ''
    ink=r.get('ink_bbox')
    if (not b or MULTI_NOTE not in note or r.get('position_pending') or
            r.get('revision_state') or r.get('ink_state')!='ink' or not valid_box(ink) or
            not valid_box(r.get('mark_box')) or not r.get('geometry_review') or
            r.get('verdict') not in DECIDED or r.get('uncertain') or
            r.get('is_blank') or not single_letter(r.get('transcription'))):
        return False
    for box in (ink,r['mark_box']):
        x,y=(box[0]+box[2])/2,(box[1]+box[3])/2
        if not (b[0]-.006<=x<=b[2]+.006 and b[1]-.006<=y<=b[3]+.006):return False
    if ink[2]-ink[0]>.052 or ink[3]-ink[1]>.049:return False
    r.update(geometry_review=False,mapping_note='已在唯一括号内定位该作答')
    return True


def restore_guarded_choice(row,q,first,audit,peers,evidence,scan,ref,paper):
    """Revisit old geometry-only holds using saved readings and corrected pixels."""
    from core.choices import choice_verdict,has_choice_rubric
    from core.grading_modes import ink_near_crop_edge
    from core.layout import place_mark,review_issue
    from core.ownership import anchor,choice_location,compact_slot_ink,separate_choice_ink

    if row.get('tf_status') or not has_choice_rubric(q) or row.get('verdict')!='needs_review':
        return False
    if not (row.get('other_choice_box') or row.get('crop_suspect')):
        return False
    if any(row.get(k) for k in ('teacher_verdict','reviewed','model_request_failed',
                                'revision_state','source_location_conflict','is_blank')):
        return False
    if audit.get('state')=='conflict':return False
    letter=single_letter(row.get('transcription'))
    if not letter or row.get('uncertain') is not False:return False
    reads=[r for r in (first,audit.get('second')) if r and not r.get('model_request_failed')]
    if not reads or any(r.get('uncertain') is not False or single_letter(r.get('transcription'))!=letter
                        or r.get('revision_state') or r.get('is_blank')
                        or re.search(r'划掉|涂改|无法确认|多个答案|两个.{0,3}选项',r.get('note') or '')
                        for r in reads):
        return False
    e=evidence[q['id']];h,w=scan.shape[:2]
    if separate_choice_ink(q,peers,scan,ref,evidence):return False
    if ink_near_crop_edge(q,e,row.get('read_box'),w,h):return False
    slot=anchor(q)
    if not valid_box(slot):return False
    box=choice_location(dict(q,choice_slot_box=slot),row,e,peers,evidence,scan,ref)
    if not box and len(reads)>=2:
        fallback=compact_slot_ink(q,scan,ref)
        box=choice_location(q,row,{},peers,evidence,scan,ref,fallback)
    if not box:return False
    # A single saved read is sufficient only for a strong in-core answer that
    # was held solely by the old crop rule. Competing-ink cases require agreement.
    if len(reads)<2 and (row.get('other_choice_box') or e.get('ink_state')!='ink'
                        or (e.get('ink_core_fraction') or 0)<.95):
        return False
    if not (slot[0]<=(box[0]+box[2])/2<=slot[2] and slot[1]<=(box[1]+box[3])/2<=slot[3]):
        return False
    grade=choice_verdict(q,{'transcription':letter,'uncertain':False})
    if not grade or grade['verdict']=='needs_review':return False
    repaired={**row,**e,**grade,'ink_bbox':box,'answer_bbox':box,'geometry_review':False,
              'position_pending':False,'crop_ink_checked':True,
              'mapping_note':'已核查答题框、实际墨迹和旧转录'}
    for k in ('crop_suspect','other_choice_box','candidate_bbox','candidate_source'):
        repaired.pop(k,None)
    if row.get('manual_mark'):
        if not valid_box(row.get('mark_box')):return False
    else:place_mark(repaired,q,paper)
    if review_issue(repaired):return False
    row.clear()
    row.update(repaired)
    return True


def restore_saved_safe_marks(run,questions,templates,paper):
    """Recheck geometry for saved decisions, leaving the scores and teacher edits intact."""
    from core.geometry import decode
    from core.ink import analyze_ink, ink_reference_page
    from core.layout import can_use_safe_mark,place_mark,place_safe_mark
    from core.print_geometry import needs_paper_frame

    if run.get('coordinate_space')!='template':return 0
    byid={q['id']:q for q in questions}
    original={r['id']:r for r in run.get('original_results',())}
    audits=run.get('dual_review',{}).get('items',{})
    fixed=0
    for side,reg in run.get('registrations',{}).items():
        page=int(side)
        if not 1<=page<=len(templates):continue
        template=templates[page-1]
        aligned=run.get('review_pages',{}).get(side)
        reference=ink_reference_page(template)
        if (not aligned or not reg.get('alignment_checked') or reg.get('print_frame')
            or reg.get('mode')=='ai_local' or reference is None
            or needs_paper_frame(template,paper)):continue
        pending=[r for r in run['results'] if r.get('page')==page
                 and (r.get('geometry_review') or r.get('position_pending'))
                 and not r.get('revision_state') and can_use_safe_mark(r,byid.get(r['id'],{}))]
        guarded=[r for r in run['results'] if r.get('page')==page and r['id'] in byid
                 and r.get('verdict')=='needs_review' and (r.get('other_choice_box') or r.get('crop_suspect'))]
        if not pending and not guarded:continue
        peers=[q for q in questions if q.get('page')==page]
        try:
            ref,scan=decode(reference),decode(aligned)
            evidence=analyze_ink(ref,scan,peers,reg)
        except (OSError,ValueError):continue
        for r in guarded:
            key=r['id']
            fixed+=restore_guarded_choice(r,byid[key],original.get(key),audits.get(key,{}),
                                          peers,evidence,scan,ref,paper)
        for r in pending:
            q=byid[r['id']]
            e=evidence.get(r['id'],{})
            # If corrected geometry exposes a blank/ink conflict, keep it queued.
            if r.get('is_blank') and valid_box(e.get('ink_bbox')):
                r.update(e)
                r['geometry_review']=True
                continue
            if not valid_box(e.get('ink_bbox')):continue
            trial={**r,**e,'answer_bbox':e['ink_bbox']}
            if not place_safe_mark(trial,q,paper):continue
            if e.get('ink_state')=='ink' and (e.get('ink_core_fraction') or 0)>=.8:
                # A trustworthy corrected box can supply a precise mark, provided
                # the ordinary placement rules do not reject its extent.
                exact={**r,**e,'answer_bbox':e['ink_bbox'],'geometry_review':False,'position_pending':False,
                       'mapping_note':'已按纠正后的题框行中心重新定位同题笔迹'}
                for k in ('candidate_source','candidate_bbox'):exact.pop(k,None)
                place_mark(exact,q,paper)
                if not exact['geometry_review'] and not exact['position_pending']:trial=exact
            r.pop('candidate_source',None);r.pop('candidate_bbox',None)
            trial.pop('candidate_source',None);trial.pop('candidate_bbox',None)
            r.update(trial)
            fixed+=1
    return fixed


def repair_saved_review(project):
    from core.layout import seed_layout
    byid={q['id']:q for q in project['questions']}
    for q in byid.values():normalize_question(q)
    seed_layout(project['questions'])
    paper=project.get('settings',{}).get('paper',[195,270])
    fixed=styles=0
    from core.auto_review import clear_deduction
    from core.choices import choice_verdict
    from core.layout import review_issue
    for run in project['runs']:
        if run.get('revision')!=project.get('revision'):continue
        original={r['id']:r for r in run.get('original_results',())}
        entries=run.get('dual_review',{}).get('items',{})
        for r in run.get('results',[]):
            if not r.get('check_style'):
                init_mark(r);styles+=1
            if r.get('transcription') and r.get('ink_state')=='no_ink' and r.get('geometry_review'):
                old='本地未见有效墨迹，请结合学生作答确认'
                if old in (r.get('mapping_note') or ''):
                    r['mapping_note']=r['mapping_note'].replace(old,'已读到作答文字，尚未从扫描图确认批注位置')
            q=byid.get(r['id'],{})
            first=original.get(r['id'],{})
            if (entries.get(r['id'],{}).get('state')=='missing'
                and r.get('reason')=='拟扣分的作答未完成复读，请核对原字迹后判分'
                and not any(r.get(k) for k in ('reviewed','manual_mark','teacher_verdict','geometry_review','position_pending','revision_state','source_location_conflict','crop_suspect'))
                and first.get('verdict')=='incorrect' and clear_deduction(first)
                and first.get('transcription')==r.get('transcription')
                and (choice_verdict(q,r) or {}).get('verdict')=='incorrect'):
                r.update(verdict='incorrect',reason='框内选项清晰，与已确认答案不同')
                fixed+=1
            if clear_stale_review(byid.get(r['id'],{}),r):fixed+=1
        fixed+=restore_saved_safe_marks(run,project['questions'],project.get('blank',[]),paper)
        if 'auto_review_summary' in run:
            run['auto_review_summary']['remaining']=sum(bool(review_issue(r)) for r in run.get('results',()))
    return fixed,styles


def local_retry_candidates(run,questions):
    from core.choices import has_choice_rubric
    from core.layout import review_issue
    byid={q['id']:q for q in questions}
    if run.get('choice_geometry_checked') or not run.get('grading_mode'):return []
    audited=run.get('dual_review',{}).get('items',{})
    return [r for r in run.get('results',()) if review_issue(r) and has_choice_rubric(byid.get(r['id'],{}))
            and single_letter(r.get('transcription')) and not any(r.get(k) for k in
            ('tf_status','reviewed','teacher_verdict','manual_mark','revision_state','other_choice_box','source_location_conflict','model_request_failed'))
            and audited.get(r['id'],{}).get('state')!='conflict']


def needs_saved_choice_check(run,questions):
    from core.choices import has_choice_rubric
    return (not run.get('choice_geometry_checked') and run.get('grading_mode')
            and run.get('pipeline_version',0)<111 and any(has_choice_rubric(q) for q in questions))


def recheck_saved_choices(run,questions,templates,paper):
    from core.choices import choice_verdict
    from core.geometry import decode
    from core.layout import place_mark
    from core.local_choice import corroborated_choice
    from core.ink import ink_reference_page
    pending=local_retry_candidates(run,questions)
    legacy=needs_saved_choice_check(run,questions)
    if not pending and not legacy:return 0
    total=0
    byid={q['id']:q for q in questions}
    sides={r['page'] for r in (run['results'] if legacy else pending)}
    for side in sorted(sides):
        reference=ink_reference_page(templates[side-1]);image=run.get('review_pages',{}).get(str(side))
        if reference is None or not image:continue
        a,ref=decode(image),decode(reference)
        if a.shape!=ref.shape:continue
        peers=[q for q in questions if q['page']==side]
        if legacy:
            from collections import defaultdict
            from core.ownership import anchor,separate_choice_ink
            lines=defaultdict(dict)
            for q in peers:
                if q.get('pdf_geometry_kind')!='parentheses':continue
                other=separate_choice_ink(q,peers,a,ref)
                if other:lines[(q.get('group'),other[2]<anchor(q)[0])][q['id']]=other
            competing={k:b for group in lines.values() if len(group)>=3 for k,b in group.items()}
            for r in run['results']:
                key=r['id']
                if (key not in competing or any(r.get(k) for k in ('teacher_verdict','manual_mark','reviewed'))
                    or (r.get('revision_state')=='replaced' and valid_box(r.get('final_answer_bbox')))):continue
                r.update(other_choice_box=competing[key],verdict='needs_review',
                         reason='本组多行均在框外另写了选项，需核对最终保留的作答')
                for audit in ('dual_review','precision_review'):
                    item=run.get(audit,{}).get('items',{}).get(key)
                    if item:item['legacy_layout']=True
        for r in pending:
            if r['page']!=side or r.get('other_choice_box'):continue
            q=byid[r['id']]
            audit=run.get('dual_review',{}).get('items',{}).get(r['id'],{})
            notes=' '.join(str(r.get(k) or '') for k in ('note','reason'))
            if re.search('划掉|涂改|两个选项|多个选项|多个答案|改写',notes):continue
            if any((x:=audit.get(k)) and (x.get('revision_state') or
                   (single_letter(x.get('transcription')) and single_letter(x['transcription'])!=single_letter(r['transcription'])))
                   for k in ('first','second')):continue
            try:b=corroborated_choice(q,r['transcription'],peers,a,ref)
            except (RuntimeError,ValueError,ImportError,OSError):return total
            if not b:continue
            grade=choice_verdict(q,{'transcription':r['transcription']})
            if not grade or grade['verdict']=='needs_review':continue
            r.update(grade,uncertain=False,is_blank=False,ink_state='ink',ink_bbox=b,answer_bbox=b,
                     geometry_review=False,position_pending=False,local_choice_confirmed=True,
                     mapping_note='本地复读与原转录一致，已在框内定位唯一字母')
            for k in ('crop_suspect','candidate_source','candidate_bbox','ink_review_reason'):r.pop(k,None)
            place_mark(r,q,paper);total+=1
    run['choice_geometry_checked']=True
    return total
