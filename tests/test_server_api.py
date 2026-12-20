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


class AuditRegressionTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.data_dir = Path(self.tmp.name) / 'data'
        self.token = 'audit-token-456'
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

    def _make_blank_pdf(self, name: str, pages: int = 1) -> Path:
        import fitz

        path = Path(self.tmp.name) / name
        with fitz.open() as doc:
            for i in range(pages):
                pg = doc.new_page(width=595, height=842)
                pg.insert_text((72, 72), f'{name} page {i + 1}')
            doc.save(path)
        return path

    def _wait_task(self, task_id: str, timeout: float = 5.0):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            status, snap = _http_json(self.base_url, f'/api/tasks/{task_id}', token=self.token)
            self.assertEqual(status, 200)
            if snap['status'] in ('done', 'error', 'cancelled'):
                return snap
            time.sleep(0.03)
        self.fail(f'Task {task_id} did not finish within {timeout}s')

    def test_p0_cross_project_background_write_blocked(self):
        from unittest.mock import patch
        from core.project_store import new_project

        blank = self._make_blank_pdf('proj_a.pdf', 1)
        _http_json(self.base_url, '/api/setup/import', method='POST', token=self.token,
                   body={'kind': 'blank', 'paths': [str(blank)]})
        _http_json(self.base_url, '/api/questions', method='POST', token=self.token,
                   body={'id': 'Q1', 'page': 1, 'label': '1', 'type': '填空', 'prompt': 'p',
                         'answer': 'ok', 'rubric': 'ok', 'write_box': [0.2, 0.2, 0.5, 0.26], 'confirm': True})
        _http_json(self.base_url, '/api/questions/approve-layout', method='POST', token=self.token)
        _http_json(self.base_url, '/api/batches/pending/import', method='POST', token=self.token,
                   body={'side': 'fronts', 'paths': [str(blank)]})
        _, committed = _http_json(self.base_url, '/api/batches/pending/commit', method='POST', token=self.token,
                                  body={'name': 'BatchA'})
        bid = committed['batch_id']

        started = threading.Event()
        release = threading.Event()

        def slow_grade(*_args, **_kwargs):
            started.set()
            release.wait(timeout=3)
            return {
                'results': [{'id': 'Q1', 'page': 1, 'verdict': 'correct', 'reviewed': False,
                             'mark_box': [0.2, 0.2, 0.3, 0.25], 'transcription': 'ok'}],
                'auto_review_summary': {'attempted': 0, 'resolved': 0, 'remaining': 0},
            }

        fake_conn = ({'provider': 'mock', 'url': 'https://mock.local/v1', 'model': 'm', 'key': 'k',
                      '_grading_mode': 'fast', 'timeout_seconds': 60, 'max_calls': 10, '_auto_max_calls': False,
                      'parallel_limit': 1, '_meter': {'calls': 0, 'tokens': 0}}, None, 'issues')
        with patch('server.workflow_ops._build_grade_connections', return_value=fake_conn), \
             patch('server.workflow_ops.grade_with_review', side_effect=slow_grade):
            status, task = _http_json(self.base_url, f'/api/batches/{bid}/grade', method='POST', token=self.token,
                                      body={'mode': 'fast'})
            self.assertEqual(status, 200)
            self.assertTrue(started.wait(timeout=3))

            # Switching projects via API must be rejected with 409 while task is running
            switch_status, _ = _http_json(self.base_url, '/api/projects/new', method='POST', token=self.token)
            self.assertEqual(switch_status, 409)

            # Even if project memory is swapped forcibly, background task must NOT write into Project B
            sess = self.app.state.session
            project_b = new_project()
            with sess._lock:
                sess.project = project_b
                sess.project_generation += 1
            release.set()
            snap = self._wait_task(task['id'])
            self.assertEqual(snap['status'], 'cancelled')
            self.assertEqual(project_b.get('runs', []), [])

    def test_p0_consecutive_new_assignments_preserve_drafts(self):
        pdf1 = self._make_blank_pdf('draft1.pdf', 1)
        pdf2 = self._make_blank_pdf('draft2.pdf', 1)

        s, _ = _http_json(self.base_url, '/api/setup/import', method='POST', token=self.token,
                          body={'kind': 'blank', 'paths': [str(pdf1)]})
        self.assertEqual(s, 200)
        _http_json(self.base_url, '/api/questions', method='POST', token=self.token,
                   body={'id': 'QA', 'page': 1, 'label': '1', 'answer': 'alpha', 'rubric': 'r',
                         'write_box': [0.2, 0.2, 0.5, 0.26]})

        s, _ = _http_json(self.base_url, '/api/projects/new', method='POST', token=self.token)
        self.assertEqual(s, 200)
        _http_json(self.base_url, '/api/setup/import', method='POST', token=self.token,
                   body={'kind': 'blank', 'paths': [str(pdf2)]})
        _http_json(self.base_url, '/api/questions', method='POST', token=self.token,
                   body={'id': 'QB', 'page': 1, 'label': '1', 'answer': 'beta', 'rubric': 'r',
                         'write_box': [0.2, 0.2, 0.5, 0.26]})

        s, _ = _http_json(self.base_url, '/api/projects/new', method='POST', token=self.token)
        self.assertEqual(s, 200)

        _, recent = _http_json(self.base_url, '/api/projects/recent', token=self.token)
        paths = [item['path'] for item in recent['items']]
        self.assertEqual(len(set(paths)), 2)
        answers = {
            json.loads(Path(p).read_text(encoding='utf-8'))['questions'][0]['answer']
            for p in paths
        }
        self.assertEqual(answers, {'alpha', 'beta'})

    def test_p0_multisheet_excel_roster_preview_and_conflict_guard(self):
        from openpyxl import Workbook

        xlsx = Path(self.tmp.name) / 'multi_class.xlsx'
        wb = Workbook()
        ws1 = wb.active
        ws1.title = '三年级1班'
        ws1.append(['学号', '姓名'])
        ws1.append(['01', '甲同学'])
        ws2 = wb.create_sheet('三年级2班')
        ws2.append(['学号', '姓名'])
        ws2.append(['01', '乙同学'])
        ws2.append(['02', '丙同学'])
        wb.save(xlsx)

        _, created = _http_json(self.base_url, '/api/classes', method='POST', token=self.token,
                                body={'name': '三年级2班'})
        cid = created['id']
        _http_json(self.base_url, f'/api/classes/{cid}/students', method='PUT', token=self.token,
                   body={'students': [{'number': '01', 'name': '原学生'}]})

        # Multi-sheet import without sheet_name must be rejected
        s, _ = _http_json(self.base_url, f'/api/classes/{cid}/import-roster', method='POST', token=self.token,
                          body={'path': str(xlsx)})
        self.assertEqual(s, 400)

        # Preview returns both sheets and conflicts
        s, prev = _http_json(self.base_url, f'/api/classes/{cid}/preview-roster', method='POST', token=self.token,
                             body={'path': str(xlsx)})
        self.assertEqual(s, 200)
        self.assertEqual(len(prev['sheets']), 2)
        sheet2 = next(sh for sh in prev['sheets'] if sh['name'] == '三年级2班')
        self.assertEqual(sheet2['count'], 2)
        self.assertEqual(len(sheet2['conflicts']), 1)
        self.assertEqual(sheet2['conflicts'][0]['previous_name'], '原学生')
        self.assertEqual(sheet2['conflicts'][0]['incoming_name'], '乙同学')

        # Conflict without allow_conflicts must be rejected
        s, _ = _http_json(self.base_url, f'/api/classes/{cid}/import-roster', method='POST', token=self.token,
                          body={'path': str(xlsx), 'sheet_name': '三年级2班'})
        self.assertEqual(s, 400)

        # Explicit allow_conflicts succeeds
        s, imp = _http_json(self.base_url, f'/api/classes/{cid}/import-roster', method='POST', token=self.token,
                            body={'path': str(xlsx), 'sheet_name': '三年级2班', 'allow_conflicts': True})
        self.assertEqual(s, 200)
        self.assertEqual(imp['sheet'], '三年级2班')
        self.assertEqual(imp['count'], 2)

    def test_p0_duplex_pdf_interleaves_and_single_face_rejects_duplex(self):
        import fitz

        blank = self._make_blank_pdf('dup_blank.pdf', 2)
        students = self._make_blank_pdf('dup_students.pdf', 4)

        _http_json(self.base_url, '/api/setup/import', method='POST', token=self.token,
                   body={'kind': 'blank', 'paths': [str(blank)]})
        for qid, pg in (('Q1', 1), ('Q2', 2)):
            _http_json(self.base_url, '/api/questions', method='POST', token=self.token,
                       body={'id': qid, 'page': pg, 'label': qid, 'type': '填空', 'answer': 'a', 'rubric': 'r',
                             'write_box': [0.2, 0.2, 0.5, 0.26], 'confirm': True})
        _http_json(self.base_url, '/api/questions/approve-layout', method='POST', token=self.token)
        _http_json(self.base_url, '/api/batches/pending/import', method='POST', token=self.token,
                   body={'side': 'duplex', 'paths': [str(students)]})
        _, committed = _http_json(self.base_url, '/api/batches/pending/commit', method='POST', token=self.token,
                                  body={'name': '双面测试批'})
        bid = committed['batch_id']

        sess = self.app.state.session
        for idx in (0, 1):
            pages = sess.project['submissions'][idx]['pages']
            sess.project['runs'].append({
                'submission': idx,
                'revision': sess.project['revision'],
                'coordinate_space': 'template',
                'review_pages': {'1': pages[0], '2': pages[1]},
                'results': [
                    {'id': 'Q1', 'page': 1, 'verdict': 'correct', 'reviewed': True, 'teacher_verdict': True,
                     'mark_box': [0.22, 0.21, 0.30, 0.26], 'answer_bbox': [0.22, 0.21, 0.30, 0.26]},
                    {'id': 'Q2', 'page': 2, 'verdict': 'incorrect', 'reviewed': True, 'teacher_verdict': True,
                     'mark_box': [0.22, 0.21, 0.30, 0.26], 'answer_bbox': [0.22, 0.21, 0.30, 0.26]},
                ],
            })

        # Single-face print must reject duplex mode
        s, _ = _http_json(self.base_url, '/api/print/face-pdf', method='POST', token=self.token,
                          body={'batch_id': bid, 'side': 1, 'action': 'print', 'mode': 'duplexlong'})
        self.assertEqual(s, 400)

        # Duplex export must interleave Front1, Back1, Front2, Back2 -> 4 pages
        out_dir = Path(self.tmp.name) / 'duplex_out'
        s, res = _http_json(self.base_url, '/api/print/duplex-pdf', method='POST', token=self.token,
                            body={'batch_id': bid, 'action': 'export', 'folder': str(out_dir), 'mode': 'duplexlong'})
        self.assertEqual(s, 200)
        pdf_path = Path(res['path'])
        self.assertTrue(pdf_path.is_file())
        with fitz.open(pdf_path) as doc:
            self.assertEqual(len(doc), 4)
            prefs = doc.xref_get_key(doc.pdf_catalog(), 'ViewerPreferences')
            self.assertIn('DuplexFlipLongEdge', prefs[1])
            self.assertIn('/PrintScaling/None', prefs[1].replace(' ', ''))

    def test_p1_manual_box_bulk_confirm_offset_and_verdict(self):
        blank = self._make_blank_pdf('p1_blank.pdf', 1)
        _http_json(self.base_url, '/api/setup/import', method='POST', token=self.token,
                   body={'kind': 'blank', 'paths': [str(blank)]})
        _http_json(self.base_url, '/api/questions', method='POST', token=self.token,
                   body={'id': 'Q1', 'page': 1, 'label': '1', 'type': '选择', 'answer': 'A', 'rubric': '选A',
                         'write_box': [0.1, 0.1, 0.2, 0.15], 'confirm': True})

        # Inject stale auto-layout fields then move write_box manually
        sess = self.app.state.session
        q = sess.project['questions'][0]
        q.update(
            read_region=[0.1, 0.1, 0.2, 0.15],
            choice_slot_box=[0.11, 0.11, 0.19, 0.14],
            slot_box=[0.11, 0.11, 0.19, 0.14],
            ink_row_y=0.125,
            auto_layout_note='old',
        )
        rev_before_geom = sess.project['revision']
        s, upd = _http_json(self.base_url, '/api/questions/Q1', method='PUT', token=self.token,
                            body={'write_box': [0.6, 0.6, 0.8, 0.7]})
        self.assertEqual(s, 200)
        q_after = sess.project['questions'][0]
        self.assertEqual(q_after['layout_source'], 'manual')
        self.assertAlmostEqual(q_after['anchor'][0], 0.7)
        self.assertAlmostEqual(q_after['anchor'][1], 0.65)
        for stale_key in ('read_region', 'choice_slot_box', 'slot_box', 'ink_row_y', 'auto_layout_note'):
            self.assertNotIn(stale_key, q_after)
        self.assertEqual(sess.project['revision'], rev_before_geom)

        # Repeated bulk confirm must NOT bump revision
        rev_before_bulk = sess.project['revision']
        s, bulk = _http_json(self.base_url, '/api/questions/bulk-confirm', method='POST', token=self.token, body={})
        self.assertEqual(s, 200)
        self.assertEqual(bulk['confirmed'], 1)
        self.assertEqual(sess.project['revision'], rev_before_bulk)

        # Ambiguous revision_state cleared when teacher confirms verdict + position
        _http_json(self.base_url, '/api/questions/approve-layout', method='POST', token=self.token)
        _http_json(self.base_url, '/api/batches/pending/import', method='POST', token=self.token,
                   body={'side': 'fronts', 'paths': [str(blank)]})
        _, committed = _http_json(self.base_url, '/api/batches/pending/commit', method='POST', token=self.token,
                                  body={'name': 'P1Batch'})
        bid = committed['batch_id']
        page0 = sess.project['submissions'][0]['pages'][0]
        sess.project['runs'].append({
            'submission': 0,
            'revision': sess.project['revision'],
            'coordinate_space': 'template',
            'review_pages': {'1': page0},
            'results': [{
                'id': 'Q1', 'page': 1, 'verdict': 'needs_review', 'reviewed': False,
                'revision_state': 'ambiguous', 'position_pending': True, 'geometry_review': True,
                'mark_box': [0.62, 0.62, 0.72, 0.68], 'answer_bbox': [0.62, 0.62, 0.72, 0.68],
            }],
        })
        s, rupd = _http_json(self.base_url, '/api/review/runs/0/items/Q1', method='PUT', token=self.token,
                             body={'verdict': 'correct', 'confirm_position': True, 'reviewed': True})
        self.assertEqual(s, 200)
        item = rupd['run']['items'][0]
        self.assertTrue(item['reviewed'])
        self.assertFalse(item['position_pending'])
        self.assertFalse(item['geometry_review'])
        self.assertFalse(item['issue'])
        self.assertFalse(item['output_issue'])
        self.assertTrue(sess.project['runs'][0]['results'][0].get('teacher_verdict'))

        # Offset must NOT double-count global offset
        sess.project.setdefault('settings', {})['printer_offset'] = [2.0, 0.0]
        s, off1 = _http_json(self.base_url, '/api/review/batch-offset', method='POST', token=self.token,
                             body={'batch_id': bid, 'side': 1, 'dx': 0.5, 'dy': 0.0})
        self.assertEqual(s, 200)
        self.assertEqual(off1['offset'], [2.5, 0.0])
        s, off2 = _http_json(self.base_url, '/api/review/batch-offset', method='POST', token=self.token,
                             body={'batch_id': bid, 'side': 1, 'dx': 0.5, 'dy': 0.0})
        self.assertEqual(s, 200)
        self.assertEqual(off2['offset'], [3.0, 0.0])

    def test_p1_token_budget_and_regrade_auto_approved(self):
        from core.regrade import hand_checked, merge_results
        from core.spending import SpendingStop, network_attempts
        from server.workflow_ops import _build_base_config

        sess = self.app.state.session
        sess.model_profile['fields']['token_limit'] = '10'
        cfg_low = _build_base_config(sess)
        self.assertEqual(cfg_low['token_stop'], 10)
        lock = threading.Lock()
        with self.assertRaises(SpendingStop):
            network_attempts(cfg_low, 'p', [], lambda *a: ('ok', {'usage': {'total_tokens': 0}}),
                             {'calls': 0, 'tokens': 11}, lock)

        sess.model_profile['fields']['token_limit'] = '5000000'
        cfg_high = _build_base_config(sess)
        self.assertEqual(cfg_high['token_stop'], 5_000_000)
        out, _ = network_attempts(cfg_high, 'p', [], lambda *a: ('ok', {'usage': {'total_tokens': 1}}),
                                  {'calls': 0, 'tokens': 100_001}, lock)
        self.assertEqual(out, 'ok')

        # Auto-approved rows must NOT block full regrade while teacher_verdict rows stay preserved
        old_run = {
            'coordinate_space': 'template',
            'results': [
                {'id': 'Q1', 'page': 1, 'verdict': 'correct', 'reviewed': True, 'auto_approved': True,
                 'mark_box': [0.2, 0.2, 0.3, 0.25]},
                {'id': 'Q2', 'page': 1, 'verdict': 'correct', 'reviewed': True, 'teacher_verdict': True,
                 'mark_box': [0.2, 0.4, 0.3, 0.45]},
            ],
            'auto_review_summary': {'attempted': 0, 'resolved': 0, 'remaining': 0},
        }
        self.assertFalse(hand_checked(old_run['results'][0]))
        self.assertTrue(hand_checked(old_run['results'][1]))
        fresh_run = {
            'coordinate_space': 'template',
            'results': [
                {'id': 'Q1', 'page': 1, 'verdict': 'incorrect', 'reviewed': False,
                 'mark_box': [0.2, 0.2, 0.3, 0.25]},
                {'id': 'Q2', 'page': 1, 'verdict': 'incorrect', 'reviewed': False,
                 'mark_box': [0.2, 0.4, 0.3, 0.45]},
            ],
            'auto_review_summary': {'attempted': 0, 'resolved': 0, 'remaining': 0},
        }
        qs = [
            {'id': 'Q1', 'page': 1, 'write_box': [0.2, 0.2, 0.4, 0.26]},
            {'id': 'Q2', 'page': 1, 'write_box': [0.2, 0.4, 0.4, 0.46]},
        ]
        merged = merge_results(old_run, fresh_run, None, qs, [210, 297], preserve_teacher=True)
        by_id = {r['id']: r for r in merged['results']}
        self.assertEqual(by_id['Q1']['verdict'], 'incorrect')
        self.assertEqual(by_id['Q2']['verdict'], 'correct')

    def test_p2_review_sidecar_double_save_conflict_icon_and_version(self):
        from PIL import Image
        from core.project_store import write_review_edits
        from core.version import APP_VERSION

        blank = self._make_blank_pdf('p2_blank.pdf', 1)
        _http_json(self.base_url, '/api/setup/import', method='POST', token=self.token,
                   body={'kind': 'blank', 'paths': [str(blank)]})
        _http_json(self.base_url, '/api/questions', method='POST', token=self.token,
                   body={'id': 'Q1', 'page': 1, 'label': '1', 'answer': 'ok', 'rubric': 'r',
                         'write_box': [0.2, 0.2, 0.5, 0.26], 'confirm': True})
        sess = self.app.state.session
        sess.project['runs'].append({
            'submission': 0, 'revision': sess.project['revision'], 'time': '2026-12-19 10:00:00',
            'model': 'm', 'coordinate_space': 'template',
            'results': [{'id': 'Q1', 'page': 1, 'verdict': 'correct', 'reviewed': True,
                         'mark_box': [0.2, 0.2, 0.3, 0.25]}],
        })

        target = Path(self.tmp.name) / 'sidecar_test.gradedesk.json'
        s, _ = _http_json(self.base_url, '/api/projects/save', method='POST', token=self.token,
                          body={'path': str(target)})
        self.assertEqual(s, 200)

        write_review_edits(
            target, sess.project, sess.project['runs'][0],
            [{'id': 'Q1', 'page': 1, 'verdict': 'incorrect', 'reviewed': True, 'teacher_verdict': True,
              'mark_box': [0.2, 0.2, 0.3, 0.25]}],
        )
        sidecar = target.with_name(target.name + '.review.json')
        self.assertTrue(sidecar.exists())

        # Open project with .review.json sidecar, then save twice cleanly
        s, opened = _http_json(self.base_url, '/api/projects/open', method='POST', token=self.token,
                               body={'path': str(target)})
        self.assertEqual(s, 200)
        self.assertTrue(opened['project']['dirty'])
        s1, _ = _http_json(self.base_url, '/api/projects/save', method='POST', token=self.token, body={})
        self.assertEqual(s1, 200)
        self.assertFalse(sidecar.exists())
        s2, _ = _http_json(self.base_url, '/api/projects/save', method='POST', token=self.token, body={})
        self.assertEqual(s2, 200)

        # External modification must trigger 409 conflict protection
        raw = json.loads(target.read_text(encoding='utf-8'))
        raw['external_marker'] = 'keep-me'
        target.write_text(json.dumps(raw, ensure_ascii=False), encoding='utf-8')
        sc, _ = _http_json(self.base_url, '/api/projects/save', method='POST', token=self.token, body={})
        self.assertEqual(sc, 409)
        self.assertEqual(json.loads(target.read_text(encoding='utf-8')).get('external_marker'), 'keep-me')

        # Windows icon.ico and unified version metadata
        repo = Path(__file__).resolve().parent.parent
        ico = repo / 'desktop' / 'src-tauri' / 'icons' / 'icon.ico'
        self.assertTrue(ico.is_file())
        with Image.open(ico) as im:
            self.assertGreaterEqual(len(im.info.get('sizes', ())), 4)
        tauri_conf = json.loads((repo / 'desktop' / 'src-tauri' / 'tauri.conf.json').read_text(encoding='utf-8'))
        self.assertIn('icons/icon.ico', tauri_conf['bundle']['icon'])
        self.assertEqual(tauri_conf['version'], APP_VERSION)
        _, info = _http_json(self.base_url, '/api/system/info', token=self.token)
        self.assertEqual(info['version'], APP_VERSION)

    def test_p0_import_pdf_blocks_switch_and_cannot_overwrite_other_project(self):
        from unittest.mock import patch
        from core.engine import load_pages as real_load_pages
        from core.project_store import new_project

        pdf_a = self._make_blank_pdf('import_a.pdf', 1)
        pdf_b = self._make_blank_pdf('import_b.pdf', 1)

        # Save Project B first so we can attempt opening it mid-import
        _http_json(self.base_url, '/api/setup/import', method='POST', token=self.token,
                   body={'kind': 'blank', 'paths': [str(pdf_b)]})
        _http_json(self.base_url, '/api/questions', method='POST', token=self.token,
                   body={'id': 'QB1', 'page': 1, 'label': '1', 'answer': 'keep_b', 'rubric': 'r',
                         'write_box': [0.2, 0.2, 0.5, 0.26], 'confirm': True})
        path_b = Path(self.tmp.name) / 'proj_b.gradedesk.json'
        _http_json(self.base_url, '/api/projects/save', method='POST', token=self.token,
                   body={'path': str(path_b)})

        # Start Project A
        _http_json(self.base_url, '/api/projects/new', method='POST', token=self.token)

        entered = threading.Event()
        release = threading.Event()

        def slow_load(path):
            entered.set()
            release.wait(timeout=3)
            return real_load_pages(path)

        result_holder = {}

        def do_import():
            result_holder['resp'] = _http_json(
                self.base_url, '/api/setup/import', method='POST', token=self.token,
                body={'kind': 'blank', 'paths': [str(pdf_a)]},
            )

        with patch('server.workflow_ops.load_pages', side_effect=slow_load):
            t = threading.Thread(target=do_import)
            t.start()
            self.assertTrue(entered.wait(timeout=3))

            # Opening Project B during import MUST return 409
            sw_status, _ = _http_json(self.base_url, '/api/projects/open', method='POST', token=self.token,
                                      body={'path': str(path_b)})
            self.assertEqual(sw_status, 409)

            # Even if memory swaps forcibly, import must fail with 409 and leave Project B intact
            sess = self.app.state.session
            forced_b = new_project()
            forced_b['questions'] = [{'id': 'KEEP', 'page': 1, 'answer': 'stay'}]
            with sess._lock:
                sess.project = forced_b
                sess.project_generation += 1
            release.set()
            t.join(timeout=3)

        self.assertEqual(result_holder['resp'][0], 409)
        self.assertEqual(forced_b['questions'], [{'id': 'KEEP', 'page': 1, 'answer': 'stay'}])
        self.assertEqual(forced_b.get('blank', []), [])

    def test_p0_external_review_sidecar_preserved_on_offset_save(self):
        from core.project_store import write_review_edits

        blank = self._make_blank_pdf('sidecar_race.pdf', 1)
        _http_json(self.base_url, '/api/setup/import', method='POST', token=self.token,
                   body={'kind': 'blank', 'paths': [str(blank)]})
        _http_json(self.base_url, '/api/questions', method='POST', token=self.token,
                   body={'id': 'Q1', 'page': 1, 'label': '1', 'answer': 'ok', 'rubric': 'r',
                         'write_box': [0.2, 0.2, 0.5, 0.26], 'confirm': True})
        _http_json(self.base_url, '/api/questions/approve-layout', method='POST', token=self.token)
        _http_json(self.base_url, '/api/batches/pending/import', method='POST', token=self.token,
                   body={'side': 'fronts', 'paths': [str(blank)]})
        _, committed = _http_json(self.base_url, '/api/batches/pending/commit', method='POST', token=self.token,
                                  body={'name': 'SidecarBatch'})
        bid = committed['batch_id']
        sess = self.app.state.session
        sess.project['layout_engine_version'] = 86
        page0 = sess.project['submissions'][0]['pages'][0]
        sess.project['runs'].append({
            'submission': 0, 'revision': sess.project['revision'], 'time': '2026-12-19 10:30:00',
            'model': 'm', 'coordinate_space': 'template', 'review_pages': {'1': page0},
            'results': [{'id': 'Q1', 'page': 1, 'verdict': 'correct', 'reviewed': True,
                         'mark_box': [0.2, 0.2, 0.3, 0.25]}],
        })
        proj_path = Path(self.tmp.name) / 'race_test.gradedesk.json'
        _http_json(self.base_url, '/api/projects/save', method='POST', token=self.token,
                   body={'path': str(proj_path)})
        _http_json(self.base_url, '/api/projects/open', method='POST', token=self.token,
                   body={'path': str(proj_path)})

        # Simulate another window writing a teacher edit into .review.json
        write_review_edits(
            proj_path, sess.project, sess.project['runs'][0],
            [{'id': 'Q1', 'page': 1, 'verdict': 'incorrect', 'reviewed': True, 'teacher_verdict': True,
              'mark_box': [0.2, 0.2, 0.3, 0.25]}],
        )
        sidecar = proj_path.with_name(proj_path.name + '.review.json')
        self.assertTrue(sidecar.exists())

        # Current window adjusting print offset MUST get 409 and MUST NOT delete .review.json
        s, _ = _http_json(self.base_url, '/api/review/batch-offset', method='POST', token=self.token,
                          body={'batch_id': bid, 'side': 1, 'dx': 0.5, 'dy': 0.0})
        self.assertEqual(s, 409)
        self.assertTrue(sidecar.exists())
        self.assertFalse(sess.dirty)

        # Reopening merges the preserved edit from Window 2
        s, _ = _http_json(self.base_url, '/api/projects/open', method='POST', token=self.token,
                          body={'path': str(proj_path)})
        self.assertEqual(s, 200)
        self.assertEqual(sess.project['runs'][0]['results'][0]['verdict'], 'incorrect')

    def test_p1_manual_mark_box_preserved_in_exported_pdf(self):
        import fitz

        blank = self._make_blank_pdf('manual_mark.pdf', 1)
        _http_json(self.base_url, '/api/setup/import', method='POST', token=self.token,
                   body={'kind': 'blank', 'paths': [str(blank)]})
        _http_json(self.base_url, '/api/questions', method='POST', token=self.token,
                   body={'id': 'Q1', 'page': 1, 'label': '1', 'type': '填空', 'answer': 'ok', 'rubric': 'r',
                         'write_box': [0.18, 0.20, 0.30, 0.26], 'confirm': True})
        _http_json(self.base_url, '/api/questions/approve-layout', method='POST', token=self.token)
        _http_json(self.base_url, '/api/batches/pending/import', method='POST', token=self.token,
                   body={'side': 'fronts', 'paths': [str(blank)]})
        _, committed = _http_json(self.base_url, '/api/batches/pending/commit', method='POST', token=self.token,
                                  body={'name': 'MarkBatch'})
        bid = committed['batch_id']
        sess = self.app.state.session
        sess.project['layout_engine_version'] = 86
        page0 = sess.project['submissions'][0]['pages'][0]
        sess.project['runs'].append({
            'submission': 0, 'revision': sess.project['revision'], 'coordinate_space': 'template',
            'review_pages': {'1': page0},
            'results': [{'id': 'Q1', 'page': 1, 'verdict': 'correct', 'reviewed': True,
                         'mark_box': [0.22, 0.21, 0.28, 0.25]}],
        })

        # Teacher manually moves the checkmark to ~65% page width
        s, _ = _http_json(self.base_url, '/api/review/runs/0/items/Q1', method='PUT', token=self.token,
                          body={'verdict': 'correct', 'mark_box': [0.63, 0.20, 0.67, 0.26], 'reviewed': True})
        self.assertEqual(s, 200)

        out_dir = Path(self.tmp.name) / 'mark_out'
        s, res = _http_json(self.base_url, '/api/print/face-pdf', method='POST', token=self.token,
                            body={'batch_id': bid, 'side': 1, 'action': 'export', 'folder': str(out_dir)})
        self.assertEqual(s, 200)
        with fitz.open(res['path']) as doc:
            page = doc[0]
            drawings = page.get_drawings()
            self.assertTrue(drawings)
            xs = [d['rect'].x0 for d in drawings] + [d['rect'].x1 for d in drawings]
            center_ratio = ((min(xs) + max(xs)) / 2) / page.rect.width
            self.assertGreater(center_ratio, 0.55)
            self.assertLess(center_ratio, 0.75)

    def test_p1_write_box_change_blocks_print_and_regrades_only_affected_question(self):
        from unittest.mock import patch

        blank = self._make_blank_pdf('regrade_region.pdf', 1)
        _http_json(self.base_url, '/api/setup/import', method='POST', token=self.token,
                   body={'kind': 'blank', 'paths': [str(blank)]})
        _http_json(self.base_url, '/api/questions', method='POST', token=self.token,
                   body={'id': 'Q1', 'page': 1, 'label': '1', 'type': '填空', 'answer': 'apple', 'rubric': 'r',
                         'write_box': [0.10, 0.10, 0.30, 0.16], 'confirm': True})
        _http_json(self.base_url, '/api/questions', method='POST', token=self.token,
                   body={'id': 'Q2', 'page': 1, 'label': '2', 'type': '填空', 'answer': 'banana', 'rubric': 'r',
                         'write_box': [0.10, 0.40, 0.30, 0.46], 'confirm': True})
        _http_json(self.base_url, '/api/questions/approve-layout', method='POST', token=self.token)
        _http_json(self.base_url, '/api/batches/pending/import', method='POST', token=self.token,
                   body={'side': 'fronts', 'paths': [str(blank)]})
        _, committed = _http_json(self.base_url, '/api/batches/pending/commit', method='POST', token=self.token,
                                  body={'name': 'RegionBatch'})
        bid = committed['batch_id']
        sess = self.app.state.session
        sess.project['layout_engine_version'] = 86
        page0 = sess.project['submissions'][0]['pages'][0]
        sess.project['runs'].append({
            'submission': 0, 'revision': sess.project['revision'], 'coordinate_space': 'template',
            'pipeline_version': 121,
            'review_pages': {'1': page0},
            'registrations': {'1': {'alignment_checked': True}},
            'results': [
                {'id': 'Q1', 'page': 1, 'verdict': 'correct', 'reviewed': True, 'auto_approved': True,
                 'transcription': 'apple', 'mark_box': [0.22, 0.11, 0.28, 0.15]},
                {'id': 'Q2', 'page': 1, 'verdict': 'correct', 'reviewed': True, 'teacher_verdict': True,
                 'transcription': 'banana', 'mark_box': [0.22, 0.41, 0.28, 0.45]},
            ],
            'auto_review_summary': {'attempted': 0, 'resolved': 0, 'remaining': 0},
        })
        rev_before = sess.project['revision']

        # Move Q1's write_box to a completely different area and confirm
        s, _ = _http_json(self.base_url, '/api/questions/Q1', method='PUT', token=self.token,
                          body={'write_box': [0.55, 0.70, 0.85, 0.78], 'confirm': True})
        self.assertEqual(s, 200)
        self.assertEqual(sess.project['revision'], rev_before)

        # Even after re-approving layout, face 1 MUST stay blocked until Q1 is regraded
        s, _ = _http_json(self.base_url, '/api/questions/approve-layout', method='POST', token=self.token)
        self.assertEqual(s, 200)
        _, pstate = _http_json(self.base_url, f'/api/print/state?batch_id={bid}', token=self.token)
        self.assertFalse(pstate['faces'][0]['ready'])

        seen_only_ids = []

        def fake_grade(*_args, **kwargs):
            seen_only_ids.append(kwargs.get('only_ids'))
            return {
                'coordinate_space': 'template',
                'results': [{'id': 'Q1', 'page': 1, 'verdict': 'incorrect', 'reviewed': False,
                             'transcription': 'orange', 'mark_box': [0.55, 0.70, 0.85, 0.78]}],
                'auto_review_summary': {'attempted': 0, 'resolved': 0, 'remaining': 0},
            }

        fake_conn = ({'provider': 'mock', 'url': 'https://mock.local/v1', 'model': 'm', 'key': 'k',
                      '_grading_mode': 'fast', 'timeout_seconds': 60, 'max_calls': 10, '_auto_max_calls': False,
                      'parallel_limit': 1, '_meter': {'calls': 0, 'tokens': 0}}, None, 'issues')
        with patch('server.workflow_ops._build_grade_connections', return_value=fake_conn), \
             patch('server.workflow_ops.grade_with_review', side_effect=fake_grade):
            s, task = _http_json(self.base_url, f'/api/batches/{bid}/grade', method='POST', token=self.token,
                                 body={'mode': 'fast'})
            self.assertEqual(s, 200)
            snap = self._wait_task(task['id'])
            self.assertEqual(snap['status'], 'done')
            self.assertEqual(snap['result']['completed'], 1)

        self.assertEqual(seen_only_ids, [{'Q1'}])
        latest = {r['id']: r for r in sess.project['runs'][-1]['results']}
        self.assertEqual(latest['Q1']['verdict'], 'incorrect')
        self.assertFalse(latest['Q1'].get('region_stale'))
        self.assertEqual(latest['Q2']['verdict'], 'correct')
        self.assertTrue(latest['Q2'].get('teacher_verdict'))
        _, pstate_after = _http_json(self.base_url, f'/api/print/state?batch_id={bid}', token=self.token)
        self.assertTrue(pstate_after['faces'][0]['ready'])

    def test_p2_duplex_print_confirmation_marks_step5_done(self):
        for mode in ('duplexlong', 'duplexshort'):
            with self.subTest(mode=mode):
                _http_json(self.base_url, '/api/projects/new', method='POST', token=self.token)
                blank = self._make_blank_pdf(f'step5_{mode}_b.pdf', 2)
                students = self._make_blank_pdf(f'step5_{mode}_s.pdf', 2)
                _http_json(self.base_url, '/api/setup/import', method='POST', token=self.token,
                           body={'kind': 'blank', 'paths': [str(blank)]})
                for qid, pg in (('Q1', 1), ('Q2', 2)):
                    _http_json(self.base_url, '/api/questions', method='POST', token=self.token,
                               body={'id': qid, 'page': pg, 'label': qid, 'type': '填空', 'answer': 'a', 'rubric': 'r',
                                     'write_box': [0.2, 0.2, 0.5, 0.26], 'confirm': True})
                _http_json(self.base_url, '/api/questions/approve-layout', method='POST', token=self.token)
                _http_json(self.base_url, '/api/batches/pending/import', method='POST', token=self.token,
                           body={'side': 'duplex', 'paths': [str(students)]})
                _, committed = _http_json(self.base_url, '/api/batches/pending/commit', method='POST', token=self.token,
                                          body={'name': f'Batch-{mode}'})
                bid = committed['batch_id']
                sess = self.app.state.session
                pages = sess.project['submissions'][0]['pages']
                sess.project['runs'].append({
                    'submission': 0, 'revision': sess.project['revision'], 'coordinate_space': 'template',
                    'review_pages': {'1': pages[0], '2': pages[1]},
                    'results': [
                        {'id': 'Q1', 'page': 1, 'verdict': 'correct', 'reviewed': True, 'teacher_verdict': True,
                         'mark_box': [0.22, 0.21, 0.30, 0.26]},
                        {'id': 'Q2', 'page': 2, 'verdict': 'correct', 'reviewed': True, 'teacher_verdict': True,
                         'mark_box': [0.22, 0.21, 0.30, 0.26]},
                    ],
                })
                out_dir = Path(self.tmp.name) / f'dup_{mode}'
                s, res = _http_json(self.base_url, '/api/print/duplex-pdf', method='POST', token=self.token,
                                    body={'batch_id': bid, 'action': 'export', 'folder': str(out_dir), 'mode': mode})
                self.assertEqual(s, 200)
                s, conf = _http_json(self.base_url, f"/api/print/jobs/{res['job']['id']}/confirm",
                                     method='POST', token=self.token)
                self.assertEqual(s, 200)
                self.assertEqual(conf['state']['steps']['states'][4], '已完成')

    def test_p1_mid_regrade_region_version_drift_discards_stale_result(self):
        from unittest.mock import patch

        blank = self._make_blank_pdf('drift_region.pdf', 1)
        _http_json(self.base_url, '/api/setup/import', method='POST', token=self.token,
                   body={'kind': 'blank', 'paths': [str(blank)]})
        _http_json(self.base_url, '/api/questions', method='POST', token=self.token,
                   body={'id': 'Q1', 'page': 1, 'label': '1', 'type': '填空', 'answer': 'apple', 'rubric': 'r',
                         'write_box': [0.10, 0.10, 0.30, 0.16], 'confirm': True})
        _http_json(self.base_url, '/api/questions/approve-layout', method='POST', token=self.token)
        _http_json(self.base_url, '/api/batches/pending/import', method='POST', token=self.token,
                   body={'side': 'fronts', 'paths': [str(blank)]})
        _, committed = _http_json(self.base_url, '/api/batches/pending/commit', method='POST', token=self.token,
                                  body={'name': 'DriftBatch'})
        bid = committed['batch_id']
        sess = self.app.state.session
        sess.project['layout_engine_version'] = 86
        page0 = sess.project['submissions'][0]['pages'][0]
        sess.project['runs'].append({
            'submission': 0, 'revision': sess.project['revision'], 'coordinate_space': 'template',
            'pipeline_version': 121, 'review_pages': {'1': page0},
            'registrations': {'1': {'alignment_checked': True}},
            'results': [{'id': 'Q1', 'page': 1, 'verdict': 'correct', 'reviewed': True, 'auto_approved': True,
                         'transcription': 'apple', 'mark_box': [0.22, 0.11, 0.28, 0.15]}],
            'auto_review_summary': {'attempted': 0, 'resolved': 0, 'remaining': 0},
        })

        # Move #1 -> region_version = 1
        _http_json(self.base_url, '/api/questions/Q1', method='PUT', token=self.token,
                   body={'write_box': [0.40, 0.30, 0.60, 0.38], 'confirm': True})
        _http_json(self.base_url, '/api/questions/approve-layout', method='POST', token=self.token)
        self.assertEqual(sess.project['questions'][0]['region_version'], 1)

        started = threading.Event()
        release = threading.Event()

        def slow_grade(*_args, **_kwargs):
            started.set()
            release.wait(timeout=3)
            return {
                'coordinate_space': 'template',
                'results': [{'id': 'Q1', 'page': 1, 'verdict': 'incorrect', 'reviewed': False,
                             'transcription': 'v1', 'mark_box': [0.42, 0.32, 0.50, 0.36]}],
                'auto_review_summary': {'attempted': 0, 'resolved': 0, 'remaining': 0},
            }

        fake_conn = ({'provider': 'mock', 'url': 'https://mock.local/v1', 'model': 'm', 'key': 'k',
                      '_grading_mode': 'fast', 'timeout_seconds': 60, 'max_calls': 10, '_auto_max_calls': False,
                      'parallel_limit': 1, '_meter': {'calls': 0, 'tokens': 0}}, None, 'issues')
        with patch('server.workflow_ops._build_grade_connections', return_value=fake_conn), \
             patch('server.workflow_ops.grade_with_review', side_effect=slow_grade):
            s, task = _http_json(self.base_url, f'/api/batches/{bid}/grade', method='POST', token=self.token,
                                 body={'mode': 'fast'})
            self.assertEqual(s, 200)
            self.assertTrue(started.wait(timeout=3))

            # Move #2 mid-flight -> region_version = 2
            s2, _ = _http_json(self.base_url, '/api/questions/Q1', method='PUT', token=self.token,
                               body={'write_box': [0.60, 0.65, 0.85, 0.74], 'confirm': True})
            self.assertEqual(s2, 200)
            self.assertEqual(sess.project['questions'][0]['region_version'], 2)
            release.set()
            snap = self._wait_task(task['id'])

        self.assertEqual(snap['result']['completed'], 0)
        self.assertEqual(snap['result']['failed'], 1)
        self.assertTrue(sess.project['runs'][0]['results'][0].get('region_stale'))
        _, pstate = _http_json(self.base_url, f'/api/print/state?batch_id={bid}', token=self.token)
        self.assertFalse(pstate['faces'][0]['ready'])

        # Re-approving layout and regrading v2 succeeds and clears region_stale
        _http_json(self.base_url, '/api/questions/approve-layout', method='POST', token=self.token)
        with patch('server.workflow_ops._build_grade_connections', return_value=fake_conn), \
             patch('server.workflow_ops.grade_with_review', return_value={
                 'coordinate_space': 'template',
                 'results': [{'id': 'Q1', 'page': 1, 'verdict': 'correct', 'reviewed': False,
                              'transcription': 'v2', 'mark_box': [0.62, 0.66, 0.72, 0.72]}],
                 'auto_review_summary': {'attempted': 0, 'resolved': 0, 'remaining': 0},
             }):
            s, task2 = _http_json(self.base_url, f'/api/batches/{bid}/grade', method='POST', token=self.token,
                                  body={'mode': 'fast'})
            self.assertEqual(s, 200)
            snap2 = self._wait_task(task2['id'])
            self.assertEqual(snap2['result']['completed'], 1)
        self.assertEqual(sess.project['runs'][0]['results'][0]['transcription'], 'v2')
        self.assertEqual(sess.project['runs'][0]['results'][0]['region_version'], 2)
        self.assertFalse(sess.project['runs'][0]['results'][0].get('region_stale'))

    def test_p1_locked_choice_conflict_released_on_region_regrade(self):
        from unittest.mock import patch
        from core.dual_review import locked_choice_conflicts

        blank = self._make_blank_pdf('choice_conflict.pdf', 1)
        _http_json(self.base_url, '/api/setup/import', method='POST', token=self.token,
                   body={'kind': 'blank', 'paths': [str(blank)]})
        _http_json(self.base_url, '/api/questions', method='POST', token=self.token,
                   body={'id': 'Q1', 'page': 1, 'label': '1', 'type': '选择',
                         'prompt': '( ) 1. A. cat  B. dog', 'answer': 'A', 'rubric': '选 A 得满分',
                         'write_box': [0.10, 0.10, 0.30, 0.16], 'confirm': True})
        _http_json(self.base_url, '/api/questions/approve-layout', method='POST', token=self.token)
        _http_json(self.base_url, '/api/batches/pending/import', method='POST', token=self.token,
                   body={'side': 'fronts', 'paths': [str(blank)]})
        _, committed = _http_json(self.base_url, '/api/batches/pending/commit', method='POST', token=self.token,
                                  body={'name': 'ChoiceBatch'})
        bid = committed['batch_id']
        sess = self.app.state.session
        sess.project['layout_engine_version'] = 86
        page0 = sess.project['submissions'][0]['pages'][0]
        old_run = {
            'submission': 0, 'revision': sess.project['revision'], 'coordinate_space': 'template',
            'pipeline_version': 121, 'review_pages': {'1': page0},
            'registrations': {'1': {'alignment_checked': True}},
            'results': [{'id': 'Q1', 'page': 1, 'verdict': 'correct', 'reviewed': False,
                         'revision_state': 'ambiguous', 'transcription': 'A',
                         'mark_box': [0.22, 0.11, 0.28, 0.15]}],
            'dual_review': {'items': {'Q1': {
                'first': {'revision_state': 'in_place', 'transcription': 'A'},
                'second': {'revision_state': 'in_place', 'transcription': 'A'},
            }}},
            'auto_review_summary': {'attempted': 0, 'resolved': 0, 'remaining': 1},
        }
        sess.project['runs'].append(old_run)
        self.assertIn('Q1', locked_choice_conflicts(old_run, sess.project['questions']))

        _http_json(self.base_url, '/api/questions/Q1', method='PUT', token=self.token,
                   body={'write_box': [0.55, 0.65, 0.78, 0.74], 'confirm': True})
        _http_json(self.base_url, '/api/questions/approve-layout', method='POST', token=self.token)

        fake_conn = ({'provider': 'mock', 'url': 'https://mock.local/v1', 'model': 'm', 'key': 'k',
                      '_grading_mode': 'fast', 'timeout_seconds': 60, 'max_calls': 10, '_auto_max_calls': False,
                      'parallel_limit': 1, '_meter': {'calls': 0, 'tokens': 0}}, None, 'issues')
        with patch('server.workflow_ops._build_grade_connections', return_value=fake_conn), \
             patch('server.workflow_ops.grade_with_review', return_value={
                 'coordinate_space': 'template',
                 'results': [{'id': 'Q1', 'page': 1, 'verdict': 'incorrect', 'reviewed': False,
                              'transcription': 'B', 'mark_box': [0.58, 0.67, 0.68, 0.72]}],
                 'dual_review': {'items': {}},
                 'auto_review_summary': {'attempted': 0, 'resolved': 0, 'remaining': 0},
             }):
            s, task = _http_json(self.base_url, f'/api/batches/{bid}/grade', method='POST', token=self.token,
                                 body={'mode': 'fast'})
            self.assertEqual(s, 200)
            snap = self._wait_task(task['id'])
            self.assertEqual(snap['result']['completed'], 1)

        final_row = sess.project['runs'][0]['results'][0]
        self.assertEqual(final_row['transcription'], 'B')
        self.assertEqual(final_row['verdict'], 'incorrect')
        self.assertFalse(final_row.get('region_stale'))
        _, pstate = _http_json(self.base_url, f'/api/print/state?batch_id={bid}', token=self.token)
        self.assertTrue(pstate['faces'][0]['ready'])

    def test_p2_save_conflict_explicit_reload_recovers_cleanly(self):
        from core.project_store import write_review_edits

        blank = self._make_blank_pdf('conflict_reload.pdf', 1)
        _http_json(self.base_url, '/api/setup/import', method='POST', token=self.token,
                   body={'kind': 'blank', 'paths': [str(blank)]})
        _http_json(self.base_url, '/api/questions', method='POST', token=self.token,
                   body={'id': 'Q1', 'page': 1, 'label': '1', 'answer': 'ok', 'rubric': 'r',
                         'write_box': [0.2, 0.2, 0.5, 0.26], 'confirm': True})
        sess = self.app.state.session
        sess.project['runs'].append({
            'submission': 0, 'revision': sess.project['revision'], 'time': '2026-12-19 10:40:00',
            'model': 'm', 'coordinate_space': 'template',
            'results': [{'id': 'Q1', 'page': 1, 'verdict': 'correct', 'reviewed': True,
                         'mark_box': [0.2, 0.2, 0.3, 0.25]}],
        })
        proj_path = Path(self.tmp.name) / 'conflict_reload.gradedesk.json'
        _http_json(self.base_url, '/api/projects/save', method='POST', token=self.token,
                   body={'path': str(proj_path)})
        _http_json(self.base_url, '/api/projects/open', method='POST', token=self.token,
                   body={'path': str(proj_path)})

        write_review_edits(
            proj_path, sess.project, sess.project['runs'][0],
            [{'id': 'Q1', 'page': 1, 'verdict': 'incorrect', 'reviewed': True, 'teacher_verdict': True,
              'mark_box': [0.2, 0.2, 0.3, 0.25]}],
        )
        # Manual save -> 409; default open/new -> 409 (no silent discard)
        self.assertEqual(_http_json(self.base_url, '/api/projects/save', method='POST', token=self.token, body={})[0], 409)
        self.assertEqual(_http_json(self.base_url, '/api/projects/open', method='POST', token=self.token,
                                    body={'path': str(proj_path)})[0], 409)
        self.assertEqual(_http_json(self.base_url, '/api/projects/new', method='POST', token=self.token, body={})[0], 409)

        # Explicit discard_unsaved reload -> 200 and merges Window 2 edit
        s, _ = _http_json(self.base_url, '/api/projects/open', method='POST', token=self.token,
                          body={'path': str(proj_path), 'discard_unsaved': True})
        self.assertEqual(s, 200)
        self.assertEqual(sess.project['runs'][0]['results'][0]['verdict'], 'incorrect')

    def test_p2_regrade_after_region_change_invalidates_old_print_confirmation(self):
        from unittest.mock import patch

        blank = self._make_blank_pdf('inv_print.pdf', 1)
        _http_json(self.base_url, '/api/setup/import', method='POST', token=self.token,
                   body={'kind': 'blank', 'paths': [str(blank)]})
        _http_json(self.base_url, '/api/questions', method='POST', token=self.token,
                   body={'id': 'Q1', 'page': 1, 'label': '1', 'type': '填空', 'answer': 'apple', 'rubric': 'r',
                         'write_box': [0.10, 0.10, 0.30, 0.16], 'confirm': True})
        _http_json(self.base_url, '/api/questions/approve-layout', method='POST', token=self.token)
        _http_json(self.base_url, '/api/batches/pending/import', method='POST', token=self.token,
                   body={'side': 'fronts', 'paths': [str(blank)]})
        _, committed = _http_json(self.base_url, '/api/batches/pending/commit', method='POST', token=self.token,
                                  body={'name': 'InvPrintBatch'})
        bid = committed['batch_id']
        sess = self.app.state.session
        sess.project['layout_engine_version'] = 86
        page0 = sess.project['submissions'][0]['pages'][0]
        sess.project['runs'].append({
            'submission': 0, 'revision': sess.project['revision'], 'coordinate_space': 'template',
            'pipeline_version': 121, 'review_pages': {'1': page0},
            'registrations': {'1': {'alignment_checked': True}},
            'results': [{'id': 'Q1', 'page': 1, 'verdict': 'correct', 'reviewed': True, 'auto_approved': True,
                         'transcription': 'apple', 'mark_box': [0.22, 0.11, 0.28, 0.15]}],
            'auto_review_summary': {'attempted': 0, 'resolved': 0, 'remaining': 0},
        })

        out_dir = Path(self.tmp.name) / 'inv_print_out'
        _, exp = _http_json(self.base_url, '/api/print/face-pdf', method='POST', token=self.token,
                            body={'batch_id': bid, 'side': 1, 'action': 'export', 'folder': str(out_dir)})
        _, conf = _http_json(self.base_url, f"/api/print/jobs/{exp['job']['id']}/confirm", method='POST', token=self.token)
        self.assertEqual(conf['state']['steps']['states'][4], '已完成')

        # Move Q1 write_box and regrade from correct -> incorrect
        _http_json(self.base_url, '/api/questions/Q1', method='PUT', token=self.token,
                   body={'write_box': [0.55, 0.65, 0.80, 0.75], 'confirm': True})
        _http_json(self.base_url, '/api/questions/approve-layout', method='POST', token=self.token)
        fake_conn = ({'provider': 'mock', 'url': 'https://mock.local/v1', 'model': 'm', 'key': 'k',
                      '_grading_mode': 'fast', 'timeout_seconds': 60, 'max_calls': 10, '_auto_max_calls': False,
                      'parallel_limit': 1, '_meter': {'calls': 0, 'tokens': 0}}, None, 'issues')
        with patch('server.workflow_ops._build_grade_connections', return_value=fake_conn), \
             patch('server.workflow_ops.grade_with_review', return_value={
                 'coordinate_space': 'template',
                 'results': [{'id': 'Q1', 'page': 1, 'verdict': 'incorrect', 'reviewed': False,
                              'transcription': 'wrong', 'mark_box': [0.58, 0.67, 0.68, 0.72]}],
                 'auto_review_summary': {'attempted': 0, 'resolved': 0, 'remaining': 0},
             }):
            _, task = _http_json(self.base_url, f'/api/batches/{bid}/grade', method='POST', token=self.token,
                                 body={'mode': 'fast'})
            self._wait_task(task['id'])

        # Old print job stays in history marked stale, and Step 5 is back to 进行中
        _, st = _http_json(self.base_url, '/api/projects/state', token=self.token)
        self.assertEqual(st['steps']['states'][4], '进行中')
        self.assertTrue(sess.project['print_jobs'][0].get('stale'))

        # Exporting and confirming a fresh print job restores Step 5 to 已完成
        _, exp2 = _http_json(self.base_url, '/api/print/face-pdf', method='POST', token=self.token,
                             body={'batch_id': bid, 'side': 1, 'action': 'export', 'folder': str(out_dir)})
        _, conf2 = _http_json(self.base_url, f"/api/print/jobs/{exp2['job']['id']}/confirm", method='POST', token=self.token)
        self.assertEqual(conf2['state']['steps']['states'][4], '已完成')
        self.assertEqual(len(sess.project['print_jobs']), 2)

    def test_p0_regrade_preserves_concurrent_teacher_verdict_on_other_question(self):
        from unittest.mock import patch

        blank = self._make_blank_pdf('concurrent_q2.pdf', 1)
        _http_json(self.base_url, '/api/setup/import', method='POST', token=self.token,
                   body={'kind': 'blank', 'paths': [str(blank)]})
        _http_json(self.base_url, '/api/questions', method='POST', token=self.token,
                   body={'id': 'Q1', 'page': 1, 'label': '1', 'type': '填空', 'answer': 'apple', 'rubric': 'r',
                         'write_box': [0.10, 0.10, 0.30, 0.16], 'confirm': True})
        _http_json(self.base_url, '/api/questions', method='POST', token=self.token,
                   body={'id': 'Q2', 'page': 1, 'label': '2', 'type': '填空', 'answer': 'banana', 'rubric': 'r',
                         'write_box': [0.10, 0.40, 0.30, 0.46], 'confirm': True})
        _http_json(self.base_url, '/api/questions/approve-layout', method='POST', token=self.token)
        _http_json(self.base_url, '/api/batches/pending/import', method='POST', token=self.token,
                   body={'side': 'fronts', 'paths': [str(blank)]})
        _, committed = _http_json(self.base_url, '/api/batches/pending/commit', method='POST', token=self.token,
                                  body={'name': 'ConcurrentBatch'})
        bid = committed['batch_id']
        sess = self.app.state.session
        sess.project['layout_engine_version'] = 86
        page0 = sess.project['submissions'][0]['pages'][0]
        sess.project['runs'].append({
            'submission': 0, 'revision': sess.project['revision'], 'coordinate_space': 'template',
            'pipeline_version': 121, 'review_pages': {'1': page0},
            'registrations': {'1': {'alignment_checked': True}},
            'results': [
                {'id': 'Q1', 'page': 1, 'verdict': 'correct', 'reviewed': True, 'auto_approved': True,
                 'transcription': 'apple', 'mark_box': [0.22, 0.11, 0.28, 0.15]},
                {'id': 'Q2', 'page': 1, 'verdict': 'correct', 'reviewed': True, 'auto_approved': True,
                 'transcription': 'banana', 'mark_box': [0.22, 0.41, 0.28, 0.45]},
            ],
            'auto_review_summary': {'attempted': 0, 'resolved': 0, 'remaining': 0},
        })
        proj_path = Path(self.tmp.name) / 'concurrent_q2.gradedesk.json'
        _http_json(self.base_url, '/api/projects/save', method='POST', token=self.token,
                   body={'path': str(proj_path)})

        # Move Q1 write_box and start Q1-only regrade
        _http_json(self.base_url, '/api/questions/Q1', method='PUT', token=self.token,
                   body={'write_box': [0.55, 0.65, 0.80, 0.74], 'confirm': True})
        _http_json(self.base_url, '/api/questions/approve-layout', method='POST', token=self.token)

        started = threading.Event()
        release = threading.Event()

        def slow_grade(*_args, **_kwargs):
            started.set()
            release.wait(timeout=3)
            return {
                'coordinate_space': 'template',
                'results': [{'id': 'Q1', 'page': 1, 'verdict': 'correct', 'reviewed': False,
                             'transcription': 'apple', 'mark_box': [0.58, 0.67, 0.68, 0.72]}],
                'auto_review_summary': {'attempted': 0, 'resolved': 0, 'remaining': 0},
            }

        fake_conn = ({'provider': 'mock', 'url': 'https://mock.local/v1', 'model': 'm', 'key': 'k',
                      '_grading_mode': 'fast', 'timeout_seconds': 60, 'max_calls': 10, '_auto_max_calls': False,
                      'parallel_limit': 1, '_meter': {'calls': 0, 'tokens': 0}}, None, 'issues')
        with patch('server.workflow_ops._build_grade_connections', return_value=fake_conn), \
             patch('server.workflow_ops.grade_with_review', side_effect=slow_grade):
            s, task = _http_json(self.base_url, f'/api/batches/{bid}/grade', method='POST', token=self.token,
                                 body={'mode': 'fast'})
            self.assertEqual(s, 200)
            self.assertTrue(started.wait(timeout=3))

            # Mid-flight teacher manually marks Q2 as incorrect and saves
            s_edit, _ = _http_json(self.base_url, '/api/review/runs/0/items/Q2', method='PUT', token=self.token,
                                   body={'verdict': 'incorrect', 'reviewed': True})
            self.assertEqual(s_edit, 200)
            release.set()
            snap = self._wait_task(task['id'])
            self.assertEqual(snap['result']['completed'], 1)

        by_id = {r['id']: r for r in sess.project['runs'][0]['results']}
        self.assertEqual(by_id['Q2']['verdict'], 'incorrect')
        self.assertTrue(by_id['Q2'].get('teacher_verdict'))
        self.assertFalse(by_id['Q2'].get('auto_approved'))
        # Re-open from disk to verify persisted Q2 verdict was NOT clobbered
        _http_json(self.base_url, '/api/projects/open', method='POST', token=self.token,
                   body={'path': str(proj_path)})
        by_id_disk = {r['id']: r for r in sess.project['runs'][0]['results']}
        self.assertEqual(by_id_disk['Q2']['verdict'], 'incorrect')
        self.assertTrue(by_id_disk['Q2'].get('teacher_verdict'))

    def test_p0_open_project_concurrent_save_keeps_consistent_baseline(self):
        from unittest.mock import patch
        from core.project_store import load_project as real_load_project
        from server.session import WorkspaceSession

        blank = self._make_blank_pdf('open_race.pdf', 1)
        _http_json(self.base_url, '/api/setup/import', method='POST', token=self.token,
                   body={'kind': 'blank', 'paths': [str(blank)]})
        _http_json(self.base_url, '/api/questions', method='POST', token=self.token,
                   body={'id': 'Q1', 'page': 1, 'label': '1', 'answer': 'ok', 'rubric': 'r',
                         'write_box': [0.2, 0.2, 0.5, 0.26], 'confirm': True})
        sess_a = self.app.state.session
        sess_a.project['runs'].append({
            'submission': 0, 'revision': sess_a.project['revision'], 'time': '2026-12-19 10:50:00',
            'model': 'm', 'coordinate_space': 'template',
            'results': [{'id': 'Q1', 'page': 1, 'verdict': 'correct', 'reviewed': True,
                         'mark_box': [0.2, 0.2, 0.3, 0.25]}],
        })
        proj_path = Path(self.tmp.name) / 'open_race.gradedesk.json'
        _http_json(self.base_url, '/api/projects/save', method='POST', token=self.token,
                   body={'path': str(proj_path)})

        # Window B opens the same project independently
        sess_b = WorkspaceSession(data_dir=self.data_dir / 'win_b')
        sess_b.open_project(str(proj_path))

        entered = threading.Event()
        release = threading.Event()
        calls = {'n': 0}

        def paused_load(path, *, review_notice=None):
            data = real_load_project(path, review_notice=review_notice)
            calls['n'] += 1
            if calls['n'] == 1:
                entered.set()
                release.wait(timeout=3)
            return data

        open_result = {}

        def do_open_a():
            open_result['resp'] = _http_json(self.base_url, '/api/projects/open', method='POST', token=self.token,
                                             body={'path': str(proj_path)})

        with patch('server.session.load_project', side_effect=paused_load):
            t = threading.Thread(target=do_open_a)
            t.start()
            self.assertTrue(entered.wait(timeout=3))

            # Window B updates Q1 -> incorrect and saves to disk while Window A is paused
            sess_b.project['runs'][0]['results'][0]['verdict'] = 'incorrect'
            sess_b.project['runs'][0]['results'][0]['teacher_verdict'] = True
            sess_b.save_project()

            release.set()
            t.join(timeout=3)

        self.assertEqual(open_result['resp'][0], 200)
        # Window A must have reloaded Window B's latest version (never stale v1 with v2 baseline)
        self.assertEqual(sess_a.project['runs'][0]['results'][0]['verdict'], 'incorrect')
        s_save, _ = _http_json(self.base_url, '/api/projects/save', method='POST', token=self.token, body={})
        self.assertEqual(s_save, 200)
        sess_check = WorkspaceSession(data_dir=self.data_dir / 'win_c')
        sess_check.open_project(str(proj_path))
        self.assertEqual(sess_check.project['runs'][0]['results'][0]['verdict'], 'incorrect')

    def test_p1_unconfirmed_print_job_and_sidecar_merge_invalidate_print(self):
        from core.project_store import write_review_edits

        blank = self._make_blank_pdf('stale_pdf_b.pdf', 2)
        students = self._make_blank_pdf('stale_pdf_s.pdf', 2)
        _http_json(self.base_url, '/api/setup/import', method='POST', token=self.token,
                   body={'kind': 'blank', 'paths': [str(blank)]})
        for qid, pg in (('Q1', 1), ('Q2', 2)):
            _http_json(self.base_url, '/api/questions', method='POST', token=self.token,
                       body={'id': qid, 'page': pg, 'label': qid, 'type': '填空', 'answer': 'a', 'rubric': 'r',
                             'write_box': [0.2, 0.2, 0.5, 0.26], 'confirm': True})
        _http_json(self.base_url, '/api/questions/approve-layout', method='POST', token=self.token)
        _http_json(self.base_url, '/api/batches/pending/import', method='POST', token=self.token,
                   body={'side': 'duplex', 'paths': [str(students)]})
        _, committed = _http_json(self.base_url, '/api/batches/pending/commit', method='POST', token=self.token,
                                  body={'name': 'StalePrintBatch'})
        bid = committed['batch_id']
        sess = self.app.state.session
        pages = sess.project['submissions'][0]['pages']
        sess.project['runs'].append({
            'submission': 0, 'revision': sess.project['revision'], 'time': '2026-12-19 10:52:00',
            'model': 'm', 'coordinate_space': 'template',
            'review_pages': {'1': pages[0], '2': pages[1]},
            'results': [
                {'id': 'Q1', 'page': 1, 'verdict': 'correct', 'reviewed': True, 'teacher_verdict': True,
                 'mark_box': [0.22, 0.21, 0.30, 0.26]},
                {'id': 'Q2', 'page': 2, 'verdict': 'correct', 'reviewed': True, 'teacher_verdict': True,
                 'mark_box': [0.22, 0.21, 0.30, 0.26]},
            ],
        })
        out_dir = Path(self.tmp.name) / 'stale_print_out'
        _, s_job = _http_json(self.base_url, '/api/print/face-pdf', method='POST', token=self.token,
                              body={'batch_id': bid, 'side': 1, 'action': 'export', 'folder': str(out_dir)})
        _, d_job = _http_json(self.base_url, '/api/print/duplex-pdf', method='POST', token=self.token,
                              body={'batch_id': bid, 'action': 'export', 'folder': str(out_dir), 'mode': 'duplexlong'})

        # Teacher modifies Q1 before confirming either exported PDF -> BOTH must become stale and reject confirm
        _http_json(self.base_url, '/api/review/runs/0/items/Q1', method='PUT', token=self.token,
                   body={'verdict': 'incorrect', 'reviewed': True})
        self.assertEqual(
            _http_json(self.base_url, f"/api/print/jobs/{s_job['job']['id']}/confirm", method='POST', token=self.token)[0],
            400,
        )
        self.assertEqual(
            _http_json(self.base_url, f"/api/print/jobs/{d_job['job']['id']}/confirm", method='POST', token=self.token)[0],
            400,
        )
        self.assertTrue(Path(s_job['path']).is_file())
        self.assertTrue(Path(d_job['path']).is_file())

        # Export & confirm fresh duplex job -> Step 5 is 已完成; then merge external .review.json edit -> Step 5 becomes 进行中
        _, d_job2 = _http_json(self.base_url, '/api/print/duplex-pdf', method='POST', token=self.token,
                               body={'batch_id': bid, 'action': 'export', 'folder': str(out_dir), 'mode': 'duplexlong'})
        _, conf = _http_json(self.base_url, f"/api/print/jobs/{d_job2['job']['id']}/confirm", method='POST', token=self.token)
        self.assertEqual(conf['state']['steps']['states'][4], '已完成')
        proj_path = Path(self.tmp.name) / 'sidecar_inv_print.gradedesk.json'
        _http_json(self.base_url, '/api/projects/save', method='POST', token=self.token,
                   body={'path': str(proj_path)})
        write_review_edits(
            proj_path, sess.project, sess.project['runs'][0],
            [{'id': 'Q2', 'page': 2, 'verdict': 'incorrect', 'reviewed': True, 'teacher_verdict': True,
              'mark_box': [0.22, 0.21, 0.30, 0.26]}],
        )
        s_open, opened = _http_json(self.base_url, '/api/projects/open', method='POST', token=self.token,
                                    body={'path': str(proj_path), 'discard_unsaved': True})
        self.assertEqual(s_open, 200)
        self.assertEqual(opened['steps']['states'][4], '进行中')

    def test_p1_moving_number_bbox_preserves_read_region_and_detects_effective_drift(self):
        blank = self._make_blank_pdf('num_bbox.pdf', 1)
        _http_json(self.base_url, '/api/setup/import', method='POST', token=self.token,
                   body={'kind': 'blank', 'paths': [str(blank)]})
        _http_json(self.base_url, '/api/questions', method='POST', token=self.token,
                   body={'id': 'Q1', 'page': 1, 'label': '1', 'type': '填空', 'answer': 'ok', 'rubric': 'r',
                         'write_box': [0.13, 0.175, 0.27, 0.265], 'confirm': True})
        sess = self.app.state.session
        sess.project['questions'][0]['read_region'] = [0.16, 0.18, 0.27, 0.245]
        _http_json(self.base_url, '/api/questions/approve-layout', method='POST', token=self.token)
        _http_json(self.base_url, '/api/batches/pending/import', method='POST', token=self.token,
                   body={'side': 'fronts', 'paths': [str(blank)]})
        _, committed = _http_json(self.base_url, '/api/batches/pending/commit', method='POST', token=self.token,
                                  body={'name': 'NumBoxBatch'})
        bid = committed['batch_id']
        sess.project['runs'].append({
            'submission': 0, 'revision': sess.project['revision'], 'coordinate_space': 'template',
            'results': [{'id': 'Q1', 'page': 1, 'verdict': 'correct', 'reviewed': True, 'teacher_verdict': True,
                         'mark_box': [0.22, 0.20, 0.26, 0.24]}],
        })

        # Moving only number_bbox must preserve valid read_region and NOT mark Q1 stale
        s, _ = _http_json(self.base_url, '/api/questions/Q1', method='PUT', token=self.token,
                          body={'number_bbox': [0.08, 0.18, 0.12, 0.24]})
        self.assertEqual(s, 200)
        q1 = sess.project['questions'][0]
        self.assertEqual(q1.get('read_region'), [0.16, 0.18, 0.27, 0.245])
        self.assertEqual(q1.get('region_version', 0), 0)
        self.assertFalse(sess.project['runs'][0]['results'][0].get('region_stale'))

        # Clearing read_region changes effective recognition region -> MUST bump region_version and block print
        s, _ = _http_json(self.base_url, '/api/questions/Q1', method='PUT', token=self.token,
                          body={'read_region': None})
        self.assertEqual(s, 200)
        self.assertEqual(q1.get('region_version'), 1)
        self.assertTrue(sess.project['runs'][0]['results'][0].get('region_stale'))
        _, pstate = _http_json(self.base_url, f'/api/print/state?batch_id={bid}', token=self.token)
        self.assertFalse(pstate['faces'][0]['ready'])

    def test_p2_partial_region_drift_reports_saved_remaining_count(self):
        from unittest.mock import patch

        blank = self._make_blank_pdf('partial_drift.pdf', 1)
        _http_json(self.base_url, '/api/setup/import', method='POST', token=self.token,
                   body={'kind': 'blank', 'paths': [str(blank)]})
        _http_json(self.base_url, '/api/questions', method='POST', token=self.token,
                   body={'id': 'Q1', 'page': 1, 'label': '1', 'type': '填空', 'answer': 'a', 'rubric': 'r',
                         'write_box': [0.10, 0.10, 0.30, 0.16], 'confirm': True})
        _http_json(self.base_url, '/api/questions', method='POST', token=self.token,
                   body={'id': 'Q2', 'page': 1, 'label': '2', 'type': '填空', 'answer': 'b', 'rubric': 'r',
                         'write_box': [0.10, 0.40, 0.30, 0.46], 'confirm': True})
        _http_json(self.base_url, '/api/questions/approve-layout', method='POST', token=self.token)
        _http_json(self.base_url, '/api/batches/pending/import', method='POST', token=self.token,
                   body={'side': 'fronts', 'paths': [str(blank)]})
        _, committed = _http_json(self.base_url, '/api/batches/pending/commit', method='POST', token=self.token,
                                  body={'name': 'PartialDriftBatch'})
        bid = committed['batch_id']
        sess = self.app.state.session
        sess.project['layout_engine_version'] = 86
        page0 = sess.project['submissions'][0]['pages'][0]
        sess.project['runs'].append({
            'submission': 0, 'revision': sess.project['revision'], 'coordinate_space': 'template',
            'pipeline_version': 121, 'review_pages': {'1': page0},
            'registrations': {'1': {'alignment_checked': True}},
            'results': [
                {'id': 'Q1', 'page': 1, 'verdict': 'correct', 'reviewed': False, 'region_stale': True,
                 'transcription': 'a', 'mark_box': [0.22, 0.11, 0.28, 0.15]},
                {'id': 'Q2', 'page': 1, 'verdict': 'correct', 'reviewed': False, 'region_stale': True,
                 'transcription': 'b', 'mark_box': [0.22, 0.41, 0.28, 0.45]},
            ],
            'auto_review_summary': {'attempted': 0, 'resolved': 0, 'remaining': 2},
        })

        started = threading.Event()
        release = threading.Event()

        def slow_grade(*_args, **_kwargs):
            started.set()
            release.wait(timeout=3)
            return {
                'coordinate_space': 'template',
                'results': [
                    {'id': 'Q1', 'page': 1, 'verdict': 'correct', 'reviewed': False,
                     'transcription': 'a', 'mark_box': [0.22, 0.11, 0.28, 0.15]},
                    {'id': 'Q2', 'page': 1, 'verdict': 'incorrect', 'reviewed': False,
                     'transcription': 'x', 'mark_box': [0.22, 0.41, 0.28, 0.45]},
                ],
                'auto_review_summary': {'attempted': 0, 'resolved': 0, 'remaining': 0},
            }

        fake_conn = ({'provider': 'mock', 'url': 'https://mock.local/v1', 'model': 'm', 'key': 'k',
                      '_grading_mode': 'fast', 'timeout_seconds': 60, 'max_calls': 10, '_auto_max_calls': False,
                      'parallel_limit': 1, '_meter': {'calls': 0, 'tokens': 0}}, None, 'issues')
        with patch('server.workflow_ops._build_grade_connections', return_value=fake_conn), \
             patch('server.workflow_ops.grade_with_review', side_effect=slow_grade):
            _, task = _http_json(self.base_url, f'/api/batches/{bid}/grade', method='POST', token=self.token,
                                 body={'mode': 'fast'})
            self.assertTrue(started.wait(timeout=3))
            # Move only Q1 mid-flight while Q2 finishes normally
            _http_json(self.base_url, '/api/questions/Q1', method='PUT', token=self.token,
                       body={'write_box': [0.55, 0.70, 0.80, 0.78], 'confirm': True})
            release.set()
            snap = self._wait_task(task['id'])

        self.assertEqual(snap['result']['completed'], 1)
        self.assertEqual(snap['result']['remaining'], 1)
        _, rstate = _http_json(self.base_url, '/api/review/state', token=self.token)
        self.assertEqual(rstate['total_issues'], 1)
        self.assertEqual(rstate['issues'][0]['id'], 'Q1')

    def test_p2_task_busy_409_distinguished_from_file_conflict_code(self):
        from unittest.mock import patch
        from core.engine import load_pages as real_load_pages
        from core.project_store import write_review_edits

        pdf_a = self._make_blank_pdf('busy_code.pdf', 1)
        entered = threading.Event()
        release = threading.Event()

        def slow_load(path):
            entered.set()
            release.wait(timeout=3)
            return real_load_pages(path)

        with patch('server.workflow_ops.load_pages', side_effect=slow_load):
            t = threading.Thread(
                target=lambda: _http_json(self.base_url, '/api/setup/import', method='POST', token=self.token,
                                          body={'kind': 'blank', 'paths': [str(pdf_a)]}),
            )
            t.start()
            self.assertTrue(entered.wait(timeout=3))
            st_busy, body_busy = _http_json(self.base_url, '/api/projects/new', method='POST', token=self.token,
                                            body={'discard_unsaved': True})
            release.set()
            t.join(timeout=3)
        self.assertEqual(st_busy, 409)
        self.assertEqual(body_busy.get('code'), 'task_busy')

        # Sidecar conflict returns review_sidecar_conflict code
        _http_json(self.base_url, '/api/questions', method='POST', token=self.token,
                   body={'id': 'Q1', 'page': 1, 'label': '1', 'answer': 'ok', 'rubric': 'r',
                         'write_box': [0.2, 0.2, 0.5, 0.26], 'confirm': True})
        sess = self.app.state.session
        sess.project['runs'].append({
            'submission': 0, 'revision': sess.project['revision'], 'time': '2026-12-19 10:55:00',
            'model': 'm', 'coordinate_space': 'template',
            'results': [{'id': 'Q1', 'page': 1, 'verdict': 'correct', 'reviewed': True,
                         'mark_box': [0.2, 0.2, 0.3, 0.25]}],
        })
        proj_path = Path(self.tmp.name) / 'code_test.gradedesk.json'
        _http_json(self.base_url, '/api/projects/save', method='POST', token=self.token,
                   body={'path': str(proj_path)})
        write_review_edits(
            proj_path, sess.project, sess.project['runs'][0],
            [{'id': 'Q1', 'page': 1, 'verdict': 'incorrect', 'reviewed': True, 'teacher_verdict': True,
              'mark_box': [0.2, 0.2, 0.3, 0.25]}],
        )
        st_side, body_side = _http_json(self.base_url, '/api/projects/save', method='POST', token=self.token, body={})
        self.assertEqual(st_side, 409)
        self.assertEqual(body_side.get('code'), 'review_sidecar_conflict')

    def test_p0_same_question_regrade_preserves_teacher_verdict_transcription_and_mark(self):
        from unittest.mock import patch

        blank = self._make_blank_pdf('same_q_merge.pdf', 1)
        _http_json(self.base_url, '/api/setup/import', method='POST', token=self.token,
                   body={'kind': 'blank', 'paths': [str(blank)]})
        _http_json(self.base_url, '/api/questions', method='POST', token=self.token,
                   body={'id': 'Q1', 'page': 1, 'label': '1', 'type': '填空', 'answer': 'apple', 'rubric': 'r',
                         'write_box': [0.10, 0.10, 0.30, 0.16], 'confirm': True})
        _http_json(self.base_url, '/api/questions/approve-layout', method='POST', token=self.token)
        _http_json(self.base_url, '/api/batches/pending/import', method='POST', token=self.token,
                   body={'side': 'fronts', 'paths': [str(blank)]})
        _, committed = _http_json(self.base_url, '/api/batches/pending/commit', method='POST', token=self.token,
                                  body={'name': 'SameQBatch'})
        bid = committed['batch_id']
        sess = self.app.state.session
        sess.project['layout_engine_version'] = 86
        page0 = sess.project['submissions'][0]['pages'][0]
        sess.project['runs'].append({
            'submission': 0, 'revision': sess.project['revision'], 'coordinate_space': 'template',
            'pipeline_version': 121, 'review_pages': {'1': page0},
            'registrations': {'1': {'alignment_checked': True}},
            'results': [{'id': 'Q1', 'page': 1, 'verdict': 'correct', 'reviewed': True, 'auto_approved': True,
                         'transcription': 'apple', 'mark_box': [0.22, 0.11, 0.28, 0.15]}],
            'auto_review_summary': {'attempted': 0, 'resolved': 0, 'remaining': 0},
        })
        proj_path = Path(self.tmp.name) / 'same_q_merge.gradedesk.json'
        _http_json(self.base_url, '/api/projects/save', method='POST', token=self.token,
                   body={'path': str(proj_path)})

        # Move Q1 write_box -> region_version = 1, start Q1 regrade
        _http_json(self.base_url, '/api/questions/Q1', method='PUT', token=self.token,
                   body={'write_box': [0.55, 0.65, 0.80, 0.74], 'confirm': True})
        _http_json(self.base_url, '/api/questions/approve-layout', method='POST', token=self.token)

        started = threading.Event()
        release = threading.Event()

        def slow_grade(*_args, **_kwargs):
            started.set()
            release.wait(timeout=3)
            return {
                'coordinate_space': 'template',
                'pipeline_version': 121,
                'results': [{'id': 'Q1', 'page': 1, 'verdict': 'correct', 'reviewed': False,
                             'transcription': 'auto-text', 'mark_box': [0.58, 0.67, 0.68, 0.72]}],
                'auto_review_summary': {'attempted': 0, 'resolved': 0, 'remaining': 0},
            }

        fake_conn = ({'provider': 'mock', 'url': 'https://mock.local/v1', 'model': 'm', 'key': 'k',
                      '_grading_mode': 'fast', 'timeout_seconds': 60, 'max_calls': 10, '_auto_max_calls': False,
                      'parallel_limit': 1, '_meter': {'calls': 0, 'tokens': 0}}, None, 'issues')
        with patch('server.workflow_ops._build_grade_connections', return_value=fake_conn), \
             patch('server.workflow_ops.grade_with_review', side_effect=slow_grade):
            s, task = _http_json(self.base_url, f'/api/batches/{bid}/grade', method='POST', token=self.token,
                                 body={'mode': 'fast'})
            self.assertEqual(s, 200)
            self.assertTrue(started.wait(timeout=3))

            # Mid-flight teacher overrides verdict, transcription, and manual mark_box on Q1 itself
            s_edit, _ = _http_json(self.base_url, '/api/review/runs/0/items/Q1', method='PUT', token=self.token,
                                   body={
                                       'verdict': 'incorrect',
                                       'transcription': 'manual text',
                                       'mark_box': [0.63, 0.20, 0.67, 0.26],
                                       'reviewed': True,
                                   })
            self.assertEqual(s_edit, 200)
            release.set()
            snap = self._wait_task(task['id'])
            self.assertEqual(snap['result']['completed'], 1)

        # Reload from disk and check all teacher fields + fresh region_version survived
        _http_json(self.base_url, '/api/projects/open', method='POST', token=self.token,
                   body={'path': str(proj_path)})
        q1 = sess.project['runs'][0]['results'][0]
        self.assertEqual(q1['verdict'], 'incorrect')
        self.assertTrue(q1.get('teacher_verdict'))
        self.assertEqual(q1['transcription'], 'manual text')
        self.assertTrue(q1.get('manual_mark'))
        self.assertEqual(q1['mark_box'], [0.63, 0.2, 0.67, 0.26])
        self.assertEqual(q1.get('region_version'), 1)
        self.assertFalse(q1.get('region_stale'))

        # A subsequent non-full regrade finds nothing left to redo
        with patch('server.workflow_ops._build_grade_connections', return_value=fake_conn):
            s2, _ = _http_json(self.base_url, f'/api/batches/{bid}/grade', method='POST', token=self.token,
                               body={'mode': 'fast'})
            self.assertEqual(s2, 400)

        # Even a full regrade with preserve_teacher=True retains the teacher's decision & manual mark
        with patch('server.workflow_ops._build_grade_connections', return_value=fake_conn), \
             patch('server.workflow_ops.grade_with_review', return_value={
                 'coordinate_space': 'template',
                 'results': [{'id': 'Q1', 'page': 1, 'verdict': 'correct', 'reviewed': False,
                              'transcription': 'second-auto', 'mark_box': [0.58, 0.67, 0.68, 0.72]}],
                 'auto_review_summary': {'attempted': 0, 'resolved': 0, 'remaining': 0},
             }):
            s3, task2 = _http_json(self.base_url, f'/api/batches/{bid}/grade', method='POST', token=self.token,
                                   body={'mode': 'fast', 'full': True, 'preserve_teacher': True})
            self.assertEqual(s3, 200)
            self._wait_task(task2['id'])
        q1_after = sess.project['runs'][0]['results'][0]
        self.assertEqual(q1_after['verdict'], 'incorrect')
        self.assertTrue(q1_after.get('teacher_verdict'))
        self.assertEqual(q1_after['transcription'], 'manual text')
        self.assertEqual(q1_after['mark_box'], [0.63, 0.2, 0.67, 0.26])

    def test_p0_save_and_checkpoint_use_written_baseline_against_concurrent_window(self):
        from unittest.mock import patch
        from core.project_store import write_project as real_write_project
        from server.session import ProjectConflictError, WorkspaceSession

        for path_kind in ('save_project', 'checkpoint'):
            with self.subTest(path_kind=path_kind):
                _http_json(self.base_url, '/api/projects/new', method='POST', token=self.token,
                           body={'discard_unsaved': True})
                blank = self._make_blank_pdf(f'save_race_{path_kind}.pdf', 1)
                _http_json(self.base_url, '/api/setup/import', method='POST', token=self.token,
                           body={'kind': 'blank', 'paths': [str(blank)]})
                _http_json(self.base_url, '/api/questions', method='POST', token=self.token,
                           body={'id': 'Q1', 'page': 1, 'label': '1', 'answer': 'ok', 'rubric': 'r',
                                 'write_box': [0.2, 0.2, 0.5, 0.26], 'confirm': True})
                sess_a = self.app.state.session
                sess_a.project['runs'].append({
                    'submission': 0, 'revision': sess_a.project['revision'], 'time': '2026-12-19 11:00:00',
                    'model': 'm', 'coordinate_space': 'template',
                    'results': [{'id': 'Q1', 'page': 1, 'verdict': 'correct' if path_kind == 'save_project' else 'partial',
                                 'reviewed': True, 'mark_box': [0.2, 0.2, 0.3, 0.25]}],
                })
                proj_path = Path(self.tmp.name) / f'save_race_{path_kind}.gradedesk.json'
                _http_json(self.base_url, '/api/projects/save', method='POST', token=self.token,
                           body={'path': str(proj_path)})

                race_done = {'done': False}

                def racing_write(path, project, **kwargs):
                    sig = real_write_project(path, project, **kwargs)
                    if not race_done['done']:
                        race_done['done'] = True
                        # Simulate Window B opening v1, changing verdict -> incorrect, and saving v2
                        sess_b = WorkspaceSession(data_dir=self.data_dir / f'win_b_{path_kind}')
                        sess_b.open_project(str(proj_path))
                        sess_b.project['runs'][0]['results'][0]['verdict'] = 'incorrect'
                        sess_b.project['runs'][0]['results'][0]['teacher_verdict'] = True
                        sess_b.save_project()
                    return sig

                with patch('server.session.write_project', side_effect=racing_write):
                    if path_kind == 'save_project':
                        sess_a.save_project()
                    else:
                        sess_a.checkpoint()

                # Second save by Window A MUST conflict (409) because its baseline is v1, NOT Window B's v2
                with self.assertRaises(ProjectConflictError):
                    if path_kind == 'save_project':
                        sess_a.save_project()
                    else:
                        sess_a.checkpoint()

                sess_check = WorkspaceSession(data_dir=self.data_dir / f'win_c_{path_kind}')
                sess_check.open_project(str(proj_path))
                self.assertEqual(sess_check.project['runs'][0]['results'][0]['verdict'], 'incorrect')

    def test_p1_mid_export_verdict_change_marks_single_and_duplex_job_stale(self):
        from unittest.mock import patch
        from core.paper_setup import combine as real_combine
        from core.print_output import write_face_pdf as real_write_face_pdf

        blank = self._make_blank_pdf('mid_exp_b.pdf', 2)
        students = self._make_blank_pdf('mid_exp_s.pdf', 2)
        _http_json(self.base_url, '/api/setup/import', method='POST', token=self.token,
                   body={'kind': 'blank', 'paths': [str(blank)]})
        for qid, pg in (('Q1', 1), ('Q2', 2)):
            _http_json(self.base_url, '/api/questions', method='POST', token=self.token,
                       body={'id': qid, 'page': pg, 'label': qid, 'type': '填空', 'answer': 'a', 'rubric': 'r',
                             'write_box': [0.2, 0.2, 0.5, 0.26], 'confirm': True})
        _http_json(self.base_url, '/api/questions/approve-layout', method='POST', token=self.token)
        _http_json(self.base_url, '/api/batches/pending/import', method='POST', token=self.token,
                   body={'side': 'duplex', 'paths': [str(students)]})
        _, committed = _http_json(self.base_url, '/api/batches/pending/commit', method='POST', token=self.token,
                                  body={'name': 'MidExpBatch'})
        bid = committed['batch_id']
        sess = self.app.state.session
        pages = sess.project['submissions'][0]['pages']
        sess.project['runs'].append({
            'submission': 0, 'revision': sess.project['revision'], 'coordinate_space': 'template',
            'review_pages': {'1': pages[0], '2': pages[1]},
            'results': [
                {'id': 'Q1', 'page': 1, 'verdict': 'correct', 'reviewed': True, 'teacher_verdict': True,
                 'mark_box': [0.22, 0.21, 0.30, 0.26]},
                {'id': 'Q2', 'page': 2, 'verdict': 'correct', 'reviewed': True, 'teacher_verdict': True,
                 'mark_box': [0.22, 0.21, 0.30, 0.26]},
            ],
        })
        out_dir = Path(self.tmp.name) / 'mid_exp_out'

        def face_with_edit(*args, **kwargs):
            out = real_write_face_pdf(*args, **kwargs)
            _http_json(self.base_url, '/api/review/runs/0/items/Q1', method='PUT', token=self.token,
                       body={'verdict': 'incorrect', 'reviewed': True})
            return out

        with patch('server.review_print_ops.write_face_pdf', side_effect=face_with_edit):
            s1, r1 = _http_json(self.base_url, '/api/print/face-pdf', method='POST', token=self.token,
                                body={'batch_id': bid, 'side': 1, 'action': 'export', 'folder': str(out_dir)})
        self.assertEqual(s1, 200)
        self.assertTrue(r1['job'].get('stale'))
        self.assertEqual(
            _http_json(self.base_url, f"/api/print/jobs/{r1['job']['id']}/confirm", method='POST', token=self.token)[0],
            400,
        )

        def combine_with_edit(*args, **kwargs):
            out = real_combine(*args, **kwargs)
            _http_json(self.base_url, '/api/review/runs/0/items/Q2', method='PUT', token=self.token,
                       body={'verdict': 'incorrect', 'reviewed': True})
            return out

        with patch('core.paper_setup.combine', side_effect=combine_with_edit):
            s2, r2 = _http_json(self.base_url, '/api/print/duplex-pdf', method='POST', token=self.token,
                                body={'batch_id': bid, 'action': 'export', 'folder': str(out_dir), 'mode': 'duplexlong'})
        self.assertEqual(s2, 200)
        self.assertTrue(r2['job'].get('stale'))
        self.assertEqual(
            _http_json(self.base_url, f"/api/print/jobs/{r2['job']['id']}/confirm", method='POST', token=self.token)[0],
            400,
        )
        self.assertNotEqual(r2['state']['steps']['states'][4], '已完成')

    def test_p1_local_ocr_recheck_saved_choice_persists_to_disk(self):
        from unittest.mock import patch

        blank = self._make_blank_pdf('local_ocr_choice.pdf', 1)
        _http_json(self.base_url, '/api/setup/import', method='POST', token=self.token,
                   body={'kind': 'blank', 'paths': [str(blank)]})
        _http_json(self.base_url, '/api/questions', method='POST', token=self.token,
                   body={'id': 'Q1', 'page': 1, 'label': '1', 'type': '选择',
                         'prompt': '( ) 1. A. cat  B. dog', 'answer': 'A', 'rubric': '选 A 得满分',
                         'write_box': [0.10, 0.10, 0.30, 0.16], 'confirm': True})
        _http_json(self.base_url, '/api/questions/approve-layout', method='POST', token=self.token)
        _http_json(self.base_url, '/api/batches/pending/import', method='POST', token=self.token,
                   body={'side': 'fronts', 'paths': [str(blank)]})
        _, committed = _http_json(self.base_url, '/api/batches/pending/commit', method='POST', token=self.token,
                                  body={'name': 'LocalChoiceBatch'})
        bid = committed['batch_id']
        sess = self.app.state.session
        sess.project['layout_engine_version'] = 86
        page0 = sess.project['submissions'][0]['pages'][0]
        sess.project['runs'].append({
            'submission': 0, 'revision': sess.project['revision'], 'coordinate_space': 'template',
            'pipeline_version': 121, 'review_pages': {'1': page0},
            'registrations': {'1': {'alignment_checked': True}},
            'results': [{'id': 'Q1', 'page': 1, 'verdict': 'needs_review', 'reviewed': False,
                         'transcription': '', 'mark_box': [0.22, 0.11, 0.28, 0.15]}],
            'auto_review_summary': {'attempted': 0, 'resolved': 0, 'remaining': 1},
        })

        def fake_recheck(run, _qs, _templates, _paper):
            run['results'][0].update(verdict='correct', transcription='A', uncertain=False, reviewed=False)
            return 1

        fake_conn = ({'provider': 'mock', 'url': 'https://mock.local/v1', 'model': 'm', 'key': 'k',
                      '_grading_mode': 'fast', 'timeout_seconds': 60, 'max_calls': 10, '_auto_max_calls': False,
                      'parallel_limit': 1, '_meter': {'calls': 0, 'tokens': 0}}, None, 'issues')
        with patch('server.workflow_ops._build_grade_connections', return_value=fake_conn), \
             patch('server.workflow_ops.recheck_saved_choices', side_effect=fake_recheck), \
             patch('server.workflow_ops.grade_with_review', side_effect=AssertionError('Should not call network model')):
            s, task = _http_json(self.base_url, f'/api/batches/{bid}/grade', method='POST', token=self.token,
                                 body={'mode': 'fast'})
            self.assertEqual(s, 200)
            snap = self._wait_task(task['id'])

        self.assertEqual(snap['status'], 'done')
        self.assertEqual(snap['result']['completed'], 1)
        self.assertEqual(snap['result']['resolved'], 1)
        self.assertEqual(snap['result']['remaining'], 0)
        self.assertEqual(sess.project['runs'][0]['results'][0]['verdict'], 'correct')
        _, rstate = _http_json(self.base_url, '/api/review/state', token=self.token)
        self.assertEqual(rstate['total_issues'], 0)

    def test_p2_digest_race_during_open_retries_and_returns_409_code(self):
        from unittest.mock import patch
        from server.session import review_file_signature as real_sig

        blank = self._make_blank_pdf('digest_race.pdf', 1)
        _http_json(self.base_url, '/api/setup/import', method='POST', token=self.token,
                   body={'kind': 'blank', 'paths': [str(blank)]})
        proj_path = Path(self.tmp.name) / 'digest_race.gradedesk.json'
        _http_json(self.base_url, '/api/projects/save', method='POST', token=self.token,
                   body={'path': str(proj_path)})

        # Transient digest race recovers cleanly via retry -> 200
        calls = {'n': 0}

        def flaky_sig(*args, **kwargs):
            calls['n'] += 1
            if calls['n'] == 1:
                raise OSError('项目文件正在更新，请重试保存。')
            return real_sig(*args, **kwargs)

        with patch('server.session.review_file_signature', side_effect=flaky_sig):
            s_ok, _ = _http_json(self.base_url, '/api/projects/open', method='POST', token=self.token,
                                 body={'path': str(proj_path)})
        self.assertEqual(s_ok, 200)

        # Persistent digest race returns 409 with project_file_conflict (never 500)
        with patch('server.session.review_file_signature', side_effect=OSError('项目文件正在更新，请重试保存。')):
            s_err, body_err = _http_json(self.base_url, '/api/projects/open', method='POST', token=self.token,
                                         body={'path': str(proj_path)})
        self.assertEqual(s_err, 409)
        self.assertEqual(body_err.get('code'), 'project_file_conflict')

    def test_r6_transcription_only_edit_reconciles_verdict_and_blocks_contradiction(self):
        import fitz
        from unittest.mock import patch
        from core.layout import output_issue

        blank = self._make_blank_pdf('r6_trans_reconcile.pdf', 1)
        _http_json(self.base_url, '/api/setup/import', method='POST', token=self.token,
                   body={'kind': 'blank', 'paths': [str(blank)]})
        _http_json(self.base_url, '/api/questions', method='POST', token=self.token,
                   body={'id': 'Q1', 'page': 1, 'label': '1', 'type': '选择',
                         'prompt': '( ) 1. A. cat  B. dog', 'answer': 'A', 'rubric': '选 A 得满分，错选不得分。',
                         'write_box': [0.10, 0.10, 0.30, 0.16], 'confirm': True})
        _http_json(self.base_url, '/api/questions', method='POST', token=self.token,
                   body={'id': 'Q2', 'page': 1, 'label': '2', 'type': '填空',
                         'prompt': '2. ____', 'answer': 'apple', 'rubric': '拼写完全一致给分',
                         'write_box': [0.10, 0.25, 0.35, 0.31], 'confirm': True})
        _http_json(self.base_url, '/api/questions/approve-layout', method='POST', token=self.token)
        _http_json(self.base_url, '/api/batches/pending/import', method='POST', token=self.token,
                   body={'side': 'fronts', 'paths': [str(blank)]})
        _, committed = _http_json(self.base_url, '/api/batches/pending/commit', method='POST', token=self.token,
                                  body={'name': 'R6TransBatch'})
        bid = committed['batch_id']
        sess = self.app.state.session
        sess.project['layout_engine_version'] = 86
        page0 = sess.project['submissions'][0]['pages'][0]
        sess.project['runs'].append({
            'submission': 0, 'revision': sess.project['revision'], 'coordinate_space': 'template',
            'pipeline_version': 121, 'review_pages': {'1': page0},
            'registrations': {'1': {'alignment_checked': True}},
            'results': [
                {'id': 'Q1', 'page': 1, 'verdict': 'incorrect', 'reviewed': True, 'auto_approved': True,
                 'transcription': 'C', 'reason': '学生选 C，参考选项 A', 'mark_box': [0.22, 0.11, 0.28, 0.15]},
                {'id': 'Q2', 'page': 1, 'verdict': 'correct', 'reviewed': True, 'auto_approved': True,
                 'transcription': 'apple', 'reason': '拼写一致', 'mark_box': [0.22, 0.26, 0.28, 0.30]},
            ],
            'auto_review_summary': {'attempted': 0, 'resolved': 0, 'remaining': 0},
        })
        proj_path = Path(self.tmp.name) / 'r6_trans_reconcile.gradedesk.json'
        _http_json(self.base_url, '/api/projects/save', method='POST', token=self.token,
                   body={'path': str(proj_path)})

        # Move Q1 write_box -> start partial regrade returning 'B' (incorrect)
        _http_json(self.base_url, '/api/questions/Q1', method='PUT', token=self.token,
                   body={'write_box': [0.40, 0.10, 0.65, 0.16], 'confirm': True})
        _http_json(self.base_url, '/api/questions/approve-layout', method='POST', token=self.token)

        started = threading.Event()
        release = threading.Event()

        def slow_choice_grade(*_args, **_kwargs):
            started.set()
            release.wait(timeout=3)
            return {
                'coordinate_space': 'template',
                'pipeline_version': 121,
                'results': [
                    {'id': 'Q1', 'page': 1, 'verdict': 'incorrect', 'reviewed': False,
                     'transcription': 'B', 'reason': '学生选 B，参考选项 A',
                     'mark_box': [0.46, 0.11, 0.52, 0.15]},
                ],
                'auto_review_summary': {'attempted': 1, 'resolved': 1, 'remaining': 0},
            }

        fake_conn = ({'provider': 'mock', 'url': 'https://mock.local/v1', 'model': 'm', 'key': 'k',
                      '_grading_mode': 'fast', 'timeout_seconds': 60, 'max_calls': 10, '_auto_max_calls': False,
                      'parallel_limit': 1, '_meter': {'calls': 0, 'tokens': 0}}, None, 'issues')
        with patch('server.workflow_ops._build_grade_connections', return_value=fake_conn), \
             patch('server.workflow_ops.grade_with_review', side_effect=slow_choice_grade):
            s_g, task = _http_json(self.base_url, f'/api/batches/{bid}/grade', method='POST', token=self.token,
                                   body={'mode': 'fast'})
            self.assertEqual(s_g, 200)
            self.assertTrue(started.wait(timeout=3))

            # Mid-flight: teacher edits ONLY transcription to 'A' (exact Step4ReviewView payload)
            s_tr, _ = _http_json(self.base_url, '/api/review/runs/0/items/Q1', method='PUT', token=self.token,
                                 body={'transcription': 'A', 'action': 'transcribe'})
            self.assertEqual(s_tr, 200)
            release.set()
            snap = self._wait_task(task['id'])
            self.assertEqual(snap['result']['completed'], 1)
            self.assertEqual(snap['result']['remaining'], 0)

        _http_json(self.base_url, '/api/projects/open', method='POST', token=self.token,
                   body={'path': str(proj_path)})
        q1 = next(r for r in sess.project['runs'][0]['results'] if r['id'] == 'Q1')
        self.assertEqual(q1['transcription'], 'A')
        self.assertTrue(q1.get('teacher_transcription'))
        self.assertFalse(q1.get('teacher_verdict'))
        self.assertEqual(q1['verdict'], 'correct')
        self.assertIn('学生选 A', q1['reason'])

        # Export PDF and compare rendered Q1 pixels against an incorrect mark to verify tick vs circle
        out_dir = Path(self.tmp.name) / 'r6_trans_pdf'
        s_exp, exp = _http_json(self.base_url, '/api/print/face-pdf', method='POST', token=self.token,
                                body={'batch_id': bid, 'side': 1, 'action': 'export', 'folder': str(out_dir)})
        self.assertEqual(s_exp, 200)
        with fitz.open(exp['path']) as doc:
            correct_pix = doc[0].get_pixmap(clip=fitz.Rect(0, 0, doc[0].rect.width, doc[0].rect.height * 0.22)).samples

        _http_json(self.base_url, '/api/review/runs/0/items/Q1', method='PUT', token=self.token,
                   body={'transcription': 'B', 'action': 'transcribe'})
        s_exp2, exp2 = _http_json(self.base_url, '/api/print/face-pdf', method='POST', token=self.token,
                                  body={'batch_id': bid, 'side': 1, 'action': 'export', 'folder': str(out_dir)})
        self.assertEqual(s_exp2, 200)
        with fitz.open(exp2['path']) as doc2:
            wrong_pix = doc2[0].get_pixmap(clip=fitz.Rect(0, 0, doc2[0].rect.width, doc2[0].rect.height * 0.22)).samples
        self.assertNotEqual(correct_pix, wrong_pix)

        # Non-choice Q2: editing transcription alone enters needs_review and blocks PDF export
        _http_json(self.base_url, '/api/review/runs/0/items/Q2', method='PUT', token=self.token,
                   body={'transcription': 'aple', 'action': 'transcribe'})
        q2 = next(r for r in sess.project['runs'][0]['results'] if r['id'] == 'Q2')
        self.assertEqual(q2['verdict'], 'needs_review')
        self.assertTrue(q2.get('teacher_transcription'))
        s_blk, _ = _http_json(self.base_url, '/api/print/face-pdf', method='POST', token=self.token,
                              body={'batch_id': bid, 'side': 1, 'action': 'export', 'folder': str(out_dir)})
        self.assertEqual(s_blk, 400)

        # Defense-in-depth invariant: contradictory raw choice record cannot pass output_issue
        self.assertEqual(
            output_issue({'id': 'Q1', 'page': 1, 'verdict': 'incorrect', 'transcription': 'A',
                          'reason': '学生选 B，参考选项 A', 'mark_box': [0.2, 0.1, 0.26, 0.15]}),
            '答案待判断',
        )

    def test_r6_transcription_only_edit_preserved_across_full_regrade(self):
        from unittest.mock import patch

        blank = self._make_blank_pdf('r6_trans_full.pdf', 1)
        _http_json(self.base_url, '/api/setup/import', method='POST', token=self.token,
                   body={'kind': 'blank', 'paths': [str(blank)]})
        _http_json(self.base_url, '/api/questions', method='POST', token=self.token,
                   body={'id': 'Q1', 'page': 1, 'label': '1', 'type': '选择',
                         'prompt': '( ) 1. A. cat  B. dog', 'answer': 'A', 'rubric': '选 A 得满分，错选不得分。',
                         'write_box': [0.10, 0.10, 0.30, 0.16], 'confirm': True})
        _http_json(self.base_url, '/api/questions', method='POST', token=self.token,
                   body={'id': 'Q2', 'page': 1, 'label': '2', 'type': '填空',
                         'prompt': '2. ____', 'answer': 'apple', 'rubric': '拼写一致给分',
                         'write_box': [0.10, 0.30, 0.35, 0.36], 'confirm': True})
        _http_json(self.base_url, '/api/questions/approve-layout', method='POST', token=self.token)
        _http_json(self.base_url, '/api/batches/pending/import', method='POST', token=self.token,
                   body={'side': 'fronts', 'paths': [str(blank)]})
        _, committed = _http_json(self.base_url, '/api/batches/pending/commit', method='POST', token=self.token,
                                  body={'name': 'R6FullTransBatch'})
        bid = committed['batch_id']
        sess = self.app.state.session
        sess.project['layout_engine_version'] = 86
        page0 = sess.project['submissions'][0]['pages'][0]
        sess.project['runs'].append({
            'submission': 0, 'revision': sess.project['revision'], 'coordinate_space': 'template',
            'pipeline_version': 121, 'review_pages': {'1': page0},
            'registrations': {'1': {'alignment_checked': True}},
            'results': [
                {'id': 'Q1', 'page': 1, 'verdict': 'incorrect', 'reviewed': True, 'auto_approved': True,
                 'transcription': 'B', 'reason': '学生选 B，参考选项 A', 'mark_box': [0.22, 0.11, 0.28, 0.15]},
                {'id': 'Q2', 'page': 1, 'verdict': 'incorrect', 'reviewed': True, 'auto_approved': True,
                 'transcription': 'aple', 'reason': '拼写错误', 'mark_box': [0.22, 0.31, 0.28, 0.35]},
            ],
            'auto_review_summary': {'attempted': 0, 'resolved': 0, 'remaining': 0},
        })
        proj_path = Path(self.tmp.name) / 'r6_trans_full.gradedesk.json'
        _http_json(self.base_url, '/api/projects/save', method='POST', token=self.token,
                   body={'path': str(proj_path)})

        # Teacher modifies ONLY transcription on Q1 ('A') and Q2 ('apple')
        _http_json(self.base_url, '/api/review/runs/0/items/Q1', method='PUT', token=self.token,
                   body={'transcription': 'A', 'action': 'transcribe'})
        _http_json(self.base_url, '/api/review/runs/0/items/Q2', method='PUT', token=self.token,
                   body={'transcription': 'apple', 'action': 'transcribe'})

        fake_conn = ({'provider': 'mock', 'url': 'https://mock.local/v1', 'model': 'm', 'key': 'k',
                      '_grading_mode': 'fast', 'timeout_seconds': 60, 'max_calls': 10, '_auto_max_calls': False,
                      'parallel_limit': 1, '_meter': {'calls': 0, 'tokens': 0}}, None, 'issues')
        # Full regrade with preserve_teacher=True where model returns 'D' on Q1 and 'orange' on Q2
        with patch('server.workflow_ops._build_grade_connections', return_value=fake_conn), \
             patch('server.workflow_ops.grade_with_review', return_value={
                 'coordinate_space': 'template',
                 'pipeline_version': 121,
                 'results': [
                     {'id': 'Q1', 'page': 1, 'verdict': 'incorrect', 'reviewed': False,
                      'transcription': 'D', 'reason': '学生选 D，参考选项 A', 'mark_box': [0.22, 0.11, 0.28, 0.15]},
                     {'id': 'Q2', 'page': 1, 'verdict': 'incorrect', 'reviewed': False,
                      'transcription': 'orange', 'reason': '写的是 orange', 'mark_box': [0.22, 0.31, 0.28, 0.35]},
                 ],
                 'auto_review_summary': {'attempted': 0, 'resolved': 0, 'remaining': 0},
             }):
            s_full, task = _http_json(self.base_url, f'/api/batches/{bid}/grade', method='POST', token=self.token,
                                      body={'mode': 'fast', 'full': True, 'preserve_teacher': True})
            self.assertEqual(s_full, 200)
            snap = self._wait_task(task['id'])
            self.assertEqual(snap['result']['remaining'], 1)

        _http_json(self.base_url, '/api/projects/open', method='POST', token=self.token,
                   body={'path': str(proj_path)})
        by_id = {r['id']: r for r in sess.project['runs'][0]['results']}
        self.assertEqual(by_id['Q1']['transcription'], 'A')
        self.assertTrue(by_id['Q1'].get('teacher_transcription'))
        self.assertEqual(by_id['Q1']['verdict'], 'correct')
        self.assertIn('学生选 A', by_id['Q1']['reason'])

        self.assertEqual(by_id['Q2']['transcription'], 'apple')
        self.assertTrue(by_id['Q2'].get('teacher_transcription'))
        self.assertEqual(by_id['Q2']['verdict'], 'needs_review')

    def test_r6_drag_only_mark_keeps_new_verdict_and_manual_position(self):
        import fitz
        from unittest.mock import patch

        blank = self._make_blank_pdf('r6_drag_only.pdf', 1)
        _http_json(self.base_url, '/api/setup/import', method='POST', token=self.token,
                   body={'kind': 'blank', 'paths': [str(blank)]})
        _http_json(self.base_url, '/api/questions', method='POST', token=self.token,
                   body={'id': 'Q1', 'page': 1, 'label': '1', 'type': '选择',
                         'prompt': '( ) 1. A. cat  B. dog', 'answer': 'A', 'rubric': '选 A 得满分，错选不得分。',
                         'write_box': [0.10, 0.10, 0.30, 0.16], 'confirm': True})
        _http_json(self.base_url, '/api/questions/approve-layout', method='POST', token=self.token)
        _http_json(self.base_url, '/api/batches/pending/import', method='POST', token=self.token,
                   body={'side': 'fronts', 'paths': [str(blank)]})
        _, committed = _http_json(self.base_url, '/api/batches/pending/commit', method='POST', token=self.token,
                                  body={'name': 'R6DragBatch'})
        bid = committed['batch_id']
        sess = self.app.state.session
        sess.project['layout_engine_version'] = 86
        page0 = sess.project['submissions'][0]['pages'][0]
        sess.project['runs'].append({
            'submission': 0, 'revision': sess.project['revision'], 'coordinate_space': 'template',
            'pipeline_version': 121, 'review_pages': {'1': page0},
            'registrations': {'1': {'alignment_checked': True}},
            'results': [{'id': 'Q1', 'page': 1, 'verdict': 'correct', 'reviewed': True, 'auto_approved': True,
                         'transcription': 'A', 'reason': '学生选 A，参考选项 A',
                         'mark_box': [0.22, 0.11, 0.28, 0.15]}],
            'auto_review_summary': {'attempted': 0, 'resolved': 0, 'remaining': 0},
        })
        proj_path = Path(self.tmp.name) / 'r6_drag_only.gradedesk.json'
        _http_json(self.base_url, '/api/projects/save', method='POST', token=self.token,
                   body={'path': str(proj_path)})

        # Move write_box and start regrade where new region reads 'B' (incorrect)
        _http_json(self.base_url, '/api/questions/Q1', method='PUT', token=self.token,
                   body={'write_box': [0.40, 0.50, 0.70, 0.58], 'confirm': True})
        _http_json(self.base_url, '/api/questions/approve-layout', method='POST', token=self.token)

        started = threading.Event()
        release = threading.Event()

        def slow_grade(*_args, **_kwargs):
            started.set()
            release.wait(timeout=3)
            return {
                'coordinate_space': 'template',
                'pipeline_version': 121,
                'results': [{'id': 'Q1', 'page': 1, 'verdict': 'incorrect', 'reviewed': False,
                             'transcription': 'B', 'reason': '学生选 B，参考选项 A',
                             'mark_box': [0.42, 0.51, 0.48, 0.56]}],
                'auto_review_summary': {'attempted': 1, 'resolved': 1, 'remaining': 0},
            }

        fake_conn = ({'provider': 'mock', 'url': 'https://mock.local/v1', 'model': 'm', 'key': 'k',
                      '_grading_mode': 'fast', 'timeout_seconds': 60, 'max_calls': 10, '_auto_max_calls': False,
                      'parallel_limit': 1, '_meter': {'calls': 0, 'tokens': 0}}, None, 'issues')
        with patch('server.workflow_ops._build_grade_connections', return_value=fake_conn), \
             patch('server.workflow_ops.grade_with_review', side_effect=slow_grade):
            s_g, task = _http_json(self.base_url, f'/api/batches/{bid}/grade', method='POST', token=self.token,
                                   body={'mode': 'fast'})
            self.assertEqual(s_g, 200)
            self.assertTrue(started.wait(timeout=3))

            # Exact frontend drag request (no verdict field!)
            s_drag, _ = _http_json(self.base_url, '/api/review/runs/0/items/Q1', method='PUT', token=self.token,
                                   body={'mark_box': [0.55, 0.66, 0.61, 0.70], 'confirm_position': True, 'action': 'drag'})
            self.assertEqual(s_drag, 200)
            release.set()
            snap = self._wait_task(task['id'])
            self.assertEqual(snap['result']['completed'], 1)
            self.assertEqual(snap['result']['remaining'], 0)

        _http_json(self.base_url, '/api/projects/open', method='POST', token=self.token,
                   body={'path': str(proj_path)})
        q1 = sess.project['runs'][0]['results'][0]
        self.assertEqual(q1['verdict'], 'incorrect')
        self.assertEqual(q1['transcription'], 'B')
        self.assertFalse(q1.get('teacher_verdict'))
        self.assertTrue(q1.get('manual_mark'))
        self.assertEqual(q1['mark_box'], [0.55, 0.66, 0.61, 0.7])

        # Verify actual exported PDF places mark at dragged coordinates [0.55..0.61, 0.66..0.70]
        out_dir = Path(self.tmp.name) / 'r6_drag_pdf'
        s_exp, exp = _http_json(self.base_url, '/api/print/face-pdf', method='POST', token=self.token,
                                body={'batch_id': bid, 'side': 1, 'action': 'export', 'folder': str(out_dir)})
        self.assertEqual(s_exp, 200)
        with fitz.open(exp['path']) as doc:
            page = doc[0]
            drawings = page.get_drawings()
            self.assertGreater(len(drawings), 0)
            union = drawings[0]['rect']
            for d in drawings[1:]:
                union |= d['rect']
            cx_norm = ((union.x0 + union.x1) / 2) / page.rect.width
            cy_norm = ((union.y0 + union.y1) / 2) / page.rect.height
            self.assertAlmostEqual(cx_norm, 0.58, delta=0.04)
            self.assertAlmostEqual(cy_norm, 0.68, delta=0.04)

        # Full regrade with preserve_teacher=True still allows new model verdict/reading while keeping dragged mark_box
        with patch('server.workflow_ops._build_grade_connections', return_value=fake_conn), \
             patch('server.workflow_ops.grade_with_review', return_value={
                 'coordinate_space': 'template',
                 'pipeline_version': 121,
                 'results': [{'id': 'Q1', 'page': 1, 'verdict': 'correct', 'reviewed': False,
                              'transcription': 'A', 'reason': '学生选 A，参考选项 A',
                              'mark_box': [0.42, 0.51, 0.48, 0.56]}],
                 'auto_review_summary': {'attempted': 0, 'resolved': 0, 'remaining': 0},
             }):
            s_full, task2 = _http_json(self.base_url, f'/api/batches/{bid}/grade', method='POST', token=self.token,
                                       body={'mode': 'fast', 'full': True, 'preserve_teacher': True})
            self.assertEqual(s_full, 200)
            self._wait_task(task2['id'])

        _http_json(self.base_url, '/api/projects/open', method='POST', token=self.token,
                   body={'path': str(proj_path)})
        q1_after = sess.project['runs'][0]['results'][0]
        self.assertEqual(q1_after['verdict'], 'correct')
        self.assertEqual(q1_after['transcription'], 'A')
        self.assertFalse(q1_after.get('teacher_verdict'))
        self.assertTrue(q1_after.get('manual_mark'))
        self.assertEqual(q1_after['mark_box'], [0.55, 0.66, 0.61, 0.7])

    def test_r6_combined_verdict_transcription_and_mark_all_preserved(self):
        from unittest.mock import patch

        blank = self._make_blank_pdf('r6_combined_seq.pdf', 1)
        _http_json(self.base_url, '/api/setup/import', method='POST', token=self.token,
                   body={'kind': 'blank', 'paths': [str(blank)]})
        _http_json(self.base_url, '/api/questions', method='POST', token=self.token,
                   body={'id': 'Q1', 'page': 1, 'label': '1', 'type': '选择',
                         'prompt': '( ) 1. A. cat  B. dog', 'answer': 'A', 'rubric': '选 A 得满分，错选不得分。',
                         'write_box': [0.10, 0.10, 0.30, 0.16], 'confirm': True})
        _http_json(self.base_url, '/api/questions/approve-layout', method='POST', token=self.token)
        _http_json(self.base_url, '/api/batches/pending/import', method='POST', token=self.token,
                   body={'side': 'fronts', 'paths': [str(blank)]})
        _, committed = _http_json(self.base_url, '/api/batches/pending/commit', method='POST', token=self.token,
                                  body={'name': 'R6CombinedBatch'})
        bid = committed['batch_id']
        sess = self.app.state.session
        sess.project['layout_engine_version'] = 86
        page0 = sess.project['submissions'][0]['pages'][0]
        sess.project['runs'].append({
            'submission': 0, 'revision': sess.project['revision'], 'coordinate_space': 'template',
            'pipeline_version': 121, 'review_pages': {'1': page0},
            'registrations': {'1': {'alignment_checked': True}},
            'results': [{'id': 'Q1', 'page': 1, 'verdict': 'correct', 'reviewed': True, 'auto_approved': True,
                         'transcription': 'A', 'mark_box': [0.22, 0.11, 0.28, 0.15]}],
            'auto_review_summary': {'attempted': 0, 'resolved': 0, 'remaining': 0},
        })
        proj_path = Path(self.tmp.name) / 'r6_combined_seq.gradedesk.json'
        _http_json(self.base_url, '/api/projects/save', method='POST', token=self.token,
                   body={'path': str(proj_path)})

        _http_json(self.base_url, '/api/questions/Q1', method='PUT', token=self.token,
                   body={'write_box': [0.45, 0.40, 0.72, 0.48], 'confirm': True})
        _http_json(self.base_url, '/api/questions/approve-layout', method='POST', token=self.token)

        started = threading.Event()
        release = threading.Event()

        def slow_grade(*_args, **_kwargs):
            started.set()
            release.wait(timeout=3)
            return {
                'coordinate_space': 'template',
                'pipeline_version': 121,
                'results': [{'id': 'Q1', 'page': 1, 'verdict': 'correct', 'reviewed': False,
                             'transcription': 'A', 'reason': '学生选 A，参考选项 A',
                             'mark_box': [0.48, 0.41, 0.54, 0.46]}],
                'auto_review_summary': {'attempted': 1, 'resolved': 1, 'remaining': 0},
            }

        fake_conn = ({'provider': 'mock', 'url': 'https://mock.local/v1', 'model': 'm', 'key': 'k',
                      '_grading_mode': 'fast', 'timeout_seconds': 60, 'max_calls': 10, '_auto_max_calls': False,
                      'parallel_limit': 1, '_meter': {'calls': 0, 'tokens': 0}}, None, 'issues')
        with patch('server.workflow_ops._build_grade_connections', return_value=fake_conn), \
             patch('server.workflow_ops.grade_with_review', side_effect=slow_grade):
            s_g, task = _http_json(self.base_url, f'/api/batches/{bid}/grade', method='POST', token=self.token,
                                   body={'mode': 'fast'})
            self.assertEqual(s_g, 200)
            self.assertTrue(started.wait(timeout=3))

            # Sequential UI operations: 1) drag mark, 2) save transcription, 3) set verdict
            _http_json(self.base_url, '/api/review/runs/0/items/Q1', method='PUT', token=self.token,
                       body={'mark_box': [0.60, 0.42, 0.66, 0.47], 'confirm_position': True, 'action': 'drag'})
            _http_json(self.base_url, '/api/review/runs/0/items/Q1', method='PUT', token=self.token,
                       body={'transcription': 'A与C均勾选', 'action': 'transcribe'})
            _http_json(self.base_url, '/api/review/runs/0/items/Q1', method='PUT', token=self.token,
                       body={'verdict': 'partial', 'is_blank': False, 'reviewed': True, 'action': 'partial'})
            release.set()
            snap = self._wait_task(task['id'])
            self.assertEqual(snap['result']['remaining'], 0)

        _http_json(self.base_url, '/api/projects/open', method='POST', token=self.token,
                   body={'path': str(proj_path)})
        q1 = sess.project['runs'][0]['results'][0]
        self.assertEqual(q1['verdict'], 'partial')
        self.assertTrue(q1.get('teacher_verdict'))
        self.assertEqual(q1['transcription'], 'A与C均勾选')
        self.assertTrue(q1.get('teacher_transcription'))
        self.assertEqual(q1['mark_box'], [0.6, 0.42, 0.66, 0.47])
        self.assertTrue(q1.get('manual_mark'))

        # Survives full regrade with preserve_teacher=True
        with patch('server.workflow_ops._build_grade_connections', return_value=fake_conn), \
             patch('server.workflow_ops.grade_with_review', return_value={
                 'coordinate_space': 'template',
                 'pipeline_version': 121,
                 'results': [{'id': 'Q1', 'page': 1, 'verdict': 'incorrect', 'reviewed': False,
                              'transcription': 'D', 'mark_box': [0.48, 0.41, 0.54, 0.46]}],
                 'auto_review_summary': {'attempted': 0, 'resolved': 0, 'remaining': 0},
             }):
            s_full, task2 = _http_json(self.base_url, f'/api/batches/{bid}/grade', method='POST', token=self.token,
                                       body={'mode': 'fast', 'full': True, 'preserve_teacher': True})
            self.assertEqual(s_full, 200)
            self._wait_task(task2['id'])

        _http_json(self.base_url, '/api/projects/open', method='POST', token=self.token,
                   body={'path': str(proj_path)})
        q1_after = sess.project['runs'][0]['results'][0]
        self.assertEqual(q1_after['verdict'], 'partial')
        self.assertTrue(q1_after.get('teacher_verdict'))
        self.assertEqual(q1_after['transcription'], 'A与C均勾选')
        self.assertTrue(q1_after.get('teacher_transcription'))
        self.assertEqual(q1_after['mark_box'], [0.6, 0.42, 0.66, 0.47])
        self.assertTrue(q1_after.get('manual_mark'))

    def test_r6_sidecar_only_continuous_churn_returns_review_sidecar_conflict(self):
        from unittest.mock import patch
        from core.project_store import load_project as real_load_project, write_review_edits

        blank = self._make_blank_pdf('r6_sidecar_churn.pdf', 1)
        _http_json(self.base_url, '/api/setup/import', method='POST', token=self.token,
                   body={'kind': 'blank', 'paths': [str(blank)]})
        _http_json(self.base_url, '/api/questions', method='POST', token=self.token,
                   body={'id': 'Q1', 'page': 1, 'label': '1', 'answer': 'ok', 'rubric': 'r',
                         'write_box': [0.2, 0.2, 0.5, 0.26], 'confirm': True})
        sess = self.app.state.session
        sess.project['runs'].append({
            'submission': 0, 'revision': sess.project['revision'], 'time': '2026-12-19 11:30:00',
            'model': 'm', 'coordinate_space': 'template',
            'results': [{'id': 'Q1', 'page': 1, 'verdict': 'correct', 'reviewed': True,
                         'mark_box': [0.2, 0.2, 0.3, 0.25]}],
        })
        proj_path = Path(self.tmp.name) / 'r6_sidecar_churn.gradedesk.json'
        _http_json(self.base_url, '/api/projects/save', method='POST', token=self.token,
                   body={'path': str(proj_path)})
        sidecar_path = proj_path.with_name(proj_path.name + '.review.json')
        disk_proj = real_load_project(proj_path)
        write_review_edits(proj_path, disk_proj, disk_proj['runs'][0],
                           [{'id': 'Q1', 'page': 1, 'verdict': 'incorrect', 'reviewed': True,
                             'teacher_verdict': True, 'mark_box': [0.2, 0.2, 0.3, 0.25]}])

        # Mode A: main file never changes, only .review.json updates during each load_project attempt
        attempts = {'n': 0}

        def churn_sidecar(target, **kwargs):
            attempts['n'] += 1
            res = real_load_project(target, **kwargs)
            fresh = real_load_project(proj_path)
            write_review_edits(
                proj_path, fresh, fresh['runs'][0],
                [{'id': 'Q1', 'page': 1, 'verdict': 'incorrect', 'reviewed': True,
                  'teacher_verdict': True, 'transcription': f'edit-{attempts["n"]}',
                  'mark_box': [0.2, 0.2, 0.3, 0.25]}],
            )
            return res

        with patch('server.session.load_project', side_effect=churn_sidecar):
            s_a, body_a = _http_json(self.base_url, '/api/projects/open', method='POST', token=self.token,
                                     body={'path': str(proj_path)})
        self.assertEqual(attempts['n'], 3)
        self.assertEqual(s_a, 409)
        self.assertEqual(body_a.get('code'), 'review_sidecar_conflict')
        self.assertTrue(sidecar_path.is_file())

        # Mode B: .review.json changes mid-digest inside review_sidecar_signature
        sidecar_calls = {'n': 0}

        def digest_churn(_path):
            sidecar_calls['n'] += 1
            raise OSError('待合并的批注记录（.review.json）正在更新，请稍后重试。')

        with patch('server.session.review_sidecar_signature', side_effect=digest_churn):
            s_b, body_b = _http_json(self.base_url, '/api/projects/open', method='POST', token=self.token,
                                     body={'path': str(proj_path)})
        self.assertEqual(sidecar_calls['n'], 3)
        self.assertEqual(s_b, 409)
        self.assertEqual(body_b.get('code'), 'review_sidecar_conflict')
        self.assertTrue(sidecar_path.is_file())

    def test_r7_confirm_position_preserves_mark_box_in_pdf_and_full_regrade(self):
        from unittest.mock import patch
        from core.batching import print_plan

        blank = self._make_blank_pdf('r7_confirm_pos.pdf', 1)
        _http_json(self.base_url, '/api/setup/import', method='POST', token=self.token,
                   body={'kind': 'blank', 'paths': [str(blank)]})
        _http_json(self.base_url, '/api/questions', method='POST', token=self.token,
                   body={'id': 'Q1', 'page': 1, 'label': '1', 'type': '选择',
                         'prompt': '( ) 1. A. cat  B. dog', 'answer': 'A', 'rubric': '选 A 得满分，错选不得分。',
                         'write_box': [0.16, 0.20, 0.24, 0.24], 'confirm': True})
        _http_json(self.base_url, '/api/questions/approve-layout', method='POST', token=self.token)
        _http_json(self.base_url, '/api/batches/pending/import', method='POST', token=self.token,
                   body={'side': 'fronts', 'paths': [str(blank)]})
        _, committed = _http_json(self.base_url, '/api/batches/pending/commit', method='POST', token=self.token,
                                  body={'name': 'R7PosBatch'})
        bid = committed['batch_id']
        sess = self.app.state.session
        sess.project['layout_engine_version'] = 86
        page0 = sess.project['submissions'][0]['pages'][0]
        target_box = [0.165, 0.205, 0.19, 0.235]
        sess.project['runs'].append({
            'submission': 0, 'revision': sess.project['revision'], 'coordinate_space': 'template',
            'pipeline_version': 121, 'review_pages': {'1': page0},
            'registrations': {'1': {'alignment_checked': True}},
            'results': [{'id': 'Q1', 'page': 1, 'verdict': 'incorrect', 'reviewed': False,
                         'geometry_review': True, 'transcription': 'B', 'reason': '学生选 B，参考选项 A',
                         'mark_box': target_box[:], 'corner_target': [0.10, 0.10, 0.18, 0.14]}],
            'auto_review_summary': {'attempted': 0, 'resolved': 0, 'remaining': 1},
        })

        # Click "确认当前批注位置" (no mark_box or verdict in payload)
        s_pos, _ = _http_json(self.base_url, '/api/review/runs/0/items/Q1', method='PUT', token=self.token,
                              body={'confirm_position': True, 'action': 'position'})
        self.assertEqual(s_pos, 200)
        q1 = sess.project['runs'][0]['results'][0]
        self.assertTrue(q1.get('manual_mark'))
        self.assertFalse(q1.get('teacher_verdict'))
        self.assertNotIn('corner_target', q1)

        # Print plan / corner_marks must preserve exact confirmed mark_box (not expand to [0.16, 0.20, 0.24, 0.24])
        plans = print_plan(sess.project, bid, 1, require_calibration=False)
        self.assertEqual(plans[0]['rows'][0]['mark_box'], target_box)

        # Full regrade with preserve_teacher=True updates verdict while preserving confirmed mark_box
        fake_conn = ({'provider': 'mock', 'url': 'https://mock.local/v1', 'model': 'm', 'key': 'k',
                      '_grading_mode': 'fast', 'timeout_seconds': 60, 'max_calls': 10, '_auto_max_calls': False,
                      'parallel_limit': 1, '_meter': {'calls': 0, 'tokens': 0}}, None, 'issues')
        with patch('server.workflow_ops._build_grade_connections', return_value=fake_conn), \
             patch('server.workflow_ops.grade_with_review', return_value={
                 'coordinate_space': 'template',
                 'pipeline_version': 121,
                 'results': [{'id': 'Q1', 'page': 1, 'verdict': 'correct', 'reviewed': False,
                              'transcription': 'A', 'reason': '学生选 A，参考选项 A',
                              'mark_box': [0.20, 0.21, 0.23, 0.235]}],
                 'auto_review_summary': {'attempted': 0, 'resolved': 0, 'remaining': 0},
             }):
            s_full, task = _http_json(self.base_url, f'/api/batches/{bid}/grade', method='POST', token=self.token,
                                      body={'mode': 'fast', 'full': True, 'preserve_teacher': True})
            self.assertEqual(s_full, 200)
            self._wait_task(task['id'])

        q1_after = sess.project['runs'][0]['results'][0]
        self.assertEqual(q1_after['verdict'], 'correct')
        self.assertFalse(q1_after.get('teacher_verdict'))
        self.assertEqual(q1_after['mark_box'], target_box)


if __name__ == '__main__':
    unittest.main()
