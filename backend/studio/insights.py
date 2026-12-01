"""Observed timings and bounded, local waveform analysis."""
import asyncio
import hashlib
import json
import math
import statistics

from fastapi import APIRouter,Depends,Query

from .config import ROOT
from .media import asset_path,executable,run_tool
from .security import require_session
from .store import db,uid

router=APIRouter(prefix='/api')


def performance(store,project_id):
    groups={}
    for job in store.all("SELECT kind,snapshot,started,finished FROM jobs WHERE status='completed' AND kind IN ('image','video') AND started IS NOT NULL AND finished>started"):
        s=json.loads(job['snapshot'])
        if s.get('edit_operation'):continue
        key=(job['kind'],s.get('workflow_id'),s.get('width'),s.get('height'),s.get('image_steps') if job['kind']=='image' else s.get('frames'))
        groups.setdefault(key,[]).append(job['finished']-job['started'])
    rows=[]
    for key,values in groups.items():
        kind,workflow,width,height,count=key
        rows.append({'kind':kind,'workflow':workflow,'width':width,'height':height,'steps' if kind=='image' else 'frames':count,'samples':len(values),'median_seconds':round(statistics.median(values),1),'min_seconds':round(min(values),1),'max_seconds':round(max(values),1)})
    ranges=[];unknown=0
    for job in store.all("SELECT kind,snapshot FROM jobs WHERE project_id=? AND status='queued' AND kind IN ('image','video')",(project_id,)):
        s=json.loads(job['snapshot']);key=(job['kind'],s.get('workflow_id'),s.get('width'),s.get('height'),s.get('image_steps') if job['kind']=='image' else s.get('frames'))
        if key in groups:ranges.append((min(groups[key]),max(groups[key])))
        else:unknown+=1
    return {'presets':rows,'queued_observed_range_seconds':[round(sum(v[0] for v in ranges)),round(sum(v[1] for v in ranges))] if ranges else None,'unknown_jobs':unknown,'note':'Measured job elapsed time includes loading and collection. Estimates exclude active jobs, unmeasured presets, AI reviews, pauses and external work. Hardware load and restarts can change timing.'}


@router.get('/projects/{identifier}/performance')
async def performance_report(identifier:str,session=Depends(require_session)):
    db.project(identifier)
    from .production import state
    return {**performance(db,identifier),'production':state(identifier),'run':db.one('SELECT * FROM production_runs WHERE project_id=?',(identifier,))}


WAVE_RATE = 8000
WAVE_TILE_SECONDS = 60
waveform_workers = asyncio.Semaphore(2)


def waveform(asset, tile=None):
    from .storage import role_folder
    path = asset_path(asset['id'])
    with path.open('rb') as source:
        if hashlib.file_digest(source, 'sha256').hexdigest() != asset['sha256']:
            raise ValueError('Audio source changed on disk.')
    meta = json.loads(asset['metadata'])
    duration = float(meta.get('duration') or 0)
    if not math.isfinite(duration) or duration <= 0:
        raise ValueError('A measured audio duration is required for its waveform.')
    start = 0 if tile is None else tile * WAVE_TILE_SECONDS
    if start < 0 or start >= duration:
        raise ValueError('Choose a minute inside the source track.')
    span = duration if tile is None else min(WAVE_TILE_SECONDS, duration - start)
    folder = role_folder('cache') / 'waveforms'
    folder.mkdir(parents=True, exist_ok=True)
    section = 'all' if tile is None else str(tile)
    cache = folder / f"{asset['sha256']}-v2-{section}.json"
    if cache.is_file():
        return json.loads(cache.read_text(encoding='utf-8'))

    # FFmpeg emits one peak per display column. Raw PCM never crosses into
    # Python or a full-duration scratch file. Trim by decoded sample index:
    # some valid, highly compressed FLAC files have unreliable seek tables.
    samples_per_peak = max(1, math.ceil(WAVE_RATE * span / 256))
    filters = (
        f'aformat=sample_fmts=flt:sample_rates={WAVE_RATE}:channel_layouts=mono,'
        f'apad,atrim=start_sample={round(WAVE_RATE * start)}:end_sample={math.ceil(WAVE_RATE * (start + span))},'
        f'asetnsamples=n={samples_per_peak}:p=0,'
        'astats=metadata=1:reset=1:measure_perchannel=none:measure_overall=Peak_level,'
        'ametadata=mode=print:key=lavfi.astats.Overall.Peak_level:file=-'
    )
    command = [executable('ffmpeg'), '-nostdin', '-v', 'error', '-protocol_whitelist', 'file,pipe']
    output = run_tool([*command, '-i', str(path), '-map', '0:a:0', '-vn', '-af', filters, '-f', 'null', '-'],
                      timeout=max(180, math.ceil(start + span)))
    peaks = [round(min(1.0, 10 ** (float(line.split('=', 1)[1]) / 20)), 4)
             for line in output.splitlines() if line.startswith('lavfi.astats.Overall.Peak_level=')]
    if not peaks:
        raise ValueError('The chosen track has no decodable audio at this position.')
    result = {'peaks': peaks, 'duration': duration, 'start': start, 'span': span,
              'tile_seconds': WAVE_TILE_SECONDS, 'truncated': False, 'source_sha256': asset['sha256']}
    temporary = cache.with_suffix('.' + uid() + '.part')
    try:
        temporary.write_text(json.dumps(result), encoding='utf-8')
        temporary.replace(cache)
    finally:
        temporary.unlink(missing_ok=True)
    return result


@router.get('/assets/{identifier}/waveform')
async def audio_waveform(identifier:str,tile:int|None=Query(None,ge=0),session=Depends(require_session)):
    asset=db.one("SELECT * FROM assets WHERE id=? AND kind IN ('audio','video')",(identifier,))
    if not asset:raise ValueError('Choose an audio track or video with sound.')
    async with waveform_workers:
        return await asyncio.to_thread(waveform,asset,tile)
