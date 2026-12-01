import importlib
import json
import shutil
import zipfile

import pytest
from PIL import Image

from studio.store import Conflict,Store,encode,uid


@pytest.fixture
def editor(tmp_path,monkeypatch):
    if not shutil.which('ffmpeg') or not shutil.which('ffprobe'):
        pytest.skip('FFmpeg and FFprobe are needed for media integration tests')
    store=Store(tmp_path/'editing.sqlite')
    modules={n:importlib.import_module('studio.'+n) for n in ['exports','editing_export','media','production','bundles','storage']}
    for module in modules.values():
        monkeypatch.setattr(module,'db',store)
        if hasattr(module,'ROOT'):monkeypatch.setattr(module,'ROOT',tmp_path)
    for name in ['temp','projects','backups']:(tmp_path/name).mkdir()
    monkeypatch.setitem(modules['media'].settings,'ffmpeg',shutil.which('ffmpeg'))
    monkeypatch.setitem(modules['media'].settings,'ffprobe',shutil.which('ffprobe'))
    modules['production'].migrate()
    p=store.create_project('Labeled fixture');scenes=[];assets=[]
    for color,freq in [('red',500),('green',1000),('blue',1500)]:
        s=store.add_scene(p['id'],color);scenes.append(s);path=tmp_path/'temp'/(color+'.mp4')
        modules['media'].run_tool([shutil.which('ffmpeg'),'-y','-v','error','-f','lavfi','-i',f'color=c={color}:s=320x180:r=12:d=2','-f','lavfi','-i',f'sine=frequency={freq}:sample_rate=48000:duration=2','-shortest','-c:v','libx264','-threads','1','-pix_fmt','yuv420p','-c:a','aac',str(path)])
        a=modules['media'].add_asset(p['id'],s['id'],None,'video',path);assets.append(a)
    return store,modules,store.project(p['id']),scenes,assets,tmp_path


def timeline(editor,transition='cut',audio_mode='preserve',loop='none',repeats=1):
    store,m,p,scenes,assets,_=editor
    order=[2,0]
    clips=[{'id':uid(),'asset_id':assets[i]['id'],'scene_id':scenes[i]['id'],'trim_in':0,'trim_out':2,'speed':1,'volume':1,'transition':'inherit'} for i in order]
    settings={'width':320,'height':180,'fps':12,'codec':'h264','crf':18,'fit':'pad','audio_mode':audio_mode,'transition':transition,'transition_duration':.25,'loop':loop,'repeats':repeats}
    return m['exports'].save_timeline(p['id'],p['timeline']['revision'],clips,[],settings)


def export(editor):
    store,m,p,*_=editor
    job=m['exports'].queue_export(p['id'])
    m['exports'].execute_export(job,json.loads(job['snapshot']))
    asset=store.one("SELECT * FROM assets WHERE job_id=? AND kind='export'",(job['id'],))
    return asset,m['media'].asset_path(asset['id']),job


def test_export_order_audio_and_frozen_snapshot(editor):
    store,m,p,scenes,assets,root=editor
    value=timeline(editor)
    job=m['exports'].queue_export(p['id']);snapshot=json.loads(job['snapshot'])
    m['exports'].save_timeline(p['id'],value['revision'],list(reversed(value['clips'])),[],value['settings'])
    m['exports'].execute_export(job,snapshot)
    asset=store.one("SELECT * FROM assets WHERE job_id=? AND kind='export'",(job['id'],));path=m['media'].asset_path(asset['id']);info=m['media'].probe(path)
    assert info['audio_streams']==1 and info['audio'][0]['channels']==2 and info['audio'][0]['sample_rate']=='48000'
    assert abs(info['duration']-4)<.2
    for at,expected in [(.2,2),(2.5,0)]:
        frame=root/'temp'/f'frame{at}.png'
        m['media'].run_tool([shutil.which('ffmpeg'),'-y','-v','error','-ss',str(at),'-i',str(path),'-frames:v','1',str(frame)])
        with Image.open(frame) as image:
            rgb=image.convert('RGB').getpixel((160,90));assert rgb[expected]>180 and min(rgb)<40
    m['exports'].execute_export(job,snapshot)
    assert store.one("SELECT COUNT(*) n FROM assets WHERE job_id=?",(job['id'],))['n']==1


@pytest.mark.parametrize('transition,loop,repeats',[('fade','none',1),('fade_black','fade_black',2),('dissolve','crossfade',2)])
def test_transitions_loops_and_silent_exports_decode(editor,transition,loop,repeats):
    timeline(editor,transition,'silent',loop,repeats)
    asset,path,_=export(editor);meta=json.loads(asset['metadata'])
    assert meta['audio_streams']==0 and abs(meta['duration']-meta['expected_duration'])<.25


def test_imported_audio_mix_trim_fades_and_ducking(editor):
    store,m,p,scenes,assets,root=editor
    value=timeline(editor,audio_mode='mixed')
    audio_path=root/'temp'/'tone.wav';m['media'].run_tool([shutil.which('ffmpeg'),'-y','-v','error','-f','lavfi','-i','sine=frequency=440:duration=3',str(audio_path)])
    audio=m['media'].add_asset(p['id'],None,None,'audio',audio_path)
    tracks=[{'id':uid(),'asset_id':audio['id'],'role':'music','trim_in':0,'trim_out':3,'start':0,'volume':.5,'fade_in':.1,'fade_out':.1,'duck':True},{'id':uid(),'asset_id':audio['id'],'role':'voiceover','trim_in':0,'trim_out':1,'start':1,'volume':.4}]
    m['exports'].save_timeline(p['id'],value['revision'],value['clips'],tracks,value['settings'])
    asset,path,_=export(editor)
    assert m['media'].probe(path)['audio_streams']==1


def test_changed_source_hash_blocks_frozen_export(editor):
    store,m,p,scenes,assets,_=editor;timeline(editor)
    job=m['exports'].queue_export(p['id']);path=m['media'].asset_path(assets[2]['id'])
    with path.open('ab') as file:file.write(b'changed')
    with pytest.raises(ValueError,match='changed on disk'):m['exports'].execute_export(job,json.loads(job['snapshot']))


def test_backup_restore_uses_new_ids_and_never_resumes_work(editor):
    store,m,p,scenes,assets,root=editor;timeline(editor)
    reference_path=root/'temp'/'reference.png';Image.new('RGB',(64,64),'blue').save(reference_path)
    reference=m['media'].add_asset(p['id'],None,None,'image',reference_path,extra={'role':'visual_reference'})
    store.update_project(p['id'],p['revision'],{'settings':{'reference_asset_ids':[reference['id']]}})
    store.update_scene(scenes[0]['id'],scenes[0]['revision'],body={'reference_asset_ids':[reference['id']],'ending_asset_id':reference['id']})
    m['media'].select_asset(assets[0]['id'],True)
    bundle=m['bundles'].create_bundle(p['id']);restored=m['bundles'].restore_bundle(root/'backups'/bundle['filename'])
    assert restored['id']!=p['id'] and restored['mode']=='hybrid'
    assert len(restored['scenes'])==3
    restored_reference=restored['settings']['reference_asset_ids'][0]
    assert restored_reference!=reference['id']
    assert store.one('SELECT project_id FROM assets WHERE id=?',(restored_reference,))['project_id']==restored['id']
    assert restored['scenes'][0]['body']['reference_asset_ids']==[restored_reference]
    assert restored['scenes'][0]['body']['ending_asset_id']==restored_reference
    assert set(s['id'] for s in restored['scenes']).isdisjoint(s['id'] for s in scenes)
    for scene in restored['scenes']:
        for asset in scene['assets']:
            assert m['media'].asset_path(asset['id']).is_file()
    assert m['production'].state(restored['id'])['paused']==1
    assert store.project(p['id'])['title']==p['title']


def test_bundle_path_escape_rejected_before_writing(editor):
    store,m,p,scenes,assets,root=editor
    attack=root/'temp'/'attack.zip'
    with zipfile.ZipFile(attack,'w') as archive:
        archive.writestr('../escape.txt','bad');archive.writestr('manifest.json','{}')
    with pytest.raises(ValueError,match='Unsafe'):m['bundles'].restore_bundle(attack)


def test_editing_preview_freezes_smaller_picture_without_resuming_production(editor):
    store,m,p,scenes,assets,root=editor
    value=timeline(editor);config={**value['settings'],'width':1920,'height':1080,'fps':30}
    m['exports'].save_timeline(p['id'],value['revision'],value['clips'],[],config)
    m['production'].pause(p['id'],True)
    job=m['exports'].queue_export(p['id'],preview=True);snapshot=json.loads(job['snapshot'])
    assert snapshot['timeline']['settings']['width']==640 and snapshot['timeline']['settings']['height']==360
    assert snapshot['is_editing_preview'] and store.project(p['id'])['timeline']['settings']['width']==1920
    assert m['production'].state(p['id'])['paused']==1
    assert m['production'].Dispatcher().next_job()['id']==job['id']
    m['exports'].execute_export(job,snapshot)
    asset=store.one('SELECT metadata FROM assets WHERE job_id=?',(job['id'],));info=json.loads(asset['metadata'])
    assert info['is_editing_preview'] and info['validation']=='decoded_and_probed' and info['audio_streams']==1


def test_one_frame_at_sixty_fps_survives_the_rendered_preview(editor):
    store,modules,project,*_=editor
    value=timeline(editor)
    clip={**value['clips'][0],'trim_out':1/60}
    modules['exports'].save_timeline(project['id'],value['revision'],[clip],[],
        {**value['settings'],'fps':60,'audio_mode':'silent'})
    for preview in (False,True):
        job=modules['exports'].queue_export(project['id'],preview=preview)
        modules['exports'].execute_export(job,json.loads(job['snapshot']))
        row=store.one('SELECT metadata FROM assets WHERE job_id=?',(job['id'],))
        meta=json.loads(row['metadata'])
        assert (meta['frames'],meta['fps'])==(1,60)


def test_missing_delivery_reuses_one_repair_job_and_its_original_edit(editor):
    from concurrent.futures import ThreadPoolExecutor
    store,modules,project,*_=editor
    value=timeline(editor)
    asset,path,job=export(editor)
    modules['production'].update_job(job['id'],'completed')
    exports=modules['exports']
    assert exports.export_file_status(asset)=='available'
    assert exports.queue_export(project['id'])['id']==job['id']
    path.rename(path.with_name('moved.mp4'))
    assert exports.export_file_status(asset)=='missing'
    def queue(index):
        if index%2:return exports.recreate_export(asset['id'])['id']
        return exports.queue_export(project['id'])['id']
    with ThreadPoolExecutor(max_workers=4) as workers:
        repairs=set(workers.map(queue,range(8)))
    assert len(repairs)==1 and job['id'] not in repairs
    repair=store.one('SELECT * FROM jobs WHERE id=?',(repairs.pop(),))
    assert json.loads(repair['snapshot'])==json.loads(job['snapshot'])
    exports.save_timeline(project['id'],value['revision'],list(reversed(value['clips'])),[],value['settings'])
    exports.execute_export(repair,json.loads(repair['snapshot']))
    modules['production'].update_job(repair['id'],'completed')
    assert exports.recreate_export(asset['id'])['id']==repair['id']
    restored=store.one('SELECT * FROM assets WHERE job_id=?',(repair['id'],))
    assert exports.export_file_status(restored)=='available'
    assert json.loads(restored['metadata'])['timeline_revision']==value['revision']


def test_waveform_is_bounded_and_rechecks_source_hash_before_cache(editor,monkeypatch):
    store,m,p,scenes,assets,root=editor
    module=importlib.import_module('studio.insights');monkeypatch.setattr(module,'ROOT',root);monkeypatch.setattr(module,'db',store)
    wave=module.waveform(assets[0]);assert 1<=len(wave['peaks'])<=256
    assert 1.9<wave['duration']<2.2 and max(wave['peaks'])>0
    assert module.waveform(assets[0])==wave
    with m['media'].asset_path(assets[0]['id']).open('ab') as file:file.write(b'changed')
    with pytest.raises(ValueError,match='changed on disk'):module.waveform(assets[0])


def test_waveform_covers_sound_after_ten_minutes_and_can_seek_to_it(editor,monkeypatch):
    store, modules, project, scenes, _, root = editor
    media = modules['media']
    insights = importlib.import_module('studio.insights')
    monkeypatch.setattr(insights, 'db', store)
    path = root / 'temp' / 'late-cue.flac'
    media.run_tool([shutil.which('ffmpeg'), '-y', '-v', 'error', '-f', 'lavfi', '-i',
                    'sine=frequency=440:sample_rate=8000:duration=1', '-af', 'adelay=605000',
                    str(path)])
    track = media.add_asset(project['id'], scenes[0]['id'], None, 'audio', path)
    overview = insights.waveform(track)
    assert overview['duration'] == 606 and not overview['truncated']
    assert 0 < len(overview['peaks']) <= 256 and overview['peaks'][-1] > .05
    tile = insights.waveform(track, 10)
    assert (tile['start'], tile['span']) == (600, 6)
    assert tile['peaks'][0] == 0 and tile['peaks'][-1] > .05
    with pytest.raises(ValueError, match='inside the source'):
        insights.waveform(track, 11)


def test_failure_policy_partial_export_is_labeled_and_idempotent(editor,monkeypatch):
    import asyncio
    store,m,p,scenes,assets,root=editor
    store.update_project(p['id'],1,{'mode':'automatic','settings':{'failure_policy':'partial'}})
    m['production'].state(p['id']);store.execute('UPDATE production_state SET paused=0,auto_run=1 WHERE project_id=?',(p['id'],))
    store.execute('INSERT INTO production_runs VALUES(?,?,NULL,0)',(p['id'],0))
    job=m['production'].queue_snapshot('image',{'project_id':p['id'],'scene_id':scenes[1]['id']},automatic=True);m['production'].update_job(job['id'],'failed')
    first={**assets[0],'approved':1};monkeypatch.setattr(m['production'],'current_video',lambda scene:first if scene['id']==scenes[0]['id'] else None)
    dispatcher=m['production'].Dispatcher();asyncio.run(dispatcher.maybe_partial(p['id']));asyncio.run(dispatcher.maybe_partial(p['id']))
    exports=[j for j in store.jobs(p['id']) if j['kind']=='export'];assert len(exports)==1
    assert exports[0]['snapshot']['timeline']['settings']['partial']
    m['exports'].execute_export(store.one('SELECT * FROM jobs WHERE id=?',(exports[0]['id'],)),exports[0]['snapshot'])
    assert json.loads(store.one("SELECT metadata FROM assets WHERE kind='export'")['metadata'])['partial']
    assert not (root/'escape.txt').exists()


def test_sidecar_audio_follows_the_exact_clip_job(editor):
    store,m,p,scenes,assets,root=editor
    silent=root/'temp'/'source-silent.mp4'
    m['media'].run_tool([shutil.which('ffmpeg'),'-y','-v','error','-i',str(m['media'].asset_path(assets[0]['id'])),'-an','-c:v','copy',str(silent)])
    video=m['media'].add_asset(p['id'],scenes[0]['id'],None,'video',silent)
    tone=root/'temp'/'source-audio.wav';m['media'].run_tool([shutil.which('ffmpeg'),'-y','-v','error','-f','lavfi','-i','sine=frequency=600:duration=2',str(tone)])
    audio=m['media'].add_asset(p['id'],scenes[0]['id'],None,'audio',tone)
    for asset in [video,audio]:store.execute('UPDATE assets SET job_id=? WHERE id=?',('exact-source-job',asset['id']))
    clip={'id':uid(),'asset_id':video['id'],'audio_asset_id':audio['id'],'scene_id':scenes[0]['id'],'trim_in':.5,'trim_out':1.5,'speed':.5}
    config={'width':320,'height':180,'fps':12,'audio_mode':'preserve','transition':'cut','loop':'none','repeats':1}
    m['exports'].save_timeline(p['id'],1,[clip],[],config)
    asset,path,job=export(editor)
    info=m['media'].probe(path)
    assert info['audio_streams']==1 and abs(info['duration']-2)<.2


def test_restart_stops_only_the_owned_export_worker(editor,monkeypatch):
    import asyncio,os,psutil,subprocess
    store,m,p,scenes,assets,root=editor
    monkeypatch.setattr(importlib.import_module('studio.director'),'db',store)
    job=m['production'].queue_snapshot('export',{'project_id':p['id'],'title':'Frozen export'})
    m['production'].update_job(job['id'],'running')
    directory=root/'temp'/('export-'+job['id']);directory.mkdir()
    binary=shutil.which('ffmpeg');process=subprocess.Popen([binary,'-y','-v','error','-re','-f','lavfi','-i','color=c=red:s=64x64:r=12','-t','60','-c:v','libx264','-threads','1',str(directory/'owned.mp4')],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,creationflags=0x08000000 if os.name=='nt' else 0)
    (directory/'worker.json').write_text(encode({'pid':process.pid,'created':psutil.Process(process.pid).create_time(),'binary':str(__import__('pathlib').Path(binary).resolve())}),encoding='utf-8')
    async def run():
        dispatcher=m['production'].Dispatcher();await dispatcher.start();await dispatcher.stop()
    try:
        asyncio.run(run());process.wait(timeout=5)
        assert store.one('SELECT status FROM jobs WHERE id=?',(job['id'],))['status']=='queued'
    finally:
        if process.poll() is None:process.kill();process.wait(timeout=5)
