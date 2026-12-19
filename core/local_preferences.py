"""Share device connections across projects and protect API settings per OS user."""
import base64
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys

KEYCHAIN_SERVICE = 'GradeDesk'


DEVICE_PAIRS = (('print_exe','printer_name'),('scanner_exe','scanner_profile'))
MODEL_FIELDS = (
    'provider','url','model','key','qwen_stream',
    'rev_provider','rev_url','rev_model','rev_key','rev_output','rev_stream','dual_enabled','dual_scope',
    'ocr_enabled','ocr_model','ocr_url','ocr_key',
    'mode_connection','mode_flash_key','mode_relay_key','mode_relay_url','legacy_grade',
    'call_limit','token_limit','timeout_seconds','max_output_tokens','parallel_limit',
)


def _read_dict(path):
    try:
        with Path(path).open(encoding='utf-8-sig') as stream:
            data=json.load(stream)
        return data if isinstance(data,dict) else {}
    except (OSError,ValueError):
        return {}


def _complete_devices(settings):
    if not isinstance(settings,dict):
        return {}
    pairs={}
    for fields in DEVICE_PAIRS:
        values=[settings.get(field) for field in fields]
        if all(isinstance(value,str) and value.strip() for value in values):
            pairs.update(zip(fields,(value.strip() for value in values)))
    return pairs


def _windows_cipher(data, *, decrypt=False):
    if os.name!='nt':
        raise OSError('保存 API 密钥需要 Windows 用户加密功能。')
    import ctypes
    from ctypes import wintypes

    class Blob(ctypes.Structure):
        _fields_=[('size',wintypes.DWORD),('data',ctypes.POINTER(ctypes.c_ubyte))]

    buffer=(ctypes.c_ubyte*len(data)).from_buffer_copy(data)
    source=Blob(len(data),buffer)
    result=Blob()
    crypt=ctypes.WinDLL('crypt32',use_last_error=True)
    kernel=ctypes.WinDLL('kernel32',use_last_error=True)
    get=crypt.CryptUnprotectData if decrypt else crypt.CryptProtectData
    description=ctypes.c_void_p if decrypt else wintypes.LPCWSTR
    get.argtypes=[ctypes.POINTER(Blob),description,ctypes.POINTER(Blob),ctypes.c_void_p,
                  ctypes.c_void_p,wintypes.DWORD,ctypes.POINTER(Blob)]
    get.restype=wintypes.BOOL
    kernel.LocalFree.argtypes=[ctypes.c_void_p]
    kernel.LocalFree.restype=ctypes.c_void_p
    # CRYPTPROTECT_UI_FORBIDDEN, with the default current-user scope.
    if not get(ctypes.byref(source),None,None,None,None,1,ctypes.byref(result)):
        raise OSError('Windows 无法处理本机 API 密钥。请检查当前 Windows 账户。')
    try:
        return ctypes.string_at(result.data,result.size)
    finally:
        kernel.LocalFree(result.data)


def _keychain_account(path):
    return hashlib.sha256(str(Path(path).resolve()).encode('utf-8')).hexdigest()[:32]


def _macos_keychain_store(account, data):
    payload = base64.b64encode(data).decode('ascii')
    cmd = f'add-generic-password -U -s {KEYCHAIN_SERVICE} -a {account} -w {payload}\n'
    result = subprocess.run(['/usr/bin/security', '-i'], input=cmd, capture_output=True, text=True, timeout=10)
    if result.returncode != 0:
        raise OSError('macOS 钥匙串无法保存本机 API 密钥。请检查登录钥匙串是否已解锁。')


def _macos_keychain_load(account):
    result = subprocess.run(
        ['/usr/bin/security', 'find-generic-password', '-s', KEYCHAIN_SERVICE, '-a', account, '-w'],
        capture_output=True, text=True, timeout=10,
    )
    if result.returncode != 0:
        raise OSError('macOS 钥匙串无法读取本机 API 密钥。')
    return base64.b64decode(result.stdout.strip(), validate=True)


def _macos_keychain_delete(account):
    subprocess.run(
        ['/usr/bin/security', 'delete-generic-password', '-s', KEYCHAIN_SERVICE, '-a', account],
        capture_output=True, text=True, timeout=10,
    )


class LocalPreferences:
    def __init__(self,path):
        self.path=Path(path)
        self.devices=_complete_devices(_read_dict(path).get('devices'))

    def _update(self,**changes):
        from core.project_store import write_json_atomic
        write_json_atomic(self.path,{**_read_dict(self.path),**changes})

    def grade_routes(self):
        value=_read_dict(self.path).get('grade_routes',{})
        return value if isinstance(value,dict) else {}

    def save_grade_routes(self,routes):
        self._update(grade_routes=routes)

    def save_devices(self,settings):
        stored=_complete_devices(_read_dict(self.path).get('devices'))
        devices={**self.devices,**stored,**_complete_devices(settings)}
        if devices!=stored:
            self._update(devices=devices)
        self.devices=devices

    def inherit_devices(self,settings):
        """An older project can fill an unset connection without changing a saved one."""
        available=_complete_devices(settings)
        inherited={}
        for exe,name in DEVICE_PAIRS:
            if exe not in self.devices and exe in available and Path(available[exe]).is_file():
                inherited.update({exe:available[exe],name:available[name]})
        if inherited:
            self.save_devices(inherited)
        return bool(inherited)

    def inherit_recent_devices(self,index):
        if all(pair[0] in self.devices for pair in DEVICE_PAIRS):
            return
        from core.app_state import read_recent_projects
        for entry in read_recent_projects(index):
            project=_read_dict(entry['path'])
            if project.get('version') in (1,2):
                self.inherit_devices(project.get('settings'))
            if all(pair[0] in self.devices for pair in DEVICE_PAIRS):
                break

    def marks(self):
        from core.marks import mark_options
        return mark_options(_read_dict(self.path).get('marks'))

    def save_marks(self,options):
        from core.marks import mark_options
        self._update(marks=mark_options(options))

    def equipment(self):
        value=_read_dict(self.path).get('equipment')
        if not isinstance(value,dict) or not isinstance(value.get('items'),list):return None
        return value

    def save_equipment(self,items,paper):
        self._update(equipment=dict(items=list(items),paper=list(paper)))

    def working_class_id(self):
        value=_read_dict(self.path).get('working_class_id')
        return value if isinstance(value,str) else None

    def set_working_class_id(self,class_id):
        if self.working_class_id()!=class_id:
            self._update(working_class_id=class_id)

    def save_models(self,profile):
        data=json.dumps(profile,ensure_ascii=False,separators=(',',':')).encode()
        if os.name=='nt':
            sealed=base64.b64encode(_windows_cipher(data)).decode('ascii')
            self._update(models_dpapi=sealed)
            return
        if sys.platform=='darwin':
            account=_keychain_account(self.path)
            _macos_keychain_store(account,data)
            self._update(models_keychain=account)
            return
        raise OSError('保存 API 密钥需要 Windows 用户加密或 macOS 钥匙串功能。')

    def load_models(self):
        stored=_read_dict(self.path)
        if os.name!='nt' and sys.platform=='darwin':
            account=stored.get('models_keychain')
            if account is not None:
                try:
                    value=json.loads(_macos_keychain_load(str(account)))
                    if isinstance(value,dict):
                        return value
                except (OSError,TypeError,ValueError):
                    pass
                raise ValueError('无法解锁本机 API 设置。请在当前 macOS 账户重新保存。')
            if stored.get('models_dpapi') is not None:
                raise ValueError('无法解锁本机 API 设置。请在当前 macOS 账户重新保存。')
            return {}
        sealed=stored.get('models_dpapi')
        if sealed is None:
            return {}
        try:
            value=json.loads(_windows_cipher(base64.b64decode(sealed,validate=True),decrypt=True))
            if isinstance(value,dict):
                return value
        except (OSError,TypeError,ValueError):
            pass
        raise ValueError('无法解锁本机 API 设置。请在当前 Windows 账户重新保存。')

    def clear_models(self):
        stored=_read_dict(self.path)
        account=stored.pop('models_keychain',None)
        stored.pop('models_dpapi',None)
        if account and os.name!='nt' and sys.platform=='darwin':
            try:_macos_keychain_delete(str(account))
            except OSError:pass
        from core.project_store import write_json_atomic
        if self.path.exists():
            write_json_atomic(self.path,stored)


def capture_models(app):
    fields={key:getattr(app,key).get() for key in MODEL_FIELDS}
    # Keep the last edit of the selected provider as well as inactive profiles.
    providers={**app.connections,fields['provider']:(fields['url'],fields['model'],fields['key'])}
    reviewers={**app.review_connections,
               fields['rev_provider']:tuple(fields[k] for k in ('rev_url','rev_model','rev_key','rev_output','rev_stream'))}
    return dict(fields=fields,providers=providers,reviewers=reviewers)


def apply_models(app,profile,provider_names):
    fields=profile.get('fields')
    if isinstance(fields,dict):
        for key in MODEL_FIELDS:
            variable=getattr(app,key)
            value=fields.get(key)
            if key=='call_limit' and value=='500' and 'parallel_limit' not in fields:value='自动'
            if key=='mode_connection' and value=='百炼官方 · 单 Key':
                from core.grading_modes import OFFICIAL
                value=OFFICIAL
            if type(value) is not type(variable.get()):
                continue
            if key in ('provider','rev_provider') and value not in provider_names:
                continue
            variable.set(value)
    for section,attribute,kinds in (('providers','connections',(str,str,str)),
                                    ('reviewers','review_connections',(str,str,str,str,bool))):
        choices=profile.get(section)
        if isinstance(choices,dict):
            setattr(app,attribute,{name:tuple(values) for name,values in choices.items()
                                  if name in provider_names and isinstance(values,(list,tuple))
                                  and tuple(map(type,values))==kinds})
    app.lastprovider=app.provider.get()
    app.last_review_provider=app.rev_provider.get()
