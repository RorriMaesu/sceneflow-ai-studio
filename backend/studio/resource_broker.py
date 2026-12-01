"""Single-GPU admission, ownership and measurements across provider processes."""
import asyncio
import ctypes
import json
import os
import shutil
import time

import httpx
import psutil
from fastapi import APIRouter, Depends

from .config import ROOT, settings
from . import hardware_budget as budget
from .resources import resources
from .security import require_session
from .store import db, encode, now

GIB = 1024 ** 3
GPU_KINDS = {'image', 'video', 'plan', 'director', 'qa', 'outline', 'script', 'speech', 'music', 'effects', 'transcribe', 'align', 'lipsync', 'enhance'}
ACTIVE = {'running', 'submitted', 'reconciling'}


def migrate():
    with db.connect(True) as con:
        con.executescript('''
        CREATE TABLE IF NOT EXISTS resource_reservations(resource TEXT PRIMARY KEY,job_id TEXT,owner_pid INTEGER,owner_created REAL,started REAL,updated REAL,body TEXT);
        CREATE TABLE IF NOT EXISTS resource_measurements(job_id TEXT PRIMARY KEY,body TEXT,updated REAL);
        CREATE INDEX IF NOT EXISTS resource_preset_recent ON resource_measurements(json_extract(body,'$.signature'),updated DESC);
        ''')


class DeviceLock:
    """A named mutex survives Python exceptions and coordinates separate installations."""
    def __init__(self,name=None):
        self.handle = None
        self.name=name or 'Global\\SceneFlowGPU0'

    def acquire(self):
        if self.handle is not None:
            return True
        if os.name == 'nt':
            kernel = ctypes.WinDLL('kernel32', use_last_error=True)
            kernel.CreateMutexW.argtypes = [ctypes.c_void_p, ctypes.c_bool, ctypes.c_wchar_p]
            kernel.CreateMutexW.restype = ctypes.c_void_p
            kernel.WaitForSingleObject.argtypes = [ctypes.c_void_p, ctypes.c_ulong]
            kernel.WaitForSingleObject.restype = ctypes.c_ulong
            kernel.CloseHandle.argtypes = [ctypes.c_void_p]
            handle = kernel.CreateMutexW(None, False, self.name)
            if not handle:
                return False
            result = kernel.WaitForSingleObject(handle, 0)
            if result not in (0, 0x80):
                kernel.CloseHandle(handle)
                return False
            self.handle = handle
        else:
            import fcntl
            from pathlib import Path
            import hashlib
            suffix='' if self.name=='Global\\SceneFlowGPU0' else '-'+hashlib.sha256(self.name.encode()).hexdigest()[:20]
            handle = (Path('/tmp') / ('sceneflow-gpu0-' + str(os.getuid()) + suffix+'.lock')).open('a+')
            try:
                fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                handle.close()
                return False
            self.handle = handle
        return True

    def release(self):
        if self.handle is None:
            return
        if os.name == 'nt':
            kernel = ctypes.WinDLL('kernel32', use_last_error=True)
            kernel.ReleaseMutex.argtypes = [ctypes.c_void_p]
            kernel.CloseHandle.argtypes = [ctypes.c_void_p]
            kernel.ReleaseMutex(self.handle)
            kernel.CloseHandle(self.handle)
        else:
            import fcntl
            fcntl.flock(self.handle, fcntl.LOCK_UN)
            self.handle.close()
        self.handle = None


def alive(pid, created):
    try:
        return abs(psutil.Process(pid).create_time() - created) < .01
    except (psutil.Error, ValueError, TypeError):
        return False


def required(job):
    """Conservative admission floors; new providers also require a qualified profile."""
    snapshot = json.loads(job['snapshot']) if isinstance(job['snapshot'], str) else job['snapshot']
    kind = job['kind']
    if kind in budget.CPU_EXPORTS:
        return {'gpu_free': 0, 'ram_free': 2 * GIB, 'basis': 'CPU assembly with at least 3 GiB available RAM and 4 GiB commit headroom.'}
    if kind == 'video':
        scale = max(1, snapshot.get('width', 640) * snapshot.get('height', 352) * snapshot.get('frames', 49) / (640 * 352 * 49))
        return {'gpu_free': min(14 * GIB, (10 + scale) * GIB), 'ram_free': min(16 * GIB, (6 + 2 * scale) * GIB), 'basis': 'Conservative admission for the existing offloaded Wan preset; measured peaks are recorded per task.'}
    if kind == 'image':
        return {'gpu_free': 10 * GIB, 'ram_free': 6 * GIB, 'basis': 'Existing offloaded still workflow.'}
    if kind in {'plan', 'director', 'qa', 'outline', 'script'}:
        return {'gpu_free': 9 * GIB, 'ram_free': 3 * GIB, 'basis': 'Bounded local planning/review. Provider checks the selected model separately.'}
    profile = snapshot.get('resource_profile')
    if not isinstance(profile, dict) or set(profile) - {'gpu_free', 'ram_free', 'basis'}:
        raise ValueError('This creation tool needs a measured setup profile before it can use the graphics card.')
    if any(not isinstance(profile.get(key), (int, float)) or profile[key] < 0 or profile[key] > 128 * GIB for key in ('gpu_free', 'ram_free')):
        raise ValueError('The resource profile is invalid. Run the tool setup test again.')
    return profile


def admission(profile, telemetry):
    return budget.wait_reason(budget.checks(profile, telemetry))


def observed_profile(job, telemetry):
    profile = required(job)
    hardware, preset, signature = budget.identity(job, telemetry)
    if job['kind'] not in budget.VISUALS or not (hardware['driver'] and hardware['uuid'] and preset['workflow_hash']):
        return profile
    rows = db.all("""SELECT body FROM resource_measurements WHERE json_extract(body,'$.signature')=?
                     AND json_extract(body,'$.outcome')='completed' ORDER BY updated DESC LIMIT 12""", (signature,))
    records = [json.loads(r['body']) for r in rows]
    if len(records) >= 3:
        for key, prefix in [('gpu_free','gpu_used'),('ram_free','ram_used')]:
            growth = [r[prefix+'_peak']-r[prefix+'_start'] for r in records if r.get(prefix+'_start') is not None]
            if growth:
                profile[key] = max(profile[key], int(max(growth)*1.1))
        profile['basis'] += f' Accounts for observed growth across {len(records)} recent successful matching tasks.'
    return profile


class ResourceBroker:
    def __init__(self):
        self.lock = DeviceLock()
        self.job_id = None
        self.monitor = None
        self.measurement = None
        self.cache_state = 'cold_or_unknown'
        self.last_visual = None
        self.disks = []

    async def prepare_backend(self, job):
        """Only release cached Studio-owned Comfy weights after checking it is idle."""
        from .runtime_installer import busy_reason
        if reason := busy_reason():
            return reason
        from .provider_workers import active_reason
        reason = active_reason(job['id'])
        if reason:
            return reason
        async with httpx.AsyncClient(timeout=8, trust_env=False) as client:
            try:
                response = await client.get(settings['comfy_url'] + '/queue')
                response.raise_for_status()
                queue = response.json()
                if queue.get('queue_running') or queue.get('queue_pending'):
                    return 'Waiting for the current photo or video work to finish. Work started in another app is preserved.'
                history = await client.get(settings['comfy_url'] + '/history', params={'max_items': 1})
                if history.status_code == 200:
                    latest = next(iter(history.json().values()), {})
                    prompt = latest.get('prompt', [])
                    owner = prompt[3].get('sceneflow', {}).get('job_id') if len(prompt) > 3 and isinstance(prompt[3], dict) else None
                    original = db.one('SELECT status FROM jobs WHERE id=?', (owner,)) if owner else None
                    if original and original['status'] not in ACTIVE:
                        telemetry = resources()
                        hw, preset, signature = budget.identity(job, telemetry)
                        warm = (job['kind'] in budget.VISUALS and original['status'] == 'completed'
                                and self.last_visual == (owner, signature) and hw['uuid'] and hw['driver']
                                and preset['workflow_hash'] and not admission(observed_profile(job, telemetry), telemetry))
                        check = (await client.get(settings['comfy_url'] + '/queue')).json()
                        if check.get('queue_running') or check.get('queue_pending'):
                            return 'Waiting for the current photo or video work to finish.'
                        if warm:
                            self.cache_state = 'warm_eligible'
                        else:
                            response = await client.post(settings['comfy_url'] + '/free', json={'unload_models': True, 'free_memory': True})
                            response.raise_for_status()
                            self.cache_state = 'unload_requested'
                            self.last_visual = None
            except (httpx.HTTPError, ValueError):
                if job['kind'] in {'image', 'video'}:
                    return 'The local photo/video service is unavailable. Start it and this task can continue.'
            try:
                response = await client.get(settings['ollama_url'] + '/api/ps')
                if response.status_code == 200 and response.json().get('models'):
                    return 'Waiting for an existing story-helper session to finish or unload. Other sessions are preserved.'
            except (httpx.HTTPError, ValueError):
                if job['kind'] in {'plan', 'director', 'qa', 'outline', 'script'}:
                    return 'The local story helper is unavailable. Start it and this task can continue.'
        return None

    async def acquire(self, job, recovering=False):
        if self.job_id == job['id']:
            return None
        if job['kind'] not in GPU_KINDS and job['kind'] not in budget.CPU_EXPORTS:
            return None
        migrate()
        if self.job_id:
            return 'Waiting for the current Studio task to finish.'
        self.cache_state = 'cold_or_unknown'
        self.disks = budget.disk_checks(job['kind'], db, job)
        if job['kind'] in budget.CPU_EXPORTS:
            self.cache_state = 'cpu'
            initial = resources()
            profile = required(job)
            reason = budget.wait_reason(budget.checks(profile, initial, self.disks, cpu=True))
            if not reason:
                self.start_monitor(job, profile, initial)
            return reason
        if not self.lock.acquire():
            return 'Another Studio window or process is using the graphics card. This task will wait.'
        process = psutil.Process()
        try:
            with db.connect(True) as con:
                held = con.execute('SELECT * FROM resource_reservations WHERE resource=?', ('gpu:0',)).fetchone()
                if held:
                    original = con.execute('SELECT status FROM jobs WHERE id=?', (held['job_id'],)).fetchone()
                    if alive(held['owner_pid'], held['owner_created']) or held['job_id'] != job['id'] and original and original['status'] in ACTIVE:
                        self.lock.release()
                        return 'Recovering the previous graphics task before starting another one.'
                con.execute('INSERT OR REPLACE INTO resource_reservations VALUES(?,?,?,?,?,?,?)', ('gpu:0', job['id'], process.pid, process.create_time(), now(), now(), '{}'))
            if not recovering:
                reason = await self.prepare_backend(job)
                if reason:
                    self.drop(job['id'])
                    return reason
                initial = resources()
                profile = observed_profile(job, initial)
                reason = budget.wait_reason(budget.checks(profile, initial, self.disks))
                if reason:
                    self.drop(job['id'])
                    return reason
            else:
                profile = {'basis': 'Recovery: no new model may start until the original backend task is reconciled.'}
                initial = resources()
                self.cache_state = 'recovered'
            self.start_monitor(job, profile, initial)
            return None
        except BaseException:
            self.drop(job['id'])
            raise

    def start_monitor(self, job, profile, initial):
        hardware, preset, signature = budget.identity(job, initial)
        self.job_id = job['id']
        self.measurement = {'job_id': job['id'], 'kind': job['kind'], 'started': now(), 'profile': profile,
                            'hardware': hardware, 'preset': preset, 'signature': signature, 'cache_state': self.cache_state,
                            'gpu_used_start': (initial.get('gpu') or {}).get('used'), 'ram_used_start': initial.get('ram_used'),
                            'commit_used_start': initial.get('commit_total'),
                            'disks': [{**{k:v for k,v in d.items() if k!='probe'}, 'minimum_free':d['available']} for d in self.disks],
                            'gpu_used_peak': 0, 'ram_used_peak': 0, 'commit_used_peak': 0, 'samples': 0,
                            'note': 'Device-wide sampled peaks include other apps. Disk observations cover the whole volume.'}
        self.sample()
        self.monitor = asyncio.create_task(self.watch())

    def sample(self):
        if not self.measurement:
            return
        telemetry = resources()
        values = self.measurement
        values['samples'] += 1
        values['gpu_used_peak'] = max(values['gpu_used_peak'], (telemetry.get('gpu') or {}).get('used', 0))
        values['ram_used_peak'] = max(values['ram_used_peak'], telemetry.get('ram_used', 0))
        values['commit_used_peak'] = max(values['commit_used_peak'], telemetry.get('commit_total') or 0)
        for probe, disk in zip(self.disks,values.get('disks', [])):
            if probe.get('probe') and disk.get('minimum_free') is not None:
                try:
                    disk['minimum_free'] = min(disk['minimum_free'], shutil.disk_usage(probe['probe']).free)
                except OSError:
                    continue
        if values['kind'] in GPU_KINDS:
            db.execute('UPDATE resource_reservations SET updated=?,body=? WHERE resource=? AND job_id=?', (now(), encode(values), 'gpu:0', self.job_id))
        db.execute('INSERT OR REPLACE INTO resource_measurements VALUES(?,?,?)', (self.job_id, encode(values), now()))

    async def watch(self):
        while True:
            await asyncio.sleep(1)
            try:
                self.sample()
            except Exception:
                # A monitoring write failure never permits an extra model load.
                pass

    def drop(self, identifier):
        try:
            db.execute('DELETE FROM resource_reservations WHERE resource=? AND job_id=?', ('gpu:0', identifier))
        finally:
            self.lock.release()

    async def release_if_terminal(self):
        if not self.job_id:
            return
        row = db.one('SELECT status FROM jobs WHERE id=?', (self.job_id,))
        if row and row['status'] in ACTIVE:
            return
        await self.release()

    async def release(self, stopping=False):
        if self.monitor:
            self.monitor.cancel()
            try:
                await self.monitor
            except asyncio.CancelledError:
                pass
            self.monitor = None
        if self.job_id:
            self.sample()
            row = db.one('SELECT status,error FROM jobs WHERE id=?', (self.job_id,))
            if self.measurement:
                self.measurement['finished'] = now()
                self.measurement['outcome'] = row['status'] if row else 'unknown'
                self.measurement['oom'] = bool(row and (row['error'] or '').startswith('Hardware memory exhausted on this preset.'))
                if self.measurement['kind'] in budget.VISUALS:
                    self.last_visual = (self.job_id, self.measurement['signature']) if row and row['status']=='completed' else None
                db.execute('INSERT OR REPLACE INTO resource_measurements VALUES(?,?,?)', (self.job_id, encode(self.measurement), now()))
            # On shutdown preserve durable ownership of uncertain backend work for reconciliation.
            if not stopping or not row or row['status'] not in ACTIVE:
                db.execute('DELETE FROM resource_reservations WHERE resource=? AND job_id=?', ('gpu:0', self.job_id))
        self.job_id = None
        self.measurement = None
        self.lock.release()


broker = ResourceBroker()


def status():
    migrate()
    row = db.one('SELECT * FROM resource_reservations WHERE resource=?', ('gpu:0',))
    return {'policy': 'One graphics-heavy task at a time', 'active': {k: v for k, v in row.items() if k not in {'owner_pid', 'owner_created'}} if row else None,
            'memory_unknown_policy': 'Wait before loading a model', 'external_apps': 'Preserved; never stopped automatically'}


router = APIRouter()
from . import hardware_calibration, memory_recovery
router.include_router(hardware_calibration.router)
router.include_router(memory_recovery.router)


@router.get('/api/hardware/jobs/{identifier}')
async def job_budget(identifier: str, session=Depends(require_session)):
    migrate()
    job = db.one('SELECT id,kind,status,error,snapshot FROM jobs WHERE id=?', (identifier,))
    if not job:
        raise KeyError('Task not found')
    telemetry = resources()
    record = db.one('SELECT body FROM resource_measurements WHERE job_id=?', (identifier,))
    supported = job['kind'] in GPU_KINDS or job['kind'] in budget.CPU_EXPORTS
    profile = observed_profile(job, telemetry) if supported else None
    rows = budget.checks(profile, telemetry, budget.disk_checks(job['kind'], db, job), job['kind'] in budget.CPU_EXPORTS) if profile else []
    return {'checks':rows, 'basis':profile['basis'] if profile else None, 'observed_at':telemetry.get('observed_at', now()),
            'measurement':json.loads(record['body']) if record else None, 'reason':job['error']}
