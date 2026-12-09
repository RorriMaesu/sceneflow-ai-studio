import asyncio
import importlib
import json

import httpx
import pytest
from PIL import Image

from .test_foundation import connected
from studio.store import encode, now, uid


def _save_job_image(path, job, color='red'):
    snap = job['snapshot']
    if isinstance(snap, str):
        snap = json.loads(snap)
    Image.new('RGB', (snap['width'], snap['height']), color).save(path)


def _register_builtin_workflows(store):
    from studio.adapters import BUILTINS, DUMMY, graph_hash, qwen_graph, wan_graph
    for original in BUILTINS:
        entry = {
            **original,
            'status': 'ready',
            'reasons': [],
            'tested': False,
            'graph': (
                qwen_graph(DUMMY, 'test')
                if original['task'] == 'text_to_image'
                else wan_graph(DUMMY, 'test', 'example.png')
            ),
        }
        entry['workflow_hash'] = graph_hash(entry['graph'])
        store.execute('INSERT OR REPLACE INTO workflow_registry VALUES(?,?,?)', (entry['id'], encode(entry), now()))


def _comfy_object_info():
    return {
        'UNETLoader': {'input': {'required': {'unet_name': [['qwen_image_2.1_int8_convrot.safetensors', 'wan2.2_i2v_high_noise_14B_fp8_scaled.safetensors', 'wan2.2_i2v_low_noise_14B_fp8_scaled.safetensors']], 'weight_dtype': [['default']]}}},
        'CLIPLoader': {'input': {'required': {'clip_name': [['qwen3vl_8b_int8_convrot.safetensors', 'umt5_xxl_fp8_e4m3fn_scaled.safetensors']], 'type': [['qwen_image', 'wan']], 'device': [['default']]}}},
        'TextEncodeQwenImage21': {'input': {'required': {'clip': ['CLIP'], 'prompt': ['STRING'], 'negative_prompt': ['STRING'], 'resolution': ['INT'], 'images': ['IMAGE']}}},
        'VAELoader': {'input': {'required': {'vae_name': [['qwen_image_2.1_vae_bf16.safetensors', 'wan_2.1_vae.safetensors']]}}},
        'EmptyLatentImage': {'input': {'required': {'width': ['INT'], 'height': ['INT'], 'batch_size': ['INT']}}},
        'KSampler': {'input': {'required': {'model': ['MODEL'], 'seed': ['INT'], 'steps': ['INT'], 'cfg': ['FLOAT'], 'sampler_name': [['euler']], 'scheduler': [['simple']], 'positive': ['CONDITIONING'], 'negative': ['CONDITIONING'], 'latent_image': ['LATENT'], 'denoise': ['FLOAT']}}},
        'VAEDecode': {'input': {'required': {'samples': ['LATENT'], 'vae': ['VAE']}}},
        'SaveImage': {'output_node': True, 'input': {'required': {'images': ['IMAGE'], 'filename_prefix': ['STRING']}}},
        'LoadImage': {'input': {'required': {'image': [['example.png']]}}},
        'CLIPTextEncode': {'input': {'required': {'clip': ['CLIP'], 'text': ['STRING']}}},
        'WanImageToVideo': {'input': {'required': {'positive': ['CONDITIONING'], 'negative': ['CONDITIONING'], 'vae': ['VAE'], 'width': ['INT'], 'height': ['INT'], 'length': ['INT'], 'batch_size': ['INT'], 'start_image': ['IMAGE']}}},
        'CreateVideo': {'input': {'required': {'images': ['IMAGE'], 'fps': ['INT']}}},
        'SaveVideo': {'output_node': True, 'input': {'required': {'video': ['VIDEO'], 'filename_prefix': ['STRING'], 'format': [['mp4']], 'codec': [['h264']]}}},
        'LoraLoaderModelOnly': {'input': {'required': {'model': ['MODEL'], 'lora_name': [['wan2.2_i2v_lightx2v_4steps_lora_v1_high_noise.safetensors', 'wan2.2_i2v_lightx2v_4steps_lora_v1_low_noise.safetensors']], 'strength_model': ['FLOAT']}}},
        'ModelSamplingSD3': {'input': {'required': {'model': ['MODEL'], 'shift': ['FLOAT']}}},
        'KSamplerAdvanced': {'input': {'required': {'model': ['MODEL'], 'positive': ['CONDITIONING'], 'negative': ['CONDITIONING'], 'latent_image': ['LATENT'], 'add_noise': [['enable', 'disable']], 'noise_seed': ['INT'], 'steps': ['INT'], 'cfg': ['FLOAT'], 'sampler_name': [['euler']], 'scheduler': [['simple']], 'start_at_step': ['INT'], 'end_at_step': ['INT'], 'return_with_leftover_noise': [['enable', 'disable']]}}},
        'ImageScale': {'input': {'required': {'image': ['IMAGE'], 'upscale_method': [['lanczos']], 'width': ['INT'], 'height': ['INT'], 'crop': [['disabled']]}}},
        'ImageToMask': {'input': {'required': {'image': ['IMAGE'], 'channel': [['red']]}}},
        'VAEEncode': {'input': {'required': {'pixels': ['IMAGE'], 'vae': ['VAE']}}},
        'SetLatentNoiseMask': {'input': {'required': {'samples': ['LATENT'], 'mask': ['MASK']}}},
        'ImageCompositeMasked': {'input': {'required': {'destination': ['IMAGE'], 'source': ['IMAGE'], 'x': ['INT'], 'y': ['INT'], 'resize_source': ['BOOLEAN'], 'mask': ['MASK']}}},
        'WanFirstLastFrameToVideo': {'input': {'required': {'positive': ['CONDITIONING'], 'negative': ['CONDITIONING'], 'vae': ['VAE'], 'width': ['INT'], 'height': ['INT'], 'length': ['INT'], 'batch_size': ['INT'], 'start_image': ['IMAGE'], 'end_image': ['IMAGE']}}},
    }


def _mock_ollama_plan(monkeypatch, director_mod, adapters_mod, comfy_online=True):
    plan_payload = {
        'title': 'Midnight Train',
        'synopsis': 'Two shots at the station.',
        'style_guide': 'Cool blue moonlight.',
        'scenes': [
            {
                'title': 'Platform',
                'summary': 'Empty station.',
                'image_prompt': 'Wide shot of an empty misty train platform at midnight.',
                'video_prompt': 'Mist drifts slowly across the platform lights.',
                'duration': 3,
            },
            {
                'title': 'Arrival',
                'summary': 'Train arrives.',
                'image_prompt': 'Headlight beam cutting through dark fog along steel tracks.',
                'video_prompt': 'A silver passenger train glides gently into frame.',
                'duration': 3,
            },
        ],
    }

    def ollama_handler(request):
        path = request.url.path
        if path == '/api/tags':
            return httpx.Response(200, json={'models': [{'name': 'qwen3:8b', 'size': 4 * 1024 ** 3}]})
        if path == '/api/show':
            return httpx.Response(200, json={'capabilities': ['completion']})
        if path == '/api/ps':
            return httpx.Response(200, json={'models': []})
        if path == '/api/chat':
            return httpx.Response(200, json={'message': {'content': json.dumps(plan_payload)}})
        if path == '/api/generate':
            return httpx.Response(200, json={'done': True})
        if path == '/queue':
            if not comfy_online:
                raise httpx.ConnectError('ComfyUI offline')
            return httpx.Response(200, json={'queue_running': [], 'queue_pending': []})
        if path == '/history':
            return httpx.Response(200, json={})
        if path == '/object_info':
            if not comfy_online:
                raise httpx.ConnectError('ComfyUI offline')
            return httpx.Response(200, json=_comfy_object_info())
        raise AssertionError('Unexpected URL ' + path)

    real_client = httpx.AsyncClient
    factory = lambda **kw: real_client(transport=httpx.MockTransport(ollama_handler), **kw)
    monkeypatch.setattr(director_mod.httpx, 'AsyncClient', factory)
    monkeypatch.setattr(adapters_mod.httpx, 'AsyncClient', factory)
    monkeypatch.setattr(director_mod, 'resources', lambda: {'gpu': {'free': 14 * 1024 ** 3, 'total': 16 * 1024 ** 3}})


def test_plan_auto_continue_discovers_workflows_on_fresh_db_and_preserves_completed_plan(connected, monkeypatch):
    client, headers, store = connected
    director_mod = importlib.import_module('studio.director')
    adapters_mod = importlib.import_module('studio.adapters')
    production_mod = importlib.import_module('studio.production')
    monkeypatch.setattr(adapters_mod.registry, 'info', {})
    assert not adapters_mod.registry.list()
    _mock_ollama_plan(monkeypatch, director_mod, adapters_mod, comfy_online=True)

    p = client.post('/api/projects', json={'title': 'Train', 'brief': 'Midnight train.', 'mode': 'automatic'}, headers=headers).json()
    res = client.post(
        f"/api/projects/{p['id']}/plan",
        json={'model': 'qwen3:8b', 'scene_count': 2, 'auto_apply': True, 'auto_continue': True},
        headers=headers,
    )
    assert res.status_code == 200, res.text
    plan_job_id = res.json()['job_id']
    assert production_mod.state(p['id'])['paused'] == 0
    assert production_mod.state(p['id'])['auto_run'] == 1

    asyncio.run(production_mod.Dispatcher().execute(store.one('SELECT * FROM jobs WHERE id=?', (plan_job_id,))))
    assert store.one('SELECT status FROM jobs WHERE id=?', (plan_job_id,))['status'] == 'completed'
    assert len(store.scenes(p['id'])) == 2
    image_jobs = [j for j in store.jobs(p['id']) if j['kind'] == 'image']
    assert len(image_jobs) == 2 and all(j['status'] == 'queued' and j['snapshot']['automatic'] for j in image_jobs)


def test_plan_auto_continue_handoff_failure_keeps_plan_completed_and_records_blocker(connected, monkeypatch):
    client, headers, store = connected
    director_mod = importlib.import_module('studio.director')
    adapters_mod = importlib.import_module('studio.adapters')
    production_mod = importlib.import_module('studio.production')
    monkeypatch.setattr(adapters_mod.registry, 'info', {})
    _mock_ollama_plan(monkeypatch, director_mod, adapters_mod, comfy_online=False)

    p = client.post('/api/projects', json={'title': 'Train offline', 'brief': 'Midnight train.', 'mode': 'automatic'}, headers=headers).json()
    plan_job_id = client.post(
        f"/api/projects/{p['id']}/plan",
        json={'model': 'qwen3:8b', 'scene_count': 2, 'auto_apply': True, 'auto_continue': True},
        headers=headers,
    ).json()['job_id']

    asyncio.run(production_mod.Dispatcher().execute(store.one('SELECT * FROM jobs WHERE id=?', (plan_job_id,))))
    assert store.one('SELECT status FROM jobs WHERE id=?', (plan_job_id,))['status'] == 'completed'
    assert len(store.scenes(p['id'])) == 2
    assert production_mod.state(p['id'])['paused'] == 1
    run = store.one('SELECT reason FROM production_runs WHERE project_id=?', (p['id'],))
    assert run and 'could not start rendering' in run['reason']


def test_produce_all_preflights_video_constraints_and_finalize_never_corrupts_completed_still(connected, tmp_path, monkeypatch):
    client, headers, store = connected
    production_mod = importlib.import_module('studio.production')
    media_mod = importlib.import_module('studio.media')
    monkeypatch.setattr(media_mod, 'ROOT', tmp_path)
    (tmp_path / 'projects').mkdir(exist_ok=True)
    _register_builtin_workflows(store)

    # 1. Resolution > 832x480 rejected upfront before queuing any still jobs.
    p = store.create_project('Too large', mode='automatic', settings={'width': 1280, 'height': 720})
    s = store.add_scene(p['id'], 'One', {'image_prompt': 'A bright lantern', 'video_prompt': 'Lantern sways'})
    with pytest.raises(ValueError, match='Resolution'):
        production_mod.produce(p['id'], 'all')
    assert store.jobs(p['id']) == []
    assert production_mod.state(p['id'])['auto_run'] == 0

    # 2. Missing video_prompt rejected upfront before queuing any still jobs.
    p2 = store.create_project('Missing motion', mode='automatic')
    s2 = store.add_scene(p2['id'], 'One', {'image_prompt': 'A bright lantern', 'video_prompt': ''})
    with pytest.raises(ValueError, match='motion'):
        production_mod.produce(p2['id'], 'all')
    assert store.jobs(p2['id']) == []

    # 3. If downstream video queuing breaks during finalize AFTER still completed, still remains completed.
    p3 = store.create_project('Runtime break', mode='automatic', settings={'auto_export': False})
    s3 = store.add_scene(p3['id'], 'One', {'image_prompt': 'A bright lantern', 'video_prompt': 'Lantern sways'})
    production_mod.produce(p3['id'], 'all')
    img_job = store.one("SELECT * FROM jobs WHERE project_id=? AND kind='image'", (p3['id'],))
    img_path = tmp_path / 'still.png'
    _save_job_image(img_path, img_job, 'red')
    asset = media_mod.add_asset(p3['id'], s3['id'], img_job['id'], 'image', img_path, extra={'scene_revision_id': s3['revision_id']})
    # Sabotage video workflow after image rendered.
    store.execute("UPDATE workflow_registry SET body=json_set(body,'$.status','unavailable') WHERE id='wan22-i2v'")
    production_mod.update_job(img_job['id'], 'completed', progress=1, finished=now())
    asyncio.run(production_mod.Dispatcher().finalize(store.one('SELECT * FROM jobs WHERE id=?', (img_job['id'],)), asset))
    assert store.one('SELECT status FROM jobs WHERE id=?', (img_job['id'],))['status'] == 'completed'
    assert production_mod.state(p3['id'])['paused'] == 1
    assert 'could not queue video' in store.one('SELECT reason FROM production_runs WHERE project_id=?', (p3['id'],))['reason']


def test_qa_review_and_continue_failure_policy_surface_blockers_without_stalling(connected, tmp_path, monkeypatch):
    client, headers, store = connected
    production_mod = importlib.import_module('studio.production')
    quality_mod = importlib.import_module('studio.quality')
    media_mod = importlib.import_module('studio.media')
    monkeypatch.setattr(media_mod, 'ROOT', tmp_path)
    (tmp_path / 'projects').mkdir(exist_ok=True)
    _register_builtin_workflows(store)

    # Case A: QA returns "review" in Autopilot -> marks asset metadata + sets production_runs.reason.
    p = store.create_project('QA review', mode='automatic', settings={'qa_enabled': True, 'qa_auto': True, 'qa_regenerate': True})
    s = store.add_scene(p['id'], 'Lantern', {'image_prompt': 'Lantern', 'video_prompt': 'Flickers'})
    production_mod.produce(p['id'], 'all')
    img_job = store.one("SELECT * FROM jobs WHERE project_id=? AND kind='image'", (p['id'],))
    img_path = tmp_path / 'still.png'
    _save_job_image(img_path, img_job, 'blue')
    asset = media_mod.add_asset(p['id'], s['id'], img_job['id'], 'image', img_path, extra={'scene_revision_id': s['revision_id']})
    production_mod.update_job(img_job['id'], 'completed', progress=1, finished=now())

    snap = {'allow_actions': True, 'asset_id': asset['id'], 'scene_revision_id': s['revision_id'], 'qa_policy': {'qa_rubric': 'balanced', 'qa_regenerate': True, 'max_retries': 2}}
    review_result = {
        'overall_score': 0.6, 'prompt_adherence': 0.6, 'visual_quality': 0.7, 'character_consistency': 0.6,
        'issues': [{'severity': 'medium', 'description': 'Ambiguous prop'}],
        'recommendation': 'review', 'confidence': 'moderate', 'explanation': 'Needs human check.',
    }
    asyncio.run(quality_mod.apply_result(asset, {'id': 'qa-1'}, snap, review_result))
    updated_asset = store.one('SELECT metadata FROM assets WHERE id=?', (asset['id'],))
    assert json.loads(updated_asset['metadata'])['qa_needs_review'] is True
    run = store.one('SELECT reason FROM production_runs WHERE project_id=?', (p['id'],))
    assert run and 'Lantern' in run['reason'] and 'review' in run['reason']

    # Case B: failure_policy="continue" with 2 scenes -> 1 failed + 1 completed video -> surfaces reason, then retry exports.
    p2 = store.create_project('Continue blocker', mode='automatic', settings={'failure_policy': 'continue', 'auto_export': True})
    s1 = store.add_scene(p2['id'], 'Opening', {'image_prompt': 'A', 'video_prompt': 'A moves'})
    s2 = store.add_scene(p2['id'], 'Ending', {'image_prompt': 'B', 'video_prompt': 'B moves'})
    production_mod.produce(p2['id'], 'all')
    jobs = {j['scene_id']: j for j in store.jobs(p2['id'])}
    production_mod.update_job(jobs[s1['id']]['id'], 'failed', error='GPU glitch', finished=now())
    asyncio.run(production_mod.Dispatcher().failure_policy(store.one('SELECT * FROM jobs WHERE id=?', (jobs[s1['id']]['id'],))))

    # Finish s2 image + video
    s2_img_path = tmp_path / 's2.png'
    _save_job_image(s2_img_path, jobs[s2['id']], 'green')
    s2_still = media_mod.add_asset(p2['id'], s2['id'], jobs[s2['id']]['id'], 'image', s2_img_path, extra={'scene_revision_id': s2['revision_id']})
    production_mod.update_job(jobs[s2['id']]['id'], 'completed', progress=1, finished=now())
    asyncio.run(production_mod.Dispatcher().finalize(store.one('SELECT * FROM jobs WHERE id=?', (jobs[s2['id']]['id'],)), s2_still))
    vid_job = store.one("SELECT * FROM jobs WHERE scene_id=? AND kind='video'", (s2['id'],))
    vid_snap = json.loads(vid_job['snapshot'])
    s2_vid_path = tmp_path / 's2.mp4'
    s2_vid_path.write_bytes(b'fake-mp4')
    real_verify = media_mod.verify
    monkeypatch.setattr(media_mod, 'verify', lambda path, kind: {'width': vid_snap['width'], 'height': vid_snap['height'], 'fps': 16, 'frames': 49, 'duration': 3.0} if kind == 'video' else real_verify(path, kind))
    s2_clip = media_mod.add_asset(p2['id'], s2['id'], vid_job['id'], 'video', s2_vid_path, source_asset_id=s2_still['id'], extra={'scene_revision_id': s2['revision_id']})
    production_mod.update_job(vid_job['id'], 'completed', progress=1, finished=now())
    asyncio.run(production_mod.Dispatcher().finalize(store.one('SELECT * FROM jobs WHERE id=?', (vid_job['id'],)), s2_clip))

    run2 = store.one('SELECT reason FROM production_runs WHERE project_id=?', (p2['id'],))
    assert run2 and 'Opening' in run2['reason'] and 'failed' in run2['reason']
    assert not store.all("SELECT * FROM jobs WHERE project_id=? AND kind='export'", (p2['id'],))


def test_candidates_and_qa_modes_avoid_waste_stranding_and_duplicate_videos(connected, tmp_path, monkeypatch):
    _, _, store = connected
    production_mod = importlib.import_module('studio.production')
    quality_mod = importlib.import_module('studio.quality')
    media_mod = importlib.import_module('studio.media')
    monkeypatch.setattr(media_mod, 'ROOT', tmp_path)
    (tmp_path / 'projects').mkdir(exist_ok=True)
    _register_builtin_workflows(store)

    # 1. qa_enabled=False with candidates=3, video_attempts=3 only queues 1 still and 1 video in Autopilot.
    p1 = store.create_project('No waste', mode='automatic', settings={'candidates': 3, 'video_attempts': 3, 'qa_enabled': False, 'auto_export': False})
    s1 = store.add_scene(p1['id'], 'Single', {'image_prompt': 'Red boat', 'video_prompt': 'Boat glides'})
    production_mod.produce(p1['id'], 'all')
    img_jobs = [j for j in store.jobs(p1['id']) if j['kind'] == 'image']
    assert len(img_jobs) == 1
    img_path = tmp_path / 'boat.png'
    _save_job_image(img_path, img_jobs[0], 'red')
    boat = media_mod.add_asset(p1['id'], s1['id'], img_jobs[0]['id'], 'image', img_path, extra={'scene_revision_id': s1['revision_id']})
    production_mod.update_job(img_jobs[0]['id'], 'completed', progress=1, finished=now())
    asyncio.run(production_mod.Dispatcher().finalize(store.one('SELECT * FROM jobs WHERE id=?', (img_jobs[0]['id'],)), boat))
    assert len([j for j in store.jobs(p1['id']) if j['kind'] == 'video']) == 1

    # 2. qa_image_mode='selected' promotes candidate 1 when candidate 0 fails QA.
    p2 = store.create_project('Selected fallback', mode='automatic', settings={'candidates': 2, 'qa_enabled': True, 'qa_auto': True, 'qa_image_mode': 'selected', 'qa_model': 'vision', 'qa_regenerate': False})
    s2 = store.add_scene(p2['id'], 'Scene', {'image_prompt': 'Bridge', 'video_prompt': 'Water flows'})
    production_mod.produce(p2['id'], 'all')
    c_jobs = sorted([j for j in store.jobs(p2['id']) if j['kind'] == 'image'], key=lambda j: j['snapshot']['candidate_index'])
    assert len(c_jobs) == 2
    async def fake_details(model, client=None):
        return {'name': model, 'size': 2 * 1024 ** 3, 'capabilities': ['vision']}
    monkeypatch.setattr(quality_mod, 'model_details', fake_details)
    c0_path = tmp_path / 'c0.png'
    _save_job_image(c0_path, c_jobs[0], 'red')
    a0 = media_mod.add_asset(p2['id'], s2['id'], c_jobs[0]['id'], 'image', c0_path, extra={'scene_revision_id': s2['revision_id']})
    a1 = media_mod.add_asset(p2['id'], s2['id'], c_jobs[1]['id'], 'image', c0_path, extra={'scene_revision_id': s2['revision_id']})
    production_mod.update_job(c_jobs[0]['id'], 'completed', progress=1, finished=now())
    production_mod.update_job(c_jobs[1]['id'], 'completed', progress=1, finished=now())
    asyncio.run(quality_mod.queue_review(a0['id'], 'vision', automatic=True))
    qa0 = store.one("SELECT * FROM jobs WHERE project_id=? AND kind='qa'", (p2['id'],))
    production_mod.update_job(qa0['id'], 'completed', progress=1, finished=now())
    qa0 = store.one('SELECT * FROM jobs WHERE id=?', (qa0['id'],))
    fail_res = {'overall_score': 0.3, 'prompt_adherence': 0.3, 'visual_quality': 0.4, 'character_consistency': 0.3, 'issues': [{'severity': 'high', 'description': 'Bad'}], 'recommendation': 'regenerate', 'confidence': 'high', 'explanation': 'Bad'}
    store.execute('INSERT INTO qa VALUES(?,?,?,?,?)', (uid(), a0['id'], 'vision', encode({**fail_res, 'asset_id': a0['id'], 'scene_revision_id': s2['revision_id']}), now()))
    asyncio.run(quality_mod.apply_result(a0, qa0, json.loads(qa0['snapshot']), fail_res))
    qa_jobs = store.all("SELECT * FROM jobs WHERE project_id=? AND kind='qa'", (p2['id'],))
    assert len(qa_jobs) == 2 and json.loads(qa_jobs[1]['snapshot'])['asset_id'] == a1['id']

    # 3. qa_image_mode='every' waits for both candidates and queues ONE video for highest score (0.92).
    p3 = store.create_project('Every dedup', mode='automatic', settings={'candidates': 2, 'qa_enabled': True, 'qa_auto': True, 'qa_image_mode': 'every', 'qa_model': 'vision', 'auto_export': False})
    s3 = store.add_scene(p3['id'], 'Scene', {'image_prompt': 'Tower', 'video_prompt': 'Clouds drift'})
    production_mod.produce(p3['id'], 'all')
    e_jobs = sorted([j for j in store.jobs(p3['id']) if j['kind'] == 'image'], key=lambda j: j['snapshot']['candidate_index'])
    e0_path = tmp_path / 'e0.png'
    _save_job_image(e0_path, e_jobs[0], 'blue')
    b0 = media_mod.add_asset(p3['id'], s3['id'], e_jobs[0]['id'], 'image', e0_path, extra={'scene_revision_id': s3['revision_id']})
    b1 = media_mod.add_asset(p3['id'], s3['id'], e_jobs[1]['id'], 'image', e0_path, extra={'scene_revision_id': s3['revision_id']})
    for j in e_jobs:
        production_mod.update_job(j['id'], 'completed', progress=1, finished=now())
    q0 = asyncio.run(quality_mod.queue_review(b0['id'], 'vision', automatic=True))
    q1 = asyncio.run(quality_mod.queue_review(b1['id'], 'vision', automatic=True))
    acc_075 = {'overall_score': 0.75, 'prompt_adherence': 0.8, 'visual_quality': 0.8, 'character_consistency': 0.8, 'issues': [], 'recommendation': 'accept', 'confidence': 'high', 'explanation': 'Good'}
    acc_092 = {'overall_score': 0.92, 'prompt_adherence': 0.95, 'visual_quality': 0.9, 'character_consistency': 0.92, 'issues': [], 'recommendation': 'accept', 'confidence': 'high', 'explanation': 'Great'}
    production_mod.update_job(q0['id'], 'completed', progress=1, finished=now())
    q0 = store.one('SELECT * FROM jobs WHERE id=?', (q0['id'],))
    store.execute('INSERT INTO qa VALUES(?,?,?,?,?)', (uid(), b0['id'], 'vision', encode({**acc_075, 'asset_id': b0['id'], 'scene_revision_id': s3['revision_id']}), now()))
    asyncio.run(quality_mod.apply_result(b0, q0, json.loads(q0['snapshot']) if isinstance(q0['snapshot'], str) else q0['snapshot'], acc_075))
    # q1 is still queued -> no video queued yet!
    assert store.all("SELECT * FROM jobs WHERE project_id=? AND kind='video'", (p3['id'],)) == []
    production_mod.update_job(q1['id'], 'completed', progress=1, finished=now())
    q1 = store.one('SELECT * FROM jobs WHERE id=?', (q1['id'],))
    store.execute('INSERT INTO qa VALUES(?,?,?,?,?)', (uid(), b1['id'], 'vision', encode({**acc_092, 'asset_id': b1['id'], 'scene_revision_id': s3['revision_id']}), now()))
    asyncio.run(quality_mod.apply_result(b1, q1, json.loads(q1['snapshot']) if isinstance(q1['snapshot'], str) else q1['snapshot'], acc_092))
    videos = store.all("SELECT * FROM jobs WHERE project_id=? AND kind='video'", (p3['id'],))
    assert len(videos) == 1 and json.loads(videos[0]['snapshot'])['source_asset_id'] == b1['id']
    assert store.scene(s3['id'])['selected_image_id'] == b1['id']


def test_resource_broker_uses_actual_ollama_model_size_instead_of_11gib_floor(connected, monkeypatch):
    _, _, store = connected
    rb = importlib.import_module('studio.resource_broker')
    rb.migrate()
    namespace = 'Local\\SceneFlow-autopilot-test-' + uid()
    actual_lock = rb.DeviceLock
    monkeypatch.setattr(rb, 'DeviceLock', lambda: actual_lock(namespace))
    monkeypatch.setattr(rb, 'resources', lambda: {
        'gpu': {'free': 9 * rb.GIB, 'used': 7 * rb.GIB, 'total': 16 * rb.GIB},
        'ram_available': 20 * rb.GIB, 'ram_used': 10 * rb.GIB,
        'commit_limit': 64 * rb.GIB, 'commit_total': 20 * rb.GIB,
    })
    monkeypatch.setattr(rb.runtime_installer if hasattr(rb, 'runtime_installer') else importlib.import_module('studio.runtime_installer'), 'busy_reason', lambda: None)
    monkeypatch.setattr(importlib.import_module('studio.provider_workers'), 'active_reason', lambda _id: None)

    def ollama_tags(request):
        if request.url.path == '/queue':
            return httpx.Response(200, json={'queue_running': [], 'queue_pending': []})
        if request.url.path == '/history':
            return httpx.Response(200, json={})
        if request.url.path == '/api/ps':
            return httpx.Response(200, json={'models': []})
        if request.url.path == '/api/tags':
            return httpx.Response(200, json={'models': [{'name': 'small:4b', 'size': int(4.5 * rb.GIB)}, {'name': 'huge:32b', 'size': 9 * rb.GIB}]})
        raise AssertionError('Unexpected ' + request.url.path)

    real_client = httpx.AsyncClient
    monkeypatch.setattr(rb.httpx, 'AsyncClient', lambda **kw: real_client(transport=httpx.MockTransport(ollama_tags), **kw))

    p = store.create_project('Broker sizing')
    small_id, big_id = uid(), uid()
    store.execute('INSERT INTO jobs(id,project_id,kind,status,snapshot,dependencies,created) VALUES(?,?,?,?,?,?,?)', (small_id, p['id'], 'plan', 'queued', encode({'model': 'small:4b'}), '[]', now()))
    store.execute('INSERT INTO jobs(id,project_id,kind,status,snapshot,dependencies,created) VALUES(?,?,?,?,?,?,?)', (big_id, p['id'], 'plan', 'queued', encode({'model': 'huge:32b'}), '[]', now()))

    async def run():
        broker = rb.ResourceBroker()
        assert await broker.acquire(store.one('SELECT * FROM jobs WHERE id=?', (small_id,))) is None
        await broker.release()
        reason = await broker.acquire(store.one('SELECT * FROM jobs WHERE id=?', (big_id,)))
        assert reason and 'graphics memory' in reason
    asyncio.run(run())


def test_autopilot_readiness_start_resume_and_mode_switch_routes(connected, tmp_path, monkeypatch):
    client, headers, store = connected
    autopilot_mod = importlib.import_module('studio.autopilot')
    adapters_mod = importlib.import_module('studio.adapters')
    production_mod = importlib.import_module('studio.production')
    monkeypatch.setattr(importlib.import_module('studio.storage'), 'ROOT', tmp_path)
    _register_builtin_workflows(store)

    async def fake_discover():
        return adapters_mod.registry.list()
    monkeypatch.setattr(adapters_mod.registry, 'discover', fake_discover)
    monkeypatch.setattr(autopilot_mod.comfy_setup, 'probe', lambda _addr: asyncio.sleep(0, result={'system': {'comfyui_version': '1.0'}, 'devices': [{'name': 'NVIDIA RTX 5060 Ti', 'vram_total': 16 * autopilot_mod.GIB}]}))
    async def fake_engine_status(**_kw):
        return {'models': [], 'download_bytes': 0}
    monkeypatch.setattr(autopilot_mod.comfy_setup, 'engine_status', fake_engine_status)
    monkeypatch.setattr(autopilot_mod, 'resources', lambda: {'gpu': {'name': 'RTX', 'free': 14 * autopilot_mod.GIB, 'total': 16 * autopilot_mod.GIB}, 'ram_total': 32 * autopilot_mod.GIB, 'ram_available': 24 * autopilot_mod.GIB})
    monkeypatch.setattr(autopilot_mod, 'services', lambda _refresh=False: asyncio.sleep(0, result={'comfy': {'connected': True}, 'ollama': {'connected': True, 'models': [{'name': 'qwen3:8b'}]}}))
    monkeypatch.setattr(autopilot_mod, 'executable', lambda kind: kind)
    director_mod = importlib.import_module('studio.director')
    monkeypatch.setattr(director_mod, 'llm_models', lambda: asyncio.sleep(0, result=[{'name': 'qwen3:8b', 'size': 4 * autopilot_mod.GIB, 'capabilities': ['completion']}]))
    monkeypatch.setattr(director_mod, 'model_details', lambda m, c=None: asyncio.sleep(0, result={'name': m, 'size': 4 * autopilot_mod.GIB, 'capabilities': ['completion']}))

    p = client.post('/api/projects', json={'title': 'Ready check', 'brief': 'A glowing lighthouse.', 'mode': 'automatic'}, headers=headers).json()
    ready = client.get(f"/api/projects/{p['id']}/autopilot-readiness", headers=headers)
    assert ready.status_code == 200 and ready.json()['ready'] is True

    # Saving invalid Wan 2.2 resolution in Autopilot is rejected at PATCH time.
    bad_res = client.patch(f"/api/projects/{p['id']}", json={'revision': p['revision'], 'settings': {'width': 1280, 'height': 720}}, headers=headers)
    assert bad_res.status_code == 422

    # Start Autopilot on empty project queues auto_apply+auto_continue plan and marks paused=0, auto_run=1.
    started = client.post(f"/api/projects/{p['id']}/autopilot/start", json={}, headers=headers)
    assert started.status_code == 200 and started.json()['planning'] is True
    assert production_mod.state(p['id'])['paused'] == 0
    assert production_mod.state(p['id'])['auto_run'] == 1

    # Assisted project with awaiting_review job -> switching to automatic unpauses & releases awaiting_review.
    p2 = client.post('/api/projects', json={'title': 'Switch test', 'mode': 'hybrid'}, headers=headers).json()
    s2 = client.post(f"/api/projects/{p2['id']}/scenes", json={'title': 'Shot 1', 'body': {'image_prompt': 'Boat', 'video_prompt': 'Sails'}}, headers=headers).json()
    production_mod.produce(p2['id'], 'all')
    production_mod.pause(p2['id'], True)
    j = store.one('SELECT * FROM jobs WHERE project_id=?', (p2['id'],))
    production_mod.update_job(j['id'], 'awaiting_review', error='Approve first')
    switched = client.patch(f"/api/projects/{p2['id']}", json={'revision': p2['revision'], 'mode': 'automatic'}, headers=headers)
    assert switched.status_code == 200
    assert store.one('SELECT status FROM jobs WHERE id=?', (j['id'],))['status'] == 'queued'
    assert production_mod.state(p2['id'])['paused'] == 0 and production_mod.state(p2['id'])['auto_run'] == 1

    # Pausing and calling /resume in automatic mode unpauses and queues any missing scenes.
    production_mod.pause(p2['id'], True)
    resumed = client.post(f"/api/projects/{p2['id']}/resume", json={}, headers=headers)
    assert resumed.status_code == 200
    assert production_mod.state(p2['id'])['paused'] == 0 and production_mod.state(p2['id'])['auto_run'] == 1


def test_model_defaults_auto_ranking_and_settings_routes(connected, monkeypatch):
    client, headers, store = connected
    director_mod = importlib.import_module('studio.director')
    selection_mod = importlib.import_module('studio.model_selection')
    _register_builtin_workflows(store)

    gib = selection_mod.GIB
    fake_models = [
        {'name': 'qwen3.5:0.8b', 'size': int(0.8 * gib), 'capabilities': ['completion', 'vision']},
        {'name': 'qwen3.5:4b-q4_K_M', 'size': int(3.4 * gib), 'capabilities': ['completion', 'vision']},
        {'name': 'qwen2.5vl:7b', 'size': int(5.4 * gib), 'capabilities': ['completion', 'vision']},
        {'name': 'deepseek-r1:8b', 'size': int(5.0 * gib), 'capabilities': ['completion']},
        {'name': 'gpt-oss:20b', 'size': int(13.0 * gib), 'capabilities': ['completion']},
        {'name': 'tiny-cloud:cloud', 'size': int(4.0 * gib), 'capabilities': ['completion'], 'remote_host': 'https://cloud.example'},
    ]
    monkeypatch.setattr(selection_mod, 'resources', lambda: {'gpu': {'name': 'RTX 5060 Ti', 'total': 16 * gib, 'free': 14 * gib}})
    monkeypatch.setattr(director_mod, 'llm_models', lambda: asyncio.sleep(0, result=fake_models))
    async def fake_details(name, client=None):
        found = next((m for m in fake_models if m['name'] == name), None)
        if not found:
            raise ValueError('Not found')
        return found
    monkeypatch.setattr(director_mod, 'model_details', fake_details)

    summary = client.get('/api/model-defaults', headers=headers)
    assert summary.status_code == 200
    body = summary.json()
    # Recommends efficient 3.4 GiB 4B model over tiny 0.8B, reasoning R1, or huge 20B model.
    assert body['recommended']['llm'] == 'qwen3.5:4b-q4_K_M'
    assert body['recommended']['qa_model'] in ('qwen3.5:4b-q4_K_M', 'qwen2.5vl:7b')
    assert all(m['name'] != 'tiny-cloud:cloud' for m in body['choices']['llm'])
    assert len(body['choices']['image_workflow']) >= 2
    assert len(body['choices']['video_workflow']) >= 2

    saved = client.patch('/api/settings', json={'default_llm': 'qwen2.5vl:7b', 'default_qa_enabled': True, 'default_voice': 'Vivian'}, headers=headers)
    assert saved.status_code == 200
    assert saved.json()['default_llm'] == 'qwen2.5vl:7b'
    assert saved.json()['default_qa_enabled'] is True
    assert saved.json()['default_voice'] == 'Vivian'

    # New project picks up saved global defaults.
    proj = client.post('/api/projects', json={'title': 'Defaults project', 'mode': 'automatic'}, headers=headers).json()
    assert proj['settings']['llm'] == 'qwen2.5vl:7b'
    assert proj['settings']['qa_enabled'] is True
    assert proj['settings']['default_voice'] == 'Vivian'

    # Reset back to defaults to leave config clean.
    client.patch('/api/settings', json={'default_llm': 'auto', 'default_qa_enabled': False, 'default_voice': 'Ryan'}, headers=headers)


def test_autopilot_auto_fallback_and_transient_error_recovery(connected, tmp_path, monkeypatch):
    client, headers, store = connected
    director_mod = importlib.import_module('studio.director')
    production_mod = importlib.import_module('studio.production')
    adapters_mod = importlib.import_module('studio.adapters')
    monkeypatch.setattr(importlib.import_module('studio.storage'), 'ROOT', tmp_path)
    _register_builtin_workflows(store)

    gib = 1024 ** 3
    models = [
        {'name': 'qwen3.5:4b', 'size': 3 * gib, 'capabilities': ['completion']},
        {'name': 'qwen3:8b', 'size': 5 * gib, 'capabilities': ['completion']},
    ]
    monkeypatch.setattr(director_mod, 'llm_models', lambda: asyncio.sleep(0, result=models))
    monkeypatch.setattr(director_mod, 'model_details', lambda m, c=None: asyncio.sleep(0, result=next(x for x in models if x['name'] == m)))
    monkeypatch.setattr(director_mod, 'resources', lambda: {'gpu': {'free': 14 * gib, 'total': 16 * gib}})

    async def fake_discover():
        return adapters_mod.registry.list()
    monkeypatch.setattr(adapters_mod.registry, 'discover', fake_discover)

    seen_models = []
    def ollama_fallback_handler(request):
        if request.url.host == '127.0.0.1' and request.url.port == 8188:
            if request.url.path == '/queue':
                return httpx.Response(200, json={'queue_running': [], 'queue_pending': []})
            if request.url.path == '/history':
                return httpx.Response(200, json={})
        if request.url.path == '/api/tags':
            return httpx.Response(200, json={'models': models})
        if request.url.path == '/api/show':
            name = json.loads(request.content)['model']
            return httpx.Response(200, json={'capabilities': ['completion']})
        if request.url.path == '/api/ps':
            return httpx.Response(200, json={'models': []})
        if request.url.path == '/api/generate':
            return httpx.Response(200, json={'done': True})
        if request.url.path == '/api/chat':
            body = json.loads(request.content)
            seen_models.append(body['model'])
            if body['model'] == 'qwen3.5:4b':
                return httpx.Response(200, json={'message': {'content': 'not-json'}})
            return httpx.Response(200, json={'message': {'content': json.dumps({
                'title': 'Recovered Plan', 'synopsis': 'Recovered cleanly.', 'style_guide': 'Warm light.',
                'scenes': [{'title': 'Scene 1', 'summary': 'Lantern glows.', 'image_prompt': 'Warm glowing lantern on wooden table at dusk.', 'video_prompt': 'The flame sways softly inside the glass lantern.', 'duration': 3}],
            })}})
        raise AssertionError('Unexpected ' + str(request.url))

    real_client = httpx.AsyncClient
    monkeypatch.setattr(director_mod.httpx, 'AsyncClient', lambda **kw: real_client(transport=httpx.MockTransport(ollama_fallback_handler), **kw))

    p = store.create_project('Fallback Plan', brief='Warm lantern', mode='automatic')
    routes_dir = importlib.import_module('studio.routes_director')
    queued = asyncio.run(routes_dir.plan(p['id'], routes_dir.RequestAI(model='auto', scene_count=1, auto_apply=True, auto_continue=True), {'hash': 's'}))
    plan_job = store.one('SELECT * FROM jobs WHERE id=?', (queued['job_id'],))
    asyncio.run(director_mod.execute_ai(plan_job, json.loads(plan_job['snapshot'])))
    assert 'qwen3.5:4b' in seen_models and 'qwen3:8b' in seen_models
    assert len(store.scenes(p['id'])) == 1

    # Transient Comfy OOM in Autopilot clears cache, supersedes failed job, and queues 1 retry.
    img_job = store.one("SELECT * FROM jobs WHERE project_id=? AND kind='image'", (p['id'],))
    snap = json.loads(img_job['snapshot'])
    free_calls = []
    def comfy_free_handler(request):
        if request.url.path == '/free':
            free_calls.append(True)
            return httpx.Response(200, json={})
        raise AssertionError('Unexpected ' + str(request.url))
    monkeypatch.setattr(production_mod.httpx, 'AsyncClient', lambda **kw: real_client(transport=httpx.MockTransport(comfy_free_handler), **kw))
    retried = asyncio.run(production_mod.Dispatcher()._maybe_auto_retry_transient(img_job, snap, 'CUDA out of memory during sampler'))
    assert retried is True and len(free_calls) == 1
    assert store.one('SELECT status FROM jobs WHERE id=?', (img_job['id'],))['status'] == 'superseded'
    jobs_after = [j for j in store.jobs(p['id']) if j['kind'] == 'image' and j['status'] == 'queued']
    assert len(jobs_after) == 1 and jobs_after[0]['snapshot']['auto_error_retry'] == 1

    # Retrying explicit failure via /autopilot/retry-failed unblocks and re-queues stage.
    store.execute("UPDATE jobs SET status='failed', error='Transient GPU error' WHERE id=?", (jobs_after[0]['id'],))
    monkeypatch.setattr(importlib.import_module('studio.autopilot').comfy_setup, 'probe', lambda _a: asyncio.sleep(0, result={'system': {'comfyui_version': '1.0'}, 'devices': [{'name': 'RTX', 'vram_total': 16 * gib}]}))
    monkeypatch.setattr(importlib.import_module('studio.autopilot').comfy_setup, 'engine_status', lambda **_k: asyncio.sleep(0, result={'models': [], 'download_bytes': 0, 'can_start': False}))
    monkeypatch.setattr(importlib.import_module('studio.autopilot'), 'resources', lambda: {'gpu': {'free': 14 * gib, 'total': 16 * gib}, 'ram_total': 32 * gib, 'ram_available': 24 * gib})
    monkeypatch.setattr(importlib.import_module('studio.autopilot'), 'services', lambda _r=False: asyncio.sleep(0, result={'comfy': {'connected': True}, 'ollama': {'connected': True, 'models': models}}))
    monkeypatch.setattr(importlib.import_module('studio.autopilot'), 'executable', lambda k: k)
    res = client.post(f"/api/projects/{p['id']}/autopilot/retry-failed", json={}, headers=headers)
    assert res.status_code == 200
    assert any(j['status'] == 'queued' and j['kind'] == 'image' for j in store.jobs(p['id']))


def test_autopilot_auto_prepare_nonblocking_while_comfy_starting(monkeypatch, connected):
    import importlib
    client, headers, store = connected
    autopilot = importlib.import_module('studio.autopilot')
    gib = 1024 ** 3
    models = [{'name': 'qwen3.5:4b', 'size': 3 * gib, 'capabilities': ['completion'], 'parameter_size': '4B'}]
    start_calls = []

    monkeypatch.setattr(autopilot.comfy_setup, 'probe', lambda _a: asyncio.sleep(0, result=None))
    monkeypatch.setattr(autopilot.comfy_setup, 'engine_status', lambda **_k: asyncio.sleep(0, result={'models': [], 'download_bytes': 0, 'can_start': True, 'installation': 'M:/ComfyUI'}))
    monkeypatch.setattr(autopilot.comfy_setup, 'is_starting', lambda: bool(start_calls))

    async def fake_start_engine(wait_seconds=12):
        start_calls.append(wait_seconds)
        return {'state': 'starting', 'message': 'ComfyUI is opening in the background.'}

    monkeypatch.setattr(autopilot.comfy_setup, 'start_engine', fake_start_engine)
    monkeypatch.setattr(autopilot, 'resources', lambda: {'gpu': {'free': 14 * gib, 'total': 16 * gib}, 'ram_total': 32 * gib, 'ram_available': 24 * gib})
    monkeypatch.setattr(autopilot, 'services', lambda _r=False: asyncio.sleep(0, result={'comfy': {'connected': False}, 'ollama': {'connected': True, 'models': models}}))
    monkeypatch.setattr(autopilot, 'executable', lambda k: k)
    monkeypatch.setattr(importlib.import_module('studio.director'), 'llm_models', lambda: asyncio.sleep(0, result=models))
    monkeypatch.setattr(importlib.import_module('studio.director'), 'model_details', lambda name, c=None: asyncio.sleep(0, result=models[0]))

    p = store.create_project('Fast Launch', brief='Morning harbor', mode='automatic')
    res = client.post(f"/api/projects/{p['id']}/autopilot/start", json={'model': 'auto', 'scene_count': 2, 'auto_prepare': True}, headers=headers)
    assert res.status_code == 200
    body = res.json()
    assert body['started'] is True and body['planning'] is True
    assert start_calls == [0]
    assert any(j['kind'] == 'plan' and j['status'] == 'queued' for j in store.jobs(p['id']))


def test_autopilot_detects_comfy_crash_and_recovers(monkeypatch, connected):
    import importlib
    client, headers, store = connected
    autopilot = importlib.import_module('studio.autopilot')
    production = importlib.import_module('studio.production')
    comfy_setup = importlib.import_module('studio.comfy_setup')
    registry = importlib.import_module('studio.adapters').registry
    gib = 1024 ** 3

    _register_builtin_workflows(store)
    p = store.create_project('Crash Recovery', brief='Lantern pier', mode='automatic')
    scene = store.add_scene(p['id'], 'Pier', {'summary': 'Foggy pier', 'image_prompt': 'Glowing brass lantern on a foggy wooden pier at dawn.', 'video_prompt': 'Soft mist drifts past the glowing lantern.', 'duration': 3})
    production.produce(p['id'], 'all')
    job = store.one("SELECT * FROM jobs WHERE project_id=? AND kind='image'", (p['id'],))
    production.update_job(job['id'], 'reconciling', comfy_prompt_id='lost-prompt')

    # When Studio's launched ComfyUI exited unexpectedly, reconcile preserves job status and explains recovery.
    monkeypatch.setattr(comfy_setup, 'exited_unexpectedly', lambda: 1)
    monkeypatch.setattr(comfy_setup, 'is_starting', lambda: False)
    real_client = httpx.AsyncClient
    monkeypatch.setattr(production.httpx, 'AsyncClient', lambda **kw: real_client(transport=httpx.MockTransport(lambda req: (_ for _ in ()).throw(httpx.ConnectError('offline'))), **kw))
    asyncio.run(production.Dispatcher().reconcile(store.one('SELECT * FROM jobs WHERE id=?', (job['id'],))))
    row = store.one('SELECT status, error FROM jobs WHERE id=?', (job['id'],))
    assert row['status'] == 'reconciling' and 'closed unexpectedly' in (row['error'] or '').lower()

    # Clicking restart-comfy boots ComfyUI, checks history cleanly, supersedes lost attempt, and restarts Autopilot.
    comfy_online = {'ready': False}
    monkeypatch.setattr(comfy_setup, 'probe', lambda _a: asyncio.sleep(0, result={'system': {'comfyui_version': '1.0'}, 'devices': [{'name': 'RTX', 'vram_total': 16 * gib}]} if comfy_online['ready'] else None))
    async def fake_start(wait_seconds=12):
        comfy_online['ready'] = True
        return {'state': 'connected'}
    monkeypatch.setattr(comfy_setup, 'start_engine', fake_start)
    monkeypatch.setattr(comfy_setup, 'exited_unexpectedly', lambda: None if comfy_online['ready'] else 1)
    monkeypatch.setattr(comfy_setup, 'engine_status', lambda **_k: asyncio.sleep(0, result={'models': [], 'download_bytes': 0, 'can_start': False, 'process_state': 'running' if comfy_online['ready'] else 'crashed'}))
    monkeypatch.setattr(registry, 'discover', lambda: asyncio.sleep(0, result=registry.list()))
    monkeypatch.setattr(autopilot, 'resources', lambda: {'gpu': {'free': 14 * gib, 'total': 16 * gib}, 'ram_total': 32 * gib, 'ram_available': 24 * gib})
    monkeypatch.setattr(autopilot, 'services', lambda _r=False: asyncio.sleep(0, result={'comfy': {'connected': comfy_online['ready']}, 'ollama': {'connected': True, 'models': []}}))
    monkeypatch.setattr(autopilot, 'executable', lambda k: k)
    def comfy_empty_history(request):
        if request.url.path.startswith('/history/'):
            return httpx.Response(200, json={})
        if request.url.path == '/queue':
            return httpx.Response(200, json={'queue_running': [], 'queue_pending': []})
        raise AssertionError('Unexpected ' + str(request.url))
    monkeypatch.setattr(production.httpx, 'AsyncClient', lambda **kw: real_client(transport=httpx.MockTransport(comfy_empty_history), **kw))

    res = client.post(f"/api/projects/{p['id']}/autopilot/restart-comfy", json={}, headers=headers)
    assert res.status_code == 200
    assert comfy_online['ready'] is True
    assert store.one('SELECT status FROM jobs WHERE id=?', (job['id'],))['status'] == 'superseded'
    assert any(j['kind'] == 'image' and j['status'] == 'queued' for j in store.jobs(p['id']))


def test_default_mode_free_gpu_retry_continue_and_step_down(monkeypatch, connected):
    import importlib
    client, headers, store = connected
    autopilot = importlib.import_module('studio.autopilot')
    production = importlib.import_module('studio.production')
    routes_prod = importlib.import_module('studio.routes_production')
    gib = 1024 ** 3

    monkeypatch.setattr(importlib.import_module('studio.director'), 'llm_models', lambda: asyncio.sleep(0, result=[]))
    monkeypatch.setattr(autopilot, 'resources', lambda: {'gpu': {'free': 14 * gib, 'total': 16 * gib}, 'ram_total': 32 * gib, 'ram_available': 24 * gib})
    res = client.patch('/api/settings', json={'default_mode': 'automatic'}, headers=headers)
    assert res.status_code == 200
    defaults = client.get('/api/model-defaults', headers=headers).json()
    assert defaults['settings']['default_mode'] == 'automatic'

    # Free GPU cache succeeds cleanly when Comfy queue is idle and reports resident Ollama models.
    free_calls = []
    real_client = httpx.AsyncClient
    def gpu_handler(request):
        if request.url.path == '/queue':
            return httpx.Response(200, json={'queue_running': [], 'queue_pending': []})
        if request.url.path == '/free':
            free_calls.append(True)
            return httpx.Response(200, json={})
        if request.url.path == '/api/ps':
            return httpx.Response(200, json={'models': [{'name': 'qwen3.5:4b'}]})
        raise AssertionError('Unexpected ' + str(request.url))
    monkeypatch.setattr(routes_prod.httpx, 'AsyncClient', lambda **kw: real_client(transport=httpx.MockTransport(gpu_handler), **kw))
    monkeypatch.setattr(importlib.import_module('studio.resources'), 'gpu_info', lambda: {'free': 14 * gib, 'total': 16 * gib}, raising=False)
    res_gpu = client.post('/api/studio/free-gpu', json={}, headers=headers)
    assert res_gpu.status_code == 200 and res_gpu.json()['freed_comfy'] is True and free_calls == [True]
    assert res_gpu.json()['resident_ollama'] == ['qwen3.5:4b']

    # Activity retry with continue_autopilot=True unpauses project and queues automatic continuation; step_down lowers preset.
    _register_builtin_workflows(store)
    p = store.create_project('Step Down Project', mode='automatic', settings={'width': 640, 'height': 352, 'image_steps': 20})
    scene = store.add_scene(p['id'], 'Pier', {'image_prompt': 'Glowing brass lantern', 'video_prompt': 'Mist drifts smoothly', 'duration': 3})
    production.produce(p['id'], 'all')
    job = store.one("SELECT * FROM jobs WHERE project_id=? AND kind='image'", (p['id'],))
    production.update_job(job['id'], 'failed', error='CUDA out of memory', finished=now())
    production.pause(p['id'], True)

    retry_res = client.post(f"/api/jobs/{job['id']}/retry", json={'continue_autopilot': True}, headers=headers)
    assert retry_res.status_code == 200 and production.state(p['id'])['paused'] == 0 and production.state(p['id'])['auto_run'] == 1

    # Now fail the retried job and verify /autopilot/retry-failed with step_down=True scales down to 512x288 (12 steps).
    latest = store.one("SELECT * FROM jobs WHERE project_id=? AND kind='image' ORDER BY created DESC LIMIT 1", (p['id'],))
    production.update_job(latest['id'], 'failed', error='CUDA out of memory again', finished=now())
    monkeypatch.setattr(autopilot.comfy_setup, 'probe', lambda _a: asyncio.sleep(0, result={'system': {'comfyui_version': '1.0'}, 'devices': [{'name': 'RTX', 'vram_total': 16 * gib}]}))
    monkeypatch.setattr(autopilot.comfy_setup, 'engine_status', lambda **_k: asyncio.sleep(0, result={'models': [], 'download_bytes': 0, 'can_start': False, 'process_state': 'running'}))
    monkeypatch.setattr(importlib.import_module('studio.adapters').registry, 'discover', lambda: asyncio.sleep(0, result=importlib.import_module('studio.adapters').registry.list()))
    monkeypatch.setattr(autopilot, 'services', lambda _r=False: asyncio.sleep(0, result={'comfy': {'connected': True}, 'ollama': {'connected': True, 'models': []}}))
    monkeypatch.setattr(autopilot, 'executable', lambda k: k)
    sd_res = client.post(f"/api/projects/{p['id']}/autopilot/retry-failed", json={'step_down': True}, headers=headers)
    assert sd_res.status_code == 200
    updated_p = store.project(p['id'])
    assert updated_p['settings']['width'] == 512 and updated_p['settings']['height'] == 288 and updated_p['settings']['image_steps'] == 12
    queued_sd = store.one("SELECT * FROM jobs WHERE project_id=? AND kind='image' AND status='queued' ORDER BY created DESC LIMIT 1", (p['id'],))
    assert json.loads(queued_sd['snapshot'])['width'] == 512


def test_autopilot_chain_style_reference_links_scene1_photo(connected, tmp_path, monkeypatch):
    import importlib
    client, headers, store = connected
    production_mod = importlib.import_module('studio.production')
    media_mod = importlib.import_module('studio.media')
    monkeypatch.setattr(media_mod, 'ROOT', tmp_path)
    (tmp_path / 'projects').mkdir(exist_ok=True)
    _register_builtin_workflows(store)

    p = store.create_project('Consistent Film', mode='automatic', settings={'chain_style_reference': True, 'auto_export': False})
    s1 = store.add_scene(p['id'], 'Scene One', {'image_prompt': 'A fox in a wool coat at dawn', 'video_prompt': 'The fox blinks gently', 'duration': 3})
    s2 = store.add_scene(p['id'], 'Scene Two', {'image_prompt': 'The same fox walks onto a timber bridge', 'video_prompt': 'Wind rustles the coat', 'duration': 3})

    # Initial produce queues only Scene 1 still cleanly while chaining waits for anchor look.
    production_mod.produce(p['id'], 'all')
    img_jobs = [j for j in store.jobs(p['id']) if j['kind'] == 'image']
    assert len(img_jobs) == 1 and img_jobs[0]['scene_id'] == s1['id']

    # Completing Scene 1 queues Scene 1 video AND chains Scene 1 image into Scene 2 via qwen-image-21-reference.
    img_path = tmp_path / 'fox1.png'
    _save_job_image(img_path, img_jobs[0], 'orange')
    asset = media_mod.add_asset(p['id'], s1['id'], img_jobs[0]['id'], 'image', img_path, extra={'scene_revision_id': s1['revision_id']})
    production_mod.update_job(img_jobs[0]['id'], 'completed', progress=1, finished=now())
    asyncio.run(production_mod.Dispatcher().finalize(store.one('SELECT * FROM jobs WHERE id=?', (img_jobs[0]['id'],)), asset))

    s2_updated = store.scene(s2['id'])
    assert s2_updated['body']['reference_asset_ids'] == [asset['id']]
    s2_img_job = store.one("SELECT * FROM jobs WHERE scene_id=? AND kind='image' AND status='queued'", (s2['id'],))
    assert s2_img_job is not None
    assert json.loads(s2_img_job['snapshot'])['workflow_id'] == 'qwen-image-21-reference'


def test_comfy_disk_bytes_and_ollama_pull_validation(connected, tmp_path, monkeypatch):
    import importlib
    client, headers, _ = connected
    setup = importlib.import_module('studio.comfy_setup')

    fake_comfy = tmp_path / 'ComfyUI'
    (fake_comfy / 'models').mkdir(parents=True)
    (fake_comfy / 'comfy').mkdir()
    (fake_comfy / 'main.py').touch()
    (fake_comfy / 'folder_paths.py').touch()
    monkeypatch.setattr(setup, 'find_installation', lambda: fake_comfy)
    monkeypatch.setattr(setup, 'probe', lambda _a: asyncio.sleep(0, result=None))

    eng = asyncio.run(setup.engine_status())
    assert eng['download_bytes'] is None
    assert eng['disk_download_bytes'] is not None and eng['disk_download_bytes'] > 0

    bad_pull = client.post('/api/language-models/pull', json={'model': 'qwen3:8b:cloud'}, headers=headers)
    assert bad_pull.status_code == 422


def test_autopilot_audio_ducking_looping_captions_and_transitions(connected, tmp_path, monkeypatch):
    import importlib
    client, headers, store = connected
    autopilot = importlib.import_module('studio.autopilot')
    audio_engine = importlib.import_module('studio.audio_engine')
    music_planning = importlib.import_module('studio.music_planning')
    exports = importlib.import_module('studio.exports')
    production = importlib.import_module('studio.production')
    monkeypatch.setattr(importlib.import_module('studio.media'), 'ROOT', tmp_path)
    monkeypatch.setattr(importlib.import_module('studio.script_audio'), 'db', store)
    monkeypatch.setattr(music_planning, 'db', store)
    (tmp_path / 'projects').mkdir(exist_ok=True)
    _register_builtin_workflows(store)

    p = store.create_project('Narrated Cut', mode='automatic', settings={'auto_audio': True, 'auto_captions': True, 'auto_export': False})
    s1 = store.add_scene(p['id'], 'One', {'image_prompt': 'Sunrise dock', 'video_prompt': 'Gentle ripple', 'duration': 3, 'transition': 'fade', 'narration': 'Morning arrives on the quiet harbor.'})
    s2 = store.add_scene(p['id'], 'Two', {'image_prompt': 'Lantern pier', 'video_prompt': 'Warm glow', 'duration': 3, 'transition': 'dissolve', 'narration': 'A brass lantern guides the ferry home.'})

    for idx, s in enumerate((s1, s2), 1):
        vid_id = uid()
        rel = f"projects/{p['id']}/v{idx}.mp4"
        (tmp_path / rel).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / rel).write_bytes(b'video')
        store.execute('INSERT INTO assets(id,project_id,scene_id,kind,path,sha256,metadata,created) VALUES(?,?,?,?,?,?,?,?)',
                      (vid_id, p['id'], s['id'], 'video', rel, f'v{idx}', encode({'duration': 3.0, 'audio_streams': 0}), now() + idx))
        store.execute('UPDATE scenes SET selected_video_id=? WHERE id=?', (vid_id, s['id']))

    exports.rebuild_timeline(p['id'])
    tl = store.project(p['id'])['timeline']
    assert tl['clips'][0]['transition'] == 'fade' and tl['clips'][1]['transition'] == 'dissolve'

    # Populate script lines, completed speech takes (1.2s each), and a short 2.5s music cue.
    script_audio = importlib.import_module('studio.script_audio')
    script_audio.migrate(store)
    cast = script_audio.add_cast(p['id'], 'Narrator', voice='Ryan', language='English')
    for idx, (s, text) in enumerate(((s1, 'Morning arrives.'), (s2, 'Lantern shines.')), 1):
        line = script_audio.save_line(p['id'], {'scene_id': s['id'], 'cast_id': cast['id'], 'text': text})
        sp_id = uid()
        rel = f"projects/{p['id']}/s{idx}.wav"
        (tmp_path / rel).write_bytes(b'wav')
        store.execute('INSERT INTO assets(id,project_id,scene_id,kind,path,sha256,metadata,created) VALUES(?,?,?,?,?,?,?,?)',
                      (sp_id, p['id'], s['id'], 'audio', rel, f's{idx}', encode({'duration': 1.2, 'role': 'voiceover', 'script_line_id': line['id'], 'script_revision': 1}), now() + idx))
        store.execute('UPDATE script_lines SET selected_asset_id=? WHERE id=?', (sp_id, line['id']))

    mus_id = uid()
    mrel = f"projects/{p['id']}/music.wav"
    (tmp_path / mrel).write_bytes(b'wav')
    store.execute('INSERT INTO assets(id,project_id,kind,path,sha256,metadata,created) VALUES(?,?,?,?,?,?,?)',
                  (mus_id, p['id'], 'audio', mrel, 'mus', encode({'duration': 2.5, 'role': 'music', 'pack_id': 'music'}), now()))

    autopilot.apply_automatic_audio_to_timeline(p['id'])
    updated_tl = store.project(p['id'])['timeline']
    music_tracks = [t for t in updated_tl['audio'] if t.get('role') == 'music']
    voice_tracks = [t for t in updated_tl['audio'] if t.get('role') == 'voiceover']
    assert len(music_tracks) >= 2 and all(t.get('duck') is True for t in music_tracks)
    assert abs(voice_tracks[0]['start'] - 0.0) < 0.01 and abs(voice_tracks[1]['start'] - 3.0) < 0.01

    caps = music_planning.captions(p['id'])
    assert len(caps['items']) == 2 and caps['source'].get('include_mp4') is True and caps['source'].get('kind') == 'autopilot_script'


def test_auto_step_down_on_oom_manual_sync_reroll_stop_and_duplicate(connected, tmp_path, monkeypatch):
    import importlib
    client, headers, store = connected
    production = importlib.import_module('studio.production')
    exports = importlib.import_module('studio.exports')
    routes_prod = importlib.import_module('studio.routes_production')
    media = importlib.import_module('studio.media')
    monkeypatch.setattr(media, 'ROOT', tmp_path)
    (tmp_path / 'projects').mkdir(exist_ok=True)
    _register_builtin_workflows(store)

    p = store.create_project('Auto Recover', brief='Misty cliffside lighthouse', mode='automatic', settings={'width': 640, 'height': 352, 'image_steps': 20, 'auto_step_down_on_oom': True})
    s1 = store.add_scene(p['id'], 'Cliff', {'image_prompt': 'Stone lighthouse over stormy ocean.', 'video_prompt': 'Waves crash below steadily.', 'duration': 3})
    production.produce(p['id'], 'all')
    img_job = store.one("SELECT * FROM jobs WHERE project_id=? AND kind='image'", (p['id'],))
    snap = json.loads(img_job['snapshot'])

    real_client = httpx.AsyncClient
    monkeypatch.setattr(production.httpx, 'AsyncClient', lambda **kw: real_client(transport=httpx.MockTransport(lambda req: httpx.Response(200, json={})), **kw))
    retried = asyncio.run(production.Dispatcher()._maybe_auto_retry_transient(img_job, snap, 'CUDA out of memory allocating tensor'))
    assert retried is True
    assert store.project(p['id'])['settings']['width'] == 512 and store.project(p['id'])['settings']['height'] == 288
    queued = store.one("SELECT * FROM jobs WHERE project_id=? AND kind='image' AND status='queued' ORDER BY created DESC LIMIT 1", (p['id'],))
    assert json.loads(queued['snapshot'])['width'] == 512 and json.loads(queued['snapshot'])['auto_stepped_down'] is True

    # Test stop clears queued automatic jobs & pauses Autopilot cleanly.
    stop_res = client.post(f"/api/projects/{p['id']}/autopilot/stop", json={}, headers=headers)
    assert stop_res.status_code == 200 and stop_res.json()['stopped'] is True and stop_res.json()['cancelled_queued'] >= 1
    assert production.state(p['id'])['paused'] == 1 and production.state(p['id'])['auto_run'] == 0

    # Test scene reroll bumps seed and queues updated generation automatically.
    reroll_res = client.post(f"/api/scenes/{s1['id']}/reroll", json={}, headers=headers)
    assert reroll_res.status_code == 200 and reroll_res.json()['seed'] != s1['body']['seed']
    assert store.one("SELECT COUNT(*) n FROM jobs WHERE scene_id=? AND status='queued'", (s1['id'],))['n'] >= 1

    # Test manual timeline edits preserve order/trims when sync_timeline_clips swaps updated scene video.
    (tmp_path / 'projects' / p['id']).mkdir(parents=True, exist_ok=True)
    for idx, aid in enumerate(('v_old', 'v_new'), 1):
        rel = f"projects/{p['id']}/v{idx}.mp4"
        (tmp_path / rel).write_bytes(b'video')
        store.execute('INSERT INTO assets(id,project_id,scene_id,kind,path,sha256,metadata,created) VALUES(?,?,?,?,?,?,?,?)',
                      (aid, p['id'], s1['id'], 'video', rel, aid, encode({'duration': 3.0, 'audio_streams': 0}), now() + idx))
    store.execute('UPDATE scenes SET selected_video_id=? WHERE id=?', ('v_old', s1['id']))
    tl1 = exports.rebuild_timeline(p['id'])
    exports.save_timeline(p['id'], tl1['revision'], [{**tl1['clips'][0], 'transition': 'fade', 'trim_out': 2.5}], [], tl1['settings'])
    assert store.project(p['id'])['timeline']['settings']['manual_edit'] is True
    store.execute('UPDATE scenes SET selected_video_id=? WHERE id=?', ('v_new', s1['id']))
    synced = exports.sync_timeline_clips(p['id'])
    assert synced['clips'][0]['asset_id'] == 'v_new' and synced['clips'][0]['transition'] == 'fade' and synced['settings']['manual_edit'] is True

    # Test project duplicate clones brief & settings (and references when present).
    ref_img = tmp_path / 'ref_src.png'
    Image.new('RGB', (64, 64), 'purple').save(ref_img)
    ref_asset = media.add_asset(p['id'], None, None, 'image', ref_img, extra={'provenance': 'user_import'})
    cur_p = store.project(p['id'])
    store.update_project(p['id'], cur_p['revision'], {'settings': {'reference_asset_ids': [ref_asset['id']]}})
    dup_res = client.post(f"/api/projects/{p['id']}/duplicate", json={'mode': 'automatic', 'start_autopilot': False}, headers=headers)
    assert dup_res.status_code == 200
    dup = dup_res.json()
    assert dup['id'] != p['id'] and dup['brief'] == cur_p['brief']
    assert len(dup['settings']['reference_asset_ids']) == 1 and dup['settings']['reference_asset_ids'][0] != ref_asset['id']

    # Test free-gpu with include_ollama=True unloads resident Ollama model via /api/generate keep_alive=0.
    ollama_unloads = []
    def gpu_ollama_handler(request):
        if request.url.path == '/queue':
            return httpx.Response(200, json={'queue_running': [], 'queue_pending': []})
        if request.url.path == '/free':
            return httpx.Response(200, json={})
        if request.url.path == '/api/ps':
            return httpx.Response(200, json={'models': [{'name': 'qwen3.5:4b'}]})
        if request.url.path == '/api/generate':
            body = json.loads(request.content)
            if body.get('keep_alive') == 0:
                ollama_unloads.append(body.get('model'))
            return httpx.Response(200, json={'done': True})
        raise AssertionError('Unexpected ' + str(request.url))
    monkeypatch.setattr(routes_prod.httpx, 'AsyncClient', lambda **kw: real_client(transport=httpx.MockTransport(gpu_ollama_handler), **kw))
    fg = client.post('/api/studio/free-gpu', json={'include_ollama': True}, headers=headers)
    assert fg.status_code == 200 and fg.json()['freed_ollama'] == ['qwen3.5:4b'] and ollama_unloads == ['qwen3.5:4b']


def test_ten_minute_episode_planning_broker_warm_reuse_and_audio_clamping(connected, tmp_path, monkeypatch):
    import importlib
    client, headers, store = connected
    validation = importlib.import_module('studio.validation')
    director = importlib.import_module('studio.director')
    autopilot = importlib.import_module('studio.autopilot')
    production = importlib.import_module('studio.production')
    rb = importlib.import_module('studio.resource_broker')
    script_audio = importlib.import_module('studio.script_audio')
    music_planning = importlib.import_module('studio.music_planning')
    media = importlib.import_module('studio.media')
    monkeypatch.setattr(media, 'ROOT', tmp_path)
    (tmp_path / 'projects').mkdir(exist_ok=True)
    _register_builtin_workflows(store)

    # 1. Validation & episode creation allow 10-minute (600s) / 120-scene budgets cleanly.
    validated = validation.project_settings({'target_seconds': 600, 'scene_count': 120})
    assert validated['target_seconds'] == 600 and validated['scene_count'] == 120
    prod = client.post('/api/productions', json={'title': 'Comedy Show', 'purpose': 'series', 'brief': 'Small-town cat politics'}, headers=headers).json()
    ep_res = client.post(f"/api/productions/{prod['id']}/episodes", json={'season': 1, 'number': 1, 'title': 'Mayor Whiskers', 'summary': 'A tuxedo cat wins city hall.', 'target_seconds': 600}, headers=headers)
    assert ep_res.status_code == 200
    seq_pid = ep_res.json()['episodes'][0]['sequences'][0]['project_id']
    seq_proj = store.project(seq_pid)
    assert seq_proj['settings']['target_seconds'] == 600 and seq_proj['settings']['scene_count'] == 120

    # 2. Chunked >16 scene planning builds multi-act outline, enforces 600s pacing, and creates scenes cleanly.
    p = store.create_project('Ten Minute Comedy', brief='A squirrel steals a wedding ring before the vows.', mode='automatic', settings={'target_seconds': 100, 'scene_count': 20, 'auto_export': False, 'auto_audio': False})
    seen_outline_calls = []
    seen_detail_calls = []
    async def fake_structured(c, m, msgs, schema, options=None):
        user_payload = json.loads(msgs[-1]['content'])
        if schema is director.Outline:
            need = int(user_payload.get('act_scenes_needed') or user_payload.get('scene_count'))
            seen_outline_calls.append(need)
            start_num = len(seen_outline_calls) * 100
            return director.Outline(
                synopsis='Acorn Chaos.',
                style_guide='Sunny warm slapstick.',
                music_prompt='Bouncy tuba and pizzicato comedy cue.',
                scenes=[director.OutlineScene(title=f'Beat {start_num + i}', summary=f'Comedic mishap #{i}.') for i in range(need)],
            )
        req_scenes = user_payload['requested_scenes']
        seen_detail_calls.append(len(req_scenes))
        return director.StoryPlan(
            title=p['title'],
            synopsis='Acorn Chaos.',
            style_guide='Sunny warm slapstick.',
            music_prompt='Bouncy tuba comedy cue.',
            scenes=[director.PlannedScene(title=s['title'], summary=s['summary'], image_prompt='Wide shot of tuxedo cat glaring at a donut box in town hall.', video_prompt='The cat knocks the brass gavel off the podium cleanly.', duration=3) for s in req_scenes],
        )
    monkeypatch.setattr(director, 'structured', fake_structured)
    plan_job = production.queue_snapshot('plan', {'project_id': p['id'], 'context': {'title': p['title'], 'brief': p['brief']}, 'model': 'qwen3.5:4b', 'scene_count': 20, 'auto_apply': True, 'auto_continue': False, 'base_revision': p['revision'], 'scene_revisions': {}})
    asyncio.run(director._generate_plan(None, 'qwen3.5:4b', store.project(p['id']), json.loads(plan_job['snapshot']), plan_job))
    assert seen_outline_calls == [16, 4] and seen_detail_calls == [4, 4, 4, 4, 4]
    planned_project = store.project(p['id'])
    assert len(planned_project['scenes']) == 20
    assert all(s['body']['duration'] == 5.0 for s in planned_project['scenes'])

    # 3. ResourceBroker keeps same-kind models warm, polls async /free VRAM release, and unloads cross-kind cleanly.
    free_payloads = []
    vram_state = {'free': 1 * rb.GIB, 'checks': 0}
    monkeypatch.setattr(rb, 'resources', lambda: {'gpu': {'free': (vram_state.__setitem__('checks', vram_state['checks'] + 1) or (14 * rb.GIB if vram_state['checks'] >= 3 else vram_state['free'])), 'total': 16 * rb.GIB}, 'ram_available': 24 * rb.GIB, 'commit_limit': 64 * rb.GIB, 'commit_total': 16 * rb.GIB})
    real_client = httpx.AsyncClient
    prev_job_id = 'prev-img-job'
    store.execute('INSERT INTO jobs(id,project_id,scene_id,kind,status,snapshot,dependencies,created) VALUES(?,?,?,?,?,?,?,?)', (prev_job_id, p['id'], planned_project['scenes'][0]['id'], 'image', 'completed', '{}', '[]', now()))
    def broker_handler(request):
        if request.url.path == '/queue':
            return httpx.Response(200, json={'queue_running': [], 'queue_pending': []})
        if request.url.path == '/history':
            return httpx.Response(200, json={'hist1': {'prompt': [0, 'hist1', {}, {'sceneflow': {'job_id': prev_job_id}}]}})
        if request.url.path == '/free':
            free_payloads.append(json.loads(request.content))
            return httpx.Response(200, json={})
        if request.url.path == '/api/ps':
            return httpx.Response(200, json={'models': []})
        raise AssertionError('Unexpected ' + str(request.url))
    monkeypatch.setattr(rb.httpx, 'AsyncClient', lambda **kw: real_client(transport=httpx.MockTransport(broker_handler), **kw))
    broker = rb.ResourceBroker()
    monkeypatch.setattr(broker, 'lock', rb.DeviceLock('Local\\SceneFlow-test-' + uid()))
    img_next = {'id': uid(), 'project_id': p['id'], 'kind': 'image', 'snapshot': encode({'width': 640, 'height': 352, 'frames': 49})}
    vid_next = {'id': uid(), 'project_id': p['id'], 'kind': 'video', 'snapshot': encode({'width': 640, 'height': 352, 'frames': 49})}
    assert asyncio.run(broker.prepare_backend(img_next)) is None
    assert free_payloads == [{'unload_models': False, 'free_memory': True}]
    assert vram_state['checks'] >= 3
    vram_state['checks'] = 0
    free_payloads.clear()
    assert asyncio.run(broker.prepare_backend(vid_next)) is None
    assert free_payloads == [{'unload_models': True, 'free_memory': True}]

    # 4. Audio tiling covers >350s (600s episode) and clamps autopilot captions strictly inside video length.
    long_p = store.create_project('Long Audio Episode', mode='automatic', settings={'auto_audio': True, 'auto_captions': True})
    s_long = store.add_scene(long_p['id'], 'Shot 1', {'image_prompt': 'Stage curtain.', 'video_prompt': 'Curtain opens.', 'duration': 5, 'narration': 'Welcome to city hall chaos.'})
    (tmp_path / 'projects' / long_p['id']).mkdir(parents=True, exist_ok=True)
    vrel = f"projects/{long_p['id']}/v.mp4"
    (tmp_path / vrel).write_bytes(b'mp4')
    store.execute('INSERT INTO assets(id,project_id,scene_id,kind,path,sha256,metadata,created) VALUES(?,?,?,?,?,?,?,?)', ('v_long', long_p['id'], s_long['id'], 'video', vrel, 'v_long', encode({'duration': 600.0, 'audio_streams': 0}), now()))
    store.execute('UPDATE scenes SET selected_video_id=? WHERE id=?', ('v_long', s_long['id']))
    import studio.exports as exports_mod
    monkeypatch.setattr(music_planning, 'db', store)
    monkeypatch.setattr(script_audio, 'db', store)
    monkeypatch.setattr(exports_mod, 'db', store)
    exports_mod.rebuild_timeline(long_p['id'])
    script_audio.migrate(store)
    cast = script_audio.add_cast(long_p['id'], 'Narrator')
    line = script_audio.save_line(long_p['id'], {'scene_id': s_long['id'], 'cast_id': cast['id'], 'text': 'Welcome to city hall chaos.', 'start': 598.0})
    arel = f"projects/{long_p['id']}/speech.wav"
    (tmp_path / arel).write_bytes(b'wav')
    store.execute('INSERT INTO assets(id,project_id,scene_id,kind,path,sha256,metadata,created) VALUES(?,?,?,?,?,?,?,?)', ('sp_long', long_p['id'], s_long['id'], 'audio', arel, 'sp_long', encode({'duration': 4.5, 'role': 'voiceover', 'script_line_id': line['id'], 'script_revision': 1}), now()))
    store.execute('UPDATE script_lines SET selected_asset_id=? WHERE id=?', ('sp_long', line['id']))
    mrel = f"projects/{long_p['id']}/music.wav"
    (tmp_path / mrel).write_bytes(b'wav')
    store.execute('INSERT INTO assets(id,project_id,kind,path,sha256,metadata,created) VALUES(?,?,?,?,?,?,?)', ('mus_long', long_p['id'], 'audio', mrel, 'mus_long', encode({'duration': 15.0, 'role': 'music', 'pack_id': 'music'}), now()))
    autopilot.apply_automatic_audio_to_timeline(long_p['id'])
    tl_long = store.project(long_p['id'])['timeline']
    mus_tracks = [t for t in tl_long['audio'] if t.get('role') == 'music']
    assert len(mus_tracks) >= 40 and mus_tracks[-1]['start'] > 500
    caps_long = music_planning.captions(long_p['id'])
    assert caps_long['items'] and max(c['end'] for c in caps_long['items']) <= 600.0


def test_autopilot_restart_recovery_when_comfy_offline_after_agent_restart(connected, monkeypatch):
    import importlib
    _, _, store = connected
    production = importlib.import_module('studio.production')
    autopilot = importlib.import_module('studio.autopilot')
    comfy_setup = importlib.import_module('studio.comfy_setup')
    _register_builtin_workflows(store)

    p = store.create_project('Restarted Project', mode='automatic')
    store.add_scene(p['id'], 'Scene 1', {'image_prompt': 'Funny cat in glasses', 'video_prompt': 'Cat nods slowly', 'duration': 5})
    production.produce(p['id'], 'all')
    job = store.one("SELECT * FROM jobs WHERE project_id=? AND kind='image'", (p['id'],))
    production.update_job(job['id'], 'reconciling', comfy_prompt_id='lost-after-restart')

    restarted_pids = []
    monkeypatch.setattr(comfy_setup, 'exited_unexpectedly', lambda: None)
    monkeypatch.setattr(comfy_setup, 'is_starting', lambda: False)
    monkeypatch.setattr(comfy_setup, 'probe', lambda _a: asyncio.sleep(0, result=None))
    monkeypatch.setattr(comfy_setup, 'engine_status', lambda **_k: asyncio.sleep(0, result={'can_start': True}))
    async def fake_restart(pid, step_down=False):
        restarted_pids.append(pid)
        production.update_job(job['id'], 'superseded', finished=now())
        return {'started': True}
    monkeypatch.setattr(autopilot, 'restart_comfy_and_resume', fake_restart)
    d = production.Dispatcher()
    active_job = {**job, 'status': 'reconciling', 'comfy_prompt_id': 'lost-after-restart'}
    recovered = asyncio.run(d._recover_reconciling(active_job))
    assert recovered is True and restarted_pids == [p['id']]
    assert store.one('SELECT status FROM jobs WHERE id=?', (job['id'],))['status'] == 'superseded'


def test_restart_comfy_waits_past_45s_and_recover_reconciling_waits_for_boot(connected, monkeypatch):
    import importlib
    _, _, store = connected
    production = importlib.import_module('studio.production')
    autopilot = importlib.import_module('studio.autopilot')
    comfy_setup = importlib.import_module('studio.comfy_setup')
    registry = importlib.import_module('studio.adapters').registry
    gib = 1024 ** 3
    _register_builtin_workflows(store)

    p = store.create_project('Slow Boot Project', mode='automatic')
    store.add_scene(p['id'], 'Scene 1', {'image_prompt': 'Funny owl', 'video_prompt': 'Owl blinks', 'duration': 5})
    production.produce(p['id'], 'all')
    job = store.one("SELECT * FROM jobs WHERE project_id=? AND kind='image'", (p['id'],))
    production.update_job(job['id'], 'reconciling', comfy_prompt_id='lost-slow-boot')

    polls = {'count': 0, 'online': False, 'starting': True}
    async def fast_sleep(_sec, result=None):
        return result
    monkeypatch.setattr(autopilot.asyncio, 'sleep', fast_sleep)
    async def mock_probe(_a):
        return {'system': {'comfyui_version': '1.0'}, 'devices': [{'name': 'RTX', 'vram_total': 16 * gib}]} if polls['online'] else None
    monkeypatch.setattr(comfy_setup, 'probe', mock_probe)
    monkeypatch.setattr(comfy_setup, 'is_starting', lambda: polls['starting'])
    monkeypatch.setattr(comfy_setup, 'exited_unexpectedly', lambda: None)
    monkeypatch.setattr(comfy_setup, 'engine_status', lambda **_k: asyncio.sleep(0, result={'can_start': True}))

    async def slow_start_engine(wait_seconds=12):
        return {'state': 'starting'}
    monkeypatch.setattr(comfy_setup, 'start_engine', slow_start_engine)

    # First verify _wait_for_comfy_ready exceeds 45s while is_starting() stays True, then succeeds once probe turns online.
    autopilot.set_run_reason(p['id'], 'ComfyUI closed unexpectedly; stale error')
    reasons_seen = []
    async def delayed_online():
        async def counted_probe(addr):
            polls['count'] += 1
            if polls['count'] == 2:
                row = store.one('SELECT reason FROM production_runs WHERE project_id=?', (p['id'],))
                reasons_seen.append(row['reason'] if row else None)
            if polls['count'] >= 60:
                polls['online'] = True
                polls['starting'] = False
            return await mock_probe(addr)
        monkeypatch.setattr(comfy_setup, 'probe', counted_probe)
        monkeypatch.setattr(registry, 'discover', lambda: asyncio.sleep(0, result=registry.list()))
        monkeypatch.setattr(autopilot, 'resources', lambda: {'gpu': {'free': 14 * gib, 'total': 16 * gib}, 'ram_total': 32 * gib, 'ram_available': 24 * gib})
        monkeypatch.setattr(autopilot, 'services', lambda _r=False: asyncio.sleep(0, result={'comfy': {'connected': True}, 'ollama': {'connected': True, 'models': []}}))
        monkeypatch.setattr(autopilot, 'executable', lambda k: k)
        real_client = httpx.AsyncClient
        monkeypatch.setattr(production.httpx, 'AsyncClient', lambda **kw: real_client(transport=httpx.MockTransport(lambda req: httpx.Response(200, json={} if '/history/' in req.url.path else {'queue_running': [], 'queue_pending': []})), **kw))
        return await autopilot.restart_comfy_and_resume(p['id'])

    res = asyncio.run(delayed_online())
    assert res['started'] is True and polls['count'] >= 60
    assert reasons_seen and 'starting comfyui' in (reasons_seen[0] or '').lower()
    assert store.one('SELECT reason FROM production_runs WHERE project_id=?', (p['id'],))['reason'] is None
    assert store.one('SELECT status FROM jobs WHERE id=?', (job['id'],))['status'] == 'superseded'

    # Also verify Dispatcher._recover_reconciling waits cleanly during is_starting() and completes once online.
    new_job = store.one("SELECT * FROM jobs WHERE project_id=? AND kind='image' AND status='queued'", (p['id'],))
    production.update_job(new_job['id'], 'reconciling', comfy_prompt_id='booting-wait')
    d = production.Dispatcher()
    active_job = {**new_job, 'status': 'reconciling', 'comfy_prompt_id': 'booting-wait'}
    async def probe_offline(_a):
        return None
    monkeypatch.setattr(comfy_setup, 'probe', probe_offline)
    monkeypatch.setattr(comfy_setup, 'is_starting', lambda: True)
    restarted = []
    async def fake_restart(pid, step_down=False):
        restarted.append(pid)
        production.update_job(new_job['id'], 'superseded', finished=now())
        return {'started': True}
    monkeypatch.setattr(autopilot, 'restart_comfy_and_resume', fake_restart)
    assert asyncio.run(d._recover_reconciling(active_job)) is True
    assert restarted == []
    assert 'starting on this pc' in (store.one('SELECT error FROM jobs WHERE id=?', (new_job['id'],))['error'] or '').lower()
    async def probe_online(_a):
        return {'system': {}}
    monkeypatch.setattr(comfy_setup, 'probe', probe_online)
    monkeypatch.setattr(comfy_setup, 'is_starting', lambda: False)
    assert asyncio.run(d._recover_reconciling(active_job)) is True
    assert restarted == [p['id']]


def test_autopilot_captions_without_voice_pack_and_partial_speech_placement(connected, tmp_path, monkeypatch):
    client, headers, store = connected
    autopilot = importlib.import_module('studio.autopilot')
    music_planning = importlib.import_module('studio.music_planning')
    script_audio = importlib.import_module('studio.script_audio')
    exports = importlib.import_module('studio.exports')
    media = importlib.import_module('studio.media')
    monkeypatch.setattr(media, 'ROOT', tmp_path)
    monkeypatch.setattr(script_audio, 'db', store)
    monkeypatch.setattr(music_planning, 'db', store)
    monkeypatch.setattr(exports, 'db', store)
    (tmp_path / 'projects').mkdir(exist_ok=True)
    _register_builtin_workflows(store)

    # 1. Text-only scene narration captions work even when auto_audio=False and no TTS voice pack is installed.
    p = store.create_project('Silent Captioned Cut', mode='automatic', settings={'auto_audio': False, 'auto_captions': True, 'auto_export': False})
    s1 = store.add_scene(p['id'], 'Act 1', {'image_prompt': 'Cat mayor', 'video_prompt': 'Cat nods', 'duration': 5, 'narration': 'I stamped the ballot.\n\nOops!'})
    s2 = store.add_scene(p['id'], 'Act 2', {'image_prompt': 'Squirrel', 'video_prompt': 'Squirrel sprints', 'duration': 4, 'narration': 'Order in mud creek!'})
    for idx, (s, dur) in enumerate(((s1, 5.0), (s2, 4.0)), 1):
        vid = uid()
        rel = f"projects/{p['id']}/clip{idx}.mp4"
        (tmp_path / rel).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / rel).write_bytes(b'video')
        store.execute('INSERT INTO assets(id,project_id,scene_id,kind,path,sha256,metadata,created) VALUES(?,?,?,?,?,?,?,?)', (vid, p['id'], s['id'], 'video', rel, f'c{idx}', encode({'duration': dur, 'audio_streams': 0}), now() + idx))
        store.execute('UPDATE scenes SET selected_video_id=? WHERE id=?', (vid, s['id']))
    exports.rebuild_timeline(p['id'])
    autopilot.apply_automatic_audio_to_timeline(p['id'])
    caps = music_planning.captions(p['id'])
    assert caps['source']['kind'] == 'autopilot_script' and caps['source']['include_mp4'] is True
    assert [(c['start'], c['end'], c['text']) for c in caps['items']] == [
        (0.0, 5.0, 'I stamped the ballot. Oops!'),
        (5.0, 9.0, 'Order in mud creek!'),
    ]

    # Manual captions must never be overwritten on re-apply.
    music_planning.save_captions(p['id'], caps['revision'], [{'start': 1.0, 'end': 2.0, 'text': 'Custom manual'}], {'kind': 'manual', 'include_mp4': True})
    autopilot.apply_automatic_audio_to_timeline(p['id'])
    assert music_planning.captions(p['id'])['items'][0]['text'] == 'Custom manual'

    # 2. Partial TTS recordings + disabled scene lines place only enabled recordings in scene cut order without throwing.
    p2 = store.create_project('Partial Audio Cut', mode='automatic', settings={'auto_audio': True, 'auto_captions': True, 'auto_export': False})
    a1 = store.add_scene(p2['id'], 'First', {'image_prompt': 'One', 'video_prompt': 'Moves', 'duration': 4, 'narration': 'First scene'})
    a2 = store.add_scene(p2['id'], 'Second', {'image_prompt': 'Two', 'video_prompt': 'Moves', 'duration': 4, 'narration': 'Second fallback text'})
    a3 = store.add_scene(p2['id'], 'Third disabled', {'disabled': True, 'image_prompt': 'Three', 'video_prompt': 'Moves', 'duration': 4, 'narration': 'Disabled'})
    for idx, s in enumerate((a1, a2, a3), 1):
        vid = uid()
        rel = f"projects/{p2['id']}/v{idx}.mp4"
        (tmp_path / rel).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / rel).write_bytes(b'video')
        store.execute('INSERT INTO assets(id,project_id,scene_id,kind,path,sha256,metadata,created) VALUES(?,?,?,?,?,?,?,?)', (vid, p2['id'], s['id'], 'video', rel, f'v{idx}', encode({'duration': 4.0, 'audio_streams': 0}), now() + idx))
        store.execute('UPDATE scenes SET selected_video_id=? WHERE id=?', (vid, s['id']))
    exports.rebuild_timeline(p2['id'])
    script_audio.migrate(store)
    cast = script_audio.add_cast(p2['id'], 'Narrator')
    l3 = script_audio.save_line(p2['id'], {'scene_id': a3['id'], 'cast_id': cast['id'], 'text': 'Disabled voice'})
    l2 = script_audio.save_line(p2['id'], {'scene_id': a2['id'], 'cast_id': cast['id'], 'text': 'Unrecorded second line'})
    l1 = script_audio.save_line(p2['id'], {'scene_id': a1['id'], 'cast_id': cast['id'], 'text': 'Recorded first line'})
    for line_row, aid, tag in ((l3, 'sp3', '3'), (l1, 'sp1', '1')):
        arel = f"projects/{p2['id']}/sp{tag}.wav"
        (tmp_path / arel).write_bytes(b'wav')
        store.execute('INSERT INTO assets(id,project_id,scene_id,kind,path,sha256,metadata,created) VALUES(?,?,?,?,?,?,?,?)', (aid, p2['id'], line_row['scene_id'], 'audio', arel, f'sp{tag}', encode({'duration': 1.8, 'role': 'voiceover', 'script_line_id': line_row['id'], 'script_revision': 1}), now()))
        store.execute('UPDATE script_lines SET selected_asset_id=? WHERE id=?', (aid, line_row['id']))
    autopilot.apply_automatic_audio_to_timeline(p2['id'])
    tl2 = store.project(p2['id'])['timeline']
    assert [t['script_line_id'] for t in tl2['audio'] if t.get('role') == 'voiceover'] == [l1['id']]
    caps2 = music_planning.captions(p2['id'])
    assert [(c['start'], c['end'], c['text']) for c in caps2['items']] == [
        (0.0, 1.8, 'Recorded first line'),
        (4.0, 8.0, 'Second fallback text'),
    ]


def test_autopilot_qa_recovery_clears_errors_and_preserves_automatic_retries(connected, tmp_path, monkeypatch):
    client, headers, store = connected
    autopilot = importlib.import_module('studio.autopilot')
    production = importlib.import_module('studio.production')
    quality = importlib.import_module('studio.quality')
    media = importlib.import_module('studio.media')
    gib = 1024 ** 3
    monkeypatch.setattr(media, 'ROOT', tmp_path)
    (tmp_path / 'projects').mkdir(exist_ok=True)
    _register_builtin_workflows(store)

    # 1. readiness offers start_ollama action for QA blocker when Ollama binary exists locally.
    monkeypatch.setattr(autopilot.comfy_setup, 'probe', lambda _a: asyncio.sleep(0, result={'system': {'comfyui_version': '1.0'}, 'devices': [{'name': 'RTX', 'vram_total': 16 * gib}]}))
    monkeypatch.setattr(autopilot, 'resources', lambda: {'gpu': {'free': 14 * gib, 'total': 16 * gib}, 'ram_total': 32 * gib, 'ram_available': 24 * gib})
    monkeypatch.setattr(autopilot, 'services', lambda _r=False: asyncio.sleep(0, result={'comfy': {'connected': True}, 'ollama': {'connected': False, 'models': []}}))
    monkeypatch.setattr(autopilot, '_ollama_executable', lambda: tmp_path / 'ollama.exe')
    monkeypatch.setattr(autopilot, 'executable', lambda k: k)
    p = store.create_project('QA Check', brief='Owl', mode='automatic', settings={'qa_enabled': True})
    report = asyncio.run(autopilot.readiness(p['id']))
    qa_blocker = next(c for c in report['checks'] if c['id'] == 'qa')
    assert qa_blocker['action'] == 'start_ollama'

    # 2. queue_review & finalize clear stale qa_error / qa_needs_review, and retry-failed preserves automatic QA flag.
    s1 = store.add_scene(p['id'], 'Owl Shot', {'image_prompt': 'Owl in tree', 'video_prompt': 'Owl blinks'})
    production.produce(p['id'], 'all')
    img_job = store.one("SELECT * FROM jobs WHERE project_id=? AND kind='image'", (p['id'],))
    img_path = tmp_path / 'owl.png'
    _save_job_image(img_path, img_job, 'navy')
    asset = media.add_asset(p['id'], s1['id'], img_job['id'], 'image', img_path, extra={'scene_revision_id': s1['revision_id'], 'qa_error': 'Ollama offline', 'qa_needs_review': True})
    production.update_job(img_job['id'], 'completed', progress=1, finished=now())

    vision_models = [{'name': 'qwen2.5vl:7b', 'size': 4 * gib, 'capabilities': ['vision']}]
    monkeypatch.setattr(quality, 'model_details', lambda m, c=None: asyncio.sleep(0, result={'name': m, 'size': 3 * gib, 'capabilities': ['vision']}))
    monkeypatch.setattr(importlib.import_module('studio.director'), 'llm_models', lambda: asyncio.sleep(0, result=vision_models))
    monkeypatch.setattr(importlib.import_module('studio.director'), 'model_details', lambda m, c=None: asyncio.sleep(0, result=vision_models[0]))
    monkeypatch.setattr(autopilot, 'services', lambda _r=False: asyncio.sleep(0, result={'comfy': {'connected': True}, 'ollama': {'connected': True, 'models': vision_models}}))
    monkeypatch.setattr(importlib.import_module('studio.adapters').registry, 'discover', lambda: asyncio.sleep(0, result=importlib.import_module('studio.adapters').registry.list()))
    qa_queued = asyncio.run(quality.queue_review(asset['id'], automatic=True))
    assert 'qa_error' not in json.loads(store.one('SELECT metadata FROM assets WHERE id=?', (asset['id'],))['metadata'])
    store.execute("UPDATE jobs SET status='failed', error='Timeout' WHERE id=?", (qa_queued['id'],))
    monkeypatch.setattr(autopilot.comfy_setup, 'engine_status', lambda **_k: asyncio.sleep(0, result={'models': [], 'download_bytes': 0, 'can_start': False}))
    res = client.post(f"/api/projects/{p['id']}/autopilot/retry-failed", json={}, headers=headers)
    assert res.status_code == 200, res.text
    retried_qa = store.one("SELECT * FROM jobs WHERE project_id=? AND kind='qa' AND status='queued' ORDER BY created DESC LIMIT 1", (p['id'],))
    assert json.loads(retried_qa['snapshot']).get('automatic') is True

    asyncio.run(production.Dispatcher().finalize(store.one('SELECT * FROM jobs WHERE id=?', (img_job['id'],)), store.one('SELECT * FROM assets WHERE id=?', (asset['id'],)), quality_accepted=True))
    final_meta = json.loads(store.one('SELECT metadata FROM assets WHERE id=?', (asset['id'],))['metadata'])
    assert 'qa_needs_review' not in final_meta and 'qa_error' not in final_meta


def test_autopilot_sound_effects_queuing_mixing_and_export_gate(connected, tmp_path, monkeypatch):
    client, headers, store = connected
    autopilot = importlib.import_module('studio.autopilot')
    audio_engine = importlib.import_module('studio.audio_engine')
    director = importlib.import_module('studio.director')
    exports = importlib.import_module('studio.exports')
    production = importlib.import_module('studio.production')
    validation = importlib.import_module('studio.validation')
    media = importlib.import_module('studio.media')
    monkeypatch.setattr(media, 'ROOT', tmp_path)
    monkeypatch.setattr(exports, 'db', store)
    (tmp_path / 'projects').mkdir(exist_ok=True)
    _register_builtin_workflows(store)

    # 1. Validation & PlannedScene preserve sound_effect, strip outer narration quotes, and normalize target_seconds overshoots.
    validation.scene_body({'sound_effect': 'Espresso steamer hisses sharply against glass'})
    with pytest.raises(ValueError):
        validation.scene_body({'sound_effect': 'x' * 241})
    ps = director.PlannedScene(
        title='Steam',
        summary='Mug floats up',
        image_prompt='Mug in diner air',
        video_prompt='Mug spins rapidly upward',
        duration=5,
        narration='"Watch out for that steam!"',
        sound_effect="Brass clang and *whoosh* steam hiss.','music_prompt':'Upbeat jazz",
    )
    assert 'Brass clang' in ps.sound_effect
    overshot = [ps.model_copy() for _ in range(16)]
    director._normalize_plan_scenes(overshot, target_sec=56)
    assert overshot[0].narration == 'Watch out for that steam!'
    assert overshot[0].sound_effect == 'Brass clang and whoosh steam hiss.'
    assert sum(s.duration for s in overshot) == pytest.approx(56.0, abs=0.5)

    # 2. Automatic effects queue per enabled scene clamped to tested_seconds and deduplicate.
    p = store.create_project('SFX Cut', mode='automatic', settings={'auto_audio': True, 'auto_captions': False, 'auto_export': True})
    s1 = store.add_scene(p['id'], 'One', {'image_prompt': 'Diner', 'video_prompt': 'Fast pour', 'duration': 4, 'sound_effect': 'Pressurized steam whistle and ceramic clink'})
    s2 = store.add_scene(p['id'], 'Two', {'image_prompt': 'Clock', 'video_prompt': 'Hands spin back', 'duration': 3, 'sound_effect': 'Mechanical rewind ratchet and bell ding'})
    s3 = store.add_scene(p['id'], 'Disabled', {'disabled': True, 'image_prompt': 'Off', 'video_prompt': 'Off', 'duration': 3, 'sound_effect': 'Should not queue'})

    monkeypatch.setattr(audio_engine, 'installed_pack', lambda _k: ({'revision': 'rev1', 'files': []}, {'root_id': 'r1'}, tmp_path))
    monkeypatch.setattr(audio_engine, 'runtime_record', lambda _k: {'manifest': encode({'hash': 'rt1'})})
    monkeypatch.setattr(audio_engine, 'fingerprint', lambda: 'hw1')
    monkeypatch.setattr(audio_engine, 'qualification', lambda k: {'body': {'tested_seconds': 3, 'profile': {'gpu_free': 1, 'ram_free': 1}, 'fingerprints': {}}} if k == 'effects' else None)

    asyncio.run(autopilot.queue_automatic_audio(p['id']))
    asyncio.run(autopilot.queue_automatic_audio(p['id']))
    sfx_jobs = store.all("SELECT * FROM jobs WHERE project_id=? AND kind='effects' ORDER BY created", (p['id'],))
    assert len(sfx_jobs) == 2
    assert {j['scene_id']: json.loads(j['snapshot'])['inputs']['seconds'] for j in sfx_jobs} == {s1['id']: 3, s2['id']: 3}

    # 3. maybe_export waits while automatic effects jobs are active.
    for idx, s in enumerate((s1, s2), 1):
        vid = uid()
        rel = f"projects/{p['id']}/clip{idx}.mp4"
        (tmp_path / rel).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / rel).write_bytes(b'mp4')
        store.execute('INSERT INTO assets(id,project_id,scene_id,kind,path,sha256,metadata,created,approved) VALUES(?,?,?,?,?,?,?,?,?)',
                      (vid, p['id'], s['id'], 'video', rel, f'v{idx}', encode({'duration': float(s['body']['duration']), 'audio_streams': 0, 'provenance': 'user_import'}), now() + idx, 1))
        store.execute('UPDATE scenes SET selected_video_id=? WHERE id=?', (vid, s['id']))
    production.produce(p['id'], 'all')
    exports.rebuild_timeline(p['id'])
    dispatcher = production.Dispatcher()
    asyncio.run(dispatcher.maybe_export(p['id']))
    assert not store.all("SELECT * FROM jobs WHERE project_id=? AND kind='export'", (p['id'],))

    # 4. Completing effects jobs clears gate and mixes per-scene effects tracks idempotently even without music.
    for idx, j in enumerate(sfx_jobs, 1):
        arel = f"projects/{p['id']}/sfx{idx}.wav"
        (tmp_path / arel).write_bytes(b'wav')
        aid = uid()
        store.execute('INSERT INTO assets(id,project_id,scene_id,job_id,kind,path,sha256,metadata,created) VALUES(?,?,?,?,?,?,?,?,?)',
                      (aid, p['id'], j['scene_id'], j['id'], 'audio', arel, f'sfx{idx}', encode({'duration': 3.0, 'role': 'effects', 'pack_id': 'effects'}), now() + idx))
        production.update_job(j['id'], 'completed', progress=1, finished=now())

    autopilot.apply_automatic_audio_to_timeline(p['id'])
    autopilot.apply_automatic_audio_to_timeline(p['id'])
    tl = store.project(p['id'])['timeline']
    sfx_tracks = [t for t in tl['audio'] if t.get('role') == 'effects']
    assert len(sfx_tracks) == 2
    assert tl['settings']['audio_mode'] == 'mixed'
    assert [(t['scene_id'], t['start'], t['trim_out']) for t in sfx_tracks] == [
        (s1['id'], 0.0, 3.0),
        (s2['id'], 4.0, 3.0),
    ]
    asyncio.run(dispatcher.maybe_export(p['id']))
    assert len(store.all("SELECT * FROM jobs WHERE project_id=? AND kind='export'", (p['id'],))) == 1

    # 5. prepare_backend stops idle Studio-owned ComfyUI when audio jobs lack host RAM, leaving external ComfyUI untouched.
    rb = importlib.import_module('studio.resource_broker')
    comfy_setup = importlib.import_module('studio.comfy_setup')
    real_async_client = httpx.AsyncClient
    monkeypatch.setattr(rb.httpx, 'AsyncClient', lambda **kw: real_async_client(
        transport=httpx.MockTransport(lambda req: httpx.Response(200, json={'queue_running': [], 'queue_pending': []}) if '/queue' in req.url.path else httpx.Response(200, json={})),
        **kw,
    ))
    monkeypatch.setattr(rb, 'resources', lambda: {'ram_available': 11 * 1024**3, 'commit_limit': 40 * 1024**3, 'commit_total': 10 * 1024**3, 'gpu': {'free': 14 * 1024**3}})
    stopped = []
    monkeypatch.setattr(comfy_setup, 'stop_managed', lambda: stopped.append(True) or True)
    music_job = {'id': uid(), 'kind': 'music', 'snapshot': encode({'resource_profile': {'gpu_free': 10 * 1024**3, 'ram_free': 12 * 1024**3}})}
    broker = rb.ResourceBroker()
    monkeypatch.setattr(comfy_setup, 'is_starting', lambda: False)
    assert asyncio.run(broker.prepare_backend(music_job)) is None
    assert stopped == []
    monkeypatch.setattr(comfy_setup, 'is_starting', lambda: True)
    assert asyncio.run(broker.prepare_backend(music_job)) is None
    assert stopped == [True]

