import unittest, tempfile, json, threading
from unittest.mock import Mock, patch
from core.hanvon_webscan import _read_scan, TWAIN_DEVICE, probe
from core.scan_control import ScanStopped

class TestStop(unittest.TestCase):
    def test_cancel_waiting(self):
        ws=Mock()
        cancel=threading.Event()
        def incoming(timeout):
            if ws.recv.call_count==1:return '@HWDevice@'+TWAIN_DEVICE
            if cancel.is_set():return '@HWStateInfo@5'
            self.assertLessEqual(timeout,.21)
            cancel.set()
            raise TimeoutError()
        ws.recv.side_effect=incoming
        with tempfile.TemporaryDirectory() as folder,self.assertRaises(ScanStopped):
            _read_scan(ws,folder,[195,270],True,Mock(),cancel=cancel)
        self.assertEqual([json.loads(c.args[0])['command'] for c in ws.send.call_args_list],
                         ['GetDeviceList','scan','stopscan'])

    def test_cancel_before_feed(self):
        ws=Mock()
        cancel=threading.Event()
        cancel.set()
        with self.assertRaises(ScanStopped):
            _read_scan(ws,'.',[195,270],True,Mock(),cancel=cancel)
        ws.send.assert_not_called()

    def test_dead_listener_no_duplicate(self):
        with patch('websockets.sync.client.connect',side_effect=ConnectionRefusedError),patch(
                'core.hanvon_webscan._already_running',return_value=True),patch(
                'pathlib.Path.is_file',return_value=True),patch('subprocess.Popen') as launch:
            with self.assertRaisesRegex(ValueError,'已运行'):probe()
            launch.assert_not_called()
