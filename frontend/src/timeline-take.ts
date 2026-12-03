import type { Asset } from "./types";

export function takeReplacement(video: Asset, sceneAssets: Asset[]) {
  // Match the earliest audio output chosen by the native timeline builder.
  const sidecar = video.job_id && !video.metadata.audio_streams
    ? sceneAssets.filter(asset => asset.kind === "audio" && asset.job_id === video.job_id
        && asset.scene_id === video.scene_id && asset.project_id === video.project_id)
      .sort((a, b) => a.created - b.created)[0]
    : undefined;
  return {
    asset_id: video.id,
    trim_in: 0,
    trim_out: video.metadata.duration,
    audio_asset_id: sidecar?.id,
    audio_source_sha256: undefined,
  };
}
