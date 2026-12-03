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
