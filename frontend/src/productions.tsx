import { useState,useEffect,useRef } from 'react';
import { useQuery } from '@tanstack/react-query';
import { request } from './api';
import { downloadVideo } from './download-video';
import { readDraft,changed } from './draft-store';
import { useRecoverableDraft,DraftNotice } from './recoverable-draft';

const kinds:Record<string,string>={series:'Show or series',movie:'Movie',music_video:'Music video'};

function EpisodeEditor({episode,productionId,act,refresh}:{episode:any;productionId:string;act:any;refresh:()=>void}){
  const draft=useRecoverableDraft('episode.'+episode.id,{title:episode.title,summary:episode.summary,start_state:episode.start_state,end_state:episode.end_state},episode.revision,v=>typeof v?.title==='string'&&typeof v?.summary==='string');
  const labels:Record<string,string>={title:'Title',summary:'What happens?',start_state:'Where the characters begin',end_state:'What changes by the end'};
  return <details><summary>Edit this episode or chapter</summary><DraftNotice draft={draft}/>{Object.entries(labels).map(([key,label])=><label key={key}>{label}<textarea value={(draft.value as any)[key]} maxLength={key==='title'?160:key==='summary'?4000:2000} onChange={e=>draft.setValue(v=>({...v,[key]:e.target.value}))}/></label>)}<button className="button" disabled={!draft.dirty||draft.conflict||!draft.value.title.trim()} onClick={()=>act(async()=>{const r=await request(`/api/productions/${productionId}/episodes/${episode.id}`,{...draft.value,revision:draft.revision},'PATCH');draft.adopt({title:r.title,summary:r.summary,start_state:r.start_state,end_state:r.end_state},r.revision);refresh();},'Episode details saved. Existing jobs keep their original story inputs.')}>Save episode details</button></details>;
}

function SharedGuide({production,act,refresh}:{production:any;act:any;refresh:()=>void}){
  const draft=useRecoverableDraft('production-guide.'+production.id,{canon:production.canon},production.revision,v=>typeof v?.canon==='string');
  return <details><summary>Shared story guide & continuity</summary><p>Describe the cast, world, style and facts every episode should respect. Each episode keeps its own start and end state. Saved jobs keep the guide they started with.</p><DraftNotice draft={draft}/><label>Story guide<textarea rows={6} maxLength={12000} value={draft.value.canon} onChange={e=>draft.setValue({canon:e.target.value})}/></label><button className="button" disabled={!draft.dirty||draft.conflict} onClick={()=>act(async()=>{const p=await request(`/api/productions/${production.id}/canon`,{revision:draft.revision,canon:draft.value.canon},'PATCH');draft.adopt({canon:p.canon},p.revision);refresh();},'Shared story guide saved.')}>Save story guide</button></details>;
}

function MasterAssembly({production,act,openAssembly=false}:{production:any;act:any;openAssembly?:boolean}){
  const panel=useRef<HTMLDetailsElement>(null);
  useEffect(()=>{
    if(openAssembly && panel.current){
      panel.current.open=true;
      panel.current.scrollIntoView({block:'start'});
    }
  },[openAssembly]);
  const query=useQuery({queryKey:['master',production.id],queryFn:()=>request(`/api/productions/${production.id}/master`),refetchInterval:10000});
  const [chosen,setChosen]=useState<string[]>([]);
  const data=query.data;
  return <details ref={panel}><summary>Assemble finished episodes or chapters</summary><p>Save each sequence’s finished video first. Then combine current sequences in story order. Completed render sections are reused after an interruption.</p>{query.error&&<p role="alert">{query.error.message}</p>}{data&&<>{data.episodes.map((e:any)=><label key={e.id}><input type="checkbox" checked={chosen.includes(e.id)} disabled={!e.ready} onChange={v=>setChosen(old=>v.target.checked?[...old,e.id]:old.filter(id=>id!==e.id))}/>{e.season}.{e.number} · {e.title} · {e.ready?'Ready':`Finish ${e.sequences.filter((s:any)=>!s.ready).length} sequence(s) first`}</label>)}{data.music_master&&<p>The original locked song plays once. Separate speech and effects are retained. Sequence lengths must cover the whole song; original clip sound must be muted.</p>}<button className="button primary" disabled={!chosen.length||chosen.some(id=>!data.episodes.find((e:any)=>e.id===id)?.ready)} onClick={()=>act(()=>{for(const e of data.episodes.filter((e:any)=>chosen.includes(e.id)))for(const seq of e.sequences)for(const kind of ['timeline','captions']){const r=readDraft<any>(localStorage,kind+'.'+seq.project_id,v=>!!v);if(r&&changed(r.value,r.baseline))throw new Error('Save or discard the edit and caption drafts for your chosen sequences before assembly.');}return request(`/api/productions/${production.id}/master`,{revision:data.revision,episode_ids:chosen});},'Assembly queued. Your sequence videos stay available.')}>Assemble selected parts</button>{data.exports.map((a:any)=><p key={a.id}>{a.metadata.title} · {(a.metadata.duration/60).toFixed(1)} minutes <button className="button" onClick={()=>act(()=>downloadVideo(a.id),'Finished production ready to download.')}>Download MP4</button></p>)}</>}</details>;
}

export interface ProductionSummary {
  id: string;
  title: string;
  purpose: string;
  episode_count: number;
  updated: number;
}
export function ProductionsHub({act,choose,models,focusId,productions,listError,refreshList,assembly,onSelectProduction,openEpisode,createEpisode}:{
  act:any; choose:(id:string)=>void; models:any[]; focusId:string;
  productions:ProductionSummary[]; listError?:string; refreshList:()=>void;
  assembly:boolean; onSelectProduction:(id:string)=>void;
  openEpisode:(productionId:string,episodeId:string)=>void; createEpisode:(productionId:string)=>void;
}){
  const selected=focusId;
  const detail=useQuery({queryKey:['production',selected],queryFn:()=>request('/api/productions/'+selected),enabled:!!selected,refetchInterval:10000});
  const [count,setCount]=useState(6),[season,setSeason]=useState(1),[episodeTitle,setEpisodeTitle]=useState('');
  const [model,setModel]=useState('');
  const p=detail.data;
  const refresh=()=>{detail.refetch();refreshList();};
  if (!productions.length && !focusId && !listError) return null;
  return <section id="production-planner" tabIndex={-1} className="panel sound-studio"><h2>Shows, movies & music videos</h2>
    {listError&&<p role="alert">{listError}</p>}
    <label>Open a production<select value={selected} onChange={e=>onSelectProduction(e.target.value)}><option value="">Choose a production</option>{productions.map(v=><option key={v.id} value={v.id}>{v.title} · {kinds[v.purpose]}</option>)}</select></label>
    {detail.error&&<p role="alert">{detail.error.message}</p>}
    {p&&<><h3>{p.title}</h3><p>{p.brief}</p><MasterAssembly key={p.id} production={p} act={act} openAssembly={assembly}/><SharedGuide key={p.id} production={p} act={act} refresh={refresh}/>
      <details><summary>Plan {p.purpose==='series'?'a whole season':'the chapters'}</summary><p>The Director proposes an outline for review. It creates no pictures, video or sound.</p><label>{p.purpose==='series'?'Season':'Part'}<input type="number" min="1" max="100" value={season} onChange={e=>setSeason(Number(e.target.value))}/></label><label>{p.purpose==='series'?'Episodes':'Chapters'} in this outline<input type="number" min="1" max="24" value={count} onChange={e=>setCount(Number(e.target.value))}/></label><label>Story helper<select value={model||models[0]?.name||''} onChange={e=>setModel(e.target.value)}>{models.map(m=><option key={m.name} value={m.name}>{m.name}</option>)}</select></label><button className="button" disabled={!models.length||count<1||count>24} onClick={()=>act(()=>request(`/api/productions/${p.id}/outline`,{model:model||models[0]?.name,count,season}),'Outline queued. Review it here when Activity says it is ready.')}>Propose an outline</button></details>
      {p.outlines.map((o:any)=><article className="setup-tool" key={o.id}><h3>Review proposed outline</h3>{o.body.episodes.map((e:any,i:number)=><div key={i}><strong>{i+1}. {e.title}</strong><p>{e.summary}</p><details><summary>Continuity states</summary><p>Starts: {e.start_state}</p><p>Ends: {e.end_state}</p></details></div>)}<button className="button primary" onClick={()=>act(async()=>{await request(`/api/productions/${p.id}/outlines/${o.id}/apply`,{});refresh();},'Outline added. Each episode starts with an empty sequence; no footage was queued.')}>Use this outline</button></article>)}
      {p.purpose==="series" && <button className="button" onClick={()=>createEpisode(p.id)}>Create a timed episode</button>}
      {p.episodes.map((e:any)=><article className="setup-tool" key={e.id}><h3>{p.purpose==='series'?`Season ${e.season} · Episode ${e.number}`:`Part ${e.season} · Chapter ${e.number}`} · {e.title}</h3><p>{e.summary}</p><button className="button" onClick={()=>openEpisode(p.id,e.id)}>Open episode workspace</button><EpisodeEditor episode={e} productionId={p.id} act={act} refresh={refresh}/><details><summary>Episode continuity</summary><p>Starts: {e.start_state||'Not specified'}</p><p>Ends: {e.end_state||'Not specified'}</p></details><div className="button-row">{e.sequences.map((s:any)=><button className="button" key={s.id} onClick={()=>choose(s.project_id)}>Open {s.title}</button>)}<button className="button" onClick={()=>act(async()=>{await request(`/api/productions/${p.id}/episodes/${e.id}/sequences`,{title:`Sequence ${e.sequences.length+1}`});refresh();},'Empty sequence added.')}>Add sequence</button></div></article>)}
      <details><summary>Add an episode or chapter yourself</summary><label>Season or part<input type="number" min="1" max="100" value={season} onChange={e=>setSeason(Number(e.target.value))}/></label><label>Title<input value={episodeTitle} maxLength={160} onChange={e=>setEpisodeTitle(e.target.value)}/></label><button className="button" disabled={!episodeTitle.trim()} onClick={()=>act(async()=>{const number=Math.max(0,...p.episodes.filter((e:any)=>e.season===season).map((e:any)=>e.number))+1;await request(`/api/productions/${p.id}/episodes`,{season,number,title:episodeTitle});setEpisodeTitle('');refresh();},'Episode added with an empty sequence.')}>Add to {p.purpose==='series'?'season':'part'} {season}</button></details>
    </>}
  </section>;
}

export function ProductionNavigator({projectId,choose,openEpisode}:{projectId:string;choose:(id:string)=>void;openEpisode:(productionId:string,episodeId:string)=>void}){
  const query=useQuery({queryKey:['project-production',projectId],queryFn:()=>request(`/api/projects/${projectId}/production`)});
  const p=query.data?.production;
  if(!p)return null;
  return <section className="panel sound-studio"><strong>{p.title}</strong>{query.data?.membership && <button className="button" onClick={()=>openEpisode(p.id,query.data.membership.id)}>Return to episode workspace</button>}<label>Episode / chapter / sequence<select value={projectId} onChange={e=>choose(e.target.value)}>{p.episodes.flatMap((e:any)=>e.sequences.map((s:any)=><option key={s.id} value={s.project_id}>{e.season}.{e.number} · {e.title} · {s.title}</option>))}</select></label><p>Cast voices and the story guide are shared across this production. Scenes and edits belong to the selected sequence.</p></section>;
}
