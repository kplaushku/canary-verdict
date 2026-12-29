import argparse
import signal
import sys
from dataclasses import fields
from pathlib import Path

from canary_verdict import config, recording
from canary_verdict.sequential import WAIT, Policy, readings
from canary_verdict.server import Server


def serve(args: argparse.Namespace) -> None:
    settings = config.load(args.config)
    # PID 1 ignores SIGTERM unless a handler is set
    for number in (signal.SIGTERM, signal.SIGINT):
        signal.signal(number, lambda *_: sys.exit(0))
    with Server((args.host, args.port), settings) as server:
        print(f"listening on port {server.server_port} for {', '.join(settings.metrics)}", flush=True)
        server.serve_forever()


def replay(args: argparse.Namespace) -> None:
    times, steps = recording.load(args.file)
    policy = Policy(**{field.name: getattr(args, field.name) for field in fields(Policy)})
    print(f"{'time':22}{'canary bad':>18}{'baseline bad':>18}{'rollback':>12}{'promote':>12}")
    verdict, decided = WAIT, None
    for time, step, reading in zip(times, steps, readings(steps, policy), strict=True):
        print(f"{time:22}{share(step[:2]):>18}{share(step[2:]):>18}{reading.rollback:12.3g}{reading.promote:12.3g}")
        if reading.verdict != verdict:
            verdict, decided = reading.verdict, time
    print(f"\n{verdict}" + (f", decided at {decided}" if decided else f": neither reached {1 / policy.alpha:g}"))


def share(counts: tuple[float, float]) -> str:
    total, bad = counts
    return f"{bad:g} of {total:g}" + (f" {bad / total:6.2%}" if total else " " * 7)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="canary-verdict", description="Is the canary worse than the running version?")
    commands = parser.add_subparsers(required=True, metavar="command")
    command = commands.add_parser("serve", help="answer GET /verdict from the counters in Prometheus")
    command.add_argument("--config", type=Path, required=True, help="TOML file with the Prometheus URL and the metrics")
    command.add_argument("--host", default="0.0.0.0")
    command.add_argument("--port", type=int, default=8080)
    command.set_defaults(run=serve)
    command = commands.add_parser("replay", help="show the evidence after every step of a recorded rollout")
    command.add_argument("file", type=Path, help="CSV file saved from GET /counts")
    for field in fields(Policy):
        command.add_argument(f"--{field.name}", type=float, default=field.default, help=f"default {field.default:g}")
    command.set_defaults(run=replay)
    args = parser.parse_args(argv)
    try:
        args.run(args)
    except (config.ConfigError, recording.RecordingError, ValueError, OSError) as error:
        print(f"canary-verdict: {error}", file=sys.stderr)
        return 2
    return 0
