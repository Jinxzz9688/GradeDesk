"""Stateful local workspace session delegating all persistence and logic to core/."""
import base64
from contextlib import contextmanager
from pathlib import Path
from threading import RLock
import uuid

from core.app_state import (
    STEPS,
    compute_step_states,
    history as recent_history,
    new_assignment_path,
    project_name,
    remember_project,
    working_class_index,
)
from core.classrooms import (
    ClassRegister,
    ordered_students,
    read_roster,
    reconcile_students,
    register_path,
    roster_number_conflicts,
    roster_rows,
)
from core.cloud_ocr import OCR_MODELS, OCR_URL
from core.discovery import detect as detect_local_devices
from core.dual_review import SCOPES
from core.engine import PROVIDERS
from core.equipment import OPTIONS as EQUIPMENT_OPTIONS, PAPERS, paper_mm, preferences as equipment_preferences
from core.grading_modes import (
    FLASH_URL,
    MODE_HELP,
    MODE_LABELS,
    OFFICIAL,
    RELAY,
    RELAY_URL,
    connections as mode_connections,
)
from core.image_store import image_bytes
from core.local_preferences import LocalPreferences, MODEL_FIELDS
from core.marks import STYLES as CHECK_STYLES, mark_options
from core.platform_utils import is_macos, is_windows
from core.project_store import (
    clear_draft,
    clear_merged_review_edits,
    clear_review_edits_if_matches,
    has_content,
    load_project,
    new_project,
    project_id,
    review_file_signature,
    review_sidecar_signature,
    write_project,
)
from core.version import APP_DISPLAY_NAME, APP_VERSION


class ProjectConflictError(RuntimeError):
    """Raised when disk state or an active background task conflicts with a mutation."""

    def __init__(self, message: str, *, code: str = 'project_conflict'):
        super().__init__(message)
        self.code = code


def _conflict_code_for_message(msg: str) -> str:
    if '.review.json' in msg or '待合并的批注' in msg:
        return 'review_sidecar_conflict'
    return 'project_file_conflict'


def default_model_fields():
    default_provider = next(iter(PROVIDERS))
    default_url, default_model = PROVIDERS[default_provider]
    review_preset = 'Doubao Seed 2.0 mini'
    rev_url, rev_model = PROVIDERS[review_preset]
    return {
        'provider': default_provider,
        'url': default_url,
        'model': default_model,
        'key': '',
        'qwen_stream': True,
        'rev_provider': review_preset,
        'rev_url': rev_url,
        'rev_model': rev_model,
        'rev_key': '',
        'rev_output': '自动',
        'rev_stream': True,
        'dual_enabled': False,
        'dual_scope': SCOPES['issues'],
        'ocr_enabled': False,
        'ocr_model': OCR_MODELS[0],
        'ocr_url': OCR_URL,
        'ocr_key': '',
        'mode_connection': OFFICIAL,
        'mode_flash_key': '',
        'mode_relay_key': '',
        'mode_relay_url': RELAY_URL,
        'legacy_grade': False,
        'call_limit': '自动',
        'token_limit': '5000000',
        'timeout_seconds': '600',
        'max_output_tokens': '自动',
        'parallel_limit': '自动',
    }


class WorkspaceSession:
    def __init__(self, data_dir: str | Path | None = None):
        self._lock = RLock()
        base = Path(data_dir).resolve() if data_dir else register_path().parent
        base.mkdir(parents=True, exist_ok=True)
        self.data_dir = base
        self.class_register = ClassRegister(base / 'classrooms.sqlite3')
        self.local_preferences = LocalPreferences(base / 'local_preferences.json')
        self.recent_path = base / 'recent_projects.json'
        self.autosave_path = base / 'autosave.gradedesk.json'
        self.workspace_folder = base / '作业'
        self.project = new_project()
        self.path: Path | None = None
        self.dirty = False
        self.project_generation = 0
        self._review_file_baseline = None
        self._review_sidecar_baseline = None
        self._active_project_tasks: set[str] = set()
        self._model_error: str | None = None
        self.model_profile = self._load_model_profile()
        self.equipment = equipment_preferences(self.local_preferences)
        self.project.setdefault('settings', {})['paper'] = self.equipment['paper'][:]
        self.mark_options = self.local_preferences.marks()

    def _load_model_profile(self):
        defaults = default_model_fields()
        profile = {'fields': defaults, 'providers': {}, 'reviewers': {}}
        try:
            loaded = self.local_preferences.load_models()
            self._model_error = None
        except ValueError as exc:
            self._model_error = str(exc)
            return profile
        if not isinstance(loaded, dict):
            return profile
        fields = loaded.get('fields')
        if isinstance(fields, dict):
            for key in MODEL_FIELDS:
                if key not in fields:
                    continue
                val = fields[key]
                if key == 'call_limit' and val == '500' and 'parallel_limit' not in fields:
                    val = '自动'
                if key == 'mode_connection' and val == '百炼官方 · 单 Key':
                    val = OFFICIAL
                if type(val) is type(defaults[key]):
                    if key in ('provider', 'rev_provider') and val not in PROVIDERS:
                        continue
                    profile['fields'][key] = val
        for section, expected_len in (('providers', 3), ('reviewers', 5)):
            raw = loaded.get(section)
            if isinstance(raw, dict):
                profile[section] = {
                    name: list(values)
                    for name, values in raw.items()
                    if name in PROVIDERS and isinstance(values, (list, tuple)) and len(values) == expected_len
                }
        return profile

    def model_is_configured(self):
        fields = self.model_profile['fields']
        try:
            timeout = max(30, int(fields.get('timeout_seconds') or 600))
        except (TypeError, ValueError):
            timeout = 600
        if fields.get('legacy_grade'):
            return bool(str(fields.get('url', '')).strip() and str(fields.get('model', '')).strip() and str(fields.get('key', '')).strip())
        base = {'timeout_seconds': timeout, 'parallel_limit': 0}
        official = fields.get('mode_connection') == OFFICIAL
        try:
            mode_connections(
                base,
                str(fields.get('mode_flash_key', '')),
                str(fields.get('mode_relay_url', RELAY_URL)),
                str(fields.get('mode_relay_key', '')),
                'fast',
                official=official,
            )
            return True
        except (ValueError, TypeError):
            return False

    def system_info(self):
        return {
            'platform': 'macos' if is_macos() else 'windows' if is_windows() else 'linux',
            'app_name': APP_DISPLAY_NAME,
            'version': APP_VERSION,
            'steps': list(STEPS),
            'papers': PAPERS,
            'equipment_options': [{'key': k, 'label': label} for k, label in EQUIPMENT_OPTIONS],
            'providers': {name: {'url': vals[0], 'model': vals[1]} for name, vals in PROVIDERS.items()},
            'mode_connections': [OFFICIAL, RELAY],
            'mode_labels': MODE_LABELS,
            'mode_help': MODE_HELP,
            'flash_url': FLASH_URL,
            'relay_url': RELAY_URL,
            'ocr_models': list(OCR_MODELS),
            'check_styles': list(CHECK_STYLES),
            'data_dir': str(self.data_dir),
            'workspace_folder': str(self.workspace_folder),
        }

    def state_summary(self):
        with self._lock:
            step_info = compute_step_states(self.project)
            classes = self.class_register.list(include_archived=False)
            preferred = self.local_preferences.working_class_id()
            working_idx = working_class_index(classes, preferred)
            working_class_id = classes[working_idx - 1]['id'] if working_idx > 0 else ''
            questions = self.project.get('questions', [])
            submissions = [s for s in self.project.get('submissions', []) if not s.get('excluded')]
            settings = self.project.setdefault('settings', {})
            paper = settings.get('paper') or self.equipment['paper']
            return {
                'project': {
                    'id': project_id(self.project),
                    'name': project_name(self.path) if self.path else '未命名项目',
                    'path': str(self.path) if self.path else None,
                    'dirty': self.dirty,
                    'has_content': has_content(self.project),
                    'revision': self.project.get('revision', 0),
                    'paper': paper,
                    'counts': {
                        'blank_pages': len(self.project.get('blank', [])),
                        'context_pages': len(self.project.get('context', [])),
                        'questions': len(questions),
                        'confirmed_questions': sum(1 for q in questions if q.get('confirmed')),
                        'submissions': len(submissions),
                        'batches': len(self.project.get('batches', [])),
                        'runs': len(self.project.get('runs', [])),
                    },
                },
                'steps': {
                    'names': list(STEPS),
                    'states': list(step_info['states']),
                    'pending_review': step_info['pending_review'],
                },
                'working_class_id': working_class_id,
                'model_configured': self.model_is_configured(),
                'model_error': self._model_error,
                'equipment': self.equipment,
                'devices': self.local_preferences.devices,
                'marks': self.mark_options,
            }

    def register_project_task(self, task_id: str):
        with self._lock:
            self._active_project_tasks.add(task_id)

    def unregister_project_task(self, task_id: str):
        with self._lock:
            self._active_project_tasks.discard(task_id)

    def _ensure_no_active_project_task(self, action: str, *, exclude: str | None = None):
        if any(t != exclude for t in self._active_project_tasks):
            raise ProjectConflictError(
                f'当前有后台任务正在执行，请先停止或等待完成后再{action}。',
                code='task_busy',
            )

    def same_project_target(self, target_project, target_gen: int, target_pid: str) -> bool:
        return (
            self.project is target_project
            and self.project_generation == target_gen
            and project_id(self.project) == target_pid
        )

    @contextmanager
    def project_operation(self):
        """Guard a multi-step operation so project switches cannot race with writes."""
        token = f'op-{uuid.uuid4().hex[:12]}'
        with self._lock:
            target = (self.project, self.project_generation, project_id(self.project), token)
            self._active_project_tasks.add(token)
        try:
            yield target
        finally:
            with self._lock:
                self._active_project_tasks.discard(token)

    def _allocate_workspace_path(self) -> Path:
        self.workspace_folder.mkdir(parents=True, exist_ok=True)
        project_id(self.project)
        candidate = new_assignment_path(self.workspace_folder, self.project)
        if candidate.exists():
            stem = candidate.name[:-len('.gradedesk.json')] if candidate.name.endswith('.gradedesk.json') else candidate.stem
            candidate = candidate.with_name(f'{stem}_{uuid.uuid4().hex[:6]}.gradedesk.json')
        return candidate

    def checkpoint(self):
        """Persist current project safely with baseline conflict checks and unique path allocation."""
        with self._lock:
            if not has_content(self.project) and self.path is None:
                self.dirty = True
                return None
            if self.path is None:
                target = self._allocate_workspace_path()
                same_path = False
            else:
                target = self.path
                same_path = True
            target.parent.mkdir(parents=True, exist_ok=True)
            expected = self._review_file_baseline if same_path else None
            expected_sidecar = self._review_sidecar_baseline if same_path else None
            project_id(self.project)
            try:
                saved_base = write_project(target, self.project, expected_base=expected, expected_sidecar=expected_sidecar)
            except OSError as exc:
                msg = str(exc)
                if any(k in msg for k in ('正在更新', '已变化', '基线不同', '其他程序')):
                    self.dirty = True
                    raise ProjectConflictError(msg, code=_conflict_code_for_message(msg)) from exc
                raise
            resolved = target.resolve()
            clear_review_edits_if_matches(resolved, expected_sidecar)
            self.path = resolved
            self._review_file_baseline = saved_base
            self._review_sidecar_baseline = None
            self.dirty = False
            clear_draft(self.autosave_path, self.project)
            try:
                remember_project(self.recent_path, self.path)
            except (OSError, ValueError, OverflowError):
                pass
            return self.path

    def _persist_before_switch(self):
        if has_content(self.project) and (self.path is None or self.dirty):
            self.checkpoint()

    def recent_projects(self):
        with self._lock:
            return recent_history(self.recent_path)

    def draft_info(self):
        with self._lock:
            if not self.autosave_path.exists():
                return {'exists': False, 'path': str(self.autosave_path)}
            try:
                data = load_project(self.autosave_path)
                return {
                    'exists': has_content(data),
                    'path': str(self.autosave_path),
                    'project_id': data.get('project_id', ''),
                    'questions': len(data.get('questions', [])),
                    'submissions': len(data.get('submissions', [])),
                }
            except (OSError, ValueError):
                return {'exists': False, 'path': str(self.autosave_path)}

    def new_assignment(self, *, discard_unsaved: bool = False):
        with self._lock:
            self._ensure_no_active_project_task('新建作业')
            if not discard_unsaved:
                self._persist_before_switch()
            self.project = new_project()
            self.project['settings'] = {
                'paper': self.equipment['paper'][:],
                'printer_offset': [0, 0],
                'batch_offsets': {},
            }
            self.path = None
            self._review_file_baseline = None
            self._review_sidecar_baseline = None
            self.dirty = False
            self.project_generation += 1
            return self.state_summary()

    def _load_project_consistent(self, target: Path):
        """Load project + sidecar and verify neither changed during the read."""
        last_msg = '打开项目期间磁盘上的项目文件正在更新，请重试打开以读取最新版本。'
        last_code = 'project_file_conflict'
        for _attempt in range(3):
            stage = 'main'
            try:
                notices: list[str] = []
                base_before = review_file_signature(target)
                stage = 'sidecar'
                sidecar_before = review_sidecar_signature(target)
                stage = 'load'
                data = load_project(target, review_notice=notices.append)
                stage = 'main'
                base_after = review_file_signature(target, data)
                stage = 'sidecar'
                sidecar_after = review_sidecar_signature(target)
            except OSError as exc:
                msg = str(exc)
                if any(k in msg for k in ('正在更新', '已变化', '基线不同', '其他程序', '.review.json', '待合并的批注')):
                    last_msg = msg
                    last_code = (
                        'review_sidecar_conflict'
                        if stage == 'sidecar'
                        else _conflict_code_for_message(msg)
                    )
                    continue
                raise
            same_main = (
                base_before.get('size') == base_after.get('size')
                and base_before.get('sha256') == base_after.get('sha256')
            )
            same_sidecar = (
                (sidecar_before is None and sidecar_after is None)
                or (
                    sidecar_before is not None
                    and sidecar_after is not None
                    and sidecar_before.get('size') == sidecar_after.get('size')
                    and sidecar_before.get('sha256') == sidecar_after.get('sha256')
                )
            )
            if same_main and same_sidecar:
                return data, base_after, sidecar_after, notices
            if same_main and not same_sidecar:
                last_code = 'review_sidecar_conflict'
                last_msg = '打开项目期间检测到待合并的批注记录（.review.json）正在持续更新，请稍后重试。'
            else:
                last_code = 'project_file_conflict'
                last_msg = '打开项目期间磁盘上的项目文件正在持续更新，请重试打开以读取最新版本。'
        raise ProjectConflictError(last_msg, code=last_code)

    def open_project(self, file_path: str, *, discard_unsaved: bool = False):
        target = Path(file_path).expanduser().resolve()
        if not target.is_file():
            raise FileNotFoundError(f'找不到项目文件：{target}')
        data, base_sig, sidecar_sig, notices = self._load_project_consistent(target)
        with self._lock:
            self._ensure_no_active_project_task('打开其他项目')
            reopening_same = bool(self.path and self.path.resolve() == target)
            if not discard_unsaved:
                if not reopening_same:
                    self._persist_before_switch()
                if reopening_same and self.dirty:
                    # Reload freshly after preserving unsaved changes only if saved; otherwise let caller resolve conflict.
                    self.checkpoint()
                    data, base_sig, sidecar_sig, notices = self._load_project_consistent(target)
            is_autosave = target == self.autosave_path.resolve()
            merged_sidecar = (not is_autosave) and (sidecar_sig is not None) and (not notices)
            has_sidecar = (not is_autosave) and (sidecar_sig is not None)
            self.project = data
            if self.project.pop('card_template',False):
                is_autosave=True
                self.project.pop('project_id',None)
            self.path = None if is_autosave else target
            self._review_file_baseline = None if is_autosave else base_sig
            self._review_sidecar_baseline = sidecar_sig if merged_sidecar else None
            self.dirty = bool(has_sidecar)
            self.project_generation += 1
            if self.path is not None:
                try:
                    remember_project(self.recent_path, self.path)
                except (OSError, ValueError, OverflowError):
                    pass
            summary = self.state_summary()
            summary['notices'] = notices
            return summary

    def save_project(self, file_path: str | None = None):
        with self._lock:
            old_path = self.path
            old_base = self._review_file_baseline
            old_sidecar = self._review_sidecar_baseline
            if file_path:
                target = Path(file_path).expanduser()
                if not target.name.lower().endswith('.json'):
                    target = target.with_name(target.name + '.gradedesk.json')
            elif self.path is not None:
                target = self.path
            else:
                target = self._allocate_workspace_path()
            resolved = target.resolve()
            if resolved == self.autosave_path.resolve():
                raise ValueError('请选择其他文件名，此位置专用于恢复旧版草稿。')
            same_path = bool(old_path and old_path.resolve() == resolved)
            expected_sidecar = old_sidecar if same_path else None
            target.parent.mkdir(parents=True, exist_ok=True)
            project_id(self.project)
            try:
                saved_base = write_project(
                    resolved, self.project,
                    expected_base=old_base if same_path else None,
                    expected_sidecar=expected_sidecar,
                )
            except OSError as exc:
                msg = str(exc)
                if any(k in msg for k in ('正在更新', '已变化', '基线不同', '其他程序')):
                    self.dirty = True
                    raise ProjectConflictError(msg, code=_conflict_code_for_message(msg)) from exc
                raise
            clear_review_edits_if_matches(resolved, expected_sidecar)
            if old_path and not same_path:
                clear_merged_review_edits(old_path, self.project, old_base)
            self.path = resolved
            self._review_file_baseline = saved_base
            self._review_sidecar_baseline = None
            self.dirty = False
            clear_draft(self.autosave_path, self.project)
            try:
                remember_project(self.recent_path, self.path)
            except (OSError, ValueError, OverflowError):
                pass
            return self.state_summary()

    def set_working_class(self, class_id: str):
        with self._lock:
            self.local_preferences.set_working_class_id(class_id or '')
            return self.state_summary()

    def list_classes(self, include_archived: bool = False):
        with self._lock:
            rows = self.class_register.list(include_archived=include_archived)
            for row in rows:
                row['students'] = ordered_students(row.get('students', []))
            return rows

    def create_class(self, name: str):
        with self._lock:
            cid = self.class_register.save_name(name)
            return {'id': cid, 'classes': self.list_classes(include_archived=True)}

    def rename_class(self, class_id: str, name: str):
        with self._lock:
            self.class_register.save_name(name, class_id=class_id)
            return {'id': class_id, 'classes': self.list_classes(include_archived=True)}

    def archive_class(self, class_id: str, archived: bool):
        with self._lock:
            self.class_register.archive(class_id, archived)
            if archived and self.local_preferences.working_class_id() == class_id:
                self.local_preferences.set_working_class_id('')
            return {'id': class_id, 'classes': self.list_classes(include_archived=True)}

    def update_students(self, class_id: str, students: list[dict]):
        with self._lock:
            rows = self.class_register.list(include_archived=False)
            classroom = next((c for c in rows if c['id'] == class_id), None)
            if classroom is None:
                raise ValueError('找不到可编辑的班级（或该班级已归档）。')
            normalized = []
            seen_numbers = set()
            for item in students:
                name = str(item.get('name', '')).strip()
                number = str(item.get('number', '')).strip()
                if not name:
                    continue
                if number:
                    key = number.casefold()
                    if key in seen_numbers:
                        raise ValueError(f'学号重复：{number}')
                    seen_numbers.add(key)
                sid = str(item.get('id') or '').strip() or uuid.uuid4().hex
                normalized.append({'id': sid, 'number': number, 'name': name})
            self.class_register.replace_students(classroom, normalized)
            return {'id': class_id, 'students': ordered_students(normalized)}

    def preview_class_roster(self, class_id: str, file_path: str):
        target = Path(file_path).expanduser()
        if not target.is_file():
            raise FileNotFoundError(f'找不到名单文件：{target}')
        sheets = read_roster(target)
        if not sheets:
            raise ValueError('文件中没有可读取的工作表。')
        with self._lock:
            rows = self.class_register.list(include_archived=False)
            classroom = next((c for c in rows if c['id'] == class_id), None)
            if classroom is None:
                raise ValueError('找不到可导入名单的班级（或该班级已归档）。')
            previous = classroom.get('students', [])
            summaries = []
            for name, raw_rows in sheets.items():
                try:
                    parsed = roster_rows(raw_rows)
                    conflicts = roster_number_conflicts(previous, parsed)
                    summaries.append({
                        'name': name,
                        'count': len(parsed),
                        'samples': [s['name'] for s in parsed[:3]],
                        'conflicts': conflicts,
                        'error': None,
                    })
                except ValueError as exc:
                    summaries.append({
                        'name': name,
                        'count': 0,
                        'samples': [],
                        'conflicts': [],
                        'error': str(exc),
                    })
            return {'class_id': class_id, 'class_name': classroom['name'], 'sheets': summaries}

    def import_class_roster(self, class_id: str, file_path: str, sheet_name: str | None = None, *, allow_conflicts: bool = False):
        target = Path(file_path).expanduser()
        if not target.is_file():
            raise FileNotFoundError(f'找不到名单文件：{target}')
        sheets = read_roster(target)
        if not sheets:
            raise ValueError('文件中没有可读取的工作表。')
        sheet_names = list(sheets)
        if sheet_name:
            if sheet_name not in sheets:
                raise ValueError(f'找不到工作表「{sheet_name}」，可选工作表：{", ".join(sheet_names)}。')
            chosen_sheet = sheet_name
        elif len(sheet_names) == 1:
            chosen_sheet = sheet_names[0]
        else:
            raise ValueError(f'该文件包含多个工作表（{", ".join(sheet_names)}），请先选择与本班对应的工作表后再导入。')
        incoming = roster_rows(sheets[chosen_sheet])
        with self._lock:
            rows = self.class_register.list(include_archived=False)
            classroom = next((c for c in rows if c['id'] == class_id), None)
            if classroom is None:
                raise ValueError('找不到可导入名单的班级（或该班级已归档）。')
            previous = classroom.get('students', [])
            conflicts = roster_number_conflicts(previous, incoming)
            if conflicts and not allow_conflicts:
                sample = '、'.join(
                    f"{c['number']}号（原：{c['previous_name']} → 新：{c['incoming_name']}）"
                    for c in conflicts[:4]
                )
                extra = f' 等共 {len(conflicts)} 处' if len(conflicts) > 4 else ''
                raise ValueError(
                    f'工作表「{chosen_sheet}」与「{classroom["name"]}」现有学号存在冲突：{sample}{extra}。'
                    '已阻止导入以防止成绩归档错配，请核对工作表与班级是否对应。'
                )
            merged = reconcile_students(previous, incoming)
            self.class_register.replace_students(classroom, merged)
            return {
                'id': class_id,
                'sheet': chosen_sheet,
                'sheets': sheet_names,
                'count': len(merged),
                'conflicts': conflicts,
                'students': ordered_students(merged),
            }

    def get_model_settings(self):
        with self._lock:
            return {
                'fields': dict(self.model_profile['fields']),
                'providers': dict(self.model_profile['providers']),
                'reviewers': dict(self.model_profile['reviewers']),
                'configured': self.model_is_configured(),
                'error': self._model_error,
            }

    def save_model_settings(self, payload: dict):
        with self._lock:
            defaults = default_model_fields()
            fields = dict(self.model_profile['fields'])
            incoming = payload.get('fields') if isinstance(payload.get('fields'), dict) else payload
            for key in MODEL_FIELDS:
                if key in incoming and type(incoming[key]) is type(defaults[key]):
                    fields[key] = incoming[key]
            providers = dict(self.model_profile['providers'])
            if isinstance(payload.get('providers'), dict):
                providers.update(payload['providers'])
            providers[fields['provider']] = [fields['url'], fields['model'], fields['key']]
            reviewers = dict(self.model_profile['reviewers'])
            if isinstance(payload.get('reviewers'), dict):
                reviewers.update(payload['reviewers'])
            reviewers[fields['rev_provider']] = [
                fields['rev_url'],
                fields['rev_model'],
                fields['rev_key'],
                fields['rev_output'],
                fields['rev_stream'],
            ]
            profile = {'fields': fields, 'providers': providers, 'reviewers': reviewers}
            self.local_preferences.save_models(profile)
            self.model_profile = profile
            self._model_error = None
            return self.get_model_settings()

    def get_equipment_settings(self):
        with self._lock:
            return {
                'equipment': self.equipment,
                'devices': dict(self.local_preferences.devices),
            }

    def save_equipment_settings(self, items: list[str], paper, devices: dict | None = None):
        valid_keys = {k for k, _ in EQUIPMENT_OPTIONS}
        cleaned_items = [k for k in items if k in valid_keys]
        if isinstance(paper, (list, tuple)) and len(paper) == 2:
            size = paper_mm(f'{paper[0]}x{paper[1]}')
        else:
            size = paper_mm(str(paper))
        with self._lock:
            self.local_preferences.save_equipment(cleaned_items, size)
            if isinstance(devices, dict) and devices:
                self.local_preferences.save_devices(devices)
            self.equipment = {'items': cleaned_items, 'paper': size[:]}
            if not self.path and not self.project.get('blank') and not self.project.get('submissions'):
                self.project.setdefault('settings', {})['paper'] = size[:]
            return self.get_equipment_settings()

    def detect_devices(self):
        with self._lock:
            exe = self.local_preferences.devices.get('scanner_exe', '')
        scanners, printers = detect_local_devices(exe)
        return {
            'scanners': [{'name': n, 'note': note} for n, note in scanners],
            'printers': [{'name': n, 'note': note} for n, note in printers],
        }

    def get_mark_settings(self):
        with self._lock:
            return dict(self.mark_options)

    def save_mark_settings(self, options: dict):
        with self._lock:
            cleaned = mark_options(options)
            self.local_preferences.save_marks(cleaned)
            self.mark_options = cleaned
            return dict(self.mark_options)

    def page_image(self, kind: str, index: int):
        with self._lock:
            if kind in ('blank', 'context'):
                pages = self.project.get(kind, [])
                if not (0 <= index < len(pages)):
                    raise FileNotFoundError('找不到对应页码的试题图片。')
                entry = pages[index]
            else:
                raise ValueError('不支持的图片类型。')
            raw = image_bytes(entry)
            if raw is None and isinstance(entry.get('image'), str):
                raw = base64.b64decode(entry['image'])
            if not raw:
                raise FileNotFoundError('图片数据为空。')
            media_type = 'image/png' if raw.startswith(b'\x89PNG') else 'image/jpeg'
            return raw, media_type
