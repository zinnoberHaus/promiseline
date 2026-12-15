from pathlib import Path

import pytest
from conftest import PROMISE, jaffle_manifest

from promiseline import checks as ck
from promiseline import promise as pm
from promiseline.graph import Graph, UnknownStep


@pytest.fixture
def graph():
    m = jaffle_manifest()
    m["sources"] = {
        "source.jaffle_shop.stripe.payments": {
            "source_name": "stripe", "name": "payments", "package_name": "jaffle_shop",
            "loaded_at_field": "_loaded_at", "schema": "stripe", "identifier": "payments",
        }
    }
    m["exposures"] = {
        "exposure.jaffle_shop.finance_dashboard": {
            "name": "finance_dashboard", "label": "Finance dashboard", "type": "dashboard", "package_name": "jaffle_shop",
            "owner": {"name": "Dana Lee", "email": "finance@example.com"},
            "depends_on": {"nodes": ["model.jaffle_shop.orders"]},
        }
    }
    return Graph(m)


def test_resolve_names_people_write(graph):
    assert graph.resolve("orders") == "model.jaffle_shop.orders"
    assert graph.resolve("raw_payments") == "seed.jaffle_shop.raw_payments"
    assert graph.resolve("stripe.payments") == "source.jaffle_shop.stripe.payments"
    assert graph.resolve("Finance dashboard") == "exposure.jaffle_shop.finance_dashboard"
    with pytest.raises(UnknownStep) as err:
        graph.resolve("order")
    assert "orders" in str(err.value)


def test_line_follows_lineage(graph):
    main, side = graph.line("seed.jaffle_shop.raw_payments", "exposure.jaffle_shop.finance_dashboard")
    assert [graph.steps[u].name for u in main] == ["raw_payments", "stg_payments", "orders", "finance_dashboard"]
    assert side == []
    with pytest.raises(ValueError):
        graph.line("model.jaffle_shop.orders", "seed.jaffle_shop.raw_payments")


def test_owners_recorded_in_dbt(graph):
    assert "finance@example.com" in graph.owners_of("exposure.jaffle_shop.finance_dashboard")


def _promise(text=PROMISE):
    return pm.parse(text, Path("promises/payments_reach_order_totals.yml"))


def test_same_rows_and_same_total_sql(graph):
    p = _promise()
    rows = ck.sql_for(graph, p, p.checks[0])
    assert "{{ ref('stg_payments') }}" in rows and "{{ ref('raw_payments') }}" in rows
    assert "where here.row_count <> there.row_count" in rows
    total = ck.sql_for(graph, p, p.checks[1])
    assert "sum(amount)" in total and "{{ ref('orders') }}" in total
    assert "abs(here.total - there.total) >" in total


def test_same_total_with_a_different_column_and_tolerance(graph):
    text = PROMISE.replace("    of: amount\n    as: stg_payments", "    of: amount\n    as: stg_payments.amount\n    tolerance: 0.01")
    p = _promise(text)
    sql = ck.sql_for(graph, p, p.checks[1])
    assert "> 0.01" in sql


def test_has_match_and_only_values_use_dbts_own_tests(graph):
    text = PROMISE.replace(
        "    check: same_rows\n    as: raw_payments",
        "    check: has_match\n    column: order_id\n    in: stg_orders",
    ).replace(
        "    check: same_total\n    of: amount\n    as: stg_payments",
        "    check: only_values\n    column: status\n    values: [placed, shipped, \"it's\"]",
    )
    p = _promise(text)
    assert p.problems == []
    match = ck.sql_for(graph, p, p.checks[0])
    assert "adapter.dispatch('test_relationships', 'dbt')" in match
    assert "to=ref('stg_orders')" in match and "field='order_id'" in match
    values = ck.sql_for(graph, p, p.checks[1])
    assert "adapter.dispatch('test_accepted_values', 'dbt')" in values
    assert "'it\\'s'" in values


def test_arrives_by_uses_the_sources_loaded_at_field(graph):
    text = PROMISE.replace("starts_at: raw_payments", "starts_at: stripe.payments").replace(
        "  - at: stg_payments\n    say: No payment is lost or repeated during cleanup.\n    check: same_rows\n    as: raw_payments",
        "  - at: stripe.payments\n    say: Payments arrive daily.\n    check: arrives_by\n    within: 26 hours",
    )
    p = _promise(text)
    sql = ck.sql_for(graph, p, p.checks[0])
    assert "max(_loaded_at)" in sql and "dbt.dateadd('hour', -26" in sql
    assert "{{ source('stripe', 'payments') }}" in sql


def test_checks_cant_run_at_a_dashboard(graph):
    text = PROMISE.replace("  - at: orders\n", "  - at: Finance dashboard\n")
    p = _promise(text)
    with pytest.raises(ck.CheckError) as err:
        ck.sql_for(graph, p, p.checks[1])
    assert "table it reads from" in str(err.value)


def test_rendered_file_is_an_ordinary_dbt_test(graph):
    p = _promise()
    sql = ck.render(graph, p, p.checks[1], "promises/payments_reach_order_totals.yml", 2)
    assert sql.startswith(ck.MARKER)
    assert "severity='error'" in sql and "tags=['promiseline']" in sql
    assert f"'fingerprint': '{p.fingerprint()}'" in sql
    assert "promiseline" not in sql.split("{{ config(")[1].split(") }}")[1].replace("Promiseline", "")  # body uses only dbt


def test_test_names_are_unique_per_promise():
    p = _promise()
    taken: set[str] = set()
    names = [ck.test_name(p, c, taken) for c in p.checks + p.checks]
    assert len(set(names)) == 4
