import { useEffect, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { request } from "./api";
import { downloadVideo } from "./download-video";
import { readDraft, changed } from "./draft-store";
import type { Project, Job, Asset } from "./types";

const activeStatuses = ["queued", "running", "submitted", "reconciling"];
type SavedVideo = Asset & { file_status?: "available" | "missing" | "unavailable"; can_recreate?: boolean };

export function SaveVideoPage({
  project,
  jobs,
  act,
  go,
  renderMedia,
  busy = false,
}: {
  project: Project;
  jobs: Job[];
  act: any;
  go: (p: string, sceneId?: string) => void;
  renderMedia: (a: Asset) => React.ReactNode;
  busy?: boolean;
}) {
  const [page, setPage] = useState(1),
    [requested, setRequested] = useState(""),
    [submitting, setSubmitting] = useState(false);
  const history = useQuery<any>({
    queryKey: ["exports", project.id, page],
    queryFn: () => request(`/api/projects/${project.id}/exports?page=${page}`),
    refetchInterval: 4000,
  });
  const hasDraft = () => {
    try {
      const d = readDraft<any>(
        localStorage,
        "timeline." + project.id,
        (v) => Array.isArray(v?.clips) && !!v?.settings,
      );
      const c=readDraft<any>(localStorage,'captions.'+project.id,v=>Array.isArray(v?.items));
      return !!d && changed(d.value, d.baseline) || !!c && changed(c.value,c.baseline);
    } catch {
      return false;
    }
  };
  const [draft, setDraft] = useState(hasDraft);
  useEffect(() => {
    const refresh = () => setDraft(hasDraft());
    window.addEventListener("storage", refresh);
    window.addEventListener("sceneflow-draft-changed", refresh);
    return () => {
      window.removeEventListener("storage", refresh);
      window.removeEventListener("sceneflow-draft-changed", refresh);
    };
  }, [project.id]);
  const exports = jobs.filter(
    (j) => j.project_id === project.id && j.kind === "export",
  );
  const outsideSummary = !!requested && !exports.some((j) => j.id === requested);
  const tracked = useQuery<Job>({
    queryKey: ["export-job", requested],
    queryFn: () => request(`/api/activity/jobs/${requested}`),
    enabled: outsideSummary,
    refetchInterval: 4000,
  });
  const active = exports.find((j) => activeStatuses.includes(j.status)) || (
    outsideSummary && tracked.data && activeStatuses.includes(tracked.data.status) ? tracked.data : undefined
  );
  const waiting = outsideSummary && tracked.isPending && !tracked.isError;
  useEffect(() => {
    if (requested && (!outsideSummary || tracked.isError ||
      (tracked.data && !activeStatuses.includes(tracked.data.status)))) {
      setRequested("");
    }
  }, [requested, outsideSummary, tracked.data, tracked.isError]);
  const partial = !!project.timeline?.settings?.partial;
  const included = project.scenes.filter((scene) => !scene.body.disabled);
  const cutClips: {scene_id:string; asset_id:string}[] = project.timeline?.clips || [];
  const omitted = included.filter(scene => !cutClips.some(c => c.scene_id === scene.id));
  const changedTakes = included.filter(scene => scene.selected_video_id &&
    cutClips.some(c => c.scene_id === scene.id && c.asset_id !== scene.selected_video_id));
  const excluded = project.scenes.filter(scene => scene.body.disabled && cutClips.some(c => c.scene_id === scene.id));
  const differs = !!(omitted.length || changedTakes.length || excluded.length);
  const canSave =
    !!project.timeline?.clips?.length &&
    !draft &&
    !active &&
    !waiting &&
    !submitting &&
    !busy;
  return (
    <section className="save-video-page">
      <div className="section-heading">
        <div>
          <h2>{partial ? "Save a partial preview" : "Save your finished video"}</h2>
          <p>
            Your saved edit becomes a video file on this computer. Download a
            copy when it is ready.
          </p>
        </div>
      </div>
      {draft ? (
        <div className="draft-warning panel">
          <p>
            Your edit has a protected draft that has not been applied yet. Save
            or discard it in Edit before creating the finished video.
          </p>
          <button className="button primary" onClick={() => go("Timeline")}>
            Return to my edit
          </button>
        </div>
      ) : !project.timeline?.clips?.length ? (
        <div className="panel">
          <p>Arrange your chosen clips before saving a video.</p>
          <button className="button primary" onClick={() => go("Timeline")}>
            Arrange my clips
          </button>
        </div>
      ) : (
        <div className="save-summary">
          {(partial || differs) && (
            <div className="draft-warning">
              <strong>{partial ? `Partial preview · ${included.length - omitted.length} of ${included.length} included scenes` : "Your saved cut differs from the storyboard"}</strong>
              {omitted.length > 0 && <>
                <p>This cut leaves out {omitted.map(s => s.title).join(", ")}.</p>
                {omitted.filter(s => !s.selected_video_id).map(s =>
                  <button key={s.id} className="button" onClick={() => go("Video Studio", s.id)}>Choose a clip for {s.title}</button>)}
              </>}
              {changedTakes.length > 0 && <p>The saved take differs from the storyboard selection for {changedTakes.map(s => s.title).join(", ")}.</p>}
              {excluded.length > 0 && <p>The cut still includes these disabled scenes — {excluded.map(s => s.title).join(", ")}.</p>}
              <button className="button" onClick={() => go("Timeline")}>Review saved edit</button>
            </div>
          )}
          <p>
            <strong>Saved edit {project.timeline.revision}</strong> ·{" "}
            {project.timeline.clips.length} clips ·{" "}
            {project.timeline.settings.width} ×{" "}
            {project.timeline.settings.height}
            <br />
            {project.timeline.settings.audio_mode === "silent"
              ? "No sound in this saved edit. Add music or voice in Edit if you want it."
              : "Sound is included according to your saved edit."}
          </p>
          <button
            className="button primary"
            disabled={!canSave}
            onClick={() =>
              act(async () => {
                setSubmitting(true);
                try {
                  const r = await request(
                    `/api/projects/${project.id}/export`,
                    history.data?.caption_revision == null ? {} : { revision: project.timeline.revision },
                  );
                  if (activeStatuses.includes(r.status)) setRequested(r.job_id);
                  setPage(1);
                  history.refetch();
                } finally {
                  setSubmitting(false);
                }
              }, partial ? "Partial preview requested. Check your saved versions below." : "Finished video requested. Check your saved versions below.")
            }
          >
            {active || waiting || submitting
              ? "Creating your video…"
              : partial ? "Create partial preview" : differs ? "Export this saved cut" : "Create finished video"}
          </button>
        </div>
      )}
      {active && (
        <p role="status">
          {active.status === "queued"
            ? "Your video is waiting for its turn."
            : "Creating the finished file…"}{" "}
          You can leave this page; work continues locally.
        </p>
      )}
      {history.isError && (
        <p role="alert">
          Saved videos could not be refreshed. Check your local connection and
          try again.
        </p>
      )}
      <h3 className="saved-versions-title">Your saved video versions</h3>
      {history.isLoading ? (
        <p>Loading saved videos…</p>
      ) : history.data?.items?.length ? (
        <div className="export-grid">
          {history.data.items.map((a: SavedVideo) => (
            <article className="export-card" key={a.id}>
              {(!a.file_status || a.file_status === "available") && renderMedia(a)}
              <h3>
                {a.metadata.is_editing_preview
                  ? "Editing preview"
                  : a.metadata.partial
                    ? "Partial preview"
                    : "Saved video"}
              </h3>
              <p>
                {a.metadata.timeline_revision !== project.timeline.revision
                  ? "Earlier saved edit"
                  : history.data.caption_revision == null
                    ? "Saved edit matches · caption status unavailable"
                    : (a.metadata.caption_revision ?? 0) !== history.data.caption_revision
                    ? "Earlier captions · export again for your saved caption settings"
                    : "Current saved edit"}{" "}
                · {Number(a.metadata.duration || 0).toFixed(1)} seconds
              </p>
              <p>
                {new Date(a.created * 1000).toLocaleString()} ·{" "}
                {a.metadata.width} × {a.metadata.height}
              </p>
              {a.file_status === "unavailable" ? <p>Reconnect the drive containing this version to play or download it.</p>
                : a.file_status === "missing" ? <div>
                  <p>The MP4 is missing from its saved folder.{a.can_recreate ? " Re-create this version from its original edit and sources." : " Its original render instructions are unavailable."}</p>
                  {a.can_recreate && <button className="button" disabled={!!active || busy || waiting} onClick={() =>
                    act(async () => {
                      const result = await request(`/api/assets/${a.id}/recreate`, {});
                      if (result.asset_id) await downloadVideo(result.asset_id);
                      else if (activeStatuses.includes(result.status)) setRequested(result.job_id);
                      setPage(1);
                      history.refetch();
                    }, "Checked the saved version. An available copy will download, or the re-created file will appear here.")
                  }>Re-create this MP4</button>}
                </div> : <div className="button-row">
                <button
                  className="button primary"
                  onClick={() =>
                    act(() => downloadVideo(a.id), "Download requested.")
                  }
                >
                  Download MP4
                </button>
                <button
                  className="button"
                  onClick={() =>
                    act(
                      () => request(`/api/assets/${a.id}/reveal`, {}),
                      "Opened the saved video in its folder.",
                    )
                  }
                >
                  Show in folder
                </button>
              </div>}
              <details>
                <summary>How this version was made</summary>
                <p>
                  Saved edit {a.metadata.timeline_revision} · {a.metadata.codec}{" "}
                  · {a.metadata.fps} fps. Export size is separate from the
                  original generation size.
                </p>
              </details>
            </article>
          ))}
        </div>
      ) : (
        <p>No saved video yet. Your first finished file will appear here.</p>
      )}
      <div className="button-row history-pager">
        <button
          className="button"
          disabled={page === 1}
          onClick={() => setPage(page - 1)}
        >
          Newer versions
        </button>
        <span>
          Page {page} · {history.data?.total || 0} saved videos
        </span>
        <button
          className="button"
          disabled={!history.data?.has_more}
          onClick={() => setPage(page + 1)}
        >
          Earlier versions
        </button>
      </div>
    </section>
  );
}
