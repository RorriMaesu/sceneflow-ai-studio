"""One-click Windows startup; only process-local environment changes."""
import json
import os
import shutil
import subprocess
import sys
import time
import urllib.request
import webbrowser
from pathlib import Path
from urllib.parse import quote, urlsplit

app_root=Path(__file__).resolve().parents[1]
root=Path(os.environ.setdefault('STUDIO_ROOT',str(app_root))).resolve()
os.environ.update(TEMP=str(root/'temp'),TMP=str(root/'temp'),PYTHONIOENCODING='utf-8')
from studio.config import PORT,VERSION,WORKSPACE_KEY,rotate_pair_code,save_settings,settings


class PortInUseError(RuntimeError):
    """The supplied port already belongs to another service. No programs have been started."""


def get(url):
    try:
        if urlsplit(url).hostname in {'localhost', '127.0.0.1', '::1'}:
            opener = urllib.request.build_opener(urllib.request.ProxyHandler({})).open
        else:
            opener = urllib.request.urlopen
        with opener(url,timeout=2) as response:return json.load(response)
    except Exception:return None


def prepare_workspace():
    """Apply the location selected in the Windows installer to a new workspace."""
    if settings.get('setup_complete'):
        return
    from studio import storage
    if storage.db.one('SELECT 1 FROM projects LIMIT 1'):
        return
    existing = storage.status()
    if existing['routes']:
        # Finish an interrupted setup only when every role already uses the installer default.
        intended = str(root / 'library')
        matches = {r['id'] for r in existing['roots'] if r['path'] == intended and r['available']}
        if set(existing['routes']) != set(storage.ROLES) or not set(existing['routes'].values()) <= matches:
            return
    else:
        storage.recommended(fill_missing=True)
    save_settings({'setup_complete': True})


def ready_for_this_workspace(health):
    return bool(isinstance(health, dict) and health.get('service') == 'SceneFlow Studio Agent'
                and health.get('workspace_key') == WORKSPACE_KEY and health.get('version') == VERSION)


def start(arguments,name,environment=None):
    logs=root/'logs';logs.mkdir(exist_ok=True)
    with (logs/(name+'_stdout.log')).open('a',encoding='utf-8') as output,(logs/(name+'_stderr.log')).open('a',encoding='utf-8') as error:
        return subprocess.Popen(arguments,cwd=root,env=environment or os.environ.copy(),stdin=subprocess.DEVNULL,stdout=output,stderr=error,creationflags=0x08000000 if os.name=='nt' else 0)


def stop_owned_agent():
    import psutil
    path=root/'config'/'agent.pid'
    if not path.exists():return False
    try:
        process=psutil.Process(int(path.read_text()))
        command=process.cmdline()
        expected=str((app_root/'backend'/'run.py').resolve()).casefold()
        if not any(str(Path(arg).resolve()).casefold()==expected for arg in command[1:] if arg.endswith('run.py')):return False
        process.terminate();process.wait(timeout=10);return True
    except (psutil.NoSuchProcess,ValueError):return True


def main():
    address=f'http://127.0.0.1:{PORT}'
    if '--prepare-workspace' in sys.argv:
        prepare_workspace()
        return 0
    if '--stop' in sys.argv:
        print('Studio Agent stopped; saved jobs can recover on the next launch.' if stop_owned_agent() else 'No owned Studio Agent was found.');return
    current=get(address+'/api/health')
    if '--issue-pair-code' in sys.argv:
        if not ready_for_this_workspace(current):
            raise PortInUseError('This connection does not belong to the selected Studio.')
        rotate_pair_code()
        return 0
    if current and (not isinstance(current,dict) or current.get('service')!='SceneFlow Studio Agent'):
        raise PortInUseError('Another service occupies the Studio port.')
    if current and current.get('workspace_key')!=WORKSPACE_KEY and (root!=app_root or current.get('workspace_key')):
        raise PortInUseError('This port is already serving a different workspace.')
    if current and current.get('version')!=VERSION:
        if not stop_owned_agent():raise RuntimeError('An older agent is running outside this installation. Close it before opening this version.')
        current=None
    child=None if current else start([sys.executable,str(app_root/'backend'/'run.py')],'agent_launcher')
    for _ in range(30):
        health=get(address+'/api/health')
        if ready_for_this_workspace(health):break
        if health and (not isinstance(health,dict) or health.get('service')!='SceneFlow Studio Agent' or
                       health.get('workspace_key')!=WORKSPACE_KEY):
            raise PortInUseError('Another program took this connection while Studio was opening.')
        code=child.poll() if child is not None else None
        if code==4:raise PortInUseError('Another program has reserved this local connection.')
        if code==5:return 5  # The native launcher can find this workspace's existing listener.
        if code is not None:raise RuntimeError('Studio stopped during startup. See the local agent launcher log.')
        time.sleep(1)
    else:raise RuntimeError('Studio did not start. See the local agent launcher log.')
    # An older running updater cannot install its own successor's release-inventory logic.
    # This helper waits for that updater to finish reopening Studio before touching the journal.
    update_file = root / 'local' / 'app-update.json'
    if root == app_root and update_file.is_file():
        plan = json.loads(update_file.read_text(encoding='utf-8'))
        if plan.get('state') == 'applied' and plan.get('version') == VERSION and not plan.get('managed_release'):
            start([sys.executable, '-B', str(root / 'backend/apply_update.py'), '--root', str(root),
                   '--finish-legacy'], 'update-inventory')
    comfy=Path(settings.get('comfy_launcher','M:/ComfyUI/run_nvidia_gpu.bat'))
    start_optional='--skip-optional-start' not in sys.argv
    if start_optional and settings.get('auto_start_comfy',True) and not get(settings['comfy_url']+'/system_stats') and comfy.is_file():
        start(['cmd.exe','/d','/c',str(comfy)],'comfy_launcher')
    ollama=shutil.which('ollama') or str(Path(os.environ.get('LOCALAPPDATA',''))/'Programs'/'Ollama'/'ollama.exe')
    if start_optional and settings.get('auto_start_ollama',True) and not get(settings['ollama_url']+'/api/tags') and Path(ollama).is_file():
        model_root=Path(settings.get('ollama_models','M:/AiStudio/OllamaModels'))
        if not model_root.exists():model_root=root/'models'/'ollama';model_root.mkdir(parents=True,exist_ok=True)
        env={**os.environ,'OLLAMA_HOST':'127.0.0.1:11434','OLLAMA_MODELS':str(model_root),'OLLAMA_ORIGINS':address,'OLLAMA_KEEP_ALIVE':'5m','OLLAMA_NO_CLOUD':'1'}
        start([ollama,'serve'],'ollama_launcher',env)
    code=rotate_pair_code()
    print('SceneFlow is ready at '+address)
    if '--quiet' not in sys.argv:print('One-use pairing code: '+code+' (10 minutes)')
    print('The browser can close while production continues. Use STOP_STUDIO.bat to stop only this agent.')
    if '--no-browser' not in sys.argv:
        try:
            opened = webbrowser.open(address+'/#pair='+quote(code))
        except (webbrowser.Error, OSError):
            opened = False
        if not opened:
            print('Studio is ready. Use Copy sign-in link and paste it into a browser on this computer.')
            return 3
    return 0


if __name__=='__main__':
    try:sys.exit(main())
    except PortInUseError as error:
        print('Startup could not finish: '+str(error));sys.exit(4)
    except Exception as error:
        print('Startup could not finish: '+str(error));sys.exit(1)
