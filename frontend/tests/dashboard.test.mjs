import assert from "node:assert/strict";
import { after, before, test } from "node:test";
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { createServer } from "vite";

const values = new Map();
const storage = {
  getItem: (key) => values.get(key) ?? null,
  setItem: (key, value) => values.set(key, value),
  removeItem: (key) => values.delete(key),
};
let server, DashboardHome, NewVideoWizard, hasProductionDraft, importProjectFootage;
before(async () => {
  Object.defineProperty(globalThis, "localStorage", { configurable: true, value: storage });
  globalThis.location = new URL("https://studio.example/");
  server = await createServer({
    server: { middlewareMode: true, hmr: false, watch: null },
    optimizeDeps: { noDiscovery: true, include: [] },
  });
  ({ DashboardHome } = await server.ssrLoadModule("/src/dashboard-home.tsx"));
  ({ NewVideoWizard, hasProductionDraft } = await server.ssrLoadModule("/src/new-video.tsx"));
  ({ importProjectFootage } = await server.ssrLoadModule("/src/import-footage.tsx"));
});
after(async () => { await server?.close(); });

function home(props, client = new QueryClient()) {
  return renderToStaticMarkup(createElement(QueryClientProvider, { client },
    createElement(DashboardHome, { jobs: [], ...props })));
}

function wizard(props, client = new QueryClient()) {
  return renderToStaticMarkup(createElement(QueryClientProvider, {client},
    createElement(NewVideoWizard, props)));
}

test("a disconnected studio offers pairing or drafting before project creation", () => {
  const page = home({ connected: false });
  assert.match(page, /Connect Studio<\/button>/);
  assert.match(page, /Draft an idea<\/button>/);
  assert.doesNotMatch(page, /Create a production<\/button>/);
  const form = wizard({canUseModel: false, connected: false, draftKey: "new-video"});
  assert.match(form, /Connect Studio to continue/);
  assert.doesNotMatch(form, /type="submit"/);
});

test("returning editors see the saved scene and the next unfinished step", () => {
  const client = new QueryClient();
  const scene = { id: "s", title: "Opening shot", body: {}, assets: [] };
  const project = { id: "p", title: "Paper Moon", scenes: [scene], timeline: { clips: [] } };
  client.setQueryData(["project", project.id, ""], project);
  storage.setItem("sceneflow.location.p", "#page=Storyboard&project=p&scene=s");
  const page = home({ connected: true, project }, client);
  assert.match(page, /Continue Paper Moon/);
  assert.match(page, /Last open · Story · Opening shot/);
  assert.match(page, /Choose starting photos/);
  storage.removeItem("sceneflow.location.p");
});

test("the unified wizard opens an existing production draft from the old form", () => {
  const baseline = { purpose: "series", title: "", brief: "" };
  const value = { ...baseline, title: "Old pilot", brief: "The original idea" };
  storage.setItem("sceneflow.safe-draft.new-production",
    JSON.stringify({ version: 1, revision: 0, value, baseline }));
  assert.equal(hasProductionDraft(), true);
  const form = wizard({canUseModel: false, connected: true, draftKey: "new-production"});
  assert.match(form, /Old pilot/);
  assert.match(form, /The original idea/);
  assert.match(form, /Create production/);
  storage.removeItem("sceneflow.safe-draft.new-production");
});

test("a new episode offers a 20-minute target split into ten reviewable sequences", () => {
  const form = wizard({canUseModel: false, connected: true, draftKey: "episode.my-series", productionTitle: "My Series"});
  assert.match(form, /My Series/);
  assert.match(form, /Episode premise/);
  assert.match(form, /Visual style/);
  assert.match(form, /10 timed sequences/);
  assert.match(form, /Create episode plan/);
});

test("the connected starter supports imported footage and its planning selector only offers local completion", () => {
  const page = home({connected: true, canGenerate: false});
  assert.match(page, /Import footage/);
  assert.match(page, /Generate from an idea/);
  const client = new QueryClient();
  client.setQueryData(["planning-models", "http://127.0.0.1:8770", ""], [
    {name: "embedding-only", capabilities: ["embedding"]},
    {name: "writer", capabilities: ["completion"]},
    {name: "cloud-planner", capabilities: ["completion"], remote_host: "remote"},
  ]);
  const form = wizard({canUseModel: true, connected: true, draftKey: "new-video"}, client);
  assert.match(form, /value="writer" selected/);
  assert.doesNotMatch(form, /embedding-only|cloud-planner/);
  assert.match(form, /Create &amp; plan scenes/);
});

test("starting with a file creates a manual project and scene, then uploads there", async t => {
  const calls = [];
  const timeline = {revision: 1, audio: [], clips: [], settings: {audio_mode: "silent"}};
  let currentRevision = 1;
  t.mock.method(globalThis, "fetch", async (url, options) => {
    const path = new URL(url).pathname;
    calls.push({path, body: options.body});
    if (path === "/api/projects") return Response.json({id: "p", timeline});
    if (path === "/api/projects/p/scenes") return Response.json({id: "s"});
    if (path === "/api/projects/p") return Response.json({
      id: "p", timeline: {...timeline, revision: currentRevision},
      scenes: [{id: "s", assets: [{id: "clip", metadata: {duration: 32.5}}]}],
    });
    if (path === "/api/projects/p/timeline") return Response.json({});
    assert.equal(new URL(url).searchParams.get("scene_id"), "s");
    return Response.json({asset_id: "clip"});
  });
  const file = new File(["sample"], "Garden.mp4");
  await assert.rejects(importProjectFootage(new File(["sample"], "Notes.txt")), /Choose an MP4/);
  assert.equal(calls.length, 0);
  let created;
  assert.deepEqual(await importProjectFootage(file, undefined, undefined, id => {created = id}), {projectId: "p", sceneId: "s"});
  assert.equal(created, "p");
  assert.deepEqual(calls.map(c => c.path), ["/api/projects", "/api/projects/p/scenes", "/api/projects/p/import-media",
    "/api/projects/p", "/api/projects/p/timeline"]);
  assert.deepEqual(JSON.parse(calls[0].body), {title: "Garden", mode: "manual"});
  assert.deepEqual(JSON.parse(calls[1].body), {title: "Garden"});
  assert.equal(calls[2].body.get("file").name, file.name);
  const edit = JSON.parse(calls[4].body);
  assert.equal(edit.settings.audio_mode, "preserve");
  assert.equal(edit.clips[0].trim_out, 32.5);
  assert.equal(edit.clips[0].asset_id, "clip");
  calls.length = 0;
  await importProjectFootage(file, {id:"p"}, "s");
  assert.deepEqual(calls.map(c => c.path), ["/api/projects/p/import-media"]);
  currentRevision = 2;
  calls.length = 0;
  await importProjectFootage(file);
  assert.ok(!calls.some(c => c.path.endsWith("/timeline")));
});
