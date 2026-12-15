"""What dbt runs this machine has seen, kept in .promiseline/runs.jsonl inside the dbt project.

dbt's run_results.json only describes the latest invocation, and dbt can reuse an
earlier result instead of running a test again. To say when each check *last
actually ran*, Promiseline keeps a short local record of the run results it has
read (statuses and timings only; never table rows). Nothing leaves the machine.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from promiseline.project import Project

KEEP_RUNS = 60
EXECUTED = {"pass", "fail", "warn", "error", "success"}
NOT_EXECUTED = {"skipped", "reused", "no-op", "noop", "runtime error"}


@dataclass
class Result:
    uid: str
    status: str  # pass, fail, warn, error, success, skipped, reused...
    failures: int | None
    completed_at: str | None
    message: str | None
    invocation_id: str
    run_at: str

    @property
    def executed(self) -> bool:
        return self.status in EXECUTED

    @property
    def problem(self) -> bool:
        if self.status in ("fail", "error"):
            return True
        return self.status == "warn" and (self.failures or 0) > 0


def _completed_at(result: dict[str, Any]) -> str | None:
    for t in result.get("timing") or []:
        if t.get("name") == "execute" and t.get("completed_at"):
            return t["completed_at"]
    for t in result.get("timing") or []:
        if t.get("completed_at"):
            return t["completed_at"]
    return None


def compact(run_results: dict[str, Any]) -> dict[str, Any]:
    meta = run_results.get("metadata") or {}
    rows = []
    for r in run_results.get("results") or []:
        uid = r.get("unique_id")
        if not uid or uid.split(".")[0] not in ("test", "model", "seed", "snapshot", "source", "unit_test"):
            continue
        rows.append(
            {
                "u": uid,
                "s": str(r.get("status") or "").lower(),
                "f": r.get("failures"),
                "t": _completed_at(r),
                "m": (str(r.get("message"))[:300] if r.get("message") else None),
            }
        )
    return {
        "invocation_id": meta.get("invocation_id") or meta.get("generated_at") or "",
        "generated_at": meta.get("generated_at"),
        "dbt_version": meta.get("dbt_version"),
        "args": {k: v for k, v in (run_results.get("args") or {}).items() if k in ("which", "select")},
        "results": rows,
    }


class History:
    def __init__(self, project: Project, persist: bool = True):
        self.project = project
        self.persist = persist
        self.path: Path = project.state_dir / "runs.jsonl"
        self.runs: list[dict[str, Any]] = []
        if self.path.is_file():
            for line in self.path.read_text(encoding="utf-8").splitlines():
                line = line.strip()
                if line:
                    try:
                        self.runs.append(json.loads(line))
                    except json.JSONDecodeError:
                        continue

    def ingest(self, run_results: dict[str, Any] | None) -> bool:
        """Remember a run_results.json once. Returns True when it was new."""
        if not run_results:
            return False
        run = compact(run_results)
        if any(r.get("invocation_id") == run["invocation_id"] for r in self.runs):
            return False
        self.runs.append(run)
        self.runs.sort(key=lambda r: r.get("generated_at") or "")
        self.runs = self.runs[-KEEP_RUNS:]
        if self.persist:
            self.project.state_dir.mkdir(parents=True, exist_ok=True)
            gitignore = self.project.state_dir / ".gitignore"
            if not gitignore.exists():
                gitignore.write_text("# Promiseline's local record of dbt runs on this machine. Not for Git.\n*\n")
            with self.path.open("w", encoding="utf-8") as fh:
                for r in self.runs:
                    fh.write(json.dumps(r, separators=(",", ":")) + "\n")
        return True

    @property
    def latest_run(self) -> dict[str, Any] | None:
        return self.runs[-1] if self.runs else None

    def _results(self, uid: str) -> list[Result]:
        out = []
        for run in reversed(self.runs):
            for row in run.get("results") or []:
                if row.get("u") == uid:
                    out.append(
                        Result(
                            uid=uid,
                            status=row.get("s") or "",
                            failures=row.get("f"),
                            completed_at=row.get("t"),
                            message=row.get("m"),
                            invocation_id=run.get("invocation_id") or "",
                            run_at=run.get("generated_at") or "",
                        )
                    )
                    break
        return out  # newest first

    def latest(self, uid: str) -> Result | None:
        results = self._results(uid)
        return results[0] if results else None

    def last_executed(self, uid: str) -> Result | None:
        for r in self._results(uid):
            if r.executed:
                return r
        return None

    def executed_results(self, uid: str) -> list[Result]:
        return [r for r in self._results(uid) if r.executed]

    def successful_builds(self, uid: str) -> list[str]:
        return [r.completed_at for r in self._results(uid) if r.status == "success" and r.completed_at]
