import asyncio
import json
from pathlib import Path
from unittest.mock import AsyncMock

import pytest

from studio import comfy_setup as setup


@pytest.mark.parametrize('address', ['https://localhost:8188', 'http://192.168.0.1:8188', 'http://127.0.0.1:0',
                                      'http://user@localhost:8188', 'http://localhost:90000', 'file:///C:/path',
                                      'http://localhost:8188/admin', 'http://localhost:8188?url=elsewhere'])
def test_connect_accepts_only_local_engine_origin(address):
    with pytest.raises(ValueError):
        setup.local_address(address)
    assert setup.local_address('localhost:8111/') == 'http://127.0.0.1:8111'


def install(root):
    source = root/'ComfyUI'
    (source/'models').mkdir(parents=True)
    (source/'comfy').mkdir()
    (source/'main.py').touch()
    (source/'folder_paths.py').touch()
    return source


def test_cancel_and_bad_native_selection_preserve_saved_engine(tmp_path, monkeypatch):
    saved = []
    monkeypatch.setattr(setup,'save_settings',saved.append)
    monkeypatch.setattr(setup,'pick_folder',lambda title: None)
    assert setup.choose_installation() is False
    monkeypatch.setattr(setup,'pick_folder',lambda title: str(tmp_path))
    with pytest.raises(ValueError, match='extracted ComfyUI'):
        setup.choose_installation()
    assert not saved
    source = install(tmp_path)
    assert setup.choose_installation()
    assert saved == [{'first_shot_comfy_root':str(source)}]


def test_inventory_exact_live_choices_incomplete_and_alternative_model_base(tmp_path, monkeypatch):
    source = install(tmp_path)
    base = tmp_path/'My models'
    root = base/'models'
    (root/'vae').mkdir(parents=True)
    (root/'vae'/'wan_2.1_vae.safetensors').write_bytes(b'partial')
    stats = {'system': {'comfyui_version':'0.test','argv':[str(source/'main.py'),'--base-directory',str(base)]}, 'devices':[]}
    info = {}
    for folder, (loader,field) in setup.LOADERS.items():
        names = [name for group,f,name,size in setup.MODELS if f==folder]
        info[loader]={'input':{'required':{field:[names]}}}
    value = asyncio.run(setup.engine_status(info,True,stats))
    assert value['connected'] and value['model_folder']==str(root)
    assert value['catalog_bytes']==55316253839
    missing = [x for x in value['models'] if x['installed'] is False]
    assert len(missing)==1 and missing[0]['incomplete'] and missing[0]['name']=='wan_2.1_vae.safetensors'
    assert value['download_bytes']==253815318
    assert all(m['url'].startswith('https://huggingface.co/Comfy-Org/') for m in value['models'])


def test_failed_connect_never_changes_saved_address(monkeypatch):
    saved = []
    monkeypatch.setattr(setup,'save_settings',saved.append)
    monkeypatch.setattr(setup,'probe',AsyncMock(return_value=None))
    with pytest.raises(ValueError,match='did not answer'):
        asyncio.run(setup.connect('localhost:8131'))
    assert not saved


def test_running_comfy_is_reused_without_spawn_or_download(monkeypatch):
    monkeypatch.setattr(setup,'probe',AsyncMock(return_value={'system':{'comfyui_version':'test'},'devices':[]}))
    monkeypatch.setattr(setup.subprocess,'Popen',lambda *a,**kw:pytest.fail('should reuse running ComfyUI'))
    assert asyncio.run(setup.start_engine())['state']=='connected'


def test_missing_engine_and_bad_saved_address_can_be_recovered(monkeypatch):
    monkeypatch.setitem(setup.settings,'comfy_url','http://remote.example')
    monkeypatch.setattr(setup,'find_installation',lambda:None)
    v=asyncio.run(setup.engine_status())
    assert v['address']=='http://127.0.0.1:8188' and v['download_bytes'] is None
    assert not v['connected'] and not v['can_start']
    assert all(m['installed'] is None for m in v['models'])

def test_current_and_older_install_flags(tmp_path):
    root=install(tmp_path)
    parser=root/'comfy'/'cli_args.py'
    parser.write_text("parser.add_argument('--disable-pinned-memory')\n",encoding='utf-8')
    assert setup.startup_flags(root)==['--disable-pinned-memory']
    parser.write_text("\n".join("parser.add_argument("+repr(f)+")" for f in
        ('--fast-disk','--disable-pinned-memory','--disable-async-offload')),encoding='utf-8')
    assert setup.startup_flags(root)==['--fast-disk','--disable-pinned-memory','--disable-async-offload']


def test_start_portable_uses_requested_drive_and_loopback(tmp_path,monkeypatch):
    import socket
    import sys
    root=install(tmp_path)
    (root/'main.py').write_text("""import os, json, sys
from http.server import ThreadingHTTPServer,BaseHTTPRequestHandler
from pathlib import Path
Path(os.environ['TEMP'],'settings.json').write_text(json.dumps({'args':sys.argv, 'torch':os.environ['TORCH_HOME'],'hf':os.environ['HF_HUB_CACHE']}))
class H(BaseHTTPRequestHandler):
 def do_GET(self):
  self.send_response(200);self.end_headers();self.wfile.write(json.dumps({'system':{'comfyui_version':'test'},'devices':[]}).encode())
ThreadingHTTPServer(('127.0.0.1',int(sys.argv[sys.argv.index('--port')+1])),H).serve_forever()""",encoding='utf-8')
    with socket.socket() as sock:
        sock.bind(('127.0.0.1',0))
        port=sock.getsockname()[1]
    (tmp_path/'logs').mkdir()
    cache=tmp_path/'data drive'
    monkeypatch.setitem(setup.settings,'comfy_url',f'http://127.0.0.1:{port}')
    monkeypatch.setattr(setup,'find_installation',lambda:root)
    monkeypatch.setattr(setup,'private_python',lambda root:Path(sys.executable))
    monkeypatch.setattr(setup.storage,'role_folder',lambda role:cache)
    monkeypatch.setattr(setup.storage,'worker_environment',lambda:{**__import__('os').environ})
    monkeypatch.setattr(setup,'ROOT',tmp_path)
    monkeypatch.setattr(setup,'_launched',None)
    try:
        assert asyncio.run(setup.start_engine())['state']=='connected'
        pid=setup._launched.pid
        observed=json.loads((cache/'comfy-engine/temp/settings.json').read_text())
        assert Path(observed['hf']).is_relative_to(cache) and Path(observed['torch']).is_relative_to(cache)
        for key in ['--user-directory','--temp-directory','--output-directory','--input-directory']:
            assert Path(observed['args'][observed['args'].index(key)+1]).is_relative_to(cache)
        assert asyncio.run(setup.start_engine())['state']=='connected' and setup._launched.pid==pid
    finally:
        if setup._launched is not None:
            setup._launched.terminate()
            setup._launched.wait(8)
