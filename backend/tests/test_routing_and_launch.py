import os
from unittest.mock import patch

import pytest

from .test_foundation import connected
from studio.config import VERSION, installation_id


def test_studio_reads_reach_api_before_frontend_fallback(connected):
    client, headers, store = connected
    production = client.post(
        '/api/productions', headers=headers,
        json={'title': 'Route check', 'purpose': 'series'},
    )
    assert production.status_code == 200
    project = store.create_project('Draft check')

    master = client.get(f"/api/productions/{production.json()['id']}/master", headers=headers)
    assert master.status_code == 200
    assert master.json()['episodes'] == []
    drafts = client.get(f"/api/projects/{project['id']}/script-drafts", headers=headers)
    assert drafts.status_code == 200
    assert drafts.json() == []
    updates = client.get('/api/app-updates', headers=headers)
    assert updates.status_code == 200
    assert updates.json()['installed'] == VERSION
    assert client.get('/api/unknown-operation', headers=headers).status_code == 404


@pytest.mark.parametrize('inherited,configured,expected', [
    (None, None, None),
    ('existing-models', None, 'existing-models'),
    ('existing-models', 'chosen-models', 'chosen-models'),
])
def test_windows_launch_keeps_model_selection_and_portable_comfy_paths(
    tmp_path, monkeypatch, inherited, configured, expected,
):
    # The command-line launcher sets its own process environment at import.
    with patch.dict(os.environ):
        import launch

    root = tmp_path / 'SceneFlow'
    root.mkdir()
    comfy = tmp_path / 'ComfyUI portable' / 'run_nvidia_gpu.bat'
    comfy.parent.mkdir()
    comfy.touch()
    ollama = tmp_path / 'ollama.exe'
    ollama.touch()
    config = {
        'comfy_launcher': str(comfy), 'comfy_url': 'http://127.0.0.1:8188',
        'ollama_url': 'http://127.0.0.1:11434',
    }
    if configured:
        config['ollama_models'] = str(tmp_path / configured)
    if inherited:
        monkeypatch.setenv('OLLAMA_MODELS', str(tmp_path / inherited))
    else:
        monkeypatch.delenv('OLLAMA_MODELS', raising=False)
    monkeypatch.setattr(launch, 'root', root)
    monkeypatch.setattr(launch, 'settings', config)
    monkeypatch.setattr(launch.shutil, 'which', lambda _: str(ollama))
    monkeypatch.setattr(launch.sys, 'argv', ['launch.py', '--quiet', '--no-browser'])
    monkeypatch.setattr(launch, 'rotate_pair_code', lambda: 'test-code')
    health = {'service': 'SceneFlow Studio Agent', 'version': VERSION, 'installation_id': installation_id(root)}
    monkeypatch.setattr(launch, 'get', lambda url: health if url.endswith('/api/health') else None)
    with patch.object(launch.subprocess, 'Popen') as spawn:
        launch.main()

    comfy_call, ollama_call = spawn.call_args_list
    assert comfy_call.args[0][-1] == str(comfy)
    assert comfy_call.kwargs['cwd'] == comfy.parent
    assert ollama_call.args[0] == [str(ollama), 'serve']
    assert ollama_call.kwargs['env'].get('OLLAMA_MODELS') == (str(tmp_path / expected) if expected else None)
    assert not (root / 'models').exists()


@pytest.mark.parametrize('when', ['before_launch', 'during_startup'])
def test_pairing_link_is_only_issued_for_the_current_installation(connected, tmp_path, monkeypatch, when):
    from unittest.mock import Mock

    with patch.dict(os.environ):
        import launch

    client, _, _ = connected
    health = client.get('/api/health').json()
    other_folder = tmp_path / 'Second installation'
    assert health['installation_id'] != installation_id(other_folder)
    monkeypatch.setattr(launch, 'root', other_folder)
    monkeypatch.setattr(launch, 'settings', {'auto_start_comfy': False, 'auto_start_ollama': False})
    monkeypatch.setattr(launch, 'get', Mock(side_effect=[health] if when == 'before_launch' else [None, health]))
    with patch.object(launch, 'start') as start, patch.object(launch, 'rotate_pair_code') as rotate, patch.object(launch.webbrowser, 'open') as browser:
        with pytest.raises(RuntimeError, match='another SceneFlow installation.*STOP_STUDIO'):
            launch.main()
        assert start.call_count == (when == 'during_startup')
        rotate.assert_not_called()
        browser.assert_not_called()


def test_legacy_agent_requires_a_verified_listener(tmp_path, monkeypatch):
    from types import SimpleNamespace
    from unittest.mock import Mock
    import psutil

    with patch.dict(os.environ):
        import launch

    monkeypatch.setattr(launch, 'root', tmp_path)
    old_health = {'service': 'SceneFlow Studio Agent', 'version': 'older'}
    process = Mock()
    monkeypatch.setattr(launch, 'owned_process', lambda: process)
    listener = SimpleNamespace(status=psutil.CONN_LISTEN, laddr=SimpleNamespace(port=launch.PORT))
    process.net_connections.return_value = [listener]
    launch.verify_installation(old_health)
    listener.laddr.port += 1
    with pytest.raises(RuntimeError, match='another SceneFlow installation'):
        launch.verify_installation(old_health)
