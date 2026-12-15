"""Finding the dbt project and reading dbt's own files.

Promiseline never imports dbt. It reads the files dbt writes (manifest.json,
run_results.json, sources.json) and the project's dbt_project.yml.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from promiseline import yamlio


class ProjectError(Exception):
    """Something about the dbt project that a person needs to fix."""


@dataclass
class Project:
    root: Path
    name: str
    target_dir: Path
    test_dir: Path
    promises_dir: Path
    state_dir: Path
    config: dict[str, Any] = field(default_factory=dict)

    @property
    def manifest_path(self) -> Path:
        return self.target_dir / "manifest.json"

    @property
    def run_results_path(self) -> Path:
        return self.target_dir / "run_results.json"

    @property
    def sources_path(self) -> Path:
        return self.target_dir / "sources.json"

    @property
    def generated_dir(self) -> Path:
        return self.test_dir / "promiseline"

    def rel(self, path: Path) -> str:
        try:
            return path.resolve().relative_to(self.root.resolve()).as_posix()
        except ValueError:
            return str(path)


def _read_dbt_project_yml(path: Path) -> dict[str, Any]:
    text = path.read_text(encoding="utf-8")
    try:
        data = yamlio.load(text)
        if isinstance(data, dict):
            return data
    except Exception:  # noqa: BLE001 - jinja in dbt_project.yml can break YAML; fall back to regex
        pass
    data: dict[str, Any] = {}
    m = re.search(r"^name:\s*['\"]?([A-Za-z0-9_]+)", text, re.M)
    if m:
        data["name"] = m.group(1)
    return data


def find_project(start: Path | str | None = None, target_path: str | None = None) -> Project:
    here = Path(start or os.getcwd()).resolve()
    for candidate in [here, *here.parents]:
        yml = candidate / "dbt_project.yml"
        if yml.is_file():
            data = _read_dbt_project_yml(yml)
            name = str(data.get("name") or candidate.name)
            target = target_path or os.environ.get("DBT_TARGET_PATH") or data.get("target-path") or "target"
            test_paths = data.get("test-paths") or data.get("test_paths") or ["tests"]
            if isinstance(test_paths, str):
                test_paths = [test_paths]
            config = {}
            cfg_file = candidate / "promiseline.yml"
            if cfg_file.is_file():
                loaded = yamlio.load(cfg_file.read_text(encoding="utf-8"))
                if isinstance(loaded, dict):
                    config = loaded
            target_dir = Path(target)
            if not target_dir.is_absolute():
                target_dir = candidate / target_dir
            return Project(
                root=candidate,
                name=name,
                target_dir=target_dir,
                test_dir=candidate / str(test_paths[0]),
                promises_dir=candidate / "promises",
                state_dir=candidate / ".promiseline",
                config=config,
            )
    raise ProjectError(
        f"No dbt project here. Promiseline looks for dbt_project.yml in {here} and the folders above it. "
        "Run it inside a dbt project, or pass --project-dir."
    )


def read_json(path: Path) -> dict[str, Any] | None:
    if not path.is_file():
        return None
    with path.open(encoding="utf-8") as fh:
        return json.load(fh)


def dbt_executable() -> str | None:
    return os.environ.get("PROMISELINE_DBT") or shutil.which("dbt")


def run_dbt(project: Project, args: list[str]) -> subprocess.CompletedProcess[str]:
    exe = dbt_executable()
    if not exe:
        raise ProjectError("dbt isn't installed here, so Promiseline can't run it. Install dbt, then try again.")
    env = dict(os.environ)
    # Promiseline adds no tracking of its own and turns dbt's off for the runs it starts.
    env.setdefault("DBT_SEND_ANONYMOUS_USAGE_STATS", "false")
    cmd = [exe, *args]
    if (project.root / "profiles.yml").is_file() and "--profiles-dir" not in args and not env.get("DBT_PROFILES_DIR"):
        cmd += ["--profiles-dir", str(project.root)]
    return subprocess.run(cmd, cwd=project.root, env=env, capture_output=True, text=True)


def load_manifest(project: Project, parse_if_missing: bool = True) -> dict[str, Any]:
    manifest = read_json(project.manifest_path)
    if manifest is None and parse_if_missing and dbt_executable():
        result = run_dbt(project, ["parse"])
        if result.returncode != 0:
            tail = "\n".join((result.stdout + result.stderr).strip().splitlines()[-12:])
            raise ProjectError(f"`dbt parse` failed, so there's no manifest to read:\n{tail}")
        manifest = read_json(project.manifest_path)
    if manifest is None:
        raise ProjectError(
            f"No {project.rel(project.manifest_path)} yet. Run `dbt parse` (or `dbt build`) in this project first."
        )
    return manifest


def load_run_results(project: Project) -> dict[str, Any] | None:
    return read_json(project.run_results_path)


def load_sources(project: Project) -> dict[str, Any] | None:
    """dbt's latest source freshness results: sources.json, or freshness.json where a dbt version writes that."""
    found = [r for r in (read_json(project.sources_path), read_json(project.target_dir / "freshness.json")) if r]
    if not found:
        return None
    return max(found, key=lambda r: str((r.get("metadata") or {}).get("generated_at") or ""))
