from concurrent.futures import ThreadPoolExecutor
from uuid import uuid4

import pytest

from .test_foundation import connected
from studio import productions


@pytest.mark.parametrize('route,options', [
    ('/api/projects', {'settings': {'video_shape': 'portrait'}}),
    ('/api/productions', {'purpose': 'music_video'}),
])
def test_overlapping_create_retries_return_one_project(connected, route, options):
    client, headers, store = connected
    body = {'request_id': str(uuid4()), 'title': 'One new film', **options}
    def submit():
        response = client.post(route, json=body, headers=headers)
        assert response.status_code == 200, response.text
        return response.json()['id']
    with ThreadPoolExecutor(max_workers=2) as pool:
        identifiers = [future.result() for future in [pool.submit(submit), pool.submit(submit)]]
    assert len(set(identifiers)) == 1
    assert submit() == identifiers[0]
    assert len(store.all('SELECT * FROM creation_requests')) == 1
    if route == '/api/projects':
        assert len(store.projects()) == 1
    else:
        assert len(store.all('SELECT * FROM productions')) == 1
        assert len(store.all('SELECT * FROM production_sequences')) == 1
    conflict = client.post(route, json={**body, 'title': 'Changed draft'}, headers=headers)
    assert conflict.status_code == 409
    assert client.post(route, json={**body, 'request_id': str(uuid4())}, headers=headers).json()['id'] != identifiers[0]


def test_failed_music_video_can_retry_without_an_orphan_project(connected, monkeypatch):
    import asyncio
    _, _, store = connected
    body = productions.NewProduction(title='Song', purpose='music_video', request_id=uuid4())
    def fail(*args):
        raise ValueError('Simulated failure adding the first episode')
    with monkeypatch.context() as patch:
        patch.setattr(productions, '_episode', fail)
        with pytest.raises(ValueError):
            asyncio.run(productions.create(body))
    assert not store.all('SELECT * FROM projects')
    assert not store.all('SELECT * FROM creation_requests')
    assert len(asyncio.run(productions.create(body))['episodes']) == 1


def test_starter_scene_failure_rolls_back_and_retry_returns_the_whole_storyboard(connected, monkeypatch):
    client, headers, store = connected
    body = {'title': 'Halloween', 'starter': 'springfield_halloween', 'request_id': str(uuid4())}
    original = store.add_scene
    def interrupt(project_id, title, data):
        if store.scenes(project_id):
            raise ValueError('Stopped while adding the second scene')
        return original(project_id, title, data)
    with monkeypatch.context() as patch:
        patch.setattr(store, 'add_scene', interrupt)
        assert client.post('/api/projects', json=body, headers=headers).status_code == 422
    assert not store.projects() and not store.all('SELECT * FROM creation_requests')
    film = client.post('/api/projects', json=body, headers=headers).json()
    repeated = client.post('/api/projects', json=body, headers=headers).json()
    assert film['id'] == repeated['id'] and len(store.projects()) == 1
    assert [s['id'] for s in film['scenes']] == [s['id'] for s in repeated['scenes']]
    assert len(film['scenes']) == 8 and all(s['body']['duration'] == 5 for s in film['scenes'])
