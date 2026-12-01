import { PAGE_NAMES, STEPS } from "./flow.ts";

export interface WorkspaceRoute {
  page: string;
  projectId: string;
  sceneId: string;
  productionId: string;
  episodeId: string;
  assembly: boolean;
  jobId?: string;
  approvalKind?: "storyboard" | "photo" | "story";
  assetId?: string;
}

const projectPages = new Set<string>([...STEPS.map(([page]) => page), "AI Director"]);
const validId = (value: string | null) =>
  value && /^[\w-]{1,128}$/.test(value) ? value : "";

export function parseRoute(hash: string, lastProject = ""): WorkspaceRoute {
  const params = new URLSearchParams(hash.replace(/^#/, ""));
  const projectId = validId(params.get("project")) || (params.has("page") ? "" : validId(lastProject));
  const candidate = params.get("page") || "Overview";
  const productionId = ["Overview", "Episode"].includes(candidate) ? validId(params.get("production")) : "";
  const episodeId = candidate === "Episode" ? validId(params.get("episode")) : "";
  const page = Object.hasOwn(PAGE_NAMES, candidate) && (!projectPages.has(candidate) || projectId)
    && (candidate !== "Episode" || (productionId && episodeId))
    ? candidate : "Overview";
  const jobId = page === "Generation Queue" && validId(params.get("job"));
  const sceneId = projectPages.has(page) ? validId(params.get("scene")) : "";
  const kind = params.get("approval");
  const approvalKind = (page === "Storyboard" && (kind === "storyboard" || (kind === "story" && sceneId))) ||
    (page === "Image Studio" && kind === "photo" && sceneId) ? kind : undefined;
  const assetId = approvalKind === "photo" && validId(params.get("asset"));
  return {
    page, projectId,
    sceneId, ...(jobId && {jobId}), ...(approvalKind && {approvalKind}), ...(assetId && {assetId}),
    productionId, episodeId: page === "Episode" ? episodeId : "",
    assembly: page === "Overview" && !!productionId && params.get("panel") === "assembly",
  };
}

export function routeHash(route: WorkspaceRoute): string {
  const params = new URLSearchParams({ page: route.page });
  if (route.projectId) params.set("project", route.projectId);
  if (route.sceneId && projectPages.has(route.page)) params.set("scene", route.sceneId);
  if (route.page === "Generation Queue" && route.jobId) params.set("job", route.jobId);
  if (projectPages.has(route.page) && route.approvalKind) params.set("approval", route.approvalKind);
  if (route.approvalKind === "photo" && route.assetId) params.set("asset", route.assetId);
  if (route.page === "Episode" && route.productionId && route.episodeId) {
    params.set("production", route.productionId);
    params.set("episode", route.episodeId);
  }
  if (route.page === "Overview" && route.productionId) {
    params.set("production", route.productionId);
    if (route.assembly) params.set("panel", "assembly");
  }
  return "#" + params.toString();
}

export function startupRoute(hash:string, storage?: Storage) {
  try {
    storage ??= localStorage;
    if (!hash || hash === "#") {
      const saved = storage.getItem("sceneflow.start-episode."+(storage.getItem("sceneflow.agent") || ""));
      if (saved) {
        const episode = parseRoute(saved);
        if (episode.page === "Episode") return episode;
      }
    }
    return parseRoute(hash, storage.getItem("sceneflow.project") || "");
  } catch { return parseRoute(hash); }
}

export function rememberRoute(route: WorkspaceRoute, storage?: Storage) {
  try {
    storage ??= localStorage;
    if (route.projectId) storage.setItem("sceneflow.project", route.projectId);
    if (route.projectId && projectPages.has(route.page))
      storage.setItem("sceneflow.location." + route.projectId, routeHash(route));
    const startupKey = "sceneflow.start-episode."+(storage.getItem("sceneflow.agent") || "");
    if (route.page === "Episode") storage.setItem(startupKey,routeHash(route));
    else if (storage.getItem(startupKey)) storage.removeItem(startupKey);
  } catch { /* The URL still restores the current view when storage is full. */ }
}

export function projectLocation(projectId: string, storage: Storage = localStorage) {
  try {
    const saved = storage.getItem("sceneflow.location." + projectId);
    if (saved) {
      const route = parseRoute(saved);
      if (route.projectId === projectId && projectPages.has(route.page)) return route;
    }
  } catch { /* A stored location is optional. */ }
  return undefined;
}
