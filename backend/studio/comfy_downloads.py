"""User-reviewed installation of the fixed first-shot model set into a native-selected ComfyUI folder."""
import asyncio
import json
import os
import shutil
from pathlib import Path

from . import model_library, storage
from .comfy_setup import engine_status, installation_at
from .comfy_weights import MODELS, PINS, publisher_url
from .config import WORKSPACE_KEY, settings
from .store import db, encode, now, uid
from .windows_folders import pick_folder

PACK = 'first-shot-weights'
def manifest():
    files=[]
    for _, folder, name, size in MODELS:
        _,sha=PINS[name]
        path=folder+'/'+name
        url=publisher_url(folder,name,'resolve')
        files.append({'path':path,'bytes':size,'sha256':sha,'url':url})
    return {'id':PACK,'revision':model_library.manifest_hash(files),'files':files}


def selected_pack(body):
    value=manifest()
    selected=set(body['selected_files'])
    files=[f for f in value['files'] if f['path'] in selected]
    if len(files)!=len(selected):
        raise ValueError('The first-shot model set changed. Review the download again.')
    return {**value,'files':files}


def partial_path(target):
    return target.with_name('.'+target.name+'.sceneflow-'+WORKSPACE_KEY+'.part')


def check_partial(temporary, value, item):
    sidecar = temporary.with_name(temporary.name+'.json')
    for path in (temporary, sidecar):
        storage.reject_links(path)
        if path.exists() and (not path.is_file() or path.stat().st_nlink > 1):
            raise ValueError('Choose a model folder with ordinary files. This partial file needs attention: '+str(path))
    if temporary.exists() or sidecar.exists():
        try:
            trusted = json.loads(sidecar.read_text(encoding='utf-8')) == model_library.partial_descriptor(value, item)
        except (ValueError,OSError):
            trusted = False
        if not trusted:
            raise ValueError('An unfamiliar partial file is already here. Move it aside before retrying: '+str(temporary))


def publish(temporary,target):
    # Never replace a model placed by another program, user or Studio mid-transfer.
    try:
        if os.name=='nt':
            os.rename(temporary,target)
        else:
            os.link(temporary,target)
            temporary.unlink()
    except FileExistsError:
        raise ValueError(f'Another file appeared at {target}. Your file and the verified download are both preserved. Review this folder before retrying.') from None


def destination(selected,expected):
    path=Path(selected)
    if str(path).startswith('\\\\'):
        raise ValueError('Choose a ComfyUI models folder on a local drive.')
    root=installation_at(path)
    candidate=root/'models' if root else path
    if candidate.name.casefold()!='models' or not candidate.is_dir():
        raise ValueError('Choose the models folder inside your ComfyUI installation.')
    if expected and candidate.resolve()!=Path(expected).resolve():
        raise ValueError('Choose the models folder shown for this ComfyUI installation: '+str(expected))
    return storage.grant(candidate)


def inspect_files(root_id, engine, value):
    root=storage.checked_root(root_id)
    visible={f['name'] for f in engine['models'] if f['installed'] is True} if engine['connected'] else set()
    selected=[]
    conflicts=[]
    remaining=0
    for item in value['files']:
        target=storage.child(root_id,item['path'])
        if target.exists():
            if not model_library.matches(target,item):
                conflicts.append(str(target))
            continue
        if Path(item['path']).name in visible:
            continue
        selected.append(item['path'])
        check_partial(partial_path(target),value,item)
        offset=model_library.resumable_bytes(partial_path(target),value,item)
        if offset == item['bytes'] and not model_library.matches(partial_path(target), item):
            offset = 0
        remaining+=item['bytes']-offset
    free=shutil.disk_usage(root).free
    reserve=int(settings['disk_reserve_gb']*1024**3)
    return {'selected_files':selected,'download_bytes':remaining,'destination':str(root),'free_bytes':free,
            'reserve_bytes':reserve,'sufficient_space':free>=remaining+reserve,'conflicts':conflicts}


async def review(session):
    engine=await engine_status()
    chosen=await asyncio.to_thread(pick_folder,'Choose the ComfyUI models folder for this download')
    if not chosen:
        return {'cancelled':True}
    # The native dialog is the filesystem grant. Browser requests never provide a destination path.
    root=await asyncio.to_thread(destination,chosen,engine['model_folder'])
    value=manifest()
    summary=await asyncio.to_thread(inspect_files,root['id'],engine,value)
    selected=selected_pack(summary)
    body={**summary,'pack_id':PACK,'revision':value['revision'],'root_id':root['id'],
          'pack_bytes':sum(f['bytes'] for f in selected['files']),'manifest_hash':model_library.manifest_hash(selected)}
    quote_id=uid()
    model_library.migrate()
    db.execute('INSERT INTO install_quotes VALUES(?,?,?,?)',(quote_id,session['hash'],encode(body),now()+1800))
    return {'id':quote_id,**summary,'files':selected['files'],'expires_in':1800}


def start(quote_id,session):
    with db.transaction() as con:
        review=con.execute('SELECT body FROM install_quotes WHERE id=? AND session=? AND expires>?',(quote_id,session['hash'],now())).fetchone()
        if not review:
            raise ValueError('This review expired. Review the files and destination again.')
        body=json.loads(review['body'])
        if body.get('pack_id')!=PACK or not body['selected_files'] or body['conflicts'] or not body['sufficient_space']:
            raise ValueError('Resolve the folder, file or space warning and review before downloading.')
        if model_library.manifest_hash(selected_pack(body))!=body['manifest_hash']:
            raise ValueError('The reviewed files changed. Review the download again.')
        folder=storage.checked_root(body['root_id'])
        storage.require_space(folder,body['download_bytes'])
        active=con.execute("SELECT id FROM model_downloads WHERE pack_id=? AND root_id=? AND status IN ('queued','downloading','verifying','paused','failed') ORDER BY created DESC LIMIT 1",(PACK,body['root_id'])).fetchone()
        if active:
            old=con.execute('SELECT body,status FROM model_downloads WHERE id=?',(active['id'],)).fetchone()
            if old['status'] in ('queued','downloading','verifying'):
                raise ValueError('A download is already running for this folder.')
            # A fresh confirmed review may replace an interrupted request. Its valid partial files are reused.
            con.execute("UPDATE model_downloads SET status='superseded' WHERE id=?",(active['id'],))
        identifier=uid()
        body['session']=session['hash']
        con.execute('INSERT INTO model_downloads VALUES(?,?,?,?,?,?,?,?,?,?,?,0)',
                    (identifier,PACK,body['revision'],body['root_id'],'queued',encode(body),0,body['pack_bytes'],None,now(),now()))
        con.execute('DELETE FROM install_quotes WHERE id=?',(quote_id,))
    return {'id':identifier}


def latest():
    model_library.migrate()
    row=db.one('SELECT id,status,bytes_done,bytes_total,error,body FROM model_downloads WHERE pack_id=? ORDER BY created DESC LIMIT 1',(PACK,))
    if row:
        body = json.loads(row.pop('body'))
        row['destination']=body['destination']
    return row


def check_resume(row, body):
    value = selected_pack(body)
    if model_library.manifest_hash(value) != body['manifest_hash']:
        raise ValueError('The files have changed. Review the download again.')
    result = inspect_files(row['root_id'], {'models': [], 'connected':False}, value)
    if result['conflicts']:
        raise ValueError('A file differs from the reviewed version. Move it aside before resuming: ' + result['conflicts'][0])
    storage.require_space(result['destination'], result['download_bytes'])
