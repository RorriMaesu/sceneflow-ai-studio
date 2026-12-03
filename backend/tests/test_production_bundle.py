import asyncio
import json
import wave
import zipfile
from uuid import uuid4

import pytest
from PIL import Image

from studio import adapters, bundles, first_shot, media, music_planning, production, productions, script_audio, storage
from studio.store import encode, now
from .test_foundation import connected


@pytest.fixture
def workspace(connected, tmp_path, monkeypatch):
    client, headers, db = connected
    monkeypatch.setattr(first_shot, 'db', db)
    for module in (bundles, storage, media):
        monkeypatch.setattr(module, 'ROOT', tmp_path)
    return client, headers, db


def test_complete_show_restores_shared_cast_song_episode_order_and_paused_jobs(workspace, tmp_path):
    client, headers, db = workspace
    show = asyncio.run(productions.create(productions.NewProduction(title='Night train', purpose='music_video')))
    show = asyncio.run(productions.canon(show['id'], productions.Canon(revision=show['revision'], canon='The lantern is red.')))
    show = asyncio.run(productions.episode(show['id'], productions.Episode(season=2,number=4,title='Home',start_state='Alone',end_state='Together')))
    show = asyncio.run(productions.sequence(show['id'], show['episodes'][0]['id'], productions.Sequence(title='Station')))
    first, second = [s['project_id'] for s in show['episodes'][0]['sequences']]
    cast = script_audio.add_cast(first, 'Mara', 'Vivian')
    scene = db.add_scene(second,'Platform')
    script_audio.save_line(second, {'scene_id':scene['id'], 'cast_id':cast['id'], 'text':'All aboard.'})
    music_planning.save_captions(second,0,[{'start':0.2,'end':1.0,'text':'All aboard.'}])
    recording = tmp_path/'song.wav'
    with wave.open(str(recording),'wb') as handle:
        handle.setparams((1,2,8000,0,'NONE','not compressed'))
        handle.writeframes(bytes(32000))
    audio = media.add_asset(first, None, None, 'audio', recording)
    music_planning.lock_song(first,audio['id'])
    music_planning.assign_section(second,0,1,'Chorus')
    original_count = len(db.all('SELECT id FROM projects'))
    response = client.post('/api/productions/' + show['id'] + '/backup', headers=headers)
    assert response.status_code == 200, response.text
    path = storage.backup_file(response.json()['id'])
    preview = bundles.inspect_bundle(path)
    assert preview['kind'] == 'production' and preview['sequence_count'] == 3 and preview['ready']
    assert len(db.all('SELECT id FROM projects')) == original_count
    restored = bundles.restore_bundle(path)
    copied = productions.get(restored['id'])
    assert copied['id'] != show['id'] and copied['canon'] == show['canon']
    assert [(ep['season'],ep['number'],ep['title']) for ep in copied['episodes']] == [(1,1,'Main video'),(2,4,'Home')]
    assert copied['episodes'][1]['end_state'] == 'Together'
    assert [s['title'] for s in copied['episodes'][0]['sequences']] == ['Sequence 1','Station']
    a,b = [s['project_id'] for s in copied['episodes'][0]['sequences']]
    cast_copy, = script_audio.view(a)['cast']
    assert cast_copy['id'] != cast['id'] and script_audio.view(b)['lines'][0]['cast_id'] == cast_copy['id']
    assert script_audio.view(b)['lines'][0]['scene_id'] == db.scenes(b)[0]['id']
    assert music_planning.captions(b)['items'][0]['text'] == 'All aboard.'
    song = db.one('SELECT * FROM song_masters WHERE scope_id=?',(copied['root_project_id'],))
    assert song['asset_id'] != audio['id'] and media.asset_path(song['asset_id']).read_bytes() == recording.read_bytes()
    assert music_planning.context(b)['section']['theme'] == 'Chorus'
    assert all(production.state(s['project_id'])['paused'] for ep in copied['episodes'] for s in ep['sequences'])
    assert db.project(copied['root_project_id'])['archived'] and db.one('SELECT COUNT(*) AS n FROM jobs WHERE status=?',('queued',))['n'] == 0
    assert productions.get(show['id']) == show

    # A corrupt record in the last member must roll back all members and the hierarchy.
    with zipfile.ZipFile(path) as source:
        manifest=json.loads(source.read('manifest.json'))
        manifest['projects'][-1]['timeline']['unknown_column'] = 1
        damaged = tmp_path/'damaged.zip'
        with zipfile.ZipFile(damaged,'w') as target:
            for entry in source.infolist():
                target.writestr(entry, json.dumps(manifest) if entry.filename=='manifest.json' else source.read(entry))
    before = db.all('SELECT id FROM projects ORDER BY id')
    with pytest.raises(ValueError,match='Unsupported manifest fields'):
        bundles.restore_bundle(damaged)
    assert db.all('SELECT id FROM projects ORDER BY id') == before


@pytest.mark.parametrize('legacy', [False,True])
def test_restored_guided_shot_reopens_paused_and_user_can_resume(workspace, tmp_path, monkeypatch, legacy):
    _,_,db = workspace
    first_shot.migrate()
    for entry in adapters.BUILTINS:
        if entry['id'] not in first_shot.REQUIRED_WORKFLOWS: continue
        graph = adapters.qwen_graph(adapters.DUMMY,'preview') if entry['task']=='text_to_image' else adapters.wan_graph(adapters.DUMMY,'preview','still.png')
        db.execute('INSERT INTO workflow_registry VALUES(?,?,?)',(entry['id'],encode({**entry,'status':'ready','reasons':[],'graph':graph,'workflow_hash':adapters.graph_hash(graph)}),now()))
    shot = first_shot.create_shot(first_shot.ShotRequest(request_id=uuid4(),prompt='A paper boat sails across the harbor.'))
    if not legacy:
        picture = tmp_path / 'approved.png'
        Image.new('RGB',(128,72),'navy').save(picture)
        original_still = media.add_asset(shot['project_id'],shot['scene_id'],None,'image',picture)
        media.select_asset(original_still['id'],approve=True)
    production.pause(shot['project_id'])
    path = storage.backup_file(bundles.create_bundle(shot['project_id'])['id'])
    if legacy:
        with zipfile.ZipFile(path) as archive:
            manifest = json.loads(archive.read('manifest.json'))
        manifest.pop('guided_shot'); manifest['version']=1
        path=tmp_path/'old-guide.zip'
        with zipfile.ZipFile(path,'w') as archive: archive.writestr('manifest.json',json.dumps(manifest))
    restored = bundles.restore_bundle(path)
    assert restored['restore_kind'] == 'guided_shot' and restored['id'] != shot['project_id']
    assert {p['id'] for p in db.projects() if p['guided_shot']} == {shot['project_id'], restored['id']}
    paused = first_shot.run_status(restored['id'])
    assert paused['stage']=='paused' and paused['retryable'] and paused['prompt']==shot['prompt']
    assert all(job['status']!='queued' for job in db.jobs(restored['id']))
    if not legacy:
        assert paused['still_id'] != original_still['id'] and media.asset_path(paused['still_id']).read_bytes() == picture.read_bytes()
    async def available(): pass
    monkeypatch.setattr(first_shot,'ensure_ready',available)
    production.pause(shot['project_id'], False)
    assert not first_shot.run_status(restored['id'])['retryable']
    with pytest.raises(first_shot.Conflict, match='Another guided shot'):
        asyncio.run(first_shot.retry(restored['id']))
    assert not any(j['status']=='queued' for j in db.jobs(restored['id']))
    production.pause(shot['project_id'])
    resumed = asyncio.run(first_shot.retry(restored['id']))
    assert resumed['stage']=='queued' and resumed['scene_id'] != shot['scene_id']
    assert len([j for j in db.jobs(restored['id']) if j['status']=='queued']) == 1
    assert next(j for j in db.jobs(restored['id']) if j['status']=='queued')['kind'] == ('image' if legacy else 'video')
    assert first_shot.run_status(shot['project_id'])['stage']=='paused'
    production.pause(restored['id'])
    db.add_scene(restored['id'], 'An extra shot in the edit')
    edited = first_shot.run_status(restored['id'])
    assert not edited['retryable'] and 'Open in editor' in edited['message']
