from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from core.app_state import working_class_index
from core.local_preferences import LocalPreferences
from core.project_store import load_project, new_project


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


