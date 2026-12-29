# canary-verdict

[![ci](https://github.com/kplaushku/canary-verdict/actions/workflows/ci.yml/badge.svg)](https://github.com/kplaushku/canary-verdict/actions/workflows/ci.yml)

Canary analysis for [Argo Rollouts](https://argoproj.github.io/rollouts/). The service compares the failure rate of a
canary with the running version on live traffic and answers `promote`, `rollback` or `wait`.

The decision is based on a sequential test. It can be polled at any interval without raising the probability of a false
rollback.

## Quick start

Requires [uv](https://docs.astral.sh/uv/).

```sh
git clone https://github.com/kplaushku/canary-verdict
cd canary-verdict
uv run canary-verdict replay examples/bad-release.csv
```

```
time                          canary bad      baseline bad    rollback     promote
2026-12-29T08:37:20Z       0 of 0        12 of 1075  1.12%           1           1
2026-12-29T08:37:25Z       0 of 0         27 of 930  2.90%           1           1
2026-12-29T08:37:30Z    33 of 297 11.11%  15 of 750  2.00%        4.64           1
2026-12-29T08:37:35Z    29 of 297  9.76%  21 of 775  2.71%        21.5           1
2026-12-29T08:37:40Z    19 of 250  7.60%  17 of 779  2.18%         100           1
2026-12-29T08:37:45Z    19 of 265  7.17%  13 of 699  1.86%         464           1
2026-12-29T08:37:50Z    37 of 261 14.18%  18 of 768  2.34%    2.15e+03           1

rollback, decided at 2026-12-29T08:37:40Z
```

The file contains the request counts of a rollout on a test cluster, where the new release failed five times as often.
The last two columns are the evidence for each verdict. A verdict requires 100 (`1 / alpha`).

To run a complete rollout on a local cluster (k3s in Docker, about 4 minutes), use `e2e/k3s.sh`.

## Installation

Requires Argo Rollouts 1.11 or later and Prometheus.

1. Configure Prometheus and the metrics in [deploy/config.toml](deploy/config.toml). `$version` is replaced with the pod
   template hash, so the series need the pod label `rollouts-pod-template-hash`
   (see [e2e/prometheus.yaml](e2e/prometheus.yaml)).

   ```toml
   [metrics.errors]
   total = 'http_requests_total{app="shop", rollouts_pod_template_hash="$version"}'
   bad = 'http_requests_total{app="shop", rollouts_pod_template_hash="$version", code=~"5.."}'
   ```

2. Install the service and the analysis templates.

   ```sh
   kubectl create namespace canary-verdict
   kubectl -n canary-verdict create configmap canary-verdict --from-file deploy/config.toml
   kubectl -n canary-verdict apply -f deploy/canary-verdict.yaml
   kubectl -n my-application apply -f deploy/analysis-templates.yaml
   ```

3. Add the analysis to the Rollout.

   ```yaml
   steps:
     - setWeight: 10
     - analysis:
         templates: [{ templateName: canary-verdict }]
         args:
           - { name: metric, value: errors }
           - { name: canary, valueFrom: { podTemplateHashValue: Latest } }
           - { name: baseline, valueFrom: { podTemplateHashValue: Stable } }
           - { name: since, valueFrom: { fieldRef: { fieldPath: status.duration.rolloutStartedAt } } }
     - setWeight: 50
     - pause: { duration: 10m }
   ```

The step ends with the first `promote` or `rollback`, or pauses the rollout after 30 minutes. For the following steps use
the template `canary-verdict-guard` as a background analysis. It aborts the rollout when the canary gets worse.
[e2e/shop.yaml](e2e/shop.yaml) shows both.

## Configuration

| Setting | Default | Description |
| --- | --- | --- |
| `total` | required | PromQL expression for all requests |
| `bad` or `good` | required | PromQL expression for failed or for successful requests |
| `step_seconds` | 15 | Scrape interval, or a multiple of it |
| `alpha` | 0.01 | Maximum probability of a wrong verdict during the whole rollout |
| `tolerance` | 0.001 | Absolute increase of the failure rate that is acceptable |
| `margin` | 0.5 | Relative increase that blocks a promotion |
| `burst` | 1 | Maximum number of failures caused by a single incident, for example by retries |

## API

| Endpoint | Description |
| --- | --- |
| `GET /verdict?metric=&canary=&baseline=&since=` | Verdict with the evidence and the request counts |
| `GET /counts` | Same parameters. Counts per step as CSV, the input format of `replay` |
| `GET /healthz` | Health check |

## How it works

For every request the service reads the raw counters of both versions from Prometheus, from the start of the rollout, and
updates the evidence step by step. It stores no state. If the release is healthy, the evidence for a rollback reaches
`1 / alpha` with a probability of at most `alpha` over the whole rollout (Ville's inequality).

The method is described in [docs/method.md](docs/method.md), the design decisions in [docs/decisions](docs/decisions).

## Benchmark

`uv run bench/simulate.py` simulates 5,000 rollouts per value (30 minutes, 100 requests per second, 10% canary traffic,
0.5% failures).

False rollbacks of healthy releases by polling interval:

| | 5 min | 1 min | 15 s |
| --- | ---: | ---: | ---: |
| canary-verdict | 0.00% | 0.00% | 0.00% |
| z test at 1%, repeated | 4.54% | 9.38% | 12.74% |
| failure rate above 1%, `failureLimit: 3` | 0.00% | 8.74% | 79.40% |

Median time until a bad release is stopped, polled every minute:

| | 2x failures | 5x failures |
| --- | ---: | ---: |
| canary-verdict | 11 min | 2 min |
| z test at 1%, repeated | 2 min | 1 min |
| failure rate above 1%, `failureLimit: 3` | 8 min | 4 min |

## Limitations

- Requires enough failures. With 10 canary requests per second and 0.2% failures, a release that fails twice as often is
  not stopped within 30 minutes in 82% of the simulated rollouts.
- Assumes independent failures. If an incident causes several failures, `burst` has to be set.
- Compares two versions. Problems that affect both are not detected, and a long shared outage can hide a regression.
- Works on counts. Latency has to be expressed as the share of requests above a threshold.
- A wrong `bad` expression matches nothing and looks like a release without failures.
- `alpha` applies per metric. With five metrics the probability of a false rollback is up to 5%.
- Prometheus is accessed without authentication.
- Tested with simulated traffic and on test clusters, not in production.

## Related projects

- [rollouts-plugin-metric-sequential](https://github.com/harshit3355/rollouts-plugin-metric-sequential) implements the
  same rollback test as an Argo Rollouts plugin, without a verdict for promotions.
- [Kayenta](https://github.com/spinnaker/spinnaker/tree/main/kayenta) compares canaries over many metrics of any type.
- The test follows Lindon and Malek, [Anytime-Valid Inference for Multinomial Count
  Data](https://arxiv.org/abs/2011.03567), and Lindon et al., [Rapid Regression Detection in Software Deployments through
  Sequential Testing](https://arxiv.org/abs/2205.14762).

## License

[MIT](LICENSE)
