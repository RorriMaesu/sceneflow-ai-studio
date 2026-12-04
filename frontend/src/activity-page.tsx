import { useState } from "react";
import { request } from "./api";
import type { Project, Job } from "./types";
import { activityTarget, type ActivityTarget } from "./activity-target";
const status: Record<string, string> = {
  completed: "Done",
  failed: "Needs review",
  queued: "Waiting",
  running: "Working",
  submitted: "Creating",
  reconciling: "Checking the connection",
  awaiting_review: "Waiting for your review",
  cancelled: "Stopped",
  superseded: "Replaced by a newer request",
  needs_attention: "Needs recovery review",
};
const kinds: Record<string, string> = {
  image: "Photo creation",
  video: "Clip creation",
  plan: "Scene planning",
  director: "Director request",
  qa: "AI quality check",
  export: "Save video",
  speech: "Speech creation",
  music: "Music creation",
  effects: "Sound effect creation",
  outline: "Season or chapter planning",
  transcribe: "Caption creation",
  align: "Word timing",
  script: "Dialogue drafting",
  master_export: "Assemble production",
};
export function ActivityPage({
  projects,
  jobs,
  act,
  openTask,
}: {
  projects: Project[];
  jobs: Job[];
  act: any;
  openTask: (projectId: string, target: ActivityTarget) => void;
}) {
  const [scope, setScope] = useState("all"),
    [showDone, setShowDone] = useState(false),
    [reviewed, setReviewed] = useState<Record<string, boolean>>({});
  const scoped = jobs.filter((j) => scope === "all" || j.project_id === scope);
  const jobsById = new Map(jobs.map(job => [job.id, job]));
  const shown = scoped.filter(
    (j) =>
      showDone || !["completed", "cancelled", "superseded"].includes(j.status),
  );
  return (
    <section>
      <h1>Activity</h1>
      <p>See what is working, waiting, or ready for your review.</p>
      <div className="activity-filters">
        <label>
          Show activity for
          <select value={scope} onChange={(e) => setScope(e.target.value)}>
            <option value="all">All my productions</option>
            {projects.map((p) => (
              <option value={p.id} key={p.id}>
                {p.title}
              </option>
            ))}
          </select>
        </label>
        <label className="check-label">
          <input
            type="checkbox"
            checked={showDone}
            onChange={(e) => setShowDone(e.target.checked)}
          />
          Include finished and stopped work
        </label>
      </div>
      {!shown.length && (
        <p className="panel">
          {scoped.length
            ? "Nothing is waiting or running here. Turn on finished work to view the history."
            : "No work has been requested yet."}
        </p>
      )}
      {shown.map(j => {
        const target = activityTarget(j, projects);
        const productionTask = j.kind === "outline" || j.kind === "master_export";
        const ownerProject = projects.find(p => p.id === j.project_id);
        const isAutopilotProject = ownerProject?.mode === "automatic" && !j.snapshot.setup_probe && !productionTask;
        const projectTitle = ownerProject?.title;
        const dependency = j.status === "queued" && j.dependencies?.map(id => jobsById.get(id)).find(other => other && other.status !== "completed");
        const waiting = dependency ? `Waiting for ${kinds[dependency.kind]?.toLowerCase() || "a previous task"} (${status[dependency.status] || dependency.status}).` : "In the queue. Studio checks automatically for an available worker.";
        return (
        <article className="panel activity-card" key={j.id}>
          <div>
            <strong>
              {kinds[j.kind] || "Studio task"} · {status[j.status] || j.status}
            </strong>
            <h3>
              {j.snapshot.scene_title ||
                j.snapshot.title ||
                projectTitle ||
                (j.snapshot.setup_probe ? "Creation tool sample" : "Saved video")}
            </h3>
            <p>
              {j.snapshot.setup_probe ? "Setup check: " : productionTask ? "Production: " : "Video: "}
              {projectTitle ||
                (j.snapshot.setup_probe ? "Voices, music or effects" : productionTask ? j.snapshot.title : "Archived video")}
            </p>
          </div>
          {!["completed", "superseded", "cancelled"].includes(j.status) && (
            <p>
              {j.wait_reason || j.error || (j.status === "failed"
                ? "This task could not finish. Your earlier versions remain available."
                : j.status === "needs_attention"
                  ? "The original result is uncertain. Review it before starting another copy."
                  : j.status === "awaiting_review"
                    ? "Your review is needed before this task can continue."
                    : j.status === "queued"
                      ? waiting
                      : ["speech","music","effects"].includes(j.kind) && !j.progress ? "Loading and creating sound. This can take several minutes." : `${Math.round(j.progress * 100)}% of the current stage`)}
            </p>
          )}
          <div className="button-row">
            <button className="button" onClick={() => openTask(j.project_id, target)}>
              {target.label}
            </button>
            {["failed", "cancelled"].includes(j.status) && (
              <button
                className={isAutopilotProject ? "button primary" : "button"}
                onClick={() =>
                  act(
                    () =>
                      j.snapshot.setup_probe
                        ? request(`/api/setup/packs/${j.snapshot.pack_id}/sample`, { seconds: j.snapshot.inputs?.seconds, vocal: j.snapshot.inputs?.instrumental === false })
                        : request(`/api/jobs/${j.id}/retry`, isAutopilotProject ? { continue_autopilot: true } : {}),
                    isAutopilotProject
                      ? "Retrying task and resuming Autopilot."
                      : "A new attempt was requested.",
                  )
                }
              >
                {isAutopilotProject ? "Retry & continue Autopilot" : "Try again as a new version"}
              </button>
            )}
            {j.status === "queued" && (
              <button
                className="button"
                onClick={() =>
                  act(
                    () => request(`/api/jobs/${j.id}/cancel`, {}),
                    "This waiting task was stopped.",
                  )
                }
              >
                Stop this waiting task
              </button>
            )}
            {["submitted", "reconciling"].includes(j.status) &&
              ["image", "video", "speech", "music", "effects", "transcribe", "align", "export", "master_export"].includes(j.kind) && (
                <button
                  className="button"
                  onClick={() =>
                    act(
                      () => request(`/api/jobs/${j.id}/cancel`, {}),
                      "Requested a stop for this task only.",
                    )
                  }
                >
                  Stop this task
                </button>
              )}
          </div>
          {j.status === "needs_attention" && (
            <details>
              <summary>Review the original result before retrying</summary>
              <p>
                Check the original task and its output in your local tools. A
                new attempt can create another version.
              </p>
              <label className="check-label">
                <input
                  type="checkbox"
                  checked={!!reviewed[j.id]}
                  onChange={(e) =>
                    setReviewed({ ...reviewed, [j.id]: e.target.checked })
                  }
                />
                I checked the original result
              </label>
              <button
                className={isAutopilotProject ? "button primary" : "button"}
                disabled={!reviewed[j.id]}
                onClick={() =>
                  act(
                    () =>
                      request(`/api/jobs/${j.id}/retry`, {
                        confirm_uncertain: true,
                        ...(isAutopilotProject ? { continue_autopilot: true } : {}),
                      }),
                    isAutopilotProject
                      ? "Reviewed retry started and Autopilot resumed."
                      : "A reviewed new attempt was requested.",
                  )
                }
              >
                {isAutopilotProject ? "Retry & continue Autopilot" : "Create a new reviewed attempt"}
              </button>
            </details>
          )}
          <details>
            <summary>Task details</summary>
            {j.error && ["completed", "superseded", "cancelled"].includes(j.status) && <p>{j.error}</p>}
            <p>
              Task {j.id} · backend request{" "}
              {j.comfy_prompt_id || "not confirmed"}
            </p>
            <pre>{JSON.stringify(j.snapshot, null, 2)}</pre>
            {j.status === "queued" && (
              <button
                className="button"
                onClick={() =>
                  act(
                    () =>
                      request(`/api/jobs/${j.id}/priority`, { priority: 80 }),
                    "Moved ahead of other waiting tasks.",
                  )
                }
              >
                Move ahead of other waiting tasks
              </button>
            )}
          </details>
        </article>
        );
      })}
    </section>
  );
}
