from pathlib import Path

from conftest import PROMISE

from promiseline import promise as pm
from promiseline import yamlio
from promiseline.cli import approve_text


def test_on_stays_a_key_not_a_boolean():
    data = yamlio.load("approved:\n  by: Dana Lee\n  on: 2026-12-15\n")
    assert data == {"approved": {"by": "Dana Lee", "on": "2026-12-15"}}
    assert yamlio.load("x: yes\ny: true") == {"x": "yes", "y": True}


def test_scalar_round_trips():
    for value in ["plain words", "has: colon", "#finance-data", "2026-12-15", "123", "yes", "", "quote \"inside\"", "it's fine"]:
        assert yamlio.load(f"k: {yamlio.scalar(value)}")["k"] == value


def test_example_file_is_valid():
    p = pm.parse(PROMISE, Path("promises/payments_reach_order_totals.yml"))
    assert p.problems == []
    assert p.status == "draft"
    assert [c.type for c in p.checks] == ["same_rows", "same_total"]
    assert p.checks[1].params == {"of": "amount", "as": "stg_payments"}
    assert p.tell == "#finance-data"


def test_required_fields_and_check_rules():
    p = pm.parse("promise: x\nid: Bad-Id\nstatus: maybe\nchecks:\n  - at: orders\n    check: same_total\n", Path("x.yml"))
    text = " ".join(p.problems)
    assert "starts_at" in text and "ends_at" in text
    assert "status" in text and "id" in text
    assert "needs `say`" in text and "needs `of`" in text and "needs `as`" in text


def test_drafts_may_leave_owner_and_because_empty_but_get_gaps():
    text = PROMISE.replace("owner: finance@example.com", 'owner: ""').replace(
        "because: Payments without a matching order were once dropped, and nobody noticed for weeks.", 'because: ""')
    p = pm.parse(text, Path("promises/payments_reach_order_totals.yml"))
    assert p.problems == []
    assert any("owner" in g for g in p.gaps) and any("because" in g for g in p.gaps)


def test_approved_needs_an_approved_block():
    p = pm.parse(PROMISE.replace("status: draft", "status: approved"), Path("promises/payments_reach_order_totals.yml"))
    assert any("approved:" in x for x in p.problems)


def test_unknown_check_type_points_to_dbt_tests():
    text = PROMISE.replace("check: same_rows", "check: same_vibes")
    p = pm.parse(text, Path("promises/payments_reach_order_totals.yml"))
    assert any("same_vibes" in x and "existing dbt test" in x for x in p.problems)


def test_fingerprint_ignores_status_and_approval_but_not_meaning():
    a = pm.parse(PROMISE, Path("a.yml"))
    approved = pm.parse(approve_text(PROMISE, "Dana Lee", "2026-12-15"), Path("a.yml"))
    assert a.fingerprint() == approved.fingerprint()
    changed = pm.parse(PROMISE.replace("Every payment", "Most payments"), Path("a.yml"))
    assert changed.fingerprint() != a.fingerprint()


def test_approve_text_keeps_comments_and_layout():
    out = approve_text(PROMISE, "Dana Lee", "2026-12-15")
    assert "status: approved            # draft, approved or retired" in out
    assert "approved:\n  by: Dana Lee\n  on: 2026-12-15\n" in out
    assert out.index("approved:") > out.index("owner:")
    assert "# where the data comes in" in out
    data = yamlio.load(out)
    assert data["approved"] == {"by": "Dana Lee", "on": "2026-12-15"}
    # approving twice replaces the block instead of adding another
    again = approve_text(out, "Dana Lee", "2026-12-16")
    assert again.count("approved:") == 1 and "on: 2026-12-16" in again


def test_render_draft_parses_back():
    d = {"promise": "Every order has a known status: placed, shipped.", "id": "order_status_is_known", "owner": "",
         "starts_at": "raw_orders", "ends_at": "orders", "drafted_by": "promiseline scan",
         "checks": [{"at": "orders", "say": "Status is from the list.", "check": "only_values", "column": "status",
                     "values": ["placed", "shipped"]}], "for_ai": ["Treat an unknown status as a data problem."]}
    text = pm.render_draft(d, header=["Drafted by a test"])
    p = pm.parse(text, Path("promises/order_status_is_known.yml"))
    assert p.problems == []
    assert p.sentence == d["promise"]
    assert p.checks[0].params["values"] == ["placed", "shipped"]
    assert text.startswith("# Drafted by a test")
