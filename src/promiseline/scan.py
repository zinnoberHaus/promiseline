"""Drafting promises from what a dbt project already has: tests, names, descriptions, exposures.

The drafter is plain rules, run on this machine. It reads manifest.json (and
catalog.json when `dbt docs generate` has written one) and never table rows.
Every draft says `status: draft` and who drafted it; nothing counts until the
owner approves it.
"""

from __future__ import annotations

import datetime as dt
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from promiseline import promise as pm
from promiseline.graph import Graph, Step, UnknownStep
from promiseline.project import Project, read_json

MEASURE = re.compile(
    r"^(amount|total|total_amount|revenue|net_revenue|gross_revenue|price|cost|value|quantity|qty|"
    r"fee|fees|tax|discount|paid|spend|balance|gmv|arr|mrr|sales|units)$",
    re.I,
)
PREFIXES = ("stg_", "base_", "int_", "raw_", "src_", "fct_", "fact_", "dim_", "mart_", "rpt_", "agg_")
LAYER_WORDS = ("mart", "marts", "report", "reports", "reporting", "finance", "core", "analytics", "metrics")


def entity(name: str) -> str:
    """stg_payments -> payment, fct_orders -> order, stripe.payments -> payment."""
    base = name.split(".")[-1].split("__")[-1].lower()
    for prefix in PREFIXES:
        if base.startswith(prefix):
            base = base[len(prefix):]
            break
    return singular(base)


def singular(word: str) -> str:
    if word.endswith("ies") and len(word) > 4:
        return word[:-3] + "y"
    if word.endswith(("sses", "xes", "ches", "shes")):
        return word[:-2]
    if word.endswith("s") and not word.endswith("ss") and len(word) > 3:
        return word[:-1]
    return word


def plural(word: str) -> str:
    if word.endswith("y") and len(word) > 2 and word[-2] not in "aeiou":
        return word[:-1] + "ies"
    if word.endswith(("s", "x", "ch", "sh")):
        return word + "es"
    return word + "s"


def a(word: str) -> str:
    return ("an " if word[:1].lower() in "aeiou" else "a ") + word


def words(name: str) -> str:
    return entity(name).replace("_", " ")


def output_columns(step: Step, catalog: dict[str, Any] | None) -> list[str]:
    cols = [c.lower() for c in step.columns]
    if catalog:
        node = (catalog.get("nodes") or {}).get(step.uid) or (catalog.get("sources") or {}).get(step.uid)
        if node:
            cols += [c.lower() for c in (node.get("columns") or {})]
    for m in re.finditer(r"\bas\s+([A-Za-z_][A-Za-z0-9_]*)\s*(?=,|\n|$|\bfrom\b)", step.raw_code, re.I):
        cols.append(m.group(1).lower())
    return list(dict.fromkeys(cols))


@dataclass
class Draft:
    data: dict[str, Any]
    score: float
    sources: list[str] = field(default_factory=list)  # what it was drafted from, for the header


@dataclass
class ScanResult:
    ends: list[tuple[str, float, list[str]]]
    drafts: list[Draft]


def relied_on(graph: Graph) -> list[tuple[str, float, list[str]]]:
    """The tables (and dashboards) people most likely rely on, best first."""
    exposure_parents: dict[str, list[str]] = {}
    for uid, step in graph.steps.items():
        if step.kind == "exposure":
            for parent in graph.parents.get(uid, []):
                exposure_parents.setdefault(parent, []).append(uid)
    scored: list[tuple[str, float, list[str]]] = []
    for uid, step in graph.steps.items():
        if step.kind != "model" or step.package != graph.root_package:
            continue
        why: list[str] = []
        score = 0.0
        model_children = [c for c in graph.children.get(uid, []) if graph.steps[c].kind == "model"]
        if uid in exposure_parents:
            score += 5
            why.append("a dashboard or other exposure reads it")
        if not model_children:
            score += 3
            why.append("nothing else is built from it")
        if step.description:
            score += 2
            why.append("it has a description")
        n_tests = len(graph.tests_on.get(uid, []))
        if n_tests:
            score += min(3, n_tests * 0.5)
            why.append(f"{n_tests} dbt test{'s' if n_tests != 1 else ''}")
        path_words = set(re.split(r"[/_.\\]", step.path.lower())) | {w.lower() for w in step.fqn}
        if path_words & set(LAYER_WORDS):
            score += 2
            why.append("it sits in a marts/reporting folder")
        if step.name.lower().startswith(("stg_", "base_", "int_", "tmp_")):
            score -= 5
        if score > 0:
            scored.append((uid, score, why))
    scored.sort(key=lambda x: (-x[1], x[0]))
    return scored


def _roots(graph: Graph, uid: str) -> list[str]:
    ups = graph.upstream(uid)
    return [u for u in ups if not graph.parents.get(u)]


def _pick_root(graph: Graph, roots: list[str], hint: str) -> str | None:
    if not roots:
        return None
    hint_e = entity(hint)
    roots = sorted(roots, key=lambda r: (entity(graph.steps[r].name) != hint_e, graph.steps[r].name))
    return roots[0]


def _cleanup_checks(graph: Graph, line: list[str]) -> list[dict[str, Any]]:
    """same_rows at staging steps that clean up one raw table, 1:1."""
    out = []
    for prev, uid in zip(line, line[1:], strict=False):
        step = graph.steps[uid]
        parents = graph.parents.get(uid, [])
        if (
            step.kind == "model"
            and step.queryable
            and parents == [prev]
            and not graph.parents.get(prev)
            and step.name.lower().startswith(("stg_", "base_", "src_"))
        ):
            out.append(
                {
                    "at": step.name,
                    "say": f"No {words(step.name)} is lost or repeated during cleanup.",
                    "check": "same_rows",
                    "as": graph.steps[prev].name,
                }
            )
    return out


def _end_of(graph: Graph, model_uid: str) -> tuple[str, str]:
    """Where the line should end: the dashboard reading the model, if there is one."""
    for child in graph.children.get(model_uid, []):
        if graph.steps[child].kind == "exposure":
            exp = graph.steps[child]
            return child, exp.label or exp.name.replace("_", " ")
    return model_uid, ""


def _owner(graph: Graph, uids: list[str]) -> str:
    for uid in uids:
        for owner in graph.owners_of(uid):
            m = re.search(r"[^@\s(]+@[^@\s)]+\.[^@\s)]+", owner)
            if m:
                return m.group(0)
    return ""


def _tests_on(graph: Graph, uid: str, kind: str, column: str | None = None):
    for tuid in graph.tests_on.get(uid, []):
        t = graph.tests[tuid]
        if t.test_type == kind and (column is None or (t.column or "").lower() == column.lower()):
            yield t


def _ref_name(expr: Any) -> str | None:
    m = re.search(r"ref\(\s*['\"]([^'\"]+)['\"]\s*(?:,\s*['\"]([^'\"]+)['\"])?\s*\)", str(expr or ""))
    if not m:
        return None
    return m.group(2) or m.group(1)


def draft_promises(graph: Graph, catalog: dict[str, Any] | None = None, max_drafts: int = 5) -> ScanResult:
    ends = relied_on(graph)
    drafts: list[Draft] = []
    seen_ids: set[str] = set()

    def add(d: Draft) -> None:
        if d.data["id"] in seen_ids:
            return
        try:
            start = graph.resolve(d.data["starts_at"])
            end = graph.resolve(d.data["ends_at"])
            graph.line(start, end)
        except (UnknownStep, ValueError):
            return
        seen_ids.add(d.data["id"])
        drafts.append(d)

    for rank, (uid, score, _why) in enumerate(ends[:8]):
        e_step = graph.steps[uid]
        e_ent = entity(e_step.name)
        end_uid, end_label = _end_of(graph, uid)
        end_name = graph.steps[end_uid].name
        owner = _owner(graph, [end_uid, uid])
        boost = score - rank * 0.1

        # A. a measure that flows from an upstream model into this one: same_total
        e_cols = output_columns(e_step, catalog)
        for col in [c for c in e_cols if MEASURE.match(c)][:1]:
            ups = sorted(
                (u for u in graph.upstream(uid) if graph.steps[u].kind in ("model", "snapshot")),
                key=lambda u: (graph.depth.get(u, 0), graph.steps[u].name),
            )
            for u in ups:
                if col not in output_columns(graph.steps[u], catalog):
                    continue
                u_name = graph.steps[u].name
                u_ent = entity(u_name)
                root = _pick_root(graph, _roots(graph, u) or [u], u_name) or u
                try:
                    line, _ = graph.line(root, uid)
                except ValueError:
                    continue
                total_words = f"{e_ent} totals" if col in ("amount", "total", "total_amount") else f"{e_ent} {col.replace('_', ' ')}"
                where = f" on the {end_label}" if end_label else ""
                checks = _cleanup_checks(graph, line)
                checks.append(
                    {
                        "at": e_step.name,
                        "say": f"{total_words[0].upper() + total_words[1:]} add up to all {plural(u_ent)}.",
                        "check": "same_total",
                        "of": col,
                        "as": u_name if col in output_columns(graph.steps[u], catalog) else f"{u_name}.{col}",
                    }
                )
                add(
                    Draft(
                        {
                            "promise": f"Every {u_ent} shows up in the {total_words}{where}.",
                            "id": f"{plural(u_ent)}_reach_{e_ent}_totals" if col in ("amount", "total", "total_amount") else f"{plural(u_ent)}_reach_{e_ent}_{col}",
                            "owner": owner,
                            "starts_at": graph.steps[root].name,
                            "ends_at": end_name,
                            "checks": checks,
                            "for_ai": [
                                f"Quote {total_words} only while this promise is kept.",
                                "Ask the owner before changing any step on this path.",
                            ],
                        },
                        boost + 3,
                        [f"the `{col}` column in {u_name} and {e_step.name}"],
                    )
                )
                break

        root = _pick_root(graph, _roots(graph, uid), e_step.name)
        if not root:
            continue
        try:
            line, _ = graph.line(root, uid)
        except ValueError:
            continue
        cleanup = _cleanup_checks(graph, line)

        # B. existing relationships tests: every X belongs to a Y we know
        for t in _tests_on(graph, uid, "relationships"):
            parent = _ref_name(t.kwargs.get("to")) or "record"
            p_ent = entity(parent)
            add(
                Draft(
                    {
                        "promise": f"Every {e_ent} belongs to {a(p_ent)} we know.",
                        "id": f"every_{e_ent}_has_a_{p_ent}",
                        "owner": owner,
                        "starts_at": graph.steps[root].name,
                        "ends_at": end_name,
                        "checks": [
                            *cleanup,
                            {"at": e_step.name, "say": f"Every {e_ent} has a matching {p_ent}.", "test": t.name},
                        ],
                        "for_ai": [f"Don't count {plural(e_ent)} without {a(p_ent)} as real {plural(e_ent)}."],
                    },
                    boost + 2,
                    [f"the dbt test {t.name}"],
                )
            )

        # C. existing accepted_values tests: every X has a known <column>
        for t in _tests_on(graph, uid, "accepted_values"):
            col = t.column or "value"
            values = t.kwargs.get("values") or []
            listed = ", ".join(str(v).replace("_", " ") for v in values) if 0 < len(values) <= 6 else ""
            extra = [
                {"at": graph.steps[s].name, "say": f"Every {words(graph.steps[s].name)} has a known {col.replace('_', ' ')}.", "test": tt.name}
                for s in line[1:-1]
                for tt in _tests_on(graph, s, "accepted_values", col)
            ]
            add(
                Draft(
                    {
                        "promise": f"Every {e_ent} has a known {col.replace('_', ' ')}" + (f": {listed}." if listed else "."),
                        "id": f"{e_ent}_{col}_is_known",
                        "owner": owner,
                        "starts_at": graph.steps[root].name,
                        "ends_at": end_name,
                        "checks": [
                            *cleanup,
                            *extra,
                            {"at": e_step.name, "say": f"Every {e_ent} has a {col.replace('_', ' ')} from the agreed list.", "test": t.name},
                        ],
                        "for_ai": [f"Treat a {col.replace('_', ' ')} outside the agreed list as a data problem, not a new category."],
                    },
                    boost + 1,
                    [f"the dbt test {t.name}"],
                )
            )

        # D. a unique + not_null key: one row per X
        uniques = list(_tests_on(graph, uid, "unique"))
        for t in uniques[:1]:
            col = t.column or "id"
            not_null = next(iter(_tests_on(graph, uid, "not_null", col)), None)
            checks: list[dict[str, Any]] = []
            for s in line[1:-1]:
                for tt in _tests_on(graph, s, "unique"):
                    checks.append({"at": graph.steps[s].name, "say": f"Each {words(graph.steps[s].name)} appears once.", "test": tt.name})
                    break
            checks.append({"at": e_step.name, "say": f"Each {e_ent} appears exactly once.", "test": t.name})
            if not_null:
                checks.append({"at": e_step.name, "say": f"Every row has {a(col.replace('_', ' '))}.", "test": not_null.name})
            add(
                Draft(
                    {
                        "promise": f"Each {e_ent} appears exactly once in {e_step.name}.",
                        "id": f"one_row_per_{e_ent}",
                        "owner": owner,
                        "starts_at": graph.steps[root].name,
                        "ends_at": end_name,
                        "checks": checks,
                        "for_ai": [f"Count {plural(e_ent)} with count(*) on {e_step.name} only while this promise is kept."],
                    },
                    boost,
                    [f"the dbt test {t.name}"],
                )
            )

    drafts.sort(key=lambda d: -d.score)
    return ScanResult(ends=ends, drafts=drafts[:max_drafts])


def header_for(d: Draft, today: str) -> list[str]:
    return [
        f"Drafted by `promiseline scan` on {today} from what this project already has:",
        f"  {'; '.join(d.sources)}.",
        "Nothing here counts until its owner approves it. Edit the sentence, fill in `owner`",
        f"(the person who decides) and `because`, then the owner runs: promiseline approve {d.data['id']}",
    ]


def write_drafts(project: Project, result: ScanResult, force: bool = False) -> tuple[list[Path], list[str]]:
    project.promises_dir.mkdir(parents=True, exist_ok=True)
    existing = {p.id: p for p in pm.load_all(project.promises_dir)}
    written: list[Path] = []
    skipped: list[str] = []
    today = dt.date.today().isoformat()
    for d in result.drafts:
        pid = d.data["id"]
        path = project.promises_dir / f"{pid}.yml"
        if pid in existing or path.exists():
            current = existing.get(pid)
            if not force or (current and (current.status != "draft" or current.drafted_by != "promiseline scan")):
                skipped.append(pid)
                continue
        data = {**d.data, "status": "draft", "drafted_by": "promiseline scan", "because": ""}
        path.write_text(pm.render_draft(data, header=header_for(d, today)), encoding="utf-8")
        written.append(path)
    return written, skipped


def load_catalog(project: Project) -> dict[str, Any] | None:
    return read_json(project.target_dir / "catalog.json")
