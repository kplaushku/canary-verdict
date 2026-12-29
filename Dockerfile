FROM python:3.14-alpine@sha256:9d944bbbe74e157fd2489f44c5217fdf29c5edde90a11f1a99626570ae0ce193
COPY src/canary_verdict /app/canary_verdict
WORKDIR /app
USER 65534:65534
EXPOSE 8080
ENTRYPOINT ["python", "-m", "canary_verdict"]
CMD ["serve", "--config", "/etc/canary-verdict/config.toml"]
