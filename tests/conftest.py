import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib.parse import parse_qs

import pytest


class FakePrometheus(HTTPServer):
    def __init__(self) -> None:
        super().__init__(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server_port}"
        self.counters: dict[str, list[list[float | None]]] = {}
        self.ranges: list[tuple[int, int, int]] = []
        self.reply: tuple[int, str] | None = None


class Handler(BaseHTTPRequestHandler):
    server: FakePrometheus

    def do_POST(self) -> None:
        form = parse_qs(self.rfile.read(int(self.headers["Content-Length"])).decode())
        start, end, step = (int(form[key][0]) for key in ("start", "end", "step"))
        self.server.ranges.append((start, end, step))
        result = []
        for number, series in enumerate(self.server.counters.get(form["query"][0], [])):
            points = (end - start) // step + 1
            values = [[start + k * step, str(v)] for k, v in enumerate(series[:points]) if v is not None]
            result.append({"metric": {"pod": f"pod-{number}"}, "values": values})
        body = json.dumps({"status": "success", "data": {"resultType": "matrix", "result": result}})
        status, body = self.server.reply or (200, body)
        self.send_response(status)
        self.end_headers()
        self.wfile.write(body.encode())

    def log_message(self, *args) -> None:
        pass


@pytest.fixture
def prometheus():
    server = FakePrometheus()
    thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01})
    thread.start()
    yield server
    server.shutdown()
    thread.join()
    server.server_close()
