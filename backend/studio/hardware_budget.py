"""Resource checks for the exact queued job and registered output volumes."""
import hashlib
import json
import shutil
from pathlib import Path

from . import storage
from .config import ROOT, VERSION, settings

GIB = 1024 ** 3
CPU_EXPORTS = {'export', 'master_export'}
VISUALS = {'image', 'video'}


def identity(job, telemetry):
    snap = job['snapshot']
    if isinstance(snap, str):
        snap = json.loads(snap)
    gpu = telemetry.get('gpu') or {}
    hardware = {'device': gpu.get('name'), 'driver': gpu.get('driver'), 'uuid': gpu.get('uuid'),
                'gpu_total': gpu.get('total'), 'ram_total': telemetry.get('ram_total')}
    definition = snap.get('workflow_definition') or {}
    controls = snap.get('inputs') or {}
    graph = definition.get('graph') or {}
    loader_inputs = [node.get('inputs') or {} for node in graph.values() if isinstance(node,dict)]
    weights = sorted({value for inputs in loader_inputs for key,value in inputs.items()
                      if key in ('unet_name','ckpt_name','vae_name','clip_name','lora_name') and isinstance(value,str)})
    flags = sorted({str(inputs[key]) for inputs in loader_inputs for key in ('device','weight_dtype') if key in inputs})
    preset = {'kind': job['kind'], 'workflow': snap.get('workflow_id'), 'workflow_hash': snap.get('workflow_hash'),
              'width': snap.get('width'), 'height': snap.get('height'), 'frames': snap.get('frames') if job['kind']=='video' else None,
              'steps': snap.get('image_steps') if job['kind']=='image' else None, 'refs': len(snap.get('reference_assets') or []),
              'mode': snap.get('edit_operation') or ('end-frame' if snap.get('ending_asset_id') else None),
              'model': snap.get('model') or snap.get('pack_id'), 'pack_revision': snap.get('pack_revision'),
              'runtime_hash': snap.get('runtime_hash'), 'adapter_hash': snap.get('adapter_hash'),
              'profile': definition.get('family'), 'studio_version':VERSION, 'weights':weights, 'graph_precision_device':flags,
              'context': snap.get('num_ctx',12288 if job['kind'] in {'plan','director','qa','script','outline'} else None),
              'seconds': controls.get('seconds'), 'instrumental': controls.get('instrumental')}
    if job['kind'] in CPU_EXPORTS:
        edit = snap.get('timeline') or {}
        preset.update({k:edit.get('settings',{}).get(k) for k in ('width','height','fps','codec','crf','audio_mode')})
    signature = hashlib.sha256(json.dumps([hardware,preset], sort_keys=True).encode()).hexdigest()
    return hardware, preset, signature


def disk_checks(kind, store, job=None):
    output = {'image':'images','video':'videos','export':'exports','master_export':'exports',
              'speech':'speech','music':'music','effects':'effects'}.get(kind)
    roles = ['cache'] + ([output] if output else [])
    volumes = {}
    def add(role, folder, key, free, working):
        if key in volumes:
            volumes[key]['roles'].append(role)
            volumes[key]['working_bytes'] += working
        else:
            volumes[key] = {'roles':[role], 'available':free, 'volume':str(folder.anchor), 'probe':str(folder), 'working_bytes':working}
    if job and kind in CPU_EXPORTS:
        from .editing_export import export_space_plan
        snap = job['snapshot'] if isinstance(job['snapshot'],dict) else json.loads(job['snapshot'])
        try:
            plan = export_space_plan(job['id'],snap)
        except (ValueError,OSError):
            return [{'roles':['export storage'], 'available':None, 'volume':'', 'working_bytes':0}]
        for role, folder, working in plan:
            try:
                add(role, folder, storage.identity(folder), shutil.disk_usage(folder).free, working)
            except OSError:
                add(role, folder, 'missing-'+role, None, working)
        return list(volumes.values())
    registered = store.one("SELECT 1 FROM sqlite_master WHERE type='table' AND name='storage_routes'")
    for role in roles:
        folder = ROOT
        try:
            row = store.one('SELECT root_id FROM storage_routes WHERE role=?', (role,)) if registered else None
            if row:
                folder = storage.checked_root(row['root_id'])
            key = str(folder.stat().st_dev)
            free = shutil.disk_usage(folder).free
        except (ValueError, OSError):
            key, free = 'missing-'+role, None
        add(role, Path(folder), key, free, 0)
    return list(volumes.values())


def checks(profile, telemetry, disks=(), cpu=False):
    rows = []
    def add(key, label, available, required, optional=False):
        rows.append({'key':key, 'label':label, 'available':available, 'required':int(required),
                     'state':'unavailable' if available is None and optional else
                             'unknown' if available is None else 'low' if available < required else 'ready'})
    gpu = telemetry.get('gpu') or {}
    if not cpu:
        add('vram', 'Graphics memory', gpu.get('free'), profile['gpu_free'] + max(2*GIB,settings['vram_reserve_mb']*1024**2))
    add('ram', 'Available computer memory', telemetry.get('ram_available'), profile['ram_free'] + GIB)
    limit = telemetry.get('commit_limit')
    commit = limit - telemetry['commit_total'] if limit and telemetry.get('commit_total') is not None else None
    add('commit', 'Windows commit headroom', commit, profile['ram_free'] + 2*GIB, optional=not telemetry.get('commit_required'))
    for disk in disks:
        roles = ' and '.join(disk['roles'])
        reserve = settings['disk_reserve_gb']*GIB
        working = disk.get('working_bytes',0)
        add('disk', roles.capitalize() + ' drive ' + (disk['volume'] or ''), disk['available'], reserve + working)
        rows[-1].update(working_bytes=working, reserve=reserve)
    return rows


def wait_reason(rows):
    missing = [r for r in rows if r['state'] in ('low','unknown')]
    if not missing:
        return None
    reasons = []
    for row in missing:
        label = row['label']
        if row['available'] is None:
            reasons.append(label + ' could not be measured')
        else:
            reasons.append(f"{label.lower()}: {row['available']/GIB:.2f} GiB free; {row['required']/GIB:.2f} GiB required")
    return 'Waiting for resources. ' + '. '.join(reasons) + '. Studio will check again.'
