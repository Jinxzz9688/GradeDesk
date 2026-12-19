import assert from 'node:assert/strict';
import test from 'node:test';
import { singleModelRoute, stageModelIds } from '../src/modelRouting.ts';

test('using only a relay switches off pinned stages without erasing them', () => {
  const hub = {
    enabled: false, active_vendor: 'openai', preset: 'custom_stages',
    vendors: { custom: { model: 'vision', enabled: true }, openai: { model: 'old' } },
    stages: { primary: { vendor: 'dashscope', model: 'old' }, review: { vendor: 'custom' } },
  };
  const route = singleModelRoute(hub, 'custom');
  assert.equal(route.enabled, true);
  assert.equal(route.active_vendor, 'custom');
  assert.equal(route.preset, 'single_direct');
  assert.deepEqual(route.stages, hub.stages);
  assert.deepEqual(route.vendors, hub.vendors);
  assert.equal(hub.preset, 'custom_stages');
});

test('the stage picker offers discovered gateway models without duplicating curated ones', () => {
  assert.deepEqual(stageModelIds([], ['relay-vision', 'other'], true), ['relay-vision', 'other']);
  const models = [{ id: 'text', vision: false }, { id: 'vision', vision: true }];
  assert.deepEqual(stageModelIds(models, ['vision', 'text', 'extra'], true), ['vision', 'extra']);
  assert.deepEqual(stageModelIds(models, ['vision', 'text', 'extra'], false), ['text', 'vision', 'extra']);
});
