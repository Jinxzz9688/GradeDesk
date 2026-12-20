import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import fitz

from core.local_preferences import LocalPreferences
from core.print_calibration import saved_calibration
from core.paper_setup import profile
from server.review_print_ops import device_sheet


class DeviceSheet(unittest.TestCase):
    def test_print_measure_reload(self):
        with tempfile.TemporaryDirectory() as folder, patch('core.paper_setup.default_print_dir',return_value=Path(folder)):
            prefs=LocalPreferences(Path(folder)/'prefs.json')
            session=SimpleNamespace(_lock=threading.RLock(),local_preferences=prefs)
            args=('195x270','Printer')
            path=str(Path(folder)/'test.pdf')
            result=device_sheet(session,'export',*args,path)
            self.assertEqual(result['length'],100)
            with fitz.open(path) as pdf:
                self.assertEqual(pdf[0].get_text().count('100 mm'),2)
                photo=str(Path(folder)/'scan.png')
                pdf[0].get_pixmap(dpi=150).save(photo)
            with self.assertRaises(ValueError):
                device_sheet(session,'import',*args,path,True)
            with self.assertRaises(ValueError):
                device_sheet(session,'import',*args,photo,False)
            values=device_sheet(session,'import',*args,photo,True)['shifts']
            dev={'printer_name':'Printer'}
            for side in (1,2):
                self.assertEqual(saved_calibration(dev,side,[195,270]),values)
            self.assertFalse(device_sheet(session,'status','210x297','Printer')['calibrated'])
            self.assertFalse(device_sheet(session,'status','195x270','Other')['calibrated'])
            self.assertTrue(device_sheet(session,'status','195.0x270.00','Printer')['calibrated'])
            with patch('server.workflow_ops.capture',return_value=[]) as scan:
                with self.assertRaises(ValueError):
                    device_sheet(session,'scan',*args,measured=True)
                scan.assert_called_once_with(session,[195,270],False)
            self.assertEqual(profile(dev,0,[195,270]),values)
            with patch('server.review_print_ops.print_pdf') as send:
                device_sheet(session,'print',*args)
                self.assertEqual(send.call_args.kwargs['mode'],'simplex')
