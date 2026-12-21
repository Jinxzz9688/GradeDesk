import assert from 'node:assert/strict';
import test from 'node:test';
import { appendPastedNames, dedupeRoster, parsePastedNames } from '../src/rosterTools.ts';

test('pasted names split on whitespace, line breaks, and common list separators', () => {
  assert.deepEqual(parsePastedNames('示例甲 示例乙\n示例丙\t示例丁、示例戊'), ['示例甲', '示例乙', '示例丙', '示例丁', '示例戊']);
});

test('pasted names append once and report duplicates already on the roster', () => {
  const result = appendPastedNames([{ id: '1', number: '', name: '示例甲' }], '示例乙\n示例甲 示例乙');
  assert.deepEqual(result.students.map(({ name }) => name), ['示例甲', '示例乙']);
  assert.equal(result.added, 1);
  assert.equal(result.skipped, 2);
});

test('pasting into a roster also removes its existing duplicate names', () => {
  const result = appendPastedNames([
    { id: '1', number: '', name: '示例甲' },
    { id: '2', number: '', name: '示例甲' },
  ], '示例乙');
  assert.deepEqual(result.students.map(({ name }) => name), ['示例甲', '示例乙']);
  assert.equal(result.removedExisting, 1);
  assert.equal(result.added, 1);
});

test('name deduplication normalizes spaces while retaining numbered namesakes', () => {
  const result = dedupeRoster([
    { id: '1', number: '001', name: '示例甲' },
    { id: '2', number: '', name: ' 示 例 甲 ' },
    { id: '3', number: '002', name: '示例甲' },
  ]);
  assert.deepEqual(result.students, [
    { id: '1', number: '001', name: '示例甲' },
    { id: '3', number: '002', name: '示例甲' },
  ]);
  assert.equal(result.removed, 1);
});
