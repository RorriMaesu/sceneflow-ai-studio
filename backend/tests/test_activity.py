from studio.store import Store, encode
from .test_foundation import connected


def add_job(store, project, identifier, created, *, status='completed', scene=None, kind='video', snapshot=None, finished=None):
    store.execute("""INSERT INTO jobs(id,project_id,scene_id,kind,status,snapshot,dependencies,created,finished)
                     VALUES(?,?,?,?,?,?,?,?,?)""",
                  (identifier, project, scene, kind, status, encode(snapshot or {}), '[]', created, finished))


def test_workspace_jobs_bound_history_and_preserve_current_scene_status(tmp_path):
    store = Store(tmp_path / 'studio.db')
    project = store.create_project('Open project')['id']
    other = store.create_project('Elsewhere')['id']
    scene = store.add_scene(project, 'First shot')['id']
    add_job(store, project, 'old-scene', 1, scene=scene, status='failed')
    add_job(store, project, 'discarded', 2, scene=scene, status='superseded')
    add_job(store, other, 'long-running', 0, status='running')
    add_job(store, other, 'finished-late', 0, finished=999)
    for number in range(50):
        add_job(store, other, f'finished-{number}', 10 + number, snapshot={'timeline': 'x' * 1000})

    rows = store.workspace_jobs(project)
    ids = {row['id'] for row in rows}
    assert {'old-scene', 'discarded', 'long-running', 'finished-late'} <= ids
    assert 'finished-0' not in ids and len(ids) == 43
    assert all('snapshot' not in row and 'dependencies' not in row for row in rows)


def test_activity_filters_cursor_and_frozen_details(tmp_path):
    store = Store(tmp_path / 'studio.db')
    project = store.create_project('Film')['id']
    other = store.create_project('Second film')['id']
    frozen = {'title': 'Clip', 'setup_probe': True, 'pack_id': 'music', 'inputs': {'seconds': 3, 'instrumental': False}, 'timeline': ['large']}
    for i, status in enumerate(('failed', 'completed', 'superseded', 'cancelled', 'awaiting_review', 'needs_attention', 'queued')):
        add_job(store, project, f'job-{i}', 50, status=status, snapshot=frozen)
    add_job(store, other, 'other', 51)
    page = store.activity_page(project, limit=2)
    assert [j['id'] for j in page['items']] == ['job-6', 'job-5']
    assert page['next_cursor'] == 'job-5'
    add_job(store, project, 'inserted-later', 52, status='running')
    remaining = store.activity_page(project, before=page['next_cursor'], limit=2)
    assert [j['id'] for j in remaining['items']] == ['job-4', 'job-0'] and remaining['next_cursor'] is None
    all_rows = store.activity_page(project, include_finished=True)['items']
    assert len(all_rows) == 8 and 'other' not in {j['id'] for j in all_rows}
    row = page['items'][0]
    assert 'snapshot' not in row and (row['title'], row['pack_id'], row['sample_seconds'], row['sample_instrumental']) == ('Clip', 'music', 3, 0)
    assert store.job_detail('job-6')['snapshot'] == frozen


def test_historical_master_links_to_its_production(tmp_path):
    from studio.productions import migrate
    store = Store(tmp_path / 'studio.db')
    project = store.create_project('Archived series root')['id']
    migrate(store)
    store.execute('INSERT INTO productions(id,root_project_id) VALUES(?,?)', ('series', project))
    add_job(store, project, 'assembly', 1, kind='master_export')
    assert store.activity_page(include_finished=True)['items'][0]['production_id'] == 'series'
    assert store.activity_job('assembly')['production_id'] == 'series'


def test_exact_activity_focus_works_across_projects_and_identifies_the_frozen_approval(connected):
    client, headers, store = connected
    other = store.create_project('Other project')['id']
    project = store.create_project('Pilot')['id']
    scene = store.add_scene(project,'Night crossing')['id']
    add_job(store,project,'photo-gate',0,status='awaiting_review',scene=scene,snapshot={'source_asset_id':'photo-a'})
    store.execute("UPDATE jobs SET error='Approve the exact starting still before automatic animation.' WHERE id='photo-gate'")
    add_job(store,project,'story-gate',1,status='awaiting_review',scene=scene)
    store.execute("UPDATE jobs SET error='Review the current storyboard and prompts before automatic generation.' WHERE id='story-gate'")
    add_job(store,project,'stopped',2,status='cancelled',scene=scene)
    for i in range(32):
        add_job(store,other,'new-'+str(i),100+i,status='queued')
    assert 'photo-gate' not in {r['id'] for r in store.activity_page()['items']}
    read = lambda key:client.get('/api/activity/jobs/'+key+'?summary=true',headers=headers)
    row = read('photo-gate').json()
    assert row['project_id']==project and row['approval_kind']=='photo' and row['source_asset_id']=='photo-a'
    assert 'snapshot' not in row and read('story-gate').json()['approval_kind']=='storyboard'
    assert read('stopped').json()['status']=='cancelled' and read('missing').status_code==404
    assert client.get('/api/activity/jobs/stopped?summary=true').status_code==401


def test_activity_waits_explain_exact_dependencies_and_respect_a_new_manual_override(connected):
    from studio import production
    _,_,store = connected
    project=store.create_project('Pilot')['id']
    add_job(store,project,'failed',1,status='failed',kind='image')
    add_job(store,project,'dependent',3,status='queued')
    store.execute("UPDATE jobs SET dependencies=? WHERE id='dependent'",(encode(['failed']),))
    production.pause(project,True)
    assert store.activity_job('dependent')['wait']=={'kind':'project_paused'}
    add_job(store,project,'requested',4,status='queued',snapshot={'manual_override':True,'manual_requested_at':9e10})
    assert 'wait' not in store.activity_job('requested')
    production.pause(project,False)
    assert store.activity_job('dependent')['wait']=={'kind':'dependency','job_id':'failed','status':'failed'}


def test_stop_waiting_for_review_and_running_export_acknowledge_different_worker_states(connected):
    client,headers,store = connected
    project=store.create_project('Pilot')['id']
    add_job(store,project,'held',1,status='awaiting_review',kind='video')
    add_job(store,project,'writing',2,status='running',kind='export')
    assert client.post('/api/jobs/held/cancel',json={},headers=headers).json()['cancelled']
    assert store.activity_job('held')['status']=='cancelled'
    result=client.post('/api/jobs/writing/cancel',json={},headers=headers).json()
    assert result['stop_requested'] and not result['cancelled']
    row=store.activity_job('writing')
    assert row['cancel_requested'] and row['status']=='running'


def test_paused_episode_can_be_opened_from_each_affected_task(connected):
    from studio import episode_workflow as wf
    from studio.store import uid
    _,_,store = connected
    ids=wf.create(wf.Create(title='Pilot',premise='A signal',request_id=uid(),target_seconds=30,sequence_seconds=30))
    state=wf.approve(ids['production_id'],ids['episode_id'],1)
    project=state['sequences'][0]['project_id']
    root=store.one('SELECT root_project_id FROM productions WHERE id=?',(ids['production_id'],))['root_project_id']
    wf.set_pause(ids['production_id'],ids['episode_id'],state['revision'],True)
    add_job(store,project,'frame',10,status='queued',kind='image')
    add_job(store,root,'beats',11,status='queued',kind='outline',snapshot={'episode_beats':ids['episode_id']})
    add_job(store,root,'delivery',12,status='queued',kind='master_export',snapshot={'master_sequences':[{'project_id':project}]})
    for key in ('frame','beats','delivery'):
        assert store.activity_job(key)['wait']=={'kind':'episode_paused',**ids}


def test_activity_api_and_coalesced_reconnect(connected, monkeypatch):
    import importlib
    app = importlib.import_module('studio.app')
    async def offline_services():
        return {}
    monkeypatch.setattr(app, 'services', offline_services)
    monkeypatch.setattr(app, 'resources', lambda: {})
    client, headers, store = connected
    project = store.create_project('Test')['id']
    add_job(store, project, 'render', 1, status='running', snapshot={'timeline': ['long cut']})
    assert client.get('/api/activity').status_code == 401
    assert client.get('/api/activity?limit=0', headers=headers).status_code == 422
    summary = client.get('/api/activity', headers=headers).json()['items'][0]
    assert summary['id'] == 'render' and 'snapshot' not in summary
    assert client.get('/api/activity/jobs/render', headers=headers).json()['snapshot']['timeline'] == ['long cut']
    assert client.get('/api/activity/jobs/missing', headers=headers).status_code == 404
    compact = client.get('/api/bootstrap?compact_jobs=true', headers=headers).json()
    assert compact['compact_jobs'] and 'snapshot' not in compact['jobs'][0]
    assert client.get('/api/bootstrap', headers=headers).json()['jobs'][0]['snapshot']['timeline'] == ['long cut']

    first = client.post('/api/events/ticket', headers=headers).json()
    for _ in range(4):
        store.execute("INSERT INTO events(kind,data,created) VALUES('job.updated','{}',0)")
    url = 'ws://127.0.0.1:8770/ws?mode=changes&ticket={}&after={}'
    with client.websocket_connect(url.format(first['ticket'], first['cursor']), headers={'Origin': headers['Origin']}) as socket:
        event = socket.receive_json()
        assert event == {'kind': 'changed', 'cursor': first['cursor'] + 4}
    again = client.post('/api/events/ticket', headers=headers).json()
    with client.websocket_connect(url.format(again['ticket'], event['cursor']), headers={'Origin': headers['Origin']}) as socket:
        assert socket.receive_json() == {'kind': 'heartbeat', 'cursor': event['cursor']}
