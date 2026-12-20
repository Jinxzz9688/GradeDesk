import assert from 'node:assert/strict';
import test from 'node:test';
import { gradeNotification } from '../src/gradeNotification.ts';

test('a failed reviewer is not a budget pause', () => {
  const result = { completed: 1, partial: 1, remaining: 1, stop_reason: null };
  const message = gradeNotification(result);
  assert.match(message, /部分完成 1 份/);
  assert.doesNotMatch(message, /预算|上限/);
  assert.doesNotMatch(gradeNotification({ unprocessed: 2 }), /预算|上限/);
  const summary = '复核连接中断，初读已保存';
  assert.equal(gradeNotification({ ...result, summary_message: summary }), summary);
});

test('budget stops and failed regrades keep their distinct guidance', () => {
  const partial = { completed: 1, partial: 1, unprocessed: 2 };
  assert.match(gradeNotification({ ...partial, stop_reason: 'budget_reached' }), /预算.*部分完成 1 份.*2 份未批改/);
  assert.match(gradeNotification({ ...partial, stop_reason: 'budget_too_low' }), /调高/);
  const failed = { failed: 1, remaining: 3, legacy_remaining: 2, incomplete_regrade: 1 };
  assert.match(gradeNotification(failed), /旧版本遗留 2 题.*1 份重批未完成/);
});
