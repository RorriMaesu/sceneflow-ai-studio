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
from urllib.parse import quote

root=Path(__file__).resolve().parents[1]
os.environ['STUDIO_ROOT']=str(root)
os.environ.update(TEMP=str(root/'temp'),TMP=str(root/'temp'),PYTHONIOENCODING='utf-8')
from studio.config import PORT,VERSION,installation_id,rotate_pair_code,settings


def get(url):
    try:
        with urllib.request.urlopen(url,timeout=2) as response:return json.load(response)
    except Exception:return None


def start(arguments,name,environment=None,*,cwd=None):
    logs=root/'logs';logs.mkdir(exist_ok=True)
    with (logs/(name+'_stdout.log')).open('a',encoding='utf-8') as output,(logs/(name+'_stderr.log')).open('a',encoding='utf-8') as error:
        return subprocess.Popen(arguments,cwd=cwd or root,env=environment or os.environ.copy(),stdin=subprocess.DEVNULL,stdout=output,stderr=error,creationflags=0x08000000 if os.name=='nt' else 0)


def owned_process():
    import psutil
    path=root/'config'/'agent.pid'
    try:
        process=psutil.Process(int(path.read_text()))
        command=process.cmdline()
        expected=str((root/'backend'/'run.py').resolve()).casefold()
        if any(str(Path(arg).resolve()).casefold()==expected for arg in command[1:] if arg.endswith('run.py')):
            return process
    except (OSError, psutil.Error, ValueError):
        pass
    return None


def stop_owned_agent():
    process = owned_process()
    if not process:
        return False
    process.terminate()
    process.wait(timeout=10)
    return True


def verify_installation(health):
    if health.get('service') != 'SceneFlow Studio Agent':
        raise RuntimeError('Another service occupies the Studio port.')
    marker = health.get('installation_id')
    if marker == installation_id(root):
        return
    if not marker:
        # Earlier releases only wrote a PID file. Verify the listener as well as its command.
        import psutil
        process = owned_process()
        try:
            if process and any(c.status == psutil.CONN_LISTEN and c.laddr.port == PORT
                               for c in process.net_connections(kind='inet')):
                return
        except (OSError, psutil.Error):
            pass
    raise RuntimeError(f'Port {PORT} is in use by another SceneFlow installation. '
                       'Use its open studio, or run STOP_STUDIO.bat in its folder and then START_STUDIO.bat in this folder.')


def main():
    address=f'http://127.0.0.1:{PORT}'
    if '--stop' in sys.argv:
        print('Studio Agent stopped; saved jobs can recover on the next launch.' if stop_owned_agent() else 'No owned Studio Agent was found.');return
    current=get(address+'/api/health')
    if current:verify_installation(current)
    if current and current.get('version')!=VERSION:
        if not stop_owned_agent():raise RuntimeError('An older agent is running outside this installation. Close it before opening this version.')
        current=None
    comfy=Path(settings.get('comfy_launcher','M:/ComfyUI/run_nvidia_gpu.bat'))
    if settings.get('auto_start_comfy',True) and not get(settings['comfy_url']+'/system_stats') and comfy.is_file():
        comfy = comfy.resolve()
        start(['cmd.exe','/d','/c',str(comfy)],'comfy_launcher',cwd=comfy.parent)
    ollama=shutil.which('ollama') or str(Path(os.environ.get('LOCALAPPDATA',''))/'Programs'/'Ollama'/'ollama.exe')
    if settings.get('auto_start_ollama',True) and not get(settings['ollama_url']+'/api/tags') and Path(ollama).is_file():
        env={**os.environ,'OLLAMA_HOST':'127.0.0.1:11434','OLLAMA_ORIGINS':address,'OLLAMA_KEEP_ALIVE':'5m','OLLAMA_NO_CLOUD':'1'}
        if settings.get('ollama_models'):
            env['OLLAMA_MODELS'] = settings['ollama_models']
        start([ollama,'serve'],'ollama_launcher',env)
    if not current:start([str(root/'.venv'/'Scripts'/'python.exe'),str(root/'backend'/'run.py')],'agent_launcher')
    for _ in range(30):
        health=get(address+'/api/health')
        if health:
            verify_installation(health)
            if health.get('version') != VERSION:
                raise RuntimeError('The running agent has a different version. Run STOP_STUDIO.bat and then START_STUDIO.bat in this folder.')
            break
        time.sleep(1)
    else:raise RuntimeError('Studio did not start. See the local agent launcher log.')
    code=rotate_pair_code()
    print('SceneFlow is ready at '+address)
    if '--quiet' not in sys.argv:print('One-use pairing code: '+code+' (10 minutes)')
    print('The browser can close while production continues. Use STOP_STUDIO.bat to stop only this agent.')
    if '--no-browser' not in sys.argv:webbrowser.open(address+'/#pair='+quote(code))


if __name__=='__main__':
    try:main()
    except Exception as error:
        print('Startup could not finish: '+str(error));sys.exit(1)
