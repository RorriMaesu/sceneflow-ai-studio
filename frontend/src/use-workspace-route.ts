import { useEffect, useRef, useState } from "react";
import { parseRoute, rememberRoute, routeHash } from "./workspace-route";
import type { WorkspaceRoute } from "./workspace-route";

const canLeave = () => !document.querySelector('[data-unprotected="true"]');

export function useWorkspaceRoute(onBlocked: () => void) {
  const [route, setRoute] = useState(() => {
    let lastProject = "";
    try { lastProject = localStorage.getItem("sceneflow.project") || ""; } catch {}
    return parseRoute(location.hash, lastProject);
  });
  const current = useRef(route);
  const blocked = useRef(onBlocked);
  blocked.current = onBlocked;

  function apply(next: WorkspaceRoute) {
    current.current = next;
    rememberRoute(next);
    setRoute(next);
  }

  useEffect(() => {
    history.replaceState(history.state, "", routeHash(current.current));
    rememberRoute(current.current);
    const restore = () => {
      const next = parseRoute(location.hash);
      if (routeHash(next) === routeHash(current.current)) return;
      if (canLeave()) apply(next);
      else {
        history.pushState(null, "", routeHash(current.current));
        blocked.current();
      }
    };
    window.addEventListener("popstate", restore);
    window.addEventListener("hashchange", restore);
    return () => {
      window.removeEventListener("popstate", restore);
      window.removeEventListener("hashchange", restore);
    };
  }, []);

  function navigate(target: Partial<WorkspaceRoute>) {
    const hash = routeHash({ ...current.current, ...target });
    if (hash === routeHash(current.current)) return true;
    if (!canLeave()) {
      blocked.current();
      return false;
    }
    const next = parseRoute(hash);
    history.pushState(null, "", routeHash(next));
    apply(next);
    return true;
  }
  return { route, navigate };
}
