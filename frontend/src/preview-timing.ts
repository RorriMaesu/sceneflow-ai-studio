interface ClipTiming {
  trim_in: number;
  trim_out: number;
  speed?: number;
}

export function cutPositions(clips: ClipTiming[]) {
  const starts: number[] = [];
  let duration = 0;
  for (const clip of clips) {
    starts.push(duration);
    duration += (clip.trim_out - clip.trim_in) / (clip.speed || 1);
  }
  return { starts, duration };
}

export function previewTracks<T extends ClipTiming & { start: number; mute?: boolean }>(
  tracks: T[], time: number, playing: boolean,
) {
  const horizon = time + (playing ? 2 : 0);
  return tracks.filter(track =>
    !track.mute && track.start <= horizon && time < track.start + track.trim_out - track.trim_in,
  );
}
