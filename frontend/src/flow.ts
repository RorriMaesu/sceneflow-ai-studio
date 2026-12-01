import type { Asset, Project, Scene, Job } from "./types";
export const STEPS = [
  ["Storyboard", "Story"],
  ["Image Studio", "Look & photos"],
  ["Video Studio", "Motion"],
  ["Timeline", "Edit"],
  ["Exports", "Save video"],
] as const;
export const PAGE_NAMES: Record<string, string> = {
  Episode: "Episode workspace",
  Overview: "My productions",
  Storyboard: "Story",
  "Image Studio": "Look & photos",
  "Video Studio": "Motion",
  Timeline: "Edit",
  Exports: "Save video",
  "Generation Queue": "Activity",
  "AI Director": "Ask the Director",
  "Model Library": "Advanced tools",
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
export const isScenePhoto = (asset: Asset) =>
  asset.kind === "image" && asset.metadata?.role !== "edit_mask";

export function reviewCandidate(scene: Scene, kind: "image" | "video") {
  const selected = kind === "image" ? photo(scene) : clip(scene);
  const selectedCurrent = kind === "image" ? currentPhoto(scene) : currentClip(scene);
  if (selectedCurrent) return selected?.approved ? undefined : selected;
  return scene.assets.find((asset) => {
    if (asset.id === selected?.id) return false;
    if (kind === "image" ? !isScenePhoto(asset) : asset.kind !== "video") return false;
    if (asset.metadata?.provenance === "user_import") return true;
    if (asset.metadata?.scene_revision_id !== scene.revision_id) return false;
    return kind === "image" || (currentPhoto(scene) && asset.source_asset_id === scene.selected_image_id);
  });
}

function needsClip(scene: Scene) {
  return !currentClip(scene) && !reviewCandidate(scene, "video");
}

interface NextAction {
  page: string;
  label: string;
  detail: string;
  sceneId?: string;
  action?: "import";
}
export function nextStep(project: Project, jobs: Job[], canGenerate = true): NextAction {
  const scenes = project.scenes.filter((s) => !s.body.disabled);
  const pending = jobs.some(
    (j) =>
      j.project_id === project.id &&
      ["running", "submitted", "queued", "reconciling"].includes(j.status),
  );
  if (pending)
    return {
      page: "Generation Queue",
      label: "See progress",
      detail:
        "Your requested work is in Activity. You can keep editing other scenes.",
    };
  const unfinished = scenes.filter(needsClip);
  if (!canGenerate && (!scenes.length || unfinished.length)) {
    const target = unfinished[0];
    return {
      page: "Video Studio", action: "import", sceneId: target?.id,
      label: "Import footage",
      detail: target ? "Choose a video file for " + target.title + "." : "Choose a video file. Studio creates the first scene from your clip.",
    };
  }
  if (!scenes.length)
    return {
      page: "Storyboard",
      label: "Plan my scenes",
      detail: "Describe your idea, then review the suggested scenes.",
    };
  const photoReview = unfinished.find((scene) => reviewCandidate(scene, "image"));
  if (photoReview)
    return {
      page: "Image Studio",
      sceneId: photoReview.id,
      label: "Review starting photos",
      detail: "Choose a photo for " + photoReview.title + ".",
    };
  const needPhoto = unfinished.filter((s) => !currentPhoto(s));
  if (needPhoto.length)
    return {
      page: "Image Studio",
      label: "Choose starting photos",
      detail: `${needPhoto.length} scene${needPhoto.length === 1 ? " needs" : "s need"} a current starting photo.`,
    };
  const clipReview = scenes.find((scene) => reviewCandidate(scene, "video"));
  if (clipReview)
    return {
      page: "Video Studio",
      sceneId: clipReview.id,
      label: "Review clip versions",
      detail: "Choose a clip for " + clipReview.title + ".",
    };
  if (unfinished.length)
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
export function neededScenes(project: Project, kind: "image" | "video") {
  return project.scenes.filter(
    (s) =>
      !s.body.disabled && needsClip(s) &&
      (kind === "image"
        ? !currentPhoto(s) && !reviewCandidate(s, "image")
        : currentPhoto(s) && !!photo(s)?.approved),
  );
}
