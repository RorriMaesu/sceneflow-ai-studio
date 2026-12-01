
import { useState } from 'react';
import { ScriptHelper } from './script-helper';
import { useQuery } from '@tanstack/react-query';
import { request } from './api';
import type { Asset,Project } from './types';
import { useRecoverableDraft, DraftNotice } from './recoverable-draft';

function ShotPicker({shots,value,onChange}:{shots:Project["scenes"];value:string;onChange:(id:string)=>void}){
  return <label>Dialogue placement<select aria-label="Dialogue placement" value={value} onChange={e=>onChange(e.target.value)}>
    <option value="">Sequence narration</option>
    {shots.filter(s=>!s.body.disabled||s.id===value).map(s=><option key={s.id} value={s.id}>{s.title}{s.body.disabled?" (disabled)":""}</option>)}
  </select></label>;
}

function lineForm(line:any){
  return {text:line.text as string,who:(line.cast_id||"") as string,shotId:(line.scene_id||"") as string,
    start:line.auto_timing?0:Number(line.start),auto:!!line.auto_timing};
}

function ScriptLine({line,project,cast,act,refresh,ready}:{line:any;project:Project;cast:any[];act:any;refresh:()=>void;ready:boolean}){
  const draft=useRecoverableDraft("script-line."+line.id,lineForm(line),line.revision,v=>typeof v?.text==="string"&&typeof v?.auto==="boolean");
  const {text,who,start,auto}=draft.value;
  // Older browser drafts predate the editable shot selector.
  const shotId=draft.value.shotId ?? line.scene_id ?? "";
  const change=(patch:Partial<typeof draft.value>)=>draft.setValue(v=>({...v,...patch}));
  const base="/api/projects/"+project.id+"/lines/"+line.id;
  return <article className="setup-tool">
    <DraftNotice draft={draft}/>
    <label>Script line<textarea aria-label="Script line" value={text} maxLength={600} onChange={e=>change({text:e.target.value})}/></label>
    <label>Speaker<select value={who} onChange={e=>change({who:e.target.value})}><option value="">Narrator (Ryan)</option>{cast.map(c=><option key={c.id} value={c.id}>{c.name}</option>)}</select></label>
    <ShotPicker shots={project.scenes} value={shotId} onChange={id=>change({shotId:id})}/>
    <label><input type="checkbox" checked={auto} onChange={e=>change({auto:e.target.checked,start:e.target.checked?0:Number(line.start)})}/>
      {shotId?"Time from this shot's start":"Follow the previous script line"}</label>
    {auto ? line.timing_issue ? <p role="status">{line.timing_issue}</p>
      : <p>Saved storyboard start: {Number(line.start).toFixed(2)} seconds. {shotId?"Placement follows the shot in the saved edit.":"Recordings determine the pause between lines."}</p>
      : <label>Start from sequence beginning (seconds)<input type="number" min="0" max="36000" value={start} onChange={e=>change({start:Number(e.target.value)})}/></label>}
    <div className="button-row">
      <button className="button" disabled={!draft.dirty||!text.trim()||draft.conflict} onClick={()=>act(async()=>{
        const saved=await request(base,{text,cast_id:who||null,scene_id:shotId||null,start:auto?null:start,revision:draft.revision},"PATCH");
        draft.acknowledgeSave(lineForm(saved),saved.revision);refresh();
      },"Script saved. Earlier recordings are kept.")}>Save line</button>
      <button className="button primary" disabled={draft.dirty||!ready} onClick={()=>act(async()=>{await request(base+"/speak",{});refresh();},"Speech queued. Check Activity for progress.")}>{line.selected_asset_id?"Create another take":"Create speech"}</button>
      {line.selected_asset_id&&<button className="button" disabled={draft.dirty} onClick={()=>act(()=>request(base+"/place",{asset_id:line.selected_asset_id,revision:line.revision}),"Speech placed in the edit.")}>Add to edit</button>}
    </div>
    {draft.dirty&&<p>Save your changes before creating or placing speech.</p>}
  </article>;
}

export function SoundStudio({project,act,renderMedia,goSetup}:{project:Project;act:any;renderMedia:(a?:Asset)=>React.ReactNode;goSetup:()=>void}){
  const query=useQuery({queryKey:['sound',project.id],queryFn:()=>request(`/api/projects/${project.id}/sound`),refetchInterval:5000});
  const assets=useQuery<Asset[]>({queryKey:['sound-assets',project.id],queryFn:()=>request(`/api/assets?project_id=${project.id}`),refetchInterval:5000});
  const draft=useRecoverableDraft('new-sound.'+project.id,{name:'',voice:'Ryan',language:'English',text:'',who:'',shotId:'',kind:'music',prompt:'',seconds:3,lyrics:'',instrumental:true},0,v=>typeof v?.text==='string'&&typeof v?.prompt==='string'&&typeof v?.name==='string');
  const {name,voice,language,text,who,kind,prompt,seconds,lyrics,instrumental}=draft.value;
  const change=(key:string,value:any)=>draft.setValue(v=>({...v,[key]:value}));
  const setName=(v:string)=>change('name',v),setVoice=(v:string)=>change('voice',v),setLanguage=(v:string)=>change('language',v),setText=(v:string)=>change('text',v),setWho=(v:string)=>change('who',v),setKind=(v:string)=>change('kind',v),setPrompt=(v:string)=>change('prompt',v),setSeconds=(v:number)=>change('seconds',v),setLyrics=(v:string)=>change('lyrics',v),setInstrumental=(v:boolean)=>change('instrumental',v);
  const shotId=draft.value.shotId || '';
  const [linePage,setLinePage]=useState(0);
  const data=query.data;
  const soundLimit=kind==='music' ? data?.tools.music.tested_lengths?.[instrumental?'instrumental':'vocal'] || data?.tools.music.tested_seconds : data?.tools.effects.tested_seconds;
  if(query.error)return <p role="alert">{query.error.message}<button onClick={()=>query.refetch()}>Try again</button></p>;
  if(!data)return <p role="status">Loading your sound studio…</p>;
  return <details className="panel sound-studio"><summary>Voices, music & sound</summary><p>Write dialogue, choose who speaks, then listen to each take. Sounds are added to your edit only when you choose.</p>
    <DraftNotice draft={draft} savedLabel="Start a new line or sound below. Your form is protected in this browser."/>
    {!data.tools['voices-small'].ready&&<div className="empty-inline"><p>Set up voices and run a short sample before creating speech.</p><button className="button" onClick={goSetup}>Set up voices</button></div>}
    <details><summary>Cast & voices ({data.cast.length})</summary><p>Preset voices use a consistent voice for every line. Acting instructions and voice cloning are not available in this small voice pack.</p>{data.cast.map((c:any)=><p key={c.id}><strong>{c.name}</strong> · {c.voice} · {c.language}</p>)}<div className="form-grid"><label>Character name<input value={name} maxLength={100} onChange={e=>setName(e.target.value)}/></label><label>Voice<select value={voice} onChange={e=>setVoice(e.target.value)}>{Object.entries(data.voices).map(([id,label])=><option key={id} value={id}>{id} · {String(label)}</option>)}</select></label><label>Language<select value={language} onChange={e=>setLanguage(e.target.value)}>{data.languages.map((v:string)=><option key={v}>{v}</option>)}</select></label></div><button className="button" disabled={!name.trim()} onClick={()=>act(async()=>{await request(`/api/projects/${project.id}/cast`,{name,voice,language});setName('');query.refetch();},'Character added.')}>Add character</button></details>
    <h3>Dialogue & narration</h3><ScriptHelper project={project} act={act} refresh={()=>query.refetch()} lines={data.lines}/><p>SceneFlow chooses the installed preset speech tool for dialogue, the music tool for a score or song, and the effects tool for ambience. Every request shares one graphics queue.</p><button className="button" disabled={!data.tools['voices-small'].ready||!data.lines.some((l:any)=>!l.selected_asset_id)} onClick={()=>act(()=>request(`/api/projects/${project.id}/sound/speak-missing`,{}),'Missing dialogue queued one line at a time.')}>Make all missing dialogue</button><label>New line<textarea value={text} maxLength={600} placeholder="What should the character or narrator say?" onChange={e=>setText(e.target.value)}/></label><label>Speaker<select value={who} onChange={e=>setWho(e.target.value)}><option value="">Narrator (Ryan)</option>{data.cast.map((c:any)=><option key={c.id} value={c.id}>{c.name}</option>)}</select></label><ShotPicker shots={project.scenes} value={shotId} onChange={id=>change("shotId",id)}/><button className="button" disabled={!text.trim()} onClick={()=>act(async()=>{await request(`/api/projects/${project.id}/lines`,{text,cast_id:who||null,scene_id:shotId||null});draft.setValue(current=>({...current,text:current.text===text?"":current.text}));query.refetch();},'Line added to your script.')}>Add script line</button>
    {data.lines.slice(linePage*25,linePage*25+25).map((line:any)=><ScriptLine key={line.id} line={line} project={project} cast={data.cast} act={act} refresh={()=>query.refetch()} ready={data.tools['voices-small'].ready}/>)}
    {data.lines.length>25&&<div className="button-row"><button className="button" disabled={linePage===0} onClick={()=>setLinePage(p=>p-1)}>Previous script lines</button><span>Lines {linePage*25+1}–{Math.min((linePage+1)*25,data.lines.length)} of {data.lines.length}</span><button className="button" disabled={(linePage+1)*25>=data.lines.length} onClick={()=>setLinePage(p=>p+1)}>Next script lines</button></div>}
    {data.lines.length>0 && <button className="button" disabled={data.lines.some((l:any)=>!l.selected_asset_id)} onClick={()=>act(()=>request(`/api/projects/${project.id}/sound/place-script`,{}),'Conversation added with the saved pauses. Music can duck under dialogue in Edit.')}>Add the whole conversation to edit</button>}
    <details><summary>Create music or a sound effect</summary><label>What do you need?<select value={kind} onChange={e=>{setKind(e.target.value);setSeconds(3);}}><option value="music">Music</option><option value="effects">Sound effect</option></select></label>{!data.tools[kind].ready?<p>This tool needs a sample test. <button className="button" onClick={goSetup}>Open setup</button></p>:<><p>This PC has passed cues up to {soundLimit} seconds. Longer cues need a longer sample test.</p><label>Describe the sound<textarea value={prompt} maxLength={2000} onChange={e=>setPrompt(e.target.value)}/></label><label>Length in seconds<input type="number" min="1" max={soundLimit} value={seconds} onChange={e=>setSeconds(Number(e.target.value))}/></label>{kind==='music'&&<><label><input type="checkbox" checked={instrumental} disabled={!data.tools.music.vocal} onChange={e=>setInstrumental(e.target.checked)}/> Instrumental (no singing)</label>{!data.tools.music.vocal && <p>To enable songs with vocals, run the singing sample in <button className="button" onClick={goSetup}>Setup</button>.</p>}{!instrumental&&<label>Lyrics<textarea value={lyrics} maxLength={6000} onChange={e=>setLyrics(e.target.value)}/></label>}</>}<button className="button primary" disabled={!prompt.trim()||seconds<1||seconds>soundLimit} onClick={()=>act(()=>request(`/api/projects/${project.id}/sound/cues`,{kind,prompt,seconds,lyrics,instrumental}),'Sound queued. Check Activity for progress.')}>Create {kind==='music'?'music':'sound effect'}</button></>}</details>
    <details><summary>Your sound takes</summary>{assets.data?.filter(a=>a.kind==='audio').map(a=><article className="setup-tool" key={a.id}><p>{a.metadata.role||'Sound'} · {Number(a.metadata.duration).toFixed(1)} seconds</p>{renderMedia(a)}<button className="button" onClick={()=>act(()=>request(`/api/projects/${project.id}/sound/place`,{asset_id:a.id,start:0}),'Sound added at the beginning. Adjust its position in Edit.')}>Add to edit at start</button></article>)}</details>
  </details>;
}
