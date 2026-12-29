from pathlib import Path

import pytest

from canary_verdict.config import ConfigError, load
from canary_verdict.sequential import Policy

MINIMAL = """
[prometheus]
url = "http://prometheus:9090/"

[metrics.errors]
total = 'requests_total{hash="$version"}'
bad = 'requests_total{hash="$version", code=~"5.."}'
"""


def test_fills_in_the_defaults(tmp_path):
    path = tmp_path / "config.toml"
    path.write_text(MINIMAL)
    config = load(path)
    assert (config.prometheus.url, config.prometheus.timeout) == ("http://prometheus:9090", 5)
    assert (config.metrics["errors"].step_seconds, config.metrics["errors"].policy) == (15, Policy())


@pytest.mark.parametrize("file", ["deploy/config.toml", "e2e/config.toml"])
def test_the_files_in_this_repository_are_valid(file):
    assert "errors" in load(Path(__file__).parent.parent / file).metrics


@pytest.mark.parametrize(
    ("before", "after", "message"),
    [
        ("http://prometheus:9090/", "prometheus:9090", "prometheus.url must be an http or https URL"),
        ("[prometheus]", "[prometeus]", r"\[prometheus\] is missing"),
        (
            "[metrics.errors]",
            "[metrics.errors]\ntolerence = 0.01",
            "tolerence is not a setting, the settings are",
        ),
        ("[metrics.errors]", "[metrics.errors]\nalpha = 1.5", "metrics.errors: alpha is a probability"),
        ("[metrics.errors]", "[metrics.errors]\nalpha = true", "metrics.errors.alpha must be a number"),
        ("[metrics.errors]", "[metrics.errors]\nstep_seconds = 7.5", "step_seconds must be a whole number"),
        ("[metrics.errors]", "[metrics.errors]\nstep_seconds = 0", "step_seconds must be 1 or more"),
        ("bad =", "good = '$version'\nbad =", "either `bad` or `good`"),
        ("bad = ", "# bad = ", "either `bad` or `good`"),
        ('hash="$version", code', "code", 'errors.bad does not say which version it counts: add .*="\\$version"'),
        ("[metrics.errors]", "[metrics.errors", "is not valid TOML"),
    ],
)
def test_refuses_a_file_that_would_fail_later(tmp_path, before, after, message):
    path = tmp_path / "config.toml"
    path.write_text(MINIMAL.replace(before, after, 1))
    with pytest.raises(ConfigError, match=message):
        load(path)


def test_refuses_a_file_that_is_not_there(tmp_path):
    with pytest.raises(ConfigError, match=r"cannot read .*: No such file"):
        load(tmp_path / "missing.toml")
