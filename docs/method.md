# Method

A step is one scrape interval. In every step the service counts the requests and the failures of two versions, and at
any moment it can be asked whether to roll back, promote or wait. This page gives the argument for why the chance of a
wrong answer stays under `alpha` however often it is asked, what the argument assumes, and what happens when an
assumption fails. The code is [sequential.py](../src/canary_verdict/sequential.py), about a hundred lines.

## Definitions

In one step the canary gets `Nc` requests and fails a fraction `pc` of them. The baseline gets `Nb` and fails `pb`. All
four may change from one step to the next: traffic grows, the canary gets a larger share, a dependency has a bad minute.

- A rollback is wrong if the canary was never worse by more than the tolerance: `pc <= pb + tolerance` in every step.
- A promotion is wrong if the canary was too bad all along: `pc >= (1 + margin) pb + tolerance` in every step.

Between the two lines either answer is accepted, because telling "as good" from "slightly worse" takes unlimited
traffic. With the defaults and a baseline that fails 1% of its requests, the lines are at 1.1% and 1.6%.

Both statements are about a line, `pc = line * pb + tolerance`, so the same arithmetic serves both.

## Single step

Let `s = Nc / (Nc + Nb)` be the canary's share of the requests. If the canary fails `r` times as often as the baseline,
its share of the failures is `q(r) = s r / (s r + 1 - s)`. The baseline's own failure rate cancels, so it can drift.
This is the observation of [Lindon and Malek](https://arxiv.org/abs/2011.03567), sections 3 and 4.

Take a guess `r`. A step with `Xc` canary failures and `Xb` baseline failures multiplies the evidence for that guess by

```
e(r) = a^Xc * b^Xb * exp(-tolerance * Nc * (a - 1))      a = q(r) / q(line)      b = (1 - q(r)) / (1 - q(line))
```

Without the tolerance this is the likelihood ratio of two binomial splits of the same failures. Every expectation below
is taken given all that happened before the step and given `Nc` and `Nb`, and the failures of a step are assumed to be
independent of each other.

**Claim.** `E[e(r)] <= 1` in two cases: when `r > line` and `pc <= line * pb + tolerance`, and when `r < line` and
`pc >= line * pb + tolerance`.

**Proof.** Let `X` be a sum of independent failures with mean `m`. Then `E[a^X] <= exp(m (a - 1))` for every `a > 0`,
because `1 + x <= exp(x)` holds for each request. For Poisson counts it is an equality. Therefore

```
log E[e(r)] <= Nc pc (a - 1) + Nb pb (b - 1) - tolerance Nc (a - 1)
```

From the definitions, `Nb (1 - b) = line * Nc (a - 1)`, because both sides are equal to
`(Nc + Nb) s (1 - s) (r - line) / (1 + s (r - 1))`. Substituting,

```
log E[e(r)] <= Nc (a - 1) (pc - line * pb - tolerance)
```

and `a - 1` has the sign of `r - line`. In both cases of the claim the product is zero or negative. ∎

The requests of a step do not need the same failure probability: `pc` and `pb` are averages over the step.

## Accumulation

The evidence for a verdict is what a wager is worth that started at 1. At step `k` it takes `1 / (k (k + 1))` from a
reserve and spreads it over a few guesses: 1, 2 and 7 times `1 + margin` for a rollback, and 1, 0.5 and 0.1 for a
promotion. Then every bet is multiplied by its `e(r)`. Call `M(k)` the bets plus the reserve. The amounts are fixed
before the step is counted, so under a true hypothesis `M(k) / M(k-1)` is at most 1 on average.

The growth of one step is cut at a third of the way to a verdict:

```
W(k) = W(k-1) * min(alpha^(-1/3), M(k) / M(k-1))
```

Cutting only lowers it, so `W` starts at 1, is never negative and does not grow on average. For such a process Ville's
inequality says

```
P(W(k) >= 1/alpha for some k) <= alpha
```

The verdict is `rollback` once the rollback wager has reached `1/alpha`, otherwise `promote` once the promotion wager
has, otherwise `wait`. The bound is about the whole path of `W`. The path is a function of the counters alone, so asking
more often reads it at more places and gives no extra chance of an error. It also covers the time after a promotion,
which is why a promoted canary can still be rolled back.

The reserve is there for canaries that break later. A bet that has lost for an hour is worth almost nothing, and without
fresh stakes the time to notice a late regression grows with the healthy time before it. The cut is there because pods
are scraped at different moments, which the next sections come back to.

## Correlated failures

One user who retries turns one incident into several failures, and the proof above needs independent ones. Suppose
failures come in groups of at most `burst`, each group inside one step and one version, and the groups are independent.
Then the bound holds for `e(r)^(1/burst)`, which is what the code uses.

**Proof.** For `u` between 0 and 1, `a^u <= 1 + u (a - 1)`, because `a^u` is convex in `u`. A group of `g` failures
contributes `a^(g / burst)`, at most `1 + (g / burst) (a - 1)`. With `m` failures expected in total, this gives
`E[a^(X / burst)] <= exp((m / burst) (a - 1))`, and the proof above goes through with every term divided by `burst`. ∎

The groups may have any sizes up to `burst`, and different ones in each version. The price is time: with `burst = 5`
a verdict needs five times the failures.

## Assumptions

The proofs need more than real traffic always gives. This is what happens when it does not.

Retries with a pause between them spread one incident over several scrapes, and the proof for `burst` wants a group
inside one step. With incidents of five failures over three scrapes, 10.56% of healthy releases were rolled back with
`burst = 1` and 0.08% with `burst = 5`. The setting helps there too, but this is a measurement and not a proof.

The two versions are compared over the same seconds only if their pods are scraped at the same moment, and they are not.
When a shared outage starts, the version that is scraped first shows it first. With an outage of 20 seconds, 35.9% of
healthy releases were rolled back when one step could add any amount of evidence, and 0.0% with the cut. The cut
also means that no verdict comes before the third step with requests for both versions.

A long shared outage is worse. Both versions fail for the same reason, the difference between them is a small part of
the whole, and for the arithmetic that is evidence for a promotion: with both versions failing 30% of requests for five
minutes, 36.1% of releases twice as bad were promoted. The bound does not cover this, because during the outage the
canary really was less than 1.5 times as bad as the baseline.

The share of the requests is measured in the same step as the failures. If failing changes the share, for example
because a load balancer prefers the version that answers fastest, the two are no longer independent. The effect
has not been measured.

Last, the two groups of pods may differ in more than the version: in their users, in how warm their caches are, in the
nodes they run on. The test will find such a difference, and it cannot tell where it comes from.

## Verification

[test_sequential.py](../tests/test_sequential.py) computes `E[e(r)]` by enumeration, for Poisson counts and for
independent requests, on the line and on the side where the hypothesis is true. It also counts wrong verdicts at an
`alpha` of 20%, where a mistake in the argument would be easy to see.

[simulate.py](../bench/simulate.py) runs whole rollouts, and [designs.py](../bench/designs.py) does the same with
designs that were rejected. Both print what is quoted here and in the README. With the canary exactly on a line, where
wrong verdicts are most likely, 0.12% of 5,000 rollouts were rolled back and 0.58% promoted by mistake, against a bound
of 1%.

| 2000 runs | rejected design | canary-verdict |
| --- | ---: | ---: |
| rolled back though acceptable: minimum of two tests | 17.6% | 0.0% |
| promoted at 0.1% after: average of two tests | 55 min | 8.25 min |
| rolled back in a shared outage: no cut per step | 35.9% | 0.0% |
| 5x worse after 10 minutes, stopped after: no reserve | 3.25 min | 1.5 min |
| 5x worse after 2 hours, stopped after: no reserve | 26.8 min | 2 min |
