import json
import re
import time
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qsl, urlsplit

from canary_verdict import recording
from canary_verdict.config import Config, Metric
from canary_verdict.prometheus import PrometheusError, read_steps
from canary_verdict.sequential import PROMOTE, WAIT, Reading, Step, readings

PARAMETERS = ["metric", "canary", "baseline", "since"]
VERSION = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,62}")  # label value, safe inside a PromQL string


def parse(query: str, config: Config) -> tuple[Metric, str, str, float]:
    pairs = parse_qsl(query, keep_blank_values=True)
    given = dict(pairs)
    if sorted(key for key, _ in pairs) != sorted(PARAMETERS):
        raise ValueError(f"the parameters are {', '.join(PARAMETERS)}, each one once")
    if given["metric"] not in config.metrics:
        raise ValueError(f"there is no metric {given['metric']!r}, the configured ones are {', '.join(config.metrics)}")
    for key in ("canary", "baseline"):
        if not VERSION.fullmatch(given[key]):
            raise ValueError(f"{key} must be a pod template hash, not {given[key]!r}")
    if given["canary"] == given["baseline"]:
        raise ValueError("canary and baseline are the same version, there is nothing to compare")
    try:
        since = datetime.fromisoformat(given["since"])
    except ValueError:
        since = datetime.min
    if since.tzinfo is None:
        raise ValueError(f"since must be a time like 2026-01-31T09:00:00Z, not {given['since']!r}")
    return config.metrics[given["metric"]], given["canary"], given["baseline"], since.timestamp()


def answer(metric: Metric, start: int, steps: list[Step]) -> dict:
    path = readings(steps, metric.policy)
    last = path[-1] if path else Reading(WAIT, 1.0, 1.0)
    decided = None if last.verdict == WAIT else [reading.verdict for reading in path].index(last.verdict) + 1
    canary_total, canary_bad, baseline_total, baseline_bad = (sum(step[i] for step in steps) for i in range(4))
    note = None
    if canary_total == 0 or baseline_total == 0:
        version = "canary" if canary_total == 0 else "baseline"
        note = f"no requests counted for the {version}: not scraped yet, or `total` does not match its pods"
    elif last.verdict == PROMOTE and canary_bad + baseline_bad == 0:
        note = "neither version had a bad request: if that is a surprise, check the `bad` selector"
    return {
        "verdict": last.verdict,
        "decided": decided and recording.timestamp(start + decided * metric.step_seconds),
        "evidence": {
            "rollback": float(f"{last.rollback:.3g}"),
            "promote": float(f"{last.promote:.3g}"),
            "needed": float(f"{1 / metric.policy.alpha:.3g}"),
        },
        "canary": {"requests": round(canary_total), "bad": round(canary_bad)},
        "baseline": {"requests": round(baseline_total), "bad": round(baseline_bad)},
        "from": recording.timestamp(start),
        "to": recording.timestamp(start + len(steps) * metric.step_seconds),
        "note": note,
    }


class Handler(BaseHTTPRequestHandler):
    server: "Server"
    timeout = 10

    def do_GET(self) -> None:
        url, config = urlsplit(self.path), self.server.config
        if url.path == "/healthz":
            return self.reply(200, {"status": "ok"})
        if url.path not in ("/verdict", "/counts"):
            return self.reply(404, {"error": "there is only /verdict, /counts and /healthz"})
        try:
            metric, canary, baseline, since = parse(url.query, config)
            start, steps = read_steps(config.prometheus, metric, canary, baseline, since, time.time())
        except ValueError as error:
            return self.reply(400, {"error": str(error)})
        except PrometheusError as error:
            return self.reply(502, {"error": str(error)})
        if url.path == "/counts":
            return self.reply(200, recording.dump(start, metric.step_seconds, steps))
        return self.reply(200, answer(metric, start, steps))

    def reply(self, status: int, body: dict | str) -> None:
        kind, text = ("text/csv", body) if isinstance(body, str) else ("application/json", json.dumps(body) + "\n")
        self.send_response(status)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(text.encode())))
        self.end_headers()
        self.wfile.write(text.encode())
        if self.path != "/healthz":
            self.log_message("%s %s %s", status, self.path, text.partition("\n")[0])

    def log_request(self, *args) -> None:
        pass


class Server(ThreadingHTTPServer):
    def __init__(self, address: tuple[str, int], config: Config) -> None:
        super().__init__(address, Handler)
        self.config = config
