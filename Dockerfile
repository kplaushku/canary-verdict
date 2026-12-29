FROM python:3.15-alpine@sha256:13776e2caf0d34b5e76aedb7cec8682d4912b694e2cfda15ec7391124c1d211b
COPY src/canary_verdict /app/canary_verdict
WORKDIR /app
USER 65534:65534
EXPOSE 8080
ENTRYPOINT ["python", "-m", "canary_verdict"]
CMD ["serve", "--config", "/etc/canary-verdict/config.toml"]
