"""Tiny test-only loopback HTTP client: no Starlette TestClient/httpx extra."""
from dataclasses import dataclass
from contextlib import contextmanager
from threading import Thread
from time import monotonic, sleep
from urllib.request import Request, build_opener, ProxyHandler
from urllib.error import HTTPError
import json
import socket
import uvicorn


@dataclass
class Response:
    status_code: int
    content: bytes

    @property
    def text(self):
        return self.content.decode("utf8", errors="replace")

    def json(self):
        return json.loads(self.content)


class Client:
    def __init__(self, base_url):
        self.base_url = base_url
        self.opener = build_opener(ProxyHandler({}))

    def request(self, method, path, *, json=None, headers=None, timeout=10):
        import json as codec
        headers = dict(headers or {})
        data = None
        if json is not None:
            data = codec.dumps(json, ensure_ascii=False).encode("utf8")
            headers["Content-Type"] = "application/json"
        req = Request(self.base_url + path, data=data, headers=headers, method=method)
        try:
            with self.opener.open(req, timeout=timeout) as r:
                return Response(r.status, r.read())
        except HTTPError as e:
            with e:
                return Response(e.code, e.read())

    def get(self, path, **kwargs):
        return self.request("GET", path, **kwargs)

    def post(self, path, **kwargs):
        return self.request("POST", path, **kwargs)

    def put(self, path, **kwargs):
        return self.request("PUT", path, **kwargs)

    def delete(self, path, **kwargs):
        return self.request("DELETE", path, **kwargs)


@contextmanager
def TestClient(app, base_url=None):
    # Keep socket ownership until the server closes; no free-port race.
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        sock.listen(128)
        addr = "http://127.0.0.1:" + str(sock.getsockname()[1])
        server = uvicorn.Server(uvicorn.Config(app, log_level="warning", lifespan="on"))
        thread = Thread(target=server.run, kwargs={"sockets":[sock]}, daemon=True)
        thread.start()
        try:
            deadline = monotonic()+10
            while not server.started and thread.is_alive() and monotonic()<deadline:
                sleep(.02)
            if not server.started:
                raise RuntimeError("Test HTTP server failed to start")
            yield Client(addr)
        finally:
            server.should_exit = True
            thread.join(timeout=15)
            if thread.is_alive():
                raise RuntimeError("Test HTTP server did not stop")
