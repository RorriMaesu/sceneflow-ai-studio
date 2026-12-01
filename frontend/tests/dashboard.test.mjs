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
let server, DashboardHome, NewVideoWizard, hasProductionDraft;
before(async () => {
  Object.defineProperty(globalThis, "localStorage", { configurable: true, value: storage });
  globalThis.location = new URL("https://studio.example/");
  server = await createServer({
    server: { middlewareMode: true, hmr: false, watch: null },
    optimizeDeps: { noDiscovery: true, include: [] },
  });
  ({ DashboardHome } = await server.ssrLoadModule("/src/dashboard-home.tsx"));
  ({ NewVideoWizard, hasProductionDraft } = await server.ssrLoadModule("/src/new-video.tsx"));
});
after(async () => { await server?.close(); });

function home(props, client = new QueryClient()) {
  return renderToStaticMarkup(createElement(QueryClientProvider, { client },
    createElement(DashboardHome, { jobs: [], ...props })));
}

test("a disconnected studio offers pairing or drafting before project creation", () => {
  const page = home({ connected: false });
  assert.match(page, /Connect Studio<\/button>/);
  assert.match(page, /Draft an idea<\/button>/);
  assert.doesNotMatch(page, /Create a production<\/button>/);
  const form = renderToStaticMarkup(createElement(NewVideoWizard, {
    models: [], connected: false, draftKey: "new-video",
  }));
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
  const form = renderToStaticMarkup(createElement(NewVideoWizard, {
    models: [], connected: true, draftKey: "new-production",
  }));
  assert.match(form, /Old pilot/);
  assert.match(form, /The original idea/);
  assert.match(form, /Create production/);
  storage.removeItem("sceneflow.safe-draft.new-production");
});

test("a new episode offers a 20-minute target split into ten reviewable sequences", () => {
  const form = renderToStaticMarkup(createElement(NewVideoWizard, {
    models: [], connected: true, draftKey: "episode.my-series", productionTitle: "My Series",
  }));
  assert.match(form, /My Series/);
  assert.match(form, /Episode premise/);
  assert.match(form, /Visual style/);
  assert.match(form, /10 timed sequences/);
  assert.match(form, /Create episode plan/);
});
