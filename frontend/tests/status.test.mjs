import {test} from 'node:test';import assert from 'node:assert/strict';
import {autopilotStageSummary, productionState} from '../src/production-state.ts';
import {sceneCountForTarget} from '../src/flow.ts';
const project={id:'p',title:'My video',scenes:[{id:'s',title:'Opening'}]};
test('unknown work status never claims that production is ready',()=>assert.equal(productionState(project,[]).paused,null));
test('an explicit task can run in a paused project without implying a resume',()=>{
  const result=productionState(project,[{project_id:'p',scene_id:'s',kind:'video',status:'submitted'}],{paused:1});
  assert.equal(result.paused,true);assert.match(result.label,/Paused/);assert.match(result.detail,/Creating a clip.*Opening/);
});
test('other projects do not affect this projects status',()=>{
  assert.equal(productionState(project,[{project_id:'other',status:'running'}],{paused:0}).label,'Ready for your next step');
  assert.equal(productionState(project,[{project_id:'p',status:'needs_attention'}],{paused:0}).label,'Needs your attention');
});
test('manual control does not suggest that a global resume will produce a video',()=>assert.equal(productionState({...project,mode:'manual'},[],{paused:1}).label,'Manual control'));

test('autopilot status reports run reasons, wait reasons, unresolved failures across scenes, and finished exports',()=>{
  const auto={...project,mode:'automatic',scenes:[{id:'s1',title:'First',revision_id:'r1',body:{}},{id:'s2',title:'Second',revision_id:'r2',body:{}}],timeline:{revision:2,clips:[{id:'c'}]}};
  assert.equal(productionState({...auto,scenes:[],timeline:{clips:[]}},[],{paused:1,auto_run:0}).label,'Autopilot ready');
  assert.equal(productionState(auto,[{project_id:'p',kind:'plan',status:'running',progress:0.5}],{paused:0,auto_run:1}).label,'Planning your scenes');

  // Historical failure resolved by a newer success on the same scene must not stay stuck in failed state.
  const resolvedJobs=[
    {id:'j2',project_id:'p',scene_id:'s1',kind:'image',status:'completed',created:20,snapshot:{scene_revision_id:'r1'}},
    {id:'j1',project_id:'p',scene_id:'s1',kind:'image',status:'failed',created:10,snapshot:{scene_revision_id:'r1'},error:'Transient error'},
    {id:'j3',project_id:'p',kind:'export',status:'completed',created:30,snapshot:{timeline_revision:2}},
  ];
  assert.equal(productionState(auto,resolvedJobs,{paused:0,auto_run:1}).label,'Finished video ready');

  // Unresolved failure on s1 stays visible even after s2 completes later.
  const unresolvedJobs=[
    {id:'j2',project_id:'p',scene_id:'s2',kind:'video',status:'completed',created:25,snapshot:{scene_revision_id:'r2'}},
    {id:'j1',project_id:'p',scene_id:'s1',kind:'image',status:'failed',created:10,snapshot:{scene_revision_id:'r1'},error:'Prompt rejected'},
  ];
  const failedState=productionState(auto,unresolvedJobs,{paused:0,auto_run:1},{reason:'1 scene failed'});
  assert.equal(failedState.label,'A task needs review');
  assert.equal(failedState.detail,'1 scene failed');

  // Queued wait_reason and run.reason are surfaced directly.
  const waiting=productionState(auto,[{id:'q1',project_id:'p',status:'queued',wait_reason:'Waiting for VRAM.'}],{paused:0,auto_run:1});
  assert.equal(waiting.detail,'Waiting for VRAM.');
  const blocked=productionState(auto,[],{paused:1,auto_run:1},{reason:'AI quality check requested your review on First.'});
  assert.equal(blocked.label,'Production paused');
  assert.match(blocked.detail,/AI quality check/);

  const setupBlocked=productionState({...auto,scenes:[],timeline:{clips:[]}},[],{paused:1,auto_run:0},null,{ready:false,comfy_can_start:false,blockers:[{id:'models',detail:'Connect ComfyUI.'}]});
  assert.equal(setupBlocked.label,'Setup needed before Autopilot can run');
  const autoStartComfy=productionState({...auto,scenes:[],timeline:{clips:[]}},[],{paused:1,auto_run:0},null,{ready:false,comfy_can_start:true,blockers:[{id:'engine',detail:'Offline'},{id:'models',detail:'Offline'}]});
  assert.equal(autoStartComfy.label,'ComfyUI ready to start for Autopilot');

  // Crash detection & stage progress summaries remain informative and non-blocking for manual control.
  const crashed=productionState(auto,[{id:'r1',project_id:'p',scene_id:'s1',kind:'image',status:'reconciling',error:'ComfyUI closed unexpectedly. Restart ComfyUI to check saved progress before retrying.'}],{paused:0,auto_run:1});
  assert.equal(crashed.label,'ComfyUI closed unexpectedly');
  assert.equal(crashed.comfyCrashed,true);
  assert.equal(productionState({...auto,scenes:[]},[],{paused:1,auto_run:0},null,null,true).label,'Preparing Autopilot…');
  assert.match(autopilotStageSummary({...auto,scenes:[]},[]).label,/Stage 1 of 5/);
  assert.match(autopilotStageSummary(auto,[]).label,/Stage 2 of 5 · Photos \(0\/2\)/);
  assert.match(autopilotStageSummary(auto,resolvedJobs).label,/MP4 saved/);

  const clipReadyAuto={...auto,scenes:[{id:'s1',title:'First',revision_id:'r1',selected_video_id:'v1',body:{}}],timeline:{revision:2,clips:[{id:'c'}]}};
  const draftBlocked=productionState(clipReadyAuto,[],{paused:0,auto_run:1},null,null,false,'timeline');
  assert.equal(draftBlocked.label,'Saved edit changes waiting');
  assert.equal(draftBlocked.blockingDraft,'timeline');

  // Needs attention flag, audio task labels, and offline missing model bytes are surfaced cleanly.
  const attnState=productionState(auto,[{id:'na1',project_id:'p',status:'needs_attention',error:'Lost track'}],{paused:0,auto_run:1});
  assert.equal(attnState.needsAttention,true);
  const audioState=productionState(auto,[{id:'au1',project_id:'p',scene_id:'s1',kind:'music',status:'running',progress:0.4}],{paused:0,auto_run:1});
  assert.equal(audioState.label,'Creating background score');
  const weightsMissing=productionState({...auto,scenes:[],timeline:{clips:[]}},[],{paused:1,auto_run:0},null,{ready:false,comfy_can_start:true,models_download_bytes:5e9,blockers:[{id:'models',detail:'Missing weights.'}]});
  assert.equal(weightsMissing.label,'Setup needed before Autopilot can run');
  assert.equal(sceneCountForTarget(15),4);
  assert.equal(sceneCountForTarget(60),15);
  assert.equal(sceneCountForTarget(600),120);
});
