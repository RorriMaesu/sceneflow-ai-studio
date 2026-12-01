import asyncio
import json

import httpx
import pytest
from fastapi import HTTPException
from studio import memory_recovery as recovery
from studio import production
from studio.store import encode, now
from .test_production import engine
from .test_foundation import connected


def make_job(project, scene, width=640, height=352, **values):
    snapshot = {'project_id': project['id'], 'scene_id': scene['id'], 'scene_revision_id': scene['revision_id'],
                'workflow_id': 'wan22-i2v', 'workflow_hash': 'verified-graph', 'width': width, 'height': height,
                'frames': 49, 'fps': 16, 'seed': 1, 'base_seed': 1, 'source_asset_id': 'still',
                'workflow_definition': {}, 'positive_prompt': 'original', 'config': {}, 'manual_override': True,
                'manual_requested_at': now(), **values}
    return production.queue_snapshot('video', snapshot, force=True)


def measurement(store, job, driver='test-driver'):
    with store.connect(True) as con:
        con.execute('CREATE TABLE IF NOT EXISTS resource_measurements(job_id TEXT PRIMARY KEY,body TEXT,updated REAL)')
        hardware, preset, _ = recovery.identity(job, {'gpu': {'uuid':'card-1','driver':driver}})
        body = {'hardware': hardware, 'preset': preset}
        con.execute('INSERT OR REPLACE INTO resource_measurements VALUES(?,?,?)', (job['id'], encode(body), now()))


def test_classification_requires_a_confirmed_execution_error():
    maybe = recovery.execution_failure([['execution_interrupted', {'exception_message':'CUDA out of memory'}]])
    assert not isinstance(maybe, recovery.VisualMemoryError)
    assert not isinstance(recovery.execution_failure([['execution_error', {'exception_message':'Timeout connecting to CUDA'}]]), recovery.VisualMemoryError)
    assert isinstance(recovery.execution_failure([['execution_error', {'exception_type':'torch.OutOfMemoryError'}]]), recovery.VisualMemoryError)
    assert isinstance(recovery.execution_failure([['execution_error', {'exception_message':'CUDA error: out of memory'}]]), recovery.VisualMemoryError)


def test_recovery_actions_require_current_session_and_incident(connected):
    client, headers, store = connected
    project = store.create_project('Recovery API')
    shot = store.add_scene(project['id'], 'First shot')
    job = make_job(project, shot)
    base = '/api/jobs/' + job['id'] + '/memory-recovery'
    assert client.get(base).status_code == 401
    assert client.get(base, headers=headers).json()['incident_id'] is None
    recovery.record_failure(store, job, recovery.VisualMemoryError(recovery.FAILURE))
    result = client.get(base, headers=headers).json()
    assert result['held'] and result['original']['frames'] == 49 and result['lighter'] is None
    assert client.post(base+'/retry', json={'candidate_id':'untested'}, headers=headers).status_code == 409
    assert client.post(base+'/resume', json={}, headers=headers).json() == {'resumed': True}
    assert not client.get(base, headers=headers).json()['held']


def test_confirmed_comfy_oom_survives_restart_parks_only_matching_and_resumes(engine, monkeypatch):
    store, _, project, scenes = engine
    failed = make_job(project, scenes[0])
    sibling = make_job(project, scenes[1])
    other = store.create_project('Separate video')
    foreign = make_job(other, store.add_scene(other['id'], 'Foreign'))
    store.execute("UPDATE jobs SET status='submitted',comfy_prompt_id='backend-id' WHERE id=?", (failed['id'],))
    failed = store.one('SELECT * FROM jobs WHERE id=?', (failed['id'],))
    response = {'backend-id': {'status': {'status_str':'error','messages':[['execution_error', {
        'exception_type':'torch.OutOfMemoryError', 'exception_message':'unable to allocate device tensor'}]]}}}
    factory = httpx.AsyncClient
    monkeypatch.setattr(production.httpx,'AsyncClient', lambda **kw: factory(transport=httpx.MockTransport(lambda req: httpx.Response(200,json=response)), **kw))
    scheduler = production.Dispatcher()
    async def quiet(_): pass
    monkeypatch.setattr(scheduler, 'progress_listener', quiet)
    asyncio.run(scheduler.reconcile(failed))
    assert store.one('SELECT status,error FROM jobs WHERE id=?',(failed['id'],))['error'].startswith(recovery.FAILURE)
    later = make_job(project, scenes[1])
    assert production.Dispatcher().next_job()['id'] == foreign['id']
    held = recovery.recovery(store, sibling['id'])
    assert held['incident_id'] == failed['id']
    assert held['scene_title'] == scenes[0]['title']
    assert recovery.recovery(store, later['id'])['held']
    assert not recovery.recovery(store, foreign['id'])['held']
    assert recovery.resume(failed['id']) == {'resumed':True}
    assert production.Dispatcher().next_job()['id'] == sibling['id']
    assert not recovery.recovery(store, failed['id'])['held']


def test_once_only_lighter_retry_checks_measured_workflow_hardware_and_preserves_original(engine, monkeypatch):
    store, _, project, scenes = engine
    original = make_job(project, scenes[0], frames=81)
    success = make_job(project, scenes[1])
    store.execute("UPDATE jobs SET status='completed' WHERE id=?", (success['id'],))
    store.execute("INSERT INTO assets(id,project_id,scene_id,job_id,kind,metadata) VALUES('clip',?,?,?,'video','{}')",
                  (project['id'],scenes[1]['id'],success['id']))
    recovery.record_failure(store, original, recovery.VisualMemoryError(recovery.FAILURE))
    assert recovery.recovery(store, original['id'])['lighter'] is None
    measurement(store, original)
    monkeypatch.setattr(recovery, 'resources', lambda: {'gpu':{'uuid':'card-1','driver':'test-driver'}})
    measurement(store, success, driver='different')
    assert recovery.recovery(store, original['id'])['lighter'] is None
    measurement(store, success)
    option = recovery.recovery(store, original['id'])['lighter']
    assert option['frames'] == 49 and option['candidate_id'] == success['id']
    with pytest.raises(HTTPException):
        recovery.retry(original['id'], recovery.LighterRetry(candidate_id='wrong'))
    request = recovery.LighterRetry(candidate_id=success['id'])
    first = recovery.retry(original['id'], request)
    assert recovery.retry(original['id'], request) == first
    assert first['job_id'] == production.Dispatcher().next_job()['id']
    child = store.one('SELECT * FROM jobs WHERE id=?', (first['job_id'],))
    frozen = json.loads(child['snapshot'])
    assert (frozen['frames'],frozen['scene_id'],frozen['positive_prompt']) == (49,scenes[0]['id'],'original')
    assert store.one('SELECT snapshot FROM jobs WHERE id=?',(original['id'],))['snapshot'] == original['snapshot']
    assert recovery.recovery(store, original['id'])['held']
    recovery.record_failure(store, child, recovery.VisualMemoryError(recovery.FAILURE))
    assert recovery.recovery(store, child['id'])['lighter'] is None
