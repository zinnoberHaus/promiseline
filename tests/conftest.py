"""Small synthetic dbt projects for tests (shaped like dbt's jaffle_shop sample)."""

from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path
from typing import Any

import pytest

DATA_TEAM = ("Sam Rivera", "data@example.com")
OWNER = ("Dana Lee", "finance@example.com")

PROMISE = """promise: Every payment shows up in the order totals finance reports.
id: payments_reach_order_totals
status: draft               # draft, approved or retired
owner: finance@example.com  # the person who decides, not the person who codes
because: Payments without a matching order were once dropped, and nobody noticed for weeks.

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
"""


def _model(name: str, deps: list[str], materialized: str = "view", raw: str = "", columns: list[str] | None = None,
           description: str = "", path: str | None = None) -> dict[str, Any]:
    return {
        "resource_type": "model",
        "name": name,
        "package_name": "jaffle_shop",
        "original_file_path": path or f"models/{name}.sql",
        "description": description,
        "config": {"materialized": materialized, "meta": {}},
        "meta": {},
        "columns": {c: {"name": c} for c in (columns or [])},
        "raw_code": raw,
        "depends_on": {"nodes": deps},
        "fqn": ["jaffle_shop", name],
        "schema": "main",
        "alias": name,
    }


def _seed(name: str) -> dict[str, Any]:
    return {
        "resource_type": "seed",
        "name": name,
        "package_name": "jaffle_shop",
        "original_file_path": f"seeds/{name}.csv",
        "config": {"materialized": "seed"},
        "columns": {},
        "depends_on": {"nodes": []},
        "fqn": ["jaffle_shop", name],
        "schema": "main",
        "alias": name,
    }


def _test(name: str, attached: str, kind: str, column: str | None = None, kwargs: dict | None = None,
          singular: bool = False) -> tuple[str, dict[str, Any]]:
    uid = f"test.jaffle_shop.{name}" + ("" if singular else ".abc123")
    node = {
        "resource_type": "test",
        "name": name,
        "package_name": "jaffle_shop",
        "attached_node": None if singular else attached,
        "column_name": column,
        "test_metadata": None if singular else {"name": kind, "kwargs": kwargs or {}},
        "depends_on": {"nodes": [attached]},
        "original_file_path": f"tests/{name}.sql" if singular else "models/schema.yml",
        "config": {"severity": "ERROR", "meta": {}},
    }
    return uid, node


def jaffle_manifest(extra_tests: list[tuple[str, dict]] | None = None, fingerprint: str | None = None) -> dict[str, Any]:
    nodes: dict[str, Any] = {
        "seed.jaffle_shop.raw_payments": _seed("raw_payments"),
        "seed.jaffle_shop.raw_orders": _seed("raw_orders"),
        "seed.jaffle_shop.raw_customers": _seed("raw_customers"),
        "model.jaffle_shop.stg_payments": _model(
            "stg_payments", ["seed.jaffle_shop.raw_payments"],
            raw="select id as payment_id, order_id, amount / 100 as amount\nfrom {{ ref('raw_payments') }}",
            columns=["payment_id", "payment_method"], path="models/staging/stg_payments.sql"),
        "model.jaffle_shop.stg_orders": _model(
            "stg_orders", ["seed.jaffle_shop.raw_orders"], raw="select id as order_id, user_id as customer_id, status",
            columns=["order_id", "status"], path="models/staging/stg_orders.sql"),
        "model.jaffle_shop.stg_customers": _model(
            "stg_customers", ["seed.jaffle_shop.raw_customers"], columns=["customer_id"], path="models/staging/stg_customers.sql"),
        "model.jaffle_shop.orders": _model(
            "orders", ["model.jaffle_shop.stg_orders", "model.jaffle_shop.stg_payments"], materialized="table",
            raw="select orders.order_id, order_payments.total_amount as amount\nfrom orders",
            columns=["order_id", "customer_id", "status", "amount"],
            description="This table has basic information about orders"),
        "model.jaffle_shop.customers": _model(
            "customers", ["model.jaffle_shop.stg_customers", "model.jaffle_shop.stg_orders", "model.jaffle_shop.stg_payments"],
            materialized="table", columns=["customer_id"], description="Customers"),
    }
    tests = [
        _test("unique_orders_order_id", "model.jaffle_shop.orders", "unique", "order_id"),
        _test("not_null_orders_order_id", "model.jaffle_shop.orders", "not_null", "order_id"),
        _test("relationships_orders_customer_id__customer_id__ref_customers_", "model.jaffle_shop.orders", "relationships",
              "customer_id", {"to": "ref('customers')", "field": "customer_id"}),
        _test("accepted_values_orders_status", "model.jaffle_shop.orders", "accepted_values", "status",
              {"values": ["placed", "shipped", "completed", "return_pending", "returned"]}),
        _test("unique_stg_payments_payment_id", "model.jaffle_shop.stg_payments", "unique", "payment_id"),
    ]
    for name, at in (
        ("promise_payments_reach_order_totals__stg_payments__same_rows", "model.jaffle_shop.stg_payments"),
        ("promise_payments_reach_order_totals__orders__same_total", "model.jaffle_shop.orders"),
    ):
        uid, node = _test(name, at, "singular", singular=True)
        if fingerprint:
            node["config"]["meta"] = {"promiseline": {"promise": "payments_reach_order_totals", "fingerprint": fingerprint}}
        tests.append((uid, node))
    for uid, node in tests + (extra_tests or []):
        nodes[uid] = node
    return {
        "metadata": {"dbt_schema_version": "https://schemas.getdbt.com/dbt/manifest/v12.json", "dbt_version": "1.12.8",
                     "project_name": "jaffle_shop"},
        "nodes": nodes,
        "sources": {},
        "exposures": {},
        "groups": {},
    }


def run_results(statuses: dict[str, str], when: str = "2026-12-15T13:00:00Z", invocation: str = "run-1",
                failures: dict[str, int] | None = None) -> dict[str, Any]:
    results = []
    for uid, status in statuses.items():
        results.append({
            "unique_id": uid,
            "status": status,
            "failures": (failures or {}).get(uid, 0 if status in ("pass", "success") else 1),
            "message": None,
            "timing": [{"name": "execute", "started_at": when, "completed_at": when}],
        })
    return {"metadata": {"generated_at": when, "invocation_id": invocation, "dbt_version": "1.12.8"},
            "results": results, "args": {"which": "build"}}


def git(cwd: Path, *args: str, who: tuple[str, str] = DATA_TEAM) -> str:
    env = {**os.environ, "GIT_AUTHOR_NAME": who[0], "GIT_AUTHOR_EMAIL": who[1],
           "GIT_COMMITTER_NAME": who[0], "GIT_COMMITTER_EMAIL": who[1], "GIT_CONFIG_GLOBAL": "/dev/null"}
    res = subprocess.run(["git", *args], cwd=cwd, env=env, capture_output=True, text=True)
    assert res.returncode == 0, res.stderr
    return res.stdout.strip()


class Sample:
    def __init__(self, root: Path):
        self.root = root

    @property
    def promise_path(self) -> Path:
        return self.root / "promises" / "payments_reach_order_totals.yml"

    def write_manifest(self, manifest: dict[str, Any]) -> None:
        (self.root / "target").mkdir(exist_ok=True)
        (self.root / "target" / "manifest.json").write_text(json.dumps(manifest))

    def write_run(self, rr: dict[str, Any]) -> None:
        (self.root / "target").mkdir(exist_ok=True)
        (self.root / "target" / "run_results.json").write_text(json.dumps(rr))

    def commit(self, message: str, who: tuple[str, str] = DATA_TEAM, extra: str = "") -> str:
        git(self.root, "add", "-A")
        msg = message + (("\n\n" + extra) if extra else "")
        git(self.root, "commit", "-q", "-m", msg, who=who)
        return git(self.root, "rev-parse", "HEAD")


@pytest.fixture
def sample(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Sample:
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", "/dev/null")
    root = tmp_path / "jaffle_shop"
    root.mkdir()
    (root / "dbt_project.yml").write_text("name: jaffle_shop\nversion: '1.0'\nprofile: jaffle_shop\n")
    (root / ".gitignore").write_text("target/\n.promiseline/\n")
    (root / "promises").mkdir()
    (root / "promises" / "payments_reach_order_totals.yml").write_text(PROMISE)
    s = Sample(root)
    s.write_manifest(jaffle_manifest())
    git(root, "init", "-q", "-b", "main")
    git(root, "config", "user.name", DATA_TEAM[0])
    git(root, "config", "user.email", DATA_TEAM[1])
    s.commit("Draft promise")
    return s
