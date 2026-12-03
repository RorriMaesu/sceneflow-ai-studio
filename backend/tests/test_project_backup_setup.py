import io
import json
import zipfile
from urllib.parse import unquote

import pytest
from PIL import Image

from studio import bundles, media, storage
from .test_foundation import connected


@pytest.fixture
def studio(connected, tmp_path, monkeypatch):
    for module in (bundles, media, storage):
        monkeypatch.setattr(module, 'ROOT', tmp_path)
    (tmp_path/'projects').mkdir()
    return connected


def test_open_downloaded_backup_with_media(studio, tmp_path):
    client, headers, store = studio
    project = store.create_project('Night: Shift?')
    scene = store.add_scene(project['id'], 'Waiting room')
    source = tmp_path/'image.png'
    Image.new('RGB', (128, 96), 'teal').save(source)
    original = media.add_asset(project['id'], scene['id'], None, 'image', source)
    before = store.project(project['id'])

    created = client.post(f"/api/projects/{project['id']}/backup", headers=headers)
    assert created.status_code == 200, created.text
    identifier = created.json()['id']
    assert client.get('/api/backups', headers=headers).json()[0]['title'] == 'Night: Shift?'
    ticket = client.post(f'/api/backups/{identifier}/ticket', headers=headers).json()
    download = client.get(ticket['url'])
    assert download.status_code == 200
    assert 'SceneFlow - Night Shift - ' in unquote(download.headers['content-disposition'])
    assert '.sceneflow.zip' in download.headers['content-disposition']
    # Generic upload filenames from earlier API clients also remain valid.
    restored = client.post('/api/backups/restore', headers=headers, files={'file': ('backup', download.content)})
    assert restored.status_code == 200, restored.text
    project_copy = restored.json()
    assert project_copy['id'] != project['id'] and project_copy['settings']['paused']
    assert project_copy['scenes'][0]['title'] == scene['title']
    assert project_copy['scenes'][0]['id'] != scene['id']
    asset = store.one("SELECT id,sha256 FROM assets WHERE project_id=?", (project_copy['id'],))
    assert asset['id'] != original['id'] and asset['sha256'] == original['sha256']
    assert media.asset_path(asset['id']).read_bytes() == source.read_bytes()
    assert store.project(project['id']) == before


def test_older_backups_get_original_project_title(studio):
    _, _, store = studio
    project = store.create_project('Sunrise')
    store.event('backup.created', {'project_id': project['id'], 'backup_id': 'older'})
    assert bundles.backup_titles()['older'] == 'Sunrise'


def test_native_review_routing_changes_expiration_and_single_use(studio, tmp_path, monkeypatch):
    from studio import restore_reviews
    client, headers, store = studio
    project = store.create_project('Review before copying')
    scene = store.add_scene(project['id'], 'Opening')
    source = tmp_path / 'still.png'
    Image.new('RGB', (32, 32), 'navy').save(source)
    media.add_asset(project['id'], scene['id'], None, 'image', source)
    backup = bundles.create_bundle(project['id'])
    contents = storage.backup_file(backup['id']).read_bytes()
    library = tmp_path / 'other-media'
    library.mkdir()
    selected = storage.grant(library)
    storage.use_routes({'images': selected['id'], 'cache': selected['id']})

    def review():
        response = client.post('/api/backups/review-upload', headers=headers, content=contents)
        assert response.status_code == 200, response.text
        return response.json()

    first = review()
    assert first['ready'] and first['project_count'] == 1
    assert str(library/'sceneflow/images') in first['volumes'][0]['folders']
    assert first['cache_folder'] == str(library/'sceneflow/cache')
    assert store.one('select count(*) n from projects')['n'] == 1
    assert client.delete('/api/backups/'+first['review_id']+'/review', headers=headers).status_code == 200
    assert not list((library/'sceneflow/cache').glob('restore-*.zip'))
    second = review()
    store.execute('UPDATE restore_reviews SET expires=0 WHERE id=?',(second['review_id'],))
    restore_reviews.expire(store)
    assert not list((library/'sceneflow/cache').glob('restore-*.zip'))
    third = review()
    moved = tmp_path/'another-location'
    moved.mkdir()
    storage.use_routes({'images':storage.grant(moved)['id']})
    endpoint = '/api/backups/'+third['review_id']+'/restore'
    denied = client.post(endpoint, headers=headers, json={})
    assert denied.status_code == 422 and 'destination folders changed' in denied.text
    assert store.one('select count(*) n from projects')['n'] == 1
    final = review()
    endpoint = '/api/backups/'+final['review_id']+'/restore'
    restored = client.post(endpoint, headers=headers,json={})
    assert restored.status_code == 200, restored.text
    result = store.one('select * from assets where project_id=?',(restored.json()['id'],))
    assert media.asset_path(result['id']).is_relative_to(moved)
    assert client.post(endpoint, headers=headers,json={}).status_code == 422
    assert store.one('select count(*) n from projects')['n'] == 2


def test_backup_writer_and_reader_use_the_same_size_and_member_limits(studio, monkeypatch):
    from studio import bundle_storage
    _, _, store = studio
    project = store.create_project('Shared limits')
    original = bundles.create_bundle(project['id'])
    path = storage.backup_file(original['id'])
    for constant, limit in [('MAX_BUNDLE_BYTES', path.stat().st_size - 1),
                            ('MAX_MEMBERS', 0), ('MAX_MANIFEST_BYTES', 1)]:
        with monkeypatch.context() as patch:
            patch.setattr(bundle_storage, constant, limit)
            with pytest.raises(ValueError, match='limit|supports'):
                bundles.create_bundle(project['id'])
            with pytest.raises(ValueError, match='limit|supports'):
                bundles.inspect_bundle(path)
    assert len(storage.backup_files()) == 1


def test_restore_checks_each_volume_before_copying_media(studio, tmp_path, monkeypatch):
    from pathlib import Path
    from types import SimpleNamespace
    client, headers, store = studio
    project = store.create_project('Two mounted drives')
    scene = store.add_scene(project['id'], 'First shot')
    source = tmp_path / 'preview.png'
    Image.new('RGB', (40, 40), 'gold').save(source)
    media.add_asset(project['id'], scene['id'], None, 'image', source)
    backup_path = storage.backup_file(bundles.create_bundle(project['id'])['id'])
    target = tmp_path / 'media-volume'
    target.mkdir()
    monkeypatch.setattr(storage, 'identity', lambda p: 'media' if Path(p).is_relative_to(target) else 'database')
    storage.use_routes({'images': storage.grant(target)['id']})
    review = client.post('/api/backups/review-upload', headers=headers, content=backup_path.read_bytes())
    assert review.status_code == 200, review.text
    destinations = {row['volume']: row for row in review.json()['volumes']}
    assert set(destinations) == {'media', 'database'}
    assert destinations['media']['required_bytes'] == source.stat().st_size
    assert destinations['media']['reserve_bytes'] > 0 and destinations['database']['reserve_bytes'] == 0
    monkeypatch.setattr(storage.shutil, 'disk_usage', lambda p: SimpleNamespace(
        free=source.stat().st_size if Path(p).is_relative_to(target) else 50*1024**3))
    staged = '/api/backups/' + review.json()['review_id'] + '/recheck'
    second = client.post(staged, headers=headers, json={}).json()
    assert second['review_id'] == review.json()['review_id']
    assert not second['ready'] and sum(not row['enough_space'] for row in second['volumes']) == 1
    with monkeypatch.context() as roomy:
        roomy.setattr(storage.shutil,'disk_usage',lambda p:SimpleNamespace(free=50*1024**3))
        recovered = client.post(staged, headers=headers, json={})
        assert recovered.status_code==200 and recovered.json()['ready']
    endpoint = '/api/backups/' + review.json()['review_id'] + '/restore'
    rejected = client.post(endpoint, headers=headers, json={})
    assert rejected.status_code == 422 and 'free-space reserve' in rejected.text
    assert store.one('SELECT COUNT(*) n FROM projects')['n'] == 1
    assert not list(target.rglob('*.png'))


@pytest.mark.parametrize(('name', 'entry', 'expected'), [
    ('SceneFlow-Setup.exe', None, 'installer or launcher'),
    ('The finished export.mp4', None, 'finished movie'),
    ('partial.zip', None, 'damaged or incomplete'),
    ('Windows.zip', 'release-manifest.json', 'SceneFlow application'),
    ('production-sources.zip', 'SOURCE-CHECKSUMS.json', 'production source files'),
    ('holiday.zip', 'photo.txt', 'without extracting or re-zipping'),
    ('future.zip', 'manifest.json', 'newer version of SceneFlow'),
])
def test_wrong_file_explains_recovery(studio, name, entry, expected):
    client, headers, store = studio
    project = store.create_project('Leave this project alone')
    data = io.BytesIO(b'Incomplete file' if entry is None else b'')
    if entry:
        with zipfile.ZipFile(data, 'w') as archive:
            archive.writestr(entry, json.dumps({'format':'sceneflow-project','version':99}))
    response = client.post('/api/backups/restore', headers=headers, files={'file': (name, data.getvalue())})
    assert response.status_code == 422 and expected in response.json()['detail']
    assert store.all('SELECT id FROM projects') == [{'id':project['id']}]
