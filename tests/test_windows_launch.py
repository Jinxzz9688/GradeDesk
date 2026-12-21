"""Startup safety tests use no real scanner, browser, network or user profile."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch, Mock, MagicMock

import desktop_host as host


class StartupTests(TestCase):
    def failure(self):
        try:
            raise RuntimeError('Failed to resolve Python.Runtime.Loader.Initialize from C:/private/secret.dll')
        except RuntimeError as cause:
            try:
                raise host.WindowUnavailable('local=secret_token') from cause
            except host.WindowUnavailable as exc:
                return exc

    def test_diagnostic_is_redacted(self):
        with TemporaryDirectory() as folder:
            self.assertTrue(host.save_report(self.failure(),folder))
            report=(Path(folder)/'GradeDesk'/'startup-error.txt').read_text('utf-8-sig')
            self.assertIn('GD01',report)
            self.assertIn('RuntimeError',report)
            self.assertIn('WindowUnavailable',report)
            self.assertNotIn('secret',report)
            self.assertNotIn('private',report)

    def test_choice(self):
        for answer in [6,7]:
            with (
                self.subTest(answer=answer),
                patch.object(host.sys,'argv',['grade']),
                patch.object(host,'modern',side_effect=self.failure()),
                patch.object(host,'save_report',return_value=False),
                patch.object(host,'message',return_value=answer) as dialog,
                patch.object(host,'run_classic') as fallback,
            ):
                self.assertEqual(host.main(),0 if answer==6 else 1)
                self.assertEqual(fallback.call_count,int(answer==6))
                self.assertIn('GD01',dialog.call_args.args[0])
                self.assertNotIn('secret',dialog.call_args.args[0])

    def test_classic_bypasses_modern(self):
        with (
            patch.object(host.sys,'argv',['grade','--classic']),
            patch.object(host,'modern') as modern,
            patch.object(host,'run_classic') as classic,
        ):
            self.assertEqual(host.main(),0)
            modern.assert_not_called()
            classic.assert_called_once()

    def test_selftest_failure_is_noninteractive(self):
        with (
            patch.object(host.sys,'argv',['grade','--startup-check']),
            patch.object(host,'modern',side_effect=self.failure()),
            patch.object(host,'message') as msg,
            patch.object(host,'save_report'),
        ):
            self.assertEqual(host.main(),1)
            msg.assert_not_called()

    def test_no_second_window_on_late_failure(self):
        for started in [True,False]:
            view=MagicMock()
            win=view.create_window.return_value
            win.events.shown.is_set.return_value=started
            win.events.loaded.is_set.return_value=False
            view.start.side_effect=OSError('unavailable')
            with self.assertRaises(OSError if started else host.WindowUnavailable):
                host.show_window(Mock(),view,'http://127.0.0.1:10101/ui/','test',None)

    def test_server_stops_before_fallback(self):
        sock=Mock()
        sock.getsockname.return_value=('127.0.0.1',9999)
        with (
            patch('server.main._bind_socket',return_value=sock), patch('uvicorn.Server') as server, patch('desktop_host.threading.Thread') as thread,
        ):
            server.return_value.started=True
            thread.return_value.is_alive.return_value=False
            with self.assertRaises(host.WindowUnavailable):
                with host.local_server(Mock()):
                    raise self.failure()
            self.assertTrue(server.return_value.should_exit)
            thread.return_value.join.assert_called_once()
            sock.close.assert_called_once()
