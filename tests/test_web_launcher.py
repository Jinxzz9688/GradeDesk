import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from core import app_log, native_dialog
from server.app import create_app
import web_launcher


class WebLauncherAndDialogTests(unittest.TestCase):
    def tearDown(self):
        app_log.close_logging()

    def test_native_dialog_clean_extensions_and_win_filter(self):
        self.assertEqual(native_dialog._clean_extensions(['.PDF', 'png', 'PNG', '../bad', 'jpg']), ['pdf', 'png', 'jpg'])
        flt = native_dialog._win_filter('选择试卷', ['pdf', 'png'])
        self.assertEqual(flt, '选择试卷 (*.pdf;*.png)|*.pdf;*.png|所有文件 (*.*)|*.*')

    def test_native_dialog_macos_cancel_returns_none_or_empty(self):
        cancelled = subprocess.CompletedProcess(args=['osascript'], returncode=1, stdout='', stderr='User canceled. (-128)')
        with patch('core.native_dialog.is_macos', return_value=True), \
             patch('core.native_dialog.subprocess.run', return_value=cancelled):
            self.assertIsNone(native_dialog.pick_path('file', title='打开', extensions=['json']))
            self.assertEqual(native_dialog.pick_path('multiple', title='导入', extensions=['pdf']), [])

        ok = subprocess.CompletedProcess(args=['osascript'], returncode=0, stdout='/tmp/a.pdf\n/tmp/b.pdf\n', stderr='')
        with patch('core.native_dialog.is_macos', return_value=True), \
             patch('core.native_dialog.subprocess.run', return_value=ok):
            self.assertEqual(native_dialog.pick_path('multiple', title='导入', extensions=['pdf']), ['/tmp/a.pdf', '/tmp/b.pdf'])

    def test_native_dialog_windows_file_selection_via_powershell(self):
        ok = subprocess.CompletedProcess(args=['powershell'], returncode=0, stdout='C:\\work\\test.gradedesk.json\n', stderr='')
        with patch('core.native_dialog.is_macos', return_value=False), \
             patch('core.native_dialog.is_windows', return_value=True), \
             patch('core.native_dialog.subprocess.run', return_value=ok) as mocked:
            picked = native_dialog.pick_path('save', title='保存项目', extensions=['json'], default_name='demo.json')
        self.assertEqual(picked, 'C:\\work\\test.gradedesk.json')
        env = mocked.call_args.kwargs['env']
        self.assertEqual(env['GD_DLG_KIND'], 'save')
        self.assertEqual(env['GD_DLG_DEFAULT'], 'demo.json')

    def test_api_pick_path_shutdown_and_static_ui_mount(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            dist = root / 'dist'
            dist.mkdir()
            (dist / 'index.html').write_text('<!doctype html><div id="root"></div>', encoding='utf-8')
            shutdown_called = []

            with patch.dict(os.environ, {'GRADEDESK_LOG_DIR': str(root / 'logs')}):
                app = create_app(
                    data_dir=root / 'data',
                    token='tok-web-test-12345',
                    static_dir=dist,
                    on_shutdown_request=lambda: shutdown_called.append(True),
                )
                with TestClient(app) as client:
                    # Static UI root is public (no auth header needed)
                    r_ui = client.get('/')
                    self.assertEqual(r_ui.status_code, 200)
                    self.assertIn('<div id="root">', r_ui.text)

                    # API routes still strictly require Bearer token
                    self.assertEqual(client.post('/api/system/pick-path', json={'kind': 'file'}).status_code, 401)

                    auth = {'Authorization': 'Bearer tok-web-test-12345'}
                    with patch('server.app.native_pick_path', return_value=['/tmp/1.pdf', '/tmp/2.pdf']):
                        r_pick = client.post(
                            '/api/system/pick-path',
                            headers=auth,
                            json={'kind': 'multiple', 'title': '导入', 'extensions': ['pdf']},
                        )
                    self.assertEqual(r_pick.status_code, 200)
                    self.assertEqual(r_pick.json(), {'paths': ['/tmp/1.pdf', '/tmp/2.pdf'], 'cancelled': False})

                    with patch('server.app.threading.Timer') as timer_cls:
                        r_stop = client.post('/api/system/shutdown', headers=auth)
                    self.assertEqual(r_stop.status_code, 200)
                    timer_cls.assert_called_once()
                    # Trigger scheduled callback synchronously to verify wiring
                    timer_cls.call_args.args[1]()
                    self.assertEqual(shutdown_called, [True])
                app_log.close_logging()

    def test_web_launcher_startup_check_runs_cleanly(self):
        with tempfile.TemporaryDirectory() as tmp:
            dist = Path(tmp) / 'dist'
            dist.mkdir()
            (dist / 'index.html').write_text('<!doctype html><div id="root"></div>', encoding='utf-8')
            with patch.dict(os.environ, {'GRADEDESK_LOG_DIR': str(Path(tmp) / 'logs')}):
                rc = web_launcher.run_startup_check(dist)
            self.assertEqual(rc, 0)


if __name__ == '__main__':
    unittest.main()
