import signal
import subprocess
import sys
from pathlib import Path
from urllib.request import urlopen

import pytest

from canary_verdict.cli import main

HEADER = "time,canary_total,canary_bad,baseline_total,baseline_bad"


@pytest.fixture
def recorded(tmp_path):
    def write(*lines):
        path = tmp_path / "rollout.csv"
        path.write_text("\n".join(lines) + "\n")
        return str(path)

    return write


def test_replay_shows_every_step_and_the_verdict(recorded, capsys):
    bad = recorded(HEADER, "t0,0,0,400,4", *(f"t{k},100,10,400,4" for k in range(1, 9)))
    assert main(["replay", bad]) == 0
    lines = capsys.readouterr().out.splitlines()
    assert len(lines) == 1 + 9 + 2
    assert lines[2].split()[:9] == ["t1", "10", "of", "100", "10.00%", "4", "of", "400", "1.00%"]
    assert lines[-1] == "rollback, decided at t3"
    assert main(["replay", bad, "--burst", "20"]) == 0
    assert capsys.readouterr().out.splitlines()[-1] == "wait: neither reached 100"


@pytest.mark.parametrize(
    ("release", "last_line"),
    [
        ("good", "promote, decided at 2026-12-29T08:34:05Z"),
        ("bad", "rollback, decided at 2026-12-29T08:37:40Z"),
    ],
)
def test_the_recorded_rollouts_end_as_they_did_on_the_cluster(capsys, release, last_line):
    assert main(["replay", str(Path(__file__).parent.parent / f"examples/{release}-release.csv")]) == 0
    assert capsys.readouterr().out.splitlines()[-1] == last_line


@pytest.mark.parametrize(
    ("lines", "message"),
    [
        (["time,requests"], "must start with the line time,canary_total"),
        ([HEADER, "t1,1,0,1"], "line 2: expected a time and four counts, not 't1,1,0,1'"),
        ([HEADER, "t1,1,0,1,0", "t2,1,x,1,0"], "line 3: expected a time and four counts"),
        ([HEADER, "t1,-1,0,1,0"], "line 2: a count cannot be negative"),
        ([HEADER, "t1,1,2,1,0"], "line 2: more bad requests than requests"),
        ([HEADER, "t1,1,0,1,2"], "line 2: more bad requests than requests"),
    ],
)
def test_replay_says_which_line_is_wrong(recorded, capsys, lines, message):
    assert main(["replay", recorded(*lines)]) == 2
    assert message in capsys.readouterr().err


def test_serve_starts_answers_and_stops_on_sigterm(tmp_path):
    config = tmp_path / "config.toml"
    config.write_text("""
        [prometheus]
        url = "http://127.0.0.1:1"
        [metrics.errors]
        total = 'all{v="$version"}'
        bad = 'bad{v="$version"}'
    """)
    command = [
        sys.executable,
        "-m",
        "canary_verdict",
        "serve",
        "--host",
        "127.0.0.1",
        "--port",
        "0",
        "--config",
        config,
    ]
    with subprocess.Popen(command, stdout=subprocess.PIPE, text=True) as process:
        words = process.stdout.readline().split()
        with urlopen(f"http://127.0.0.1:{words[3]}/healthz") as response:
            assert response.status == 200
        process.send_signal(signal.SIGTERM)
        assert process.wait(timeout=5) == 0


def test_serve_does_not_start_with_a_bad_file(tmp_path, capsys):
    assert main(["serve", "--config", str(tmp_path / "missing.toml")]) == 2
    assert "cannot read" in capsys.readouterr().err
