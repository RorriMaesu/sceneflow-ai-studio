import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { request, useConnection } from "./api";
import { requestSavedExport, saveAndExport, useExportDraft } from "./export-drafts";
import type { Project, Job, Asset } from "./types";

const EXPORT_PRESETS = [
  { id: "hd16x9", label: "HD 16:9 (YouTube · 1920×1080)", width: 1920, height: 1080, fit: "pad" },
  { id: "shorts9x16", label: "Vertical 9:16 (Shorts/TikTok · crop)", width: 1080, height: 1920, fit: "crop" },
  { id: "square1x1", label: "Square 1:1 (Social · crop)", width: 1080, height: 1080, fit: "crop" },
] as const;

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
  go: (p: string) => void;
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
  const captionsQuery = useQuery<any>({
    queryKey: ["captions", project.id],
    queryFn: () => request(`/api/projects/${project.id}/captions`),
    staleTime: 10000,
  });
  const draft = useExportDraft(project.id);
  const exports = jobs.filter(
    (j) => j.project_id === project.id && j.kind === "export" && !j.snapshot?.is_editing_preview,
  );
  const active = exports.find((j) =>
    ["queued", "running", "submitted", "reconciling"].includes(j.status),
  );
  const waiting = requested && !exports.some((j) => j.id === requested);
  const canSave =
    !!project.timeline?.clips?.length &&
    !draft &&
    !active &&
    !waiting &&
    !submitting &&
    !busy;
  const exportWithPreset = (preset: typeof EXPORT_PRESETS[number]) =>
    act(async () => {
      setSubmitting(true);
      try {
        if (draft) await saveAndExport(project.id);
        const tl = project.timeline;
        await request(`/api/projects/${project.id}/timeline`, {
          revision: tl.revision,
          clips: tl.clips,
          audio: tl.audio || [],
          settings: { ...tl.settings, width: preset.width, height: preset.height, fit: preset.fit },
        }, "PATCH");
        const r = await request<{ job_id: string }>(`/api/projects/${project.id}/export`, {});
        setRequested(r.job_id);
        history.refetch();
      } finally {
        setSubmitting(false);
      }
    }, `${preset.label} export requested.`);
  return (
    <section className="save-video-page">
      <div className="section-heading">
        <div>
          <h2>Save your finished video</h2>
          <p>
            Your saved edit becomes a video file on this computer. Download a
            copy when it is ready.
          </p>
        </div>
      </div>
      {draft ? (
        <div className="draft-warning panel">
          <p>
            You have unsaved {draft === "captions" ? "caption" : "timeline"} changes in Edit. Save them now to export directly, or open Edit to inspect them first.
          </p>
          <div className="button-row">
            <button
              className="button primary"
              disabled={busy || submitting}
              onClick={() =>
                act(async () => {
                  setSubmitting(true);
                  try {
                    const r = await saveAndExport(project.id);
                    setRequested(r.job_id);
                    history.refetch();
                  } finally {
                    setSubmitting(false);
                  }
                }, "Edits saved and finished video export requested.")
              }
            >
              {submitting ? "Saving & exporting…" : "Save edits & export MP4"}
            </button>
            <button className="button" onClick={() => go("Timeline")}>
              Return to my edit
            </button>
          </div>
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
          <div className="button-row">
            <button
              className="button primary"
              disabled={!canSave}
              onClick={() =>
                act(async () => {
                  setSubmitting(true);
                  try {
                    const r = await requestSavedExport(project.id);
                    setRequested(r.job_id);
                    history.refetch();
                  } finally {
                    setSubmitting(false);
                  }
                }, "Finished video requested. It will appear below when ready.")
              }
            >
              {active || waiting || submitting
                ? "Creating your video…"
                : "Create finished video"}
            </button>
            {!!captionsQuery.data?.items?.length && (
              <button
                type="button"
                className="button"
                disabled={busy}
                onClick={() =>
                  act(async () => {
                    const value = await request<{ text: string; filename: string }>(`/api/projects/${project.id}/captions/text?format=srt`);
                    const url = URL.createObjectURL(new Blob([value.text], { type: "text/plain;charset=utf-8" }));
                    const a = document.createElement("a");
                    a.href = url;
                    a.download = value.filename;
                    a.click();
                    setTimeout(() => URL.revokeObjectURL(url), 1000);
                  }, "Subtitle file (.srt) downloaded.")
                }
              >
                Download SRT subtitles
              </button>
            )}
          </div>
          {!active && !waiting && !submitting && (
            <div className="button-row">
              {EXPORT_PRESETS.map((preset) => (
                <button
                  key={preset.id}
                  type="button"
                  className="button"
                  disabled={!canSave}
                  onClick={() => exportWithPreset(preset)}
                >
                  {preset.label}
                </button>
              ))}
            </div>
          )}
        </div>
      )}
      {jobs.some(j=>j.project_id===project.id && j.kind==="export" && j.snapshot?.is_editing_preview && ["queued","running","submitted","reconciling"].includes(j.status)) && <p role="status">An editing preview is in progress. {active||waiting?"Your finished video has also been requested.":"Choose Create finished video to queue a final MP4."}</p>}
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
          {history.data.items.map((a: Asset & { current_edit?: boolean }) => (
            <article className="export-card" key={a.id}>
              {renderMedia(a)}
              <h3>
                {a.metadata.is_editing_preview
                  ? "Editing preview"
                  : a.metadata.partial
                    ? "Partial preview"
                    : "Saved video"}
              </h3>
              <p>
                {a.current_edit === undefined ? `Saved edit ${a.metadata.timeline_revision}`
                  : a.current_edit && a.metadata.timeline_revision === project.timeline.revision
                  ? "Current saved edit"
                  : "Earlier saved edit"}{" "}
                · {Number(a.metadata.duration || 0).toFixed(1)} seconds
              </p>
              <p>
                {new Date(a.created * 1000).toLocaleString()} ·{" "}
                {a.metadata.width} × {a.metadata.height}
              </p>
              <div className="button-row">
                <button
                  className="button primary"
                  onClick={() =>
                    act(async () => {
                      const r = await request(
                        `/api/assets/${a.id}/download-ticket`,
                        {},
                      );
                      const link = document.createElement("a");
                      link.href = useConnection.getState().url + r.url;
                      link.referrerPolicy = "no-referrer";
                      document.body.append(link);
                      link.click();
                      link.remove();
                    }, "Download requested.")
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
              </div>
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
