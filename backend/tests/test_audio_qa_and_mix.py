import asyncio
import importlib
import json
import shutil

import pytest
from PIL import Image

from .test_editing import editor, export, timeline
from .test_foundation import connected
from studio.store import encode, now, uid


def _make_wav(ffmpeg, path, filter_expr, duration=2.0):
    import subprocess
    subprocess.run(
        [ffmpeg, '-y', '-v', 'error', '-f', 'lavfi', '-i', filter_expr, '-t', str(duration), '-ar', '48000', '-ac', '2', str(path)],
        check=True,
    )


def test_audio_qa_detects_clipped_blast_silence_and_role_gains(tmp_path, monkeypatch):
    ffmpeg = shutil.which('ffmpeg')
    if not ffmpeg:
        pytest.skip('FFmpeg required for audio QA measurement tests')
    media = importlib.import_module('studio.media')
    audio_qa = importlib.import_module('studio.audio_qa')
    monkeypatch.setattr(media, 'ROOT', tmp_path)
    monkeypatch.setattr(audio_qa, 'ROOT', tmp_path)
    (tmp_path / 'temp').mkdir(exist_ok=True)
    monkeypatch.setitem(media.settings, 'ffmpeg', ffmpeg)

    blast = tmp_path / 'blast.wav'
    silence = tmp_path / 'silence.wav'
    healthy = tmp_path / 'healthy.wav'
    _make_wav(ffmpeg, blast, 'anoisesrc=a=1.0:c=white:r=48000,volume=18dB', 2.0)
    _make_wav(ffmpeg, silence, 'anullsrc=r=48000:cl=stereo', 2.0)
    # FFmpeg sine outputs ~-21 dBFS natively; keep healthy tone near -20 LUFS.
    _make_wav(ffmpeg, healthy, 'sine=frequency=440:sample_rate=48000', 2.0)

    qa_blast = audio_qa.inspect_file(blast, 'effects', 2.0)
    assert qa_blast['passed'] is False
    assert any(i['code'] == 'clipped_blast' and i['severity'] == 'high' for i in qa_blast['issues'])

    qa_silence = audio_qa.inspect_file(silence, 'voiceover', 2.0)
    assert qa_silence['passed'] is False
    assert any(i['code'] == 'dead_silence' and i['severity'] == 'high' for i in qa_silence['issues'])
    assert audio_qa.gain_db_for_role(qa_silence, 'voiceover') == 0.0

    qa_ok = audio_qa.inspect_file(healthy, 'voiceover', 2.0)
    assert qa_ok['passed'] is True
    assert audio_qa.gain_db_for_role(qa_ok, 'voiceover') > 0
    assert audio_qa.gain_db_for_role(qa_ok, 'effects') < 0


def test_audio_engine_rejects_clipped_take_and_queues_retry(connected, tmp_path, monkeypatch):
    ffmpeg = shutil.which('ffmpeg')
    if not ffmpeg:
        pytest.skip('FFmpeg required for audio QA retry test')
    _, _, store = connected
    audio_engine = importlib.import_module('studio.audio_engine')
    audio_qa = importlib.import_module('studio.audio_qa')
    media = importlib.import_module('studio.media')
    provider_workers = importlib.import_module('studio.provider_workers')
    production = importlib.import_module('studio.production')

    monkeypatch.setattr(media, 'ROOT', tmp_path)
    monkeypatch.setattr(audio_qa, 'ROOT', tmp_path)
    monkeypatch.setitem(media.settings, 'ffmpeg', ffmpeg)
    monkeypatch.setitem(media.settings, 'ffprobe', shutil.which('ffprobe'))
    (tmp_path / 'temp').mkdir(exist_ok=True)
    (tmp_path / 'projects').mkdir(exist_ok=True)

    p = store.create_project('SFX QA Retry', mode='automatic')
    s = store.add_scene(p['id'], 'Blast', {'sound_effect': 'Steam burst'})
    work = tmp_path / 'worker_out'
    work.mkdir()
    _make_wav(ffmpeg, work / 'effects.wav', 'anoisesrc=a=1.0:c=white:r=48000,volume=18dB', 2.0)

    monkeypatch.setattr(audio_engine, 'installed_pack', lambda _k: ({'revision': 'r1', 'files': []}, {'root_id': 'root1'}, tmp_path))
    monkeypatch.setattr(audio_engine, 'runtime_record', lambda _k: {'manifest': encode({'hash': 'rt1'})})
    monkeypatch.setattr(audio_engine, 'fingerprint', lambda: 'hw1')
    monkeypatch.setattr(audio_engine, 'adapter_hash', lambda _k: 'ah1')
    monkeypatch.setattr(audio_engine, 'files_unchanged', lambda *a, **k: {})

    async def fake_run(job, runtime_id, inputs, timeout=1800):
        return {'files': [{'name': 'effects.wav'}]}, work

    monkeypatch.setattr(provider_workers, 'run', fake_run)
    snap = {
        'project_id': p['id'],
        'scene_id': s['id'],
        'pack_id': 'effects',
        'pack_revision': 'r1',
        'root_id': 'root1',
        'runtime_id': 'effects',
        'runtime_hash': 'rt1',
        'hardware': 'hw1',
        'adapter_hash': 'ah1',
        'inputs': {'prompt': 'Steam burst', 'seconds': 2, 'seed': 42},
        'role': 'effects',
        'resource_profile': {'gpu_free': 1, 'ram_free': 1},
        'setup_probe': False,
        'fingerprints': {},
        'automatic': True,
    }
    job = production.queue_snapshot('effects', snap, automatic=True)
    asyncio.run(audio_engine.execute(job, snap))

    asset = store.one("SELECT * FROM assets WHERE project_id=? AND kind='audio'", (p['id'],))
    meta = json.loads(asset['metadata'])
    assert meta['audio_qa']['passed'] is False
    assert meta['audio_qa_rejected'] is True
    retries = store.all("SELECT * FROM jobs WHERE project_id=? AND kind='effects' AND status='queued'", (p['id'],))
    assert len(retries) == 1
    retry_snap = json.loads(retries[0]['snapshot'])
    assert retry_snap['audio_qa_retry'] == 1
    assert retry_snap['inputs']['seed'] != 42


def test_lufs_calibrated_mix_sidechain_ducking_and_qa_report(editor):
    store, m, p, scenes, assets, root = editor
    audio_qa = importlib.import_module('studio.audio_qa')
    ffmpeg = shutil.which('ffmpeg')

    # Mute source clip tones so we measure the mixed stems cleanly.
    value = timeline(editor, audio_mode='mixed')
    muted_clips = [{**c, 'mute': True} for c in value['clips']]

    voice_wav = root / 'temp' / 'quiet_voice.wav'
    music_wav = root / 'temp' / 'loud_music.wav'
    sfx_wav = root / 'temp' / 'hot_sfx.wav'
    # Quiet voice (~-24 LUFS) vs loud music (~-10 LUFS) and hot SFX (~-8 LUFS).
    _make_wav(ffmpeg, voice_wav, 'sine=frequency=500:sample_rate=48000,volume=-3dB', 2.0)
    _make_wav(ffmpeg, music_wav, 'sine=frequency=220:sample_rate=48000,volume=11dB', 4.0)
    _make_wav(ffmpeg, sfx_wav, 'sine=frequency=880:sample_rate=48000,volume=13dB', 2.0)

    vo = m['media'].add_asset(p['id'], None, None, 'audio', voice_wav)
    mus = m['media'].add_asset(p['id'], None, None, 'audio', music_wav)
    sfx = m['media'].add_asset(p['id'], None, None, 'audio', sfx_wav)

    tracks = [
        {'id': uid(), 'asset_id': vo['id'], 'role': 'voiceover', 'start': 1.0, 'trim_in': 0, 'trim_out': 2.0, 'volume': 1.0, 'auto_level': True},
        {'id': uid(), 'asset_id': mus['id'], 'role': 'music', 'start': 0.0, 'trim_in': 0, 'trim_out': 4.0, 'volume': 1.0, 'duck': True, 'auto_level': True},
        {'id': uid(), 'asset_id': sfx['id'], 'role': 'effects', 'start': 0.0, 'trim_in': 0, 'trim_out': 2.0, 'volume': 1.0, 'duck': True, 'auto_level': True},
    ]
    m['exports'].save_timeline(p['id'], value['revision'], muted_clips, tracks, value['settings'])
    asset, path, _ = export(editor)
    meta = json.loads(asset['metadata'])

    report = meta.get('qa_report')
    assert report and report['passed'] is True
    assert report['sync']['overlaps'] == 0 and report['sync']['cutoff_lines'] == 0
    master = report['master']
    assert master and -16.5 <= master['lufs'] <= -11.5
    assert master['true_peak_db'] <= -0.3

    # Verify voiceover segment (1.3..2.7s) sits clearly louder than music-only tail (3.2..3.9s).
    vo_seg = root / 'temp' / 'vo_seg.wav'
    tail_seg = root / 'temp' / 'tail_seg.wav'
    m['media'].run_tool([ffmpeg, '-y', '-v', 'error', '-ss', '1.3', '-t', '1.4', '-i', str(path), '-vn', str(vo_seg)])
    m['media'].run_tool([ffmpeg, '-y', '-v', 'error', '-ss', '3.2', '-t', '0.7', '-i', str(path), '-vn', str(tail_seg)])
    vo_m = audio_qa.analyze_audio(vo_seg)
    tail_m = audio_qa.analyze_audio(tail_seg)
    assert vo_m['mean_db'] > tail_m['mean_db'] + 4.0


def test_voiceover_layout_prevents_overlaps_cutoffs_and_skips_rejected_sfx(connected, tmp_path, monkeypatch):
    _, _, store = connected
    autopilot = importlib.import_module('studio.autopilot')
    audio_qa = importlib.import_module('studio.audio_qa')
    script_audio = importlib.import_module('studio.script_audio')
    music_planning = importlib.import_module('studio.music_planning')
    exports = importlib.import_module('studio.exports')
    media = importlib.import_module('studio.media')
    monkeypatch.setattr(media, 'ROOT', tmp_path)
    monkeypatch.setattr(script_audio, 'db', store)
    monkeypatch.setattr(music_planning, 'db', store)
    monkeypatch.setattr(exports, 'db', store)
    (tmp_path / 'projects').mkdir(exist_ok=True)

    p = store.create_project('Tight Sync', mode='automatic', settings={'auto_audio': True, 'auto_captions': True, 'auto_export': False})
    scenes = []
    for idx in range(1, 5):
        s = store.add_scene(p['id'], f'Beat {idx}', {'image_prompt': 'Diner', 'video_prompt': 'Action', 'duration': 3, 'narration': f'Line number {idx} spoken briskly'})
        vid = uid()
        rel = f"projects/{p['id']}/v{idx}.mp4"
        (tmp_path / rel).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / rel).write_bytes(b'mp4')
        store.execute('INSERT INTO assets(id,project_id,scene_id,kind,path,sha256,metadata,created) VALUES(?,?,?,?,?,?,?,?)',
                      (vid, p['id'], s['id'], 'video', rel, f'v{idx}', encode({'duration': 3.0, 'audio_streams': 0}), now() + idx))
        store.execute('UPDATE scenes SET selected_video_id=? WHERE id=?', (vid, s['id']))
        scenes.append(s)

    exports.rebuild_timeline(p['id'])
    script_audio.migrate(store)
    cast = script_audio.add_cast(p['id'], 'Narrator')
    for idx, s in enumerate(scenes, 1):
        line = script_audio.save_line(p['id'], {'scene_id': s['id'], 'cast_id': cast['id'], 'text': s['body']['narration']})
        aid = uid()
        rel = f"projects/{p['id']}/vo{idx}.wav"
        (tmp_path / rel).write_bytes(b'wav')
        # 3.6s speech in a 3.0s scene (14.4s total > 12.0s video without bounded atempo).
        store.execute('INSERT INTO assets(id,project_id,scene_id,kind,path,sha256,metadata,created) VALUES(?,?,?,?,?,?,?,?)',
                      (aid, p['id'], s['id'], 'audio', rel, f'vo{idx}', encode({'duration': 3.6, 'role': 'voiceover', 'script_line_id': line['id'], 'script_revision': 1}), now() + idx))
        store.execute('UPDATE script_lines SET selected_asset_id=? WHERE id=?', (aid, line['id']))

    # Scene 1 has an older CLEAN sfx and a newer REJECTED sfx -> clean take must win!
    clean_rel = f"projects/{p['id']}/sfx_clean.wav"
    bad_rel = f"projects/{p['id']}/sfx_bad.wav"
    (tmp_path / clean_rel).write_bytes(b'wav')
    (tmp_path / bad_rel).write_bytes(b'wav')
    store.execute('INSERT INTO assets(id,project_id,scene_id,kind,path,sha256,metadata,created) VALUES(?,?,?,?,?,?,?,?)',
                  ('sfx-clean', p['id'], scenes[0]['id'], 'audio', clean_rel, 'sc1', encode({'duration': 3.0, 'role': 'effects', 'pack_id': 'effects'}), now() + 10))
    store.execute('INSERT INTO assets(id,project_id,scene_id,kind,path,sha256,metadata,created) VALUES(?,?,?,?,?,?,?,?)',
                  ('sfx-bad', p['id'], scenes[0]['id'], 'audio', bad_rel, 'sb1', encode({'duration': 3.0, 'role': 'effects', 'pack_id': 'effects', 'audio_qa_rejected': True}), now() + 20))

    autopilot.apply_automatic_audio_to_timeline(p['id'])
    tl = store.project(p['id'])['timeline']
    sync = audio_qa.audit_timeline_sync(tl['audio'], 12.0)
    assert sync['voiceover_count'] == 4
    assert sync['overlaps'] == 0
    assert sync['cutoff_lines'] == 0
    vo_tracks = [t for t in tl['audio'] if t.get('role') == 'voiceover']
    assert all(1.0 < t.get('speed', 1.0) <= 1.35 and t.get('auto_level') is True for t in vo_tracks)

    sfx_tracks = [t for t in tl['audio'] if t.get('role') == 'effects']
    assert len(sfx_tracks) == 1 and sfx_tracks[0]['asset_id'] == 'sfx-clean'
    assert sfx_tracks[0]['duck'] is True and sfx_tracks[0]['auto_level'] is True and sfx_tracks[0]['volume'] == 1.0


def test_technical_visual_qa_retries_frozen_video_and_batches_vlm_qa(editor, monkeypatch):
    store, m, p, scenes, assets, root = editor
    quality = importlib.import_module('studio.quality')
    monkeypatch.setattr(quality, 'db', store)
    monkeypatch.setattr(quality, 'ROOT', root)
    ffmpeg = shutil.which('ffmpeg')

    store.update_project(p['id'], p['revision'], {'mode': 'automatic', 'settings': {'qa_enabled': False, 'auto_export': False}})

    # Generate a completely static solid-blue MP4 (frozen motion -> max_frame_diff == 0.0).
    frozen_mp4 = root / 'temp' / 'frozen.mp4'
    m['media'].run_tool([ffmpeg, '-y', '-v', 'error', '-f', 'lavfi', '-i', 'color=c=blue:s=320x180:r=12:d=1.5', '-c:v', 'libx264', '-pix_fmt', 'yuv420p', str(frozen_mp4)])
    still_img = root / 'temp' / 'still.png'
    Image.new('RGB', (64, 64), (40, 120, 200)).save(still_img)
    still = m['media'].add_asset(p['id'], scenes[0]['id'], None, 'image', still_img, extra={'scene_revision_id': scenes[0]['revision_id']})
    store.execute('UPDATE scenes SET selected_image_id=? WHERE id=?', (still['id'], scenes[0]['id']))

    vid_snap = {
        'project_id': p['id'],
        'scene_id': scenes[0]['id'],
        'scene_revision_id': scenes[0]['revision_id'],
        'workflow_id': 'wan22-i2v',
        'source_asset_id': still['id'],
        'seed': 77,
        'width': 320,
        'height': 180,
        'frames': 17,
        'fps': 12,
        'automatic': True,
    }
    vid_job = m['production'].queue_snapshot('video', vid_snap, automatic=True)
    frozen_asset = m['media'].add_asset(p['id'], scenes[0]['id'], vid_job['id'], 'video', frozen_mp4, source_asset_id=still['id'], extra={'scene_revision_id': scenes[0]['revision_id']})
    monkeypatch.setattr(m['production'].registry, 'verified', lambda *a, **k: None)

    asyncio.run(m['production'].Dispatcher().complete(vid_job, [frozen_asset]))
    saved_meta = json.loads(store.one('SELECT metadata FROM assets WHERE id=?', (frozen_asset['id'],))['metadata'])
    assert saved_meta['technical_qa']['passed'] is False
    assert any(i['code'] == 'frozen_motion' for i in saved_meta['technical_qa']['issues'])
    assert store.one('SELECT approved FROM assets WHERE id=?', (frozen_asset['id'],))['approved'] == 0
    retries = store.all("SELECT * FROM jobs WHERE project_id=? AND kind='video' AND status='queued'", (p['id'],))
    assert len(retries) == 1 and json.loads(retries[0]['snapshot'])['technical_qa_retry'] == 1

    # Verify phase-batched VLM QA ordering: image -> image QA -> video -> video QA -> speech.
    p2 = store.create_project('Phase Order', mode='automatic')
    s2 = store.add_scene(p2['id'], 'S', {})
    store.execute('INSERT OR REPLACE INTO production_state VALUES(?,0,1)', (p2['id'],))
    j_speech = m['production'].queue_snapshot('speech', {'project_id': p2['id'], 'pack_id': 'voices-small', 'inputs': {'text': 'Hi'}}, automatic=True)
    j_vqa = m['production'].queue_snapshot('qa', {'project_id': p2['id'], 'scene_id': s2['id'], 'asset_id': frozen_asset['id'], 'asset_kind': 'video'}, automatic=True)
    j_vid = m['production'].queue_snapshot('video', {'project_id': p2['id'], 'scene_id': s2['id'], 'source_asset_id': still['id'], 'seed': 1, 'width': 320, 'height': 180, 'frames': 17, 'fps': 12}, automatic=True)
    j_iqa = m['production'].queue_snapshot('qa', {'project_id': p2['id'], 'scene_id': s2['id'], 'asset_id': still['id'], 'asset_kind': 'image'}, automatic=True)
    j_img = m['production'].queue_snapshot('image', {'project_id': p2['id'], 'scene_id': s2['id'], 'seed': 1, 'width': 320, 'height': 180}, automatic=True)

    # Cancel earlier retry job so only p2's 5 jobs compete.
    store.execute("UPDATE jobs SET status='cancelled' WHERE project_id=?", (p['id'],))
    disp = m['production'].Dispatcher()
    picked = []
    for _ in range(5):
        nxt = disp.next_job()
        assert nxt is not None
        picked.append((nxt['id'], nxt['kind']))
        store.execute("UPDATE jobs SET status='completed' WHERE id=?", (nxt['id'],))
    assert [jid for jid, _ in picked] == [j_img['id'], j_iqa['id'], j_vid['id'], j_vqa['id'], j_speech['id']]
