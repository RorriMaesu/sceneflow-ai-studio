import { useEffect, useRef, useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { request, useConnection } from "./api";
import type { Project, Job } from "./types";
import {HardwareCalibration, JobBudget} from "./hardware-panel";
import {activityJob,canStop,waitMessage,type ActivityJob,type ApprovalKind} from "./activity-task";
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
interface ActivityResult {
  items: ActivityJob[];
  next_cursor: string | null;
}
const pages: Record<string, string> = {
  image: "Image Studio", video: "Video Studio", plan: "AI Director", director: "AI Director",
  export: "Exports", transcribe: "Timeline", align: "Timeline", music: "Timeline", effects: "Timeline",
};
const finished = new Set(["completed", "cancelled", "superseded"]);
const pageSize = 30;

function TaskDetails({job, legacyJob, act}: {job: ActivityJob; legacyJob?: Job; act: any}) {
  const [opened, setOpened] = useState(false);
  const {url, token} = useConnection();
  const detail = useQuery({
    queryKey: ["activity-detail", url, token, job.id, job.status],
    queryFn: () => request<Job>(`/api/activity/jobs/${job.id}`),
    enabled: opened && !!token && !legacyJob,
  });
  const value = legacyJob ?? detail.data;
  return <details onToggle={e => setOpened(e.currentTarget.open)}>
    <summary>Task details</summary>
    {opened && <>
      {detail.isError && <p role="alert">Could not load these task details. <button className="button" onClick={() => detail.refetch()}>Try again</button></p>}
      {!value && !detail.isError && <p role="status">Loading task details.</p>}
      {value && <>
        {value.error && <p className="error-text">{value.error}</p>}
        <p>Task {job.id} · backend request {value.comfy_prompt_id || "not confirmed"}</p>
        <pre>{JSON.stringify(value.snapshot, null, 2)}</pre>
      </>}
      {job.status === "queued" && <button className="button" onClick={() => act(
        () => request(`/api/jobs/${job.id}/priority`, {priority: 80}), "Moved ahead of other waiting tasks.",
      )}>Move ahead of other waiting tasks</button>}
    </>}
  </details>;
}

export function ActivityPage({
  projects,
  legacyJobs,
  act,
  openProjectStep,
  goSetup,
  openProduction,
  openEpisode, focusedJobId, openActivity, openApproval,
}: {
  projects: Project[];
  legacyJobs?: Job[];
  act: any;
  openProjectStep: (id: string, page: string, sceneId?: string | null) => void;
  goSetup?: () => void;
  openProduction?: (id: string, assembly?: boolean) => void;
  openEpisode?: (productionId:string, episodeId:string) => void;
  focusedJobId?: string;
  openActivity: (jobId?:string) => void;
  openApproval: (projectId:string,sceneId:string|null,kind:ApprovalKind,assetId?:string|null) => void;
}) {
  const {url, token} = useConnection();
  const cache = useQueryClient();
  const [stopPending,setStopPending] = useState<string[]>([]);
  const [stopInfo,setStopInfo] = useState<{id:string;text:string}>();
  const [scope, setScope] = useState("all"),
    [showDone, setShowDone] = useState(false),
    [cursors, setCursors] = useState<string[]>([]),
    [reviewed, setReviewed] = useState<Record<string, boolean>>({});
  const before = cursors.at(-1);
  const history = useQuery({
    queryKey: ["activity", url, token, scope, showDone, before],
    queryFn: () => {
      const params = new URLSearchParams({include_finished: String(showDone), limit: String(pageSize)});
      if (scope !== "all") params.set("project_id", scope);
      if (before) params.set("before", before);
      return request<ActivityResult>("/api/activity?" + params);
    },
    enabled: !!token && !legacyJobs && !focusedJobId,
    refetchInterval: 7000,
  });
  const focus = useQuery({
    queryKey:["activity",url,token,"job",focusedJobId],
    queryFn:()=>request<ActivityJob>(`/api/activity/jobs/${focusedJobId}?summary=true`),
    enabled:!!focusedJobId && !!token && !legacyJobs,refetchInterval:5000,retry:false,
  });
  let shown = history.data?.items ?? [];
  let next = history.data?.next_cursor;
  if (legacyJobs) {
    const filtered = legacyJobs.filter(j => (scope === "all" || j.project_id === scope) && (showDone || !finished.has(j.status)));
    const start = before ? filtered.findIndex(j => j.id === before) + 1 : 0;
    shown = filtered.slice(start, start + pageSize).map(activityJob);
    next = filtered.length > start + pageSize ? shown[shown.length - 1].id : null;
  }
  if (focusedJobId) {
    const job = legacyJobs ? legacyJobs.find(j=>j.id===focusedJobId) : focus.data;
    shown = job ? [activityJob(job)] : [];
    next = null;
  }
  const focusedCard = useRef<HTMLElement>(null);
  const visibleFocus = focusedJobId && shown[0]?.id;
  useEffect(()=>{ if (visibleFocus) focusedCard.current?.focus(); },[visibleFocus]);
  async function stop(job: ActivityJob) {
    setStopPending(old=>[...old,job.id]);
    try {
      const result=await request<{detail?:string;stop_requested?:boolean}>(`/api/jobs/${job.id}/cancel`,{});
      const name=job.scene_title || job.title || kinds[job.kind] || "Studio task";
      setStopInfo({id:job.id,text:name+" · "+(result.stop_requested ? "Stop requested." : result.detail || "Stop requested.")});
      await cache.invalidateQueries({queryKey:["activity",url,token]});
    } finally {setStopPending(old=>old.filter(id=>id!==job.id));}
  }
  const nextCursor = next;
  return (
    <section>
      <h1>Activity</h1>
      <p>See what is working, waiting, or ready for your review.</p>
      {stopInfo && (!focusedJobId || focusedJobId===stopInfo.id) && <p role="status">{stopInfo.text}</p>}
      {focusedJobId ? <button className="button" onClick={()=>openActivity()}>Back to all activity</button> : <>
      {token && !legacyJobs && <HardwareCalibration openActivity={openActivity} goSetup={goSetup}/>}
      <div className="activity-filters">
        <label>
          Show activity for
          <select value={scope} onChange={(e) => {setScope(e.target.value); setCursors([]);}}>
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
            onChange={(e) => {setShowDone(e.target.checked); setCursors([]);}}
          />
          Include finished and stopped work
        </label>
      </div></>}
      {!token ? <p className="panel">Connect your studio to see its activity.</p> :
        focusedJobId ? !legacyJobs && focus.isLoading ? <p role="status">Loading this task.</p> :
          !shown.length && <p role="alert">This task could not be opened. {focus.error?.message} {!legacyJobs && <button className="button" onClick={()=>focus.refetch()}>Try again</button>}</p> :
        !legacyJobs && history.isError ? <p role="alert">Could not load activity. <button className="button" onClick={() => history.refetch()}>Try again</button></p> :
        !legacyJobs && history.isLoading ? <p role="status">Loading activity.</p> :
        !shown.length && <p className="panel">{showDone ? "No tasks on this page." : "Nothing is waiting or needs review here. Include finished work to see earlier tasks."}</p>}
      {shown.map((j) => (
        <article className="panel activity-card" key={j.id} tabIndex={focusedJobId ? -1 : undefined} ref={focusedJobId ? focusedCard : undefined}>
          <div>
            <strong>
              {kinds[j.kind] || "Studio task"} · {status[j.status] || j.status}
            </strong>
            <h3>
              {j.scene_title ||
                j.title ||
                projects.find((p) => p.id === j.project_id)?.title ||
                (j.setup_probe ? "Creation tool sample" : "Saved video")}
            </h3>
            <p>
              {j.setup_probe ? "Setup check: " : ["outline", "master_export"].includes(j.kind) ? "Production: " : "Video: "}
              {projects.find((p) => p.id === j.project_id)?.title ||
                (j.setup_probe ? "Voices, music or effects" : ["outline", "master_export"].includes(j.kind) ? j.title || "Archived production" : "Archived video")}
            </p>
          </div>
          {!["completed", "superseded", "cancelled"].includes(j.status) && (
            <p role={j.cancel_requested ? "status" : undefined}>
              {waitMessage(j) || (["speech","music","effects"].includes(j.kind) && !j.progress ? "Loading and creating sound. Other graphics tasks wait their turn." : `${Math.round(j.progress * 100)}% of the current stage`)}
            </p>
          )}
          <div className="button-row">
            {j.wait?.kind==="episode_paused" && openEpisode && <button className="button" onClick={()=>{if(j.wait?.kind==="episode_paused") openEpisode(j.wait.production_id,j.wait.episode_id);}}>Open paused episode</button>}
            {j.wait?.kind==="project_paused" && <button className="button" onClick={()=>act(async()=>{
              await request(`/api/projects/${j.project_id}/resume`,{});
              await cache.invalidateQueries({queryKey:["activity",url,token]});
            },"Project queue resumed.")}>Resume this project's queue</button>}
            {j.wait?.kind==="dependency" && j.wait.status && <button className="button" onClick={()=>{if(j.wait?.kind==="dependency") openActivity(j.wait.job_id);}}>Review the earlier task</button>}
            {j.approval_kind ? <button className="button primary" onClick={()=>openApproval(j.project_id,j.scene_id,j.approval_kind!,j.source_asset_id)}>
              {j.approval_kind==="photo" ? "Review the required starting photo" : "Review storyboard and prompt approval"}
            </button> : j.setup_probe ? <button className="button" onClick={goSetup}>Open tool setup</button> :
              ["outline", "master_export"].includes(j.kind) ? j.production_id && <button className="button"
                onClick={() => openProduction?.(j.production_id!, j.kind === "master_export")}>
                {j.kind === "master_export" ? "Open production assembly" : "Open production plan"}
              </button> :
              <button className="button" onClick={() => openProjectStep(j.project_id, pages[j.kind] || "Storyboard", j.scene_id)}>
                {j.kind === "image" ? "Open scene photos" : j.kind === "video" ? "Open scene clips" : j.kind === "export" ? "Open saved videos" : "Open video"}
              </button>}
            {["failed", "cancelled"].includes(j.status) && !j.error?.startsWith("Hardware memory exhausted") && (
              <button
                className="button"
                onClick={() =>
                  act(
                    () => j.setup_probe ? request(`/api/setup/packs/${j.pack_id}/sample`, {seconds: j.sample_seconds, vocal: j.sample_instrumental === false || j.sample_instrumental === 0}) : request(`/api/jobs/${j.id}/retry`, {}),
                    "A new attempt was requested.",
                  )
                }
              >
                Try again as a new version
              </button>
            )}
            {canStop(j) && <button className="button" disabled={!!j.cancel_requested || stopPending.includes(j.id)} onClick={()=>act(()=>stop(j),"")}>
              {j.cancel_requested || stopPending.includes(j.id) ? "Stopping…" : ["queued","awaiting_review"].includes(j.status) ? "Stop this waiting task" : "Stop this task"}
            </button>}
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
                className="button"
                disabled={!reviewed[j.id]}
                onClick={() =>
                  act(
                    () =>
                      request(`/api/jobs/${j.id}/retry`, {
                        confirm_uncertain: true,
                      }),
                    "A reviewed new attempt was requested.",
                  )
                }
              >
                Create a new reviewed attempt
              </button>
            </details>
          )}
          {!legacyJobs && <JobBudget job={j} act={act} openActivity={openActivity} focused={!!focusedJobId}/>}
          <TaskDetails job={j} legacyJob={legacyJobs ? j : undefined} act={act}/>
        </article>
      ))}
      {!focusedJobId && (cursors.length > 0 || next) && <nav className="button-row" aria-label="Activity pages">
        <button className="button" disabled={!cursors.length} onClick={() => setCursors(old => old.slice(0, -1))}>Previous</button>
        <span>Page {cursors.length + 1}</span>
        <button className="button" disabled={!nextCursor} onClick={() => {if (nextCursor) setCursors(old => [...old, nextCursor]);}}>Next</button>
      </nav>}
    </section>
  );
}
