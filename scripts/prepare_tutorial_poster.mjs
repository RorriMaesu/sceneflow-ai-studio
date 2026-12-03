// Derive the clock poster from the bundled, procedurally drawn tutorial film.
import {existsSync, renameSync, rmSync} from "node:fs";
import {spawnSync} from "node:child_process";
import {fileURLToPath} from "node:url";

const media = new URL("../frontend/public/tutorial/", import.meta.url);
const poster = fileURLToPath(new URL("clock.jpg", media));
if (!existsSync(poster)) {
  const source = fileURLToPath(new URL("clock.mp4", media));
  const temporary = poster + "." + process.pid + ".jpg";
  try {
    const result = spawnSync(process.env.FFMPEG || "ffmpeg", [
      "-nostdin", "-v", "error", "-i", source, "-frames:v", "1",
      "-q:v", "2", "-map_metadata", "-1", "-update", "1", temporary,
    ], {stdio:"inherit"});
    if (result.error || result.status !== 0) {
      throw new Error("Install FFmpeg on the build machine, then run this command again.");
    }
    renameSync(temporary, poster);
  } finally {
    rmSync(temporary, {force:true});
  }
}
