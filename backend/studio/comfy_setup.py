"""Local ComfyUI discovery and setup for the guided first shot."""
import asyncio
import ast
import os
import shutil
import socket
import subprocess
from pathlib import Path
from urllib.parse import urlsplit

import httpx

from . import storage
from .config import ROOT, save_settings, settings
from .store import db
from .comfy_weights import MODELS, publisher_url
from .windows_folders import pick_folder


PORTABLE_GUIDE = 'https://docs.comfy.org/installation/comfyui_portable_windows'
LOADERS = {'diffusion_models': ('UNETLoader', 'unet_name'), 'text_encoders': ('CLIPLoader', 'clip_name'),
           'vae': ('VAELoader', 'vae_name'), 'loras': ('LoraLoaderModelOnly', 'lora_name')}
_launch_lock = asyncio.Lock()
_launched = None


def local_address(value):
    value = str(value).strip()
    if '://' not in value:
        value = 'http://' + value
    try:
        parsed = urlsplit(value)
        port = parsed.port if parsed.port is not None else 80
    except ValueError:
        raise ValueError('Enter the local address shown by ComfyUI, such as http://127.0.0.1:8188.') from None
    if (parsed.scheme != 'http' or parsed.hostname not in ('127.0.0.1', 'localhost') or parsed.username is not None
            or parsed.password is not None or parsed.path not in ('', '/') or parsed.query or parsed.fragment or not 1 <= port <= 65535):
        raise ValueError('Use the local ComfyUI address on this PC, such as http://127.0.0.1:8188.')
    return f'http://127.0.0.1:{port}'


def installation_at(folder):
    if not folder:
        return None
    base = Path(folder)
    if not base.is_absolute() or str(base).startswith('\\\\'):
        return None
    for p in (base, base / 'ComfyUI'):
        if (p / 'main.py').is_file() and (p / 'folder_paths.py').is_file() and (p / 'comfy').is_dir():
            return p
    return None


def find_installation():
    selected = settings.get('first_shot_comfy_root')
    if selected:
        return installation_at(selected)
    for candidate in (settings.get('comfy_root'), ROOT.parent / 'ComfyUI', ROOT.parent / 'ComfyUI_windows_portable'):
        root = installation_at(candidate)
        if root:
            return root
    if os.name == 'nt':
        import ctypes
        volumes = ctypes.windll.kernel32.GetLogicalDrives()
        for n in range(26):
            if not volumes & (1 << n):
                continue
            drive = Path(chr(65 + n) + ':\\')
            if ctypes.windll.kernel32.GetDriveTypeW(str(drive)) != 3:
                continue
            for name in ('ComfyUI', 'ComfyUI_windows_portable'):
                root = installation_at(drive / name)
                if root:
                    return root
    return None


def private_python(root):
    if root:
        exe = root.parent / 'python_embeded' / 'python.exe'
        if exe.is_file() and os.name == 'nt':
            return exe
    return None


def startup_flags(root):
    """Use only switches declared by this installation's own argument parser."""
    try:
        source = (root/'comfy'/'cli_args.py').read_text(encoding='utf-8-sig')
        declared = {a.value for call in ast.walk(ast.parse(source)) if isinstance(call,ast.Call)
                    and isinstance(call.func,ast.Attribute) and call.func.attr=='add_argument'
                    for a in call.args if isinstance(a,ast.Constant) and isinstance(a.value,str)}
    except (OSError, SyntaxError, UnicodeError):
        declared = set()
    return [flag for flag in ('--disable-auto-launch','--fast-disk','--disable-pinned-memory','--disable-async-offload')
            if flag in declared]


async def probe(address):
    try:
        async with httpx.AsyncClient(timeout=2, trust_env=False) as client:
            r = await client.get(address + '/system_stats')
            r.raise_for_status()
            data = r.json()
        if (isinstance(data,dict) and isinstance(data.get('system'),dict) and data['system'].get('comfyui_version')
                and isinstance(data.get('devices'),list)):
            return data
    except (httpx.HTTPError, OSError, ValueError):
        pass
    return None


async def loader_info(address):
    async with httpx.AsyncClient(timeout=4, trust_env=False) as client:
        async def fetch(loader):
            r = await client.get(address + '/object_info/' + loader)
            r.raise_for_status()
            return r.json()
        results = await asyncio.gather(*(fetch(loader) for loader, _ in LOADERS.values()), return_exceptions=True)
    return {k: v for result in results if isinstance(result,dict) for k,v in result.items()}


def visible_filenames(info, folder):
    loader, field = LOADERS[folder]
    spec = info.get(loader, {}).get('input', {}).get('required', {}).get(field, [])
    if isinstance(spec, list) and spec:
        if isinstance(spec[0], list):
            return spec[0]
        if len(spec)>1 and isinstance(spec[1],dict) and isinstance(spec[1].get('options'),list):
            return spec[1]['options']
    return None


def runtime_paths(stats):
    args = (stats or {}).get('system', {}).get('argv', [])
    if not isinstance(args,list):
        return None, None
    root = next((installation_at(Path(x).parent) for x in args if isinstance(x,str)
                 and Path(x).is_absolute() and Path(x).name == 'main.py'), None)
    if '--base-directory' in args:
        at = args.index('--base-directory')+1
        if at<len(args) and isinstance(args[at],str) and Path(args[at]).is_absolute():
            return root, Path(args[at])/'models'
    return root, (root/'models' if root else None)


async def engine_status(info=None, connected=None, stats=None):
    try:
        address = local_address(settings['comfy_url'])
    except ValueError:
        address, connected, stats = 'http://127.0.0.1:8188', False, None
    if stats is None and connected is not False:
        stats = await probe(address)
    online = bool(stats)
    live_root, model_folder = runtime_paths(stats)
    root = live_root or await asyncio.to_thread(find_installation)
    if not model_folder and root:
        model_folder = root/'models'
    if online and info is None:
        info = await loader_info(address)
    models = []
    for group, folder, name, size in MODELS:
        names = visible_filenames(info or {}, folder) if online else None
        path = (model_folder or Path('ComfyUI/models')) / folder / name
        try:
            disk_size = path.stat().st_size if model_folder is not None and path.is_file() else None
        except OSError:
            disk_size = None
        on_disk = disk_size == size
        incomplete = disk_size is not None and not on_disk
        installed = (not incomplete and name in names) if names is not None else None
        models.append({'name': name, 'group': group, 'bytes': size, 'path': str(path), 'on_disk': on_disk,
                       'incomplete': incomplete, 'installed': installed,
                       'url': publisher_url(folder,name,'blob')})
    try:
        free = shutil.disk_usage(model_folder).free if model_folder else None
    except OSError:
        free = None
    return {'address': address, 'connected': online, 'version': stats['system']['comfyui_version'] if stats else None,
            'installation': str(root) if root else None, 'model_folder': str(model_folder) if model_folder else None,
            'folder_unavailable': bool(settings.get('first_shot_comfy_root')) and not root,
            'can_start': bool(private_python(root)) and not online, 'models': models, 'free_bytes': free,
            'process_state': 'running' if online else ('starting' if is_starting() else ('crashed' if exited_unexpectedly() is not None else 'idle')),
            'exit_code': exited_unexpectedly() if not online else None,
            'disk_download_bytes': sum(m['bytes'] for m in models if not m['on_disk']) if model_folder is not None else None,
            'download_bytes': sum(m['bytes'] for m in models if m['installed'] is False and not m['on_disk']) if all(m['installed'] is not None for m in models) else None,
            'catalog_bytes': sum(m['bytes'] for m in models), 'portable_guide': PORTABLE_GUIDE}


async def connect(address):
    address = local_address(address)
    if not await probe(address):
        raise ValueError('ComfyUI did not answer at that address. Open ComfyUI and check the address in its window, then try again.')
    try:
        old_address = local_address(settings['comfy_url'])
    except ValueError:
        old_address = None
    if address != old_address:
        if db.one("SELECT id FROM jobs WHERE kind IN ('image','video') AND status IN ('running','submitted','reconciling') LIMIT 1"):
            raise ValueError('Wait for the current image or animation to finish before changing the ComfyUI connection.')
        save_settings({'comfy_url': address})
    return await engine_status()


def choose_installation():
    selection = pick_folder('Choose the ComfyUI installation folder on this PC')
    if not selection:
        return False
    root = installation_at(selection)
    if not root:
        raise ValueError('Choose the extracted ComfyUI folder that contains main.py, or its enclosing portable folder.')
    save_settings({'first_shot_comfy_root': str(root)})
    return True


def is_starting():
    return _launched is not None and _launched.poll() is None


def exited_unexpectedly():
    if _launched is None:
        return None
    return _launched.poll()


def stop_managed():
    """Stop Studio-started idle ComfyUI process so audio/export work can reclaim host RAM."""
    global _launched
    proc = _launched
    if proc is None:
        return False
    _launched = None
    if proc.poll() is not None:
        return False
    try:
        proc.terminate()
        proc.wait(timeout=5)
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.wait(timeout=3)
    except OSError:
        pass
    return True


async def start_engine(wait_seconds: int = 12):
    global _launched
    try:
        address = local_address(settings['comfy_url'])
    except ValueError:
        address = 'http://127.0.0.1:8188'
        save_settings({'comfy_url': address})
    port = urlsplit(address).port
    async with _launch_lock:
        if await probe(address):
            return {'state': 'connected', 'message': 'Your existing ComfyUI is connected.'}
        if _launched is not None and _launched.poll() is None:
            return {'state': 'starting', 'message': 'ComfyUI is opening. Check the connection again in a moment.'}
        _launched = None
        with socket.socket() as sock:
            sock.settimeout(.5)
            if sock.connect_ex(('127.0.0.1', port)) == 0:
                raise ValueError('Another program is using this address. Open your ComfyUI app and connect using the address it shows.')
        root = await asyncio.to_thread(find_installation)
        python = private_python(root)
        if not python:
            raise ValueError('Choose an extracted ComfyUI Portable folder or open your existing ComfyUI app and enter its local address.')
        work = storage.role_folder('cache')/'comfy-engine'
        folders = {k: work/k for k in ('temp', 'cache', 'user', 'input', 'output')}
        for folder in folders.values():
            folder.mkdir(exist_ok=True,parents=True)
        env = {**storage.worker_environment(), 'TEMP': str(folders['temp']), 'TMP': str(folders['temp']), 'TMPDIR': str(folders['temp']),
               'PYTHONDONTWRITEBYTECODE': '1', 'PYTHONUNBUFFERED': '1', 'PYTHONIOENCODING': 'utf-8', 'XDG_CACHE_HOME': str(folders['cache'])}
        for key, name in {'HF_HOME':'huggingface','TORCH_HOME':'torch','CUDA_CACHE_PATH':'cuda','TRITON_CACHE_DIR':'triton',
                          'TORCHINDUCTOR_CACHE_DIR':'torchinductor','PIP_CACHE_DIR':'pip','NUMBA_CACHE_DIR':'numba',
                          'HF_HUB_CACHE':'huggingface/hub','HUGGINGFACE_HUB_CACHE':'huggingface/hub',
                          'MPLCONFIGDIR':'matplotlib','TORCH_EXTENSIONS_DIR':'torch-extensions'}.items():
            env[key]=str(folders['cache']/name)
        cmd = [str(python), '-s', '-B', str(root/'main.py'), '--listen','127.0.0.1','--port',str(port),
               *startup_flags(root),'--temp-directory',str(folders['temp']),
               '--input-directory',str(folders['input']),'--output-directory',str(folders['output']),'--user-directory',str(folders['user'])]
        log = ROOT/'logs'/'first-shot-comfy.log'
        try:
            with log.open('ab') as stream:
                _launched = subprocess.Popen(cmd,cwd=root,env=env,stdin=subprocess.DEVNULL,stdout=stream,stderr=subprocess.STDOUT,
                                             creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
        except OSError as error:
            raise ValueError(f'Windows could not start ComfyUI in {root}. Open that installation with its usual launcher and connect to its local address.') from error
    if wait_seconds <= 0:
        await asyncio.sleep(0.1)
        if _launched.poll() is not None:
            raise ValueError(f'ComfyUI closed before it was ready. You can open its usual launcher, or check {log}.')
        if await probe(address):
            return {'state': 'connected', 'message': 'ComfyUI is connected.'}
        return {'state': 'starting', 'message': 'ComfyUI is opening in the background.'}
    for _ in range(wait_seconds):
        await asyncio.sleep(1)
        if await probe(address):
            return {'state': 'connected', 'message': 'ComfyUI is connected.'}
        if _launched.poll() is not None:
            raise ValueError(f'ComfyUI closed before it was ready. You can open its usual launcher, or check {log}.')
    return {'state': 'starting', 'message': 'ComfyUI is still opening. Check the connection again in a moment.'}
