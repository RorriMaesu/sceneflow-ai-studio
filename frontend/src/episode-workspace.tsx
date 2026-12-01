import { useState } from "react";
import type { ReactNode } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { request, useConnection, usePlanningModels } from "./api";
import { selectPlanningModel } from "./planning-models";
import { downloadVideo } from "./download-video";
import { DraftNotice, useRecoverableDraft } from "./recoverable-draft";
import { readDraft, changed } from "./draft-store";
import { allocatePlan, mergePlan } from "./episode-plan-draft";
import { clock, machineTimeRange, sequenceActions } from "./episode-timing";
import type { Beat, EpisodeWorkflow, EpisodeSequence, ShotReview } from "./episode-timing";
import { EpisodePreview } from "./episode-preview";
import type { Asset } from "./types";
import "./episode.css";

interface Props {
  productionId: string; episodeId: string; canUseModel: boolean; busy: boolean;
  act: (fn: () => Promise<any>, message?: string) => Promise<any>;
  openProject: (id: string, page: string, scene?: string | null) => void;
  openProduction: (id: string, assembly?: boolean) => void;
  openActivity: (jobId?:string) => void;
  openStorySources: (projectId:string,sceneId:string)=>void;
  renderMedia: (asset: Asset) => ReactNode;
}
type Update = (operation: string, body: Record<string, unknown>, message: string) => Promise<EpisodeWorkflow | undefined>;
type Plan = { target_seconds:number; sequence_seconds:number; style:string; beats:Beat[] };
const currentPlan = (flow: EpisodeWorkflow): Plan => ({
  target_seconds: flow.target_seconds, sequence_seconds: flow.sequence_seconds, style: flow.style,
  beats: flow.sequences.map(s=>({title:s.title,beat:s.beat})),
});

function BeatEditor({flow, update, model, busy}: {flow:EpisodeWorkflow; update:Update; model:string; busy:boolean}) {
  const planRevision=flow.plan_revision??flow.revision;
  const draft = useRecoverableDraft("episode-plan."+flow.episode_id, currentPlan(flow), planRevision,
    value=>Array.isArray(value?.beats) && typeof value?.target_seconds==="number" && typeof value?.style==="string",
    undefined,true);
  const form = draft.value;
  const waiting = ["queued","running","submitted","reconciling"].includes(flow.beat_job?.status || "");
  const allocationChanged = form.target_seconds !== flow.target_seconds || form.sequence_seconds !== flow.sequence_seconds;
  const count = Math.max(flow.sequences.filter(s=>s.project_id).length, Math.ceil(form.target_seconds/form.sequence_seconds));
  const validAllocation = count > 0 && count <= Math.min(form.target_seconds,500);
  const existing=flow.sequences.filter(s=>s.project_id).length;
  const merged=draft.conflict ? mergePlan(draft.baseline,form,currentPlan(flow)) : null;
  const resolved=merged && allocatePlan(merged.plan,existing);
  async function save(plan:Plan, expected:number) {
    const saved=await update("plan",{...plan,revision:flow.plan_revision==null ? expected : flow.revision,
      ...(flow.plan_revision!=null && {plan_revision:expected})},"Timed story plan saved.");
    if(saved) draft.acknowledgeSave(currentPlan(saved),saved.plan_revision??saved.revision);
  }
  function changeBeat(index: number, patch: Partial<Beat>) {
    draft.setValue(old=>({...old, beats:old.beats.map((b,i)=>i===index ? {...b,...patch} : b)}));
  }
  return <section className="panel episode-plan">
    <h2>Review the timed story plan</h2>
    <p>Describe what changes in each sequence. Approving this plan sets up the sequence workspaces. You choose when to request shots and footage.</p>
    <DraftNotice draft={draft} savedLabel={flow.revision===0?"Suggested timing. Use this plan to save it and create its sequence workspaces.":"Plan saved to your studio."} />
    {merged && <div className="draft-notice draft-warning">
      <p>{merged.conflicts.length ? "The same fields changed in both plans. Review the saved and local values before saving." : "Your edits and the saved edits affect different fields. You can keep both."}</p>
      {merged.conflicts.map(c=><details key={c.field}><summary>{c.field}</summary><p>Saved: {c.saved || "(empty)"}</p><p>My draft: {c.mine || "(empty)"}</p></details>)}
      {resolved && resolved.beats.length<merged.plan.beats.length && <p>The merged timing removes beats after sequence {resolved.beats.length}.</p>}
      <button className="button" disabled={!resolved || busy || waiting} onClick={()=>resolved && save(resolved,planRevision)}>
        {merged.conflicts.length ? "Save merged plan using my conflicting edits" : "Save both sets of changes"}
      </button>
    </div>}
    <form onSubmit={async e=>{
      e.preventDefault();
      // Preserve beats for the slots that survive a runtime change.
      const plan=allocatePlan(form,existing);
      if (plan && !draft.conflict) await save(plan,draft.revision);
    }}>
      <fieldset disabled={busy || waiting}><legend>Timing &amp; style</legend>
        <label>Episode target (seconds)<input required type="number" min={5} max={14400} value={form.target_seconds || ""} onChange={e=>draft.setValue(old=>({...old,target_seconds:Number(e.target.value)}))} /></label>
        <label>Length per sequence (seconds)<input required type="number" min={5} max={200} value={form.sequence_seconds || ""} onChange={e=>draft.setValue(old=>({...old,sequence_seconds:Number(e.target.value)}))} /></label>
        <label>Visual style<textarea value={form.style} maxLength={3000} onChange={e=>draft.setValue(old=>({...old,style:e.target.value}))} /></label>
        {allocationChanged && (validAllocation ? <p>Saving recalculates timing for {count} sequences.{count<form.beats.length ? " Beats beyond this count will be removed." : ""}</p> :
          <p role="status">Allow at least one second per existing sequence and keep the plan to 500 sequences or fewer.</p>)}
      </fieldset>
      <ol className="episode-beats">{form.beats.map((beat,i)=><li key={i}>
        <details><summary>{beat.title || "Sequence "+(i+1)} · {clock(flow.sequences[i]?.target_seconds || 0)}</summary>
          <label>Sequence title<input required maxLength={160} value={beat.title} onChange={e=>changeBeat(i,{title:e.target.value})} /></label>
          <label>Story beat<textarea rows={2} maxLength={2000} value={beat.beat} placeholder="What happens, and what changes by the end?" onChange={e=>changeBeat(i,{beat:e.target.value})} /></label>
        </details>
      </li>)}</ol>
      <button type="submit" className="button" disabled={!draft.dirty || !validAllocation || draft.conflict || busy || waiting}>Save plan changes</button>
    </form>
    <div className="button-row">
      <button className="button" disabled={!model || busy || waiting || draft.dirty || flow.paused} onClick={()=>update("propose-beats",{revision:flow.revision,model},"Beat proposal requested.")}>Propose beats with the Director</button>
      {!flow.approved && <button className="button primary" disabled={draft.dirty || !flow.sequences.length || busy || waiting || flow.paused} onClick={()=>update("approve",{revision:flow.revision},"Episode plan approved.")}>Use this plan</button>}
    </div>
    {waiting && <p role="status">The Director is preparing a proposal. You can reopen this episode later.</p>}
    {flow.beat_job?.error && <p role="alert">{flow.beat_job.error}</p>}
    {flow.beat_proposal && <details className="episode-proposal"><summary>Review the Director’s proposed beats</summary>
      <ol>{flow.beat_proposal.beats.map((b,i)=><li key={i}><strong>{b.title}</strong><p>{b.beat}</p></li>)}</ol>
      <button className="button" disabled={busy || draft.dirty} onClick={()=>draft.setValue(old=>({...old,beats:flow.beat_proposal!.beats}))}>Use these beats in my draft</button>
    </details>}
  </section>;
}

function needsEditSave(projectId:string) {
  return ["timeline","captions"].some(kind=>{
    const draft = readDraft(localStorage,kind+"."+projectId,value=>!!value);
    return draft && changed(draft.value,draft.baseline);
  });
}

function CameraReview({base,sequence,disabled,approve,openStorySources}:{
  base:string; sequence:EpisodeSequence; disabled:boolean;
  approve:(signature:string)=>Promise<EpisodeWorkflow | undefined>;
  openStorySources:Props["openStorySources"];
}) {
  const token = useConnection(s=>s.token);
  const review = useQuery<ShotReview>({
    queryKey:["episode-camera-review",base,sequence.project_id,token],
    queryFn:()=>request(base+"/sequences/"+sequence.project_id+"/shots"),
    gcTime:0,staleTime:Infinity,refetchOnWindowFocus:false,
  });
  const [retry,setRetry] = useState(false);
  const current = review.data;
  const stale = current && sequence.shot_signature && current.shot_signature!==sequence.shot_signature;
  return <section className="episode-plan" aria-label="Camera plan review" id={"camera-plan-"+sequence.project_id} tabIndex={-1}>
    <h4>Review the saved shots</h4>
    {review.isPending && <p role="status">Loading the camera plan.</p>}
    {review.isError && <p role="alert">{review.error.message}</p>}
    {current?.source_review && <div><p>{current.source_review.shot} uses an older version of {current.source_review.source}.</p>
      <button className="button" onClick={()=>openStorySources(sequence.project_id!,current.source_review!.scene_id)}>Review changed story sources</button></div>}
    {current && <ol>{current.shots.map(shot=><li key={shot.id}><strong>{shot.title}</strong> · {clock(shot.duration)}
      <p>{shot.summary}</p><details><summary>Review image and motion prompts</summary><p>{shot.image_prompt}</p><p>{shot.video_prompt}</p></details></li>)}</ol>}
    {(retry || stale) && <p role="status">Reload and review the current camera plan before approving.</p>}
    {(retry || stale || review.isError) && <button className="button" disabled={review.isFetching} onClick={async()=>{const latest=await review.refetch();setRetry(!latest.isSuccess);}}>Reload camera plan</button>}
    {current && <button className="button primary" disabled={disabled || retry || !!stale || !!current.source_review || review.isFetching || !current.shots.length}
      onClick={async()=>{if(!await approve(current.shot_signature)) setRetry(true);}}>Approve reviewed shots</button>}
  </section>;
}

export function EpisodeWorkspace({productionId,episodeId,canUseModel,busy,act,openProject,openProduction,openActivity,openStorySources,renderMedia}:Props) {
  const cache = useQueryClient(), token = useConnection(s=>s.token);
  const base = `/api/productions/${productionId}/episodes/${episodeId}/workflow`;
  const key = ["episode-workflow", productionId, episodeId, token];
  const query = useQuery<EpisodeWorkflow>({queryKey:key,queryFn:()=>request(base),refetchInterval:8000});
  const modelList = usePlanningModels(canUseModel);
  const models = modelList.models;
  const [selectedModel,setModel] = useState(""), [preview,setPreview] = useState("");
  const [reviewId,setReviewId] = useState("");
  const [openedPlan,setOpenedPlan] = useState(false);
  const model = selectPlanningModel(models, selectedModel);
  const data = query.data;
  const update: Update = (operation, body, message) => act(async()=>{
    const latest = await request<EpisodeWorkflow>(base+"/"+operation,body);
    if (latest && Array.isArray(latest.sequences)) {
      cache.setQueryData(key,latest);
      return latest;
    }
    return (await query.refetch()).data;
  },message);
  if (!data) return <section className="panel"><h1>Episode workspace</h1>{query.isError ?
    <><p role="alert">{query.error.message}</p><button className="button" onClick={()=>query.refetch()}>Retry</button></> : <p role="status">Loading your episode…</p>}</section>;
  const approvedShots = data.sequences.reduce((n,s)=>n+s.approved_shots,0);
  const approvedSeconds = data.sequences.reduce((n,s)=>n+(s.approved_shot_seconds || 0),0);
  const shotGoal = data.sequences.reduce((n,s)=>n+s.planned_shots,0);
  const remainingShots = data.sequences.reduce((n,s)=>n+Math.max(0,s.shot_count-s.approved_shots),0);
  const first = data.sequences.find(s=>s.next_action && !["assemble","download"].includes(s.next_action));
  const difference = data.actual_seconds-data.target_seconds;
  const estimate = data.generation_estimate, range = machineTimeRange(estimate);
  const canReassemble = data.master_job && ["cancelled","superseded","completed"].includes(data.master_job.status);
  function assemble() {
    if (!data) return;
    if (data.sequences.some(s=>s.project_id && needsEditSave(s.project_id)))
      return act(async()=>{throw new Error("Save or discard pending sequence edit and caption changes before assembling this episode.");});
    return update("assemble",{revision:data.revision},"Episode assembly status updated.");
  }
  const focus = (id:string) => document.getElementById(id)?.focus();
  const actSequence = (s: EpisodeSequence, fromHeader=false) => {
    const id = s.project_id, action = s.next_action;
    if (!id || !action) return;
    if (action==="review_sources") return openStorySources(id,s.source_review?.scene_id || s.scene_id!);
    if (action==="activity") return openActivity(s.job_id || undefined);
    if (action==="approve_shots") {
      const show=fromHeader || reviewId!==id;
      setReviewId(show ? id : "");
      if(show) requestAnimationFrame(()=>focus("camera-plan-"+id));
      return;
    }
    if (action==="plan_shots" && !model) return openProject(id,"Storyboard");
    if (["plan_shots","produce","export"].includes(action)) {
      if (action==="export" && needsEditSave(id))
        return act(async()=>{throw new Error("Save or discard your timeline and caption drafts in Edit before exporting this sequence.");});
      return update("advance",{revision:data.revision,project_id:id,action,
        ...(action==="plan_shots" ? {model} : {})},s.stage+".");
    }
    if (action==="assemble") return assemble();
    if (action==="download" && s.asset_id) return act(()=>downloadVideo(s.asset_id!),"Sequence ready to download.");
    const pages: Record<string,string> = {review_shots:"AI Director",edit:"Timeline",review_takes:s.page||"Video Studio"};
    return openProject(id,pages[action]||"Storyboard",s.scene_id);
  };
  const buttonLabel = (s:EpisodeSequence) => (s.next_action==="plan_shots" && !model) ? "Add shots manually" : sequenceActions[s.next_action||""] || "Open sequence";
  function nextEpisodeAction(flow:EpisodeWorkflow) {
    if (flow.paused) return {label:"Resume episode",run:()=>update("resume",{revision:flow.revision},"Episode resumed.")};
    if (!flow.approved) {
      const job=flow.beat_job;
      if (job && ["queued","running","submitted","reconciling","failed","needs_attention"].includes(job.status))
        return {label:"Review beat planning activity",run:()=>openActivity(job.id)};
      return {label:"Review timed plan",run:()=>focus("episode-plan-review")};
    }
    if (first) return {label:buttonLabel(first),run:()=>actSequence(first,true)};
    if (flow.master_asset_id) return {label:"Download episode MP4",run:()=>act(()=>downloadVideo(flow.master_asset_id!),"Episode ready to download.")};
    if (flow.master_job && !canReassemble) return {label:"View assembly activity",run:()=>openActivity(flow.master_job!.id)};
    if (flow.ready) return {label:"Review final assembly",run:()=>focus("episode-assembly")};
    return {label:"Review sequences",run:()=>focus("episode-sequences")};
  }
  const nextAction=nextEpisodeAction(data);
  const totalShots=data.sequences.reduce((n,s)=>n+s.shot_count,0);
  const planning=!data.approved || data.sequences.some(s=>s.next_action==="plan_shots");
  return <section className="episode-workspace">
    <button className="back-link" onClick={()=>openProduction(productionId)}>← Production plan</button>
    <header className="episode-heading"><div><h1>{data.title}</h1>{data.premise && <p>{data.premise}</p>}</div>
      <section className="episode-next" aria-label="Next up">
        <strong>Next up{data.approved && first && !data.paused ? " · "+first.title : ""}</strong>
        {first?.source_review && !data.paused && <p>{first.source_review.source} changed for {first.source_review.shot}.</p>}
        <button className="button primary" disabled={busy} onClick={nextAction.run}>{nextAction.label}</button>
      </section>
    </header>
    <dl className="episode-metrics">
      <div><dt>Episode target</dt><dd>{clock(data.target_seconds)}</dd></div>
      <div><dt>Approved sequence plan</dt><dd>{clock(data.approved ? data.sequences.reduce((n,s)=>n+s.target_seconds,0) : 0)}</dd></div>
      <div><dt>Finished sequences</dt><dd>{clock(data.actual_seconds)}</dd></div>
      <div><dt>Approved takes</dt><dd>{clock(approvedSeconds)} · {approvedShots} shots</dd></div>
    </dl>
    <p>{shotGoal} shots in the timing budget.{totalShots>0 ? " "+remainingShots+" saved shots still need approved footage." : data.approved ? " Start a sequence to add shots or import footage." : ""}</p>
    {estimate && range && <p>Visual generation for the remaining {estimate.remaining_shots} shots is estimated at <strong>{range} of machine time</strong>, based on {estimate.sample_shots} accepted shots across {estimate.attempts} attempts. Review, sound and export time are additional.</p>}
    {query.error && <p role="alert">The last refresh failed. {query.error.message}</p>}
    <div className="button-row">
      {!data.paused && <button className="button" disabled={busy} onClick={()=>update("pause",{revision:data.revision},"Episode paused.")}>Pause episode</button>}
    </div>
    {data.paused && <p role="status">Episode paused. A running task can finish. Resume here to continue from saved work.</p>}
    {(data.ready || data.master_job) && <section className="panel episode-plan" id="episode-assembly" tabIndex={-1}><h2>Final assembly</h2>
      {data.ready && <p>{Math.abs(difference)<1/30 ? "Finished sequences match the target within one 30 fps frame." : `The finished sequences are ${Math.abs(difference).toFixed(2)} seconds ${difference>0?"over":"under"} the target.`}</p>}
      {data.master_job && <p role="status">Episode assembly · {data.master_job.status}{data.master_job.error && ` · ${data.master_job.error}`}</p>}
      <div className="button-row">
        {data.master_asset_id ? <button className="button primary" disabled={busy} onClick={()=>act(()=>downloadVideo(data.master_asset_id!),"Episode ready to download.")}>Download episode MP4</button> :
          data.ready && (!data.master_job || canReassemble) && <button className="button primary" disabled={busy || data.paused} onClick={assemble}>{canReassemble ? "Restart episode assembly" : "Assemble episode MP4"}</button>}
        {data.master_job && <button className="button" onClick={()=>openActivity(data.master_job!.id)}>{["failed","needs_attention","cancelled","canceled"].includes(data.master_job.status) ? "Review assembly in Activity" : "View assembly activity"}</button>}
      </div>
    </section>}
    {planning && (models.length ? <label>Planning model<select value={model} onChange={e=>setModel(e.target.value)}>{models.map(m=><option key={m.name}>{m.name}</option>)}</select></label> :
      <p>{modelList.isFetching ? "Checking planning models…" : "You can write beats and shots manually. Automatic planning needs a local text-generation model."}</p>)}
    {!data.approved ? <div id="episode-plan-review" tabIndex={-1}><BeatEditor key={data.episode_id} flow={data} update={update} model={model} busy={busy}/></div> : <>
      <details onToggle={e=>{if(e.currentTarget.open) setOpenedPlan(true);}}><summary>Revise the episode plan</summary><p>Saving a change sends the plan back for review. Existing sequence work is retained.</p>
        {openedPlan && <BeatEditor key={data.episode_id} flow={data} update={update} model={model} busy={busy}/>}</details>
      <h2 id="episode-sequences" tabIndex={-1}>Sequences</h2>
      <ol className="episode-sequences">{data.sequences.map(s=>{
        const finished=s.next_action==="download" && !!s.asset_id;
        const body=<div className="episode-sequence-body">{s.beat && <p>{s.beat}</p>}
        <p>Target {clock(s.target_seconds)} · {s.actual_seconds == null ? "No finished sequence yet" : "Finished "+clock(s.actual_seconds)} · {s.approved_shots} approved shots</p>
        <p>{s.stage}</p>
        {s.source_review && <p>{s.source_review.shot} uses an older version of {s.source_review.source}.</p>}
        {!!s.changed_scene_ids?.length && <p>{s.changed_scene_ids.length} scene selections differ from the saved edit. Open Edit sequence to review the cut before exporting.</p>}
        {s.project_id && <div className="button-row">
          {s.next_action && <button className="button primary" disabled={busy || (data.paused && (["produce","export"].includes(s.next_action) || (s.next_action==="plan_shots" && !!model)))} aria-expanded={s.next_action==="approve_shots" ? reviewId===s.project_id : undefined}
            onClick={()=>actSequence(s)}>{s.next_action==="approve_shots" && reviewId===s.project_id ? "Close camera plan" : buttonLabel(s)}</button>}
          <button className="button" aria-expanded={preview===s.project_id} onClick={()=>setPreview(preview===s.project_id?"":s.project_id!)}>{preview===s.project_id?"Close storyboard":"Preview storyboard"}</button>
          <button className="button" onClick={()=>openProject(s.project_id!,"Storyboard")}>Story, memory &amp; narration</button>
          <button className="button" onClick={()=>openProject(s.project_id!,"Timeline")}>Edit sequence</button>
        </div>}
        {s.project_id && reviewId===s.project_id && s.next_action==="approve_shots" && <CameraReview base={base} sequence={s} disabled={busy || data.paused} openStorySources={openStorySources}
          approve={signature=>update("advance",{revision:data.revision,project_id:s.project_id,action:"approve_shots",shot_signature:signature},"Camera plan approved.")}/>}
        {s.project_id && preview===s.project_id && <EpisodePreview key={s.project_id} projectId={s.project_id} renderMedia={renderMedia}/>}
        </div>;
        return <li key={s.position}>{finished ? <details className="episode-finished">
          <summary>{s.title} · Finished {clock(s.actual_seconds || 0)}</summary>{body}
        </details> : <><h3>{s.title}</h3>{body}</>}</li>;
      })}</ol>
    </>}
  </section>;
}
