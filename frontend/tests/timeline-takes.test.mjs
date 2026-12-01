import { test } from "node:test";
import assert from "node:assert/strict";
import { replacementTake } from "../src/timeline-takes.ts";

const previous = {id:"clip",asset_id:"old",audio_asset_id:"old-sound",speed:2,trim_in:1};
const take = {id:"new",kind:"video",project_id:"p",scene_id:"s",job_id:"j",metadata:{duration:4,audio_streams:0}};
const sound = {kind:"audio",project_id:"p",scene_id:"s",job_id:"j",created:1};
const assets = [
  {...sound,id:"wrong-project",project_id:"other"},
  {...sound,id:"wrong-scene",scene_id:"other"},
  {...sound,id:"wrong-job",job_id:"other"},
  {...sound,id:"later",created:3},
  {...sound,id:"first",created:2},
];
function savedClip(source) {
  return JSON.parse(JSON.stringify({...previous,...replacementTake(source,assets)}));
}

test("the saved edit explicitly binds the replacement audio for older agents", () => {
  assert.deepEqual(savedClip(take), {
    id:"clip",asset_id:"new",audio_asset_id:"first",speed:2,trim_in:0,trim_out:4,
  });
});

test("embedded audio, silent takes and imports remove the previous companion", () => {
  for (const source of [
    {...take,metadata:{duration:4,audio_streams:1}}, {...take,job_id:"silent"}, {...take,job_id:null},
  ]) {
    assert.ok(!("audio_asset_id" in savedClip(source)));
  }
});
