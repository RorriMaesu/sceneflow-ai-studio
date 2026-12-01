import { useEffect, useRef, useState } from "react";
import type { ReactNode } from "react";
import { useQuery } from "@tanstack/react-query";
import { request, useConnection } from "./api";
import { clock, storyboardTiming } from "./episode-timing";
import type { ScratchLine } from "./episode-timing";
import { TimelinePreview } from "./timeline-preview";
import type { Asset, Project } from "./types";

function ScratchAudio({ id, offset, playing, onError }: {id: string; offset: number; playing: boolean; onError: () => void}) {
  const audio = useRef<HTMLAudioElement>(null);
  const connection = useConnection();
  const ticket = useQuery<{url: string}>({
    queryKey: ["preview-media", id, connection.token], queryFn: () => request(`/api/assets/${id}/ticket`, {}),
    staleTime: 15 * 60 * 1000,
  });
  const [loaded, setLoaded] = useState(false);
  const onFailure = useRef(onError);
  onFailure.current = onError;
  useEffect(() => { if (ticket.error) onFailure.current(); }, [ticket.error]);
  useEffect(() => {
    const el = audio.current;
    if (el && loaded && Math.abs(el.currentTime - offset) > .25) el.currentTime = offset;
  }, [offset, loaded]);
  useEffect(() => {
    const el = audio.current;
    if (!el || !loaded) return;
    if (playing) void el.play().catch(() => onFailure.current());
    else el.pause();
  }, [loaded, playing]);
  return <audio ref={audio} src={ticket.data ? connection.url + ticket.data.url : undefined}
    preload="metadata" onLoadedMetadata={() => setLoaded(true)} onError={onError} />;
}

export function EpisodePreview({ projectId, renderMedia }: {projectId: string; renderMedia: (asset: Asset) => ReactNode}) {
  const token = useConnection(s=>s.token);
  const project = useQuery<Project>({queryKey:["project", projectId, token], queryFn:()=>request("/api/projects/"+projectId)});
  const sound = useQuery<{lines: ScratchLine[]}>({queryKey:["episode-preview-lines", projectId], queryFn:()=>request(`/api/projects/${projectId}/sound`)});
  const assets = useQuery<Asset[]>({queryKey:["sound-assets", projectId], queryFn:()=>request(`/api/assets?project_id=${projectId}`)});
  const [time, setTime] = useState(0), [playing, setPlaying] = useState(false), [error, setError] = useState("");
  const [showEdit, setShowEdit] = useState(false);
  const timeRef = useRef(0);
  const timing = project.data && storyboardTiming(project.data, sound.data?.lines || [], assets.data || []);
  const duration = timing?.duration || 0;
  function seek(next: number) {
    timeRef.current = next;
    setTime(next);
  }
  useEffect(() => {
    if (!playing) return;
    let last = performance.now();
    const timer = window.setInterval(() => {
      const now = performance.now();
      const next = Math.min(duration, timeRef.current + (now - last)/1000);
      last = now;
      seek(next);
      if (next >= duration) setPlaying(false);
    }, 90);
    return () => window.clearInterval(timer);
  }, [playing, duration]);
  if (project.isError || sound.isError || assets.isError)
    return <p role="alert">Could not load the sequence preview. {(project.error || sound.error || assets.error)?.message}</p>;
  if (!timing || !project.data || sound.isPending || assets.isPending) return <p role="status">Loading the sequence storyboard…</p>;
  const shot = timing.shots.find(s=>time < s.end) || timing.shots.at(-1);
  const audioFailed = () => { setPlaying(false); setError("The scratch recording could not play. Check its source in the sequence editor."); };
  return <section className="episode-preview" aria-label="Sequence preview">
    <h3>Storyboard &amp; scratch narration</h3>
    {duration > 0 ? <>
      <div className="episode-frame">{shot?.image && renderMedia(shot.image)}
        <strong>{shot?.scene.title || "Narration"}</strong>
        {shot && <p>{shot.scene.body.summary || shot.scene.body.image_prompt || "No shot description yet."}</p>}
      </div>
      {timing.cues.filter(cue=>cue.start <= time && time < cue.end).map(cue=><div key={cue.id}>
        <p>{cue.text}</p><ScratchAudio id={cue.assetId} offset={time-cue.start} playing={playing} onError={audioFailed} />
      </div>)}
      <div className="button-row">
        <button className="button" onClick={()=>{if (time >= duration) seek(0); setError(""); setPlaying(!playing);}}>{playing ? "Pause storyboard" : "Play storyboard"}</button>
        <span>{clock(time)} / {clock(duration)}</span>
      </div>
      <label>Storyboard position<input type="range" min={0} max={duration} step={.05} value={Math.min(time,duration)} onChange={e=>seek(Number(e.target.value))} /></label>
      <p>{timing.shots.length} planned shots · {timing.cues.length} recorded lines. Shot timing comes from the scene plan. Sound plays at its measured length.</p>
      {timing.missingShots>0 && <p role="status">{timing.missingShots} dialogue {timing.missingShots===1?"line needs":"lines need"} an active shot. Update dialogue placement in Voices, music &amp; sound.</p>}
      {error && <p role="alert">{error}</p>}
    </> : <p>Add a scene or record a script line in this sequence to preview it here.</p>}
    {project.data.timeline?.clips?.length > 0 && <details onToggle={e=>{setPlaying(false); setShowEdit(e.currentTarget.open);}}><summary>Preview the saved edit</summary>
      {showEdit && <TimelinePreview value={project.data.timeline} stillIds={new Set(project.data.scenes.flatMap(s=>s.assets.filter(a=>a.kind==="image").map(a=>a.id)))}/>}
    </details>}
  </section>;
}

