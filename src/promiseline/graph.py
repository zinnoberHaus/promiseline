"""The project's steps and how data flows between them, read from manifest.json."""

from __future__ import annotations

import difflib
from collections import deque
from dataclasses import dataclass, field
from typing import Any

STEP_KINDS = ("source", "seed", "snapshot", "model", "exposure")


class UnknownStep(KeyError):
    def __init__(self, ref: str, suggestions: list[str]):
        self.ref = ref
        self.suggestions = suggestions
        hint = f" Did you mean {', '.join(suggestions)}?" if suggestions else ""
        super().__init__(f"There's no step called '{ref}' in this dbt project.{hint}")

    def __str__(self) -> str:  # KeyError quotes its message otherwise
        return self.args[0]


@dataclass
class Step:
    uid: str
    name: str
    kind: str
    package: str
    path: str = ""
    description: str = ""
    materialized: str | None = None
    meta: dict[str, Any] = field(default_factory=dict)
    owner: dict[str, Any] | None = None
    group: str | None = None
    columns: list[str] = field(default_factory=list)
    raw_code: str = ""
    loaded_at_field: str | None = None
    label: str | None = None
    exposure_type: str | None = None
    url: str | None = None
    source_name: str | None = None
    table_name: str | None = None
    fqn: list[str] = field(default_factory=list)
    database: str | None = None
    schema: str | None = None
    identifier: str | None = None

    @property
    def relation(self) -> str | None:
        """schema.table in the warehouse, when dbt knows it."""
        if self.schema and self.identifier:
            return f"{self.schema}.{self.identifier}"
        return None

    @property
    def queryable(self) -> bool:
        """Can a dbt test select from this step?"""
        return self.kind in ("source", "seed", "snapshot") or (
            self.kind == "model" and self.materialized != "ephemeral"
        )

    def jinja_ref(self, root_package: str) -> str:
        if self.kind == "source":
            return f"{{{{ source('{self.source_name}', '{self.table_name}') }}}}"
        if self.package and self.package != root_package:
            return f"{{{{ ref('{self.package}', '{self.name}') }}}}"
        return f"{{{{ ref('{self.name}') }}}}"


@dataclass
class DbtTest:
    uid: str
    name: str
    attached_to: list[str]
    column: str | None
    test_type: str  # generic test name (unique, not_null, relationships...) or "singular"
    kwargs: dict[str, Any]
    path: str
    meta: dict[str, Any]
    severity: str
    description: str = ""


class Graph:
    def __init__(self, manifest: dict[str, Any]):
        meta = manifest.get("metadata", {})
        self.dbt_version: str = meta.get("dbt_version", "")
        self.project_name: str = meta.get("project_name") or ""
        self.steps: dict[str, Step] = {}
        self.tests: dict[str, DbtTest] = {}
        self.parents: dict[str, list[str]] = {}
        self.children: dict[str, list[str]] = {}
        self.tests_on: dict[str, list[str]] = {}

        root_pkg = None
        for node in manifest.get("nodes", {}).values():
            if node.get("resource_type") == "model":
                root_pkg = root_pkg or self.project_name or node.get("package_name")
        self.root_package = self.project_name or root_pkg or ""

        for uid, node in manifest.get("nodes", {}).items():
            rtype = node.get("resource_type")
            if rtype in ("model", "seed", "snapshot"):
                cfg = node.get("config") or {}
                self.steps[uid] = Step(
                    uid=uid,
                    name=node.get("name", uid),
                    kind=rtype,
                    package=node.get("package_name", ""),
                    path=node.get("original_file_path", ""),
                    description=node.get("description") or "",
                    materialized=cfg.get("materialized"),
                    meta={**(node.get("meta") or {}), **(cfg.get("meta") or {})},
                    group=node.get("group") or cfg.get("group"),
                    columns=list((node.get("columns") or {}).keys()),
                    raw_code=node.get("raw_code") or node.get("raw_sql") or "",
                    fqn=list(node.get("fqn") or []),
                    database=node.get("database"),
                    schema=node.get("schema"),
                    identifier=node.get("alias") or node.get("name"),
                )
            elif rtype == "test":
                cfg = node.get("config") or {}
                tmeta = node.get("test_metadata") or {}
                deps = (node.get("depends_on") or {}).get("nodes") or []
                attached = node.get("attached_node")
                self.tests[uid] = DbtTest(
                    uid=uid,
                    name=node.get("name", uid),
                    attached_to=[attached] if attached else list(deps),
                    column=node.get("column_name"),
                    test_type=tmeta.get("name") or "singular",
                    kwargs=tmeta.get("kwargs") or {},
                    path=node.get("original_file_path", ""),
                    meta={**(node.get("meta") or {}), **(cfg.get("meta") or {})},
                    severity=str(cfg.get("severity") or "error").lower(),
                    description=node.get("description") or "",
                )
        for uid, src in manifest.get("sources", {}).items():
            cfg = src.get("config") or {}
            self.steps[uid] = Step(
                uid=uid,
                name=f"{src.get('source_name')}.{src.get('name')}",
                kind="source",
                package=src.get("package_name", ""),
                path=src.get("original_file_path", ""),
                description=src.get("description") or src.get("source_description") or "",
                meta={**(src.get("source_meta") or {}), **(src.get("meta") or {}), **(cfg.get("meta") or {})},
                columns=list((src.get("columns") or {}).keys()),
                loaded_at_field=src.get("loaded_at_field") or cfg.get("loaded_at_field"),
                source_name=src.get("source_name"),
                table_name=src.get("name"),
                fqn=list(src.get("fqn") or []),
                database=src.get("database"),
                schema=src.get("schema"),
                identifier=src.get("identifier") or src.get("name"),
            )
        for uid, exp in manifest.get("exposures", {}).items():
            self.steps[uid] = Step(
                uid=uid,
                name=exp.get("name", uid),
                kind="exposure",
                package=exp.get("package_name", ""),
                path=exp.get("original_file_path", ""),
                description=exp.get("description") or "",
                meta={**(exp.get("meta") or {}), **((exp.get("config") or {}).get("meta") or {})},
                owner=exp.get("owner") or None,
                label=exp.get("label"),
                exposure_type=exp.get("type"),
                url=exp.get("url"),
                fqn=list(exp.get("fqn") or []),
            )
        self.groups: dict[str, dict[str, Any]] = {
            g.get("name", k): g for k, g in (manifest.get("groups") or {}).items()
        }

        for uid in self.steps:
            self.parents[uid] = []
            self.children.setdefault(uid, [])
        all_nodes = {**manifest.get("nodes", {}), **manifest.get("exposures", {})}
        for uid in self.steps:
            raw = all_nodes.get(uid) or {}
            for parent in (raw.get("depends_on") or {}).get("nodes") or []:
                if parent in self.steps and parent not in self.parents[uid]:
                    self.parents[uid].append(parent)
                    self.children.setdefault(parent, []).append(uid)
        for tuid, test in self.tests.items():
            for target in test.attached_to:
                self.tests_on.setdefault(target, []).append(tuid)

        self._topo = self._topological_order()
        self._topo_index = {uid: i for i, uid in enumerate(self._topo)}
        self.depth = self._depths()

    # ---- lookups -------------------------------------------------------------
    def resolve(self, ref: str) -> str:
        """Turn a name people write (orders, raw_payments, stripe.payments) into a dbt unique_id."""
        ref = str(ref).strip()
        if ref in self.steps:
            return ref
        for prefix in ("source:", "exposure:", "model:", "seed:", "snapshot:"):
            if ref.startswith(prefix):
                kind = prefix[:-1]
                hits = [s.uid for s in self.steps.values() if s.kind == kind and ref[len(prefix):] in (s.name, s.label)]
                if len(hits) == 1:
                    return hits[0]
        exact = [s for s in self.steps.values() if s.name == ref and s.kind != "exposure"]
        if exact:
            exact.sort(key=lambda s: (s.package != self.root_package, ("model", "seed", "snapshot", "source").index(s.kind)))
            return exact[0].uid
        exposures = [s for s in self.steps.values() if s.kind == "exposure" and ref in (s.name, s.label)]
        if exposures:
            return exposures[0].uid
        tables = [s for s in self.steps.values() if s.kind == "source" and s.table_name == ref]
        if len(tables) == 1:
            return tables[0].uid
        names = sorted({s.name for s in self.steps.values()})
        raise UnknownStep(ref, difflib.get_close_matches(ref, names, n=3, cutoff=0.6))

    def find(self, ref: str) -> Step | None:
        try:
            return self.steps[self.resolve(ref)]
        except UnknownStep:
            return None

    def test_by_name(self, name: str) -> DbtTest | None:
        if name in self.tests:
            return self.tests[name]
        hits = [t for t in self.tests.values() if t.name == name]
        if hits:
            hits.sort(key=lambda t: not t.uid.startswith(f"test.{self.root_package}."))
            return hits[0]
        return None

    def test_names(self) -> list[str]:
        return sorted(t.name for t in self.tests.values())

    # ---- flow ----------------------------------------------------------------
    def _walk(self, start: str, edges: dict[str, list[str]]) -> set[str]:
        seen: set[str] = set()
        queue = deque([start])
        while queue:
            cur = queue.popleft()
            for nxt in edges.get(cur, []):
                if nxt not in seen:
                    seen.add(nxt)
                    queue.append(nxt)
        return seen

    def downstream(self, uid: str) -> set[str]:
        return self._walk(uid, self.children)

    def upstream(self, uid: str) -> set[str]:
        return self._walk(uid, self.parents)

    def _topological_order(self) -> list[str]:
        indegree = {uid: len(self.parents.get(uid, [])) for uid in self.steps}
        ready = sorted(uid for uid, d in indegree.items() if d == 0)
        order: list[str] = []
        queue = deque(ready)
        while queue:
            cur = queue.popleft()
            order.append(cur)
            for child in sorted(self.children.get(cur, [])):
                indegree[child] -= 1
                if indegree[child] == 0:
                    queue.append(child)
        if len(order) < len(self.steps):  # cycles shouldn't happen in dbt; keep the rest stable
            order += sorted(set(self.steps) - set(order))
        return order

    def _depths(self) -> dict[str, int]:
        depth: dict[str, int] = {}
        for uid in self._topo:
            parents = self.parents.get(uid, [])
            depth[uid] = 0 if not parents else 1 + max(depth.get(p, 0) for p in parents)
        return depth

    def order_key(self, uid: str) -> int:
        return self._topo_index.get(uid, len(self._topo))

    def line(self, start: str, end: str) -> tuple[list[str], list[str]]:
        """The steps a promise's data passes through, from start to end.

        Returns (main, side): `main` is the longest route from start to end, drawn
        as the promise's line; `side` holds other steps that also sit between them.
        Raises ValueError when data from `start` never reaches `end`.
        """
        if start == end:
            return [start], []
        reachable = self.downstream(start)
        if end not in reachable:
            raise ValueError(
                f"Data from {self.steps[start].name} never reaches {self.steps[end].name} in this project's lineage."
            )
        between = (reachable | {start}) & (self.upstream(end) | {end})
        ordered = sorted(between, key=self.order_key)
        best: dict[str, tuple[int, str | None]] = {start: (0, None)}
        for uid in ordered:
            if uid not in best:
                continue
            for child in self.children.get(uid, []):
                if child in between:
                    cand = (best[uid][0] + 1, uid)
                    if child not in best or cand[0] > best[child][0]:
                        best[child] = cand
        main: list[str] = []
        cur: str | None = end
        while cur is not None:
            main.append(cur)
            cur = best[cur][1]
        main.reverse()
        side = [uid for uid in ordered if uid not in set(main)]
        return main, side

    def owners_of(self, uid: str) -> list[str]:
        """Owners dbt itself records for a step: meta.owner, its group's owner, an exposure's owner."""
        step = self.steps[uid]
        found: list[str] = []
        owner_meta = step.meta.get("owner") or step.meta.get("owners")
        if isinstance(owner_meta, str):
            found.append(owner_meta)
        elif isinstance(owner_meta, list):
            found += [str(o) for o in owner_meta]
        if step.owner:
            label = step.owner.get("email") or step.owner.get("name")
            if label:
                found.append(str(label))
        if step.group and step.group in self.groups:
            g_owner = self.groups[step.group].get("owner") or {}
            label = g_owner.get("email") or g_owner.get("name")
            if label:
                found.append(f"{label} (group {step.group})")
        return list(dict.fromkeys(found))
