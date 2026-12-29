# 2. Stateless service

## Context

The bound on wrong verdicts holds for one path of counts with one start. The answer about a given moment must be the
same whoever asks and however often, a restart of the service must lose nothing, and nobody wants a database for this.

## Decision

Every request reads the raw counters from Prometheus, from the start of the rollout to now, and walks the path again.
The start is a parameter, `since`. Argo Rollouts 1.11 records it for every attempt in
`status.duration.rolloutStartedAt` ([#4774](https://github.com/argoproj/argo-rollouts/pull/4774)), and a Rollout can
pass it to an analysis with a `fieldRef`.

## Alternatives considered

A window that slides with the clock, such as "the last hour", starts a new test at every look. Each one is a new chance
of a wrong verdict and the bound is gone.

Starting when the canary's pods first appear fails on a retry. A retried rollout has the same pod template hash, so the
failures of the aborted attempt would roll it back at the first look, even if their cause was fixed elsewhere. With the
start of the attempt the counts begin again from zero.

Keeping the evidence between looks, in memory or in the AnalysisRun, makes the counts depend on when somebody looked.
It also needs the growth between two looks, which means `increase()`, and that loses failures: for a counter that
appears at 3 and stays at 3, Prometheus 3.17.0 returns 0. The 5xx counter of a new pod looks like that.

## Consequences

Argo Rollouts 1.11 or later, released in December 2026.

Every look reads the whole rollout again with four range queries. Prometheus returns 11,000 points per series at most,
so a canary can live for 45 hours with steps of 15 seconds, and longer canaries need longer steps. Walking 11,000 steps
takes 0.2 seconds on an Apple M5. With many pods most of the time goes into parsing: 200 series over six hours take half
a second, and `sum by (pod) (...)` in the configured expression keeps their number down.

The newest step is left out until the next one is over, because its scrapes may still be on their way. A verdict is
therefore one to two steps old.
