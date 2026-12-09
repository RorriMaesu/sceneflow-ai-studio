import asyncio
import json
import re
import httpx
from fastapi import APIRouter,Depends,HTTPException
from pydantic import BaseModel,ConfigDict,Field

from .config import settings
from .director import apply_proposal,context,llm_models,migrate
from .production import pause,produce,queue_snapshot
from .security import require_session
from .store import db,encode,now,uid

router=APIRouter(prefix='/api')
_pull_state={'status':'idle','model':'','detail':'','progress':0.0,'completed':0,'total':0,'error':None}
_pull_task=None


class RequestAI(BaseModel):
    model_config=ConfigDict(extra='forbid')
    model:str='auto'
    message:str=Field(default='',max_length=6000)
    scene_count:int=Field(default=4,ge=1,le=240)
    scene_id:str|None=None
    auto_apply:bool=False
    auto_continue:bool=False
    allow_operations:bool=False


class PullModelInput(BaseModel):
    model_config=ConfigDict(extra='forbid')
    model:str=Field(default='qwen3.5:4b',min_length=1,max_length=120)


@router.get('/language-models')
async def language_models(session=Depends(require_session)):
    try:
        return await llm_models()
    except Exception:
        raise HTTPException(503,'Ollama is unavailable. Start the local service and refresh the model list.')


@router.post('/setup/ollama/start')
async def start_ollama(session=Depends(require_session)):
    from .autopilot import start_ollama_service
    return await start_ollama_service()


@router.get('/language-models/pull')
async def pull_language_model_status(session=Depends(require_session)):
    return dict(_pull_state)


async def _run_pull(model:str):
    try:
        async with httpx.AsyncClient(timeout=httpx.Timeout(3600,connect=15),trust_env=False) as client:
            async with client.stream('POST',settings['ollama_url']+'/api/pull',json={'model':model,'stream':True}) as response:
                response.raise_for_status()
                async for line in response.aiter_lines():
                    if not line:continue
                    chunk=json.loads(line)
                    total=int(chunk.get('total') or 0)
                    done=int(chunk.get('completed') or 0)
                    status_text=str(chunk.get('status') or 'Downloading...')
                    _pull_state.update(
                        detail=status_text,
                        completed=done,
                        total=total,
                        progress=round(done/total,4) if total>0 else _pull_state['progress'],
                    )
        _pull_state.update(status='completed',progress=1.0,detail=f'Installed {model} on this PC.',error=None)
    except Exception as exc:
        _pull_state.update(status='failed',error=str(exc)[:300],detail='Could not install Ollama model.')


@router.post('/language-models/pull')
async def pull_language_model(body:PullModelInput|None=None,session=Depends(require_session)):
    global _pull_task
    from .autopilot import _local_ollama_base, _ollama_online, start_ollama_service
    model=((body.model if body else '') or 'qwen3.5:4b').strip()
    if not re.fullmatch(r'[a-zA-Z0-9][a-zA-Z0-9._:-]{0,119}',model) or model.endswith('-cloud') or ':cloud' in model:
        raise ValueError('Choose a local open-weight Ollama model tag (for example qwen3.5:4b). Cloud tags are disabled.')
    if _pull_state['status']=='downloading' and _pull_task and not _pull_task.done():
        if _pull_state['model']==model:
            return dict(_pull_state)
        raise ValueError(f"Already downloading {_pull_state['model']}. Wait for it to finish first.")
    base=_local_ollama_base()
    if base and not await _ollama_online(base):
        await start_ollama_service(wait_seconds=6)
    _pull_state.update(status='downloading',model=model,detail=f'Starting download of {model}…',progress=0.0,completed=0,total=0,error=None)
    _pull_task=asyncio.create_task(_run_pull(model))
    return dict(_pull_state)


def queue_ai(identifier,body,kind,*,auto_model_fallback=False):
    migrate();project=db.project(identifier)
    if body.scene_id and body.scene_id not in [s['id'] for s in project['scenes']]:
        raise ValueError('The selected scene belongs to another project.')
    if kind=='director' and not body.message.strip():
        raise ValueError('Write a message for your Director.')
    if body.auto_apply and (project['scenes'] or project['mode']!='automatic'):
        raise ValueError('Automatic plan application is limited to an empty project in Automatic mode.')
    snapshot={'project_id':identifier,'context':context(project,body.scene_id),'base_revision':project['revision'],'scene_revisions':{s['id']:s['revision'] for s in project['scenes']},**body.model_dump(),'auto_model_fallback':bool(auto_model_fallback)}
    if kind=='director':
        snapshot['recent']=list(reversed(db.all('SELECT role,content FROM chat WHERE project_id=? ORDER BY created DESC LIMIT 4',(identifier,))))
        db.execute('INSERT INTO chat VALUES(?,?,?,?,?)',(uid(),identifier,'user',body.message,now()))
    snapshot.update(manual_override=True,manual_requested_at=now())
    job=queue_snapshot(kind,snapshot,force=True,priority=40)
    if kind=='plan' and body.auto_apply and body.auto_continue and project['mode']=='automatic':
        from .autopilot import clear_run_reason
        clear_run_reason(identifier)
        pause(identifier,False)
        db.execute('UPDATE production_state SET auto_run=1 WHERE project_id=?',(identifier,))
    return {'job_id':job['id']}


@router.post('/projects/{identifier}/plan')
async def plan(identifier:str,body:RequestAI,session=Depends(require_session)):
    requested=(body.model or '').strip()
    auto_fallback=requested in ('','auto')
    if auto_fallback:
        from .model_selection import resolve_llm
        chosen,_=await resolve_llm(requested or 'auto')
        body=body.model_copy(update={'model':chosen})
    return queue_ai(identifier,body,'plan',auto_model_fallback=auto_fallback)


@router.post('/projects/{identifier}/director')
async def director(identifier:str,body:RequestAI,session=Depends(require_session)):
    requested=(body.model or '').strip()
    if requested in ('','auto'):
        from .model_selection import resolve_llm
        chosen,_=await resolve_llm(requested or 'auto')
        body=body.model_copy(update={'model':chosen})
    return queue_ai(identifier,body,'director')


@router.get('/projects/{identifier}/director')
async def history(identifier:str,session=Depends(require_session)):
    db.project(identifier);migrate()
    proposals=db.all('SELECT * FROM proposals WHERE project_id=? ORDER BY created DESC LIMIT 30',(identifier,))
    for item in proposals:
        item['body']=json.loads(item['body']);item['scene_revisions']=json.loads(item['scene_revisions'])
        from .director import impact
        item['impact']=impact(item)
    return {'chat':db.all('SELECT * FROM chat WHERE project_id=? ORDER BY created LIMIT 500',(identifier,)),'proposals':proposals,'commands':db.all('SELECT * FROM director_commands WHERE project_id=? ORDER BY created DESC LIMIT 30',(identifier,))}


@router.post('/proposals/{identifier}/apply')
async def apply(identifier:str,session=Depends(require_session)):
    return apply_proposal(identifier)


@router.post('/proposals/{identifier}/dismiss')
async def dismiss(identifier:str,session=Depends(require_session)):
    db.execute("UPDATE proposals SET status='dismissed' WHERE id=? AND status='pending'",(identifier,))
    return {'dismissed':True}


@router.post('/projects/{identifier}/approve-planning')
async def approve_planning(identifier:str,session=Depends(require_session)):
    project=db.project(identifier)
    db.update_project(identifier,project['revision'],{'settings':{'planning_approved':{s['id']:s['revision_id'] for s in project['scenes']}}})
    db.execute("UPDATE jobs SET status='queued',error=NULL WHERE project_id=? AND status='awaiting_review'",(identifier,))
    return {'approved':True}
