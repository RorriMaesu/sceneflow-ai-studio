import json
import os
import time

import pytest

from studio.store import Store, uid


@pytest.fixture
def care(tmp_path,monkeypatch):
    from studio import maintenance as m
    store=Store(tmp_path/'care.sqlite');monkeypatch.setattr(m,'ROOT',tmp_path);monkeypatch.setattr(m,'db',store)
    (tmp_path/'temp').mkdir();project=store.create_project('Care')
    def scratch(status='completed',age=90000,kind='export'):
        identifier=uid();store.execute('INSERT INTO jobs(id,project_id,kind,status,finished,snapshot,dependencies) VALUES(?,?,?,?,?,?,?)',(identifier,project['id'],kind,status,time.time()-age,'{}','[]'))
        path=tmp_path/'temp'/('export-'+identifier);path.mkdir();(path/'segment.mp4').write_bytes(b'owned scratch')
        os.utime(path,(time.time()-age,time.time()-age));return path
    return m,tmp_path,scratch,{'hash':'test-session'}


def test_quarantine_roundtrip_excludes_active_recent_and_foreign_files(care):
    m,root,scratch,session=care
    old=scratch();active=scratch('running');recent=scratch(age=60);foreign=root/'temp'/'personal';foreign.mkdir();(foreign/'keep.txt').write_text('keep')
    plan=m.review(session)
    assert [i['name'] for i in plan['items']]==[old.name]
    assert m.quarantine(plan['id'],session)['folders']==1 and not old.exists()
    assert active.exists() and recent.exists() and (foreign/'keep.txt').read_text()=='keep'
    assert m.history({'hash':'new-paired-session'})[0]['state']=='quarantined'
    assert m.restore(plan['id'],{'hash':'new-paired-session'})['folders']==1
    assert (old/'segment.mp4').read_bytes()==b'owned scratch'


def test_changed_plan_and_foreign_session_cannot_move_files(care):
    m,root,scratch,session=care;old=scratch();plan=m.review(session)
    with pytest.raises(ValueError,match='browser'):m.quarantine(plan['id'],{'hash':'other'})
    (old/'segment.mp4').write_bytes(b'changed')
    with pytest.raises(ValueError,match='changed'):m.quarantine(plan['id'],session)
    assert old.exists()


def test_restore_does_not_overwrite_new_scratch_and_recovers_interrupted_move(care):
    m,root,scratch,session=care;old=scratch();plan=m.review(session);m.quarantine(plan['id'],session)
    old.mkdir();(old/'new').write_text('keep')
    with pytest.raises(ValueError,match='overwritten'):m.restore(plan['id'],session)
    (old/'new').unlink();old.rmdir()
    record=m.read(plan['id'],session);record['state']='moving';record['items'][0]['moved']=False;m.save(record)
    assert m.restore(plan['id'],session)['folders']==1


def test_path_escape_and_link_rejected(care):
    m,root,scratch,session=care
    with pytest.raises(ValueError):m.safe_path(root,root.parent/'outside')
    with pytest.raises(ValueError):m.manifest_path('../../outside')
    old=scratch();target=root/'personal';target.mkdir()
    try:(old/'link').symlink_to(target,target_is_directory=True)
    except OSError:pytest.skip('Creating symlinks requires OS privilege on this Windows host.')
    os.utime(old,(time.time()-90000,time.time()-90000))
    with pytest.raises(ValueError,match='Linked'):m.review(session)


def test_desktop_notices_are_opt_in_and_never_contain_prompts(tmp_path,monkeypatch):
    from studio import desktop
    monkeypatch.setattr(desktop,'ROOT',tmp_path);monkeypatch.setattr(desktop,'settings',{'desktop_notifications':False});(tmp_path/'logs').mkdir()
    event={'status':'completed','kind':'video','snapshot':{'prompt':'private prompt'},'error':'private failure'}
    desktop.notice('job.updated',event);path=tmp_path/'logs'/'desktop-notice.json';assert not path.exists()
    desktop.settings['desktop_notifications']=True;desktop.notice('job.updated',event)
    assert json.loads(path.read_text())['message']=='Animation completed.'
    assert 'private' not in path.read_text()


def test_cleaning_verified_cache_skips_reused_and_newly_pinned_sections(care):
    import hashlib
    m,root,scratch,session=care
    completed=scratch(); active=scratch('running')
    from studio.render_cache import PIN_SCHEMA
    m.db.execute(PIN_SCHEMA)
    directory=root/'temp'/'render-sections-v2';directory.mkdir()
    keys=['a'*64,'b'*64,'c'*64]
    for key in keys:
        data=key.encode()
        (directory/(key+'.mp4')).write_bytes(data)
        (directory/(key+'.json')).write_text(json.dumps({'frames':1,'sha256':hashlib.sha256(data).hexdigest()}))
    personal=directory/'notes.txt';personal.write_text('Keep this.')
    plan=m.review_cache(session)
    assert {i['key'] for i in plan['items']}==set(keys)
    m.db.execute('INSERT INTO render_cache_pins VALUES(?,?,?)',(str(directory),keys[0],active.name[7:]))
    (directory/(keys[1]+'.mp4')).write_bytes(b'new bytes')
    result=m.clear_cache(plan['id'],session)
    assert result['removed']==1 and result['skipped']==2 and result['bytes']>64
    assert (directory/(keys[0]+'.mp4')).is_file() and (directory/(keys[1]+'.mp4')).is_file()
    assert not (directory/(keys[2]+'.mp4')).exists()
    assert completed.exists() and personal.read_text()=='Keep this.'


def test_registered_master_scratch_quarantines_and_restores_on_its_own_volume(care,monkeypatch):
    from studio import storage
    m,root,scratch,session=care
    monkeypatch.setattr(storage,'db',m.db)
    external=root/'second-drive';external.mkdir()
    storage_id=storage.grant(external)['id']
    old=scratch(kind='master_export')
    destination=storage.child(storage_id,'sceneflow/cache/'+old.name,True)
    old.rename(destination)
    m.db.execute('INSERT INTO scratch_locations VALUES(?,?)',(old.name,'@'+storage_id+'/sceneflow/cache/'+old.name))
    plan=m.review(session)
    assert [i['name'] for i in plan['items']]==[old.name]
    m.quarantine(plan['id'],session)
    assert not destination.exists()
    assert list((external/'sceneflow/cache/quarantine').rglob('segment.mp4'))
    m.restore(plan['id'],session)
    assert (destination/'segment.mp4').is_file()
