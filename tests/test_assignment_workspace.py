from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from app import App
from core.app_state import working_class_index
from core.local_preferences import LocalPreferences
from core.project_store import load_project, new_project
from core.workflow import Workflow


class AssignmentWorkspaceTests(unittest.TestCase):
    def test_preference_survives_restart_and_does_not_replace_other_settings(self):
        first, second = [{"id": "601"}, {"id": "602"}]
        with TemporaryDirectory() as tmp:
            settings = Path(tmp) / "prefs.json"
            prefs = LocalPreferences(settings)
            prefs.save_devices({"print_exe": "pdf.exe", "printer_name": "Printer"})
            self.assertEqual(working_class_index([first], prefs.working_class_id()), 1)
            self.assertEqual(working_class_index([first, second], prefs.working_class_id()), 0)

            prefs.set_working_class_id("602")
            reopened = LocalPreferences(settings)
            self.assertEqual(working_class_index([first, second], reopened.working_class_id()), 2)
            self.assertEqual(working_class_index([first], reopened.working_class_id()), 0)
            self.assertEqual(reopened.devices["printer_name"], "Printer")
            reopened.set_working_class_id("")
            self.assertEqual(working_class_index([first], LocalPreferences(settings).working_class_id()), 0)

    def test_new_assignment_uses_saved_class_and_autosaves_independently(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            app = SimpleNamespace(
                path=None, project=new_project(), sync_settings=Mock(), status=Mock(), shell=Mock(),
                locked=lambda: False, save_before_replacing=lambda: True,
                workspace_folder=root / "作业", autosave_path=root / "autosave.gradedesk.json",
                local_preferences=LocalPreferences(root / "prefs.json"),
                active_classes=lambda: [{"id": "601"}, {"id": "602"}],
            )

            def load(data, path):
                app.project, app.path = data, path

            app.load_into_app = load
            app.local_preferences.set_working_class_id("602")
            with patch("app.filedialog.asksaveasfilename") as choose_name:
                App.start_assignment(app)
                Workflow.checkpoint(app)
                self.assertFalse(app.workspace_folder.exists())
                self.assertEqual(app.project["workspace_class_id"], "602")
                app.project["blank"] = [{"name": "练习.pdf / 1"}]
                Workflow.checkpoint(app)
                original_path = app.path
                app.project["runs"] = [{"results": [{"verdict": "correct", "reviewed": True}]}]
                Workflow.checkpoint(app)
                self.assertEqual(app.path, original_path)

                app.local_preferences.set_working_class_id("601")
                App.start_assignment(app)
                app.project["blank"] = [{"name": "练习.pdf / 1"}]
                Workflow.checkpoint(app)
                second_path = app.path
                choose_name.assert_not_called()
            self.assertEqual(original_path.parent, app.workspace_folder)
            self.assertNotEqual(original_path, second_path)
            self.assertEqual(len(list(app.workspace_folder.glob("*.gradedesk.json"))), 2)
            self.assertFalse(app.autosave_path.exists())
            old, new = load_project(original_path), load_project(second_path)
            self.assertEqual((old["workspace_class_id"], new["workspace_class_id"]), ("602", "601"))
            self.assertEqual(old["runs"][0]["results"][0]["verdict"], "correct")
            self.assertEqual(new["runs"], [])
            self.assertNotEqual(old["project_id"], new["project_id"])

    def test_managed_workspace_saves_before_switch_and_stops_if_save_fails(self):
        app = SimpleNamespace(project={**new_project(), "workspace_class_id": "", "notes": "pending"},
                              save=Mock(return_value=False))
        with patch("app.messagebox.askyesnocancel") as ask:
            self.assertFalse(App.save_before_replacing(app))
        ask.assert_not_called()
        app.save.assert_called_once()
