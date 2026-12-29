"""Usage: uv run bench/simulate.py [--runs 500]"""

import argparse
import random
from collections import Counter
from collections.abc import Callable
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass
from functools import partial
from math import pi, sin, sqrt

from canary_verdict.sequential import PROMOTE, ROLLBACK, Policy, Reading, Step, readings

SCRAPE, STEPS = 15, 120
POLLS = {"5 min": 20, "1 min": 4, "15 s": 1}
PODS = 10


@dataclass(frozen=True)
class Rollout:
    baseline: float
    canary: float
    ramp: bool = False
    outage: tuple[float, int] = (0, 0)
    retries: bool = False
    burst: float = 1
    requests: int = 100


def simulate(rollout: Rollout, rng: random.Random) -> list[Step]:
    offsets = [rng.uniform(0, SCRAPE) for _ in range(PODS)]
    start = rng.uniform(300, 1200)
    level, seconds = rollout.outage
    late = Counter()
    steps = []
    for k in range(STEPS):
        weight = (0.05, 0.1, 0.25, 0.5)[4 * k // STEPS] if rollout.ramp else 0.1
        swing = 1 + 0.8 * sin(2 * pi * k / 80) if rollout.ramp else 1
        requests = rollout.requests * SCRAPE
        canary = rng.binomialvariate(requests, weight)
        counts = []
        for pods, total, rate in (
            (offsets[:1], canary, rollout.canary * swing),
            (offsets[1:], requests - canary, rollout.baseline * swing),
        ):
            if seconds:
                bad = 0
                for offset in pods:
                    scraped = (k + 1) * SCRAPE - offset
                    overlap = max(0, min(scraped, start + seconds) - max(scraped - SCRAPE, start))
                    bad += rng.binomialvariate(total // len(pods), rate + (level - rate) * overlap / SCRAPE)
            elif rollout.retries:
                incidents = rng.binomialvariate(total, rate / 5)
                late[k + 1, len(pods)] += 2 * incidents
                late[k + 2, len(pods)] += incidents
                bad = 2 * incidents + late[k, len(pods)]
            else:
                bad = rng.binomialvariate(total, rate)
            counts += [total, bad]
        steps.append(Step(*counts))
    return steps


type Judge = Callable[[list[Step], list[Reading], int], int | None]


def verdict(wanted: str, _: list[Step], path: list[Reading], poll: int) -> int | None:
    return next((k for k in range(poll, STEPS + 1, poll) if path[k - 1].verdict == wanted), None)


def z_test(steps: list[Step], _: list[Reading], poll: int) -> int | None:
    canary, canary_bad, baseline, baseline_bad = 0, 0, 0, 0
    for k, step in enumerate(steps, 1):
        canary, canary_bad = canary + step.canary_total, canary_bad + step.canary_bad
        baseline, baseline_bad = baseline + step.baseline_total, baseline_bad + step.baseline_bad
        if k % poll == 0 and canary_bad >= 5:
            pooled = (canary_bad + baseline_bad) / (canary + baseline)
            error = sqrt(pooled * (1 - pooled) * (1 / canary + 1 / baseline))
            if canary_bad / canary - baseline_bad / baseline > 2.326 * error:
                return k
    return None


def threshold(steps: list[Step], _: list[Reading], poll: int) -> int | None:
    failed = 0
    for k in range(poll, STEPS + 1, poll):
        window = steps[max(0, k - max(poll, 4)) : k]
        failed += sum(step.canary_bad for step in window) > 0.01 * sum(step.canary_total for step in window)
        if failed > 3:
            return k
    return None


OURS = "canary-verdict, `alpha = 0.01`"
STOP: dict[str, Judge] = {
    OURS: partial(verdict, ROLLBACK),
    "z test at 1%, repeated": z_test,
    "failure rate above 1%, `failureLimit: 3`": threshold,
}
PASS = partial(verdict, PROMOTE)


def judge_all(rollout: Rollout, judges: list[tuple[Judge, int]], seed: int) -> list[int | None]:
    steps = simulate(rollout, random.Random(seed))
    path = readings(steps, Policy(burst=rollout.burst))
    return [judge(steps, path, poll) for judge, poll in judges]


@dataclass
class Times:
    steps: list[int | None]

    def share(self) -> float:
        return sum(step is not None for step in self.steps) / len(self.steps)

    def summary(self) -> str:
        times = sorted(step for step in self.steps if step is not None)
        ranks = [int(quantile * len(self.steps)) for quantile in (0.5, 0.9)]
        return " / ".join(f"{times[rank] * SCRAPE / 60:.3g}" if rank < len(times) else "over 30" for rank in ranks)


def table(*rows: list[str]) -> None:
    print("| " + " | ".join(rows[0]) + " |\n| --- |" + " ---: |" * (len(rows[0]) - 1))
    for row in rows[1:]:
        print("| " + " | ".join(row) + " |")
    print()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--runs", type=int, default=5_000)
    runs = parser.parse_args().runs
    with ProcessPoolExecutor() as pool:

        def run(rollout: Rollout, *judges: tuple[Judge, int]) -> list[Times]:
            results = pool.map(partial(judge_all, rollout, judges), range(runs), chunksize=50)
            return [Times(list(column)) for column in zip(*results, strict=True)]

        print(f"{runs} rollouts behind every number.\n")
        print("Healthy release, 0.5% of requests fail in both versions. Rolled back within 30 minutes:\n")
        times = iter(run(Rollout(0.005, 0.005), *((judge, poll) for judge in STOP.values() for poll in POLLS.values())))
        table(["looked at every", *POLLS], *([name, *(f"{next(times).share():.2%}" for _ in POLLS)] for name in STOP))

        for base in (0.005, 0.002):
            print(f"Worse release where {base:.1%} fail normally, looked at every minute. Minutes until it is stopped")
            print("(median / 90th percentile), and how often it is missed:\n")
            looks = [(judge, 4) for judge in (*STOP.values(), PASS)]
            double, five = run(Rollout(base, 2 * base), *looks), run(Rollout(base, 5 * base), *looks)
            rows = [["", "2x worse", "missed", "5x worse", "missed"]]
            for name, *stops in zip(STOP, double, five, strict=False):
                rows.append([name, *(cell for stop in stops for cell in (stop.summary(), f"{1 - stop.share():.1%}"))])
            table(*rows)
            print(f"Promoted by canary-verdict: 2x worse {double[-1].share():.2%}, 5x worse {five[-1].share():.2%}.\n")

        print("Healthy release under other conditions, looked at every 15 seconds. Rolled back within 30 minutes:\n")
        conditions = {
            "ten times the traffic": Rollout(0.005, 0.005, requests=1000),
            "canary weight 5, 10, 25, 50%, failure rates between 0.1 and 0.9%": Rollout(0.005, 0.005, ramp=True),
            "a shared outage of 20 seconds, pods scraped at different moments": Rollout(0.005, 0.005, outage=(1, 20)),
            "every incident is five failures over three scrapes": Rollout(0.005, 0.005, retries=True),
            "the same, with `burst = 5`": Rollout(0.005, 0.005, retries=True, burst=5),
        }
        rows = [["", *STOP]]
        for name, rollout in conditions.items():
            stops = run(rollout, *((judge, 1) for judge in STOP.values()))
            rows.append([name, *(f"{stop.share():.2%}" for stop in stops)])
        table(*rows)

        print("canary-verdict, 0.5% fail normally, so a rollback is wrong up to 0.6% and a promotion from 0.85%:\n")
        rows = [["the canary fails", "rolled back", "promoted"]]
        for canary in (0.006, 0.007, 0.0085):
            stops = run(Rollout(0.005, canary), (STOP[OURS], 1), (PASS, 1))
            rows.append([f"{canary:.2%}", *(f"{stop.share():.2%}" for stop in stops)])
        table(*rows)

        (passed,) = run(Rollout(0.005, 0.01, outage=(0.3, 300)), (PASS, 1))
        print("canary-verdict, release 2x worse, while both versions fail 30% of requests for 5 minutes:")
        print(f"promoted {passed.share():.1%}\n")

        print("canary-verdict, release as good as the baseline. Minutes until promoted (median / 90th percentile):\n")
        rows = [["fail normally", "minutes", "undecided after 30"]]
        for base in (0.0, 0.002, 0.005, 0.02):
            (passed,) = run(Rollout(base, base), (PASS, 1))
            rows.append([f"{base:.1%}", passed.summary(), f"{1 - passed.share():.1%}"])
        table(*rows)


if __name__ == "__main__":
    main()
