import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync, statSync } from "node:fs";
import {
  CHAPTERS, TUTORIAL_KEY, canComplete, getTutorialSummary, newTutorial, practiceMovie,
  readTutorial, tutorialAtChapter, tutorialReducer, updateTutorialCheckpoint,
} from "../src/tutorial-state.ts";

function apply(s, ...actions) {
  return actions.reduce(tutorialReducer,s);
}
function finish(take, trim) {
  return apply(newTutorial(),
    {type:"title",title:"  Last service  "}, {type:"complete"},
    {type:"order",ordered:true},{type:"complete"},{type:"photo",photo:"arrival"},{type:"complete"},
    {type:"take",take},{type:"complete"},{type:"build"},{type:"trim",trim},{type:"complete"},
    {type:"complete"});
}
test("an empty title, unordered boards, unreviewed photos and unbuilt video prevent advancement", () => {
  const start=newTutorial();
  assert.equal(tutorialReducer(start,{type:"visit",chapter:5}),start);
  const blank=apply(start,{type:"title",title:"  "},{type:"complete"});assert.equal(blank.finished,0);
  let s=apply(start,{type:"complete"},{type:"complete"});
  assert.equal(s.chapter,1);
  s=apply(s,{type:"order",ordered:true},{type:"complete"},{type:"photo",photo:"clock"},{type:"complete"});
  assert.equal(s.chapter,2);assert.equal(canComplete(s),false);
  s=apply(s,{type:"photo",photo:"arrival"},{type:"complete"},{type:"complete"});
  assert.equal(s.chapter,3);
  s=apply(s,{type:"take",take:"close"},{type:"complete"},{type:"trim",trim:2},{type:"complete"});
  assert.equal(s.chapter,4);assert.equal(s.trim,4);
});
test("every choice of approved take and trim resolves to a real local practice MP4", () => {
  for(const take of ["wide","close"])for(const trim of [2,4]){
    const finished=finish(take,trim);
    assert.equal(finished.finished,CHAPTERS.length);assert.equal(finished.title,"Last service");
    assert.equal(finished.chapter,5);
    const movie=practiceMovie(finished);
    assert.equal(movie,`after-hours-${take}-${trim}.mp4`);
    const file=new URL(`../public/tutorial/${movie}`,import.meta.url);
    assert.ok(statSync(file).size>1000);
    assert.equal(readFileSync(file).toString("ascii",4,8),"ftyp");
  }
});
test("revisiting a page preserves completion until changing a decision; restart starts a new attempt", () => {
  const done=finish("wide",4);
  const revisit=tutorialReducer(done,{type:"visit",chapter:3});assert.equal(revisit.finished,6);
  assert.equal(tutorialReducer(revisit,{type:"take",take:"wide"}),revisit);
  const revisitPhoto=tutorialReducer(done,{type:"visit",chapter:2});
  assert.equal(tutorialReducer(revisitPhoto,{type:"photo",photo:"arrival"}),revisitPhoto);
  const revised=tutorialReducer(revisit,{type:"take",take:"close"});assert.equal(revised.finished,3);
  assert.equal(revised.attempt,done.attempt);assert.equal(tutorialReducer(revised,{type:"visit",chapter:5}),revised);
  const reset=tutorialReducer(revised,{type:"restart"});
  assert.equal(reset.chapter,0);assert.equal(reset.finished,0);assert.notEqual(reset.attempt,done.attempt);
});
test("resume retains only a compatible checkpoint and tolerates disabled or corrupted browser storage", () => {
  const descriptor=Object.getOwnPropertyDescriptor(globalThis,"localStorage");
  const store=(value) => Object.defineProperty(globalThis,"localStorage",{
    configurable:true,value:{getItem(key){assert.equal(key,TUTORIAL_KEY);return value;}},
  });
  try{
    const done=finish("close",2);
    store(JSON.stringify(done));assert.deepEqual(readTutorial(),done);
    assert.deepEqual(getTutorialSummary(),{started:true,completed:true,finished:6,total:6});
    store(JSON.stringify({...done,built:false}));assert.equal(readTutorial(),null);
    store(JSON.stringify({...done,attempt:"bad"}));assert.equal(readTutorial(),null);
    store(JSON.stringify({...done,photo:null}));assert.equal(readTutorial(),null);
    store("not JSON");assert.equal(readTutorial(),null);
    Object.defineProperty(globalThis,"localStorage",{configurable:true,get(){throw new Error("unavailable");}});
    assert.deepEqual(getTutorialSummary(),{started:false,completed:false,finished:0,total:6});
  }finally{
    if(descriptor)Object.defineProperty(globalThis,"localStorage",descriptor);else delete globalThis.localStorage;
  }
});

test("renaming a finished film preserves every chapter, take and trim", () => {
  const done = finish("close",2);
  const project = tutorialReducer(done, {type:"visit", chapter:0});
  assert.equal(tutorialReducer(project, {type:"title", title:"   "}), project);
  const renamed = tutorialReducer(project, {type:"title", title:"Last stop"});
  assert.deepEqual(renamed, {...project, title:"Last stop"});
  assert.equal(tutorialReducer(renamed, {type:"visit", chapter:5}).chapter, 5);
});

test("stale tabs merge their requested change into the latest cut and respect a new attempt", () => {
  const done = finish("close",2);
  const stale = {...newTutorial(), attempt:done.attempt};
  const rename = {type:"title", title:"Night train"};
  const proposed = tutorialReducer(stale, rename);
  const saved = updateTutorialCheckpoint(done, stale, proposed, rename);
  assert.deepEqual(saved, {...done, title:"Night train"});
  assert.equal(tutorialAtChapter(saved, stale).chapter, 0);
  assert.equal(updateTutorialCheckpoint(done, stale, stale), done);

  const restart = {type:"restart"};
  const fresh = tutorialReducer(done, restart);
  assert.equal(updateTutorialCheckpoint(done, done, fresh, restart), fresh);
  assert.equal(updateTutorialCheckpoint(fresh, stale, proposed, rename), fresh);
  assert.equal(updateTutorialCheckpoint(fresh, done, done, {type:"complete"}), fresh);
  assert.equal(tutorialAtChapter(fresh, done), fresh);

  const motion = tutorialReducer(saved, {type:"visit", chapter:3});
  const changedTake = tutorialReducer(motion, {type:"take", take:"wide"});
  assert.equal(tutorialAtChapter(changedTake, done).chapter, 3);
  assert.equal(updateTutorialCheckpoint(changedTake, done, done, {type:"complete"}), changedTake);
});
