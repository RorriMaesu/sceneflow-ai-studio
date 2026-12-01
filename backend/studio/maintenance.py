"""Explicit, reversible quarantine of old terminal export scratch folders only."""
import json
import os
import stat
import time
import threading
import re
from functools import wraps
from pathlib import Path

from fastapi import APIRouter, Depends

from .config import ROOT
from .security import require_session
from .store import db, uid

router = APIRouter(prefix='/api/maintenance')
TERMINAL = {'completed', 'failed', 'cancelled', 'superseded'}
operation_lock = threading.RLock()


def serialized(function):
    @wraps(function)
    def run(*args, **kwargs):
        with operation_lock:return function(*args, **kwargs)
    return run


def safe_path(root, path):
    root = Path(root).absolute(); path = Path(path).absolute()
    if path == root or not path.is_relative_to(root):
        raise ValueError('Maintenance paths must stay inside their owned folder.')
    for part in [root, *reversed(list(path.parents)[:len(path.parts)-len(root.parts)-1]), path]:
        if part.exists() or part.is_symlink():
            info = part.lstat()
            if stat.S_ISLNK(info.st_mode) or getattr(info, 'st_file_attributes', 0) & 0x400:
                raise ValueError('Linked folders cannot be maintained automatically.')
    if not path.resolve().is_relative_to(root.resolve()):
        raise ValueError('Maintenance path escaped its owned folder.')
    return path


def fingerprint(path):
    items = []
    for parent, directories, files in os.walk(path, followlinks=False):
        for name in sorted(directories + files):
            entry = safe_path(path, Path(parent)/name); info = entry.lstat()
            if not (stat.S_ISREG(info.st_mode) or stat.S_ISDIR(info.st_mode)):
                raise ValueError('Unsupported scratch file.')
            items.append([str(entry.relative_to(path)), info.st_size, info.st_mtime_ns])
            if len(items) > 5000:raise ValueError('Scratch folder exceeds the maintenance scan limit.')
    return sorted(items)


def manifest_path(identifier):
    import uuid
    try:identifier = str(uuid.UUID(identifier))
    except (ValueError, TypeError):raise ValueError('Invalid maintenance record.')
    return safe_path(ROOT, ROOT/'backups'/'cleanup'/identifier/'manifest.json')


def save(record):
    path = manifest_path(record['id']); path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix('.tmp'); temporary.write_text(json.dumps(record, indent=2), encoding='utf-8'); os.replace(temporary, path)


def read(identifier, session, owner=True):
    record = json.loads(manifest_path(identifier).read_text(encoding='utf-8'))
    if owner and record['session'] != session['hash']:raise ValueError('Use the browser that prepared this maintenance review.')
    return record


def eligible(job_id):
    job = db.one('SELECT kind,status,finished FROM jobs WHERE id=?', (job_id,))
    return bool(job and job['kind'] in ('export','master_export') and job['status'] in TERMINAL and job['finished'] and job['finished'] < time.time()-86400)


def scratch_paths(record_id, item):
    if 'storage_id' not in item:
        return (safe_path(ROOT, ROOT/'temp'/item['name']),
                safe_path(ROOT, manifest_path(record_id).parent/'files'/item['name']))
    from .storage import child
    storage_id = item['storage_id']
    name = item['name']
    reference = db.one('SELECT reference FROM scratch_locations WHERE name=?', (name,))
    if not reference or reference['reference'] != '@' + storage_id + '/sceneflow/cache/' + name:
        raise ValueError('The registered export scratch location changed.')
    return (child(storage_id, 'sceneflow/cache/' + name),
            child(storage_id, 'sceneflow/cache/quarantine/' + record_id + '/' + name))


@router.post('/review')
def review(session=Depends(require_session)):
    candidates = []
    scratch = safe_path(ROOT, ROOT/'temp')
    paths = [(path, None) for path in sorted(scratch.glob('export-*'))]
    if db.one("SELECT 1 FROM sqlite_master WHERE type='table' AND name='scratch_locations'"):
        from .storage import child
        for row in db.all("SELECT name,reference FROM scratch_locations WHERE name LIKE 'export-%' AND reference LIKE '@%'"):
            storage_id = row['reference'][1:].partition('/')[0]
            if row['reference'] != '@' + storage_id + '/sceneflow/cache/' + row['name']:continue
            try:paths.append((child(storage_id, 'sceneflow/cache/' + row['name']),storage_id))
            except (ValueError,OSError):continue
    for path, storage_id in paths:
        job_id = path.name.removeprefix('export-')
        if not eligible(job_id):continue
        path = safe_path(path.parent, path)
        if not path.is_dir() or path.stat().st_mtime > time.time()-86400:continue
        tree = fingerprint(path)
        candidates.append({'name':path.name, 'job_id':job_id, 'tree':tree, 'bytes':sum(row[1] for row in tree if (path/row[0]).is_file()), 'moved':False})
        if storage_id:candidates[-1]['storage_id']=storage_id
    record = {'id':uid(), 'session':session['hash'], 'created':time.time(), 'state':'reviewed', 'items':candidates}
    save(record)
    return {'id':record['id'], 'items':[{'name':item['name'], 'bytes':item['bytes']} for item in candidates], 'bytes':sum(i['bytes'] for i in candidates)}


@router.post('/{identifier}/quarantine')
@serialized
def quarantine(identifier:str, session=Depends(require_session)):
    record = read(identifier, session)
    if record['state'] != 'reviewed' or time.time()-record['created'] > 900:raise ValueError('Prepare a fresh maintenance review first.')
    for item in record['items']:
        source,target = scratch_paths(identifier,item)
        if not eligible(item['job_id']) or not source.is_dir() or fingerprint(source) != item['tree']:raise ValueError('Scratch files changed. Prepare a fresh review.')
        if target.exists():raise ValueError('Quarantine destination already exists.')
    record['state'] = 'moving'; save(record)
    for item in record['items']:
        source,target = scratch_paths(identifier,item)
        target.parent.mkdir(parents=True, exist_ok=True)
        os.replace(source, target); item['moved'] = True; save(record)
    record['state'] = 'quarantined'; save(record)
    return {'id':identifier, 'state':record['state'], 'folders':len(record['items'])}


@router.get('/history')
def history(session=Depends(require_session)):
    base = safe_path(ROOT, ROOT/'backups'/'cleanup')
    if not base.exists():return []
    result = []
    for path in base.glob('*/manifest.json'):
        try:
            record = read(path.parent.name, session, owner=False)
            if record['state'] != 'reviewed' and record.get('kind') != 'render-cache':result.append({key:record[key] for key in ['id', 'created', 'state']})
        except (ValueError, OSError, KeyError):continue
    return sorted(result, key=lambda r:r['created'], reverse=True)[:20]


@router.post('/{identifier}/restore')
@serialized
def restore(identifier:str, session=Depends(require_session)):
    record = read(identifier, session, owner=False)
    if record['state'] not in ['moving','quarantined','restoring']:raise ValueError('This record has no quarantined files to restore.')
    moves = []
    for item in record['items']:
        target,source = scratch_paths(identifier,item)
        if source.exists():
            if target.exists():raise ValueError('A scratch folder now occupies the original location. Nothing was overwritten.')
            if fingerprint(source) != item['tree']:raise ValueError('Quarantined files changed. Inspect the local backup before restoring.')
            moves.append((source,target))
    record['state'] = 'restoring'; save(record)
    for source,target in moves:os.replace(source,target)
    record['state'] = 'restored'; save(record)
    return {'id':identifier, 'state':'restored', 'folders':len(moves)}


def cache_directory(storage_id):
    from .storage import child
    return (child(storage_id,'sceneflow/cache/render-sections-v2') if storage_id else
            safe_path(ROOT, ROOT/'temp'/'render-sections-v2'))


def cache_pair(directory, key, kind):
    if not re.fullmatch(r'[0-9a-f]{64}',key) or kind not in ('audio','video'):
        raise ValueError('Unrecognized derived-cache record.')
    ending, note = ('.wv','.audio.json') if kind=='audio' else ('.mp4','.json')
    return safe_path(directory,directory/(key+ending)), safe_path(directory,directory/(key+note))


def cache_signature(media, note):
    a, b = media.stat(), note.stat()
    return [a.st_size, a.st_mtime_ns, b.st_size, b.st_mtime_ns]


def pinned(con, directory, key):
    return con.execute("""SELECT 1 FROM render_cache_pins p JOIN jobs j ON j.id=p.job_id
        WHERE p.directory=? AND p.key=? AND j.status NOT IN ('completed','failed','cancelled','superseded')
        LIMIT 1""", (str(directory),key)).fetchone()


@router.post('/cache/review')
def review_cache(session=Depends(require_session)):
    from .render_cache import PIN_SCHEMA
    db.execute(PIN_SCHEMA)
    storage_ids = [None]
    if db.one("SELECT 1 FROM sqlite_master WHERE type='table' AND name='storage_roots'"):
        storage_ids.extend(r['id'] for r in db.all('SELECT id FROM storage_roots'))
    entries=[]
    def oldest(item):return item['last_used'],item['key']
    for storage_id in storage_ids:
        try:directory=cache_directory(storage_id)
        except (ValueError,OSError):continue
        if not directory.is_dir():continue
        with db.connect() as con:
            for note in directory.glob('*.json'):
                key=note.name.partition('.')[0]
                kind='audio' if note.name.endswith('.audio.json') else 'video'
                if not re.fullmatch(r'[0-9a-f]{64}',key) or pinned(con,directory,key):continue
                try:
                    media,record=cache_pair(directory,key,kind)
                    if note!=record or not media.is_file() or record.stat().st_size>4096:continue
                    meta=json.loads(record.read_text(encoding='utf-8'))
                    if not isinstance(meta,dict) or not re.fullmatch('[0-9a-f]{64}',str(meta.get('sha256',''))):continue
                    if ('samples' if kind=='audio' else 'frames') not in meta:continue
                    sig=cache_signature(media,record)
                    entries.append({'key':key,'kind':kind,'storage_id':storage_id,'signature':sig,
                                    'sha256':meta['sha256'],'bytes':sig[0]+sig[2],'last_used':sig[3]/1e9})
                    if len(entries)>=200:entries=sorted(entries,key=oldest)[:100]
                except (OSError,ValueError):continue
    # Present the oldest entries in a bounded batch. A new review reaches the next batch.
    entries.sort(key=oldest)
    entries=entries[:100]
    record={'id':uid(),'kind':'render-cache','created':time.time(),'state':'cache-reviewed',
            'session':session['hash'],'items':entries}
    save(record)
    return {'id':record['id'],'bytes':sum(item['bytes'] for item in entries),
            'items':[{k:item[k] for k in ('key','kind','bytes','last_used')} for item in entries]}


@router.post('/cache/{identifier}/clear')
@serialized
def clear_cache(identifier:str,session=Depends(require_session)):
    from .render_cache import digest
    record=read(identifier,session)
    if record.get('kind')!='render-cache' or record['state']!='cache-reviewed' or time.time()-record['created']>900:
        raise ValueError('Prepare a fresh derived-cache review first.')
    removed=0
    freed=0
    for item in record['items']:
        directory=cache_directory(item['storage_id'])
        media,note=cache_pair(directory,item['key'],item['kind'])
        if not media.is_file() or not note.is_file():continue
        # Hash outside the short write transaction. The transaction serializes pin acquisition
        # and eviction; a render always pins before opening a cached file.
        if cache_signature(media,note)!=item['signature'] or digest(media)!=item['sha256']:continue
        with db.connect(True) as con:
            if pinned(con,directory,item['key']) or cache_signature(media,note)!=item['signature']:continue
            media.unlink()
            note.unlink()
            con.execute('DELETE FROM render_cache_pins WHERE directory=? AND key=?',(str(directory),item['key']))
        removed+=1
        freed+=item['bytes']
    record['state']='cache-cleared';save(record)
    return {'removed':removed,'bytes':freed,'skipped':len(record['items'])-removed}
