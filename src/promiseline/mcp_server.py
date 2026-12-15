"""An MCP server (stdio) that gives AI agents the promises people approved.

Install with `pip install "promiseline[mcp]"`, then register it with your agent, e.g.
`claude mcp add promiseline -- promiseline mcp --project-dir /path/to/dbt/project`.

Every call reads the project's files again, so answers follow the latest dbt run.
Agents can draft promises; nothing here can approve one.
"""

from __future__ import annotations

import re
from typing import Any

from promiseline import context as cx
from promiseline import promise as pm
from promiseline.graph import Graph, UnknownStep
from promiseline.project import find_project, load_manifest

INSTRUCTIONS = (
    "Promiseline holds the data promises people approved for this dbt project. Before you change a model or answer "
    "a question from a table, call promises_for(table) and follow the for_ai rules of approved promises. Tell the "
    "person when a promise is broken, late or unchecked. You may draft a promise with draft_promise; you can never "
    "approve one: only its owner can."
)


def _snap(project_dir: str | None, target_path: str | None):
    return cx.open_snapshot(project_dir, target_path, persist_history=False, parse_if_missing=False)


def promises_for(project_dir: str | None, target_path: str | None, table: str) -> str:
    return cx.context_markdown(_snap(project_dir, target_path), table)


def list_promises(project_dir: str | None, target_path: str | None) -> list[dict[str, Any]]:
    snap = _snap(project_dir, target_path)
    return [
        {
            "id": ev.promise.id,
            "promise": ev.promise.sentence,
            "status": ev.status,
            "headline": ev.headline,
            "owner": ev.promise.owner,
            "approved_by_a_person": ev.verdict.counts,
            "starts_at": ev.promise.starts_at,
            "ends_at": ev.promise.ends_at,
        }
        for ev in snap.evaluations
    ]


def get_promise(project_dir: str | None, target_path: str | None, promise_id: str) -> dict[str, Any]:
    snap = _snap(project_dir, target_path)
    ev = snap.by_id(promise_id)
    if not ev:
        return {"error": f"No promise with id '{promise_id}'.", "ids": [e.promise.id for e in snap.evaluations]}
    return cx.promise_dict(ev, snap.graph)


def what_breaks_if_changed(project_dir: str | None, target_path: str | None, step: str) -> dict[str, Any]:
    snap = _snap(project_dir, target_path)
    try:
        return cx.impact(snap, step)
    except UnknownStep as exc:
        return {"error": str(exc)}


def who_owns(project_dir: str | None, target_path: str | None, step: str) -> dict[str, Any]:
    snap = _snap(project_dir, target_path)
    try:
        return cx.owners(snap, step)
    except UnknownStep as exc:
        return {"error": str(exc)}


def draft_promise(
    project_dir: str | None,
    target_path: str | None,
    promise: str,
    promise_id: str,
    starts_at: str,
    ends_at: str,
    checks: list[dict[str, Any]],
    owner: str = "",
    for_ai: list[str] | None = None,
    drafted_by: str = "an AI agent",
    drafted_from: str = "",
) -> dict[str, Any]:
    """Write promises/<id>.yml as a draft. Never approves, never overwrites a promise that isn't a draft."""
    project = find_project(project_dir, target_path)
    if not re.match(pm.ID_PATTERN.pattern, promise_id or ""):
        return {"error": "promise_id should use lowercase letters, digits and underscores, starting with a letter."}
    path = project.promises_dir / f"{promise_id}.yml"
    if path.exists():
        current = pm.load_file(path)
        if current.status != "draft":
            return {"error": f"promises/{promise_id}.yml is {current.status}; only its owner can change it. Propose the change instead."}
    for c in checks or []:
        if not isinstance(c, dict):
            return {"error": "Each check should be an object with at, say and check (or test)."}
        if str(c.get("check", "")).strip() and c.get("test"):
            return {"error": "A check uses either `check` or `test`, not both."}
        for banned in ("status", "approved"):
            c.pop(banned, None)
    graph = Graph(load_manifest(project, parse_if_missing=False))
    for ref in [starts_at, ends_at]:
        try:
            graph.resolve(ref)
        except UnknownStep as exc:
            return {"error": str(exc)}
    data = {
        "promise": promise.strip(),
        "id": promise_id,
        "status": "draft",
        "owner": owner.strip(),
        "because": "",
        "drafted_by": drafted_by.strip() or "an AI agent",
        "starts_at": starts_at,
        "ends_at": ends_at,
        "checks": checks,
        "for_ai": for_ai or [],
    }
    header = [
        f"Drafted by {data['drafted_by']} through Promiseline's MCP server" + (f", from {drafted_from}" if drafted_from else "") + ".",
        "Nothing here counts until its owner approves it: the owner edits it, writes `because`,",
        f"then runs: promiseline approve {promise_id}",
    ]
    text = pm.render_draft(data, header=header)
    parsed = pm.parse(text, path)
    if parsed.problems:
        return {"error": "The draft isn't valid yet.", "problems": parsed.problems}
    project.promises_dir.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return {"written": project.rel(path), "status": "draft", "gaps": parsed.gaps,
            "next": f"Ask {owner or 'the owner'} to review it and run `promiseline approve {promise_id}`."}


def run(project_dir: str | None, target_path: str | None) -> int:
    try:
        from mcp.server.mcpserver import MCPServer as Server  # mcp 2.x
    except ImportError:
        try:
            from mcp.server.fastmcp import FastMCP as Server  # mcp 1.x
        except ImportError:
            import sys

            print('The MCP server needs the `mcp` package: pip install "promiseline[mcp]"', file=sys.stderr)
            return 2

    server = Server("promiseline", instructions=INSTRUCTIONS)

    @server.tool(name="promises_for")
    def _promises_for(table: str) -> str:
        """The approved promises whose data passes through a table (or step), with status, owner, reason and the
        for_ai rules to follow. Call this before you change a model or answer a question from a table."""
        return promises_for(project_dir, target_path, table)

    @server.tool(name="list_promises")
    def _list_promises() -> list[dict[str, Any]]:
        """Every promise in the project with its status (kept, broken, late, unchecked, draft, unapproved)."""
        return list_promises(project_dir, target_path)

    @server.tool(name="get_promise")
    def _get_promise(promise_id: str) -> dict[str, Any]:
        """One promise in full: sentence, owner, why, approval, its line of steps, each check and its last result."""
        return get_promise(project_dir, target_path, promise_id)

    @server.tool(name="what_breaks_if_changed")
    def _what_breaks(step: str) -> dict[str, Any]:
        """Steps, dashboards and promises downstream of a step: what a change to it can break."""
        return what_breaks_if_changed(project_dir, target_path, step)

    @server.tool(name="who_owns")
    def _who_owns(step: str) -> dict[str, Any]:
        """Who decides about a step: owners of the promises through it, and owners recorded in dbt."""
        return who_owns(project_dir, target_path, step)

    @server.tool(name="draft_promise")
    def _draft_promise(
        promise: str,
        promise_id: str,
        starts_at: str,
        ends_at: str,
        checks: list[dict[str, Any]],
        owner: str = "",
        for_ai: list[str] | None = None,
        drafted_by: str = "an AI agent",
        drafted_from: str = "",
    ) -> dict[str, Any]:
        """Draft a new promise (status: draft). It doesn't count until its owner approves it; you can't approve it.
        checks: list of {at, say, check, ...params} using same_rows (as), same_total (of, as), has_match (column, in),
        only_values (column, values), never_empty, arrives_by (field, within); or {at, say, test} for an existing dbt test."""
        return draft_promise(project_dir, target_path, promise, promise_id, starts_at, ends_at, checks, owner,
                             for_ai, drafted_by, drafted_from)

    server.run()
    return 0
