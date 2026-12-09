import asyncio
import copy
import hashlib
import json
import logging
import time
import psutil

import httpx
import websockets

from .adapters import graph_hash, registry
from .config import ROOT, settings
from .media import asset_path, collect_outputs, select_asset
from .resources import resources
from .store import db, encode, now, uid

log = logging.getLogger('studio.production')
ACTIVE = ('running','submitted','reconciling')


def migrate():
    with db.connect(True) as con:
        con.execute('CREATE TABLE IF NOT EXISTS production_state(project_id TEXT PRIMARY KEY,paused INTEGER DEFAULT 1,auto_run INTEGER DEFAULT 0)')
        con.execute('CREATE TABLE IF NOT EXISTS production_runs(project_id TEXT PRIMARY KEY,started REAL,reason TEXT,paused_at REAL DEFAULT 0)')
        if 'paused_at' not in {r[1] for r in con.execute('PRAGMA table_info(production_runs)')}:con.execute('ALTER TABLE production_runs ADD COLUMN paused_at REAL DEFAULT 0')
        con.execute('INSERT OR IGNORE INTO production_state(project_id) SELECT id FROM projects')
        con.execute('INSERT OR IGNORE INTO migrations VALUES(2,?)', (now(),))


def state(project_id):
    existing=db.one('SELECT * FROM production_state WHERE project_id=?',(project_id,))
    if existing:return existing
    db.execute('INSERT OR IGNORE INTO production_state(project_id) VALUES(?)', (project_id,))
    return db.one('SELECT * FROM production_state WHERE project_id=?', (project_id,))


def explicit_after_pause(job, snapshot, paused_at):
    manual = job['kind'] in ('export', 'master_export', 'qa') or snapshot.get('manual_override')
    return (not snapshot.get('automatic') and manual
            and snapshot.get('manual_requested_at', job['created']) > paused_at)


def activity_jobs(project_id=None):
    jobs = db.jobs(project_id)
    if not any(job['status'] == 'queued' for job in jobs):
        return jobs
    sql = """SELECT j.id, p.mode, COALESCE(s.paused,1) paused, COALESCE(r.paused_at,0) paused_at,
                    json_extract(sc.body,'$.disabled') disabled
             FROM jobs j JOIN projects p ON p.id=j.project_id
             LEFT JOIN production_state s ON s.project_id=p.id LEFT JOIN production_runs r ON r.project_id=p.id
             LEFT JOIN scenes sc ON sc.id=j.scene_id WHERE j.status='queued'"""
    rows = db.all(sql + (' AND p.id=?' if project_id else ''), (project_id,) if project_id else ())
    controls = {row['id']: row for row in rows}
    for job in jobs:
        control = controls.get(job['id'])
        if not control:
            continue
        snap = job['snapshot']
        if control['disabled']:
            job['wait_reason'] = 'This scene is excluded from production. Open its History tab and choose Enable scene to let its task run.'
            job['wait_action'] = 'enable_scene'
        elif control['paused'] and not explicit_after_pause(job, snap, control['paused_at']):
            if not (job['error'] or '').startswith('Production time budget reached'):
                job['wait_reason'] = 'Production is paused. Open the project and choose Resume production to continue.'
        elif control['mode'] == 'manual' and snap.get('automatic'):
            job['wait_reason'] = 'This automatic task is waiting because the project is in Manual mode.'
    return jobs


def pause(project_id, paused=True):
    previous=state(project_id)
    if not paused and previous['paused']:
        db.execute('INSERT OR REPLACE INTO production_runs VALUES(?,?,NULL,0)',(project_id,now()))
    if paused:db.execute('INSERT INTO production_runs VALUES(?,?,NULL,?) ON CONFLICT(project_id) DO UPDATE SET paused_at=excluded.paused_at',(project_id,now(),now()))
    db.execute('UPDATE production_state SET paused=? WHERE project_id=?', (int(paused), project_id))
    db.event('production.paused' if paused else 'production.resumed', {'project_id': project_id})
    return {'paused': paused}


def stage_signature(scene,project,kind,source_id=None):
    body=scene['body'];config=project['settings'];fps=int(config.get('fps',16))
    from .continuity import visual_inputs
    prompt,workflow,refs=visual_inputs(scene,project,kind)
    inputs={'positive_prompt':prompt,'negative_prompt':body.get('negative_prompt',''),'workflow_id':workflow,'base_seed':int(body.get('seed',26102026)),'width':int(config.get('width',640)),'height':int(config.get('height',352))}
    if refs:inputs['reference_asset_ids']=refs
    if kind=='image':inputs['image_steps']=int(config.get('image_steps',12))
    else:
        inputs.update(frames=int(round(float(body.get('duration',3))*fps/4)*4+1),fps=fps,source_asset_id=source_id if source_id is not None else scene['selected_image_id'])
        if body.get('ending_asset_id'):inputs['ending_asset_id']=body['ending_asset_id']
    return hashlib.sha256(encode(inputs).encode()).hexdigest()


def snapshot_signature(snapshot,kind):
    config=snapshot.get('config',{})
    inputs={k:snapshot.get(k,config.get(k,default)) for k,default in [('positive_prompt',''),('negative_prompt',''),('workflow_id',''),('base_seed',snapshot.get('seed',26102026)-snapshot.get('candidate_index',0)),('width',640),('height',352)]}
    if snapshot.get('reference_asset_ids'):inputs['reference_asset_ids']=snapshot['reference_asset_ids']
    if kind=='image':inputs['image_steps']=int(snapshot.get('image_steps',config.get('image_steps',12)))
    else:
        inputs.update(frames=snapshot['frames'],fps=snapshot['fps'],source_asset_id=snapshot['source_asset_id'])
        if snapshot.get('ending_asset_id'):inputs['ending_asset_id']=snapshot['ending_asset_id']
    return hashlib.sha256(encode(inputs).encode()).hexdigest()


def snapshot_is_current(snapshot,scene,project,kind):
    return not scene['body'].get('disabled') and snapshot_signature(snapshot,kind)==stage_signature(scene,project,kind)


def snapshot_for(scene, project, kind, source=None, config=None):
    body = scene['body']
    config = copy.deepcopy(config or project['settings'])
    from .continuity import visual_inputs,owned_references
    prompt,workflow_id,reference_ids=visual_inputs(scene,{**project,'settings':config},kind)
    entry = registry.get(workflow_id)
    if entry['status'] != 'ready':
        raise ValueError('Choose a verified available workflow before generating: '+entry['name'])
    requested_duration = float(body.get('duration', 3))
    frames = int(config.get('frames',49))
    if kind == 'video':
        frames = int(round(requested_duration*int(config.get('fps',16))/4)*4+1)
        if frames > entry['constraints'].get('max_frames',81):
            raise ValueError('This scene is longer than the verified video preset. Choose five seconds or less, or import a compatible workflow.')
    data = {'project_id': project['id'], 'scene_id': scene['id'], 'scene_title': scene['title'], 'scene_revision_id': scene['revision_id'], 'scene_revision': scene['revision'], 'positive_prompt': body.get('image_prompt' if kind=='image' else 'video_prompt',''), 'negative_prompt': body.get('negative_prompt',''), 'image_prompt': body.get('image_prompt',''), 'video_prompt': body.get('video_prompt',''), 'workflow_id': workflow_id, 'workflow_hash': entry['workflow_hash'], 'workflow_definition': copy.deepcopy(entry), 'seed': int(body.get('seed',26102026)), 'width': int(config.get('width',640)), 'height': int(config.get('height',352)), 'frames': frames, 'fps': int(config.get('fps',16)), 'requested_duration': requested_duration, 'image_steps': int(config.get('image_steps',12)), 'config': config, 'source_asset_id': source['id'] if source else None, 'source_sha256': source['sha256'] if source else None}
    if not data['positive_prompt'].strip():
        raise ValueError('Write a '+('starting still' if kind=='image' else 'motion')+' prompt for '+scene['title']+' first.')
    if not 0 <= data['seed'] < 2**63 or not 1 <= data['image_steps'] <= 60 or not 1 <= data['fps'] <= 60:
        raise ValueError('Seed, steps, or frame rate is outside supported bounds.')
    if kind=='video' and (not source or source['kind']!='image' or source['scene_id']!=scene['id']):
        raise ValueError('Select a valid starting still from this scene before animating it.')
    data['base_seed']=int(body.get('seed',26102026))
    data['positive_prompt']=prompt
    data['visual_rules']=config.get('visual_rules','')
    if workflow_id=='qwen-image-21-reference' and not reference_ids:raise ValueError('Choose at least one visual reference before using the reference workflow.')
    if reference_ids:
        if not entry['capabilities'].get('reference_images'):raise ValueError('Choose the Qwen References workflow to use visual references.')
        data['reference_asset_ids']=reference_ids;data['reference_assets']=owned_references(db,project['id'],reference_ids)
    data['scene_brief']=body.get('summary','')
    if kind=='video' and (body.get('ending_asset_id') or workflow_id=='wan22-first-last'):
        if not entry['capabilities'].get('first_last_frame'):raise ValueError('This workflow cannot use an ending frame. Choose Wan First & last frame.')
        if not body.get('ending_asset_id'):raise ValueError('Choose an ending frame for this workflow.')
        ending=owned_references(db,project['id'],[body['ending_asset_id']])[0]
        data.update(ending_asset_id=ending['id'],ending_sha256=ending['sha256'])
    registry.build(workflow_id,data,'sceneflow/preflight','source.png' if kind=='video' else None)
    return data


def queue_snapshot(kind, snapshot, automatic=False, force=False, dependencies=None, priority=0):
    frozen = copy.deepcopy(snapshot)
    frozen['automatic'] = automatic
    if kind in ['image','video']:
        identity={k:frozen.get(k) for k in ['project_id','scene_id','seed','workflow_hash','source_sha256']}
        identity['inputs']=snapshot_signature(frozen,kind)
    elif kind in {'speech','music','effects','transcribe','align'}:identity={k:v for k,v in frozen.items() if k not in {'automatic','manual_override','manual_requested_at'}}
    else:identity={k:v for k,v in frozen.items() if k!='automatic'}
    request_key = hashlib.sha256(encode({'kind':kind,'snapshot':identity}).encode()).hexdigest()
    if not force:
        old = db.one("SELECT * FROM jobs WHERE (request_key=? OR request_key LIKE ?) AND status NOT IN ('failed','cancelled','superseded') ORDER BY created DESC LIMIT 1", (request_key,request_key+':%'))
        if not old and kind in ['image','video']:
            for possible in db.all("SELECT * FROM jobs WHERE scene_id=? AND kind=? AND status NOT IN ('failed','cancelled','superseded') ORDER BY created DESC",(snapshot['scene_id'],kind)):
                previous=json.loads(possible['snapshot'])
                if snapshot_signature(previous,kind)==snapshot_signature(frozen,kind) and all(previous.get(k)==frozen.get(k) for k in ['seed','workflow_hash','source_sha256']):old=possible;break
        if old:
            if not automatic and json.loads(old['snapshot']).get('automatic') and old['status'] in ['queued','awaiting_review']:
                update_job(old['id'],'superseded',finished=now())
            else:return old
    identifier = uid()
    attempt = db.one('SELECT COUNT(*) n FROM jobs WHERE scene_id=? AND kind=?', (snapshot.get('scene_id'),kind))['n']+1
    used=db.one('SELECT id FROM jobs WHERE request_key=?',(request_key,))
    db.execute('INSERT INTO jobs(id,project_id,scene_id,kind,status,snapshot,dependencies,priority,request_key,attempt,created) VALUES(?,?,?,?,?,?,?,?,?,?,?)', (identifier, snapshot['project_id'], snapshot.get('scene_id'), kind, 'queued', encode(frozen), encode(dependencies or []), priority, request_key if not force and not used else request_key+':'+identifier, attempt, now()))
    manifest = ROOT / 'projects' / snapshot['project_id'] / 'scenes' / (snapshot.get('scene_id') or 'production') / 'manifests' / (identifier+'.json')
    manifest.parent.mkdir(parents=True,exist_ok=True)
    manifest.write_text(json.dumps({'job_id':identifier,'attempt':attempt,'stage':kind,**frozen},indent=2),encoding='utf-8')
    db.event('job.queued',{'project_id':snapshot['project_id'],'scene_id':snapshot.get('scene_id'),'job_id':identifier})
    return db.one('SELECT * FROM jobs WHERE id=?',(identifier,))


def selected_source(scene):
    return db.one('SELECT * FROM assets WHERE id=? AND scene_id=? AND kind=?', (scene['selected_image_id'],scene['id'],'image')) if scene['selected_image_id'] else None


def current_source(scene):
    asset=selected_source(scene)
    if not asset or not asset['job_id']:
        return asset
    project={'settings':json.loads(db.one('SELECT settings FROM projects WHERE id=?',(scene['project_id'],))['settings'])}
    chosen=db.one('SELECT * FROM asset_selections WHERE scene_id=? AND kind=?',(scene['id'],'image'))
    if chosen and chosen['asset_id']==asset['id'] and chosen['input_signature']==stage_signature(scene,project,'image'):return asset
    row=db.one('SELECT snapshot FROM jobs WHERE id=?',(asset['job_id'],))
    snap=json.loads(row['snapshot']) if row else {}
    return asset if snapshot_is_current(snap,scene,project,'image') else None


def current_video(scene):
    asset = db.one("SELECT * FROM assets WHERE id=? AND scene_id=? AND kind='video'", (scene['selected_video_id'],scene['id'])) if scene['selected_video_id'] else None
    if not asset:
        return None
    project={'settings':json.loads(db.one('SELECT settings FROM projects WHERE id=?',(scene['project_id'],))['settings'])};chosen=db.one('SELECT * FROM asset_selections WHERE scene_id=? AND kind=?',(scene['id'],'video'))
    if asset['job_id'] and asset['source_asset_id']!=scene['selected_image_id']:return None
    if chosen and chosen['asset_id']==asset['id'] and chosen['input_signature']==stage_signature(scene,project,'video'):
        return asset
    if not asset['job_id'] and json.loads(asset['metadata']).get('provenance')=='user_import':return asset
    if asset['source_asset_id']!=scene['selected_image_id']:return None
    if not current_source(scene):return None
    job = db.one('SELECT snapshot FROM jobs WHERE id=?',(asset['job_id'],)) if asset['job_id'] else None
    return asset if job and snapshot_is_current(json.loads(job['snapshot']),scene,project,'video') else None


def produce(project_id, scope='all', scene_id=None,scene_ids=None):
    project = db.project(project_id)
    scenes = [s for s in project['scenes'] if s['id']==scene_id] if scope.startswith('selected') else project['scenes']
    scenes=[s for s in scenes if not s['body'].get('disabled')]
    missing=scope in ['missing_stills','missing_videos']
    if scene_ids is not None:
        if not missing or not scene_ids or len(set(scene_ids))!=len(scene_ids) or set(scene_ids)-{s['id'] for s in scenes}:raise ValueError('Choose different scenes owned by this project for the requested stage.')
        scenes=[s for s in scenes if s['id'] in scene_ids]
    if missing:
        scenes=[s for s in scenes if not (current_source(s) if scope=='missing_stills' else current_video(s))]
        if scope=='missing_videos':
            scenes=[s for s in scenes if current_source(s) and current_source(s)['approved']]
        if not scenes:return {'jobs':[],'planned':0,'reused_scenes':0}
    if not scenes:
        raise ValueError('Add or select a scene first.')
    automatic = scope=='all' and project['mode']!='manual'
    auto_approve_still=(project['mode']=='automatic' and project['settings'].get('auto_approve_images',True)) or (project['mode']=='hybrid' and not project['settings'].get('gates',{}).get('image',True))
    auto_approve_video=(project['mode']=='automatic' and project['settings'].get('auto_approve_videos',True)) or (project['mode']=='hybrid' and not project['settings'].get('gates',{}).get('video',True))
    qa_still_active=bool(project['settings'].get('qa_enabled') and project['settings'].get('qa_auto',True) and project['settings'].get('qa_image_mode','every')!='off')
    qa_video_active=bool(project['settings'].get('qa_enabled') and project['settings'].get('qa_auto',True) and project['settings'].get('qa_video_mode','every')!='off')
    chaining=(
        scope=='all'
        and project['mode']=='automatic'
        and bool(project['settings'].get('chain_style_reference'))
        and len(scenes)>1
        and not project['settings'].get('reference_asset_ids')
    )
    anchor_source=current_source(scenes[0]) if chaining else None
    if chaining and anchor_source:
        updated_any=False
        for later in scenes[1:]:
            if not later['body'].get('reference_asset_ids') and not current_source(later):
                db.update_scene(later['id'],later['revision'],body={**later['body'],'reference_asset_ids':[anchor_source['id']]})
                updated_any=True
        if updated_any:
            project=db.project(project_id)
            scenes=[s for s in project['scenes'] if not s['body'].get('disabled')]
    plans = []
    for index, scene in enumerate(scenes):
        if scope=='all' and current_video(scene):
            continue
        source = current_source(scene) if scope=='all' else selected_source(scene)
        if scope in ['stills','selected_still','missing_stills'] or (scope=='all' and not source):
            snap = snapshot_for(scene,project,'image')
            if scope=='all':
                from .autopilot import preflight_scene_video
                preflight_scene_video(scene,project)
            if chaining and not anchor_source and index>0:
                continue
            snap['continue_video'] = automatic
            count=int(project['settings'].get('candidates',1))
            if not 1<=count<=4:
                raise ValueError('Choose between one and four still candidates.')
            if automatic and auto_approve_still and not qa_still_active:
                count=1
            for candidate in range(count):
                variant=copy.deepcopy(snap);variant['seed']+=candidate;variant['candidate_index']=candidate
                plans.append(('image',variant))
        elif scope in ['videos','selected_video','missing_videos'] or (scope=='all' and not current_video(scene)):
            if scope=='all' and project['mode']=='automatic' and source and not source['approved'] and qa_still_active:
                snapshot_for(scene,project,'video',source)
                continue
            plans.extend(('video',variant) for variant in video_variants(snapshot_for(scene,project,'video',source),project,limit_one=(automatic and auto_approve_video and not qa_video_active)))
    # Validate every requested scene before adding any jobs.
    state(project_id)
    with db.connect(True) as con:
        previous=state(project_id)
        con.execute('UPDATE production_state SET paused=?,auto_run=? WHERE project_id=?',(previous['paused'] if scope.startswith('selected') or missing else 0,int(automatic) if scope=='all' else previous['auto_run'],project_id))
        if scope=='all':con.execute('INSERT OR REPLACE INTO production_runs VALUES(?,?,NULL,0)',(project_id,now()))
    if scope.startswith('selected') or missing:
        for _,snapshot in plans:snapshot.update(manual_override=True,manual_requested_at=now())
    jobs = [queue_snapshot(kind,snap,automatic=automatic,force=scope.startswith('selected'),priority=30 if scope.startswith('selected') else 0) for kind,snap in plans]
    if automatic and project['mode']=='hybrid' and project['settings'].get('gates',{}).get('image',True):
        for job in jobs:
            snap=json.loads(job['snapshot'])
            if job['kind']=='video' and not db.one('SELECT id FROM assets WHERE id=? AND approved=1',(snap['source_asset_id'],)) and job['status']=='queued':
                update_job(job['id'],'awaiting_review',error='Approve this exact selected starting still before automatic animation.')
    if automatic and project['mode']=='hybrid' and any(project['settings'].get('gates',{}).get(k) for k in ['storyboard','prompts']):
        approved=project['settings'].get('planning_approved',{})
        for job in jobs:
            if approved.get(job['scene_id'])!=db.scene(job['scene_id'])['revision_id'] and job['status']=='queued':
                update_job(job['id'],'awaiting_review',error='Review the storyboard and prompts, then approve planning to release this work.')
    return {'jobs':[j['id'] for j in jobs],'planned':len(jobs),'reused_scenes':len(scenes)-len(jobs)}


def video_variants(snapshot,project,*,limit_one=False):
    count=int(project['settings'].get('video_attempts',1))
    if not 1<=count<=4:raise ValueError('Choose one to four attempts per new video stage.')
    if limit_one:count=1
    variants=[]
    for index in range(count):
        variant=copy.deepcopy(snapshot);variant['candidate_index']=index;variant['seed']+=index;variants.append(variant)
    return variants


def supersede_sibling_candidates(scene_id, kind, scene_revision_id, exclude_job_id=None):
    if not scene_revision_id:return
    for job in db.all("SELECT id,snapshot FROM jobs WHERE scene_id=? AND kind=? AND status IN ('queued','awaiting_review')",(scene_id,kind)):
        if job['id']==exclude_job_id:continue
        snap=json.loads(job['snapshot'])
        if snap.get('edit_operation'):continue
        if snap.get('scene_revision_id')==scene_revision_id:
            update_job(job['id'],'superseded',finished=now())


def supersede_pending(scene_id):
    scene = db.scene(scene_id)
    project = db.project(scene['project_id'])
    pending = db.all("SELECT * FROM jobs WHERE scene_id=? AND status IN ('queued','awaiting_review')",(scene_id,))
    for job in pending:
        if job['kind'] not in {'image','video'}:continue
        old = json.loads(job['snapshot'])
        if old.get('edit_operation'):continue
        source = current_source(scene) if job['kind']=='video' else None
        if job['kind']=='video' and not source:
            db.execute("UPDATE jobs SET status='superseded',finished=? WHERE id=? AND status IN ('queued','awaiting_review')",(now(),job['id']))
            if old.get('automatic'):
                replacement=snapshot_for(scene,project,'image');replacement['continue_video']=True
                queue_snapshot('image',replacement,automatic=True,priority=job['priority'])
            continue
        if job['kind'] not in ['image','video'] or (job['kind']=='video' and not source):
            continue
        new = snapshot_for(scene,project,job['kind'],source)
        new['continue_video'] = old.get('continue_video',False)
        new['manual_override']=old.get('manual_override',False)
        if old.get('manual_requested_at'):new['manual_requested_at']=old['manual_requested_at']
        new['candidate_index']=old.get('candidate_index',0)
        new['seed']+=new['candidate_index']
        # Preserve queued inputs unless a generation-relevant field changed.
        if snapshot_signature(old,job['kind'])!=snapshot_signature(new,job['kind']):
            db.execute("UPDATE jobs SET status='superseded',finished=? WHERE id=? AND status IN ('queued','awaiting_review')",(now(),job['id']))
            replacement=queue_snapshot(job['kind'],new,automatic=old.get('automatic',False),priority=job['priority'])
            if job['status']=='awaiting_review':
                update_job(replacement['id'],'awaiting_review',error=job['error'])


def approve_and_continue(asset_id):
    result = select_asset(asset_id,True)
    asset = db.one('SELECT * FROM assets WHERE id=?',(asset_id,))
    project = db.project(asset['project_id'])
    scene = db.scene(asset['scene_id'])
    from .autopilot import clear_run_reason
    clear_run_reason(project['id'])
    for pending in db.all("SELECT id,snapshot FROM jobs WHERE scene_id=? AND status='awaiting_review' AND kind='video'",(scene['id'],)):
        if json.loads(pending['snapshot']).get('source_asset_id')==asset_id:update_job(pending['id'],'queued',error=None)
    if asset['kind']=='image' and state(project['id'])['auto_run'] and project['mode']!='manual':
        if not current_video(scene) and not db.one("SELECT 1 FROM jobs WHERE scene_id=? AND kind='video' AND json_extract(snapshot,'$.source_asset_id')=? AND status IN ('queued','running','submitted','reconciling') LIMIT 1",(scene['id'],asset_id)):
            qa_video_active=bool(project['settings'].get('qa_enabled') and project['settings'].get('qa_auto',True) and project['settings'].get('qa_video_mode','every')!='off')
            auto_approve_video=(project['mode']=='automatic' and project['settings'].get('auto_approve_videos',True)) or (project['mode']=='hybrid' and not project['settings'].get('gates',{}).get('video',True))
            for variant in video_variants(snapshot_for(scene,project,'video',asset),project,limit_one=(auto_approve_video and not qa_video_active)):queue_snapshot('video',variant,automatic=True)
    return result


def update_job(identifier,status,**values):
    allowed = {'comfy_prompt_id','progress','error','started','finished'}
    if set(values)-allowed:
        raise ValueError('Invalid operational job update')
    columns = ['status=?']+[key+'=?' for key in values]
    db.execute('UPDATE jobs SET '+','.join(columns)+' WHERE id=?',(status,*values.values(),identifier))
    job = db.one('SELECT project_id,scene_id,kind FROM jobs WHERE id=?',(identifier,))
    db.event('job.updated',{'job_id':identifier,'status':status,**(job or {})})


class Dispatcher:
    def __init__(self):
        self.task = None
        self.stopping = False
        self.last_family = None
        self.deferred = {}
        self._auto_restarted_jobs = set()
        self._waiting_reconcile_jobs = set()
        self.active_phases = {}

    async def start(self):
        migrate()
        from .provider_workers import recovery
        await asyncio.to_thread(recovery,db)
        db.execute("UPDATE jobs SET status='needs_attention',error='Studio stopped before this sound task finished. Review and retry; earlier takes are preserved.' WHERE status='running' AND kind IN ('speech','music','effects','transcribe','align') AND NOT EXISTS (SELECT 1 FROM provider_workers w WHERE w.job_id=jobs.id AND w.status='running')")
        from .director import migrate as migrate_director
        migrate_director()
        db.execute("UPDATE director_commands SET status='needs_attention',error='Agent restarted during a reviewed command. Inspect queued work before requesting it again.' WHERE status='running'")
        db.execute("UPDATE jobs SET status='needs_attention',error='Agent restarted during a local AI request. Review any saved proposal before explicitly retrying.' WHERE status='running' AND kind IN ('plan','director','qa','outline','script')")
        for job in db.all("SELECT id FROM jobs WHERE status='running' AND kind IN ('export','master_export')"):
            from .storage import export_folder
            try:
                from .media import stop_export_worker
                stop_export_worker(job['id'],db)
                update_job(job['id'],'queued',error='Resuming this frozen export; verified completed sections will be reused.')
            except Exception:
                update_job(job['id'],'needs_attention',error='Could not verify that the previous owned export worker stopped. Review before retrying.')
        db.execute("UPDATE jobs SET status='reconciling',error='Agent restarted; checking the original backend submission.' WHERE status IN ('running','submitted') AND kind IN ('image','video')")
        self.task = asyncio.create_task(self.loop())

    async def stop(self):
        self.stopping=True
        if self.task:
            self.task.cancel()
            try:
                await self.task
            except asyncio.CancelledError:
                pass
        from .resource_broker import broker
        await broker.release(stopping=True)

    async def _resume_booting_autopilot(self):
        waiting_rows=db.all("SELECT project_id, reason FROM production_runs WHERE reason LIKE 'Scenes are planned. Waiting for ComfyUI%'")
        if not waiting_rows:
            return
        from . import comfy_setup
        try:
            addr=comfy_setup.local_address(settings['comfy_url'])
        except ValueError:
            return
        if not await comfy_setup.probe(addr):
            if not comfy_setup.is_starting():
                for row in waiting_rows:
                    pause(row['project_id'],True)
                    db.execute('UPDATE production_runs SET reason=? WHERE project_id=?',('ComfyUI did not finish starting. Start ComfyUI and click Start Autopilot to render.',row['project_id']))
            return
        try:
            await registry.discover()
        except Exception:
            return
        from .autopilot import clear_run_reason, queue_automatic_audio, queue_missing_automatic_qa, set_run_reason
        for row in waiting_rows:
            pid=row['project_id']
            project=db.one('SELECT mode FROM projects WHERE id=?',(pid,))
            ctrl=state(pid)
            if not project or project['mode']!='automatic' or ctrl['paused'] or not ctrl['auto_run']:
                continue
            try:
                clear_run_reason(pid)
                await self.reuse_completed(pid)
                await queue_missing_automatic_qa(pid)
                await queue_automatic_audio(pid)
                produce(pid,'all')
                await self.maybe_export(pid)
                await self.maybe_partial(pid)
                await self.check_autopilot_settled(pid)
            except Exception as err:
                log.exception('Deferred ComfyUI Autopilot handoff failed for %s',pid)
                pause(pid,True)
                set_run_reason(pid,'Autopilot could not start rendering after ComfyUI connected: '+str(err)[:400])
                db.event('production.blocked',{'project_id':pid,'reason':str(err)[:400]})

    async def _recover_reconciling(self, active):
        from . import comfy_setup
        from .autopilot import restart_comfy_and_resume, set_run_reason
        from .resource_broker import broker
        if active['status'] != 'reconciling':
            return False
        comfy_exited = comfy_setup.exited_unexpectedly() is not None
        comfy_starting = comfy_setup.is_starting()
        comfy_online = False
        if not comfy_exited:
            try:
                comfy_online = (await comfy_setup.probe(comfy_setup.local_address(settings['comfy_url']))) is not None
            except Exception:
                comfy_online = False
        snap = json.loads(active['snapshot'])
        proj = db.one('SELECT mode FROM projects WHERE id=?', (active['project_id'],))
        ctrl = state(active['project_id'])
        auto_eligible = bool(proj and proj['mode'] == 'automatic' and snap.get('automatic') and ctrl['auto_run'] and not ctrl['paused'])
        if not auto_eligible:
            return False
        if not comfy_online and comfy_starting:
            self._waiting_reconcile_jobs.add(active['id'])
            msg = 'ComfyUI is starting on this PC; checking saved progress automatically once it is ready.'
            if active.get('error') != msg:
                db.execute('UPDATE jobs SET error=? WHERE id=?', (msg, active['id']))
            return True
        needs_restart = not comfy_online and active['id'] not in self._auto_restarted_jobs
        finished_slow_boot = comfy_online and active['id'] in self._waiting_reconcile_jobs
        if not (needs_restart or finished_slow_boot):
            return False
        if needs_restart:
            eng = await comfy_setup.engine_status(connected=False)
            if not eng.get('can_start'):
                return False
        self._waiting_reconcile_jobs.discard(active['id'])
        self._auto_restarted_jobs.add(active['id'])
        await broker.release()
        try:
            await restart_comfy_and_resume(active['project_id'])
        except Exception as exc:
            if comfy_setup.is_starting():
                # Cold CUDA DLL loads can exceed a wait window; keep waiting once ComfyUI connects.
                self._auto_restarted_jobs.discard(active['id'])
                self._waiting_reconcile_jobs.add(active['id'])
                set_run_reason(active['project_id'], 'ComfyUI is taking longer than usual to load; Autopilot will resume automatically once it connects.')
            else:
                set_run_reason(active['project_id'], 'ComfyUI closed unexpectedly; automatic restart failed: ' + str(exc)[:300])
        return True

    async def loop(self):
        from .resource_broker import broker
        while not self.stopping:
            try:
                from .director import run_commands
                await run_commands()
                await self._resume_booting_autopilot()
                active = db.one("SELECT * FROM jobs WHERE status IN ('submitted','reconciling','running') ORDER BY created LIMIT 1")
                if active:
                    if await self._recover_reconciling(active):
                        await asyncio.sleep(2)
                        continue
                    reason=await broker.acquire(active,recovering=True)
                    if reason:
                        if active.get('error')!=reason:db.execute('UPDATE jobs SET error=? WHERE id=?',(reason,active['id']))
                    else:
                        await self.reconcile(active)
                    await broker.release_if_terminal()
                else:
                    await broker.release_if_terminal()
                    job = self.next_job()
                    if job:
                        reason=await broker.acquire(job)
                        if reason:
                            if job.get('error')!=reason:update_job(job['id'],'queued',error=reason)
                        else:
                            await self.execute(job)
                        await broker.release_if_terminal()
                        updated=db.one('SELECT status,error FROM jobs WHERE id=?',(job['id'],))
                        if updated and updated['status']=='queued' and updated['error']:
                            self.deferred[job['id']]=time.monotonic()+10
            except asyncio.CancelledError:
                raise
            except Exception:
                log.exception('Dispatcher cycle failed')
            await asyncio.sleep(2)

    def next_job(self):
        jobs = db.all(
            "SELECT j.* FROM jobs j "
            "LEFT JOIN assets qa_a ON j.kind='qa' AND qa_a.id=json_extract(j.snapshot,'$.asset_id') "
            "WHERE j.status='queued' "
            "ORDER BY j.priority DESC, "
            "CASE "
            "WHEN j.kind IN ('plan','director') THEN 0 "
            "WHEN j.kind='image' THEN 1 "
            "WHEN j.kind='qa' AND COALESCE(json_extract(j.snapshot,'$.asset_kind'), qa_a.kind, 'image')='image' THEN 2 "
            "WHEN j.kind='video' THEN 3 "
            "WHEN j.kind='qa' THEN 4 "
            "ELSE 5 END, j.created"
        )
        for job in jobs:
            if self.deferred.get(job['id'],0)>time.monotonic():continue
            project = db.one('SELECT id,mode,archived,settings FROM projects WHERE id=?',(job['project_id'],))
            control = state(job['project_id'])
            snap = json.loads(job['snapshot'])
            run=db.one('SELECT * FROM production_runs WHERE project_id=?',(project['id'],))
            explicit=explicit_after_pause(job, snap, run['paused_at'] if run else 0)
            if job['scene_id'] and db.scene(job['scene_id'])['body'].get('disabled'):
                continue
            setup_probe = snap.get('setup_probe') and json.loads(project['settings']).get('setup_samples') and job['kind'] in {'speech','music','effects'}
            outline_root = job['kind'] in {'outline','master_export'} and json.loads(project['settings']).get('production_root')
            if (control['paused'] and not explicit) or (project['archived'] and not setup_probe and not outline_root) or (project['mode']=='manual' and snap.get('automatic')):
                continue
            config=json.loads(project['settings'])
            budget=float(config.get('run_budget_minutes',0))
            if snap.get('automatic') and budget>0 and job['kind']!='export':
                if not run:db.execute('INSERT INTO production_runs VALUES(?,?,NULL,0)',(project['id'],now()))
                elif now()-run['started']>=budget*60:
                    pause(project['id'],True);db.execute('UPDATE production_runs SET reason=? WHERE project_id=?',('Elapsed production budget reached. Resume starts a fresh budget window.',project['id']))
                    update_job(job['id'],'queued',error='Production time budget reached. The last active job was allowed to finish. Resume to start a new budget window.');continue
            if snap.get('automatic') and job['kind']=='video' and config.get('qa_enabled') and config.get('qa_auto',True) and config.get('qa_image_mode','every')!='off' and not db.one('SELECT id FROM assets WHERE id=? AND approved=1',(snap['source_asset_id'],)):
                update_job(job['id'],'awaiting_review',error='Review or approve the selected still before automatic animation.');continue
            if project['mode']=='hybrid' and snap.get('automatic') and job['kind'] in ['image','video']:
                config=json.loads(project['settings']);gates=config.get('gates',{});scene=db.scene(job['scene_id'])
                if any(gates.get(k) for k in ['storyboard','prompts']) and config.get('planning_approved',{}).get(scene['id'])!=scene['revision_id']:
                    update_job(job['id'],'awaiting_review',error='Review the current storyboard and prompts before automatic generation.');continue
                if job['kind']=='video' and gates.get('image',True) and not db.one('SELECT id FROM assets WHERE id=? AND approved=1',(snap['source_asset_id'],)):
                    update_job(job['id'],'awaiting_review',error='Approve the exact starting still before automatic animation.');continue
            dependencies = json.loads(job['dependencies'])
            if any(not db.one("SELECT id FROM jobs WHERE id=? AND status='completed'",(d,)) for d in dependencies):
                continue
            return job
        return None

    async def available(self,client,job):
        telemetry = resources()
        if telemetry['disk_free'] < settings['disk_reserve_gb']*1073741824:
            return 'Not enough project-drive space. Free space or adjust the storage reserve.'
        if telemetry.get('commit_limit') and telemetry['commit_limit']-telemetry['commit_total']<2*1024**3:
            return 'Windows has less than 2 GB of commit headroom. Close memory-heavy apps or increase available virtual memory before continuing.'
        queue = await client.get(settings['comfy_url']+'/queue')
        queue.raise_for_status()
        value = queue.json()
        if value.get('queue_running') or value.get('queue_pending'):
            return 'Waiting for ComfyUI work started outside this studio. It will not be interrupted.'
        try:
            loaded = await client.get(settings['ollama_url']+'/api/ps')
            if loaded.status_code==200 and loaded.json().get('models'):
                return 'Waiting for loaded Ollama models to finish or unload. Other sessions are not interrupted.'
        except httpx.HTTPError:
            pass
        return None

    async def execute(self,job):
        snap = json.loads(job['snapshot'])
        try:
            if job['kind'] not in ['image','video']:
                await self.execute_other(job,snap)
                return
            async with httpx.AsyncClient(timeout=20, trust_env=False) as client:
                reason = await self.available(client,job)
                if reason:
                    if reason != job['error']:
                        update_job(job['id'],'queued',error=reason)
                    return
                if not registry.info:
                    await registry.discover()
                prefix='sceneflow/'+job['project_id']+'/'+job['scene_id']+'/'+job['id']
                image = None
                async def upload_owned(identifier,expected_hash):
                    row=db.one('SELECT * FROM assets WHERE id=? AND project_id=?',(identifier,job['project_id']))
                    if not row or row['sha256']!=expected_hash:raise ValueError('A frozen input image no longer belongs to this project or has changed.')
                    path=asset_path(identifier)
                    with path.open('rb') as file:
                        if hashlib.file_digest(file,'sha256').hexdigest()!=expected_hash:raise ValueError('A frozen input image changed on disk.')
                    with path.open('rb') as file:response=await client.post(settings['comfy_url']+'/upload/image',files={'image':(job['id']+'-'+identifier+path.suffix,file)},data={'type':'input','overwrite':'false'})
                    response.raise_for_status();uploaded=response.json()
                    return (uploaded.get('subfolder','')+'/' if uploaded.get('subfolder') else '')+uploaded['name']
                references=[await upload_owned(r['id'],r['sha256']) for r in snap.get('reference_assets',[])]
                mask=await upload_owned(snap['mask_asset_id'],snap['mask_sha256']) if snap.get('mask_asset_id') else None
                ending=None
                if snap.get('ending_asset_id'):ending=await upload_owned(snap['ending_asset_id'],snap['ending_sha256'])
                if job['kind']=='video':
                    source = db.one('SELECT * FROM assets WHERE id=?',(snap['source_asset_id'],))
                    path = asset_path(snap['source_asset_id'])
                    with path.open('rb') as file:
                        digest = hashlib.file_digest(file,'sha256').hexdigest()
                    if not source or source['sha256']!=snap['source_sha256'] or digest!=snap['source_sha256']:
                        raise ValueError('The selected source still has changed on disk. Import or generate a verified replacement.')
                    with path.open('rb') as file:
                        response=await client.post(settings['comfy_url']+'/upload/image',files={'image':(job['id']+path.suffix,file)},data={'type':'input','overwrite':'false'})
                    response.raise_for_status()
                    uploaded=response.json()
                    image=(uploaded.get('subfolder','')+'/' if uploaded.get('subfolder') else '')+uploaded['name']
                if snap['workflow_id']=='qwen-image-21-reference' and not references:raise ValueError('Choose at least one reference image before generating with the reference workflow.')
                if snap['workflow_id']=='wan22-first-last' and not ending:raise ValueError('The frozen animation request is missing its exact ending frame.')
                graph,entry=registry.build(snap['workflow_id'],snap,prefix,image,references,mask,ending)
                import platform
                from .config import VERSION
                versions={'studio':VERSION,'python':platform.python_version()}
                try:
                    backend=(await client.get(settings['comfy_url']+'/system_stats')).json().get('system',{})
                    versions.update({k:backend[k] for k in ['comfyui_version','pytorch_version','python_version'] if k in backend})
                except httpx.HTTPError:pass
                submit_path=ROOT/'projects'/job['project_id']/'scenes'/job['scene_id']/'manifests'/(job['id']+'.submitted.json')
                submit_path.parent.mkdir(parents=True,exist_ok=True)
                submit_path.write_text(json.dumps({'job_id':job['id'],'source_asset_id':snap.get('source_asset_id'),'source_sha256':snap.get('source_sha256'),'workflow_hash':graph_hash(graph),'software':versions,'graph':graph},indent=2),encoding='utf-8')
                # The transaction claims the job before the only submission point.
                with db.connect(True) as con:
                    active=con.execute("SELECT id FROM jobs WHERE status IN ('running','submitted','reconciling') LIMIT 1").fetchone()
                    if active:
                        return
                    claimed=con.execute("UPDATE jobs SET status='running',started=?,error=NULL WHERE id=? AND status='queued'",(now(),job['id'])).rowcount
                if not claimed:
                    return
                try:
                    response=await client.post(settings['comfy_url']+'/prompt',json={'prompt':graph,'client_id':'sceneflow-'+job['id'],'extra_data':{'sceneflow':{'job_id':job['id'],'scene_id':job['scene_id'],'project_id':job['project_id']}}},timeout=30)
                except httpx.TransportError:
                    update_job(job['id'],'reconciling',error='Waiting for ComfyUI confirmation — checking whether the task already started before retrying.')
                    return
                if response.status_code != 200:
                    detail=response.json()
                    raise ValueError('ComfyUI rejected this workflow: '+str(detail.get('node_errors') or detail.get('error'))[:1500])
                identifier=response.json()['prompt_id']
                update_job(job['id'],'submitted',comfy_prompt_id=identifier,progress=.01,error=None)
                job=db.one('SELECT * FROM jobs WHERE id=?',(job['id'],))
                await self.wait_for_job(client,job,entry)
        except asyncio.CancelledError:
            raise
        except (httpx.HTTPError,ConnectionError) as error:
            if job['kind'] in ['plan','director']:
                update_job(job['id'],'failed',error='The local Director service disconnected. Saved proposals and media are preserved; review before retrying.',finished=now())
                if snap.get('auto_continue') or db.project(job['project_id'])['mode']=='automatic':
                    from .autopilot import set_run_reason
                    pause(job['project_id'],True)
                    set_run_reason(job['project_id'],'Autopilot stopped because Ollama disconnected during planning. Restart Ollama and resume Autopilot.')
                return
            if db.one("SELECT id FROM jobs WHERE id=? AND status='queued'",(job['id'],)):
                from . import comfy_setup
                msg='ComfyUI is starting on this PC; this job will submit automatically as soon as it is ready.' if comfy_setup.is_starting() else 'ComfyUI is unavailable. Start the backend; this job has not been submitted.'
                update_job(job['id'],'queued',error=msg)
            else:
                from . import comfy_setup
                if comfy_setup.exited_unexpectedly() is not None:
                    update_job(job['id'],'reconciling',error='ComfyUI closed unexpectedly. Restart ComfyUI to check saved progress before retrying.')
                    if snap.get('automatic') and db.project(job['project_id'])['mode']=='automatic':
                        from .autopilot import set_run_reason
                        set_run_reason(job['project_id'],'ComfyUI closed unexpectedly. Restart ComfyUI to check saved frames and continue.')
                else:
                    update_job(job['id'],'reconciling',error='ComfyUI stopped responding. Checking whether your task already saved before retrying automatically.')
        except Exception as error:
            log.exception('Job %s failed',job['id'])
            err_text=str(error)[:1800]
            if await self._maybe_auto_retry_transient(job,snap,err_text):
                return
            update_job(job['id'],'failed',error=err_text,finished=now())
            await self.failure_policy(job)

    async def _maybe_auto_retry_transient(self,job,snap,err_text):
        """Recover once automatically from transient ComfyUI memory/disconnect glitches in Autopilot."""
        if not snap.get('automatic') or job['kind'] not in ('image','video') or not job.get('scene_id'):
            return False
        project=db.project(job['project_id'])
        if project['mode']!='automatic' or int(snap.get('auto_error_retry',0))>=1:
            return False
        lowered=err_text.lower()
        transient_tokens=('out of memory','cuda','alloc','vram','timeout','timed out','connection','disconnected','reset by peer')
        if not any(tok in lowered for tok in transient_tokens):
            return False
        scene=db.scene(job['scene_id'])
        if snap.get('scene_revision_id')!=scene['revision_id']:
            return False
        try:
            async with httpx.AsyncClient(timeout=8, trust_env=False) as client:
                await client.post(settings['comfy_url']+'/free',json={'unload_models':True,'free_memory':True})
        except Exception:
            pass
        stepped = None
        oom_tokens = ('out of memory', 'cuda', 'alloc', 'vram')
        if any(tok in lowered for tok in oom_tokens) and project['settings'].get('auto_step_down_on_oom', True) and not snap.get('auto_stepped_down'):
            from .autopilot import apply_step_down_preset
            stepped = apply_step_down_preset(project['id'])
        note = 'Low GPU memory recovered with lighter preset; retrying automatically: ' if stepped else 'Transient GPU/backend error recovered cleanly; retrying automatically: '
        update_job(job['id'],'superseded',error=note+err_text[:280],finished=now())
        retry_snap=copy.deepcopy(snap)
        retry_snap['auto_error_retry']=int(snap.get('auto_error_retry',0))+1
        if stepped:
            retry_snap.update(stepped)
            retry_snap['config']={**retry_snap.get('config',{}),**stepped}
            retry_snap['auto_stepped_down']=True
        if 'seed' in retry_snap and isinstance(retry_snap['seed'],int):
            retry_snap['seed']=(retry_snap['seed']+7919)%(2**63)
        queue_snapshot(job['kind'],retry_snap,automatic=True,force=True)
        if stepped:
            for other in db.project(project['id'])['scenes']:
                if other['id']!=scene['id']:
                    supersede_pending(other['id'])
        db.event('production.auto_retry',{'project_id':project['id'],'scene_id':scene['id'],'job_id':job['id'],'kind':job['kind'],'stepped_down':stepped})
        return True

    async def failure_policy(self,job):
        snap=json.loads(job['snapshot'])
        if not snap.get('automatic'):
            if job['kind']=='plan' and snap.get('auto_continue') and db.project(job['project_id'])['mode']=='automatic':
                from .autopilot import set_run_reason
                pause(job['project_id'],True)
                set_run_reason(job['project_id'],'Autopilot scene planning failed: '+(job.get('error') or 'Check the planning model or prompt and retry.')[:350])
            return
        project=db.project(job['project_id'])
        if project['settings'].get('failure_policy','continue')=='stop':
            pause(project['id'],True)
            db.execute('UPDATE production_runs SET reason=? WHERE project_id=?',('An automatic job failed. Review it before resuming.',project['id']))
        elif job['kind']=='export':
            from .autopilot import set_run_reason
            set_run_reason(project['id'],'MP4 export failed: '+(job.get('error') or 'Review the export task in Activity.')[:350])
        elif job['kind'] in ['image','video','qa']:
            await self.on_stage_terminal(job)
            await self.maybe_partial(project['id'])
            await self.check_autopilot_settled(project['id'])
        elif job['kind'] in ['speech','music','effects']:
            await self.maybe_export(project['id'])
            await self.check_autopilot_settled(project['id'])

    async def on_stage_terminal(self,job):
        if not job.get('scene_id'):return
        from .quality import settle_stage_after_terminal
        await settle_stage_after_terminal(job)

    async def check_autopilot_settled(self,project_id):
        project=db.project(project_id)
        if project['mode']!='automatic' or not state(project_id)['auto_run']:return
        if db.one("SELECT id FROM jobs WHERE project_id=? AND (kind IN ('image','video','plan','export') OR (kind='qa' AND json_extract(snapshot,'$.automatic')=1)) AND status IN ('queued','running','submitted','reconciling','awaiting_review')",(project_id,)):
            return
        included=[s for s in project['scenes'] if not s['body'].get('disabled')]
        if not included:return
        selected=[current_video(s) for s in included]
        if all(v and v['approved'] for v in selected):
            return
        from .autopilot import set_run_reason, unresolved_scene_issues
        failed,review=unresolved_scene_issues(project_id)
        parts=[]
        if review:
            names=', '.join(item['title'] for item in review[:3])
            parts.append(f"{len(review)} scene{'s' if len(review)!=1 else ''} need{'s' if len(review)==1 else ''} your review ({names})")
        if failed:
            names=', '.join(item['title'] for item in failed[:3])
            parts.append(f"{len(failed)} scene{'s' if len(failed)!=1 else ''} failed ({names})")
        if parts:
            summary='Autopilot stopped before MP4 export: '+'; '.join(parts)+'. Fix or approve the highlighted scenes to continue.'
            set_run_reason(project_id,summary)
            db.event('production.blocked',{'project_id':project_id,'reason':summary})

    async def maybe_partial(self,project_id):
        from .exports import save_timeline,queue_export
        project=db.project(project_id);config=project['settings'];gates=config.get('gates',{})
        if config.get('failure_policy')!='partial' or not config.get('auto_export',True) or not state(project_id)['auto_run'] or project['mode']=='manual' or (project['mode']=='hybrid' and gates.get('timeline',True)):return
        if db.one("SELECT id FROM jobs WHERE project_id=? AND (kind IN ('image','video') OR (kind='qa' AND json_extract(snapshot,'$.automatic')=1)) AND status IN ('queued','running','submitted','reconciling','awaiting_review')",(project_id,)):return
        run=db.one('SELECT started FROM production_runs WHERE project_id=?',(project_id,))
        has_failed_job=bool(db.one("SELECT id FROM jobs WHERE project_id=? AND kind IN ('image','video','qa') AND status='failed' AND created>=?",(project_id,run['started'] if run else 0)))
        if not has_failed_job:
            from .autopilot import unresolved_scene_issues
            failed_scenes,review_scenes=unresolved_scene_issues(project_id)
            if not (failed_scenes or review_scenes):
                return
        clips=[]
        for scene in project['scenes']:
            asset=current_video(scene)
            if not asset or not asset['approved'] or scene['body'].get('disabled'):continue
            meta=json.loads(asset['metadata']);clips.append({'id':uid(),'scene_id':scene['id'],'asset_id':asset['id'],'trim_in':0,'trim_out':meta['duration'],'speed':1,'volume':1,'mute':False,'transition':'inherit'})
        timeline=project['timeline']
        if not clips or timeline['settings'].get('manual_edit'):return
        if [c['asset_id'] for c in timeline['clips']]!=[c['asset_id'] for c in clips] or not timeline['settings'].get('partial'):
            save_timeline(project_id,timeline['revision'],clips,timeline.get('audio',[]),{**timeline['settings'],'partial':True},automatic=True)
        queue_export(project_id,automatic=True)

    async def progress_listener(self,job):
        url=settings['comfy_url'].replace('http:','ws:')+'/ws?clientId=sceneflow-'+job['id']
        graph={}
        try:
            graph=json.loads(job['snapshot']).get('workflow_definition',{}).get('graph',{}) or {}
        except Exception:
            graph={}
        phase_names={
            'UNETLoader':'Loading model','CLIPLoader':'Loading text encoder','VAELoader':'Loading VAE','LoraLoaderModelOnly':'Loading LoRA',
            'LoadImage':'Preparing frame','KSampler':'Sampling frames','KSamplerAdvanced':'Sampling frames',
            'VAEDecode':'Decoding output','SaveImage':'Saving photo','SaveVideo':'Saving clip','SaveWEBM':'Saving clip',
        }
        try:
            # Version 15 introduced automatic proxy discovery. Studio's service URLs are loopback.
            direct = {'proxy': None} if int(websockets.__version__.split('.')[0]) >= 15 else {}
            async with websockets.connect(url, open_timeout=5, max_size=8*1024*1024, **direct) as ws:
                async for raw in ws:
                    if not isinstance(raw,str):
                        continue
                    message=json.loads(raw)
                    data=message.get('data',{})
                    if data.get('prompt_id') not in [None,job['comfy_prompt_id']]:
                        continue
                    if message.get('type')=='executing':
                        node_id=str(data.get('node') or '')
                        cls=graph.get(node_id,{}).get('class_type','') if isinstance(graph,dict) else ''
                        phase=phase_names.get(cls, 'Running stage' if cls else '')
                        if phase:
                            cur=self.active_phases.get(job['id'],{})
                            self.active_phases[job['id']]={**cur,'node':cls,'phase':phase}
                    elif message.get('type')=='progress' and data.get('max',0):
                        # Sampler progress may reset at a second stage; label it as stage progress.
                        cur=self.active_phases.get(job['id'],{})
                        self.active_phases[job['id']]={**cur,'step':int(data['value']),'max':int(data['max'])}
                        db.execute('UPDATE jobs SET progress=? WHERE id=? AND status IN (?,?)',(min(.94,max(.01,data['value']/data['max']*.9)),job['id'],'submitted','reconciling'))
                        db.event('job.progress',{'job_id':job['id'],'project_id':job['project_id'],'stage_progress':data['value']/data['max'],'phase':cur.get('phase')})
        except (OSError,websockets.WebSocketException,ValueError):
            return

    async def wait_for_job(self,client,job,entry):
        listener=asyncio.create_task(self.progress_listener(job))
        try:
            while True:
                response=await client.get(settings['comfy_url']+'/history/'+job['comfy_prompt_id'])
                response.raise_for_status()
                history=response.json()
                if job['comfy_prompt_id'] in history:
                    result=history[job['comfy_prompt_id']]
                    status=result.get('status',{})
                    if status.get('status_str')=='error':
                        if db.one('SELECT cancel_requested FROM jobs WHERE id=?',(job['id'],))['cancel_requested']:
                            update_job(job['id'],'cancelled',finished=now(),error='This Studio-owned render was cancelled.');return
                        messages=status.get('messages',[])
                        errors=[x[1].get('exception_message','Generation failed') for x in messages if x[0]=='execution_error']
                        raise ValueError('ComfyUI generation failed: '+('; '.join(errors) or 'The backend interrupted this attempt.'))
                    if status.get('completed') or result.get('outputs'):
                        assets=await collect_outputs(client,job,result,entry)
                        await self.complete(job,assets)
                        return
                elif db.one('SELECT cancel_requested FROM jobs WHERE id=?',(job['id'],))['cancel_requested']:
                    queue=(await client.get(settings['comfy_url']+'/queue')).json()
                    if job['comfy_prompt_id'] not in [item[1] for item in queue.get('queue_running',[])+queue.get('queue_pending',[])]:
                        update_job(job['id'],'cancelled',finished=now(),error='This Studio-owned prompt was removed from the backend queue.');return
                await asyncio.sleep(2)
        finally:
            self.active_phases.pop(job['id'],None)
            listener.cancel()
            try:
                await listener
            except asyncio.CancelledError:
                pass

    async def reconcile(self,job):
        try:
            async with httpx.AsyncClient(timeout=10, trust_env=False) as client:
                if not job['comfy_prompt_id']:
                    queue=(await client.get(settings['comfy_url']+'/queue')).json()
                    history=(await client.get(settings['comfy_url']+'/history',params={'max_items':300})).json()
                    candidates=list(queue.get('queue_running',[]))+list(queue.get('queue_pending',[]))+[r.get('prompt',[]) for r in history.values()]
                    found=next((item[1] for item in candidates if len(item)>3 and item[3].get('sceneflow',{}).get('job_id')==job['id']),None)
                    if not found:
                        update_job(job['id'],'needs_attention',error='No matching backend submission was found. The result is uncertain; review before explicitly retrying.',finished=now())
                        return
                    update_job(job['id'],'reconciling',comfy_prompt_id=found)
                    job['comfy_prompt_id']=found
                snap=json.loads(job['snapshot'])
                response=await client.get(settings['comfy_url']+'/history/'+job['comfy_prompt_id'])
                response.raise_for_status()
                if job['comfy_prompt_id'] not in response.json():
                    queue=(await client.get(settings['comfy_url']+'/queue')).json()
                    identifiers=[item[1] for item in queue.get('queue_running',[])+queue.get('queue_pending',[])]
                    if job['comfy_prompt_id'] not in identifiers:
                        if job.get('cancel_requested'):
                            update_job(job['id'],'cancelled',finished=now(),error='The cancelled prompt is no longer in the backend queue.');return
                        update_job(job['id'],'needs_attention',error='The original backend job is missing from queue and history. Review before creating another attempt.',finished=now())
                        return
                await self.wait_for_job(client,job,snap['workflow_definition'])
        except httpx.HTTPError:
            from . import comfy_setup
            if comfy_setup.is_starting():
                msg='ComfyUI is starting on this PC; checking saved progress automatically once it is ready.'
                if job.get('error')!=msg:
                    db.execute('UPDATE jobs SET error=? WHERE id=?',(msg,job['id']))
            elif comfy_setup.exited_unexpectedly() is not None:
                msg='ComfyUI closed unexpectedly. Restart ComfyUI to check saved progress before retrying.'
                if job.get('error')!=msg:
                    db.execute('UPDATE jobs SET error=? WHERE id=?',(msg,job['id']))
                snap=json.loads(job['snapshot'])
                if snap.get('automatic') and db.project(job['project_id'])['mode']=='automatic':
                    from .autopilot import set_run_reason
                    set_run_reason(job['project_id'],'ComfyUI closed unexpectedly. Restart ComfyUI to check saved frames and continue.')
            return
        except Exception as error:
            update_job(job['id'],'failed',error=str(error)[:1800],finished=now())
            await self.failure_policy(job)

    async def complete(self,job,assets):
        snap=json.loads(job['snapshot'])
        project=db.project(job['project_id'])
        candidate=next(a for a in assets if a['kind']==job['kind'])
        if db.one('SELECT cancel_requested FROM jobs WHERE id=?',(job['id'],))['cancel_requested']:
            update_job(job['id'],'cancelled',progress=1,finished=now(),error='The output finished during cancellation and was preserved as an unselected take.');return
        update_job(job['id'],'completed',progress=1,finished=now(),error=None)
        registry.verified(snap['workflow_id'],{'job_id':job['id'],'asset_id':candidate['id'],'metadata':json.loads(candidate['metadata'])})
        if snap.get('edit_operation'):return
        from .quality import technical_visual_check
        tech_qa=await asyncio.to_thread(technical_visual_check,candidate)
        if tech_qa:
            meta=json.loads(candidate['metadata']) if isinstance(candidate['metadata'],str) else dict(candidate['metadata'])
            meta['technical_qa']=tech_qa
            db.execute('UPDATE assets SET metadata=? WHERE id=?',(encode(meta),candidate['id']))
            candidate=db.one('SELECT * FROM assets WHERE id=?',(candidate['id'],))
            if snap.get('automatic') and project['mode']=='automatic' and not tech_qa['passed'] and int(snap.get('technical_qa_retry',0))<1:
                retry_snap=copy.deepcopy(snap)
                retry_snap['technical_qa_retry']=int(snap.get('technical_qa_retry',0))+1
                if isinstance(retry_snap.get('seed'),int):
                    retry_snap['seed']=(retry_snap['seed']+2027)%(2**63)
                queue_snapshot(job['kind'],retry_snap,automatic=True,force=True)
                db.event('qa.technical_retry',{'project_id':project['id'],'scene_id':job['scene_id'],'job_id':job['id'],'asset_id':candidate['id'],'issues':tech_qa['issues']})
                return
        mode=project['settings'].get('qa_'+job['kind']+'_mode','every')
        should_review=project['settings'].get('qa_enabled') and project['settings'].get('qa_auto',True) and mode!='off'
        if should_review and mode=='selected' and snap.get('candidate_index',0)>0 and not snap.get('quality_retry'):
            prior_qa=db.one("SELECT 1 FROM qa q JOIN assets a ON a.id=q.asset_id WHERE a.scene_id=? AND a.kind=? AND json_extract(q.body,'$.scene_revision_id')=? LIMIT 1",(job['scene_id'],job['kind'],snap.get('scene_revision_id')))
            pending_qa=db.one("SELECT 1 FROM jobs WHERE scene_id=? AND kind='qa' AND json_extract(snapshot,'$.scene_revision_id')=? AND status IN ('queued','running','submitted','reconciling') LIMIT 1",(job['scene_id'],snap.get('scene_revision_id')))
            selected_now=current_source(db.scene(job['scene_id'])) if job['kind']=='image' else current_video(db.scene(job['scene_id']))
            if not prior_qa or pending_qa or (selected_now and selected_now['approved']):
                return
        if should_review and mode=='suspicious':
            from .quality import samples
            _,technical=await asyncio.to_thread(samples,candidate)
            should_review=technical['dark_samples']>0 or technical['nearly_identical_samples']
        if should_review:
            from .quality import queue_review
            try:
                await queue_review(candidate['id'],automatic=snap.get('automatic',False))
            except Exception as error:
                metadata=json.loads(candidate['metadata']);metadata['qa_error']='Visual QA is unavailable: '+str(error)[:400]+'. Manual approval remains available.'
                db.execute('UPDATE assets SET metadata=? WHERE id=?',(encode(metadata),candidate['id']))
                db.event('qa.unavailable',{'project_id':project['id'],'asset_id':candidate['id']})
                if snap.get('automatic'):
                    if project['settings'].get('failure_policy','continue')=='stop':
                        from .autopilot import set_run_reason
                        pause(project['id'],True)
                        set_run_reason(project['id'],'Visual QA is unavailable: '+str(error)[:300])
                    await self.on_stage_terminal(job)
                    await self.check_autopilot_settled(project['id'])
            return
        await self.finalize(job,candidate)

    async def finalize(self,job,candidate,quality_accepted=False):
        snap=json.loads(job['snapshot']);project=db.project(job['project_id'])
        auto_approve=(project['mode']=='automatic' and project['settings'].get('auto_approve_'+job['kind']+'s',True)) or (project['mode']=='hybrid' and not project['settings'].get('gates',{}).get(job['kind'],True))
        # Never let an old render silently replace a newly revised/selected scene.
        scene=db.scene(job['scene_id'])
        current=snapshot_is_current(snap,scene,project,job['kind']) and (job['kind']=='image' or bool(current_source(scene)))
        already_selected=current_source(scene) if job['kind']=='image' else current_video(scene)
        if already_selected and already_selected['id']==candidate['id'] and not already_selected['approved']:
            already_selected=None
        if quality_accepted and already_selected and already_selected['approval_source']!='user' and already_selected['id']!=candidate['id']:
            if job['kind']=='image' and db.one("SELECT 1 FROM jobs WHERE scene_id=? AND kind='video' AND json_extract(snapshot,'$.source_asset_id')=? AND status IN ('queued','running','submitted','reconciling','completed') LIMIT 1",(scene['id'],already_selected['id'])):
                pass
            else:
                already_selected=None
        if current and auto_approve and not already_selected:
            select_asset(candidate['id'])
            meta=json.loads(candidate['metadata']) if isinstance(candidate['metadata'],str) else dict(candidate['metadata'])
            if any(k in meta for k in ('qa_needs_review','qa_review_reason','qa_error')):
                for k in ('qa_needs_review','qa_review_reason','qa_error'):
                    meta.pop(k,None)
                db.execute('UPDATE assets SET approved=1,approval_source=?,metadata=? WHERE id=?',('ai_reviewed' if quality_accepted else 'automatic_first_technically_valid',encode(meta),candidate['id']))
            else:
                db.execute('UPDATE assets SET approved=1,approval_source=? WHERE id=?',('ai_reviewed' if quality_accepted else 'automatic_first_technically_valid',candidate['id']))
            supersede_sibling_candidates(scene['id'],job['kind'],snap.get('scene_revision_id'),exclude_job_id=job['id'])
            if job['kind']=='image':
                for waiting in db.all("SELECT id,snapshot FROM jobs WHERE scene_id=? AND kind='video' AND status='awaiting_review'",(scene['id'],)):
                    if json.loads(waiting['snapshot']).get('source_asset_id')==candidate['id']:update_job(waiting['id'],'queued',error=None)
        if current and auto_approve and not already_selected and job['kind']=='image' and state(project['id'])['auto_run'] and project['mode']!='manual':
            try:
                existing_video=db.one("SELECT 1 FROM jobs WHERE scene_id=? AND kind='video' AND json_extract(snapshot,'$.source_asset_id')=? AND status IN ('queued','running','submitted','reconciling','completed') LIMIT 1",(scene['id'],candidate['id']))
                if not existing_video:
                    new_snap=snapshot_for(db.scene(scene['id']),project,'video',candidate)
                    qa_video_active=bool(project['settings'].get('qa_enabled') and project['settings'].get('qa_auto',True) and project['settings'].get('qa_video_mode','every')!='off')
                    auto_approve_video=(project['mode']=='automatic' and project['settings'].get('auto_approve_videos',True)) or (project['mode']=='hybrid' and not project['settings'].get('gates',{}).get('video',True))
                    for variant in video_variants(new_snap,project,limit_one=(auto_approve_video and not qa_video_active)):queue_snapshot('video',variant,automatic=True,dependencies=[job['id']])
            except Exception as error:
                log.exception('Failed to queue downstream video for scene %s',scene['id'])
                from .autopilot import set_run_reason
                pause(project['id'],True)
                set_run_reason(project['id'],'Photo finished, but Autopilot could not queue video: '+str(error)[:400])
                db.event('production.blocked',{'project_id':project['id'],'reason':str(error)[:400]})
                return
            if project['mode']=='automatic' and project['settings'].get('chain_style_reference') and not project['settings'].get('reference_asset_ids'):
                enabled=[s for s in db.project(project['id'])['scenes'] if not s['body'].get('disabled')]
                if len(enabled)>1 and enabled[0]['id']==scene['id']:
                    try:
                        produce(project['id'],'all')
                    except Exception as error:
                        log.exception('Chained look handoff failed for %s',project['id'])
                        from .autopilot import set_run_reason
                        pause(project['id'],True)
                        set_run_reason(project['id'],'Scene 1 photo finished, but Autopilot could not queue consistent scenes: '+str(error)[:400])
                        db.event('production.blocked',{'project_id':project['id'],'reason':str(error)[:400]})
                        return
        if job['kind']=='video' and auto_approve:
            try:
                await self.maybe_export(project['id'])
                await self.maybe_partial(project['id'])
                await self.check_autopilot_settled(project['id'])
            except Exception as error:
                log.exception('Export preparation failed for project %s',project['id'])
                from .autopilot import set_run_reason
                pause(project['id'],True)
                set_run_reason(project['id'],'Video finished, but export failed: '+str(error)[:400])
                db.event('production.blocked',{'project_id':project['id'],'reason':str(error)[:400]})

    async def maybe_export(self,project_id):
        project=db.project(project_id)
        if db.one("SELECT id FROM jobs WHERE project_id=? AND (kind IN ('image','video') OR (kind IN ('qa','speech','music','effects') AND json_extract(snapshot,'$.automatic')=1)) AND status IN ('queued','running','submitted','reconciling','awaiting_review')",(project_id,)):return
        gates=project['settings'].get('gates',{})
        can_export=project['mode']=='automatic' or (project['mode']=='hybrid' and not gates.get('timeline',True))
        included=[s for s in project['scenes'] if not s['body'].get('disabled')]
        selected=[current_video(s) for s in included]
        if can_export and project['settings'].get('auto_export',True) and state(project_id)['auto_run'] and included and all(v and v['approved'] for v in selected):
            from .autopilot import apply_automatic_audio_to_timeline,clear_run_reason
            from .exports import rebuild_timeline, queue_export, sync_timeline_clips
            clear_run_reason(project_id)
            timeline=project['timeline'];expected=[s['selected_video_id'] for s in included]
            manual=bool(timeline['settings'].get('manual_edit',False))
            if not timeline['clips'] or (not manual and ([c['asset_id'] for c in timeline['clips']]!=expected or timeline['settings'].get('partial'))):
                rebuild_timeline(project_id)
            elif manual and project['mode']=='automatic' and ([c['asset_id'] for c in timeline['clips']]!=expected or timeline['settings'].get('partial')):
                sync_timeline_clips(project_id)
            apply_automatic_audio_to_timeline(project_id)
            queue_export(project_id,automatic=True)

    async def reuse_completed(self,project_id):
        project=db.project(project_id)
        if project['mode']=='manual':return
        for original in project['scenes']:
            for kind in ['image','video']:
                scene=db.scene(original['id']);selected=current_source(scene) if kind=='image' else current_video(scene)
                if selected and selected['approved']:continue
                candidates=sorted((a for a in scene['assets'] if a['kind']==kind),key=lambda a:a['created'])
                if selected:candidates=sorted(candidates,key=lambda a:a['id']!=selected['id'])
                qa_active=bool(project['settings'].get('qa_enabled') and project['settings'].get('qa_auto',True) and project['settings'].get('qa_'+kind+'_mode','every')!='off')
                accepted_list=[]
                for candidate in candidates:
                    job=db.one("SELECT * FROM jobs WHERE id=? AND status='completed'",(candidate['job_id'],)) if candidate['job_id'] else None
                    if not job or not snapshot_is_current(json.loads(job['snapshot']),scene,project,kind):continue
                    if kind=='video' and (not current_source(scene) or candidate['source_asset_id']!=scene['selected_image_id']):continue
                    if qa_active:
                        reviewed=db.one('SELECT body FROM qa WHERE asset_id=? ORDER BY created DESC LIMIT 1',(candidate['id'],))
                        if not reviewed:continue
                        from .quality import consistent_review,threshold
                        result=consistent_review(json.loads(reviewed['body']),project['settings'])
                        if result['recommendation']!='accept' or result['overall_score']<threshold(project['settings']):continue
                        accepted_list.append((result['overall_score'],-(candidate['created'] or 0),job,candidate))
                    else:
                        accepted_list.append((1.0,-(candidate['created'] or 0),job,candidate))
                        break
                if accepted_list:
                    _,_,win_job,win_cand=max(accepted_list,key=lambda item:(item[0],item[1]))
                    await self.finalize(win_job,db.one('SELECT * FROM assets WHERE id=?',(win_cand['id'],)),quality_accepted=qa_active)

    async def execute_other(self,job,snapshot):
        if job['kind'] in {'transcribe','align'}:
            from .caption_engine import execute
            await execute(job,snapshot)
        elif job['kind']=='script':
            from .script_planning import execute
            await execute(job,snapshot)
        elif job['kind']=='outline':
            from .productions import execute_outline
            await execute_outline(job,snapshot)
        elif job['kind'] in ['speech','music','effects']:
            from .audio_engine import execute
            await execute(job,snapshot)
            if snapshot.get('automatic') and state(job['project_id'])['auto_run']:
                await self.maybe_export(job['project_id'])
                await self.check_autopilot_settled(job['project_id'])
        elif job['kind'] in ['plan','director']:
            from .director import execute_ai
            await execute_ai(job,snapshot)
        elif job['kind']=='qa':
            from .quality import execute
            try:
                await execute(job,snapshot)
            except httpx.HTTPError as error:
                raise ValueError('The local vision service is unavailable. This asset is preserved for manual review.') from error
        elif job['kind'] in {'export','master_export'}:
            from .exports import execute_export
            update_job(job['id'],'running',started=now())
            from .media import MediaCancelled
            try:await asyncio.to_thread(execute_export,job,snapshot)
            except MediaCancelled:
                update_job(job['id'],'cancelled',finished=now(),error='Stopped this export. Verified sections are kept for retry.');return
            update_job(job['id'],'completed',progress=1,finished=now())
        else:
            raise ValueError('This job type is not enabled in the current build.')


dispatcher=Dispatcher()
