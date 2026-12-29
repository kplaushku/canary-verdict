import os
import random
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

FAILURE_RATE = float(os.environ["FAILURE_RATE"])
requests = {200: 0, 500: 0}
lock = threading.Lock()


class Shop(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path == "/metrics":
            with lock:
                lines = [f'http_requests_total{{code="{code}"}} {count}' for code, count in requests.items() if count]
            return self.reply(200, "\n".join([*lines, ""]))
        if self.path == "/ready":
            return self.reply(200, "ready\n")
        code = 500 if random.random() < FAILURE_RATE else 200
        with lock:
            requests[code] += 1
        return self.reply(code, f"{code}\n")

    def reply(self, code, text):
        self.send_response(code)
        self.send_header("Content-Type", "text/plain; version=0.0.4")
        self.end_headers()
        self.wfile.write(text.encode())

    def log_message(self, *args):
        pass


ThreadingHTTPServer(("", 8080), Shop).serve_forever()
