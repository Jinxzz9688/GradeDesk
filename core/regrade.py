"""Select which sheets and answers to rebuild, and preserve teacher decisions."""
from copy import deepcopy

from core.layout import place_mark, review_issue
from core.marks import DECIDED


def hand_checked(row):
    return row.get('teacher_verdict') or row.get('reviewed')


def retry_ids(run, questions, mapping):
    expected={q['id'] for q in questions if q['page'] in mapping}
    actual={r['id']:r for r in run['results']}
    return (expected-actual.keys())|{k for k,r in actual.items() if k in expected and not hand_checked(r)
            and (review_issue(r) or r.get('model_request_failed') or r.get('auto_review')=='incomplete'
                 or (not (r.get('card_judge') or {}).get('accepted') and run.get('dual_review',{}).get('items',{}).get(k,{}).get('state')=='missing'))}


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
        locked=locked_choice_conflicts(old,questions)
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
    elif preserve_teacher:
        reviewed={r['id']:r for r in old.get('results',()) if hand_checked(r)}
        byid={q['id']:q for q in questions}
        for index,row in enumerate(new['results']):
            saved=reviewed.get(row['id'])
            if not saved:continue
            if old.get('coordinate_space')=='template':
                new['results'][index]=deepcopy(saved)
            elif saved.get('verdict') in DECIDED:
                # An older mark is in raw scan coordinates. Transfer the
                # decision and use only the newly aligned placement evidence.
                for key in ('verdict','transcription','is_blank','teacher_verdict','reason','score_ratio'):
                    row.pop(key,None)
                    if key in saved:row[key]=deepcopy(saved[key])
                row['uncertain']=False
                place_mark(row,byid[row['id']],paper)
                row['reviewed']=bool(saved.get('reviewed') and not review_issue(row))
    if preserve_teacher and old.get('coordinate_space')=='template':
        from core.marks import CHECK_VERDICTS, valid_box
        manual={r['id']:r for r in old.get('results',()) if r.get('manual_mark') and valid_box(r.get('mark_box'))}
        for row in new['results']:
            saved=manual.get(row['id'])
            if saved and (saved.get('verdict') in CHECK_VERDICTS)==(row.get('verdict') in CHECK_VERDICTS):
                row.update(manual_mark=True,mark_box=deepcopy(saved['mark_box']),
                           position_pending=False,geometry_review=False)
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
        if key not in targets or hand_checked(row) or not review_issue(row) or row.get('revision_expert'):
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
        if (key not in targets or key not in byid or hand_checked(row) or not review_issue(row)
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
