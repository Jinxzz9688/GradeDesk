import json
import os
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from core.app_state import remember_project
from core.local_preferences import LocalPreferences, MODEL_FIELDS, apply_models, capture_models
from core.project_store import new_project, write_json_atomic
from core.workflow import Workflow


class LocalPreferencesTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.path = self.root / "local_preferences.json"
        self.printer = self.root / "printer.exe"
        self.scanner = self.root / "scanner.exe"
        self.printer.touch()
        self.scanner.touch()

    def test_recovers_legacy_connections_from_recent_projects_for_new_project(self):
        first = self.root / "first.gradedesk.json"
        second = self.root / "second.gradedesk.json"
        index = self.root / "recent_projects.json"
        print_settings = {"print_exe": str(self.printer), "printer_name": "Office printer"}
        scan_settings = {"scanner_exe": str(self.scanner), "scanner_profile": "Duplex"}
        write_json_atomic(first, {"version": 1, "settings": {
            **print_settings, "printer_offset": [3, 5],
        }})
        write_json_atomic(second, {"version": 2, "settings": {
            **scan_settings, "print_exe": str(self.scanner),
        }})
        remember_project(index, first)
        remember_project(index, second)
        LocalPreferences(self.path).inherit_recent_devices(index)

        workflow = Workflow()
        workflow.local_preferences = LocalPreferences(self.path)
        workflow.project = new_project()
        self.assertEqual(workflow.local_preferences.devices, {**print_settings, **scan_settings})
        self.assertEqual(workflow.device_settings()["printer_offset"], [0, 0])
        self.assertNotIn("print_exe", workflow.settings())

        workflow.local_preferences.save_devices({**print_settings, "printer_name": "Library printer"})
        restarted = LocalPreferences(self.path)
        self.assertFalse(restarted.inherit_devices(print_settings))
        self.assertEqual(restarted.devices["printer_name"], "Library printer")
        self.assertEqual(restarted.devices["scanner_profile"], "Duplex")

    def test_new_project_scan_uses_saved_profile(self):
        LocalPreferences(self.path).save_devices({
            "scanner_exe": str(self.scanner), "scanner_profile": "Duplex",
        })
        workflow = Workflow()
        workflow.project = new_project()
        workflow.local_preferences = LocalPreferences(self.path)
        workflow.locked = lambda: False
        workflow.paper_size = lambda: [195, 270]
        workflow.scan_pages = Mock(return_value=[{"name": "scanned"}])
        workflow.worker = lambda work, done: done(work())
        done = Mock()
        workflow.acquire(done, True)
        settings, paper, _ = workflow.scan_pages.call_args.args
        self.assertEqual(settings["scanner_exe"], str(self.scanner))
        self.assertEqual(settings["scanner_profile"], "Duplex")
        self.assertEqual(paper, [195, 270])
        done.assert_called_once_with([{"name": "scanned"}])

    def test_repeated_cleanup_timeout_warns_only_for_stale_chunks_until_deleted(self):
        from core import local_preferences as prefs_module

        store = {}
        blocked = set()

        def delete(account):
            if account in blocked:
                return False
            store.pop(account, None)
            return True

        with patch.multiple(prefs_module, os=SimpleNamespace(name='posix'), sys=SimpleNamespace(platform='darwin'),
                            _KEYCHAIN_INLINE_LIMIT=64, _macos_keychain_read_raw=store.__getitem__,
                            _macos_keychain_write_one=store.__setitem__, _macos_keychain_delete_one=delete):
            prefs = LocalPreferences(self.path)
            prefs.save_models({'data': list(range(150))})
            blocked.add(next(account for account in store if account.endswith(':1')))
            self.assertEqual(prefs.clear_models()['remaining_chunks'], 1)
            for profile in ({'v': 2}, {'v': 3, 'data': list(range(250))}):
                prefs.save_models(profile)
                prefs = LocalPreferences(self.path)
                self.assertEqual(prefs.load_models(), profile)
                self.assertIn('1 项', prefs.pending_cleanup_warning() or '')
                self.assertTrue(blocked.issubset(store))
            blocked.clear()
            prefs.save_models({'v': 4})
            self.assertIsNone(prefs.pending_cleanup_warning())
            self.assertEqual(prefs.load_models(), {'v': 4})
            self.assertEqual(len(store), 1)

    @unittest.skipUnless(os.name == "nt", "Windows user encryption")
    def test_model_profile_is_encrypted_and_restored_with_inactive_provider(self):
        def variables():
            app = SimpleNamespace(connections={}, review_connections={})
            for key in MODEL_FIELDS:
                var = Mock()
                var.get.return_value = ""
                var.set.side_effect = lambda value, var=var: setattr(var.get, "return_value", value)
                setattr(app, key, var)
            app.rev_stream.get.return_value = True
            app.provider.set("current")
            app.rev_provider.set("current")
            return app

        app = variables()
        app.mode_flash_key.set("offline-test-only-key")
        app.mode_connection.set("official")
        app.connections["previous"] = ("https://local.invalid", "inactive", "inactive-test-key")
        prefs = LocalPreferences(self.path)
        prefs.save_devices({"print_exe": str(self.printer), "printer_name": "Office printer"})
        prefs.save_models(capture_models(app))
        raw = self.path.read_text(encoding="utf-8")
        self.assertIn("models_dpapi", json.loads(raw))
        self.assertNotIn("offline-test-only-key", raw)
        self.assertNotIn("inactive-test-key", raw)

        restored = variables()
        restarted = LocalPreferences(self.path)
        apply_models(restored, restarted.load_models(), {"current", "previous"})
        self.assertEqual(restored.mode_flash_key.get(), "offline-test-only-key")
        self.assertEqual(restored.mode_connection.get(), "official")
        self.assertEqual(restored.connections["previous"], app.connections["previous"])
        self.assertEqual(restarted.devices["printer_name"], "Office printer")


class MacModelStorageTests(unittest.TestCase):
    """Exercise the Keychain command boundary without accessing a login keychain."""

    def setUp(self):
        import subprocess
        from core import local_preferences as preferences

        self.path = Path(self.enterContext(tempfile.TemporaryDirectory())) / 'prefs.json'
        self.master = preferences._keychain_account(self.path)
        self.store = {}
        self.write_timeout = None
        self.read_timeout = False
        self.delete_timeout = False
        self.large = {'options': list(range(150))}
        self.enterContext(patch.multiple(
            preferences, os=SimpleNamespace(name='posix'), sys=SimpleNamespace(platform='darwin'),
            subprocess=SimpleNamespace(run=self.security, TimeoutExpired=subprocess.TimeoutExpired,
                                       SubprocessError=subprocess.SubprocessError),
            _KEYCHAIN_INLINE_LIMIT=96,
        ))
        self.prefs = LocalPreferences(self.path)

    def security(self, cmd, *, input=None, timeout, **kwargs):
        from subprocess import TimeoutExpired

        self.assertEqual(cmd[0], '/usr/bin/security')
        args = input.split() if cmd[1] == '-i' else cmd[1:]
        account = args[args.index('-a') + 1]
        if args[0] == 'add-generic-password':
            self.store[account] = args[args.index('-w') + 1]
            if self.write_timeout and account.endswith(self.write_timeout):
                raise TimeoutExpired(cmd, timeout)
        elif args[0] == 'find-generic-password':
            if self.read_timeout and account == self.master:
                raise TimeoutExpired(cmd, timeout)
            if account not in self.store:
                return SimpleNamespace(returncode=44, stdout='', stderr='')
        elif args[0] == 'delete-generic-password':
            if self.delete_timeout and account.endswith(':1'):
                raise TimeoutExpired(cmd, timeout)
            self.store.pop(account, None)
        else:
            self.fail('Unexpected operation')
        return SimpleNamespace(returncode=0, stdout=self.store.get(account, ''), stderr='')

    def test_short_compressed_and_chunked_profiles_round_trip_without_plaintext(self):
        for profile in ({'label': 'fixture'}, {'label': 'fixture' * 180}, self.large):
            self.prefs.save_models(profile)
            self.assertEqual(LocalPreferences(self.path).load_models(), profile)
            self.assertNotIn('fixture', self.path.read_text(encoding='utf-8'))
            self.assertEqual(len(self.store) > 1, profile == self.large)
        self.prefs.save_models({'v': 4})
        self.assertEqual(list(self.store), [self.master])

    def test_chunk_timeout_rolls_back_and_preserves_previous_generation(self):
        self.prefs.save_models(self.large)
        original = self.store.copy()
        self.write_timeout = ':1'
        with self.assertRaisesRegex(OSError, '超时'):
            self.prefs.save_models({**self.large, 'v': 2})
        self.assertEqual(self.store, original)
        self.assertEqual(LocalPreferences(self.path).load_models(), self.large)
        self.delete_timeout = True
        with self.assertRaises(OSError):
            self.prefs.save_models({**self.large, 'v': 3})
        self.delete_timeout = False
        self.prefs.save_models({'v': 4})
        self.assertEqual(list(self.store), [self.master])

    def test_master_timeout_after_commit_keeps_new_chunks(self):
        self.prefs.save_models(self.large)
        self.write_timeout = self.master
        updated = {**self.large, 'v': 2}
        self.prefs.save_models(updated)
        self.assertEqual(LocalPreferences(self.path).load_models(), updated)
        self.read_timeout = True
        latest = {**self.large, 'v': 3}
        with self.assertRaisesRegex(OSError, '超时'):
            self.prefs.save_models(latest)
        self.read_timeout = False
        self.assertEqual(LocalPreferences(self.path).load_models(), latest)
        self.assertTrue(self.prefs.clear_models()['cleared'])
        self.assertEqual(self.store, {})

    def test_unknown_first_save_can_be_cleared_after_restart(self):
        self.write_timeout = self.master
        self.read_timeout = True
        with self.assertRaisesRegex(OSError, '超时'):
            self.prefs.save_models({'v': 1})
        self.read_timeout = False
        self.assertTrue(LocalPreferences(self.path).clear_models()['cleared'])
        self.assertEqual(self.store, {})

    def test_cleanup_after_timeout_retries_only_remaining_chunks(self):
        self.prefs.save_models(self.large)
        self.delete_timeout = True
        result = self.prefs.clear_models()
        self.assertFalse(result['cleared'])
        self.assertEqual(result['remaining_chunks'], 1)
        self.assertEqual(len(self.store), 1)
        self.delete_timeout = False
        self.assertTrue(LocalPreferences(self.path).clear_models()['cleared'])
        self.assertEqual(self.store, {})

    def test_corrupt_compressed_profile_reports_an_unlock_error(self):
        import base64

        self.prefs.save_models({'v': 1})
        self.store[self.master] = base64.b64encode(b'GDZ1invalid').decode('ascii')
        with self.assertRaisesRegex(ValueError, '无法解锁'):
            LocalPreferences(self.path).load_models()
