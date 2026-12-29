# 3. HTTP service instead of a plugin

## Context

Argo Rollouts takes no new metric integrations into its core and
[asks for plugins](https://github.com/argoproj/argo-rollouts/blob/v1.11.0/docs/features/analysis.md): executables that
the controller finds or downloads when it starts and talks to over RPC. It also has a `web` provider that calls any URL
and evaluates the JSON it gets back.

## Decision

A small HTTP service, called through the `web` provider.

A plugin lives in the controller, which every team in the cluster shares. It goes into the controller's configuration,
and the controller [does not start](https://github.com/argoproj/argo-rollouts/blob/v1.11.0/docs/analysis/plugins.md) if
it cannot find or download it. The service is a Deployment that one team can try in its own namespace, and `curl` gives
the same answer that Argo gets.

## Consequences

The controller sees one word. The counts and the evidence behind it are in the service's log and in the answer to
`curl`, not in the AnalysisRun. A plugin could store them there as metadata of each measurement.

When the service answers with an error, the AnalysisRun only says `received non 2xx response code: 502`, and the reason
is again in the service's log.

It is one more thing that can be down. Argo retries a failed measurement every 10 seconds and by default aborts the
rollout after the fifth failure in a row. The templates in [deploy/](../../deploy) allow 30, which is five minutes.
