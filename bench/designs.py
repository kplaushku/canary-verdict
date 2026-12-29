"""Usage: uv run bench/designs.py [--runs 100]"""

import argparse
import random
from collections.abc import Iterable
from concurrent.futures import ProcessPoolExecutor
from functools import partial
from math import log
from statistics import median

from simulate import Rollout, simulate, table

from canary_verdict import sequential
from canary_verdict.sequential import PROMOTE, ROLLBACK, Evidence, Policy, Step, log_factor, log_sum, readings

POLICY = Policy()
ENOUGH = log(1 / POLICY.alpha)


def steps(rng: random.Random, *phases: tuple[int, float, float], share: float = 0.2) -> list[Step]:
    result = []
    for minutes, baseline, canary in phases:
        for _ in range(minutes * 4):
            n = rng.binomialvariate(1500, share)
            result.append(Step(n, rng.binomialvariate(n, canary), 1500 - n, rng.binomialvariate(1500 - n, baseline)))
    return result


def wager(factors: Iterable[list[float]]) -> list[float]:
    logs, path = None, []
    for step in factors:
        logs = [a + b for a, b in zip(logs or [-log(len(step))] * len(step), step, strict=True)]
        path.append(log_sum(logs))
    return path


def against_a_ratio(line: float, ratios: tuple[float, ...], steps: list[Step]) -> list[float]:
    return wager([log_factor(step, line, 0, ratio) for ratio in ratios] for step in steps)


def against_a_rate(multiples: tuple[float, ...], steps: list[Step]) -> list[float]:
    rate = POLICY.tolerance
    return wager([s.canary_bad * log(m) - s.canary_total * rate * (m - 1) for m in multiples] for s in steps)


def first(path: Iterable[bool]) -> int | None:
    return next((k for k, reached in enumerate(path, 1) if reached), None)


def smaller_of_two(seed: int) -> tuple[bool, bool]:
    counts = steps(random.Random(seed), (20, 0.0001, 0.0008), (5, 0.05, 0.05))
    ratio, rate = against_a_ratio(1, (1.5, 3, 10.5), counts), against_a_rate((1.5, 3, 10.5), counts)
    both = first(min(pair) >= ENOUGH for pair in zip(ratio, rate, strict=True))
    return both is not None, readings(counts, POLICY)[-1].verdict == ROLLBACK


def average_of_two(seed: int) -> tuple[float, float]:
    counts = steps(random.Random(seed), (180, 0.001, 0.001))
    ratio, rate = against_a_ratio(1.5, (1,), counts), against_a_rate((0.5, 0.1), counts)
    average = first(log_sum(pair) - log(2) >= ENOUGH for pair in zip(ratio, rate, strict=True))
    line = first(reading.verdict == PROMOTE for reading in readings(counts, POLICY))
    return (average or 999) / 4, (line or 999) / 4


def without_the_cut(seed: int) -> tuple[bool, bool]:
    counts = simulate(Rollout(0.005, 0.005, outage=(1, 20)), random.Random(seed))
    with_cut = readings(counts, POLICY)[-1].verdict == ROLLBACK
    minimum, sequential.MIN_STEPS = sequential.MIN_STEPS, 1e-9
    try:
        return readings(counts, POLICY)[-1].verdict == ROLLBACK, with_cut
    finally:
        sequential.MIN_STEPS = minimum


class NoReserve(Evidence):
    def add(self, step: Step) -> None:
        if self.steps == 0:
            self.bets = [-log(len(self.ratios))] * len(self.ratios)
        self.steps += 1
        self.bets = [
            bet + log_factor(step, self.line, POLICY.tolerance, ratio)
            for bet, ratio in zip(self.bets, self.ratios, strict=True)
        ]
        mixture = log_sum(self.bets)
        self.value += min(mixture - self.mixture, ENOUGH / sequential.MIN_STEPS)
        self.mixture = mixture


def without_the_reserve(healthy: int, seed: int) -> tuple[float, float]:
    counts = steps(random.Random(seed), (healthy, 0.01, 0.01), (60, 0.01, 0.05))
    evidence, path = NoReserve(1, (1.5, 3, 10.5), POLICY), []
    for step in counts:
        evidence.add(step)
        path.append(evidence.value >= ENOUGH - 1e-9)
    ours = first(reading.verdict == ROLLBACK for reading in readings(counts, POLICY))
    return (first(path) or 9999) / 4 - healthy, (ours or 9999) / 4 - healthy


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--runs", type=int, default=2000)
    runs = parser.parse_args().runs

    def share(column: Iterable[bool]) -> str:
        return f"{sum(column) / runs:.1%}"

    def minutes(column: Iterable[float]) -> str:
        return f"{median(column):.3g} min"

    questions = [
        ("rolled back though acceptable: minimum of two tests", smaller_of_two, share),
        ("promoted at 0.1% after: average of two tests", average_of_two, minutes),
        ("rolled back in a shared outage: no cut per step", without_the_cut, share),
        ("5x worse after 10 minutes, stopped after: no reserve", partial(without_the_reserve, 10), minutes),
        ("5x worse after 2 hours, stopped after: no reserve", partial(without_the_reserve, 120), minutes),
    ]
    rows = [[f"{runs} runs", "rejected design", "canary-verdict"]]
    with ProcessPoolExecutor() as pool:
        for name, question, summary in questions:
            results = pool.map(question, range(runs), chunksize=20)
            rows.append([name, *map(summary, zip(*results, strict=True))])
    table(*rows)


if __name__ == "__main__":
    main()
