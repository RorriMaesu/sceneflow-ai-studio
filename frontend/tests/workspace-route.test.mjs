import test from "node:test";
import assert from "node:assert/strict";
import { parseRoute, routeHash, projectLocation, rememberRoute, startupRoute } from "../src/workspace-route.ts";
import { pairWithAgent } from "../src/agent-request.ts";

test("reloading a review or production assembly restores its exact destination", () => {
  for (const hash of [
    "#page=Video+Studio&project=project-a&scene=scene-3",
    "#page=Overview&project=project-a&production=show-b&panel=assembly",
    "#page=Episode&production=show-b&episode=pilot",
    "#page=Generation+Queue&job=held-42",
    "#page=Image+Studio&project=p&scene=s&approval=photo&asset=take-4",
    "#page=Storyboard&project=p&approval=storyboard",
    "#page=Storyboard&project=p&scene=hand-off&approval=story",
  ]) assert.equal(routeHash(parseRoute(hash)), hash);
  assert.equal(parseRoute("#page=Timeline&project=bad%2Fid").page, "Overview");
  assert.equal(parseRoute("#page=Settings&scene=unrelated").sceneId, "");
  assert.equal(parseRoute("#page=Episode&episode=unowned").page, "Overview");
  assert.equal(parseRoute("#page=Help&job=held-42").jobId, undefined);
  assert.equal(parseRoute("#page=Storyboard&project=p&approval=photo&asset=img").assetId, undefined);
  assert.equal(parseRoute("#page=Generation+Queue&job=invalid%2Fid").jobId, undefined);
});

test("opening a different workspace preserves each project's last step and scene", () => {
  const saved = new Map();
  const storage = { setItem: (k, v) => saved.set(k, v), getItem: k => saved.get(k) };
  const cut = parseRoute("#page=Timeline&project=first");
  const review = parseRoute("#page=Video+Studio&project=second&scene=take-scene");
  rememberRoute(cut, storage);
  rememberRoute(review, storage);
  rememberRoute({...review, page: "Overview"}, storage);
  assert.deepEqual(projectLocation("first", storage), cut);
  assert.deepEqual(projectLocation("second", storage), review);
  assert.equal(projectLocation("third", storage), undefined);
});

test("a fresh launch resumes the episode left open on this studio",()=>{
  const entries = new Map();
  const storage = {setItem:(key,value)=>entries.set(key,value),getItem:key=>entries.get(key),removeItem:key=>entries.delete(key)};
  storage.setItem("sceneflow.agent","studio-a");
  const episode = parseRoute("#page=Episode&production=series&episode=pilot");
  rememberRoute(episode,storage);
  assert.deepEqual(startupRoute("",storage),episode);
  assert.equal(startupRoute("#page=Help",storage).page,"Help");
  storage.setItem("sceneflow.agent","studio-b");
  assert.equal(startupRoute("",storage).page,"Overview");
  storage.setItem("sceneflow.agent","studio-a");
  rememberRoute(parseRoute("#page=Overview"),storage);
  assert.equal(startupRoute("",storage).page,"Overview");
});

test("pairing validates the candidate independently of the previous studio", async t => {
  const calls = [];
  t.mock.method(globalThis, "fetch", async (url, options) => {
    calls.push({url, options});
    return Response.json({detail: "That code expired."}, {status: 401});
  });
  await assert.rejects(pairWithAgent("http://localhost:9001", "expired"), /That code expired/);
  assert.equal(calls[0].url, "http://localhost:9001/api/pair");
  assert.equal(new Headers(calls[0].options.headers).has("Authorization"), false);
  await assert.rejects(pairWithAgent("https://example.org", "new"), /loopback/);
  assert.equal(calls.length, 1);
});
