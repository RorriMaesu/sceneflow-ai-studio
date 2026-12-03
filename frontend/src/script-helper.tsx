import {useState} from 'react';
import {useQuery} from '@tanstack/react-query';
import {request} from './api';
import {useRecoverableDraft,DraftNotice} from './recoverable-draft';
import {readDraft,changed} from './draft-store';

export function ScriptHelper({project, act, refresh, lines, storyServiceConnected}: {
  project: any; act: any; refresh: () => void; lines: any[]; storyServiceConnected: boolean;
}) {
  const [expanded, setExpanded] = useState(false);
  const models = useQuery<any[]>({
    queryKey: ['language-models'], queryFn: () => request('/api/language-models'),
    enabled: expanded && storyServiceConnected,
  });
  const proposals=useQuery<any[]>({queryKey:['script-drafts',project.id],queryFn:()=>request(`/api/projects/${project.id}/script-drafts`),enabled:expanded,refetchInterval:10000});
  const draft=useRecoverableDraft('script-helper.'+project.id,{instruction:'',count:8,model:''},0,v=>typeof v?.instruction==='string');
  const model=draft.value.model||project.settings.llm||models.data?.find(m=>!m.remote_host)?.name;
  const protectLines=()=>{for(const line of lines){const r=readDraft<any>(localStorage,'script-line.'+line.id,v=>typeof v?.text==='string');if(r&&changed(r.value,r.baseline))throw new Error('Save or discard your script line drafts before requesting or applying a new script.');}};
  return <details onToggle={e => setExpanded(e.currentTarget.open)}>
    <summary>Help me write the dialogue</summary>
    {!storyServiceConnected && <p>Start Ollama to request a dialogue draft. You can still review saved proposals below.</p>}<p>Get a short script draft using this sequence’s story and shared characters. Review it, add it to the script, then create voices when you are ready.</p><DraftNotice draft={draft} savedLabel="No dialogue has been added by this helper."/><label>What should happen or be said?<textarea value={draft.value.instruction} maxLength={3000} onChange={e=>draft.setValue(v=>({...v,instruction:e.target.value}))}/></label><label>Number of short lines<input type="number" min="1" max="40" value={draft.value.count} onChange={e=>draft.setValue(v=>({...v,count:Number(e.target.value)}))}/></label><details><summary>Choose the story helper</summary><select aria-label="Dialogue story helper" value={model||''} onChange={e=>draft.setValue(v=>({...v,model:e.target.value}))}>{models.data?.map(m=><option key={m.name} value={m.name}>{m.name}</option>)}</select></details><button className="button" disabled={!storyServiceConnected||!model||draft.value.count<1||draft.value.count>40} onClick={()=>act(()=>{protectLines();return request(`/api/projects/${project.id}/script-drafts`,{model,instruction:draft.value.instruction,count:draft.value.count});},'Dialogue draft queued. Review it here when Activity finishes.')}>Propose dialogue</button>{(models.error||proposals.error)&&<p role="alert">{models.error?.message||proposals.error?.message}</p>}{proposals.data?.map(p=><article className="setup-tool" key={p.id}><h3>Review proposed dialogue</h3>{p.body.characters.length>0&&<p>New characters: {p.body.characters.map((c:any)=>`${c.name} (${c.voice})`).join(', ')}</p>}{p.body.lines.map((l:any,i:number)=><p key={i}><strong>{l.speaker||'Narrator'}:</strong> {l.text}</p>)}<button className="button primary" onClick={()=>act(async()=>{protectLines();await request(`/api/projects/${project.id}/script-drafts/${p.id}/apply`,{});proposals.refetch();refresh();},'Draft appended to your script. Edit any line before creating speech.')}>Add these lines to my script</button></article>)}</details>;
}
