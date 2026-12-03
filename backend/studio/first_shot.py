"""One local text-to-image, image-to-video and MP4 production for a first-time filmmaker."""
import asyncio
from textwrap import shorten
from uuid import UUID

from fastapi import APIRouter, Depends
import httpx
from pydantic import BaseModel, ConfigDict, Field

from . import comfy_setup, storage
from .adapters import registry
from .config import settings
from .media import executable
from .production import Dispatcher, pause, produce, state
from .resource_broker import required
from .resources import resources
from .security import require_session
from .store import Conflict, db, encode, now

router = APIRouter(prefix='/api/first-shot')
GIB = 1024 ** 3
PRESET = {'width': 640, 'height': 352, 'fps': 16, 'frames': 33, 'seconds': 2,
          'image_model': 'Qwen Image 2.1 INT8', 'video_model': 'Wan 2.2 I2V FP8 + LightX2V'}
SUGGESTION = ('A small red sailboat glides from left to right across a still alpine lake. '
              'A thin wake trails behind it. Locked camera, soft morning light, one uninterrupted shot.')
REQUIRED_WORKFLOWS = ('qwen-image-21', 'wan22-i2v')
PENDING = ('queued', 'running', 'submitted', 'reconciling', 'awaiting_review')


class ShotRequest(BaseModel):
    model_config = ConfigDict(extra='forbid', str_strip_whitespace=True)
    request_id: UUID
    prompt: str = Field(min_length=3, max_length=1200)


def migrate(store=None):
    store = store or db
    store.execute('''CREATE TABLE IF NOT EXISTS first_shot_requests(
        request_id TEXT PRIMARY KEY, project_id TEXT NOT NULL UNIQUE REFERENCES projects(id),
        scene_id TEXT NOT NULL REFERENCES scenes(id), prompt TEXT NOT NULL, created REAL NOT NULL)''')
    store.execute('CREATE INDEX IF NOT EXISTS first_shot_newest ON first_shot_requests(created DESC)')
    store.execute('CREATE INDEX IF NOT EXISTS jobs_project_created ON jobs(project_id, created DESC)')


def check_storage():
    folders = storage.status()
    by_id = {root['id']: root for root in folders['roots']}
    chosen = [by_id.get(folders['routes'].get(role)) for role in ('cache', 'images', 'videos', 'exports')]
    if not all(chosen):
        return None, 'Choose a folder under Setup & downloads for pictures, motion, temporary files and finished videos.'
    if any(not root['available'] for root in chosen):
        return None, 'Reconnect the drive you selected, or choose an available folder under Setup & downloads.'
    path = str(storage.checked_root(chosen[-1]['id']) / 'sceneflow' / 'exports')
    reserve = settings.get('disk_reserve_gb', 5)
    if any(root['free_bytes'] < reserve * GIB + 256 * 1024 ** 2 for root in chosen):
        return path, f'Free at least 256 MB above the {reserve:g} GB studio reserve on each selected media drive.'
    return path, None


async def engine_stats():
    try:
        address = comfy_setup.local_address(settings['comfy_url'])
    except ValueError:
        return None
    return await comfy_setup.probe(address)


async def readiness():
    stats, hardware = await asyncio.gather(engine_stats(), asyncio.to_thread(resources))
    connected = stats is not None
    discovered, discovery_error = [], None
    if connected:
        try:
            discovered = await registry.discover()
        except (httpx.HTTPError, OSError, ValueError, ImportError) as exc:
            discovery_error = str(exc)
    engine = await comfy_setup.engine_status(info=registry.info if discovered else {}, connected=connected, stats=stats)
    checks = []
    def add(identifier, label, ok, detail):
        checks.append({'id': identifier, 'label': label, 'state': 'ready' if ok else 'blocked', 'detail': detail})

    add('engine', 'Local image and motion engine', connected,
        'ComfyUI is connected on this PC.' if connected else 'Connect or start ComfyUI on this PC, then check again.')
    # Use the device selected by ComfyUI, even on a machine with several adapters.
    devices = (stats or {}).get('devices') or []
    device = devices[0] if devices and isinstance(devices[0], dict) else {}
    monitor = hardware.get('gpu') or {}
    gpu_name = device.get('name') if connected else monitor.get('name')
    gpu_bytes = device.get('vram_total') if connected else monitor.get('total')
    gpu = {'name': str(gpu_name), 'total_bytes': gpu_bytes} if gpu_name and isinstance(gpu_bytes, (float,int)) else None
    supported_gpu = bool(gpu and 'nvidia' in gpu['name'].lower() and gpu['total_bytes'] >= 15 * GIB)
    can_measure_gpu = isinstance(monitor.get('free'), (float, int))
    gpu_detail = f"{gpu['name']} has {gpu['total_bytes']/GIB:.1f} GiB of video memory. " if gpu else 'Video memory could not be verified. '
    if not supported_gpu:
        gpu_detail += 'This guided preset needs a 16 GB-class NVIDIA GPU. The editing tutorial can run without it.'
    elif not can_measure_gpu:
        gpu_detail += 'Studio cannot read free GPU memory from the NVIDIA driver. Check that the NVIDIA driver is working, then reopen Studio and check again.'
    else:
        gpu_detail += 'This meets the measured preset.'
    add('gpu', 'Graphics card', supported_gpu and can_measure_gpu, gpu_detail)

    ram = (stats or {}).get('system', {}).get('ram_total') or hardware.get('ram_total', 0)
    enough_ram = ram >= 30 * GIB
    ram_message = f"{ram/GIB:.1f} GiB installed. This preset was measured on a 32 GB-class PC."
    available = hardware.get('ram_available')
    if available is not None:
        still_need = required({'kind': 'image', 'snapshot': PRESET})['ram_free'] / GIB + 1
        video_need = required({'kind': 'video', 'snapshot': PRESET})['ram_free'] / GIB + 1
        ram_message += f" {available/GIB:.1f} GiB available now. The queue waits for {still_need:g} GiB for the picture and {video_need:g} GiB for motion."
    add('memory', 'System memory', enough_ram, ram_message)
    by_id = {entry['id']: entry for entry in discovered}
    incomplete = [model['name'] for model in engine.get('models', []) if model.get('incomplete')]
    models_ready = all(by_id.get(k, {}).get('status') == 'ready' for k in REQUIRED_WORKFLOWS) and not incomplete
    reasons = [reason for k in REQUIRED_WORKFLOWS for reason in by_id.get(k, {}).get('reasons', [])]
    add('models', 'Starting picture and motion models', models_ready,
        'ComfyUI verified the Qwen and Wan workflow nodes and model names.' if models_ready else
        ('Connect ComfyUI so Studio can inspect the available models.' if not connected else
         'The model file ' + incomplete[0] + ' has an incomplete or unexpected size. Finish or replace that download, then refresh ComfyUI.' if incomplete else
         'ComfyUI could not list its workflow nodes. Check the connection and try again.' if discovery_error else
         'Check the required models and nodes in ComfyUI, then check again.' + (' ' + reasons[0][:200] if reasons else '')))
    try:
        export_path, folder_error = await asyncio.to_thread(check_storage)
    except (ValueError, OSError):
        export_path, folder_error = None, 'Reconnect the selected media drive or choose another folder in Setup & downloads.'
    add('storage', 'Finished-video folder', not folder_error, folder_error or export_path)
    try:
        executable('ffmpeg')
        executable('ffprobe')
        encoder_available = True
    except (ValueError, OSError):
        encoder_available = False
    add('exporter', 'MP4 exporter', encoder_available,
        'The local MP4 tools are available.' if encoder_available else 'Reopen the full Windows installer and choose this Studio folder to restore the MP4 tools.')
    return {'ready': all(c['state'] == 'ready' for c in checks), 'checks': checks, 'gpu': gpu, 'storage_path': export_path,
            'preset': PRESET, 'suggested_prompt': SUGGESTION, 'models': engine.get('models', []),
            'download_bytes': engine.get('download_bytes'), 'comfy': engine}


def existing_request(request):
    row = db.one('''SELECT r.*, p.archived FROM first_shot_requests r JOIN projects p ON p.id=r.project_id
        WHERE r.request_id=?''', (str(request.request_id),))
    if row and (row['archived'] or row['prompt'] != request.prompt):
        raise Conflict('This request belongs to a different or archived shot. Choose Make another shot to start a new one.')
    return run_status(row['project_id']) if row else None


def run_status(project_id):
    row = db.one('''SELECT r.*, p.title, p.archived, p.mode, s.revision, s.selected_image_id, s.selected_video_id,
        (SELECT count(*) FROM scenes WHERE project_id=p.id) AS scene_count
        FROM first_shot_requests r JOIN projects p ON p.id=r.project_id JOIN scenes s ON s.id=r.scene_id
        WHERE r.project_id=?''', (project_id,))
    if not row or row['archived']:
        raise KeyError('This guided shot is no longer in My productions.')
    export = db.one('''SELECT a.id, j.created FROM assets a JOIN jobs j ON j.id=a.job_id
        WHERE a.project_id=? AND a.kind='export' AND j.status='completed' AND
        COALESCE(json_extract(j.snapshot,'$.is_editing_preview'),0)=0 ORDER BY a.created DESC LIMIT 1''', (project_id,))
    job_query = """SELECT id,kind,status,error,progress,finished,created,snapshot FROM jobs WHERE project_id=?
        AND kind IN ('image','video','export') AND COALESCE(json_extract(snapshot,'$.is_editing_preview'),0)=0"""
    job = db.one(job_query + " AND status IN ('queued','running','submitted','reconciling','awaiting_review') ORDER BY created DESC LIMIT 1", (project_id,))
    if not job:
        job = db.one(job_query + ' ORDER BY created DESC LIMIT 1', (project_id,))
    # An older downloadable MP4 may still exist during a new take in the editor.
    # Prefer the newer job until its own delivery is ready.
    if export and job and job['created'] > export['created']:
        export = None
    result = {'project_id': project_id, 'scene_id': row['scene_id'], 'title': row['title'], 'prompt': row['prompt'],
              'still_id': row['selected_image_id'], 'clip_id': row['selected_video_id'], 'export_id': export['id'] if export else None,
              'job_id': job['id'] if job else None, 'progress': job['progress'] if job else None, 'retryable': False}
    if export:
        return {**result, 'stage': 'complete', 'message': 'Your silent MP4 is ready. The starting picture and moving take are saved in the editable project.'}
    if job and job['status'] == 'needs_attention':
        return {**result, 'stage': 'attention', 'message': 'Studio cannot confirm the previous attempt. Open the project and review its job history before starting another render.'}
    paused = state(project_id)['paused']
    if paused and (not job or job['status'] not in ('running','submitted','reconciling')):
        if row['mode'] != 'automatic' or row['scene_count'] != 1 or row['revision'] != 1:
            return {**result, 'stage': 'attention', 'message': 'This shot was changed in the editor. Open in editor to continue from the saved takes.'}
        active = active_run_project()
        if active and active['project_id'] != project_id:
            return {**result, 'stage': 'paused', 'message': 'Another guided shot is running. You can resume this shot when the other one finishes or is paused.'}
    if job and job['status'] == 'cancelled' and job['error'] == 'Restored history. Work is not resumed automatically.' and paused:
        return {**result, 'stage': 'paused', 'retryable': True, 'message': 'Your backup is open. Resume this shot to continue from its saved takes.'}
    if job and job['status'] in ('failed', 'cancelled'):
        detail = (job['error'] or '').strip()
        if 'out of memory' in detail.lower() or 'outofmemory' in detail.lower():
            detail = 'The graphics card ran out of memory. Close other GPU-heavy apps before trying again.'
        return {**result, 'stage': 'attention', 'retryable': True,
                'message': (detail[:350] or 'This attempt stopped.') + ' Earlier completed takes are saved.'}
    if paused and (not job or job['status'] not in ('running', 'submitted', 'reconciling')):
        return {**result, 'stage': 'paused', 'retryable': True, 'message': 'Production is paused. Resume this shot when you are ready.'}
    if job and job['status'] == 'awaiting_review':
        return {**result, 'stage': 'attention', 'message': 'Open the project to review the current take or changes.'}
    if job and job['status'] in PENDING:
        stage = 'queued' if job['status'] == 'queued' else job['kind']
        queued = {'image': 'Your starting picture is queued.', 'video': 'Your motion clip is queued.', 'export': 'Your MP4 export is queued.'}
        messages = {'queued': queued[job['kind']], 'image': 'Qwen is creating the starting picture.',
                    'video': 'Wan is turning the selected picture into a moving shot.', 'export': 'Studio is assembling and checking the finished MP4.'}
        message = job['error'] or messages[stage]
        memory_messages = ('Waiting for enough computer memory.', 'Windows has too little memory headroom')
        if stage == 'queued' and job['kind'] in ('image', 'video') and message.startswith(memory_messages):
            needed = required(job)['ram_free'] / GIB
            readings = resources()
            available = readings.get('ram_available')
            rows = [{'label': 'Available RAM', 'available_gib': available / GIB if available is not None else None, 'required_gib': needed + 1}]
            if readings.get('commit_limit') and readings.get('commit_total') is not None:
                free_commit = max(0, readings['commit_limit'] - readings['commit_total'])
                rows.append({'label': 'Windows commit headroom', 'available_gib': free_commit / GIB, 'required_gib': needed + 2})
            result['memory_wait'] = rows
            message = 'Waiting for memory. Closing a memory-heavy app can help. Studio checks again automatically.'
        return {**result, 'stage': stage, 'message': message}
    # A restart can fall between saving a take and scheduling its next stage.
    recent = job and now() - (job['finished'] or 0) < 10
    return {**result, 'stage': ('export' if result['clip_id'] else 'video') if recent else 'attention',
            'retryable': not recent, 'message': 'Preparing the next stage.' if recent else 'Continue from the last saved take to finish this shot.'}


def active_run_project():
    return db.one("""SELECT r.project_id FROM jobs j JOIN first_shot_requests r ON r.project_id=j.project_id
        JOIN projects p ON p.id=r.project_id JOIN production_state s ON s.project_id=r.project_id
        WHERE p.archived=0 AND j.status IN ('queued','running','submitted','reconciling')
          AND (j.status != 'queued' OR s.paused=0) AND j.kind IN ('image','video','export')
          AND COALESCE(json_extract(j.snapshot,'$.is_editing_preview'),0)=0
        ORDER BY (j.status='queued'), j.created, j.id LIMIT 1""")


def latest_run():
    row = active_run_project()
    if not row:
        row = db.one("""SELECT r.project_id FROM first_shot_requests r JOIN projects p ON p.id=r.project_id
            WHERE p.archived=0 ORDER BY r.created DESC LIMIT 1""")
    return run_status(row['project_id']) if row else None


async def ensure_ready():
    checked = await readiness()
    for entry in checked['checks']:
        if entry['state'] == 'blocked':
            raise Conflict(entry['detail'])


@router.get('/check')
async def check(session=Depends(require_session)):
    migrate()
    return {**await readiness(), 'active': latest_run()}


def create_shot(request):
    # Keep the request, native scene, timeline settings and first job together.
    with db.transaction() as con:
        previous = existing_request(request)
        if previous:
            return previous
        active = latest_run()
        if active and active['stage'] in ('queued','image','video','export'):
            raise Conflict('A guided shot is already running. Reopen it to see its progress.')
        caption = shorten(request.prompt, width=65, placeholder='…').rstrip('.,;:')
        title = 'First AI shot - ' + (caption if caption and caption != '…' else request.prompt[:64] + '…')
        project = db.create_project(title, request.prompt, mode='automatic',
                                    settings={'width': PRESET['width'], 'height': PRESET['height'], 'fps': PRESET['fps'],
                                              'frames': PRESET['frames'], 'image_steps': 12, 'candidates': 1,
                                              'video_attempts': 1, 'qa_enabled': False, 'auto_export': True,
                                              'max_retries': 0, 'failure_policy': 'stop', 'audio_mode': 'silent'})
        pid = project['id']
        timeline = project['timeline']
        config = {**timeline['settings'], 'width': PRESET['width'], 'height': PRESET['height'],
                  'fps': PRESET['fps'], 'audio_mode': 'silent', 'export_title': title}
        con.execute('UPDATE timelines SET body=? WHERE project_id=?', (encode({'clips': [], 'audio': [], 'settings': config}), pid))
        scene = db.add_scene(pid, 'Opening shot', {
            'summary': request.prompt, 'image_prompt': 'Opening frame of a single cinematic shot. ' + request.prompt,
            'video_prompt': request.prompt, 'negative_prompt': 'text overlays, captions, watermark, abrupt cuts, camera shake, flicker',
            'duration': PRESET['seconds'], 'seed': request.request_id.int % (2 ** 32),
        })
        con.execute('INSERT INTO first_shot_requests VALUES(?,?,?,?,?)',
                    (str(request.request_id), pid, scene['id'], request.prompt, now()))
        produce(pid)
    return run_status(pid)


@router.post('')
async def start(request: ShotRequest, session=Depends(require_session)):
    migrate()
    previous = existing_request(request)
    if previous:
        return previous
    await ensure_ready()
    return create_shot(request)


@router.get('/{project_id}')
def read(project_id: UUID, session=Depends(require_session)):
    migrate()
    return run_status(str(project_id))


@router.post('/{project_id}/retry')
async def retry(project_id: UUID, session=Depends(require_session)):
    migrate()
    pid = str(project_id)
    run = run_status(pid)
    if run['stage'] == 'complete' or run['stage'] in ('queued', 'image', 'video', 'export'):
        return run
    if not run['retryable']:
        raise Conflict(run['message'])
    if not run['clip_id']:
        await ensure_ready()
        # A second tab may have resumed this same take during hardware discovery.
        run = run_status(pid)
        if not run['retryable']:
            if run['stage'] in ('queued', 'image', 'video', 'export', 'complete'):
                return run
            raise Conflict(run['message'])
    # An export retry can proceed with the engine off. Existing approved media
    # are retained by the same production recovery logic as the full editor.
    dispatcher = Dispatcher()
    active = active_run_project()
    if active and active['project_id'] != pid:
        raise Conflict('Another guided shot is running. Wait for it to finish or pause it before resuming this shot.')
    project = db.project(pid)
    if project['mode'] != 'automatic' or len(project['scenes']) != 1 or project['scenes'][0]['revision'] != 1:
        raise Conflict('This project was changed in the editor. Continue production from the project.')
    pause(pid, False)
    await dispatcher.reuse_completed(pid)
    produce(pid)
    await dispatcher.maybe_export(pid)
    return run_status(pid)
