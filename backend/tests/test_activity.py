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
