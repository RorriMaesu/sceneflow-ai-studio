import asyncio
from contextlib import suppress
import json
import logging
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Literal
from urllib.parse import urlparse
from uuid import UUID

import httpx
from fastapi import Depends, FastAPI, HTTPException, Request, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel, ConfigDict, Field
from starlette.middleware.trustedhost import TrustedHostMiddleware

from .config import ALLOWED_ORIGINS, APP_ROOT, PHASE, PORT, ROOT, VERSION, WORKSPACE_KEY, rotate_pair_code, save_settings, settings
from .resources import resources, services
from .production import activity_jobs
from .security import check_origin, pair, require_session, ticket, verify_ticket
from .store import Conflict, db
from .validation import project_settings,scene_body

log = logging.getLogger('studio')


@asynccontextmanager
async def lifespan(app):
    from .production import dispatcher
    from .model_library import manager as downloads
    from .runtime_installer import manager as runtimes
    from .tool_setup import manager as tools
    await downloads.start()
    await runtimes.start()
    await dispatcher.start()
    await tools.start()
    from .restore_reviews import housekeeping
    uploads = asyncio.create_task(housekeeping(db))
    try:
        yield
    finally:
        uploads.cancel()
        with suppress(asyncio.CancelledError):
            await uploads
        await tools.stop()
        await dispatcher.stop()
        await runtimes.stop()
        await downloads.stop()


app = FastAPI(title='SceneFlow Studio Agent', version=VERSION, lifespan=lifespan, docs_url=None, redoc_url=None)
app.add_middleware(TrustedHostMiddleware, allowed_hosts=['127.0.0.1', 'localhost'])
app.add_middleware(CORSMiddleware, allow_origins=sorted(ALLOWED_ORIGINS), allow_credentials=False, allow_methods=['GET', 'POST', 'PATCH', 'DELETE', 'OPTIONS'], allow_headers=['Authorization', 'Content-Type', 'Idempotency-Key'], expose_headers=['Content-Length', 'Content-Range', 'Accept-Ranges'])


@app.middleware('http')
async def guard(request, call_next):
    try:
        check_origin(request.headers.get('origin'))
    except HTTPException as error:
        return JSONResponse({'detail': error.detail}, status_code=error.status_code)
    if request.headers.get('content-type','').startswith('application/json') and int(request.headers.get('content-length') or 0)>3*1024**2:
        return JSONResponse({'detail':'This JSON request exceeds 3 MB.'},status_code=413)
    response = await call_next(request)
    response.headers['X-Content-Type-Options'] = 'nosniff'
    response.headers['Referrer-Policy'] = 'no-referrer'
    response.headers['Cache-Control'] = 'no-store' if request.url.path.startswith('/api') else 'no-cache'
    response.headers['Content-Security-Policy'] = f"default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' blob: data: http://127.0.0.1:{PORT}; media-src 'self' blob: http://127.0.0.1:{PORT}; connect-src 'self' http://127.0.0.1:{PORT} ws://127.0.0.1:{PORT}; object-src 'none'; base-uri 'self'; frame-ancestors 'none'"
    return response


@app.exception_handler(Conflict)
async def conflict_handler(request, error):
    return JSONResponse({'detail': str(error)}, status_code=409)


@app.exception_handler(KeyError)
async def missing_handler(request, error):
    return JSONResponse({'detail': str(error).strip("'")}, status_code=404)


@app.exception_handler(ValueError)
async def validation_handler(request,error):
    return JSONResponse({'detail':str(error)},status_code=422)


@app.exception_handler(FileNotFoundError)
async def missing_file_handler(request,error):
    return JSONResponse({'detail':'This project media file is missing. Restore a backup or import a replacement.'},status_code=404)


class Strict(BaseModel):
    model_config = ConfigDict(extra='forbid')


class PairInput(Strict):
    code: str = Field(min_length=4, max_length=100)
    label: str = Field(default='Studio browser', max_length=100)


class ProjectInput(Strict):
    request_id: UUID | None = None
    starter: Literal['springfield_halloween'] | None = None
    title: str = Field(min_length=1, max_length=160)
    brief: str = Field(default='', max_length=30000)
    mode: str = Field(default='hybrid', pattern='^(manual|hybrid|automatic)$')
    settings: dict = Field(default_factory=dict)


class ProjectEdit(Strict):
    revision: int
    title: str | None = Field(default=None, min_length=1, max_length=160)
    brief: str | None = Field(default=None, max_length=30000)
    mode: str | None = Field(default=None, pattern='^(manual|hybrid|automatic)$')
    settings: dict | None = None


class SceneInput(Strict):
    title: str = Field(min_length=1, max_length=160)
    body: dict = Field(default_factory=dict)


class SceneEdit(Strict):
    revision: int
    title: str | None = Field(default=None, min_length=1, max_length=160)
    body: dict | None = None


class DuplicateProjectInput(Strict):
    title: str | None = Field(default=None, min_length=1, max_length=160)
    mode: str | None = Field(default=None, pattern='^(manual|hybrid|automatic)$')
    start_autopilot: bool = False


@app.get('/api/health')
async def health():
    return {'service': 'SceneFlow Studio Agent', 'version': VERSION, 'phase': PHASE, 'pairing_required': True,
            'workspace_key':WORKSPACE_KEY}


def validate_workflows(values):
    from .adapters import registry
    for field in ['image_workflow','video_workflow']:
        if values.get(field) and values[field] != 'auto' and registry.get(values[field])['status']!='ready':
            raise ValueError('Choose an available workflow from the Model Library.')


@app.post('/api/pair')
async def pairing(body: PairInput, request: Request):
    return pair(body.code, request.headers.get('origin'), body.label, request.client.host)


@app.post('/api/session/revoke')
async def revoke(session=Depends(require_session)):
    db.execute('DELETE FROM sessions WHERE hash=?', (session['hash'],))
    return {'revoked': True}


@app.post('/api/session/pair-code')
async def new_pair_code(session=Depends(require_session)):
    return {'code': rotate_pair_code(), 'expires_in': 600}


@app.get('/api/bootstrap')
async def bootstrap(session=Depends(require_session)):
    return {'version': VERSION, 'phase': PHASE, 'workspace_folder': str(ROOT), 'projects': db.projects(), 'jobs': activity_jobs(), 'assets': db.assets(), 'resources': resources(), 'services': await services(), 'settings': settings}


@app.get('/api/resources')
async def resource_status(session=Depends(require_session)):
    return resources()


@app.get('/api/diagnostics')
async def diagnostic_report(session=Depends(require_session)):
    from .diagnostics import diagnostics
    return await diagnostics()


@app.get('/api/services')
async def service_status(session=Depends(require_session)):
    return await services(True)


@app.get('/api/projects')
async def project_list(session=Depends(require_session)):
    return db.projects()


@app.post('/api/projects')
async def create_project(body: ProjectInput, session=Depends(require_session)):
    payload = body.model_dump(exclude={'request_id', 'starter'})
    def create(_con):
        project_settings(body.settings)
        if body.settings.get('reference_asset_ids'):raise ValueError('Create the project before importing its visual references.')
        validate_workflows(body.settings)
        identifier = db.create_project(**payload)['id']
        if body.starter:
            from .starters import add_halloween
            add_halloween(db, identifier)
        return identifier
    signature = {**payload, 'starter': body.starter} if body.starter else payload
    return db.project(db.create_once(body.request_id, 'project', signature, create))


@app.post('/api/projects/{identifier}/duplicate')
async def duplicate_project(identifier: str, body: DuplicateProjectInput | None = None, session=Depends(require_session)):
    from .media import add_asset, asset_path
    src = db.project(identifier)
    title = ((body.title if body else None) or f"{src['title']} (Variation)")[:160]
    mode = (body.mode if body and body.mode else src['mode']) or 'automatic'
    cloned_settings = {
        k: v for k, v in src['settings'].items()
        if k not in ('planning_approved', 'reference_asset_ids', 'paused', 'production_root')
    }
    cloned_settings.setdefault('auto_export', True)
    created = db.create_project(title, src['brief'], mode=mode, settings=cloned_settings)
    new_refs = []
    for ref_id in src['settings'].get('reference_asset_ids', [])[:3]:
        try:
            ref_path = asset_path(ref_id)
            copied = add_asset(created['id'], None, None, 'image', ref_path, extra={'provenance': 'cloned_reference'})
            new_refs.append(copied['id'])
        except Exception:
            pass
    if new_refs:
        created = db.update_project(created['id'], created['revision'], {'settings': {'reference_asset_ids': new_refs}})
    started = None
    if body and body.start_autopilot and mode == 'automatic' and src['brief'].strip():
        from .autopilot import start_autopilot
        try:
            started = await start_autopilot(created['id'], auto_prepare=True)
        except Exception as exc:
            started = {'started': False, 'error': str(exc)[:300]}
    return {**db.project(created['id']), 'autopilot': started}


@app.get('/api/projects/{identifier}')
async def project(identifier: str, session=Depends(require_session)):
    from .production import current_source,current_video
    value=db.project(identifier)
    for scene in value['scenes']:
        scene['image_current']=bool(current_source(scene));scene['video_current']=bool(current_video(scene))
    return value


@app.patch('/api/projects/{identifier}')
async def edit_project(identifier: str, body: ProjectEdit, session=Depends(require_session)):
    existing = db.project(identifier)
    if body.settings:
        project_settings(body.settings)
        from .continuity import owned_references,visual_inputs
        visual_inputs({'body':{}},{'settings':body.settings},'image')
        owned_references(db,identifier,body.settings.get('reference_asset_ids',[]))
        validate_workflows(body.settings)
        merged={**existing['settings'],**body.settings}
        if any(k in body.settings for k in ('width','height','image_workflow','video_workflow')):
            from .adapters import registry
            from .autopilot import validate_resolution_for_workflows
            validate_resolution_for_workflows(merged,body.mode or existing['mode'],registry.list())
        if merged.get('qa_enabled') and any(k in body.settings for k in ('qa_enabled','qa_model')):
            from .model_selection import resolve_qa_model
            model=merged.get('qa_model') or 'auto'
            try:
                await resolve_qa_model(model)
            except ValueError as err:
                if model=='auto':
                    raise ValueError('No installed local vision model is available. Manual review remains available.') from err
                raise
    result=db.update_project(identifier, body.revision, body.model_dump(exclude_none=True, exclude={'revision'}))
    if body.mode=='manual':
        from .production import pause
        pause(identifier,True)
    elif body.mode=='automatic':
        from .adapters import registry
        from .autopilot import clear_run_reason,queue_automatic_audio,queue_missing_automatic_qa,set_run_reason
        from .production import Dispatcher,pause,produce,state
        released=db.execute("UPDATE jobs SET status='queued',error=NULL WHERE project_id=? AND status='awaiting_review'",(identifier,))
        control=state(identifier)
        has_auto_queued=db.one("SELECT 1 FROM jobs WHERE project_id=? AND status='queued' AND json_extract(snapshot,'$.automatic')=1 LIMIT 1",(identifier,))
        if control['auto_run'] or released or has_auto_queued:
            clear_run_reason(identifier)
            pause(identifier,False)
            db.execute('UPDATE production_state SET auto_run=1 WHERE project_id=?',(identifier,))
            if result['scenes']:
                try:
                    if not registry.list():
                        await registry.discover()
                    dispatcher=Dispatcher()
                    await dispatcher.reuse_completed(identifier)
                    await queue_missing_automatic_qa(identifier)
                    await queue_automatic_audio(identifier)
                    produce(identifier,'all')
                    await dispatcher.maybe_export(identifier)
                    await dispatcher.maybe_partial(identifier)
                    await dispatcher.check_autopilot_settled(identifier)
                except (ValueError,httpx.HTTPError) as err:
                    pause(identifier,True)
                    set_run_reason(identifier,'Autopilot paused after mode switch: '+str(err)[:400])
    if body.settings:
        from .production import supersede_pending
        for scene in result['scenes']:supersede_pending(scene['id'])
    return result


@app.post('/api/projects/{identifier}/scenes')
async def add_scene(identifier: str, body: SceneInput, session=Depends(require_session)):
    scene_body(body.body)
    from .continuity import owned_references
    owned_references(db,identifier,body.body.get('reference_asset_ids',[]))
    if body.body.get('ending_asset_id'):owned_references(db,identifier,[body.body['ending_asset_id']])
    validate_workflows(body.body)
    return db.add_scene(identifier, body.title, body.body)


@app.patch('/api/scenes/{identifier}')
async def edit_scene(identifier: str, body: SceneEdit, session=Depends(require_session)):
    scene_body(body.body)
    from .continuity import owned_references
    owned_references(db,db.scene(identifier)['project_id'],(body.body or {}).get('reference_asset_ids',[]))
    if (body.body or {}).get('ending_asset_id'):owned_references(db,db.scene(identifier)['project_id'],[body.body['ending_asset_id']])
    validate_workflows(body.body or {})
    result=db.update_scene(identifier, body.revision, body.title, body.body)
    from .production import supersede_pending
    supersede_pending(identifier)
    return result


@app.get('/api/scenes/{identifier}/revisions')
async def scene_revisions(identifier: str, session=Depends(require_session)):
    return db.all('SELECT * FROM scene_revisions WHERE scene_id=? ORDER BY number DESC', (identifier,))


@app.post('/api/projects/{identifier}/archive')
async def archive_project(identifier: str, session=Depends(require_session)):
    db.project(identifier)
    db.execute('UPDATE projects SET archived=1 WHERE id=?', (identifier,))
    return {'archived': True}


@app.get('/api/jobs')
async def jobs(project_id: str | None = None, session=Depends(require_session)):
    return activity_jobs(project_id)


@app.get('/api/assets')
async def assets(project_id: str | None = None, session=Depends(require_session)):
    rows=db.assets(project_id=project_id)
    if project_id:
        from .script_audio import annotate_recordings
        return annotate_recordings(project_id,rows)
    return rows


@app.patch('/api/settings')
async def update_settings(values: dict, session=Depends(require_session)):
    if any(key not in settings for key in values):
        raise HTTPException(422, 'Unknown setting.')
    allowed_keys = {
        'comfy_url','ollama_url','vram_reserve_mb','disk_reserve_gb','memory_profile','desktop_notifications',
        'default_mode','default_llm','default_image_workflow','default_video_workflow','default_qa_model','default_qa_enabled','default_voice','default_audio_style',
        'default_chain_style_reference','default_auto_audio','default_auto_captions','default_step_down_on_oom',
    }
    if set(values)-allowed_keys:
        raise HTTPException(422,'Executable and storage paths are controlled by the local installation configuration.')
    for bool_key in ('desktop_notifications','default_qa_enabled','default_chain_style_reference','default_auto_audio','default_auto_captions','default_step_down_on_oom'):
        if bool_key in values and type(values[bool_key]) is not bool:
            raise ValueError(f'{bool_key} must be on or off.')
    if 'default_mode' in values and values['default_mode'] not in ('hybrid','automatic','manual'):raise ValueError('Choose a supported default workflow mode.')
    for key in ('default_llm','default_qa_model'):
        if key in values:
            val = values[key]
            if not isinstance(val, str) or len(val) > 200:
                raise ValueError('Choose a valid installed local model or Auto.')
            if val and val != 'auto':
                from .model_selection import resolve_llm, resolve_qa_model
                if key == 'default_llm':
                    await resolve_llm(val)
                else:
                    await resolve_qa_model(val)
            values[key] = val or 'auto'
    for key, task in (('default_image_workflow', 'text_to_image'), ('default_video_workflow', 'image_to_video')):
        if key in values:
            from .model_selection import catalog_workflows
            val = values[key] or 'auto'
            if val != 'auto':
                found = next((w for w in catalog_workflows() if w['id'] == val and w.get('task') == task), None)
                if not found:
                    raise ValueError('Choose a supported local workflow or Auto.')
            values[key] = val
    if 'default_voice' in values:
        from .audio_engine import VOICES
        if values['default_voice'] not in VOICES:
            raise ValueError('Choose one of the Studio preset voices.')
    if 'default_audio_style' in values and values['default_audio_style'] not in ('dialogue', 'narration', 'silent_music'):
        raise ValueError('Choose a supported default audio style.')
    for key,low,high in [('vram_reserve_mb',512,8192),('disk_reserve_gb',1,500)]:
        if key in values and (not isinstance(values[key],(int,float)) or not low<=values[key]<=high):raise ValueError('Resource reserves are outside supported bounds.')
    if 'memory_profile' in values and values['memory_profile'] not in ['conservative','balanced','performance']:raise ValueError('Unknown resource profile.')
    for key in ['comfy_url', 'ollama_url']:
        if key in values:
            parsed = urlparse(values[key])
            if parsed.scheme != 'http' or parsed.hostname not in ['127.0.0.1', 'localhost'] or parsed.username or parsed.password or parsed.path not in ['', '/'] or parsed.query or parsed.fragment:
                raise HTTPException(422, 'AI service addresses must point to this computer over loopback HTTP.')
            values[key] = values[key].rstrip('/')
    save_settings(values)
    return settings


@app.get('/api/model-defaults')
async def model_defaults(session=Depends(require_session)):
    from .model_selection import model_defaults_summary
    return await model_defaults_summary()


@app.post('/api/events/ticket')
async def events_ticket(session=Depends(require_session)):
    return {'ticket': ticket(session, 'events')}


@app.websocket('/ws')
async def websocket(websocket: WebSocket):
    try:
        check_origin(websocket.headers.get('origin'))
        authorization=verify_ticket(websocket.query_params.get('ticket', ''), 'events', origin=websocket.headers.get('origin'), consume=True)
    except HTTPException:
        await websocket.close(code=1008)
        return
    await websocket.accept()
    cursor = int(websocket.query_params.get('after', '0'))
    try:
        while True:
            from .store import now
            if not db.one('SELECT hash FROM sessions WHERE hash=? AND expires>?',(authorization['session'],now())):
                await websocket.close(code=1008)
                return
            rows = db.all('SELECT * FROM events WHERE id>? ORDER BY id LIMIT 100', (cursor,))
            for row in rows:
                row['data'] = json.loads(row['data'])
                await websocket.send_json(row)
                cursor = row['id']
            await websocket.send_json({'kind': 'heartbeat', 'cursor': cursor})
            await asyncio.sleep(2)
    except (WebSocketDisconnect, RuntimeError):
        return


from .routes_production import router as production_router
app.include_router(production_router)
from .routes_director import router as director_router
app.include_router(director_router)
from .routes_editing import router as editing_router
app.include_router(editing_router)
from .continuity import router as continuity_router
app.include_router(continuity_router)
from .insights import router as insights_router
app.include_router(insights_router)
from .maintenance import router as maintenance_router
app.include_router(maintenance_router)
from .routes_setup import router as setup_router
app.include_router(setup_router)
from .routes_audio import router as audio_router
app.include_router(audio_router)
from .productions import router as productions_router
app.include_router(productions_router)
from .music_planning import router as music_router
app.include_router(music_router)
from .caption_engine import router as caption_router
app.include_router(caption_router)
from .tutorial_project import router as tutorial_router
app.include_router(tutorial_router)
from .first_shot import router as first_shot_router
app.include_router(first_shot_router)


from .master_export import router as master_router
app.include_router(master_router)

from .script_planning import router as script_router
app.include_router(script_router)

from .tool_setup import router as setup_tools_router
app.include_router(setup_tools_router)

from .app_updates import router as app_updates_router
app.include_router(app_updates_router)


# Register the browser fallback after every API route.
@app.get('/{path:path}')
async def frontend(path: str):
    if path.startswith(('api/', 'ws')):
        raise HTTPException(404, 'Operation not found.')
    root = (APP_ROOT / 'frontend' / 'dist').resolve()
    target = (root / path).resolve()
    if not target.is_relative_to(root):
        raise HTTPException(403, 'Invalid application path.')
    if target.is_file():
        return FileResponse(target)
    if (root / 'index.html').exists():
        return FileResponse(root / 'index.html')
    return JSONResponse({'detail': 'The frontend has not been built. Run the setup script.'}, status_code=503)
