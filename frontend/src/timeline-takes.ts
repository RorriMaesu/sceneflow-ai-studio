import type { Asset } from "./types";

export function replacementTake(take: Asset, sceneAssets: Asset[]) {
  const sidecar = take.job_id && !take.metadata.audio_streams
    ? sceneAssets.filter((asset) =>
        asset.kind === "audio" && asset.job_id === take.job_id &&
        asset.project_id === take.project_id && asset.scene_id === take.scene_id
      ).sort((a, b) => a.created - b.created || a.id.localeCompare(b.id))[0]
    : undefined;
  return {
    asset_id: take.id,
    audio_asset_id: sidecar?.id,
    trim_in: 0,
    trim_out: take.metadata.duration,
  };
}
