import math
import random

import pytest

from canary_verdict.sequential import PROMOTE, ROLLBACK, WAIT, Policy, Step, log_factor, readings


def binomial(n: int, p: float) -> list[float]:
    return [math.comb(n, k) * p**k * (1 - p) ** (n - k) for k in range(n + 1)]


def poisson(mean: float) -> list[float]:
    weights = [math.exp(-mean)]
    while len(weights) < 60 + 5 * mean:
        weights.append(weights[-1] * mean / len(weights))
    return weights


def expected_factor(canary: list[float], baseline: list[float], requests: tuple[int, int], *hypothesis) -> float:
    return sum(
        pc * pb * math.exp(log_factor(Step(requests[0], xc, requests[1], xb), *hypothesis))
        for xc, pc in enumerate(canary)
        for xb, pb in enumerate(baseline)
    )


def test_the_factor_is_the_one_in_the_method():
    rng = random.Random(4)
    for _ in range(200):
        nc, nb, line = rng.randint(1, 999), rng.randint(1, 999), rng.uniform(1, 3)
        xc, xb, ratio, tolerance = rng.randint(0, nc), rng.randint(0, nb), rng.uniform(0.01, 20), rng.uniform(0, 0.1)
        s = nc / (nc + nb)
        q, q_line = (s * r / (s * r + 1 - s) for r in (ratio, line))
        a, b = q / q_line, (1 - q) / (1 - q_line)
        expected = xc * math.log(a) + xb * math.log(b) - tolerance * nc * (a - 1)
        assert log_factor(Step(nc, xc, nb, xb), line, tolerance, ratio) == pytest.approx(expected, abs=1e-9)


@pytest.mark.parametrize("requests", [(4, 36), (20, 20), (30, 10)])
@pytest.mark.parametrize("baseline_rate", [0.0, 0.02, 0.3])
@pytest.mark.parametrize("tolerance", [0.001, 0.05])
@pytest.mark.parametrize(("line", "ratios"), [(1, (1.5, 3, 10.5)), (1.5, (1, 0.5, 0.1))])
def test_a_step_does_not_gain_on_average_when_the_hypothesis_is_true(requests, baseline_rate, tolerance, line, ratios):
    on_the_line = line * baseline_rate + tolerance
    on_the_right_side = on_the_line / 2 if ratios[0] > line else on_the_line + 0.2
    for ratio in ratios:
        hypothesis = (requests, line, tolerance, ratio)
        baseline = binomial(requests[1], baseline_rate)
        for rate in (on_the_line, on_the_right_side):
            assert expected_factor(binomial(requests[0], rate), baseline, *hypothesis) <= 1 + 1e-9
        counts = poisson(requests[0] * on_the_line), poisson(requests[1] * baseline_rate)
        assert expected_factor(*counts, *hypothesis) == pytest.approx(1, abs=1e-6)


def traffic(rng: random.Random, canary_rate: float, baseline_rate: float, steps: int, requests: int = 1000):
    for k in range(steps):
        canary = rng.binomialvariate(requests, 0.05 if k < steps / 2 else 0.5)
        baseline = requests - canary
        yield Step(
            canary,
            rng.binomialvariate(canary, canary_rate),
            baseline,
            rng.binomialvariate(baseline, baseline_rate),
        )


@pytest.mark.parametrize(
    ("canary_rate", "wrong"),
    [
        pytest.param(0.01 + 0.001, ROLLBACK, id="rollback"),
        pytest.param(0.01 * 1.5 + 0.001, PROMOTE, id="promotion"),
    ],
)
def test_wrong_verdicts_stay_under_alpha_with_a_look_after_every_step(canary_rate, wrong):
    rng, policy, runs = random.Random(1), Policy(alpha=0.2), 400
    crossed = 0
    for _ in range(runs):
        last = readings(traffic(rng, canary_rate, 0.01, steps=80), policy)[-1]
        crossed += (last.rollback if wrong == ROLLBACK else last.promote) >= 0.999 / policy.alpha
    assert 0 < crossed / runs <= policy.alpha


@pytest.mark.parametrize(
    ("canary_rate", "baseline_rate", "expected"),
    [
        pytest.param(0.05, 0.01, ROLLBACK, id="five times worse"),
        pytest.param(0.02, 0.01, ROLLBACK, id="twice as bad"),
        pytest.param(0.01, 0.01, PROMOTE, id="equal"),
        pytest.param(0.0, 0.0, PROMOTE, id="no failures at all"),
        pytest.param(0.0002, 0.0, PROMOTE, id="worse, but far below the tolerance"),
    ],
)
def test_verdicts(canary_rate, baseline_rate, expected):
    steps = traffic(random.Random(2), canary_rate, baseline_rate, steps=160)
    assert readings(steps, Policy())[-1].verdict == expected


@pytest.mark.parametrize("alpha", [0.01, 0.034])
def test_a_verdict_takes_three_steps_however_bad_they_look(alpha):
    awful = Step(canary_total=1000, canary_bad=1000, baseline_total=1000, baseline_bad=0)
    verdicts = [reading.verdict for reading in readings([awful] * 4, Policy(alpha))]
    assert verdicts == [WAIT, WAIT, ROLLBACK, ROLLBACK]


def test_a_reading_depends_only_on_the_steps_before_it():
    steps = list(traffic(random.Random(3), 0.03, 0.01, steps=60))
    assert [readings(steps[: k + 1], Policy())[-1] for k in range(60)] == readings(steps, Policy())


def test_a_canary_that_breaks_after_two_healthy_hours_is_rolled_back_within_ten_steps():
    healthy, broken = [Step(1000, 10, 1000, 10)] * 480, [Step(1000, 50, 1000, 10)] * 10
    verdicts = [reading.verdict for reading in readings(healthy + broken, Policy())]
    assert verdicts[479] == PROMOTE
    assert verdicts[-1] == ROLLBACK
    assert readings(broken + healthy, Policy())[-1].verdict == ROLLBACK, "nothing takes a rollback back"


def test_burst_counts_five_failures_together_as_one():
    single = [Step(300, 3, 700, 2)] * 10
    retried = [Step(1500, 15, 3500, 10)] * 10
    alone = readings(single, Policy())[-1].rollback
    assert readings(retried, Policy(burst=5))[-1].rollback == pytest.approx(alone)
    assert readings(retried, Policy())[-1].rollback > 10 * alone


@pytest.mark.parametrize("step", [Step(0, 0, 0, 0), Step(0, 0, 500, 9), Step(500, 9, 0, 0)])
def test_a_step_without_both_versions_changes_nothing(step):
    compared = [Step(500, 5, 500, 5)] * 5
    before, after = readings(compared, Policy())[-1], readings(compared + [step] * 50, Policy())[-1]
    assert after == (WAIT, pytest.approx(before.rollback), pytest.approx(before.promote))


@pytest.mark.parametrize(
    "wrong",
    [{"alpha": 0}, {"alpha": 1}, {"alpha": math.nan}, {"tolerance": 0}, {"margin": 0}, {"burst": 0.5}],
    ids=str,
)
def test_rejects_a_policy_that_means_nothing(wrong):
    with pytest.raises(ValueError, match=next(iter(wrong))):
        Policy(**wrong)


def test_very_long_and_very_bad_rollouts_do_not_overflow():
    assert readings([Step(1000, 1000, 1000, 0)] * 1000, Policy())[-1].rollback > 1e300
