"""The promise file format: one YAML file per promise in the dbt project's promises/ folder."""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from promiseline import yamlio

STATUSES = ("draft", "approved", "retired")
CHECK_TYPES = ("same_rows", "same_total", "has_match", "only_values", "never_empty", "arrives_by")
REQUIRED = ("promise", "id", "status", "owner", "because", "starts_at", "ends_at", "checks")
KNOWN_KEYS = set(REQUIRED) | {"approved", "deadline", "if_broken", "for_ai", "drafted_by"}
# Fields that don't change what the owner agreed to. Everything else is the promise's meaning.
NOT_MEANING = {"status", "approved", "drafted_by"}

CHECK_PARAMS: dict[str, dict[str, bool]] = {
    # param -> required?
    "same_rows": {"as": True, "key": False},
    "same_total": {"of": True, "as": True, "tolerance": False},
    "has_match": {"column": True, "in": True},
    "only_values": {"column": True, "values": True, "quote": False},
    "never_empty": {},
    "arrives_by": {"field": False, "within": False},
}

ID_PATTERN = re.compile(r"^[a-z][a-z0-9_]{0,79}$")
DEADLINE_PATTERN = re.compile(r"^\s*(\d{1,2}):(\d{2})\s+([A-Za-z_]+(?:/[A-Za-z0-9_+\-]+)*)\s*$")
EMAIL_PATTERN = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


@dataclass
class Check:
    index: int  # 1-based position in the file
    at: str
    say: str
    type: str | None  # one of CHECK_TYPES, or None for an existing dbt test
    test: str | None  # name of an existing dbt test
    params: dict[str, Any] = field(default_factory=dict)

    @property
    def label(self) -> str:
        return self.type or "dbt test"


@dataclass
class Promise:
    path: Path
    text: str
    data: dict[str, Any]
    problems: list[str] = field(default_factory=list)  # the file can't be used as it is
    gaps: list[str] = field(default_factory=list)  # fine for a draft, must be filled before approval

    # convenience accessors -------------------------------------------------
    @property
    def id(self) -> str:
        return str(self.data.get("id") or self.path.stem)

    @property
    def sentence(self) -> str:
        return str(self.data.get("promise") or "").strip()

    @property
    def status(self) -> str:
        return str(self.data.get("status") or "draft").strip().lower()

    @property
    def owner(self) -> str:
        return str(self.data.get("owner") or "").strip()

    @property
    def because(self) -> str:
        return str(self.data.get("because") or "").strip()

    @property
    def starts_at(self) -> str:
        return str(self.data.get("starts_at") or "").strip()

    @property
    def ends_at(self) -> str:
        return str(self.data.get("ends_at") or "").strip()

    @property
    def deadline(self) -> str | None:
        value = self.data.get("deadline")
        return str(value).strip() if value else None

    @property
    def approved(self) -> dict[str, Any] | None:
        value = self.data.get("approved")
        return value if isinstance(value, dict) else None

    @property
    def drafted_by(self) -> str | None:
        value = self.data.get("drafted_by")
        return str(value) if value else None

    @property
    def level(self) -> str:
        ib = self.data.get("if_broken") or {}
        level = str(ib.get("level") or "error").lower() if isinstance(ib, dict) else "error"
        return level if level in ("error", "warn") else "error"

    @property
    def tell(self) -> str | None:
        ib = self.data.get("if_broken") or {}
        return str(ib.get("tell")) if isinstance(ib, dict) and ib.get("tell") else None

    @property
    def for_ai(self) -> list[str]:
        value = self.data.get("for_ai") or []
        if isinstance(value, str):
            return [value]
        return [str(v) for v in value]

    @property
    def checks(self) -> list[Check]:
        out: list[Check] = []
        raw = self.data.get("checks") or []
        if not isinstance(raw, list):
            return out
        for i, item in enumerate(raw, start=1):
            if not isinstance(item, dict):
                continue
            params = {k: v for k, v in item.items() if k not in ("at", "say", "check", "test")}
            ctype = item.get("check")
            out.append(
                Check(
                    index=i,
                    at=str(item.get("at") or "").strip(),
                    say=str(item.get("say") or "").strip(),
                    type=str(ctype).strip() if ctype else None,
                    test=str(item["test"]).strip() if item.get("test") else None,
                    params=params,
                )
            )
        return out

    @property
    def usable(self) -> bool:
        return not self.problems

    def meaning(self) -> dict[str, Any]:
        return {k: v for k, v in self.data.items() if k not in NOT_MEANING}

    def fingerprint(self) -> str:
        return fingerprint(self.data)


def fingerprint(data: dict[str, Any]) -> str:
    """A short hash of everything the owner agrees to when approving."""
    meaning = {k: v for k, v in (data or {}).items() if k not in NOT_MEANING}
    blob = json.dumps(meaning, sort_keys=True, ensure_ascii=False, default=str, separators=(",", ":"))
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()[:16]


def approval_state(data: dict[str, Any]) -> tuple[str, str, str]:
    """What an approval covers: status, the approved block and the meaning."""
    approved = data.get("approved") if isinstance(data.get("approved"), dict) else {}
    return (
        str(data.get("status") or "").strip().lower(),
        json.dumps(approved, sort_keys=True, default=str),
        fingerprint(data),
    )


def _validate(data: Any, path: Path) -> tuple[list[str], list[str]]:
    problems: list[str] = []
    gaps: list[str] = []
    if not isinstance(data, dict):
        return ["The file isn't a set of `key: value` lines."], gaps
    for key in REQUIRED:
        if key not in data:
            if key in ("owner", "because"):
                gaps.append(f"`{key}` is missing.")
            else:
                problems.append(f"`{key}` is missing.")
    status = str(data.get("status") or "").strip().lower()
    if "status" in data and status not in STATUSES:
        problems.append(f"`status` is '{data.get('status')}'; use draft, approved or retired.")
    pid = str(data.get("id") or "")
    if pid and not ID_PATTERN.match(pid):
        problems.append(f"`id` '{pid}' should use lowercase letters, digits and underscores, starting with a letter.")
    if pid and path.stem != pid:
        gaps.append(f"The file is called {path.name} but its id is '{pid}'; name it {pid}.yml.")
    if "promise" in data and not str(data.get("promise") or "").strip():
        problems.append("`promise` is empty: write the promise as one plain sentence.")
    owner = str(data.get("owner") or "").strip()
    if "owner" in data and not owner:
        gaps.append("`owner` is empty: add the email of the person who decides (not the person who codes).")
    elif owner and not EMAIL_PATTERN.match(owner):
        gaps.append(f"`owner` '{owner}' should be an email address, so approvals can be matched to a person.")
    if "because" in data and not str(data.get("because") or "").strip():
        gaps.append("`because` is empty: the owner writes why this promise exists.")
    for key in ("starts_at", "ends_at"):
        if key in data and not str(data.get(key) or "").strip():
            problems.append(f"`{key}` is empty.")
    deadline = data.get("deadline")
    if deadline and not DEADLINE_PATTERN.match(str(deadline)):
        problems.append(f"`deadline` '{deadline}' should look like \"08:00 America/New_York\".")
    ib = data.get("if_broken")
    if ib is not None:
        if not isinstance(ib, dict):
            problems.append("`if_broken` should have `level` (error or warn) and optionally `tell`.")
        elif str(ib.get("level") or "error").lower() not in ("error", "warn"):
            problems.append("`if_broken.level` should be error or warn.")
    for_ai = data.get("for_ai")
    if for_ai is not None and not isinstance(for_ai, (list, str)):
        problems.append("`for_ai` should be a list of short rules.")
    if status == "approved":
        appr = data.get("approved")
        if not isinstance(appr, dict) or not appr.get("by") or not appr.get("on"):
            problems.append("An approved promise needs `approved:` with `by` and `on`.")
    checks = data.get("checks")
    if "checks" in data:
        if not isinstance(checks, list) or not checks:
            problems.append("`checks` should list at least one check.")
        else:
            for i, item in enumerate(checks, start=1):
                where = f"Check {i}"
                if not isinstance(item, dict):
                    problems.append(f"{where} isn't a set of `key: value` lines.")
                    continue
                if not str(item.get("at") or "").strip():
                    problems.append(f"{where} needs `at`: the step it checks.")
                if not str(item.get("say") or "").strip():
                    problems.append(f"{where} needs `say`: what it checks, in one plain sentence.")
                ctype = item.get("check")
                test = item.get("test")
                if ctype and test:
                    problems.append(f"{where} has both `check` and `test`; use one.")
                elif not ctype and not test:
                    problems.append(
                        f"{where} needs `check` (one of {', '.join(CHECK_TYPES)}) or `test` (the name of an existing dbt test)."
                    )
                elif ctype:
                    ctype = str(ctype)
                    if ctype not in CHECK_TYPES:
                        problems.append(
                            f"{where}: '{ctype}' isn't a check Promiseline knows. Use one of {', '.join(CHECK_TYPES)}, "
                            "or `test:` with the name of an existing dbt test."
                        )
                    else:
                        allowed = CHECK_PARAMS[ctype]
                        for param, required in allowed.items():
                            if required and param not in item:
                                problems.append(f"{where} ({ctype}) needs `{param}`.")
                        extra = set(item) - set(allowed) - {"at", "say", "check"}
                        if extra:
                            problems.append(f"{where} ({ctype}) doesn't use {', '.join(sorted('`'+e+'`' for e in extra))}.")
                        if ctype == "only_values" and not isinstance(item.get("values"), list):
                            problems.append(f"{where} (only_values) needs `values` as a list.")
                        if ctype == "same_total" and "tolerance" in item:
                            try:
                                float(item["tolerance"])
                            except (TypeError, ValueError):
                                problems.append(f"{where}: `tolerance` should be a number.")
    unknown = set(data) - KNOWN_KEYS
    if unknown:
        gaps.append(f"Promiseline doesn't use {', '.join(sorted('`'+u+'`' for u in unknown))}; they're kept but ignored.")
    return problems, gaps


def parse(text: str, path: Path) -> Promise:
    try:
        data = yamlio.load(text)
    except Exception as exc:  # noqa: BLE001
        return Promise(path=path, text=text, data={}, problems=[f"This isn't valid YAML: {exc}"])
    problems, gaps = _validate(data, path)
    return Promise(path=path, text=text, data=data if isinstance(data, dict) else {}, problems=problems, gaps=gaps)


def load_file(path: Path) -> Promise:
    return parse(path.read_text(encoding="utf-8"), path)


def load_all(folder: Path) -> list[Promise]:
    if not folder.is_dir():
        return []
    files = sorted([*folder.glob("*.yml"), *folder.glob("*.yaml")])
    promises = [load_file(p) for p in files if not p.name.startswith(("_", "."))]
    seen: dict[str, Path] = {}
    for p in promises:
        if p.id in seen:
            p.problems.append(f"Another file ({seen[p.id].name}) already uses the id '{p.id}'.")
        else:
            seen[p.id] = p.path
    return promises


def _commented(line: str, comment: str, col: int = 28) -> str:
    return line + " " * max(2, col - len(line)) + "# " + comment


def render_draft(d: dict[str, Any], header: list[str] | None = None) -> str:
    """Write a new promise file in the spec's order, with short guiding comments."""
    s = yamlio.scalar
    lines: list[str] = [f"# {h}" if h else "#" for h in (header or [])]
    lines.append(f"promise: {s(d['promise'])}")
    lines.append(f"id: {d['id']}")
    lines.append(_commented(f"status: {d.get('status', 'draft')}", "draft, approved or retired"))
    lines.append(_commented(f"owner: {s(d.get('owner') or '')}", "the person who decides, not the person who codes"))
    lines.append(_commented(f"because: {s(d.get('because') or '')}", "why this promise exists, in the owner's words"))
    if d.get("drafted_by"):
        lines.append(f"drafted_by: {s(d['drafted_by'])}")
    lines.append("")
    lines.append(_commented(f"starts_at: {s(d['starts_at'])}", "where the data comes in"))
    lines.append(_commented(f"ends_at: {s(d['ends_at'])}", "the table or dashboard people rely on"))
    if d.get("deadline"):
        lines.append(f"deadline: {json.dumps(d['deadline'])}")
    lines.append("")
    lines.append("checks:")
    for c in d["checks"]:
        lines.append(f"  - at: {s(c['at'])}")
        lines.append(f"    say: {s(c['say'])}")
        for key, value in c.items():
            if key in ("at", "say"):
                continue
            if isinstance(value, list):
                lines.append(f"    {key}: [{', '.join(s(v) for v in value)}]")
            else:
                lines.append(f"    {key}: {s(value)}")
    lines.append("")
    lines.append("if_broken:")
    lines.append(f"  level: {d.get('level', 'error')}")
    if d.get("tell"):
        lines.append(f"  tell: {s(d['tell'])}")
    if d.get("for_ai"):
        lines.append("")
        lines.append("for_ai:")
        for rule in d["for_ai"]:
            lines.append(f"  - {s(rule)}")
    return "\n".join(lines) + "\n"
