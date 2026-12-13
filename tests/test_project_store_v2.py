import copy
import hashlib
import json
from collections import OrderedDict
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import fitz
import numpy as np

from app import App
from core.engine import overlay_pdf
from core.geometry import decode, encode
from core import image_store
from core.image_store import ImageAssetError, asset_directory, image_base64, image_bytes, image_pil
from core.print_reframe import page_key
from core.project_store import (load_project, new_project, review_file_signature,
                                write_json_atomic, write_project, write_review_edits)
from core.workflow import Workflow


def page(name, tone):
    pixels = np.full((36, 48, 3), 255, dtype=np.uint8)
    pixels[9:20, 12:26] = tone
    return encode(pixels, name)


def legacy_project():
    project = new_project()
    front = page('学生卷正面', 14)
    aligned = page('已对齐的正面', 33)
    blank = page('空白模板', 82)
    blank['answer_reference'] = page('参考试题', 105)
    row = dict(id='q1', page=1, verdict='correct', reviewed=True,
               manual_mark=True, mark_box=[.2, .3, .24, .35], transcription='word')
    run = dict(submission=0, revision=9, results=[row], time='test',
               review_pages={'1': aligned}, coordinate_space='template',
               original_results=[{**row, 'verdict': 'incorrect'}])
    project.update(version=1, project_id='project-v1', revision=9, blank=[blank],
                   context=[page('补充材料', 115)], pending_scan={'front': [front]},
                   submissions=[dict(name='001', pages=[front], mapping=[1], batch_id='c',
                                     student_id='local-id', student_name='示例', student_binding_locked=True)],
                   questions=[dict(id='q1', label='1', page=1, answer='word')],
                   batches=[dict(id='c', classroom={'id': 'class'}, absent_student_ids=['other-id'])],
                   runs=[run])
    return project


def inline_pages(value):
    """Compare the entire logical project, including all image bytes and notes."""
    if isinstance(value, dict):
        result = {k: inline_pages(v) for k, v in value.items()
                  if k not in ('image', 'image_ref', 'image_mime')}
        if 'image_ref' in value or 'image' in value:
            result['image'] = image_base64(value)
        return result
    if isinstance(value, list):
        return [inline_pages(v) for v in value]
    return value


class ProjectStoreV2Tests(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.path = self.root / 'lesson.gradedesk.json'

    def test_v1_migration_round_trip_including_nested_pages_and_teacher_edits(self):
        original = legacy_project()
        write_json_atomic(self.path, original)
        opened = load_project(self.path)
        self.assertEqual(opened, original)
        self.assertFalse(asset_directory(self.path).exists())

        saved_digest = page_key(opened['blank'][0])
        write_project(self.path, opened, expected_base=review_file_signature(self.path, opened))
        disk = json.loads(self.path.read_bytes())
        self.assertEqual(disk['version'], 2)
        self.assertNotIn('image', disk['blank'][0])
        self.assertNotIn('image', opened['submissions'][0]['pages'][0])
        self.assertEqual(disk['blank'][0]['image_mime'], 'image/png')
        self.assertIn('image_ref', disk['blank'][0]['answer_reference'])
        self.assertIn('image_ref', disk['runs'][0]['review_pages']['1'])
        reopened = load_project(self.path)
        self.assertEqual(page_key(reopened['blank'][0]), saved_digest)
        self.assertEqual(inline_pages(reopened), {**original, 'version': 2})
        self.assertEqual(image_bytes(reopened['blank'][0]), image_bytes(original['blank'][0]))

    def test_content_deduplication_and_repeated_save_never_rewrites_images(self):
        original = legacy_project()
        original['submissions'].append(copy.deepcopy(original['submissions'][0]))
        write_project(self.path, original)
        roots = asset_directory(self.path)
        assets = {p.name: p.stat().st_mtime_ns for p in roots.iterdir()}
        self.assertEqual(len(assets), 5)
        front = original['submissions'][0]['pages'][0]
        ref = front['image_ref']
        self.assertEqual(ref, f"assets/{hashlib.sha256(image_bytes(front)).hexdigest()[:16]}.png")
        self.assertEqual(original['submissions'][1]['pages'][0]['image_ref'], ref)
        self.assertEqual(original['pending_scan']['front'][0]['image_ref'], ref)
        with patch('core.image_store._write_once', side_effect=AssertionError('rewrote an asset')):
            write_project(self.path, original)
            write_project(self.path, load_project(self.path))
        self.assertEqual({p.name: p.stat().st_mtime_ns for p in roots.iterdir()}, assets)

    def test_save_as_is_independent_of_original_directory(self):
        with TemporaryDirectory(dir=self.root) as original_folder:
            source = Path(original_folder) / 'old.gradedesk.json'
            expected = legacy_project()
            write_json_atomic(source, expected)
            write_project(source, load_project(source))
            project = load_project(source)
            app = SimpleNamespace(path=str(source), project=project, status=Mock(),
                                  sync_settings=Mock(), autosave_path=self.root / 'autosave.gradedesk.json',
                                  _review_file_baseline=review_file_signature(source, project))
            self.assertTrue(App.save_to(app, self.path))
        self.assertFalse(source.exists())
        self.assertEqual(inline_pages(app.project), {**expected, 'version': 2})
        self.assertEqual(inline_pages(load_project(self.path)), {**expected, 'version': 2})

    def test_cleanup_waits_for_last_reference_and_preserves_other_files(self):
        original = legacy_project()
        write_project(self.path, original)
        folder = asset_directory(self.path)
        front = folder / Path(original['submissions'][0]['pages'][0]['image_ref']).name
        other = folder / 'notes.txt'
        other.write_text('leave this file alone')
        del original['submissions'][:]
        original['runs'].clear()
        write_project(self.path, original)
        self.assertTrue(front.exists())
        del original['pending_scan']
        write_project(self.path, original)
        self.assertFalse(front.exists())
        self.assertTrue(other.exists())
        self.assertEqual(len(list(folder.glob('*.png'))), 3)

    def test_missing_asset_reports_page_and_folder_and_does_not_return_stale_cache(self):
        project = legacy_project()
        write_project(self.path, project)
        loaded = load_project(self.path)
        target = loaded['submissions'][0]['pages'][0]
        image_pil(target)
        (asset_directory(self.path) / Path(target['image_ref']).name).unlink()
        for work in (lambda: load_project(self.path), lambda: image_pil(target)):
            with self.assertRaisesRegex(ImageAssetError, '学生卷正面.*lesson.gradedesk.json.assets'):
                work()
        app = SimpleNamespace(locked=lambda:False, load_into_app=Mock(), workspace_folder=self.path.parent / '作业')
        with patch('app.filedialog.askopenfilename', return_value=str(self.path)), patch('app.messagebox.showerror') as alert:
            App.open(app)
        self.assertEqual(alert.call_args.args[0], '无法读取项目资源')
        app.load_into_app.assert_not_called()

    def test_print_preview_renders_the_same_pixels_and_manual_mark(self):
        original = legacy_project()
        inline = copy.deepcopy(original)
        write_project(self.path, original)
        loaded = load_project(self.path)
        fingerprints = []
        for project in (inline, loaded):
            run = project['runs'][0]
            pdf = overlay_pdf(run['results'], [1], 195, 270, backgrounds=[run['review_pages']['1']])
            with fitz.open(stream=pdf, filetype='pdf') as document:
                output = document[0]
                fingerprints.append((hashlib.sha256(output.get_pixmap().samples).hexdigest(), output.get_drawings()))
        self.assertEqual(fingerprints[0], fingerprints[1])

    def test_failed_manifest_replace_keeps_assets_for_previous_version(self):
        project = legacy_project()
        write_project(self.path, project)
        disk_before = self.path.read_bytes()
        old = project['blank'][0]
        project['blank'] = [page('待保存的新卷', 65)]
        with patch('core.project_store.os.replace', side_effect=OSError('模拟同步锁')):
            with self.assertRaisesRegex(OSError, '模拟同步锁'):
                write_project(self.path, project)
        self.assertEqual(self.path.read_bytes(), disk_before)
        self.assertEqual(image_bytes(load_project(self.path)['blank'][0]), image_bytes(old))
        self.assertIn('image', project['blank'][0])
        write_project(self.path, project)
        self.assertEqual(load_project(self.path)['blank'][0]['name'], '待保存的新卷')
        self.assertFalse((asset_directory(self.path) / Path(old['image_ref']).name).exists())

    def test_short_cloud_sharing_lock_retries_atomic_commit(self):
        import os
        previous = os.replace
        lock = PermissionError('sharing violation')
        lock.winerror = 32
        attempts = []
        def replace(source, target):
            attempts.append(target)
            if len(attempts) == 1:
                raise lock
            return previous(source, target)
        with patch('core.project_store.os.replace', side_effect=replace), patch('core.project_store.time.sleep') as wait:
            write_project(self.path, new_project())
        self.assertEqual(len(attempts), 2)
        wait.assert_called_once()
        self.assertEqual(load_project(self.path)['version'], 2)

    def test_large_history_round_trips_with_review_journal_and_is_reused(self):
        original = legacy_project()
        original['records'] = [{'output': '模型原记录' * 100}]
        original['response_cache'] = {'key': {'output': '原返回内容' * 100}}
        expected = {**copy.deepcopy(original), 'version': 2}
        with patch('core.project_store._INLINE_LIMIT', 150):
            write_project(self.path, original)
            disk = json.loads(self.path.read_bytes())
            self.assertIn('history_ref', disk)
            self.assertIn('image_ref', disk['runs'][0]['review_pages']['1'])
            self.assertNotIn('records', disk)
            loaded = load_project(self.path)
            self.assertEqual(inline_pages(loaded), expected)
            with patch('core.image_store._write_once', side_effect=AssertionError('rewrote an asset')):
                write_project(self.path, loaded)

            row = loaded['runs'][0]['results'][0]
            row['verdict'] = 'incorrect'
            before = self.path.read_bytes()
            write_review_edits(self.path, loaded, loaded['runs'][0], [row])
            self.assertEqual(self.path.read_bytes(), before)
            self.assertEqual(load_project(self.path)['runs'][0]['results'][0], row)

    def test_draft_assets_recover_and_are_removed_only_after_full_save(self):
        draft = self.root / 'autosave.gradedesk.json'
        project = legacy_project()
        app = SimpleNamespace(path=None, project=project, status=Mock(),
                              sync_settings=Mock(), autosave_path=draft)
        Workflow.checkpoint(app)
        self.assertTrue(asset_directory(draft).is_dir())
        app.project = load_project(draft)
        expected = inline_pages(app.project)
        self.assertTrue(App.save_to(app, self.path))
        self.assertFalse(draft.exists())
        self.assertFalse(asset_directory(draft).exists())
        self.assertEqual(inline_pages(app.project), expected)
        self.assertEqual(inline_pages(load_project(self.path)), expected)

    def test_lru_is_bounded_and_cv_mutation_does_not_change_cached_pixels(self):
        project = legacy_project()
        write_project(self.path, project)
        a = project['blank'][0]
        b = project['context'][0]
        with patch('core.image_store._DECODED', OrderedDict()), patch('core.image_store._decoded_bytes', 0), \
             patch('core.image_store.MAX_DECODED_PAGES', 1), \
             patch('core.image_store._decode', wraps=image_store._decode) as decoder:
            pixels = decode(a)
            pixels[:]=0
            self.assertEqual(int(decode(a)[0,0,0]), 255)
            self.assertEqual(decoder.call_count, 1)
            decode(b)
            decode(a)
            self.assertEqual(decoder.call_count, 3)

    def test_invalid_reference_is_rejected_before_accessing_other_files(self):
        project = legacy_project()
        write_project(self.path, project)
        disk = json.loads(self.path.read_bytes())
        disk['blank'][0]['image_ref'] = 'assets/../secret.png'
        write_json_atomic(self.path, disk)
        with self.assertRaisesRegex(ImageAssetError, '引用格式无效'):
            load_project(self.path)
