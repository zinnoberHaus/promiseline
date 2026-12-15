"""Who approved a promise is read from Git, never from the file alone."""

from __future__ import annotations

import io

import pytest
from conftest import DATA_TEAM, OWNER, git

from promiseline import approval as ap
from promiseline import cli
from promiseline import promise as pm
from promiseline.project import find_project

AI_TRAILER = "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"


def approve_file(sample, by="Dana Lee", on="2026-12-15"):
    sample.promise_path.write_text(cli.approve_text(sample.promise_path.read_text(), by, on))


def verdict(sample):
    project = find_project(sample.root)
    return ap.verify(project, pm.load_file(sample.promise_path))


def test_owners_own_commit_counts(sample):
    approve_file(sample)
    sha = sample.commit("Approve promise", who=OWNER)
    v = verdict(sample)
    assert v.counts and v.via == "commit" and v.commit == sha
    assert "finance@example.com" in v.reason


def test_someone_else_writing_approved_does_not_count(sample):
    approve_file(sample)
    sample.commit("Approve on Dana's behalf", who=DATA_TEAM)
    v = verdict(sample)
    assert not v.counts
    assert "data@example.com" in v.reason and "not the owner" in v.reason


def test_owner_commit_made_with_an_ai_agent_does_not_count(sample):
    approve_file(sample)
    sample.commit("Approve promise", who=OWNER, extra=AI_TRAILER)
    v = verdict(sample)
    assert not v.counts and "AI agent" in v.reason


def test_bot_author_does_not_count(sample):
    approve_file(sample)
    sample.commit("Approve promise", who=("promise-bot[bot]", "finance@example.com"))
    v = verdict(sample)
    assert not v.counts and "bot" in v.reason


def test_uncommitted_approval_does_not_count(sample):
    approve_file(sample)
    v = verdict(sample)
    assert not v.counts and "aren't committed" in v.reason


def test_changing_the_meaning_after_approval_voids_it(sample):
    approve_file(sample)
    sample.commit("Approve promise", who=OWNER)
    text = sample.promise_path.read_text().replace("Every payment", "Almost every payment")
    sample.promise_path.write_text(text)
    sample.commit("Soften the promise", who=DATA_TEAM)
    v = verdict(sample)
    assert not v.counts and "data@example.com" in v.reason


def test_harmless_edits_by_others_keep_the_approval(sample):
    approve_file(sample)
    sha = sample.commit("Approve promise", who=OWNER)
    sample.promise_path.write_text("# Reviewed in the Q1 audit\n" + sample.promise_path.read_text())
    sample.commit("Add a comment", who=DATA_TEAM)
    v = verdict(sample)
    assert v.counts and v.commit == sha


def test_re_approving_after_a_change_needs_the_owner_again(sample):
    approve_file(sample)
    sample.commit("Approve promise", who=OWNER)
    text = sample.promise_path.read_text().replace("Every payment", "Almost every payment")
    sample.promise_path.write_text(text)
    sample.commit("Soften the promise", who=DATA_TEAM)
    approve_file(sample, on="2026-12-16")
    sample.commit("Approve again", who=OWNER)
    assert verdict(sample).counts


def test_email_aliases_from_promiseline_yml(sample):
    (sample.root / "promiseline.yml").write_text(
        "people:\n  - name: Dana Lee\n    emails: [finance@example.com, dana@home.example]\n")
    sample.commit("Add people")
    approve_file(sample)
    sample.commit("Approve promise", who=("Dana Lee", "dana@home.example"))
    assert verdict(sample).counts


def test_require_signed(sample):
    (sample.root / "promiseline.yml").write_text("require_signed: true\n")
    sample.commit("Require signatures")
    approve_file(sample)
    sample.commit("Approve promise", who=OWNER)
    v = verdict(sample)
    assert not v.counts and "signed" in v.reason


def test_outside_git(tmp_path):
    root = tmp_path / "loose"
    (root / "promises").mkdir(parents=True)
    (root / "dbt_project.yml").write_text("name: loose\n")
    from conftest import PROMISE
    path = root / "promises" / "payments_reach_order_totals.yml"
    path.write_text(cli.approve_text(PROMISE, "Dana Lee", "2026-12-15"))
    v = ap.verify(find_project(root), pm.load_file(path))
    assert not v.counts and "Git repository" in v.reason


def test_ai_trailers_are_recognised():
    msg = "Approve\n\nCo-authored-by: Dana Lee <finance@example.com>\n" + AI_TRAILER + "\n"
    assert ap.ai_coauthors(msg) == ["Claude Opus 5.5 <noreply@anthropic.com>"]
    for trailer in ("Copilot <175728472+Copilot@users.noreply.github.com>", "Cursor Agent <cursoragent@cursor.com>",
                    "Codex <noreply@openai.com>", "Gemini", "Amp <amp@ampcode.com>"):
        assert ap.ai_coauthors(f"x\n\nCo-authored-by: {trailer}"), trailer
    assert not ap.ai_coauthors("x\n\nCo-authored-by: Ana Ruiz <ana@example.com>")
    # people can be called Claude or Devin
    assert not ap.ai_coauthors("x\n\nCo-authored-by: Claude Martin <claude.martin@example.com>")


def test_an_owner_named_claude_can_approve(sample):
    text = sample.promise_path.read_text().replace("owner: finance@example.com", "owner: claude.martin@example.com")
    sample.promise_path.write_text(text)
    sample.commit("Claude owns this one")
    approve_file(sample, by="Claude Martin")
    sample.commit("Approve promise", who=("Claude Martin", "claude.martin@example.com"))
    assert verdict(sample).counts


def test_approve_command_refuses_in_an_agent_session(sample, monkeypatch, capsys):
    monkeypatch.setenv("CLAUDECODE", "1")
    monkeypatch.delenv("PROMISELINE_I_AM_THE_OWNER_TESTING", raising=False)
    code = cli.main(["approve", "payments_reach_order_totals", "--project-dir", str(sample.root)])
    assert code == 3
    assert "AI agent" in capsys.readouterr().err
    assert "status: draft" in sample.promise_path.read_text()


def test_approve_command_needs_a_terminal(sample, monkeypatch, capsys):
    for var in ap.AGENT_ENV_VARS:
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setattr("sys.stdin", io.StringIO("payments_reach_order_totals\n"))
    code = cli.main(["approve", "payments_reach_order_totals", "--project-dir", str(sample.root)])
    assert code == 3
    assert "person at the keyboard" in capsys.readouterr().err


class _Tty(io.StringIO):
    def isatty(self) -> bool:
        return True


def test_approve_command_only_for_the_owner(sample, monkeypatch, capsys):
    for var in ap.AGENT_ENV_VARS:
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setattr("sys.stdin", _Tty(""))
    code = cli.main(["approve", "payments_reach_order_totals", "--project-dir", str(sample.root)])
    assert code == 3
    assert "Only the owner (finance@example.com)" in capsys.readouterr().err


@pytest.mark.parametrize("answer, expected", [("payments_reach_order_totals", 0), ("nope", 1)])
def test_approve_command_end_to_end(sample, monkeypatch, capsys, answer, expected):
    for var in ap.AGENT_ENV_VARS:
        monkeypatch.delenv(var, raising=False)
    git(sample.root, "config", "user.name", OWNER[0])
    git(sample.root, "config", "user.email", OWNER[1])
    monkeypatch.setattr("sys.stdin", _Tty(f"\n\n{answer}\n"))
    monkeypatch.setenv("GIT_AUTHOR_NAME", OWNER[0])
    monkeypatch.setenv("GIT_AUTHOR_EMAIL", OWNER[1])
    monkeypatch.setenv("GIT_COMMITTER_NAME", OWNER[0])
    monkeypatch.setenv("GIT_COMMITTER_EMAIL", OWNER[1])
    code = cli.main(["approve", "payments_reach_order_totals", "--project-dir", str(sample.root)])
    assert code == expected, capsys.readouterr().err
    if expected == 0:
        assert verdict(sample).counts
        generated = sorted(p.name for p in (sample.root / "tests" / "promiseline").glob("*.sql"))
        assert generated == [
            "promise_payments_reach_order_totals__orders__same_total.sql",
            "promise_payments_reach_order_totals__stg_payments__same_rows.sql",
        ]
        assert git(sample.root, "status", "--porcelain") == ""
        log = git(sample.root, "log", "-1", "--format=%an <%ae>%n%B")
        assert log.startswith("Dana Lee <finance@example.com>") and "Promiseline-Approval:" in log
    else:
        assert "status: draft" in sample.promise_path.read_text()
