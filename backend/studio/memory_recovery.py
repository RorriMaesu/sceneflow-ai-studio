"""Handle confirmed visual memory failures without resubmitting an uncertain render."""
import hashlib
import json

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from .security import require_session
from .hardware_budget import identity
from .resources import resources
from .store import encode, now

router = APIRouter(prefix='/api/jobs')
FAILURE = 'Hardware memory exhausted on this preset.'
WAIT = 'Waiting for memory review. A matching render ran out of memory. Open its recovery options in Activity.'


class VisualMemoryError(ValueError):
    pass


def execution_failure(messages):
    details = []
    exhausted = False
    for item in messages:
        if not isinstance(item, (list, tuple)) or len(item) < 2 or item[0] != 'execution_error' or not isinstance(item[1], dict):
            continue
        detail = item[1]
        message = str(detail.get('exception_message') or 'Generation failed')
        exception = str(detail.get('exception_type', '')).rsplit('.', 1)[-1].lower()
        exhausted |= exception in {'outofmemoryerror', 'memoryerror', '_arraymemoryerror'} or any(
            marker in message.lower() for marker in (
                'cuda out of memory', 'cuda error: out of memory', 'cuda_error_out_of_memory',
                'defaultcpuallocator: not enough memory', '[winerror 1455]'))
        details.append(message)
    message = '; '.join(details) or 'The backend interrupted this attempt.'
    return VisualMemoryError(FAILURE + ' ' + message) if exhausted else ValueError('ComfyUI generation failed: ' + message)


def migrate(con):
    con.execute("""CREATE TABLE IF NOT EXISTS visual_memory_incidents(
        job_id TEXT PRIMARY KEY,project_id TEXT NOT NULL,preset_key TEXT NOT NULL,resumed REAL)""")
    con.execute('CREATE INDEX IF NOT EXISTS visual_memory_open ON visual_memory_incidents(project_id,preset_key) WHERE resumed IS NULL')


def preset_key(kind, snapshot):
    # An unrelated scene/prompt can use the same demanding graph and shape.
    profile = [kind, snapshot.get('workflow_id'), snapshot.get('workflow_hash'), snapshot.get('width'),
               snapshot.get('height'), snapshot.get('frames') if kind == 'video' else None,
               len(snapshot.get('reference_assets') or []), bool(snapshot.get('ending_asset_id')),
               bool(snapshot.get('mask_asset_id')), snapshot.get('edit_operation')]
    return hashlib.sha256(encode(profile).encode()).hexdigest()


def record_failure(store, job, error):
    moment = now()
    key = preset_key(job['kind'], json.loads(job['snapshot']))
    with store.connect(True) as con:
        con.execute('INSERT OR IGNORE INTO visual_memory_incidents VALUES(?,?,?,NULL)', (job['id'], job['project_id'], key))
        con.execute("UPDATE jobs SET status='failed',error=?,finished=? WHERE id=?", (str(error)[:1800], moment, job['id']))
        for row in con.execute("SELECT id,snapshot FROM jobs WHERE project_id=? AND kind=? AND status='queued'", (job['project_id'], job['kind'])).fetchall():
            if preset_key(job['kind'], json.loads(row['snapshot'])) == key:
                con.execute('UPDATE jobs SET error=? WHERE id=?', (WAIT, row['id']))
    store.event('job.updated', {'job_id': job['id'], 'project_id': job['project_id'], 'scene_id': job['scene_id'], 'status': 'failed'})


def describe_shape(snap, kind):
    values = {'width': snap['width'], 'height': snap['height'], 'frames': snap['frames'] if kind == 'video' else None}
    values['label'] = f"{values['width']} × {values['height']}" + (f", {values['frames']} frames at {snap['fps']} fps" if kind == 'video' else '')
    return values


def qualified_lighter(store, job, original):
    # Imported/custom graphs may contain absolute canvas sizes outside the mapped inputs.
    if original.get('workflow_id') not in {'qwen-image-21','qwen-image-21-reference','wan22-i2v','wan22-first-last'} or original.get('edit_operation'):
        return None
    if not store.one("SELECT 1 FROM sqlite_master WHERE type='table' AND name='resource_measurements'"):
        return None
    observation = store.one('SELECT body FROM resource_measurements WHERE job_id=?', (job['id'],))
    if not observation:
        return None
    observed = json.loads(observation['body'])
    hardware, preset = observed.get('hardware') or {}, observed.get('preset') or {}
    if not hardware.get('uuid') or not hardware.get('driver') or not preset:
        return None
    current_hardware, current_preset, _ = identity(job, resources())
    if current_hardware != hardware or current_preset != preset:
        return None
    width, height = original['width'], original['height']
    frames = original['frames'] if job['kind'] == 'video' else 1
    parked = {r['preset_key'] for r in store.all(
        'SELECT preset_key FROM visual_memory_incidents WHERE project_id=? AND resumed IS NULL', (job['project_id'],))}
    def comparable(p):
        return {k: v for k,v in p.items() if k not in {'width','height','frames'}}
    best, best_volume = None, 0
    with store.connect() as con:
        matches = con.execute("""SELECT j.id,json_extract(j.snapshot,'$.width') width,json_extract(j.snapshot,'$.height') height,
            json_extract(j.snapshot,'$.frames') frames,m.body FROM resource_measurements m JOIN jobs j ON j.id=m.job_id
            WHERE j.status='completed' AND j.kind=? AND json_extract(j.snapshot,'$.workflow_hash')=?
            AND EXISTS(SELECT 1 FROM assets WHERE job_id=j.id AND kind=j.kind) ORDER BY j.finished DESC""", (job['kind'], original.get('workflow_hash')))
        for candidate in matches:
            measured = json.loads(candidate['body'])
            if measured.get('hardware') != hardware or comparable(measured.get('preset', {})) != comparable(preset):
                continue
            w, h = candidate['width'], candidate['height']
            f = candidate['frames'] if job['kind'] == 'video' else 1
            if not all(isinstance(v, int) and v > 0 for v in (w,h,f)) or w > width or h > height or f > frames:
                continue
            if w * height != h * width or not best_volume < w*h*f < width*height*frames:
                continue
            lighter = {**original, 'width': w, 'height': h, 'frames': f}
            if preset_key(job['kind'], lighter) in parked:
                continue
            best_volume = w*h*f
            best = {**describe_shape(lighter, job['kind']), 'candidate_id': candidate['id']}
    return best


def recovery(store, identifier):
    job = store.one('SELECT id,project_id,kind,status,snapshot FROM jobs WHERE id=?', (identifier,))
    if not job:
        raise KeyError('Job not found')
    info = {'incident_id': None, 'held': False, 'original': None, 'lighter': None, 'retry_job_id': None, 'reason': ''}
    if job['kind'] not in ('image','video'):
        return info
    incident = store.one('SELECT * FROM visual_memory_incidents WHERE job_id=?', (identifier,))
    if not incident and job['status'] == 'queued':
        key = preset_key(job['kind'], json.loads(job['snapshot']))
        incident = store.one('SELECT * FROM visual_memory_incidents WHERE project_id=? AND preset_key=? AND resumed IS NULL', (job['project_id'], key))
    if not incident:
        return info
    original_job = store.one('SELECT * FROM jobs WHERE id=?', (incident['job_id'],))
    snap = json.loads(original_job['snapshot'])
    existing = store.one('SELECT id FROM jobs WHERE request_key=?', ('memory-retry:' + original_job['id'],))
    scene = store.one('SELECT title FROM scenes WHERE id=?', (original_job['scene_id'],))
    info.update(incident_id=original_job['id'], held=incident['resumed'] is None,
                scene_title=snap.get('scene_title') or (scene['title'] if scene else 'the failed shot'),
                original=describe_shape(snap, job['kind']), retry_job_id=existing['id'] if existing else None)
    if not info['retry_job_id'] and not snap.get('memory_retry_of'):
        info['lighter'] = qualified_lighter(store, original_job, snap)
    info['reason'] = ('A smaller preset has completed for this workflow and hardware.' if info['lighter'] else
                      'The lighter attempt was already requested.' if info['retry_job_id'] else
                      'The one lighter attempt also reached its memory limit. Review the scene settings.' if snap.get('memory_retry_of') else
                      'No smaller matching preset has completed on this hardware. Test a shorter clip or a smaller image before retrying.')
    return info


class LighterRetry(BaseModel):
    candidate_id: str


@router.get('/{identifier}/memory-recovery')
def memory_recovery(identifier: str, session=Depends(require_session)):
    from .production import db
    return recovery(db, identifier)


@router.post('/{identifier}/memory-recovery/retry')
def retry(identifier: str, body: LighterRetry, session=Depends(require_session)):
    from .production import db, queue_snapshot
    info = recovery(db, identifier)
    if info['incident_id'] != identifier:
        raise HTTPException(409, 'Open the failed render to choose its lighter preset.')
    if info['retry_job_id']:
        return {'job_id': info['retry_job_id']}
    option = info['lighter']
    if not option or option['candidate_id'] != body.candidate_id:
        raise HTTPException(409, 'The chosen lighter preset is unavailable. Refresh its recovery options.')
    job = db.one('SELECT kind,snapshot FROM jobs WHERE id=?', (identifier,))
    snapshot = json.loads(job['snapshot'])
    scene = db.one('SELECT s.revision_id,s.body,p.archived FROM scenes s JOIN projects p ON p.id=s.project_id WHERE s.id=? AND p.id=?',
                   (snapshot['scene_id'], snapshot['project_id']))
    if not scene or scene['archived'] or json.loads(scene['body']).get('disabled') or scene['revision_id'] != snapshot.get('scene_revision_id'):
        raise HTTPException(409, 'This shot changed or was excluded. Request a new take from the current scene.')
    snapshot.update(width=option['width'], height=option['height'], manual_requested_at=now(), manual_override=True, memory_retry_of=identifier)
    if job['kind'] == 'video':
        snapshot.update(frames=option['frames'], requested_duration=(option['frames']-1)/snapshot['fps'])
    snapshot['config'] = {**snapshot.get('config', {}), **{k: snapshot[k] for k in ('width','height','frames') if k in snapshot}}
    result = queue_snapshot(job['kind'], snapshot, priority=30, recovery_of=identifier)
    return {'job_id': result['id']}


@router.post('/{identifier}/memory-recovery/resume')
def resume(identifier: str, session=Depends(require_session)):
    from .production import db
    with db.connect(True) as con:
        incident = con.execute('SELECT * FROM visual_memory_incidents WHERE job_id=?', (identifier,)).fetchone()
        if not incident:
            raise KeyError('Memory incident not found')
        if incident['resumed'] is None:
            con.execute('UPDATE visual_memory_incidents SET resumed=? WHERE job_id=?', (now(), identifier))
            for row in con.execute("SELECT id,kind,snapshot FROM jobs WHERE project_id=? AND status='queued' AND error=?", (incident['project_id'],WAIT)).fetchall():
                if preset_key(row['kind'], json.loads(row['snapshot'])) == incident['preset_key']:
                    con.execute('UPDATE jobs SET error=NULL WHERE id=?', (row['id'],))
    db.event('memory.resumed', {'job_id': identifier, 'project_id': incident['project_id']})
    return {'resumed': True}
