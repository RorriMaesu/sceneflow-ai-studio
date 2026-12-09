"""Regression tests for TV-show multi-character cast bible, dialogue banter, expressive TTS routing, and cast QA."""
import asyncio
import importlib
import json
import pytest

from .test_foundation import connected
from studio import audio_engine, audio_qa, autopilot, continuity, director, model_library, production, script_audio
from studio.store import encode, now


def test_character_normalization_assigns_distinct_voices_and_reuses_existing_cast():
    existing = [{'name': 'Maya', 'voice': 'Vivian', 'language': 'English', 'role': 'lead', 'appearance': 'Olive jacket'}]
    raw = [
        director.CharacterProfile(name='Maya', role='lead', appearance='Olive jacket', voice='Ryan'),
        director.CharacterProfile(name='Dex', role='foil', appearance='Round glasses', voice='Vivian'),
        director.CharacterProfile(name='Nora', role='boss', appearance='Red blazer', voice='Vivian'),
        director.CharacterProfile(name='dex', role='duplicate', appearance='Duplicate', voice='Aiden'),
    ]
    chars = director._normalize_plan_characters(raw, existing_cast=existing)
    assert [c.name for c in chars] == ['Maya', 'Dex', 'Nora']
    assert chars[0].voice == 'Vivian'  # Preserved existing cast voice
    assert len({c.voice for c in chars}) == 3  # Distinct voices guaranteed


def test_scene_dialogue_normalization_strips_quotes_and_redundant_narration():
    raw_scenes = [
        director.PlannedScene(
            title='Banter beat',
            summary='Maya confronts Dex',
            image_prompt='Medium two-shot in neon diner',
            video_prompt='Maya leans across counter',
            characters_on_screen=['Maya', 'Dex', 'maya'],
            dialogue=[
                director.DialogueLine(speaker='Maya', text='"Did you rewire the espresso machine again?"', delivery='Exasperated'),
                director.DialogueLine(speaker='Dex', text="'It asked nicely!'", delivery='Proud grin'),
                director.DialogueLine(speaker='Ghost', text='   ', delivery=''),
            ],
            narration='Maya confronts Dex about the espresso machine.',
            duration=5,
        ),
        director.PlannedScene(
            title='Silent sight gag',
            summary='Machine launches foam rocket',
            image_prompt='Wide shot of diner counter',
            video_prompt='Espresso nozzle shoots foam across ceiling',
            characters_on_screen=['Dex'],
            dialogue=[],
            narration='Stale narration that should vanish in dialogue mode.',
            duration=4,
        ),
    ]
    cleaned = director._normalize_plan_scenes(raw_scenes, audio_style='dialogue')
    assert cleaned[0].characters_on_screen == ['Maya', 'Dex']
    assert len(cleaned[0].dialogue) == 2
    assert cleaned[0].dialogue[0].text == 'Did you rewire the espresso machine again?'
    assert cleaned[0].dialogue[1].text == 'It asked nicely!'
    assert cleaned[0].narration == ''
    # Silent beat stays dialogue-free without falling back to stale narration
    assert cleaned[1].dialogue == []
    assert cleaned[1].narration == ''


def test_continuity_injects_on_screen_character_appearances_into_image_prompt():
    project = {
        'id': 'p1',
        'settings': {
            'style_guide': 'Warm 35mm neon sitcom cinematography',
            'characters': [
                {'name': 'Maya', 'appearance': 'Woman in her late 20s with messy dark bun and grease-stained olive apron'},
                {'name': 'Dex', 'appearance': 'Lanky guy with curly red hair, brass goggles, and retro varsity jacket'},
                {'name': 'Captain', 'appearance': 'Tall silver-haired inspector in navy trenchcoat'},
            ],
        },
        'scenes': [],
    }
    scene = {
        'id': 's1',
        'body': {
            'image_prompt': 'Medium two-shot across a chrome diner counter.',
            'characters_on_screen': ['Maya', 'Dex'],
        },
    }
    prompt, _, _ = continuity.visual_inputs(scene, project, 'image')
    assert 'On-screen character appearances:' in prompt
    assert 'Maya: Woman in her late 20s' in prompt
    assert 'Dex: Lanky guy with curly red hair' in prompt
    assert 'Captain' not in prompt


def test_plan_proposal_persists_cast_bible_and_syncs_cast_members(connected):
    _, _, db = connected
    director.migrate()
    script_audio.migrate(db)
    project = db.create_project('Chronos Diner Pilot', mode='automatic', settings={'audio_style': 'dialogue'})
    plan_body = {
        'title': 'Chronos Diner Pilot',
        'synopsis': 'Late-night diner chaos.',
        'style_guide': 'Warm neon sitcom lighting',
        'music_prompt': 'Upbeat funky jazz bass groove, instrumental',
        'characters': [
            {'name': 'Maya', 'role': 'lead', 'appearance': 'Olive apron, dark bun', 'personality': 'Sharp-witted', 'speech_style': 'Punchy', 'voice': 'Vivian', 'language': 'English'},
            {'name': 'Dex', 'role': 'foil', 'appearance': 'Curly hair, brass goggles', 'personality': 'Chaotic optimist', 'speech_style': 'Fast nerd banter', 'voice': 'Ryan', 'language': 'English'},
        ],
        'scenes': [
            {
                'title': 'Opening banter',
                'summary': 'Maya spots smoke from the espresso machine.',
                'image_prompt': 'Two-shot behind neon diner counter.',
                'video_prompt': 'Steam erupts as Maya glares at Dex.',
                'characters_on_screen': ['Maya', 'Dex'],
                'dialogue': [
                    {'speaker': 'Maya', 'text': 'Why is the cappuccino machine humming in Latin?', 'delivery': 'Deadpan disbelief'},
                    {'speaker': 'Dex', 'text': 'Technically that is ancient Aramaic, totally normal!', 'delivery': 'Cheerful defensive'},
                ],
                'sound_effect': 'Hissing espresso steam and metallic clank',
                'duration': 5,
            },
        ],
    }
    pid = director.add_proposal(project, 'job-plan', 'plan', plan_body)
    updated = director.apply_proposal(pid)
    assert len(updated['settings']['characters']) == 2
    cast = script_audio.view(project['id'])['cast']
    assert {c['name']: c['voice'] for c in cast} == {'Maya': 'Vivian', 'Dex': 'Ryan'}
    assert cast[0]['appearance'] == 'Olive apron, dark bun'


def test_autopilot_queues_multi_character_dialogue_and_skips_silent_beats(connected, monkeypatch):
    _, _, db = connected
    script_audio.migrate(db)
    monkeypatch.setattr(audio_engine, 'qualification', lambda pack: {'body': {'tested_seconds': 30}} if pack == 'voices-small' else None)
    queued = []
    monkeypatch.setattr(script_audio, 'queue_line', lambda pid, lid, automatic=False: queued.append((pid, lid, automatic)) or {'job_id': f'j-{lid}'})

    p = db.create_project(
        'Sitcom Test',
        mode='automatic',
        settings={
            'auto_audio': True,
            'audio_style': 'dialogue',
            'characters': [
                {'name': 'Maya', 'voice': 'Vivian', 'language': 'English'},
                {'name': 'Dex', 'voice': 'Ryan', 'language': 'English'},
            ],
        },
    )
    s1 = db.add_scene(p['id'], 'Scene 1', {
        'dialogue': [
            {'speaker': 'Maya', 'text': 'Hand me the wrench.', 'delivery': 'Urgent'},
            {'speaker': 'Dex', 'text': 'Which one, the lucky one?', 'delivery': 'Playful'},
        ],
        'duration': 5,
    })
    s2 = db.add_scene(p['id'], 'Silent sight gag', {'dialogue': [], 'narration': '', 'duration': 4})

    asyncio.run(autopilot.queue_automatic_audio(p['id']))
    lines = db.all('SELECT * FROM script_lines WHERE project_id=? ORDER BY line_order, created', (p['id'],))
    assert len(lines) == 2
    assert all(l['scene_id'] == s1['id'] for l in lines)
    assert [l['line_order'] for l in lines] == [0, 1]
    assert [l['delivery'] for l in lines] == ['Urgent', 'Playful']
    assert lines[0]['cast_id'] != lines[1]['cast_id']
    assert len(queued) == 2

    # Silent music mode must skip queueing speech altogether
    p_silent = db.create_project('Ambient Film', mode='automatic', settings={'auto_audio': True, 'audio_style': 'silent_music'})
    db.add_scene(p_silent['id'], 'Quiet Shot', {'dialogue': [{'speaker': 'Maya', 'text': 'Should not speak', 'delivery': ''}], 'duration': 4})
    queued.clear()
    asyncio.run(autopilot.queue_automatic_audio(p_silent['id']))
    assert not db.all('SELECT * FROM script_lines WHERE project_id=?', (p_silent['id'],))
    assert not queued


def test_voiceover_layout_banter_shares_scene_window_without_squishing_first_line():
    placed_rows = [
        {'id': 'l1', 'scene_id': 's1', 'metadata': json.dumps({'duration': 1.8})},
        {'id': 'l2', 'scene_id': 's1', 'metadata': json.dumps({'duration': 2.0})},
        {'id': 'l3', 'scene_id': 's2', 'metadata': json.dumps({'duration': 2.2})},
    ]
    scene_spans = {'s1': [0.0, 5.0], 's2': [5.0, 10.0]}
    layout = autopilot._plan_voiceover_layout(placed_rows, scene_spans, 10.0)
    assert layout[0]['start'] == pytest.approx(0.0)
    assert layout[0]['speed'] == pytest.approx(1.0)  # Must NOT be crushed to 1.22!
    assert layout[1]['start'] == pytest.approx(1.88, abs=0.02)  # 1.8 + 0.08 banter gap
    assert layout[1]['speed'] == pytest.approx(1.0)
    assert layout[2]['start'] == pytest.approx(5.0)
    assert layout[2]['start'] >= layout[1]['start'] + layout[1]['eff_dur']


def test_apply_automatic_audio_stamps_speaker_metadata_and_tv_captions(connected):
    _, _, db = connected
    script_audio.migrate(db)
    from studio import music_planning
    music_planning.migrate(db)
    from studio.exports import save_timeline

    # Multi-speaker TV episode -> SPEAKER: prefix in captions + speaker metadata on timeline tracks
    p = db.create_project('TV Banter', mode='automatic', settings={'auto_audio': True, 'auto_captions': True, 'audio_style': 'dialogue'})
    s1 = db.add_scene(p['id'], 'Scene 1', {'duration': 5})
    vid = 'vid-1'
    db.execute('INSERT INTO assets(id,project_id,scene_id,kind,metadata,created) VALUES(?,?,?,?,?,?)', (vid, p['id'], s1['id'], 'video', encode({'duration': 5.0}), now()))
    save_timeline(p['id'], 1, [{'id': 'c1', 'scene_id': s1['id'], 'asset_id': vid, 'trim_in': 0, 'trim_out': 5.0, 'speed': 1.0}], [], db.project(p['id'])['timeline']['settings'], automatic=True)

    c_maya = script_audio.add_cast(p['id'], 'Maya', voice='Vivian')
    c_dex = script_audio.add_cast(p['id'], 'Dex', voice='Ryan')
    l1 = script_audio.save_line(p['id'], {'scene_id': s1['id'], 'cast_id': c_maya['id'], 'text': 'Who unplugged the toaster?', 'line_order': 0})
    l2 = script_audio.save_line(p['id'], {'scene_id': s1['id'], 'cast_id': c_dex['id'], 'text': 'It was plotting against us.', 'line_order': 1})
    for line, dur in [(l1, 1.6), (l2, 1.8)]:
        aid = 'aud-' + line['id']
        db.execute('INSERT INTO assets(id,project_id,scene_id,kind,metadata,created) VALUES(?,?,?,?,?,?)', (aid, p['id'], s1['id'], 'audio', encode({'duration': dur, 'role': 'voiceover', 'script_line_id': line['id'], 'script_revision': 1}), now()))
        script_audio.apply_take({'id': 'job-' + line['id'], 'project_id': p['id']}, {'inputs': {'line_id': line['id'], 'line_revision': 1}}, {'id': aid})

    autopilot.apply_automatic_audio_to_timeline(p['id'])
    tl = db.project(p['id'])['timeline']
    vo = [t for t in tl['audio'] if t.get('role') == 'voiceover']
    assert len(vo) == 2
    assert {t.get('speaker') for t in vo} == {'Maya', 'Dex'}
    assert {t.get('speaker_voice') for t in vo} == {'Vivian', 'Ryan'}
    caps = music_planning.captions(p['id'])['items']
    assert [c['text'] for c in caps] == ['MAYA: Who unplugged the toaster?', 'DEX: It was plotting against us.']

    # Single-narrator episode -> unprefixed clean captions preserved
    p_narr = db.create_project('Docu Narrator', mode='automatic', settings={'auto_audio': True, 'auto_captions': True, 'audio_style': 'narration'})
    sn = db.add_scene(p_narr['id'], 'Scene 1', {'duration': 4})
    vid2 = 'vid-2'
    db.execute('INSERT INTO assets(id,project_id,scene_id,kind,metadata,created) VALUES(?,?,?,?,?,?)', (vid2, p_narr['id'], sn['id'], 'video', encode({'duration': 4.0}), now()))
    save_timeline(p_narr['id'], 1, [{'id': 'c2', 'scene_id': sn['id'], 'asset_id': vid2, 'trim_in': 0, 'trim_out': 4.0, 'speed': 1.0}], [], db.project(p_narr['id'])['timeline']['settings'], automatic=True)
    cn = script_audio.add_cast(p_narr['id'], 'Narrator', voice='Ryan')
    ln = script_audio.save_line(p_narr['id'], {'scene_id': sn['id'], 'cast_id': cn['id'], 'text': 'Dawn breaks over the quiet harbor.'})
    aidn = 'aud-' + ln['id']
    db.execute('INSERT INTO assets(id,project_id,scene_id,kind,metadata,created) VALUES(?,?,?,?,?,?)', (aidn, p_narr['id'], sn['id'], 'audio', encode({'duration': 2.0, 'role': 'voiceover', 'script_line_id': ln['id'], 'script_revision': 1}), now()))
    script_audio.apply_take({'id': 'job-' + ln['id'], 'project_id': p_narr['id']}, {'inputs': {'line_id': ln['id'], 'line_revision': 1}}, {'id': aidn})
    autopilot.apply_automatic_audio_to_timeline(p_narr['id'])
    caps_narr = music_planning.captions(p_narr['id'])['items']
    assert [c['text'] for c in caps_narr] == ['Dawn breaks over the quiet harbor.']


def test_expressive_voice_pack_routing_and_fallback(connected, monkeypatch):
    _, _, db = connected
    script_audio.migrate(db)
    pack = model_library.pack('voices-expressive')
    assert pack['repo'] == 'Qwen/Qwen3-TTS-12Hz-1.7B-CustomVoice'
    assert audio_engine.PROVIDERS['voices-expressive']['instructions'] is True

    p = db.create_project('Voice Routing')
    cast = script_audio.add_cast(p['id'], 'Maya', voice='Vivian')
    line = script_audio.save_line(p['id'], {'cast_id': cast['id'], 'text': 'Watch out!', 'delivery': 'Urgent whisper'})

    calls = []
    monkeypatch.setattr(audio_engine, 'queue_sound', lambda pid, pack_id, inputs, scene_id=None, **kw: calls.append((pack_id, inputs)) or {'job_id': 'j1'})

    # Case 1: voices-expressive ready -> routes there WITH delivery
    monkeypatch.setattr(audio_engine, 'pack_ready', lambda pack_id: pack_id == 'voices-expressive')
    script_audio.queue_line(p['id'], line['id'])
    assert calls[-1][0] == 'voices-expressive'
    assert calls[-1][1]['delivery'] == 'Urgent whisper'

    # Case 2: only voices-small ready -> routes to voices-small WITHOUT delivery
    monkeypatch.setattr(audio_engine, 'pack_ready', lambda pack_id: pack_id == 'voices-small')
    script_audio.queue_line(p['id'], line['id'])
    assert calls[-1][0] == 'voices-small'
    assert 'delivery' not in calls[-1][1]


def test_audio_qa_flags_single_speaker_dialogue_episode():
    planned_cast = [{'name': 'Maya', 'voice': 'Vivian'}, {'name': 'Dex', 'voice': 'Ryan'}]
    single_speaker_tracks = [
        {'id': 't1', 'role': 'voiceover', 'speaker': 'Narrator', 'start': 0.0, 'trim_in': 0.0, 'trim_out': 2.0, 'speed': 1.0},
        {'id': 't2', 'role': 'voiceover', 'speaker': 'Narrator', 'start': 3.0, 'trim_in': 0.0, 'trim_out': 2.0, 'speed': 1.0},
    ]
    res_bad = audio_qa.audit_timeline_sync(single_speaker_tracks, 6.0, audio_style='dialogue', planned_characters=planned_cast)
    assert res_bad['speaker_count'] == 1
    assert any(i['code'] == 'single_speaker_dialogue' for i in res_bad['issues'])

    multi_speaker_tracks = [
        {'id': 't1', 'role': 'voiceover', 'speaker': 'Maya', 'start': 0.0, 'trim_in': 0.0, 'trim_out': 2.0, 'speed': 1.0},
        {'id': 't2', 'role': 'voiceover', 'speaker': 'Dex', 'start': 2.2, 'trim_in': 0.0, 'trim_out': 2.0, 'speed': 1.0},
    ]
    res_ok = audio_qa.audit_timeline_sync(multi_speaker_tracks, 6.0, audio_style='dialogue', planned_characters=planned_cast)
    assert res_ok['speaker_count'] == 2
    assert not any(i['code'] == 'single_speaker_dialogue' for i in res_ok['issues'])


def test_cast_patch_and_default_audio_style_endpoints(connected):
    client, headers, db = connected
    p = db.create_project('Cast API Test')
    created = client.post(
        f"/api/projects/{p['id']}/cast",
        json={'name': 'Maya', 'voice': 'Vivian', 'role': 'lead', 'appearance': 'Blue coat'},
        headers=headers,
    )
    assert created.status_code == 200
    cid = created.json()['id']
    patched = client.patch(
        f"/api/projects/{p['id']}/cast/{cid}",
        json={'voice': 'Serena', 'appearance': 'Olive jacket, red scarf', 'personality': 'Dry wit'},
        headers=headers,
    )
    assert patched.status_code == 200
    assert patched.json()['voice'] == 'Serena'
    assert patched.json()['appearance'] == 'Olive jacket, red scarf'

    ok = client.patch('/api/settings', json={'default_audio_style': 'dialogue'}, headers=headers)
    assert ok.status_code == 200
    assert ok.json()['default_audio_style'] == 'dialogue'
    bad = client.patch('/api/settings', json={'default_audio_style': 'opera'}, headers=headers)
    assert bad.status_code == 422


def test_tv_audio_bundle_quote_and_start_skips_ready_packs(connected, tmp_path, monkeypatch):
    from studio import storage, tool_setup
    client, headers, _ = connected
    root_path = tmp_path / 'bundle-root'
    root_path.mkdir()
    monkeypatch.setattr(storage, 'checked_root', lambda _rid: root_path)
    monkeypatch.setattr(storage, 'role_folder', lambda _role: root_path)
    monkeypatch.setattr(storage, 'require_space', lambda _p, _b: None)

    monkeypatch.setattr(
        model_library,
        'list_packs',
        lambda: [
            {'id': 'voices-expressive', 'state': 'needs_download'},
            {'id': 'music', 'state': 'ready'},
            {'id': 'effects', 'state': 'needs_download'},
        ],
    )
    quoted = []
    def fake_quote(pack_id, session):
        qid = f'q-{pack_id}'
        quoted.append(pack_id)
        return {
            'id': qid,
            'pack_id': pack_id,
            'runtime_id': 'speech' if pack_id == 'voices-expressive' else 'effects',
            'model_download_bytes': 1000,
            'program_download_bytes_upper': 500,
            'models': [{'pack_id': pack_id, 'root_id': 'r1', 'download_bytes': 1000}],
            'program': {'root_id': 'r1', 'download_bytes_upper': 500},
        }
    started = []
    monkeypatch.setattr(tool_setup, 'quote', fake_quote)
    monkeypatch.setattr(tool_setup, 'start', lambda qid, session, confirm: started.append((qid, confirm)) or {'id': f's-{qid}', 'status': 'queued'})

    r_quote = client.post('/api/setup/tools/bundle/tv-audio/quote', json={}, headers=headers)
    assert r_quote.status_code == 200
    body = r_quote.json()
    assert body['already_ready'] is False
    assert body['ready_packs'] == ['music']
    assert quoted == ['voices-expressive', 'effects']
    assert body['download_bytes_upper'] == 3000

    r_reject = client.post('/api/setup/tools/bundle', json={'quote_id': body['id'], 'confirm': False}, headers=headers)
    assert r_reject.status_code == 422

    r_start = client.post('/api/setup/tools/bundle', json={'quote_id': body['id'], 'confirm': True}, headers=headers)
    assert r_start.status_code == 200
    assert started == [('q-voices-expressive', True), ('q-effects', True)]

