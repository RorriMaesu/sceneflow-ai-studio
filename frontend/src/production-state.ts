import type { Job, Project } from "./types";

export interface ProductionControl {
  paused: number | boolean;
  auto_run?: number | boolean;
}

export interface ProductionRun {
  started?: number;
  reason?: string | null;
  paused_at?: number;
}

function unresolvedFailure(project: Project, scoped: Job[]): Job | undefined {
  return scoped.find((j) => {
    if (j.status !== "failed" || j.snapshot?.setup_probe) return false;
    if (j.scene_id) {
      const scene = project.scenes.find((s) => s.id === j.scene_id);
      if (!scene || scene.body?.disabled) return false;
      if (j.snapshot?.scene_revision_id && scene.revision_id && j.snapshot.scene_revision_id !== scene.revision_id) {
        return false;
      }
      if (scene.selected_video_id && scene.video_current !== false) return false;
      if (j.kind === "image" && scene.selected_image_id && scene.image_current !== false) return false;
      return !scoped.some(
        (other) =>
          other.scene_id === j.scene_id &&
          other.kind === j.kind &&
          other.created > j.created &&
          ["completed", "queued", "running", "submitted", "reconciling"].includes(other.status),
      );
    }
    if (j.kind === "plan" && project.scenes.length > 0) return false;
    return !scoped.some(
      (other) =>
        !other.scene_id &&
        other.kind === j.kind &&
        other.created > j.created &&
        ["completed", "queued", "running", "submitted", "reconciling"].includes(other.status),
    );
  });
}

function qaReviewIssue(project: Project, scoped: Job[]) {
  for (const scene of project.scenes) {
    if (scene.body?.disabled) continue;
    if (scene.selected_video_id && scene.video_current !== false) continue;
    if (
      scoped.some(
        (j) =>
          j.scene_id === scene.id &&
          ["image", "video", "qa"].includes(j.kind) &&
          ["queued", "running", "submitted", "reconciling"].includes(j.status),
      )
    ) {
      continue;
    }
    for (const asset of scene.assets || []) {
      if (asset.approved) continue;
      const meta = asset.metadata || {};
      if (meta.scene_revision_id && scene.revision_id && meta.scene_revision_id !== scene.revision_id) continue;
      if (meta.qa_needs_review || meta.qa_error) {
        return {
          scene,
          asset,
          reason: meta.qa_review_reason || meta.qa_error || "AI quality check requested human review.",
        };
      }
    }
  }
  return undefined;
}

export function hasCurrentExport(project: Project, jobs: Job[]) {
  if (!project.timeline?.clips?.length) return false;
  return jobs.some(
    (j) =>
      j.project_id === project.id &&
      j.kind === "export" &&
      j.status === "completed" &&
      !j.snapshot?.is_editing_preview &&
      (!j.snapshot?.timeline_revision || j.snapshot.timeline_revision === project.timeline.revision),
  );
}

export interface ReadinessSummary {
  ready?: boolean;
  comfy_can_start?: boolean;
  comfy_crashed?: boolean;
  comfy_installation?: string | null;
  models_download_bytes?: number | null;
  ollama_connected?: boolean;
  ollama_can_start?: boolean;
  ollama_models_empty?: boolean;
  storage_can_recommend?: boolean;
  recommended_folder?: string | null;
  checks?: { id: string; label?: string; state?: string; detail: string; action?: string }[];
  blockers?: { id: string; label?: string; detail: string; action?: string }[];
  warnings?: { id: string; label?: string; detail: string; action?: string }[];
}

export function autopilotStageSummary(project: Project, jobs: Job[]) {
  const scoped = jobs.filter((j) => j.project_id === project.id);
  const included = project.scenes.filter((s) => !s.body?.disabled);
  const total = included.length;
  if (hasCurrentExport(project, scoped)) {
    return { step: 5, total: 5, label: "Done · MP4 saved" };
  }
  const activeExport = scoped.some((j) => j.kind === "export" && ["queued", "running", "submitted", "reconciling"].includes(j.status));
  if (activeExport) return { step: 5, total: 5, label: "Stage 5 of 5 · Saving MP4" };
  if (!total) return { step: 1, total: 5, label: "Stage 1 of 5 · Story" };
  const stillsReady = included.filter((s) => !!s.selected_image_id && s.image_current !== false).length;
  const videosReady = included.filter((s) => !!s.selected_video_id && s.video_current !== false).length;
  if (stillsReady < total) {
    return { step: 2, total: 5, label: `Stage 2 of 5 · Photos (${stillsReady}/${total})` };
  }
  if (videosReady < total) {
    return { step: 3, total: 5, label: `Stage 3 of 5 · Motion (${videosReady}/${total})` };
  }
  return { step: 4, total: 5, label: "Stage 4 of 5 · Edit & export" };
}

export interface ProductionStatusResult {
  label: string;
  detail: string;
  paused: boolean | null;
  active: Job | undefined;
  autoRun: boolean;
  hasQueued: boolean;
  failedJob?: Job;
  qaIssue?: ReturnType<typeof qaReviewIssue>;
  comfyCrashed?: boolean;
  needsAttention?: boolean;
  preparing?: boolean;
  blockingDraft?: "timeline" | "captions" | "" | null;
}

export function productionState(
  project: Project,
  jobs: Job[],
  control?: ProductionControl,
  run?: ProductionRun | null,
  readiness?: ReadinessSummary | null,
  preparing?: boolean,
  blockingDraft?: "timeline" | "captions" | "" | null,
): ProductionStatusResult {
  const scoped = jobs.filter((j) => j.project_id === project.id);
  const active = scoped.find((j) =>
    ["running", "submitted", "reconciling"].includes(j.status),
  );
  const hasQueued = scoped.some((j) => j.status === "queued");
  const autoRun = !!control?.auto_run;
  if (preparing && !active) {
    return {
      label: "Preparing Autopilot…",
      detail: "Checking local models, folders, and starting background tools.",
      paused: control ? !!control.paused : false,
      active: undefined,
      autoRun: true,
      hasQueued,
      preparing: true,
    };
  }
  if (!control)
    return {
      label: "Checking work status…",
      detail: "Connecting to your local studio.",
      paused: null,
      active,
      autoRun: false,
      hasQueued: false,
    };
  const paused = !!control.paused;
  if (active) {
    const title =
      project.scenes.find((s) => s.id === active.scene_id)?.title ||
      project.title;
    const comfyCrashed =
      project.mode === "automatic" &&
      (!!readiness?.comfy_crashed ||
        (active.error || "").toLowerCase().includes("closed unexpectedly"));
    const task =
      (
        {
          image: "Creating a photo",
          video: "Creating a clip",
          export: "Saving your video",
          qa: "Checking a result",
          director: "Your Director is thinking",
          plan: "Planning your scenes",
          speech: "Creating voiceover",
          music: "Creating background score",
          effects: "Creating sound effect",
          transcribe: "Creating captions",
          align: "Syncing word timings",
        } as any
      )[active.kind] || "Working";
    const pct =
      active.progress > 0 && active.progress <= 1
        ? ` (${Math.round(active.progress * 100)}%)`
        : "";
    return {
      label: comfyCrashed
        ? "ComfyUI closed unexpectedly"
        : paused && project.mode !== "manual"
          ? "Paused for new automatic work"
          : task,
      detail: `${paused && project.mode !== "manual" && !comfyCrashed ? task + " · " : ""}${title}${pct}. ${paused && project.mode !== "manual" && !comfyCrashed ? "The current task can finish." : active.error || ""}`,
      paused,
      active,
      autoRun,
      hasQueued,
      comfyCrashed,
    };
  }
  const attention = scoped.find((j) => j.status === "needs_attention");
  if (attention) {
    const comfyCrashed =
      project.mode === "automatic" &&
      (!!readiness?.comfy_crashed ||
        (attention.error || "").toLowerCase().includes("closed unexpectedly"));
    return {
      label: comfyCrashed ? "ComfyUI closed unexpectedly" : "Needs your attention",
      detail:
        attention.error ||
        "A task needs recovery review before another copy is started. Open Activity.",
      paused,
      active,
      autoRun,
      hasQueued,
      comfyCrashed,
      needsAttention: true,
    };
  }
  const failed = unresolvedFailure(project, scoped);
  if (failed)
    return {
      label: "A task needs review",
      detail:
        run?.reason ||
        failed.error ||
        "A task could not finish. Open Activity to review it; earlier results are safe.",
      paused,
      active,
      autoRun,
      hasQueued,
      failedJob: failed,
    };
  const autoBlockedBySetup =
    project.mode === "automatic" && readiness && readiness.ready === false;
  const autoStartable =
    !!autoBlockedBySetup &&
    !!readiness?.comfy_can_start &&
    !(readiness?.models_download_bytes && readiness.models_download_bytes > 0) &&
    !!readiness?.blockers?.length &&
    readiness.blockers.every((b) => b.id === "engine" || b.id === "models");
  const autopilotSetupState = () =>
    autoStartable
      ? {
          label: "ComfyUI ready to start for Autopilot",
          detail:
            "ComfyUI is installed on this PC. Click Start Autopilot below to launch ComfyUI and run through MP4 export.",
          paused,
          active,
          autoRun,
          hasQueued,
        }
      : {
          label: "Setup needed before Autopilot can run",
          detail:
            readiness?.blockers?.[0]?.detail ||
            "Finish the setup checks below before starting Autopilot.",
          paused,
          active,
          autoRun,
          hasQueued,
        };
  if (!scoped.length && !project.scenes.length && !project.timeline?.clips?.length) {
    if (autoBlockedBySetup) return autopilotSetupState();
    return project.mode === "automatic"
      ? {
          label: "Autopilot ready",
          detail: "Click Start Autopilot below to plan scenes and create your MP4 automatically.",
          paused,
          active,
          autoRun,
          hasQueued,
        }
      : {
          label: "Ready for your first scene",
          detail: "Start your storyboard below.",
          paused,
          active,
          autoRun,
          hasQueued,
        };
  }
  if (project.mode === "manual")
    return {
      label: hasQueued ? "Your requested work is waiting" : "Manual control",
      detail:
        "Only tasks you request will start. Create or review photos and clips in each step.",
      paused,
      active,
      autoRun,
      hasQueued,
    };
  const awaiting = scoped.find((j) => j.status === "awaiting_review");
  const waiting = scoped.find((j) => j.status === "queued");
  const qaIssue = qaReviewIssue(project, scoped);
  if (run?.reason)
    return {
      label: paused ? "Production paused" : "Needs your review",
      detail: run.reason,
      paused,
      active,
      autoRun,
      hasQueued,
      qaIssue,
    };
  if (paused) {
    if (project.mode === "automatic" && !autoRun && !hasQueued && !awaiting) {
      if (autoBlockedBySetup) return autopilotSetupState();
      return {
        label: "Autopilot ready",
        detail: "Click Start Autopilot below to finish all remaining stages automatically.",
        paused,
        active,
        autoRun,
        hasQueued,
      };
    }
    return {
      label: "Production paused",
      detail:
        waiting?.wait_reason ||
        waiting?.error ||
        "Your finished work is saved. New automatic work waits until you resume.",
      paused,
      active,
      autoRun,
      hasQueued,
    };
  }
  if (awaiting || qaIssue)
    return {
      label: "Waiting for your review",
      detail:
        awaiting?.error ||
        qaIssue?.reason ||
        "Review the next scene to continue. Your earlier results are safe.",
      paused,
      active,
      autoRun,
      hasQueued,
      qaIssue,
    };
  if (waiting)
    return {
      label: "Work is waiting",
      detail:
        waiting.wait_reason ||
        waiting.error ||
        "Your local studio will start the next task when resources and reviews are ready.",
      paused,
      active,
      autoRun,
      hasQueued,
    };
  if (hasCurrentExport(project, scoped))
    return {
      label: "Finished video ready",
      detail: "Your finished MP4 is saved and ready to watch or download in Save video.",
      paused,
      active,
      autoRun,
      hasQueued,
    };
  if (
    project.mode === "automatic" &&
    blockingDraft &&
    project.scenes.some((s) => !s.body?.disabled && !!s.selected_video_id)
  ) {
    return {
      label: "Saved edit changes waiting",
      detail: `Unsaved ${blockingDraft} changes in Edit are holding up MP4 export. Save or discard them to finish.`,
      paused,
      active,
      autoRun,
      hasQueued,
      blockingDraft,
    };
  }
  return {
    label: "Ready for your next step",
    detail: "Nothing is running in this video.",
    paused,
    active,
    autoRun,
    hasQueued,
  };
}
