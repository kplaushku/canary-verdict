import csv
import io
from datetime import UTC, datetime
from math import isfinite
from pathlib import Path

from canary_verdict.sequential import Step

COLUMNS = ["time", *Step._fields]


class RecordingError(Exception):
    pass


def timestamp(seconds: float) -> str:
    return datetime.fromtimestamp(seconds, UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def dump(start: int, step_seconds: int, steps: list[Step]) -> str:
    text = io.StringIO()
    writer = csv.writer(text, lineterminator="\n")
    writer.writerow(COLUMNS)
    for number, step in enumerate(steps, 1):
        counts = (int(count) if count.is_integer() else count for count in map(float, step))
        writer.writerow([timestamp(start + number * step_seconds), *counts])
    return text.getvalue()


def load(path: Path) -> tuple[list[str], list[Step]]:
    try:
        lines = list(csv.reader(path.read_text().splitlines()))
    except (OSError, UnicodeDecodeError) as error:
        raise RecordingError(f"cannot read {path}: {error}") from error
    if not lines or lines[0] != COLUMNS:
        raise RecordingError(f"{path} must start with the line {','.join(COLUMNS)}")
    times, steps = [], []
    for number, line in enumerate(lines[1:], 2):
        where = f"{path}, line {number}"
        try:
            time, *counts = line
            step = Step(*map(float, counts))
        except (ValueError, TypeError):
            raise RecordingError(f"{where}: expected a time and four counts, not {','.join(line)!r}") from None
        if not all(isfinite(count) and count >= 0 for count in step):
            raise RecordingError(f"{where}: a count cannot be negative or infinite")
        if step.canary_bad > step.canary_total or step.baseline_bad > step.baseline_total:
            raise RecordingError(f"{where}: more bad requests than requests")
        times.append(time)
        steps.append(step)
    return times, steps
