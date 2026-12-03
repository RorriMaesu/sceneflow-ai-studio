import {test} from 'node:test';
import assert from 'node:assert/strict';
import {changed,readDraft,writeDraft,draftConflicts,pendingExportDraft,markUnstoredDraft,draftAfterSave} from '../src/draft-store.ts';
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
test('a save acknowledges the submitted cut and preserves edits and undo made while it was in flight',()=>{
  const original={clips:[{asset_id:'one'}],audio:[],settings:{}};
  const submitted={...original,clips:[{asset_id:'two'}]};
  const changedAgain={...original,clips:[{asset_id:'three'}]};
  const saved={...submitted,revision:2,settings:{manual_edit:true}};
  for(const current of [original,changedAgain]) {
    const latest={version:1,revision:1,value:current,baseline:original};
    const result=draftAfterSave(latest,submitted,saved,2);
    assert.equal(result.value,current);assert.equal(result.baseline,saved);
    assert.equal(result.revision,2);assert(changed(result.value,result.baseline));
  }
  const clean=draftAfterSave({version:1,revision:1,value:submitted,baseline:original},submitted,saved,2);
  assert.equal(clean.value,saved);
  assert.equal(draftAfterSave({...clean,revision:3},submitted,saved,2).revision,3);
});
test('exports detect unsaved caption and timeline changes only in the requested project',()=>{
  const storage=memory();
  const baseline={items:[],include_mp4:false},value={items:[],include_mp4:true};
  writeDraft(storage,'captions.p',{version:1,revision:1,value,baseline});
  assert.equal(pendingExportDraft('p',storage),'captions');
  assert.equal(pendingExportDraft('other',storage),null);
  const cut={clips:[],audio:[],settings:{}};
  writeDraft(storage,'timeline.p',{version:1,revision:2,value:{...cut,clips:[{}]},baseline:cut});
  assert.equal(pendingExportDraft('p',storage),'timeline');
  writeDraft(storage,'timeline.p',{version:1,revision:3,value:cut,baseline:cut});
  assert.equal(pendingExportDraft('p',storage),'captions');
  writeDraft(storage,'captions.p',{version:1,revision:2,value,baseline:value});
  assert.equal(pendingExportDraft('p',storage),null);
  markUnstoredDraft('captions.p',true);
  assert.equal(pendingExportDraft('p'),'captions');
  markUnstoredDraft('captions.p',false);
  assert.equal(pendingExportDraft('p'),null);
});
test('a save completed after leaving a screen is recognized despite server bookkeeping',()=>{
  const draft={clips:[{trim_in:.0625}],audio:[],settings:{fps:30,manual_edit:false},revision:2};
  const saved={...draft,settings:{fps:30,manual_edit:true},revision:3};
  assert.equal(changed(draft,saved),false);
  assert.equal(changed({...draft,clips:[{trim_in:.125}]},saved),true);
});
