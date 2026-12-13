import copy
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from core import print_output as output


class PrintReuseTest(unittest.TestCase):
    def test_reuse_and_invalidate(self):
        plan = [dict(batch_id='batch', paper_id=str(i), student=str(i), submission=i, sheet_no=i+1,
                     rows=[dict(id='q', page=1, verdict='correct', reviewed=True,
                                mark_box=[.2,.2,.25,.25], check_style='轻快勾')]) for i in range(2)]
        with TemporaryDirectory() as tmp, patch.object(output, 'default_print_dir', return_value=Path(tmp)/'index'):
            folder = Path(tmp)
            paper, offset = (195,270), (0,0)
            original = output.write_face_pdf(plan,1,paper,offset,folder)
            signature = output.build_print_signature(plan,1,paper,offset,None)
            output.remember_print_pdf(1, signature, original)
            with patch.object(output, '_RUNTIME', output.OrderedDict()):
                with patch.object(output,'overlay_pdf') as overlay, patch.object(output,'prepare_print_pdf') as prepare:
                    result, reused = output.print_artifact(plan,1,paper,offset,folder)
                    self.assertTrue(reused)
                    self.assertEqual(result, original)
                    overlay.assert_not_called()
                    prepare.assert_not_called()
            for update in ({'verdict':'incorrect'}, {'mark_box':[.3,.2,.35,.25]}, {'score_text':'10'}):
                changed = copy.deepcopy(plan)
                changed[0]['rows'][0].update(update)
                with patch.object(output,'write_face_pdf',wraps=output.write_face_pdf) as render:
                    self.assertFalse(output.print_artifact(changed,1,paper,offset,folder)[1])
                    render.assert_called_once()
            for changed, xy in ((list(reversed(plan)),offset),(plan,(1,0))):
                self.assertFalse(output.print_artifact(changed,1,paper,xy,folder)[1])
            original[0].write_bytes(b'%PDF-tampered')
            self.assertFalse(output.print_artifact(plan,1,paper,offset,folder)[1])
