"""File-based job inbox with retry for transient failures.

A job is a JSON file dropped into ``<root>/pending/``. The runner claims a job
by atomically renaming it into ``<root>/processing/``, runs it, and writes a
result file to ``<root>/results/`` before moving the job to ``done/`` or
``failed/``. There is no HTTP surface: any local process that can write a
file can submit work.

Only idempotent jobs are retried. A job that is not marked ``idempotent``
gets exactly one attempt, because re-running a goal may repeat side effects.

Inbox files are untrusted input. The job id comes from the file name and is
validated before it touches any path, and descriptions are length-capped.
"""

from __future__ import annotations

import asyncio
import json
import os
import re
import time
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field, ValidationError

from .resilience import RetryPolicy, is_retryable

_ID_PATTERN = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
MAX_DESCRIPTION_CHARS = 8000
_SUBDIRS = ("pending", "processing", "done", "failed", "results")


class InboxConfigError(ValueError):
    """An environment variable holds a value the runner cannot use."""


@dataclass(frozen=True)
class InboxConfig:
    """Runner settings. Built from ``WARNETECH_INBOX_*`` environment variables.

    Attributes:
        root: Directory holding the inbox subdirectories.
        poll_seconds: Idle sleep between scans when the inbox is empty.
        retry: Backoff policy for idempotent jobs.
        default_model: Model alias used when a job does not name one.
    """

    root: Path
    poll_seconds: float = 2.0
    retry: RetryPolicy = RetryPolicy()
    default_model: str = "chat.default"

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> InboxConfig:
        source = os.environ if env is None else env
        retry = RetryPolicy(
            max_attempts=_env_int(source, "WARNETECH_INBOX_MAX_ATTEMPTS", 3, minimum=1),
            initial_delay=_env_float(source, "WARNETECH_INBOX_RETRY_BASE_SECONDS", 0.5),
            max_delay=_env_float(source, "WARNETECH_INBOX_RETRY_MAX_SECONDS", 8.0),
        )
        return cls(
            root=Path(source.get("WARNETECH_INBOX_DIR") or "./data/inbox"),
            poll_seconds=_env_float(source, "WARNETECH_INBOX_POLL_SECONDS", 2.0),
            retry=retry,
            default_model=source.get("WARNETECH_INBOX_MODEL") or "chat.default",
        )


class Job(BaseModel):
    """A validated job read from the inbox."""

    id: str
    description: str = Field(min_length=1, max_length=MAX_DESCRIPTION_CHARS)
    model: str = "chat.default"
    idempotent: bool = False


@dataclass(frozen=True)
class JobOutcome:
    """What a goal run produced: success flag plus a short summary."""

    success: bool
    summary: str


RunGoal = Callable[[Job], Awaitable[JobOutcome]]
Sleep = Callable[[float], Awaitable[None]]


def ensure_layout(root: Path) -> None:
    for name in _SUBDIRS:
        (root / name).mkdir(parents=True, exist_ok=True)


def submit(
    root: Path,
    description: str,
    *,
    model: str = "chat.default",
    idempotent: bool = False,
) -> str:
    """Write a new job file and return its id. The write is atomic."""
    ensure_layout(root)
    job_id = _new_id()
    job = Job(id=job_id, description=description, model=model, idempotent=idempotent)
    _atomic_write_json(root / "pending" / f"{job_id}.json", job.model_dump())
    return job_id


def claim_next(root: Path) -> Path | None:
    """Move the oldest pending job into ``processing/`` and return its path.

    Returns None when nothing is pending. If another runner claims the same
    file first, the rename fails and the next file is tried.
    """
    pending = root / "pending"
    if not pending.is_dir():
        return None
    for candidate in sorted(pending.glob("*.json"), key=lambda p: (p.stat().st_mtime, p.name)):
        target = root / "processing" / candidate.name
        try:
            os.replace(candidate, target)
        except FileNotFoundError:
            continue
        return target
    return None


def load_job(path: Path) -> Job:
    """Parse and validate a claimed job file. Raises ``ValueError`` if invalid."""
    job_id = path.stem
    if not _ID_PATTERN.match(job_id):
        raise ValueError(f"invalid job id: {job_id!r}")
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        job = Job.model_validate(raw)
    except (json.JSONDecodeError, UnicodeDecodeError, ValidationError) as exc:
        raise ValueError(f"invalid job file {path.name}: {exc}") from exc
    if job.id != job_id:
        raise ValueError(f"job id {job.id!r} does not match file name {job_id!r}")
    return job


async def run_with_retry(
    job: Job,
    run_goal: RunGoal,
    policy: RetryPolicy,
    *,
    sleep: Sleep = asyncio.sleep,
) -> JobOutcome:
    """Run a job, retrying transient failures only when the job is idempotent."""
    attempts = policy.max_attempts if job.idempotent else 1
    attempt = 1
    while True:
        try:
            return await run_goal(job)
        except Exception as exc:
            if attempt >= attempts or not is_retryable(exc):
                raise
            retry_after = getattr(exc, "retry_after", None)
            await sleep(policy.delay_for(attempt + 1, retry_after=retry_after))
            attempt += 1


async def process_claimed(
    root: Path,
    claimed: Path,
    run_goal: RunGoal,
    policy: RetryPolicy,
    *,
    sleep: Sleep = asyncio.sleep,
) -> str:
    """Run one claimed job, write its result, and move it out of processing.

    Returns the final state: ``"done"`` or ``"failed"``.
    """
    started = time.time()
    try:
        job = load_job(claimed)
    except ValueError as exc:
        _write_result(
            root, claimed.stem, {"id": claimed.stem, "status": "failed", "error": str(exc)}
        )
        _move(claimed, root / "failed")
        return "failed"

    try:
        outcome = await run_with_retry(job, run_goal, policy, sleep=sleep)
        status = "done" if outcome.success else "failed"
        record: dict[str, Any] = {"id": job.id, "status": status, "summary": outcome.summary}
    except Exception as exc:
        status = "failed"
        record = {"id": job.id, "status": status, "error": f"{type(exc).__name__}: {exc}"}

    record["finished_at"] = time.time()
    record["duration_s"] = round(record["finished_at"] - started, 3)
    _write_result(root, job.id, record)
    _move(claimed, root / status)
    return status


async def drain(
    root: Path,
    run_goal: RunGoal,
    policy: RetryPolicy,
    *,
    sleep: Sleep = asyncio.sleep,
) -> dict[str, int]:
    """Process every pending job once and return counts by final state."""
    counts = {"done": 0, "failed": 0}
    while (claimed := claim_next(root)) is not None:
        state = await process_claimed(root, claimed, run_goal, policy, sleep=sleep)
        counts[state] += 1
    return counts


def status(root: Path) -> dict[str, int]:
    """Count files in each inbox state. Missing directories count as zero."""
    result: dict[str, int] = {}
    for name in _SUBDIRS:
        directory = root / name
        result[name] = len(list(directory.glob("*.json"))) if directory.is_dir() else 0
    return result


def _new_id() -> str:
    return f"{time.time_ns():x}-{os.urandom(4).hex()}"


def _write_result(root: Path, job_id: str, record: dict[str, Any]) -> None:
    _atomic_write_json(root / "results" / f"{job_id}.json", record)


def _move(src: Path, dest_dir: Path) -> None:
    dest_dir.mkdir(parents=True, exist_ok=True)
    os.replace(src, dest_dir / src.name)


def _atomic_write_json(path: Path, data: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(data, indent=2, sort_keys=True), encoding="utf-8")
    os.replace(tmp, path)


def _env_int(source: Mapping[str, str], name: str, default: int, *, minimum: int) -> int:
    raw = source.get(name)
    if raw is None or raw == "":
        return default
    try:
        value = int(raw)
    except ValueError as exc:
        raise InboxConfigError(f"{name} must be an integer, got {raw!r}") from exc
    if value < minimum:
        raise InboxConfigError(f"{name} must be >= {minimum}, got {value}")
    return value


def _env_float(source: Mapping[str, str], name: str, default: float) -> float:
    raw = source.get(name)
    if raw is None or raw == "":
        return default
    try:
        value = float(raw)
    except ValueError as exc:
        raise InboxConfigError(f"{name} must be a number, got {raw!r}") from exc
    if value <= 0:
        raise InboxConfigError(f"{name} must be > 0, got {value}")
    return value
