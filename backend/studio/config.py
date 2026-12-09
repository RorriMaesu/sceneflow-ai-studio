import json
import hashlib
import os
import secrets
import time
from pathlib import Path

VERSION = '0.26.1'
PHASE = 'Editing and project recovery'
ROOT = Path(os.environ.get('STUDIO_ROOT', Path(__file__).resolve().parents[2])).resolve()
APP_ROOT = Path(__file__).resolve().parents[2]
WORKSPACE_KEY = hashlib.sha256(os.path.normcase(str(ROOT)).encode()).hexdigest()[:24]
PORT = int(os.environ.get('STUDIO_PORT', '8770'))
for name in ['config', 'database', 'cache', 'temp', 'logs', 'projects', 'backups', 'workflows']:
    (ROOT / name).mkdir(parents=True, exist_ok=True)
DEFAULTS = {
    'comfy_url': 'http://127.0.0.1:8188', 'ollama_url': 'http://127.0.0.1:11434',
    'comfy_root': 'M:/ComfyUI/ComfyUI', 'ffmpeg': '', 'ffprobe': '',
    'vram_reserve_mb': 1800, 'memory_profile': 'conservative', 'disk_reserve_gb': 5,
    'pages_url': 'https://rorrimaesu.github.io/sceneflow-ai-studio/',
    'desktop_notifications': False,
    'default_mode': 'hybrid',
    'default_llm': 'auto',
    'default_image_workflow': 'auto',
    'default_video_workflow': 'auto',
    'default_qa_model': 'auto',
    'default_qa_enabled': False,
    'default_qa_regenerate': True,
    'default_voice': 'Ryan',
    'default_chain_style_reference': False,
    'default_auto_audio': True,
    'default_audio_style': 'dialogue',
    'default_auto_captions': True,
    'default_step_down_on_oom': True,
}
SETTINGS_FILE = ROOT / 'config' / 'settings.json'
settings = {**DEFAULTS, **(json.loads(SETTINGS_FILE.read_text(encoding='utf-8-sig')) if SETTINGS_FILE.exists() else {})}
ALLOWED_ORIGINS = {f'http://127.0.0.1:{PORT}', f'http://localhost:{PORT}', 'http://127.0.0.1:5173', 'http://localhost:5173', 'https://rorrimaesu.github.io'}
SECRET_FILE = ROOT / 'config' / 'agent.json'
if SECRET_FILE.exists():
    private = json.loads(SECRET_FILE.read_text())
else:
    private = {'secret': secrets.token_hex(32), 'pair_code': '', 'pair_expires': 0}


def rotate_pair_code():
    private.update(pair_code=secrets.token_urlsafe(9), pair_expires=time.time() + 600)
    temporary=SECRET_FILE.with_name(SECRET_FILE.name+'.'+secrets.token_hex(4)+'.tmp')
    temporary.write_text(json.dumps(private, indent=2), encoding='utf-8')
    os.replace(temporary,SECRET_FILE)
    return private['pair_code']


def save_settings(values):
    updated = {**settings, **values}
    temporary = SETTINGS_FILE.with_name('settings.' + secrets.token_hex(8) + '.tmp')
    try:
        temporary.write_text(json.dumps(updated, indent=2), encoding='utf-8')
        os.replace(temporary, SETTINGS_FILE)
    finally:
        temporary.unlink(missing_ok=True)
    settings.update(values)


if not private['pair_code'] or private['pair_expires'] < time.time():
    rotate_pair_code()
