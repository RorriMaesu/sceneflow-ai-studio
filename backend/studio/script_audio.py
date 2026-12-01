"""Versioned scripts and sound takes; edits never overwrite an earlier recording."""
import json
from .store import db, uid, now, encode, Conflict


def migrate(store=None):
    with (store or db).connect(True) as con:
        con.executescript('''
        CREATE TABLE IF NOT EXISTS cast_members(id TEXT PRIMARY KEY,project_id TEXT,name TEXT,voice TEXT,language TEXT,revision INTEGER,created REAL);
        CREATE TABLE IF NOT EXISTS script_lines(id TEXT PRIMARY KEY,project_id TEXT,scene_id TEXT,cast_id TEXT,text TEXT,start REAL,revision INTEGER,selected_asset_id TEXT,created REAL);
        CREATE TABLE IF NOT EXISTS script_line_revisions(id TEXT,revision INTEGER,body TEXT,created REAL,PRIMARY KEY(id,revision));
        CREATE TABLE IF NOT EXISTS sound_takes(job_id TEXT PRIMARY KEY,project_id TEXT,line_id TEXT,line_revision INTEGER,asset_id TEXT,body TEXT,created REAL);
        ''')
        if 'auto_timing' not in {r[1] for r in con.execute('PRAGMA table_info(script_lines)')}:con.execute('ALTER TABLE script_lines ADD COLUMN auto_timing INTEGER DEFAULT 1')


def view(project_id):
    migrate();db.project(project_id)
    with db.connect() as con:
        lines=timed_lines(con,project_id,storyboard_starts(con,project_id))
    return {'cast':db.all('SELECT * FROM cast_members WHERE project_id=? ORDER BY created',(cast_scope(project_id),)),
            'lines':lines,
            'takes':[{**r,'body':json.loads(r['body'])} for r in db.all('SELECT * FROM sound_takes WHERE project_id=? ORDER BY created DESC',(project_id,))]}


def add_cast(project_id,name,voice='Ryan',language='English'):
    from .audio_engine import VOICES,LANGUAGES
    migrate();db.project(project_id)
    if voice not in VOICES or language not in LANGUAGES:raise ValueError('Choose an available voice and language.')
    identifier=uid()
    db.execute('INSERT INTO cast_members VALUES(?,?,?,?,?,?,?)',(identifier,cast_scope(project_id),name,voice,language,1,now()))
    return db.one('SELECT * FROM cast_members WHERE id=?',(identifier,))


def save_line(project_id,values,identifier=None,revision=None):
    migrate();db.project(project_id)
    if values.get('scene_id') and db.scene(values['scene_id'])['project_id']!=project_id:raise ValueError('Choose a scene in this production.')
    if values.get('cast_id') and not db.one('SELECT id FROM cast_members WHERE id=? AND project_id=?',(values['cast_id'],cast_scope(project_id))):raise ValueError('Choose a character in this production.')
    identifier=identifier or uid()
    with db.connect(True) as con:
        previous=con.execute('SELECT * FROM script_lines WHERE id=? AND project_id=?',(identifier,project_id)).fetchone()
        if revision is not None and (not previous or previous['revision']!=revision):raise Conflict('This line changed in another view. Refresh before saving.')
        next_revision=previous['revision']+1 if previous else 1
        if previous:con.execute('INSERT OR IGNORE INTO script_line_revisions VALUES(?,?,?,?)',(identifier,previous['revision'],encode(dict(previous)),now()))
        start=values.get('start')
        scene_id=values.get('scene_id',previous['scene_id'] if previous else None)
        same_speech=previous and previous['cast_id']==values.get('cast_id') and previous['text']==values['text']
        selected=previous['selected_asset_id'] if same_speech else None
        con.execute('INSERT OR REPLACE INTO script_lines VALUES(?,?,?,?,?,?,?,?,?,?)',(identifier,project_id,scene_id,values.get('cast_id'),values['text'],start if start is not None else 0,next_revision,selected,previous['created'] if previous else now(),int(start is None)))
        lines=update_starts(con,project_id)
        return next(line for line in lines if line['id']==identifier)


def queue_line(project_id,identifier,automatic=False):
    from .audio_engine import queue_sound
    migrate()
    row=db.one('SELECT * FROM script_lines WHERE id=? AND project_id=?',(identifier,project_id))
    if not row:raise KeyError('Script line not found')
    cast=db.one('SELECT * FROM cast_members WHERE id=? AND project_id=?',(row['cast_id'],cast_scope(project_id))) if row['cast_id'] else None
    takes=db.one('SELECT COUNT(*) n FROM sound_takes WHERE line_id=?',(identifier,))['n']
    return queue_sound(project_id,'voices-small',{'text':row['text'],'voice':cast['voice'] if cast else 'Ryan','language':cast['language'] if cast else 'English',
                       'line_id':identifier,'line_revision':row['revision'],'cast_revision':cast['revision'] if cast else None,'seed':26102026+takes},row['scene_id'],automatic=automatic)


def apply_take(job,snapshot,asset):
    migrate();inputs=snapshot['inputs'];identifier=inputs.get('line_id')
    db.execute('INSERT OR IGNORE INTO sound_takes VALUES(?,?,?,?,?,?,?)',(job['id'],job['project_id'],identifier,inputs.get('line_revision'),asset['id'],encode(inputs),now()))
    if identifier:
        # A later script edit keeps the old take but does not select it for the new wording.
        db.execute('UPDATE script_lines SET selected_asset_id=? WHERE id=? AND project_id=? AND revision=?',(asset['id'],identifier,job['project_id'],inputs['line_revision']))
        retime(job['project_id'])


def storyboard_starts(con,project_id):
    starts={}
    cursor=0
    for row in con.execute('SELECT id,body FROM scenes WHERE project_id=? ORDER BY position,created',(project_id,)):
        body=json.loads(row['body'])
        if body.get('disabled'):continue
        starts[row['id']]=cursor
        cursor+=max(.1,float(body.get('duration') or 5))
    return starts


def timed_lines(con,project_id,anchors):
    rows=con.execute('''SELECT l.*,json_extract(a.metadata,'$.duration') take_seconds
        FROM script_lines l LEFT JOIN assets a ON a.id=l.selected_asset_id AND a.project_id=l.project_id
        WHERE l.project_id=? ORDER BY l.created,l.id''',(project_id,))
    result=[]
    shot_cursors={}
    previous_end=0
    for row in rows:
        line=dict(row)
        scene=line['scene_id']
        if line['auto_timing']:
            if scene and scene not in anchors:
                line['timing_issue']='The assigned shot is missing from this version.'
                result.append(line)
                continue
            line['start']=shot_cursors.get(scene,anchors[scene]) if scene else previous_end
        previous_end=line['start']+float(line['take_seconds'] or 0)+.25
        if scene:shot_cursors[scene]=max(shot_cursors.get(scene,anchors.get(scene,0)),previous_end)
        result.append(line)
    return result


def update_starts(con,project_id):
    lines=timed_lines(con,project_id,storyboard_starts(con,project_id))
    con.executemany('UPDATE script_lines SET start=? WHERE id=? AND start!=?',
                    [(l['start'],l['id'],l['start']) for l in lines if l['auto_timing'] and not l.get('timing_issue')])
    return lines


def retime(project_id):
    with db.connect(True) as con:
        update_starts(con,project_id)


def cast_scope(project_id):
    from .productions import cast_scope as scope
    return scope(project_id,db)


def place(project_id,asset_id,start=0):
    from .exports import save_timeline
    project=db.project(project_id)
    row=db.one("SELECT * FROM assets WHERE id=? AND project_id=? AND kind='audio'",(asset_id,project_id))
    if not row:raise ValueError('Choose a sound from this production.')
    metadata=json.loads(row['metadata']);timeline=project['timeline']
    if not timeline['clips']:raise ValueError('Add pictures or video to the edit first, then place your sound.')
    track={'id':uid(),'asset_id':asset_id,'start':start,'trim_in':0,'trim_out':metadata['duration'],'role':metadata.get('role','voiceover'),'volume':1,'fade_in':0,'fade_out':0,'mute':False,'duck':metadata.get('role')=='music','placement':'sound'}
    return save_timeline(project_id,timeline['revision'],timeline['clips'],[*timeline.get('audio',[]),track],{**timeline['settings'],'audio_mode':'mixed'})


def queue_missing(project_id,automatic=False):
    from .audio_engine import pack_ready
    current=view(project_id)
    lines=[line for line in current['lines'] if not line['selected_asset_id']]
    if lines and not pack_ready('voices-small'):raise ValueError('Finish the voice sample in Setup before making this script.')
    jobs=[]
    for line in lines:jobs.append(queue_line(project_id,line['id'],automatic)['job_id'])
    return {'jobs':jobs,'planned':len(jobs),'reason':'Preset speech is selected for saved dialogue. Each line uses its character’s saved voice; earlier takes remain available.'}


def place_script(project_id,identifier=None,revision=None,asset_id=None):
    from .exports import save_timeline
    from .timeline_clock import scene_starts
    migrate();timeline=db.project(project_id)['timeline']
    if not timeline['clips']:raise ValueError('Add pictures or video to the edit first.')
    anchors=scene_starts(timeline)
    with db.connect() as con:
        lines=timed_lines(con,project_id,anchors)
    expected=[(l['id'],l['revision'],l['selected_asset_id']) for l in lines]
    if identifier:
        lines=[l for l in lines if l['id']==identifier]
        if not lines or lines[0]['revision']!=revision or lines[0]['selected_asset_id']!=asset_id:
            raise Conflict('The script line or selected recording changed. Review it before placing speech.')
    if not lines or any(not l['selected_asset_id'] or not l['take_seconds'] for l in lines):
        raise ValueError('Create speech for each line before placing it in the edit.')
    tracks=list(timeline.get('audio',[]))
    for line in lines:
        if line.get('timing_issue'):raise ValueError('The assigned shot for “'+line['text'][:65]+'” is missing from the saved edit. Add the shot, choose another shot or set a sequence start time.')
        existing=next((t for t in tracks if t.get('script_line_id')==line['id']),None)
        # Older individual placements only recorded their take, exact time and default mix.
        def legacy_match(t):
            return (not t.get('placement') and not t.get('script_line_id') and t.get('role')=='voiceover'
                    and t['asset_id']==line['selected_asset_id'] and t['start']==line['start']
                    and not t.get('trim_in') and t.get('trim_out')==line['take_seconds'] and t.get('volume',1)==1
                    and not any(t.get(k) for k in ('fade_in','fade_out','mute','duck')))
        legacy=[t for t in tracks if legacy_match(t)]
        if not existing:
            existing=next(iter(legacy),None)
        for duplicate in legacy:
            if duplicate is not existing:tracks.remove(duplicate)
        track={**existing} if existing else {'id':uid(),'role':'voiceover','volume':1,'fade_in':0,'fade_out':0,'mute':False}
        if track.get('asset_id')!=line['selected_asset_id']:
            track.update(trim_in=0,trim_out=line['take_seconds'])
        track.update(asset_id=line['selected_asset_id'],start=line['start'],script_line_id=line['id'])
        if line['auto_timing'] and line['scene_id']:
            track['script_anchor']={'scene_id':line['scene_id'],'offset':line['start']-anchors[line['scene_id']],'last_start':line['start']}
        else:track.pop('script_anchor',None)
        if existing:tracks[tracks.index(existing)]=track
        else:tracks.append(track)
    if tracks==timeline['audio'] and timeline['settings'].get('audio_mode')=='mixed':return timeline
    return save_timeline(project_id,timeline['revision'],timeline['clips'],tracks,{**timeline['settings'],'audio_mode':'mixed'},expected_script=expected)


def bundle_snapshot(con,project_id):
    if not con.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='script_lines'").fetchone():return None
    scope=project_id
    if con.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='production_sequences'").fetchone():
        member=con.execute('SELECT p.root_project_id FROM production_sequences s JOIN production_episodes e ON e.id=s.episode_id JOIN productions p ON p.id=e.production_id WHERE s.project_id=?',(project_id,)).fetchone()
        if member:scope=member[0]
    return {'cast':[dict(r) for r in con.execute('SELECT * FROM cast_members WHERE project_id=?',(scope,))],
            'lines':[dict(r) for r in con.execute('SELECT * FROM script_lines WHERE project_id=?',(project_id,))],
            'revisions':[dict(r) for r in con.execute('SELECT * FROM script_line_revisions WHERE id IN (SELECT id FROM script_lines WHERE project_id=?)',(project_id,))],
            'takes':[dict(r) for r in con.execute('SELECT * FROM sound_takes WHERE project_id=?',(project_id,))]}


def prepare_snapshot(value,mapping,scene_ids,asset_ids,job_ids):
    if value is None:return
    if not isinstance(value,dict) or set(value)!={'cast','lines','revisions','takes'} or any(not isinstance(v,list) or len(v)>10000 for v in value.values()):raise ValueError('Unsupported bundled script data.')
    cast_ids={r['id'] for r in value['cast']};line_ids={r['id'] for r in value['lines']}
    for identifier in [r['id'] for r in value['cast']+value['lines']]:
        if identifier in mapping:raise ValueError('Duplicate bundled script identifier.')
        mapping[identifier]=uid()
    for row in value['lines']:
        if row.get('cast_id') and row['cast_id'] not in cast_ids or row.get('scene_id') and row['scene_id'] not in scene_ids or row.get('selected_asset_id') and row['selected_asset_id'] not in asset_ids:raise ValueError('Bundled script references another production.')
        if not isinstance(row['text'],str) or len(row['text'])>600:raise ValueError('Unsupported bundled script line.')
    for row in value['takes']:
        if row['job_id'] not in job_ids or row['asset_id'] not in asset_ids or row.get('line_id') and row['line_id'] not in line_ids:raise ValueError('Bundled sound history references missing media or jobs.')
    for row in value['revisions']:
        if row['id'] not in line_ids:raise ValueError('Bundled script history has no matching line.')


def restore_snapshot(con,value,mapping,project_id,insert,remap):
    if value is None:return
    for key,table in [('cast','cast_members'),('lines','script_lines'),('revisions','script_line_revisions'),('takes','sound_takes')]:
        for old in value[key]:
            row=remap(old,mapping)
            if 'project_id' in row:row['project_id']=project_id
            if 'body' in row:row['body']=encode(remap(json.loads(row['body']),mapping))
            insert(table,row)
