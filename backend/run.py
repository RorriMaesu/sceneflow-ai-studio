import os
import sys
import logging
import json
import re
import socket
from datetime import datetime,timezone
from pathlib import Path

os.environ.setdefault('STUDIO_ROOT', str(Path(__file__).resolve().parents[1]))
from studio.config import PORT, ROOT, private

if __name__ == '__main__':
    class JsonLog(logging.Formatter):
        def format(self,record):
            message=super().format(record)
            message=re.sub(r'([?&](?:ticket|token|code)=)[^&\s\"]+',r'\1[redacted]',message)
            return json.dumps({'time':datetime.now(timezone.utc).isoformat(),'level':record.levelname,'logger':record.name,'message':message})
    handler=logging.StreamHandler()
    handler.setFormatter(JsonLog())
    logging.basicConfig(level=logging.INFO,handlers=[handler],force=True)
    logging.getLogger('httpx').setLevel(logging.WARNING)
    lock=(ROOT/'database'/'agent.lock').open('a+b')
    try:
        if os.name=='nt':
            import msvcrt
            lock.seek(0)
            if not lock.read(1):
                lock.write(b'0');lock.flush()
            lock.seek(0)
            msvcrt.locking(lock.fileno(),msvcrt.LK_NBLCK,1)
        else:
            import fcntl
            fcntl.flock(lock.fileno(),fcntl.LOCK_EX|fcntl.LOCK_NB)
    except OSError:
        print('This workspace already has a running Studio agent.',flush=True)
        sys.exit(5)
    with socket.socket(socket.AF_INET,socket.SOCK_STREAM) as listener:
        if os.name=='nt':
            listener.setsockopt(socket.SOL_SOCKET,socket.SO_EXCLUSIVEADDRUSE,1)
        try:
            listener.bind(('127.0.0.1',PORT))
            listener.listen(256)
        except OSError as error:
            print(f'Studio could not reserve local port {PORT}: {error}',flush=True)
            sys.exit(4)
        pid=os.getpid()
        (ROOT/'config'/'agent.pid').write_text(str(pid))
        endpoint=ROOT/'config'/'agent-endpoint.json'
        pending=endpoint.with_suffix(f'.{pid}.tmp')
        pending.write_text(json.dumps({'pid':pid,'port':PORT}),encoding='utf-8')
        os.replace(pending,endpoint)
        print(f'SceneFlow Studio is starting on http://127.0.0.1:{PORT}',flush=True)
        if sys.stdout.isatty():
            print(f'Pairing code: {private["pair_code"]} (expires in ten minutes)',flush=True)
        import uvicorn
        config=uvicorn.Config('studio.app:app',host='127.0.0.1',port=PORT,workers=1,access_log=False,log_level='info',log_config=None)
        uvicorn.Server(config).run(sockets=[listener])
