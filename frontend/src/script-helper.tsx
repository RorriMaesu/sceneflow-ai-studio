import {useQuery} from "@tanstack/react-query";
import {request} from "./api";
import {useRecoverableDraft,DraftNotice} from "./recoverable-draft";
import {readDraft,changed} from "./draft-store";
import type {Project} from "./types";

type Proposal={
  id:string; stale:boolean; regenerating:boolean; original_model?:string;
  body:{characters:{name:string;voice:string}[];lines:{speaker:string;text:string;scene_id?:string|null}[]};
};
export function ScriptHelper({project,act,refresh,lines}:{project:Project;act:any;refresh:()=>void;lines:{id:string}[]}){
  const base="/api/projects/"+project.id+"/script-drafts";
  const models=useQuery<any[]>({queryKey:["language-models"],queryFn:()=>request("/api/language-models")});
  const proposals=useQuery<Proposal[]>({queryKey:["script-drafts",project.id],queryFn:()=>request(base),refetchInterval:10000});
  const draft=useRecoverableDraft("script-helper."+project.id,{instruction:"",count:8,model:""},0,v=>typeof v?.instruction==="string");
  const helpers=(models.data||[]).filter(m=>!m.remote_host&&(!m.capabilities||m.capabilities.includes("completion")));
  const preferred=draft.value.model||project.settings.llm;
  const model=helpers.find(m=>m.name===preferred)?.name||helpers[0]?.name;
  const protectLines=()=>{
    for(const line of lines){
      const saved=readDraft<any>(localStorage,"script-line."+line.id,v=>typeof v?.text==="string");
      if(saved&&changed(saved.value,saved.baseline))throw new Error("Save or discard your script line drafts before requesting or applying a new script.");
    }
  };
  return <details><summary>Help me write the dialogue</summary>
    <p>Review proposed lines and their shot assignments before adding them to the script.</p>
    <DraftNotice draft={draft} savedLabel="Dialogue drafting instructions."/>
    <label>What should happen or be said?<textarea value={draft.value.instruction} maxLength={3000} onChange={e=>draft.setValue(v=>({...v,instruction:e.target.value}))}/></label>
    <label>Number of short lines<input type="number" min="1" max="40" value={draft.value.count} onChange={e=>draft.setValue(v=>({...v,count:Number(e.target.value)}))}/></label>
    <details><summary>Choose the story helper</summary><select aria-label="Dialogue story helper" value={model||""} onChange={e=>draft.setValue(v=>({...v,model:e.target.value}))}>
      {helpers.map(m=><option key={m.name}>{m.name}</option>)}</select></details>
    <button className="button" disabled={!model||draft.value.count<1||draft.value.count>40} onClick={()=>act(()=>{
      protectLines();return request(base,{model,instruction:draft.value.instruction,count:draft.value.count});
    },"Dialogue draft queued. Review it here when Activity finishes.")}>Propose dialogue</button>
    {(models.error||proposals.error)&&<p role="alert">{models.error?.message||proposals.error?.message}</p>}
    {proposals.data?.map(p=><article className="setup-tool" key={p.id}>
      <h3>{p.stale?"Outdated dialogue draft":"Review proposed dialogue"}</h3>
      {p.stale&&<p role="status">The script, cast or story changed after this draft was prepared.</p>}
      {p.body.characters.length>0&&<p>New characters: {p.body.characters.map(c=>c.name+" ("+c.voice+")").join(", ")}</p>}
      {p.body.lines.map((line,i)=><p key={i}><strong>{line.speaker||"Narrator"}:</strong> {line.text}<br/>
        {line.scene_id ? project.scenes.find(s=>s.id===line.scene_id)?.title||"Shot no longer present" : "Sequence narration"}</p>)}
      <div className="button-row">
        <button className="button primary" disabled={p.stale||p.regenerating} onClick={()=>act(async()=>{
          protectLines();try{await request(base+"/"+p.id+"/apply",{});}finally{await proposals.refetch();}
          refresh();
        },"Draft appended to your script.")}>Add these lines to my script</button>
        {p.stale&&<button className="button" disabled={p.regenerating||!model} onClick={()=>act(async()=>{
          protectLines();await request(base+"/"+p.id+"/regenerate",{model});await proposals.refetch();
        },"Replacement requested using the original dialogue instructions.")}>{p.regenerating?"Regenerating dialogue…":"Regenerate dialogue"}</button>}
        <button className="button" disabled={p.regenerating} onClick={()=>act(async()=>{await request(base+"/"+p.id+"/dismiss",{});await proposals.refetch();},"Dialogue draft dismissed.")}>Dismiss draft</button>
      </div>
    </article>)}
  </details>;
}
