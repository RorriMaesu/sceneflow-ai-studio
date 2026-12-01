import type { Asset, Project } from "./types";

export type Beat = { title: string; beat: string };
export type EpisodeSequence = Beat & {
  project_id: string | null; position: number; target_seconds: number;
  planned_shots: number; shot_count: number; approved_shots: number; approved_shot_seconds: number;
  actual_seconds: number | null; stage: string; next_action: string | null; job_id: string | null;
  asset_id?: string | null;
  changed_scene_ids?: string[];
  page?: string; scene_id?: string; shot_signature?: string;
};
export type ShotReview = {shot_signature: string; shots: {id:string; title:string; summary:string; duration:number; image_prompt:string; video_prompt:string}[]};
type GenerationEstimate = {sample_shots:number; attempts:number; remaining_shots:number; minimum_samples:number; low_seconds:number|null; high_seconds:number|null};
export interface EpisodeWorkflow {
  episode_id: string; production_id: string; title: string; premise: string; style: string;
  revision: number; target_seconds: number; sequence_seconds: number; approved: boolean; paused: boolean;
  sequences: EpisodeSequence[]; actual_seconds: number; ready: boolean; master_asset_id: string | null;
  beat_proposal?: { id: string; beats: Beat[] } | null;
  beat_job?: { id: string; status: string; error?: string } | null;
  master_job?: { id: string; status: string; error?: string } | null;
  generation_estimate?: GenerationEstimate;
}

export function machineTimeRange(estimate?: GenerationEstimate) {
  if (!estimate || estimate.sample_shots < estimate.minimum_samples || !estimate.remaining_shots) return null;
  const {low_seconds: low,high_seconds: high} = estimate;
  if (low == null || high == null || low <= 0 || high < low) return null;
  const [unit, label] = high >= 3600 ? [3600,"h"] : high >= 60 ? [60,"min"] : [1,"s"];
  const format = (s: number) => s/unit < 0.1 ? "<0.1" : String(Number((s/unit).toFixed(1)));
  const from = format(low), to = format(high);
  return (from===to ? from : from+"–"+to)+" "+label;
}

export function clock(seconds: number) {
  const total = Math.max(0, Math.round(seconds));
  return Math.floor(total / 60) + ":" + String(total % 60).padStart(2, "0");
}

export const sequenceActions: Record<string, string> = {
  plan_shots: "Propose shots", review_shots: "Review shot plan", approve_shots:"Review camera plan", produce: "Start missing shots",
  review_takes: "Review takes", edit: "Open sequence edit", activity: "See job progress",
  export: "Create sequence video", assemble: "Open assembly", download: "Download sequence MP4",
};

export type ScratchLine = { id: string; scene_id: string | null; selected_asset_id: string | null; text: string; start: number };
export function storyboardTiming(project: Project, lines: ScratchLine[], audio: Asset[]) {
  const media = new Map(audio.map(asset => [asset.id, asset]));
  const cues = lines.flatMap(line => {
    const asset = line.selected_asset_id && media.get(line.selected_asset_id);
    const duration = asset && Number(asset.metadata.duration);
    return asset && duration && duration > 0
      ? [{ id: line.id, sceneId: line.scene_id, assetId: asset.id, text: line.text, start: line.start, end: line.start + duration }] : [];
  });
  let end = 0;
  const shots = project.scenes.filter(scene => !scene.body.disabled).map(scene => {
    const start = end;
    end += Math.max(0.1, Number(scene.body.duration) || 5);
    const image = scene.assets.find(asset => asset.id === scene.selected_image_id);
    return { scene, image, start, end };
  });
  return { shots, cues, duration: Math.max(end, ...cues.map(cue => cue.end)) };
}
