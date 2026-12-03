import { test } from "node:test";
import assert from "node:assert/strict";
import { practiceRequestId } from "../src/practice-request.ts";

test("reopening the same practice edit reuses its UUID without merging another attempt or cut", async () => {
  const origin = "http://127.0.0.1:8770";
  const recipe = { attempt: crypto.randomUUID(), title: "After Hours", take: "wide", trim: 2 };
  const id = await practiceRequestId(origin, recipe);
  assert.match(id, /^[a-f0-9]{8}-[a-f0-9]{4}-5[a-f0-9]{3}-[89ab][a-f0-9]{3}-[a-f0-9]{12}$/);
  assert.equal(await practiceRequestId(origin, { ...recipe }), id);
  for (const variant of [{ title: "Night train" }, { take: "close" }, { trim: 4 }, { attempt: crypto.randomUUID() }])
    assert.notEqual(await practiceRequestId(origin, { ...recipe, ...variant }), id);
  assert.notEqual(await practiceRequestId("http://127.0.0.1:8773", recipe), id);
});
