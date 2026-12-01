import {useState} from "react";
import {useQuery, useQueryClient} from "@tanstack/react-query";
import {request, useConnection} from "./api";
import type {Job} from "./types";

type Check = {key: string; label: string; available: number | null; required: number; state: string; working_bytes?: number; reserve?: number};
type Measurement = {cache_state: string; started: number; finished?: number; gpu_used_peak: number; ram_used_peak: number; commit_used_peak: number;
  disks?: {available: number | null; minimum_free: number | null; roles: string[]}[]};
type Budget = {checks: Check[]; basis?: string; reason?: string; observed_at: number; measurement?: Measurement};
type Recovery = {incident_id?: string; held: boolean; lighter?: {label: string; candidate_id: string};
  original?: {label: string}; reason?: string; retry_job_id?: string};
const gib = (bytes: number | null) => bytes == null ? "Unavailable" : (bytes / 1024 ** 3).toFixed(2) + " GiB";

function Observations({value}: {value: Measurement}) {
  const elapsed = value.finished ? Math.max(0, Math.round(value.finished - value.started)) : undefined;
  const cache = value.cache_state === "warm_eligible" ? "Compatible cache retained" :
    value.cache_state === "unload_requested" ? "Model unload requested before start" :
    value.cache_state === "recovered" ? "Resumed observation" : value.cache_state === "cpu" ? "CPU export" : "Cache state unverified";
  return <div><p>{cache}{elapsed !== undefined ? ` · ${elapsed} seconds` : ""}</p>
    <p>Observed system peaks · GPU {gib(value.gpu_used_peak)} · RAM {gib(value.ram_used_peak)} · commit {gib(value.commit_used_peak)}. Other applications count toward these readings.</p>
    {value.disks?.map(d => <p key={d.roles.join("-")}>{d.roles.join(" / ")} volume · lowest observed free space {gib(d.minimum_free)}</p>)}
  </div>;
}

export function JobBudget({job, act}: {job: Job; act: (fn: () => Promise<unknown>, message: string) => unknown}) {
  const held = job.error?.startsWith("Waiting for memory review") || job.error?.startsWith("Hardware memory exhausted");
  const blocked = held || job.error?.startsWith("Waiting for resources");
  const [opened, setOpened] = useState(false);
  const {token, url} = useConnection();
  const cache = useQueryClient();
  const budget = useQuery({queryKey:["hardware-job",url,token,job.id], queryFn:()=>request<Budget>("/api/hardware/jobs/"+job.id),
    enabled:opened, refetchInterval:opened && ["queued","running","submitted","reconciling"].includes(job.status) ? 5000 : false});
  const recovery = useQuery({queryKey:["hardware-recovery",url,token,job.id], queryFn:()=>request<Recovery>(`/api/jobs/${job.id}/memory-recovery`),
    enabled:opened && !!held, refetchInterval: opened && held ? 8000 : false});
  const info = recovery.data;
  async function resolve(mode: "retry"|"resume") {
    if (!info?.incident_id) return;
    await request(`/api/jobs/${info.incident_id}/memory-recovery/${mode}`, mode === "retry" ? {candidate_id:info.lighter?.candidate_id} : {});
    await Promise.all([recovery.refetch(), cache.invalidateQueries({queryKey:["activity"]})]);
  }
  return <div>{blocked && <p role="status">{job.error}</p>}
    <details onToggle={e => setOpened(e.currentTarget.open)}>
      <summary>{held ? "Review memory recovery" : "View hardware budget"}</summary>
      {opened && <>
        {budget.isError && <p>The installed agent could not provide a hardware budget.</p>}
        {budget.isLoading && <p>Reading this computer’s available resources…</p>}
        {budget.data && <>
          <p>Latest check {new Date(budget.data.observed_at * 1000).toLocaleTimeString()}. A queued task checks again automatically.</p>
          {budget.data.checks.map((c,i) => <p key={c.key+i}><strong>{c.label}</strong> · {gib(c.available)} available · {gib(c.required)} required
            {c.state === "low" && c.available != null && <> · short by {gib(c.required-c.available)}</>}
            {!!c.working_bytes && <> · cold-run estimate {gib(c.working_bytes)} plus {gib(c.reserve ?? 0)} reserve</>}</p>)}
          <p>{budget.data.basis}</p>
          {budget.data.measurement && <Observations value={budget.data.measurement}/>}
        </>}
        {held && recovery.isError && <p role="alert">Recovery options could not be read. <button className="button" onClick={()=>recovery.refetch()}>Check again</button></p>}
        {info?.incident_id && <><p>{info.reason}</p><div className="button-row">
          {info.lighter && !info.retry_job_id && <button className="button" onClick={()=>act(()=>resolve("retry"),"A lighter version was queued.")}>Retry at {info.lighter.label}</button>}
          {info.held && <button className="button" onClick={()=>act(()=>resolve("resume"),"Matching queued renders can run again.")}>Release the hold on matching queued renders</button>}
        </div></>}
      </>}
    </details></div>;
}

type Calibration = {samples: {id: string; label: string; detail: string; unavailable?: string}[];
  runs: {id: string; sample: string; created: number; status?: string; job_error?: string; error?: string; measurement?: Measurement}[]};

export function HardwareCalibration() {
  const [open, setOpen] = useState(false);
  const [selected, select] = useState("still");
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState("");
  const [requestId, setRequestId] = useState(() => crypto.randomUUID());
  const {token,url}=useConnection();
  const cache = useQueryClient();
  const query=useQuery({queryKey:["hardware-calibration",url,token],queryFn:()=>request<Calibration>("/api/hardware/calibration"),
    enabled:open,refetchInterval:open ? 10000 : false});
  const option=query.data?.samples.find(s=>s.id===selected);
  async function run() {
    if (!option || option.unavailable || busy) return;
    setBusy(true); setMessage("");
    try {
      await request("/api/hardware/calibration",{request_id:requestId,sample:selected,confirmed:true});
      setMessage("Sample queued. Its measurements will appear below."); setRequestId(crypto.randomUUID());
      await Promise.all([query.refetch(),cache.invalidateQueries({queryKey:["activity"]})]);
    } catch (error) { setMessage(error instanceof Error ? error.message : "Calibration could not start."); }
    finally {setBusy(false);}
  }
  return <details className="panel" onToggle={e=>setOpen(e.currentTarget.open)}><summary>Calibrate this computer</summary>
    {open && <><p>Run one local sample in a separate calibration project. It uses the normal render queue and saves its output. Repeat a sample to compare observed timings when compatible weights remain available.</p>
      {query.isError && <p>The installed agent could not provide calibration. <button className="button" onClick={()=>query.refetch()}>Check again</button></p>}
      {query.data && <><label>Sample <select value={selected} onChange={e=>{select(e.target.value);setMessage("");setRequestId(crypto.randomUUID());}}>
        {query.data.samples.map(s=><option key={s.id} value={s.id}>{s.label}</option>)}</select></label>
        <p>{option?.detail} {option?.unavailable}</p>
        <button className="button" disabled={busy||!option||!!option.unavailable} onClick={run}>{busy?"Queuing sample…":"Run this sample"}</button>
        {query.data.runs.map(r=><details key={r.id}><summary>{query.data.samples.find(s=>s.id===r.sample)?.label} · {r.status || (r.error ? "Failed" : "Preparing")} · {new Date(r.created*1000).toLocaleString()}</summary>
          {(r.error || r.job_error) && <p>{r.error || r.job_error}</p>}{r.measurement && <Observations value={r.measurement}/>}</details>)}
      </>}
      {message && <p role="status">{message}</p>}
    </>}</details>;
}
