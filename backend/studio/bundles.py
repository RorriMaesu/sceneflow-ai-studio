"""Portable project and production bundles. Restored work stays paused."""
import json
import os
import re
import sqlite3
import zipfile
from datetime import datetime
from pathlib import PureWindowsPath

from . import bundle_structure as structure
from .bundle_storage import check_archive_limits, discard_routed_files, plan_media, restore_media, write_archive
from .config import ROOT
from .store import db, encode, now, uid

TABLES={'scenes':'project_id','scene_revisions':'scene_id','jobs':'project_id','assets':'project_id','chat':'project_id'}


def prepare_schema():
    from .script_audio import migrate as sound_migrate
    from .music_planning import migrate as editing_migrate
    from .productions import migrate as membership_migrate
    from .first_shot import migrate as guide_migrate
    sound_migrate(db)
    editing_migrate(db)
    membership_migrate(db)
    guide_migrate(db)


def project_manifest(con, project_id, *, collection=False, sequence=False, shared_music=False):
    row = con.execute('SELECT * FROM projects WHERE id=?', (project_id,)).fetchone()
    if not row:
        raise KeyError('Project not found')
    project = dict(row)
    manifest={'format':'sceneflow-project','version':1,'created':now(),'project':project,'tables':{}}
    for table,column in TABLES.items():
        if table=='scene_revisions':
            rows=con.execute('SELECT * FROM scene_revisions WHERE scene_id IN (SELECT id FROM scenes WHERE project_id=?)',(project_id,))
        else:rows=con.execute(f'SELECT * FROM {table} WHERE {column}=?',(project_id,))
        manifest['tables'][table]=[dict(row) for row in rows]
    timeline=con.execute('SELECT * FROM timelines WHERE project_id=?',(project_id,)).fetchone();manifest['timeline']=dict(timeline)
    from .script_audio import bundle_snapshot
    manifest['sound']=bundle_snapshot(con,project_id)
    if manifest['sound'] and any(manifest['sound'].values()):manifest['version']=2
    from .music_planning import bundle_snapshot as editing_snapshot
    manifest['editing']=editing_snapshot(con,project_id)
    if sequence:
        # Cast is shared by every sequence; only music-video sequences also share a song.
        manifest['sound']['cast'] = []
    if shared_music:
        for key in ('master', 'sections', 'source_asset'):
            manifest['editing'][key] = None
    if manifest['editing'] and any(manifest['editing'].values()):
        manifest['version']=3
        source=manifest['editing']['source_asset']
        if not collection and source and not any(a['id']==source['id'] for a in manifest['tables']['assets']):
            source={**source,'project_id':project_id,'scene_id':None,'job_id':None,'source_asset_id':None}
            manifest['tables']['assets'].append(source)
    guide = con.execute('SELECT scene_id,prompt FROM first_shot_requests WHERE project_id=?',(project_id,)).fetchone()
    if guide:
        manifest.update(version=4, guided_shot=dict(guide))
    return manifest


def create_bundle(identifier, *, production=False):
    from .storage import role_folder
    prepare_schema()
    with db.connect() as con:
        con.execute('BEGIN')
        if production:
            hierarchy = structure.production_snapshot(con, identifier)
            root = hierarchy['production']['root_project_id']
            members = [project_manifest(con, root, collection=True)]
            music_video = hierarchy['production']['purpose'] == 'music_video'
            members.extend(project_manifest(con, seq['project_id'], collection=True, sequence=True, shared_music=music_video)
                           for seq in hierarchy['sequences'])
            manifest = {'format': 'sceneflow-production', 'version': 1, 'structure': hierarchy, 'projects': members}
            title = hierarchy['production']['title']
        else:
            manifest = project_manifest(con, identifier)
            members = [manifest]
            root, title = identifier, manifest['project']['title']
    backup_id = uid()
    destination = role_folder('backups') / (backup_id + '.sceneflow.zip')
    temporary = destination.with_suffix('.part')
    try:
        write_archive(temporary, manifest, members)
        os.replace(temporary, destination)
    except BaseException:
        temporary.unlink(missing_ok=True)
        raise
    db.event('backup.created', {'project_id': root, 'backup_id': backup_id, 'title': title})
    return {'id': backup_id, 'filename': destination.name, 'bytes': destination.stat().st_size}


def remap(value,mapping):
    if isinstance(value,str):return mapping.get(value,value)
    if isinstance(value,list):return [remap(v,mapping) for v in value]
    if isinstance(value,dict):return {mapping.get(k,k):remap(v,mapping) for k,v in value.items()}
    return value


def backup_titles():
    rows = db.all("""SELECT json_extract(e.data, '$.backup_id') AS backup_id,
                            COALESCE(json_extract(e.data, '$.title'), p.title) AS title
                       FROM events e
                       LEFT JOIN projects p ON p.id = json_extract(e.data, '$.project_id')
                      WHERE e.kind = 'backup.created'""")
    return {r['backup_id']: r['title'] for r in rows if r['title']}


def download_name(title, created):
    # "SceneFlow - " keeps even a film named CON or NUL usable on Windows.
    label = re.sub(r'[<>:"/\\|?*\x00-\x1f\x7f]', ' ', title or 'Project')
    label = ' '.join(label.split())[:80].rstrip('. ') or 'Project'
    return f"SceneFlow - {label} - {datetime.fromtimestamp(created):%Y-%m-%d %H-%M}.sceneflow.zip"


def inspect_bundle(path):
    return open_bundle(path, preview=True)


def restore_bundle(path, *, expected_volumes=None):
    return open_bundle(path, preview=False, expected_volumes=expected_volumes)


def open_bundle(path, preview, expected_volumes=None):
    try:
        return _restore_bundle(path, preview, expected_volumes)
    except zipfile.BadZipFile as error:
        raise ValueError('This ZIP is damaged or incomplete. Download the backup again, or make a new backup in the original studio.') from error



def member_ids(manifest, mapping):
    if not isinstance(manifest, dict) or manifest.get('format') != 'sceneflow-project':
        raise ValueError('This ZIP belongs to a different project format. Choose a SceneFlow project backup.')
    if isinstance(manifest.get('version'), int) and manifest['version'] > 4:
        raise ValueError('This backup was made with a newer project format. Open it in a newer version of SceneFlow.')
    tables = manifest.get('tables')
    if (manifest.get('version') not in (1,2,3,4) or not isinstance(tables,dict) or set(tables)!=set(TABLES)
            or not all(isinstance(table,list) for table in tables.values())
            or not isinstance(manifest.get('project'),dict) or not isinstance(manifest.get('timeline'),dict)
            or not isinstance(manifest['timeline'].get('body'),str)
            or manifest['version']==2 and not manifest.get('sound')
            or manifest['version']==3 and not manifest.get('editing')):
        raise ValueError('This project backup is incomplete. Make a fresh backup in the studio that created it.')
    structure.register(mapping, manifest['project']['id'])
    for table in TABLES:
        for row in tables[table]:
            structure.register(mapping, row['id'])


def validate_member(manifest, mapping, shared_cast, shared_song):
    from .script_audio import prepare_snapshot
    original, tables = manifest['project'], manifest['tables']
    scene_ids={r['id'] for r in tables['scenes']};asset_ids={r['id'] for r in tables['assets']}
    asset_rows={r['id']:r for r in tables['assets']};revisions={r['id']:r for r in tables['scene_revisions']};job_ids={r['id'] for r in tables['jobs']}
    if any(r['scene_id'] not in scene_ids for r in revisions.values()):raise ValueError('Cross-project creative revision in bundle.')
    if any(r['scene_id'] and r['scene_id'] not in scene_ids for r in tables['jobs']):raise ValueError('Cross-project job in bundle.')
    def check_references(values):
        identifiers=values.get('reference_asset_ids',[])
        if not isinstance(identifiers,list) or len(identifiers)>3 or any(not isinstance(v,str) or v not in asset_rows or asset_rows[v]['kind']!='image' for v in identifiers):raise ValueError('A bundled visual reference is missing or belongs outside this project.')
        if values.get('ending_asset_id') and (values['ending_asset_id'] not in asset_rows or asset_rows[values['ending_asset_id']]['kind']!='image'):raise ValueError('A bundled ending frame is missing or not an image.')
    check_references(json.loads(original['settings']))
    for row in tables['scenes']:check_references(json.loads(row['body']))
    for row in tables['scene_revisions']:check_references(json.loads(row['body']))
    for row in tables['jobs']:
        frozen=json.loads(row['snapshot']);check_references(frozen)
        for ref in frozen.get('reference_assets',[]):
            if ref.get('id') not in asset_rows or ref.get('sha256')!=asset_rows[ref['id']]['sha256']:raise ValueError('A bundled reference hash does not match its media.')
        if frozen.get('mask_asset_id') and (frozen['mask_asset_id'] not in asset_rows or frozen.get('mask_sha256')!=asset_rows[frozen['mask_asset_id']]['sha256']):raise ValueError('A bundled correction mask is missing or changed.')
        if frozen.get('ending_asset_id') and frozen.get('ending_sha256')!=asset_rows[frozen['ending_asset_id']]['sha256']:raise ValueError('A bundled ending-frame hash does not match its image.')
    for table in ['scenes','jobs','assets','chat']:
        if any(r['project_id']!=original['id'] for r in tables[table]):raise ValueError('Cross-project rows in bundle.')
    for row in tables['assets']:
        if row['scene_id'] and row['scene_id'] not in scene_ids:raise ValueError('Invalid media ownership in bundle.')
        if row['source_asset_id'] and row['source_asset_id'] not in asset_ids:raise ValueError('Missing source asset in bundle.')
        if row['source_asset_id'] and asset_rows[row['source_asset_id']]['scene_id']!=row['scene_id']:raise ValueError('A bundled source asset belongs to another scene.')
        if row['job_id'] and row['job_id'] not in job_ids:raise ValueError('Missing bundled job provenance.')
    for row in tables['scenes']:
        if any(row.get(k) and row[k] not in asset_ids for k in ['selected_image_id','selected_video_id']):raise ValueError('Missing selected take in bundle.')
        if row['revision_id'] not in revisions or revisions[row['revision_id']]['scene_id']!=row['id']:raise ValueError('Scene revision ownership does not match.')
        for field,kind in [('selected_image_id','image'),('selected_video_id','video')]:
            if row.get(field) and (asset_rows[row[field]]['scene_id']!=row['id'] or asset_rows[row[field]]['kind']!=kind):raise ValueError('Selected take ownership does not match.')
    timeline=json.loads(manifest['timeline']['body'])
    for clip in timeline['clips']:
        if clip['asset_id'] not in asset_rows or asset_rows[clip['asset_id']]['scene_id']!=clip['scene_id']:raise ValueError('Timeline references media outside this bundled scene.')
    for track in timeline.get('audio', []):
        asset_id = track['asset_id']
        if (not shared_song or asset_id != shared_song) and (asset_id not in asset_rows or asset_rows[asset_id]['kind'] != 'audio'):
            raise ValueError('Timeline references audio outside this bundle.')
    prepare_snapshot(manifest.get('sound'), mapping, scene_ids, asset_ids, job_ids, shared_cast)
    return structure.guided_info(manifest)


def insert_row(con, table, row):
    allowed = {r[1] for r in con.execute(f'PRAGMA table_info({table})')}
    if not set(row) <= allowed:
        raise ValueError('Unsupported manifest fields.')
    columns = list(row)
    con.execute(f"INSERT INTO {table}({','.join(columns)}) VALUES({','.join('?' for _ in columns)})", tuple(row[c] for c in columns))


def insert_member(con, manifest, mapping, guide, *, root=False, collection=False, shared_song_record=None):
    from .script_audio import restore_snapshot
    from .music_planning import restore_snapshot as restore_editing
    original, tables = manifest['project'], manifest['tables']
    project = remap(original, mapping)
    project_id = project['id']
    if not collection:
        project['title'] += ' — Restored'
    mode = 'automatic' if guide and original['mode'] == 'automatic' else 'hybrid'
    project.update(mode=mode, revision=1, archived=int(root), created=now(), updated=now())
    config = remap(json.loads(project['settings']), mapping)
    config.update(paused=True, qa_enabled=False, planning_approved={})
    project['settings'] = encode(config)
    def insert(table, row):
        insert_row(con, table, row)
    insert('projects',project)
    for table in TABLES:
        for old in tables[table]:
            row=remap(old,mapping)
            for column in ['body','snapshot','dependencies','metadata']:
                if column in row:row[column]=encode(remap(json.loads(row[column]),mapping))
            if table=='jobs':
                row['request_key']='restored:'+row['id'];row['comfy_prompt_id']=None
                if row['status'] not in ['completed','failed','cancelled','superseded']:
                    row['status']='cancelled';row['error']='Restored history. Work is not resumed automatically.'
            insert(table,row)
    restore_snapshot(con,manifest.get('sound'),mapping,project_id,insert,remap)
    asset_rows = {r['id']: r for r in tables['assets']}
    if root and shared_song_record:
        asset_rows[shared_song_record['id']] = shared_song_record
    restore_editing(con,manifest.get('editing'),mapping,project_id,asset_rows,insert,remap)
    timeline = manifest['timeline']
    insert('timelines', {**timeline, 'project_id': project_id, 'body': encode(remap(json.loads(timeline['body']),mapping)), 'updated': now()})
    con.execute('INSERT OR REPLACE INTO production_state VALUES(?,1,0)', (project_id,))
    if guide:
        con.execute('INSERT INTO first_shot_requests VALUES(?,?,?,?,?)',
                    (uid(), project_id, mapping[guide['scene_id']], guide['prompt'], now()))


def _restore_bundle(path, preview, expected_volumes):
    from .media import select_asset
    prepare_schema()
    with zipfile.ZipFile(path) as archive:
        check_archive_limits(path, archive)
        entries = archive.infolist()
        names=[e.filename for e in entries]
        if len(names)!=len(set(names)):raise ValueError('Duplicate filenames in bundle.')
        for entry in entries:
            name=entry.filename
            if ':' in name or '\\' in name or name.startswith('/') or '..' in name.split('/') or PureWindowsPath(name).is_absolute() or (entry.external_attr>>16)&0o170000==0o120000:
                raise ValueError('Unsafe file entry in project bundle.')
        if 'manifest.json' not in names:
            if 'release-manifest.json' in names:
                raise ValueError('This ZIP contains the SceneFlow application. Choose a project backup created in your original studio.')
            if 'SOURCE-CHECKSUMS.json' in names:
                raise ValueError('This ZIP contains production source files. Choose the companion .sceneflow.zip project backup.')
            raise ValueError('This ZIP does not contain a SceneFlow project. Choose the original project backup ZIP without extracting or re-zipping it.')
        try:
            manifest=json.loads(archive.read('manifest.json'))
        except (UnicodeDecodeError, json.JSONDecodeError) as error:
            raise ValueError('The project index in this ZIP is damaged. Download the backup again or create a new one in the original studio.') from error
        is_production = isinstance(manifest,dict) and manifest.get('format') == 'sceneflow-production'
        if is_production and (manifest.get('version') != 1 or not isinstance(manifest.get('projects'),list)):
            raise ValueError('Unsupported production backup version or missing project list.')
        members = manifest['projects'] if is_production else [manifest]
        mapping = {}
        try:
            for member in members:
                member_ids(member, mapping)
            if is_production:
                structure.check_structure(manifest.get('structure'), members, mapping)
            root_sound = members[0].get('sound') or {}
            shared_cast = {row['id'] for row in root_sound.get('cast', [])}
            music_video = is_production and manifest['structure']['production']['purpose'] == 'music_video'
            root_song = ((members[0].get('editing') or {}).get('master') or {}).get('asset_id') if music_video else None
            shared_song_record = next((r for member in members for r in member['tables']['assets'] if r['id'] == root_song), None)
            if root_song and (not shared_song_record or shared_song_record['kind'] != 'audio'):
                raise ValueError('The shared recording is missing from the production backup.')
            guides = []
            for i, member in enumerate(members):
                guides.append(validate_member(member, mapping, shared_cast if i else set(), root_song))
        except (KeyError, TypeError, IndexError, AttributeError) as error:
            raise ValueError('Incomplete production or project index in backup.') from error
        ids = [mapping[member['project']['id']] for member in members]
        destinations = [(member['tables']['assets'], mapping, pid) for member,pid in zip(members, ids)]
        if preview:
            volumes = plan_media(archive, destinations, preview=True)
            title = manifest['structure']['production']['title'] if is_production else members[0]['project']['title']
            return {'kind': 'production' if is_production else 'project', 'title': title,
                    'project_count': len(members), 'sequence_count': len(manifest['structure']['sequences']) if is_production else 0,
                    'database_folder': str(ROOT / 'database'), 'volumes': volumes,
                    'ready': all(row['available'] and row['enough_space'] for row in volumes)}
        plan = plan_media(archive, destinations, expected_volumes=expected_volumes)
        roots, created_files = [], []
        try:
            for member, pid in zip(members, ids):
                folder = ROOT / 'projects' / pid
                folder.mkdir(parents=True, exist_ok=False)
                roots.append(folder)
                for asset in member['tables']['assets']:
                    restore_media(archive, asset, plan[pid,asset['id']], created_files)
            with db.transaction() as con:
                for i, (member, guide) in enumerate(zip(members, guides)):
                    insert_member(con, member, mapping, guide, root=is_production and i==0, collection=is_production,
                                  shared_song_record=shared_song_record)
                if is_production:
                    result = structure.restore_structure(manifest['structure'],mapping,lambda t,r: insert_row(con,t,r),remap)
                for member in members:
                    for scene in member['tables']['scenes']:
                        for field in ('selected_image_id','selected_video_id'):
                            if scene[field]:
                                select_asset(mapping[scene[field]])
                if not is_production:
                    result = db.project(ids[0])
                    if guides[0]:
                        result['restore_kind'] = 'guided_shot'
                db.event('backup.restored', {'project_id': ids[0], 'restored_id': result['id']})
        except BaseException as error:
            discard_routed_files(created_files)
            for folder in roots:
                if folder.exists():
                    quarantine = ROOT / 'backups' / ('failed-restore-' + folder.name)
                    quarantine.parent.mkdir(parents=True, exist_ok=True)
                    folder.rename(quarantine)
            if isinstance(error,(KeyError, IndexError, TypeError, sqlite3.IntegrityError, AttributeError)):
                raise ValueError('The backup contains an invalid project relationship or record.') from error
            raise
    return result

