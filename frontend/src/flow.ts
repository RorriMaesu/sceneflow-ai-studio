import { hasCurrentExport, productionState } from "./production-state.ts";
import type { Project, Job, Scene } from "./types";
export const STEPS = [
  ["Storyboard", "Story"],
  ["Image Studio", "Look & photos"],
  ["Video Studio", "Motion"],
  ["Timeline", "Edit"],
  ["Exports", "Save video"],
] as const;
export const PAGE_NAMES: Record<string, string> = {
  Overview: "My productions",
  Storyboard: "Story",
  "Image Studio": "Look & photos",
  "Video Studio": "Motion",
  Timeline: "Edit",
  Exports: "Save video",
  "Generation Queue": "Activity",
  "AI Director": "Ask the Director",
  "Model Library": "Model library",
  Settings: "Settings",
  Setup: "Setup & downloads",
  Help: "Help",
};
export const photo = (s: Scene) =>
  s.assets.find((a) => a.id === s.selected_image_id);
export const clip = (s: Scene) =>
  s.assets.find((a) => a.id === s.selected_video_id);
export const currentPhoto = (s: Scene) =>
  !!photo(s) && s.image_current !== false;
export const currentClip = (s: Scene) => !!clip(s) && s.video_current !== false;
const hasImportedFootage = (s: Scene) =>
  currentClip(s) && clip(s)?.metadata?.provenance === "user_import";

export interface NextStepGuidance {
  page: string;
  label: string;
  detail: string;
  actionKind?: "navigate" | "start_autopilot" | "add_scene" | "director";
  sceneId?: string;
  assetId?: string;
}

export function nextStep(project: Project, jobs: Job[], canPlan = true): NextStepGuidance {
  const scenes = project.scenes.filter((s) => !s.body.disabled);
  const pending = jobs.some(
    (j) =>
      j.project_id === project.id &&
      ["running", "submitted", "queued", "reconciling"].includes(j.status),
  );
  if (pending)
    return {
      page: "Generation Queue",
      label: project.mode === "automatic" ? "Autopilot is running" : "See progress",
      detail:
        project.mode === "automatic"
          ? "Autopilot is moving through the stages locally. Follow live progress in Activity."
          : "Your requested work is in Activity. You can keep editing other scenes.",
      actionKind: "navigate",
    };
  if (project.mode === "automatic") {
    const status = productionState(project, jobs, { paused: 0, auto_run: 1 });
    if (status.failedJob || jobs.some((j) => j.project_id === project.id && j.status === "needs_attention")) {
      return {
        page: "Generation Queue",
        label: "Review stopped task",
        detail: status.detail,
        actionKind: "navigate",
      };
    }
    if (status.qaIssue) {
      const targetPage = status.qaIssue.asset.kind === "video" ? "Video Studio" : "Image Studio";
      return {
        page: targetPage,
        label: "Review flagged scene",
        detail: `${status.qaIssue.scene.title}: ${status.qaIssue.reason}`,
        actionKind: "navigate",
        sceneId: status.qaIssue.scene.id,
        assetId: status.qaIssue.asset.id,
      };
    }
    const awaiting = jobs.find((j) => j.project_id === project.id && j.status === "awaiting_review");
    if (awaiting) {
      return {
        page: awaiting.kind === "video" && awaiting.snapshot?.source_asset_id ? "Image Studio" : "Generation Queue",
        label: "Review waiting task",
        detail: awaiting.error || "Review the waiting task to continue Autopilot.",
        actionKind: "navigate",
        sceneId: awaiting.scene_id || undefined,
      };
    }
    if (!scenes.length) {
      if (project.brief?.trim() && canPlan) {
        return {
          page: "Storyboard",
          label: "Start Autopilot",
          detail: "Autopilot will plan your scenes, render stills and motion clips, arrange the timeline, and export an MP4.",
          actionKind: "start_autopilot",
        };
      }
      if (!canPlan) {
        return {
          page: "Storyboard",
          label: "Add your first scene",
          detail: "Add scenes manually (or connect a local story model in Ollama), then start Autopilot.",
          actionKind: "add_scene",
        };
      }
      return {
        page: "AI Director",
        label: "Describe your story",
        detail: "Write what happens in your video or add a scene, then start Autopilot.",
        actionKind: "director",
      };
    }
    const allFinished = scenes.every((s) => currentClip(s) && clip(s)?.approved);
    if (allFinished) {
      if (hasCurrentExport(project, jobs)) {
        return {
          page: "Exports",
          label: "Download finished video",
          detail: "Autopilot finished your MP4 export. Watch or download it in Save video.",
          actionKind: "navigate",
        };
      }
      if (project.settings?.auto_export === false) {
        return {
          page: project.timeline?.clips?.length ? "Exports" : "Timeline",
          label: project.timeline?.clips?.length ? "Save my video" : "Arrange my video",
          detail: "All clips are approved. Auto-export is off; arrange and save your MP4 when ready.",
          actionKind: "navigate",
        };
      }
      return {
        page: "Exports",
        label: "Continue Autopilot to MP4",
        detail: "All clips are ready. Start Autopilot to build the timeline and export your finished MP4.",
        actionKind: "start_autopilot",
      };
    }
    const hasStale = scenes.some(
      (s) =>
        !s.body?.disabled &&
        ((s.selected_image_id && s.image_current === false) ||
          (s.selected_video_id && s.video_current === false)),
    );
    const hasProgress = scenes.some((s) => currentPhoto(s) || currentClip(s));
    return {
      page: "Storyboard",
      label: hasStale
        ? "Update changed scenes & re-export MP4"
        : hasProgress
          ? "Continue Autopilot"
          : "Start Autopilot",
      detail: hasStale
        ? "Some scenes were edited after their previous render. Run Autopilot to refresh them and rebuild your MP4."
        : "Runs all remaining stages automatically through finished MP4 export.",
      actionKind: "start_autopilot",
    };
  }
  if (!scenes.length)
    return {
      page: "Storyboard",
      label: canPlan ? "Plan my scenes" : "Add your first scene",
      detail: canPlan ? "Describe your idea, then review the suggested scenes." : "Give the opening scene a name, then add footage or describe a shot.",
    };
  const generated = scenes.filter((s) => !hasImportedFootage(s));
  const needPhoto = generated.filter((s) => !currentPhoto(s));
  if (needPhoto.length)
    return {
      page: "Image Studio",
      label: "Choose starting photos",
      detail: `${needPhoto.length} scene${needPhoto.length === 1 ? " needs" : "s need"} a current starting photo.`,
    };
  if (generated.some((s) => !photo(s)?.approved))
    return {
      page: "Image Studio",
      label: "Review starting photos",
      detail: "Choose the exact photos to animate.",
    };
  if (scenes.some((s) => !currentClip(s) || !clip(s)?.approved))
    return {
      page: "Video Studio",
      label: "Create or review clips",
      detail: "Turn your chosen photos into moving scenes.",
    };
  if (!project.timeline?.clips?.length)
    return {
      page: "Timeline",
      label: "Arrange my video",
      detail:
        "Build an edit from your chosen clips, then add sound if you want it.",
    };
  return {
    page: "Exports",
    label: "Save my video",
    detail: "Create a finished file from your saved edit.",
  };
}
export function titleFromBrief(brief: string): string {
  const cleaned = brief.trim().replace(/\s+/g, " ");
  const first = cleaned.split(/[.!?\n]/)[0].trim() || cleaned;
  if (first.length <= 56) return first || "Quick Autopilot video";
  const clipped = first.slice(0, 56).replace(/\s+\S*$/, "").trim();
  return (clipped || first.slice(0, 56)).trim();
}

export function sceneCountForTarget(targetSeconds: number): number {
  const sec = Math.max(4, Math.min(1200, Math.round(Number(targetSeconds) || 15)));
  const count = sec <= 90 ? Math.ceil(sec / 4) : Math.ceil(sec / 5);
  return Math.max(1, Math.min(240, count));
}

export function neededScenes(project: Project, kind: "image" | "video") {
  return project.scenes.filter(
    (s) =>
      !s.body.disabled &&
      (kind === "image"
        ? !hasImportedFootage(s) && !currentPhoto(s) &&
          !s.assets.some(
            (a) =>
              a.kind === "image" &&
              a.metadata.role !== "edit_mask" &&
              a.metadata.scene_revision_id === s.revision_id,
          )
        : currentPhoto(s) && !!photo(s)?.approved && !currentClip(s)),
  );
}
