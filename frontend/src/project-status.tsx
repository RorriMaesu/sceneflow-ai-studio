import { useQuery, useQueryClient } from "@tanstack/react-query";
import { request } from "./api";
import { productionState } from "./production-state";
import type { Project, Job } from "./types";
export function ProjectStatus({
  project,
  jobs,
  act,
}: {
  project: Project;
  jobs: Job[];
  act: any;
}) {
  const cache = useQueryClient();
  const result = useQuery<any>({
    queryKey: ["performance", project.id],
    queryFn: () => request(`/api/projects/${project.id}/performance`),
    refetchInterval: 5000,
  });
  const state = productionState(
    project,
    jobs,
    result.data?.production,
    result.data?.run,
  );
  const canResume =
    state.paused === true &&
    (state.autoRun || state.hasQueued || !!result.data?.run?.reason);
  const showButton =
    project.mode !== "manual" &&
    state.paused !== null &&
    (!state.paused || canResume);
  return (
    <section className="project-status" aria-label="Work status">
      <div>
        <strong role="status">{state.label}</strong>
        <p>{state.detail}</p>
        {result.isError && (
          <p role="alert">
            Work status could not be refreshed. Reconnect before starting more
            work.
          </p>
        )}
      </div>
      {showButton && (
        <button
          className="button"
          disabled={state.paused === null || result.isError}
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
                ? project.mode === "automatic"
                  ? "Autopilot resumed."
                  : "Production resumed."
                : "New automatic work paused. The current task can finish.",
            )
          }
        >
          {state.paused
            ? project.mode === "automatic"
              ? "Resume Autopilot"
              : "Resume production"
            : "Pause after current task"}
        </button>
      )}
    </section>
  );
}
