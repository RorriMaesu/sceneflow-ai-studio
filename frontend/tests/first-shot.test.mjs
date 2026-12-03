import assert from "node:assert/strict";
import test from "node:test";
import { editShotDraft, newShotDraft, readShotDraft, saveShotDraft, shotSteps, visibleRun } from "../src/first-shot-state.ts";

test("a retried prompt keeps its request ID across reloads and each workspace has its own draft", () => {
  const entries = new Map();
  const existing = Object.getOwnPropertyDescriptor(globalThis, "localStorage");
  Object.defineProperty(globalThis, "localStorage", { configurable: true, value: {
    getItem: key => entries.get(key) ?? null, setItem: (key, value) => entries.set(key, value),
  } });
  try {
    const draft = newShotDraft("A pocket watch ticks.");
    saveShotDraft("Studio A", draft);
    assert.deepEqual(readShotDraft("Studio A"), draft);
    assert.equal(readShotDraft("Studio B").prompt, null);
    assert.equal(editShotDraft(draft, "  A pocket watch ticks. ").requestId, draft.requestId);
    assert.notEqual(editShotDraft(draft, "A toy train departs.").requestId, draft.requestId);
    const another = newShotDraft(null, "completed-project");
    assert.notEqual(another.requestId, draft.requestId);
    assert.equal(another.dismissedProject, "completed-project");
    saveShotDraft("Studio A", editShotDraft(another, ""));
    assert.equal(readShotDraft("Studio A").prompt, "");
  } finally {
    if (existing) Object.defineProperty(globalThis, "localStorage", existing); else delete globalThis.localStorage;
  }
});

test("paused and failed runs retain completed assets and only an actual generation step is marked working", () => {
  const base = { still_id: "still", clip_id: null, export_id: null };
  const moving = shotSteps({ ...base, stage: "video" });
  assert.deepEqual(moving.map(s => [s.done, s.current]), [[true, false], [false, true], [false, false]]);
  for (const stage of ["paused", "attention"]) {
    assert.deepEqual(shotSteps({ ...base, stage }).map(s => [s.done, s.current]), [[true, false], [false, false], [false, false]]);
  }
  const finished = shotSteps({ ...base, clip_id: "clip", export_id: "export", stage: "complete" });
  assert.ok(finished.every(s => s.done && !s.current));
});

test("setting a paused or finished shot aside survives reopening while a resumed production reappears", () => {
  for (const stage of ["paused", "attention", "complete"]) assert.equal(visibleRun({ project_id: "A", stage }, "A"), "");
  for (const stage of ["queued", "image", "video", "export"]) assert.equal(visibleRun({ project_id: "A", stage }, "A"), "A");
  assert.equal(visibleRun({ project_id: "B", stage: "complete" }, "A"), "B");
  assert.equal(visibleRun(null, "A"), "");
});

test('starting a fresh description sets aside other paused guides while showing active work',()=>{
  assert.equal(visibleRun({project_id:'another',stage:'paused'},'new'),'');
  assert.equal(visibleRun({project_id:'running',stage:'video'},'new'),'running');
});
