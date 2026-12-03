import {useState} from 'react';
import {useQuery} from '@tanstack/react-query';
import {request,useConnection} from './api';
import { RestoreProject } from './restore-project';
import type {Project,Scene} from './types';

interface ProjectBackup {
  id: string;
  title?: string;
  bytes: number;
  created: number;
}

export async function downloadBackup(id: string) {
  const ticket = await request(`/api/backups/${id}/ticket`, {});
  const link = document.createElement('a');
  link.href = useConnection.getState().url + ticket.url;
  link.download = '';
  document.body.append(link);
  link.click();
  link.remove();
}

export function BackupPanel({ project, act, onRestored }: {
  project?: Project;
  act: (task: () => Promise<unknown>, success?: string) => Promise<unknown>;
  onRestored: (project: Pick<Project, 'id' | 'title'>) => void;
}) {
  const [saving, setSaving] = useState(false);
  const backups = useQuery<ProjectBackup[]>({ queryKey: ['backups'], queryFn: () => request('/api/backups'), refetchInterval: 30000 });
  return <section className="panel settings-panel">
    <h3>Project backups</h3>
    <p>This ZIP contains the open project's scenes, media and timeline. For all episodes and sequences together, use Download whole production backup in the production library.</p>
    {project && <button type="button" className="button" disabled={saving} onClick={() => act(async () => {
      setSaving(true);
      try {
        const copy = await request(`/api/projects/${project.id}/backup`, {});
        await backups.refetch();
        await downloadBackup(copy.id);
      } finally {
        setSaving(false);
      }
    }, 'Backup saved on the studio drive. Your browser has been asked to download a copy.')}>{saving ? 'Preparing project backup…' : 'Download project backup'}</button>}
    <RestoreProject disabled={saving} onRestored={onRestored} />
    {!!backups.data?.length && <h4>Saved on this studio drive</h4>}
    {backups.data?.map(backup => <div className="setting-row" key={backup.id}>
      <span><strong>{backup.title || 'Project backup'}</strong><br/>{new Date(backup.created * 1000).toLocaleString()} · {backup.bytes < 1024 ** 2 ? Math.ceil(backup.bytes / 1024) + ' KB' : (backup.bytes / 1024 ** 2).toFixed(1) + ' MB'}</span>
      <button type="button" className="button" onClick={() => act(() => downloadBackup(backup.id), '')}>Download again</button>
    </div>)}
  </section>;
}

export function WorkflowImporter({act}:{act:any}){
  const [name,setName]=useState('');const [task,setTask]=useState('image_to_video');const [family,setFamily]=useState('Custom local workflow');const [graph,setGraph]=useState('');
  const [outputs,setOutputs]=useState('save');const [mappings,setMappings]=useState(JSON.stringify({positive_prompt:{node:'positive',input:'text'},seed:{node:'sampler',input:'seed'},width:{node:'latent',input:'width'},height:{node:'latent',input:'height'},source_image:{node:'source',input:'image'},frames:{node:'condition',input:'length'},fps:{node:'video',input:'fps'}},null,2));
  const [constraints,setConstraints]=useState(JSON.stringify({multiple:16,max_width:832,max_height:480,max_frames:81,frames_multiple:4,frames_offset:1},null,2));
  return <details className="panel"><summary>Import an API workflow · advanced mapping editor</summary><p>Import only a workflow you trust. Studio validates installed nodes, model files, mapped inputs and output nodes. Importing does not install nodes, download models, or prove that generation fits memory.</p>
    <div className="settings-grid"><label>Display name<input value={name} onChange={e=>setName(e.target.value)}/></label><label>Model family<input value={family} onChange={e=>setFamily(e.target.value)}/></label><label>Task<select value={task} onChange={e=>setTask(e.target.value)}><option value="image_to_video">Animate a starting still</option><option value="text_to_image">Generate a still</option></select></label><label>API-format workflow file<input type="file" accept=".json" onChange={e=>{const f=e.target.files?.[0];if(f)act(async()=>{if(f.size>2*1024**2)throw Error('Workflow exceeds 2 MB');setGraph(await f.text())},'Workflow loaded for mapping review.')}}/></label></div>
    <label>API workflow JSON<textarea rows={7} value={graph} onChange={e=>setGraph(e.target.value)}/></label><div className="settings-grid"><label>Input mappings<textarea rows={12} value={mappings} onChange={e=>setMappings(e.target.value)}/></label><label>Conservative limits<textarea rows={8} value={constraints} onChange={e=>setConstraints(e.target.value)}/></label></div><label>Output node IDs, separated by commas<input value={outputs} onChange={e=>setOutputs(e.target.value)}/></label>
    <button className="button primary" disabled={!name || !graph} onClick={()=>act(()=>request('/api/workflows/import',{name,family,task,graph:JSON.parse(graph),mappings:JSON.parse(mappings),constraints:JSON.parse(constraints),output_nodes:outputs.split(',').map(s=>s.trim()).filter(Boolean)}),'Workflow registered. Review its readiness in the library.')}>Validate & register workflow</button>
  </details>
}

export function SceneHistory({scene,act}:{scene:Scene;act:any}){
  const revisions=useQuery<any[]>({queryKey:['revisions',scene.id,scene.revision],queryFn:()=>request(`/api/scenes/${scene.id}/revisions`)});
  return <div><h3>Creative history</h3><p>Restore creates a new revision; active jobs keep their original inputs.</p><div className="button-row"><button className="button" onClick={()=>act(()=>request(`/api/scenes/${scene.id}/duplicate`,{}),'Scene copied with separate identifiers.')}>Duplicate scene</button><button className="button" onClick={()=>act(()=>request(`/api/scenes/${scene.id}`,{revision:scene.revision,body:{disabled:!scene.body.disabled}},'PATCH'),scene.body.disabled?'Scene enabled.':'Scene excluded from new automatic production.')}>{scene.body.disabled?'Enable scene':'Exclude from production'}</button></div>{revisions.data?.map(r=><details key={r.id}><summary>Revision {r.number} · {new Date(r.created*1000).toLocaleString()}</summary><pre style={{whiteSpace:'pre-wrap'}}>{JSON.stringify(JSON.parse(r.body),null,2)}</pre><button className="button" disabled={r.number===scene.revision} onClick={()=>act(()=>request(`/api/scenes/${scene.id}/restore/${r.number}`,{}),'Scene restored as a new revision.')}>Restore this revision</button></details>)}<p className="muted">Reference-guided masked correction is available under Takes. Outpainting and neural upscaling need a separately verified local workflow.</p></div>
}
