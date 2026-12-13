import json
import os
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock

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
