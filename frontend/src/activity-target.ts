import type { Job, Project } from "./types";

export interface ActivityTarget {
  page: string;
  label: string;
  sceneId?: string;
  assetId?: string;
  jobId?: string;
  productionId?: string;
  tab?: "History";
}

export function activityTarget(job: Job, projects: Project[]): ActivityTarget {
  const { kind, snapshot, status } = job;
  const sceneId = job.scene_id || undefined;
  if (job.wait_action === "enable_scene") return { page: "Storyboard", sceneId, label: "Open scene history", tab: "History" };
  if (snapshot.setup_probe) return { page: "Setup", label: "Open tool setup" };
  if (kind === "outline" || kind === "master_export") {
    const sequenceId = snapshot.master_sequences?.[0]?.project_id;
    const productionId = snapshot.production_id || projects.find(p => p.id === sequenceId)?.production_id;
    return { page: "Overview", label: kind === "outline" ? "Open production plan" : "Open production", productionId };
  }
  if (status === "awaiting_review" && /storyboard|planning|prompts/i.test(job.error || ""))
    return { page: "Storyboard", label: "Review scene direction", sceneId };
  if (kind === "video" && status === "awaiting_review" && snapshot.source_asset_id)
    return { page: "Image Studio", label: "Review starting photo", sceneId, assetId: snapshot.source_asset_id };
  if (kind === "qa") {
    const owner = projects.find((p) => p.id === job.project_id);
    const asset = owner?.scenes.flatMap((s) => s.assets).find((a) => a.id === snapshot.asset_id);
    const page = asset?.kind === "video" ? "Video Studio" : asset?.kind === "image" ? "Image Studio" : "Storyboard";
    return { page, label: "Review take", sceneId, assetId: snapshot.asset_id };
  }
  if (kind === "image" || kind === "video")
    return { page: kind === "image" ? "Image Studio" : "Video Studio", label: kind === "image" ? "Open scene photos" : "Open scene clips", sceneId, jobId: job.id };
  if (kind === "director" || kind === "plan") return { page: "AI Director", label: "Open Director", sceneId };
  if (kind === "export") return { page: "Exports", label: "Open saved videos" };
  if (["speech", "music", "effects", "align", "transcribe"].includes(kind))
    return { page: "Timeline", label: "Open edit", sceneId };
  return { page: "Storyboard", label: sceneId ? "Open scene" : "Open video", sceneId };
}
