import {test} from 'node:test';import assert from 'node:assert/strict';
import {nextStep,neededScenes,titleFromBrief} from '../src/flow.ts';
import {takeReplacement} from '../src/timeline-take.ts';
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

test('finished imported footage can go directly to the edit and export',()=>{
  const imported={...scene('one'),selected_video_id:'take',video_current:true,
    assets:[{id:'take',kind:'video',approved:1,metadata:{provenance:'user_import'}}]};
  const p={...project,scenes:[imported]};
  assert.equal(nextStep(p,[]).page,'Timeline');
  assert.equal(nextStep({...p,timeline:{clips:[{}]}},[]).page,'Exports');
  assert.deepEqual(neededScenes(p,'image'),[]);
  const mixed={...p,scenes:[imported,scene('to-generate')]};
  assert.equal(nextStep(mixed,[]).detail,'1 scene needs a current starting photo.');
  assert.deepEqual(neededScenes(mixed,'image').map(s=>s.id),['to-generate']);
  assert.equal(nextStep({...p,scenes:[{...imported,video_current:false}]},[]).page,'Image Studio');
});

test('replacing a take drops old sidecars and uses the earliest audio output of the new take',()=>{
  const video={id:'take',kind:'video',job_id:'new-job',scene_id:'s',project_id:'p',metadata:{audio_streams:0,duration:3}};
  const sound={...video,kind:'audio',id:'first',created:1};
  const outputs=[{...sound,id:'later',created:2},{...sound,id:'other-scene',scene_id:'elsewhere',created:0},
    {...sound,id:'old',job_id:'old-job',created:0},sound];
  assert.equal(takeReplacement(video,outputs).audio_asset_id,'first');
  for (const take of [{...video,job_id:null},{...video,metadata:{audio_streams:1,duration:3}}]) {
    const replaced={audio_asset_id:'old',...takeReplacement(take,outputs)};
    assert.equal(replaced.audio_asset_id,undefined);
    assert.equal(replaced.trim_out,3);
  }
});

test('an empty project can start manually without a story model',()=>{
  assert.equal(nextStep({...project,scenes:[]},[],false).label,'Add your first scene');
});

test('autopilot nextStep starts directly, surfaces QA or failures, and recognizes finished MP4 export',()=>{
  const autoProject={...project,mode:'automatic',brief:'A train arrives at midnight.'};
  const emptyStart=nextStep({...autoProject,scenes:[]},[],true);
  assert.equal(emptyStart.actionKind,'start_autopilot');
  assert.equal(emptyStart.label,'Start Autopilot');

  const sceneStart=nextStep(autoProject,[],true);
  assert.equal(sceneStart.actionKind,'start_autopilot');

  const running=nextStep(autoProject,[{project_id:'p',kind:'plan',status:'running'}],true);
  assert.equal(running.page,'Generation Queue');
  assert.equal(running.label,'Autopilot is running');

  const failed=nextStep(autoProject,[{project_id:'p',scene_id:'one',kind:'image',status:'failed',created:10}],true);
  assert.equal(failed.page,'Generation Queue');
  assert.equal(failed.label,'Review stopped task');

  const qaFlagged={
    ...autoProject,
    scenes:[{
      ...scene('one'),
      assets:[{id:'still-1',kind:'image',approved:0,metadata:{scene_revision_id:'r',qa_needs_review:true,qa_review_reason:'Subject mismatch'}}],
    }],
  };
  const review=nextStep(qaFlagged,[],true);
  assert.deepEqual([review.page,review.sceneId,review.assetId],['Image Studio','one','still-1']);

  const doneScene={...scene('one'),selected_video_id:'vid-1',video_current:true,assets:[{id:'vid-1',kind:'video',approved:1,metadata:{}}]};
  const exported=nextStep(
    {...autoProject,scenes:[doneScene],timeline:{revision:2,clips:[{id:'c1'}]}},
    [{project_id:'p',kind:'export',status:'completed',snapshot:{timeline_revision:2}}],
    true,
  );
  assert.equal(exported.page,'Exports');
  assert.equal(exported.label,'Download finished video');

  const staleScene={...doneScene,video_current:false};
  const staleNext=nextStep({...autoProject,scenes:[staleScene]},[],true);
  assert.equal(staleNext.label,'Update changed scenes & re-export MP4');
  assert.equal(titleFromBrief('A quiet lighthouse at dawn. The fog lifts.'),'A quiet lighthouse at dawn');
});
