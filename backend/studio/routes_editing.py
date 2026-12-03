import asyncio
import hashlib
import json
from pathlib import Path

from fastapi import APIRouter,Depends,HTTPException,Request,UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel,ConfigDict,Field

from .adapters import graph_hash,registry,validate_graph,validate_media_mappings
from .bundles import backup_titles,create_bundle,download_name,restore_bundle
from . import bundle_storage, restore_reviews
from .config import ROOT
from .exports import save_timeline
from .media import add_asset,select_asset
from .production import pause,supersede_pending
from .security import require_session,ticket,verify_ticket
from .store import db,encode,now,uid

router=APIRouter(prefix='/api')


@router.post('/assets/{identifier}/qa')
async def review_asset(identifier:str,values:dict|None=None,session=Depends(require_session)):
    from .quality import queue_review
    return await queue_review(identifier,(values or {}).get('model'))


@router.get('/projects/{identifier}/qa')
async def reviews(identifier:str,session=Depends(require_session)):
    db.project(identifier)
    return [{**row,'body':json.loads(row['body'])} for row in db.all('SELECT q.* FROM qa q JOIN assets a ON a.id=q.asset_id WHERE a.project_id=? ORDER BY q.created DESC',(identifier,))]


async def receive(file,suffix,limit,*,preflight=False):
    from .storage import cache_file
    path=cache_file(uid()+suffix);total=0
    if preflight and file.size is not None:
        if file.size > limit:
            raise HTTPException(413, 'This file exceeds the supported import size.')
        bundle_storage.check_space(path.parent, file.size)
    try:
        with path.open('wb') as out:
            while data:=await file.read(1024*1024):
                total+=len(data)
                if total>limit:raise HTTPException(413,'This file exceeds the supported import size.')
                out.write(data)
    except BaseException:
        path.unlink(missing_ok=True);raise
    return path


@router.post('/projects/{identifier}/import-media')
async def import_media(identifier:str,file:UploadFile,scene_id:str|None=None,role:str|None=None,session=Depends(require_session)):
    db.project(identifier)
    if scene_id and db.scene(scene_id)['project_id']!=identifier:raise ValueError('Scene and project do not match.')
    suffix=Path(file.filename or '').suffix.lower()
    kind='video' if suffix in ['.mp4','.webm','.mkv','.mov'] else 'audio' if suffix in ['.wav','.mp3','.flac','.ogg','.m4a'] else None
    if not kind:raise ValueError('Import a standard video or audio file.')
    if role is not None and role not in ['music','voiceover','effects']:raise ValueError('Choose music, speech or sound effects for imported audio.')
    if kind=='video' and not scene_id:raise ValueError('Select a scene for imported video.')
    path=await receive(file,suffix,2*1024**3)
    try:
        asset=await asyncio.to_thread(add_asset,identifier,scene_id,None,kind,path,None,{'provenance':'user_import','original_name':Path(file.filename).name,**({'role':role} if role and kind=='audio' else {})})
        if kind=='video':select_asset(asset['id'],True)
        return {'asset_id':asset['id']}
    finally:path.unlink(missing_ok=True)


@router.get('/projects/{identifier}/timeline/history')
async def timeline_history(identifier:str,session=Depends(require_session)):
    db.project(identifier)
    db.execute('CREATE TABLE IF NOT EXISTS timeline_revisions(project_id TEXT,revision INTEGER,body TEXT,created REAL,PRIMARY KEY(project_id,revision))')
    rows=db.all('SELECT * FROM timeline_revisions WHERE project_id=? ORDER BY revision DESC',(identifier,))
    return [{**r,'body':json.loads(r['body'])} for r in rows]


@router.post('/projects/{identifier}/timeline/restore/{revision}')
async def restore_timeline(identifier:str,revision:int,session=Depends(require_session)):
    row=db.one('SELECT * FROM timeline_revisions WHERE project_id=? AND revision=?',(identifier,revision))
    if not row:raise KeyError('Timeline revision not found')
    value=json.loads(row['body']);current=db.project(identifier)['timeline']
    return save_timeline(identifier,current['revision'],value['clips'],value['audio'],value['settings'])


@router.post('/scenes/{identifier}/restore/{revision}')
async def restore_scene(identifier:str,revision:int,session=Depends(require_session)):
    row=db.one('SELECT * FROM scene_revisions WHERE scene_id=? AND number=?',(identifier,revision))
    if not row:raise KeyError('Scene revision not found')
    body=json.loads(row['body']);title=body.pop('title');current=db.scene(identifier)
    result=db.update_scene(identifier,current['revision'],title,body);supersede_pending(identifier)
    return result


@router.post('/scenes/{identifier}/duplicate')
async def duplicate_scene(identifier:str,session=Depends(require_session)):
    scene=db.scene(identifier)
    return db.add_scene(scene['project_id'],scene['title']+' · Copy',scene['body'])


@router.post('/projects/{identifier}/backup')
async def backup(identifier:str,session=Depends(require_session)):
    return await asyncio.to_thread(create_bundle,identifier)


@router.post('/productions/{identifier}/backup')
async def production_backup(identifier:str,session=Depends(require_session)):
    return await asyncio.to_thread(create_bundle,identifier,production=True)


@router.get('/backups')
async def backups(session=Depends(require_session)):
    from .storage import backup_files
    titles = backup_titles()
    records = []
    for path in backup_files():
        identifier = path.name.split('.')[0]
        details = path.stat()
        records.append({'id':identifier, 'filename':path.name, 'bytes':details.st_size,
                        'created':details.st_mtime, 'title':titles.get(identifier)})
    return sorted(records, key=lambda row:row['created'], reverse=True)


@router.post('/backups/{identifier}/ticket')
async def backup_ticket(identifier:str,session=Depends(require_session)):
    from uuid import UUID
    from .storage import backup_file
    identifier=str(UUID(identifier));path=backup_file(identifier)
    if not path.is_file():raise KeyError('Backup not found')
    value=ticket(session,'backup',identifier,ttl=300)
    return {'url':f'/api/backups/{identifier}/download?ticket={value}'}


@router.get('/backups/{identifier}/download')
async def download_backup(identifier:str,request:Request,ticket:str=''):
    from uuid import UUID
    identifier=str(UUID(identifier));verify_ticket(ticket,'backup',identifier,origin=request.headers.get('origin'))
    from .storage import backup_file
    path=backup_file(identifier)
    return FileResponse(path,filename=download_name(backup_titles().get(identifier), path.stat().st_mtime))


@router.post('/backups/restore')
async def restore(file:UploadFile,session=Depends(require_session)):
    suffix = Path(file.filename or '').suffix.lower()
    if suffix != '.zip':
        # Preserve valid native backups from clients that supply a generic upload filename.
        signature = await file.read(2)
        await file.seek(0)
        if signature != b'PK':
            if suffix in {'.exe','.msi','.bat','.cmd'}:
                raise ValueError('This is an installer or launcher. Choose a SceneFlow project backup ZIP.')
            if suffix in {'.mp4','.mkv','.mov','.webm','.avi'}:
                raise ValueError('This is a finished movie. To open its editable scenes and timeline, choose the SceneFlow project backup ZIP.')
            raise ValueError('Choose the ZIP file created by the project backup command in your original studio.')
    path=await receive(file,'.zip',bundle_storage.MAX_BUNDLE_BYTES,preflight=True)
    try:return await asyncio.to_thread(restore_bundle,path)
    finally:path.unlink(missing_ok=True)


async def receive_backup_stream(request, path):
    length = request.headers.get('content-length')
    expected = int(length) if length is not None else None
    if expected is not None:
        if not 0 <= expected <= bundle_storage.MAX_BUNDLE_BYTES:
            raise HTTPException(413, 'This backup exceeds the supported 10 GiB limit.')
        bundle_storage.check_space(path.parent, expected)
    total = 0
    digest = hashlib.sha256()
    with path.open('xb') as out:
        async for block in request.stream():
            total += len(block)
            if total > bundle_storage.MAX_BUNDLE_BYTES:
                raise HTTPException(413, 'This backup exceeds the supported 10 GiB limit.')
            if expected is None:
                bundle_storage.check_space(path.parent, len(block))
            out.write(block)
            digest.update(block)
    if expected is not None and total != expected:
        raise ValueError('The upload stopped before the whole backup arrived. Choose the file again.')
    return digest.hexdigest()


async def finish_before_cleanup(function, *args):
    worker = asyncio.create_task(asyncio.to_thread(function, *args))
    try:
        return await asyncio.shield(worker)
    except asyncio.CancelledError:
        try:
            await worker
        finally:
            raise


@router.post('/backups/review-upload')
async def review_upload(request: Request, session=Depends(require_session)):
    from .bundles import inspect_bundle
    identifier, path = restore_reviews.begin(db, session)
    try:
        checksum = await receive_backup_stream(request, path)
        preview = await finish_before_cleanup(inspect_bundle, path)
        preview.update(archive_sha256=checksum, cache_folder=str(path.parent), upload_bytes=path.stat().st_size)
        return restore_reviews.ready(db, identifier, preview)
    except BaseException:
        row = db.one('SELECT * FROM restore_reviews WHERE id=?', (identifier,))
        if row:
            restore_reviews.finish(db, row)
        raise
    finally:
        restore_reviews.active.discard(identifier)


@router.post('/backups/{identifier}/recheck')
def recheck_review(identifier:str,session=Depends(require_session)):
    from .bundles import inspect_bundle
    from . import storage
    row = restore_reviews.owned(db,identifier,session)
    path = Path(row['path'])
    storage.reject_links(path)
    if not path.is_file() or storage.identity(path.parent) != row['volume']:
        raise ValueError('Reconnect the drive holding the uploaded backup and recheck space.')
    old = json.loads(row['preview'])
    current = inspect_bundle(path)
    with db.transaction():
        restore_reviews.owned(db,identifier,session)
        return restore_reviews.ready(db,identifier,{**old,**current})


@router.delete('/backups/{identifier}/review')
def discard_review(identifier: str, session=Depends(require_session)):
    with db.transaction():
        row = restore_reviews.owned(db, identifier, session)
        restore_reviews.finish(db, row)
    return {'discarded': True}


@router.post('/backups/{identifier}/restore')
async def confirm_restore(identifier: str, session=Depends(require_session)):
    row, path, preview = restore_reviews.claim(db, identifier, session)
    def checked_restore():
        with path.open('rb') as source:
            checksum = hashlib.file_digest(source, 'sha256').hexdigest()
        if checksum != preview['archive_sha256']:
            raise ValueError('The uploaded backup changed. Select it again to review the current file.')
        return restore_bundle(path, expected_volumes=preview['volumes'])
    try:
        return await finish_before_cleanup(checked_restore)
    finally:
        restore_reviews.active.discard(identifier)
        restore_reviews.finish(db, row)


class WorkflowInput(BaseModel):
    model_config=ConfigDict(extra='forbid')
    name:str=Field(min_length=1,max_length=160)
    family:str=Field(min_length=1,max_length=100)
    task:str=Field(pattern='^(text_to_image|image_to_video)$')
    graph:dict
    mappings:dict
    output_nodes:list[str]=Field(min_length=1,max_length=5)
    constraints:dict=Field(default_factory=lambda:{'multiple':16,'max_width':832,'max_height':480,'max_frames':81,'frames_multiple':4,'frames_offset':1})


def validate_mappings(body):
    if len(encode(body.graph))>2*1024**2:raise ValueError('The workflow exceeds 2 MB.')
    allowed={'positive_prompt','negative_prompt','seed','width','height','frames','fps','source_image','output_prefix','image_steps'}
    required={'positive_prompt','seed','width','height'}|({'source_image','frames','fps'} if body.task=='image_to_video' else set())
    if set(body.mappings)-allowed or required-set(body.mappings):raise ValueError('Map prompt, seed and dimensions, plus source still, frames and fps for video.')
    for mappings in body.mappings.values():
        for target in mappings if isinstance(mappings,list) else [mappings]:
            if not isinstance(target,dict) or set(target)!={'node','input'} or target['node'] not in body.graph or target['input'] not in body.graph[target['node']].get('inputs',{}):
                raise ValueError('A mapping must identify an existing workflow node input.')
    c=body.constraints
    for key in ['multiple','max_width','max_height','max_frames','frames_multiple','frames_offset']:
        if key in c and (not isinstance(c[key],int) or not 0<=c[key]<=4096):raise ValueError('Workflow limits must be bounded integers.')
    if c.get('multiple',0)<1 or c.get('frames_multiple',1)<1 or not 64<=c.get('max_width',0)<=2048 or not 64<=c.get('max_height',0)<=2048 or c.get('max_frames',81)>241:
        raise ValueError('Use conservative bounded dimensions and frame counts for this computer.')


@router.post('/workflows/import')
async def import_workflow(body:WorkflowInput,session=Depends(require_session)):
    validate_mappings(body)
    media_reasons=validate_media_mappings(body.model_dump())
    if media_reasons:raise ValueError('; '.join(media_reasons))
    if not registry.info:await registry.discover()
    reasons=validate_graph(body.graph,registry.info,body.output_nodes)
    identifier=uid();entry={'id':identifier,**body.model_dump(),'workflow_hash':graph_hash(body.graph),'imported':True,'tested':False,'capabilities':{'source_image':body.task=='image_to_video','audio':any(n.get('class_type')=='SaveAudio' for n in body.graph.values())},'status':'ready' if not reasons else 'unavailable','reasons':reasons}
    db.execute('INSERT INTO workflow_registry VALUES(?,?,?)',(identifier,encode(entry),now()))
    db.event('workflow.imported',{'workflow_id':identifier})
    return entry
