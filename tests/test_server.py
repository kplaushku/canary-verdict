import json
import threading
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import urlopen

import pytest

from canary_verdict import server as server_module
from canary_verdict.config import Config, Metric, Prometheus
from canary_verdict.recording import load
from canary_verdict.sequential import Policy, readings
from canary_verdict.server import Server

QUESTION = {"metric": "errors", "canary": "7d9f", "baseline": "5c4b", "since": "2026-01-01T10:00:00Z"}
START = 1767261600


@pytest.fixture
def ask(prometheus, monkeypatch):
    metric = Metric("errors", 'all{v="$version"}', 'bad{v="$version"}', None, 15, Policy())
    service = Server(("127.0.0.1", 0), Config(Prometheus(prometheus.url, 2), {"errors": metric}))
    thread = threading.Thread(target=service.serve_forever, kwargs={"poll_interval": 0.01})
    thread.start()

    def ask(path="/verdict", steps=20, **changes):
        monkeypatch.setattr(server_module.time, "time", lambda: START + (steps + 1) * 15)
        given = {key: value for key, value in (QUESTION | changes).items() if value is not None}
        with urlopen(f"http://127.0.0.1:{service.server_port}{path}?{urlencode(given)}") as response:
            body = response.read().decode()
        return json.loads(body) if path == "/verdict" else body

    yield ask
    service.shutdown()
    thread.join()
    service.server_close()


def rollout(prometheus, canary_bad, baseline_bad=5, requests=500):
    prometheus.counters = {
        'all{v="7d9f"}': [[None, None] + [requests * k for k in range(1, 40)]],
        'bad{v="7d9f"}': [[None, None] + [canary_bad * k for k in range(1, 40)]],
        'all{v="5c4b"}': [[90_000 + requests * k for k in range(41)]],
        'bad{v="5c4b"}': [[900 + baseline_bad * k for k in range(41)]],
    }


def test_rolls_back_and_says_what_it_saw(prometheus, ask):
    rollout(prometheus, canary_bad=50)
    answer = ask(steps=6)
    assert answer["verdict"] == "rollback"
    assert answer["decided"] == "2026-01-01T10:01:00Z", "the third step with canary requests"
    assert answer["evidence"]["rollback"] >= answer["evidence"]["needed"] == 100
    assert answer["canary"] == {"requests": 2500, "bad": 250}
    assert answer["baseline"] == {"requests": 3000, "bad": 30}
    assert (answer["from"], answer["to"]) == ("2026-01-01T10:00:00Z", "2026-01-01T10:01:30Z")


def test_waits_then_promotes_and_the_moment_does_not_depend_on_who_asked_before(prometheus, ask):
    rollout(prometheus, canary_bad=5)
    answers = [ask(steps=steps) for steps in range(1, 40)]
    verdicts = [answer["verdict"] for answer in answers]
    first = verdicts.index("promote")
    assert set(verdicts[:first]) == {"wait"}
    assert {answer["decided"] for answer in answers[first:]} == {answers[first]["to"]}
    assert ask(steps=39) == answers[-1]


@pytest.mark.parametrize("missing", ["canary", "baseline"])
def test_waits_for_a_version_without_requests(prometheus, ask, missing):
    rollout(prometheus, canary_bad=5)
    for query in prometheus.counters:
        if ("7d9f" if missing == "canary" else "5c4b") in query:
            prometheus.counters[query] = []
    answer = ask()
    assert answer["verdict"] == "wait"
    assert f"no requests counted for the {missing}" in answer["note"]


def test_points_at_the_selector_when_a_promotion_rests_on_no_failure_at_all(prometheus, ask):
    rollout(prometheus, canary_bad=0, baseline_bad=0)
    answer = ask(steps=39)
    assert answer["verdict"] == "promote"
    assert "check the `bad` selector" in answer["note"]


def test_counts_can_be_saved_and_replayed_to_the_same_verdict(prometheus, ask, tmp_path):
    rollout(prometheus, canary_bad=9)
    file = tmp_path / "rollout.csv"
    file.write_text(ask("/counts"))
    times, steps = load(file)
    answer = ask()
    assert (times[0], times[-1], len(steps)) == ("2026-01-01T10:00:15Z", answer["to"], 20)
    assert float(f"{readings(steps, Policy())[-1].rollback:.3g}") == answer["evidence"]["rollback"]


@pytest.mark.parametrize(
    ("changes", "message"),
    [
        ({"metric": "latency"}, "no metric 'latency', the configured ones are errors"),
        ({"canary": '7d9f"} or up{x="'}, "canary must be a pod template hash"),
        ({"baseline": ""}, "baseline must be a pod template hash"),
        ({"baseline": "7d9f"}, "same version"),
        ({"since": "yesterday"}, "since must be a time like"),
        ({"since": "2026-01-01T10:00:00"}, "since must be a time like"),
        ({"since": None}, "the parameters are metric, canary, baseline, since"),
        ({"since": "2020-01-01T10:00:00Z"}, "raise metrics.errors.step_seconds"),
    ],
)
def test_refuses_a_question_it_cannot_answer(prometheus, ask, changes, message):
    with pytest.raises(HTTPError) as refusal:
        ask(**changes)
    assert refusal.value.code == 400
    assert message in json.load(refusal.value)["error"]
    assert not prometheus.ranges, "nothing may reach Prometheus"


def test_a_failing_prometheus_is_an_error_and_not_a_verdict(prometheus, ask):
    prometheus.reply = (503, "starting up")
    with pytest.raises(HTTPError) as refusal:
        ask()
    assert refusal.value.code == 502
    assert "starting up" in json.load(refusal.value)["error"]
