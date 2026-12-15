"""Writing approved promises out as dbt tests in tests/promiseline/."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from promiseline import checks as ck
from promiseline.approval import Verdict
from promiseline.graph import Graph, UnknownStep
from promiseline.project import Project
from promiseline.promise import Promise


@dataclass
class Planned:
    promise_id: str
    check_index: int
    name: str
    path: Path
    sql: str | None
    error: str | None
    active: bool  # written to disk (approved and the approval counts)


def plan(project: Project, graph: Graph, promises: list[Promise], verdicts: dict[str, Verdict]) -> list[Planned]:
    out: list[Planned] = []
    for p in promises:
        if not p.usable or p.status == "retired":
            continue
        verdict = verdicts.get(p.id)
        active = p.status == "approved" and bool(verdict and verdict.counts)
        taken: set[str] = set()
        checks = p.checks
        for c in checks:
            if not c.type:
                continue  # points at an existing dbt test
            name = ck.test_name(p, c, taken)
            path = project.generated_dir / f"{name}.sql"
            try:
                sql = ck.render(graph, p, c, project.rel(p.path), len(checks))
                err = None
            except (ck.CheckError, UnknownStep) as exc:
                sql, err = None, str(exc)
            out.append(Planned(p.id, c.index, name, path, sql, err, active))
    return out


@dataclass
class WriteResult:
    written: list[Path]
    unchanged: list[Path]
    removed: list[Path]
    skipped: list[str]


def _ours(path: Path) -> bool:
    try:
        with path.open(encoding="utf-8") as fh:
            return fh.readline().startswith(ck.MARKER)
    except OSError:
        return False


def write(project: Project, planned: list[Planned], only: set[str] | None = None) -> WriteResult:
    """Write the active checks; remove generated files that no longer belong to an approved promise."""
    result = WriteResult([], [], [], [])
    wanted: dict[Path, str] = {}
    for item in planned:
        if not item.active:
            continue
        if item.sql is None:
            result.skipped.append(f"{item.promise_id} check {item.check_index}: {item.error}")
            continue
        wanted[item.path] = item.sql
    folder = project.generated_dir
    folder.mkdir(parents=True, exist_ok=True)
    for path, sql in wanted.items():
        if only is not None and not any(path.name.startswith(f"promise_{pid}__") for pid in only):
            continue
        if path.is_file() and path.read_text(encoding="utf-8") == sql:
            result.unchanged.append(path)
            continue
        path.write_text(sql, encoding="utf-8")
        result.written.append(path)
    if only is None:
        for existing in sorted(folder.glob("*.sql")):
            if existing not in wanted and _ours(existing):
                existing.unlink()
                result.removed.append(existing)
    return result


def out_of_sync(project: Project, planned: list[Planned]) -> list[str]:
    """Differences between the approved promises and the files in tests/promiseline/."""
    issues: list[str] = []
    wanted = {item.path: item for item in planned if item.active and item.sql is not None}
    for path, item in wanted.items():
        if not path.is_file():
            issues.append(f"missing: {project.rel(path)} (promise {item.promise_id}, check {item.check_index})")
        elif path.read_text(encoding="utf-8") != item.sql:
            issues.append(f"out of date or edited by hand: {project.rel(path)}")
    folder = project.generated_dir
    if folder.is_dir():
        for existing in sorted(folder.glob("*.sql")):
            if existing not in wanted and _ours(existing):
                issues.append(f"no approved promise behind it: {project.rel(existing)}")
    return issues
