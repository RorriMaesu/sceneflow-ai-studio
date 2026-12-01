import json
import zipfile

import pytest
from PIL import Image

from studio import bundles, exports, media, production, storage
from studio.store import Store, uid


@pytest.fixture
def project(tmp_path, monkeypatch):
    store = Store(tmp_path / 'studio.sqlite')
    for module in (bundles, exports, media, production, storage):
        monkeypatch.setattr(module, 'db', store)
        if hasattr(module, 'ROOT'):
            monkeypatch.setattr(module, 'ROOT', tmp_path)
    production.migrate()
    p = store.create_project('Take history', settings={'width': 64, 'height': 64})
    path = tmp_path / 'still.png'
    Image.new('RGB', (64, 64)).save(path)
    ref = media.add_asset(p['id'], None, None, 'image', path)
    scene = store.add_scene(p['id'], 'Doorway', {'image_prompt': 'Daylight', 'reference_asset_ids': [ref['id']]})
    job = production.queue_snapshot('image', {
        'project_id': p['id'], 'scene_id': scene['id'], 'workflow_id': 'qwen-image-21-reference',
        'workflow_hash': 'test', 'positive_prompt': 'Daylight', 'negative_prompt': '',
        'reference_asset_ids': [ref['id']], 'width': 64, 'height': 64, 'seed': 26102026})
    take = media.add_asset(p['id'], scene['id'], job['id'], 'image', path)
    media.select_asset(take['id'], True)
    return store, p, scene, take


def backup(project_id):
    return storage.role_folder('backups') / bundles.create_bundle(project_id)['filename']


def test_saved_cuts_remap_media_and_can_be_restored_and_edited(project):
    store, p, scene, take = project
    clip = {'id': uid(), 'scene_id': scene['id'], 'asset_id': take['id'], 'trim_out': 3}
    first = exports.save_timeline(p['id'], 1, [clip], [], p['timeline']['settings'])
    exports.save_timeline(p['id'], 2, [{**clip, 'trim_out': 2}], [], first['settings'])
    restored = bundles.restore_bundle(backup(p['id']))
    history = store.all('SELECT * FROM timeline_revisions WHERE project_id=? ORDER BY revision DESC', (restored['id'],))
    assert [row['revision'] for row in history] == [3, 2, 1]
    assert restored['timeline']['revision'] == 3
    assert restored['timeline']['clips'][0]['trim_out'] == 2
    earlier = json.loads(history[1]['body'])
    restored_cut = exports.save_timeline(restored['id'], 3, earlier['clips'], earlier['audio'], earlier['settings'])
    expected_scene = restored['scenes'][0]
    assert restored_cut['revision'] == 4
    assert restored_cut['clips'] == [{**clip, 'scene_id': expected_scene['id'], 'asset_id': expected_scene['selected_image_id']}]
    assert store.project(p['id'])['timeline']['revision'] == 3


@pytest.mark.parametrize('reselect', [False, True])
def test_restore_preserves_stale_and_deliberately_reapproved_takes(project, reselect):
    store, p, scene, take = project
    changed = store.update_scene(scene['id'], scene['revision'], body={'image_prompt': 'Nighttime'})
    if reselect:
        media.select_asset(take['id'], True)
    assert bool(production.current_source(changed)) == reselect
    restored = bundles.restore_bundle(backup(p['id']))['scenes'][0]
    assert restored['body']['reference_asset_ids'] != changed['body']['reference_asset_ids']
    assert restored['selected_image_id'] != take['id']
    assert bool(production.current_source(restored)) == reselect


@pytest.mark.parametrize('version', [1, 2, 3])
def test_legacy_backup_restores_without_inventing_approvals(project, tmp_path, version):
    store, p, scene, take = project
    store.update_scene(scene['id'], scene['revision'], body={'image_prompt': 'Nighttime'})
    old = tmp_path / 'legacy.zip'
    with zipfile.ZipFile(backup(p['id'])) as new, zipfile.ZipFile(old, 'w') as legacy:
        manifest = json.loads(new.read('manifest.json'))
        manifest.update(version=version)
        for field in ['timeline_history', 'selections']:
            del manifest[field]
        if version < 3:
            del manifest['editing']
        if version < 2:
            del manifest['sound']
        for name in new.namelist():
            legacy.writestr(name, json.dumps(manifest) if name == 'manifest.json' else new.read(name))
    restored = bundles.restore_bundle(old)
    assert restored['timeline']['revision'] == 1
    assert restored['scenes'][0]['selected_image_id'] != take['id']
    assert production.current_source(restored['scenes'][0]) is None


@pytest.mark.parametrize('limit', ['MAX_MANIFEST_BYTES', 'MAX_BUNDLE_ENTRIES', 'MAX_BUNDLE_BYTES'])
def test_backup_and_restore_enforce_same_limits(project, monkeypatch, limit):
    _, p, _, _ = project
    saved = backup(p['id'])
    with zipfile.ZipFile(saved) as archive:
        thresholds = {
            'MAX_MANIFEST_BYTES': 100,
            'MAX_BUNDLE_ENTRIES': len(archive.infolist()) - 1,
            # Account for the complete ZIP, including its headers.
            'MAX_BUNDLE_BYTES': sum(entry.file_size for entry in archive.infolist()) + 32,
        }
    monkeypatch.setattr(bundles, limit, thresholds[limit])
    with pytest.raises(ValueError, match='portable project'):
        bundles.create_bundle(p['id'])
    with pytest.raises(ValueError, match='portable project'):
        bundles.restore_bundle(saved)
    assert list(saved.parent.iterdir()) == [saved]
