"""Regression tests for local provider discovery and its saved generation evidence."""
import asyncio
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Thread

from studio import adapters
from studio.store import Store, encode


def test_local_discovery_ignores_system_proxy_and_retains_matching_generation(tmp_path, monkeypatch):
    class Nodes(BaseHTTPRequestHandler):
        def do_GET(self):
            assert self.path == '/object_info'
            body = b'{}'
            self.send_response(200)
            self.send_header('Content-Length', str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    monkeypatch.setenv('HTTP_PROXY', 'socks5://127.0.0.1:1')
    monkeypatch.setenv('ALL_PROXY', 'socks5://127.0.0.1:1')
    monkeypatch.delenv('NO_PROXY', raising=False)
    store = Store(tmp_path / 'studio.sqlite')
    monkeypatch.setattr(adapters, 'db', store)
    with ThreadingHTTPServer(('127.0.0.1', 0), Nodes) as server:
        thread = Thread(target=server.serve_forever)
        thread.start()
        try:
            monkeypatch.setitem(adapters.settings, 'comfy_url', f'http://127.0.0.1:{server.server_port}')
            registry = adapters.Registry()
            asyncio.run(registry.discover())
            evidence = {'width': 640, 'height': 352, 'seconds': 48}
            registry.verified('qwen-image-21', evidence)
            tested = registry.get('qwen-image-21')
            asyncio.run(registry.discover())
            refreshed = registry.get('qwen-image-21')
            assert refreshed['last_generation'] == evidence and refreshed['verified_at'] == tested['verified_at']
            assert refreshed['status'] == 'unavailable'  # No model nodes are installed in this fixture.
            refreshed['workflow_hash'] = 'different-graph'
            store.execute('UPDATE workflow_registry SET body=? WHERE id=?', (encode(refreshed), refreshed['id']))
            asyncio.run(registry.discover())
            changed = registry.get('qwen-image-21')
            assert not changed['tested'] and 'last_generation' not in changed
        finally:
            server.shutdown()
            thread.join()
