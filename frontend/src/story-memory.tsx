import { useEffect, useRef, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { request } from "./api";
import { DraftNotice, useRecoverableDraft } from "./recoverable-draft";
import type { Project } from "./types";

type Choice = { id: string; label: string };
type FactValues = {
  kind: string; name: string; description: string; pronunciation: string;
  cast_id: string | null; reference_ids: string[];
};
type Fact = FactValues & { id: string; revision: number };
type Ending = {
  revision: number; planned: string; actual: string; scene_ids: string[]; line_ids: string[];
  fact_ids: string[]; take_id: string | null; last_frame_id: string | null;
};
type Binding = { revision: number; fact_ids: string[] };
type SourceReview = {current_signature:string; changes:{label:string;before:string;after:string;from_revision?:number;to_revision?:number}[]};
type Memory = {
  facts: Fact[]; cast: { id: string; name: string; voice: string; language: string }[];
  images: (Choice & {local:boolean})[]; lines: { id: string; text: string }[]; handoff: Ending;
  previous: { sequence_title: string; actual: string } | null;
  shot_facts: Record<string, Binding>; affected: { id: string; title: string; project_id:string }[];
};
type Act = (fn: () => Promise<unknown>, message?: string) => Promise<unknown>;
type FormProps = { project: Project; data: Memory; act: Act; refresh: () => Promise<unknown> };

function Choices({ label, options, value, change, max }: {
  label: string; options: Choice[]; value: string[]; change: (v: string[]) => void; max: number;
}) {
  if (!options.length) return null;
  return <fieldset><legend>{label}</legend>{options.map(item =>
    <label className="check-label" key={item.id}><input type="checkbox" checked={value.includes(item.id)}
      disabled={!value.includes(item.id) && value.length >= max}
      onChange={e => change(e.target.checked ? [...value, item.id] : value.filter(id => id !== item.id))} />{item.label}</label>
  )}</fieldset>;
}

const emptyFact: FactValues={kind:"character",name:"",description:"",pronunciation:"",cast_id:null,reference_ids:[]};
function FactEditor({ project, data, fact, act, refresh }: FormProps & { fact?: Fact }) {
  const [creating,setCreating]=useState(false);
  const source: FactValues=fact ? {
    kind:fact.kind,name:fact.name,description:fact.description,pronunciation:fact.pronunciation,
    cast_id:fact.cast_id,reference_ids:fact.reference_ids,
  } : emptyFact;
  const draft=useRecoverableDraft("story-fact."+project.id+"."+(fact?.id || "new"),source,fact?.revision || 0,
    v => typeof v?.name === "string" && Array.isArray(v.reference_ids));
  const v=draft.value;
  const change=(patch: Partial<FactValues>) => draft.setValue(old => ({...old,...patch}));
  return <fieldset disabled={creating}><legend>{fact ? "Edit approved fact" : "New fact"}</legend>
    <DraftNotice draft={draft} savedLabel={fact ? "Approved production fact." : "Draft a fact for the production."}/>
    <label>Kind<select aria-label="Kind" value={v.kind} onChange={e=>change({kind:e.target.value,cast_id:null,pronunciation:""})}>
      <option value="character">Character</option><option value="prop">Prop</option><option value="location">Location</option><option value="thread">Unresolved story question</option>
    </select></label>
    <label>Name<input maxLength={120} value={v.name} onChange={e=>change({name:e.target.value})}/></label>
    <label>Approved description or state<textarea rows={3} maxLength={1600} value={v.description} onChange={e=>change({description:e.target.value})}/></label>
    {v.kind==="character" && <><label>Cast voice<select value={v.cast_id || ""} onChange={e=>change({cast_id:e.target.value||null})}>
      <option value="">No assigned voice</option>{data.cast.map(c=><option key={c.id} value={c.id}>{c.name} · {c.voice} · {c.language}</option>)}</select></label>
      <label>Pronunciation<input maxLength={180} value={v.pronunciation} onChange={e=>change({pronunciation:e.target.value})}/></label></>}
    <Choices label="Approved reference images (up to three)" options={data.images} value={v.reference_ids} max={3} change={reference_ids=>change({reference_ids})}/>
    <button className="button" disabled={!draft.dirty || draft.conflict || !v.name.trim() || !v.description.trim()} onClick={()=>act(async()=>{
      if(!fact)setCreating(true);
      try {
        const saved=await request<Fact>("/api/projects/"+project.id+"/story-memory/facts",{...v,id:fact?.id,revision:draft.revision});
        if(fact)draft.acknowledgeSave(v,saved.revision);else draft.adopt(emptyFact,0);
        await refresh();
      } finally {setCreating(false);}
    },"Story fact approved.")}>Approve fact</button>
  </fieldset>;
}

function EndingEditor({ project, data, act, refresh }: FormProps) {
  const {planned,actual,scene_ids,line_ids,fact_ids,take_id,last_frame_id}=data.handoff;
  const source={planned,actual,scene_ids,line_ids,fact_ids,take_id,last_frame_id};
  const draft=useRecoverableDraft("story-ending."+project.id,source,data.handoff.revision,
    v => typeof v?.planned==="string" && typeof v?.actual==="string" && Array.isArray(v.fact_ids));
  const v=draft.value;
  const change=(patch: Partial<typeof source>)=>draft.setValue(old=>({...old,...patch}));
  const takes=project.scenes.flatMap(s=>s.assets.filter(a=>a.approved && (a.id===s.selected_image_id||a.id===s.selected_video_id))
    .map(a=>({id:a.id,label:s.title+" · "+a.kind})));
  return <div><DraftNotice draft={draft}/>
    <label>Planned ending<textarea value={v.planned} maxLength={1800} onChange={e=>change({planned:e.target.value})}/></label>
    <label>What actually happened in the approved cut?<textarea value={v.actual} maxLength={1800} onChange={e=>change({actual:e.target.value})}/></label>
    <details><summary>Evidence to carry into the next sequence</summary>
      <Choices label="Shots" options={project.scenes.map(s=>({id:s.id,label:s.title}))} value={v.scene_ids} max={12} change={scene_ids=>change({scene_ids})}/>
      <Choices label="Spoken lines" options={data.lines.map(l=>({id:l.id,label:l.text}))} value={v.line_ids} max={12} change={line_ids=>change({line_ids})}/>
      <Choices label="Changed story facts" options={data.facts.map(f=>({id:f.id,label:f.name}))} value={v.fact_ids} max={16} change={fact_ids=>change({fact_ids})}/>
      <label>Selected take<select value={v.take_id||""} onChange={e=>change({take_id:e.target.value||null})}>
        <option value="">No take</option>{takes.map(t=><option value={t.id} key={t.id}>{t.label}</option>)}</select></label>
      <label>Approved closing frame<select value={v.last_frame_id||""} onChange={e=>change({last_frame_id:e.target.value||null})}>
        <option value="">No frame</option>{data.images.filter(i=>i.local).map(i=><option key={i.id} value={i.id}>{i.label}</option>)}</select></label>
    </details>
    <button className="button" disabled={!draft.dirty || draft.conflict} onClick={()=>act(async()=>{
      const saved=await request<Ending>("/api/projects/"+project.id+"/story-memory/handoff",{...v,revision:draft.revision});
      draft.acknowledgeSave(v,saved.revision);await refresh();
    },v.actual.trim()?"Sequence ending approved.":"Planned ending saved.")}>{v.actual.trim()?"Approve sequence handoff":"Save planned ending"}</button>
  </div>;
}

function ShotEditor({ project,data,sceneId,act,refresh }:FormProps & {sceneId:string}){
  const saved=data.shot_facts[sceneId];
  const changed=data.affected.some(s=>s.id===sceneId);
  const url="/api/projects/"+project.id+"/story-memory/shots/"+sceneId;
  const review=useQuery<SourceReview>({queryKey:["shot-source-review",project.id,sceneId,saved?.revision],queryFn:()=>request(url),enabled:changed});
  const draft=useRecoverableDraft("story-shot."+sceneId,{fact_ids:saved?.fact_ids||[]},saved?.revision||0,v=>Array.isArray(v?.fact_ids));
  return <>{changed && <section className="story-source-changes" aria-label="Changed story sources">
    <h4>What changed for this shot</h4>
    {review.isPending && <p role="status">Loading attached and current sources.</p>}
    {review.error && <p role="alert">{review.error.message}</p>}
    {review.data?.changes.map((c,i)=><div key={i}><strong>{c.label}</strong><dl>
      <dt>Previously attached{c.from_revision ? " · revision "+c.from_revision : ""}</dt><dd>{c.before || "No previous directions recorded."}</dd>
      <dt>Currently approved{c.to_revision ? " · revision "+c.to_revision : ""}</dt><dd>{c.after || "No current directions."}</dd>
    </dl></div>)}
    <button className="button" disabled={review.isFetching} onClick={()=>review.refetch()}>Reload source review</button>
  </section>}
    <Choices label="Facts to attach to this shot" options={data.facts.map(f=>({id:f.id,label:f.name}))} value={draft.value.fact_ids}
    max={8} change={fact_ids=>draft.setValue({fact_ids})}/>
    {data.previous && <p>Previous approved ending and its selected dialogue will also accompany this shot.</p>}
    <p>Still generation uses up to three images, starting with the shot's own references.</p>
    <DraftNotice draft={draft}/>
    <button className="button" disabled={draft.conflict || (changed && (!review.data || !!review.error || review.isFetching)) || (!draft.dirty && !!saved && !changed)} onClick={()=>act(async()=>{
      const update=await request<Binding>(url,{...draft.value,revision:draft.revision,...(changed ? {reviewed_signature:review.data?.current_signature} : {})});
      draft.acknowledgeSave({fact_ids:update.fact_ids},update.revision);await refresh();
    },"Current story sources attached to this shot.")}>Attach approved story to shot</button></>;
}

export function StoryMemory({project,act,go,choose,initialScene,focusSceneId,openStorySources}:{project:Project;act:Act;go?:(page:string,sceneId?:string)=>void;
  choose?:(projectId:string,page:string,sceneId:string)=>void;initialScene?:string;focusSceneId?:string;openStorySources?:(projectId:string,sceneId:string)=>void}) {
  const [factId,setFactId]=useState(""),[sceneId,setSceneId]=useState(initialScene||"");
  const shotDetails=useRef<HTMLDetailsElement>(null);
  const query=useQuery<Memory>({queryKey:["story-memory",project.id],queryFn:()=>request("/api/projects/"+project.id+"/story-memory"),refetchInterval:10000});
  const data=query.data;
  const props=data ? {project,data,act,refresh:query.refetch}:undefined;
  const flagged=data?.affected.find(s=>s.project_id===project.id);
  const selected=sceneId||flagged?.id||project.scenes[0]?.id;
  const ready=!!data;
  useEffect(()=>{
    if(!ready || !focusSceneId) return;
    setSceneId(focusSceneId);
    const detail=shotDetails.current;
    if(detail){detail.open=true;detail.querySelector("select")?.focus();}
  },[focusSceneId,ready]);
  return <details className="panel sound-studio" open={focusSceneId || initialScene || flagged ? true : undefined}><summary>Story memory & sequence handoff</summary>
    {query.error && <p role="alert">{query.error.message}</p>}
    {data && props && <>
      {data.previous && <p><strong>Previous approved ending · {data.previous.sequence_title}</strong><br/>{data.previous.actual}</p>}
      <details><summary>Production facts and character references ({data.facts.length})</summary>
        <label>Story fact<select value={factId} onChange={e=>setFactId(e.target.value)}><option value="">New fact</option>
          {data.facts.map(f=><option key={f.id} value={f.id}>{f.name} · revision {f.revision}</option>)}</select></label>
        <FactEditor {...props} key={factId} fact={data.facts.find(f=>f.id===factId)}/>
      </details>
      <details><summary>Plan or approve this sequence’s ending</summary><EndingEditor {...props}/></details>
      {!!selected && <details ref={shotDetails} open={focusSceneId || initialScene ? true : undefined}><summary>Attach approved facts to a shot</summary><label>Shot<select aria-label="Shot to review" value={selected} onChange={e=>setSceneId(e.target.value)}>
        {project.scenes.map(s=><option key={s.id} value={s.id}>{s.title}</option>)}</select></label>
        <ShotEditor {...props} key={selected} sceneId={selected}/></details>}
      {data.affected.length>0 && <div role="status"><p>Story sources changed for these shots. Review and reattach their facts before creating a replacement.</p>
        {data.affected.map(s=><p key={s.id}>{s.title} {s.project_id!==project.id
          ? (openStorySources || choose) && <button className="button" onClick={()=>openStorySources ? openStorySources(s.project_id,s.id) : choose?.(s.project_id,"Storyboard",s.id)}>Review sources for {s.title}</button>
          : <><button className="button" onClick={()=>{setSceneId(s.id);if(shotDetails.current){shotDetails.current.open=true;shotDetails.current.querySelector("select")?.focus();}}}>Review sources</button>
            {go && <button className="button" onClick={()=>go("Image Studio",s.id)}>Open versions</button>}</>}</p>)}</div>}
    </>}
  </details>;
}
