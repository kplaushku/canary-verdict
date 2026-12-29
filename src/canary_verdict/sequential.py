"""Sequential test behind the verdict, see docs/method.md."""

from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from math import exp, inf, log
from typing import NamedTuple

ROLLBACK, PROMOTE, WAIT = "rollback", "promote", "wait"

# scrapes are not aligned, so a single step must not decide
MIN_STEPS = 3


class Step(NamedTuple):
    canary_total: float
    canary_bad: float
    baseline_total: float
    baseline_bad: float


@dataclass(frozen=True)
class Policy:
    alpha: float = 0.01  # max probability of a wrong verdict
    tolerance: float = 0.001  # acceptable absolute increase
    margin: float = 0.5  # relative increase that blocks a promotion
    burst: float = 1.0  # max failures per incident

    def __post_init__(self) -> None:
        if not 0 < self.alpha < 1:
            raise ValueError(f"alpha is a probability between 0 and 1, not {self.alpha}")
        if not 0 < self.tolerance < 1:
            raise ValueError(f"tolerance is a failure rate between 0 and 1 (0.001 is 0.1%), not {self.tolerance}")
        if not 0 < self.margin < inf:
            raise ValueError(f"margin is a relative increase above 0 (0.5 is 50% worse), not {self.margin}")
        if not 1 <= self.burst < inf:
            raise ValueError(f"burst is a number of failures, 1 or more, not {self.burst}")


class Reading(NamedTuple):
    verdict: str
    rollback: float
    promote: float


def log_sum(logs: Iterable[float]) -> float:
    logs = list(logs)
    top = max(logs)
    return top + log(sum(exp(value - top) for value in logs))


def log_factor(step: Step, line: float, tolerance: float, ratio: float) -> float:
    """Log likelihood ratio of one step, see docs/method.md."""
    total = step.canary_total + step.baseline_total
    if total == 0:
        return 0.0
    share = step.canary_total / total
    shrink = (1 + share * (line - 1)) / (1 + share * (ratio - 1))
    failures = step.canary_bad * log(ratio / line) + (step.canary_bad + step.baseline_bad) * log(shrink)
    return failures - tolerance * step.canary_total * (ratio / line * shrink - 1)


class Evidence:
    """Log wealth of a betting process over several failure ratios."""

    def __init__(self, line: float, ratios: Sequence[float], policy: Policy) -> None:
        self.line, self.ratios, self.policy = line, ratios, policy
        self.bets = [-inf] * len(ratios)
        self.steps = 0
        self.mixture = self.value = self.highest = 0.0

    def add(self, step: Step) -> None:
        self.steps += 1
        stake = -log(self.steps * (self.steps + 1) * len(self.ratios))
        self.bets = [
            log_sum((bet, stake)) + log_factor(step, self.line, self.policy.tolerance, ratio) / self.policy.burst
            for bet, ratio in zip(self.bets, self.ratios, strict=True)
        ]
        mixture = log_sum((*self.bets, -log(self.steps + 1)))
        self.value += min(mixture - self.mixture, log(1 / self.policy.alpha) / MIN_STEPS)
        self.mixture = mixture
        self.highest = max(self.highest, self.value)


def readings(steps: Iterable[Step], policy: Policy) -> list[Reading]:
    too_bad = 1 + policy.margin
    worse = Evidence(1, (too_bad, 2 * too_bad, 7 * too_bad), policy)
    fine = Evidence(too_bad, (1, 0.5, 0.1), policy)
    enough = log(1 / policy.alpha) - 1e-9  # rounding tolerance
    result = []
    for step in steps:
        worse.add(step)
        fine.add(step)
        verdict = ROLLBACK if worse.highest >= enough else PROMOTE if fine.highest >= enough else WAIT
        result.append(Reading(verdict, exp(min(worse.highest, 700)), exp(min(fine.highest, 700))))
    return result
