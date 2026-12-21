"""Headless tests for theme tokens and the desktop project state."""
import ctypes
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from core.app_state import DONE, NOT_STARTED, WORKING, compute_step_states, read_recent_projects, remember_project




class RecentProjectTests(unittest.TestCase):
    def test_reorder_dedupe_cap_and_timestamp(self):
        with TemporaryDirectory() as folder:
            root=Path(folder)
            index=root/'prefs'/'recent_projects.json'
            for n in range(7):
                p=root/f'作业 {n}.gradedesk.json'
                p.write_text('{}',encoding='utf8')
                remember_project(index,p)
            target=root/'作业 3.gradedesk.json'
            remember_project(index,root/'.'/target.name)
            items=read_recent_projects(index)
            self.assertEqual([r['name'] for r in items],['作业 3','作业 6','作业 5','作业 4','作业 2','作业 1','作业 0'])
            self.assertTrue(items[0]['saved_at'])
            self.assertEqual(items[0]['path'],str(target.resolve()))

    def test_damaged_json_and_missing_file_do_not_block_access(self):
        with TemporaryDirectory() as folder:
            root=Path(folder);index=root/'recent.json'
            index.write_text('{broken',encoding='utf8')
            self.assertEqual(read_recent_projects(index),[])
            p=root/'test.gradedesk.json';p.write_text('{}',encoding='utf8');remember_project(index,p)
            p.unlink()
            item=read_recent_projects(index)[0]
            self.assertEqual(item['name'],'test')
            index.write_text(json.dumps([None,{'path':'\0'},item,item]),encoding='utf8')
            self.assertEqual(read_recent_projects(index),[item])


class StepStateTests(unittest.TestCase):
    def test_empty_and_partial_project(self):
        self.assertEqual(compute_step_states({}),dict(states=(NOT_STARTED,)*5,pending_review=0))
        project=dict(blank=[{}],questions=[{'confirmed':False}],pending_scan={'fronts':[{}]})
        self.assertEqual(compute_step_states(project),
                         dict(states=(DONE,WORKING,WORKING,NOT_STARTED,NOT_STARTED),pending_review=0))

    def test_only_most_recent_current_official_results_and_wait_for_both_faces(self):
        item=dict(verdict='correct',mark_box=[.2,.2,.3,.3],reviewed=True)
        pending={**item,'verdict':'needs_review'}
        project=dict(blank=[{}],questions=[{'confirmed':True}],revision=4,
                     submissions=[dict(batch_id='a',mapping=[1,2]),dict(batch_id='a',excluded=True,mapping=[1])],
                     runs=[dict(submission=0,revision=4,results=[pending,pending]),
                           dict(submission=0,revision=4,results=[pending]),
                           dict(submission=0,revision=3,results=[pending,pending]),
                           dict(submission=0,revision=4,comparison_only=True,results=[pending,pending]),
                           dict(submission=1,revision=4,results=[pending])])
        self.assertEqual(compute_step_states(project),dict(states=(DONE,DONE,DONE,WORKING,NOT_STARTED),pending_review=1))
        project['runs'][1]['results']=[item]
        self.assertEqual(compute_step_states(project),dict(states=(DONE,DONE,DONE,DONE,WORKING),pending_review=0))
        job=dict(batch_id='a',side=1,revision=4,status='教师确认完成')
        project['print_jobs']=[job]
        self.assertEqual(compute_step_states(project)['states'][-1],WORKING)
        project['print_jobs'].append({**job,'side':2})
        self.assertEqual(compute_step_states(project)['states'][-1],DONE)
