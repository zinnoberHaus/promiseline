# Changelog

## 0.1.0 (unreleased)

First version.

- Promise files in `promises/`, with a plain-English sentence, an owner, the line from `starts_at` to `ends_at`, checks and rules for AI agents.
- `promiseline scan` drafts up to five promises from what a dbt project already has.
- `promiseline approve`: the owner approves in their own commit; approvals are verified from Git history (and optionally from the owner's pull request review).
- Checks become ordinary singular dbt tests in `tests/promiseline/`: `same_rows`, `same_total`, `has_match`, `only_values`, `never_empty`, `arrives_by`, or a pointer to an existing dbt test.
- Kept, Broken, Late and Unchecked from dbt's run results, source freshness and a deadline.
- A self-contained HTML report with each promise's line, readable on a phone.
- For AI agents: an MCP server, a skill file, `promiseline context`, and an Agents Schema export.
