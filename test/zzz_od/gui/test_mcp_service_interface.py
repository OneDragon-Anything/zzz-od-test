"""本机服务页必须直接访问当前端口，不经系统代理。"""

from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, HTTPServer
from threading import Thread

from zzz_od.gui.view.devtools import mcp_service_interface


@contextmanager
def loopback_server():
    paths = []

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            paths.append(self.path)
            body = b'{"server":"zzz_od","ready":true,"state":"idle"}'
            self.send_response(200)
            self.send_header('Content-Length', str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, message, *args):
            pass

    with HTTPServer(('127.0.0.1', 0), Handler) as server:
        thread = Thread(target=server.serve_forever, kwargs={'poll_interval': 0.02})
        thread.start()
        try:
            yield server.server_port, paths
        finally:
            server.shutdown()
            thread.join()


def test_health_and_status_contact_local_service_with_http_proxy(monkeypatch):
    with loopback_server() as (port, requests), loopback_server() as (proxy, proxy_requests):
        for name in ('HTTP_PROXY', 'http_proxy'):
            monkeypatch.setenv(name, f'http://127.0.0.1:{proxy}')
        for name in ('NO_PROXY', 'no_proxy'):
            monkeypatch.delenv(name, raising=False)

        assert mcp_service_interface._probe_server(port)[0] is True
        assert mcp_service_interface._query_run_status(port).startswith('idle')
        assert requests == ['/health', '/game/status']
        assert proxy_requests == []
