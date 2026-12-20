"""Milestone 2 workflow operations: Step 1 (setup), Step 2 (answers & layout), Step 3 (batches, pairing & grading)."""
import copy
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from pathlib import Path
import time
import uuid

from core.answers import confirm_rubric
from core.app_state import invalidate_print_jobs
from core.api_pool import batch_budget, concurrency, parse_keys
from core.auto_review import grade_with_review
from core.batching import (
    append_duplex_pdf,
    append_scan_pages,
    edit_pairing_page,
    latest_runs,
    pair_pages,
    pairing_columns,
)
from core.dual_review import validate_connection
from core.engine import ANSWER_PROMPT, load_pages, validate_questions
from core.equipment import paper_mm, photo_order, read_photos
from core.geometry import decode, encode, paper_ok
from core.grading_modes import MODE_LABELS, OFFICIAL, RELAY_URL, connections as mode_connections
from core.image_store import image_bytes
from core.layout import apply_manual_box, review_issue, seed_layout
from core.layout_approval import approve as approve_layout_signature, approved as layout_is_approved
from core.marks import DECIDED, valid_box
from core.project_store import project_id
from core.regrade import (
    merge_results,
    reconcile_teacher_transcription,
    replay_scores,
    replay_spelling,
    reshape_mark_for_verdict,
    retry_ids,
    select_work,
)
from core.review_cleanup import needs_saved_choice_check, recheck_saved_choices
from core.roster_matcher import PAIR_FIELDS, apply_roster_results, pairing_locked, read_headers, roster_entries, switch_class
from core.spending import SpendingStop, init_request_runtime, request_stopped
from core.teacher_layout import aligned_samples, detects_coloured_answers, is_teacher_page, validate_template_layout_before_batch


def _page_meta(page: dict, index: int) -> dict:
    return {
        'index': index,
        'name': page.get('name', f'第 {index + 1} 页'),
        'pdf_mm': page.get('pdf_mm'),
        'answer_key': bool(page.get('answer_key')),
        'answer_mode': page.get('answer_mode'),
        'paper_reference': bool(page.get('paper_reference')),
        'teacher_layout': page.get('teacher_layout'),
    }


def _checkpoint(session):
    return session.checkpoint()


def _same_project_target(session, target_project, target_gen: int, target_pid: str) -> bool:
    return session.same_project_target(target_project, target_gen, target_pid)


def _submit_project_task(session, tasks, kind: str, work):
    return tasks.submit(
        kind,
        work,
        on_start=session.register_project_task,
        on_finish=session.unregister_project_task,
    )


def _invalidate(session):
    session.project['revision'] = int(session.project.get('revision', 0)) + 1
    session.dirty = True


def _effective_region(q: dict):
    return (
        q.get('read_region'),
        q.get('write_box') or q.get('bbox'),
        q.get('choice_slot_box'),
        q.get('slot_box'),
        q.get('ink_row_y'),
    )


def _build_base_config(session):
    fields = session.model_profile['fields']
    try:
        timeout = max(30, int(fields.get('timeout_seconds') or 600))
    except (TypeError, ValueError):
        timeout = 600
    try:
        token_raw = str(fields.get('token_limit') or '').strip()
        token_stop = 5_000_000 if token_raw == '' else int(token_raw)
    except (TypeError, ValueError):
        raise ValueError('Token 预算上限必须为正整数。')
    if token_stop < 1:
        raise ValueError('Token 预算上限必须大于 0。')
    call_raw = str(fields.get('call_limit') or '自动').strip()
    auto_calls = call_raw in ('', '自动')
    try:
        max_calls = 500 if auto_calls else max(1, int(call_raw))
    except (TypeError, ValueError):
        max_calls = 500
        auto_calls = True
    par_raw = str(fields.get('parallel_limit') or '自动').strip()
    try:
        parallel_limit = 0 if par_raw in ('', '自动') else max(1, int(par_raw))
    except (TypeError, ValueError):
        parallel_limit = 0
    return {
        'provider': fields.get('provider', ''),
        'url': fields.get('url', ''),
        'model': fields.get('model', ''),
        'key': fields.get('key', ''),
        'stream': bool(fields.get('qwen_stream', True)),
        'timeout_seconds': timeout,
        'max_output_tokens': fields.get('max_output_tokens', '自动'),
        'max_calls': max_calls,
        '_auto_max_calls': auto_calls,
        'token_stop': token_stop,
        'parallel_limit': parallel_limit,
        '_meter': {'calls': 0, 'tokens': 0},
    }


def _build_grade_connections(session, mode: str):
    fields = session.model_profile['fields']
    base = _build_base_config(session)
    if fields.get('legacy_grade'):
        validate_connection(base, '主批改模型')
        reviewer = None
        scope = 'issues'
        if fields.get('dual_enabled'):
            reviewer = {
                'provider': fields.get('rev_provider', ''),
                'url': fields.get('rev_url', ''),
                'model': fields.get('rev_model', ''),
                'key': fields.get('rev_key', ''),
                'stream': bool(fields.get('rev_stream', True)),
                'timeout_seconds': min(90, base['timeout_seconds']),
            }
            validate_connection(reviewer, '复核模型')
        return init_request_runtime(base), reviewer, scope
    official = fields.get('mode_connection') == OFFICIAL
    return mode_connections(
        base,
        str(fields.get('mode_flash_key', '')),
        str(fields.get('mode_relay_url', RELAY_URL)),
        str(fields.get('mode_relay_key', '')),
        mode,
        official=official,
    )


def _answer_config(session):
    fields = session.model_profile['fields']
    base = _build_base_config(session)
    if not fields.get('legacy_grade') and fields.get('mode_flash_key', '').strip():
        from core.grading_modes import FLASH_URL
        return {
            **base,
            'provider': 'Qwen（百炼官方）',
            'url': FLASH_URL,
            'model': 'qwen3.7-plus',
            'key': fields['mode_flash_key'],
            'stream': False,
        }
    return base


# ───────────────────────── Step 1: Setup & Analyze ─────────────────────────


def get_setup_state(session):
    with session._lock:
        settings = session.project.setdefault('settings', {})
        blank = session.project.get('blank', [])
        context = session.project.get('context', [])
        return {
            'card_mode': bool(session.project.get('card_mode')),
            'blank': [_page_meta(p, i) for i, p in enumerate(blank)],
            'context': [_page_meta(p, i) for i, p in enumerate(context)],
            'teacher_answers': bool(session.project.get('teacher_answer_source', False)),
            'instructions': str(session.project.get('teacher_instructions', '')),
            'notes': str(session.project.get('notes', '')),
            'paper': settings.get('paper') or session.equipment['paper'],
            'has_questions': bool(session.project.get('questions')),
            'has_submissions': bool(session.project.get('submissions')),
        }


def import_setup_files(session, *, kind: str, paths: list[str], teacher_reference: bool = False,
                       physical: bool = False, answer_key: bool = False, scan=False, duplex=False):
    from server.session import ProjectConflictError
    if kind not in ('blank', 'context'):
        raise ValueError('不支持的导入类型。')
    if not paths and not scan:
        raise ValueError('请至少选择一个文件。')
    with session.project_operation() as (target_project, target_gen, target_pid, op_token):
        with session._lock:
            if kind == 'blank':
                session._ensure_no_active_project_task('替换试卷模板', exclude=op_token)
            paper = session.project.setdefault('settings', {}).get('paper') or session.equipment['paper']
        pages = capture(session,paper,duplex) if scan else []
        for raw in ([] if scan else paths):
            target = Path(raw).expanduser()
            if not target.is_file():
                raise FileNotFoundError(f'找不到文件：{target}')
            pages.extend(load_pages(str(target)))
        if not pages:
            raise ValueError('所选文件中没有可导入的页面。')
        seeded=[]
        if kind=='blank' and target_project.get('card_mode'):
            from core.card_layout import detect_card_questions
            seeded=detect_card_questions(pages,use_ocr=True,read_teacher_fills=teacher_reference)
        if physical and kind == 'blank':
            from core.reference_pair import mark_blank_reference
            for page in pages:
                mark_blank_reference(page, paper)
        if answer_key and kind == 'context':
            for page in pages:
                page['answer_key'] = True
                page['teacher_demo']=bool(scan)
        with session._lock:
            if not _same_project_target(session, target_project, target_gen, target_pid):
                raise ProjectConflictError('项目已切换，试卷导入结果未写入当前项目。')
            if kind == 'blank':
                session._ensure_no_active_project_task('替换试卷模板', exclude=op_token)
                session.project_generation += 1
                session.project['blank'] = pages
                session.project['questions'] = seed_layout(seeded) if seeded else []
                session.project['submissions'] = []
                session.project['runs'] = []
                session.project['batches'] = []
                session.project.pop('pending_scan', None)
                session.project.pop('project_id', None)
                session.project.pop('teacher_layout_approval', None)
                session.project['teacher_answer_source'] = bool(teacher_reference)
                _invalidate(session)
            else:
                session.project.setdefault('context', []).extend(pages)
            _checkpoint(session)
            return {'setup': get_setup_state(session), 'state': session.state_summary()}


def delete_setup_page(session, kind: str, index: int):
    if kind not in ('blank', 'context'):
        raise ValueError('不支持的页面类型。')
    with session._lock:
        pages = session.project.get(kind, [])
        if not (0 <= index < len(pages)):
            raise FileNotFoundError('找不到对应页码。')
        pages.pop(index)
        if kind == 'blank':
            session.project.pop('teacher_layout_approval', None)
            _invalidate(session)
        _checkpoint(session)
        return {'setup': get_setup_state(session), 'state': session.state_summary()}


def rotate_setup_page(session, kind: str, index: int):
    if kind not in ('blank', 'context'):
        raise ValueError('不支持的页面类型。')
    with session._lock:
        pages = session.project.get(kind, [])
        if not (0 <= index < len(pages)):
            raise FileNotFoundError('找不到对应页码。')
        old = pages[index]
        rotated = dict(encode(decode(old)[::-1, ::-1].copy(), old.get('name', f'第 {index + 1} 页')))
        for keep in ('pdf_mm', 'answer_key', 'answer_mode', 'paper_reference'):
            if keep in old:
                rotated[keep] = old[keep]
        pages[index] = rotated
        if kind == 'blank':
            session.project.pop('teacher_layout_approval', None)
            _invalidate(session)
        _checkpoint(session)
        return {'setup': get_setup_state(session), 'state': session.state_summary()}


def update_setup_options(session, *, teacher_answers: bool | None = None,
                         instructions: str | None = None, paper=None, card_mode=None, pasted=None):
    with session._lock:
        if card_mode is not None or pasted is not None:
            session._ensure_no_active_project_task('设置题型')
            if session.project.get('runs'):raise ValueError('已有批改结果，请另建作业后修改模式或答案。')
            if card_mode is not None:session.project['card_mode']=bool(card_mode)
            if pasted is not None:
                from core.card_layout import parse_pasted_answers
                qs=copy.deepcopy(session.project['questions'])
                if not parse_pasted_answers(pasted,qs):raise ValueError('未匹配到题号，请检查答案。')
                session.project['questions']=qs
                _invalidate(session)
        if teacher_answers is not None:
            session.project['teacher_answer_source'] = bool(teacher_answers)
        if instructions is not None:
            session.project['teacher_instructions'] = str(instructions)
        if paper is not None:
            size = paper_mm(f'{paper[0]}x{paper[1]}') if isinstance(paper, (list, tuple)) and len(paper) == 2 else paper_mm(str(paper))
            session.project.setdefault('settings', {})['paper'] = size
        _checkpoint(session)
        return {'setup': get_setup_state(session), 'state': session.state_summary()}


def start_analyze_task(session, tasks, *, instructions: str | None = None, teacher_answers: bool | None = None):
    with session._lock:
        if not session.project.get('blank'):
            raise ValueError('请先导入空白试卷或教师参考卷。')
        if instructions is not None:
            session.project['teacher_instructions'] = str(instructions)
        if teacher_answers is not None:
            session.project['teacher_answer_source'] = bool(teacher_answers)
        config = _answer_config(session)
        validate_connection(config, '试题识别模型')
        pages = copy.deepcopy(session.project['blank'])
        context_pages = copy.deepcopy(session.project.get('context', []))
        teacher = bool(session.project.get('teacher_answer_source', False))
        note_text = str(session.project.get('teacher_instructions', '')).strip()
        project_snapshot = {**session.project, 'blank': pages}
        target_project = session.project
        target_gen = session.project_generation
        target_pid = project_id(session.project)
        flash_key = str(session.model_profile['fields'].get('mode_flash_key', '')).strip() or None

    def work(report, cancel):
        from core.pdf_reference import apply_native_pages
        from core.reference_pair import STUDENT_REFERENCE, answer_source_pages, map_answer_geometry
        from core.table_slots import split_comparison_rows
        from core.vision_layout import ENDPOINT, generate, primary_layout

        n = len(pages)
        mode = pages[0].get('answer_mode')
        use_teacher = teacher
        if mode or any(x.get('reference_kind') == STUDENT_REFERENCE for x in pages):
            use_teacher = False
        elif not use_teacher:
            use_teacher = detects_coloured_answers(pages)

        source = answer_source_pages(pages)
        for i, pg in enumerate(source, 1):
            pg['tag'] = f'空白卷第{i}页'
        for i, pg in enumerate(context_pages, 1):
            pg['tag'] = f'电子参考答案{i}（仅供匹配）' if pg.get('answer_key') else f'补充资料{i}（不是题目）'
            source.append(pg)

        prompt = ANSWER_PROMPT + '\n教师要求：' + note_text
        if use_teacher:
            prompt += (
                '\n最高优先级任务：这些试题已由教师填写答案。逐题忠实提取教师填写/勾选/连线的答案，严禁自行解题替换。'
                '空白或辨认不清则answer为空且needs_context=true，说明原因。rubric记录可执行评分规则，不写“待确认”。'
            )

        card=project_snapshot.get('card_mode')
        if card:
            from core.omr import GUIDE
            prompt+='\n'+GUIDE+' 只按空白卡题号顺序提取答案。'
        layout_key = flash_key
        if not layout_key and config.get('url', '').rstrip('/').removesuffix('/chat/completions') == ENDPOINT:
            layout_key = config.get('key')

        records = []
        report('正在发送试卷给模型识别题目与参考答案…', 0.15)
        obj = generate(config, layout_key, prompt, source, n, records.append, lambda msg: report(msg, 0.45))
        if cancel.is_set():
            return None
        work_data = obj.pop('_vision_work', None)
        report('正在映射题目坐标与书写框…', 0.72)
        obj['questions'] = map_answer_geometry(obj['questions'], pages)
        if not use_teacher:
            obj['questions'] = apply_native_pages(obj['questions'], pages)
            obj['questions'], _ = split_comparison_rows(obj['questions'], pages[:n], lambda msg: report(msg, 0.8))
        obj['questions'], obj['layout_report'], summary = primary_layout(
            obj['questions'], pages, work_data, lambda msg: report(msg, 0.9),
            use_teacher, aligned_samples(project_snapshot) if use_teacher else None,
        )
        if card:
            from core.card_layout import merge_answers,locate,check_key
            from core.geometry import decode
            if project_snapshot.get('questions'):
                obj['questions']=merge_answers(copy.deepcopy(project_snapshot['questions']),obj['questions'])
            keys=[pg for pg in context_pages if pg.get('teacher_demo')]
            for side,pg in enumerate(pages,1):
                items=[q for q in obj['questions'] if q['page']==side]
                if not project_snapshot.get('questions'):locate(decode(pg),items)
                if len(keys)==n:check_key(decode(keys[side-1]),items,external=True)
                elif use_teacher:check_key(decode(pg),items)
        if summary:
            obj['notes'] = (obj.get('notes') or '') + '\n' + summary

        with session._lock:
            if not _same_project_target(session, target_project, target_gen, target_pid):
                cancel.set()
                return {'discarded': True, 'reason': '项目已切换，旧识别结果未写入当前项目。'}
            session.project.setdefault('records', []).extend(records)
            session.project.setdefault('drafts', []).append({'model': config['model'], 'data': copy.deepcopy(obj)})
            session.project['auto_layout_report'] = obj.get('layout_report', [])
            session.project['questions'] = seed_layout(obj['questions'])
            session.project['notes'] = obj.get('notes', '')
            session.project['teacher_answer_source'] = use_teacher
            for target, prepared in zip(session.project['blank'], pages):
                if prepared.get('native_fields'):
                    target['native_fields'] = prepared['native_fields']
                if prepared.get('local_ocr') is not None:
                    target['local_ocr'] = prepared['local_ocr']
                if use_teacher:
                    target.pop('paper_reference', None)
                    target.update({k: prepared[k] for k in ('teacher_layout', 'clean_reference') if k in prepared})
                    target['report_teacher_sheet'] = True
                elif not target.get('paper_reference') and not target.get('report_teacher_sheet'):
                    target['clean_reference'] = {k: v for k, v in target.items() if k != 'clean_reference'}
            session.project.pop('teacher_layout_approval', None)
            _invalidate(session)
            _checkpoint(session)
            return {'question_count': len(session.project['questions'])}

    return _submit_project_task(session, tasks, 'analyze', work)


# ───────────────────────── Step 2: Questions & Layout ─────────────────────────


def get_questions_state(session):
    with session._lock:
        qs = session.project.get('questions', [])
        blank = session.project.get('blank', [])
        issues_raw = validate_template_layout_before_batch(session.project, blank, qs) if qs and blank else []
        issues = [{'label': label, 'reasons': list(reasons)} for label, reasons in issues_raw]
        return {
            'items': copy.deepcopy(qs),
            'blank_count': len(blank),
            'layout_approved': layout_is_approved(session.project, qs) if qs and blank else False,
            'layout_issues': issues,
            'notes': str(session.project.get('notes', '')),
            'confirmed_count': sum(1 for q in qs if q.get('confirmed')),
        }


def add_question(session, payload: dict):
    with session._lock:
        blank_count = len(session.project.get('blank', []))
        if blank_count == 0:
            raise ValueError('请先在第 1 步导入空白试卷。')
        qs = session.project.setdefault('questions', [])
        qid = str(payload.get('id') or f'新增题{len(qs) + 1}').strip()
        if any(x['id'] == qid for x in qs):
            raise ValueError(f'题号 ID「{qid}」已存在。')
        item = {
            'id': qid,
            'group': str(payload.get('group', '')).strip(),
            'page': int(payload.get('page', 1)),
            'label': str(payload.get('label', qid)).strip() or qid,
            'type': str(payload.get('type', '')).strip(),
            'prompt': str(payload.get('prompt', '')).strip(),
            'answer': str(payload.get('answer', '')).strip(),
            'rubric': str(payload.get('rubric', '')).strip(),
            'bbox': payload.get('bbox') if valid_box(payload.get('bbox')) else [0.1, 0.1, 0.9, 0.2],
            'write_box': payload.get('write_box') if valid_box(payload.get('write_box')) else [0.12, 0.12, 0.85, 0.19],
            'mark_x': 0.94,
            'mark_y': 0.15,
            'needs_context': bool(payload.get('needs_context', False)),
            'confirmed': False,
        }
        if valid_box(payload.get('number_bbox')):
            item['number_bbox'] = payload['number_bbox']
        validate_questions({'questions': [item]}, blank_count)
        if payload.get('confirm'):
            if item['needs_context'] or not item['answer'] or not item['rubric']:
                raise ValueError('请补全参考答案与评分规则后再确认此题。')
            confirm_rubric(item)
        qs.append(item)
        seed_layout(qs)
        session.project.pop('teacher_layout_approval', None)
        _invalidate(session)
        _checkpoint(session)
        return {'questions': get_questions_state(session), 'state': session.state_summary()}


def update_question(session, question_id: str, payload: dict):
    with session._lock:
        qs = session.project.get('questions', [])
        target = next((q for q in qs if q['id'] == question_id), None)
        if target is None:
            raise FileNotFoundError(f'找不到题目：{question_id}')
        blank_count = len(session.project.get('blank', []))
        updated = copy.deepcopy(target)
        content_changed = False
        for text_field in ('group', 'label', 'type', 'prompt', 'answer', 'rubric', 'context_note'):
            if text_field in payload:
                val = str(payload[text_field]).strip()
                if updated.get(text_field, '') != val:
                    updated[text_field] = val
                    if text_field in ('prompt', 'answer', 'rubric', 'type'):
                        content_changed = True
        if 'page' in payload:
            new_page = int(payload['page'])
            if updated.get('page') != new_page:
                updated['page'] = new_page
                content_changed = True
        if 'needs_context' in payload:
            new_missing = bool(payload['needs_context'])
            if bool(updated.get('needs_context', False)) != new_missing:
                updated['needs_context'] = new_missing
                content_changed = True
        geometry_changed = False
        region_changed = False
        keep_read_region = 'read_region' in payload and payload['read_region'] is not None
        for box_field in ('write_box', 'number_bbox', 'bbox', 'read_region'):
            if box_field in payload:
                val = payload[box_field]
                if val is None:
                    if box_field in updated:
                        apply_manual_box(updated, box_field, None, keep_read_region=keep_read_region)
                        geometry_changed = True
                        if box_field in ('write_box', 'read_region'):
                            region_changed = True
                elif valid_box(val):
                    rounded = [round(float(x), 5) for x in val]
                    if updated.get(box_field) != rounded:
                        if box_field == 'read_region':
                            updated['read_region'] = rounded
                        else:
                            apply_manual_box(updated, box_field, rounded, keep_read_region=keep_read_region)
                        geometry_changed = True
                        if box_field in ('write_box', 'read_region'):
                            region_changed = True
                else:
                    raise ValueError(f'坐标框 {box_field} 格式无效。')
        if blank_count:
            validate_questions({'questions': [updated]}, blank_count)
        if _effective_region(target) != _effective_region(updated):
            region_changed = True
        if payload.get('confirm') is True:
            if updated.get('needs_context') or not updated.get('answer', '').strip() or not updated.get('rubric', '').strip():
                raise ValueError('请补全参考答案与评分规则并取消“缺少资料”后再确认。')
            before_rubric = updated.get('rubric', '')
            confirm_rubric(updated)
            if updated.get('rubric', '') != before_rubric:
                content_changed = True
        elif payload.get('confirm') is False:
            updated['confirmed'] = False
        changed = updated != target
        if not changed:
            return {'questions': get_questions_state(session), 'state': session.state_summary()}
        if region_changed and not content_changed:
            updated['region_version'] = int(updated.get('region_version', 0)) + 1
        target.clear()
        target.update(updated)
        seed_layout(qs)
        if geometry_changed:
            session.project.pop('teacher_layout_approval', None)
        if content_changed:
            _invalidate(session)
        elif region_changed:
            rev = session.project.get('revision', 0)
            affected_batches = set()
            for run in session.project.get('runs', ()):
                if run.get('comparison_only') or run.get('revision') != rev:
                    continue
                for row in run.get('results', ()):
                    if row.get('id') == question_id:
                        row['region_stale'] = True
                        row['reviewed'] = False
                        row.pop('auto_approved', None)
                        sub_idx = run.get('submission')
                        subs = session.project.get('submissions', ())
                        if isinstance(sub_idx, int) and 0 <= sub_idx < len(subs):
                            bid = subs[sub_idx].get('batch_id')
                            if bid:
                                affected_batches.add(bid)
            if affected_batches:
                invalidate_print_jobs(
                    session.project,
                    faces={int(updated.get('page', 1))},
                    batch_ids=affected_batches,
                    reason='题框已调整，需重批并重新打印',
                )
            session.dirty = True
        _checkpoint(session)
        return {'questions': get_questions_state(session), 'state': session.state_summary()}


def delete_question(session, question_id: str):
    with session._lock:
        qs = session.project.get('questions', [])
        before = len(qs)
        session.project['questions'] = [q for q in qs if q['id'] != question_id]
        if len(session.project['questions']) == before:
            raise FileNotFoundError(f'找不到题目：{question_id}')
        session.project.pop('teacher_layout_approval', None)
        _invalidate(session)
        _checkpoint(session)
        return {'questions': get_questions_state(session), 'state': session.state_summary()}


def bulk_confirm_questions(session, *, override_ids: list[str] | None = None):
    with session._lock:
        qs = session.project.get('questions', [])
        confirmed = 0
        skipped = 0
        changed = False
        content_changed = False
        if override_ids is not None:
            id_set = set(override_ids)
            for q in qs:
                if q['id'] not in id_set:
                    continue
                if q.get('answer', '').strip() and q.get('rubric', '').strip():
                    before = (bool(q.get('confirmed')), bool(q.get('needs_context')), q.get('rubric', ''))
                    if q.get('needs_context'):
                        q['teacher_override_note'] = q.get('context_note', '')
                        q['needs_context'] = False
                        content_changed = True
                    confirm_rubric(q)
                    after = (bool(q.get('confirmed')), bool(q.get('needs_context')), q.get('rubric', ''))
                    if after != before:
                        changed = True
                        if after[2] != before[2]:
                            content_changed = True
                    confirmed += 1
                else:
                    skipped += 1
        else:
            for q in qs:
                if not q.get('needs_context') and q.get('answer', '').strip() and q.get('rubric', '').strip():
                    before = (bool(q.get('confirmed')), q.get('rubric', ''))
                    confirm_rubric(q)
                    after = (bool(q.get('confirmed')), q.get('rubric', ''))
                    if after != before:
                        changed = True
                        if after[1] != before[1]:
                            content_changed = True
                    confirmed += 1
                else:
                    skipped += 1
        if content_changed:
            _invalidate(session)
        if changed or content_changed:
            _checkpoint(session)
        return {
            'confirmed': confirmed,
            'skipped': skipped,
            'questions': get_questions_state(session),
            'state': session.state_summary(),
        }


def approve_question_layout(session):
    with session._lock:
        approve_layout_signature(session.project)
        _checkpoint(session)
        return {'questions': get_questions_state(session), 'state': session.state_summary()}


# ───────────────────────── Step 3: Batches, Pairing & Grading ─────────────────────────


def _pending_snapshot(session):
    blank_count = len(session.project.get('blank', []))
    duplex = blank_count == 2
    pending = session.project.get('pending_scan')
    if not pending:
        return {
            'active': False,
            'duplex': duplex,
            'name': '批次' + time.strftime('%m%d_%H%M'),
            'class_id': session.local_preferences.working_class_id() or '',
            'reverse': False,
            'rows': [],
            'front_count': 0,
            'back_count': 0,
        }
    fronts_col, backs_col = pairing_columns(
        pending.get('fronts', []),
        pending.get('backs', []) if duplex else [],
        bool(pending.get('reverse', False)),
    )
    rows = []
    for i, (f, b) in enumerate(zip(fronts_col, backs_col)):
        rows.append({
            'sheet_no': i + 1,
            'front': {'name': f['name']} if f is not None else None,
            'back': {'name': b['name']} if (duplex and b is not None) else None,
        })
    return {
        'active': True,
        'duplex': duplex,
        'name': pending.get('name', '批次' + time.strftime('%m%d_%H%M')),
        'class_id': pending.get('class_id', ''),
        'reverse': bool(pending.get('reverse', False)),
        'rows': rows,
        'front_count': sum(p is not None for p in fronts_col),
        'back_count': sum(p is not None for p in backs_col) if duplex else 0,
    }


def get_batches_state(session):
    with session._lock:
        batches = session.project.get('batches', [])
        submissions = session.project.get('submissions', [])
        runs = session.project.get('runs', [])
        run_index_map = {id(r): idx for idx, r in enumerate(runs)}
        batch_rows = []
        for batch in batches:
            bid = batch['id']
            latest = latest_runs(session.project, bid)
            subs = []
            sheet_no = 0
            for idx, sub in enumerate(submissions):
                if sub.get('batch_id') != bid:
                    continue
                sheet_no += 1
                run = latest.get(idx)
                results = run.get('results', []) if run else []
                issues = sum(1 for r in results if review_issue(r))
                correct = sum(1 for r in results if r.get('verdict') == 'correct')
                subs.append({
                    'index': idx,
                    'sheet_no': sheet_no,
                    'name': sub.get('name', f'原纸 {sheet_no:03d}'),
                    'page_count': len(sub.get('pages', [])),
                    'mapping': list(sub.get('mapping', [])),
                    'excluded': bool(sub.get('excluded', False)),
                    'student_id': sub.get('student_id') or '',
                    'student_name': sub.get('student_name') or '',
                    'student_match_status': sub.get('student_match_status') or '',
                    'student_binding_locked': bool(sub.get('student_binding_locked', False)),
                    'graded': bool(run and results),
                    'run_index': run_index_map.get(id(run)) if run else None,
                    'issue_count': issues,
                    'correct_count': correct,
                    'total_count': len(results),
                })
            batch_rows.append({
                'id': bid,
                'name': batch.get('name', '未命名批次'),
                'duplex': bool(batch.get('duplex', False)),
                'reverse_scan': bool(batch.get('reverse_scan', False)),
                'classroom': batch.get('classroom'),
                'absent_student_ids': list(batch.get('absent_student_ids', [])),
                'submissions': subs,
            })
        return {
            'blank_count': len(session.project.get('blank', [])),
            'questions_ready': bool(session.project.get('questions')) and all(q.get('confirmed') for q in session.project.get('questions', [])),
            'layout_approved': layout_is_approved(session.project, session.project.get('questions', [])) if session.project.get('questions') and session.project.get('blank') else False,
            'pending': _pending_snapshot(session),
            'batches': batch_rows,
        }


def save_template(session,path):
    from core.project_store import new_project,write_project
    if not path or not path.endswith('.gradedesk.json') or Path(path).exists():
        raise ValueError('请使用新的 .gradedesk.json 文件名。')
    with session._lock:
        if not session.project.get('card_mode') or not layout_is_approved(session.project):
            raise ValueError('请先在第 2 步确认题框。')
        if session.project.get('teacher_answer_source'):raise ValueError('请使用空白卡保存模板。')
        data=new_project()
        for k in ('blank','questions','teacher_layout_approval','card_mode','subject'):
            if k in session.project:data[k]=copy.deepcopy(session.project[k])
        data['settings']={'paper':session.project.get('settings',{}).get('paper') or session.equipment['paper']}
        data['card_template']=True
        for q in data['questions']:
            q.update(answer='',confirmed=False,needs_context=True)
            for k in ('accepted_answers','rubric','context_note','teacher_fill_levels'):q.pop(k,None)
        write_project(path,data)
    return {'ok':True}

def capture(session,paper,duplex):
    import threading
    from core.workflow import Workflow
    from core.hanvon_webscan import PROFILE
    with session._lock:
        if getattr(session,'scan_stop',None):raise ValueError('扫描仪正忙。')
        event=session.scan_stop=threading.Event()
        settings=dict(session.local_preferences.devices)
        if not settings.get('scanner_profile'):settings['scanner_profile']=PROFILE
    try:
        return Workflow._capture(settings,paper,lambda msg:setattr(session,'scan_message',msg),duplex,event)
    finally:
        with session._lock:session.scan_stop=None

def import_pending_pages(session, *, side: str, paths: list[str], is_photos: bool = False,scan=False):
    from server.session import ProjectConflictError
    if side not in ('fronts', 'backs', 'duplex'):
        raise ValueError('不支持的导入面参数。')
    if not paths and not scan:
        raise ValueError('请至少选择一个文件。')
    with session.project_operation() as (target_project, target_gen, target_pid, _op_token):
        with session._lock:
            blank_count = len(session.project.get('blank', []))
            if blank_count<1:
                raise ValueError('批次向导支持 1 页（单面）或 2 页（双面）试题模板，请先在第 1 步导入试卷。')
            if side in ('backs', 'duplex') and blank_count != 2:
                raise ValueError('当前试题模板为单面（1 页），无需导入背面。')
            paper = session.project.setdefault('settings', {}).get('paper') or session.equipment['paper']
        if scan:
            pages=capture(session,paper,side=='duplex')
        elif is_photos:
            ordered = photo_order(paths)
            pages = read_photos(ordered, paper)
        else:
            pages = []
            for raw in paths:
                target = Path(raw).expanduser()
                if not target.is_file():
                    raise FileNotFoundError(f'找不到文件：{target}')
                pages.extend(load_pages(str(target)))
        if not pages:
            raise ValueError('所选文件中没有可导入的页面。')

        with session._lock:
            if not _same_project_target(session, target_project, target_gen, target_pid):
                raise ProjectConflictError('项目已切换，学生卷导入结果未写入当前项目。')
            if blank_count>2:
                from core.long_work import split_books
                batch,subs=split_books([('整册',pages)],list(range(1,blank_count+1)),blank_count,'多页作业 '+time.strftime('%m%d_%H%M'))
                session.project['batches'].append(batch)
                session.project['submissions'].extend(subs)
                _checkpoint(session)
                return {'batches': get_batches_state(session),'state': session.state_summary()}
            pending = session.project.setdefault(
                'pending_scan',
                {
                    'fronts': [],
                    'backs': [],
                    'reverse': False,
                    'name': '批次' + time.strftime('%m%d_%H%M'),
                    'class_id': session.local_preferences.working_class_id() or '',
                },
            )
            if side == 'duplex':
                append_duplex_pdf(pending, pages)
            else:
                append_scan_pages(pending[side], pages)
            _checkpoint(session)
        return {'batches': get_batches_state(session), 'state': session.state_summary()}


def update_pending_options(session, *, name: str | None = None, class_id: str | None = None, reverse: bool | None = None):
    with session._lock:
        pending = session.project.setdefault(
            'pending_scan',
            {
                'fronts': [],
                'backs': [],
                'reverse': False,
                'name': '批次' + time.strftime('%m%d_%H%M'),
                'class_id': session.local_preferences.working_class_id() or '',
            },
        )
        if name is not None:
            pending['name'] = str(name).strip() or pending.get('name', '批次')
        if class_id is not None:
            pending['class_id'] = str(class_id)
        if reverse is not None:
            pending['reverse'] = bool(reverse)
        _checkpoint(session)
        return {'batches': get_batches_state(session), 'state': session.state_summary()}


def edit_pending_item(session, *, side: str, row: int, action: str, target_row: int | None = None):
    if side not in ('fronts', 'backs'):
        raise ValueError('无效的扫描面。')
    with session._lock:
        pending = session.project.get('pending_scan')
        if not pending:
            raise ValueError('当前没有待配对的扫描草稿。')
        duplex = len(session.project.get('blank', [])) == 2
        cols = pairing_columns(pending.get('fronts', []), pending.get('backs', []) if duplex else [], bool(pending.get('reverse', False)))
        column = cols[1 if side == 'backs' else 0]
        if not (0 <= row < len(column)) or column[row] is None:
            raise ValueError('所选位置没有页面。')
        if action == 'remove':
            edit_pairing_page(pending, side, row)
        elif action == 'rotate':
            old = column[row]
            rotated = dict(encode(decode(old)[::-1, ::-1].copy(), old['name']), pdf_mm=old.get('pdf_mm'))
            edit_pairing_page(pending, side, row, replacement=rotated)
        elif action == 'move' and target_row is not None:
            if not (0 <= target_row < len(column)):
                raise ValueError('目标行超出范围。')
            edit_pairing_page(pending, side, row, target=target_row)
        else:
            raise ValueError('不支持的编辑操作。')
        _checkpoint(session)
        return {'batches': get_batches_state(session), 'state': session.state_summary()}


def clear_pending_scan(session):
    with session._lock:
        session.project.pop('pending_scan', None)
        _checkpoint(session)
        return {'batches': get_batches_state(session), 'state': session.state_summary()}


def commit_pending_batch(session, *, name: str | None = None, class_id: str | None = None):
    with session._lock:
        pending = session.project.get('pending_scan')
        if not pending:
            raise ValueError('当前没有待提交的学生卷。')
        duplex = len(session.project.get('blank', [])) == 2
        batch_name = (name or pending.get('name') or ('批次' + time.strftime('%m%d_%H%M'))).strip()
        cid = class_id if class_id is not None else pending.get('class_id', '')
        classroom = None
        if cid:
            classroom = next((c for c in session.class_register.list(include_archived=False) if c['id'] == cid), None)
            if classroom is None:
                raise ValueError('所选班级不存在或已归档，请重新选择班级。')
        subs = pair_pages(pending.get('fronts', []), pending.get('backs', []) if duplex else None, bool(pending.get('reverse', False)))
        paper = session.project.setdefault('settings', {}).get('paper') or session.equipment['paper']
        ratio_warning = any(not paper_ok(p, paper) for s in subs for p in s['pages'])
        bid = uuid.uuid4().hex
        for s in subs:
            s.update(batch_id=bid, name=batch_name + ' / ' + s['name'], paper_confirmed=True)
        batch = {
            'id': bid,
            'name': batch_name,
            'reverse_scan': bool(pending.get('reverse', False)),
            'count': len(subs),
            'duplex': duplex,
        }
        if classroom:
            batch['classroom'] = {'id': classroom['id'], 'name': classroom['name']}
        session.project.setdefault('submissions', []).extend(subs)
        session.project.setdefault('batches', []).append(batch)
        session.project.pop('pending_scan', None)
        _checkpoint(session)
        return {
            'batch_id': bid,
            'count': len(subs),
            'ratio_warning': ratio_warning,
            'batches': get_batches_state(session),
            'state': session.state_summary(),
        }


def set_batch_classroom(session, batch_id: str, class_id: str):
    with session._lock:
        batch = next((b for b in session.project.get('batches', []) if b['id'] == batch_id), None)
        if batch is None:
            raise FileNotFoundError('找不到对应批次。')
        selected = None
        if class_id:
            selected = next((c for c in session.class_register.list(include_archived=False) if c['id'] == class_id), None)
            if selected is None:
                raise ValueError('找不到所选班级或该班级已归档。')
        restored, rollback = switch_class(session.project, batch, selected)
        try:
            _checkpoint(session)
        except OSError:
            rollback()
            raise
        return {'restored': restored, 'batches': get_batches_state(session), 'state': session.state_summary()}


def toggle_submission_excluded(session, batch_id: str, sub_index: int, excluded: bool):
    with session._lock:
        subs = session.project.get('submissions', [])
        if not (0 <= sub_index < len(subs)) or subs[sub_index].get('batch_id') != batch_id:
            raise FileNotFoundError('找不到对应学生作业。')
        subs[sub_index]['excluded'] = bool(excluded)
        _checkpoint(session)
        return {'batches': get_batches_state(session), 'state': session.state_summary()}


def save_batch_pairing(session, batch_id: str, *, assignments: dict[str, str], absent_student_ids: list[str]):
    with session._lock:
        batch = next((b for b in session.project.get('batches', []) if b['id'] == batch_id), None)
        if batch is None:
            raise FileNotFoundError('找不到对应批次。')
        room_ref = batch.get('classroom')
        if not room_ref:
            raise ValueError('请先为本批次关联班级。')
        classroom = next((c for c in session.class_register.list(include_archived=True) if c['id'] == room_ref['id']), None)
        if classroom is None:
            raise ValueError('本机找不到该班级的花名册。')
        students = {s['id']: s for s in classroom['students']}
        entries = [(i, s) for i, s in enumerate(session.project.get('submissions', []))
                   if s.get('batch_id') == batch_id and not s.get('excluded')]
        chosen = {int(k): str(v) for k, v in assignments.items() if str(v)}
        missing = set(absent_student_ids)
        assigned_ids = [chosen[i] for i, _ in entries if i in chosen]
        if (len(assigned_ids) != len(set(assigned_ids))
                or not set(assigned_ids).issubset(students)
                or not missing.issubset(students)
                or set(assigned_ids).intersection(missing)):
            raise ValueError('有重复配对或配到了缺交学生，请核对。')

        for i, sub in entries:
            sid = chosen.get(i)
            if sid:
                sub.update(
                    student_id=sid,
                    student_name=students[sid]['name'],
                    student_binding_locked=True,
                    student_match_status='confirmed',
                )
            else:
                sub.pop('student_id', None)
                sub.pop('student_name', None)
                sub.update(student_binding_locked=True, student_match_status='skipped')
            sub.pop('student_candidates', None)
        batch['absent_student_ids'] = sorted(missing)
        _checkpoint(session)
        return {'batches': get_batches_state(session), 'state': session.state_summary()}


def start_auto_pair_task(session, tasks, batch_id: str, *, online: bool = False, refresh_unlocked: bool = False):
    with session._lock:
        batch = next((b for b in session.project.get('batches', []) if b['id'] == batch_id), None)
        if batch is None:
            raise FileNotFoundError('找不到对应批次。')
        room_ref = batch.get('classroom')
        if not room_ref:
            raise ValueError('请先为本批次选择班级。')
        classroom = next((c for c in session.class_register.list(include_archived=True) if c['id'] == room_ref['id']), None)
        if classroom is None or not classroom.get('students'):
            raise ValueError('所选班级名单为空，请先导入学生名单。')
        entries = [(i, s) for i, s in roster_entries(session.project, batch_id)
                   if not pairing_locked(s) and (refresh_unlocked or not s.get('student_id'))]
        if not entries:
            raise ValueError('本批次没有待自动配对的试卷。')
        remote = None
        if online:
            cfg = _answer_config(session)
            validate_connection(cfg, '卷头识别')
            remote = cfg
        template = copy.deepcopy(session.project['blank'][0]) if session.project.get('blank') else None
        questions = copy.deepcopy(session.project.get('questions', []))
        latest = latest_runs(session.project, batch_id)
        aligned = {}
        for i, _ in entries:
            run = latest.get(i, {})
            if run.get('coordinate_space') == 'template' and not run.get('registrations', {}).get('1', {}).get('print_frame'):
                aligned[i] = run.get('review_pages', {}).get('1')
            else:
                aligned[i] = None
        frozen = [(i, {**copy.deepcopy(sub), 'mapping': tuple(sub['mapping']), 'pages': tuple(sub['pages'])}) for i, sub in entries]
        selected_ids = {i for i, _ in entries}
        reserved = {s['student_id'] for i, s in roster_entries(session.project, batch_id)
                    if i not in selected_ids and s.get('student_id')}
        students = copy.deepcopy(classroom['students'])
        target_project = session.project
        target_gen = session.project_generation
        target_pid = project_id(session.project)

    def work(report, cancel):
        report(f'正在{"联网" if remote else "本机离线"}识别 {len(frozen)} 份卷头…', 0.2)
        logs = []
        data = read_headers(frozen, template, questions, aligned, remote=remote, record=logs.append,
                            students=students, reserved=reserved)
        if cancel.is_set():
            return None
        with session._lock:
            if not _same_project_target(session, target_project, target_gen, target_pid):
                cancel.set()
                return {'discarded': True, 'reason': '项目已切换，旧卷头识别结果未写入当前项目。'}
            current_batch = next((b for b in session.project.get('batches', []) if b['id'] == batch_id), None)
            if current_batch is None:
                return {'matched': 0, 'total': 0}
            results = apply_roster_results(
                session.project, current_batch, classroom,
                {i: item[0] for i, item in data.items()},
                refresh_unlocked=refresh_unlocked,
            )
            session.project.setdefault('records', []).extend(logs)
            _checkpoint(session)
            matched = sum(1 for row in results.values() if row.get('status') == 'matched')
            return {'matched': matched, 'total': len(results)}

    return _submit_project_task(session, tasks, 'auto_pair', work)


def start_grade_task(session, tasks, batch_id: str, *, mode: str = 'fast',
                     submission_index: int | None = None, full: bool = False, preserve_teacher: bool = True):
    if mode not in MODE_LABELS:
        raise ValueError('无效的批改模式。')
    with session._lock:
        batch = next((b for b in session.project.get('batches', []) if b['id'] == batch_id), None)
        if batch is None:
            raise FileNotFoundError('找不到对应批次。')
        qs = copy.deepcopy(session.project.get('questions', []))
        if not qs:
            raise ValueError('请先在第 2 步生成或添加参考答案。')
        if any(not q.get('confirmed') for q in qs):
            raise ValueError('还有未确认的参考答案，请先到第 2 步审核确认。')
        templates = copy.deepcopy(session.project.get('blank', []))
        if not templates:
            raise ValueError('请先在第 1 步导入空白试卷。')
        seed_layout(qs)
        if not layout_is_approved(session.project, qs):
            issues = validate_template_layout_before_batch(session.project, templates, qs)
            if issues:
                raise ValueError(f'有 {len(issues)} 道题的书写框需要调整，请先到第 2 步核对并点击「确认全部题框」。')
            approve_layout_signature(session.project)

        grader, reviewer, scope = _build_grade_connections(session, mode)
        if session.project.get('layout_engine_version', 0) < 86:
            _invalidate(session)
            session.project['calibrations'] = {}
            session.project['layout_engine_version'] = 86

        requested = list(select_work(
            session.project, batch_id, qs,
            'card' if grader.get('_card_judge') else grader.get('_grading_mode'),
            selected=submission_index, full=full,
        ))
        if not requested:
            raise ValueError('所选范围没有需要继续批改的题目。')

        keys = grader.get('_pool_key_count')
        if keys is None:
            profiles = [grader, reviewer] if reviewer else [grader]
            keys = len({(v.get('url'), k) for v in profiles for k in parse_keys(v.get('key'))})
            grader['_pool_key_count'] = keys
        workers = grader.get('grading_max_workers', concurrency(keys, grader.get('parallel_limit', 0)))
        grader['grading_max_workers'] = workers
        if grader.get('_auto_max_calls', True):
            paper_count = sum(1 for s in session.project['submissions'] if s.get('batch_id') == batch_id and not s.get('excluded'))
            grader['max_calls'] = batch_budget(paper_count, len(qs))

        route = [p.get('model') for p in (grader, reviewer, grader.get('_tie_breaker')) if p and p.get('model')]
        if grader.get('_adaptive_stage'):
            route.insert(0, '按题型分流')
        if grader.get('_card_judge'):
            route.insert(0, '疑点终审')
        if full:
            grader['_cache_namespace'] = uuid.uuid4().hex
            grader['_cache_write'] = None
            grader['_cache'] = {}
        else:
            grader['_cache_namespace'] = f'beta21:{mode}:{",".join(route)}'
        init_request_runtime(grader)

        rev = session.project['revision']
        target_project = session.project
        target_gen = session.project_generation
        target_pid = project_id(session.project)
        started_q_versions = {q['id']: int(q.get('region_version', 0)) for q in qs}
        started_run_rows = {
            i: {r['id']: copy.deepcopy(r) for r in old.get('results', ()) if r.get('id')}
            for i, old, _ in requested if old
        }
        paper = session.project.setdefault('settings', {}).get('paper') or session.equipment['paper']
        subs = copy.deepcopy(session.project['submissions'])
        work_items = [(i, copy.deepcopy(old), targets) for i, old, targets in requested]
        _checkpoint(session)

    def work(report, cancel):
        failures = []
        attempted = resolved = remaining = 0
        completed = failed = 0
        records_buf = []

        def record_fn(entry):
            records_buf.append(entry)

        def save_partial_run(run_obj, touched_ids: set[str] | None = None):
            with session._lock:
                if not _same_project_target(session, target_project, target_gen, target_pid):
                    cancel.set()
                    return False, None
                if session.project.get('revision') != rev:
                    cancel.set()
                    return False, None
                live_qs_by_id = {
                    q['id']: q for q in session.project.get('questions', ()) if q.get('id')
                }
                live_q_versions = {
                    qid: int(q.get('region_version', 0)) for qid, q in live_qs_by_id.items()
                }
                live_paper = (session.project.get('settings') or {}).get('paper') or session.equipment['paper']
                drifted = {
                    qid for qid, started_v in started_q_versions.items()
                    if live_q_versions.get(qid) != started_v
                }
                # Any question created or deleted mid-flight counts as drifted too
                drifted.update(qid for qid in live_q_versions if qid not in started_q_versions)

                runs = session.project.setdefault('runs', [])
                existing = next(
                    (idx for idx, r in enumerate(runs)
                     if r.get('submission') == run_obj['submission']
                     and r.get('revision') == run_obj['revision']
                     and not r.get('comparison_only')),
                    None,
                )
                prev_run = runs[existing] if existing is not None else None
                check_ids = set(touched_ids) if touched_ids is not None else {
                    r.get('id') for r in run_obj.get('results', ()) if r.get('id')
                }
                if drifted and check_ids and check_ids <= drifted:
                    return False, None

                if prev_run is not None or drifted:
                    live_by_id = {
                        r['id']: copy.deepcopy(r)
                        for r in (prev_run.get('results', ()) if prev_run else ())
                        if r.get('id')
                    }
                    started_by_id = started_run_rows.get(run_obj['submission'], {})
                    new_results = []
                    seen_ids = set()
                    for r in run_obj.get('results', ()):
                        qid = r.get('id')
                        if qid:
                            seen_ids.add(qid)
                        live_row = live_by_id.get(qid)
                        started_row = started_by_id.get(qid)
                        if qid in drifted:
                            kept = copy.deepcopy(live_row) if live_row is not None else copy.deepcopy(r)
                            kept['region_stale'] = True
                            kept['reviewed'] = False
                            kept.pop('auto_approved', None)
                            new_results.append(kept)
                        elif live_row is not None and touched_ids is not None and qid not in touched_ids:
                            # Never overwrite untouched questions with stale task-start snapshots
                            new_results.append(live_row)
                        elif live_row is not None and started_row is not None and live_row != started_row:
                            merged_row = copy.deepcopy(r)
                            r_verdict = r.get('verdict')
                            r_trans = r.get('transcription')
                            r_blank = bool(r.get('is_blank'))
                            live_q = live_qs_by_id.get(qid, {})
                            teacher_edited_verdict = bool(
                                live_row.get('teacher_verdict') and (
                                    not started_row.get('teacher_verdict')
                                    or any(
                                        live_row.get(k) != started_row.get(k)
                                        for k in ('verdict', 'is_blank', 'score_ratio', 'reason')
                                    )
                                )
                            )
                            teacher_edited_transcription = bool(
                                live_row.get('teacher_transcription') and (
                                    not started_row.get('teacher_transcription')
                                    or live_row.get('transcription') != started_row.get('transcription')
                                )
                            )
                            teacher_moved_mark = bool(
                                live_row.get('manual_mark') and (
                                    not started_row.get('manual_mark')
                                    or live_row.get('mark_box') != started_row.get('mark_box')
                                )
                            )
                            if teacher_moved_mark and valid_box(live_row.get('mark_box')):
                                merged_row['mark_box'] = copy.deepcopy(live_row['mark_box'])
                                merged_row['manual_mark'] = True
                                merged_row['mark_region_version'] = live_q_versions.get(qid, 0)
                                merged_row.pop('corner_target', None)
                                merged_row['position_pending'] = False
                                merged_row['geometry_review'] = False
                            if live_row.get('check_style') != started_row.get('check_style') and live_row.get('check_style'):
                                merged_row['check_style'] = live_row['check_style']

                            if teacher_edited_verdict:
                                for k in ('verdict', 'is_blank', 'score_ratio', 'reason', 'teacher_verdict', 'uncertain'):
                                    if k in live_row:
                                        merged_row[k] = copy.deepcopy(live_row[k])
                                    else:
                                        merged_row.pop(k, None)
                                merged_row['verdict_region_version'] = live_q_versions.get(qid, 0)
                                merged_row.pop('model_request_failed', None)
                                merged_row.pop('auto_approved', None)
                                merged_row.pop('transcription_needs_verdict', None)
                                if merged_row.get('is_blank') and not teacher_edited_transcription:
                                    merged_row['transcription'] = ''
                                    merged_row.pop('teacher_transcription', None)
                                    merged_row.pop('transcription_region_version', None)
                                    if not valid_box(merged_row.get('mark_box')) and valid_box(live_row.get('mark_box')):
                                        merged_row['mark_box'] = copy.deepcopy(live_row['mark_box'])
                                        merged_row['position_pending'] = False
                                        merged_row['geometry_review'] = False
                                reshape_mark_for_verdict(merged_row, r_verdict, live_q, live_paper)
                                if teacher_edited_transcription:
                                    merged_row['transcription'] = copy.deepcopy(live_row.get('transcription', ''))
                                    merged_row['teacher_transcription'] = True
                                    merged_row['transcription_region_version'] = live_q_versions.get(qid, 0)
                                merged_row['reviewed'] = bool(
                                    merged_row.get('verdict') in DECIDED
                                    and valid_box(merged_row.get('mark_box'))
                                    and not merged_row.get('position_pending')
                                    and not merged_row.get('geometry_review')
                                    and not merged_row.get('region_stale')
                                )
                            elif teacher_edited_transcription:
                                merged_row['transcription'] = copy.deepcopy(live_row.get('transcription', ''))
                                merged_row['teacher_transcription'] = True
                                merged_row['transcription_region_version'] = live_q_versions.get(qid, 0)
                                reconcile_teacher_transcription(
                                    merged_row,
                                    live_q,
                                    live_paper,
                                    model_transcription=r_trans,
                                    model_is_blank=r_blank,
                                )
                            elif not merged_row.get('teacher_verdict'):
                                if (merged_row.get('verdict') in DECIDED
                                        and not review_issue(merged_row)
                                        and valid_box(merged_row.get('mark_box'))):
                                    merged_row['reviewed'] = True
                                    merged_row['auto_approved'] = True
                                else:
                                    merged_row['reviewed'] = False
                                    merged_row.pop('auto_approved', None)
                            new_results.append(merged_row)
                        else:
                            new_results.append(r)
                    for qid, live_row in live_by_id.items():
                        if qid not in seen_ids:
                            new_results.append(live_row)
                    run_obj = {**run_obj, 'results': new_results}
                else:
                    new_results = list(run_obj.get('results', ()))

                base_summary = run_obj.get('auto_review_summary') if isinstance(run_obj.get('auto_review_summary'), dict) else {}
                final_summary = {
                    **base_summary,
                    'remaining': sum(bool(review_issue(r)) for r in new_results),
                }
                run_obj = {**run_obj, 'auto_review_summary': final_summary}

                # Invalidate print jobs (confirmed or unconfirmed) for faces whose result changed
                if prev_run is not None:
                    prev_by_id = {
                        r['id']: (
                            r.get('verdict'),
                            bool(r.get('is_blank')),
                            r.get('mark_box'),
                            bool(r.get('manual_mark')),
                            r.get('transcription'),
                            r.get('region_version', 0),
                            bool(r.get('region_stale')),
                        )
                        for r in prev_run.get('results', ())
                        if r.get('id')
                    }
                    changed_faces = set()
                    for r in new_results:
                        qid = r.get('id')
                        sig = (
                            r.get('verdict'),
                            bool(r.get('is_blank')),
                            r.get('mark_box'),
                            bool(r.get('manual_mark')),
                            r.get('transcription'),
                            r.get('region_version', 0),
                            bool(r.get('region_stale')),
                        )
                        if prev_by_id.get(qid) != sig and r.get('page') is not None:
                            changed_faces.add(int(r['page']))
                    if changed_faces:
                        sub_idx = run_obj.get('submission')
                        all_subs = session.project.get('submissions', ())
                        sub_bid = all_subs[sub_idx].get('batch_id') if isinstance(sub_idx, int) and 0 <= sub_idx < len(all_subs) else None
                        if sub_bid:
                            invalidate_print_jobs(
                                session.project,
                                faces=changed_faces,
                                batch_ids={sub_bid},
                                reason='批改结果已更新，需重新打印',
                            )

                if existing is not None:
                    runs[existing] = run_obj
                else:
                    runs.append(run_obj)
                if records_buf:
                    session.project.setdefault('records', []).extend(records_buf)
                    records_buf.clear()
                _checkpoint(session)
                return True, final_summary

        def process(item):
            ordinal, (idx, old, targets) = item
            label = subs[idx]['name']
            announce = lambda msg: report(f'第 {ordinal}/{len(work_items)} 份 · {label}：{msg}', completed / max(1, len(work_items)))
            local = {**grader}
            try:
                prepared = None
                local_fixed = 0
                if targets is not None and old:
                    stale_ids = {r['id'] for r in old.get('results', ()) if r.get('region_stale')}
                    replayable = targets - stale_ids
                    replayed = replay_scores(old, qs, replayable, paper) if replayable else set()
                    targets = targets - replayed
                    if replayed and not targets:
                        saved, final_summary = save_partial_run(old, touched_ids=set(replayed))
                        if not saved:
                            return idx, None, RuntimeError('项目已切换、修订已变更或题框在批改期间已调整，本份结果未写入。')
                        return idx, {'attempted': len(replayed), 'resolved': len(replayed),
                                     'remaining': final_summary['remaining']}, None
                    historical = needs_saved_choice_check(old, qs)
                    before_recheck = {
                        r['id']: copy.deepcopy(r) for r in old.get('results', ()) if r.get('id')
                    }
                    saved_stale_rows = {
                        i: copy.deepcopy(r) for i, r in enumerate(old.get('results', ())) if r.get('id') in stale_ids
                    }
                    checked = recheck_saved_choices(old, qs, templates, paper)
                    if saved_stale_rows:
                        for row_idx, prev_row in saved_stale_rows.items():
                            old['results'][row_idx] = prev_row
                    rechecked_ids = {
                        r['id'] for r in old.get('results', ())
                        if r.get('id') and r.get('id') not in stale_ids and r != before_recheck.get(r['id'])
                    }
                    if old.get('model_route') == route and (targets - stale_ids):
                        rem = targets - stale_ids
                        replayed2 = replay_scores(old, qs, rem, paper)
                        replayed2.update(replay_spelling(old, qs, rem - replayed2, paper))
                        replayed |= replayed2
                    local_fixed = checked + len(replayed)
                    local_touched = set(replayed) | rechecked_ids
                    final_summary = None
                    if local_fixed or historical:
                        targets = retry_ids(old, qs, subs[idx].get('mapping', ())) - replayed
                        saved, final_summary = save_partial_run(
                            {**old, 'revision': rev, 'submission': idx},
                            touched_ids=local_touched,
                        )
                        if not saved:
                            return idx, None, RuntimeError('项目已切换、修订已变更或题框在批改期间已调整，本份结果未写入。')
                    if not targets:
                        rem_count = (
                            final_summary['remaining']
                            if final_summary is not None
                            else sum(bool(review_issue(r)) for r in old['results'])
                        )
                        return idx, {'attempted': local_fixed, 'resolved': local_fixed,
                                     'remaining': rem_count}, None
                    sides = {q['page'] for q in qs if q['id'] in targets}
                    stored = old.get('review_pages', {})
                    regs = old.get('registrations', {})
                    if all(str(side) in stored and regs.get(str(side), {}).get('alignment_checked')
                           and not regs[str(side)].get('print_frame') for side in sides):
                        prepared = {side: (stored[str(side)], regs[str(side)].copy()) for side in sides}
                    else:
                        targets = None

                result = grade_with_review(
                    local, qs, templates, subs[idx], paper, record_fn, announce,
                    reviewer=reviewer, scope=scope, only_ids=targets, prepared=prepared,
                )
                result = merge_results(old, result, targets, qs, paper, preserve_teacher=preserve_teacher)
                q_versions = {q['id']: q.get('region_version', 0) for q in qs}
                refreshed_ids = set(targets) if targets is not None else {r['id'] for r in result.get('results', [])}
                for r in result.get('results', []):
                    if r.get('id') in refreshed_ids:
                        r.pop('region_stale', None)
                        if r['id'] in q_versions:
                            r['region_version'] = q_versions[r['id']]
                if targets is not None and old:
                    result['auto_review_summary']['attempted'] += local_fixed
                    result['auto_review_summary']['resolved'] += local_fixed
                for r in result.get('results', []):
                    if not r.get('reviewed') and r.get('verdict') in DECIDED and not review_issue(r) and valid_box(r.get('mark_box')):
                        r['reviewed'] = True
                        r['auto_approved'] = True
                run_obj = {
                    **result,
                    'model_route': route,
                    'submission': idx,
                    'model': grader['model'],
                    'provider': grader['provider'],
                    'revision': rev,
                    'time': time.strftime('%Y-%m-%d %H:%M:%S'),
                }
                saved, final_summary = save_partial_run(run_obj, touched_ids=refreshed_ids)
                if not saved:
                    return idx, None, RuntimeError('项目已切换、修订已变更或题框在批改期间已调整，本份结果未写入。')
                return idx, final_summary, None
            except Exception as exc:
                return idx, None, exc

        report(f'{MODE_LABELS[mode]} · 准备批改 {len(work_items)} 份作业…', 0.02)
        pending_iter = iter(enumerate(work_items, 1))
        pool_size = min(len(work_items), max(1, min(workers, 4 + workers // 8)))
        with ThreadPoolExecutor(max_workers=pool_size) as executor:
            active = set()
            while True:
                while len(active) < pool_size and not cancel.is_set() and not request_stopped(grader):
                    nxt = next(pending_iter, None)
                    if nxt is None:
                        break
                    active.add(executor.submit(process, nxt))
                if not active:
                    break
                finished, active = wait(active, return_when=FIRST_COMPLETED)
                for fut in finished:
                    idx, counts, err = fut.result()
                    if err is not None:
                        failed += 1
                        failures.append(f'{subs[idx]["name"]}：{err}')
                        if isinstance(err, SpendingStop):
                            cancel.set()
                    else:
                        completed += 1
                        attempted += counts.get('attempted', 0)
                        resolved += counts.get('resolved', 0)
                        remaining += counts.get('remaining', 0)
                    report(
                        f'已完成 {completed}/{len(work_items)} 份（失败 {failed} 份，待复核 {remaining} 题）',
                        (completed + failed) / max(1, len(work_items)),
                    )
        return {
            'completed': completed,
            'failed': failed,
            'total': len(work_items),
            'attempted': attempted,
            'resolved': resolved,
            'remaining': remaining,
            'failures': failures,
        }

    return _submit_project_task(session, tasks, 'grade', work)


def read_extra_media(session, kind: str, a: int, b: int | None = None):
    with session._lock:
        if kind == 'submission':
            subs = session.project.get('submissions', [])
            if not (0 <= a < len(subs)):
                raise FileNotFoundError('找不到对应学生作业。')
            pages = subs[a].get('pages', [])
            page_idx = b or 0
            if not (0 <= page_idx < len(pages)):
                raise FileNotFoundError('找不到学生作业对应页面。')
            entry = pages[page_idx]
        elif kind in ('pending_front', 'pending_back'):
            pending = session.project.get('pending_scan') or {}
            duplex = len(session.project.get('blank', [])) == 2
            cols = pairing_columns(
                pending.get('fronts', []),
                pending.get('backs', []) if duplex else [],
                bool(pending.get('reverse', False)),
            )
            col = cols[1 if kind == 'pending_back' else 0]
            if not (0 <= a < len(col)) or col[a] is None:
                raise FileNotFoundError('找不到待配对扫描页。')
            entry = col[a]
        else:
            raise ValueError('不支持的媒体类型。')
        raw = image_bytes(entry)
        if not raw:
            raise FileNotFoundError('图片数据为空。')
        media_type = 'image/png' if raw.startswith(b'\x89PNG') else 'image/jpeg'
        return raw, media_type
