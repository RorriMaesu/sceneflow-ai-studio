import test from "node:test";
import assert from "node:assert/strict";
import {allocatePlan,mergePlan} from "../src/episode-plan-draft.ts";

const plan={target_seconds:30,sequence_seconds:15,style:"ink",beats:[{title:"One",beat:"Arrival"},{title:"Two",beat:"Departure"}]};
test("keeps independent changes to the same beat across windows",()=>{
  const mine={...plan,beats:[{title:"Welcome",beat:"Arrival"},plan.beats[1]]};
  const saved={...plan,style:"watercolor",beats:[{title:"One",beat:"Late arrival"},plan.beats[1]]};
  const merged=mergePlan(plan,mine,saved);
  assert.deepEqual(merged.conflicts,[]);
  assert.equal(merged.plan.style,"watercolor");
  assert.deepEqual(merged.plan.beats[0],{title:"Welcome",beat:"Late arrival"});
});
test("exposes overlapping values and keeps the reviewed choice",()=>{
  const merged=mergePlan(plan,{...plan,style:"pencil"},{...plan,style:"oil"});
  assert.deepEqual(merged.conflicts,[{field:"Visual style",mine:"pencil",saved:"oil"}]);
  assert.equal(merged.plan.style,"pencil");
  assert.equal(allocatePlan({...plan,target_seconds:2},0),null);
  assert.equal(allocatePlan({...plan,target_seconds:60},0).beats.length,4);
});
