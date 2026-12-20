import unittest
from types import SimpleNamespace
import fitz
from app import App
from core.engine import overlay_pdf
from core.review_fast import IssueQueue, batch_issues


class LiveWorkTests(unittest.TestCase):
    def test_grading_allows_review(self):
        app = SimpleNamespace(scan_busy=False, busy=True, grading_task=True)
        self.assertFalse(App.locked(app, allow_grading=True))

    def test_live_review(self):
        runs = [dict(submission=i, revision=1, results=[dict(page=1, verdict='needs_review')]) for i in range(3)]
        project = dict(revision=1, runs=runs, submissions=[dict(batch_id='a') for _ in runs])
        queue = IssueQueue(batch_issues(project, runs[0], {1, 2}))
        self.assertEqual(queue.remaining, 1)
        queue.extend(batch_issues(project, runs[0], {2}))
        self.assertIs(queue.current[0], runs[0])
        self.assertEqual(queue.remaining, 2)
        for run in runs[:2]:
            run['results'][0].update(verdict='correct', reviewed=True, mark_box=[.1,.1,.2,.2])
        self.assertIsNone(queue.advance())
        queue.extend(batch_issues(project, runs[0]))
        self.assertIs(queue.current[0], runs[2])

    def test_page_one_stream(self):
        rows = [dict(id=str(i), page=1, verdict=v, reviewed=True, mark_x=.9, mark_y=.2+i*.1,
                     answer_bbox=[.2,.2+i*.1,.3,.25+i*.1]) for i,v in enumerate(('correct','partial','incorrect'))]
        with fitz.open(stream=overlay_pdf(rows,[1],195,270),filetype='pdf') as doc:
            self.assertEqual(len(doc[0].get_contents()), 1)
            self.assertGreater(len(doc[0].get_drawings()), 3)
