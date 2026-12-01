import test from "node:test";
import assert from "node:assert/strict";
import {alignDialogueInCut} from "../src/timeline-dialogue.ts";

test("an attached line tracks trims, speed and overlaps while a manual move fixes its position",()=>{
  const clip=id=>({scene_id:id,trim_in:0,trim_out:6,speed:2,transition:"fade"});
  const track={start:0,script_anchor:{scene_id:"b",offset:.25,last_start:0}};
  const cut={settings:{fps:30,transition_duration:.4},clips:[clip("a"),clip("b")],audio:[track,{start:1}]};
  const aligned=alignDialogueInCut(cut);
  assert.equal(aligned.audio[0].start,2.85);
  assert.equal(aligned.audio[1].start,1);
  assert.equal(cut.audio[0].start,0);
  const reordered=alignDialogueInCut({...aligned,clips:aligned.clips.toReversed()});
  assert.equal(reordered.audio[0].start,.25);
  const fixed=alignDialogueInCut({...aligned,audio:[{...aligned.audio[0],start:.5}]});
  assert.equal(fixed.audio[0].start,.5);
  assert.equal(fixed.audio[0].script_anchor,null);
});
