import tempfile, unittest
from pathlib import Path
from unittest.mock import Mock, patch
from core.hanvon_webscan import FeedActivity,scan_web

class Scan12(unittest.TestCase):
    def test_busy_disk(self):
        with tempfile.TemporaryDirectory() as tmp,patch('core.hanvon_webscan.time.monotonic',return_value=0) as clock:
            folder=Path(tmp)/'job'
            folder.mkdir()
            watch=FeedActivity(folder,Mock())
            for i in range(1,6):
                clock.return_value=i*100
                (folder/f'GradeDesk{i}.png').write_bytes(b'png')
                watch.tick()
            clock.return_value=861
            with self.assertRaisesRegex(ValueError,'6 分钟'):watch.tick()

    def test_recovery(self):
        def fail(ws,folder,*args):
            (folder/'GradeDesk0.png').write_bytes(b'data')
            raise ValueError('timeout')
        with tempfile.TemporaryDirectory() as tmp,patch.dict('os.environ',LOCALAPPDATA=tmp),patch('core.hanvon_webscan._connection'),patch('core.hanvon_webscan._read_scan',side_effect=fail):
            with self.assertRaisesRegex(ValueError,'保留了 1'):scan_web(tmp,[195,270],True,Mock())
            self.assertEqual(next(Path(tmp).rglob('GradeDesk0.png')).read_bytes(),b'data')
