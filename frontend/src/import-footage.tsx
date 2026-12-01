import { useRef } from "react";
import { Upload } from "lucide-react";
import { request, upload } from "./api";
import type { Project, Scene } from "./types";

export function ImportFootageButton({ onFile, busy, primary = false }: {
  onFile: (file: File) => void; busy: boolean; primary?: boolean;
}) {
  const input = useRef<HTMLInputElement>(null);
  return <>
    <button type="button" className={"button" + (primary ? " primary" : "")} disabled={busy} onClick={() => input.current?.click()}>
      <Upload size={16} /> Import footage
    </button>
    <input ref={input} type="file" hidden accept=".mp4,.webm,.mkv,.mov" aria-label="Choose footage to import" onChange={event => {
      const file = event.currentTarget.files?.[0];
      event.currentTarget.value = "";
      if (file) onFile(file);
    }} />
  </>;
}

export async function importProjectFootage(
  file: File, project?: Pick<Project, "id">, sceneId?: string, onProjectCreated?: (id: string) => void,
) {
  if (!/\.(mp4|webm|mkv|mov)$/i.test(file.name)) throw new Error("Choose an MP4, WebM, MKV or MOV file.");
  if (!file.size || file.size > 2 * 1024 ** 3) throw new Error("Choose a video file containing up to 2 GB of footage.");
  const title = file.name.replace(/\.[^.]+$/, "").trim().slice(0, 160) || "Imported footage";
  let firstRevision: number | undefined;
  if (!project) {
    const created = await request<Project>("/api/projects", { title, mode: "manual" });
    project = created;
    firstRevision = created.timeline.revision;
    onProjectCreated?.(project.id);
  }
  if (!sceneId) {
    const scene = await request<Scene>(`/api/projects/${project.id}/scenes`, { title });
    sceneId = scene.id;
  }
  const imported = await upload(`/api/projects/${project.id}/import-media?scene_id=${encodeURIComponent(sceneId)}`, file);
  if (firstRevision !== undefined) {
    try {
      const current = await request<Project>(`/api/projects/${project.id}`);
      const timeline = current.timeline;
      if (timeline.revision === firstRevision && !timeline.clips.length) {
        const asset = current.scenes.find(s => s.id === sceneId)?.assets.find(a => a.id === imported.asset_id);
        const duration = Number(asset?.metadata.duration);
        if (!Number.isFinite(duration) || duration <= 0) throw new Error("The clip duration is unavailable.");
        if (duration > 3600) throw new Error("A single timeline clip can include up to one hour of footage.");
        await request(`/api/projects/${project.id}/timeline`, {
          revision: firstRevision, audio: timeline.audio, settings: { ...timeline.settings, audio_mode: "preserve" },
          clips: [{ id: crypto.randomUUID(), scene_id: sceneId, asset_id: imported.asset_id,
            trim_in: 0, trim_out: duration, speed: 1, volume: 1, mute: false, transition: "inherit" }],
        }, "PATCH");
      }
    } catch (error) {
      throw new Error("Your footage is saved in its scene. The initial edit could not be prepared. " + (error as Error).message);
    }
  }
  return { projectId: project.id, sceneId };
}
