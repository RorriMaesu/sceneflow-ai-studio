import type {Job} from "./types";

export type ApprovalKind = "storyboard" | "photo";
type Wait = {kind:"episode_paused"; episode_id:string; production_id:string} | {kind:"project_paused"} |
  {kind:"dependency"; job_id:string; status:string|null};
export interface ActivityJob extends Job {
  scene_title?: string; title?: string; setup_probe?: boolean; production_id?: string;
  pack_id?: string; sample_seconds?: number; sample_instrumental?: boolean | number;
  has_prompt?: boolean | number; cancel_requested?: boolean | number;
  source_asset_id?: string; approval_kind?: ApprovalKind; wait?: Wait;
}

export function activityJob(job: ActivityJob): ActivityJob {
  const snapshot = job.snapshot;
  const row = snapshot ? {...job, scene_title:snapshot.scene_title, title:snapshot.title,
    production_id:job.production_id || snapshot.production_id, setup_probe:snapshot.setup_probe,
    source_asset_id:snapshot.source_asset_id, pack_id:snapshot.pack_id,
    sample_seconds:snapshot.inputs?.seconds, sample_instrumental:snapshot.inputs?.instrumental} : job;
  if (row.status !== "awaiting_review" || row.approval_kind) return row;
  const reason = row.error || "";
  if (/storyboard|approve planning/i.test(reason)) return {...row, approval_kind:"storyboard"};
  if (row.kind==="video" && row.source_asset_id && /still/i.test(reason)) return {...row,approval_kind:"photo"};
  return row;
}

const workerJobs = new Set(["export","master_export","speech","music","effects","transcribe","align"]);
export function canStop(job: ActivityJob) {
  if (job.status==="queued" || job.status==="awaiting_review") return true;
  if (workerJobs.has(job.kind)) return job.status==="running";
  return ["image","video"].includes(job.kind) && ["running","submitted","reconciling"].includes(job.status)
    && !!(job.has_prompt ?? job.comfy_prompt_id ?? (job.status==="submitted"));
}

export function waitMessage(job: ActivityJob) {
  if (job.cancel_requested && ["running","submitted","reconciling"].includes(job.status))
    return "Stopping. Waiting for the worker to confirm.";
  const wait = job.wait;
  if (wait?.kind==="episode_paused") return "This episode is paused. Resume it from the episode workspace.";
  if (wait?.kind==="project_paused") return "This project's queue is paused.";
  if (wait?.kind==="dependency") {
    if (!wait.status) return "The required earlier task is missing. Stop this waiting task and request a new take from the scene.";
    if (["cancelled","failed","superseded","needs_attention"].includes(wait.status))
      return "An earlier task could not finish. Review it, then request fresh work for this scene.";
    return "Waiting for an earlier task to finish.";
  }
  if (job.error) return job.error;
  if (job.status==="queued") return "Waiting for the next available turn.";
  if (job.status==="awaiting_review") return "This task needs your review before it can continue.";
  if (job.status==="needs_attention") return "Check the original result before starting another version.";
  if (job.status==="failed") return "This task could not finish.";
  return null;
}
