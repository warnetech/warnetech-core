"""Tests for the file-based job inbox and its retry behaviour. Offline only."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path

import pytest

from core.runner import _build_parser
from warnetech_core import inbox
from warnetech_core.errors import ProviderError
from warnetech_core.resilience import RetryPolicy


async def _no_sleep(_: float) -> None:
    return None


def _policy(attempts: int = 3) -> RetryPolicy:
    return RetryPolicy(max_attempts=attempts, initial_delay=0.01, max_delay=0.02, jitter=False)


def _transient(message: str = "boom") -> ProviderError:
    return ProviderError(message, provider="test", status_code=503, retryable=True)


def _permanent(message: str = "bad") -> ProviderError:
    return ProviderError(message, provider="test", status_code=400, retryable=False)


class TestConfigFromEnv:
    def test_defaults_when_env_empty(self):
        cfg = inbox.InboxConfig.from_env({})
        assert cfg.root == Path("./data/inbox")
        assert cfg.poll_seconds == 2.0
        assert cfg.retry.max_attempts == 3
        assert cfg.default_model == "chat.default"

    def test_reads_all_variables(self):
        cfg = inbox.InboxConfig.from_env(
            {
                "WARNETECH_INBOX_DIR": "/tmp/x",
                "WARNETECH_INBOX_POLL_SECONDS": "0.5",
                "WARNETECH_INBOX_MAX_ATTEMPTS": "5",
                "WARNETECH_INBOX_RETRY_BASE_SECONDS": "0.1",
                "WARNETECH_INBOX_RETRY_MAX_SECONDS": "4",
                "WARNETECH_INBOX_MODEL": "chat.fast",
            }
        )
        assert cfg.root == Path("/tmp/x")
        assert cfg.poll_seconds == 0.5
        assert cfg.retry.max_attempts == 5
        assert cfg.retry.initial_delay == 0.1
        assert cfg.retry.max_delay == 4.0
        assert cfg.default_model == "chat.fast"

    @pytest.mark.parametrize(
        "name,value",
        [
            ("WARNETECH_INBOX_MAX_ATTEMPTS", "zero"),
            ("WARNETECH_INBOX_MAX_ATTEMPTS", "0"),
            ("WARNETECH_INBOX_POLL_SECONDS", "fast"),
            ("WARNETECH_INBOX_RETRY_MAX_SECONDS", "-1"),
        ],
    )
    def test_rejects_bad_values(self, name, value):
        with pytest.raises(inbox.InboxConfigError, match=name):
            inbox.InboxConfig.from_env({name: value})


class TestSubmitAndClaim:
    def test_submit_writes_pending_job(self, tmp_path):
        job_id = inbox.submit(tmp_path, "summarise", idempotent=True)
        data = json.loads((tmp_path / "pending" / f"{job_id}.json").read_text())
        assert data["description"] == "summarise"
        assert data["idempotent"] is True
        assert not list((tmp_path / "pending").glob("*.tmp"))

    def test_claim_moves_oldest_job_to_processing(self, tmp_path):
        first = inbox.submit(tmp_path, "first")
        inbox.submit(tmp_path, "second")
        claimed = inbox.claim_next(tmp_path)
        assert claimed == tmp_path / "processing" / f"{first}.json"
        assert not (tmp_path / "pending" / f"{first}.json").exists()

    def test_claim_returns_none_when_empty(self, tmp_path):
        assert inbox.claim_next(tmp_path) is None
        assert inbox.claim_next(tmp_path / "missing") is None

    def test_claim_skips_file_claimed_by_another_runner(self, tmp_path, monkeypatch):
        inbox.submit(tmp_path, "contested")
        inbox.submit(tmp_path, "free")
        real_replace = inbox.os.replace
        calls = {"n": 0}

        def flaky_replace(src, dst):
            calls["n"] += 1
            if calls["n"] == 1:
                raise FileNotFoundError(src)
            return real_replace(src, dst)

        monkeypatch.setattr(inbox.os, "replace", flaky_replace)
        claimed = inbox.claim_next(tmp_path)
        assert claimed is not None
        assert calls["n"] == 2

    def test_status_counts_each_state(self, tmp_path):
        assert inbox.status(tmp_path)["pending"] == 0
        inbox.submit(tmp_path, "a")
        inbox.submit(tmp_path, "b")
        counts = inbox.status(tmp_path)
        assert counts["pending"] == 2
        assert counts["done"] == 0


class TestLoadJob:
    def test_rejects_path_traversal_in_id(self, tmp_path):
        bad = tmp_path / "processing" / "..evil.json"
        bad.parent.mkdir(parents=True)
        bad.write_text(json.dumps({"id": "x", "description": "d"}))
        with pytest.raises(ValueError, match="invalid job id"):
            inbox.load_job(bad)

    def test_rejects_id_mismatch(self, tmp_path):
        path = tmp_path / "abc.json"
        path.write_text(json.dumps({"id": "other", "description": "d"}))
        with pytest.raises(ValueError, match="does not match"):
            inbox.load_job(path)

    def test_rejects_malformed_json(self, tmp_path):
        path = tmp_path / "abc.json"
        path.write_text("{not json")
        with pytest.raises(ValueError, match="invalid job file"):
            inbox.load_job(path)

    def test_rejects_empty_and_oversized_description(self, tmp_path):
        path = tmp_path / "abc.json"
        path.write_text(json.dumps({"id": "abc", "description": ""}))
        with pytest.raises(ValueError):
            inbox.load_job(path)
        path.write_text(
            json.dumps({"id": "abc", "description": "x" * (inbox.MAX_DESCRIPTION_CHARS + 1)})
        )
        with pytest.raises(ValueError):
            inbox.load_job(path)


class TestRunWithRetry:
    def test_idempotent_job_retries_transient_then_succeeds(self):
        calls = {"n": 0}

        async def run_goal(job):
            calls["n"] += 1
            if calls["n"] < 3:
                raise _transient()
            return inbox.JobOutcome(success=True, summary="ok")

        job = inbox.Job(id="j1", description="d", idempotent=True)
        outcome = asyncio.run(inbox.run_with_retry(job, run_goal, _policy(3), sleep=_no_sleep))
        assert outcome.success is True
        assert calls["n"] == 3

    def test_non_idempotent_job_gets_one_attempt(self):
        calls = {"n": 0}

        async def run_goal(job):
            calls["n"] += 1
            raise _transient()

        job = inbox.Job(id="j1", description="d", idempotent=False)
        with pytest.raises(ProviderError):
            asyncio.run(inbox.run_with_retry(job, run_goal, _policy(3), sleep=_no_sleep))
        assert calls["n"] == 1

    def test_permanent_error_is_not_retried(self):
        calls = {"n": 0}

        async def run_goal(job):
            calls["n"] += 1
            raise _permanent()

        job = inbox.Job(id="j1", description="d", idempotent=True)
        with pytest.raises(ProviderError):
            asyncio.run(inbox.run_with_retry(job, run_goal, _policy(3), sleep=_no_sleep))
        assert calls["n"] == 1

    def test_retries_stop_at_attempt_cap(self):
        calls = {"n": 0}

        async def run_goal(job):
            calls["n"] += 1
            raise _transient()

        job = inbox.Job(id="j1", description="d", idempotent=True)
        with pytest.raises(ProviderError):
            asyncio.run(inbox.run_with_retry(job, run_goal, _policy(3), sleep=_no_sleep))
        assert calls["n"] == 3

    def test_server_retry_after_overrides_backoff(self):
        delays: list[float] = []

        async def record_sleep(seconds: float) -> None:
            delays.append(seconds)

        class Limited(ProviderError):
            retry_after = 0.007

        calls = {"n": 0}

        async def run_goal(job):
            calls["n"] += 1
            if calls["n"] == 1:
                raise Limited("slow down", provider="test", status_code=429, retryable=True)
            return inbox.JobOutcome(success=True, summary="ok")

        job = inbox.Job(id="j1", description="d", idempotent=True)
        asyncio.run(inbox.run_with_retry(job, run_goal, _policy(3), sleep=record_sleep))
        assert delays == [pytest.approx(0.007)]


class TestProcessAndDrain:
    def test_success_moves_job_to_done_and_writes_result(self, tmp_path):
        job_id = inbox.submit(tmp_path, "do it")

        async def run_goal(job):
            return inbox.JobOutcome(success=True, summary="finished")

        counts = asyncio.run(inbox.drain(tmp_path, run_goal, _policy(), sleep=_no_sleep))
        assert counts == {"done": 1, "failed": 0}
        assert (tmp_path / "done" / f"{job_id}.json").exists()
        result = json.loads((tmp_path / "results" / f"{job_id}.json").read_text())
        assert result["status"] == "done"
        assert result["summary"] == "finished"
        assert result["duration_s"] >= 0

    def test_unsuccessful_goal_is_marked_failed(self, tmp_path):
        job_id = inbox.submit(tmp_path, "try")

        async def run_goal(job):
            return inbox.JobOutcome(success=False, summary="could not plan")

        counts = asyncio.run(inbox.drain(tmp_path, run_goal, _policy(), sleep=_no_sleep))
        assert counts == {"done": 0, "failed": 1}
        assert (tmp_path / "failed" / f"{job_id}.json").exists()
        result = json.loads((tmp_path / "results" / f"{job_id}.json").read_text())
        assert result["status"] == "failed"

    def test_exception_is_recorded_as_failure(self, tmp_path):
        job_id = inbox.submit(tmp_path, "explode")

        async def run_goal(job):
            raise RuntimeError("kaboom")

        counts = asyncio.run(inbox.drain(tmp_path, run_goal, _policy(), sleep=_no_sleep))
        assert counts["failed"] == 1
        result = json.loads((tmp_path / "results" / f"{job_id}.json").read_text())
        assert "RuntimeError: kaboom" in result["error"]

    def test_invalid_job_file_goes_to_failed_without_running(self, tmp_path):
        inbox.ensure_layout(tmp_path)
        (tmp_path / "pending" / "bad.json").write_text("{nope")
        ran = {"n": 0}

        async def run_goal(job):
            ran["n"] += 1
            return inbox.JobOutcome(success=True, summary="")

        counts = asyncio.run(inbox.drain(tmp_path, run_goal, _policy(), sleep=_no_sleep))
        assert counts == {"done": 0, "failed": 1}
        assert ran["n"] == 0
        assert (tmp_path / "failed" / "bad.json").exists()

    def test_drain_processes_every_pending_job(self, tmp_path):
        for i in range(4):
            inbox.submit(tmp_path, f"job {i}")

        async def run_goal(job):
            return inbox.JobOutcome(success=True, summary=job.description)

        counts = asyncio.run(inbox.drain(tmp_path, run_goal, _policy(), sleep=_no_sleep))
        assert counts == {"done": 4, "failed": 0}
        assert inbox.status(tmp_path)["pending"] == 0


class TestRunnerCli:
    def test_submit_command_parses_goal_and_flags(self):
        args = _build_parser().parse_args(["submit", "do", "work", "--idempotent"])
        assert args.command == "submit"
        assert args.goal == ["do", "work"]
        assert args.idempotent is True

    def test_serve_and_drain_commands_parse(self):
        parser = _build_parser()
        assert parser.parse_args(["drain"]).command == "drain"
        assert parser.parse_args(["serve"]).command == "serve"
        assert parser.parse_args(["status"]).command == "status"

    def test_bad_config_exits_with_code_2(self, monkeypatch, capsys):
        from core import runner

        monkeypatch.setenv("WARNETECH_INBOX_MAX_ATTEMPTS", "nope")
        assert runner.main(["status"]) == 2
        assert "WARNETECH_INBOX_MAX_ATTEMPTS" in capsys.readouterr().err

    def test_submit_then_status_round_trip(self, monkeypatch, tmp_path, capsys):
        from core import runner

        monkeypatch.setenv("WARNETECH_INBOX_DIR", str(tmp_path))
        assert runner.main(["submit", "hello", "there"]) == 0
        job_id = capsys.readouterr().out.strip()
        assert (tmp_path / "pending" / f"{job_id}.json").exists()
        assert runner.main(["status"]) == 0
        assert json.loads(capsys.readouterr().out)["pending"] == 1
