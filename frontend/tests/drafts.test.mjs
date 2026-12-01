import {test} from 'node:test';
import assert from 'node:assert/strict';
import {applySavedDraft,changed,readDraft,writeDraft,draftConflicts} from '../src/draft-store.ts';
const memory=()=>{const map=new Map();return {getItem:k=>map.get(k)||null,setItem:(k,v)=>map.set(k,v),removeItem:k=>map.delete(k)}};
const valid=v=>Array.isArray(v?.clips)&&Array.isArray(v?.audio)&&!!v?.settings;
test('a timeline trim survives navigation/reload and remains separate from the saved cut',()=>{
  const storage=memory(),saved={clips:[{trim_in:0,trim_out:2}],audio:[],settings:{fps:30}};
  const draft={...saved,clips:[{trim_in:.0625,trim_out:2}]};
  writeDraft(storage,'timeline.project-a',{version:1,revision:4,value:draft,baseline:saved});
  const restored=readDraft(storage,'timeline.project-a',valid);
  assert.equal(restored.value.clips[0].trim_in,.0625);assert.equal(restored.baseline.clips[0].trim_in,0);assert.equal(restored.revision,4);
  assert.equal(readDraft(storage,'timeline.project-b',valid),null);
  assert.notEqual(restored.revision,5,'a newer server revision must not relabel the old draft');
});
test('undo to the saved cut clears the draft and malformed storage is ignored',()=>{
  const storage=memory(),saved={clips:[],audio:[],settings:{}};
  writeDraft(storage,'a',{version:1,revision:1,value:{...saved,a:1},baseline:saved});
  writeDraft(storage,'a',{version:1,revision:1,value:saved,baseline:saved});assert.equal(readDraft(storage,'a',valid),null);
  storage.setItem('sceneflow.safe-draft.a','{"version":1,"revision":1,"value":{}}');assert.equal(readDraft(storage,'a',valid),null);
  assert.equal(changed(saved,saved),false);
});
test('storage failures are surfaced rather than reported as successful saves',()=>{
  assert.throws(()=>writeDraft({setItem(){throw Error('full')},removeItem(){}},'a',{version:1,revision:1,value:2,baseline:1}),/full/);
});
test('an older cached screen cannot turn a freshly saved draft into a false conflict',()=>{
  assert.equal(draftConflicts(2,1),false);assert.equal(draftConflicts(2,2),false);assert.equal(draftConflicts(2,3),true);
});
test('a save completed after leaving a screen is recognized despite server bookkeeping',()=>{
  const draft={clips:[{trim_in:.0625}],audio:[],settings:{fps:30,manual_edit:false},revision:2};
  const saved={...draft,settings:{fps:30,manual_edit:true},revision:3};
  assert.equal(changed(draft,saved),false);
  assert.equal(changed({...draft,clips:[{trim_in:.125}]},saved),true);
});

test('a delayed save advances the scene baseline and preserves newer edits from either editor tab', () => {
  const baseline = { title: 'Scene', body: { seed: 100 } };
  const submitted = { version: 1, revision: 3, baseline, value: { title: 'Arrival', body: { seed: 200 } } };
  const current = { ...submitted, value: { ...submitted.value, title: 'Later title' } };
  const saved = { ...submitted.value };
  const after = applySavedDraft(current, submitted, saved, 4);
  assert.equal(after.revision, 4);
  assert.deepEqual(after.baseline, saved);
  assert.deepEqual(after.value, current.value);
  assert.equal(changed(after.value, after.baseline), true);
  const storage = memory();
  const validScene = v => typeof v?.title === 'string' && !!v.body;
  writeDraft(storage, 'scene.s', after);
  assert.deepEqual(readDraft(storage, 'scene.s', validScene), after);
  assert.deepEqual(applySavedDraft(after, submitted, saved, 4), after);
  const settled = applySavedDraft(submitted, submitted, saved, 4);
  assert.equal(changed(settled.value, settled.baseline), false);
});
