import json
from collections.abc import Iterable
from http.client import HTTPException
from math import isfinite
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from canary_verdict.config import Metric, Prometheus
from canary_verdict.sequential import Step

MAX_POINTS = 11_000  # Prometheus limit per series

type Series = list[tuple[int, float]]


class PrometheusError(Exception):
    pass


def growth(counters: Iterable[Series], steps: int) -> list[float]:
    """Growth per step. increase() misses the first failures of a new pod, so resets are handled here."""
    added = [0.0] * steps
    for samples in counters:
        last = 0.0
        for index, value in samples:
            if index > 0:
                added[index - 1] += value - last if value >= last else value
            last = value
    return added


def query_range(prometheus: Prometheus, query: str, start: int, end: int, step: int) -> list[Series]:
    body = urlencode({"query": query, "start": start, "end": end, "step": step}).encode()
    try:
        with urlopen(Request(f"{prometheus.url}/api/v1/query_range", body), timeout=prometheus.timeout) as response:
            result = json.load(response)["data"]["result"]
        counters = [[(round((time - start) / step), float(value)) for time, value in s["values"]] for s in result]
    except HTTPError as error:
        reason = error.read(500).decode(errors="replace")
        raise PrometheusError(f"Prometheus answered {error.code} to {query}: {reason}") from error
    except (OSError, HTTPException) as error:
        raise PrometheusError(f"cannot reach Prometheus at {prometheus.url}: {error}") from error
    except (ValueError, KeyError, TypeError) as error:
        raise PrometheusError(f"{query} did not return counters: {error!r}") from error
    if not all(isfinite(value) for samples in counters for _, value in samples):
        raise PrometheusError(f"{query} did not return counters: one of the values is not a finite number")
    return counters


def read_steps(
    prometheus: Prometheus, metric: Metric, canary: str, baseline: str, since: float, now: float
) -> tuple[int, list[Step]]:
    """Start time and complete steps. The last step is skipped, its scrapes may still arrive."""
    length = metric.step_seconds
    start = int(since // length) * length
    end = int(now // length) * length - length
    steps = max(0, (end - start) // length)
    if steps > MAX_POINTS:
        raise ValueError(
            f"{steps} steps of {length}s have passed since the start and Prometheus returns {MAX_POINTS} at most, "
            f"raise metrics.{metric.name}.step_seconds"
        )

    def read(selector: str, version: str) -> list[Series]:
        return query_range(prometheus, selector.replace("$version", version), start, end, length) if steps else []

    columns = []
    for version in (canary, baseline):
        total = growth(read(metric.total, version), steps)
        if metric.bad is not None:
            bad = growth(read(metric.bad, version), steps)
        else:
            good = read(metric.good, version)
            if sum(total) > 0 and not good:
                raise PrometheusError(f"metrics.{metric.name}.good matches nothing for {version}, which has requests")
            bad = [max(0.0, t - g) for t, g in zip(total, growth(good, steps), strict=True)]
        if sum(bad) > sum(total):
            raise PrometheusError(f"metrics.{metric.name}: {version} has more bad requests than requests")
        columns += [total, bad]
    return start, [Step(*counts) for counts in zip(*columns, strict=True)]
