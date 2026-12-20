"""Select which sheets and answers to rebuild, and preserve teacher decisions."""
from copy import deepcopy
import unicodedata

from core.layout import place_mark, review_issue
from core.marks import DECIDED


def _clean_transcription(value) -> str:
    return ' '.join(unicodedata.normalize('NFKC', str(value or '')).split())


def hand_checked(row):
    return bool(
        row.get('teacher_verdict')
        or (
            row.get('reviewed')
            and not row.get('auto_approved')
            and not row.get('teacher_transcription')
            and not row.get('teacher_position')
        )
    )


def _valid_for_region(saved_row, version_key, question):
    q_ver = int((question or {}).get('region_version', 0))
    if version_key in saved_row:
        return int(saved_row.get(version_key, 0)) == q_ver
    return not saved_row.get('region_stale')


def reshape_mark_for_verdict(row, old_verdict, question, paper):
    """Resize non-manual mark boxes when verdict flips between tick and wrong mark."""
    from core.choices import choice_key
    from core.geometry import check_box
    from core.layout import choice_mark_box
    from core.marks import CHECK_VERDICTS, valid_box

    new_verdict = row.get('verdict')
    if new_verdict not in DECIDED or row.get('is_blank'):
        return
    if row.get('manual_mark'):
        if old_verdict != new_verdict:
            row.pop('corner_target', None)
        return
    b = row.get('mark_box')
    if not valid_box(b) or row.get('position_pending'):
        return
    if (old_verdict in CHECK_VERDICTS) == (new_verdict in CHECK_VERDICTS):
        return
    cx, cy = (b[0] + b[2]) / 2, (b[1] + b[3]) / 2
    short = bool(row.get('single_choice') or choice_key(question or {}))
    if new_verdict in CHECK_VERDICTS:
        mm = row.get('check_mm') or max(4, min(7 if short else 10, (b[3] - b[1]) * paper[1]))
        if short:
            mm = min(mm, 7)
        row['mark_box'] = check_box([cx, cy], paper, mm)
    elif short:
        row['mark_box'] = choice_mark_box((cx, cy), paper, row.get('ink_bbox'))
    else:
        ink = row.get('ink_bbox')
        if valid_box(ink):
            hw, hh = (ink[2] - ink[0]) / 2 + 0.004, (ink[3] - ink[1]) / 2 + 0.003
        else:
            hw, hh = max((b[2] - b[0]) / 2, 0.0125), max((b[3] - b[1]) / 2, 0.009)
        row['mark_box'] = [max(0.003, cx - hw), max(0.003, cy - hh), min(0.997, cx + hw), min(0.997, cy + hh)]
    row.pop('corner_target', None)


def reconcile_teacher_transcription(row, question, paper, *, model_transcription=None, model_is_blank=None):
    """Reconcile verdict/reason after a transcription-only teacher edit or regrade merge."""
    from core.choices import choice_letters, choice_verdict, has_choice_rubric, repeated_choice, single_letter
    from core.marks import valid_box

    q = question or {}
    raw = str(row.get('transcription') or '')
    cleaned = _clean_transcription(raw)
    old_verdict = row.get('verdict')
    row['teacher_transcription'] = True
    row.pop('teacher_verdict', None)
    row.pop('verdict_region_version', None)
    row.pop('transcription_needs_verdict', None)

    if has_choice_rubric(q):
        probe = {'transcription': raw, 'is_blank': False, 'uncertain': False, 'note': ''}
        selected = single_letter(raw) or repeated_choice(q, probe)
        if selected and selected in choice_letters(q):
            cv = choice_verdict(q, probe)
            if cv and cv.get('verdict') in DECIDED:
                row['verdict'] = cv['verdict']
                row['reason'] = cv['reason']
                row['suggested_answer'] = q.get('answer', '')
                row['is_blank'] = False
                row['uncertain'] = False
                row.pop('score_ratio', None)
                row.pop('model_request_failed', None)
                reshape_mark_for_verdict(row, old_verdict, q, paper)
                if not valid_box(row.get('mark_box')) and row.get('coordinate_space') == 'template' and valid_box(q.get('write_box')):
                    place_mark(row, q, paper)
                if not review_issue(row) and valid_box(row.get('mark_box')):
                    row['reviewed'] = True
                    row['auto_approved'] = True
                else:
                    row['reviewed'] = False
                    row.pop('auto_approved', None)
                return row

    if (not has_choice_rubric(q)
            and model_transcription is not None
            and cleaned
            and _clean_transcription(model_transcription) == cleaned
            and not model_is_blank
            and row.get('verdict') in DECIDED):
        row['is_blank'] = False
        if not review_issue(row) and valid_box(row.get('mark_box')):
            row['reviewed'] = True
            row['auto_approved'] = True
        else:
            row['reviewed'] = False
            row.pop('auto_approved', None)
        return row

    if cleaned:
        row['is_blank'] = False
    row['verdict'] = 'needs_review'
    row['reason'] = (
        '需要确认学生最终选择的是哪一个字母'
        if has_choice_rubric(q) and cleaned
        else '教师已修改作答转录，请确认判分'
    )
    row['transcription_needs_verdict'] = True
    row.pop('score_ratio', None)
    row.pop('auto_approved', None)
    row['reviewed'] = False
    return row


def retry_ids(run, questions, mapping):
    expected={q['id'] for q in questions if q['page'] in mapping}
    actual={r['id']:r for r in run['results']}
    return (expected-actual.keys())|{k for k,r in actual.items() if k in expected and (
            r.get('region_stale') or (not hand_checked(r)
            and (review_issue(r) or r.get('model_request_failed') or r.get('auto_review')=='incomplete'
                 or (not r.get('teacher_transcription')
                     and not (r.get('card_judge') or {}).get('accepted')
                     and run.get('dual_review',{}).get('items',{}).get(k,{}).get('state')=='missing'))))}


def select_work(project, batch_id, questions, mode, *, selected=None, full=False):
    from core.batching import latest_runs
    from core.pipeline import COMPATIBLE_PIPELINE_VERSIONS
    from core.review_cleanup import needs_saved_choice_check

    latest=latest_runs(project,batch_id)
    for index,sub in enumerate(project['submissions']):
        if sub.get('batch_id')!=batch_id or sub.get('excluded') or (selected is not None and index!=selected):
            continue
        if sub.get('teacher_scored'):continue
        old=latest.get(index)
        if old is None:
            yield index,None,None
            continue
        upgrade=mode=='precise' and old.get('grading_mode')=='fast'
        stale=(old.get('coordinate_space')!='template' or
               old.get('pipeline_version') not in COMPATIBLE_PIPELINE_VERSIONS)
        if full or upgrade or stale:
            yield index,old,None
            continue
        targets=retry_ids(old,questions,sub.get('mapping',()))
        if targets or needs_saved_choice_check(old,questions):
            yield index,old,targets


def merge_results(old,new,ids,questions,paper,*,preserve_teacher):
    if not old:return new
    if ids is not None:
        from core.dual_review import locked_choice_conflicts
        stale={r['id'] for r in old.get('results',()) if r.get('region_stale')}
        locked=locked_choice_conflicts(old,questions)-stale
        protected={r['id']:r for r in old['results'] if r['id'] in locked and review_issue(r)}
        new['results']=[protected.get(r['id'],r) for r in new['results']]
        order={q['id']:i for i,q in enumerate(questions)}
        def combine(before,after,key=None):
            if key:
                change={r[key] for r in after}
                rows=[r for r in before if r[key] not in change]+list(after)
                return sorted(rows,key=lambda r:order.get(r[key],len(order)))
            return {**before,**after}
        for field in ('results','original_results'):
            new[field]=combine(old.get(field,()),new.get(field,()),key='id')
        for field in ('review_pages','registrations'):
            if field in old or field in new:new[field]=combine(old.get(field,{}),new.get(field,{}))
        for field in ('revision_review','glyph_review'):
            if field in old or field in new:
                untouched={k:v for k,v in old.get(field,{}).items() if k not in ids}
                new[field]=combine(untouched,new.get(field,{}))
        for field in ('dual_review','precision_review'):
            previous,fresh=old.get(field,{}),new.get(field,{})
            remaining={k:v for k,v in previous.get('items',{}).items() if k not in ids or k in protected}
            offered={k:v for k,v in fresh.get('items',{}).items() if k not in protected}
            if fresh or remaining:
                new[field]={**previous,**fresh,'items':{**remaining,**offered}}
    if preserve_teacher:
        from core.marks import valid_box
        byid = {q['id']: q for q in questions}
        old_by_id = {r['id']: r for r in old.get('results', ()) if r.get('id')}
        verdict_preserved = set()
        for index, row in enumerate(new['results']):
            qid = row.get('id')
            if ids is not None and qid not in ids:
                continue
            saved = old_by_id.get(qid)
            q = byid.get(qid, {})
            if saved and hand_checked(saved) and _valid_for_region(saved, 'verdict_region_version', q):
                verdict_preserved.add(qid)
                if ids is None and old.get('coordinate_space') == 'template':
                    new['results'][index] = deepcopy(saved)
                elif saved.get('verdict') in DECIDED:
                    old_v = row.get('verdict')
                    for key in ('verdict', 'is_blank', 'teacher_verdict', 'verdict_region_version', 'reason', 'score_ratio'):
                        row.pop(key, None)
                        if key in saved:
                            row[key] = deepcopy(saved[key])
                    if ids is None or (saved.get('teacher_transcription') and _valid_for_region(saved, 'transcription_region_version', q)):
                        for key in ('transcription', 'teacher_transcription', 'transcription_region_version'):
                            row.pop(key, None)
                            if key in saved:
                                row[key] = deepcopy(saved[key])
                    elif row.get('is_blank'):
                        row['transcription'] = ''
                    row.pop('auto_approved', None)
                    row.pop('model_request_failed', None)
                    row.pop('transcription_needs_verdict', None)
                    row['uncertain'] = False
                    if old.get('coordinate_space') == 'template':
                        reshape_mark_for_verdict(row, old_v, q, paper)
                    elif qid in byid:
                        place_mark(row, byid[qid], paper)
                    row['reviewed'] = bool(saved.get('reviewed') and not review_issue(row))

        for row in new['results']:
            qid = row.get('id')
            if (ids is not None and qid not in ids) or qid in verdict_preserved:
                continue
            saved = old_by_id.get(qid)
            q = byid.get(qid, {})
            if saved and saved.get('teacher_transcription') and _valid_for_region(saved, 'transcription_region_version', q):
                model_trans = row.get('transcription')
                model_blank = bool(row.get('is_blank'))
                row['transcription'] = deepcopy(saved.get('transcription', ''))
                row['teacher_transcription'] = True
                if 'transcription_region_version' in saved:
                    row['transcription_region_version'] = saved['transcription_region_version']
                reconcile_teacher_transcription(
                    row, q, paper, model_transcription=model_trans, model_is_blank=model_blank,
                )

        if old.get('coordinate_space') == 'template':
            for row in new['results']:
                qid = row.get('id')
                saved = old_by_id.get(qid)
                q = byid.get(qid, {})
                if (saved and saved.get('manual_mark') and valid_box(saved.get('mark_box'))
                        and _valid_for_region(saved, 'mark_region_version', q)
                        and bool(saved.get('is_blank')) == bool(row.get('is_blank'))):
                    row.update(
                        manual_mark=True,
                        mark_box=deepcopy(saved['mark_box']),
                        position_pending=False,
                        geometry_review=False,
                    )
                    if 'mark_region_version' in saved:
                        row['mark_region_version'] = saved['mark_region_version']
                    if saved.get('check_style'):
                        row['check_style'] = saved['check_style']
                    if saved.get('verdict') != row.get('verdict'):
                        row.pop('corner_target', None)
    new['auto_review_summary']['remaining']=sum(bool(review_issue(r)) for r in new['results'])
    return new


def replay_spelling(run,questions,targets,paper):
    from core.dual_review import _merge, reconcile_tie
    from core.marks import valid_box
    from core.spelling import spelling_spec, spelling_verdict

    byid={q['id']:q for q in questions}
    firsts={r['id']:r for r in run.get('original_results',())}
    audit=run.get('dual_review',{})
    review_model=(audit.get('reviewer') or {}).get('model')
    items=audit.get('items',{})
    ties=run.get('precision_review',{}).get('items',{})
    resolved=set()
    for index,row in enumerate(run['results']):
        key=row['id']
        if key not in targets or hand_checked(row) or row.get('teacher_transcription') or not review_issue(row) or row.get('revision_expert'):
            continue
        q=byid[key]
        spec=spelling_spec(q)
        saved=firsts.get(key)
        if not saved:continue
        if not spec:continue

        def with_partial(read):
            isolated=(valid_box(read.get('answer_bbox') or read.get('ink_bbox')) and
                      not read.get('geometry_review') and not read.get('position_pending'))
            verdict=spelling_verdict(q,read,spec,isolated)
            if verdict['verdict']=='partial':
                updated={**read,**verdict}
                place_mark(updated,q,paper)
                return updated
            return read

        item=items.get(key,{})
        first=with_partial(saved)
        second=item.get('second')
        if second is None and first.get('verdict')=='partial':
            result,state=first,'resolved'
        else:
            result,state=_merge(first,with_partial(second) if second else None,q,
                                recovery=item.get('recovery'),review_model=review_model,initial_model=run.get('model'))
        if review_issue(result) and (third:=ties.get(key,{}).get('third')):
            arbiter=(run.get('precision_review',{}).get('model') or {}).get('model')
            result,state=reconcile_tie(result,first,second,with_partial(third),q,
                                      arbiter_model=arbiter,initial_model=run.get('model'))
        if result.get('spacing_confirmed'):place_mark(result,q,paper)
        if state in ('resolved','agreed') and not review_issue(result):
            run['results'][index]=result
            resolved.add(key)
    if resolved and 'auto_review_summary' in run:
        run['auto_review_summary']['remaining']=sum(bool(review_issue(r)) for r in run['results'])
    return resolved


def replay_scores(run,questions,targets,paper):
    from core.dual_review import _merge
    from core.marks import valid_box
    if run.get('coordinate_space')!='template':return set()
    byid={q['id']:q for q in questions}
    items=run.get('dual_review',{}).get('items',{})
    done=set()
    for row in run['results']:
        key=row['id']
        entry=items.get(key,{})
        if (key not in targets or key not in byid or hand_checked(row) or row.get('teacher_transcription') or not review_issue(row)
            or any(row.get(k) for k in ('manual_mark','tf_status','glyph_expert','revision_expert','other_choice_box'))
            or key in run.get('precision_review',{}).get('items',{}) or entry.get('recovery')
            or not entry.get('first') or not entry.get('second')):continue
        result,state=_merge(entry['first'],entry['second'],byid[key])
        if not (result.get('score_basis') or result.get('spacing_confirmed')):continue
        place_mark(result,byid[key],paper)
        if review_issue(result) or not valid_box(result.get('mark_box')):continue
        for k in ('revision_state','revision','model_request_failed','rejected_read','final_answer_bbox',
                  'source_answer_bbox','answer_bbox','ink_bbox','position_pending','geometry_review','mapping_note','uncertain','note'):
            row.pop(k,None)
        row.update(result,reviewed=True)
        entry['state']=state
        done.add(key)
    if done and 'auto_review_summary' in run:
        run['auto_review_summary']['remaining']=sum(review_issue(r) for r in run['results'])
    return done
