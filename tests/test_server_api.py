import base64
import io
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from urllib import error as urlerror, request as urlrequest

from PIL import Image
import uvicorn

from server.app import create_app


def _http_json(base_url, path, *, method='GET', token=None, body=None):
    headers = {}
    if token:
        headers['Authorization'] = f'Bearer {token}'
    data = None
    if body is not None:
        headers['Content-Type'] = 'application/json'
        data = json.dumps(body, ensure_ascii=False).encode('utf-8')
    req = urlrequest.Request(base_url + path, data=data, headers=headers, method=method)
    try:
        with urlrequest.urlopen(req, timeout=5) as resp:
            return resp.status, json.loads(resp.read().decode('utf-8'))
    except urlerror.HTTPError as exc:
        payload = exc.read().decode('utf-8')
        return exc.code, json.loads(payload) if payload else {}


class LocalBackendTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.data_dir = Path(self.tmp.name) / 'data'
        self.token = 'test-secret-token-123'
        self.app = create_app(data_dir=self.data_dir, token=self.token)

        self.sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.sock.bind(('127.0.0.1', 0))
        self.sock.listen(32)
        port = self.sock.getsockname()[1]
        self.base_url = f'http://127.0.0.1:{port}'

        config = uvicorn.Config(self.app, host='127.0.0.1', port=port, log_level='error', access_log=False)
        self.server = uvicorn.Server(config)
        self.thread = threading.Thread(target=self.server.run, kwargs={'sockets': [self.sock]}, daemon=True)
        self.thread.start()
        self.addCleanup(self._stop_server)

        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            try:
                status, data = _http_json(self.base_url, '/api/health')
                if status == 200 and data.get('ok'):
                    break
            except OSError:
                time.sleep(0.05)
        else:
            self.fail('Local backend failed to start')

    def _stop_server(self):
        try:
            self.app.state.session.local_preferences.clear_models()
        except Exception:
            pass
        self.server.should_exit = True
        self.thread.join(timeout=5)
        self.sock.close()

    def test_auth_guard_and_system_info(self):
        status, _ = _http_json(self.base_url, '/api/system/info')
        self.assertEqual(status, 401)
        status, _ = _http_json(self.base_url, '/api/system/info', token='wrong')
        self.assertEqual(status, 401)
        status, info = _http_json(self.base_url, '/api/system/info', token=self.token)
        self.assertEqual(status, 200)
        self.assertEqual(len(info['steps']), 5)
        self.assertIn('A4 · 210 × 297 mm', info['papers'])

    def test_classes_roster_and_working_class(self):
        status, created = _http_json(self.base_url, '/api/classes', method='POST', token=self.token, body={'name': '五年级1班'})
        self.assertEqual(status, 200)
        cid = created['id']

        csv_path = Path(self.tmp.name) / 'roster.csv'
        csv_path.write_text('学号,姓名\n01,张三\n02,李四\n', encoding='utf-8-sig')
        status, imported = _http_json(
            self.base_url, f'/api/classes/{cid}/import-roster',
            method='POST', token=self.token, body={'path': str(csv_path)},
        )
        self.assertEqual(status, 200)
        self.assertEqual(imported['count'], 2)
        self.assertEqual([s['name'] for s in imported['students']], ['张三', '李四'])

        status, renamed = _http_json(self.base_url, f'/api/classes/{cid}', method='PATCH', token=self.token, body={'name': '五年级一班'})
        self.assertEqual(status, 200)
        self.assertEqual(renamed['classes'][0]['name'], '五年级一班')

        status, state = _http_json(
            self.base_url, '/api/projects/working-class',
            method='POST', token=self.token, body={'class_id': cid},
        )
        self.assertEqual(status, 200)
        self.assertEqual(state['working_class_id'], cid)

    def test_project_lifecycle_and_media_stream(self):
        buf = io.BytesIO()
        Image.new('RGB', (60, 80), (240, 248, 255)).save(buf, format='PNG')
        png_bytes = buf.getvalue()
        self.app.state.session.project['blank'].append({
            'name': '试卷正面',
            'image': base64.b64encode(png_bytes).decode('ascii'),
        })

        save_target = Path(self.tmp.name) / 'demo.gradedesk.json'
        status, saved = _http_json(
            self.base_url, '/api/projects/save',
            method='POST', token=self.token, body={'path': str(save_target)},
        )
        self.assertEqual(status, 200)
        self.assertEqual(saved['project']['name'], 'demo')
        self.assertEqual(saved['project']['counts']['blank_pages'], 1)

        status, recent = _http_json(self.base_url, '/api/projects/recent', token=self.token)
        self.assertEqual(status, 200)
        self.assertTrue(any(item['name'] == 'demo' for item in recent['items']))

        status, fresh = _http_json(self.base_url, '/api/projects/new', method='POST', token=self.token)
        self.assertEqual(status, 200)
        self.assertEqual(fresh['project']['counts']['blank_pages'], 0)

        status, reopened = _http_json(
            self.base_url, '/api/projects/open',
            method='POST', token=self.token, body={'path': str(save_target)},
        )
        self.assertEqual(status, 200)
        self.assertEqual(reopened['project']['counts']['blank_pages'], 1)

        # Verify media endpoint requires token and streams valid PNG
        req_unauth = urlrequest.Request(self.base_url + '/api/media/blank/0')
        with self.assertRaises(urlerror.HTTPError) as ctx:
            urlrequest.urlopen(req_unauth, timeout=5)
        self.assertEqual(ctx.exception.code, 401)

        with urlrequest.urlopen(f'{self.base_url}/api/media/blank/0?token={self.token}', timeout=5) as resp:
            self.assertEqual(resp.status, 200)
            self.assertEqual(resp.headers.get_content_type(), 'image/png')
            self.assertTrue(resp.read().startswith(b'\x89PNG'))

    def test_equipment_marks_and_models_settings(self):
        status, equip = _http_json(
            self.base_url, '/api/settings/equipment',
            method='PUT', token=self.token,
            body={'items': ['computer', 'printer'], 'paper': [195, 270]},
        )
        self.assertEqual(status, 200)
        self.assertEqual(equip['equipment']['paper'], [195, 270])

        status, marks = _http_json(
            self.base_url, '/api/settings/marks',
            method='PUT', token=self.token,
            body={'wrong': 'cross', 'hide_correct': True, 'check_pct': 110},
        )
        self.assertEqual(status, 200)
        self.assertEqual(marks['wrong'], 'cross')
        self.assertTrue(marks['hide_correct'])
        self.assertEqual(marks['check_pct'], 110)

        if os.name == 'nt' or sys.platform == 'darwin':
            status, models = _http_json(
                self.base_url, '/api/settings/models',
                method='PUT', token=self.token,
                body={'fields': {'mode_connection': '百炼官方', 'mode_flash_key': 'sk-test-local-only'}},
            )
            self.assertEqual(status, 200)
            self.assertTrue(models['configured'])
            self.assertEqual(models['fields']['mode_flash_key'], 'sk-test-local-only')

    def test_task_manager_and_sse_stream(self):
        tasks = self.app.state.tasks
        snap = tasks.submit('demo', lambda report, cancel: (report('处理中', 0.5), {'count': 3})[1])
        req = urlrequest.Request(
            f"{self.base_url}/api/tasks/{snap['id']}/events",
            headers={'Authorization': f'Bearer {self.token}'},
        )
        events = []
        with urlrequest.urlopen(req, timeout=5) as resp:
            for raw in resp:
                line = raw.decode('utf-8').strip()
                if line.startswith('data:'):
                    events.append(json.loads(line[5:].strip()))
        self.assertTrue(events)
        self.assertEqual(events[-1]['status'], 'done')
        self.assertEqual(events[-1]['result'], {'count': 3})

    def test_cli_handshake_emits_ready_json(self):
        proc = subprocess.Popen(
            [sys.executable, '-m', 'server.main', '--port', '0', '--data-dir', str(self.data_dir), '--token', 'cli-tok'],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
            cwd=str(Path(__file__).resolve().parent.parent),
        )
        try:
            line = proc.stdout.readline().strip()
            info = json.loads(line)
            self.assertTrue(info['ready'])
            self.assertGreater(info['port'], 0)
            base = f"http://{info['host']}:{info['port']}"
            deadline = time.monotonic() + 5
            ok = False
            while time.monotonic() < deadline:
                try:
                    status, data = _http_json(base, '/api/health')
                    if status == 200 and data.get('ok'):
                        ok = True
                        break
                except OSError:
                    time.sleep(0.05)
            self.assertTrue(ok)
        finally:
            proc.terminate()
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()
            if proc.stdout:
                proc.stdout.close()
            if proc.stderr:
                proc.stderr.close()

    def test_step1_step2_step3_full_workflow_and_mocked_grading(self):
        import fitz
        from unittest.mock import patch

        # 1. Create a 2-page blank PDF and a 4-page duplex student PDF
        blank_pdf = Path(self.tmp.name) / 'blank_duplex.pdf'
        with fitz.open() as doc:
            for label in ('Front Blank', 'Back Blank'):
                pg = doc.new_page(width=595, height=842)
                pg.insert_text((72, 72), label)
            doc.save(blank_pdf)

        student_pdf = Path(self.tmp.name) / 'students_duplex.pdf'
        with fitz.open() as doc:
            for label in ('S1 Front', 'S1 Back', 'S2 Front', 'S2 Back'):
                pg = doc.new_page(width=595, height=842)
                pg.insert_text((72, 72), label)
            doc.save(student_pdf)

        # Step 1: import blank PDF, rotate page 0, set options
        status, res = _http_json(
            self.base_url, '/api/setup/import', method='POST', token=self.token,
            body={'kind': 'blank', 'paths': [str(blank_pdf)], 'teacher_reference': True},
        )
        self.assertEqual(status, 200)
        self.assertEqual(len(res['setup']['blank']), 2)
        self.assertTrue(res['setup']['teacher_answers'])

        status, rot = _http_json(
            self.base_url, '/api/setup/pages/blank/0/rotate', method='POST', token=self.token,
        )
        self.assertEqual(status, 200)
        self.assertEqual(len(rot['setup']['blank']), 2)

        status, opts = _http_json(
            self.base_url, '/api/setup/options', method='PUT', token=self.token,
            body={'instructions': '严格按拼写判分', 'paper': [210, 297]},
        )
        self.assertEqual(status, 200)
        self.assertEqual(opts['setup']['instructions'], '严格按拼写判分')

        # Step 2: add two questions, adjust write_box, bulk confirm, approve layout
        for qid, page, ans in (('Q1', 1, 'apple'), ('Q2', 2, 'banana')):
            status, added = _http_json(
                self.base_url, '/api/questions', method='POST', token=self.token,
                body={
                    'id': qid, 'page': page, 'label': qid, 'type': '填空',
                    'prompt': f'Write {ans}', 'answer': ans, 'rubric': f'拼写为 {ans} 得满分',
                    'write_box': [0.2, 0.2, 0.5, 0.26],
                },
            )
            self.assertEqual(status, 200)
        self.assertEqual(len(added['questions']['items']), 2)

        status, updated = _http_json(
            self.base_url, '/api/questions/Q1', method='PUT', token=self.token,
            body={'write_box': [0.22, 0.21, 0.55, 0.27], 'number_bbox': [0.15, 0.21, 0.20, 0.26]},
        )
        self.assertEqual(status, 200)
        q1 = next(q for q in updated['questions']['items'] if q['id'] == 'Q1')
        self.assertEqual(q1['write_box'], [0.22, 0.21, 0.55, 0.27])

        status, bulk = _http_json(
            self.base_url, '/api/questions/bulk-confirm', method='POST', token=self.token, body={},
        )
        self.assertEqual(status, 200)
        self.assertEqual(bulk['confirmed'], 2)

        status, approved = _http_json(
            self.base_url, '/api/questions/approve-layout', method='POST', token=self.token,
        )
        self.assertEqual(status, 200)
        self.assertTrue(approved['questions']['layout_approved'])

        # Step 3: create class with 2 students, import duplex student PDF, commit batch, pair students
        status, cls = _http_json(self.base_url, '/api/classes', method='POST', token=self.token, body={'name': '六年级1班'})
        cid = cls['id']
        status, stu_res = _http_json(
            self.base_url, f'/api/classes/{cid}/students', method='PUT', token=self.token,
            body={'students': [{'number': '01', 'name': '王小明'}, {'number': '02', 'name': '李小红'}]},
        )
        self.assertEqual(status, 200)
        s1_id, s2_id = stu_res['students'][0]['id'], stu_res['students'][1]['id']

        status, pend = _http_json(
            self.base_url, '/api/batches/pending/import', method='POST', token=self.token,
            body={'side': 'duplex', 'paths': [str(student_pdf)]},
        )
        self.assertEqual(status, 200)
        self.assertEqual(pend['batches']['pending']['front_count'], 2)
        self.assertEqual(pend['batches']['pending']['back_count'], 2)

        status, committed = _http_json(
            self.base_url, '/api/batches/pending/commit', method='POST', token=self.token,
            body={'name': 'Unit1听写', 'class_id': cid},
        )
        self.assertEqual(status, 200)
        bid = committed['batch_id']
        self.assertEqual(committed['count'], 2)

        # Verify submission image streaming works
        with urlrequest.urlopen(f'{self.base_url}/api/media/submission/0/0?token={self.token}', timeout=5) as resp:
            self.assertEqual(resp.status, 200)
            self.assertTrue(resp.headers.get_content_type().startswith('image/'))

        # Save manual pairing
        status, paired = _http_json(
            self.base_url, f'/api/batches/{bid}/pairing', method='POST', token=self.token,
            body={'assignments': {'0': s1_id}, 'absent_student_ids': [s2_id]},
        )
        self.assertEqual(status, 200)
        sub0 = paired['batches']['batches'][0]['submissions'][0]
        self.assertEqual(sub0['student_name'], '王小明')

        # Run mocked grading task via SSE
        fake_conn = ({'provider': 'mock', 'url': 'https://mock.local/v1', 'model': 'mock-flash', 'key': 'k',
                      '_grading_mode': 'fast', 'timeout_seconds': 60, 'max_calls': 50, '_auto_max_calls': False,
                      'parallel_limit': 1, '_meter': {'calls': 0, 'tokens': 0}}, None, 'issues')
        fake_grade_result = {
            'results': [
                {'id': 'Q1', 'page': 1, 'verdict': 'correct', 'reviewed': False, 'mark_box': [0.22, 0.21, 0.28, 0.25], 'transcription': 'apple'},
                {'id': 'Q2', 'page': 2, 'verdict': 'incorrect', 'reviewed': False, 'mark_box': [0.2, 0.2, 0.3, 0.26], 'transcription': 'banan'},
            ],
            'auto_review_summary': {'attempted': 1, 'resolved': 1, 'remaining': 0},
        }
        with patch('server.workflow_ops._build_grade_connections', return_value=fake_conn), \
             patch('server.workflow_ops.grade_with_review', return_value=fake_grade_result):
            status, task_snap = _http_json(
                self.base_url, f'/api/batches/{bid}/grade', method='POST', token=self.token,
                body={'mode': 'fast', 'submission_index': 0},
            )
            self.assertEqual(status, 200)
            events = []
            with urlrequest.urlopen(f"{self.base_url}/api/tasks/{task_snap['id']}/events?token={self.token}", timeout=5) as resp:
                for raw in resp:
                    line = raw.decode('utf-8').strip()
                    if line.startswith('data:'):
                        events.append(json.loads(line[5:].strip()))
            self.assertEqual(events[-1]['status'], 'done')
            self.assertEqual(events[-1]['result']['completed'], 1)

        status, after = _http_json(self.base_url, '/api/batches', token=self.token)
        self.assertEqual(status, 200)
        self.assertTrue(after['batches'][0]['submissions'][0]['graded'])
        self.assertEqual(after['batches'][0]['submissions'][0]['correct_count'], 1)

    def test_step4_review_step5_print_reports_and_learning_archive(self):
        import fitz

        # Build a 1-page blank PDF and 1 student submission with 1 pending issue
        blank_pdf = Path(self.tmp.name) / 's1_blank.pdf'
        with fitz.open() as doc:
            pg = doc.new_page(width=595, height=842)
            pg.insert_text((72, 72), 'Unit 1 Quiz')
            doc.save(blank_pdf)

        status, _ = _http_json(
            self.base_url, '/api/setup/import', method='POST', token=self.token,
            body={'kind': 'blank', 'paths': [str(blank_pdf)]},
        )
        self.assertEqual(status, 200)

        for qid, ans, box in (('Q1', 'cat', [0.2, 0.2, 0.45, 0.25]), ('Q2', 'dog', [0.2, 0.35, 0.45, 0.4])):
            status, _ = _http_json(
                self.base_url, '/api/questions', method='POST', token=self.token,
                body={'id': qid, 'page': 1, 'label': qid, 'type': '拼写', 'prompt': qid,
                      'answer': ans, 'rubric': f'拼写 {ans} 得分', 'write_box': box, 'confirm': True},
            )
            self.assertEqual(status, 200)
        status, _ = _http_json(self.base_url, '/api/questions/approve-layout', method='POST', token=self.token)
        self.assertEqual(status, 200)

        status, cls = _http_json(self.base_url, '/api/classes', method='POST', token=self.token, body={'name': '三年级2班'})
        cid = cls['id']
        status, stu = _http_json(
            self.base_url, f'/api/classes/{cid}/students', method='PUT', token=self.token,
            body={'students': [{'number': '01', 'name': '张小华'}]},
        )
        sid = stu['students'][0]['id']

        status, _ = _http_json(
            self.base_url, '/api/batches/pending/import', method='POST', token=self.token,
            body={'side': 'fronts', 'paths': [str(blank_pdf)]},
        )
        self.assertEqual(status, 200)
        status, committed = _http_json(
            self.base_url, '/api/batches/pending/commit', method='POST', token=self.token,
            body={'name': '第一单元测验', 'class_id': cid},
        )
        bid = committed['batch_id']
        status, _ = _http_json(
            self.base_url, f'/api/batches/{bid}/pairing', method='POST', token=self.token,
            body={'assignments': {'0': sid}, 'absent_student_ids': []},
        )
        self.assertEqual(status, 200)

        # Inject a template-space run with 1 decided item and 1 pending issue
        sess = self.app.state.session
        front_page = sess.project['submissions'][0]['pages'][0]
        sess.project['runs'].append({
            'submission': 0,
            'revision': sess.project['revision'],
            'coordinate_space': 'template',
            'review_pages': {'1': front_page},
            'results': [
                {'id': 'Q1', 'page': 1, 'verdict': 'correct', 'reviewed': True, 'transcription': 'cat',
                 'mark_box': [0.22, 0.21, 0.28, 0.25], 'answer_bbox': [0.22, 0.21, 0.35, 0.25]},
                {'id': 'Q2', 'page': 1, 'verdict': 'needs_review', 'reviewed': False, 'transcription': 'dag',
                 'mark_box': [0.22, 0.36, 0.35, 0.40], 'answer_bbox': [0.22, 0.36, 0.35, 0.40]},
            ],
        })

        # Step 4: review state, media, update, undo restore, then finalize verdict & offset
        status, rstate = _http_json(self.base_url, '/api/review/state', token=self.token)
        self.assertEqual(status, 200)
        self.assertEqual(rstate['total_issues'], 1)
        self.assertEqual(rstate['issues'][0]['id'], 'Q2')

        with urlrequest.urlopen(f'{self.base_url}/api/media/review/0/1?token={self.token}', timeout=5) as resp:
            self.assertEqual(resp.status, 200)
            self.assertTrue(resp.headers.get_content_type().startswith('image/'))

        status, upd = _http_json(
            self.base_url, '/api/review/runs/0/items/Q2', method='PUT', token=self.token,
            body={'verdict': 'incorrect', 'mark_box': [0.24, 0.36, 0.36, 0.40], 'reviewed': True},
        )
        self.assertEqual(status, 200)
        self.assertEqual(upd['review']['total_issues'], 0)
        self.assertTrue(len(upd['review']['journal']) >= 1)

        # Undo restore should bring issue back
        status, restored = _http_json(
            self.base_url, '/api/review/runs/0/items/Q2/restore', method='POST', token=self.token,
            body=upd['before'],
        )
        self.assertEqual(status, 200)
        self.assertEqual(restored['review']['total_issues'], 1)

        # Finalize verdict so Step 5 is unblocked
        status, _ = _http_json(
            self.base_url, '/api/review/runs/0/items/Q2', method='PUT', token=self.token,
            body={'verdict': 'incorrect', 'reviewed': True},
        )
        self.assertEqual(status, 200)

        status, off = _http_json(
            self.base_url, '/api/review/batch-offset', method='POST', token=self.token,
            body={'batch_id': bid, 'side': 1, 'dx': 1.5, 'dy': -0.5},
        )
        self.assertEqual(status, 200)
        self.assertEqual(off['offset'], [1.5, -0.5])

        # Step 5: print state, calibration, export digital PDF, export overlay PDF, confirm job, report, scorecard, CSV
        status, pstate = _http_json(self.base_url, f'/api/print/state?batch_id={bid}', token=self.token)
        self.assertEqual(status, 200)
        self.assertTrue(pstate['faces'][0]['ready'])
        self.assertEqual(pstate['stats']['complete'], 1)

        status, cal = _http_json(
            self.base_url, '/api/print/calibration', method='PUT', token=self.token,
            body={'side': 1, 'shifts': [1.0, -2.0, 1.2, -1.8]},
        )
        self.assertEqual(status, 200)
        self.assertEqual(cal['shifts'], [1.0, -2.0, 1.2, -1.8])

        digital_out = Path(self.tmp.name) / 'graded_digital.pdf'
        status, dig = _http_json(
            self.base_url, '/api/print/export-digital', method='POST', token=self.token,
            body={'batch_id': bid, 'path': str(digital_out), 'annotated': True},
        )
        self.assertEqual(status, 200)
        self.assertTrue(digital_out.is_file() and digital_out.read_bytes().startswith(b'%PDF-'))

        overlay_dir = Path(self.tmp.name) / 'overlay_out'
        status, ov = _http_json(
            self.base_url, '/api/print/face-pdf', method='POST', token=self.token,
            body={'batch_id': bid, 'side': 1, 'action': 'export', 'folder': str(overlay_dir)},
        )
        self.assertEqual(status, 200)
        self.assertTrue(Path(ov['path']).is_file())

        status, conf = _http_json(
            self.base_url, f"/api/print/jobs/{ov['job']['id']}/confirm", method='POST', token=self.token,
        )
        self.assertEqual(status, 200)
        self.assertEqual(conf['state']['steps']['states'][4], '已完成')

        report_out = Path(self.tmp.name) / 'report.pdf'
        status, rep = _http_json(
            self.base_url, '/api/print/report', method='POST', token=self.token,
            body={'batch_id': bid, 'action': 'export', 'path': str(report_out)},
        )
        self.assertEqual(status, 200)
        self.assertTrue(report_out.is_file() and report_out.read_bytes().startswith(b'%PDF-'))

        scorecard_out = Path(self.tmp.name) / 'scorecard.pdf'
        status, sc = _http_json(
            self.base_url, '/api/print/scorecard', method='POST', token=self.token,
            body={'batch_id': bid, 'action': 'export', 'path': str(scorecard_out)},
        )
        self.assertEqual(status, 200)
        self.assertTrue(scorecard_out.is_file() and scorecard_out.read_bytes().startswith(b'%PDF-'))

        stats_csv = Path(self.tmp.name) / 'stats.csv'
        status, _ = _http_json(
            self.base_url, '/api/print/export-stats-csv', method='POST', token=self.token,
            body={'batch_id': bid, 'path': str(stats_csv)},
        )
        self.assertEqual(status, 200)
        self.assertIn('Q2', stats_csv.read_text(encoding='utf-8-sig'))

        # Learning archive & query & CSV export
        status, arch = _http_json(
            self.base_url, '/api/learning/archive', method='POST', token=self.token,
            body={'batch_id': bid, 'name': '第一单元测验', 'day': '2026-12-19'},
        )
        self.assertEqual(status, 200)
        self.assertEqual(arch['saved_rows'], 2)

        status, learn = _http_json(self.base_url, f'/api/learning/classes/{cid}', token=self.token)
        self.assertEqual(status, 200)
        self.assertEqual(learn['total_records'], 2)
        self.assertEqual(learn['wrong_count'], 1)

        learn_csv = Path(self.tmp.name) / 'learning.csv'
        status, _ = _http_json(
            self.base_url, '/api/learning/export-csv', method='POST', token=self.token,
            body={'class_id': cid, 'path': str(learn_csv)},
        )
        self.assertEqual(status, 200)
        self.assertTrue(learn_csv.is_file())


if __name__ == '__main__':
    unittest.main()
