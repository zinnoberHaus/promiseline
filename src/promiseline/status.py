"""After a dbt run: is each promise Kept, Broken, Late or Unchecked?

| Status    | Meaning                                                              |
|-----------|----------------------------------------------------------------------|
| Kept      | Every check passed (with when each one last actually ran).           |
| Broken    | A check failed. Names the first step that failed.                    |
| Late      | The data didn't arrive by the promised time.                         |
| Unchecked | At least one step after the start has no check (or hasn't run yet).  |

Only approved promises whose approval counts get one of these. Drafts are shown as
drafts; a file that says "approved" without a person's approval is shown as not
approved, never as kept.
"""

from __future__ import annotations

import datetime as dt
import re
from dataclasses import dataclass, field
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from promiseline import approval as ap
from promiseline import generate as gen
from promiseline.graph import Graph, UnknownStep
from promiseline.history import History, Result
from promiseline.project import Project
from promiseline.promise import DEADLINE_PATTERN, Check, Promise

COUNTED = ("kept", "broken", "late", "unchecked")


@dataclass
class CheckState:
    check: Check
    step_uid: str | None
    test_name: str | None
    test_uid: str | None
    sql: str | None
    sql_path: str | None
    state: str  # pass | fail | warn | error | not_run | not_in_project | stale | cant_check
    failures: int | None = None
    message: str | None = None
    last_ran: str | None = None
    reused: bool = False
    note: str | None = None

    @property
    def problem(self) -> bool:
        return self.state in ("fail", "error") or (self.state == "warn" and (self.failures or 0) > 0)


@dataclass
class StepState:
    uid: str
    name: str
    kind: str
    role: str  # start | step | end
    checks: list[int] = field(default_factory=list)
    state: str = "ok"  # ok | broken | unchecked | after_break | not_run | uncheckable
    note: str | None = None


@dataclass
class Evaluation:
    promise: Promise
    verdict: ap.Verdict
    status: str  # kept | broken | late | unchecked | draft | unapproved | retired | invalid
    headline: str
    detail: str
    line: list[StepState] = field(default_factory=list)
    side: list[StepState] = field(default_factory=list)
    checks: list[CheckState] = field(default_factory=list)
    broken_at: str | None = None
    unchecked: list[str] = field(default_factory=list)
    late: dict[str, Any] | None = None
    problems: list[str] = field(default_factory=list)
    last_ran: str | None = None

    @property
    def counted(self) -> bool:
        return self.status in COUNTED

    def step_uids(self) -> list[str]:
        return [s.uid for s in self.line] + [s.uid for s in self.side]


@dataclass
class Snapshot:
    """Everything Promiseline knows about the project right now."""

    project: Project
    graph: Graph
    history: History
    evaluations: list[Evaluation]
    planned: list[gen.Planned]
    now: dt.datetime
    run: dict[str, Any] | None

    def by_id(self, pid: str) -> Evaluation | None:
        for e in self.evaluations:
            if e.promise.id == pid:
                return e
        return None


def parse_time(value: str | None) -> dt.datetime | None:
    if not value:
        return None
    text = value.strip().replace("Z", "+00:00")
    try:
        parsed = dt.datetime.fromisoformat(text)
    except ValueError:
        m = re.match(r"^(\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2})(\.\d+)?(.*)$", text)
        if not m:
            return None
        try:
            parsed = dt.datetime.fromisoformat(m.group(1) + (m.group(2) or "")[:7] + m.group(3))
        except ValueError:
            return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=dt.timezone.utc)
    return parsed


def _fmt(when: dt.datetime | None, zone: ZoneInfo | None = None) -> str:
    if when is None:
        return "never"
    local = when.astimezone(zone) if zone else when.astimezone()
    return f"{local:%b} {local.day}, {local:%H:%M}"


def _deadline(text: str) -> tuple[int, int, ZoneInfo] | None:
    m = DEADLINE_PATTERN.match(text)
    if not m:
        return None
    try:
        return int(m.group(1)), int(m.group(2)), ZoneInfo(m.group(3))
    except ZoneInfoNotFoundError:
        return None


def lateness(promise: Promise, graph: Graph, history: History, end_uid: str, now: dt.datetime) -> dict[str, Any] | None:
    """Did a successful build of the promise's end finish between midnight and the deadline?"""
    if not promise.deadline:
        return None
    parsed = _deadline(promise.deadline)
    if not parsed:
        return {"late": None, "text": f"Can't read the deadline '{promise.deadline}'."}
    hh, mm, zone = parsed
    local_now = now.astimezone(zone)
    due = local_now.replace(hour=hh, minute=mm, second=0, microsecond=0)
    if local_now < due:
        due -= dt.timedelta(days=1)
    window_start = due.replace(hour=0, minute=0)
    end = graph.steps[end_uid]
    targets = graph.parents.get(end_uid, []) if end.kind == "exposure" else [end_uid]
    names = ", ".join(graph.steps[t].name for t in targets) or end.name
    per_target: list[list[dt.datetime]] = []
    for t in targets:
        builds = [b for b in (parse_time(x) for x in history.successful_builds(t)) if b]
        per_target.append(builds)
    if not per_target or not any(per_target):
        return {"late": None, "text": f"No dbt run has built {names} on this machine yet, so lateness isn't known."}
    due_text = f"{hh:02d}:{mm:02d} {zone.key}"
    for builds in per_target:
        if not any(window_start < b <= due for b in builds):
            after = sorted(b for b in builds if b > due)
            if after:
                return {
                    "late": True,
                    "text": f"{names} arrived at {_fmt(after[0], zone)}, after the {due_text} deadline.",
                    "due": due.isoformat(),
                }
            last = max(builds) if builds else None
            return {
                "late": True,
                "text": f"{names} hasn't been rebuilt since {_fmt(last, zone)}; it was due by {due_text}.",
                "due": due.isoformat(),
            }
    return {"late": False, "text": f"{names} arrived before {due_text}.", "due": due.isoformat()}


def _source_freshness(graph: Graph, sources: dict[str, Any] | None, uids: list[str]) -> str | None:
    """dbt's own source freshness results, for sources on the line."""
    if not sources:
        return None
    for r in sources.get("results") or []:
        uid = r.get("unique_id")
        if uid in uids and str(r.get("status")).lower() in ("warn", "error"):
            step = graph.steps.get(uid)
            name = step.name if step else uid
            return f"dbt's source freshness check says {name} is late (newest row loaded {r.get('max_loaded_at') or 'unknown'})."
    return None


def _check_state(
    graph: Graph, history: History, check: Check, planned: gen.Planned | None, promise: Promise
) -> CheckState:
    try:
        step_uid = graph.resolve(check.at)
    except UnknownStep:
        step_uid = None
    if check.type:
        name = planned.name if planned else None
        sql = planned.sql if planned else None
        sql_path = None
        if planned and planned.error:
            return CheckState(check, step_uid, name, None, None, None, "cant_check", note=planned.error)
    else:
        name = check.test
        sql = None
        sql_path = None
    test = graph.test_by_name(name) if name else None
    if planned:
        sql_path = planned.path.as_posix()
    if test is None:
        if check.type:
            note = "This check's dbt test isn't in the project yet. Run `promiseline generate`, then dbt."
        else:
            note = f"There's no dbt test called {name} in this project."
        return CheckState(check, step_uid, name, None, sql, sql_path, "not_in_project", note=note)
    if check.type:
        stamped = (test.meta.get("promiseline") or {}).get("fingerprint")
        if stamped and stamped != promise.fingerprint():
            return CheckState(
                check, step_uid, name, test.uid, sql, sql_path, "stale",
                note="The promise changed since its dbt tests were written. Run `promiseline generate`, then dbt.",
            )
    latest: Result | None = history.latest(test.uid)
    executed: Result | None = history.last_executed(test.uid)
    if latest is None or executed is None:
        state = CheckState(check, step_uid, name, test.uid, sql, sql_path, "not_run", note="Hasn't run yet.")
        if latest is not None and latest.status == "skipped":
            state.note = "dbt skipped it in the latest run."
        return state
    status = executed.status if executed.status != "success" else "pass"
    cs = CheckState(
        check,
        step_uid,
        name,
        test.uid,
        sql,
        sql_path,
        status,
        failures=executed.failures,
        message=executed.message,
        last_ran=executed.completed_at or executed.run_at,
        reused=not latest.executed,
    )
    if latest.status == "skipped":
        cs.state = "not_run"
        cs.note = "dbt skipped it in the latest run, so it wasn't checked."
    elif cs.reused:
        cs.note = f"The latest run reused an earlier result; it last actually ran at {cs.last_ran}."
    return cs


def evaluate(
    project: Project,
    graph: Graph,
    promises: list[Promise],
    history: History,
    verdicts: dict[str, ap.Verdict],
    sources: dict[str, Any] | None = None,
    now: dt.datetime | None = None,
) -> Snapshot:
    now = now or dt.datetime.now(dt.timezone.utc)
    planned = gen.plan(project, graph, promises, verdicts)
    planned_by = {(p.promise_id, p.check_index): p for p in planned}
    evaluations = [
        _evaluate_one(project, graph, history, p, verdicts.get(p.id) or ap.Verdict(False, ""), planned_by, sources, now)
        for p in promises
    ]
    order = {"broken": 0, "late": 1, "unchecked": 2, "kept": 3, "unapproved": 4, "draft": 5, "invalid": 6, "retired": 7}
    evaluations.sort(key=lambda e: (order.get(e.status, 9), e.promise.id))
    return Snapshot(project, graph, history, evaluations, planned, now, history.latest_run)


def _evaluate_one(
    project: Project,
    graph: Graph,
    history: History,
    p: Promise,
    verdict: ap.Verdict,
    planned_by: dict[tuple[str, int], gen.Planned],
    sources: dict[str, Any] | None,
    now: dt.datetime,
) -> Evaluation:
    ev = Evaluation(promise=p, verdict=verdict, status="draft", headline="", detail="")
    if p.problems:
        ev.status = "invalid"
        ev.headline = "Can't be read"
        ev.detail = " ".join(p.problems)
        ev.problems = list(p.problems)
        return ev

    # the line
    try:
        start = graph.resolve(p.starts_at)
        end = graph.resolve(p.ends_at)
        main, side = graph.line(start, end)
    except (UnknownStep, ValueError) as exc:
        ev.status = "invalid" if p.status == "approved" else ev.status
        ev.problems.append(str(exc))
        main, side = [], []
        start = end = None

    at_uids: dict[str, list[int]] = {}
    for c in p.checks:
        try:
            at_uids.setdefault(graph.resolve(c.at), []).append(c.index)
        except UnknownStep as exc:
            ev.problems.append(f"Check {c.index}: {exc}")
    on_line = set(main) | set(side)
    for uid, idxs in at_uids.items():
        if main and uid not in on_line:
            ev.problems.append(
                f"Check {', '.join(map(str, idxs))} is at {graph.steps[uid].name}, which isn't on this promise's line."
            )

    def step_state(uid: str, role: str) -> StepState:
        s = graph.steps[uid]
        return StepState(uid=uid, name=s.name, kind=s.kind, role=role, checks=at_uids.get(uid, []))

    ev.line = [step_state(uid, "start" if i == 0 else ("end" if i == len(main) - 1 else "step")) for i, uid in enumerate(main)]
    ev.side = [step_state(uid, "step") for uid in side]

    ev.checks = [_check_state(graph, history, c, planned_by.get((p.id, c.index)), p) for c in p.checks]
    executed = [c.last_ran for c in ev.checks if c.last_ran]
    ev.last_ran = max(executed) if executed else None

    # statuses that don't depend on results
    if p.status == "retired":
        ev.status, ev.headline, ev.detail = "retired", "Retired", "No longer checked."
        return ev
    if p.status == "draft":
        ev.status = "draft"
        ev.headline = "Draft, waiting for its owner" if p.owner else "Draft, needs an owner"
        who = p.owner or "its owner"
        ev.detail = f"Nothing here counts until {who} approves it."
        if p.drafted_by:
            ev.detail = f"Drafted by {p.drafted_by}. " + ev.detail
        _mark_steps(ev, graph, results_matter=False)
        return ev
    if not verdict.counts:
        ev.status = "unapproved"
        ev.headline = "Not approved by a person yet"
        ev.detail = verdict.reason
        _mark_steps(ev, graph, results_matter=False)
        return ev
    if ev.problems or not main:
        ev.status = "invalid"
        ev.headline = "Can't be checked"
        ev.detail = " ".join(ev.problems) or "This promise's steps aren't in the project."
        return ev

    _mark_steps(ev, graph, results_matter=True)

    # broken: a failed check, or a step on the line that didn't build
    position = {uid: i for i, uid in enumerate(main)}
    position.update({uid: len(main) + graph.order_key(uid) for uid in side})
    failures: list[tuple[int, str, str]] = []
    for cs in ev.checks:
        if cs.problem and cs.step_uid:
            what = cs.check.say or f"check {cs.check.index}"
            if cs.state == "error":
                why = f"The check couldn't run: {cs.message or 'dbt reported an error'}."
            else:
                n = cs.failures
                why = f"This check failed ({n} {'row' if n == 1 else 'rows'} returned)." if n else "This check failed."
            failures.append((position.get(cs.step_uid, 10**6), cs.step_uid, f"{what} {why}"))
    for uid in main + side:
        step = graph.steps[uid]
        if step.kind in ("model", "seed", "snapshot"):
            latest = history.latest(uid)
            if latest and latest.status == "error":
                failures.append((position.get(uid, 10**6), uid, f"{step.name} didn't build in the latest dbt run."))
    if failures:
        failures.sort()
        pos, uid, text = failures[0]
        ev.status = "broken"
        ev.broken_at = uid
        ev.headline = f"Broken at {graph.steps[uid].name}"
        ev.detail = text
        _mark_break(ev, uid)
        return ev

    # late
    late = lateness(p, graph, history, end, now) if end else None
    fresh = _source_freshness(graph, sources, main + side)
    if fresh:
        late = {"late": True, "text": fresh}
    ev.late = late
    if late and late.get("late"):
        ev.status = "late"
        ev.headline = "Late"
        ev.detail = late["text"]
        return ev

    # unchecked
    not_run = [cs for cs in ev.checks if cs.state in ("not_run", "not_in_project", "stale", "cant_check")]
    if ev.unchecked or not_run:
        ev.status = "unchecked"
        if ev.unchecked:
            names = [graph.steps[u].name for u in ev.unchecked]
            ev.headline = "Unchecked: " + (
                f"nobody checks {names[0]}" if len(names) == 1 else f"{len(names)} steps nobody checks"
            )
            ev.detail = (
                f"Every check that ran passed, but nothing checks {', '.join(names)}. "
                "Add a check there, or the promise can break there unseen."
            )
        else:
            ev.headline = "Unchecked: a check hasn't run"
            ev.detail = " ".join(dict.fromkeys(cs.note or "" for cs in not_run)).strip()
        return ev

    ev.status = "kept"
    ev.headline = "Kept"
    n = len(ev.checks)
    ev.detail = f"All {n} check{'s' if n != 1 else ''} passed."
    return ev


def _mark_steps(ev: Evaluation, graph: Graph, results_matter: bool) -> None:
    """Mark each step on the line as checked or not (dashed when nobody checks it)."""
    by_index = {cs.check.index: cs for cs in ev.checks}
    for step in ev.line + ev.side:
        s = graph.steps[step.uid]
        if step.role == "start":
            step.state = "ok"
            continue
        if not s.queryable:
            step.state = "uncheckable"
            step.note = (
                "The number people see. Checks go on the table it reads."
                if s.kind == "exposure"
                else "An ephemeral model: dbt tests can't select from it, so the next step's checks cover it."
            )
            continue
        if not step.checks:
            step.state = "unchecked"
            step.note = "Nobody checks this step."
            ev.unchecked.append(step.uid)
            continue
        if results_matter and all(by_index[i].state in ("not_run", "not_in_project", "stale", "cant_check") for i in step.checks if i in by_index):
            step.state = "not_run"
            step.note = "Its check hasn't run yet."
        else:
            step.state = "ok"


def _mark_break(ev: Evaluation, uid: str) -> None:
    broken_seen = False
    for step in ev.line:
        if step.uid == uid:
            step.state = "broken"
            broken_seen = True
        elif broken_seen:
            step.state = "after_break"
    for step in ev.side:
        if step.uid == uid:
            step.state = "broken"


def build_snapshot(project: Project, graph: Graph, promises: list[Promise], history: History,
                   sources: dict[str, Any] | None = None, github: bool = False,
                   now: dt.datetime | None = None) -> Snapshot:
    verdicts = {p.id: ap.verify(project, p, github=github) for p in promises if p.status == "approved"}
    return evaluate(project, graph, promises, history, verdicts, sources=sources, now=now)


def summary(snap: Snapshot) -> dict[str, Any]:
    counted = [e for e in snap.evaluations if e.counted]
    kept = [e for e in counted if e.status == "kept"]
    unchecked_steps: dict[str, list[str]] = {}
    for e in counted:
        for uid in e.unchecked:
            unchecked_steps.setdefault(uid, []).append(e.promise.id)
    caught: list[dict[str, Any]] = []
    for e in counted:
        test_uids = {cs.test_uid for cs in e.checks if cs.test_uid}
        for run in snap.history.runs:
            hit = [r for r in run.get("results") or [] if r.get("u") in test_uids and (
                r.get("s") in ("fail", "error") or (r.get("s") == "warn" and (r.get("f") or 0) > 0))]
            if hit:
                caught.append({"promise": e.promise.id, "run": run.get("generated_at"), "checks": len(hit)})
    return {
        "counted": len(counted),
        "kept": len(kept),
        "drafts": len([e for e in snap.evaluations if e.status == "draft"]),
        "unapproved": len([e for e in snap.evaluations if e.status == "unapproved"]),
        "unchecked_steps": unchecked_steps,
        "caught": caught,
        "runs_seen": len(snap.history.runs),
        "first_run": snap.history.runs[0].get("generated_at") if snap.history.runs else None,
    }
