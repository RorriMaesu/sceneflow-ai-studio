"""Autopilot readiness checks, preflight validation, and stage settlement helpers."""
import asyncio
import json
import os
import shutil
import subprocess
from pathlib import Path
from urllib.parse import urlsplit

import httpx

from . import comfy_setup, storage
from .adapters import BUILTINS, registry
from .config import settings
from .media import executable
from .resources import resources, services
from .store import encode, now, uid

def _db():
    from . import production
    return production.db

def _root():
    return storage.ROOT

GIB = 1024 ** 3
BUILTIN_CONSTRAINTS = {entry['id']: entry['constraints'] for entry in BUILTINS}
BUILTIN_NAMES = {entry['id']: entry['name'] for entry in BUILTINS}
PENDING_STATUSES = ('queued', 'running', 'submitted', 'reconciling', 'awaiting_review')
ACTIVE_STATUSES = ('queued', 'running', 'submitted', 'reconciling')


def workflow_entry(workflow_id, workflows=None):
    items = workflows if workflows is not None else registry.list()
    found = next((w for w in items if w['id'] == workflow_id), None)
    if found:
        return found
    if workflow_id in BUILTIN_CONSTRAINTS:
        return {
            'id': workflow_id,
            'name': BUILTIN_NAMES.get(workflow_id, workflow_id),
            'constraints': BUILTIN_CONSTRAINTS[workflow_id],
            'status': 'unknown',
        }
    return None


def validate_resolution_for_workflows(values, project_mode='automatic', workflows=None, require_video=None):
    from .model_selection import catalog_workflows, resolve_workflow_id
    width = values.get('width')
    height = values.get('height')
    if width is None and height is None:
        return
    width = int(width or 640)
    height = int(height or 352)
    available = catalog_workflows(workflows)
    check_video = (project_mode != 'manual') if require_video is None else bool(require_video)
    img_id = resolve_workflow_id('image', values.get('image_workflow', 'auto'), project={'settings': values}, workflows=available)
    pairs = [('image_workflow', img_id)]
    if check_video:
        vid_id = resolve_workflow_id('video', values.get('video_workflow', 'auto'), project={'settings': values}, workflows=available)
        pairs.append(('video_workflow', vid_id))
    for field, wid in pairs:
        if not wid:
            continue
        entry = workflow_entry(wid, available)
        if not entry:
            continue
        c = entry.get('constraints', {})
        mult = int(c.get('multiple', 16))
        max_w = int(c.get('max_width', 2048))
        max_h = int(c.get('max_height', 2048))
        label = entry.get('name', wid)
        if width % mult or height % mult:
            raise ValueError(
                f'Resolution {width}×{height} must use multiples of {mult} for {label}.'
            )
        if width > max_w or height > max_h:
            raise ValueError(
                f'Resolution {width}×{height} exceeds {label} maximum {max_w}×{max_h}. '
                f'Choose {max_w}×{max_h} or smaller in Production settings.'
            )


def preflight_scene_video(scene, project):
    from .production import snapshot_for, video_variants
    preflight_source = {
        'id': '__preflight__',
        'kind': 'image',
        'scene_id': scene['id'],
        'sha256': '0' * 64,
    }
    snap = snapshot_for(scene, project, 'video', preflight_source)
    video_variants(snap, project)
    return snap


def storage_check():
    root_dir = _root()
    folders = storage.status()
    by_id = {root['id']: root for root in folders['roots']}
    reserve = float(settings.get('disk_reserve_gb', 5))
    min_free = reserve * GIB + 256 * 1024 ** 2
    checked_paths = []
    for role in ('cache', 'images', 'videos', 'exports'):
        route_id = folders['routes'].get(role)
        if route_id:
            root = by_id.get(route_id)
            if not root or not root['available']:
                return None, 'Reconnect the selected storage drive, or choose an available folder under Setup & downloads.'
            storage.checked_root(route_id)
            if root['free_bytes'] < min_free:
                return None, f'Free at least 256 MB above the {reserve:g} GB studio reserve on each selected media drive.'
            if role == 'exports':
                checked_paths.append(str(Path(root['path']) / 'sceneflow' / 'exports'))
        else:
            free = shutil.disk_usage(root_dir).free
            if free < min_free:
                return None, f'Free at least 256 MB above the {reserve:g} GB studio reserve on the studio drive.'
            if role == 'exports':
                checked_paths.append(str(root_dir / 'projects'))
    return checked_paths[0] if checked_paths else str(root_dir / 'projects'), None


def set_run_reason(project_id, reason):
    db = _db()
    if not db.one("SELECT 1 FROM sqlite_master WHERE type='table' AND name='production_runs'"):
        from . import production
        production.migrate()
    existing = db.one('SELECT started, paused_at FROM production_runs WHERE project_id=?', (project_id,))
    started = existing['started'] if existing else now()
    paused_at = existing['paused_at'] if existing else 0
    db.execute(
        'INSERT INTO production_runs VALUES(?,?,?,?) '
        'ON CONFLICT(project_id) DO UPDATE SET reason=excluded.reason',
        (project_id, started, reason, paused_at),
    )


def clear_run_reason(project_id):
    db = _db()
    if not db.one("SELECT 1 FROM sqlite_master WHERE type='table' AND name='production_runs'"):
        from . import production
        production.migrate()
    db.execute('UPDATE production_runs SET reason=NULL WHERE project_id=?', (project_id,))


def unresolved_scene_issues(project_id):
    """Return scenes whose automatic progression stopped due to failure or QA review."""
    db = _db()
    project = db.project(project_id)
    from .production import current_source, current_video
    failed = []
    review = []
    for scene in project['scenes']:
        if scene['body'].get('disabled'):
            continue
        if current_video(scene):
            continue
        pending = db.one(
            "SELECT 1 FROM jobs WHERE scene_id=? AND kind IN ('image','video','qa') "
            "AND status IN ('queued','running','submitted','reconciling')",
            (scene['id'],),
        )
        if pending:
            continue
        # Check whether the latest terminal attempt on the current stage failed or needs QA review.
        stage_kind = 'video' if current_source(scene) and current_source(scene)['approved'] else 'image'
        latest_stage = db.one(
            'SELECT status, error, snapshot FROM jobs WHERE scene_id=? AND kind=? ORDER BY created DESC LIMIT 1',
            (scene['id'], stage_kind),
        )
        if latest_stage and latest_stage['status'] == 'failed' and json.loads(latest_stage['snapshot']).get('scene_revision_id') == scene['revision_id']:
            failed.append({'scene_id': scene['id'], 'title': scene['title'], 'error': latest_stage['error']})
            continue
        latest_qa_job = db.one(
            "SELECT status, error, snapshot FROM jobs WHERE scene_id=? AND kind='qa' ORDER BY created DESC LIMIT 1",
            (scene['id'],),
        )
        if latest_qa_job and latest_qa_job['status'] == 'failed' and json.loads(latest_qa_job['snapshot']).get('scene_revision_id') == scene['revision_id']:
            failed.append({'scene_id': scene['id'], 'title': scene['title'], 'error': latest_qa_job['error']})
            continue
        for asset in scene['assets']:
            if asset['approved']:
                continue
            meta = asset['metadata']
            if meta.get('scene_revision_id') and meta.get('scene_revision_id') != scene['revision_id']:
                continue
            if meta.get('qa_needs_review') or meta.get('qa_error'):
                review.append({
                    'scene_id': scene['id'],
                    'title': scene['title'],
                    'asset_id': asset['id'],
                    'reason': meta.get('qa_review_reason') or meta.get('qa_error') or 'AI quality check requested human review.',
                })
                break
    return failed, review


def _preflight_scenes_sync(project, config, scenes, all_workflows, has_discovered):
    from .production import current_source, current_video, snapshot_for
    validate_resolution_for_workflows(config, 'automatic', all_workflows)
    if project:
        if scenes:
            for s in scenes:
                if current_video(s):
                    continue
                if not current_source(s):
                    if not s['body'].get('image_prompt', '').strip():
                        raise ValueError(f"Write a starting still prompt for {s['title']} first.")
                    if not s['body'].get('video_prompt', '').strip():
                        raise ValueError(f"Write a motion prompt for {s['title']} first.")
                    if has_discovered:
                        snapshot_for(s, project, 'image')
                        preflight_scene_video(s, project)
                else:
                    if not s['body'].get('video_prompt', '').strip():
                        raise ValueError(f"Write a motion prompt for {s['title']} first.")
                    if has_discovered:
                        preflight_scene_video(s, project)
        elif project['scenes'] and not scenes:
            raise ValueError('All scenes are excluded. Enable at least one scene before starting Autopilot.')


async def readiness(
    project_id=None,
    *,
    require_llm_if_empty=True,
    model_override=None,
    settings_override=None,
    allow_comfy_starting=False,
):
    from .director import llm_models, model_details
    from .model_selection import catalog_workflows, recommend_llm, recommend_qa_model, resolve_workflow_id
    from .production import current_source, current_video
    from .resource_broker import required as broker_required

    db = _db()
    project = db.project(project_id) if project_id else None
    config = {**(project['settings'] if project else {}), **(settings_override or {})}
    scenes = [s for s in project['scenes'] if not s['body'].get('disabled')] if project else []

    if project and scenes:
        need_image_scenes = [s for s in scenes if not current_video(s) and not current_source(s)]
        need_video_scenes = [s for s in scenes if not current_video(s)]
        needs_generation = bool(need_image_scenes or need_video_scenes)
        needs_planning = False
    else:
        need_image_scenes = []
        need_video_scenes = []
        needs_generation = True
        needs_planning = bool(require_llm_if_empty)

    async def probe_engine():
        try:
            address = comfy_setup.local_address(settings['comfy_url'])
        except ValueError:
            return None
        return await comfy_setup.probe(address)

    stats, hardware, svc = await asyncio.gather(
        probe_engine(),
        asyncio.to_thread(resources),
        services(True),
    )
    comfy_connected = stats is not None
    ollama_connected = bool(svc and svc.get('ollama', {}).get('connected'))

    discovered = registry.list()
    discovery_error = None
    if comfy_connected and needs_generation:
        try:
            discovered = await registry.discover()
        except (httpx.HTTPError, OSError, ValueError, ImportError) as exc:
            discovery_error = str(exc)

    engine = await comfy_setup.engine_status(
        info=registry.info if discovered else {},
        connected=comfy_connected,
        stats=stats,
    )
    comfy_starting = (not comfy_connected) and (comfy_setup.is_starting() or (allow_comfy_starting and bool(engine.get('can_start'))))
    all_workflows = catalog_workflows(discovered)
    resolved_img_wf = resolve_workflow_id('image', config.get('image_workflow', 'auto'), project={'settings': config}, workflows=all_workflows)
    resolved_vid_wf = resolve_workflow_id('video', config.get('video_workflow', 'auto'), project={'settings': config}, workflows=all_workflows)
    resolved_llm_name = None
    resolved_qa_name = None
    installed_llms = []
    if ollama_connected:
        try:
            installed_llms = await llm_models()
        except Exception:
            installed_llms = []
    ollama_exe = None if ollama_connected else await asyncio.to_thread(_ollama_executable)
    completion_llms = [m for m in installed_llms if 'completion' in m.get('capabilities', []) and not m.get('remote_host')]
    ollama_models_empty = ollama_connected and not completion_llms

    checks = []

    def add(identifier, label, state, detail, action=None):
        entry = {'id': identifier, 'label': label, 'state': state, 'detail': detail}
        if action:
            entry['action'] = action
        checks.append(entry)

    # 1. ComfyUI engine
    if not needs_generation:
        add('engine', 'Local image and motion engine', 'ready', 'All enabled scenes already have current video clips.')
    elif comfy_connected:
        add('engine', 'Local image and motion engine', 'ready', 'ComfyUI is connected on this PC.')
    elif comfy_starting:
        add('engine', 'Local image and motion engine', 'warning', 'ComfyUI is starting on this PC and will run queued footage automatically.')
    elif engine.get('can_start'):
        add(
            'engine',
            'Local image and motion engine',
            'blocked',
            f"ComfyUI is installed at {engine.get('installation')} and can be started automatically.",
            'start_comfy',
        )
    else:
        add(
            'engine',
            'Local image and motion engine',
            'blocked',
            'Start or connect ComfyUI before Autopilot can render stills and video.',
            'setup',
        )

    # 2. Hardware GPU + RAM
    devices = (stats or {}).get('devices') or []
    device = devices[0] if devices and isinstance(devices[0], dict) else {}
    monitor = hardware.get('gpu') or {}
    gpu_name = device.get('name') if comfy_connected else monitor.get('name')
    gpu_total = monitor.get('total') or device.get('vram_total')
    gpu_free = monitor.get('free')
    reserve = max(2 * GIB, int(settings.get('vram_reserve_mb', 1800)) * 1024 ** 2)
    width = int(config.get('width', 640))
    height = int(config.get('height', 352))
    frames = int(config.get('frames', 49))
    heavy_profile = broker_required({'kind': 'video' if needs_generation else 'plan', 'snapshot': {'width': width, 'height': height, 'frames': frames}})
    needed_vram = heavy_profile['gpu_free'] + reserve

    if not isinstance(gpu_free, (int, float)):
        add(
            'gpu',
            'Graphics card memory',
            'blocked',
            'Studio cannot measure free GPU memory from the NVIDIA driver. The queue requires readable VRAM telemetry.',
            'settings',
        )
    elif gpu_total and gpu_total < needed_vram:
        add(
            'gpu',
            'Graphics card memory',
            'blocked',
            f"{gpu_name or 'GPU'} has {gpu_total / GIB:.1f} GiB total VRAM, below the {needed_vram / GIB:.1f} GiB admission floor for {width}×{height}.",
            'settings',
        )
    elif gpu_free < needed_vram:
        add(
            'gpu',
            'Graphics card memory',
            'warning',
            f"{gpu_free / GIB:.1f} GiB VRAM free now ({needed_vram / GIB:.1f} GiB needed). Autopilot will wait until active GPU tasks unload.",
        )
    else:
        add(
            'gpu',
            'Graphics card memory',
            'ready',
            f"{gpu_name or 'NVIDIA GPU'} · {gpu_free / GIB:.1f} GiB free / {(gpu_total or gpu_free) / GIB:.1f} GiB total.",
        )

    ram_avail = hardware.get('ram_available')
    ram_total = hardware.get('ram_total', 0)
    ram_need = heavy_profile['ram_free'] + GIB
    if ram_total and ram_total < ram_need:
        add('memory', 'System memory', 'blocked', f"{ram_total / GIB:.1f} GiB RAM installed; at least {ram_need / GIB:.1f} GiB is needed.")
    elif ram_avail is not None and ram_avail < ram_need:
        add('memory', 'System memory', 'warning', f"{ram_avail / GIB:.1f} GiB RAM available now ({ram_need / GIB:.1f} GiB needed). Autopilot will wait for memory headroom.")
    else:
        add('memory', 'System memory', 'ready', f"{(ram_avail or ram_total) / GIB:.1f} GiB system memory available.")

    # 3. Workflows & model weights
    if not needs_generation:
        add('models', 'Image and video workflows', 'ready', 'Existing scene video clips will be reused.')
    else:
        required_wfs = set()
        if not project or not scenes:
            img_wf = resolve_workflow_id('image', config.get('image_workflow', 'auto'), project={'settings': config}, workflows=all_workflows)
            vid_wf = resolve_workflow_id('video', config.get('video_workflow', 'auto'), project={'settings': config}, workflows=all_workflows)
            required_wfs.add(img_wf)
            required_wfs.add(vid_wf)
            if config.get('chain_style_reference') and not config.get('reference_asset_ids'):
                chained_wf = resolve_workflow_id('image', config.get('image_workflow', 'auto'), scene={'body': {'reference_asset_ids': ['chained']}}, project={'settings': config}, workflows=all_workflows)
                required_wfs.add(chained_wf)
        else:
            from .continuity import visual_inputs
            for idx, s in enumerate(need_image_scenes):
                if config.get('chain_style_reference') and idx > 0 and not config.get('reference_asset_ids') and not s['body'].get('reference_asset_ids'):
                    chained_wf = resolve_workflow_id('image', s['body'].get('image_workflow') or config.get('image_workflow', 'auto'), scene={'body': {**s['body'], 'reference_asset_ids': ['chained']}}, project={'settings': config}, workflows=all_workflows)
                    required_wfs.add(chained_wf)
                else:
                    _, w_id, _ = visual_inputs(s, project, 'image')
                    required_wfs.add(w_id)
            for s in need_video_scenes:
                _, w_id, _ = visual_inputs(s, project, 'video')
                required_wfs.add(w_id)
        by_id = {w['id']: w for w in discovered}
        incomplete = [m['name'] for m in engine.get('models', []) if m.get('incomplete')]
        missing_wfs = [wid for wid in sorted(required_wfs) if by_id.get(wid, {}).get('status') != 'ready']
        reasons = [r for wid in missing_wfs for r in by_id.get(wid, {}).get('reasons', [])]
        disk_dl = engine.get('disk_download_bytes') or 0
        if not comfy_connected and disk_dl > 0 and not comfy_starting:
            add(
                'models',
                'Image and video workflows',
                'blocked',
                f"Missing ~{disk_dl / GIB:.1f} GiB of ComfyUI model weights on disk. Download them in Setup before starting Autopilot.",
                'setup',
            )
        elif not comfy_connected and comfy_starting:
            note = 'Workflow checks will complete automatically once ComfyUI finishes starting.'
            if disk_dl > 0:
                note += f" Note: ~{disk_dl / GIB:.1f} GiB of model weights appear missing in ComfyUI's models folder."
            add('models', 'Image and video workflows', 'warning', note)
        elif not comfy_connected:
            add('models', 'Image and video workflows', 'blocked', 'Connect ComfyUI to verify image and video workflows.', None if engine.get('can_start') else 'setup')
        elif discovery_error:
            add('models', 'Image and video workflows', 'blocked', 'Could not inspect ComfyUI nodes: ' + discovery_error[:200], 'models')
        elif incomplete:
            add('models', 'Image and video workflows', 'blocked', f'Model file {incomplete[0]} is incomplete. Finish or replace it, then refresh ComfyUI.', 'setup')
        elif missing_wfs:
            dl_bytes = engine.get('download_bytes') or 0
            detail = f"Unavailable workflow(s): {', '.join(missing_wfs)}." + (' ' + reasons[0][:200] if reasons else '')
            if dl_bytes > 0:
                detail += f" Missing model weights (~{dl_bytes / GIB:.1f} GiB) can be downloaded in Setup."
            add('models', 'Image and video workflows', 'blocked', detail, 'setup' if dl_bytes > 0 else 'models')
        else:
            add('models', 'Image and video workflows', 'ready', f"Verified {', '.join(sorted(required_wfs))}.")

    # 4. Story planning (when empty)
    if needs_planning:
        chosen_llm = model_override or config.get('llm') or 'auto'
        if project and not project['brief'].strip():
            add('planning', 'Story brief & planner', 'blocked', 'Add a story description (or add scenes manually) before starting Autopilot.', 'storyboard')
        elif not ollama_connected:
            add(
                'planning',
                'Story brief & planner',
                'blocked',
                'Start Ollama with a local story model so Autopilot can plan your scenes.',
                'start_ollama' if ollama_exe else 'setup',
            )
        else:
            installed = completion_llms
            if not installed:
                add('planning', 'Story brief & planner', 'blocked', 'No local text-generation Ollama model is installed. Install one in Setup or Model Library.', 'models')
            elif chosen_llm and chosen_llm != 'auto':
                try:
                    info = await model_details(chosen_llm)
                    if 'completion' not in info.get('capabilities', []):
                        add('planning', 'Story brief & planner', 'blocked', f'Model {chosen_llm} does not support text generation.', 'settings')
                    elif gpu_total and info['size'] + int(settings.get('vram_reserve_mb', 1800)) * 1024 ** 2 > gpu_total:
                        add('planning', 'Story brief & planner', 'blocked', f'Selected planning model {chosen_llm} ({info["size"] / GIB:.1f} GiB) exceeds total GPU memory.', 'settings')
                    else:
                        resolved_llm_name = chosen_llm
                        add('planning', 'Story brief & planner', 'ready', f'Planning model {chosen_llm} is ready.')
                except ValueError as err:
                    add('planning', 'Story brief & planner', 'blocked', str(err), 'settings')
            else:
                best = recommend_llm(installed_llms, gpu_total) or installed[0]
                resolved_llm_name = best['name']
                add('planning', 'Story brief & planner', 'ready', f"Auto-selected efficient planner {best['name']}.")

    # 5. Resolution, scenes, and downstream video preflight
    try:
        await asyncio.to_thread(_preflight_scenes_sync, project, config, scenes, all_workflows, bool(discovered))
        add('scenes', 'Resolution & scene prompts', 'ready', f'{width}×{height} fits image and video workflows.')
    except ValueError as err:
        add('scenes', 'Resolution & scene prompts', 'blocked', str(err), 'storyboard' if scenes else 'settings')

    # 6. AI QA (if enabled)
    if config.get('qa_enabled'):
        qa_model = config.get('qa_model') or 'auto'
        if not ollama_connected:
            add('qa', 'AI Quality Control', 'blocked', 'AI Quality Control is enabled, but Ollama is not connected.', 'start_ollama' if ollama_exe else 'settings')
        else:
            try:
                if qa_model == 'auto':
                    best_qa = recommend_qa_model(installed_llms, gpu_total)
                    if not best_qa:
                        add('qa', 'AI Quality Control', 'blocked', 'No installed local vision model was found for AI Quality Control.', 'models')
                    else:
                        resolved_qa_name = best_qa['name']
                        add('qa', 'AI Quality Control', 'ready', f"Auto vision QA will use {best_qa['name']}.")
                else:
                    info = await model_details(qa_model)
                    if 'vision' not in info.get('capabilities', []):
                        add('qa', 'AI Quality Control', 'blocked', f'Model {qa_model} does not advertise vision support.', 'settings')
                    else:
                        resolved_qa_name = qa_model
                        add('qa', 'AI Quality Control', 'ready', f'Vision QA model {qa_model} is ready.')
            except ValueError as err:
                add('qa', 'AI Quality Control', 'blocked', str(err), 'settings')

    # 7. Storage & MP4 exporter
    folders = storage.status()
    try:
        export_path, folder_error = await asyncio.to_thread(storage_check)
    except (ValueError, OSError) as err:
        export_path, folder_error = None, str(err)
    add('storage', 'Project storage', 'blocked' if folder_error else 'ready', folder_error or f'Saving to {export_path}.', 'setup' if folder_error else None)

    if config.get('auto_export', True):
        try:
            executable('ffmpeg')
            executable('ffprobe')
            add('exporter', 'MP4 exporter', 'ready', 'Local FFmpeg and FFprobe tools are available.')
        except (ValueError, OSError):
            add('exporter', 'MP4 exporter', 'blocked', 'FFmpeg/FFprobe tools are missing. Restore them in Setup or Settings before auto-exporting.', 'setup')

    blockers = [c for c in checks if c['state'] == 'blocked']
    warnings = [c for c in checks if c['state'] == 'warning']
    models_dl = engine.get('download_bytes') if engine.get('download_bytes') is not None else engine.get('disk_download_bytes')
    return {
        'ready': not blockers,
        'checks': checks,
        'blockers': blockers,
        'warnings': warnings,
        'needs_generation': needs_generation,
        'needs_planning': needs_planning,
        'comfy_can_start': bool(engine.get('can_start')) and not comfy_starting,
        'comfy_crashed': bool(not comfy_connected and engine.get('process_state') == 'crashed'),
        'comfy_installation': engine.get('installation'),
        'models_download_bytes': models_dl,
        'ollama_connected': ollama_connected,
        'ollama_can_start': bool(ollama_exe),
        'ollama_models_empty': ollama_models_empty,
        'storage_can_recommend': not folders['routes'],
        'recommended_folder': folders.get('recommended_path'),
        'resolved_models': {
            'llm': resolved_llm_name or (recommend_llm(installed_llms, gpu_total) or {}).get('name'),
            'image_workflow': resolved_img_wf,
            'video_workflow': resolved_vid_wf,
            'qa_model': resolved_qa_name or (recommend_qa_model(installed_llms, gpu_total) or {}).get('name'),
        },
    }


def _ollama_executable():
    found = shutil.which('ollama')
    if found and Path(found).is_file():
        return Path(found)
    if os.name == 'nt':
        candidate = Path(os.environ.get('LOCALAPPDATA', '')) / 'Programs' / 'Ollama' / 'ollama.exe'
        if candidate.is_file():
            return candidate
    return None


def _local_ollama_base():
    url = str(settings.get('ollama_url', 'http://127.0.0.1:11434')).strip().rstrip('/')
    parsed = urlsplit(url)
    if parsed.scheme != 'http' or parsed.hostname not in ('127.0.0.1', 'localhost'):
        return None
    return url


async def _ollama_online(base_url):
    try:
        async with httpx.AsyncClient(timeout=2, trust_env=False) as client:
            r = await client.get(base_url + '/api/tags')
            return r.status_code == 200
    except httpx.HTTPError:
        return False


async def start_ollama_service(wait_seconds: int = 8, *, check_online: bool = True):
    base = _local_ollama_base()
    if not base:
        raise ValueError('Configure a local Ollama URL (http://127.0.0.1:11434) before starting Ollama from Studio.')
    if check_online and await _ollama_online(base):
        return {'state': 'connected', 'message': 'Ollama is already running on this PC.'}
    exe = await asyncio.to_thread(_ollama_executable)
    if not exe:
        raise ValueError('Ollama is not installed on this PC yet.')
    root = _root()
    model_root = Path(settings.get('ollama_models', 'M:/AiStudio/OllamaModels'))
    if not model_root.exists():
        model_root = root / 'models' / 'ollama'
        model_root.mkdir(parents=True, exist_ok=True)
    host_port = urlsplit(base).netloc or '127.0.0.1:11434'
    env = {
        **os.environ,
        'OLLAMA_HOST': host_port,
        'OLLAMA_MODELS': str(model_root),
        'OLLAMA_KEEP_ALIVE': '5m',
        'OLLAMA_NO_CLOUD': '1',
    }
    log_path = root / 'logs' / 'ollama.log'
    log_path.parent.mkdir(parents=True, exist_ok=True)
    with log_path.open('ab') as stream:
        subprocess.Popen(
            [str(exe), 'serve'],
            cwd=root,
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=stream,
            stderr=subprocess.STDOUT,
            creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0),
        )
    for _ in range(max(0, wait_seconds)):
        await asyncio.sleep(1)
        if await _ollama_online(base):
            return {'state': 'connected', 'message': 'Ollama started on this PC.'}
    return {'state': 'starting', 'message': 'Ollama startup requested. Check Setup or Model library in a moment.'}


async def _wait_for_comfy_ready(address: str, timeout_seconds: int = 420) -> bool:
    """Poll ComfyUI health while its local process is booting, exiting immediately on crash."""
    for _ in range(max(0, timeout_seconds)):
        await asyncio.sleep(1)
        if await comfy_setup.probe(address):
            return True
        if not comfy_setup.is_starting():
            return False
    return False


async def _ensure_autopilot_prerequisites(wait_for_comfy: bool = False):
    """Initialize recommended local storage and launch ComfyUI/Ollama automatically when installed."""
    from .config import save_settings
    if not storage.status()['routes']:
        await asyncio.to_thread(storage.recommended, fill_missing=True)
        save_settings({'setup_complete': True})
    svc = await services(True)
    base_ollama = _local_ollama_base()
    if base_ollama and settings.get('auto_start_ollama', True) and not (svc.get('ollama') or {}).get('connected'):
        if await asyncio.to_thread(_ollama_executable):
            try:
                await start_ollama_service(wait_seconds=0 if wait_for_comfy else 6, check_online=False)
            except Exception:
                pass
    try:
        address = comfy_setup.local_address(settings['comfy_url'])
    except ValueError:
        address = None
    if address and not await comfy_setup.probe(address):
        eng = await comfy_setup.engine_status(connected=False)
        if eng.get('can_start'):
            res = await comfy_setup.start_engine(wait_seconds=10 if wait_for_comfy else 0)
            if wait_for_comfy and res.get('state') == 'starting':
                await _wait_for_comfy_ready(address, timeout_seconds=60)
    if address and await comfy_setup.probe(address):
        try:
            await registry.discover()
        except Exception:
            pass


async def start_autopilot(project_id, *, model=None, scene_count=None, auto_prepare=False):
    from .model_selection import resolve_llm
    from .production import Dispatcher, migrate as migrate_prod, pause, produce, update_job
    from .routes_director import RequestAI, queue_ai

    migrate_prod()
    db = _db()
    project = db.project(project_id)
    if project['mode'] != 'automatic':
        raise ValueError('Switch this project to Autopilot mode before starting Autopilot.')

    active_job = db.one(
        "SELECT id, kind, status, snapshot FROM jobs WHERE project_id=? AND status IN ('running','submitted','reconciling') LIMIT 1",
        (project_id,),
    )
    if active_job:
        snap = json.loads(active_job['snapshot'])
        if active_job['kind'] == 'plan' and not (snap.get('auto_apply') and snap.get('auto_continue')):
            raise ValueError('A manual scene-planning request is currently running. Apply or finish it before starting Autopilot.')
        pause(project_id, False)
        db.execute('UPDATE production_state SET auto_run=1 WHERE project_id=?', (project_id,))
        clear_run_reason(project_id)
        return {'started': True, 'already_running': True, 'job_id': active_job['id']}

    if auto_prepare:
        await _ensure_autopilot_prerequisites(wait_for_comfy=bool(project['scenes']))

    report = await readiness(
        project_id,
        require_llm_if_empty=not project['scenes'],
        model_override=model,
        allow_comfy_starting=bool(auto_prepare and not project['scenes']),
    )
    if not report['ready']:
        raise ValueError(report['blockers'][0]['detail'])

    # Clear paused state and old run blockers before queuing work.
    clear_run_reason(project_id)

    if not project['scenes']:
        pending_plan = db.one(
            "SELECT id, status, snapshot FROM jobs WHERE project_id=? AND kind='plan' AND status IN ('queued','running','submitted','reconciling') LIMIT 1",
            (project_id,),
        )
        if pending_plan:
            snap = json.loads(pending_plan['snapshot'])
            if snap.get('auto_apply') and snap.get('auto_continue'):
                pause(project_id, False)
                db.execute('UPDATE production_state SET auto_run=1 WHERE project_id=?', (project_id,))
                return {'started': True, 'planning': True, 'job_id': pending_plan['id']}
            if pending_plan['status'] == 'queued':
                update_job(pending_plan['id'], 'superseded', finished=now())
            else:
                raise ValueError('A manual scene-planning request is already running. Apply or finish it before starting Autopilot.')

        configured = model or project['settings'].get('llm') or 'auto'
        auto_fallback = configured in ('', 'auto', None)
        chosen_model = report.get('resolved_models', {}).get('llm')
        if not chosen_model:
            chosen_model, _ = await resolve_llm(configured)
        count = int(scene_count or project['settings'].get('scene_count') or 4)
        count = max(1, min(240, count))
        queued = queue_ai(
            project_id,
            RequestAI(model=chosen_model, scene_count=count, auto_apply=True, auto_continue=True),
            'plan',
            auto_model_fallback=auto_fallback,
        )
        return {'started': True, 'planning': True, **queued}

    dispatcher = Dispatcher()
    pause(project_id, False)
    db.execute('UPDATE production_state SET auto_run=1 WHERE project_id=?', (project_id,))
    await dispatcher.reuse_completed(project_id)
    await queue_missing_automatic_qa(project_id)
    await queue_automatic_audio(project_id)
    result = produce(project_id, 'all')
    await dispatcher.maybe_export(project_id)
    await dispatcher.maybe_partial(project_id)
    await dispatcher.check_autopilot_settled(project_id)
    return {'started': True, 'planning': False, **result}


def step_down_preset_for(config: dict) -> dict | None:
    """Compute a lighter, hardware-safe preset preserving aspect orientation when VRAM crashes occur."""
    width = int(config.get('width', 640))
    height = int(config.get('height', 352))
    steps = int(config.get('image_steps', 20))
    if width < height:
        target = {'width': min(width, 256), 'height': min(height, 448), 'image_steps': min(steps, 12)}
    elif width == height:
        target = {'width': min(width, 320), 'height': min(height, 320), 'image_steps': min(steps, 12)}
    else:
        target = {'width': min(width, 512), 'height': min(height, 288), 'image_steps': min(steps, 12)}
    if target['width'] < width or target['height'] < height or target['image_steps'] < steps:
        return target
    return None


def apply_step_down_preset(project_id: str) -> dict | None:
    """Apply a lighter preset on a project when recovering from repeated VRAM/backend crashes."""
    from .production import current_source, current_video, stage_signature
    db = _db()
    project = db.project(project_id)
    target = step_down_preset_for(project['settings'])
    if not target:
        return None
    preserved = []
    for scene in project['scenes']:
        for kind, getter in (('image', current_source), ('video', current_video)):
            asset = getter(scene)
            if asset and asset['approved']:
                preserved.append((scene, kind, asset['id']))
    updated = db.update_project(project_id, project['revision'], {'settings': target})
    for scene, kind, asset_id in preserved:
        new_sig = stage_signature(scene, updated, kind)
        db.execute('INSERT OR REPLACE INTO asset_selections VALUES(?,?,?,?)', (scene['id'], kind, asset_id, new_sig))
    return target


async def restart_comfy_and_resume(project_id, *, step_down: bool = False, wait_seconds: int = 420):
    """Restart a stopped/crashed ComfyUI instance, verify saved outputs via history, and resume Autopilot."""
    from .production import Dispatcher, pause, update_job

    db = _db()
    project = db.project(project_id)
    if project['mode'] != 'automatic':
        raise ValueError('Switch this project to Autopilot mode before recovering Autopilot.')
    address = comfy_setup.local_address(settings['comfy_url'])
    if not await comfy_setup.probe(address):
        res = await comfy_setup.start_engine(wait_seconds=min(12, max(0, wait_seconds)))
        if res.get('state') == 'starting':
            set_run_reason(project_id, 'Starting ComfyUI on this PC; Autopilot will verify progress and resume automatically once it connects.')
            await _wait_for_comfy_ready(address, timeout_seconds=max(0, wait_seconds - 12))
        if not await comfy_setup.probe(address):
            if comfy_setup.exited_unexpectedly() is not None and not comfy_setup.is_starting():
                raise ValueError('ComfyUI closed before it finished starting. Check Setup & downloads or logs/first-shot-comfy.log.')
            raise ValueError('ComfyUI did not finish starting yet. Wait a moment or check Setup & downloads.')
    await registry.discover()

    dispatcher = Dispatcher()
    reconcile_jobs = db.all(
        "SELECT * FROM jobs WHERE project_id=? AND kind IN ('image','video') AND status IN ('submitted','reconciling') ORDER BY created",
        (project_id,),
    )
    for pending in reconcile_jobs:
        await dispatcher.reconcile(pending)

    stale = db.all(
        "SELECT id FROM jobs WHERE project_id=? AND kind IN ('image','video') AND status IN ('needs_attention','failed')",
        (project_id,),
    )
    for row in stale:
        update_job(
            row['id'],
            'superseded',
            error='Cleared after explicit ComfyUI restart and backend history verification.',
            finished=now(),
        )
    if step_down:
        apply_step_down_preset(project_id)
    clear_run_reason(project_id)
    pause(project_id, False)
    return await start_autopilot(project_id, auto_prepare=False)


async def queue_missing_automatic_qa(project_id):
    """Queue automatic QA for an unapproved current still/video that lacks a QA decision."""
    from .production import current_source, current_video
    from .quality import queue_review

    db = _db()
    project = db.project(project_id)
    config = project['settings']
    if project['mode'] == 'manual' or not config.get('qa_enabled') or not config.get('qa_auto', True):
        return
    for scene in project['scenes']:
        if scene['body'].get('disabled'):
            continue
        for kind, getter in (('image', current_source), ('video', current_video)):
            mode = config.get(f'qa_{kind}_mode', 'every')
            if mode == 'off':
                continue
            asset = getter(scene)
            if not asset or asset['approved']:
                continue
            reviewed = db.one('SELECT 1 FROM qa WHERE asset_id=? LIMIT 1', (asset['id'],))
            pending = db.one(
                "SELECT 1 FROM jobs WHERE scene_id=? AND kind='qa' AND json_extract(snapshot,'$.asset_id')=? "
                "AND status IN ('queued','running','submitted','reconciling') LIMIT 1",
                (scene['id'], asset['id']),
            )
            if not reviewed and not pending:
                try:
                    await queue_review(asset['id'], automatic=True)
                except Exception as err:
                    meta = dict(asset['metadata'])
                    meta['qa_error'] = 'Visual QA is unavailable: ' + str(err)[:400] + '. Manual approval remains available.'
                    db.execute('UPDATE assets SET metadata=? WHERE id=?', (encode(meta), asset['id']))


async def queue_automatic_audio(project_id):
    """Queue qualified cast dialogue or narration lines, background music, and SFX when auto_audio is enabled."""
    from . import audio_engine, script_audio

    db = _db()
    project = db.project(project_id)
    config = project['settings']
    if project['mode'] != 'automatic' or not config.get('auto_audio') or not project['scenes']:
        return
    included = [s for s in project['scenes'] if not s['body'].get('disabled')]
    if not included:
        return

    audio_style = config.get('audio_style') or settings.get('default_audio_style', 'dialogue')
    voices_qual = audio_engine.qualification('voices-expressive') or audio_engine.qualification('voices-small')
    if audio_style != 'silent_music' and voices_qual:
        script_audio.migrate(db)
        planned_chars = config.get('characters') or []
        if planned_chars:
            script_audio.sync_cast(project_id, planned_chars)
        scope = script_audio.cast_scope(project_id)
        cast_rows = db.all('SELECT * FROM cast_members WHERE project_id=? ORDER BY created', (scope,))
        cast_by_name = {r['name'].casefold(): r for r in cast_rows}
        voice_order = list(audio_engine.VOICES.keys())
        used_voices = {r['voice'] for r in cast_rows if r.get('voice') in audio_engine.VOICES}
        default_voice = config.get('voice') or settings.get('default_voice', 'Ryan')
        if default_voice not in audio_engine.VOICES:
            default_voice = 'Ryan'

        def _ensure_cast(speaker_name):
            clean = ' '.join(str(speaker_name or '').split())[:80] or 'Narrator'
            key = clean.casefold()
            if key in cast_by_name:
                return cast_by_name[key]
            if key == 'narrator':
                chosen_voice = default_voice
            else:
                chosen_voice = next(
                    (v for v in voice_order if v not in used_voices),
                    voice_order[len(cast_by_name) % len(voice_order)],
                )
            used_voices.add(chosen_voice)
            row = script_audio.add_cast(project_id, clean, voice=chosen_voice, language='English')
            cast_by_name[key] = row
            return row

        for scene in included:
            raw_dialogue = scene['body'].get('dialogue')
            raw_narration = str(scene['body'].get('narration', '')).strip()
            desired_lines = []
            if audio_style == 'narration':
                if raw_narration:
                    desired_lines = [{'speaker': 'Narrator', 'text': raw_narration[:600], 'delivery': ''}]
                elif isinstance(raw_dialogue, list):
                    for entry in raw_dialogue:
                        if isinstance(entry, dict) and str(entry.get('text', '')).strip():
                            desired_lines.append({
                                'speaker': str(entry.get('speaker') or 'Narrator').strip() or 'Narrator',
                                'text': str(entry.get('text', '')).strip()[:600],
                                'delivery': str(entry.get('delivery') or '').strip()[:200],
                            })
            else:
                if isinstance(raw_dialogue, list) and raw_dialogue:
                    for entry in raw_dialogue:
                        if isinstance(entry, dict) and str(entry.get('text', '')).strip():
                            desired_lines.append({
                                'speaker': str(entry.get('speaker') or 'Narrator').strip() or 'Narrator',
                                'text': str(entry.get('text', '')).strip()[:600],
                                'delivery': str(entry.get('delivery') or '').strip()[:200],
                            })
                elif raw_narration:
                    desired_lines = [{'speaker': 'Narrator', 'text': raw_narration[:600], 'delivery': ''}]
            if not desired_lines:
                continue

            existing_lines = db.all(
                'SELECT * FROM script_lines WHERE project_id=? AND scene_id=? ORDER BY line_order, created',
                (project_id, scene['id']),
            )
            for order_idx, item in enumerate(desired_lines):
                cast_row = _ensure_cast(item['speaker'])
                line_text = item['text']
                delivery = item.get('delivery', '')
                if order_idx < len(existing_lines):
                    cur = existing_lines[order_idx]
                    cur_delivery = (cur['delivery'] if 'delivery' in cur else '') or ''
                    cur_order = int(cur.get('line_order') or 0)
                    if cur['text'] != line_text or cur['cast_id'] != cast_row['id'] or cur_delivery != delivery:
                        cur = script_audio.save_line(
                            project_id,
                            {
                                'scene_id': scene['id'],
                                'cast_id': cast_row['id'],
                                'text': line_text,
                                'delivery': delivery,
                                'line_order': order_idx,
                            },
                            identifier=cur['id'],
                        )
                    elif cur_order != order_idx:
                        db.execute('UPDATE script_lines SET line_order=? WHERE id=?', (order_idx, cur['id']))
                else:
                    cur = script_audio.save_line(
                        project_id,
                        {
                            'scene_id': scene['id'],
                            'cast_id': cast_row['id'],
                            'text': line_text,
                            'delivery': delivery,
                            'line_order': order_idx,
                        },
                    )
                if not cur['selected_asset_id']:
                    pending_speech = db.one(
                        "SELECT 1 FROM jobs WHERE project_id=? AND kind='speech' AND json_extract(snapshot,'$.inputs.line_id')=? "
                        "AND status IN ('queued','running','submitted','reconciling') LIMIT 1",
                        (project_id, cur['id']),
                    )
                    if not pending_speech:
                        try:
                            script_audio.queue_line(project_id, cur['id'], automatic=True)
                        except ValueError:
                            pass

    music_qual = audio_engine.qualification('music')
    if music_qual:
        prompt = str(config.get('music_prompt') or '').strip() or f"Gentle cinematic instrumental soundtrack for {project['title']}"
        existing_music = db.one(
            "SELECT a.id, j.snapshot FROM assets a LEFT JOIN jobs j ON j.id=a.job_id "
            "WHERE a.project_id=? AND a.kind='audio' AND json_extract(a.metadata,'$.pack_id')='music' ORDER BY a.created DESC LIMIT 1",
            (project_id,),
        )
        prompt_changed = bool(
            existing_music and existing_music['snapshot'] and config.get('music_prompt')
            and json.loads(existing_music['snapshot']).get('inputs', {}).get('prompt') != prompt[:500]
        )
        pending_music = db.one(
            "SELECT 1 FROM jobs WHERE project_id=? AND kind='music' AND status IN ('queued','running','submitted','reconciling') LIMIT 1",
            (project_id,),
        )
        if (not existing_music or prompt_changed) and not pending_music:
            tested = music_qual['body'].get('tested_lengths', {}).get('instrumental') or music_qual['body'].get('tested_seconds') or 15
            total_sec = max(5, min(int(tested), int(round(sum(float(s['body'].get('duration', 3)) for s in included)))))
            try:
                audio_engine.queue_sound(
                    project_id,
                    'music',
                    {'prompt': prompt[:500], 'seconds': total_sec, 'instrumental': True, 'seed': 26102026},
                    automatic=True,
                )
            except ValueError:
                pass

    effects_qual = audio_engine.qualification('effects')
    if effects_qual:
        tested_sfx = effects_qual['body'].get('tested_seconds') or 3
        for idx, scene in enumerate(included):
            sfx_prompt = str(scene['body'].get('sound_effect') or '').strip()
            if not sfx_prompt:
                continue
            cue_sec = max(1, min(10, int(tested_sfx), int(round(float(scene['body'].get('duration', 3))))))
            existing_sfx = db.one(
                "SELECT a.id, j.snapshot FROM assets a LEFT JOIN jobs j ON j.id=a.job_id "
                "WHERE a.project_id=? AND a.scene_id=? AND a.kind='audio' "
                "AND json_extract(a.metadata,'$.pack_id')='effects' ORDER BY a.created DESC LIMIT 1",
                (project_id, scene['id']),
            )
            sfx_changed = bool(
                existing_sfx and existing_sfx['snapshot']
                and (
                    json.loads(existing_sfx['snapshot']).get('inputs', {}).get('prompt') != sfx_prompt[:500]
                    or json.loads(existing_sfx['snapshot']).get('inputs', {}).get('seconds') != cue_sec
                )
            )
            pending_sfx = db.one(
                "SELECT 1 FROM jobs WHERE project_id=? AND scene_id=? AND kind='effects' "
                "AND status IN ('queued','running','submitted','reconciling') LIMIT 1",
                (project_id, scene['id']),
            )
            if (not existing_sfx or sfx_changed) and not pending_sfx:
                try:
                    seed = scene['body'].get('seed')
                    cue_seed = ((int(seed) + idx + 101) % (2**31 - 1)) if isinstance(seed, int) else (26102026 + idx)
                    audio_engine.queue_sound(
                        project_id,
                        'effects',
                        {'prompt': sfx_prompt[:500], 'seconds': cue_sec, 'seed': cue_seed},
                        scene_id=scene['id'],
                        automatic=True,
                    )
                except ValueError:
                    pass


def _timeline_scene_spans(clips):
    """Map each scene_id on the timeline to [first_start, last_end] and return total duration."""
    spans = {}
    cursor = 0.0
    for clip in clips:
        dur = (float(clip.get('trim_out', 3)) - float(clip.get('trim_in', 0))) / float(clip.get('speed', 1) or 1)
        sid = clip.get('scene_id')
        if sid not in spans:
            spans[sid] = [cursor, cursor + dur]
        else:
            spans[sid][1] = cursor + dur
        cursor += dur
    return spans, cursor


def _plan_voiceover_layout(placed_rows, scene_spans, total_video_dur):
    """Place spoken lines aligned to scene boundaries with multi-line banter spacing and bounded pitch-safe atempo."""
    scene_gap = 0.12
    banter_gap = 0.08
    raw_durs = [
        max(0.2, float(json.loads(r['metadata']).get('duration', 1.5)) if r.get('metadata') else 1.5)
        for r in placed_rows
    ]
    layout = []
    cursor = 0.0
    for idx, row in enumerate(placed_rows):
        raw_dur = raw_durs[idx]
        sid = row.get('scene_id')
        anchor = scene_spans[sid][0] if sid in scene_spans else cursor
        start = max(cursor, anchor)
        next_scene_anchor = total_video_dur
        for nxt in placed_rows[idx + 1:]:
            nsid = nxt.get('scene_id')
            if nsid != sid and nsid in scene_spans:
                next_scene_anchor = scene_spans[nsid][0]
                break
        # Count remaining contiguous lines in the same scene so back-and-forth banter shares the scene window fairly.
        same_scene_indices = [idx]
        if sid is not None:
            j = idx + 1
            while j < len(placed_rows) and placed_rows[j].get('scene_id') == sid:
                same_scene_indices.append(j)
                j += 1
        if total_video_dur > 0.25:
            k = len(same_scene_indices)
            if k > 1:
                group_raw = sum(raw_durs[i] for i in same_scene_indices)
                group_window = max(0.35 * k, next_scene_anchor - start - scene_gap - banter_gap * (k - 1))
                avail = group_window * (raw_dur / group_raw) if group_raw > 0 else group_window / k
            else:
                avail = max(0.35, next_scene_anchor - start - scene_gap)
            speed = round(min(1.22, raw_dur / avail), 3) if raw_dur > avail + 0.04 else 1.0
        else:
            speed = 1.0
        eff_dur = raw_dur / speed
        layout.append({'row': row, 'raw_dur': raw_dur, 'start': round(start, 3), 'speed': speed, 'eff_dur': eff_dur})
        same_next = idx + 1 < len(placed_rows) and sid is not None and placed_rows[idx + 1].get('scene_id') == sid
        cursor = start + eff_dur + (banter_gap if same_next else scene_gap)

    # Global safety pass: ensure the final spoken line finishes cleanly inside total_video_dur without overlaps.
    if total_video_dur > 0.5 and layout and layout[-1]['start'] + layout[-1]['eff_dur'] > total_video_dur - 0.06:
        min_gap = 0.08
        total_raw = sum(item['raw_dur'] for item in layout)
        usable = max(0.5, total_video_dur - 0.08 - min_gap * max(0, len(layout) - 1))
        if total_raw > usable:
            global_speed = round(min(1.35, total_raw / usable), 3)
            for item in layout:
                if item['speed'] < global_speed:
                    item['speed'] = global_speed
                    item['eff_dur'] = item['raw_dur'] / global_speed
        # Pack cleanly backwards from video end if still overflowing.
        end_cursor = total_video_dur - 0.06
        for item in reversed(layout):
            latest_start = max(0.0, end_cursor - item['eff_dur'])
            if item['start'] > latest_start:
                item['start'] = round(latest_start, 3)
            end_cursor = item['start'] - min_gap
        # Forward sweep guarantees strictly non-overlapping starts.
        fwd = 0.0
        for item in layout:
            if item['start'] < fwd:
                item['start'] = round(fwd, 3)
            fwd = item['start'] + item['eff_dur'] + min_gap
    return layout


def _format_caption_text(text, speaker=None, prefix_speakers=False):
    clean = ' '.join(str(text or '').split())[:1000]
    if not clean or not prefix_speakers:
        return clean
    sp = ' '.join(str(speaker or '').split())[:40]
    if not sp:
        return clean
    if clean.casefold().startswith(f'{sp.casefold()}:'):
        return clean
    return f'{sp.upper()}: {clean}'[:1000]


def apply_automatic_audio_to_timeline(project_id):
    """Attach completed automatic cast dialogue or narration, calibrated music/SFX (with smooth ducking), and synced captions before MP4 export."""
    from . import music_planning, script_audio
    from .exports import save_timeline

    db = _db()
    project = db.project(project_id)
    config = project['settings']
    want_audio = bool(config.get('auto_audio'))
    want_captions = bool(config.get('auto_captions', True))
    if project['mode'] != 'automatic' or (not want_audio and not want_captions):
        return
    script_audio.migrate(db)
    timeline = project['timeline']
    clips = timeline.get('clips', [])
    scene_spans, total_video_dur = _timeline_scene_spans(clips)
    scene_starts = {sid: span[0] for sid, span in scene_spans.items()}

    placed_rows = []
    voice_speeds = {}
    row_meta = {}
    if want_audio:
        raw_placed = db.all(
            'SELECT l.id, l.scene_id, l.cast_id, l.auto_timing, l.start, l.text, l.line_order, l.created, '
            'a.metadata, c.name AS speaker_name, c.voice AS speaker_voice '
            'FROM script_lines l '
            'LEFT JOIN assets a ON a.id=l.selected_asset_id AND a.project_id=l.project_id '
            'LEFT JOIN cast_members c ON c.id=l.cast_id '
            'WHERE l.project_id=? AND l.selected_asset_id IS NOT NULL ORDER BY l.line_order, l.created',
            (project_id,),
        )
        placed_rows = [dict(r) for r in raw_placed if not r['scene_id'] or r['scene_id'] in scene_starts]
        placed_rows.sort(key=lambda r: (scene_starts.get(r['scene_id'], float('inf')), int(r.get('line_order') or 0), r['created'] or 0.0))
        row_meta = {r['id']: r for r in placed_rows}

    if want_audio and placed_rows:
        layout = _plan_voiceover_layout(placed_rows, scene_spans, total_video_dur)
        for item in layout:
            row = item['row']
            target_start = item['start']
            voice_speeds[row['id']] = item['speed']
            if abs((row['start'] or 0.0) - target_start) > 1e-4 or row['auto_timing']:
                db.execute('UPDATE script_lines SET start=?, auto_timing=0 WHERE id=?', (target_start, row['id']))
                row['start'] = target_start
            row['_eff_dur'] = item['eff_dur']
        try:
            script_audio.place_script(project_id, only={r['id'] for r in placed_rows})
        except Exception:
            pass
        # Persist calibrated speed, auto_level, and speaker identity onto placed voiceover tracks before caption generation.
        refreshed = db.project(project_id)['timeline']
        vo_tracks = list(refreshed.get('audio', []))
        vo_changed = False
        for t in vo_tracks:
            lid = t.get('script_line_id')
            if lid in voice_speeds:
                desired_speed = voice_speeds[lid]
                rm = row_meta.get(lid) or {}
                desired_speaker = rm.get('speaker_name') or ''
                desired_cast_id = rm.get('cast_id') or ''
                desired_voice = rm.get('speaker_voice') or ''
                if (
                    abs(float(t.get('speed', 1.0)) - desired_speed) > 1e-3
                    or not t.get('auto_level')
                    or (desired_speaker and t.get('speaker') != desired_speaker)
                    or (desired_cast_id and t.get('cast_id') != desired_cast_id)
                    or (desired_voice and t.get('speaker_voice') != desired_voice)
                ):
                    t['speed'] = desired_speed
                    t['auto_level'] = True
                    if desired_speaker:
                        t['speaker'] = desired_speaker
                    if desired_cast_id:
                        t['cast_id'] = desired_cast_id
                    if desired_voice:
                        t['speaker_voice'] = desired_voice
                    vo_changed = True
        if vo_changed:
            save_timeline(
                project_id,
                refreshed['revision'],
                refreshed['clips'],
                vo_tracks,
                {**refreshed['settings'], 'audio_mode': 'mixed'},
                automatic=True,
            )

    if want_captions and clips and total_video_dur > 0.05:
        try:
            cur_caps = music_planning.captions(project_id)
            kind = cur_caps.get('source', {}).get('kind')
            if not cur_caps['items'] or kind in ('recorded_script', 'autopilot_script'):
                total_script = db.one('SELECT COUNT(*) n FROM script_lines WHERE project_id=?', (project_id,))['n']
                distinct_speakers = {
                    str(r.get('speaker_name') or '').strip().casefold()
                    for r in placed_rows
                    if str(r.get('speaker_name') or '').strip()
                }
                if len(distinct_speakers) < 2:
                    for scene in project['scenes']:
                        if scene['body'].get('disabled') or scene['id'] not in scene_spans:
                            continue
                        for entry in (scene['body'].get('dialogue') or []):
                            if isinstance(entry, dict) and str(entry.get('speaker') or '').strip():
                                distinct_speakers.add(str(entry['speaker']).strip().casefold())
                prefix_speakers = len(distinct_speakers) >= 2
                built_items = None
                note = 'Caption timing uses scene dialogue slots when no spoken voiceover track is placed.'
                if want_audio and placed_rows and total_script == len(placed_rows):
                    try:
                        built = music_planning.script_captions(project_id, cur_caps['revision'])
                        cur_caps = built
                        built_items = [
                            {
                                **item,
                                'text': _format_caption_text(
                                    item['text'],
                                    (row_meta.get(item.get('script_line_id')) or {}).get('speaker_name'),
                                    prefix_speakers=prefix_speakers,
                                ),
                            }
                            for item in built['items']
                        ]
                        note = 'Caption timing uses synthesized character dialogue durations.' if prefix_speakers else 'Caption timing uses synthesized narration durations.'
                    except Exception:
                        built_items = None
                if built_items is None:
                    placed_by_scene = {}
                    for r in placed_rows:
                        placed_by_scene.setdefault(r['scene_id'], []).append(r)
                    built_items = []
                    for scene in project['scenes']:
                        if scene['body'].get('disabled') or scene['id'] not in scene_spans:
                            continue
                        if scene['id'] in placed_by_scene:
                            for r in placed_by_scene[scene['id']]:
                                rdur = float(r.get('_eff_dur') or (json.loads(r['metadata']).get('duration', 1.5) if r['metadata'] else 1.5))
                                rst = float(r['start'] or 0.0)
                                text = _format_caption_text(r['text'], r.get('speaker_name'), prefix_speakers=prefix_speakers)
                                if text:
                                    built_items.append({'start': rst, 'end': rst + rdur, 'text': text, 'script_line_id': r['id']})
                        else:
                            raw_dlg = [
                                d for d in (scene['body'].get('dialogue') or [])
                                if isinstance(d, dict) and str(d.get('text') or '').strip()
                            ]
                            st, en = scene_spans[scene['id']]
                            if raw_dlg:
                                slot = max(0.2, (en - st) / len(raw_dlg))
                                for idx_d, d in enumerate(raw_dlg):
                                    text = _format_caption_text(d.get('text'), d.get('speaker'), prefix_speakers=prefix_speakers)
                                    if text:
                                        built_items.append({'start': st + idx_d * slot, 'end': min(en, st + (idx_d + 1) * slot), 'text': text})
                            else:
                                narr = ' '.join(str(scene['body'].get('narration', '')).split())[:1000]
                                if narr:
                                    built_items.append({'start': st, 'end': en, 'text': narr})
                    for r in placed_by_scene.get(None, []):
                        rdur = float(r.get('_eff_dur') or (json.loads(r['metadata']).get('duration', 1.5) if r['metadata'] else 1.5))
                        rst = float(r['start'] or 0.0)
                        text = _format_caption_text(r['text'], r.get('speaker_name'), prefix_speakers=prefix_speakers)
                        if text:
                            built_items.append({'start': rst, 'end': rst + rdur, 'text': text, 'script_line_id': r['id']})
                if built_items:
                    clamped = []
                    for item in built_items:
                        st = max(0.0, float(item['start']))
                        en = min(total_video_dur, float(item['end']))
                        if en > st + 0.05:
                            clamped.append({**item, 'start': round(st, 3), 'end': round(en, 3)})
                    if clamped:
                        music_planning.save_captions(
                            project_id,
                            cur_caps['revision'],
                            clamped,
                            {'kind': 'autopilot_script', 'include_mp4': True, 'note': note},
                        )
        except Exception:
            pass

    if not want_audio:
        return
    project = db.project(project_id)
    timeline = project['timeline']
    audio_tracks = list(timeline.get('audio', []))
    audio_changed = False

    music_asset = db.one(
        "SELECT * FROM assets WHERE project_id=? AND kind='audio' AND json_extract(metadata,'$.pack_id')='music' "
        "ORDER BY COALESCE(json_extract(metadata,'$.audio_qa_rejected'),0) ASC, created DESC LIMIT 1",
        (project_id,),
    )
    if music_asset and not any(t.get('role') == 'music' for t in audio_tracks):
        music_dur = max(1.0, float(json.loads(music_asset['metadata']).get('duration', 10)))
        target_dur = max(1.0, total_video_dur)
        overlap = min(0.4, music_dur * 0.15)
        pos = 0.0
        segment_index = 0
        while pos < target_dur - 0.05 and segment_index < 300:
            seg_len = min(music_dur, target_dur - pos)
            audio_tracks.append({
                'id': uid(),
                'asset_id': music_asset['id'],
                'role': 'music',
                'start': round(pos, 3),
                'trim_in': 0,
                'trim_out': round(seg_len, 3),
                'volume': 1.0,
                'duck': True,
                'auto_level': True,
                'fade_in': round(min(0.4, seg_len * 0.15), 3),
                'fade_out': round(min(1.0 if pos + seg_len >= target_dur - 0.05 else overlap, seg_len * 0.25), 3),
            })
            step = max(0.5, seg_len - (overlap if pos + seg_len < target_dur - 0.05 else 0.0))
            pos += step
            segment_index += 1
        audio_changed = True

    existing_effect_scenes = {
        t.get('scene_id') for t in audio_tracks if t.get('role') == 'effects' and t.get('scene_id')
    }
    has_effects_tracks = any(t.get('role') == 'effects' for t in audio_tracks)
    for scene in project['scenes']:
        if scene['body'].get('disabled') or scene['id'] not in scene_spans:
            continue
        if scene['id'] in existing_effect_scenes or (has_effects_tracks and not existing_effect_scenes):
            continue
        eff_asset = db.one(
            "SELECT * FROM assets WHERE project_id=? AND scene_id=? AND kind='audio' "
            "AND json_extract(metadata,'$.pack_id')='effects' "
            "ORDER BY COALESCE(json_extract(metadata,'$.audio_qa_rejected'),0) ASC, created DESC LIMIT 1",
            (project_id, scene['id']),
        )
        if not eff_asset:
            continue
        span_st, span_en = scene_spans[scene['id']]
        eff_dur = max(0.25, float(json.loads(eff_asset['metadata']).get('duration', 3)))
        seg_len = min(eff_dur, max(0.25, span_en - span_st))
        audio_tracks.append({
            'id': uid(),
            'asset_id': eff_asset['id'],
            'scene_id': scene['id'],
            'role': 'effects',
            'start': round(max(0.0, span_st), 3),
            'trim_in': 0,
            'trim_out': round(seg_len, 3),
            'volume': 1.0,
            'duck': True,
            'auto_level': True,
            'fade_in': round(min(0.15, seg_len * 0.15), 3),
            'fade_out': round(min(0.25, seg_len * 0.2), 3),
        })
        audio_changed = True

    if audio_changed:
        save_timeline(
            project_id,
            timeline['revision'],
            timeline['clips'],
            audio_tracks,
            {**timeline['settings'], 'audio_mode': 'mixed'},
            automatic=True,
        )
