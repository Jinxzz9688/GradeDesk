"""Resume affected, unconfirmed rows of older runs."""
from core.auto_review import choice_in_place_agrees
from core.choices import has_choice_rubric, single_letter, choice_letters
from core.layout import review_issue
from core.marks import valid_box
from core.ownership import clean_choice_ink, separate_choice_ink
from core.revision_agent import _page_inputs, build_crop, fuse, parse_response
from core.spending import SpendingStop


def _open(row):
    return review_issue(row) and not any(row.get(k) for k in ('reviewed','teacher_verdict','manual_mark'))


def pending_upgrade_rows(run):
    if not run.get('registrations') or run.get('coordinate_space')!='template':
        return []
    from core.tf_reader import TF_READER_VERSION
    version=run.get('pipeline_version',0) or 0
    legacy=version==114
    updated=run.get('review_upgrade_checked',())
    return [r for r in run['results'] if _open(r)
            and ((r.get('tf_status')=='pending' and
                  (r.get('tf_reader_version',version)<TF_READER_VERSION or r.get('model_request_failed')))
                 or (legacy and r['id'] not in updated and (r.get('revision_state')=='in_place'
                     or (r.get('revision_expert')=='ambiguous'
                         and r.get('reason')=='改写专家读到了字母，但保留笔迹的位置仍不能确认'))))]


def replay_choice_row(run,row,q,peers,ink,scan,ref,floor,paper):
    """Re-evaluate saved A–D results without issuing another request."""
    key=row['id']
    if not _open(row) or not has_choice_rubric(q) or row.get('tf_status'):
        return row
    if row.get('revision_state')=='in_place':
        if (not row.get('other_choice_box') and single_letter(row.get('transcription')) in choice_letters(q)
            and clean_choice_ink(q,ink.get(key,row),scan,ref,peers,ink)
            and not separate_choice_ink(q,peers,scan,ref,ink)):
            first={**row,'choice_in_place_candidate':True}
            second=run.get('dual_review',{}).get('items',{}).get(key,{}).get('second')
            if choice_in_place_agrees(first,second,q):
                return {**row,**second,'revision_state':None,'revision':None,
                        'choice_in_place_candidate':False,'auto_review':'resolved','reviewed':False}
            return first
        return row
    saved=run.get('revision_review',{}).get(key,{}).get('response')
    if not saved:
        return row
    outside=separate_choice_ink(q,peers,scan,ref,ink) if valid_box(row.get('other_choice_box')) else None
    if valid_box(row.get('other_choice_box')) and not outside:
        return row
    try:
        crop=build_crop(scan,q,outside,row.get('ink_bbox') or row.get('all_ink_bbox'),None if outside else floor)
        accepted=fuse(row,q,peers,ink,scan,ref,crop,parse_response(saved),outside,paper)
    except ValueError:
        return row
    return accepted if not review_issue(accepted) else row


def resume_upgrade(config,run,questions,templates,submission,paper,record,progress,*,prepared=None,
                   reviewer=None,evidence_cache=None):
    todo=pending_upgrade_rows(run)
    if not todo:
        return run,0,0
    from core.pipeline import grade_template, review_read_floor
    from core.spending import init_request_runtime

    byid={q['id']:q for q in questions}
    tf_ids={r['id'] for r in todo if r.get('tf_status')=='pending'}
    choices=[r for r in todo if r['id'] not in tf_ids and r['id'] in byid]
    changes={};visited=set(run.get('review_upgrade_checked',()))
    before={r['id']:r for r in todo}
    if choices:
        pages=_page_inputs(run,questions,templates,prepared,config,{r['page'] for r in choices})
        bounds=review_read_floor(run)
        for row in choices:
            side=row['page'];key=row['id']
            if side not in pages:
                continue
            scan,ref,peers=pages[side]
            ink={r['id']:r for r in (run.get('original_results') or run['results']) if r['page']==side}
            ink.update((evidence_cache or {}).get(side,{}))
            changes[key]=replay_choice_row(run,row,byid[key],peers,ink,scan,ref,bounds.get(key),paper)
            visited.add(key)
    if tf_ids:
        progress(f'使用单题单图复读 {len(tf_ids)} 道待确认判断题')
        init_request_runtime(config)
        client={**config,'_tf_reviewer':reviewer} if reviewer else config
        try:
            result=grade_template(client,questions,templates,submission,paper,record,progress,
                                  only_ids=tf_ids,prepared=prepared,evidence_cache=evidence_cache)
            for row in result['results']:
                key=row['id']
                if key in tf_ids and not row.get('model_request_failed'):
                    changes[key]=row
                    visited.add(key)
        except SpendingStop:
            pass
    rows=[changes.get(r['id'],r) for r in run['results']]
    resolved=sum(review_issue(before[key]) and not review_issue(row) for key,row in changes.items())
    return {**run,'results':rows,'review_upgrade_checked':sorted(visited)},len(todo),resolved
