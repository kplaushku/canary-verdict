# Security

Report a vulnerability through GitHub private vulnerability reporting: open the Security tab of this repository and
choose "Report a vulnerability". In scope is anything that lets a caller of the HTTP endpoint run a PromQL query other
than the configured ones, reach a host other than the configured Prometheus, or change a verdict. The service has no
authentication and is meant to be reachable only from inside the cluster, so access to the endpoint is not in scope by
itself.
