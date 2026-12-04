import { useSyncExternalStore } from "react";
import { pendingExportDraft, readDraft } from "./draft-store";
import { request } from "./api";

function currentDraft(projectId: string) {
  try {
    return pendingExportDraft(projectId, window.localStorage);
  } catch {
    return pendingExportDraft(projectId);
  }
}

function subscribe(refresh: () => void) {
  window.addEventListener("storage", refresh);
  window.addEventListener("sceneflow-draft-changed", refresh);
  return () => {
    window.removeEventListener("storage", refresh);
    window.removeEventListener("sceneflow-draft-changed", refresh);
  };
}

export function useExportDraft(projectId: string) {
  return useSyncExternalStore(subscribe, () => currentDraft(projectId));
}

export function requestSavedExport(projectId: string, preview = false) {
  const draft = currentDraft(projectId);
  if (draft) throw new Error(`Save or discard your ${draft === "captions" ? "caption" : "timeline"} changes in Edit before exporting.`);
  return request<{ job_id: string }>(`/api/projects/${projectId}/${preview ? "preview" : "export"}`, {});
}

export async function saveAndExport(projectId: string, preview = false) {
  const timelineDraft = readDraft<any>(window.localStorage, "timeline." + projectId, v => Array.isArray(v?.clips) && !!v?.settings);
  if (timelineDraft) {
    await request(`/api/projects/${projectId}/timeline`, { ...timelineDraft.value, revision: timelineDraft.revision }, "PATCH");
    window.localStorage.removeItem("sceneflow.safe-draft.timeline." + projectId);
  }
  const captionsDraft = readDraft<any>(window.localStorage, "captions." + projectId, v => Array.isArray(v?.items));
  if (captionsDraft) {
    await request(`/api/projects/${projectId}/captions`, { ...captionsDraft.value, revision: captionsDraft.revision });
    window.localStorage.removeItem("sceneflow.safe-draft.captions." + projectId);
  }
  window.dispatchEvent(new Event("sceneflow-draft-changed"));
  return requestSavedExport(projectId, preview);
}
