"""Explicit, bounded calibration runs, isolated from the creator's current production."""
import json
import secrets
import tempfile
from pathlib import Path
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException
from PIL import Image, ImageDraw
from pydantic import BaseModel

from .config import ROOT
from .security import require_session
from .store import now, uid

router = APIRouter(prefix='/api/hardware')
SAMPLES = {
    'still': ('Starting photo', 'One 640 × 352 still, 12 sampling steps.'),
    'short-motion': ('Short motion', 'One 640 × 352 animation, 49 frames at 16 fps.'),
    'long-motion': ('Longer motion', 'One 640 × 352 animation, 81 frames at 16 fps.'),
    'speech': ('Speech', 'One brief line with the qualified local small voice pack.'),
    'sequence-export': ('Sequence export', 'A 30-second, 640 × 352 silent H.264 edit from a reference still.'),
}


def migrate(store):
    store.execute("""CREATE TABLE IF NOT EXISTS hardware_calibrations (
        id TEXT PRIMARY KEY, sample TEXT NOT NULL, project_id TEXT, job_id TEXT, error TEXT, created REAL)""")


def description(store):
    from .audio_engine import qualification
    from . import resource_broker
    migrate(store)
    resource_broker.migrate()
    options = []
    for key, (label, detail) in SAMPLES.items():
        reason = None
        if key == 'speech':
            if not qualification('voices-small'):
                reason = 'Qualify the small voice pack in Setup first.'
        elif key != 'sequence-export':
            workflow = 'qwen-image-21' if key == 'still' else 'wan22-i2v'
            row = store.one('SELECT body FROM workflow_registry WHERE id=?', (workflow,))
            if not row or json.loads(row['body']).get('status') != 'ready':
                reason = 'Check the installed ' + workflow + ' workflow in Setup first.'
        options.append({'id':key, 'label':label, 'detail':detail, 'unavailable':reason})
    history = store.all("""SELECT c.id,c.sample,c.project_id,c.job_id,c.created,c.error,j.status,j.error job_error,m.body
                           FROM hardware_calibrations c LEFT JOIN jobs j ON j.id=c.job_id
                           LEFT JOIN resource_measurements m ON m.job_id=j.id ORDER BY c.created DESC LIMIT 12""")
    for row in history:
        record = row.pop('body')
        row['measurement'] = json.loads(record) if record else None
    return {'samples':options, 'runs':history}


def reference(project_id, scene):
    from .media import add_asset, select_asset
    with tempfile.TemporaryDirectory(dir=ROOT/'temp') as folder:
        path = Path(folder)/'calibration.png'
        with Image.new('RGB', (640,352), '#27334a') as image:
            draw = ImageDraw.Draw(image)
            draw.polygon([(0,290),(200,80),(430,352)], fill='#465b67')
            draw.ellipse((443,44,533,134), fill='#e1bc82')
            image.save(path)
        asset = add_asset(project_id,scene['id'],None,'image',path,extra={'provenance':'hardware_calibration'})
    select_asset(asset['id'], approve=True)
    return asset


def enqueue(store, key, project):
    from .production import queue_snapshot, snapshot_for
    project_id = project['id']
    if key == 'speech':
        from .audio_engine import queue_sound
        return queue_sound(project_id,'voices-small',{'text':'A silver moon rises above the hills.','voice':'Ryan',
                                                        'language':'English','seed':18})['job_id']
    scene = store.add_scene(project_id, 'Moon over the hills', {
        'duration':5 if key == 'long-motion' else 3, 'seed':secrets.randbelow(2**31),
        'image_prompt':'A silver moon above low blue hills, evening light.', 'video_prompt':'A slow pan across blue hills toward the moon.'})
    if key == 'still':
        snapshot = snapshot_for(scene, project, 'image')
    else:
        asset = reference(project_id, scene)
        if key == 'sequence-export':
            from .exports import save_timeline, queue_export
            cut = project['timeline']
            clip = {'id':uid(),'scene_id':scene['id'],'asset_id':asset['id'],'duration':30,'trim_in':0,'trim_out':30,
                    'speed':1,'volume':1,'mute':True,'transition':'cut'}
            save_timeline(project_id, cut['revision'], [clip], [], {**cut['settings'],'width':640,'height':352,'fps':16})
            return queue_export(project_id)['id']
        snapshot = snapshot_for(store.scene(scene['id']),project,'video',asset)
    snapshot.update(manual_override=True, manual_requested_at=now(), calibration=True)
    return queue_snapshot('image' if key=='still' else 'video',snapshot)['id']


class Run(BaseModel):
    request_id: UUID
    sample: str
    confirmed: bool = False


@router.get('/calibration')
async def calibration(session=Depends(require_session)):
    from .resource_broker import db
    return description(db)


@router.post('/calibration')
async def start(body: Run, session=Depends(require_session)):
    from .resource_broker import db
    if not body.confirmed or body.sample not in SAMPLES:
        raise ValueError('Review and confirm one supported calibration sample.')
    options = description(db)['samples']
    identifier = str(body.request_id)
    with db.connect(True) as con:
        old = con.execute('SELECT * FROM hardware_calibrations WHERE id=?',(identifier,)).fetchone()
        if old:
            if old['sample'] != body.sample or not old['job_id']:
                raise HTTPException(409, old['error'] or 'This calibration request is already being prepared. Check its history.')
            return {'job_id':old['job_id'], 'project_id':old['project_id']}
        reason = next(o['unavailable'] for o in options if o['id']==body.sample)
        if reason:
            raise ValueError(reason)
        con.execute('INSERT INTO hardware_calibrations(id,sample,created) VALUES(?,?,?)',(identifier,body.sample,now()))
    try:
        project = db.create_project('Hardware calibration · '+SAMPLES[body.sample][0], mode='manual',
                                    settings={'auto_export':False, 'qa_enabled':False, 'hardware_calibration':True})
        db.execute('UPDATE hardware_calibrations SET project_id=? WHERE id=?',(project['id'],identifier))
        job_id = enqueue(db, body.sample, project)
        db.execute('UPDATE hardware_calibrations SET job_id=? WHERE id=?',(job_id,identifier))
        return {'project_id':project['id'], 'job_id':job_id}
    except Exception as error:
        db.execute('UPDATE hardware_calibrations SET error=? WHERE id=?',(str(error)[:350],identifier))
        raise
