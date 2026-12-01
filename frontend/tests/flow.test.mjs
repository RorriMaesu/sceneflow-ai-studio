import {test} from 'node:test';import assert from 'node:assert/strict';
import {nextStep,neededScenes,reviewCandidate} from '../src/flow.ts';
const scene=(id)=>({id,body:{},revision_id:'r',assets:[],selected_image_id:null,selected_video_id:null});
const project={id:'p',scenes:[scene('one'),scene('two')],timeline:{clips:[]}};
test('guided next actions respect dependencies and never require choosing a model filename',()=>{
  assert.equal(nextStep({...project,scenes:[]},[]).page,'Storyboard');
  assert.equal(nextStep(project,[]).page,'Image Studio');
  const photos=project.scenes.map(s=>({...s,selected_image_id:'photo',assets:[{id:'photo',approved:1}]}));
  assert.equal(nextStep({...project,scenes:photos},[]).page,'Video Studio');
  assert.equal(neededScenes({...project,scenes:photos},'video').length,2);
  assert.equal(nextStep(project,[{project_id:'p',status:'running'}]).page,'Generation Queue');
});
test('photo review is offered before regenerating an available current candidate',()=>{
  const candidate={...scene('one'),assets:[{id:'a',kind:'image',metadata:{scene_revision_id:'r'}}]};
  assert.equal(neededScenes({...project,scenes:[candidate]},'image').length,0);
  assert.equal(neededScenes({...project,scenes:[candidate]},'video').length,0);
});
test('planning already in progress does not invite a duplicate plan for an empty project',()=>assert.equal(nextStep({...project,scenes:[]},[{project_id:'p',kind:'plan',status:'queued'}]).page,'Generation Queue'));

test('guided editing without generation starts with a file and reuses the empty scene on retry', () => {
  const first = nextStep({...project, scenes: []}, [], false);
  assert.equal(first.action, 'import');
  assert.equal(first.sceneId, undefined);
  const retry = nextStep({...project, scenes: [{...scene('empty'), title: 'Garden'}]}, [], false);
  assert.equal(retry.action, 'import');
  assert.equal(retry.sceneId, 'empty');
  assert.match(retry.detail, /Garden/);
  assert.equal(nextStep(project, [{project_id: 'p', status: 'queued'}], false).page, 'Generation Queue');
});

test('imported approved footage goes directly to editing and exporting', () => {
  const imported = {
    ...scene('archive'), selected_video_id: 'footage', video_current: true,
    assets: [{ id: 'footage', kind: 'video', approved: 1, metadata: { provenance: 'user_import' } }],
  };
  const cut = { ...project, scenes: [imported] };
  assert.equal(nextStep(cut, []).page, 'Timeline');
  assert.equal(nextStep(cut, [], false).page, 'Timeline');
  assert.deepEqual(neededScenes(cut, 'image'), []);
  assert.deepEqual(neededScenes(cut, 'video'), []);
  assert.equal(nextStep({ ...cut, timeline: { clips: [{ asset_id: 'footage' }] } }, []).page, 'Exports');
  const mixed = { ...cut, scenes: [imported, scene('new')] };
  assert.deepEqual(neededScenes(mixed, 'image').map(s => s.id), ['new']);
});

test('unselected clip candidates route to review without requesting another render', () => {
  const candidate = {
    ...scene('motion'), title: 'The chase', selected_image_id: 'still', image_current: true,
    assets: [
      { id: 'still', kind: 'image', approved: 1, metadata: {} },
      { id: 'take', kind: 'video', source_asset_id: 'still', metadata: { scene_revision_id: 'r' } },
    ],
  };
  const cut = { ...project, scenes: [candidate] };
  assert.equal(reviewCandidate(candidate, 'video').id, 'take');
  assert.equal(nextStep(cut, []).sceneId, 'motion');
  assert.equal(nextStep(cut, []).page, 'Video Studio');
  assert.deepEqual(neededScenes(cut, 'video'), []);
  for (const stale of [{ ...candidate.assets[1], source_asset_id: 'older-photo' }, {
    ...candidate.assets[1], metadata: { scene_revision_id: 'old-revision' },
  }]) {
    const revised = { ...candidate, assets: [candidate.assets[0], stale] };
    assert.equal(reviewCandidate(revised, 'video'), undefined);
    assert.equal(neededScenes({ ...cut, scenes: [revised] }, 'video').length, 1);
  }
});

test('a mask cannot become a suggested photo, and an active render takes precedence', () => {
  const masked = { ...scene('masked'), assets: [
    { id: 'mask', kind: 'image', metadata: { role: 'edit_mask', scene_revision_id: 'r' } },
  ] };
  const cut = { ...project, scenes: [masked] };
  assert.equal(reviewCandidate(masked, 'image'), undefined);
  assert.equal(neededScenes(cut, 'image').length, 1);
  assert.equal(nextStep(cut, [{ project_id: cut.id, status: 'running' }]).page, 'Generation Queue');
});
