import { test } from "node:test";
import assert from "node:assert/strict";
import { activityTarget } from "../src/activity-target.ts";

const motion = { id: "job", kind: "video", scene_id: "second", status: "awaiting_review", snapshot: { source_asset_id: "photo-2" } };
test("activity opens the specific gate on the correct scene", () => {
  const photo = activityTarget({ ...motion, error: "Approve the exact starting still before automatic animation." }, []);
  assert.deepEqual([photo.page, photo.sceneId, photo.assetId], ["Image Studio", "second", "photo-2"]);
  const plan = activityTarget({ ...motion, error: "Review the current storyboard and prompts before automatic generation." }, []);
  assert.deepEqual([plan.page, plan.sceneId], ["Storyboard", "second"]);
  assert.equal(activityTarget({ ...motion, status: "completed" }, []).jobId, "job");
});
test("assembly history without a production id still opens its production", () => {
  const task = { ...motion, kind: "master_export", snapshot: { master_sequences: [{project_id: "sequence"}] } };
  assert.equal(activityTarget(task, [{id: "sequence", production_id: "film"}]).productionId, "film");
});
