import os
from unittest.mock import patch

import pytest

from .test_foundation import connected
from studio.config import VERSION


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
    health = {'service': 'SceneFlow Studio Agent', 'version': VERSION}
    monkeypatch.setattr(launch, 'get', lambda url: health if url.endswith('/api/health') else None)
    with patch.object(launch.subprocess, 'Popen') as spawn:
        launch.main()

    comfy_call, ollama_call = spawn.call_args_list
    assert comfy_call.args[0][-1] == str(comfy)
    assert comfy_call.kwargs['cwd'] == comfy.parent
    assert ollama_call.args[0] == [str(ollama), 'serve']
    assert ollama_call.kwargs['env'].get('OLLAMA_MODELS') == (str(tmp_path / expected) if expected else None)
    assert not (root / 'models').exists()
