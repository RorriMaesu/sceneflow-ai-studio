import {test} from 'node:test';
import assert from 'node:assert/strict';
import {activityJob,canStop,waitMessage} from '../src/activity-task.ts';

test('stop follows actual worker and prompt ownership states',()=>{
  for (const kind of ['export','master_export','speech','music','effects','align','transcribe']) {
    assert.equal(canStop({kind,status:'running'}),true);
    assert.equal(canStop({kind,status:'reconciling'}),false);
  }
  assert.equal(canStop({kind:'video',status:'awaiting_review'}),true);
  assert.equal(canStop({kind:'video',status:'running',has_prompt:0}),false);
  assert.equal(canStop({kind:'video',status:'reconciling',has_prompt:1}),true);
  assert.equal(canStop({kind:'plan',status:'running'}),false);
  assert.equal(canStop({kind:'export',status:'completed'}),false);
  assert.match(waitMessage({status:'running',cancel_requested:1}),/worker to confirm/);
});

test('legacy details preserve the exact approval and busy session reason',()=>{
  const base={status:'awaiting_review',kind:'video',snapshot:{scene_title:'B',source_asset_id:'first-photo'}};
  const photo=activityJob({...base,error:'Approve the exact starting still before automatic animation.'});
  assert.equal(photo.source_asset_id,'first-photo');
  assert.equal(photo.approval_kind,'photo');
  assert.equal(activityJob({...base,error:'Review the current storyboard and prompts before automatic generation.'}).approval_kind,'storyboard');
  const reason='Waiting for an existing story-helper session to finish or unload.';
  assert.equal(waitMessage({status:'queued',error:reason}),reason);
  assert.match(waitMessage({status:'queued',wait:{kind:'dependency',status:'failed'}}),/Review it/);
});
