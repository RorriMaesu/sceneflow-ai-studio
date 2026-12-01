import {test} from 'node:test';
import assert from 'node:assert/strict';
import {eligiblePlanningModels, selectPlanningModel} from '../src/planning-models.ts';

test('planning resolves a recovered model selection against current local text-generation capabilities', () => {
  const model = (name, capabilities, extra = {}) => ({name, capabilities, ...extra});
  const choices = eligiblePlanningModels([
    model('embedding', ['embedding']), model('unknown', undefined),
    model('remote-a', ['completion'], {remote_host: 'cloud'}),
    model('remote-b', ['completion'], {remote_model: 'hosted'}),
    model('remote-c:cloud', ['completion']), model('remote-d-cloud', ['completion']),
    model('writer', ['completion']), model('multimodal', ['vision','completion']),
  ]);
  assert.deepEqual(choices.map(m => m.name), ['writer', 'multimodal']);
  assert.equal(selectPlanningModel(choices, 'embedding'), 'writer');
  assert.equal(selectPlanningModel(choices, 'multimodal'), 'multimodal');
  assert.equal(selectPlanningModel([], 'writer'), '');
});
