import test from "node:test";
import assert from "node:assert/strict";
import { cutPositions, previewTracks } from "../src/preview-timing.ts";

test("an episode seek mounts only active and imminent audible tracks", () => {
  const tracks = Array.from({length: 200}, (_, i) => ({
    start: i * 6, trim_in: 4, trim_out: 9, mute: i === 100,
  }));
  assert.deepEqual(previewTracks(tracks, 600, false), []);
  assert.deepEqual(previewTracks(tracks, 605, true), [tracks[101]]);
  assert.deepEqual(previewTracks(tracks, 1194.5, false), [tracks[199]]);
  assert.deepEqual(previewTracks(tracks, 1199, false), []);
});

test("preview cuts use trimmed running time at playback speed", () => {
  assert.deepEqual(cutPositions([{trim_in: 1, trim_out: 5, speed: 2},
    {trim_in: 0, trim_out: 3}]), {starts: [0, 2], duration: 5});
});
