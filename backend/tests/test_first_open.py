import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys

import pytest

import launch


def test_installer_prepares_chosen_drive_and_keeps_later_choices(tmp_path):
    folder = tmp_path / 'Cinéma and family projects'
    (folder / 'config').mkdir(parents=True)
    config = folder / 'config/settings.json'
    preferred = str(folder / 'vidéos')
    config.write_text(json.dumps({'personal_folder': preferred}, ensure_ascii=False), encoding='utf-8')
    env = {**os.environ, 'STUDIO_ROOT': str(folder), 'PYTHONDONTWRITEBYTECODE': '1'}
    def prepare():
        subprocess.run([sys.executable, '-B', str(Path(launch.__file__)), '--prepare-workspace'],
                       env=env, check=True, capture_output=True, timeout=30)
        return json.loads(config.read_text(encoding='utf-8'))
    settings = prepare()
    assert settings['setup_complete'] and settings['personal_folder'] == preferred
    assert not (folder / 'config/agent.pid').exists()
    dbfile = folder / 'database/studio.sqlite3'
    with sqlite3.connect(dbfile) as db:
        assert db.execute('SELECT count(*) FROM storage_routes').fetchone()[0] == 9
        assert db.execute('SELECT path FROM storage_roots').fetchone()[0] == str(folder / 'library')
        assert db.execute('SELECT count(*) FROM jobs').fetchone()[0] == 0
    settings.pop('setup_complete')
    config.write_text(json.dumps(settings), encoding='utf-8')
    assert prepare()['setup_complete']
    config.write_text(json.dumps(settings), encoding='utf-8')
    with sqlite3.connect(dbfile) as db:
        db.execute('DELETE FROM storage_routes WHERE role=?', ('exports',))
    assert 'setup_complete' not in prepare()
    with sqlite3.connect(dbfile) as db:
        assert db.execute('SELECT count(*) FROM storage_routes').fetchone()[0] == 8


@pytest.mark.parametrize('result,expected', [(False, 3), (True, 0)])
def test_browser_handoff_returns_recovery_status_without_logging_the_link(monkeypatch, capsys, result, expected):
    health = {'service': 'SceneFlow Studio Agent', 'version': launch.VERSION, 'workspace_key': launch.WORKSPACE_KEY}
    monkeypatch.setattr(launch, 'get', lambda url: health)
    monkeypatch.setattr(launch.sys, 'argv', ['launch.py', '--quiet'])
    monkeypatch.setattr(launch, 'settings', {'auto_start_comfy': False, 'auto_start_ollama': False})
    monkeypatch.setattr(launch, 'rotate_pair_code', lambda: 'fixture-one-use-code')
    urls = []
    def open_browser(url):
        urls.append(url)
        return result
    monkeypatch.setattr(launch.webbrowser, 'open', open_browser)
    assert launch.main() == expected
    assert urls == [f'http://127.0.0.1:{launch.PORT}/#pair=fixture-one-use-code']
    assert 'fixture-one-use-code' not in capsys.readouterr().out


def test_launcher_does_not_open_another_workspace_while_waiting(monkeypatch):
    other = {'service': 'SceneFlow Studio Agent', 'version': launch.VERSION, 'workspace_key': 'other'}
    responses = iter([None] + [other] * 30)
    monkeypatch.setattr(launch, 'get', lambda _: next(responses))
    monkeypatch.setattr(launch.sys, 'argv', ['launch.py', '--quiet'])
    monkeypatch.setattr(launch, 'settings', {'auto_start_comfy': False, 'auto_start_ollama': False})
    monkeypatch.setattr(launch.time, 'sleep', lambda _: None)
    monkeypatch.setattr(launch, 'start', lambda *args: None)
    monkeypatch.setattr(launch, 'rotate_pair_code', lambda: pytest.fail('rotated code for other workspace'))
    monkeypatch.setattr(launch.webbrowser, 'open', lambda _: pytest.fail('opened other workspace'))
    with pytest.raises(RuntimeError):
        launch.main()


def test_foreign_workspace_is_reported_before_starting_anything(monkeypatch):
    health = {'service': 'SceneFlow Studio Agent', 'version': launch.VERSION, 'workspace_key': 'somewhere-else'}
    monkeypatch.setattr(launch, 'get', lambda _: health)
    monkeypatch.setattr(launch, 'start', lambda *args: pytest.fail('started a program on a foreign connection'))
    with pytest.raises(launch.PortInUseError):
        launch.main()


def test_late_collision_retry_skips_optional_service_startup(monkeypatch):
    health = {'service': 'SceneFlow Studio Agent', 'version': launch.VERSION, 'workspace_key': launch.WORKSPACE_KEY}
    monkeypatch.setattr(launch.sys, 'argv', ['launch.py', '--quiet', '--no-browser', '--skip-optional-start'])
    monkeypatch.setattr(launch, 'settings', {'auto_start_comfy': True, 'auto_start_ollama': True})
    def only_health(url):
        assert url.endswith('/api/health')
        return health
    monkeypatch.setattr(launch, 'get', only_health)
    monkeypatch.setattr(launch, 'start', lambda *args: pytest.fail('started a second optional service'))
    monkeypatch.setattr(launch, 'rotate_pair_code', lambda: 'test')
    assert launch.main() == 0
