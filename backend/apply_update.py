"""Owned, journaled application replacement with source-only rollback."""
import argparse,json,os,shutil,sqlite3,subprocess,sys,time,uuid
from pathlib import Path
from update_package import safe,validate,digest,check_runtime_locks

def save(path,value):
    temporary = path.with_name(path.name + '.' + uuid.uuid4().hex + '.part')
    try:
        temporary.write_text(json.dumps(value, indent=2), encoding='utf-8')
        deadline = time.monotonic() + 3
        while True:
            try:
                os.replace(temporary, path)
                return
            except PermissionError:
                # A Windows file reader can briefly delay atomic journal publication.
                if os.name != 'nt' or time.monotonic() >= deadline:
                    raise
                time.sleep(.05)
    finally:
        temporary.unlink(missing_ok=True)

def copy(source,target):
    target.parent.mkdir(parents=True,exist_ok=True)
    part=target.with_name(target.name+'.'+uuid.uuid4().hex+'.update-part')
    try:
        shutil.copy2(source,part)
        os.replace(part,target)
    finally:
        part.unlink(missing_ok=True)

def change_file(root, plan, name, source, checksum):
    """Record a reversible application-file replacement or retirement before changing disk."""
    target = safe(root, name)
    old_hash = digest(target) if target.is_file() else None
    if old_hash == checksum:
        return
    if old_hash is not None:
        copy(target, safe(Path(plan['backup']) / 'files', name))
    plan['journal'].append({'path': name, 'existed': old_hash is not None,
                            'old_sha256': old_hash, 'new_sha256': checksum})
    save(root / 'local/app-update.json', plan)
    if source is None:
        target.unlink()
    else:
        copy(source, target)

def old_inventory(root):
    manifest = safe(root, 'release-manifest.json')
    if not manifest.is_file():
        return None
    old = json.loads(manifest.read_text(encoding='utf-8'))
    return {item['path']: item['sha256'] for item in old['files']}


def finish_identity(root, plan, release):
    """Retire only exact previous-release bytes; leave local files and edits alone."""
    manifest = safe(root, 'release-manifest.json')
    if manifest.is_file():
        old_release = json.loads(manifest.read_text(encoding='utf-8'))
        new_names = {item['path'].casefold() for item in release['files']}
        for item in old_release['files']:
            name = item['path']
            if name.casefold() in new_names or name == manifest.name:
                continue
            old = safe(root, name)
            if old.is_file() and digest(old) == item['sha256']:
                change_file(root, plan, name, None, None)
    change_file(root, plan, manifest.name, Path(plan['stage']) / manifest.name, plan['manifest_sha256'])
    plan['managed_release'] = True


def check_rollback(root, plan):
    stage = Path(plan['stage'])
    release = validate(stage)
    if digest(stage / 'release-manifest.json') != plan['manifest_sha256']:
        raise ValueError('The prepared application release changed. Review the update backup before restoring.')
    # Older updater journals did not record the expected new hash.
    expected = {item['path']: item['sha256'] for item in release['files']}
    for item in plan.get('journal', []):
        filename = item['path']
        checksum = item['new_sha256'] if 'new_sha256' in item else expected[filename]
        current = safe(root, filename)
        if (checksum is None and current.exists()) or (checksum is not None and
                (not current.is_file() or digest(current) != checksum)):
            raise ValueError('Application source changed after this update. Keep those edits and review the backup manually before restoring.')


def finish_legacy_update(root, plan):
    """Updates initiated by 0.24 and older copied code without publishing its manifest."""
    if plan['state'] != 'applied' or plan.get('managed_release'):
        return
    stage = Path(plan['stage'])
    release = validate(stage)
    if release['version'] != plan['version'] or digest(stage / 'release-manifest.json') != plan['manifest_sha256']:
        raise ValueError('The original update staging folder is needed to finish the release inventory.')
    for item in release['files']:
        target = safe(root, item['path'])
        if not target.is_file() or digest(target) != item['sha256']:
            raise ValueError('Installed files differ from the staged update. Review the update backup before repairing.')
    finish_identity(root, plan, release)
    save(root / 'local/app-update.json', plan)

def rollback(root,plan):
    backup=Path(plan['backup'])
    for item in reversed(plan.get('journal',[])):
        target=safe(root,item['path'])
        if item['existed']:
            original=safe(backup/'files',item['path'])
            if digest(original)!=item['old_sha256']:raise ValueError('The update backup changed. Source rollback stopped safely.')
            if not target.is_file() or digest(target)!=item['old_sha256']:
                copy(original,target)
        else:target.unlink(missing_ok=True)

def apply(root,plan,probe=None):
    root=Path(root);path=root/'local'/'app-update.json';stage=Path(plan['stage']);value=validate(stage)
    if value['version']!=plan['version'] or digest(stage/'release-manifest.json')!=plan['manifest_sha256']:raise ValueError('The staged update changed. Prepare it again.')
    check_runtime_locks(root,stage)
    backup=Path(plan['backup']);backup.mkdir(parents=True,exist_ok=True)
    database=root/'database'/'studio.sqlite3'
    if database.exists():
        with sqlite3.connect(database) as source,sqlite3.connect(backup/'studio.sqlite3') as destination:source.backup(destination)
    plan.update(state='applying',journal=[]);save(path,plan)
    try:
        previous = old_inventory(root)
        for item in value['files']:
            name = item['path']
            target = safe(root, name)
            if previous is not None and target.is_file() and digest(target) not in {previous.get(name), item['sha256']}:
                raise ValueError(f'{name} contains local changes. Back it up or install this release beside the current Studio.')
            change_file(root, plan, name, safe(stage, name), item['sha256'])
        plan['state']='checking';save(path,plan)
        if probe:probe(root,plan)
        else:
            env={**os.environ,'STUDIO_ROOT':str(backup/'probe-data'),'STUDIO_PORT':'8789','PYTHONDONTWRITEBYTECODE':'1'}
            code="import sys;sys.path.insert(0,"+repr(str(root/'backend'))+");from studio.app import app;assert app.version=="+repr(plan['version'])
            result=subprocess.run([sys.executable,'-I','-c',code],cwd=root,env=env,capture_output=True,timeout=90)
            if result.returncode:raise ValueError('The new application did not pass its startup check.')
        finish_identity(root, plan, value)
        plan['state']='applied';plan['error']=None;save(path,plan)
    except BaseException as error:
        plan['state']='rolling_back';plan['error']=str(error);save(path,plan)
        rollback(root,plan);plan['state']='rolled_back';save(path,plan)
        raise

def launch(root):
    log=Path(root)/'logs'/'app-update-launch.log';log.parent.mkdir(parents=True,exist_ok=True)
    with log.open('ab') as output:
        process=subprocess.Popen([sys.executable,str(Path(root)/'backend/launch.py'),'--quiet','--no-browser'],cwd=root,stdout=output,stderr=subprocess.STDOUT,stdin=subprocess.DEVNULL,creationflags=0x08000000 if os.name=='nt' else 0)
        if process.wait(timeout=90):raise ValueError('Studio did not reopen after this application update.')

def main():
    parser=argparse.ArgumentParser();parser.add_argument('--root',required=True);parser.add_argument('--recover',action='store_true');parser.add_argument('--rollback',action='store_true');parser.add_argument('--finish-legacy',action='store_true');args=parser.parse_args()
    root=Path(args.root).resolve();path=root/'local'/'app-update.json'
    if not path.exists():return
    lock=(root/'local'/'app-update.lock').open('a+b')
    if os.name=='nt':
        import msvcrt
        lock.seek(0)
        if not lock.read(1):lock.write(b'0');lock.flush()
        lock.seek(0)
        deadline=time.monotonic() + (120 if args.finish_legacy else 0)
        while True:
            try:
                msvcrt.locking(lock.fileno(),msvcrt.LK_NBLCK,1)
                break
            except OSError:
                if time.monotonic() >= deadline:
                    raise ValueError('An application update is already running. Wait for Studio to reopen.')
                time.sleep(0.5)
    else:
        import fcntl
        fcntl.flock(lock.fileno(),fcntl.LOCK_EX if args.finish_legacy else fcntl.LOCK_EX|fcntl.LOCK_NB)
    plan=json.loads(path.read_text(encoding='utf-8'))
    if plan['root']!=str(root):raise ValueError('Update belongs to another installation.')
    if args.finish_legacy:
        finish_legacy_update(root, plan)
        return
    if args.recover:
        if plan['state'] in {'applying','checking','rolling_back','rollback_scheduled'}:
            rollback(root,plan);plan['state']='rolled_back';plan['error']='Interrupted update was restored before Studio opened.';save(path,plan)
        elif plan['state']=='scheduled':
            plan['state']='prepared';plan.pop('parent',None);save(path,plan)
        return
    parent=plan.get('parent')
    if parent:
        import psutil
        for _ in range(120):
            try:
                process=psutil.Process(parent['pid'])
                if abs(process.create_time()-parent['created'])>=.01:break
            except psutil.NoSuchProcess:break
            time.sleep(.5)
        else:raise ValueError('The owned Studio service did not stop; no update files were changed.')
    try:
        if args.rollback:
            rollback(root,plan);plan['state']='rolled_back';save(path,plan)
        else:apply(root,plan)
    except Exception as error:
        print(str(error),flush=True)
    try:launch(root)
    except Exception:
        if plan['state']=='applied':
            rollback(root,plan);plan['state']='rolled_back';plan['error']='The updated app could not reopen; the previous files were restored.';save(path,plan);launch(root)
        else:raise

if __name__=='__main__':main()
