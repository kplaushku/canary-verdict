import tomllib
from dataclasses import dataclass, fields
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from canary_verdict.sequential import Policy


class ConfigError(Exception):
    pass


@dataclass(frozen=True)
class Prometheus:
    url: str
    timeout: float


@dataclass(frozen=True)
class Metric:
    name: str
    total: str
    bad: str | None
    good: str | None
    step_seconds: int
    policy: Policy


@dataclass(frozen=True)
class Config:
    prometheus: Prometheus
    metrics: dict[str, Metric]


KINDS = {str: "text", int: "a whole number", float: "a number", dict: "a table"}


class Table:
    def __init__(self, name: str, content: Any) -> None:
        if not isinstance(content, dict):
            raise ConfigError(f"[{name}] is missing")
        self.name, self.content, self.known = name, content, []

    def take(self, key: str, kind: type, default: Any = None) -> Any:
        self.known.append(key)
        value = self.content.get(key, default)
        if kind is float and type(value) is int:
            value = float(value)
        if value is not None and type(value) is not kind:
            raise ConfigError(f"{self.name}.{key} must be {KINDS[kind]}, not {value!r}")
        return value

    def finish(self) -> None:
        for key in self.content.keys() - set(self.known):
            raise ConfigError(f"{self.name}.{key} is not a setting, the settings are {', '.join(self.known)}")


def load(path: Path) -> Config:
    try:
        content = tomllib.loads(path.read_text())
    except OSError as error:
        raise ConfigError(f"cannot read {path}: {error.strerror}") from error
    except ValueError as error:
        raise ConfigError(f"{path} is not valid TOML: {error}") from error
    root = Table("file", content)
    prometheus = read_prometheus(Table("prometheus", root.take("prometheus", dict)))
    metrics = Table("metrics", root.take("metrics", dict)).content
    root.finish()
    if not metrics:
        raise ConfigError("no metric is configured, add a [metrics.<name>] table")
    return Config(prometheus, {name: read_metric(name, content) for name, content in metrics.items()})


def read_prometheus(table: Table) -> Prometheus:
    url, timeout = table.take("url", str, ""), table.take("timeout_seconds", float, 5.0)
    table.finish()
    if urlsplit(url).scheme not in ("http", "https") or not urlsplit(url).hostname:
        raise ConfigError(f"prometheus.url must be an http or https URL, not {url!r}")
    if timeout <= 0:
        raise ConfigError(f"prometheus.timeout_seconds must be above 0, not {timeout}")
    return Prometheus(url.rstrip("/"), timeout)


def read_metric(name: str, content: Any) -> Metric:
    table = Table(f"metrics.{name}", content)
    total, bad, good = (table.take(key, str) for key in ("total", "bad", "good"))
    step = table.take("step_seconds", int, 15)
    settings = {field.name: table.take(field.name, float, field.default) for field in fields(Policy)}
    table.finish()
    if total is None or (bad is None) == (good is None):
        raise ConfigError(f"{table.name} needs `total`, and either `bad` or `good`")
    for key, selector in (("total", total), ("bad", bad), ("good", good)):
        if selector is not None and "$version" not in selector:
            raise ConfigError(
                f'{table.name}.{key} does not say which version it counts: add rollouts_pod_template_hash="$version"'
            )
    if step < 1:
        raise ConfigError(f"{table.name}.step_seconds must be 1 or more, not {step}")
    try:
        policy = Policy(**settings)
    except ValueError as error:
        raise ConfigError(f"{table.name}: {error}") from error
    return Metric(name, total, bad, good, step, policy)
