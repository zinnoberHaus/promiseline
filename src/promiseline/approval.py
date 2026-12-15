"""Who approved a promise, and whether that approval counts.

In the free tool an approval counts only when the owner's own Git commit added it,
or the owner approved the pull request that added it (checked through GitHub's API,
only when you ask for it). A file that merely *says* `status: approved` counts for
nothing: an AI agent can write that line, but it can't be the owner.

The rules, for each promise whose file says `status: approved`:

1. The file is committed: no uncommitted change to its status, approval or meaning.
2. Walk the file's Git history back to the commit that first reached its current
   state (same status, same approved block, same meaning). That commit added the
   approval.
3. The commit's author is the owner (by email, or an alias in promiseline.yml),
   and the commit wasn't co-authored by an AI agent (a `Co-authored-by:` trailer
   naming Claude, Copilot, Cursor, Codex, Aider, Gemini, Devin and so on).
   Or: with `--github`, the owner approved a pull request containing that change.
4. Optional (`require_signed: true` in promiseline.yml): the commit is signed with a
   key Git trusts.
"""

from __future__ import annotations

import base64
import json
import os
import re
import subprocess
import sys
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from promiseline import promise as pm
from promiseline import yamlio
from promiseline.project import Project

# Signs that a commit was made by, or with, an AI tool. Addresses and bot markers are reliable.
AI_ADDRESS_PATTERNS = [
    r"@anthropic\.com",
    r"@openai\.com",
    r"@cursor\.(com|sh)",
    r"cursoragent",
    r"copilot",
    r"@ampcode\.com",
    r"aider\.chat",
    r"\(aider\)",
    r"codeium",
    r"windsurf",
    r"devin-ai",
    r"gemini-code-assist",
    r"\[bot\]",
]
# Tool names are also people's names (Claude, Devin), so a name alone only counts in a
# co-author trailer with no address or a no-reply address.
AI_NAME_PATTERNS = [r"\bclaude\b", r"\bcodex\b", r"\bgemini\b", r"\bdevin\b", r"\baider\b", r"\bcursor\b", r"\bjules\b"]

AGENT_ENV_VARS = (
    "CLAUDECODE",
    "CLAUDE_CODE_ENTRYPOINT",
    "CLAUDE_AGENT_SDK_VERSION",
    "CODEX_SANDBOX",
    "CODEX_SANDBOX_NETWORK_DISABLED",
    "CURSOR_AGENT",
    "GEMINI_CLI",
    "AIDER_MODEL",
    "OPENCODE",
)


@dataclass
class Verdict:
    counts: bool
    reason: str  # plain English, shown to people
    via: str = ""  # "commit" or "review"
    commit: str | None = None
    author_name: str | None = None
    author_email: str | None = None
    when: str | None = None
    review_url: str | None = None
    details: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "counts": self.counts,
            "reason": self.reason,
            "via": self.via,
            "commit": self.commit,
            "author_name": self.author_name,
            "author_email": self.author_email,
            "when": self.when,
            "review_url": self.review_url,
        }


def _git(root: Path, *args: str, check: bool = False) -> subprocess.CompletedProcess[str]:
    return subprocess.run(["git", *args], cwd=root, capture_output=True, text=True, check=check)


def git_toplevel(path: Path) -> Path | None:
    res = _git(path, "rev-parse", "--show-toplevel")
    if res.returncode != 0:
        return None
    return Path(res.stdout.strip())


def _is_ai(who: str) -> bool:
    return any(re.search(p, who, re.I) for p in AI_ADDRESS_PATTERNS)


def ai_coauthors(message: str) -> list[str]:
    found = []
    for line in message.splitlines():
        m = re.match(r"^\s*co-authored-by:\s*(.+)$", line, re.I)
        if not m:
            continue
        who = m.group(1).strip()
        email = re.search(r"<([^>]*)>", who)
        no_reply = not email or not email.group(1).strip() or re.search(r"no-?reply", email.group(1), re.I)
        if _is_ai(who) or (no_reply and any(re.search(p, who, re.I) for p in AI_NAME_PATTERNS)):
            found.append(who)
    return found


def looks_like_ai_author(name: str, email: str) -> bool:
    return _is_ai(f"{name} <{email}>")


def people(project: Project) -> list[dict[str, Any]]:
    raw = project.config.get("people") or []
    return [p for p in raw if isinstance(p, dict)]


def owner_emails(project: Project, owner: str) -> set[str]:
    emails = {owner.strip().lower()} if owner else set()
    for person in people(project):
        listed = {str(e).strip().lower() for e in (person.get("emails") or [])}
        if person.get("email"):
            listed.add(str(person["email"]).strip().lower())
        if emails & listed:
            emails |= listed
    return emails


def owner_github_logins(project: Project, owner: str) -> set[str]:
    emails = owner_emails(project, owner)
    logins: set[str] = set()
    for person in people(project):
        listed = {str(e).strip().lower() for e in (person.get("emails") or [])}
        if person.get("email"):
            listed.add(str(person["email"]).strip().lower())
        if emails & listed and person.get("github"):
            logins.add(str(person["github"]).lstrip("@").lower())
    return logins


@dataclass
class _Commit:
    sha: str
    author_name: str
    author_email: str
    committer_email: str
    date: str
    message: str
    path: str
    signature: str


def _history(repo: Path, rel_path: str) -> list[_Commit]:
    fmt = "%x1e%H%x1f%an%x1f%ae%x1f%ce%x1f%aI%x1f%G?%x1f%B%x1f"
    res = _git(repo, "log", "--follow", f"--format={fmt}", "--name-only", "--", rel_path)
    if res.returncode != 0:
        return []
    commits: list[_Commit] = []
    for chunk in res.stdout.split("\x1e"):
        if not chunk.strip():
            continue
        parts = chunk.split("\x1f")
        if len(parts) < 8:
            continue
        sha, an, ae, ce, date, sig, body, tail = parts[:8]
        names = [ln.strip() for ln in tail.strip().splitlines() if ln.strip()]
        commits.append(
            _Commit(
                sha=sha.strip(),
                author_name=an,
                author_email=ae,
                committer_email=ce,
                date=date,
                message=body,
                path=names[-1] if names else rel_path,
                signature=sig,
            )
        )
    return commits


def _content_at(repo: Path, sha: str, path: str) -> str | None:
    res = _git(repo, "show", f"{sha}:{path}")
    return res.stdout if res.returncode == 0 else None


def _state_of(text: str | None) -> tuple[str, str, str] | None:
    if text is None:
        return None
    try:
        data = yamlio.load(text)
    except Exception:  # noqa: BLE001
        return None
    if not isinstance(data, dict):
        return None
    return pm.approval_state(data)


def verify(project: Project, promise: pm.Promise, github: bool = False) -> Verdict:
    """Does this promise's approval count? Never raises; explains itself instead."""
    if promise.status != "approved":
        return Verdict(False, "Not approved yet.")
    if promise.problems:
        return Verdict(False, "The file has problems to fix before its approval can count.")
    owner = promise.owner
    if not owner:
        return Verdict(False, "There's no owner, so no one can have approved it.")
    repo = git_toplevel(project.root)
    if repo is None:
        return Verdict(
            False,
            "This dbt project isn't in a Git repository, so Promiseline can't see who approved the promise. "
            "Approvals count only when the owner's own commit or review added them.",
        )
    try:
        rel = promise.path.resolve().relative_to(repo.resolve()).as_posix()
    except ValueError:
        return Verdict(False, "The promise file is outside the Git repository.")

    current = pm.approval_state(promise.data)
    status = _git(repo, "status", "--porcelain", "--", rel).stdout.strip()
    head_text = _content_at(repo, "HEAD", rel)
    if status.startswith("??") or head_text is None:
        return Verdict(False, "The approval isn't committed yet. It counts once the owner commits it.")
    if _state_of(head_text) != current:
        return Verdict(
            False,
            "The file has changes that aren't committed. The approval counts only for what the owner committed.",
        )

    history = _history(repo, rel)
    if not history:
        return Verdict(False, "Promiseline couldn't read this file's Git history.")
    added_by: _Commit | None = None
    for commit in history:  # newest first
        if _state_of(_content_at(repo, commit.sha, commit.path)) == current:
            added_by = commit
        else:
            break
    if added_by is None:
        return Verdict(False, "Promiseline couldn't find the commit that approved this promise.")
    shallow = _git(repo, "rev-parse", "--is-shallow-repository").stdout.strip() == "true"
    if shallow and added_by is history[-1]:
        return Verdict(
            False,
            "This is a shallow Git clone, so the commit that approved the promise may be missing. "
            "Fetch the full history (in GitHub Actions: `fetch-depth: 0`).",
        )

    verdict = Verdict(
        False,
        "",
        commit=added_by.sha,
        author_name=added_by.author_name,
        author_email=added_by.author_email,
        when=added_by.date,
    )
    emails = owner_emails(project, owner)
    ai = ai_coauthors(added_by.message)
    by_owner = added_by.author_email.strip().lower() in emails
    bot_author = looks_like_ai_author(added_by.author_name, added_by.author_email)

    if by_owner and not ai and not bot_author:
        if project.config.get("require_signed") and added_by.signature not in ("G", "U"):
            verdict.reason = "promiseline.yml asks for signed approvals, and this commit isn't signed with a trusted key."
            return verdict
        verdict.counts = True
        verdict.via = "commit"
        verdict.reason = f"Approved in {owner}'s own commit {added_by.sha[:7]}."
        return verdict

    if github:
        review = _github_review(project, repo, rel, promise, added_by.sha, current)
        if review:
            verdict.counts = True
            verdict.via = "review"
            verdict.review_url = review["url"]
            verdict.reason = f"Approved by {review['login']} (the owner) in a pull request review."
            return verdict

    if ai:
        verdict.reason = (
            f"The commit that approved it ({added_by.sha[:7]}) was made with an AI agent ({ai[0]}). "
            "Approvals must come from the owner, by hand."
        )
    elif bot_author:
        verdict.reason = f"The commit that approved it ({added_by.sha[:7]}) was made by a bot or agent account."
    else:
        verdict.reason = (
            f"The commit that approved it ({added_by.sha[:7]}) is by {added_by.author_email}, not the owner ({owner}). "
            "The owner approves it by running `promiseline approve`, or by approving the pull request."
        )
    return verdict


def _github_review(
    project: Project, repo: Path, rel: str, promise: pm.Promise, sha: str, current: tuple[str, str, str]
) -> dict[str, str] | None:
    """Look for an approving review by the owner on a pull request that contains `sha`."""
    token = os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN")
    slug = os.environ.get("GITHUB_REPOSITORY") or _github_slug(repo)
    logins = owner_github_logins(project, promise.owner)
    if not token or not slug or not logins:
        return None

    def api(path: str) -> Any:
        req = urllib.request.Request(
            f"https://api.github.com{path}",
            headers={
                "Authorization": f"Bearer {token}",
                "Accept": "application/vnd.github+json",
                "X-GitHub-Api-Version": "2022-11-28",
                "User-Agent": "promiseline",
            },
        )
        with urllib.request.urlopen(req, timeout=20) as resp:  # noqa: S310 - fixed https host
            return json.loads(resp.read().decode("utf-8"))

    try:
        pulls = api(f"/repos/{slug}/commits/{sha}/pulls")
        for pr in pulls or []:
            reviews = api(f"/repos/{slug}/pulls/{pr['number']}/reviews?per_page=100")
            for review in reviews or []:
                login = str((review.get("user") or {}).get("login", "")).lower()
                if review.get("state") != "APPROVED" or login not in logins:
                    continue
                reviewed = review.get("commit_id")
                content = api(f"/repos/{slug}/contents/{rel}?ref={reviewed}")
                text = base64.b64decode(content.get("content", "")).decode("utf-8")
                if _state_of(text) == current:
                    return {"login": login, "url": review.get("html_url") or pr.get("html_url", "")}
    except (urllib.error.URLError, KeyError, ValueError, TimeoutError) as exc:
        print(f"promiseline: couldn't check GitHub reviews ({exc}).", file=sys.stderr)
    return None


def _github_slug(repo: Path) -> str | None:
    url = _git(repo, "remote", "get-url", "origin").stdout.strip()
    m = re.search(r"github\.com[:/]([^/]+/[^/]+?)(?:\.git)?$", url)
    return m.group(1) if m else None


def agent_session() -> str | None:
    """The name of an environment variable that shows an AI agent is running this command."""
    for var in AGENT_ENV_VARS:
        if os.environ.get(var):
            return var
    return None


def git_identity(root: Path) -> tuple[str, str]:
    name = _git(root, "config", "user.name").stdout.strip()
    email = _git(root, "config", "user.email").stdout.strip()
    return name, email


def commit_approval(project: Project, files: list[Path], promise_id: str) -> str:
    """Commit only the approval's files, as the person running the command. Returns the new sha."""
    repo = git_toplevel(project.root)
    if repo is None:
        raise RuntimeError("This dbt project isn't in a Git repository.")
    rels = [str(f.resolve().relative_to(repo.resolve())) for f in files if f.exists()]
    _git(repo, "add", "--", *rels, check=True)
    message = f"Approve promise {promise_id}\n\nPromiseline-Approval: {promise_id}\n"
    res = _git(repo, "commit", "--only", "-m", message, "--", *rels)
    if res.returncode != 0:
        raise RuntimeError((res.stderr or res.stdout).strip() or "git commit failed")
    return _git(repo, "rev-parse", "HEAD").stdout.strip()
