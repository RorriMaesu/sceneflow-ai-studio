"""Reviewed episode timing and resumable actions using the regular project queue."""
import asyncio
import hashlib
import json
import math
import threading

import httpx
from fastapi import APIRouter, Depends
from pydantic import BaseModel, ConfigDict, Field

from . import director, master_export, media, production, productions
from .security import require_session
from .store import Conflict, db, encode, now, uid

router = APIRouter(prefix='/api')
path = '/productions/{production_id}/episodes/{episode_id}/workflow'
operation_lock = threading.RLock()
ACTIVE = {'queued', 'running', 'submitted', 'reconciling'}
DEFAULT_TARGET = 1200
DEFAULT_SEQUENCE = 120


class Strict(BaseModel):
    model_config = ConfigDict(extra='forbid')


class Timing(Strict):
    target_seconds: int = Field(default=DEFAULT_TARGET, ge=5, le=14400)
    sequence_seconds: int = Field(default=DEFAULT_SEQUENCE, ge=5, le=200)


class Create(Timing):
    request_id: str = Field(min_length=1, max_length=128)
    title: str = Field(min_length=1, max_length=160)
    premise: str = Field(default='', max_length=4000)
    style: str = Field(default='', max_length=3000)
    production_id: str | None = None
    season: int = Field(default=1, ge=1, le=100)


class Beat(Strict):
    title: str = Field(min_length=1, max_length=160)
    beat: str = Field(max_length=2000)


class Outline(Strict):
    beats: list[Beat] = Field(min_length=1, max_length=500)


class Plan(Timing):
    revision: int = Field(ge=0)
    plan_revision: int | None = Field(default=None, ge=0)
    beats: list[Beat] | None = Field(default=None, max_length=500)
    style: str | None = Field(default=None, max_length=3000)


class Revision(Strict):
    revision: int = Field(ge=0)


class Propose(Revision):
    model: str = Field(min_length=1, max_length=200)


class Advance(Revision):
    project_id: str
    action: str = Field(pattern='^(plan_shots|approve_shots|produce|export)$')
    model: str | None = Field(default=None, max_length=200)
    shot_signature: str | None = None


def migrate():
    if db.one("SELECT name FROM sqlite_master WHERE type='table' AND name='episode_plan_versions'"):
        return
    productions.migrate(db)
    with db.connect(True) as con:
        con.executescript('''
            CREATE TABLE IF NOT EXISTS episode_workflows(
                episode_id TEXT PRIMARY KEY, revision INTEGER NOT NULL, target_seconds INTEGER NOT NULL,
                sequence_seconds INTEGER NOT NULL, style TEXT NOT NULL, slots TEXT NOT NULL,
                approved INTEGER NOT NULL, paused INTEGER NOT NULL);
            CREATE TABLE IF NOT EXISTS episode_creation_requests(
                request_id TEXT PRIMARY KEY, signature TEXT NOT NULL, production_id TEXT NOT NULL, episode_id TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS episode_shot_approvals(project_id TEXT PRIMARY KEY, signature TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS episode_beat_proposals(
                id TEXT PRIMARY KEY, episode_id TEXT NOT NULL, revision INTEGER NOT NULL, job_id TEXT UNIQUE, beats TEXT NOT NULL);
            CREATE INDEX IF NOT EXISTS episode_proposals_revision ON episode_beat_proposals(episode_id,revision);
            CREATE TABLE IF NOT EXISTS episode_plan_versions(episode_id TEXT PRIMARY KEY, revision INTEGER NOT NULL);
            INSERT OR IGNORE INTO episode_plan_versions SELECT episode_id, revision FROM episode_workflows;
        ''')


def digest(value):
    return hashlib.sha256(encode(value).encode()).hexdigest()


def beat_story(project_id):
    from .story_memory import read_context
    with db.connect() as con:
        memory=read_context(con,project_id)
    return {key:memory[key] for key in ('facts','cast','previous','episode','canon')}


def slots_for(target, length, existing, old=(), beats=None):
    count = max(math.ceil(target/length), len(existing))
    if count > min(500, target):
        raise ValueError('Use up to 500 sequences, with at least one second per sequence.')
    if beats is not None and len(beats) != count:
        raise ValueError(f'Review exactly {count} beats for these timing settings.')
    seconds, extra = divmod(target, count)
    slots = []
    for index in range(count):
        prior = old[index] if index < len(old) else {}
        title = (existing[index]['title'] if index < len(existing) else f'Sequence {index+1}')
        story = beats[index].model_dump() if beats is not None else {
            'title':prior.get('title',title), 'beat':prior.get('beat','')}
        duration = seconds + int(index < extra)
        slots.append({**story, 'position':index+1, 'target_seconds':duration,
                      'planned_shots':min(40, math.ceil(duration/4))})
    return slots


def episode_info(production_id, episode_id):
    episode = db.one('SELECT * FROM production_episodes WHERE id=? AND production_id=?',(episode_id,production_id))
    if not episode:
        raise KeyError('Episode not found in this production')
    existing = db.all('SELECT * FROM production_sequences WHERE episode_id=? ORDER BY position',(episode_id,))
    return episode,existing


def plan_row(episode_id):
    return db.one('SELECT * FROM episode_workflows WHERE episode_id=?',(episode_id,))


def require_revision(row, revision):
    if (row['revision'] if row else 0) != revision:
        raise Conflict('This episode plan changed. Refresh before continuing.')


def write_plan(con, episode_id, revision, target, length, style, slots, paused=False):
    con.execute('INSERT OR REPLACE INTO episode_workflows VALUES(?,?,?,?,?,?,0,?)',
                (episode_id,revision,target,length,style,encode(slots),int(paused)))
    con.execute('INSERT OR REPLACE INTO episode_plan_versions VALUES(?,?)',(episode_id,revision))


def create(body):
    migrate()
    if not body.title.strip():
        raise ValueError('Give this episode a title.')
    # Season one predates this field. Keep old request signatures replayable.
    signature = digest(body.model_dump(exclude={'request_id','season'} if body.season==1 else {'request_id'}))
    slots = slots_for(body.target_seconds,body.sequence_seconds,[])
    with db.connect(True) as con:
        old = con.execute('SELECT * FROM episode_creation_requests WHERE request_id=?',(body.request_id,)).fetchone()
        if old:
            if old['signature'] != signature:
                raise Conflict('This request already created a different episode.')
            return {'production_id':old['production_id'],'episode_id':old['episode_id']}
        if body.production_id:
            parent = con.execute('SELECT * FROM productions WHERE id=?',(body.production_id,)).fetchone()
            if not parent:
                raise KeyError('Production not found')
        else:
            root = db.insert_project(con, body.title, body.premise, 'manual',
                                     {'production_root':True,'production_purpose':'series','auto_export':False})
            con.execute('UPDATE projects SET archived=1 WHERE id=?',(root,))
            parent = {'id':uid(),'title':body.title,'root_project_id':root}
            con.execute('INSERT INTO productions VALUES(?,?,?,?,?,?,?,?,?)',
                        (parent['id'],body.title,'series',body.premise,'',1,root,now(),now()))
        number = con.execute('SELECT COALESCE(MAX(number),0)+1 FROM production_episodes WHERE production_id=? AND season=?',
                             (parent['id'],body.season)).fetchone()[0]
        if number>10000:
            raise ValueError('This season already has 10,000 episodes. Choose another season.')
        episode_id = productions._episode(con,parent,body.season,number,body.title,body.premise)
        write_plan(con,episode_id,1,body.target_seconds,body.sequence_seconds,body.style,slots)
        con.execute('UPDATE productions SET revision=revision+1,updated=? WHERE id=?',(now(),parent['id']))
        con.execute('INSERT INTO episode_creation_requests VALUES(?,?,?,?)',(body.request_id,signature,parent['id'],episode_id))
    return {'production_id':parent['id'],'episode_id':episode_id}


def save_plan(production_id,episode_id,body):
    migrate()
    with db.connect(True) as con:
        _,existing = episode_info(production_id,episode_id)
        row = plan_row(episode_id)
        if body.plan_revision is None:
            require_revision(row,body.revision)
        else:
            version=con.execute('SELECT revision FROM episode_plan_versions WHERE episode_id=?',(episode_id,)).fetchone()
            if (version['revision'] if version else 0)!=body.plan_revision:
                raise Conflict('The saved beats changed. Review the new version before saving your draft.')
        slots = slots_for(body.target_seconds,body.sequence_seconds,existing,json.loads(row['slots']) if row else [],body.beats)
        style = body.style if body.style is not None else (row['style'] if row else '')
        write_plan(con,episode_id,(row['revision'] if row else 0)+1,body.target_seconds,body.sequence_seconds,style,slots,bool(row and row['paused']))
    return status(production_id,episode_id)


def approve(production_id,episode_id,revision):
    migrate()
    episode_info(production_id,episode_id)
    row = plan_row(episode_id)
    if row and row['approved'] and revision in (row['revision'],row['revision']-1):
        return status(production_id,episode_id)
    with db.connect(True) as con:
        episode,existing = episode_info(production_id,episode_id)
        row = plan_row(episode_id)
        require_revision(row,revision)
        if not row:
            slots=slots_for(DEFAULT_TARGET,DEFAULT_SEQUENCE,existing)
            write_plan(con,episode_id,0,DEFAULT_TARGET,DEFAULT_SEQUENCE,'',slots)
            row=con.execute('SELECT * FROM episode_workflows WHERE episode_id=?',(episode_id,)).fetchone()
        if row['paused']:
            raise Conflict('Resume the episode before approving its plan.')
        slots = json.loads(row['slots'])
        if len(existing)>len(slots):
            raise Conflict('Sequences were added. Review an updated allocation.')
        parent = con.execute('SELECT * FROM productions WHERE id=?',(production_id,)).fetchone()
        for slot in slots[len(existing):]:
            child = productions._project(con,parent,f"{parent['title']} · {episode['title']} · {slot['title']}",slot['beat'] or episode['summary'])
            con.execute('INSERT INTO production_sequences VALUES(?,?,?,?,?)',(uid(),episode_id,child,slot['position'],slot['title']))
        children=con.execute('SELECT id,project_id,title FROM production_sequences WHERE episode_id=? ORDER BY position',(episode_id,)).fetchall()
        for slot,child in zip(slots,children):
            timing={**slot,'episode_title':episode['title'],'style':row['style']}
            existing_project=con.execute('SELECT title,settings FROM projects WHERE id=?',(child['project_id'],)).fetchone()
            config=json.loads(existing_project['settings'])
            project_title=existing_project['title']
            if child['title']!=slot['title']:
                con.execute('UPDATE production_sequences SET title=? WHERE id=?',(slot['title'],child['id']))
                if project_title==f"{parent['title']} · {episode['title']} · {child['title']}":
                    project_title=f"{parent['title']} · {episode['title']} · {slot['title']}"
            if config.get('episode_timing')!=timing or project_title!=existing_project['title']:
                config['episode_timing']=timing
                con.execute('UPDATE projects SET settings=?,title=?,revision=revision+1,updated=? WHERE id=?',
                            (encode(config),project_title,now(),child['project_id']))
        con.execute('UPDATE episode_workflows SET approved=1,revision=revision+1 WHERE episode_id=?',(episode_id,))
        con.execute('UPDATE productions SET revision=revision+1,updated=? WHERE id=?',(now(),production_id))
    return status(production_id,episode_id)


def sequence_project(project_id):
    """Polling needs candidates and cut references, not source paths or full render manifests."""
    row=db.one('SELECT id,revision,settings FROM projects WHERE id=?',(project_id,))
    row['settings']=json.loads(row['settings'])
    timeline=db.one('SELECT revision,body FROM timelines WHERE project_id=?',(project_id,))
    row['timeline']={**json.loads(timeline['body']),'revision':timeline['revision']}
    row['scenes']=db.all('SELECT * FROM scenes WHERE project_id=? ORDER BY position,created',(project_id,))
    grouped={}
    for asset in db.all("""SELECT id,scene_id,kind,source_asset_id,approved,
                                  json_extract(metadata,'$.role') role,json_extract(metadata,'$.provenance') provenance,
                                  json_extract(metadata,'$.scene_revision_id') scene_revision_id FROM assets
                           WHERE project_id=? AND scene_id IS NOT NULL AND kind IN ('image','video')""",(project_id,)):
        asset['metadata']={key:asset.pop(key) for key in ('role','provenance','scene_revision_id')}
        grouped.setdefault(asset['scene_id'],[]).append(asset)
    for scene in row['scenes']:
        scene['body']=json.loads(scene['body'])
        scene['assets']=grouped.get(scene['id'],[])
    return row


def output_available(asset):
    if not asset or not asset.get('path'):
        return False
    try:
        file=media.managed_path(asset['path'])
        return file.is_file() and file.stat().st_size>0
    except (OSError, ValueError):
        return False


def sequence_state(project,slot,approved,*,shot_detail=False):
    from . import story_memory
    scenes = [s for s in project['scenes'] if not s['body'].get('disabled')]
    with db.connect() as con:
        con.execute('BEGIN')
        memory=story_memory.context_signature(con,project['id'])
        shot_revisions=[]
        if story_memory.exists(con,'story_shots'):
            shot_revisions=[tuple(s) for s in con.execute("""SELECT b.scene_id,b.revision FROM story_shots b JOIN scenes s
                              ON s.id=b.scene_id WHERE s.project_id=? ORDER BY b.scene_id""",(project['id'],))]
    render_fields=('episode_timing','image_workflow','video_workflow','visual_rules','reference_asset_ids',
                   'width','height','image_steps','fps')
    signature = digest([slot,[(s['id'],s['revision_id']) for s in scenes],memory,shot_revisions,
                        {k:project['settings'].get(k) for k in render_fields}])
    if shot_detail:
        with db.connect() as con:
            source_review=story_memory.first_stale_shot(con,project['id'])
        return {'shot_signature':signature,'source_review':source_review,'shots':[
            {'id':s['id'],'title':s['title'],'summary':s['body'].get('summary',''),
             'image_prompt':s['body'].get('image_prompt',''),'video_prompt':s['body'].get('video_prompt',''),
             'duration':s['body'].get('duration',3)} for s in scenes]}
    accepted = db.one('SELECT signature FROM episode_shot_approvals WHERE project_id=?',(project['id'],))
    has_approval = bool(accepted and accepted['signature']==signature)
    complete = master_export.current_export(project)
    if not output_available(complete):
        complete=None
    source = complete['metadata'] if complete else {}
    result = {**slot,'project_id':project['id'],'shot_count':len(scenes),'shot_signature':signature,
              'approved_shots':0,'approved_shot_seconds':0,'shot_plan_approved':has_approval,'actual_seconds':source.get('duration'),
              'asset_id':complete['id'] if complete else None,'job_id':None,'scene_id':None,'page':None}
    timeline=project['timeline']
    in_cut={(clip.get('scene_id'),clip['asset_id']) for clip in timeline['clips']}
    result['changed_scene_ids']=[s['id'] for s in scenes if in_cut and s['selected_video_id']
                                 and (s['id'],s['selected_video_id']) not in in_cut]
    need_images,need_videos,reviews = [],[],[]
    for scene in scenes:
        chosen = production.current_video(scene) if scene['selected_video_id'] else None
        if chosen and chosen['approved']:
            result['approved_shots']+=1
            result['approved_shot_seconds']+=float(json.loads(chosen['metadata']).get('duration') or 0)
            continue
        photo = production.current_source(scene) if scene['selected_image_id'] else None
        def candidate(a,kind):
            return (a['kind']==kind and a['metadata'].get('role')!='edit_mask' and
                    (a['metadata'].get('provenance')=='user_import' or
                     (a['metadata'].get('scene_revision_id')==scene['revision_id'] and
                      (kind=='image' or a['source_asset_id']==scene['selected_image_id']))))
        if chosen or any(candidate(a,'video') for a in scene['assets']):
            reviews.append((scene['id'],'Video Studio'))
        elif photo and photo['approved']:
            need_videos.append(scene['id'])
        elif photo or any(candidate(a,'image') for a in scene['assets']):
            reviews.append((scene['id'],'Image Studio'))
        else:
            need_images.append(scene['id'])
    job_query="""SELECT id,kind,status FROM jobs WHERE project_id=? AND kind IN ('plan','image','video','qa','export')"""
    inflight=db.one(job_query+" AND status IN ('queued','running','submitted','reconciling') ORDER BY created DESC LIMIT 1",(project['id'],))
    latest=db.one(job_query+" ORDER BY created DESC LIMIT 1",(project['id'],))
    proposal = None
    if db.one("SELECT name FROM sqlite_master WHERE type='table' AND name='proposals'"):
        proposal=db.one("""SELECT id,project_id,scene_revisions FROM proposals WHERE project_id=? AND kind='plan' AND status='pending'
                           AND base_revision=? ORDER BY created DESC LIMIT 1""",(project['id'],project['revision']))
        if proposal:
            with db.connect() as con:
                if (story_memory.proposal_stale(con,proposal) or
                    json.loads(proposal['scene_revisions'])!={s['id']:s['revision'] for s in project['scenes']}):
                    proposal=None
    def step(stage,action,**values):
        return {**result,'stage':stage,'next_action':action,**values}
    if not approved: return step('Timing plan awaiting approval',None)
    if inflight: return step('Work queued or running','activity',job_id=inflight['id'])
    if complete: return step('Finished sequence file available','download')
    if timeline['clips'] and not timeline['settings'].get('partial'):
        if latest and latest['kind']=='export' and latest['status'] in {'failed','needs_attention'}:
            return step('Review the last export','activity',job_id=latest['id'])
        return step('Export the saved sequence cut','export')
    if shot_revisions:
        with db.connect() as con:
            con.execute('BEGIN')
            changed_source=story_memory.first_stale_shot(con,project['id'])
        if changed_source:
            return step('Review changed story sources','review_sources',scene_id=changed_source['scene_id'],source_review=changed_source)
    if latest and latest['status'] in {'failed','needs_attention','awaiting_review'} and not complete and not reviews:
        return step('Review the last task','activity',job_id=latest['id'])
    if proposal: return step('Review proposed shots','review_shots',proposal_id=proposal['id'],page='AI Director')
    if not scenes: return step('Ready to plan shots','plan_shots')
    if not has_approval: return step('Review saved shot and camera plan','approve_shots')
    if reviews: return step('Choose a take','review_takes',scene_id=reviews[0][0],page=reviews[0][1])
    if need_images or need_videos:
        stage = 'Create missing starting photos' if need_images else 'Animate approved photos'
        return step(stage,'produce',scope='missing_stills' if need_images else 'missing_videos',
                    scene_ids=need_images or need_videos)
    return step('Review and save the sequence cut','edit',page='Timeline')


def status(production_id,episode_id):
    from .episode_estimate import estimate
    migrate()
    episode,existing = episode_info(production_id,episode_id)
    row = plan_row(episode_id)
    if row:
        target,length,slots = row['target_seconds'],row['sequence_seconds'],json.loads(row['slots'])
    else:
        target,length = DEFAULT_TARGET,DEFAULT_SEQUENCE
        slots = slots_for(target,length,existing)
    approved = bool(row and row['approved'] and len(slots)==len(existing))
    paused = bool(row and row['paused'])
    sequence_rows = []
    for i,slot in enumerate(slots):
        if i<len(existing):
            seq=sequence_state(sequence_project(existing[i]['project_id']),slot,approved)
        else:
            seq={**slot,'project_id':None,'shot_count':0,'approved_shots':0,'approved_shot_seconds':0,'actual_seconds':None,
                 'stage':'Planned sequence','next_action':None,'job_id':None,'asset_id':None}
        sequence_rows.append(seq)
    finished = [s for s in sequence_rows if s['asset_id']]
    remaining_shots=sum(max(0,max(s['planned_shots'],s['shot_count'])-s['approved_shots']) for s in sequence_rows if not s['asset_id'])
    actual = sum(s['actual_seconds'] or 0 for s in finished)
    ready = approved and bool(finished) and len(finished)==len(sequence_rows)
    parent = db.one('SELECT root_project_id,canon FROM productions WHERE id=?',(production_id,))
    master = None
    master_job = None
    if ready:
        asset_ids = [s['asset_id'] for s in sequence_rows]
        params=(parent['root_project_id'],encode(asset_ids))
        master_row=db.one("""SELECT id,path FROM assets WHERE project_id=? AND kind='export' AND
                             (SELECT json_group_array(json_extract(value,'$.asset_id')) FROM json_each(assets.metadata,'$.master_sequences'))=?
                             ORDER BY created DESC LIMIT 1""",params)
        if output_available(master_row):
            master=master_row['id']
        master_job=db.one("""SELECT id,status,error FROM jobs WHERE project_id=? AND kind='master_export' AND
                             (SELECT json_group_array(json_extract(value,'$.asset_id')) FROM json_each(jobs.snapshot,'$.master_sequences'))=?
                             ORDER BY created DESC LIMIT 1""",params)
    rev = row['revision'] if row else 0
    beat_signature=digest([episode['revision'],episode['summary'],beat_story(existing[0]['project_id']) if existing else parent['canon'],
                           row['style'] if row else '',slots])
    beat = db.one("""SELECT p.id,p.beats FROM episode_beat_proposals p JOIN jobs j ON p.job_id=j.id
                     WHERE p.episode_id=? AND json_extract(j.snapshot,'$.beat_signature')=? ORDER BY p.rowid DESC LIMIT 1""",
                  (episode_id,beat_signature))
    job = db.one("""SELECT id,status,error FROM jobs WHERE project_id=? AND kind='outline'
                    AND json_extract(snapshot,'$.episode_beats')=? AND json_extract(snapshot,'$.beat_signature')=?
                    ORDER BY created DESC LIMIT 1""",(parent['root_project_id'],episode_id,beat_signature))
    version=db.one('SELECT revision FROM episode_plan_versions WHERE episode_id=?',(episode_id,))
    return {'production_id':production_id,'episode_id':episode_id,'revision':rev,'plan_revision':version['revision'] if version else 0,
            'season':episode['season'],'number':episode['number'],'title':episode['title'],'premise':episode['summary'],
            'style':row['style'] if row else '', 'target_seconds':target,'sequence_seconds':length,'approved':approved,'paused':paused,
            'sequences':sequence_rows,'actual_seconds':actual,'duration_delta_seconds':actual-target,'ready':ready,
            'generation_estimate':estimate(db,episode_id,remaining_shots),
            'master_asset_id':master,'master_job':master_job,'beat_signature':beat_signature,'beat_proposal':{'id':beat['id'],'beats':json.loads(beat['beats'])} if beat else None,'beat_job':job}


def advance(production_id,episode_id,body):
    with operation_lock:
        state=status(production_id,episode_id)
        require_revision(plan_row(episode_id),body.revision)
        if state['paused'] or not state['approved']:
            raise Conflict('Approve and resume this episode before requesting work.')
        seq=next((s for s in state['sequences'] if s['project_id']==body.project_id),None)
        if not seq:
            raise ValueError('Choose a sequence in the reviewed episode.')
        if seq['next_action']=='review_sources' and body.action in {'produce','approve_shots'}:
            raise Conflict('Review the changed story source for '+seq['source_review']['shot']+' before approving or creating shots.')
        if body.action=='approve_shots' and body.shot_signature!=seq.get('shot_signature'):
            raise Conflict('The shot plan changed. Review the current camera and motion directions.')
        if body.action!=seq['next_action']:
            # A repeated request can arrive after the first request already advanced the stage.
            return state
        project=db.project(body.project_id)
        if body.action=='approve_shots':
            db.execute('INSERT OR REPLACE INTO episode_shot_approvals VALUES(?,?)',(body.project_id,seq['shot_signature']))
        elif body.action=='plan_shots':
            if not body.model or not body.model.strip():
                raise ValueError('Choose a local planning model first.')
            creative=director.context(project)
            creative['episode_timing']={'episode_title':state['title'],'episode_premise':state['premise'],'style':state['style'],
                                        'target_seconds':seq['target_seconds'],'beat':seq['beat'],'sequence_title':seq['title'],
                                        'sequence_number':seq['position'],'sequence_count':len(state['sequences'])}
            last=db.one("SELECT id FROM jobs WHERE project_id=? AND kind='plan' ORDER BY created DESC LIMIT 1",(body.project_id,))
            production.queue_snapshot('plan',{'project_id':body.project_id,'scene_id':None,'context':creative,'previous_plan_job':last['id'] if last else None,
                'base_revision':project['revision'],'scene_revisions':{s['id']:s['revision'] for s in project['scenes']},
                'model':body.model,'scene_count':seq['planned_shots'],'auto_apply':False,'auto_continue':False,'manual_override':True},
                priority=40)
        elif body.action=='produce':
            production.produce(body.project_id,seq['scope'],scene_ids=seq['scene_ids'])
        elif body.action=='export':
            from .exports import queue_export
            queue_export(body.project_id,expected_revision=project['timeline']['revision'],replace_missing=True)
        return status(production_id,episode_id)


def assemble(production_id,episode_id,revision):
    with operation_lock:
        state=status(production_id,episode_id)
        require_revision(plan_row(episode_id),revision)
        if state['paused'] or not state['ready']:
            raise Conflict('Resume the episode and save a current finished file for each planned sequence before assembly.')
        existing=state['master_job']
        if state['master_asset_id'] or existing and existing['status'] not in {'completed','cancelled','superseded'}:
            return state
        parent=db.one('SELECT revision FROM productions WHERE id=?',(production_id,))
        master_export.queue(production_id,parent['revision'],[episode_id])
        return status(production_id,episode_id)


def job_held(store,job,snapshot):
    """The dispatcher lets an active job finish and holds new work for this episode."""
    if not store.one("SELECT name FROM sqlite_master WHERE type='table' AND name='episode_workflows'"):
        return False
    if snapshot.get('episode_beats'):
        return bool(store.one('SELECT episode_id FROM episode_workflows WHERE episode_id=? AND paused=1',
                              (snapshot['episode_beats'],)))
    projects = [p['project_id'] for p in snapshot.get('master_sequences',[])] if job['kind']=='master_export' else [job['project_id']]
    return bool(store.one("""SELECT 1 FROM production_sequences s JOIN episode_workflows w ON w.episode_id=s.episode_id
                             WHERE w.paused=1 AND s.project_id IN (SELECT value FROM json_each(?)) LIMIT 1""",(encode(projects),)))


def set_pause(production_id,episode_id,revision,paused):
    migrate()
    _,existing=episode_info(production_id,episode_id)
    with db.connect(True) as con:
        row=con.execute('SELECT * FROM episode_workflows WHERE episode_id=?',(episode_id,)).fetchone()
        if not row:
            require_revision(row,revision)
            write_plan(con,episode_id,0,DEFAULT_TARGET,DEFAULT_SEQUENCE,'',slots_for(DEFAULT_TARGET,DEFAULT_SEQUENCE,existing))
            row=con.execute('SELECT * FROM episode_workflows WHERE episode_id=?',(episode_id,)).fetchone()
        if row['revision']!=revision and not (row['revision']==revision+1 and bool(row['paused'])==paused):
            raise Conflict('The workflow changed. Refresh the episode.')
        if bool(row['paused'])!=paused:
            con.execute('UPDATE episode_workflows SET paused=?,revision=revision+1 WHERE episode_id=?',(int(paused),episode_id))
    return status(production_id,episode_id)


def propose_beats(production_id,episode_id,body):
    with operation_lock:
        state=status(production_id,episode_id)
        require_revision(plan_row(episode_id),body.revision)
        if state['paused']:
            raise Conflict('Resume the episode before requesting a beat proposal.')
        if state['beat_proposal'] or (state['beat_job'] and state['beat_job']['status'] in ACTIVE):
            return state
        parent=db.one('SELECT root_project_id,canon FROM productions WHERE id=?',(production_id,))
        slots=[{k:s[k] for k in ('position','target_seconds','title','beat')} for s in state['sequences']]
        production.queue_snapshot('outline',{'project_id':parent['root_project_id'],'scene_id':None,'model':body.model,
            'production_id':production_id,'episode_beats':episode_id,'workflow_revision':body.revision,'beat_signature':state['beat_signature'],
            'title':state['title'],'premise':state['premise'],'style':state['style'],'canon':parent['canon'],
            'story_context':beat_story(state['sequences'][0]['project_id']),'slots':slots,'manual_override':True},priority=35)
        return status(production_id,episode_id)


async def execute_beats(job,snapshot):
    migrate()
    parent=db.one('SELECT root_project_id FROM productions WHERE id=?',(snapshot['production_id'],))
    if not parent or parent['root_project_id']!=job['project_id']:
        raise ValueError('This planning job does not belong to the production.')
    episode_info(snapshot['production_id'],snapshot['episode_beats'])
    prompt=('Write consecutive, specific story beats for the requested episode. For each supplied sequence give a short title '
            'and a beat describing what happens, what changes, and what the next sequence inherits. Respect the premise, style, '
            'approved facts and section durations. Return exactly one beat per requested slot in order.')
    beats=[]
    async with httpx.AsyncClient(timeout=30) as client:
        if reason:=await director.prepare_gpu(client,snapshot['model']):
            production.update_job(job['id'],'queued',error=reason)
            return
        production.update_job(job['id'],'running',started=now(),error=None)
        try:
            for start in range(0,len(snapshot['slots']),8):
                batch=snapshot['slots'][start:start+8]
                inputs={k:snapshot[k] for k in ('title','premise','style','canon','story_context') if k in snapshot}
                inputs.update(total_sequences=len(snapshot['slots']),requested=batch,preceding_beats=beats[-3:])
                draft=await director.structured(client,snapshot['model'],
                    [{'role':'system','content':prompt},{'role':'user','content':encode(inputs)}],Outline)
                if len(draft.beats)!=len(batch) or any(not b.title.strip() or not b.beat.strip() for b in draft.beats):
                    raise ValueError('The model returned an incomplete beat outline. No sequence changes were applied.')
                beats.extend(b.model_dump() for b in draft.beats)
                db.execute('UPDATE jobs SET progress=? WHERE id=?',(len(beats)/len(snapshot['slots'])*.9,job['id']))
            db.execute('INSERT OR IGNORE INTO episode_beat_proposals VALUES(?,?,?,?,?)',
                       (uid(),snapshot['episode_beats'],snapshot['workflow_revision'],job['id'],encode(beats)))
        finally:
            await director.unload(client,snapshot['model'])
    production.update_job(job['id'],'completed',progress=1,finished=now())


@router.post('/episode-workflows')
def create_workflow(body:Create,session=Depends(require_session)):
    return create(body)


@router.get('/episode-workflows/requests/{request_id}')
def creation_receipt(request_id:str,session=Depends(require_session)):
    migrate()
    receipt=db.one("""SELECT r.production_id,r.episode_id,e.title,e.season,e.number FROM episode_creation_requests r
                      JOIN production_episodes e ON e.id=r.episode_id WHERE r.request_id=?""",(request_id,))
    return {'created':bool(receipt),**(receipt or {})}


@router.get(path)
def read_workflow(production_id:str,episode_id:str,session=Depends(require_session)):
    return status(production_id,episode_id)


@router.get(path+'/sequences/{project_id}/shots')
def review_shots(production_id:str,episode_id:str,project_id:str,session=Depends(require_session)):
    migrate()
    _,existing=episode_info(production_id,episode_id)
    row=plan_row(episode_id)
    if not row: raise ValueError('Save the episode plan first.')
    position=next((i for i,s in enumerate(existing) if s['project_id']==project_id),None)
    slots=json.loads(row['slots'])
    if position is None or position>=len(slots): raise KeyError('Sequence not found in this episode plan')
    return sequence_state(sequence_project(project_id),slots[position],bool(row['approved']),shot_detail=True)


@router.post(path+'/plan')
def review_plan(production_id:str,episode_id:str,body:Plan,session=Depends(require_session)):
    with operation_lock:
        return save_plan(production_id,episode_id,body)


@router.post(path+'/approve')
def approve_plan(production_id:str,episode_id:str,body:Revision,session=Depends(require_session)):
    with operation_lock:
        return approve(production_id,episode_id,body.revision)


@router.post(path+'/advance')
async def advance_workflow(production_id:str,episode_id:str,body:Advance,session=Depends(require_session)):
    if body.action=='produce' and not production.registry.list():
        state=await asyncio.to_thread(status,production_id,episode_id)
        eligible=any(s['project_id']==body.project_id and s['next_action']=='produce' for s in state['sequences'])
        if eligible and state['revision']==body.revision and not state['paused']:
            try: await production.registry.discover()
            except httpx.HTTPError as error:
                raise ValueError('Start ComfyUI and check your image and video workflows in Setup before rendering.') from error
    return await asyncio.to_thread(advance,production_id,episode_id,body)


@router.post(path+'/assemble')
def assemble_workflow(production_id:str,episode_id:str,body:Revision,session=Depends(require_session)):
    return assemble(production_id,episode_id,body.revision)


@router.post(path+'/propose-beats')
def request_beats(production_id:str,episode_id:str,body:Propose,session=Depends(require_session)):
    return propose_beats(production_id,episode_id,body)


@router.post(path+'/pause')
def pause_workflow(production_id:str,episode_id:str,body:Revision,session=Depends(require_session)):
    with operation_lock:
        return set_pause(production_id,episode_id,body.revision,True)


@router.post(path+'/resume')
def resume_workflow(production_id:str,episode_id:str,body:Revision,session=Depends(require_session)):
    with operation_lock:
        return set_pause(production_id,episode_id,body.revision,False)
