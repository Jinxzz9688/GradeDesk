"""FastAPI application exposing GradeDesk core/ over authenticated localhost HTTP."""
from contextlib import asynccontextmanager
from pathlib import Path
import secrets
from typing import Any

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, Response, StreamingResponse
from pydantic import BaseModel, Field

from core.platform_utils import open_path, open_print_settings
from core.version import APP_VERSION
from server.session import ProjectConflictError, WorkspaceSession
from server.tasks import TaskManager
from server import review_print_ops as rp
from server import workflow_ops as wf


class OpenProjectBody(BaseModel):
    path: str
    discard_unsaved: bool = False


class NewProjectBody(BaseModel):
    discard_unsaved: bool = False


class SaveProjectBody(BaseModel):
    path: str | None = None


class WorkingClassBody(BaseModel):
    class_id: str = ''


class ClassNameBody(BaseModel):
    name: str


class ArchiveClassBody(BaseModel):
    archived: bool = True


class UpdateStudentsBody(BaseModel):
    students: list[dict[str, Any]] = Field(default_factory=list)


class ImportRosterBody(BaseModel):
    path: str
    sheet_name: str | None = None
    allow_conflicts: bool = False


class PreviewRosterBody(BaseModel):
    path: str


class EquipmentBody(BaseModel):
    items: list[str]
    paper: Any
    devices: dict[str, str] | None = None


class OpenPathBody(BaseModel):
    path: str


class SetupImportBody(BaseModel):
    scan: bool=False
    duplex: bool=False
    kind: str = 'blank'
    paths: list[str]
    teacher_reference: bool = False
    physical: bool = False
    answer_key: bool = False
    teacher_demo: bool = False


class SetupOptionsBody(BaseModel):
    card_mode: bool|None=None
    pasted: str|None=None
    teacher_answers: bool | None = None
    instructions: str | None = None
    paper: Any = None


class AnalyzeBody(BaseModel):
    instructions: str | None = None
    teacher_answers: bool | None = None


class BulkConfirmBody(BaseModel):
    override_ids: list[str] | None = None


class PendingImportBody(BaseModel):
    scan: bool=False
    side: str = 'fronts'
    paths: list[str]
    is_photos: bool = False


class PendingOptionsBody(BaseModel):
    name: str | None = None
    class_id: str | None = None
    reverse: bool | None = None


class PendingEditBody(BaseModel):
    side: str
    row: int
    action: str
    target_row: int | None = None


class CommitBatchBody(BaseModel):
    name: str | None = None
    class_id: str | None = None


class BatchClassBody(BaseModel):
    class_id: str = ''


class ExcludeSubmissionBody(BaseModel):
    excluded: bool


class BatchPairingBody(BaseModel):
    assignments: dict[str, str] = Field(default_factory=dict)
    absent_student_ids: list[str] = Field(default_factory=list)


class AutoPairBody(BaseModel):
    online: bool = False
    refresh_unlocked: bool = False


class GradeBatchBody(BaseModel):
    mode: str = 'fast'
    submission_index: int | None = None
    full: bool = False
    preserve_teacher: bool = True


class BatchOffsetBody(BaseModel):
    batch_id: str = ''
    side: int = 1
    dx: float = 0.0
    dy: float = 0.0


class ExportDigitalBody(BaseModel):
    batch_id: str
    path: str
    annotated: bool = True
    numbers: str = ''
    open_after: bool = False


class FacePdfBody(BaseModel):
    batch_id: str
    side: int = 1
    action: str = 'preview'
    folder: str | None = None
    mode: str = 'simplex'
    reverse: bool = False


class DuplexPdfBody(BaseModel):
    batch_id: str
    action: str = 'preview'
    folder: str | None = None
    mode: str = 'duplexlong'
    reverse: bool = False


class CalibrationProbeBody(BaseModel):
    direct_print: bool = False


class SaveCalibrationBody(BaseModel):
    side: int = 1
    shifts: list[float]


class StatReportBody(BaseModel):
    choices: bool=False
    attendance: bool=False
    batch_id: str | None = None
    action: str = 'preview'
    path: str | None = None
    answers: bool = True
    rates: bool = True
    summary: bool = True


class DeviceSheetBody(BaseModel):
    action: str
    paper: str
    printer: str = ''
    path: str | None = None
    measured: bool = False


class PaperSetupBody(BaseModel):
    action: str
    side: int = 1
    path: str | None = None
    batch_id: str = ''


class ScorecardBody(BaseModel):
    title: str = ''
    batch_id: str
    action: str = 'preview'
    path: str | None = None


class StatsCsvBody(BaseModel):
    batch_id: str | None = None
    path: str


class ArchiveLearningBody(BaseModel):
    batch_id: str
    name: str | None = None
    day: str | None = None


class ExportLearningCsvBody(BaseModel):
    class_id: str
    student_id: str | None = None
    path: str
    scope: str = '当前选择'


def create_app(*, data_dir: str | Path | None = None, token: str | None = None) -> FastAPI:
    session = WorkspaceSession(data_dir=data_dir)
    tasks = TaskManager()

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        try:
            yield
        finally:
            tasks.shutdown()

    app = FastAPI(title='GradeDesk Local Core Service', version=APP_VERSION, lifespan=lifespan)
    app.state.session = session
    app.state.tasks = tasks
    app.state.token = token

    app.add_middleware(
        CORSMiddleware,
        allow_origin_regex=r'^(https?://(localhost|127\.0\.0\.1|tauri\.localhost)(:\d+)?|tauri://localhost)$',
        allow_credentials=False,
        allow_methods=['GET', 'POST', 'PUT', 'PATCH', 'DELETE', 'OPTIONS'],
        allow_headers=['Authorization', 'Content-Type'],
    )

    @app.middleware('http')
    async def require_token(request: Request, call_next):
        if token and not request.url.path.startswith('/ui/') and request.method != 'OPTIONS' and request.url.path != '/api/health':
            header = request.headers.get('authorization', '')
            bearer = header[7:].strip() if header.lower().startswith('bearer ') else ''
            query_allowed = (
                request.url.path.startswith('/api/media/')
                or (request.url.path.startswith('/api/tasks/') and request.url.path.endswith('/events'))
            )
            query_token = request.query_params.get('token', '') if query_allowed else ''
            supplied = bearer or query_token
            if not supplied or not secrets.compare_digest(supplied, token):
                return JSONResponse(status_code=401, content={'detail': '未授权的本地请求'})
        return await call_next(request)

    @app.exception_handler(ProjectConflictError)
    async def handle_project_conflict(_request: Request, exc: ProjectConflictError):
        return JSONResponse(status_code=409, content={'detail': str(exc), 'code': exc.code})

    def _run(fn):
        try:
            return fn()
        except ProjectConflictError:
            raise
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except OSError as exc:
            raise HTTPException(status_code=500, detail=str(exc)) from exc

    @app.get('/api/health')
    def health():
        return {'ok': True, 'service': 'gradedesk-core'}

    @app.get('/api/system/info')
    def system_info():
        return session.system_info()

    @app.post('/api/system/devices/detect')
    def system_detect_devices():
        return _run(session.detect_devices)

    @app.post('/api/system/open-path')
    def system_open_path(body: OpenPathBody):
        target = Path(body.path).expanduser()
        if not target.exists():
            raise HTTPException(status_code=404, detail=f'找不到文件或目录：{target}')
        _run(lambda: open_path(target))
        return {'ok': True}

    @app.post('/api/system/open-print-settings')
    def system_open_print_settings():
        _run(open_print_settings)
        return {'ok': True}

    @app.get('/api/projects/state')
    def project_state():
        return session.state_summary()

    @app.get('/api/projects/recent')
    def recent_projects():
        return {'items': session.recent_projects()}

    @app.get('/api/projects/draft')
    def draft_info():
        return session.draft_info()

    @app.post('/api/projects/new')
    def create_project(body: NewProjectBody | None = None):
        discard = bool(body and body.discard_unsaved)
        return _run(lambda: session.new_assignment(discard_unsaved=discard))

    @app.post('/api/projects/open')
    def open_project(body: OpenProjectBody):
        return _run(lambda: session.open_project(body.path, discard_unsaved=body.discard_unsaved))

    @app.post('/api/projects/save')
    def save_project(body: SaveProjectBody):
        return _run(lambda: session.save_project(body.path))

    @app.post('/api/projects/working-class')
    def set_working_class(body: WorkingClassBody):
        return _run(lambda: session.set_working_class(body.class_id))

    @app.get('/api/classes')
    def list_classes(include_archived: bool = Query(default=False)):
        return {'items': session.list_classes(include_archived=include_archived)}

    @app.post('/api/classes')
    def create_class(body: ClassNameBody):
        return _run(lambda: session.create_class(body.name))

    @app.patch('/api/classes/{class_id}')
    def rename_class(class_id: str, body: ClassNameBody):
        return _run(lambda: session.rename_class(class_id, body.name))

    @app.post('/api/classes/{class_id}/archive')
    def archive_class(class_id: str, body: ArchiveClassBody):
        return _run(lambda: session.archive_class(class_id, body.archived))

    @app.put('/api/classes/{class_id}/students')
    def update_students(class_id: str, body: UpdateStudentsBody):
        return _run(lambda: session.update_students(class_id, body.students))

    @app.post('/api/classes/{class_id}/preview-roster')
    def preview_roster(class_id: str, body: PreviewRosterBody):
        return _run(lambda: session.preview_class_roster(class_id, body.path))

    @app.post('/api/classes/{class_id}/import-roster')
    def import_roster(class_id: str, body: ImportRosterBody):
        return _run(lambda: session.import_class_roster(
            class_id, body.path, body.sheet_name, allow_conflicts=body.allow_conflicts,
        ))

    @app.get('/api/settings/models')
    def get_model_settings():
        return session.get_model_settings()

    @app.put('/api/settings/models')
    def save_model_settings(payload: dict[str, Any]):
        return _run(lambda: session.save_model_settings(payload))

    @app.delete('/api/settings/models')
    def clear_model_settings():
        return _run(lambda: session.clear_model_settings())

    @app.post('/api/settings/models/preview')
    def preview_model_settings(payload: dict[str, Any]):
        return _run(lambda: session.preview_model_settings(payload))

    @app.post('/api/settings/models/probe')
    def probe_model_settings(payload: dict[str, Any]):
        return _run(lambda: session.probe_model(payload))

    @app.post('/api/settings/models/discover')
    def discover_model_settings(payload: dict[str, Any]):
        return _run(lambda: session.discover_models(payload))

    @app.post('/api/settings/device-sheet')
    def device_sheet(body: DeviceSheetBody):
        return _run(lambda: rp.device_sheet(session,body.action,body.paper,body.printer,body.path,body.measured))

    @app.get('/api/settings/equipment')
    def get_equipment_settings():
        return session.get_equipment_settings()

    @app.put('/api/settings/equipment')
    def save_equipment_settings(body: EquipmentBody):
        return _run(lambda: session.save_equipment_settings(body.items, body.paper, body.devices))

    @app.get('/api/settings/marks')
    def get_mark_settings():
        return session.get_mark_settings()

    @app.put('/api/settings/marks')
    def save_mark_settings(payload: dict[str, Any]):
        return _run(lambda: session.save_mark_settings(payload))

    @app.get('/api/tasks/{task_id}')
    def get_task(task_id: str):
        snap = tasks.get(task_id)
        if snap is None:
            raise HTTPException(status_code=404, detail='找不到任务')
        return snap

    @app.post('/api/tasks/{task_id}/cancel')
    def cancel_task(task_id: str):
        snap = tasks.cancel(task_id)
        if snap is None:
            raise HTTPException(status_code=404, detail='找不到任务')
        return snap

    @app.get('/api/tasks/{task_id}/events')
    def task_events(task_id: str):
        return StreamingResponse(tasks.iter_events(task_id), media_type='text/event-stream')

    @app.get('/api/media/{kind}/{index}')
    def media_page(kind: str, index: int):
        if kind in ('pending_front', 'pending_back'):
            raw, media_type = _run(lambda: wf.read_extra_media(session, kind, index))
        else:
            raw, media_type = _run(lambda: session.page_image(kind, index))
        return Response(content=raw, media_type=media_type, headers={'Cache-Control': 'no-store'})

    @app.get('/api/media/submission/{sub_index}/{page_index}')
    def media_submission_page(sub_index: int, page_index: int):
        raw, media_type = _run(lambda: wf.read_extra_media(session, 'submission', sub_index, page_index))
        return Response(content=raw, media_type=media_type, headers={'Cache-Control': 'no-store'})

    @app.get('/api/media/review/{run_index}/{side}')
    def media_review_page(run_index: int, side: int):
        raw, media_type = _run(lambda: rp.review_page_image(session, run_index, side))
        return Response(content=raw, media_type=media_type, headers={'Cache-Control': 'no-store'})

    # ── Step 1: Setup & Analyze ──

    @app.post('/api/scan/stop')
    def stop_scan():
        event=getattr(session,'scan_stop',None)
        if event:event.set()
        return {'active':bool(event)}

    @app.post('/api/setup/template')
    def template_save(body: dict):
        return _run(lambda:wf.save_template(session,body.get('path')))

    @app.get('/api/setup/state')
    def setup_state():
        return wf.get_setup_state(session)

    @app.post('/api/setup/import')
    def setup_import(body: SetupImportBody):
        return _run(lambda: wf.import_setup_files(
            session,
            kind=body.kind,
            paths=body.paths,
            teacher_reference=body.teacher_reference,
            physical=body.physical,
            teacher_demo=body.teacher_demo,answer_key=body.answer_key,scan=body.scan,duplex=body.duplex,
        ))

    @app.delete('/api/setup/pages/{kind}/{index}')
    def setup_delete_page(kind: str, index: int):
        return _run(lambda: wf.delete_setup_page(session, kind, index))

    @app.post('/api/setup/pages/{kind}/{index}/rotate')
    def setup_rotate_page(kind: str, index: int):
        return _run(lambda: wf.rotate_setup_page(session, kind, index))

    @app.put('/api/setup/options')
    def setup_options(body: SetupOptionsBody):
        return _run(lambda: wf.update_setup_options(
            session,
            teacher_answers=body.teacher_answers,
            instructions=body.instructions,
            paper=body.paper,card_mode=body.card_mode,pasted=body.pasted,
        ))

    @app.post('/api/setup/analyze')
    def setup_analyze(body: AnalyzeBody):
        return _run(lambda: wf.start_analyze_task(
            session, tasks,
            instructions=body.instructions,
            teacher_answers=body.teacher_answers,
        ))

    # ── Step 2: Questions & Layout ──

    @app.get('/api/questions')
    def questions_list():
        return wf.get_questions_state(session)

    @app.post('/api/questions')
    def questions_add(payload: dict[str, Any]):
        return _run(lambda: wf.add_question(session, payload))

    @app.put('/api/questions/{question_id}')
    def questions_update(question_id: str, payload: dict[str, Any]):
        return _run(lambda: wf.update_question(session, question_id, payload))

    @app.delete('/api/questions/{question_id}')
    def questions_delete(question_id: str):
        return _run(lambda: wf.delete_question(session, question_id))

    @app.post('/api/questions/bulk-confirm')
    def questions_bulk_confirm(body: BulkConfirmBody):
        return _run(lambda: wf.bulk_confirm_questions(session, override_ids=body.override_ids))

    @app.post('/api/questions/approve-layout')
    def questions_approve_layout():
        return _run(lambda: wf.approve_question_layout(session))

    # ── Step 3: Batches, Pairing & Grading ──

    @app.get('/api/batches')
    def batches_state():
        return wf.get_batches_state(session)

    @app.post('/api/batches/pending/import')
    def batches_pending_import(body: PendingImportBody):
        return _run(lambda: wf.import_pending_pages(
            session, side=body.side, paths=body.paths, is_photos=body.is_photos,scan=body.scan,
        ))

    @app.put('/api/batches/pending/options')
    def batches_pending_options(body: PendingOptionsBody):
        return _run(lambda: wf.update_pending_options(
            session, name=body.name, class_id=body.class_id, reverse=body.reverse,
        ))

    @app.post('/api/batches/pending/edit')
    def batches_pending_edit(body: PendingEditBody):
        return _run(lambda: wf.edit_pending_item(
            session, side=body.side, row=body.row, action=body.action, target_row=body.target_row,
        ))

    @app.delete('/api/batches/pending')
    def batches_pending_clear():
        return _run(lambda: wf.clear_pending_scan(session))

    @app.post('/api/batches/pending/commit')
    def batches_pending_commit(body: CommitBatchBody):
        return _run(lambda: wf.commit_pending_batch(session, name=body.name, class_id=body.class_id))

    @app.post('/api/batches/{batch_id}/class')
    def batches_set_class(batch_id: str, body: BatchClassBody):
        return _run(lambda: wf.set_batch_classroom(session, batch_id, body.class_id))

    @app.post('/api/batches/{batch_id}/submissions/{sub_index}/exclude')
    def batches_exclude(batch_id: str, sub_index: int, body: ExcludeSubmissionBody):
        return _run(lambda: wf.toggle_submission_excluded(session, batch_id, sub_index, body.excluded))

    @app.post('/api/batches/{batch_id}/pairing')
    def batches_pairing(batch_id: str, body: BatchPairingBody):
        return _run(lambda: wf.save_batch_pairing(
            session, batch_id,
            assignments=body.assignments,
            absent_student_ids=body.absent_student_ids,
        ))

    @app.post('/api/batches/{batch_id}/auto-pair')
    def batches_auto_pair(batch_id: str, body: AutoPairBody):
        return _run(lambda: wf.start_auto_pair_task(
            session, tasks, batch_id,
            online=body.online,
            refresh_unlocked=body.refresh_unlocked,
        ))

    @app.post('/api/batches/{batch_id}/grade')
    def batches_grade(batch_id: str, body: GradeBatchBody):
        return _run(lambda: wf.start_grade_task(
            session, tasks, batch_id,
            mode=body.mode,
            submission_index=body.submission_index,
            full=body.full,
            preserve_teacher=body.preserve_teacher,
        ))

    # ── Step 4: Review & Fast Issue Queue ──

    @app.get('/api/review/state')
    def review_state():
        return rp.get_review_state(session)

    @app.get('/api/review/runs/{run_index}')
    def review_run_detail(run_index: int):
        return _run(lambda: rp.get_review_run(session, run_index))

    @app.put('/api/review/runs/{run_index}/items/{question_id}')
    def review_update_item(run_index: int, question_id: str, payload: dict[str, Any]):
        return _run(lambda: rp.update_review_item(session, run_index, question_id, payload))

    @app.post('/api/review/runs/{run_index}/items/{question_id}/restore')
    def review_restore_item(run_index: int, question_id: str, payload: dict[str, Any]):
        return _run(lambda: rp.restore_review_item(session, run_index, question_id, payload))

    @app.post('/api/review/batch-offset')
    def review_batch_offset(body: BatchOffsetBody):
        return _run(lambda: rp.adjust_batch_offset(session, body.batch_id, body.side, body.dx, body.dy))

    # ── Step 5: Print, Export, Calibration & Reports ──

    @app.get('/api/print/state')
    def print_state(batch_id: str | None = Query(default=None)):
        return rp.get_print_state(session, batch_id)

    @app.post('/api/print/export-digital')
    def print_export_digital(body: ExportDigitalBody):
        return _run(lambda: rp.run_export_digital(
            session, batch_id=body.batch_id, path=body.path,
            annotated=body.annotated, numbers=body.numbers, open_after=body.open_after,
        ))

    @app.post('/api/print/face-pdf')
    def print_face_pdf(body: FacePdfBody):
        return _run(lambda: rp.run_face_pdf(
            session, batch_id=body.batch_id, side=body.side, action=body.action,
            folder=body.folder, mode=body.mode, reverse=body.reverse,
        ))

    @app.post('/api/print/duplex-pdf')
    def print_duplex_pdf(body: DuplexPdfBody):
        return _run(lambda: rp.run_duplex_pdf(
            session, batch_id=body.batch_id, action=body.action,
            folder=body.folder, mode=body.mode, reverse=body.reverse,
        ))

    @app.post('/api/print/jobs/{job_id}/confirm')
    def print_confirm_job(job_id: str):
        return _run(lambda: rp.confirm_print_job(session, job_id))

    @app.post('/api/print/paper-setup')
    def paper_setup(body: PaperSetupBody):
        return _run(lambda: rp.paper_setup(session, body.action, body.side, body.path, body.batch_id))

    @app.post('/api/print/calibration/probe')
    def print_calibration_probe(body: CalibrationProbeBody):
        return _run(lambda: rp.generate_calibration_probe(session, direct_print=body.direct_print))

    @app.put('/api/print/calibration')
    def print_save_calibration(body: SaveCalibrationBody):
        return _run(lambda: rp.save_calibration(session, side=body.side, shifts=body.shifts))

    @app.post('/api/print/report')
    def print_stat_report(body: StatReportBody):
        return _run(lambda: rp.run_stat_report(
            session, batch_id=body.batch_id, action=body.action, path=body.path,
            answers=body.answers, rates=body.rates, summary=body.summary, choices=body.choices,attendance=body.attendance,
        ))

    @app.post('/api/print/scorecard')
    def print_scorecard(body: ScorecardBody):
        return _run(lambda: rp.run_scorecard(
            session, title=body.title, batch_id=body.batch_id, action=body.action, path=body.path,
        ))

    @app.post('/api/print/export-stats-csv')
    def print_stats_csv(body: StatsCsvBody):
        return _run(lambda: rp.export_stats_csv(session, batch_id=body.batch_id, path=body.path))

    # ── Learning & Archive ──

    @app.post('/api/learning/archive')
    def learning_archive(body: ArchiveLearningBody):
        return _run(lambda: rp.archive_batch_to_learning(
            session, batch_id=body.batch_id, name=body.name, day=body.day,
        ))

    @app.get('/api/learning/classes/{class_id}')
    def learning_class_summary(class_id: str, student_id: str | None = Query(default=None)):
        return _run(lambda: rp.get_class_learning(session, class_id, student_id))

    @app.post('/api/learning/export-csv')
    def learning_export_csv(body: ExportLearningCsvBody):
        return _run(lambda: rp.export_learning_csv(
            session, class_id=body.class_id, student_id=body.student_id, path=body.path, scope=body.scope,
        ))

    return app
