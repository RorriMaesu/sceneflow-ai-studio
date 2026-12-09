import {test} from 'node:test';import assert from 'node:assert/strict';import {proposalSummary} from '../src/proposal-summary.ts';
const project={title:'My film',settings:{},scenes:[{id:'s',title:'The lantern',body:{duration:2,video_prompt:'Flicker'}}]};
test('a settings proposal shows the named scene and an actual before/after change',()=>{
  const [row]=proposalSummary({body:{actions:[{action:'revise_scene',scene_id:'s',duration:1.5,seed:null}]}},project);
  assert.equal(row.title,'Change The lantern');assert.deepEqual(row.fields,[{label:'Length (seconds)',before:2,after:1.5}]);assert.equal(row.operation,false);
});
test('generation proposals are clearly distinguished from edits',()=>{
  const [row]=proposalSummary({body:{actions:[{action:'regenerate_video',scene_id:'s'}]}},project);
  assert.match(row.title,/another clip.*The lantern/);assert.equal(row.operation,true);assert.equal(row.fields.length,0);
});
test('plan proposals display on-screen cast and character dialogue lines',()=>{
  const [row]=proposalSummary({
    kind:'plan',
    body:{
      scenes:[{
        title:'Diner opening',
        summary:'Maya argues with Dex',
        image_prompt:'Neon diner two-shot',
        video_prompt:'Steam hisses',
        characters_on_screen:['Maya','Dex'],
        dialogue:[
          {speaker:'Maya',text:'Why is the espresso machine humming?',delivery:'Deadpan'},
          {speaker:'Dex',text:'It wants a raise.',delivery:'Grinning'},
        ],
      }],
    },
  },project);
  assert.equal(row.title,'Add scene: Diner opening');
  assert.ok(row.fields.some(f=>f.label==='On-screen cast'&&f.after==='Maya, Dex'));
  assert.ok(row.fields.some(f=>f.label==='Dialogue'&&f.after.includes('Maya (Deadpan): Why is the espresso machine humming?')&&f.after.includes('Dex (Grinning): It wants a raise.')));
});
