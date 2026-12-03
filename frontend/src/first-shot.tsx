import { useEffect, useRef, useState } from "react";
import type { ComponentProps, ReactNode } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { ArrowLeft, ArrowRight, Check, CheckCircle2, Circle, CircleAlert, Clock3, Cpu, Download, Film, Folder, LoaderCircle, RefreshCw, Undo2, WandSparkles } from "lucide-react";
import { request, useConnection } from "./api";
import { ComfySetup } from "./comfy-setup";
import { ShotWorkshop } from "./shot-workshop";
import { canSetAside, editShotDraft, newShotDraft, readShotDraft, saveShotDraft, shotSteps, visibleRun } from "./first-shot-state";
import type { ShotRun, ShotStage } from "./first-shot-state";
import "./first-shot.css";

interface ShotCheck {
  ready: boolean;
  checks: { id: string; label: string; state: "ready" | "blocked" | "info"; detail: string }[];
  gpu: { name: string; total_bytes: number } | null;
  storage_path: string | null;
  preset: { width: number; height: number; fps: number; frames: number; seconds: number; image_model: string; video_model: string };
  suggested_prompt: string;
  active: ShotRun | null;
  comfy?: ComponentProps<typeof ComfySetup>["initial"];
  download_bytes: number | null;
}
interface Props {
  initialProjectId?: string;
  workspace: string;
  connected: boolean;
  onConnect: () => void;
  onHome: () => void;
  onSetup: () => void;
  onTutorial: () => void;
  onEdit: (id: string) => void;
  media: (id: string, kind: "image" | "video", label: string) => ReactNode;
}
const titles: Record<ShotStage, string> = {
  queued: "Your shot is queued", image: "Creating the starting image", video: "Animating the shot",
  export: "Saving the MP4", complete: "Your shot is ready", paused: "Your shot is paused", attention: "Your shot needs attention",
};

export function FirstShot({ initialProjectId, workspace, connected, onConnect, onHome, onSetup, onTutorial, onEdit, media }: Props) {
  const agent = useConnection();
  const cache = useQueryClient();
  const [draft, setDraft] = useState(() => readShotDraft(workspace));
  const practiceKey = "practice:" + agent.url;
  const [practicePrompt, setPracticePrompt] = useState(() => connected ? readShotDraft(practiceKey).prompt : null);
  const [followed, setFollowed] = useState(initialProjectId || "");
  const [pending, setPending] = useState(false);
  const [error, setError] = useState("");
  const [showChecks, setShowChecks] = useState(false);
  const [showEngineSetup, setShowEngineSetup] = useState(false);
  const [beforeWorkshop, setBeforeWorkshop] = useState<string | null>(null);
  const promptField = useRef<HTMLTextAreaElement>(null);
  const locked = useRef(false);
  const scope = [agent.url, workspace];
  const check = useQuery({
    queryKey: ["first-shot-check", ...scope],
    enabled: connected,
    queryFn: () => request<ShotCheck>("/api/first-shot/check"),
    retry: false,
    refetchOnWindowFocus: false,
  });
  const inspection = check.data;
  const latest = connected ? inspection?.active : null;
  const projectId = connected ? followed || visibleRun(latest, draft.dismissedProject) : "";
  const runKey = (id: string) => ["first-shot-run", ...scope, id];
  const status = useQuery({
    queryKey: runKey(projectId),
    queryFn: () => request<ShotRun>("/api/first-shot/" + projectId),
    enabled: !!projectId,
    initialData: projectId && latest?.project_id === projectId ? latest : undefined,
    refetchInterval: q => q.state.data?.stage === "complete" ? false : 3000,
    refetchIntervalInBackground: false,
    retry: false,
  });
  const run = status.data;
  const prompt = draft.prompt ?? inspection?.suggested_prompt ?? "";
  // Carry an offline description into an empty workspace draft once. An existing
  // saved project or edited draft stays first until the user chooses the practice text.
  useEffect(() => {
    if (!connected || !inspection || projectId || !practicePrompt?.trim() || draft.prompt !== null) return;
    const next = editShotDraft(draft, practicePrompt);
    saveShotDraft(workspace, next);
    setDraft(next);
    saveShotDraft(practiceKey, newShotDraft());
    setPracticePrompt(null);
  }, [connected, inspection, projectId, practicePrompt, draft, workspace, practiceKey]);
  function keep(next: typeof draft) {
    setDraft(next);
    saveShotDraft(workspace, next);
  }
  async function perform(work: () => Promise<void>) {
    if (locked.current) return;
    locked.current = true;
    setError("");
    setPending(true);
    try { await work(); }
    catch (e) { setError(e instanceof Error ? e.message : "This action could not finish. Try again."); }
    finally { locked.current = false; setPending(false); }
  }
  function follow(result: ShotRun) {
    setBeforeWorkshop(null);
    cache.setQueryData(runKey(result.project_id), result);
    setFollowed(result.project_id);
    void cache.invalidateQueries({ queryKey: ["bootstrap"] });
  }
  async function generate() {
    const text = prompt.trim();
    if (!connected || !inspection?.ready || text.length < 3 || text.length > 1200) return;
    await perform(async () => {
      keep({ ...draft, prompt: text });
      try {
        follow(await request<ShotRun>("/api/first-shot", { prompt: text, request_id: draft.requestId }));
        // The agent now owns this project. An archived result must not lock a later draft to its old request ID.
        keep(newShotDraft());
      } catch (e) {
        void check.refetch();
        throw e;
      }
    });
  }
  async function download(id: string) {
    await perform(async () => {
      const ticket = await request<{ url: string }>(`/api/assets/${id}/download-ticket`, {});
      const link = document.createElement("a");
      link.href = agent.url + ticket.url;
      link.referrerPolicy = "no-referrer";
      document.body.append(link);
      link.click();
      link.remove();
    });
  }
  function another() {
    if (!run || !canSetAside(run.stage)) return;
    keep(newShotDraft(null, 'new'));
    setFollowed("");
    setError("");
    void check.refetch();
  }
  const checkAgain = () => { setError(""); void check.refetch(); };
  const waiting = connected && !inspection && check.isPending;
  const assembling=!!run?.clip_id && !run.export_id;
  const relevantChecks=inspection?.checks.filter(c=>!assembling || ["storage","export","exporter","ffmpeg"].includes(c.id))??[];
  const blocked = relevantChecks.filter(c=>c.state==="blocked");
  const needsEngine = blocked.some(c => c.id === "engine" || c.id === "models");
  const hardwareBlocked = blocked.some(c => c.id === "gpu" || c.id === "memory");
  const clip = run?.export_id || run?.clip_id;
  const nextStep = run ? shotSteps(run).find(step => !step.done)?.label : undefined;

  return <section className="first-shot-page" aria-labelledby="first-shot-title">
    <header className="first-shot-heading">
      <button className="shot-back" type="button" onClick={onHome}><ArrowLeft size={15}/>My productions</button>
      <h1 id="first-shot-title">Your first AI shot</h1>
      {!run && <p>Turn one visible action into a two-second silent film. You can edit the result or download the MP4.</p>}
    </header>
    {waiting && <div className="shot-status" role="status"><LoaderCircle className="shot-spinner" size={19}/>Checking your graphics card, models and save folder…</div>}
    {check.error && <div className="shot-warning" role="alert"><p>{check.error.message}</p><button className="button" onClick={checkAgain}>Check again</button></div>}
    {error && <p className="shot-warning" role="alert">{error}</p>}
    {run ? <div className="first-shot-grid shot-run-grid">
      <section className="panel shot-panel shot-result">
        <h2>{titles[run.stage]}</h2>
        {clip ? <figure>{media(clip, "video", "Your generated shot")}<figcaption>{run.export_id ? "Finished MP4" : "Generated motion clip"}</figcaption></figure>
          : run.still_id ? <figure>{media(run.still_id, "image", "Generated starting image for your shot")}<figcaption>Starting image</figcaption></figure>
          : <div className="shot-waiting"><Film size={33} aria-hidden="true"/><span>Your starting image will appear here.</span></div>}
        <details className="shot-description"><summary>Shot description</summary><p className="shot-prompt-quote">{run.prompt}</p></details>
        <div className="button-row">
          {run.export_id && <button className="button primary" disabled={pending} onClick={() => download(run.export_id!)}><Download size={15}/>Download MP4</button>}
          <button className="button" onClick={() => onEdit(run.project_id)}>Open in editor<ArrowRight size={15}/></button>
          {canSetAside(run.stage) && <button className="button" disabled={pending} onClick={another}>Make another shot</button>}
        </div>
      </section>
      <aside className="panel shot-panel shot-progress-panel">
        <h2>Shot progress</h2>
        <p className="shot-run-message" role="status">{run.message}</p>
        {run.memory_wait && <dl className="shot-memory">
          {run.memory_wait.map(row => <div key={row.label}><dt>{row.label}</dt><dd>{row.available_gib === null ? "Reading unavailable" : row.available_gib.toFixed(1) + " GiB free"} <span>/ {row.required_gib} GiB needed</span></dd></div>)}
        </dl>}
        {run.memory_wait?.some(row => row.label === "Windows commit headroom") && <p className="shot-memory-note">Commit headroom is how much more memory Windows can allocate to apps.</p>}
        <ol className="shot-steps">{shotSteps(run).map(step => <li key={step.label} aria-current={step.current ? "step" : undefined}>
          {step.done ? <Check size={17} className="shot-done" aria-label="Complete"/> : step.current
            ? <LoaderCircle size={17} className="shot-spinner" aria-label="Working"/> : step.label === nextStep && run.stage === "queued"
              ? <Clock3 size={16} aria-hidden="true"/> : <Circle size={15} aria-label="Pending"/>}
          <span>{step.label}</span>{step.label === nextStep && run.stage === "queued" && <small>Queued</small>}
        </li>)}</ol>
        {["image", "video", "export"].includes(run.stage) && typeof run.progress === "number" && run.progress > 0 && run.progress <= 1 &&
          <progress className="shot-progress" value={run.progress} max={1} aria-label={titles[run.stage]}/>}
        {!canSetAside(run.stage) && <p>You can leave this page. Return to <strong>Make an AI shot</strong> to see your progress.</p>}
        {["paused", "attention"].includes(run.stage) && <p>Making another shot keeps this project and its existing takes in My productions.</p>}
        {run.retryable && <button className="button primary" disabled={pending} onClick={() => perform(async () => follow(await request<ShotRun>(`/api/first-shot/${run.project_id}/retry`, {})))}>
          <RefreshCw size={15}/>{assembling ? "Finish MP4" : run.stage === "paused" ? "Resume this shot" : "Retry this shot"}
        </button>}
        {status.error && <div role="alert" className="shot-warning"><p>{status.error.message}</p><button className="button" onClick={() => status.refetch()}>Check status</button></div>}
      </aside>
      {run.stage !== "complete" && <details className="panel shot-panel shot-recovery" open={blocked.length > 0 || undefined}>
        <summary>{blocked.length > 0 ? "Setup for your saved shot needs attention" : "Check setup for this shot"}</summary>
        {inspection && <ul className="shot-checks">{(blocked.length ? blocked : relevantChecks).map(c => <li key={c.id}><strong>{c.label}</strong><p>{c.detail}</p></li>)}</ul>}
        {needsEngine && <ComfySetup initial={inspection?.comfy} onChange={checkAgain} allowModelDownload={!hardwareBlocked}/>}
        {blocked.some(c => c.id === "storage") && <button className="button" onClick={onSetup}>Choose a save folder</button>}
        <button className="button" disabled={check.isFetching} onClick={checkAgain}>{check.isFetching ? "Checking…" : "Check again"}</button>
      </details>}
    </div> : projectId ? <section className="shot-status" role="status">{status.error ? <><span>{status.error.message}</span><button className="button" onClick={() => status.refetch()}>Check status</button></> : "Opening your saved shot…"}</section> : !waiting && <>
      {inspection && !inspection.ready && <section className="panel shot-panel shot-blocked">
        <h2>Before you generate</h2>
        <ul>{blocked.filter(item => item.id !== "models" || !blocked.some(other => other.id === "engine")).map(item => <li key={item.id}><CircleAlert size={17} aria-hidden="true"/><div><strong>{item.label}</strong><p>{item.detail}</p></div></li>)}</ul>
        <div className="button-row">
          {blocked.some(c => c.id === "storage") && <button className="button" onClick={onSetup}>Choose a save folder</button>}
          {hardwareBlocked && <button className="button" onClick={onTutorial}>Try the editing tutorial</button>}
          <button className="button" disabled={check.isFetching} onClick={checkAgain}><RefreshCw size={15}/>{check.isFetching ? "Checking…" : "Check again"}</button>
        </div>
        {needsEngine && <details onToggle={event => setShowEngineSetup(event.currentTarget.open)}>
          <summary>{hardwareBlocked ? "Advanced model information for a supported PC" : blocked.some(c => c.id === "engine") ? "Connect ComfyUI" : "Review model setup"}</summary>
          {showEngineSetup && <ComfySetup initial={inspection.comfy} onChange={checkAgain} allowModelDownload={!hardwareBlocked}/>}
        </details>}
      </section>}
      <div className="first-shot-grid shot-compose-grid">
        <form className="panel shot-panel shot-compose" onSubmit={e => { e.preventDefault(); void generate(); }}>
          <div className="shot-compose-title"><label htmlFor="first-shot-prompt">Describe the shot</label>
            <span className={inspection?.ready && !check.isError ? "shot-ready" : "shot-unready"}>{inspection?.ready && !check.isError ? <CheckCircle2 size={14}/> : <CircleAlert size={14}/>}
              {!connected ? "Practice mode" : check.isError ? "Check connection" : inspection?.ready ? "Ready to queue" : "Setup needed"}</span></div>
          <p id="first-shot-tip">{connected ? "Who or what is on screen? Give it one action the camera can see." : "Try the workshop or write your own description. Connect your Studio when you’re ready to generate."}</p>
          {practicePrompt && draft.prompt !== null && <button type="button" className="shot-back" disabled={pending} onClick={() => {
            setBeforeWorkshop(prompt); keep(editShotDraft(draft, practicePrompt));
            saveShotDraft(practiceKey, newShotDraft()); setPracticePrompt(null); promptField.current?.focus();
          }}>Use my saved practice description</button>}
          <textarea id="first-shot-prompt" ref={promptField} value={prompt} placeholder="A sailboat glides across a still lake…" minLength={3} maxLength={1200} required rows={5} disabled={pending}
            aria-describedby={prompt.trim().length < 3 && (connected || prompt.length > 0) ? "first-shot-tip first-shot-length" : "first-shot-tip"} onChange={e => { setBeforeWorkshop(null); keep(editShotDraft(draft, e.target.value)); }}/>
          {prompt.trim().length < 3 && (connected || prompt.length > 0) && <p id="first-shot-length">Enter at least three characters to describe your shot.</p>}
          {beforeWorkshop !== null && <button type="button" disabled={pending} className="shot-back" onClick={() => {
            keep(editShotDraft(draft, beforeWorkshop)); setBeforeWorkshop(null); promptField.current?.focus();
          }}><Undo2 size={14}/>Undo workshop description</button>}
          {inspection && <div className="shot-format"><Film size={16} aria-hidden="true"/>{inspection.preset.seconds} seconds · {inspection.preset.width} × {inspection.preset.height} · {inspection.preset.fps} fps · Silent</div>}
          {connected ? <button type="submit" className="button primary" disabled={!inspection?.ready || check.isError || pending || prompt.trim().length < 3}>
            {pending ? <LoaderCircle size={16} className="shot-spinner"/> : <WandSparkles size={16}/>}
            {pending ? "Starting your shot…" : "Generate my shot"}
          </button> : <button type="button" className="button primary" onClick={onConnect}>Connect to generate<ArrowRight size={15}/></button>}
        </form>
        <ShotWorkshop disabled={pending} hasDraft={draft.prompt !== null && prompt.trim().length > 0 && prompt !== inspection?.suggested_prompt} onApply={value => {
          setBeforeWorkshop(prompt); keep(editShotDraft(draft, value)); promptField.current?.focus();
        }}/>
        {inspection && <details className="panel shot-panel shot-equipment" onToggle={event => setShowChecks(event.currentTarget.open)}>
          <summary><Cpu size={17} aria-hidden="true"/>See readiness checks</summary>
          <ul className="shot-checks">{inspection.checks.map(item => <li key={item.id}>
            {item.state === "ready" ? <Check size={15} className="shot-done" aria-label="Ready"/> : <CircleAlert size={15} aria-label={item.state}/>}
            <div><strong>{item.label}</strong><p>{item.detail}</p></div></li>)}</ul>
          <dl><dt>Starting image model</dt><dd>{inspection.preset.image_model}</dd><dt>Motion model</dt><dd>{inspection.preset.video_model}</dd>
            {inspection.storage_path && <><dt><Folder size={13} aria-hidden="true"/>Finished videos</dt><dd>{inspection.storage_path}</dd></>}</dl>
          <button type="button" className="button" disabled={check.isFetching} onClick={checkAgain}>{check.isFetching ? "Checking…" : "Check again"}</button>
        </details>}
      </div>
      {showChecks && !needsEngine && inspection?.comfy && <ComfySetup initial={inspection.comfy} onChange={checkAgain} allowModelDownload={!hardwareBlocked}/>}
    </>}
  </section>;
}
