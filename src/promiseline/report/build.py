"""Builds the report's data and writes one self-contained HTML file."""

from __future__ import annotations

import datetime as dt
import json
from importlib import resources
from pathlib import Path
from typing import Any

from promiseline import __version__
from promiseline import context as cx
from promiseline.status import Evaluation, Snapshot, summary

PLACEHOLDER = "/*__PROMISELINE_DATA__*/null"


def _step_row(snap: Snapshot, uid: str, promise_ids: list[str], checked_by: list[str], unchecked_on: list[str]) -> dict[str, Any]:
    g = snap.graph
    s = g.steps[uid]
    return {
        "uid": uid,
        "name": s.name,
        "kind": s.kind,
        "path": s.path,
        "folder": "/".join(s.path.split("/")[:-1]) if s.path else "",
        "depth": g.depth.get(uid, 0),
        "description": (s.description or "")[:400],
        "owners": g.owners_of(uid),
        "tests": len(g.tests_on.get(uid, [])),
        "parents": g.parents.get(uid, []),
        "children": g.children.get(uid, []),
        "promises": promise_ids,
        "checked_by": checked_by,
        "unchecked_on": unchecked_on,
        "queryable": s.queryable,
        "label": s.label,
        "url": s.url,
    }


def _evaluation(snap: Snapshot, ev: Evaluation) -> dict[str, Any]:
    g = snap.graph
    d = cx.promise_dict(ev, g)
    planned = {(p.promise_id, p.check_index): p for p in snap.planned}
    for c, cs in zip(d["checks"], ev.checks, strict=False):
        item = planned.get((ev.promise.id, cs.check.index))
        c["sql"] = cs.sql
        c["sql_path"] = snap.project.rel(item.path) if item else None
        c["step_uid"] = cs.step_uid
        c["test_uid"] = cs.test_uid
        c["message"] = cs.message
        c["kind"] = "generated" if cs.check.type else "existing dbt test"
    d["line"] = [
        {"uid": s.uid, "name": s.name, "kind": s.kind, "role": s.role, "state": s.state, "checks": s.checks, "note": s.note}
        for s in ev.line
    ]
    d["side_steps"] = [
        {"uid": s.uid, "name": s.name, "kind": s.kind, "role": s.role, "state": s.state, "checks": s.checks, "note": s.note}
        for s in ev.side
    ]
    d["broken_uid"] = ev.broken_at
    d["approval_text"] = cx.approval_line(ev)
    d["late"] = ev.late
    d["last_ran"] = ev.last_ran
    d["yaml"] = ev.promise.text
    d["path"] = snap.project.rel(ev.promise.path)
    d["gaps"] = ev.promise.gaps
    d["context_for_ai"] = cx.context_markdown(snap, ev.promise.ends_at) if ev.line else ""
    return d


def build_data(snap: Snapshot) -> dict[str, Any]:
    g = snap.graph
    s = summary(snap)
    on_line: dict[str, list[str]] = {}
    checked: dict[str, list[str]] = {}
    for ev in snap.evaluations:
        if ev.status == "retired":
            continue
        for st in ev.line + ev.side:
            on_line.setdefault(st.uid, []).append(ev.promise.id)
            if st.checks:
                checked.setdefault(st.uid, []).append(ev.promise.id)
    steps = [
        _step_row(snap, uid, on_line.get(uid, []), checked.get(uid, []), s["unchecked_steps"].get(uid, []))
        for uid in sorted(g.steps, key=lambda u: (g.depth.get(u, 0), g.steps[u].name.lower()))
    ]
    counted = [e for e in snap.evaluations if e.counted]
    run = snap.run or {}
    caught = s["caught"]
    ours = {cs.test_uid for e in snap.evaluations for cs in e.checks if cs.test_uid and cs.check.type}
    other = [r for r in run.get("results") or [] if str(r.get("u", "")).startswith("test.") and r.get("u") not in ours
             and not str(r.get("u", "")).split(".")[-1].startswith("promise_")]
    other_tests = {
        "total": len(other),
        "passed": sum(1 for r in other if r.get("s") == "pass"),
        "failed": sum(1 for r in other if r.get("s") in ("fail", "error")),
    } if other else None
    return {
        "version": __version__,
        "generated_at": snap.now.isoformat(),
        "project": {
            "name": snap.project.name,
            "dbt_version": g.dbt_version,
            "models": sum(1 for x in g.steps.values() if x.kind == "model"),
            "steps": len(g.steps),
            "tests": len(g.tests),
        },
        "run": {
            "generated_at": run.get("generated_at"),
            "invocation_id": run.get("invocation_id"),
            "results": len(run.get("results") or []),
            "runs_seen": s["runs_seen"],
            "first_run": s["first_run"],
            "other_tests": other_tests,
        },
        "summary": {
            "kept": s["kept"],
            "counted": s["counted"],
            "drafts": s["drafts"],
            "unapproved": s["unapproved"],
            "by_status": {k: [e.promise.id for e in counted if e.status == k] for k in ("kept", "broken", "late", "unchecked")},
            "not_counted": [
                {"id": e.promise.id, "status": e.status, "headline": e.headline}
                for e in snap.evaluations if not e.counted
            ],
            "unchecked_steps": [
                {"uid": uid, "name": g.steps[uid].name, "promises": pids} for uid, pids in s["unchecked_steps"].items()
            ],
            "caught": caught,
        },
        "promises": [_evaluation(snap, ev) for ev in snap.evaluations],
        "steps": steps,
    }


def render(data: dict[str, Any]) -> str:
    template = resources.files("promiseline.report").joinpath("template.html").read_text(encoding="utf-8")
    blob = json.dumps(data, ensure_ascii=False, default=str, separators=(",", ":"))
    blob = blob.replace("</", "<\\/").replace("<!--", "<\\!--")
    return template.replace(PLACEHOLDER, blob)


def write(snap: Snapshot, path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(render(build_data(snap)), encoding="utf-8")
    return path


def generated_at_text(now: dt.datetime) -> str:
    return now.astimezone().strftime("%Y-%m-%d %H:%M %Z")
