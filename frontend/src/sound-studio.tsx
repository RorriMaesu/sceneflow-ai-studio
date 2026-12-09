
import { useState } from 'react';
import { ScriptHelper } from './script-helper';
import { useQuery } from '@tanstack/react-query';
import { request, upload } from './api';
import type { Asset,Project } from './types';
import { useRecoverableDraft, DraftNotice } from './recoverable-draft';

const recordingName=(asset:Asset)=>asset.metadata.original_name||asset.metadata.title||`Recording ${asset.id.slice(0,8)}`;

function CastCard({member,projectId,voices,languages,act,refresh}:{member:any;projectId:string;voices:Record<string,string>;languages:string[];act:any;refresh:()=>void}){
  const [voice,setVoice]=useState(member.voice||'Ryan');
  const [language,setLanguage]=useState(member.language||'English');
  const [appearance,setAppearance]=useState(member.appearance||'');
  const dirty=voice!==(member.voice||'Ryan')||language!==(member.language||'English')||appearance!==(member.appearance||'');
  return <article className="setup-tool">
    <p><strong>{member.name}</strong>{member.role?` · ${member.role}`:''} · {member.voice} · {member.language}</p>
    {member.personality&&<p className="muted">Personality: {member.personality}</p>}
    {member.speech_style&&<p className="muted">Speech style: {member.speech_style}</p>}
    <div className="form-grid">
      <label>Voice<select value={voice} onChange={e=>setVoice(e.target.value)}>{Object.entries(voices).map(([id,label])=><option key={id} value={id}>{id} · {String(label)}</option>)}</select></label>
      <label>Language<select value={language} onChange={e=>setLanguage(e.target.value)}>{languages.map((v:string)=><option key={v}>{v}</option>)}</select></label>
    </div>
    <label>Locked visual appearance<input value={appearance} maxLength={400} placeholder="Outfit, hair, age, distinguishing visual props" onChange={e=>setAppearance(e.target.value)}/></label>
    {dirty&&<button className="button" onClick={()=>act(async()=>{await request(`/api/projects/${projectId}/cast/${member.id}`,{voice,language,appearance},'PATCH');refresh();},`Updated ${member.name}.`)}>Save character</button>}
  </article>;
}

function ScriptLine({line,projectId,cast,recordings,act,refresh,ready,expressiveReady,renderMedia}:{renderMedia:(a:Asset)=>React.ReactNode;line:any;projectId:string;cast:any[];recordings:Asset[];act:any;refresh:()=>void;ready:boolean;expressiveReady:boolean}){
  const draft=useRecoverableDraft('script-line.'+line.id,{text:line.text,who:line.cast_id||'',delivery:line.delivery||'',start:line.start,auto:!!line.auto_timing},line.revision,v=>typeof v?.text==='string'&&typeof v?.auto==='boolean');
  const {text,who,delivery,start,auto}=draft.value;
  const change=(key:string,value:any)=>draft.setValue(v=>({...v,[key]:value}));
  const setText=(v:string)=>change('text',v),setWho=(v:string)=>change('who',v),setDelivery=(v:string)=>change('delivery',v),setStart=(v:number)=>change('start',v),setAuto=(v:boolean)=>change('auto',v);
  const changed=draft.dirty;
  const [auditionId,setAudition]=useState('');
  const audition=recordings.find(a=>a.id===auditionId)||recordings.find(a=>a.id===line.selected_asset_id)||recordings[0];
  return <article className="setup-tool">
    <DraftNotice draft={draft}/>
    <label>Script line<textarea value={text} maxLength={600} onChange={e=>setText(e.target.value)}/></label>
    <div className="form-grid">
      <label>Speaker<select value={who} onChange={e=>setWho(e.target.value)}><option value="">Narrator (Ryan)</option>{cast.map(c=><option key={c.id} value={c.id}>{c.name} ({c.voice})</option>)}</select></label>
      <label>Delivery cue{expressiveReady?'':' (used with Expressive voices)'}<input value={delivery||''} maxLength={200} placeholder="e.g. Dry deadpan sarcasm, upbeat, whispered" onChange={e=>setDelivery(e.target.value)}/></label>
    </div>
    <label><input type="checkbox" checked={auto} onChange={e=>setAuto(e.target.checked)}/> Follow the previous line, with a short pause</label>
    {auto?<p>Starts at {Number(line.start).toFixed(2)} seconds. Timing updates from the actual recordings.</p>:<label>Starts at (seconds)<input type="number" min="0" max="36000" value={start} onChange={e=>setStart(Number(e.target.value))}/></label>}
    <div className="button-row"><button className="button" disabled={!changed||!text.trim()||draft.conflict} onClick={()=>act(async()=>{const r=await request(`/api/projects/${projectId}/lines/${line.id}`,{text,cast_id:who||null,scene_id:line.scene_id,delivery:delivery||'',start:auto?null:start,revision:draft.revision},'PATCH');draft.adopt({text:r.text,who:r.cast_id||'',delivery:r.delivery||'',start:r.start,auto:!!r.auto_timing},r.revision);refresh();},'Script saved. Earlier recordings are kept.')}>Save line</button>
    <button className="button primary" disabled={changed||!ready} onClick={()=>act(async()=>{await request(`/api/projects/${projectId}/lines/${line.id}/speak`,{});refresh();},'Speech queued. Check Activity for progress.')}>{line.selected_asset_id?'Create another take':'Create speech'}</button>
    {line.selected_asset_id&&<button className="button" disabled={changed||line.placed_current} onClick={()=>act(async()=>{await request(`/api/projects/${projectId}/lines/${line.id}/place`,{});refresh();},'Timeline voice updated.')}>{line.placed_current?'Current take in edit':line.placed_asset_id?'Replace voice in edit':'Add voice to edit'}</button>}</div>
    <div className="button-row"><label className="upload-label">Import recording for this line<input type="file" accept=".wav,.flac,.mp3,.m4a,.ogg" disabled={changed} onChange={e=>{
      const file=e.target.files?.[0];e.target.value='';if(file)act(async()=>{await upload(`/api/projects/${projectId}/lines/${line.id}/import-recording?revision=${line.revision}`,file);refresh();},'Recording selected. Check the placement status below.');
    }}/></label>
    {audition&&<label>Audition a take<select value={audition.id} onChange={e=>setAudition(e.target.value)}>
      {recordings.map((a,i)=><option key={a.id} value={a.id}>Take {i+1} · {recordingName(a)} · {Number(a.metadata.duration).toFixed(2)} s{a.id===line.selected_asset_id?" (current)":""}</option>)}
    </select></label>}</div>
    {audition&&<div className="take-audition"><p>{recordingName(audition)}</p>{renderMedia(audition)}
      <button className="button" disabled={changed||audition.id===line.selected_asset_id} onClick={()=>act(async()=>{
        await request(`/api/projects/${projectId}/lines/${line.id}/select-recording`,{asset_id:audition.id,revision:line.revision});refresh();
      },'Recording selected for this line.')}>Use this take</button></div>}
    {line.placed_asset_id&&!line.placed_current&&<p role="status">The edit still contains an earlier take. Record or import the current wording, then check the timeline.</p>}
    {line.picture_review_required&&<div><p role="status">Check mouth movement in this scene and review the caption text and timing before delivery.</p><button className="button" disabled={changed||!line.placed_current} onClick={()=>act(async()=>{await request(`/api/projects/${projectId}/lines/${line.id}/review-picture`,{asset_id:line.selected_asset_id,revision:line.revision});refresh();},'Picture and caption review saved.')}>Mark picture and captions reviewed</button></div>}
    {changed&&<p>Save your changes before creating or placing speech.</p>}
  </article>;
}

export function SoundStudio({project, act, renderMedia, goSetup, storyServiceConnected}: {
  project: Project; act: any; renderMedia: (a?: Asset) => React.ReactNode; goSetup: () => void;
  storyServiceConnected: boolean;
}) {
  const query=useQuery({queryKey:['sound',project.id],queryFn:()=>request(`/api/projects/${project.id}/sound`),refetchInterval:5000});
  const assets=useQuery<Asset[]>({queryKey:['sound-assets',project.id],queryFn:()=>request(`/api/assets?project_id=${project.id}`),refetchInterval:5000});
  const draft=useRecoverableDraft('new-sound.'+project.id,{name:'',role:'',appearance:'',voice:'Ryan',language:'English',text:'',delivery:'',who:'',kind:'music',prompt:'',seconds:3,lyrics:'',instrumental:true},0,v=>typeof v?.text==='string'&&typeof v?.prompt==='string'&&typeof v?.name==='string');
  const {name,role,appearance,voice,language,text,delivery,who,kind,prompt,seconds,lyrics,instrumental}=draft.value;
  const change=(key:string,value:any)=>draft.setValue(v=>({...v,[key]:value}));
  const setName=(v:string)=>change('name',v),setRole=(v:string)=>change('role',v),setAppearance=(v:string)=>change('appearance',v),setVoice=(v:string)=>change('voice',v),setLanguage=(v:string)=>change('language',v),setText=(v:string)=>change('text',v),setDelivery=(v:string)=>change('delivery',v),setWho=(v:string)=>change('who',v),setKind=(v:string)=>change('kind',v),setPrompt=(v:string)=>change('prompt',v),setSeconds=(v:number)=>change('seconds',v),setLyrics=(v:string)=>change('lyrics',v),setInstrumental=(v:boolean)=>change('instrumental',v);
  const [linePage,setLinePage]=useState(0);
  const data=query.data;
  const soundLimit=kind==='music' ? data?.tools.music.tested_lengths?.[instrumental?'instrumental':'vocal'] || data?.tools.music.tested_seconds : data?.tools.effects.tested_seconds;
  if(query.error)return <p role="alert">{query.error.message}<button onClick={()=>query.refetch()}>Try again</button></p>;
  if(!data)return <p role="status">Loading your sound studio…</p>;
  const expressiveReady=!!data.tools['voices-expressive']?.ready;
  const voiceReady=!!(expressiveReady||data.tools['voices-small']?.ready);
  return <details className="panel sound-studio"><summary>Voices, music & sound</summary><p>Place a line once. A new selected recording updates its placed voice and linked captions.</p>
    <DraftNotice draft={draft} savedLabel="Start a new line or sound below. Your form is protected in this browser."/>
    {!voiceReady&&<div className="empty-inline"><p>Set up voices and run a short sample before creating speech.</p><button className="button" onClick={goSetup}>Set up voices</button></div>}
    <details><summary>Cast &amp; character bible ({data.cast.length})</summary>
      <p>{expressiveReady?'Expressive voices are ready — character voices and acting delivery cues are active.':'Preset voices keep a consistent voice per character. Install Expressive voices in Setup to activate per-line acting cues.'}</p>
      {data.cast.map((c:any)=><CastCard key={c.id} member={c} projectId={project.id} voices={data.voices} languages={data.languages} act={act} refresh={()=>query.refetch()}/>)}
      <div className="form-grid"><label>Character name<input value={name} maxLength={100} onChange={e=>setName(e.target.value)}/></label><label>Role<input value={role||''} maxLength={40} placeholder="e.g. lead, foil, boss" onChange={e=>setRole(e.target.value)}/></label><label>Voice<select value={voice} onChange={e=>setVoice(e.target.value)}>{Object.entries(data.voices).map(([id,label])=><option key={id} value={id}>{id} · {String(label)}</option>)}</select></label><label>Language<select value={language} onChange={e=>setLanguage(e.target.value)}>{data.languages.map((v:string)=><option key={v}>{v}</option>)}</select></label></div>
      <label>Visual appearance<input value={appearance||''} maxLength={400} placeholder="Consistent outfit, hair, props kept across scenes" onChange={e=>setAppearance(e.target.value)}/></label>
      <button className="button" disabled={!name.trim()} onClick={()=>act(async()=>{await request(`/api/projects/${project.id}/cast`,{name,role:role||'',appearance:appearance||'',voice,language});setName('');setRole('');setAppearance('');query.refetch();},'Character added.')}>Add character</button>
    </details>
    <h3>Dialogue & narration</h3><ScriptHelper storyServiceConnected={storyServiceConnected} project={project} act={act} refresh={()=>query.refetch()} lines={data.lines}/><p>SceneFlow chooses {expressiveReady?'Expressive voices (with acting cues)':'the installed preset voice tool'} for dialogue, the music tool for a score or song, and the effects tool for ambience. Every request shares one graphics queue.</p><button className="button" disabled={!voiceReady||!data.lines.some((l:any)=>!l.selected_asset_id)} onClick={()=>act(()=>request(`/api/projects/${project.id}/sound/speak-missing`,{}),'Missing dialogue queued one line at a time.')}>Make all missing dialogue</button><label>New line<textarea value={text} maxLength={600} placeholder="What should the character or narrator say?" onChange={e=>setText(e.target.value)}/></label><div className="form-grid"><label>Speaker<select value={who} onChange={e=>setWho(e.target.value)}><option value="">Narrator (Ryan)</option>{data.cast.map((c:any)=><option key={c.id} value={c.id}>{c.name} ({c.voice})</option>)}</select></label><label>Delivery cue<input value={delivery||''} maxLength={200} placeholder="e.g. Deadpan sarcasm, excited, whispered" onChange={e=>setDelivery(e.target.value)}/></label></div><button className="button" disabled={!text.trim()} onClick={()=>act(async()=>{await request(`/api/projects/${project.id}/lines`,{text,delivery:delivery||'',cast_id:who||null});setText('');setDelivery('');query.refetch();},'Line added to your script.')}>Add script line</button>
    {data.lines.slice(linePage*25,linePage*25+25).map((line:any)=><ScriptLine key={line.id} line={line} projectId={project.id} cast={data.cast}
      recordings={(assets.data||[]).filter(a=>a.id===line.selected_asset_id||(a.metadata.script_line_id===line.id&&a.metadata.script_revision===line.revision)).sort((a,b)=>a.created-b.created)}
      act={act} renderMedia={renderMedia} refresh={()=>{query.refetch();assets.refetch();}} ready={voiceReady} expressiveReady={expressiveReady}/>)}
    {data.lines.length>25&&<div className="button-row"><button className="button" disabled={linePage===0} onClick={()=>setLinePage(p=>p-1)}>Previous script lines</button><span>Lines {linePage*25+1}–{Math.min((linePage+1)*25,data.lines.length)} of {data.lines.length}</span><button className="button" disabled={(linePage+1)*25>=data.lines.length} onClick={()=>setLinePage(p=>p+1)}>Next script lines</button></div>}
    {data.lines.length>0 && <button className="button" disabled={data.lines.some((l:any)=>!l.selected_asset_id)} onClick={()=>act(()=>request(`/api/projects/${project.id}/sound/place-script`,{}),'Conversation added with the saved pauses. Music can duck under dialogue in Edit.')}>Add the whole conversation to edit</button>}
    <details><summary>Create music or a sound effect</summary><label>What do you need?<select value={kind} onChange={e=>{setKind(e.target.value);setSeconds(3);}}><option value="music">Music</option><option value="effects">Sound effect</option></select></label>{!data.tools[kind].ready?<p>This tool needs a sample test. <button className="button" onClick={goSetup}>Open setup</button></p>:<><p>This PC has passed cues up to {soundLimit} seconds. Longer cues need a longer sample test.</p><label>Describe the sound<textarea value={prompt} maxLength={2000} onChange={e=>setPrompt(e.target.value)}/></label><label>Length in seconds<input type="number" min="1" max={soundLimit} value={seconds} onChange={e=>setSeconds(Number(e.target.value))}/></label>{kind==='music'&&<><label><input type="checkbox" checked={instrumental} disabled={!data.tools.music.vocal} onChange={e=>setInstrumental(e.target.checked)}/> Instrumental (no singing)</label>{!data.tools.music.vocal && <p>To enable songs with vocals, run the singing sample in <button className="button" onClick={goSetup}>Setup</button>.</p>}{!instrumental&&<label>Lyrics<textarea value={lyrics} maxLength={6000} onChange={e=>setLyrics(e.target.value)}/></label>}</>}<button className="button primary" disabled={!prompt.trim()||seconds<1||seconds>soundLimit} onClick={()=>act(()=>request(`/api/projects/${project.id}/sound/cues`,{kind,prompt,seconds,lyrics,instrumental}),'Sound queued. Check Activity for progress.')}>Create {kind==='music'?'music':'sound effect'}</button></>}</details>
    <details><summary>Your sound takes</summary>{assets.data?.filter(a=>a.kind==='audio').map(a=><article className="setup-tool" key={a.id}><p>{recordingName(a)} · {a.metadata.role||'Sound'} · {Number(a.metadata.duration).toFixed(1)} seconds</p>{renderMedia(a)}<button className="button" onClick={()=>act(()=>request(`/api/projects/${project.id}/sound/place`,{asset_id:a.id,start:0}),'Sound added at the beginning. Adjust its position in Edit.')}>Add to edit at start</button></article>)}</details>
  </details>;
}
