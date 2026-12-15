"""Kept, Broken, Late and Unchecked, from dbt's own artifacts."""

from __future__ import annotations

import datetime as dt

from conftest import DATA_TEAM, OWNER, jaffle_manifest, run_results

from promiseline import cli
from promiseline import context as cx
from promiseline import promise as pm
from promiseline.status import summary

ROWS = "test.jaffle_shop.promise_payments_reach_order_totals__stg_payments__same_rows"
TOTAL = "test.jaffle_shop.promise_payments_reach_order_totals__orders__same_total"
SHIPPED = [
    "test.jaffle_shop.unique_orders_order_id.abc123",
    "test.jaffle_shop.not_null_orders_order_id.abc123",
    "test.jaffle_shop.relationships_orders_customer_id__customer_id__ref_customers_.abc123",
    "test.jaffle_shop.accepted_values_orders_status.abc123",
    "test.jaffle_shop.unique_stg_payments_payment_id.abc123",
]
BUILT = ["model.jaffle_shop.stg_payments", "model.jaffle_shop.orders", "seed.jaffle_shop.raw_payments"]
NOW = dt.datetime(2026, 12, 15, 14, 0, tzinfo=dt.timezone.utc)


def approved(sample, who=OWNER):
    sample.promise_path.write_text(cli.approve_text(sample.promise_path.read_text(), "Dana Lee", "2026-12-15"))
    sample.commit("Approve promise", who=who)
    fp = pm.load_file(sample.promise_path).fingerprint()
    sample.write_manifest(jaffle_manifest(fingerprint=fp))


def snap(sample, persist=False):
    return cx.open_snapshot(str(sample.root), persist_history=persist, parse_if_missing=False, now=NOW)


def results(total="pass", rows="pass", shipped="pass", **kw):
    statuses = {uid: "success" for uid in BUILT}
    statuses.update({uid: shipped for uid in SHIPPED})
    statuses[ROWS] = rows
    statuses[TOTAL] = total
    return run_results(statuses, **kw)


def test_draft_is_never_counted(sample):
    sample.write_run(results())
    ev = snap(sample).by_id("payments_reach_order_totals")
    assert ev.status == "draft" and not ev.counted
    assert summary(snap(sample))["counted"] == 0


def test_kept_when_every_check_passes(sample):
    approved(sample)
    sample.write_run(results())
    s = snap(sample)
    ev = s.by_id("payments_reach_order_totals")
    assert ev.status == "kept", ev.detail
    assert [st.name for st in ev.line] == ["raw_payments", "stg_payments", "orders"]
    assert summary(s)["kept"] == 1


def test_broken_at_orders_while_shipped_tests_pass(sample):
    """The 'Done means' scenario: dbt's own tests pass, the promise is Broken at orders."""
    approved(sample)
    sample.write_run(results(total="fail", failures={TOTAL: 1}))
    s = snap(sample)
    ev = s.by_id("payments_reach_order_totals")
    assert ev.status == "broken"
    assert ev.headline == "Broken at orders"
    assert s.graph.steps[ev.broken_at].name == "orders"
    assert "1 row returned" in ev.detail
    assert [st.state for st in ev.line] == ["ok", "ok", "broken"]


def test_a_step_that_did_not_build_breaks_the_promise(sample):
    approved(sample)
    rr = results()
    for r in rr["results"]:
        if r["unique_id"] == "model.jaffle_shop.stg_payments":
            r["status"] = "error"
    sample.write_run(rr)
    ev = snap(sample).by_id("payments_reach_order_totals")
    assert ev.status == "broken" and ev.headline == "Broken at stg_payments"


def test_approved_by_someone_else_is_unapproved_and_its_failures_dont_count(sample):
    approved(sample, who=DATA_TEAM)
    sample.write_run(results(total="fail"))
    s = snap(sample)
    ev = s.by_id("payments_reach_order_totals")
    assert ev.status == "unapproved" and not ev.counted
    assert summary(s)["counted"] == 0


def test_unchecked_before_dbt_runs_the_checks(sample):
    approved(sample)
    ev = snap(sample).by_id("payments_reach_order_totals")
    assert ev.status == "unchecked"
    assert "hasn't run" in ev.headline


def test_unchecked_when_a_step_has_no_check(sample):
    text = sample.promise_path.read_text()
    text = text.replace("ends_at: orders ", "ends_at: customers")
    text = text.replace("  - at: orders\n    say: Order totals add up to everything customers paid.",
                        "  - at: customers\n    say: Customer totals add up to everything customers paid.")
    sample.promise_path.write_text(text)
    sample.commit("Point the promise at customers")
    approved(sample)
    m = jaffle_manifest(fingerprint=pm.load_file(sample.promise_path).fingerprint())
    m["nodes"]["test.jaffle_shop.promise_payments_reach_order_totals__customers__same_total"] = {
        **m["nodes"].pop(TOTAL), "name": "promise_payments_reach_order_totals__customers__same_total",
        "attached_node": None, "depends_on": {"nodes": ["model.jaffle_shop.customers"]}}
    sample.write_manifest(m)
    rr = results()
    for r in rr["results"]:
        if r["unique_id"] == TOTAL:
            r["unique_id"] = "test.jaffle_shop.promise_payments_reach_order_totals__customers__same_total"
    sample.write_run(rr)
    ev = snap(sample).by_id("payments_reach_order_totals")
    assert [st.name for st in ev.line] == ["raw_payments", "stg_payments", "customers"]
    assert ev.status == "kept"  # every step on the main line has a check


def test_stale_tests_after_the_promise_changes(sample):
    approved(sample)
    sample.write_manifest(jaffle_manifest(fingerprint="0000000000000000"))
    sample.write_run(results())
    ev = snap(sample).by_id("payments_reach_order_totals")
    assert ev.status == "unchecked"
    assert any(cs.state == "stale" for cs in ev.checks)


def test_reused_results_say_when_they_last_ran(sample):
    approved(sample)
    sample.write_run(results(when="2026-12-14T06:00:00Z", invocation="run-1"))
    snap(sample, persist=True)
    rr = results(when="2026-12-15T06:00:00Z", invocation="run-2")
    for r in rr["results"]:
        if r["unique_id"] in (ROWS, TOTAL):
            r["status"] = "reused"
    sample.write_run(rr)
    ev = snap(sample, persist=True).by_id("payments_reach_order_totals")
    totals = [cs for cs in ev.checks if cs.test_uid == TOTAL][0]
    assert totals.reused and totals.last_ran.startswith("2026-12-14")
    assert ev.status == "kept"


def test_problems_caught_are_counted_from_local_history(sample):
    approved(sample)
    sample.write_run(results(total="fail", when="2026-12-14T06:00:00Z", invocation="run-1"))
    snap(sample, persist=True)
    sample.write_run(results(when="2026-12-15T06:00:00Z", invocation="run-2"))
    s = snap(sample, persist=True)
    info = summary(s)
    assert info["runs_seen"] == 2
    assert [c["promise"] for c in info["caught"]] == ["payments_reach_order_totals"]
    assert s.by_id("payments_reach_order_totals").status == "kept"
    assert (sample.root / ".promiseline" / ".gitignore").read_text().splitlines()[-1] == "*"


def test_late_when_the_end_table_missed_its_deadline(sample):
    text = sample.promise_path.read_text().replace(
        "if_broken:", "deadline: 07:00 America/New_York\n\nif_broken:")
    sample.promise_path.write_text(text)
    sample.commit("Add a deadline")
    approved(sample)
    # built yesterday, so nothing landed between midnight and 07:00 today (it's 09:00 in New York)
    sample.write_run(results(when="2026-12-14T11:00:00Z"))
    ev = snap(sample).by_id("payments_reach_order_totals")
    assert ev.status == "late", ev.detail


def test_context_tells_agents_what_they_may_quote(sample):
    approved(sample)
    sample.write_run(results(total="fail", failures={TOTAL: 3}))
    s = snap(sample)
    text = cx.context_markdown(s, "orders")
    assert "BROKEN" in text.upper()
    assert "Quote order totals only while this promise is kept." in text
    hit = cx.impact(s, "stg_orders")  # feeds orders, so it reaches the promise
    assert [p["id"] for p in hit["promises"]] == ["payments_reach_order_totals"]
    assert cx.impact(s, "stg_customers")["promises"] == []
    who = cx.owners(s, "orders")
    assert who["promise_owners"][0]["owner"] == "finance@example.com"
