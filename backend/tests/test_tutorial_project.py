import concurrent.futures
import importlib
import json
import shutil
import subprocess
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from studio import exports, media, production, storage, tutorial_project
from studio.app import app
from studio.config import PORT, rotate_pair_code
from studio.store import Store


@pytest.fixture
def studio(tmp_path, monkeypatch):
    store = Store(tmp_path / 'studio.sqlite3')
    for name in ('store', 'tutorial_project', 'media', 'production', 'exports', 'editing_export',
                 'storage', 'security', 'music_planning', 'script_audio', 'routes_production', 'app'):
        module = importlib.import_module('studio.' + name)
        monkeypatch.setattr(module, 'db', store)
        if hasattr(module, 'ROOT'):
            monkeypatch.setattr(module, 'ROOT', tmp_path)
    for folder in ('projects', 'temp', 'backups'):
        (tmp_path / folder).mkdir()
    for name in ('ffmpeg', 'ffprobe'):
        executable = shutil.which(name)
        if not executable:
            pytest.skip('The bundled media tools are required for the tutorial project tests.')
        monkeypatch.setitem(media.settings, name, executable)
    production.migrate()
    client = TestClient(app, base_url=f'http://127.0.0.1:{PORT}')
    headers = {'Origin': f'http://127.0.0.1:{PORT}'}
    pair = client.post('/api/pair', json={'code': rotate_pair_code()}, headers=headers)
    assert pair.status_code == 200
    headers['Authorization'] = 'Bearer ' + pair.json()['token']
    return store, client, headers


@pytest.mark.parametrize(('take', 'trim'), [('close', 2), ('wide', 4)])
def test_real_practice_timeline_is_ready_for_native_export(studio, take, trim):
    store, client, headers = studio
    request = {'request_id': str(uuid4()), 'title': 'First film', 'take': take, 'trim': trim}
    assert client.post('/api/tutorial/project', json=request).status_code == 401
    response = client.post('/api/tutorial/project', json=request, headers=headers)
    assert response.status_code == 200, response.text
    project = response.json()
    pid = project['id']
    assert store.jobs(pid) == [] and production.state(pid)['paused'] and project['mode'] == 'manual'
    clips = project['timeline']['clips']
    assert len(clips) == 2 and [c['trim_out'] for c in clips] == [4, trim]
    assert [c['scene_id'] for c in clips] == [s['id'] for s in project['scenes']]
    assert [c['asset_id'] for c in clips] == [s['selected_video_id'] for s in project['scenes']]
    for scene, stem in zip(project['scenes'], ('arrival-' + take, 'clock')):
        chosen = next(a for a in scene['assets'] if a['id'] == scene['selected_video_id'])
        assert chosen['source_asset_id'] == scene['selected_image_id']
        assert chosen['metadata']['practice_take'] == stem and chosen['approved']
        assert production.current_source(scene) and production.current_video(scene)
    assert len(project['scenes'][0]['assets']) == 4
    requested = client.post(f'/api/projects/{pid}/export', json={}, headers=headers)
    assert requested.status_code == 200
    job = store.one('SELECT * FROM jobs WHERE id=?', (requested.json()['job_id'],))
    exports.execute_export(job, json.loads(job['snapshot']))
    result = store.one("SELECT id FROM assets WHERE job_id=? AND kind='export'", (job['id'],))
    movie = media.asset_path(result['id'])
    ticket = client.post(f"/api/assets/{result['id']}/download-ticket", json={}, headers=headers)
    assert ticket.status_code == 200
    download = client.get(ticket.json()['url'], headers={'Origin': headers['Origin']})
    assert download.status_code == 200 and download.content == movie.read_bytes()
    info = media.probe(movie)
    assert (info['width'], info['height'], info['fps'], info['frames']) == (768, 432, 24, (4 + trim) * 24)
    assert info['audio_streams'] == 0
    def pixels(path, when):
        return subprocess.check_output([media.executable('ffmpeg'), '-v', 'error', '-ss', str(when),
            '-i', str(path), '-frames:v', '1', '-vf', 'scale=96:54', '-pix_fmt', 'rgb24', '-f', 'rawvideo', '-'])
    for index, clip in enumerate(clips):
        expected = pixels(media.asset_path(clip['asset_id']), .25)
        actual = pixels(movie, 4 * index + .25)
        assert len(actual) == len(expected) == 96 * 54 * 3
        assert sum(abs(a-b) for a, b in zip(actual, expected)) / len(actual) < 5


def test_duplicate_requests_preserve_a_changed_project(studio):
    store, _, _ = studio
    edit = tutorial_project.PracticeEdit(request_id=uuid4())
    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as workers:
        projects = list(workers.map(tutorial_project.open_practice_edit, [edit, edit]))
    assert projects[0]['id'] == projects[1]['id'] and len(store.projects()) == 1
    project = projects[0]
    store.update_project(project['id'], project['revision'], {'title': 'My own edit'})
    assert tutorial_project.open_practice_edit(edit)['title'] == 'My own edit'
    with pytest.raises(tutorial_project.Conflict):
        tutorial_project.open_practice_edit(edit.model_copy(update={'trim': 4}))
    other = tutorial_project.open_practice_edit(edit.model_copy(update={'request_id': uuid4()}))
    assert other['id'] != project['id']


def test_failed_import_leaves_no_project_or_media_on_configured_drives(studio, tmp_path, monkeypatch):
    store, _, _ = studio
    storage.recommended()
    edit = tutorial_project.PracticeEdit(request_id=uuid4())
    before = {p for p in (tmp_path / 'library').rglob('*') if p.is_file()}
    with monkeypatch.context() as patch:
        def fail(*args, **kwargs):
            raise ValueError('Final timeline interrupted')
        patch.setattr(tutorial_project, 'save_timeline', fail)
        with pytest.raises(ValueError, match='Final timeline interrupted'):
            tutorial_project.open_practice_edit(edit)
    assert store.projects() == [] and store.assets() == []
    assert {p for p in (tmp_path / 'library').rglob('*') if p.is_file()} == before
    assert tutorial_project.open_practice_edit(edit)['title'] == 'After Hours'
