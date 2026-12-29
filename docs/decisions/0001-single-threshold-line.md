# 1. Test each verdict against one threshold line

## Context

A canary should not be rolled back for being worse than a baseline that almost never fails: 0.02% against 0.01% is twice
as bad and nobody would care. So a verdict needs a relative and an absolute part. A service without any failures must
also be promotable, although a ratio of two zeros says nothing.

The first design ran separate tests and combined them. For a rollback it took the smaller of the evidence against "no
worse than the baseline" and the evidence against "below an acceptable rate". For a promotion it averaged the evidence
against "worse by the margin" and the evidence that the canary is below the acceptable rate.

## Decision

Each verdict has one process that tests one line, `canary = line * baseline + tolerance`, with the tolerance inside the
factor of every step. A rollback uses line 1, a promotion uses line `1 + margin`.

## Alternatives considered

The minimum is a valid test only if the same one of the two hypotheses is true for the whole rollout. Take a canary that
fails 0.08% against 0.01%, where 0.1% is acceptable, and then a shared outage in which both versions fail 5%. It was
acceptable at every moment. But the quiet part is evidence against "no worse than the baseline", the outage is evidence
against "below the acceptable rate", and both pile up. `bench/designs.py` simulates this case: the minimum rolled back
17.6% of these canaries, where 1% was promised, and the line 0.0%.

The average is valid but slow where the failure rate is close to the tolerance, because each half sees only a part of
the distance between the canary and the point where it would be too bad. With both versions failing 0.1%, the median
time to a promotion was 55 min with the average and 8.25 min with the line.

## Consequences

`tolerance` is an increase over the baseline and not a rate the canary may have. A team that thinks "anything under 0.1%
is fine" gets a slightly more tolerant rule: with a baseline at 0.05%, a canary at 0.15% is still tolerated.
