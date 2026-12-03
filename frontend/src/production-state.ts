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

export function productionState(
  project: Project,
  jobs: Job[],
  control?: ProductionControl,
  run?: ProductionRun | null,
) {
  const scoped = jobs.filter((j) => j.project_id === project.id);
  const active = scoped.find((j) =>
    ["running", "submitted", "reconciling"].includes(j.status),
  );
  const hasQueued = scoped.some((j) => j.status === "queued");
  const autoRun = !!control?.auto_run;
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
    const task =
      (
        {
          image: "Creating a photo",
          video: "Creating a clip",
          export: "Saving your video",
          qa: "Checking a result",
          director: "Your Director is thinking",
          plan: "Planning your scenes",
        } as any
      )[active.kind] || "Working";
    const pct =
      active.progress > 0 && active.progress <= 1
        ? ` (${Math.round(active.progress * 100)}%)`
        : "";
    return {
      label:
        paused && project.mode !== "manual"
          ? "Paused for new automatic work"
          : task,
      detail: `${paused && project.mode !== "manual" ? task + " · " : ""}${title}${pct}. ${paused && project.mode !== "manual" ? "The current task can finish." : active.error || ""}`,
      paused,
      active,
      autoRun,
      hasQueued,
    };
  }
  if (scoped.some((j) => j.status === "needs_attention"))
    return {
      label: "Needs your attention",
      detail:
        "A task needs recovery review before another copy is started. Open Activity.",
      paused,
      active,
      autoRun,
      hasQueued,
    };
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
  if (!scoped.length && !project.scenes.length && !project.timeline?.clips?.length)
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
    if (project.mode === "automatic" && !autoRun && !hasQueued && !awaiting)
      return {
        label: "Autopilot ready",
        detail: "Click Start Autopilot below to finish all remaining stages automatically.",
        paused,
        active,
        autoRun,
        hasQueued,
      };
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
  return {
    label: "Ready for your next step",
    detail: "Nothing is running in this video.",
    paused,
    active,
    autoRun,
    hasQueued,
  };
}
