import { PAGE_NAMES, STEPS } from "./flow.ts";

export interface WorkspaceRoute {
  page: string;
  projectId: string;
  sceneId: string;
  productionId: string;
  assembly: boolean;
}

const projectPages = new Set<string>([...STEPS.map(([page]) => page), "AI Director"]);
const validId = (value: string | null) =>
  value && /^[\w-]{1,128}$/.test(value) ? value : "";

export function parseRoute(hash: string, lastProject = ""): WorkspaceRoute {
  const params = new URLSearchParams(hash.replace(/^#/, ""));
  const projectId = validId(params.get("project")) || (params.has("page") ? "" : validId(lastProject));
  const candidate = params.get("page") || "Overview";
  const page = Object.hasOwn(PAGE_NAMES, candidate) && (!projectPages.has(candidate) || projectId)
    ? candidate : "Overview";
  const productionId = page === "Overview" ? validId(params.get("production")) : "";
  return {
    page, projectId,
    sceneId: projectPages.has(page) ? validId(params.get("scene")) : "",
    productionId,
    assembly: !!productionId && params.get("panel") === "assembly",
  };
}

export function routeHash(route: WorkspaceRoute): string {
  const params = new URLSearchParams({ page: route.page });
  if (route.projectId) params.set("project", route.projectId);
  if (route.sceneId && projectPages.has(route.page)) params.set("scene", route.sceneId);
  if (route.page === "Overview" && route.productionId) {
    params.set("production", route.productionId);
    if (route.assembly) params.set("panel", "assembly");
  }
  return "#" + params.toString();
}

export function rememberRoute(route: WorkspaceRoute, storage: Storage = localStorage) {
  try {
    if (route.projectId) storage.setItem("sceneflow.project", route.projectId);
    if (route.projectId && projectPages.has(route.page))
      storage.setItem("sceneflow.location." + route.projectId, routeHash(route));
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
