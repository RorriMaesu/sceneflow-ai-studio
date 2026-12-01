import hashlib
import json
import shutil
import subprocess
from array import array
from types import SimpleNamespace

import pytest

from .test_editing import editor, export, timeline
from studio import audio_windows, editing_export, render_cache, storage
from studio.store import uid


def samples(path):
    values=array('f')
    values.frombytes(subprocess.check_output([shutil.which('ffmpeg'),'-v','error','-i',str(path),
            '-vn','-ar','48000','-ac','1','-f','f32le','-']))
    return values


def test_audio_windows_preserve_fades_ducking_and_reuse_unaffected_cues(editor,monkeypatch):
    db,modules,p,_,_,root=editor
    recording=root/'tone.wav'
    editing_export.ffmpeg(['-f','lavfi','-i','sine=frequency=480:sample_rate=48000:duration=4',str(recording)])
    source=hashlib.sha256(recording.read_bytes()).hexdigest()
    tracks=[{'source_sha256':source,'trim_out':4.,'volume':1.,'fade_in':1.5,'fade_out':1.5,'duck':True,'role':'music'},
            {'source_sha256':source,'trim_out':.5,'start':1.25,'volume':0.,'role':'voiceover'}]
    cache=render_cache.RenderCache({'id':'audio-window-fixture'},db,{})
    def windows(cues):
        return audio_windows.overlay_windows(cues,4.,cache,root,lambda _:recording,editing_export.ffmpeg,editing_export.filter_file_option)
    reference=samples(windows(tracks)[0])
    monkeypatch.setattr(audio_windows,'WINDOW_SAMPLES',48000)
    chunks=windows(tracks)
    mixed=array('f')
    for chunk in chunks:mixed.extend(samples(chunk))
    assert len(reference)==len(mixed)==4*48000
    # Include both sides of window edges. Duck switching is evaluated by FFmpeg per audio packet.
    for t in (.2,.99,1.01,1.29,1.6,1.99,2.01,2.99,3.01,3.8):
        i=round(t*48000)
        assert max(abs(reference[n]-mixed[n]) for n in range(i,i+100)) < .001
    quiet=max(abs(x) for x in mixed[70000:70100])
    loud=max(abs(x) for x in mixed[99000:99100])
    assert quiet < .4*loud
    before=cache.stats['audio_reused']
    changed=windows([*tracks,{'source_sha256':source,'trim_out':.1,'start':3.8,'volume':.25,'role':'effects'}])
    assert changed[:3]==chunks[:3] and changed[3]!=chunks[3]
    assert cache.stats['audio_reused']-before==3


def test_sparse_flac_late_cue_is_audible(editor):
    db,_,_,_,_,root=editor
    source=root/'late.flac'
    editing_export.ffmpeg(['-f','lavfi','-i','sine=frequency=440:sample_rate=8000:duration=1',
                           '-af','adelay=605000','-c:a','flac',str(source)])
    track={'source_sha256':render_cache.digest(source),'trim_in':600.,'trim_out':606.,'role':'voiceover'}
    cache=render_cache.RenderCache({'id':'recording-fixture'},db,{})
    path=audio_windows.overlay_windows([track],6,cache,root,lambda _:source,editing_export.ffmpeg,editing_export.filter_file_option)[0]
    actual=samples(path)
    assert len(actual)==6*48000
    assert max(map(abs,actual[:4*48000])) < .001
    assert max(map(abs,actual[5*48000+1000:])) > .05


def test_final_mix_and_mux_resume_after_interrupted_publication(editor,monkeypatch):
    db,m,p,_,_,root=editor
    cut=timeline(editor,audio_mode='mixed')
    source=root/'music.wav'
    editing_export.ffmpeg(['-f','lavfi','-i','sine=frequency=440:duration=4',str(source)])
    music=m['media'].add_asset(p['id'],None,None,'audio',source)
    m['exports'].save_timeline(p['id'],cut['revision'],cut['clips'],
                               [{'id':uid(),'asset_id':music['id'],'trim_out':4,'role':'music'}],cut['settings'])
    job=m['exports'].queue_export(p['id']);snap=json.loads(job['snapshot'])
    def interrupt(*args,**kwargs):raise RuntimeError('interrupted publication')
    with monkeypatch.context() as patch:
        patch.setattr(editing_export,'add_asset',interrupt)
        with pytest.raises(RuntimeError,match='interrupted'):editing_export.execute(job,snap)
    folder=storage.export_folder(job['id'])
    assert (folder/'delivery.mp4.checkpoint.json').exists()
    editing_export.execute(job,snap)
    meta=json.loads(db.one('SELECT metadata FROM assets WHERE job_id=?',(job['id'],))['metadata'])
    assert meta['render_cache']['mix_resumed'] and meta['render_cache']['mux_resumed']
    assert meta['render_cache']['audio_reused']>=1
    assert not (folder/'delivery.mp4').exists() and not (folder/'mix.m4a').exists()


def test_compatible_finished_sequences_stream_copy_with_exact_frame_count(editor):
    db,m,p,_,_,_=editor
    timeline(editor,audio_mode='preserve')
    source,_,_=export(editor)
    meta=json.loads(source['metadata'])
    clip={'id':uid(),'asset_id':source['id'],'source_sha256':source['sha256'],'scene_id':None,
          'trim_in':0,'trim_out':meta['frames']/meta['fps'],'transition':'cut','volume':1}
    config=meta['export_settings']
    snap={'project_id':p['id'],'title':'Assembled','master_sequences':[{'asset_id':source['id']}],
          'timeline_revision':1,'timeline':{'settings':config,'clips':[clip,{**clip,'id':uid()}],'audio':[]}}
    job=m['production'].queue_snapshot('master_export',snap)
    editing_export.execute(job,snap)
    asset=db.one('SELECT id,metadata FROM assets WHERE job_id=?',(job['id'],))
    result=json.loads(asset['metadata'])
    assert result['render_cache']['master_video_stream_copy']
    assert result['frames']==2*meta['frames'] and result['duration']==meta['frames']/meta['fps']*2
    streams=json.loads(subprocess.check_output([shutil.which('ffprobe'),'-v','error','-show_streams',
                       '-of','json',str(m['media'].asset_path(asset['id']))]))['streams']
    assert all(float(s['start_time'])==0 and float(s['duration'])==result['duration'] for s in streams)


def test_shared_volume_shortfall_preserves_sources_and_completed_sections(editor,monkeypatch):
    db,m,p,_,assets,_=editor
    timeline(editor,audio_mode='preserve')
    job=m['exports'].queue_export(p['id'])
    snap=json.loads(job['snapshot'])
    require=storage.require_volume_space
    # Let normalization finish, then simulate a volume with only enough space for
    # either the staged movie or its durable copy. Both have to coexist.
    def limited(allocations):
        checks=[]
        with monkeypatch.context() as patch:
            patch.setattr(storage,'identity',lambda folder:'one-volume')
            patch.setattr(storage,'require_space',lambda folder,size:checks.append(size))
            require(allocations)
        assert len(allocations)==2 and checks==[sum(size for _,size in allocations)]
        free=max(size for _,size in allocations)
        usage=SimpleNamespace(free=free)
        with monkeypatch.context() as patch:
            patch.setitem(storage.settings,'disk_reserve_gb',0)
            patch.setattr(storage.shutil,'disk_usage',lambda folder:usage)
            require(allocations)
    with monkeypatch.context() as patch:
        patch.setattr(storage,'require_volume_space',limited)
        with pytest.raises(ValueError,match='Not enough space'):editing_export.execute(job,snap)
    assert not db.one("SELECT id FROM assets WHERE job_id=? AND kind='export'",(job['id'],))
    assert all(render_cache.digest(m['media'].asset_path(a['id']))==a['sha256'] for a in assets)
    editing_export.execute(job,snap)
    result=json.loads(db.one('SELECT metadata FROM assets WHERE job_id=?',(job['id'],))['metadata'])
    assert result['render_cache']['reused']>=2
