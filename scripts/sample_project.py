"""Run Promiseline on dbt's sample project (dbt-labs/jaffle_shop_duckdb), end to end.

This is the spec's "Done means" check, and it also builds the demo reports:

1. Copy the sample project into a fresh Git repository.
2. Add the example promise as a draft, committed by the data team.
3. The promise's owner, Dana Lee (a made-up finance person), approves it in her
   own commit. Here this script plays Dana: in real use only the owner does this,
   with `promiseline approve`.
4. `dbt build`: every test passes and the promise is Kept.
5. Add one payment whose order doesn't exist, then `dbt build` again: all 20 tests
   that ship with the project still pass, and Promiseline reports the promise as
   Broken at `orders`.
6. Remove Promiseline's own files' dependency: `dbt build` still runs the generated
   tests as normal dbt tests without Promiseline installed (checked via `dbt ls`).

Usage:
  python scripts/sample_project.py --dbt .venv/bin/dbt --work .work/sample --reports site
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(HERE / "src"))

from promiseline import (
    cli,
    report,
)
from promiseline import context as cx
from promiseline import generate as gen
from promiseline import promise as pm
from promiseline.approval import Verdict
from promiseline.graph import Graph
from promiseline.project import find_project, load_manifest

SAMPLE = "https://github.com/dbt-labs/jaffle_shop_duckdb"
SAMPLE_COMMIT = "20cc904370818ceab08cf19f8fd196e9e81def88"
DATA_TEAM = ("Sam Rivera", "data@example.com")
OWNER = ("Dana Lee", "finance@example.com")


BANNERS = {
    "kept": ("Run 1 of 2: every check passed.", "../broken/", "See run 2, after one bad payment"),
    "broken": ("Run 2 of 2: one payment whose order doesn't exist was added.", "../kept/", "See run 1, before it"),
}


def write_demo_report(snap, folder: Path, which: str) -> Path:
    """The report, plus a note that says what the demo is and who really approved it."""
    out = folder / which / "index.html"
    report.write(snap, out)
    lead, other, other_text = BANNERS[which]
    note = (
        '<div role="note" style="background:#fff4d6;color:#3d2c00;padding:10px 16px;'
        'font:14px/1.45 system-ui,-apple-system,Segoe UI,sans-serif;border-bottom:1px solid #e8d49a">'
        f"<strong>Demo on dbt's sample project.</strong> {lead} "
        "Dana Lee, Ari Chen and Mo Patel are made-up owners: a script played them to approve these promises. "
        f'<a href="../" style="color:inherit;font-weight:600">About this demo</a> · '
        f'<a href="{other}" style="color:inherit;font-weight:600">{other_text}</a></div>'
    )
    html = out.read_text(encoding="utf-8")
    assert html.count("<body>") == 1
    out.write_text(html.replace("<body>", "<body>\n" + note, 1), encoding="utf-8")
    return out

PROMISE = """promise: Every payment shows up in the order totals finance reports.
id: payments_reach_order_totals
status: draft               # draft, approved or retired
owner: finance@example.com  # the person who decides, not the person who codes
because: ""

starts_at: raw_payments     # where the data comes in
ends_at: orders             # the table or dashboard people rely on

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

BECAUSE = "Payments without a matching order were once dropped, and nobody noticed for weeks."

# Two more promises for the demo, each approved by its own (made-up) owner.
EXTRA = {
    "order_status_is_known": (("Ari Chen", "ops@example.com"), """promise: Every order has a known status, from placed to returned.
id: order_status_is_known
status: draft
owner: ops@example.com
because: Fulfilment reports group orders by status; an unknown status silently drops out of every count.

starts_at: raw_orders
ends_at: orders

checks:
  - at: stg_orders
    say: Every order has a known status after cleanup.
    test: accepted_values_stg_orders_status__placed__shipped__completed__return_pending__returned
  - at: orders
    say: Every order in the final table has a status from the agreed list.
    test: accepted_values_orders_status__placed__shipped__completed__return_pending__returned

if_broken:
  level: error

for_ai:
  - Treat a status outside the agreed list as a data problem, not a new category.
"""),
    "every_order_has_a_customer": (("Mo Patel", "sales@example.com"), """promise: Every order belongs to a customer we know.
id: every_order_has_a_customer
status: draft
owner: sales@example.com
because: Revenue per customer is how account managers are paid; orphan orders would pay nobody.

starts_at: raw_orders
ends_at: orders

checks:
  - at: orders
    say: Every order has a matching customer.
    test: relationships_orders_customer_id__customer_id__ref_customers_

if_broken:
  level: warn

for_ai:
  - Don't count orders without a customer as real orders.
"""),
}
ORPHAN_PAYMENT = "114,9999,credit_card,1000"


def sh(cmd: list[str], cwd: Path, env: dict[str, str] | None = None, check: bool = True) -> subprocess.CompletedProcess[str]:
    res = subprocess.run(cmd, cwd=cwd, env=env, capture_output=True, text=True)
    if check and res.returncode != 0:
        raise SystemExit(f"$ {' '.join(cmd)}\n{res.stdout}\n{res.stderr}")
    return res


def git(cwd: Path, *args: str, who: tuple[str, str] = DATA_TEAM) -> str:
    env = {**os.environ, "GIT_AUTHOR_NAME": who[0], "GIT_AUTHOR_EMAIL": who[1],
           "GIT_COMMITTER_NAME": who[0], "GIT_COMMITTER_EMAIL": who[1]}
    return sh(["git", *args], cwd, env=env).stdout.strip()


def dbt_build(dbt: str, project: Path) -> dict:
    env = {**os.environ, "DBT_SEND_ANONYMOUS_USAGE_STATS": "false"}
    res = sh([dbt, "build", "--profiles-dir", "."], project, env=env, check=False)
    results = json.loads((project / "target" / "run_results.json").read_text())
    return {"returncode": res.returncode, "results": results, "log": res.stdout[-2000:]}


def shipped_tests(results: dict) -> list[dict]:
    return [r for r in results["results"] if r["unique_id"].startswith("test.") and ".promise_" not in r["unique_id"]]


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dbt", default=shutil.which("dbt") or "dbt")
    ap.add_argument("--work", default=str(HERE / ".work" / "sample"))
    ap.add_argument("--source", help="a local clone of jaffle_shop_duckdb to copy instead of cloning")
    ap.add_argument("--reports", help="folder to write the demo reports into (kept/ and broken/)")
    args = ap.parse_args()

    if os.sep in args.dbt:
        args.dbt = str(Path(args.dbt).resolve())
    work = Path(args.work).resolve()
    if work.exists():
        shutil.rmtree(work)
    work.parent.mkdir(parents=True, exist_ok=True)
    if args.source:
        shutil.copytree(args.source, work, ignore=shutil.ignore_patterns(".git", "target", "*.duckdb", "logs", "dbt_packages"))
    else:
        sh(["git", "clone", "--quiet", SAMPLE, str(work)], HERE)
        sh(["git", "checkout", "--quiet", SAMPLE_COMMIT], work)
        shutil.rmtree(work / ".git")
    (work / ".gitignore").write_text("target/\nlogs/\n*.duckdb\n*.duckdb.wal\n.promiseline/\n")

    git(work, "init", "--quiet", "-b", "main")
    git(work, "add", "-A")
    git(work, "commit", "--quiet", "-m", "dbt's sample project (jaffle_shop_duckdb)")

    # 2. the data team adds the promise as a draft
    (work / "promises").mkdir()
    path = work / "promises" / "payments_reach_order_totals.yml"
    path.write_text(PROMISE)
    git(work, "add", "promises")
    git(work, "commit", "--quiet", "-m", "Draft promise: payments reach order totals")

    # a draft promise counts for nothing yet
    print("== before approval")
    dbt_build(args.dbt, work)
    snap = cx.open_snapshot(str(work))
    ev = snap.by_id("payments_reach_order_totals")
    assert ev and ev.status == "draft", ev.status if ev else None
    print(f"   {ev.status}: {ev.headline}")

    # an approval written by someone other than the owner doesn't count
    text = cli.approve_text(path.read_text().replace('because: ""', f"because: {BECAUSE}"), "Dana Lee", "2026-12-15")
    path.write_text(text)
    git(work, "commit", "--quiet", "-am", "Mark promise approved", who=DATA_TEAM)
    snap = cx.open_snapshot(str(work))
    ev = snap.by_id("payments_reach_order_totals")
    assert ev and ev.status == "unapproved", ev.status if ev else None
    print(f"   written by the data team, not the owner -> {ev.status}: {ev.verdict.reason}")
    git(work, "revert", "--quiet", "--no-edit", "HEAD")

    # 3. the owner approves it in her own commit, and its tests are generated
    project = find_project(work)
    graph = Graph(load_manifest(project))
    text = cli.approve_text(path.read_text().replace('because: ""', f"because: {BECAUSE}"), OWNER[0], "2026-12-15")
    path.write_text(text)
    approved = pm.load_file(path)
    planned = gen.plan(project, graph, [approved], {approved.id: Verdict(True, "")})
    gen.write(project, planned, only={approved.id})
    git(work, "add", "promises", "tests")
    git(work, "commit", "--quiet", "-m", "Approve promise payments_reach_order_totals", who=OWNER)
    print("== approved by", OWNER[0], "in her own commit; generated:", ", ".join(p.path.name for p in planned))

    # the demo's other promises, each approved in its owner's own commit
    for pid, (who, text) in EXTRA.items():
        extra = work / "promises" / f"{pid}.yml"
        extra.write_text(text)
        git(work, "add", "promises")
        git(work, "commit", "--quiet", "-m", f"Draft promise {pid}")
        extra.write_text(cli.approve_text(extra.read_text(), who[0], "2026-12-15"))
        git(work, "commit", "--quiet", "-am", f"Approve promise {pid}", who=who)
    # and two drafts from `promiseline scan` that nobody has approved yet
    env = {**os.environ, "PROMISELINE_NO_BROWSER": "1"}
    sh([sys.executable, "-m", "promiseline", "scan", "--project-dir", str(work)], HERE, env={**env, "PYTHONPATH": str(HERE / "src")})
    git(work, "add", "promises")
    git(work, "commit", "--quiet", "-m", "Drafts from promiseline scan")

    # 4. a clean run: everything passes, the promise is kept
    print("== clean run")
    clean = dbt_build(args.dbt, work)
    assert clean["returncode"] == 0, clean["log"]
    shipped = shipped_tests(clean["results"])
    assert len(shipped) == 20 and all(r["status"] == "pass" for r in shipped), [(r["unique_id"], r["status"]) for r in shipped]
    snap = cx.open_snapshot(str(work))
    ev = snap.by_id("payments_reach_order_totals")
    print(f"   20 shipped tests pass; promise: {ev.status} ({ev.headline})")
    assert ev.status == "kept", (ev.status, ev.detail)
    others = {e.promise.id: e.status for e in snap.evaluations}
    print("   all promises:", others)
    assert others.get("order_status_is_known") == "kept" and others.get("every_order_has_a_customer") == "unchecked", others
    if args.reports:
        out = write_demo_report(snap, Path(args.reports), "kept")
        print("   report:", out)

    # 5. one payment whose order doesn't exist
    print("== add a payment whose order doesn't exist:", ORPHAN_PAYMENT)
    seeds = work / "seeds" / "raw_payments.csv"
    seeds.write_text(seeds.read_text().rstrip("\n") + "\n" + ORPHAN_PAYMENT + "\n")
    git(work, "commit", "--quiet", "-am", "Load today's payments")
    broken = dbt_build(args.dbt, work)
    shipped = shipped_tests(broken["results"])
    assert len(shipped) == 20, len(shipped)
    failing = [r["unique_id"] for r in shipped if r["status"] != "pass"]
    assert not failing, failing
    snap = cx.open_snapshot(str(work))
    ev = snap.by_id("payments_reach_order_totals")
    broken_at = snap.graph.steps[ev.broken_at].name if ev.broken_at else None
    print(f"   all 20 shipped tests still pass; promise: {ev.status}, at {broken_at}")
    print(f"   {ev.headline}: {ev.detail}")
    assert ev.status == "broken" and broken_at == "orders", (ev.status, broken_at)
    if args.reports:
        out = write_demo_report(snap, Path(args.reports), "broken")
        print("   report:", out)
        ctx = cx.context_markdown(snap, "orders")
        (Path(args.reports) / "broken" / "context-orders.md").write_text(ctx)

    # 6. removing Promiseline leaves normal dbt tests
    gen_files = sorted((work / "tests" / "promiseline").glob("*.sql"))
    env = {**os.environ, "DBT_SEND_ANONYMOUS_USAGE_STATS": "false", "PYTHONPATH": ""}
    listed = sh([args.dbt, "ls", "--resource-type", "test", "--profiles-dir", "."], work, env=env).stdout
    names = [f.stem for f in gen_files]
    assert all(n in listed for n in names), names
    print(f"== the {len(gen_files)} generated checks are ordinary dbt tests (dbt ls lists them; they only use dbt built-ins)")
    print("DONE: every 'Done means' check on the sample project passed.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
