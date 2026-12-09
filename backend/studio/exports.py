import json
import math
import re
from pathlib import Path

from .config import ROOT
from .media import add_asset, asset_path, executable, probe, run_tool
from .store import Conflict, db, encode, now, uid


def rebuild_timeline(project_id,partial=False,preview=False):
    project=db.project(project_id)
    clips=[]
    for scene in project['scenes']:
        if scene['body'].get('disabled'):
            continue
        if not scene['selected_video_id']:
            if partial:
                continue
            raise ValueError('Select a valid video take for every included scene before building the timeline.')
        asset=db.one('SELECT * FROM assets WHERE id=? AND scene_id=? AND kind=?',(scene['selected_video_id'],scene['id'],'video'))
        if not asset:
            raise ValueError('A selected take no longer belongs to its scene.')
        metadata=json.loads(asset['metadata'])
        scene_trans=scene['body'].get('transition')
        clip_trans=scene_trans if scene_trans in ('fade','fade_black','dissolve') else 'inherit'
        clips.append({'id':uid(),'scene_id':scene['id'],'asset_id':asset['id'],'trim_in':0,'trim_out':metadata['duration'],'speed':1,'volume':1,'mute':False,'transition':clip_trans})
        if not metadata.get('audio_streams') and asset['job_id']:
            audio=db.one("SELECT id FROM assets WHERE job_id=? AND scene_id=? AND kind='audio' ORDER BY created LIMIT 1",(asset['job_id'],scene['id']))
            if audio:clips[-1]['audio_asset_id']=audio['id']
    timeline=project['timeline']
    settings = {**timeline['settings'], 'partial':len(clips)<sum(not s['body'].get('disabled') for s in project['scenes'])}
    if preview:
        if not clips:
            raise ValueError('Choose a scene video before rebuilding your cut.')
        return {**timeline, 'clips': clips, 'settings': settings}
    return save_timeline(project_id,timeline['revision'],clips,timeline.get('audio',[]),settings,automatic=True)


def save_timeline(project_id,revision,clips,audio,settings,automatic=False,on_save=None,keep_manual_edit=False):
    if not 0 < len(clips) <= 400:
        raise ValueError('A timeline needs between one and 400 clips.')
    if len({c.get('id') for c in clips})!=len(clips) or any(not isinstance(c.get('id'),str) for c in clips):
        raise ValueError('Each timeline clip needs its own unique ID.')
    for clip in clips:
        asset=db.one('SELECT * FROM assets WHERE id=? AND project_id=? AND kind IN (?,?)',(clip.get('asset_id'),project_id,'video','image'))
        if not asset or asset['scene_id']!=clip.get('scene_id'):
            raise ValueError('A timeline clip must reference media from its own scene and project.')
        metadata=json.loads(asset['metadata'])
        duration=float(metadata.get('duration',clip.get('duration',5)))
        start=float(clip.get('trim_in',0));end=float(clip.get('trim_out',duration));speed=float(clip.get('speed',1))
        if not all(math.isfinite(v) for v in [start,end,speed]) or not 0<=start<end<=min(duration+.1,3600) or not .25<=speed<=4:
            raise ValueError('Clip trims or playback speed are outside the source duration.')
        if clip.get('transition','inherit') not in ['inherit','cut','fade','fade_black','dissolve'] or not math.isfinite(float(clip.get('volume',1))) or not 0<=float(clip.get('volume',1))<=4:
            raise ValueError('Invalid clip transition or volume.')
        if clip.get('audio_asset_id') and not db.one("SELECT id FROM assets WHERE id=? AND project_id=? AND scene_id=? AND kind='audio' AND job_id=?",(clip['audio_asset_id'],project_id,clip['scene_id'],asset['job_id'])):
            raise ValueError('A generated audio sidecar must share the clip’s exact scene and job.')
    if len(audio)>600:
        raise ValueError('Use at most 600 audio tracks per sequence. Split longer scripts into more sequences.')
    for track in audio:
        asset=db.one('SELECT * FROM assets WHERE id=? AND project_id=? AND kind=?',(track.get('asset_id'),project_id,'audio'))
        if not asset:
            raise ValueError('An audio track must belong to this project.')
        duration=json.loads(asset['metadata'])['duration']
        track.setdefault('trim_out',duration)
        start=float(track.get('trim_in',0));end=float(track['trim_out']);aspeed=float(track.get('speed',1))
        numbers=[start,end,float(track.get('start',0)),float(track.get('volume',1)),float(track.get('fade_in',0)),float(track.get('fade_out',0)),aspeed]
        if not all(math.isfinite(v) for v in numbers) or not 0<=start<end<=duration+.1 or not 0<=numbers[2]<=36000 or not 0<=numbers[3]<=4 or not 0<=min(numbers[4:6])<=max(numbers[4:6])<=3600 or not .5<=aspeed<=1.5 or track.get('role','music') not in ['music','voiceover','effects']:
            raise ValueError('Audio trim, placement, volume, fade, speed or role is invalid.')
    width=int(settings.get('width',1920));height=int(settings.get('height',1080));fps=int(settings.get('fps',30))
    if not 64<=width<=3840 or not 64<=height<=2160 or width%2 or height%2 or not 1<=fps<=60:
        raise ValueError('Choose an even export size up to 3840×2160 and a frame rate from 1 to 60.')
    if settings.get('fit','pad') not in ['pad','crop'] or settings.get('audio_mode','silent') not in ['silent','preserve','mixed']:
        raise ValueError('Invalid export fitting or audio policy.')
    if not 1<=int(settings.get('repeats',1))<=20:
        raise ValueError('Use between one and twenty loop repetitions.')
    for field in ('audio_language','subtitle_language'):
        if not re.fullmatch(r'[a-z]{3}', str(settings.get(field,'und'))):
            raise ValueError('Use a three-letter ISO 639-2 language code, or und for unspecified.')
    title=settings.get('export_title','')
    if not isinstance(title,str) or len(title)>256 or any(ord(c)<32 for c in title):
        raise ValueError('Use a movie title of up to 256 printable characters.')
    if not isinstance(settings.get('subtitle_default',False),bool):
        raise ValueError('Choose whether subtitles start enabled.')
    if not isinstance(settings.get('preserve_mix_timing',False),bool):
        raise ValueError('Choose whether to preserve mix levels and timing.')
    if settings.get('loop','none') not in ['none','continuous','fade_black','crossfade'] or settings.get('transition','cut') not in ['cut','fade','fade_black','dissolve'] or settings.get('codec','h264') not in ['h264','h265'] or not 0<=int(settings.get('crf',18))<=40 or not .05<=float(settings.get('transition_duration',.35))<=2:
        raise ValueError('Export codec, quality, transition, or loop setting is invalid.')
    body={'clips':clips,'audio':audio,'settings':settings}
    with db.connect(True) as con:
        row=con.execute('SELECT revision FROM timelines WHERE project_id=?',(project_id,)).fetchone()
        if not row or row['revision']!=revision:
            raise Conflict('The timeline changed in another view. Refresh before saving.')
        if on_save:
            on_save(con)
        con.execute('CREATE TABLE IF NOT EXISTS timeline_revisions(project_id TEXT,revision INTEGER,body TEXT,created REAL,PRIMARY KEY(project_id,revision))')
        previous=con.execute('SELECT body FROM timelines WHERE project_id=?',(project_id,)).fetchone()
        old=json.loads(previous['body'])
        if keep_manual_edit:
            body['settings']={**settings,'manual_edit':bool(old['settings'].get('manual_edit',False))}
        else:
            body['settings']={**settings,'manual_edit':False if automatic else bool(old['settings'].get('manual_edit') or old['clips']!=clips)}
        con.execute('INSERT OR IGNORE INTO timeline_revisions VALUES(?,?,?,?)',(project_id,revision,previous['body'],now()))
        con.execute('INSERT INTO timeline_revisions VALUES(?,?,?,?)',(project_id,revision+1,encode(body),now()))
        con.execute('UPDATE timelines SET revision=revision+1,body=?,updated=? WHERE project_id=?',(encode(body),now(),project_id))
    db.event('timeline.updated',{'project_id':project_id,'revision':revision+1})
    return {**body,'revision':revision+1}


def sync_timeline_clips(project_id):
    """Replace stale scene video takes inside a manually customized timeline without discarding user edits."""
    project=db.project(project_id)
    timeline=project['timeline']
    scenes_by_id={s['id']:s for s in project['scenes'] if not s['body'].get('disabled') and s['selected_video_id']}
    updated=[]
    seen_scenes=set()
    changed=False
    for clip in timeline.get('clips',[]):
        scene=scenes_by_id.get(clip.get('scene_id'))
        if not scene:
            updated.append(clip)
            continue
        seen_scenes.add(scene['id'])
        target_id=scene['selected_video_id']
        if clip.get('asset_id')!=target_id:
            asset=db.one("SELECT * FROM assets WHERE id=? AND scene_id=? AND kind='video'",(target_id,scene['id']))
            if asset:
                meta=json.loads(asset['metadata'])
                new_dur=float(meta.get('duration',3))
                old_span=float(clip.get('trim_out',new_dur))-float(clip.get('trim_in',0))
                next_clip={**clip,'asset_id':asset['id'],'trim_in':0,'trim_out':min(new_dur,max(0.1,old_span))}
                if not meta.get('audio_streams') and asset['job_id']:
                    sidecar=db.one("SELECT id FROM assets WHERE job_id=? AND scene_id=? AND kind='audio' ORDER BY created LIMIT 1",(asset['job_id'],scene['id']))
                    if sidecar:next_clip['audio_asset_id']=sidecar['id']
                    else:next_clip.pop('audio_asset_id',None)
                else:
                    next_clip.pop('audio_asset_id',None)
                updated.append(next_clip)
                changed=True
                continue
        updated.append(clip)
    for scene in project['scenes']:
        if scene['id'] in scenes_by_id and scene['id'] not in seen_scenes:
            asset=db.one("SELECT * FROM assets WHERE id=? AND scene_id=? AND kind='video'",(scene['selected_video_id'],scene['id']))
            if asset:
                meta=json.loads(asset['metadata'])
                trans=scene['body'].get('transition')
                updated.append({'id':uid(),'scene_id':scene['id'],'asset_id':asset['id'],'trim_in':0,'trim_out':meta['duration'],'speed':1,'volume':1,'mute':False,'transition':trans if trans in ('fade','fade_black','dissolve') else 'inherit'})
                changed=True
    if not changed:
        return timeline
    return save_timeline(project_id,timeline['revision'],updated,timeline.get('audio',[]),{**timeline['settings'],'partial':False},keep_manual_edit=True)


def saved_export_edit(project_id, store, *, include_media=False):
    """Read the cut and its included captions from one SQLite snapshot."""
    if not store.one("SELECT 1 FROM sqlite_master WHERE type='table' AND name='project_captions'"):
        from .music_planning import migrate
        migrate(store)
    media_columns = ', t.body AS timeline, c.body AS captions' if include_media else ''
    row = store.one(f'''
        SELECT p.title, t.revision AS timeline_revision,
               CASE WHEN json_extract(c.source,'$.include_mp4') AND json_array_length(c.body)>0
                    THEN c.revision ELSE 0 END AS caption_revision {media_columns}
          FROM projects p LEFT JOIN timelines t ON t.project_id=p.id
                          LEFT JOIN project_captions c ON c.project_id=p.id
         WHERE p.id=?''', (project_id,))
    if not row:
        raise KeyError('Project not found')
    if include_media:
        row['timeline'] = ({**json.loads(row['timeline']), 'revision': row['timeline_revision']}
                           if row['timeline'] else None)
        row['captions'] = json.loads(row['captions']) if row['caption_revision'] else []
    return row


def matches_saved_edit(metadata, timeline_revision, caption_revision):
    return (metadata.get('timeline_revision') == timeline_revision
            and metadata.get('caption_revision', 0) == caption_revision)


def queue_export(project_id,automatic=False,preview=False):
    from .production import queue_snapshot
    edit=saved_export_edit(project_id,db,include_media=True)
    timeline=edit['timeline']
    if not timeline or not timeline['clips']:
        raise ValueError('Build and save a timeline before exporting.')
    from .script_audio import verify_placed_dialogue
    verify_placed_dialogue(project_id,timeline,db)
    frozen={'project_id':project_id,'scene_id':None,'title':edit['title'],'timeline':timeline,'timeline_revision':timeline['revision']}
    if edit['caption_revision']:
        frozen.update(captions=edit['captions'],caption_revision=edit['caption_revision'])
    if preview:
        config=timeline['settings'];factor=min(1,640/max(config['width'],config['height']))
        timeline['settings']={**config,'width':max(64,int(config['width']*factor/2)*2),'height':max(64,int(config['height']*factor/2)*2),'fps':min(24,config['fps']),'codec':'h264','crf':28}
        frozen.update(title='Editing preview · '+edit['title'],is_editing_preview=True)
    for clip in timeline['clips']+timeline.get('audio',[]):
        path=asset_path(clip['asset_id'])
        asset=db.one('SELECT sha256,project_id FROM assets WHERE id=?',(clip['asset_id'],))
        if asset['project_id']!=project_id:
            raise ValueError('Export assets must belong to this project.')
        clip['source_sha256']=asset['sha256']
        if clip.get('audio_asset_id'):
            audio=db.one("SELECT sha256 FROM assets WHERE id=? AND project_id=? AND kind='audio'",(clip['audio_asset_id'],project_id))
            if not audio:raise ValueError('The generated audio sidecar is missing.')
            clip['audio_source_sha256']=audio['sha256']
    return queue_snapshot('export',frozen,automatic=automatic)


def execute_export(job,snapshot):
    from .editing_export import execute
    return execute(job,snapshot)

