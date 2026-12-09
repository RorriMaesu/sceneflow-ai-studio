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
        line_cols = {r[1] for r in con.execute('PRAGMA table_info(script_lines)')}
        if 'auto_timing' not in line_cols:con.execute('ALTER TABLE script_lines ADD COLUMN auto_timing INTEGER DEFAULT 1')
        if 'delivery' not in line_cols:con.execute("ALTER TABLE script_lines ADD COLUMN delivery TEXT DEFAULT ''")
        if 'line_order' not in line_cols:con.execute('ALTER TABLE script_lines ADD COLUMN line_order INTEGER DEFAULT 0')
        cast_cols = {r[1] for r in con.execute('PRAGMA table_info(cast_members)')}
        for col in ('role', 'appearance', 'personality', 'speech_style'):
            if col not in cast_cols:
                con.execute(f"ALTER TABLE cast_members ADD COLUMN {col} TEXT DEFAULT ''")


def view(project_id):
    migrate();timeline=db.project(project_id)['timeline']
    lines=db.all('SELECT * FROM script_lines WHERE project_id=? ORDER BY created',(project_id,))
    tracks={t.get('script_line_id'):t for t in timeline.get('audio',[]) if t.get('script_line_id')}
    for line in lines:
        track=tracks.get(line['id'])
        line['placed_asset_id']=track['asset_id'] if track else None
        line['placed_current']=bool(track and track['asset_id']==line['selected_asset_id'] and
                                    track.get('script_revision',line['revision'])==line['revision'])
        line['picture_review_required']=bool(track and track.get('picture_review_required'))
    return {'cast':db.all('SELECT * FROM cast_members WHERE project_id=? ORDER BY created',(cast_scope(project_id),)),
            'lines':lines,
            'takes':[{**r,'body':json.loads(r['body'])} for r in db.all('SELECT * FROM sound_takes WHERE project_id=? ORDER BY created DESC',(project_id,))]}


def add_cast(project_id,name,voice='Ryan',language='English',role='',appearance='',personality='',speech_style=''):
    from .audio_engine import VOICES,LANGUAGES
    migrate();db.project(project_id)
    if voice not in VOICES or language not in LANGUAGES:raise ValueError('Choose an available voice and language.')
    identifier=uid()
    db.execute(
        'INSERT INTO cast_members(id,project_id,name,voice,language,revision,created,role,appearance,personality,speech_style) VALUES(?,?,?,?,?,?,?,?,?,?,?)',
        (identifier,cast_scope(project_id),name,voice,language,1,now(),role or '',appearance or '',personality or '',speech_style or ''),
    )
    return db.one('SELECT * FROM cast_members WHERE id=?',(identifier,))


def update_cast(project_id,identifier,values):
    from .audio_engine import VOICES,LANGUAGES
    migrate();db.project(project_id)
    scope=cast_scope(project_id)
    row=db.one('SELECT * FROM cast_members WHERE id=? AND project_id=?',(identifier,scope))
    if not row:raise KeyError('Character not found in this production.')
    name=str(values.get('name',row['name'])).strip() or row['name']
    voice=values.get('voice',row['voice'])
    language=values.get('language',row['language'])
    if voice not in VOICES or language not in LANGUAGES:raise ValueError('Choose an available voice and language.')
    role=str(values.get('role',row.get('role') or ''))[:40]
    appearance=str(values.get('appearance',row.get('appearance') or ''))[:400]
    personality=str(values.get('personality',row.get('personality') or ''))[:300]
    speech_style=str(values.get('speech_style',row.get('speech_style') or ''))[:200]
    db.execute(
        'UPDATE cast_members SET name=?,voice=?,language=?,role=?,appearance=?,personality=?,speech_style=?,revision=revision+1 WHERE id=? AND project_id=?',
        (name,voice,language,role,appearance,personality,speech_style,identifier,scope),
    )
    return db.one('SELECT * FROM cast_members WHERE id=?',(identifier,))


def sync_cast(project_id,characters):
    """Ensure planned CharacterProfile entries exist in cast_members with distinct voices."""
    from .audio_engine import VOICES,LANGUAGES
    migrate();db.project(project_id)
    scope=cast_scope(project_id)
    existing=db.all('SELECT * FROM cast_members WHERE project_id=? ORDER BY created',(scope,))
    by_name={r['name'].casefold():r for r in existing}
    used_voices={r['voice'] for r in existing if r.get('voice') in VOICES}
    voice_order=list(VOICES.keys())
    result=[]
    for item in characters or []:
        data=item.model_dump() if hasattr(item,'model_dump') else dict(item)
        name=str(data.get('name','')).strip()
        if not name:continue
        key=name.casefold()
        if key in by_name:
            cur=by_name[key]
            updates={}
            for field in ('role','appearance','personality','speech_style'):
                if data.get(field) and not (cur.get(field) or '').strip():
                    updates[field]=data[field]
            if updates:
                cur=update_cast(project_id,cur['id'],updates)
                by_name[key]=cur
            result.append(cur)
            continue
        voice=data.get('voice')
        if voice not in VOICES or voice in used_voices:
            voice=next((v for v in voice_order if v not in used_voices), voice if voice in VOICES else voice_order[len(by_name)%len(voice_order)])
        used_voices.add(voice)
        lang=data.get('language') if data.get('language') in LANGUAGES else 'English'
        added=add_cast(project_id,name,voice=voice,language=lang,role=data.get('role',''),appearance=data.get('appearance',''),personality=data.get('personality',''),speech_style=data.get('speech_style',''))
        by_name[key]=added
        result.append(added)
    return result


def save_line(project_id,values,identifier=None,revision=None):
    migrate();db.project(project_id)
    if values.get('scene_id') and db.scene(values['scene_id'])['project_id']!=project_id:raise ValueError('Choose a scene in this production.')
    if values.get('cast_id') and not db.one('SELECT id FROM cast_members WHERE id=? AND project_id=?',(values['cast_id'],cast_scope(project_id))):raise ValueError('Choose a character in this production.')
    editing=identifier is not None
    identifier=identifier or uid()
    delivery=str(values.get('delivery') or '').strip()[:200]
    line_order=int(values.get('line_order',0) or 0)
    with db.connect(True) as con:
        previous=con.execute('SELECT * FROM script_lines WHERE id=? AND project_id=?',(identifier,project_id)).fetchone()
        if editing and not previous:raise KeyError('Script line not found in this project.')
        if revision is not None and (not previous or previous['revision']!=revision):raise Conflict('This line changed in another view. Refresh before saving.')
        next_revision=previous['revision']+1 if previous else 1
        if previous:con.execute('INSERT OR IGNORE INTO script_line_revisions VALUES(?,?,?,?)',(identifier,previous['revision'],encode(dict(previous)),now()))
        start=values.get('start')
        prev_delivery=(previous['delivery'] if previous and 'delivery' in previous.keys() else '') or ''
        same_reading=previous and previous['text']==values['text'] and previous['cast_id']==values.get('cast_id') and prev_delivery==delivery
        selected=previous['selected_asset_id'] if same_reading else None
        con.execute(
            'INSERT OR REPLACE INTO script_lines(id,project_id,scene_id,cast_id,text,start,revision,selected_asset_id,created,auto_timing,delivery,line_order) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)',
            (identifier,project_id,values.get('scene_id'),values.get('cast_id'),values['text'],start if start is not None else 0,next_revision,selected,previous['created'] if previous else now(),int(start is None),delivery,line_order),
        )
    if previous and selected:
        retime(project_id)
        sync_placed_take(project_id,identifier)
    return db.one('SELECT * FROM script_lines WHERE id=?',(identifier,))


def queue_line(project_id,identifier,automatic=False):
    from .audio_engine import pack_ready,queue_sound
    migrate()
    row=db.one('SELECT * FROM script_lines WHERE id=? AND project_id=?',(identifier,project_id))
    if not row:raise KeyError('Script line not found')
    cast=db.one('SELECT * FROM cast_members WHERE id=? AND project_id=?',(row['cast_id'],cast_scope(project_id))) if row['cast_id'] else None
    takes=db.one('SELECT COUNT(*) n FROM sound_takes WHERE line_id=?',(identifier,))['n']
    delivery=str(row.get('delivery') or '').strip()
    use_expressive=pack_ready('voices-expressive')
    pack_id='voices-expressive' if use_expressive else 'voices-small'
    inputs={'text':row['text'],'voice':cast['voice'] if cast else 'Ryan','language':cast['language'] if cast else 'English',
            'line_id':identifier,'line_revision':row['revision'],'cast_revision':cast['revision'] if cast else None,'seed':26102026+takes}
    if use_expressive and delivery:
        inputs['delivery']=delivery
    return queue_sound(project_id,pack_id,inputs,row['scene_id'],automatic=automatic)


def remember_legacy_recording(con,project_id,identifier,revision):
    row=con.execute('SELECT a.id,a.metadata FROM script_lines l JOIN assets a ON a.id=l.selected_asset_id AND a.project_id=l.project_id '
                    'WHERE l.id=? AND l.project_id=? AND l.revision=?',(identifier,project_id,revision)).fetchone()
    if not row:return
    metadata=json.loads(row['metadata'])
    if metadata.get('script_line_id'):return
    other=con.execute('SELECT id FROM script_lines WHERE project_id=? AND selected_asset_id=? AND id!=? '
                      'UNION SELECT line_id FROM sound_takes WHERE project_id=? AND asset_id=? AND line_id!=? '
                      'UNION SELECT r.id FROM script_line_revisions r JOIN script_lines l ON l.id=r.id '
                      "WHERE l.project_id=? AND json_extract(r.body,'$.selected_asset_id')=? AND r.id!=? LIMIT 1",
                      (project_id,row['id'],identifier)*3).fetchone()
    if not other:
        metadata.update(script_line_id=identifier,script_revision=revision)
        con.execute('UPDATE assets SET metadata=? WHERE id=?',(encode(metadata),row['id']))


def apply_take(job,snapshot,asset):
    migrate();inputs=snapshot['inputs'];identifier=inputs.get('line_id')
    selected=False
    with db.connect(True) as con:
        added=con.execute('INSERT OR IGNORE INTO sound_takes VALUES(?,?,?,?,?,?,?)',(job['id'],job['project_id'],identifier,inputs.get('line_revision'),asset['id'],encode(inputs),now())).rowcount
        if identifier and added:
            # Replaying a completed job cannot displace a subsequently selected take.
            remember_legacy_recording(con,job['project_id'],identifier,inputs['line_revision'])
            selected=con.execute('UPDATE script_lines SET selected_asset_id=? WHERE id=? AND project_id=? AND revision=?',
                                 (asset['id'],identifier,job['project_id'],inputs['line_revision'])).rowcount
    if selected:
        retime(job['project_id'])
        sync_placed_take(job['project_id'],identifier)


def retime(project_id):
    with db.connect(True) as con:
        cursor=0
        lines=con.execute('SELECT l.*,a.metadata FROM script_lines l LEFT JOIN assets a ON a.id=l.selected_asset_id '
                          'AND a.project_id=l.project_id WHERE l.project_id=? ORDER BY l.created',(project_id,)).fetchall()
        for line in lines:
            start=cursor if line['auto_timing'] else line['start']
            if line['auto_timing'] and start!=line['start']:
                con.execute('UPDATE script_lines SET start=? WHERE id=?',(start,line['id']))
            cursor=start+(json.loads(line['metadata'])['duration'] if line['metadata'] else 0)+.25


def cast_scope(project_id):
    from .productions import cast_scope as scope
    return scope(project_id,db)


def recording_owners(project_id,store=None):
    """Index legacy imports and generated takes without guessing from filenames."""
    store=store or db
    owners={}
    def add(asset_id,line_id,revision):
        if asset_id and line_id:
            owners.setdefault(asset_id,{}).setdefault(line_id,set()).add(revision)
    for row in store.all('SELECT id,revision,selected_asset_id FROM script_lines WHERE project_id=?',(project_id,)):
        add(row['selected_asset_id'],row['id'],row['revision'])
    for row in store.all('SELECT asset_id,line_id,line_revision FROM sound_takes WHERE project_id=?',(project_id,)):
        add(row['asset_id'],row['line_id'],row['line_revision'])
    for row in store.all('SELECT h.id,h.revision,h.body FROM script_line_revisions h JOIN script_lines l ON l.id=h.id WHERE l.project_id=?',(project_id,)):
        add(json.loads(row['body']).get('selected_asset_id'),row['id'],row['revision'])
    return owners


def annotate_recordings(project_id,assets):
    missing=[a for a in assets if a['kind']=='audio' and not a['metadata'].get('script_line_id')]
    if missing:
        migrate()
        owners=recording_owners(project_id)
        for asset in missing:
            matches=owners.get(asset['id'],{})
            if len(matches)==1:
                key,revisions=next(iter(matches.items()))
                asset['metadata'].update(script_line_id=key,script_revision=max(revisions))
    return assets


def place(project_id,asset_id,start=0):
    from .exports import save_timeline
    project=db.project(project_id)
    row=db.one("SELECT * FROM assets WHERE id=? AND project_id=? AND kind='audio'",(asset_id,project_id))
    if not row:raise ValueError('Choose a sound from this production.')
    metadata=json.loads(row['metadata']);timeline=project['timeline']
    migrate()
    owners={metadata['script_line_id']} if metadata.get('script_line_id') else set()
    owners.update(recording_owners(project_id).get(asset_id,{}))
    if owners:
        if len(owners)!=1:raise ValueError('Place this shared recording from the intended script line.')
        line=db.one('SELECT * FROM script_lines WHERE id=? AND project_id=?',(owners.pop(),project_id))
        if not line or line['selected_asset_id']!=asset_id:
            raise ValueError('Select a current recording on its script line before placing it.')
        return place_line(project_id,line['id'])
    if not timeline['clips']:raise ValueError('Add pictures or video to the edit first, then place your sound.')
    track={'id':uid(),'asset_id':asset_id,'start':start,'trim_in':0,'trim_out':metadata['duration'],'role':metadata.get('role','voiceover'),'volume':1,'fade_in':0,'fade_out':0,'mute':False,'duck':metadata.get('role')=='music'}
    return save_timeline(project_id,timeline['revision'],timeline['clips'],[*timeline.get('audio',[]),track],{**timeline['settings'],'audio_mode':'mixed'})


def queue_missing(project_id,automatic=False):
    from .audio_engine import pack_ready
    current=view(project_id)
    lines=[line for line in current['lines'] if not line['selected_asset_id']]
    if lines and not (pack_ready('voices-expressive') or pack_ready('voices-small')):raise ValueError('Finish the voice sample in Setup before making this script.')
    jobs=[]
    for line in lines:jobs.append(queue_line(project_id,line['id'],automatic)['job_id'])
    return {'jobs':jobs,'planned':len(jobs),'reason':'Preset speech is selected for saved dialogue. Each line uses its character’s saved voice; earlier takes remain available.'}


def check_dialogue_mix(tracks,media):
    for track in tracks:
        metadata=media[track['asset_id']]
        baked=(track.get('contains_dialogue_mix') or metadata.get('contains_dialogue_mix') or
               metadata.get('provenance')=='Original produced episode dialogue, music and effects.')
        if baked and not track.get('mute') and track.get('volume',1)>0:
            raise ValueError('Mute the full dialogue mix in Edit and place separate music and effects before adding individual voices.')


def verify_placed_dialogue(project_id,timeline,store=None):
    store=store or db
    active=[t for t in timeline.get('audio',[]) if not t.get('mute') and t.get('volume',1)>0]
    if not active or timeline['settings'].get('audio_mode')!='mixed':
        return
    if not store.one("SELECT 1 FROM sqlite_master WHERE type='table' AND name='script_lines'"):
        return
    media={r['id']:json.loads(r['metadata']) for r in store.all("SELECT id,metadata FROM assets WHERE project_id=? AND kind='audio'",(project_id,))}
    current={r['id']:r for r in store.all('SELECT * FROM script_lines WHERE project_id=?',(project_id,))}
    legacy=recording_owners(project_id,store) if any(t.get('role')=='voiceover' and not t.get('script_line_id') for t in active) else {}
    seen=set()
    for track in active:
        key=track.get('script_line_id') or media[track['asset_id']].get('script_line_id')
        if not key and track.get('role')=='voiceover':
            owners=legacy.get(track['asset_id'],{})
            if len(owners)==1:key=next(iter(owners))
        if not key:continue
        line=current.get(key)
        if key in seen or not line or line['selected_asset_id']!=track['asset_id'] or track.get('script_revision',line['revision'])!=line['revision']:
            raise ValueError('A placed script line has changed or appears twice. Update it in Voices, music & sound before exporting.')
        seen.add(key)
    if seen:check_dialogue_mix(active,media)


def select_recording(project_id,identifier,revision,asset_id):
    row=db.one("SELECT metadata FROM assets WHERE id=? AND project_id=? AND kind='audio'",(asset_id,project_id))
    if not row:raise ValueError('Choose a recording in this project.')
    meta=json.loads(row['metadata'])
    belongs=meta.get('script_line_id')==identifier and meta.get('script_revision')==revision
    if not belongs and revision not in recording_owners(project_id).get(asset_id,{}).get(identifier,set()):
        raise ValueError('This recording belongs to another line or wording.')
    with db.connect(True) as con:
        remember_legacy_recording(con,project_id,identifier,revision)
        changed=con.execute('UPDATE script_lines SET selected_asset_id=? WHERE id=? AND project_id=? AND revision=?',
                            (asset_id,identifier,project_id,revision))
        if changed.rowcount!=1:raise Conflict('The script line changed. Refresh the current wording.')
    retime(project_id)
    status=sync_placed_take(project_id,identifier)
    return {'selected_asset_id':asset_id,'revision':revision,'placement':status}


def sync_placed_take(project_id,identifier):
    timeline=db.project(project_id)['timeline']
    linked={t['script_line_id']:t for t in timeline.get('audio',[]) if t.get('script_line_id')}
    if identifier not in linked:return 'unplaced'
    # Move other linked automatic lines if the pickup changed their offsets. Leave unrelated drafts alone.
    keys={identifier}
    for row in db.all('SELECT * FROM script_lines WHERE project_id=? AND auto_timing=1',(project_id,)):
        track=linked.get(row['id'])
        if track and row['selected_asset_id']==track['asset_id'] and abs(track.get('script_start',row['start'])-row['start'])>.00001:
            keys.add(row['id'])
    try:
        place_script(project_id,only=keys)
    except (Conflict,ValueError) as error:
        # A successful recording remains selectable when a concurrent edit or shorter take requires a manual trim.
        db.event('dialogue.placement_pending',{'project_id':project_id,'line_id':identifier,'reason':str(error)})
        return 'review'
    return 'updated'


def _updated_track(line,old,media):
    selected=line['selected_asset_id']
    if not selected or selected not in media:
        raise ValueError('Record or select speech for each line being placed.')
    duration=media[selected]['duration']
    track=dict(old) if old else dict(id=uid(),volume=1,fade_in=0,fade_out=0,mute=False)
    source_in=float(track.get('trim_in',0))
    source_out=duration
    start=line['start']
    if old:
        prior_duration=media[old['asset_id']]['duration']
        # Preserve time removed from the tail, and user movement relative to the original placement.
        source_out=duration-max(0,prior_duration-old.get('trim_out',prior_duration))
        if 'script_start' in old:
            start=max(0,line['start']+old.get('start',0)-old['script_start'])
        else:
            start=old.get('start',start)
        if source_in>=source_out:
            raise ValueError('The new recording is shorter than the existing trims. Reset this track’s source trims before replacing it.')
    changed=bool(old and (old['asset_id']!=selected or abs(old.get('start',0)-start)>.00001))
    track.update(asset_id=selected,script_line_id=line['id'],script_revision=line['revision'],
                 script_start=line['start'],start=start,trim_in=source_in,trim_out=source_out,role='voiceover')
    if changed:track['picture_review_required']=True
    return track,changed


def _sync_captions(con,project_id,changed):
    if not changed:return
    row=con.execute('SELECT * FROM project_captions WHERE project_id=?',(project_id,)).fetchone()
    if not row:return
    source=json.loads(row['source'])
    if not (source.get('sync_line_updates') or source.get('kind') in ('recorded_script','autopilot_script')):return
    items=json.loads(row['body'])
    linked={c.get('script_line_id') for c in items}
    replacements=[]
    for key,(line,track) in changed.items():
        if key in linked:
            start=track['start']
            speed=float(track.get('speed',1) or 1)
            replacements.append({'script_line_id':key,'start':start,'end':start+(track['trim_out']-track['trim_in'])/max(.5,speed),
                                 'text':line['text']})
    if not replacements:return
    keys={c['script_line_id'] for c in replacements}
    from .music_planning import validate_captions
    body=validate_captions([c for c in items if c.get('script_line_id') not in keys]+replacements)
    con.execute('INSERT OR IGNORE INTO caption_revisions VALUES(?,?,?,?,?)',(project_id,row['revision'],row['body'],row['source'],now()))
    con.execute('UPDATE project_captions SET revision=revision+1,body=?,updated=? WHERE project_id=?',(encode(body),now(),project_id))


def place_line(project_id,identifier):
    return place_script(project_id,identifier)


def review_picture(project_id,identifier,revision,asset_id):
    from .exports import save_timeline
    timeline=db.project(project_id)['timeline']
    def confirm(con):
        line=con.execute('SELECT revision,selected_asset_id FROM script_lines WHERE id=? AND project_id=?',
                         (identifier,project_id)).fetchone()
        if not line or (line['revision'],line['selected_asset_id'])!=(revision,asset_id):
            raise Conflict('The recording changed. Review the current take.')
    for track in timeline['audio']:
        if track.get('script_line_id')==identifier and track['asset_id']==asset_id and track.get('script_revision')==revision:
            track.pop('picture_review_required',None)
            return save_timeline(project_id,timeline['revision'],timeline['clips'],timeline['audio'],timeline['settings'],on_save=confirm)
    raise Conflict('The edit changed. Review the current placed take.')


def place_script(project_id,identifier=None,*,only=None):
    from .exports import save_timeline
    from .music_planning import migrate as migrate_captions
    migrate();migrate_captions(db);retime(project_id)
    timeline=db.project(project_id)['timeline']
    if not timeline['clips']:raise ValueError('Add pictures or video to the edit first.')
    all_lines=db.all('SELECT * FROM script_lines WHERE project_id=? ORDER BY created',(project_id,))
    lines={l['id']:l for l in all_lines if (identifier is None or l['id']==identifier) and (only is None or l['id'] in only)}
    if not lines:raise ValueError('Choose a saved script line in this project.')
    media={a['id']:json.loads(a['metadata']) for a in db.all("SELECT id,metadata FROM assets WHERE project_id=? AND kind='audio'",(project_id,))}
    check_dialogue_mix(timeline.get('audio',[]),media)
    # Older editors could place an unlinked copy of a selected voice. Recover ownership only when unambiguous.
    candidates=recording_owners(project_id)
    changed={}
    seen=set()
    tracks=[]
    for old in timeline.get('audio',[]):
        meta=media[old['asset_id']]
        key=old.get('script_line_id') or meta.get('script_line_id')
        owners=candidates.get(old['asset_id'],set())
        if not key and old.get('role')=='voiceover' and len(owners)==1:key=next(iter(owners))
        if key not in lines:
            tracks.append(old)
            continue
        if key not in seen:
            track,updated=_updated_track(lines[key],old,media)
            tracks.append(track)
            if updated:changed[key]=(lines[key],track)
            seen.add(key)
    for key,line in lines.items():
        if key not in seen:
            track,_=_updated_track(line,None,media)
            tracks.append(track)
    def confirm(con):
        current={r['id']:(r['revision'],r['selected_asset_id'],r['start']) for r in con.execute(
            'SELECT id,revision,selected_asset_id,start FROM script_lines WHERE project_id=?',(project_id,))}
        if any(current.get(k)!=(v['revision'],v['selected_asset_id'],v['start']) for k,v in lines.items()):
            raise Conflict('Dialogue changed during placement. Refresh before trying again.')
        _sync_captions(con,project_id,changed)
    if tracks==timeline.get('audio',[]) and timeline['settings'].get('audio_mode')=='mixed':return timeline
    return save_timeline(project_id,timeline['revision'],timeline['clips'],tracks,
                         {**timeline['settings'],'audio_mode':'mixed'},on_save=confirm)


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


def prepare_snapshot(value,mapping,scene_ids,asset_ids,job_ids,shared_cast_ids=()):
    if value is None:return
    if not isinstance(value,dict) or set(value)!={'cast','lines','revisions','takes'} or any(not isinstance(v,list) or len(v)>10000 for v in value.values()):raise ValueError('Unsupported bundled script data.')
    cast_ids={r['id'] for r in value['cast']} | set(shared_cast_ids);line_ids={r['id'] for r in value['lines']}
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
