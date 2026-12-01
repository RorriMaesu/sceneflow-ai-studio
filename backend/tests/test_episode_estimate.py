import asyncio
from unittest.mock import AsyncMock, Mock

from .test_foundation import connected
from studio import episode_estimate, production, productions
from studio.store import Store, encode


def sequence(store, project, episode):
    with store.connect(True) as con:
        project_id = store.insert_project(con, project)
        con.execute('INSERT INTO production_sequences VALUES(?,?,?,?,?)', (project, episode, project_id, 1, project))
    return project_id


def job(store, shot, key, kind, status, span=None, started=None):
    store.execute("""INSERT INTO jobs(id,project_id,scene_id,kind,status,snapshot,dependencies,created,started,finished)
                     VALUES(?,?,?,?,?,'{}','[]',0,?,999999)""",
                  (key, shot['project_id'], shot['id'], kind, status, started))
    if span:
        event = 'execution_error' if status=='failed' else 'execution_success'
        events = [[name, {'prompt_id':key, 'timestamp':stamp*1000}] for name,stamp in zip(('execution_start',event),span)]
        episode_estimate.record_execution(store, key, key, events)
    return key


def accepted(store, project, key, span, duration=3, provenance='generated'):
    shot = store.add_scene(project, key)
    work = job(store, shot, key, 'video', 'completed', span, started=1)
    store.execute("""INSERT INTO assets(id,project_id,scene_id,job_id,kind,metadata,approved)
                     VALUES(?,?,?,?,'video',?,1)""",
                  ('asset-'+key, project, shot['id'], work, encode({'duration':duration, 'provenance':provenance})))
    store.execute('UPDATE scenes SET selected_video_id=? WHERE id=?', ('asset-'+key,shot['id']))
    return shot


def test_estimate_requires_complete_same_episode_generated_shots_and_ignores_idle_time(tmp_path):
    store = Store(tmp_path/'estimate.sqlite')
    productions.migrate(store)
    pilot = sequence(store,'pilot','episode')
    sibling = sequence(store,'sibling','other-episode')
    first = accepted(store,pilot,'one',(100,120))
    job(store,first,'still','image','completed',(10,20),started=1)
    job(store,first,'rejected','video','failed',(80,90),started=1)
    job(store,first,'cancelled-before-start','video','cancelled')
    job(store,first,'voice','speech','completed',(50,60),started=1)
    # Extra assets from the selected execution share the same job.
    store.execute("INSERT INTO assets(id,project_id,scene_id,job_id,kind,metadata) VALUES('extra',?,?,'one','video','{}')",
                  (pilot,first['id']))
    accepted(store,pilot,'two',(130,145))
    accepted(store,pilot,'import',(500,1000),provenance='user_import')
    accepted(store,pilot,'no-media-duration',(1000,2000),duration=None)
    incomplete = accepted(store,pilot,'incomplete',(2500,2550))
    job(store,incomplete,'untimed-attempt','image','completed',started=2)
    accepted(store,sibling,'foreign',(3000,5000))
    assert episode_estimate.estimate(store,'episode',5)=={
        'sample_shots':2,'attempts':4,'remaining_shots':5,'minimum_samples':3,'low_seconds':None,'high_seconds':None}
    third = accepted(store,pilot,'three',(200,230))
    # Intersecting execution intervals contribute their union once.
    job(store,third,'overlapping','image','completed',(180,208),started=1)
    assert episode_estimate.estimate(store,'episode',5)=={
        'sample_shots':3,'attempts':6,'remaining_shots':5,'minimum_samples':3,'low_seconds':75,'high_seconds':250}
    assert episode_estimate.estimate(store,'episode',0)['high_seconds'] is None


def test_execution_history_requires_matching_positive_engine_stamps_and_is_idempotent(tmp_path):
    store = Store(tmp_path/'timing.sqlite')
    record = lambda rows: episode_estimate.record_execution(store,'job','owned',rows)
    def event(name,stamp,prompt='owned'):
        return [name,{'timestamp':stamp,'prompt_id':prompt}]
    record([{},event('execution_start',1000,'foreign'), event('execution_error',9000),
            event('execution_start','1800'), event('execution_success',1900)])
    record([event('execution_start',1200),event('execution_success',1100)])
    assert not store.all('SELECT * FROM visual_execution_times')
    record([event('execution_start',2000),event('execution_interrupted',4500)])
    record([event('execution_start',2000),event('execution_interrupted',5000)])
    assert store.all('SELECT * FROM visual_execution_times')==[{'job_id':'job','started':2.0,'finished':4.5}]


def test_dispatcher_records_engine_time_across_reconciliation_and_api_reports_sample(connected,monkeypatch):
    client,headers,store = connected
    request = {'title':'Pilot','premise':'A woman answers a call.','request_id':'95e45656-d72b-4388-84ac-e292cc8aa220',
               'target_seconds':30,'sequence_seconds':30}
    new = client.post('/api/episode-workflows', json=request, headers=headers).json()
    url = f"/api/productions/{new['production_id']}/episodes/{new['episode_id']}/workflow"
    initial = client.get(url, headers=headers).json()
    assert initial['generation_estimate']['low_seconds'] is None
    project = initial['sequences'][0]['project_id']
    accepted(store,project,'selected',None)
    prompt_id = 'engine-id'
    history = {prompt_id:{'status':{'completed':True,'messages':[
        ['execution_start',{'prompt_id':prompt_id,'timestamp':2000}],
        ['execution_success',{'prompt_id':prompt_id,'timestamp':72000}]]}}}
    backend = AsyncMock()
    backend.get.return_value = Mock(json=lambda:history)
    dispatcher = production.Dispatcher()
    monkeypatch.setattr(dispatcher,'progress_listener',AsyncMock())
    monkeypatch.setattr(dispatcher,'complete',AsyncMock())
    monkeypatch.setattr(production,'collect_outputs',AsyncMock(return_value=[]))
    task = {'id':'selected','comfy_prompt_id':prompt_id}
    asyncio.run(dispatcher.wait_for_job(backend,task,{}))
    asyncio.run(dispatcher.wait_for_job(backend,task,{}))
    assert client.get(url,headers=headers).json()['generation_estimate']['sample_shots']==1
    assert store.all('SELECT * FROM visual_execution_times')==[{'job_id':'selected','started':2,'finished':72}]
