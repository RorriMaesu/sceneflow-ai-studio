"""Versioned production facts and human-approved sequence handoffs."""
import hashlib
import json
from typing import Literal

from fastapi import APIRouter, Depends
from pydantic import BaseModel, ConfigDict, Field

from .security import require_session
from .store import Conflict, db, encode, now, uid


router = APIRouter(prefix='/api/projects')


def migrate(store):
    with store.connect(True) as con:
        con.executescript("""
        CREATE TABLE IF NOT EXISTS story_facts(
          id TEXT, scope TEXT, revision INTEGER, body TEXT, updated REAL, PRIMARY KEY(id,revision));
        CREATE INDEX IF NOT EXISTS story_fact_scope ON story_facts(scope,id,revision);
        CREATE TABLE IF NOT EXISTS story_handoffs(
          project_id TEXT, revision INTEGER, body TEXT, PRIMARY KEY(project_id,revision));
        CREATE TABLE IF NOT EXISTS story_shots(
          scene_id TEXT PRIMARY KEY, revision INTEGER, body TEXT);
        CREATE TABLE IF NOT EXISTS story_proposal_inputs(
          proposal_id TEXT PRIMARY KEY, scene_id TEXT, signature TEXT, sources TEXT);
        """)
        if 'sources' not in {r['name'] for r in con.execute('PRAGMA table_info(story_proposal_inputs)')}:
            con.execute('ALTER TABLE story_proposal_inputs ADD COLUMN sources TEXT')


def exists(con, table):
    return con.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)).fetchone() is not None


def membership(con, project_id):
    if not exists(con, 'production_sequences'):
        return None
    return con.execute("""
        SELECT p.root_project_id scope, p.id production_id, p.canon, e.id episode_id,
               e.season,e.number,e.title,e.summary,e.start_state,e.end_state,e.revision episode_revision,
               s.position,s.title sequence_title
        FROM production_sequences s JOIN production_episodes e ON e.id=s.episode_id
        JOIN productions p ON p.id=e.production_id WHERE s.project_id=?
    """, (project_id,)).fetchone()


def latest_facts(con, scope):
    if not exists(con, 'story_facts'):
        return []
    rows = con.execute("""
      SELECT f.* FROM story_facts f JOIN
        (SELECT id,MAX(revision) revision FROM story_facts WHERE scope=? GROUP BY id) latest
        ON latest.id=f.id AND latest.revision=f.revision ORDER BY f.updated DESC,f.id
    """, (scope,))
    return [dict(id=r['id'],revision=r['revision'], **json.loads(r['body'])) for r in rows]


def handoff(con, project_id):
    row = (con.execute("SELECT revision,body FROM story_handoffs WHERE project_id=? ORDER BY revision DESC LIMIT 1",
                       (project_id,)).fetchone() if exists(con,'story_handoffs') else None)
    return dict(revision=row['revision'], **json.loads(row['body'])) if row else {
        'revision':0,'planned':'','actual':'','scene_ids':[],'line_ids':[],'fact_ids':[],
        'take_id':None,'last_frame_id':None,'lines':[]}


def previous_handoff(con, member):
    if not member or not exists(con,'story_handoffs'):
        return None
    row = con.execute("""
        SELECT s.project_id,s.title,h.revision,h.body FROM production_sequences s
        JOIN production_episodes e ON e.id=s.episode_id
        JOIN story_handoffs h ON h.project_id=s.project_id
        WHERE e.production_id=? AND (e.season,e.number,s.position)<(?,?,?)
        AND h.revision=(SELECT MAX(revision) FROM story_handoffs WHERE project_id=s.project_id)
        AND json_extract(h.body,'$.actual') <> ''
        ORDER BY e.season DESC,e.number DESC,s.position DESC LIMIT 1
    """,(member['production_id'],member['season'],member['number'],member['position'])).fetchone()
    if row:
        return dict(project_id=row['project_id'],sequence_title=row['title'],revision=row['revision'],**json.loads(row['body']))


def shot(con, scene_id):
    if scene_id and exists(con,'story_shots'):
        row=con.execute('SELECT revision,body FROM story_shots WHERE scene_id=?',(scene_id,)).fetchone()
        if row:
            return dict(revision=row['revision'], **json.loads(row['body']))
    return {'revision':0,'fact_ids':[],'reference_ids':[]}


def read_context(con, project_id, scene_id=None, *, fact_ids=None):
    member=membership(con, project_id)
    scope=member['scope'] if member else project_id
    previous=previous_handoff(con,member)
    facts=latest_facts(con,scope)
    binding=shot(con,scene_id)
    chosen=fact_ids if fact_ids is not None else (binding['fact_ids'] if binding['revision'] else None)
    if chosen is not None:
        selected=set(chosen)
        facts=[f for f in facts if f['id'] in selected]
    elif previous:
        facts.sort(key=lambda f: f['id'] not in previous['fact_ids'])
    facts=facts[:16]
    cast=[]
    if exists(con,'cast_members'):
        cast=[dict(r) for r in con.execute('SELECT id,name,voice,language,revision FROM cast_members WHERE project_id=? ORDER BY created,id',(scope,))]
        if chosen is not None:
            selected_cast={f['cast_id'] for f in facts if f.get('cast_id')}
            cast=[c for c in cast if c['id'] in selected_cast]
    compact_facts=[{**f,'description':f['description'][:600]} for f in facts]
    prior=None
    if previous:
        prior={k:previous.get(k) for k in ('project_id','revision','actual','fact_ids','last_frame','take','scene_ids')}
        prior['lines']=previous.get('lines',[])[-6:]
    own=handoff(con,project_id)
    project=con.execute('SELECT settings FROM projects WHERE id=?',(project_id,)).fetchone()
    timing=json.loads(project['settings']).get('episode_timing') if project else None
    return {'facts':compact_facts,'cast':cast[:32],'previous':prior,
            'episode_timing':timing,
            'planned_ending':own['planned'],'actual_ending':own['actual'],
            'episode':({k:member[k] for k in ('episode_id','title','summary','episode_revision','start_state','end_state','sequence_title')} if member else None),
            'canon':member['canon'] if member else ''}


def digest(value):
    return hashlib.sha256(json.dumps(value,sort_keys=True,ensure_ascii=False).encode()).hexdigest()


def source_versions(memory):
    prior=memory.get('previous') or {}
    episode=memory.get('episode') or {}
    return {
        'facts':[{k:f[k] for k in ('id','name','revision','references')} for f in memory.get('facts',[])],
        'cast':[{k:c[k] for k in ('id','name','voice','revision')} for c in memory.get('cast',[])],
        'episode':{'id':episode['episode_id'],'revision':episode['episode_revision']} if episode else None,
        'previous':{k:prior[k] for k in ('project_id','revision','actual','lines','last_frame','take') if k in prior} if prior else None,
    }


def context_signature(con, project_id, scene_id=None, *, fact_ids=None):
    return digest(read_context(con,project_id,scene_id,fact_ids=fact_ids))


def current_render_sources(con,scene_id,project_id,snapshot):
    binding=shot(con,scene_id)
    frozen=snapshot.get('story_inputs')
    if not binding['revision']:return not frozen
    return bool(frozen and frozen.get('signature')==binding['signature'] and
                binding['signature']==context_signature(con,project_id,scene_id,fact_ids=binding['fact_ids']))


def supersede_stale_job(con,job,snapshot):
    if current_render_sources(con,job['scene_id'],job['project_id'],snapshot):return False
    con.execute("""UPDATE jobs SET status='superseded',finished=?,error=?
        WHERE id=? AND status IN ('queued','awaiting_review')""",
        (now(),'Approved story sources changed. Review this shot in Story memory before making a replacement.',job['id']))
    return True


def supersede_pending_story_jobs(con,project_id,member):
    query="""SELECT id,scene_id,project_id,snapshot FROM jobs WHERE status IN ('queued','awaiting_review')
        AND kind IN ('image','video') AND json_extract(snapshot,'$.story_inputs') IS NOT NULL"""
    if member:
        query+=''' AND project_id IN (SELECT s.project_id FROM production_sequences s
                  JOIN production_episodes e ON e.id=s.episode_id WHERE e.production_id=?)'''
        scope=member['production_id']
    else:
        query+=' AND project_id=?';scope=project_id
    for job in con.execute(query,(scope,)).fetchall():
        supersede_stale_job(con,job,json.loads(job['snapshot']))


def proposal_stale(con, proposal):
    inputs=con.execute('SELECT * FROM story_proposal_inputs WHERE proposal_id=?',(proposal['id'],)).fetchone() if exists(con,'story_proposal_inputs') else None
    if inputs:
        return inputs['signature']!=context_signature(con,proposal['project_id'],inputs['scene_id'])
    # Older jobs never froze an authoritative episode handoff or fact revision.
    # Only require a new review for those whose production uses shared story inputs.
    if membership(con,proposal['project_id']):
        return True
    return bool(latest_facts(con,proposal['project_id']) or handoff(con,proposal['project_id'])['revision'])


def outline_history(store,production_id,season):
    if season <= 1:
        return []
    with store.connect() as con:
        rows=con.execute("""SELECT id, season,number,title,summary,end_state FROM production_episodes
            WHERE production_id=? AND season<? ORDER BY season DESC,number DESC LIMIT 16""",(production_id,season))
        history=[]
        for row in rows:
            sequences=con.execute('SELECT project_id FROM production_sequences WHERE episode_id=? ORDER BY position DESC',(row['id'],))
            endings=(handoff(con,s['project_id'])['actual'] for s in sequences)
            history.append({'season':row['season'],'number':row['number'],'title':row['title'],
                            'summary':row['summary'][:400],'planned_end':row['end_state'][:300],
                            'approved_end':next((end[:500] for end in endings if end),'')})
        return list(reversed(history))


class Strict(BaseModel):
    model_config=ConfigDict(extra='forbid',str_strip_whitespace=True)


class Fact(Strict):
    id:str|None=None
    revision:int=Field(ge=0)
    kind:Literal['character','prop','location','thread']
    name:str=Field(min_length=1,max_length=120)
    description:str=Field(min_length=1,max_length=1600)
    pronunciation:str=Field(default='',max_length=180)
    cast_id:str|None=None
    reference_ids:list[str]=Field(default_factory=list,max_length=3)


class Handoff(Strict):
    revision:int=Field(ge=0)
    planned:str=Field(default='',max_length=1800)
    actual:str=Field(default='',max_length=1800)
    scene_ids:list[str]=Field(default_factory=list,max_length=12)
    line_ids:list[str]=Field(default_factory=list,max_length=12)
    fact_ids:list[str]=Field(default_factory=list,max_length=16)
    take_id:str|None=None
    last_frame_id:str|None=None


class ShotFacts(Strict):
    revision:int=Field(ge=0)
    fact_ids:list[str]=Field(default_factory=list,max_length=8)
    reviewed_signature:str|None=Field(default=None,min_length=64,max_length=64)


def image(con, identifier):
    row=con.execute("SELECT id,project_id,sha256,metadata FROM assets WHERE id=? AND kind='image'",(identifier,)).fetchone()
    if not row or json.loads(row['metadata']).get('role')=='edit_mask':
        raise ValueError('Choose an image or an approved frame.')
    return {'id':row['id'],'project_id':row['project_id'],'sha256':row['sha256']}


def allowed_images(con, project_id, facts, previous):
    references={r['id']:r for f in facts for r in f.get('references',[])}
    if previous and previous.get('last_frame'):
        r=previous['last_frame'];references[r['id']]=r
    result=[]
    for row in con.execute("SELECT id,metadata FROM assets WHERE project_id=? AND kind='image' ORDER BY created DESC",(project_id,)):
        meta=json.loads(row['metadata'])
        if meta.get('role')!='edit_mask':
            result.append({'id':row['id'],'local':True,'label':meta.get('original_name') or meta.get('title') or 'Image '+row['id'][:8]})
    present={r['id'] for r in result}
    result.extend({'id':r,'local':False,'label':'Approved production image '+r[:8]} for r in references if r not in present)
    return result


def checked(ids, allowed, label):
    if len(ids)!=len(set(ids)) or any(i not in allowed for i in ids):
        raise ValueError('Choose distinct '+label+' from this story.')


def overview(project_id):
    with db.connect() as con:
        con.execute('BEGIN')
        if not con.execute('SELECT 1 FROM projects WHERE id=?',(project_id,)).fetchone():raise KeyError('Project not found')
        member=membership(con,project_id);scope=member['scope'] if member else project_id
        facts=latest_facts(con,scope);previous=previous_handoff(con,member)
        entries={};affected=[]
        if exists(con,'story_shots'):
            query='SELECT s.id,s.project_id,s.title,b.revision,b.body FROM story_shots b JOIN scenes s ON s.id=b.scene_id'
            if member:
                query+=''' JOIN production_sequences q ON q.project_id=s.project_id JOIN production_episodes e ON e.id=q.episode_id
                    WHERE e.production_id=? AND (e.season,e.number,q.position)>=(?,?,?) ORDER BY e.season,e.number,q.position,s.position'''
                args=(member['production_id'],member['season'],member['number'],member['position'])
            else:
                query+=' WHERE s.project_id=? ORDER BY s.position';args=(project_id,)
            signatures={}
            for row in con.execute(query,args):
                body=json.loads(row['body'])
                if row['project_id']==project_id:
                    entries[row['id']]={k:body[k] for k in ('fact_ids','signature')}
                    entries[row['id']]['revision']=row['revision']
                key=(row['project_id'],tuple(sorted(body['fact_ids'])))
                if key not in signatures:
                    signatures[key]=context_signature(con,row['project_id'],fact_ids=body['fact_ids'])
                if signatures[key]!=body['signature']:
                    affected.append({'id':row['id'],'title':row['title'],'project_id':row['project_id']})
        lines=([dict(r) for r in con.execute('SELECT id,text FROM script_lines WHERE project_id=? ORDER BY created',(project_id,))] if exists(con,'script_lines') else [])
        cast=([dict(r) for r in con.execute('SELECT id,name,voice,language FROM cast_members WHERE project_id=? ORDER BY name',(scope,))] if exists(con,'cast_members') else [])
        return {'facts':facts,'previous':previous,'handoff':handoff(con,project_id),'shot_facts':entries,
                'cast':cast,'images':allowed_images(con,project_id,facts,previous),'affected':affected,'lines':lines}


@router.get('/{project_id}/story-memory')
def get_memory(project_id:str,session=Depends(require_session)):
    return overview(project_id)


def changed_facts(binding,memory):
    revisions={f['id']:f['revision'] for f in binding.get('facts',[])}
    return [f for f in memory['facts'] if revisions.get(f['id'])!=f['revision']]


def first_stale_shot(con,project_id):
    if not exists(con,'story_shots'): return None
    rows=con.execute("""SELECT s.id,s.title,json_extract(b.body,'$.signature') signature,
                         json_extract(b.body,'$.fact_ids') fact_ids,json_extract(b.body,'$.facts') facts
                         FROM story_shots b JOIN scenes s ON s.id=b.scene_id
                         WHERE s.project_id=? AND COALESCE(json_extract(s.body,'$.disabled'),0)=0
                         ORDER BY s.position,s.created""",(project_id,))
    contexts={}
    for row in rows:
        facts=tuple(sorted(json.loads(row['fact_ids'] or '[]')))
        if facts not in contexts:
            memory=read_context(con,project_id,fact_ids=facts)
            contexts[facts]=(digest(memory),memory)
        current,memory=contexts[facts]
        if row['signature']!=current:
            changes=changed_facts({'facts':json.loads(row['facts'] or '[]')},memory)
            return {'scene_id':row['id'],'shot':row['title'],'source':changes[0]['name'] if changes else 'Sequence story sources'}
    return None


def fact_description(fact):
    if not fact: return 'No recorded version'
    parts=[fact['name'],fact.get('description','')]
    if fact.get('pronunciation'): parts.append('Pronunciation: '+fact['pronunciation'])
    if fact.get('cast_id'): parts.append('Cast: '+fact['cast_id'])
    if fact.get('reference_ids'): parts.append('Reference images: '+', '.join(fact['reference_ids']))
    return '\n'.join(p for p in parts if p)


@router.get('/{project_id}/story-memory/shots/{scene_id}')
def shot_source_review(project_id:str,scene_id:str,session=Depends(require_session)):
    with db.connect() as con:
        con.execute('BEGIN')
        if not con.execute('SELECT id FROM scenes WHERE id=? AND project_id=?',(scene_id,project_id)).fetchone():
            raise KeyError('Shot not found in this sequence')
        binding=shot(con,scene_id)
        memory=read_context(con,project_id,scene_id,fact_ids=binding['fact_ids'])
        current=digest(memory)
        changes=[]
        if binding['revision'] and binding['signature']!=current:
            revisions={f['id']:f['revision'] for f in binding.get('facts',[])}
            for fact in changed_facts(binding,memory):
                before=revisions.get(fact['id'])
                rows=con.execute('SELECT revision,body FROM story_facts WHERE id=? AND revision IN (?,?)',
                                 (fact['id'],before,fact['revision']))
                versions={r['revision']:json.loads(r['body']) for r in rows}
                changes.append({'label':fact['name'],'before':fact_description(versions.get(before)),
                                'after':fact_description(versions.get(fact['revision'])),
                                'from_revision':before,'to_revision':fact['revision']})
            if not changes:
                fresh=freeze_shot(con,project_id,scene_id,binding['fact_ids'])
                changes.append({'label':'Sequence story sources','before':binding.get('prompt',''),
                                'after':fresh['prompt']})
        return {'current_signature':current,'changes':changes}


@router.post('/{project_id}/story-memory/facts')
def approve_fact(project_id:str,value:Fact,session=Depends(require_session)):
    db.project(project_id);migrate(db)
    with db.connect(True) as con:
        member=membership(con,project_id);scope=member['scope'] if member else project_id
        facts=latest_facts(con,scope)
        prior=next((f for f in facts if f['id']==value.id),None)
        if (value.id and not prior) or value.revision!=(prior['revision'] if prior else 0):
            raise Conflict('This story fact changed. Reopen its latest version.')
        if value.cast_id and (value.kind!='character' or not exists(con,'cast_members') or not con.execute('SELECT id FROM cast_members WHERE id=? AND project_id=?',(value.cast_id,scope)).fetchone()):
            raise ValueError('Select a character voice from this production.')
        checked(value.reference_ids,{i['id'] for i in allowed_images(con,project_id,facts,previous_handoff(con,member))},'reference images')
        body=value.model_dump(exclude={'id','revision'})
        body['references']=[image(con,i) for i in value.reference_ids]
        identifier=value.id or uid()
        con.execute('INSERT INTO story_facts VALUES(?,?,?,?,?)',(identifier,scope,value.revision+1,encode(body),now()))
        if member:con.execute('UPDATE productions SET revision=revision+1,updated=? WHERE id=?',(now(),member['production_id']))
        supersede_pending_story_jobs(con,project_id,member)
    db.event('story.fact.approved',{'project_id':project_id,'fact_id':identifier})
    return dict(id=identifier,revision=value.revision+1,**body)


@router.post('/{project_id}/story-memory/handoff')
def approve_handoff(project_id:str,value:Handoff,session=Depends(require_session)):
    db.project(project_id);migrate(db)
    with db.connect(True) as con:
        if handoff(con,project_id)['revision']!=value.revision:
            raise Conflict('The sequence handoff changed. Reopen the latest version.')
        member=membership(con,project_id);scope=member['scope'] if member else project_id
        checked(value.fact_ids,{f['id'] for f in latest_facts(con,scope)},'facts')
        scenes={r['id']:r for r in con.execute('SELECT id,selected_image_id,selected_video_id FROM scenes WHERE project_id=?',(project_id,))}
        checked(value.scene_ids,scenes,'shots')
        lines=({r['id']:dict(r) for r in con.execute('SELECT id,text,cast_id,revision,scene_id FROM script_lines WHERE project_id=?',(project_id,))} if exists(con,'script_lines') else {})
        checked(value.line_ids,lines,'dialogue lines')
        body=value.model_dump(exclude={'revision'})
        body['lines']=[lines[i] for i in value.line_ids]
        body['take']=None;body['last_frame']=None
        if value.take_id:
            take=con.execute("""SELECT id,sha256,scene_id FROM assets WHERE id=? AND project_id=?
                     AND approved=1 AND kind IN ('image','video')""",(value.take_id,project_id)).fetchone()
            if not take or value.take_id not in tuple(scenes.get(take['scene_id'],())):
                raise ValueError('Choose a selected, approved take from this sequence.')
            body['take']=dict(take)
        if value.last_frame_id:
            frame=image(con,value.last_frame_id)
            if frame['project_id']!=project_id:raise ValueError('Choose a frame from this sequence.')
            body['last_frame']=frame
        con.execute('INSERT INTO story_handoffs VALUES(?,?,?)',(project_id,value.revision+1,encode(body)))
        if member:con.execute('UPDATE productions SET revision=revision+1,updated=? WHERE id=?',(now(),member['production_id']))
        supersede_pending_story_jobs(con,project_id,member)
    db.event('story.handoff.approved',{'project_id':project_id})
    return dict(revision=value.revision+1,**body)


def freeze_shot(con,project_id,scene_id,fact_ids):
    if scene_id and not con.execute('SELECT 1 FROM scenes WHERE id=? AND project_id=?',(scene_id,project_id)).fetchone():
        raise ValueError('Choose a shot in this sequence.')
    memory=read_context(con,project_id,scene_id,fact_ids=fact_ids)
    checked(fact_ids,{f['id'] for f in memory['facts']},'story facts')
    cast={c['id']:c for c in memory['cast']}
    instructions=[];images=[]
    timing=memory['episode_timing'] or {}
    if timing.get('beat'):instructions.append('Episode beat: '+timing['beat'][:500])
    previous=memory.get('previous')
    if previous:
        instructions.append('Approved previous ending: '+previous['actual'][:700])
        instructions.extend('Previous dialogue: '+line['text'][:240] for line in previous['lines'][-3:])
    if memory['planned_ending']:instructions.append('Planned sequence ending: '+memory['planned_ending'][:320])
    for fact in memory['facts']:
        text=f"{fact['name']}: {fact['description'][:320]}"
        if fact.get('cast_id') in cast:
            actor=cast[fact['cast_id']]
            text+=f" (voice: {actor['voice']}; {actor['language']})"
        if fact.get('pronunciation'):text+=' (pronunciation: '+fact['pronunciation']+')'
        instructions.append(text)
        images.extend(fact['references'])
    if previous and previous.get('last_frame'):images.append(previous['last_frame'])
    unique={r['id']:r for r in images}
    return {'signature':digest(memory),'fact_ids':fact_ids,
            'facts':[{'id':f['id'],'revision':f['revision']} for f in memory['facts']],
            'cast':[{'id':c['id'],'revision':c['revision'],'voice':c['voice']} for c in memory['cast']],
            'lines':[{'id':line['id'],'revision':line['revision']} for line in (previous or {}).get('lines',[])],
            'handoff':{'project_id':previous['project_id'],'revision':previous['revision']} if previous else None,
            'prompt':'\n'.join(instructions)[:4800], 'sources':list(unique.values())[:3]}


def materialize_reference(project_id,reference):
    """Copy a hash-verified sibling image into the receiving sequence's managed media."""
    from .media import asset_path,add_asset
    current=db.one("SELECT id,project_id,sha256 FROM assets WHERE id=? AND kind='image'",(reference['id'],))
    if not current or current['sha256']!=reference['sha256'] or current['project_id']!=reference['project_id']:
        raise Conflict('An approved reference changed. Approve its current image again.')
    if current['project_id']==project_id:
        return current['id']
    existing=db.one("""SELECT id FROM assets WHERE project_id=? AND kind='image' AND sha256=?
           AND json_extract(metadata,'$.story_source')=? ORDER BY created LIMIT 1""",(project_id,current['sha256'],current['id']))
    if existing:return existing['id']
    path=asset_path(current['id'])
    with path.open('rb') as source:
        if hashlib.file_digest(source,'sha256').hexdigest()!=current['sha256']:
            raise ValueError('The approved reference file has changed.')
    local=add_asset(project_id,None,None,'image',path,extra={'role':'reference','story_source':current['id'],'title':'Approved story reference'})
    if local['sha256']!=current['sha256']:raise Conflict('The reference changed during import.')
    return local['id']


def prepare_planned_shots(store,proposal_id):
    """Prepare owned media outside the writer transaction; apply rechecks every source inside it."""
    with store.connect() as con:
        row=con.execute("SELECT * FROM proposals WHERE id=? AND kind='plan' AND status='pending'",(proposal_id,)).fetchone()
        if not row:return []
        project_id=row['project_id']
        if proposal_stale(con,row):raise Conflict('The approved story changed. Request a fresh shot plan.')
        if con.execute('SELECT revision FROM projects WHERE id=?',(project_id,)).fetchone()['revision']!=row['base_revision']:
            raise Conflict('The project changed. Request a fresh shot plan.')
        memory=read_context(con,project_id)
        scenes=json.loads(row['body']).get('scenes',[])
        if not any(memory[k] for k in ('facts','previous','planned_ending','episode_timing')) and not any(s.get('story_fact_ids') for s in scenes):
            return []
        facts=memory['facts']
        bindings=[]
        for scene in scenes:
            requested=scene.get('story_fact_ids',[])
            checked(requested,{f['id'] for f in facts},'approved facts for the planned shot')
            binding=freeze_shot(con,project_id,None,requested)
            bindings.append(binding)
    local={}
    for binding in bindings:
        for ref in binding['sources']:
            if ref['id'] not in local:local[ref['id']]=materialize_reference(project_id,ref)
        binding['reference_ids']=[local[ref['id']] for ref in binding['sources']]
    return bindings


def insert_planned_shot(con,project_id,scene_id,binding):
    if context_signature(con,project_id,scene_id,fact_ids=binding['fact_ids'])!=binding['signature']:
        raise Conflict('The approved sources changed while applying this shot plan.')
    con.execute('INSERT INTO story_shots VALUES(?,?,?)',(scene_id,1,encode(binding)))


@router.post('/{project_id}/story-memory/shots/{scene_id}')
def attach_shot(project_id:str,scene_id:str,value:ShotFacts,session=Depends(require_session)):
    migrate(db)
    with db.connect() as con:
        con.execute('BEGIN')
        attached=shot(con,scene_id)
        if value.reviewed_signature and value.reviewed_signature!=context_signature(con,project_id,scene_id,fact_ids=attached['fact_ids']):
            raise Conflict('The story changed again. Reload the source review before attaching this shot.')
        before=freeze_shot(con,project_id,scene_id,value.fact_ids)
    local=[materialize_reference(project_id,r) for r in before['sources']]
    with db.connect(True) as con:
        current=shot(con,scene_id)
        if value.reviewed_signature and current['fact_ids']!=value.fact_ids and value.reviewed_signature!=context_signature(con,project_id,scene_id,fact_ids=current['fact_ids']):
            raise Conflict('The story changed again. Reload the source review before attaching this shot.')
        if current['revision']!=value.revision or context_signature(con,project_id,scene_id,fact_ids=value.fact_ids)!=before['signature']:
            raise Conflict('The story or shot changed. Review the new version before attaching it.')
        body={**before,'reference_ids':local}
        con.execute('INSERT OR REPLACE INTO story_shots VALUES(?,?,?)',(scene_id,value.revision+1,encode(body)))
    from .production import supersede_pending
    supersede_pending(scene_id)
    db.event('story.shot.attached',{'project_id':project_id,'scene_id':scene_id})
    return dict(revision=value.revision+1,**body)


def bound_shot(scene,store,*,require_current=False):
    if not scene.get('id'):return None
    with store.connect() as con:
        data=shot(con,scene['id'])
        if require_current and data['revision'] and data['signature']!=context_signature(con,scene['project_id'],scene['id']):
            raise Conflict('Approved story sources changed for '+scene['title']+'. Review and reattach its sources in Story memory before generating a replacement.')
    return data if data['revision'] else None
