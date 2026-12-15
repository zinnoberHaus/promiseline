"""What Promiseline tells people and AI agents about a step or a promise.

Shared by the command line (`promiseline context`), the MCP server and the report,
so a person and an agent always read the same thing.
"""

from __future__ import annotations

import datetime as dt
from typing import Any

from promiseline import approval as ap
from promiseline import promise as pm
from promiseline.graph import Graph, UnknownStep
from promiseline.history import History
from promiseline.project import Project, find_project, load_manifest, load_run_results, load_sources
from promiseline.status import Evaluation, Snapshot, build_snapshot

STATUS_WORDS = {
    "kept": "KEPT",
    "broken": "BROKEN",
    "late": "LATE",
    "unchecked": "UNCHECKED",
    "draft": "DRAFT (not approved: don't rely on it)",
    "unapproved": "NOT APPROVED BY A PERSON (don't rely on it)",
    "retired": "RETIRED",
    "invalid": "CAN'T BE CHECKED",
}


def open_snapshot(
    project_dir: str | None = None,
    target_path: str | None = None,
    persist_history: bool = True,
    github: bool = False,
    parse_if_missing: bool = True,
    now: dt.datetime | None = None,
) -> Snapshot:
    project: Project = find_project(project_dir, target_path)
    graph = Graph(load_manifest(project, parse_if_missing=parse_if_missing))
    promises = pm.load_all(project.promises_dir)
    history = History(project, persist=persist_history)
    history.ingest(load_run_results(project))
    return build_snapshot(project, graph, promises, history, sources=load_sources(project), github=github, now=now)


def approval_line(ev: Evaluation) -> str:
    appr = ev.promise.approved or {}
    if ev.verdict.counts:
        how = (
            f"confirmed by their Git commit {ev.verdict.commit[:7]}"
            if ev.verdict.via == "commit" and ev.verdict.commit
            else "confirmed by their pull request review"
        )
        return f"Approved by {appr.get('by')} on {appr.get('on')} ({how})."
    if ev.promise.status == "approved":
        return f"The file says approved, but it doesn't count: {ev.verdict.reason}"
    return "Not approved yet."


def line_text(ev: Evaluation) -> str:
    parts = []
    for s in ev.line:
        mark = {"broken": " [BROKEN HERE]", "unchecked": " [nobody checks this step]", "not_run": " [check hasn't run]"}.get(s.state, "")
        parts.append(s.name + mark)
    return " -> ".join(parts)


def promise_dict(ev: Evaluation, graph: Graph) -> dict[str, Any]:
    p = ev.promise
    return {
        "id": p.id,
        "promise": p.sentence,
        "status": ev.status,
        "headline": ev.headline,
        "detail": ev.detail,
        "owner": p.owner,
        "because": p.because,
        "approved": p.approved,
        "approval_counts": ev.verdict.counts,
        "approval": ev.verdict.to_dict(),
        "starts_at": p.starts_at,
        "ends_at": p.ends_at,
        "deadline": p.deadline,
        "line": [{"step": s.name, "kind": s.kind, "role": s.role, "state": s.state, "checks": s.checks} for s in ev.line],
        "side_steps": [{"step": s.name, "kind": s.kind, "state": s.state, "checks": s.checks} for s in ev.side],
        "broken_at": graph.steps[ev.broken_at].name if ev.broken_at else None,
        "unchecked_steps": [graph.steps[u].name for u in ev.unchecked],
        "checks": [
            {
                "index": cs.check.index,
                "at": cs.check.at,
                "say": cs.check.say,
                "check": cs.check.type,
                "test": cs.test_name,
                "params": cs.check.params,
                "state": cs.state,
                "failures": cs.failures,
                "last_ran": cs.last_ran,
                "reused": cs.reused,
                "note": cs.note,
            }
            for cs in ev.checks
        ],
        "for_ai": p.for_ai,
        "if_broken": {"level": p.level, "tell": p.tell},
        "file": p.path.name,
        "drafted_by": p.drafted_by,
        "problems": ev.problems or p.problems,
    }


def evaluations_touching(snap: Snapshot, uid: str) -> list[tuple[Evaluation, str]]:
    """Promises whose line passes through a step, and the step's role on each."""
    out = []
    for ev in snap.evaluations:
        for s in ev.line + ev.side:
            if s.uid == uid:
                out.append((ev, s.role))
                break
    return out


def context_markdown(snap: Snapshot, ref: str) -> str:
    """The approved promises that touch a table, as text an agent (or a person) can read."""
    graph = snap.graph
    try:
        uid = graph.resolve(ref)
    except UnknownStep as exc:
        return f"Promiseline: {exc}"
    step = graph.steps[uid]
    touching = evaluations_touching(snap, uid)
    upstream_of = [
        ev for ev in snap.evaluations
        if ev.line and uid not in ev.step_uids() and ev.line[0].uid in graph.downstream(uid)
    ]
    approved = [(ev, role) for ev, role in touching if ev.counted]
    unapproved = [(ev, role) for ev, role in touching if not ev.counted and ev.status != "retired"]
    run = snap.run or {}
    lines = [
        f"# Promiseline context for `{step.name}`",
        "",
        f"dbt project `{snap.project.name}`. Latest dbt run seen: {run.get('generated_at') or 'none yet'}.",
        "",
    ]
    if not approved:
        lines.append(f"No approved promise passes through `{step.name}`.")
    else:
        lines.append(f"Approved promises that pass through `{step.name}` (follow their rules for AI):")
        lines.append("")
        for i, (ev, role) in enumerate(approved, start=1):
            p = ev.promise
            where = {"start": "where its data comes in", "end": "the table or dashboard people rely on", "step": "a step on its path"}[role]
            lines.append(f'{i}. "{p.sentence}" ({p.id}) is {STATUS_WORDS[ev.status]}: {ev.headline}.')
            if ev.status != "kept":
                lines.append(f"   {ev.detail}")
            lines.append(f"   `{step.name}` is {where}.")
            lines.append(f"   Owner: {p.owner}. {approval_line(ev)}")
            if p.because:
                lines.append(f"   Because: {p.because}")
            lines.append(f"   Line: {line_text(ev)}")
            checks_here = [cs for cs in ev.checks if cs.step_uid == uid]
            for cs in checks_here:
                lines.append(f"   Check here: {cs.check.say} ({cs.state})")
            if p.for_ai:
                lines.append("   Rules for AI:")
                lines += [f"   - {rule}" for rule in p.for_ai]
            lines.append("")
    if upstream_of:
        lines.append(f"Changing `{step.name}` also feeds these promises: " + "; ".join(
            f'"{ev.promise.sentence}" ({ev.status})' for ev in upstream_of) + ".")
        lines.append("")
    if unapproved:
        lines.append("Drafts and unapproved promises here (not approved by their owner; don't rely on them):")
        for ev, _ in unapproved:
            lines.append(f'- "{ev.promise.sentence}" ({ev.promise.id}): {ev.headline}.')
        lines.append("")
    lines.append(
        "Rules: never mark a promise approved or write an `approved:` block; only its owner can. "
        "You may draft a new promise with `status: draft`."
    )
    return "\n".join(lines).rstrip() + "\n"


def impact(snap: Snapshot, ref: str) -> dict[str, Any]:
    graph = snap.graph
    uid = graph.resolve(ref)
    down = graph.downstream(uid)
    # A change reaches a promise when the step is on its line or feeds anything on it.
    touched = [ev for ev in snap.evaluations if uid in (ids := set(ev.step_uids())) or ids & down]
    return {
        "step": graph.steps[uid].name,
        "downstream": sorted((graph.steps[d].name for d in down), key=str.lower),
        "dashboards": sorted(graph.steps[d].name for d in down if graph.steps[d].kind == "exposure"),
        "promises": [
            {"id": ev.promise.id, "promise": ev.promise.sentence, "status": ev.status, "owner": ev.promise.owner}
            for ev in touched
        ],
    }


def owners(snap: Snapshot, ref: str) -> dict[str, Any]:
    graph = snap.graph
    uid = graph.resolve(ref)
    return {
        "step": graph.steps[uid].name,
        "promise_owners": [
            {"owner": ev.promise.owner, "promise": ev.promise.sentence, "id": ev.promise.id, "status": ev.status}
            for ev, _ in evaluations_touching(snap, uid)
            if ev.promise.owner
        ],
        "recorded_in_dbt": graph.owners_of(uid),
    }


def is_ai_safe_to_quote(ev: Evaluation) -> bool:
    return ev.status == "kept"


__all__ = [
    "open_snapshot",
    "context_markdown",
    "promise_dict",
    "impact",
    "owners",
    "approval_line",
    "line_text",
    "ap",
    "History",
]
