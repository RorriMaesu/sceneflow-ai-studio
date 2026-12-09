import asyncio
from pathlib import Path
from fastapi import APIRouter,Depends,UploadFile
from pydantic import BaseModel,ConfigDict,Field
from .security import require_session
from .store import db
from . import script_audio,audio_engine

router=APIRouter(prefix='/api')
class Strict(BaseModel):
    model_config=ConfigDict(extra='forbid')
class Cast(Strict):
    name:str=Field(min_length=1,max_length=100)
    voice:str='Ryan'
    language:str='English'
    role:str=Field(default='',max_length=40)
    appearance:str=Field(default='',max_length=400)
    personality:str=Field(default='',max_length=300)
    speech_style:str=Field(default='',max_length=200)
class CastEdit(Strict):
    name:str|None=Field(default=None,min_length=1,max_length=100)
    voice:str|None=None
    language:str|None=None
    role:str|None=Field(default=None,max_length=40)
    appearance:str|None=Field(default=None,max_length=400)
    personality:str|None=Field(default=None,max_length=300)
    speech_style:str|None=Field(default=None,max_length=200)
class Line(Strict):
    text:str=Field(min_length=1,max_length=600)
    scene_id:str|None=None
    cast_id:str|None=None
    start:float|None=Field(default=None,ge=0,le=36000,allow_inf_nan=False)
    delivery:str=Field(default='',max_length=200)
class EditLine(Line):
    revision:int
class SelectRecording(Strict):
    asset_id:str
    revision:int
class Place(Strict):
    asset_id:str
    start:float=Field(default=0,ge=0,le=36000,allow_inf_nan=False)
class Cue(Strict):
    kind:str=Field(pattern='^(music|effects)$')
    prompt:str=Field(min_length=1,max_length=2000)
    seconds:float=Field(ge=1,le=240,allow_inf_nan=False)
    lyrics:str=Field(default='',max_length=6000)
    instrumental:bool=True
    seed:int=Field(default=26102026,ge=0,lt=2**63)
    scene_id:str|None=None

@router.get('/projects/{project_id}/sound')
async def view(project_id:str,session=Depends(require_session)):
    return {**script_audio.view(project_id),'voices':audio_engine.VOICES,'languages':audio_engine.LANGUAGES,
            'tools':{key:{'ready':audio_engine.pack_ready(key),'tested_seconds':(audio_engine.qualification(key) or {}).get('body',{}).get('tested_seconds'),'tested_lengths':(audio_engine.qualification(key) or {}).get('body',{}).get('tested_lengths',{}),'vocal':'vocal' in (audio_engine.qualification(key) or {}).get('body',{}).get('capabilities',[])} for key in ['voices-small','voices-expressive','music','effects']}}
@router.post('/projects/{project_id}/cast')
async def cast(project_id:str,body:Cast,session=Depends(require_session)):
    return script_audio.add_cast(project_id,**body.model_dump())
@router.patch('/projects/{project_id}/cast/{identifier}')
async def edit_cast(project_id:str,identifier:str,body:CastEdit,session=Depends(require_session)):
    return script_audio.update_cast(project_id,identifier,body.model_dump(exclude_none=True))
@router.post('/projects/{project_id}/lines')
async def line(project_id:str,body:Line,session=Depends(require_session)):
    return script_audio.save_line(project_id,body.model_dump())
@router.patch('/projects/{project_id}/lines/{identifier}')
async def edit_line(project_id:str,identifier:str,body:EditLine,session=Depends(require_session)):
    return script_audio.save_line(project_id,body.model_dump(exclude={'revision'}),identifier,body.revision)
@router.post('/projects/{project_id}/lines/{identifier}/speak')
async def speak(project_id:str,identifier:str,session=Depends(require_session)):
    return await asyncio.to_thread(script_audio.queue_line,project_id,identifier)
@router.post('/projects/{project_id}/lines/{identifier}/place')
async def place_line(project_id:str,identifier:str,session=Depends(require_session)):
    return await asyncio.to_thread(script_audio.place_line,project_id,identifier)

@router.post('/projects/{project_id}/lines/{identifier}/select-recording')
async def select_recording(project_id:str,identifier:str,body:SelectRecording,session=Depends(require_session)):
    return await asyncio.to_thread(script_audio.select_recording,project_id,identifier,body.revision,body.asset_id)

@router.post('/projects/{project_id}/lines/{identifier}/review-picture')
async def review_picture(project_id:str,identifier:str,body:SelectRecording,session=Depends(require_session)):
    return await asyncio.to_thread(script_audio.review_picture,project_id,identifier,body.revision,body.asset_id)

@router.post('/projects/{project_id}/lines/{identifier}/import-recording')
async def import_recording(project_id:str,identifier:str,revision:int,file:UploadFile,session=Depends(require_session)):
    from .media import add_asset
    from .routes_editing import receive
    from .store import Conflict
    line=db.one('SELECT * FROM script_lines WHERE id=? AND project_id=?',(identifier,project_id))
    if not line:raise KeyError('Choose a script line in this project.')
    if line['revision']!=revision:raise Conflict('Refresh this line before importing its pickup.')
    name=Path(file.filename or '').name
    suffix=Path(name).suffix.lower()
    if suffix not in ('.wav','.flac','.mp3','.ogg','.m4a'):raise ValueError('Choose a supported audio recording.')
    path=await receive(file,suffix,2*1024**3)
    try:
        imported=await asyncio.to_thread(add_asset,project_id,line['scene_id'],None,'audio',path,None,
                                          {'original_name':name,'provenance':'script_recording','role':'voiceover',
                                           'script_line_id':identifier,'script_revision':revision})
        return await asyncio.to_thread(script_audio.select_recording,project_id,identifier,revision,imported['id'])
    finally:path.unlink(missing_ok=True)
@router.post('/projects/{project_id}/sound/place')
async def place(project_id:str,body:Place,session=Depends(require_session)):
    return script_audio.place(project_id,body.asset_id,body.start)
@router.post('/projects/{project_id}/sound/cues')
async def cue(project_id:str,body:Cue,session=Depends(require_session)):
    db.project(project_id)
    return await asyncio.to_thread(audio_engine.queue_sound,project_id,body.kind,body.model_dump(exclude={'kind','scene_id'}),body.scene_id)

@router.post('/projects/{project_id}/sound/speak-missing')
async def missing_speech(project_id:str,session=Depends(require_session)):
    return await asyncio.to_thread(script_audio.queue_missing,project_id)

@router.post('/projects/{project_id}/sound/place-script')
async def place_script(project_id:str,session=Depends(require_session)):
    return script_audio.place_script(project_id)
