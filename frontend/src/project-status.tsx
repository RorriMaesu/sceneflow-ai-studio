import { useState, type ReactNode } from "react";
import { CircleAlert, RefreshCw } from "lucide-react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { request } from "./api";
import { useExportDraft } from "./export-drafts";
import { neededScenes, nextStep } from "./flow";
import { autopilotStageSummary, hasCurrentExport, productionState, type ReadinessSummary } from "./production-state";
import type { Project, Job } from "./types";

const ACTION_PAGES: Record<string, string> = {
  setup: "Setup",
  models: "Model Library",
  settings: "Storyboard",
  director: "AI Director",
  storyboard: "Storyboard",
};

const ACTION_LABELS: Record<string, string> = {
  Setup: "Setup & downloads",
  "Model Library": "Model library",
  "AI Director": "AI Director",
  Storyboard: "Story",
};

export function ProjectStatus({
  project,
  jobs,
  act,
  preparing,
  page,
  go,
  busy,
  canPlan,
  openScene,
  exportPreview,
}: {
  project: Project;
  jobs: Job[];
  act: any;
  preparing?: boolean;
  page?: string;
  go?: (p: string) => void;
  busy?: boolean;
  canPlan?: boolean;
  openScene?: (sceneId: string, targetPage: string, assetId?: string) => void;
  exportPreview?: ReactNode;
}) {
  const cache = useQueryClient();
  const [more, setMore] = useState(false);
  const result = useQuery<any>({
    queryKey: ["performance", project.id],
    queryFn: () => request(`/api/projects/${project.id}/performance`),
    refetchInterval: 5000,
  });
  const isAutopilot = project.mode === "automatic";
  const scoped = jobs.filter((j) => j.project_id === project.id);
  const waiting = scoped.some((j) =>
    ["queued", "running", "submitted", "reconciling"].includes(j.status),
  );
  const reconcilingOrNeedsAttention = scoped.some(
    (j) =>
      j.status === "needs_attention" ||
      (j.status === "reconciling" && !!(j.error || "").trim()),
  );
  const next = nextStep(project, jobs, !!canPlan);
  const readiness = useQuery<ReadinessSummary>({
    queryKey: ["autopilot-readiness", project.id, project.revision, project.scenes.length],
    queryFn: () => request(`/api/projects/${project.id}/autopilot-readiness`),
    enabled:
      isAutopilot &&
      !preparing &&
      ((!waiting && next.actionKind === "start_autopilot") || reconcilingOrNeedsAttention),
    retry: false,
    refetchOnWindowFocus: false,
  });
  const blockingDraft = useExportDraft(project.id);
  const state = productionState(
    project,
    jobs,
    result.data?.production,
    result.data?.run,
    isAutopilot ? readiness.data : null,
    preparing,
    blockingDraft,
  );
  const stage = isAutopilot ? autopilotStageSummary(project, jobs) : null;
  const exportReady = isAutopilot && hasCurrentExport(project, scoped);
  const canResume =
    state.paused === true &&
    (state.autoRun || state.hasQueued || !!result.data?.run?.reason);
  const showButton =
    project.mode !== "manual" &&
    state.paused !== null &&
    (!state.paused || canResume);

  const kind =
    page === "Image Studio"
      ? "image"
      : page === "Video Studio"
        ? "video"
        : null;
  const needed = kind ? neededScenes(project, kind) : [];
  const assetName = kind === "image"
    ? (needed.length === 1 ? "photo" : "photos")
    : (needed.length === 1 ? "clip" : "clips");

  const startAutopilot = () =>
    act(async () => {
      const res = await request(`/api/projects/${project.id}/autopilot/start`, {
        auto_prepare: true,
      });
      await Promise.allSettled([
        cache.invalidateQueries({ queryKey: ["performance", project.id] }),
        cache.invalidateQueries({ queryKey: ["autopilot-readiness", project.id] }),
        cache.invalidateQueries({ queryKey: ["models"] }),
      ]);
      return res;
    }, "Autopilot started. Follow live progress here.");

  const restartComfy = (stepDown = false) =>
    act(async () => {
      const res = await request(`/api/projects/${project.id}/autopilot/restart-comfy`, { step_down: stepDown });
      await Promise.allSettled([
        cache.invalidateQueries({ queryKey: ["performance", project.id] }),
        cache.invalidateQueries({ queryKey: ["autopilot-readiness", project.id] }),
        cache.invalidateQueries({ queryKey: ["models"] }),
      ]);
      return res;
    }, stepDown ? "ComfyUI restarted with a lighter 512p preset and Autopilot resumed." : "ComfyUI restarted and Autopilot resumed.");

  const retryFailed = (stepDown = false) =>
    act(async () => {
      await request(`/api/projects/${project.id}/autopilot/retry-failed`, { step_down: stepDown });
      await Promise.allSettled([
        cache.invalidateQueries({ queryKey: ["performance", project.id] }),
        cache.invalidateQueries({ queryKey: ["autopilot-readiness", project.id] }),
      ]);
    }, stepDown ? "Retrying failed work at lighter 512p settings and resuming Autopilot." : "Retrying failed work and resuming Autopilot.");

  const freeStudioGpu = () =>
    act(async () => {
      const res = await request<{ freed_comfy?: boolean; resident_ollama?: string[]; gpu?: { free?: number } }>("/api/studio/free-gpu", {});
      await cache.invalidateQueries({ queryKey: ["autopilot-readiness", project.id] });
      return res;
    }, "Requested idle Studio GPU cache cleanup.");

  const canStepDown =
    Number(project.settings?.width || 640) > 512 ||
    Number(project.settings?.height || 352) > 448 ||
    Number(project.settings?.image_steps || 20) > 12;
  const waitingOnGpu =
    isAutopilot &&
    !state.active &&
    /gpu|vram|memory|ollama/i.test(state.detail || "");

  const startComfy = () =>
    act(async () => {
      const res = await request("/api/setup/comfy/start", {});
      if (res.state === "connected") {
        await request("/api/workflows/discover", {}).catch(() => {});
      }
      await readiness.refetch();
      await cache.invalidateQueries({ queryKey: ["models"] });
      return res;
    }, "ComfyUI launch requested. Workflows will refresh when connected.");

  const useRecommendedFolder = () =>
    act(async () => {
      await request("/api/setup/folders/recommended", {});
      await request("/api/setup/finish", { use_recommended: true });
      await readiness.refetch();
    }, "Recommended Studio folder configured.");

  const autoStartable =
    isAutopilot &&
    next.actionKind === "start_autopilot" &&
    readiness.data?.ready === false &&
    !!readiness.data?.comfy_can_start &&
    !!readiness.data?.blockers?.length &&
    readiness.data.blockers.every((b) => b.id === "engine" || b.id === "models");
  const readinessLoading =
    isAutopilot &&
    !state.active &&
    next.actionKind === "start_autopilot" &&
    (!!preparing || readiness.isLoading);
  const readinessBlocked =
    isAutopilot &&
    !state.active &&
    next.actionKind === "start_autopilot" &&
    !autoStartable &&
    (readinessLoading || readiness.data?.ready === false);
  const showStartAutopilot =
    isAutopilot &&
    !state.active &&
    !state.comfyCrashed &&
    !state.failedJob &&
    !state.qaIssue &&
    next.actionKind === "start_autopilot";
  const showReadinessDetails =
    showStartAutopilot &&
    !preparing &&
    !autoStartable &&
    (!!readiness.data?.blockers?.length ||
      !!readiness.data?.warnings?.length ||
      !!readiness.data?.storage_can_recommend ||
      readiness.isError);
  const compactReadiness = page && page !== "Storyboard" && page !== "AI Director";

  return (
    <section
      className={"project-status" + (isAutopilot ? " autopilot-status-card" : "")}
      aria-label="Work status"
    >
      <div>
        <div className="autopilot-status-head">
          <strong role="status">{state.label}</strong>
          {stage && <span className="autopilot-stage-pill">{stage.label}</span>}
        </div>
        <p>{state.detail}</p>
        {result.isError && (
          <p role="alert">
            Work status could not be refreshed. Reconnect before starting more
            work.
          </p>
        )}
      </div>
      <div className="button-row">
        {isAutopilot && state.comfyCrashed && (
          <>
            <button
              className="button primary"
              disabled={busy}
              onClick={() => restartComfy(false)}
            >
              Restart ComfyUI &amp; recover
            </button>
            {canStepDown && (
              <button
                className="button"
                disabled={busy}
                onClick={() => restartComfy(true)}
              >
                Restart lighter (512p)
              </button>
            )}
          </>
        )}
        {isAutopilot && !state.comfyCrashed && state.failedJob && (
          <>
            <button
              className="button primary"
              disabled={busy}
              onClick={() => retryFailed(false)}
            >
              Retry failed &amp; resume Autopilot
            </button>
            {canStepDown && (
              <button
                className="button"
                disabled={busy}
                onClick={() => retryFailed(true)}
              >
                Retry lighter (512p)
              </button>
            )}
          </>
        )}
        {waitingOnGpu && (
          <button
            className="button"
            disabled={busy}
            onClick={freeStudioGpu}
          >
            Free Studio GPU cache
          </button>
        )}
        {isAutopilot && state.qaIssue && openScene && !state.failedJob && (
          <button
            className="button primary"
            disabled={busy}
            onClick={() =>
              openScene(
                state.qaIssue!.scene.id,
                state.qaIssue!.asset.kind === "video" ? "Video Studio" : "Image Studio",
                state.qaIssue!.asset.id,
              )
            }
          >
            Review flagged result
          </button>
        )}
        {showStartAutopilot && (
          <button
            className="button primary"
            disabled={busy || readinessBlocked || !!preparing}
            onClick={startAutopilot}
          >
            {preparing
              ? "Preparing Autopilot…"
              : readinessLoading
                ? "Checking readiness…"
                : next.label}
          </button>
        )}
        {exportReady && go && (
          <button
            className={exportPreview ? "button" : "button primary"}
            disabled={busy}
            onClick={() => go("Exports")}
          >
            {exportPreview ? "All exports" : "Watch & export MP4"}
          </button>
        )}
        {isAutopilot && state.blockingDraft && go && (
          <button
            className="button primary"
            disabled={busy}
            onClick={() => go("Timeline")}
          >
            Open Edit to save or discard
          </button>
        )}
        {showButton && (
          <button
            className="button"
            disabled={state.paused === null || result.isError || busy}
            onClick={() =>
              act(
                async () => {
                  await request(
                    `/api/projects/${project.id}/${state.paused ? "resume" : "pause"}`,
                    {},
                  );
                  await cache.invalidateQueries({
                    queryKey: ["performance", project.id],
                  });
                },
                state.paused
                  ? isAutopilot
                    ? "Autopilot resumed."
                    : "Production resumed."
                  : "New automatic work paused. The current task can finish.",
              )
            }
          >
            {state.paused
              ? isAutopilot
                ? "Resume Autopilot"
                : "Resume production"
              : "Pause after current task"}
          </button>
        )}
        {isAutopilot && (
          <button
            type="button"
            className="button"
            aria-expanded={more}
            onClick={() => setMore(!more)}
          >
            More actions
          </button>
        )}
      </div>
      {isAutopilot && exportPreview}
      {showReadinessDetails && (
        compactReadiness && (readiness.data?.blockers?.length || readiness.isError) ? (
          <div className="autopilot-readiness" role="alert">
            <div className="autopilot-check blocked">
              <CircleAlert size={15} aria-hidden="true" />
              <div>
                <strong>Autopilot setup needed</strong>
                <p>{readiness.data?.blockers?.[0]?.detail || (readiness.error as Error | undefined)?.message}</p>
              </div>
              {go && (
                <button type="button" className="button" onClick={() => go("Storyboard")}>
                  Open Story setup
                </button>
              )}
            </div>
          </div>
        ) : !compactReadiness ? (
          <div className="autopilot-readiness" role={readinessBlocked || readiness.isError ? "alert" : "status"}>
            {readiness.isError && (
              <p><CircleAlert size={15} aria-hidden="true" /> Could not verify Autopilot readiness: {(readiness.error as Error).message}</p>
            )}
            {readiness.data?.blockers?.map((item) => (
              <div key={item.id} className="autopilot-check blocked">
                <CircleAlert size={15} aria-hidden="true" />
                <div>
                  <strong>{item.label}</strong>
                  <p>{item.detail}</p>
                </div>
                {item.action === "start_comfy" ? (
                  <button type="button" className="button primary" disabled={busy} onClick={startComfy}>
                    Start ComfyUI
                  </button>
                ) : item.action && go && ACTION_PAGES[item.action] && ACTION_PAGES[item.action] !== page ? (
                  <button type="button" className="button" onClick={() => go(ACTION_PAGES[item.action!])}>
                    {item.action === "setup" && (readiness.data?.models_download_bytes || 0) > 0
                      ? "Download needed models in Setup"
                      : `Open ${ACTION_LABELS[ACTION_PAGES[item.action]] || ACTION_PAGES[item.action]}`}
                  </button>
                ) : null}
              </div>
            ))}
            {readiness.data?.warnings?.map((item) => (
              <div key={item.id} className="autopilot-check warning">
                <CircleAlert size={15} aria-hidden="true" />
                <div>
                  <strong>{item.label}</strong>
                  <p>{item.detail}</p>
                </div>
              </div>
            ))}
            <div className="button-row">
              {readiness.data?.storage_can_recommend && (
                <button type="button" className="button" disabled={busy} onClick={useRecommendedFolder}>
                  Use recommended library folder
                </button>
              )}
              <button
                type="button"
                className="button"
                disabled={readiness.isFetching}
                onClick={() => void readiness.refetch()}
              >
                <RefreshCw size={14} /> {readiness.isFetching ? "Checking…" : "Check readiness again"}
              </button>
            </div>
          </div>
        ) : null
      )}
      {isAutopilot && more && (
        <div className="expert-actions">
          <p>
            Autopilot runs planning, stills, QA (if enabled), motion clips, timeline, and MP4 export automatically.
          </p>
          <button
            className="button"
            disabled={busy || readinessBlocked}
            onClick={startAutopilot}
          >
            Start / continue Autopilot
          </button>
          {!!kind && needed.length > 0 && !waiting && (
            <button
              className="button"
              disabled={busy}
              onClick={() =>
                act(
                  () =>
                    request(`/api/projects/${project.id}/produce`, {
                      scope: kind === "image" ? "missing_stills" : "missing_videos",
                      scene_ids: needed.map((s) => s.id),
                    }),
                  `Requested ${needed.length} ${kind === "image" ? "starting photos" : "clips"}.`,
                )
              }
            >
              Create {needed.length} {assetName} (this stage only)
            </button>
          )}
          {go && (
            <>
              <button className="button" onClick={() => go("AI Director")}>
                Ask the Director
              </button>
              <button className="button" onClick={() => go("Setup")}>
                Setup &amp; downloads
              </button>
              <button className="button" onClick={() => go("Model Library")}>
                Model library
              </button>
            </>
          )}
        </div>
      )}
    </section>
  );
}
