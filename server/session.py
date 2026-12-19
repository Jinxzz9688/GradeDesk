"""Stateful local workspace session delegating all persistence and logic to core/."""
import base64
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
    has_content,
    load_project,
    new_project,
    project_id,
    write_project,
)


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
            'app_name': '纸羽 · GradeDesk',
            'version': '2.0.0-tauri-m1',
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

    def recent_projects(self):
        with self._lock:
            return recent_history(self.recent_path)

    def new_assignment(self):
        with self._lock:
            self.project = new_project()
            self.project['settings'] = {
                'paper': self.equipment['paper'][:],
                'printer_offset': [0, 0],
                'batch_offsets': {},
            }
            self.path = None
            self.dirty = False
            clear_draft(self.autosave_path, self.project)
            return self.state_summary()

    def open_project(self, file_path: str):
        target = Path(file_path).expanduser().resolve()
        if not target.is_file():
            raise FileNotFoundError(f'找不到项目文件：{target}')
        notices: list[str] = []
        data = load_project(target, review_notice=notices.append)
        with self._lock:
            self.project = data
            self.path = None if target == self.autosave_path.resolve() else target
            self.dirty = False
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
            if file_path:
                target = Path(file_path).expanduser()
                if not target.name.lower().endswith('.json'):
                    target = target.with_name(target.name + '.gradedesk.json')
            elif self.path is not None:
                target = self.path
            else:
                self.workspace_folder.mkdir(parents=True, exist_ok=True)
                target = new_assignment_path(self.workspace_folder, self.project)
            target.parent.mkdir(parents=True, exist_ok=True)
            write_project(target, self.project)
            self.path = target.resolve()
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

    def import_class_roster(self, class_id: str, file_path: str, sheet_name: str | None = None):
        target = Path(file_path).expanduser()
        if not target.is_file():
            raise FileNotFoundError(f'找不到名单文件：{target}')
        sheets = read_roster(target)
        if not sheets:
            raise ValueError('文件中没有可读取的工作表。')
        chosen_sheet = sheet_name if sheet_name in sheets else next(iter(sheets))
        incoming = roster_rows(sheets[chosen_sheet])
        with self._lock:
            rows = self.class_register.list(include_archived=False)
            classroom = next((c for c in rows if c['id'] == class_id), None)
            if classroom is None:
                raise ValueError('找不到可导入名单的班级（或该班级已归档）。')
            merged = reconcile_students(classroom.get('students', []), incoming)
            self.class_register.replace_students(classroom, merged)
            return {
                'id': class_id,
                'sheet': chosen_sheet,
                'sheets': list(sheets),
                'count': len(merged),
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
