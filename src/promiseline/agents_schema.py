"""Exporting approved promises for Agents Schema (github.com/dbt-labs/agents_schema).

Agents Schema keeps agent context in warehouse tables (AGENTS.ROOT and friends).
Its `agents-schema skills` command loads a folder of markdown files, one skill per
file, with optional front matter `uses: {schemas: [...], tables: [...]}`. This
writes one such file per approved promise; you load them with:

    agents-schema skills --skills-dir <folder> --provider promiseline

Promiseline doesn't connect to your warehouse itself.
"""

from __future__ import annotations

from pathlib import Path

from promiseline import context as cx
from promiseline.status import Snapshot


def export(snap: Snapshot, folder: Path) -> list[Path]:
    folder.mkdir(parents=True, exist_ok=True)
    written: list[Path] = []
    g = snap.graph
    keep = set()
    for ev in snap.evaluations:
        if not ev.counted:
            continue
        p = ev.promise
        tables = []
        for st in ev.line + ev.side:
            rel = g.steps[st.uid].relation
            if rel and rel not in tables:
                tables.append(rel)
        lines = ["---", "uses:", "  tables:"]
        lines += [f"    - {t}" for t in tables] or ["    []"]
        lines += [
            "---",
            f"# {p.sentence}",
            "",
            f"Promiseline promise `{p.id}` in dbt project `{snap.project.name}`: {ev.status.upper()} ({ev.headline}).",
            "",
            f"- Owner: {p.owner}",
            f"- {cx.approval_line(ev)}",
        ]
        if p.because:
            lines.append(f"- Because: {p.because}")
        lines.append(f"- Line: {cx.line_text(ev)}")
        lines.append("")
        lines.append("## Checks")
        lines += [f"- At {cs.check.at}: {cs.check.say} ({cs.state})" for cs in ev.checks]
        if p.for_ai:
            lines.append("")
            lines.append("## Rules for AI")
            lines += [f"- {rule}" for rule in p.for_ai]
        lines.append("")
        lines.append(
            "Only quote numbers that depend on this promise while it is KEPT. "
            "Promiseline updates this file after each dbt run when you export again."
        )
        path = folder / f"{p.id}.md"
        path.write_text("\n".join(lines) + "\n", encoding="utf-8")
        written.append(path)
        keep.add(path.name)
    for old in folder.glob("*.md"):
        if old.name not in keep and old.read_text(encoding="utf-8").find("Promiseline promise `") >= 0:
            old.unlink()
    return written
