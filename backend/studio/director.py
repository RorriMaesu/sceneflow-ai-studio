import asyncio
import json
import logging
from typing import Literal

import httpx
from pydantic import BaseModel,ConfigDict,Field,ValidationError,model_validator

from .config import settings
from .resources import resources
from .store import Conflict,db,encode,now,uid

log=logging.getLogger('studio.director')


VOICE_LIST = ('Ryan', 'Aiden', 'Vivian', 'Serena', 'Dylan', 'Eric', 'Uncle_Fu', 'Ono_Anna', 'Sohee')
VOICE_PATTERN = '^(Ryan|Aiden|Vivian|Serena|Dylan|Eric|Uncle_Fu|Ono_Anna|Sohee)$'
VoiceLiteral = Literal['Ryan', 'Aiden', 'Vivian', 'Serena', 'Dylan', 'Eric', 'Uncle_Fu', 'Ono_Anna', 'Sohee']
TransitionLiteral = Literal['cut', 'fade', 'dissolve']


class CharacterProfile(BaseModel):
    model_config=ConfigDict(extra='forbid')
    name:str=Field(min_length=1,max_length=100)
    role:str=Field(default='supporting',max_length=40)
    appearance:str=Field(default='',max_length=400)
    personality:str=Field(default='',max_length=300)
    speech_style:str=Field(default='',max_length=200)
    voice:str=Field(default='Ryan',max_length=40)
    language:str=Field(default='English',max_length=40)


class DialogueLine(BaseModel):
    model_config=ConfigDict(extra='forbid')
    speaker:str=Field(default='',max_length=100)
    text:str=Field(default='',max_length=600)
    delivery:str=Field(default='',max_length=200)


class PlannedScene(BaseModel):
    model_config=ConfigDict(extra='forbid')
    title:str=Field(min_length=1,max_length=160)
    summary:str=Field(min_length=1,max_length=2000)
    image_prompt:str=Field(min_length=10,max_length=6000)
    video_prompt:str=Field(min_length=10,max_length=6000)
    negative_prompt:str=Field(default='',max_length=2000)
    duration:float=Field(default=3.5,ge=1,le=5)
    start_state:str=Field(default='',max_length=1000)
    end_state:str=Field(default='',max_length=1000)
    transition:TransitionLiteral='cut'
    characters_on_screen:list[str]=Field(default_factory=list,max_length=8)
    dialogue:list[DialogueLine]=Field(default_factory=list,max_length=4)
    narration:str=Field(default='',max_length=600)
    sound_effect:str=Field(default='',max_length=500)


class StoryPlan(BaseModel):
    model_config=ConfigDict(extra='forbid')
    title:str=Field(max_length=160)
    synopsis:str=Field(max_length=4000)
    style_guide:str=Field(max_length=5000)
    music_prompt:str=Field(default='',max_length=500)
    characters:list[CharacterProfile]=Field(default_factory=list,max_length=8)
    scenes:list[PlannedScene]=Field(min_length=1,max_length=240)


class OutlineScene(BaseModel):
    model_config=ConfigDict(extra='forbid')
    title:str=Field(min_length=1,max_length=160)
    summary:str=Field(min_length=1,max_length=1000)
    characters_on_screen:list[str]=Field(default_factory=list,max_length=8)


class Outline(BaseModel):
    model_config=ConfigDict(extra='forbid')
    synopsis:str=Field(max_length=2000)
    style_guide:str=Field(max_length=3000)
    music_prompt:str=Field(default='',max_length=500)
    characters:list[CharacterProfile]=Field(default_factory=list,max_length=8)
    scenes:list[OutlineScene]=Field(min_length=1,max_length=240)


# Strict wire schemas for local Ollama GBNF structured output in TV dialogue mode.
# Every required field has no default so local LLMs cannot omit characters[] or dialogue[].
class WireDialogueCharacter(BaseModel):
    model_config=ConfigDict(extra='forbid')
    name:str=Field(min_length=1,max_length=100)
    role:str=Field(min_length=1,max_length=40)
    appearance:str=Field(min_length=1,max_length=400)
    personality:str=Field(min_length=1,max_length=300)
    speech_style:str=Field(min_length=1,max_length=200)
    voice:VoiceLiteral


class WireDialogueLine(BaseModel):
    model_config=ConfigDict(extra='forbid')
    speaker:str=Field(max_length=100)
    text:str=Field(max_length=600)
    delivery:str=Field(max_length=200)


class WireDialogueOutlineScene(BaseModel):
    model_config=ConfigDict(extra='forbid')
    title:str=Field(min_length=1,max_length=160)
    summary:str=Field(min_length=1,max_length=1000)
    characters_on_screen:list[str]=Field(max_length=8)


class WireDialogueOutline(BaseModel):
    model_config=ConfigDict(extra='forbid')
    synopsis:str=Field(min_length=1,max_length=2000)
    style_guide:str=Field(min_length=1,max_length=3000)
    music_prompt:str=Field(max_length=500)
    characters:list[WireDialogueCharacter]=Field(min_length=2,max_length=6)
    scenes:list[WireDialogueOutlineScene]=Field(min_length=1,max_length=240)


class WireDialogueScene(BaseModel):
    model_config=ConfigDict(extra='forbid')
    title:str=Field(min_length=1,max_length=160)
    summary:str=Field(min_length=1,max_length=2000)
    image_prompt:str=Field(min_length=10,max_length=6000)
    video_prompt:str=Field(min_length=10,max_length=6000)
    duration:float
    characters_on_screen:list[str]=Field(max_length=8)
    dialogue:list[WireDialogueLine]=Field(max_length=4)
    sound_effect:str=Field(max_length=500)


def _clamp_scenes_durations(data):
    if isinstance(data, dict) and isinstance(data.get('scenes'), list):
        fixed = []
        for sc in data['scenes']:
            if isinstance(sc, dict) and 'duration' in sc:
                try:
                    sc = {**sc, 'duration': max(1.0, min(5.0, float(sc['duration'])))}
                except (TypeError, ValueError):
                    sc = {**sc, 'duration': 3.5}
            fixed.append(sc)
        return {**data, 'scenes': fixed}
    return data


class WireDialogueBatch(BaseModel):
    model_config=ConfigDict(extra='forbid')
    scenes:list[WireDialogueScene]=Field(min_length=1,max_length=16)


class BatchScenesPlan(BaseModel):
    """Forgiving parser for 4-scene detail batches when Ollama uses strict WireDialogueBatch GBNF format."""
    model_config=ConfigDict(extra='ignore')
    music_prompt:str=Field(default='',max_length=500)
    characters:list[CharacterProfile]=Field(default_factory=list,max_length=8)
    scenes:list[PlannedScene]=Field(min_length=1,max_length=16)

    @model_validator(mode='before')
    @classmethod
    def clamp_durations(cls, data):
        return _clamp_scenes_durations(data)


class FullScenesPlan(StoryPlan):
    """Forgiving parser for <=4 scene full plans when Ollama uses strict WireDialogueFullPlan GBNF format."""
    model_config=ConfigDict(extra='ignore')

    @model_validator(mode='before')
    @classmethod
    def clamp_durations(cls, data):
        return _clamp_scenes_durations(data)


class WireDialogueFullPlan(BaseModel):
    model_config=ConfigDict(extra='forbid')
    title:str=Field(min_length=1,max_length=160)
    synopsis:str=Field(min_length=1,max_length=4000)
    style_guide:str=Field(min_length=1,max_length=5000)
    music_prompt:str=Field(max_length=500)
    characters:list[WireDialogueCharacter]=Field(min_length=2,max_length=6)
    scenes:list[WireDialogueScene]=Field(min_length=1,max_length=16)


class DirectorAction(BaseModel):
    model_config=ConfigDict(extra='forbid')
    action:str=Field(pattern='^(create_scene|revise_scene|style_guide|regenerate_still|regenerate_video|review_still|review_video|pause_production|resume_production)$')
    scene_id:str|None=None
    title:str|None=Field(default=None,max_length=160)
    summary:str|None=Field(default=None,max_length=2000)
    image_prompt:str|None=Field(default=None,max_length=6000)
    video_prompt:str|None=Field(default=None,max_length=6000)
    value:str|None=Field(default=None,max_length=5000)
    duration:float|None=Field(default=None,ge=1,le=5)
    seed:int|None=Field(default=None,ge=0,lt=2**63)
    image_workflow:str|None=Field(default=None,max_length=100)
    video_workflow:str|None=Field(default=None,max_length=100)
    negative_prompt:str|None=Field(default=None,max_length=2000)
    narration:str|None=Field(default=None,max_length=600)
    sound_effect:str|None=Field(default=None,max_length=240)

    @model_validator(mode='after')
    def matching_fields(self):
        creative={'title','summary','image_prompt','video_prompt','negative_prompt','duration','seed','image_workflow','video_workflow','narration','sound_effect'}
        allowed={'action'}|((creative|({'scene_id'} if self.action=='revise_scene' else set())) if self.action in ['create_scene','revise_scene'] else {'value'} if self.action=='style_guide' else set() if self.action in ['pause_production','resume_production'] else {'scene_id'})
        unexpected=set(self.model_dump(exclude_none=True))-allowed
        if unexpected:raise ValueError(f"{self.action} cannot carry {', '.join(sorted(unexpected))}. Use revise_scene for setting or prompt edits; generation commands contain only their target scene ID.")
        if self.action not in ['create_scene','style_guide','pause_production','resume_production'] and not self.scene_id:raise ValueError('Use an exact scene ID for this action.')
        return self


class DirectorReply(BaseModel):
    model_config=ConfigDict(extra='forbid')
    reply:str=Field(min_length=1,max_length=12000)
    actions:list[DirectorAction]=Field(default_factory=list,max_length=12)


class CreativeAction(DirectorAction):
    action:str=Field(pattern='^(create_scene|revise_scene|style_guide)$')


class CreativeReply(DirectorReply):
    actions:list[CreativeAction]=Field(default_factory=list,max_length=12)


def migrate():
    db.execute('CREATE TABLE IF NOT EXISTS proposals(id TEXT PRIMARY KEY,project_id TEXT,job_id TEXT,kind TEXT,base_revision INTEGER,scene_revisions TEXT,body TEXT,status TEXT,created REAL)')
    db.execute('CREATE TABLE IF NOT EXISTS director_commands(id TEXT PRIMARY KEY,project_id TEXT,scene_id TEXT,operation TEXT,target_revision INTEGER,inputs TEXT,status TEXT,error TEXT,created REAL)')


def context(project,selected=None):
    from .adapters import registry
    from .productions import membership
    from .music_planning import context as music_context
    member=membership(project['id'],db)
    shared={k:member[k] for k in ['production_title','purpose','canon_revision','season','number','title','start_state','end_state']} if member else None
    if shared:shared['canon']=member['canon'][:6000]
    # A compact scene index preserves identity without sending every full prompt.
    ordered=sorted(project['scenes'],key=lambda s:s['id']!=selected)
    index=[{'id':s['id'],'revision':s['revision'],'title':s['title'][:80],'summary':s['body'].get('summary','')[:70]} for s in ordered[:120]]
    detailed=[s for s in project['scenes'] if s['id']==selected][:1]
    return {'music':music_context(project['id'],db),'shared_production':shared,'title':project['title'],'brief':project['brief'][:3000],'style_guide':project['settings'].get('style_guide','')[:1500],'characters':str(project['settings'].get('characters',[]))[:1000],'scene_index':index,'visual_rules':project['settings'].get('visual_rules','')[:1500],'reference_asset_ids':project['settings'].get('reference_asset_ids',[]),'production_mode':project['mode'],'selected_assets':[{'scene_id':s['id'],'still':s['selected_image_id'],'video':s['selected_video_id']} for s in ordered[:120]],'available_workflows':[{'id':w['id'],'task':w['task'],'status':w['status']} for w in registry.list()],'omitted_scenes':max(0,len(ordered)-120),'selected_scenes':[{'id':s['id'],'body':{k:str(v)[:1200] for k,v in s['body'].items() if k in ['summary','image_prompt','video_prompt']}} for s in detailed]}


async def model_details(model,client=None):
    async def fetch(c):
        tags=(await c.get(settings['ollama_url']+'/api/tags')).json().get('models',[])
        selected=next((item for item in tags if item['name']==model),None)
        if not selected:
            raise ValueError('The selected language model is not installed. Choose one shown in the local model selector.')
        if selected.get('remote_host') or selected.get('remote_model') or model.endswith('-cloud') or ':cloud' in model:
            raise ValueError('Choose a model installed on this computer. Cloud inference is disabled in Studio.')
        response=await c.post(settings['ollama_url']+'/api/show',json={'model':model})
        response.raise_for_status()
        return {**selected,'capabilities':response.json().get('capabilities',[])}
    if client:
        return await fetch(client)
    async with httpx.AsyncClient(timeout=20, trust_env=False) as c:
        return await fetch(c)


async def llm_models():
    async with httpx.AsyncClient(timeout=20, trust_env=False) as c:
        response=await c.get(settings['ollama_url']+'/api/tags');response.raise_for_status()
        results=await asyncio.gather(*(model_details(m['name'],c) for m in response.json().get('models',[])),return_exceptions=True)
        return [result for result in results if isinstance(result,dict)]


async def prepare_gpu(client,model):
    details=await model_details(model,client)
    if 'completion' not in details['capabilities']:
        raise ValueError('This installed model does not support text generation.')
    loaded=await client.get(settings['ollama_url']+'/api/ps');loaded.raise_for_status()
    if loaded.json().get('models'):
        return 'Waiting for an existing Ollama session to unload. Studio will not evict it.'
    try:
        response=await client.get(settings['comfy_url']+'/queue',timeout=5)
        response.raise_for_status();queue=response.json()
        if queue.get('queue_running') or queue.get('queue_pending'):
            return 'Your Director request is waiting for a safe GPU window after the current ComfyUI work.'
        history=(await client.get(settings['comfy_url']+'/history',params={'max_items':1})).json()
        latest=next(iter(history.values()),{})
        prompt=latest.get('prompt',[])
        if len(prompt)>3 and prompt[3].get('sceneflow',{}).get('job_id'):
            # Release cached Studio weights only after rechecking that the backend is idle.
            fresh=(await client.get(settings['comfy_url']+'/queue')).json()
            if not fresh.get('queue_running') and not fresh.get('queue_pending'):
                await client.post(settings['comfy_url']+'/free',json={'unload_models':True,'free_memory':True})
                need_vram=details['size']+settings['vram_reserve_mb']*1024**2
                for _ in range(20):
                    cur_gpu=resources().get('gpu')
                    if not cur_gpu or cur_gpu['free']>=need_vram:
                        break
                    await asyncio.sleep(0.2)
    except httpx.HTTPError:
        pass
    telemetry=resources();gpu=telemetry.get('gpu')
    if gpu and gpu['free'] < details['size']+settings['vram_reserve_mb']*1024**2:
        return 'Not enough free GPU memory for this selected model. Release idle model memory or choose a smaller installed model.'
    if not gpu:
        return 'GPU memory could not be measured. Studio is waiting rather than loading another large model blindly.'
    return None


async def structured(client,model,messages,schema,options=None):
    conversation=list(messages)
    opts=dict(options or {})
    format_schema=opts.pop('_format_schema',None)
    wire=(format_schema or schema).model_json_schema()
    for attempt in range(2):
        response=await client.post(settings['ollama_url']+'/api/chat',json={'model':model,'messages':conversation,'format':wire,'stream':False,'think':False,'keep_alive':'5m','options':{'temperature':.55,'num_ctx':12288,'num_predict':5000,**opts}},timeout=600)
        response.raise_for_status()
        value=response.json().get('message',{}).get('content','').strip()
        if value.startswith('```'):
            lines=value.splitlines()
            if len(lines)>=3 and lines[-1].strip().startswith('```'):
                value='\n'.join(lines[1:-1]).strip()
        try:
            return schema.model_validate_json(value)
        except (ValidationError,ValueError) as error:
            log.warning('Director structured output failed (attempt %s, model %s, schema %s): %s', attempt+1, model, schema.__name__, str(error)[:400])
            if attempt:
                raise ValueError('The local model returned invalid structured output twice. No project changes were applied.') from error
            conversation += [{'role':'assistant','content':value[:6000]},{'role':'user','content':'Return only valid JSON matching the supplied schema. Correct this validation error: '+str(error)[:1000]}]
    raise ValueError('The model did not return a valid plan.')


async def unload(client,model):
    response=await client.post(settings['ollama_url']+'/api/generate',json={'model':model,'keep_alive':0,'stream':False},timeout=60)
    response.raise_for_status()
    for _ in range(15):
        loaded=(await client.get(settings['ollama_url']+'/api/ps')).json().get('models',[])
        if not any(m.get('name')==model or m.get('model')==model for m in loaded):
            return True
        await asyncio.sleep(1)
    raise ValueError('Ollama did not confirm unloading the Studio model. Generation will wait for safe resources.')


def add_proposal(project,job_id,kind,body,snapshot=None):
    migrate()
    identifier=uid()
    revisions=(snapshot or {}).get('scene_revisions',{s['id']:s['revision'] for s in project['scenes']})
    base=(snapshot or {}).get('base_revision',project['revision'])
    db.execute('INSERT INTO proposals VALUES(?,?,?,?,?,?,?,?,?)',(identifier,project['id'],job_id,kind,base,encode(revisions),encode(body),'pending',now()))
    db.event('director.proposal',{'project_id':project['id'],'proposal_id':identifier})
    return identifier


def apply_proposal(identifier):
    changed=[]
    with db.connect(True) as con:
        row=con.execute('SELECT * FROM proposals WHERE id=?',(identifier,)).fetchone()
        if not row or row['status']!='pending':
            raise Conflict('This proposal is missing or has already been applied.')
        proposal=dict(row);project=dict(con.execute('SELECT * FROM projects WHERE id=?',(row['project_id'],)).fetchone())
        if project['revision']!=proposal['base_revision']:
            raise Conflict('The project changed. Request a fresh proposal before applying it.')
        revisions=json.loads(proposal['scene_revisions']);body=json.loads(proposal['body']);config=json.loads(project['settings'])
        scenes={r['id']:dict(r) for r in con.execute('SELECT * FROM scenes WHERE project_id=?',(project['id'],))}
        creates=[];edits=[];commands=[];plan_characters=[]
        if proposal['kind']=='plan':
            plan=StoryPlan.model_validate(body)
            if {k:v['revision'] for k,v in scenes.items()}!=revisions:
                raise Conflict('The storyboard changed while planning. Review a fresh plan.')
            creates=[(s.title,s.model_dump(exclude={'title'})) for s in plan.scenes]
            config.update(style_guide=plan.style_guide,synopsis=plan.synopsis)
            if plan.music_prompt.strip():
                config['music_prompt']=plan.music_prompt.strip()
            if plan.characters:
                plan_characters=[c.model_dump() for c in plan.characters]
                config['characters']=plan_characters
        else:
            job=con.execute('SELECT snapshot FROM jobs WHERE id=?',(proposal['job_id'],)).fetchone()
            operations_allowed=bool(job and json.loads(job['snapshot']).get('allow_operations'))
            for action in DirectorReply.model_validate(body).actions:
                if action.action not in ['create_scene','revise_scene','style_guide'] and not operations_allowed:raise ValueError('This request allowed creative edits only. Enable generation and queue proposals before requesting an operation.')
                values=action.model_dump(exclude_none=True)
                creative={k:v for k,v in values.items() if k in ['summary','image_prompt','video_prompt','negative_prompt','duration','seed','image_workflow','video_workflow','narration','sound_effect']}
                from .validation import scene_body
                scene_body(creative)
                for field,task in [('image_workflow','text_to_image'),('video_workflow','image_to_video')]:
                    if creative.get(field):
                        from .adapters import registry
                        entry=registry.get(creative[field])
                        if entry['status']!='ready' or entry['task']!=task:raise ValueError('The proposed workflow is not available for this stage.')
                if action.action=='create_scene':
                    creates.append((action.title or 'New scene',creative))
                elif action.action=='revise_scene':
                    scene=scenes.get(action.scene_id)
                    if not scene or scene['revision']!=revisions.get(action.scene_id) or any(e[0]['id']==scene['id'] for e in edits):
                        raise Conflict('A proposed scene changed or appears twice. No changes were applied.')
                    edits.append((scene,action.title or scene['title'],{**json.loads(scene['body']),**creative}))
                elif action.action=='style_guide':
                    config['style_guide']=action.value or ''
                elif action.action in ['pause_production','resume_production']:
                    if action.scene_id:raise ValueError('Pause and resume are project operations; do not attach a scene ID.')
                    commands.append((None,action.action))
                else:
                    scene=scenes.get(action.scene_id)
                    if not scene or scene['revision']!=revisions.get(action.scene_id):raise Conflict('An operational target changed. Request a fresh proposal.')
                    if action.action.startswith('review_') and not scene['selected_image_id' if action.action=='review_still' else 'selected_video_id']:raise ValueError('Select a take before requesting its visual review.')
                    commands.append((scene['id'],action.action))
        if len(set(commands))!=len(commands):raise ValueError('The proposal repeats the same production command.')
        if any(op=='pause_production' for _,op in commands) and len(commands)>1:raise ValueError('Apply a pause separately from other production commands.')
        position=max((s['position'] for s in scenes.values()),default=-1)+1
        for title,body in creates:
            sid,rid=uid(),uid();data={'summary':'','image_prompt':'','video_prompt':'','negative_prompt':'','duration':3,'seed':26102026,'locked':False,**body}
            con.execute('INSERT INTO scenes(id,project_id,title,position,revision,revision_id,body,created,updated) VALUES(?,?,?,?,?,?,?,?,?)',(sid,project['id'],title,position,1,rid,encode(data),now(),now()))
            con.execute('INSERT INTO scene_revisions VALUES(?,?,?,?,?)',(rid,sid,1,encode({'title':title,**data}),now()));position+=1
        for scene,title,data in edits:
            rid=uid();revision=scene['revision']+1
            con.execute('UPDATE scenes SET title=?,body=?,revision=?,revision_id=?,updated=? WHERE id=?',(title,encode(data),revision,rid,now(),scene['id']))
            con.execute('INSERT INTO scene_revisions VALUES(?,?,?,?,?)',(rid,scene['id'],revision,encode({'title':title,**data}),now()));changed.append(scene['id'])
        con.execute('UPDATE projects SET settings=?,revision=revision+1,updated=? WHERE id=?',(encode(config),now(),project['id']))
        for scene_id,operation in commands:
            target=con.execute('SELECT revision FROM scenes WHERE id=?',(scene_id,)).fetchone()[0] if scene_id else project['revision']+1
            selected=con.execute('SELECT selected_image_id,selected_video_id FROM scenes WHERE id=?',(scene_id,)).fetchone() if scene_id else None
            aid=selected['selected_image_id' if operation=='review_still' else 'selected_video_id'] if selected and operation.startswith('review_') else None
            con.execute('INSERT INTO director_commands VALUES(?,?,?,?,?,?,?,?,?)',(uid(),project['id'],scene_id,operation,target,encode({'project_revision':project['revision']+1,'asset_id':aid}),'pending',None,now()))
        con.execute("UPDATE proposals SET status='applied' WHERE id=?",(identifier,))
    if plan_characters:
        from . import script_audio
        script_audio.sync_cast(project['id'], plan_characters)
    from .production import supersede_pending
    for scene_id in changed:
        supersede_pending(scene_id)
    db.event('director.applied',{'project_id':project['id'],'proposal_id':identifier})
    return db.project(project['id'])


async def run_commands():
    """Persisted, user-reviewed operations run at dispatcher boundaries."""
    from .production import pause,produce
    row=db.one("SELECT * FROM director_commands WHERE status='pending' ORDER BY created LIMIT 1")
    if not row:return
    claimed=db.execute("UPDATE director_commands SET status='running' WHERE id=? AND status='pending'",(row['id'],))
    if not claimed:return
    try:
        scene=db.scene(row['scene_id']) if row['scene_id'] else None
        project=db.project(row['project_id'])
        inputs=json.loads(row['inputs'])
        if project['revision']!=inputs['project_revision']:raise Conflict('Project settings changed after approval. Request a fresh operation.')
        if (scene['revision'] if scene else project['revision'])!=row['target_revision']:raise Conflict('The reviewed target changed. Request a new proposal; nothing was launched.')
        if row['operation'] in ['pause_production','resume_production']:pause(project['id'],row['operation']=='pause_production')
        elif row['operation'].startswith('regenerate_'):
            from .adapters import registry
            if not registry.info:await registry.discover()
            produce(project['id'],'selected_still' if row['operation']=='regenerate_still' else 'selected_video',scene['id'])
        else:
            from .quality import queue_review
            aid=inputs['asset_id']
            if not aid:raise ValueError('The selected take no longer exists.')
            await queue_review(aid,automatic=False)
        db.execute("UPDATE director_commands SET status='completed' WHERE id=?",(row['id'],))
    except Exception as error:db.execute("UPDATE director_commands SET status='failed',error=? WHERE id=?",(str(error)[:1000],row['id']))
    db.event('director.command',{'project_id':row['project_id'],'command_id':row['id']})


def impact(proposal):
    if proposal['kind']=='plan':return ['Adds the proposed scenes as new revisions. Existing takes remain available.']
    result=[]
    for action in proposal['body'].get('actions',[]):
        operation=action['action'];scene=db.one('SELECT title FROM scenes WHERE id=? AND project_id=?',(action.get('scene_id'),proposal['project_id']))
        label=scene['title'] if scene else 'Project'
        fields=[k for k in action if k not in ['action','scene_id'] and action[k] is not None]
        stages='image and animation' if any(k in fields for k in ['image_prompt','negative_prompt','seed','image_workflow']) else 'animation' if any(k in fields for k in ['video_prompt','duration','video_workflow']) else 'no generation inputs'
        result.append(f"{label}: {operation.replace('_',' ')}"+(f" · changes {', '.join(fields)} · affects {stages}" if operation=='revise_scene' else ' · runs only after approval'))
    return result+['Active jobs keep frozen inputs. Earlier media stays available. New generation may use the GPU and take several minutes.']


async def _structured_exact_count(client, model, messages, schema, expected_count, options=None, retries=2, *, format_schema=None):
    conversation = list(messages)
    call_opts = dict(options or {})
    if format_schema is not None and format_schema is not schema:
        call_opts['_format_schema'] = format_schema
    for attempt in range(retries + 1):
        result = await structured(client, model, conversation, schema, call_opts or None)
        if len(result.scenes) == expected_count:
            return result
        if attempt >= retries:
            return result
        conversation = [
            *messages,
            {'role': 'assistant', 'content': encode(result.model_dump())[:6000]},
            {'role': 'user', 'content': f'You returned {len(result.scenes)} scenes, but scenes[] must contain EXACTLY {expected_count} items. Return all {expected_count} scenes now.'},
        ]
    return result


def _is_cancelled(job):
    row = db.one('SELECT cancel_requested FROM jobs WHERE id=?', (job['id'],))
    return bool(row and row['cancel_requested'])


def _strip_outer_quotes(text):
    value = str(text or '').strip()
    if len(value) >= 2 and ((value[0] == '"' and value[-1] == '"') or (value[0] == "'" and value[-1] == "'")):
        return value[1:-1].strip()
    return value


def _normalize_plan_characters(characters, existing_cast=None):
    """Deduplicate planned characters and ensure every distinct character receives a distinct preset voice."""
    existing_by_name = {
        str(c.get('name', '')).casefold(): c
        for c in (existing_cast or [])
        if isinstance(c, dict) and c.get('name')
    }
    used_voices = {c.get('voice') for c in existing_by_name.values() if c.get('voice') in VOICE_LIST}
    seen = set()
    normalized = []
    for char in characters or []:
        name = char.name.strip()
        key = name.casefold()
        if not name or key in seen:
            continue
        seen.add(key)
        prior = existing_by_name.get(key)
        if prior and prior.get('voice') in VOICE_LIST:
            voice = prior['voice']
        elif char.role.strip() in VOICE_LIST and char.role.strip() not in used_voices:
            voice = char.role.strip()
            char = char.model_copy(update={'role': 'lead' if not normalized else 'supporting'})
        elif char.voice in VOICE_LIST and char.voice not in used_voices:
            voice = char.voice
        else:
            free_voice = next((v for v in VOICE_LIST if v not in used_voices), None)
            voice = free_voice or (char.voice if char.voice in VOICE_LIST else VOICE_LIST[len(normalized) % len(VOICE_LIST)])
        used_voices.add(voice)
        normalized.append(char.model_copy(update={'name': name, 'voice': voice}))
    return normalized


def _normalize_plan_scenes(scenes, target_sec=None, characters=None, audio_style='dialogue'):
    canonical_names = {c.name.casefold(): c.name for c in (characters or []) if getattr(c, 'name', '')}
    has_dialogue_episode = audio_style == 'dialogue' and (bool(characters) or any(bool(sc.dialogue) for sc in scenes))
    for s in scenes:
        s.narration = _strip_outer_quotes(s.narration)
        cleaned_dialogue = []
        for line in s.dialogue:
            text = _strip_outer_quotes(line.text)
            if not text:
                continue
            sp = line.speaker.strip()
            if sp and sp.casefold() in canonical_names:
                sp = canonical_names[sp.casefold()]
            cleaned_dialogue.append(line.model_copy(update={'speaker': sp, 'text': text, 'delivery': line.delivery.strip()[:200]}))
        s.dialogue = cleaned_dialogue
        if audio_style == 'dialogue' and (s.dialogue or has_dialogue_episode):
            # Keep dialogue-first TV scenes (and intentional silent visual beats) from speaking via leftover narration prose.
            s.narration = ''
        if s.characters_on_screen:
            deduped_on = []
            seen_on = set()
            for raw_name in s.characters_on_screen:
                clean_name = canonical_names.get(raw_name.strip().casefold(), raw_name.strip())
                if clean_name and clean_name.casefold() not in seen_on:
                    seen_on.add(clean_name.casefold())
                    deduped_on.append(clean_name)
            s.characters_on_screen = deduped_on
        sfx = s.sound_effect.split("','")[0].split('","')[0].replace('*', '').strip().rstrip(',; ')
        if len(sfx) > 240 or sfx != s.sound_effect:
            s.sound_effect = sfx[:240].rstrip(',; ')
    if target_sec and scenes:
        target = float(target_sec)
        total = sum(s.duration for s in scenes)
        if total < target * 0.85 or total > target * 1.15:
            scale = target / max(1.0, total)
            for s in scenes:
                s.duration = max(1.0, min(5.0, round(s.duration * scale * 2) / 2))
            if sum(s.duration for s in scenes) > target * 1.15:
                per = max(1.0, min(5.0, round((target / len(scenes)) * 2) / 2))
                for s in scenes:
                    s.duration = per
    return scenes


async def _generate_plan(client, model, project, snapshot, job):
    creative = dict(snapshot['context'])
    total_count = int(snapshot['scene_count'])
    from . import script_audio
    try:
        script_audio.migrate(db)
        existing_cast = db.all('SELECT name, voice, language, appearance, personality, speech_style, role FROM cast_members WHERE project_id=? ORDER BY created', (script_audio.cast_scope(project['id']),))
    except Exception:
        existing_cast = []
    if existing_cast:
        creative['existing_cast'] = [dict(c) for c in existing_cast]

    audio_style = project['settings'].get('audio_style') or settings.get('default_audio_style', 'dialogue')
    system = 'You are an experienced TV showrunner and animation director planning short image-first clips for local Qwen Image and Wan 2.2 on a 16 GB GPU. Produce separate still-image composition prompts (image_prompt) and lively image-to-video motion prompts (video_prompt). Preserve character identity, wardrobe, palette, and art style across all scenes. For EVERY scene video_prompt, describe concrete, energetic real-time physical motion (character actions, expressive talking/gesturing, splashing liquids, spinning props, wind, cloth, or smooth single-take camera movement); NEVER write "static", "no motion", "still", or "remains motionless". Use 1 or 2 crisp actions per shot with no cuts or morphs. Each duration must be between 1 and 5 seconds. Return the exact requested scene count. Do not invent installed capabilities. Character and style rules apply to every scene.'
    target_sec = project['settings'].get('target_seconds')
    per_scene = min(5.0, max(1.0, float(target_sec) / max(1, total_count))) if target_sec else 3.5
    if target_sec:
        system += f' Aim for approximately {int(round(float(target_sec)))} seconds total across all {total_count} scenes (~{per_scene:.1f}s per scene; vary between 2.5–3s for silent reaction beats and 3.5–5s for dialogue shots).'
    if project['settings'].get('auto_audio'):
        max_words = max(5, min(12, int(round(per_scene * 2.3))))
        if audio_style == 'dialogue':
            voices_csv = ', '.join(VOICE_LIST)
            system += (
                f' TV EPISODE MODE: First define a full characters[] cast bible (2–5 named speaking characters with locked physical appearance/wardrobe, distinct personality, speech_style, and DIFFERENT preset voice values chosen from [{voices_csv}]; reuse existing_cast names/voices when supplied).'
                f' Write REAL in-character TV show dialogue inside each scene\'s dialogue[] (0–2 snappy spoken lines per scene, strictly <= {max_words} total spoken words per shot so speech fits naturally inside the clip, with exact speaker name from characters[] and a brief 2–5 word VOCAL acting delivery tone like "panicked, breathless", "smug butler tone", "exhausted deadpan" — vocal tone only, never physical actions).'
                ' NEVER write third-person storybook narration describing what characters are doing—characters MUST talk to each other in first/second person; leave narration empty ("").'
                ' Use shot/reverse-shot dialogue exchanges across consecutive scenes, list who appears in characters_on_screen[], frame speaking characters actively talking/gesturing in image_prompt and video_prompt, and include 20–30% dialogue-free visual/reaction beats (dialogue: []) so music and foley breathe naturally.'
                ' Put a crisp 8–16 word physical sound description (action SFX + room tone, no disclaimers) in sound_effect, and the cohesive instrumental soundtrack cue strictly in music_prompt.'
            )
        elif audio_style == 'narration':
            system += f' NARRATED MODE: Put concise plain spoken narration without outer quotation marks (strictly at most {max_words} words, NO sound-effect descriptions, NO stage directions) in narration, leave dialogue empty, put a crisp 8–16 word physical sound description in sound_effect, and the cohesive instrumental soundtrack cue strictly in music_prompt.'
        else:
            system += ' VISUAL / MUSIC-ONLY MODE: Leave dialogue empty ([]) and narration empty (""). Focus on vivid visual storytelling, crisp 8–16 word physical foley cues in sound_effect, and a cohesive instrumental soundtrack cue in music_prompt.'
    music_section = (creative.get('music') or {}).get('section')
    if music_section:
        system += ' Cover at least ' + str(music_section['target_seconds']) + ' seconds across the requested shots. Follow the selected song section and visual theme. Extra visuals can be trimmed; never stretch or regenerate the locked song.'
    use_dialogue_wire = bool(project['settings'].get('auto_audio')) and audio_style == 'dialogue'

    def _to_char_profiles(raw_chars):
        return [CharacterProfile(**(c.model_dump() if hasattr(c, 'model_dump') else dict(c))) for c in (raw_chars or [])]

    def _to_planned_scenes(raw_scenes):
        out = []
        for s in raw_scenes:
            data = s.model_dump() if hasattr(s, 'model_dump') else dict(s)
            dur = data.get('duration', per_scene)
            try:
                data['duration'] = max(1.0, min(5.0, float(dur)))
            except (TypeError, ValueError):
                data['duration'] = max(1.0, min(5.0, per_scene))
            out.append(PlannedScene(**data))
        return out

    outline_format = WireDialogueOutline if use_dialogue_wire else Outline
    batch_format = WireDialogueBatch if use_dialogue_wire else StoryPlan
    full_format = WireDialogueFullPlan if use_dialogue_wire else StoryPlan

    messages = [{'role': 'system', 'content': system + f' Return EXACTLY {total_count} scenes in scenes[].'}, {'role': 'user', 'content': encode({'creative_context': creative, 'scene_count': total_count})}]
    if total_count <= 4:
        raw_plan = await _structured_exact_count(client, model, messages, FullScenesPlan, total_count, {'num_predict': 5500}, retries=1, format_schema=full_format)
        if not raw_plan.scenes:
            raise ValueError('The model returned no scenes. Request planning again.')
        plan = StoryPlan(
            title=raw_plan.title or project['title'],
            synopsis=raw_plan.synopsis,
            style_guide=raw_plan.style_guide,
            music_prompt=raw_plan.music_prompt,
            characters=_normalize_plan_characters(_to_char_profiles(raw_plan.characters), existing_cast),
            scenes=_to_planned_scenes(raw_plan.scenes[:max(total_count, 4)]),
        )
    else:
        if total_count <= 16:
            raw_outline = await _structured_exact_count(client, model, messages, Outline, total_count, {'num_predict': 5500}, retries=1, format_schema=outline_format)
            min_accept = max(3, int(total_count * 0.5))
            if len(raw_outline.scenes) < min_accept:
                raise ValueError('The model returned too few scenes for the outline. Request planning again.')
            outline_scenes = list(raw_outline.scenes)[:total_count + 2]
            outline = Outline(
                synopsis=raw_outline.synopsis,
                style_guide=raw_outline.style_guide,
                music_prompt=raw_outline.music_prompt,
                characters=_to_char_profiles(raw_outline.characters),
                scenes=[OutlineScene(**s.model_dump()) for s in outline_scenes],
            )
        else:
            # Plan long episodes/movies act-by-act (<=16 scenes per call) so local context/output budgets stay reliable.
            chunk_size = 16
            first_need = min(chunk_size, total_count)
            first_prompt = (
                system
                + f' Outline ONLY the first {first_need} scenes (scenes 1 to {first_need}) of a complete {total_count}-scene production.'
                + ' Return synopsis, style_guide, characters[] cast bible, music_prompt covering the whole arc, and exactly those opening scenes.'
            )
            raw_outline = await _structured_exact_count(
                client,
                model,
                [{'role': 'system', 'content': first_prompt}, {'role': 'user', 'content': encode({'creative_context': creative, 'total_scenes': total_count, 'act_scenes_needed': first_need, 'scene_range': f'1..{first_need}'})}],
                Outline,
                first_need,
                {'num_ctx': 16384, 'num_predict': 5500},
                format_schema=outline_format,
            )
            if len(raw_outline.scenes) != first_need:
                raise ValueError('The model returned the wrong outline count. Request planning again.')
            outline = Outline(
                synopsis=raw_outline.synopsis,
                style_guide=raw_outline.style_guide,
                music_prompt=raw_outline.music_prompt,
                characters=_normalize_plan_characters(_to_char_profiles(raw_outline.characters), existing_cast),
                scenes=[OutlineScene(**s.model_dump()) for s in raw_outline.scenes],
            )
            all_outline_scenes = list(outline.scenes)
            db.execute('UPDATE jobs SET progress=? WHERE id=?', (0.25 * len(all_outline_scenes) / total_count, job['id']))
            while len(all_outline_scenes) < total_count:
                if _is_cancelled(job):
                    raise ValueError('Scene planning was cancelled.')
                start_idx = len(all_outline_scenes)
                need = min(chunk_size, total_count - start_idx)
                act_prompt = (
                    system
                    + f' Continue the outline cleanly with scenes {start_idx + 1} to {start_idx + need} of {total_count}.'
                    + f' Return EXACTLY {need} scenes in scenes[], maintaining running gags, recurring characters, and story continuity.'
                )
                act_req = {
                    'creative_context': creative,
                    'synopsis': outline.synopsis,
                    'style_guide': outline.style_guide,
                    'characters': [c.model_dump() for c in outline.characters],
                    'total_scenes': total_count,
                    'scene_range': f'{start_idx + 1}..{start_idx + need}',
                    'act_scenes_needed': need,
                    'previous_scenes': [s.model_dump() for s in all_outline_scenes[-3:]],
                }
                act_part = await _structured_exact_count(
                    client,
                    model,
                    [{'role': 'system', 'content': act_prompt}, {'role': 'user', 'content': encode(act_req)}],
                    Outline,
                    need,
                    {'num_ctx': 16384, 'num_predict': 5500},
                    format_schema=outline_format,
                )
                if len(act_part.scenes) != need:
                    raise ValueError('The model returned the wrong outline count. Request planning again.')
                all_outline_scenes.extend(OutlineScene(**s.model_dump()) for s in act_part.scenes)
                db.execute('UPDATE jobs SET progress=? WHERE id=?', (0.25 * len(all_outline_scenes) / total_count, job['id']))
            outline = Outline(synopsis=outline.synopsis, style_guide=outline.style_guide, music_prompt=outline.music_prompt, characters=outline.characters, scenes=all_outline_scenes)

        outline.characters = _normalize_plan_characters(outline.characters, existing_cast)
        detailed = []
        batch_music = ''
        batch_chars = list(outline.characters)
        base_prog = 0.25 if total_count > 16 else 0.1
        db.execute('UPDATE jobs SET progress=? WHERE id=?', (base_prog, job['id']))
        span_prog = 0.9 - base_prog
        for start in range(0, len(outline.scenes), 4):
            if _is_cancelled(job):
                raise ValueError('Scene planning was cancelled.')
            batch = outline.scenes[start:start + 4]
            request = {
                'creative_context': creative,
                'synopsis': outline.synopsis,
                'style_guide': outline.style_guide,
                'characters': [c.model_dump() for c in batch_chars],
                'requested_scenes': [s.model_dump() for s in batch],
            }
            if detailed:
                last = detailed[-1]
                request['previous_scene'] = {
                    'title': last.title,
                    'summary': last.summary,
                    'end_state': last.end_state,
                    'last_dialogue': [d.model_dump() for d in last.dialogue[-2:]],
                }
            detail_msgs = [{'role': 'system', 'content': system + f' Detail ONLY the {len(batch)} supplied requested_scenes, in the exact same order, returning EXACTLY {len(batch)} items in scenes[] and reusing the exact supplied characters[] names and voices.'}, {'role': 'user', 'content': encode(request)}]
            part = await _structured_exact_count(client, model, detail_msgs, BatchScenesPlan, len(batch), {'num_ctx': 16384 if total_count > 16 else 12288, 'num_predict': 5500}, retries=2, format_schema=batch_format)
            if not part.scenes:
                raise ValueError('A planning batch returned no scenes. No partial plan was applied.')
            batch_scenes = list(part.scenes)[:len(batch)]
            if hasattr(part, 'music_prompt') and not batch_music and part.music_prompt.strip():
                batch_music = part.music_prompt.strip()
            if hasattr(part, 'characters') and part.characters and not batch_chars:
                batch_chars = _normalize_plan_characters(_to_char_profiles(part.characters), existing_cast)
            detailed.extend(_to_planned_scenes(batch_scenes))
            db.execute('UPDATE jobs SET progress=? WHERE id=?', (base_prog + len(detailed) / max(1, len(outline.scenes)) * span_prog, job['id']))
        plan = StoryPlan(title=project['title'], synopsis=outline.synopsis, style_guide=outline.style_guide, music_prompt=(outline.music_prompt.strip() or batch_music), characters=batch_chars, scenes=detailed)
    _normalize_plan_scenes(plan.scenes, target_sec, characters=plan.characters, audio_style=audio_style)
    if not plan.scenes:
        raise ValueError('The model returned no scenes. No plan was committed.')
    proposal = add_proposal(project, job['id'], 'plan', plan.model_dump(), snapshot)
    if snapshot.get('auto_apply') and not project['scenes'] and project['revision'] == snapshot['base_revision']:
        apply_proposal(proposal)
    return proposal


async def execute_ai(job,snapshot):
    from contextlib import suppress
    from .production import produce,update_job
    model=snapshot['model'];project=db.project(job['project_id'])
    async with httpx.AsyncClient(timeout=30, trust_env=False) as client:
        reason=await prepare_gpu(client,model)
        if reason:
            if job['error']!=reason:
                update_job(job['id'],'queued',error=reason)
            return
        update_job(job['id'],'running',started=now(),error=None)
        proposal=None
        try:
            creative=snapshot['context']
            if job['kind']=='plan':
                try:
                    proposal = await _generate_plan(client, model, project, snapshot, job)
                except (ValueError, httpx.HTTPError) as first_err:
                    if not (snapshot.get('auto_model_fallback') and snapshot.get('auto_continue') and project['mode'] == 'automatic' and not db.project(project['id'])['scenes']):
                        raise
                    with suppress(Exception):
                        await unload(client, model)
                    try:
                        from .model_selection import resolve_llm
                        alt_model, _ = await resolve_llm('auto', exclude={model})
                    except ValueError:
                        raise first_err
                    alt_reason = await prepare_gpu(client, alt_model)
                    if alt_reason:
                        raise first_err
                    model = alt_model
                    proposal = await _generate_plan(client, alt_model, project, snapshot, job)
            else:
                system='You are a thoughtful local film director. Answer questions clearly. Propose typed actions only when the user asks for a creative change. Use exact scene IDs from context for scene edits, and never apply a request for one scene to all scenes. Actions are suggestions requiring user review. Describe them as proposed changes; do not claim they have already been applied. You may propose duration, seed, installed workflow IDs, targeted regeneration, targeted visual review, or project pause/resume only when requested. Use available_workflows and exact selected scene IDs. Do not promise a model that is unavailable. Never propose shell commands, code execution, filesystem access, network operations, model downloads, or unsupported generation features. Keep creative changes targeted and preserve character/style rules.'
                recent=snapshot.get('recent',[])
                messages=[{'role':'system','content':system+'\nProject context: '+encode(creative)}]+[{'role':r['role'],'content':r['content'][:1000]} for r in recent]
                if not messages or messages[-1].get('content')!=snapshot['message']:
                    messages.append({'role':'user','content':snapshot['message']})
                if not snapshot.get('allow_operations'):messages[0]['content']+=' Generation, visual-review and queue command proposals are disabled for this request. Propose only create_scene, revise_scene or style_guide. Duration, seed and model settings belong to revise_scene; never use a generation action for a setting edit.'
                reply=await structured(client,model,messages,DirectorReply if snapshot.get('allow_operations') else CreativeReply)
                db.execute('INSERT INTO chat VALUES(?,?,?,?,?)',(uid(),project['id'],'assistant',reply.reply,now()))
                if reply.actions:
                    add_proposal(project,job['id'],'director',reply.model_dump(),snapshot)
        finally:
            with suppress(Exception):
                await unload(client,model)
        update_job(job['id'],'completed',progress=1,finished=now())
        if job['kind']=='plan' and snapshot.get('auto_continue') and snapshot.get('auto_apply') and db.project(project['id'])['mode']=='automatic' and proposal and db.one('SELECT status FROM proposals WHERE id=?',(proposal,))['status']=='applied':
            from .adapters import registry
            from .autopilot import clear_run_reason,queue_missing_automatic_qa,set_run_reason
            from .production import Dispatcher,pause,state
            if state(project['id'])['paused']:
                return
            try:
                from . import comfy_setup
                if (not registry.list() or not registry.info) and comfy_setup.is_starting():
                    for _ in range(45):
                        try:
                            if await comfy_setup.probe(comfy_setup.local_address(settings['comfy_url'])):
                                break
                        except ValueError:
                            pass
                        if not comfy_setup.is_starting():
                            break
                        await asyncio.sleep(1)
                if not registry.list():
                    try:
                        await registry.discover()
                    except httpx.HTTPError:
                        if comfy_setup.is_starting():
                            set_run_reason(project['id'],'Scenes are planned. Waiting for ComfyUI to finish starting before rendering.')
                            return
                        raise
                elif not registry.info:
                    try:
                        await registry.discover()
                    except httpx.HTTPError:
                        pass
                from .autopilot import queue_automatic_audio
                dispatcher=Dispatcher()
                clear_run_reason(project['id'])
                await dispatcher.reuse_completed(project['id'])
                await queue_missing_automatic_qa(project['id'])
                await queue_automatic_audio(project['id'])
                produce(project['id'],'all')
                await dispatcher.maybe_export(project['id'])
                await dispatcher.maybe_partial(project['id'])
                await dispatcher.check_autopilot_settled(project['id'])
            except Exception as error:
                log.exception('Autopilot handoff after planning failed for %s',project['id'])
                pause(project['id'],True)
                set_run_reason(project['id'],'Scenes were planned, but Autopilot could not start rendering: '+str(error)[:400])
                db.event('production.blocked',{'project_id':project['id'],'reason':str(error)[:400]})
