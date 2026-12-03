export type ShotStage = "queued" | "image" | "video" | "export" | "complete" | "paused" | "attention";
export interface ShotRun {
  project_id: string;
  scene_id: string;
  title: string;
  prompt: string;
  stage: ShotStage;
  message: string;
  still_id: string | null;
  clip_id: string | null;
  export_id: string | null;
  job_id: string | null;
  retryable: boolean;
  progress?: number | null;
  memory_wait?: { label: string; available_gib: number | null; required_gib: number }[];
}

export const canSetAside = (stage: ShotStage) => ["complete", "paused", "attention"].includes(stage);

export function visibleRun(run: ShotRun | null | undefined, dismissedProject: string) {
  if (!run || ((dismissedProject === 'new' || run.project_id === dismissedProject) && canSetAside(run.stage))) return "";
  return run.project_id;
}

interface ShotDraft {
  prompt: string | null;
  requestId: string;
  dismissedProject: string;
}

export function newShotDraft(prompt: string | null = null, dismissedProject = ""): ShotDraft {
  return { prompt, requestId: crypto.randomUUID(), dismissedProject };
}

export function editShotDraft(draft: ShotDraft, prompt: string) {
  return draft.prompt?.trim() === prompt.trim()
    ? { ...draft, prompt } : newShotDraft(prompt, draft.dismissedProject);
}

const draftKey = (workspace: string) => "sceneflow.first-shot.draft." + workspace;

export function readShotDraft(workspace: string): ShotDraft {
  try {
    const value = JSON.parse(localStorage.getItem(draftKey(workspace)) || "null");
    if (value && (value.prompt === null || typeof value.prompt === "string") && typeof value.dismissedProject === "string"
        && typeof value.requestId === "string" && /^[a-f\d]{8}-(?:[a-f\d]{4}-){3}[a-f\d]{12}$/i.test(value.requestId)) {
      return value;
    }
  } catch { /* The local agent can still resume a submitted shot. */ }
  return newShotDraft();
}

export function saveShotDraft(workspace: string, draft: ShotDraft) {
  try { localStorage.setItem(draftKey(workspace), JSON.stringify(draft)); } catch { /* In-memory editing still works. */ }
}

export function shotSteps(run: ShotRun) {
  const steps = [
    { label: "Starting image", done: !!run.still_id },
    { label: "Motion clip", done: !!run.clip_id },
    { label: "Finished MP4", done: !!run.export_id },
  ];
  const stageIndex: Partial<Record<ShotStage, number>> = { image: 0, video: 1, export: 2 };
  return steps.map((step, index) => ({
    ...step,
    current: !step.done && index === stageIndex[run.stage],
  }));
}
