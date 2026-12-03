import asyncio
import concurrent.futures
import json
import shutil
import subprocess
from collections import Counter
import importlib
from uuid import uuid4

import httpx
import pytest
from fastapi.testclient import TestClient

from studio import adapters, comfy_setup, first_shot, production, storage
from studio.app import app
from studio.config import PORT, rotate_pair_code
from studio.store import Store, encode, now


@pytest.fixture
def setup(tmp_path, monkeypatch):
    database = Store(tmp_path / 'studio.sqlite3')
    for name in ('first_shot', 'production', 'storage', 'security', 'store', 'exports', 'adapters', 'app', 'comfy_setup', 'media', 'editing_export', 'routes_production'):
        module = importlib.import_module('studio.' + name)
        if hasattr(module, 'db'):
            monkeypatch.setattr(module, 'db', database)
        if hasattr(module, 'ROOT'):
            monkeypatch.setattr(module, 'ROOT', tmp_path)
    production.migrate()
    first_shot.migrate()
    storage.recommended()
    for entry in adapters.BUILTINS:
        if entry['id'] not in first_shot.REQUIRED_WORKFLOWS:
            continue
        graph = (adapters.qwen_graph(adapters.DUMMY, 'preview') if entry['task']=='text_to_image'
                 else adapters.wan_graph(adapters.DUMMY, 'preview', 'starting.png'))
        definition = {**entry, 'status': 'ready', 'reasons': [], 'graph': graph, 'workflow_hash': adapters.graph_hash(graph)}
        database.execute('INSERT INTO workflow_registry VALUES(?,?,?)', (entry['id'], encode(definition), now()))
    stats = {'system': {'ram_total':32*first_shot.GIB}, 'devices':[{'name':'cuda:0 NVIDIA RTX 5060 Ti','vram_total':16*first_shot.GIB}]}
    async def probe():
        return stats
    async def discover():
        return adapters.registry.list()
    async def engine(**kwargs):
        return {'models': [], 'download_bytes': 0}
    monkeypatch.setattr(first_shot, 'engine_stats', probe)
    monkeypatch.setattr(first_shot.registry, 'discover', discover)
    monkeypatch.setattr(comfy_setup, 'engine_status', engine)
    monkeypatch.setattr(first_shot, 'resources', lambda: {'ram_total':32*first_shot.GIB,'gpu':{'free':14*first_shot.GIB}})
    monkeypatch.setattr(first_shot, 'executable', lambda kind: kind)
    client = TestClient(app,base_url=f'http://127.0.0.1:{PORT}')
    headers = {'Origin': f'http://127.0.0.1:{PORT}'}
    pair = client.post('/api/pair',json={'code':rotate_pair_code()},headers=headers)
    assert pair.status_code == 200
    headers['Authorization'] = 'Bearer ' + pair.json()['token']
    return database, stats, client, headers


def test_standard_routes_and_frozen_native_plan(setup):
    db, stats, client, headers = setup
    assert client.get('/api/first-shot/check').status_code == 401
    checks = client.get('/api/first-shot/check', headers=headers).json()
    assert checks['ready'] and checks['active'] is None and checks['preset']['frames'] == 33
    assert checks['storage_path'].endswith('exports')
    request = {'request_id': str(uuid4()), 'prompt': '  A red balloon drifts above a fence.  '}
    result = client.post('/api/first-shot', json=request, headers=headers)
    assert result.status_code == 200, result.text
    shot = result.json()
    assert shot['prompt'] == request['prompt'].strip() and shot['stage'] == 'queued'
    project = db.project(shot['project_id'])
    job, = db.jobs(project['id'])
    assert project['mode'] == 'automatic' and len(project['scenes']) == 1
    assert project['timeline']['settings']['width'] == 640
    assert job['kind'] == 'image' and job['snapshot']['positive_prompt'].endswith(shot['prompt'])
    scene = project['scenes'][0]
    assert scene['body']['video_prompt'] == shot['prompt'] and shot['scene_id'] == scene['id']
    assert project['settings']['video_attempts'] == 1 and project['settings']['auto_export']
    stats['devices'] = []
    # A lost response can be recovered when hardware is no longer available.
    assert client.post('/api/first-shot', json=request, headers=headers).json()['project_id'] == project['id']
    assert client.post('/api/first-shot', json={**request, 'prompt':'Something else flies.'}, headers=headers).status_code == 409
    check = client.get('/api/first-shot/check', headers=headers).json()
    assert not check['ready'] and check['active']['project_id'] == project['id']
    assert client.get('/api/first-shot/'+project['id'], headers=headers).json()['job_id'] == job['id']
    assert len(db.projects()) == 1 and len(db.jobs(project['id'])) == 1


def test_readiness_blocks_an_unverified_or_small_gpu_before_creating_work(setup):
    db, stats, client, headers = setup
    stats['devices'][0]['vram_total'] = 8 * first_shot.GIB
    status = client.get('/api/first-shot/check', headers=headers).json()
    assert not status['ready'] and next(c for c in status['checks'] if c['id'] == 'gpu')['state'] == 'blocked'
    response = client.post('/api/first-shot',json={'request_id':str(uuid4()),'prompt':'A moving cloud.'},headers=headers)
    assert response.status_code == 409
    assert db.projects() == [] and db.jobs() == []


def test_concurrent_request_and_failed_preparation(setup,monkeypatch):
    db, _, _, _ = setup
    shot = first_shot.ShotRequest(request_id=uuid4(), prompt='A brass pendulum swings.')
    with monkeypatch.context() as m:
        def interrupted(pid):
            raise ValueError('The requested workflow changed during preparation.')
        m.setattr(first_shot, 'produce', interrupted)
        with pytest.raises(ValueError):
            first_shot.create_shot(shot)
    assert db.projects() == [] and db.jobs() == []
    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
        one,two=list(pool.map(first_shot.create_shot,[shot,shot]))
    assert one['project_id'] == two['project_id'] and len(db.jobs()) == 1
    with pytest.raises(first_shot.Conflict):
        first_shot.create_shot(shot.model_copy(update={'request_id':uuid4()}))


def test_confirmed_failure_retry_is_idempotent_and_uncertain_submission_requires_review(setup):
    db, _, client, headers = setup
    request = first_shot.ShotRequest(request_id=uuid4(),prompt='A balloon floats upward.')
    shot = first_shot.create_shot(request)
    pid = shot['project_id']
    production.update_job(shot['job_id'],'needs_attention',error='Disconnected from backend.')
    assert not first_shot.run_status(pid)['retryable']
    assert client.post(f'/api/first-shot/{pid}/retry',headers=headers).status_code == 409
    assert len(db.jobs()) == 1
    production.update_job(shot['job_id'],'failed',error='CUDA out of memory')
    production.pause(pid)
    assert 'graphics card' in first_shot.run_status(pid)['message']
    response=client.post(f'/api/first-shot/{pid}/retry',headers=headers)
    assert response.status_code == 200,response.text
    assert response.json()['stage'] == 'queued' and response.json()['job_id'] != shot['job_id']
    assert client.post(f'/api/first-shot/{pid}/retry',headers=headers).json()['job_id'] == response.json()['job_id']
    assert len(db.jobs()) == 2 and len(db.projects()) == 1


def test_resume_preserves_pending_job_and_ignores_ordinary_projects(setup):
    db, _, client, headers = setup
    manual = db.create_project('My other film')
    assert client.get('/api/first-shot/'+manual['id'],headers=headers).status_code == 404
    shot = first_shot.create_shot(first_shot.ShotRequest(request_id=uuid4(),prompt='A falling leaf.'))
    production.pause(shot['project_id'])
    assert first_shot.run_status(shot['project_id'])['stage'] == 'paused'
    response = client.post('/api/first-shot/'+shot['project_id']+'/retry',headers=headers)
    assert response.json()['job_id'] == shot['job_id'] and not production.state(shot['project_id'])['paused']
    assert len(db.jobs()) == 1

def test_queue_memory_is_explained_and_truncated_comfy_file_is_blocked(setup, monkeypatch):
    db, _, client, headers = setup
    monkeypatch.setattr(first_shot, 'resources', lambda: {'ram_available': 5 * first_shot.GIB, 'gpu': {'free':14 * first_shot.GIB}})
    details = client.get('/api/first-shot/check', headers=headers).json()
    assert details['ready']
    assert '5.0 GiB available now' in next(c['detail'] for c in details['checks'] if c['id'] == 'memory')
    async def broken_model(**kwargs):
        return {'models': [{'name':'one-small-file.safetensors','incomplete':True,'installed':False}]}
    monkeypatch.setattr(comfy_setup, 'engine_status', broken_model)
    details = client.get('/api/first-shot/check', headers=headers).json()
    assert not details['ready'] and 'incomplete' in next(c['detail'] for c in details['checks'] if c['id']=='models')
    assert db.jobs() == []

def test_driver_must_expose_the_gpu_memory_measurement_used_by_the_queue(setup, monkeypatch):
    _, _, client, headers = setup
    monkeypatch.setattr(first_shot, 'resources', lambda: {'gpu': None})
    response = client.get('/api/first-shot/check', headers=headers).json()
    assert response['gpu']['name'] and not response['ready']
    assert 'driver' in next(c['detail'] for c in response['checks'] if c['id']=='gpu')


def test_waiting_picture_reports_free_ram_and_windows_commit_without_resubmitting(setup, monkeypatch):
    db, _, client, headers = setup
    gib = first_shot.GIB
    shot = first_shot.create_shot(first_shot.ShotRequest(request_id=uuid4(), prompt='A lantern swings.'))
    production.update_job(shot['job_id'], 'queued', error='Windows has too little memory headroom for this task.')
    monkeypatch.setattr(first_shot, 'resources', lambda: {
        'ram_available': 9 * gib, 'commit_limit': 38 * gib, 'commit_total': 32.5 * gib,
    })
    response = client.get('/api/first-shot/' + shot['project_id'], headers=headers).json()
    assert response['stage'] == 'queued' and not response['retryable']
    assert response['memory_wait'] == [
        {'label': 'Available RAM', 'available_gib': 9, 'required_gib': 7},
        {'label': 'Windows commit headroom', 'available_gib': 5.5, 'required_gib': 8},
    ]
    assert len(db.jobs()) == 1


def test_real_assembly_after_failed_fixture_video_keeps_original_still(setup, tmp_path, monkeypatch):
    from studio import media

    db, _, client, headers = setup
    for program in ('ffmpeg', 'ffprobe'):
        binary = shutil.which(program)
        if not binary:
            pytest.skip('A local FFmpeg and FFprobe are required for the finished-film regression.')
        monkeypatch.setitem(media.settings, program, binary)
    (tmp_path/'temp').mkdir(exist_ok=True)
    movie, picture = tmp_path/'fixture.mp4', tmp_path/'fixture.png'
    ffmpeg = media.executable('ffmpeg')
    subprocess.run([ffmpeg,'-v','error','-f','lavfi','-i','testsrc2=size=640x352:rate=16',
                    '-frames:v','33','-c:v','libx264','-threads','1','-pix_fmt','yuv420p',str(movie)],check=True)
    subprocess.run([ffmpeg,'-v','error','-i',str(movie),'-frames:v','1',str(picture)],check=True)
    content = {'fixture.png':picture.read_bytes(),'fixture.mp4':movie.read_bytes()}
    requests = []
    results = {}
    uploads = []

    def comfy(request):
        path = request.url.path
        if path == '/queue':
            return httpx.Response(200,json={'queue_running': [], 'queue_pending': []})
        if path == '/api/ps':
            return httpx.Response(200,json={'models': []})
        if path == '/system_stats':
            return httpx.Response(200,json={'system': {'comfyui_version':'fixture'}})
        if path == '/upload/image':
            assert content['fixture.png'] in request.content
            uploads.append('starting picture')
            return httpx.Response(200,json={'name':'fixture.png'})
        if path == '/prompt':
            graph=json.loads(request.content)['prompt']
            is_motion = graph['save']['class_type']=='SaveVideo'
            kind = 'video' if is_motion else 'image'
            requests.append(kind)
            if is_motion:
                assert graph['image']['inputs']['image']=='fixture.png'
                if requests.count('video') == 1:
                    return httpx.Response(400,json={'error':'Controlled video failure before rendering.'})
            prompt_id = str(len(requests))
            filename = 'fixture.mp4' if is_motion else 'fixture.png'
            group = 'gifs' if is_motion else 'images'
            results[prompt_id] = {'status':{'completed':True},'outputs':{'save':{group:[{'filename':filename,'subfolder':'','type':'output'}]}}}
            return httpx.Response(200,json={'prompt_id':prompt_id})
        if path.startswith('/history/'):
            identifier=path.rsplit('/',1)[1]
            return httpx.Response(200,json={identifier:results[identifier]})
        if path == '/view':
            return httpx.Response(200,content=content[request.url.params['filename']])
        raise AssertionError('Unexpected engine request '+path)

    # Only the external engine, its optional progress socket and resource readings
    # are simulated. All imports, jobs, selection, timeline and encoding are native.
    real_client = httpx.AsyncClient
    def fixture_engine(**kwargs):
        return real_client(transport=httpx.MockTransport(comfy), **kwargs)
    monkeypatch.setattr(production.httpx,'AsyncClient',fixture_engine)
    async def no_progress_socket(job):
        await asyncio.Event().wait()
    worker = production.Dispatcher()
    monkeypatch.setattr(worker, 'progress_listener', no_progress_socket)
    monkeypatch.setattr(production, 'resources', lambda: {'disk_free':64*first_shot.GIB})
    request_id = str(uuid4())
    shot = client.post('/api/first-shot', json={'request_id':request_id,'prompt':'One swaying paper lantern.'},headers=headers).json()
    pid, sid = shot['project_id'], shot['scene_id']
    def dispatch(kind):
        eligible = [job for job in db.jobs(pid) if job['status']=='queued']
        assert [job['kind'] for job in eligible]==[kind], db.jobs(pid)
        job=db.one('SELECT * FROM jobs WHERE id=?',(eligible[0]['id'],))
        asyncio.run(worker.execute(job))
        return job['id']

    dispatch('image')
    original = db.scene(sid)['selected_image_id']
    assert original and media.asset_path(original).read_bytes()==content['fixture.png']
    failed = dispatch('video')
    snapshot = client.get(f'/api/first-shot/{pid}',headers=headers).json()
    assert snapshot['stage']=='attention' and snapshot['retryable'] and snapshot['still_id']==original
    assert db.one('SELECT status FROM jobs WHERE id=?',(failed,))['status']=='failed'
    resumed = client.post(f'/api/first-shot/{pid}/retry',headers=headers)
    assert resumed.status_code==200 and resumed.json()['still_id']==original,resumed.text
    assert client.post(f'/api/first-shot/{pid}/retry',headers=headers).json()['job_id']==resumed.json()['job_id']
    dispatch('video')
    assert db.scene(sid)['selected_image_id']==original
    export = dispatch('export')
    final = client.get(f'/api/first-shot/{pid}',headers=headers).json()
    assert final['stage']=='complete',db.jobs(pid)
    assert final['export_id'] and final['clip_id'] and final['still_id']==original
    assert requests==['image','video','video'] and len(uploads)==2
    assert Counter(job['kind'] for job in db.jobs(pid) if job['status']=='completed')=={'image':1,'video':1,'export':1}
    assert len(db.jobs(pid))==4 and db.jobs(pid)[0]['id']==export
    clip,=db.project(pid)['timeline']['clips']
    assert clip['asset_id']==final['clip_id'] and clip['scene_id']==sid
    final_file=media.asset_path(final['export_id'])
    assert 'exports' in final_file.parts and final_file.is_file()
    metadata=json.loads(subprocess.check_output([media.executable('ffprobe'),'-v','error','-count_frames','-show_streams','-of','json',str(final_file)]))
    stream,=metadata['streams']
    assert (stream['codec_name'],stream['width'],stream['height'],stream['avg_frame_rate'],int(stream['nb_read_frames']))==('h264',640,352,'16/1',33)
    subprocess.run([ffmpeg,'-v','error','-xerror','-i',str(final_file),'-f','null','-'],check=True)
    ticket=client.post(f"/api/assets/{final['export_id']}/download-ticket",headers=headers).json()
    assert client.get(ticket['url'],headers=headers).content==final_file.read_bytes()

def test_latest_status_prefers_resumed_older_project_to_newer_paused_project(setup):
    db, _, client, headers = setup
    older = first_shot.create_shot(first_shot.ShotRequest(request_id=uuid4(),prompt='A tree sways in the wind.'))
    production.pause(older['project_id'])
    newer = first_shot.create_shot(first_shot.ShotRequest(request_id=uuid4(),prompt='Clouds pass overhead.'))
    production.pause(newer['project_id'])
    assert first_shot.latest_run()['project_id']==newer['project_id']
    production.pause(older['project_id'],False)
    check=client.get('/api/first-shot/check',headers=headers).json()
    assert check['active']['project_id']==older['project_id']
    assert check['active']['stage']=='queued'
    with pytest.raises(first_shot.Conflict):
        first_shot.create_shot(first_shot.ShotRequest(request_id=uuid4(),prompt='A third shot.'))
    assert len(db.projects())==2 and len(db.jobs())==2
