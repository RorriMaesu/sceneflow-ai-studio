import test from "node:test";
import assert from "node:assert/strict";
import {clock, machineTimeRange, storyboardTiming} from "../src/episode-timing.ts";

test("episode machine time stays hidden without measured samples and outstanding work",()=>{
  const sample={sample_shots:3,minimum_samples:3,remaining_shots:18,attempts:5,low_seconds:3600,high_seconds:7200};
  assert.equal(machineTimeRange(sample),"1–2 h");
  assert.equal(machineTimeRange({...sample,sample_shots:2}),null);
  assert.equal(machineTimeRange({...sample,low_seconds:null}),null);
  assert.equal(machineTimeRange({...sample,remaining_shots:0}),null);
  assert.equal(machineTimeRange(),null);
});

test("the episode storyboard uses measured selected speech and excludes disabled shots",()=>{
  const image={id:"photo",kind:"image"};
  const shot=(id,duration,disabled=false)=>({id,title:id,body:{duration,disabled},assets:[image],selected_image_id:"photo"});
  const project={scenes:[shot("s1",3),shot("excluded",100,true),shot("s2",4)]};
  const line=(id,start,asset)=>({id,scene_id:"s2",start,selected_asset_id:asset,text:"dialogue"});
  const preview=storyboardTiming(project,[line("a",5,"voice"),line("b",3,null)],[{id:"voice",metadata:{duration:3.75}}]);
  assert.equal(preview.duration,8.75);
  assert.deepEqual(preview.shots.map(s=>[s.start,s.end,s.image.id]),[[0,3,"photo"],[3,7,"photo"]]);
  assert.deepEqual(preview.cues.map(c=>[c.id,c.start,c.end]),[["a",5,8.75]]);
  assert.equal(clock(1200),"20:00");
});

test("shot dialogue follows its shot after a reordering and explicit sequence starts stay fixed",()=>{
  const scene=id=>({id,title:id,body:{duration:5},assets:[]});
  const project={scenes:[scene("a"),scene("b"),scene("c")]};
  const lines=[
    {id:"c1",scene_id:"c",auto_timing:1,start:0},
    {id:"c2",scene_id:"c",auto_timing:1,start:0},
    {id:"fixed",scene_id:"c",auto_timing:0,start:1.5},
    {id:"b1",scene_id:"b",auto_timing:1,start:0},
    {id:"missing",scene_id:"gone",auto_timing:1,start:0},
  ].map(l=>({...l,selected_asset_id:"voice",text:l.id}));
  const audio=[{id:"voice",metadata:{duration:1}}];
  const before=storyboardTiming(project,lines,audio);
  assert.deepEqual(before.cues.map(c=>c.start),[10,11.25,1.5,5]);
  assert.equal(before.missingShots,1);
  const after=storyboardTiming({scenes:[scene("c"),scene("a"),scene("b")]},lines,audio);
  assert.deepEqual(after.cues.map(c=>c.start),[0,1.25,1.5,10]);
});
