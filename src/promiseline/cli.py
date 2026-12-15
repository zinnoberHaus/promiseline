"""The `promiseline` command."""

from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import sys
import webbrowser
from pathlib import Path

from promiseline import __version__, yamlio
from promiseline import approval as ap
from promiseline import context as cx
from promiseline import generate as gen
from promiseline import promise as pm
from promiseline import scan as sc
from promiseline.graph import Graph
from promiseline.project import ProjectError, find_project, load_manifest

USE_COLOR = sys.stdout.isatty() and not os.environ.get("NO_COLOR")


def _c(text: str, code: str) -> str:
    return f"\033[{code}m{text}\033[0m" if USE_COLOR else text


MARK = {
    "kept": ("✓", "2"),
    "broken": ("✕", "1;31"),
    "late": ("◷", "1;33"),
    "unchecked": ("┆", "33"),
    "draft": ("○", "2"),
    "unapproved": ("!", "1"),
    "retired": ("–", "2"),
    "invalid": ("?", "1"),
}


def _print_snapshot(snap, verbose: bool = False) -> None:
    from promiseline.status import summary

    s = summary(snap)
    run = snap.run or {}
    print(_c(f"Promiseline · {snap.project.name}", "1") + _c(f"  (latest dbt run: {run.get('generated_at') or 'none seen yet'})", "2"))
    if s["counted"]:
        line = f"{s['kept']} of {s['counted']} approved promise{'s' if s['counted'] != 1 else ''} kept"
    else:
        line = "No approved promises yet"
    extras = []
    if s["unchecked_steps"]:
        extras.append(f"{len(s['unchecked_steps'])} step{'s' if len(s['unchecked_steps']) != 1 else ''} nobody checks")
    if s["caught"]:
        extras.append(f"{len(s['caught'])} problem{'s' if len(s['caught']) != 1 else ''} caught (estimate)")
    if s["drafts"]:
        extras.append(f"{s['drafts']} draft{'s' if s['drafts'] != 1 else ''} waiting for approval")
    print(line + (" · " + " · ".join(extras) if extras else ""))
    print()
    for ev in snap.evaluations:
        sym, code = MARK.get(ev.status, ("·", "0"))
        print(f"  {_c(sym, code)} {ev.promise.sentence}")
        print(_c(f"    {ev.headline}" + (f" — {ev.detail}" if ev.status != "kept" or verbose else ""), code if ev.status in ("broken", "late") else "2"))
        if verbose or ev.status in ("broken", "unchecked", "late"):
            print(_c(f"    {cx.line_text(ev)}", "2"))
    if not snap.evaluations:
        print("  No promises yet. Run `promiseline scan` to draft some from this project.")


def cmd_open(args) -> int:
    project = find_project(args.project_dir, args.target_path)
    manifest = load_manifest(project)
    if not pm.load_all(project.promises_dir):
        result = sc.draft_promises(Graph(manifest), sc.load_catalog(project), max_drafts=args.max)
        written, _ = sc.write_drafts(project, result)
        if written:
            print(f"Drafted {len(written)} promise{'s' if len(written) != 1 else ''} in {project.rel(project.promises_dir)}/. "
                  "Nothing counts until each owner approves it.\n")
    snap = cx.open_snapshot(args.project_dir, args.target_path)
    _print_snapshot(snap)
    return _write_report(snap, args.out, open_it=not args.no_open)


def _write_report(snap, out: str | None, open_it: bool) -> int:
    from promiseline import report

    path = Path(out) if out else snap.project.target_dir / "promiseline" / "index.html"
    if not path.is_absolute():
        path = Path.cwd() / path
    report.write(snap, path)
    print(f"\nReport: {path}")
    if open_it and os.environ.get("PROMISELINE_NO_BROWSER") is None:
        try:
            webbrowser.open(path.as_uri())
        except Exception:  # noqa: BLE001
            pass
    return 0


def cmd_scan(args) -> int:
    project = find_project(args.project_dir, args.target_path)
    graph = Graph(load_manifest(project))
    result = sc.draft_promises(graph, sc.load_catalog(project), max_drafts=args.max)
    if args.dry_run:
        for d in result.drafts:
            print(pm.render_draft({**d.data, "status": "draft", "drafted_by": "promiseline scan"},
                                  header=sc.header_for(d, dt.date.today().isoformat())))
        return 0
    written, skipped = sc.write_drafts(project, result, force=args.force)
    print("Tables people most likely rely on:")
    for uid, _score, why in result.ends[:5]:
        print(f"  {graph.steps[uid].name}: {', '.join(why) or 'a final table'}")
    print()
    for path in written:
        print(f"Drafted {project.rel(path)}")
    for pid in skipped:
        print(f"Kept your existing promises/{pid}.yml")
    if not result.drafts:
        print("Found nothing to draft from. Write a promise by hand: see `promiseline example`.")
    else:
        print("\nNothing counts until its owner approves it. Edit each file, then the owner runs `promiseline approve <id>`.")
    return 0


def cmd_approve(args) -> int:
    project = find_project(args.project_dir, args.target_path)
    path = project.promises_dir / f"{args.id}.yml"
    if not path.is_file():
        print(f"There's no promises/{args.id}.yml.", file=sys.stderr)
        return 2
    agent = ap.agent_session()
    if agent and not os.environ.get("PROMISELINE_I_AM_THE_OWNER_TESTING"):
        print(
            f"This looks like an AI agent's session ({agent} is set). An approval has to come from the owner, "
            "a person, so Promiseline won't record one here. Ask the owner to run this in their own terminal, "
            "or to approve the pull request.",
            file=sys.stderr,
        )
        return 3
    if not sys.stdin.isatty():
        print("Approving needs a person at the keyboard: run this in a terminal, not from a script.", file=sys.stderr)
        return 3
    promise = pm.load_file(path)
    if promise.problems:
        print("Fix these first:\n  - " + "\n  - ".join(promise.problems), file=sys.stderr)
        return 2
    name, email = ap.git_identity(project.root)
    if not promise.owner:
        print("This promise has no owner. Add `owner:` (the email of the person who decides), then approve.", file=sys.stderr)
        return 2
    if email.lower() not in ap.owner_emails(project, promise.owner):
        print(
            f"Only the owner ({promise.owner}) can approve this promise. Git says you are {email or 'nobody'}.\n"
            "Ask the owner to run this command, or to approve the pull request that adds it.",
            file=sys.stderr,
        )
        return 3
    graph = Graph(load_manifest(project))
    snap = cx.open_snapshot(args.project_dir, args.target_path, persist_history=False)
    ev = snap.by_id(promise.id)
    print(_c("Promise", "1") + f" ({promise.status})")
    print(f"  {promise.sentence}\n")
    if ev and ev.line:
        print(f"  Line: {cx.line_text(ev)}")
    for c in promise.checks:
        print(f"  Check at {c.at}: {c.say}")
    print()
    new_sentence = input("Press Enter to keep the sentence, or type a better one:\n> ").strip()
    because = promise.because
    prompt = f"Why does this promise exist? [{because}]\n> " if because else "Why does this promise exist? (required)\n> "
    typed = input(prompt).strip()
    because = typed or because
    if not because:
        print("An approval keeps who, when and why. Please write why.", file=sys.stderr)
        return 2
    confirm = input(f"Type the promise's id ({promise.id}) to approve it as {name} <{email}>:\n> ").strip()
    if confirm != promise.id:
        print("Not approved.")
        return 1
    original = path.read_text(encoding="utf-8")
    text = original
    if new_sentence:
        text = yamlio.set_scalar(text, "promise", new_sentence)
    text = yamlio.set_scalar(text, "because", because, after=("owner",))
    text = approve_text(text, name, dt.date.today().isoformat())
    path.write_text(text, encoding="utf-8")
    approved = pm.load_file(path)
    if approved.problems:
        path.write_text(original, encoding="utf-8")
        print("The edit would leave problems, so the file is unchanged and nothing was committed:\n  - "
              + "\n  - ".join(approved.problems), file=sys.stderr)
        return 2
    verdicts = {approved.id: ap.Verdict(True, "pending commit")}
    planned = [item for item in gen.plan(project, graph, [approved], verdicts)]
    gen.write(project, planned, only={approved.id})
    files = [path] + [item.path for item in planned if item.sql]
    sha = ap.commit_approval(project, files, approved.id)
    print(f"\nApproved. Committed as {sha[:7]} by {name} <{email}>.")
    print(f"Wrote {len([i for i in planned if i.sql])} dbt test(s) in {project.rel(project.generated_dir)}/. Run dbt to check it.")
    return 0


def approve_text(text: str, by: str, on: str) -> str:
    text = yamlio.set_scalar(text, "status", "approved")
    block = ["approved:", f"  by: {yamlio.scalar(by)}", f"  on: {on}"]
    return yamlio.set_top_level(text, "approved", block, after=("owner",))


def cmd_generate(args) -> int:
    snap = cx.open_snapshot(args.project_dir, args.target_path, persist_history=False, github=args.github)
    planned = snap.planned
    if args.check:
        issues = gen.out_of_sync(snap.project, planned)
        if issues:
            print("tests/promiseline/ doesn't match the approved promises:\n  - " + "\n  - ".join(issues))
            print("Run `promiseline generate` and commit the result.")
            return 1
        print("tests/promiseline/ matches the approved promises.")
        return 0
    result = gen.write(snap.project, planned)
    for p in result.written:
        print(f"wrote   {snap.project.rel(p)}")
    for p in result.removed:
        print(f"removed {snap.project.rel(p)}")
    for s in result.skipped:
        print(f"skipped {s}")
    waiting = [ev for ev in snap.evaluations if ev.status in ("draft", "unapproved")]
    print(f"{len(result.written)} written, {len(result.unchanged)} unchanged, {len(result.removed)} removed.")
    if waiting:
        print(f"{len(waiting)} promise(s) get no tests until their owner approves them: " + ", ".join(ev.promise.id for ev in waiting))
    return 0


def cmd_status(args) -> int:
    snap = cx.open_snapshot(args.project_dir, args.target_path, github=args.github)
    if args.json:
        from promiseline.status import summary

        s = summary(snap)
        print(json.dumps({
            "project": snap.project.name,
            "run": snap.run.get("generated_at") if snap.run else None,
            "summary": {"kept": s["kept"], "approved": s["counted"], "drafts": s["drafts"],
                        "unchecked_steps": len(s["unchecked_steps"]), "caught_estimate": len(s["caught"])},
            "promises": [cx.promise_dict(ev, snap.graph) for ev in snap.evaluations],
        }, indent=2, default=str))
    else:
        _print_snapshot(snap, verbose=args.verbose)
    if args.fail_on:
        bad = {s.strip() for s in args.fail_on.split(",")}
        if any(ev.status in bad for ev in snap.evaluations):
            return 1
    return 0


def cmd_report(args) -> int:
    snap = cx.open_snapshot(args.project_dir, args.target_path, github=args.github)
    return _write_report(snap, args.out, open_it=not args.no_open)


def cmd_context(args) -> int:
    snap = cx.open_snapshot(args.project_dir, args.target_path)
    print(cx.context_markdown(snap, args.table), end="")
    return 0


def cmd_verify(args) -> int:
    snap = cx.open_snapshot(args.project_dir, args.target_path, persist_history=False, github=args.github)
    bad = 0
    for ev in snap.evaluations:
        p = ev.promise
        if p.problems:
            bad += 1
            print(f"✕ {p.path.name}: " + "; ".join(p.problems))
        elif p.status == "approved":
            mark = "✓" if ev.verdict.counts else "✕"
            bad += 0 if ev.verdict.counts else 1
            print(f"{mark} {p.id}: {ev.verdict.reason}")
        else:
            print(f"· {p.id}: {p.status}")
    issues = gen.out_of_sync(snap.project, snap.planned)
    for issue in issues:
        print(f"✕ {issue}")
    bad += len(issues)
    if bad:
        print(f"\n{bad} problem(s). Approvals count only when the owner's own commit or review added them.")
        return 1
    print("\nEvery approval was made by its owner, and the dbt tests match the approved promises.")
    return 0


def cmd_agents_schema(args) -> int:
    from promiseline import agents_schema

    snap = cx.open_snapshot(args.project_dir, args.target_path)
    folder = Path(args.out) if args.out else snap.project.target_dir / "promiseline" / "agents_schema"
    written = agents_schema.export(snap, folder)
    print(f"Wrote {len(written)} skill file(s) to {folder}.")
    print(f"Load them into your warehouse with:\n  agents-schema skills --skills-dir {folder} --provider promiseline")
    return 0


def cmd_mcp(args) -> int:
    from promiseline import mcp_server

    return mcp_server.run(args.project_dir, args.target_path)


def cmd_skill(args) -> int:
    from importlib import resources

    text = resources.files("promiseline").joinpath("skill/SKILL.md").read_text(encoding="utf-8")
    if args.install:
        target = Path(args.install).expanduser() / "promiseline" / "SKILL.md"
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8")
        print(f"Wrote {target}")
    else:
        print(text, end="")
    return 0


EXAMPLE = """promise: Every payment shows up in the order totals finance reports.
id: payments_reach_order_totals
status: draft               # draft, approved or retired
owner: finance@example.com  # the person who decides, not the person who codes
because: Payments without a matching order were once dropped, and nobody noticed for weeks.

starts_at: raw_payments     # where the data comes in
ends_at: orders             # the table or dashboard people rely on
deadline: "08:00 America/New_York"

checks:
  - at: stg_payments
    say: No payment is lost or repeated during cleanup.
    check: same_rows
    as: raw_payments
  - at: orders
    say: Order totals add up to everything customers paid.
    check: same_total
    of: amount
    as: stg_payments

if_broken:
  level: error
  tell: "#finance-data"

for_ai:
  - Quote order totals only while this promise is kept.
  - Ask the owner before changing any step on this path.
"""


def cmd_example(args) -> int:
    print(EXAMPLE, end="")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="promiseline",
        description="Plain-English data promises that become ordinary dbt tests. "
        "Run it with no command inside a dbt project to draft promises and open the report.",
    )
    parser.add_argument("--version", action="version", version=f"promiseline {__version__}")
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--project-dir", help="the dbt project (default: this folder or the nearest one above it)")
    common.add_argument("--target-path", help="dbt's target folder, if not `target`")
    sub = parser.add_subparsers(dest="command")

    p = sub.add_parser("open", parents=[common], help="draft promises if there are none, check them and open the report")
    p.add_argument("--out", help="where to write the report (default target/promiseline/index.html)")
    p.add_argument("--no-open", action="store_true", help="write the report without opening a browser")
    p.add_argument("--max", type=int, default=5, help="draft at most this many promises (default 5)")
    p.set_defaults(func=cmd_open)

    p = sub.add_parser("scan", parents=[common], help="draft up to five promises from what the project already has")
    p.add_argument("--max", type=int, default=5, help="draft at most this many promises (default 5)")
    p.add_argument("--force", action="store_true", help="rewrite drafts made by an earlier scan (never touches approved ones)")
    p.add_argument("--dry-run", action="store_true", help="print the drafts instead of writing them")
    p.set_defaults(func=cmd_scan)

    p = sub.add_parser("approve", parents=[common], help="the owner approves a promise (records who, when and why)")
    p.add_argument("id", help="the promise's id, as in promises/<id>.yml")
    p.set_defaults(func=cmd_approve)

    p = sub.add_parser("generate", parents=[common], help="write ordinary dbt tests for approved promises into tests/promiseline/")
    p.add_argument("--check", action="store_true", help="only check the files are up to date (for CI)")
    p.add_argument("--github", action="store_true", help="also accept the owner's GitHub pull request review as approval")
    p.set_defaults(func=cmd_generate)

    p = sub.add_parser("status", parents=[common], help="Kept, Broken, Late or Unchecked, after a dbt run")
    p.add_argument("--json", action="store_true", help="print machine-readable JSON")
    p.add_argument("-v", "--verbose", action="store_true", help="also show details and the line for every promise")
    p.add_argument("--fail-on", help="exit 1 if any promise has one of these statuses, e.g. broken,late")
    p.add_argument("--github", action="store_true", help="also accept the owner's GitHub pull request review as approval")
    p.set_defaults(func=cmd_status)

    p = sub.add_parser("report", parents=[common], help="write the local HTML report")
    p.add_argument("--out", help="where to write the report (default target/promiseline/index.html)")
    p.add_argument("--no-open", action="store_true", help="write the report without opening a browser")
    p.add_argument("--github", action="store_true", help="also accept the owner's GitHub pull request review as approval")
    p.set_defaults(func=cmd_report)

    p = sub.add_parser("context", parents=[common], help="the approved promises touching a table, for an AI agent")
    p.add_argument("table", help="a model, seed, source (source.table) or exposure name")
    p.set_defaults(func=cmd_context)

    p = sub.add_parser("verify", parents=[common], help="CI: approvals were made by their owners and the tests are in sync")
    p.add_argument("--github", action="store_true", help="also accept the owner's GitHub pull request review (needs GITHUB_TOKEN)")
    p.set_defaults(func=cmd_verify)

    p = sub.add_parser("mcp", parents=[common], help="run the MCP server for AI agents (stdio)")
    p.set_defaults(func=cmd_mcp)

    p = sub.add_parser("agents-schema", parents=[common], help="write approved promises as Agents Schema skill files")
    p.add_argument("--out", help="folder to write (default target/promiseline/agents_schema)")
    p.set_defaults(func=cmd_agents_schema)

    p = sub.add_parser("skill", help="print the skill file for AI agents, or install it")
    p.add_argument("--install", metavar="DIR", help="write it to DIR/promiseline/SKILL.md (e.g. .claude/skills, or skills/ in a dbt v2 package)")
    p.set_defaults(func=cmd_skill)

    p = sub.add_parser("example", help="print an example promise file")
    p.set_defaults(func=cmd_example)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if not getattr(args, "command", None):
        args = parser.parse_args(["open", *(argv if argv is not None else sys.argv[1:])])
    try:
        return int(args.func(args) or 0)
    except ProjectError as exc:
        print(f"promiseline: {exc}", file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        print("\nStopped.", file=sys.stderr)
        return 130
