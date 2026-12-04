import { useState } from "react";
import { ArrowRight, CircleAlert, Clapperboard, RefreshCw, Sparkles } from "lucide-react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useRecoverableDraft, DraftNotice } from "./recoverable-draft";
import { request } from "./api";
import { STEPS, nextStep, neededScenes } from "./flow";
import { TUTORIAL_PAGE } from "./tutorial-route";
import "./project-entry.css";
import type { Project, Job } from "./types";
export function ProjectSteps({
  project,
  page,
  go,
}: {
  project: Project;
  page: string;
  go: (p: string) => void;
}) {
  return (
    <nav className="project-steps" aria-label="Steps to finish your video">
      {STEPS.map(([id, label], index) => (
        <button
          key={id}
          className={
            page === id || (id === "Storyboard" && page === "AI Director")
              ? "current"
              : ""
          }
          aria-current={
            page === id || (id === "Storyboard" && page === "AI Director")
              ? "step"
              : undefined
          }
          onClick={() => go(id)}
        >
          <span>{index + 1}</span>
          {label}
        </button>
      ))}
      <span className="sr-only">Working on {project.title}</span>
    </nav>
  );
}
export function NextStep({
  project,
  jobs,
  page,
  go,
  act,
  busy,
  canPlan,
  addScene,
  openScene,
  preparing,
}: {
  project: Project;
  jobs: Job[];
  page: string;
  go: (p: string) => void;
  act: any;
  busy: boolean;
  canPlan: boolean;
  addScene: () => void;
  openScene?: (sceneId: string, targetPage: string, assetId?: string) => void;
  preparing?: boolean;
}) {
  const cache = useQueryClient();
  const isAutopilot = project.mode === "automatic";
  if (isAutopilot) return null;
  const proposals = useQuery<any>({
    queryKey: ["director", project.id],
    queryFn: () => request(`/api/projects/${project.id}/director`),
    enabled: !project.scenes.length && !isAutopilot,
    refetchInterval: 5000,
  });
  const pendingProposal = !isAutopilot && proposals.data?.proposals?.some(
    (p: any) => p.status === "pending" && p.base_revision === project.revision,
  );
  const next = pendingProposal
    ? {
        page: "AI Director",
        label: "Review your suggested scenes",
        detail:
          "Your Director prepared a proposal. Review and apply it before creating photos.",
      }
    : nextStep(project, jobs, canPlan);
  const [more, setMore] = useState(false);
  const kind =
    page === "Image Studio"
      ? "image"
      : page === "Video Studio"
        ? "video"
        : null;
  const needed = kind ? neededScenes(project, kind) : [];
  const waiting = jobs.some(
    (j) =>
      j.project_id === project.id &&
      ["queued", "running", "submitted", "reconciling"].includes(j.status),
  );
  const readiness = useQuery<{
    ready: boolean;
    comfy_can_start?: boolean;
    comfy_installation?: string | null;
    storage_can_recommend?: boolean;
    recommended_folder?: string | null;
    checks: { id: string; label: string; state: "ready" | "blocked" | "warning"; detail: string; action?: string }[];
    blockers: { id: string; label: string; state: string; detail: string; action?: string }[];
    warnings: { id: string; label: string; state: string; detail: string; action?: string }[];
  }>({
    queryKey: ["autopilot-readiness", project.id, project.revision, project.scenes.length],
    queryFn: () => request(`/api/projects/${project.id}/autopilot-readiness`),
    enabled: isAutopilot && !waiting && !preparing && next.actionKind === "start_autopilot",
    retry: false,
    refetchOnWindowFocus: false,
  });
  const showCreate = !isAutopilot && !!kind && needed.length > 0 && !waiting;
  const assetName = kind === "image"
    ? (needed.length === 1 ? "photo" : "photos")
    : (needed.length === 1 ? "clip" : "clips");
  const create = () =>
    act(
      () =>
        request(`/api/projects/${project.id}/produce`, {
          scope: kind === "image" ? "missing_stills" : "missing_videos",
          scene_ids: needed.map((s) => s.id),
        }),
      `Requested ${needed.length} ${kind === "image" ? "starting photos" : "clips"}. Follow progress in Activity.`,
    );
  const startAutopilot = () =>
    act(async () => {
      const res = await request(`/api/projects/${project.id}/autopilot/start`, {
        auto_prepare: true,
      });
      await cache.invalidateQueries({ queryKey: ["performance", project.id] });
      await cache.invalidateQueries({ queryKey: ["autopilot-readiness", project.id] });
      await cache.invalidateQueries({ queryKey: ["models"] });
      return res;
    }, "Autopilot started. Follow progress in Activity.");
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
  const runAll = () =>
    isAutopilot
      ? startAutopilot()
      : act(
          () =>
            request(`/api/projects/${project.id}/produce`, {
              scope: "all",
            }),
          "Production requested. Follow progress in Activity.",
        );
  const autoStartable =
    isAutopilot &&
    next.actionKind === "start_autopilot" &&
    readiness.data?.ready === false &&
    !!readiness.data?.comfy_can_start &&
    readiness.data.blockers.every((b) => b.id === "engine" || b.id === "models");
  const readinessLoading = isAutopilot && next.actionKind === "start_autopilot" && (!!preparing || readiness.isLoading);
  const readinessBlocked =
    isAutopilot &&
    next.actionKind === "start_autopilot" &&
    !autoStartable &&
    (readinessLoading || readiness.data?.ready === false);
  const actionTargetPage: Record<string, string> = {
    setup: "Setup",
    models: "Model Library",
    settings: "Storyboard",
    director: "AI Director",
    storyboard: "Storyboard",
  };
  const compactReadiness = page !== "Storyboard" && page !== "AI Director";
  return (
    <section className="next-step">
      <div>
        <strong>
          {showCreate
            ? `${needed.length} ${kind === "image" ? "starting " : ""}${assetName} to create`
            : next.label}
        </strong>
        <p>
          {showCreate
            ? "Create the missing media for these scenes."
            : preparing
              ? "Checking local models, storage, and starting background tools automatically."
              : autoStartable
                ? "ComfyUI is installed on this PC. Start Autopilot to launch ComfyUI and run through MP4 export automatically."
                : next.detail}
        </p>
      </div>
      {showCreate ? (
        <button
          className="button primary"
          disabled={busy}
          onClick={create}
        >
          Create {needed.length} {assetName}
        </button>
      ) : isAutopilot && next.actionKind === "start_autopilot" ? (
        <button
          className="button primary"
          disabled={busy || readinessBlocked || !!preparing}
          onClick={startAutopilot}
        >
          {preparing ? "Preparing Autopilot…" : readinessLoading ? "Checking readiness…" : next.label}
        </button>
      ) : (
        (next.page !== page || page === "Storyboard" || !!next.sceneId) && (
          <button
            className="button primary"
            disabled={busy}
            onClick={() => {
              if (next.actionKind === "add_scene" || next.label === "Add your first scene") {
                addScene();
              } else if (next.sceneId && openScene) {
                openScene(next.sceneId, next.page, next.assetId);
              } else {
                go(next.page === page ? "AI Director" : next.page);
              }
            }}
          >
            {next.label}
          </button>
        )
      )}
      <button
        className="button"
        aria-expanded={more}
        onClick={() => setMore(!more)}
      >
        More actions
      </button>
      {isAutopilot && !preparing && next.actionKind === "start_autopilot" && (readiness.data?.blockers?.length || readiness.data?.warnings?.length || (!compactReadiness && readiness.data?.storage_can_recommend) || readiness.isError) ? (
        compactReadiness ? (
          (readiness.data?.blockers?.length || readiness.isError) ? (
            <div className="autopilot-readiness" role={readinessBlocked || readiness.isError ? "alert" : "status"}>
              <div className="autopilot-check blocked">
                <CircleAlert size={15} aria-hidden="true" />
                <div>
                  <strong>{autoStartable ? "ComfyUI will start when you launch Autopilot" : "Autopilot setup needed"}</strong>
                  <p>{readiness.data?.blockers[0]?.detail || (readiness.error as Error | undefined)?.message}</p>
                </div>
                <button type="button" className="button" onClick={() => go("Storyboard")}>
                  Open Story setup
                </button>
              </div>
            </div>
          ) : null
        ) : (
          <div className="autopilot-readiness" role={readinessBlocked || readiness.isError ? "alert" : "status"}>
            {readiness.isError && (
              <p><CircleAlert size={15} aria-hidden="true" /> Could not verify Autopilot readiness: {(readiness.error as Error).message}</p>
            )}
            {readiness.data?.blockers.map((item) => (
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
                ) : item.action && actionTargetPage[item.action] && actionTargetPage[item.action] !== page ? (
                  <button type="button" className="button" onClick={() => go(actionTargetPage[item.action!])}>
                    Open {PAGE_NAMES_SHORT[actionTargetPage[item.action]] || actionTargetPage[item.action]}
                  </button>
                ) : null}
              </div>
            ))}
            {readiness.data?.warnings.map((item) => (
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
        )
      ) : null}
      {more && (
        <div className="expert-actions">
          <p>
            Project-wide production uses this video's saved settings and mode.
            {isAutopilot
              ? " Autopilot runs planning, stills, QA (if enabled), clips, timeline, and MP4 export."
              : " It may resume automatic work. Review your scenes first."}
          </p>
          <button
            className="button"
            disabled={busy || (isAutopilot ? readinessBlocked : !project.scenes.length)}
            onClick={runAll}
          >
            {isAutopilot ? "Start / continue Autopilot" : "Continue all unfinished scenes"}
          </button>
          {isAutopilot && !!kind && needed.length > 0 && !waiting && (
            <button className="button" disabled={busy} onClick={create}>
              Create {needed.length} {assetName} (this stage only)
            </button>
          )}
          <button className="button" onClick={() => go("AI Director")}>
            Ask the Director
          </button>
          <button className="button" onClick={() => go("Model Library")}>
            Advanced tools
          </button>
        </div>
      )}
    </section>
  );
}
const PAGE_NAMES_SHORT: Record<string, string> = {
  Setup: "Setup & downloads",
  "Model Library": "Model library",
  "AI Director": "AI Director",
  Storyboard: "Story",
};
export function StoryGuide({
  project,
  go,
  act,
}: {
  project: Project;
  go: (p: string) => void;
  act: any;
}) {
  const draft = useRecoverableDraft(
    "story." + project.id,
    { brief: project.brief },
    project.revision,
    (v) => typeof v?.brief === "string",
  );
  return (
    <div className="story-guide">
      <div>
        <details>
          <summary>Your story idea · edit</summary>
          <DraftNotice draft={draft} />
          <label>
            What happens in your video?
            <textarea
              rows={4}
              value={draft.value.brief}
              maxLength={30000}
              onChange={(e) => draft.setValue({ brief: e.target.value })}
            />
          </label>
          <p className="muted">
            This guides new Director requests. Existing scenes and their media
            stay as they are.
          </p>
          <button
            className="button"
            disabled={!draft.dirty || draft.conflict}
            onClick={() =>
              act(async () => {
                const p = await request(
                  `/api/projects/${project.id}`,
                  { revision: draft.revision, brief: draft.value.brief },
                  "PATCH",
                );
                draft.adopt({ brief: p.brief }, p.revision);
              }, "Story idea saved.")
            }
          >
            Save story idea
          </button>
        </details>
      </div>
      <button className="button" onClick={() => go("AI Director")}>
        Plan or refine with the Director
      </button>
    </div>
  );
}
export function HelpPage({ go, openShot }: { go: (page: string) => void; openShot: () => void }) {
  return (
    <section className="help-page studio-help">
      <header><h1>Help & tutorials</h1><p>Pick a lesson or find the next step for a project you already started.</p></header>
      <div className="help-lessons">
        <button type="button" className="help-lesson" onClick={() => go(TUTORIAL_PAGE)}>
          <Clapperboard className="lesson-icon" size={23} aria-hidden="true" />
          <strong>Edit a practice film</strong><span>Compare two takes, trim the ending and save your cut. Footage is included.</span>
          <b>Open interactive tutorial <ArrowRight size={15} aria-hidden="true" /></b>
        </button>
        <button type="button" className="help-lesson" onClick={openShot}>
          <Sparkles className="lesson-icon" size={23} aria-hidden="true" />
          <strong>Make your first AI shot</strong><span>Describe a subject, choose a camera angle and see what your PC needs to turn it into motion.</span>
          <b>Open shot guide <ArrowRight size={15} aria-hidden="true" /></b>
        </button>
      </div>
      <h2>Working in Studio</h2>
      <details><summary>How do I get from a story to a finished video?</summary>
        <ol>{[
          ["Story", "Write the idea and arrange your scenes."],
          ["Look & photos", "Choose a starting image for each scene."],
          ["Motion", "Animate a starting image and pick a take."],
          ["Edit", "Order the takes, trim them and add any sound."],
          ["Save video", "Create the finished MP4, then download it."],
        ].map(([name, detail]) => <li key={name}><strong>{name}</strong> <span>{detail}</span></li>)}</ol>
      </details>
      <details><summary>Why is my render waiting?</summary>
        <p>Open Activity and select the waiting task. It shows whether the next step needs your review, more computer memory or a running image engine. If production is paused, you can resume it from the project.</p>
        <button type="button" className="button" onClick={() => go("Generation Queue")}>Open Activity <ArrowRight size={15} /></button>
      </details>
      <details><summary>How do I reconnect this browser?</summary>
        <p>Open the SceneFlow shortcut on this PC, or double-click Open SceneFlow.cmd in the installation folder. The browser it opens connects to that Studio.</p>
        <p>For another browser on the same PC, choose Create a connection link in the connected browser’s Settings and paste the link into the other browser’s address bar.</p>
        <button type="button" className="button" onClick={() => go("Settings")}>Open connection settings <ArrowRight size={15} /></button>
      </details>
      <details><summary>Where are my files and drafts?</summary>
        <p>Open Setup & downloads to see each media folder. Studio stores projects on this computer. Edits marked as browser drafts stay in the browser where you made them until you save or discard them.</p>
        <button type="button" className="button" onClick={() => go("Setup")}>View folders <ArrowRight size={15} /></button>
      </details>
      <details><summary>Which production mode should I use?</summary>
        <p>Choose Assisted to review at checkpoints. Choose Manual to start each task yourself. Autopilot continues through the stages after you start production.</p>
      </details>
    </section>
  );
}
