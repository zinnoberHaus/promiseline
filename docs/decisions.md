# Decisions

The choices behind Promiseline, and why. Newest last.

## 1. Promises are files in the dbt project

One YAML file per promise, in `promises/`. They're reviewed in pull requests and versioned with the code they describe. No database, no account.

## 2. Checks become singular dbt tests

Each check is written to `tests/promiseline/<name>.sql`, a singular dbt test with `severity`, a `promiseline` tag and a `meta.promiseline` block (promise id, check, step, type and a fingerprint of the promise). Generic tests would need a package or macros in your project; singular tests need nothing. Delete Promiseline and the tests still run.

## 3. Reuse dbt's own tests where they exist

`has_match` and `only_values` call dbt's `relationships` and `accepted_values` tests through `adapter.dispatch`, so they behave exactly like dbt's, on every adapter. Only the checks dbt Core lacks (`same_rows`, `same_total`, `never_empty`, `arrives_by`) are written out, using `ref`, `source` and dbt's cross-database macros.

## 4. Approval is read from Git, not from the file

The file can't vouch for itself: anyone can type `status: approved`. Promiseline finds the commit that first gave the file its current approved content and checks that its author is the owner, that no AI agent co-authored it and that it isn't a bot. Owners who don't use Git can approve the pull request instead (`--github`). A Git author email is easy to fake, so `require_signed` and protected branches are there for teams that need more.

## 5. Changing what a promise means voids its approval

A fingerprint covers everything except `status`, `approved` and `drafted_by`. Change the sentence, owner, steps, checks or rules and the owner has to approve again; comments and formatting don't matter. Generated tests carry the fingerprint, so a test written for an older version shows as out of date.

## 6. AI drafts, people approve

`promiseline approve` refuses to run in an AI agent's session or without a terminal. The MCP server has no approve tool and can't edit a promise that isn't a draft. Commits co-authored by AI agents don't count as approvals. Names alone aren't treated as AI, because people are called Claude and Devin too: the check uses the tools' addresses and bot markers.

## 7. One status per promise

Broken beats Late, Late beats Unchecked, Unchecked beats Kept. A promise is Broken at the first step on its line where a check failed or a model didn't build. Drafts and approvals that don't count are shown, never counted.

## 8. Unchecked is a status, not a footnote

A step on the line with no check is drawn dashed, and the promise can't be Kept while one exists. That's the point of drawing the line: the gap nobody checks is where promises break unseen.

## 9. "Problems caught" is labelled an estimate

It counts failed checks in the dbt runs this machine has seen, from a local history of the last 60 runs in `.promiseline/runs.jsonl` (ignored by Git). It can't see runs elsewhere, so it says so.

## 10. Late means "rebuilt between midnight and the deadline"

A deadline like `07:00 America/New_York` is met when a successful build of the end table finished between local midnight and 07:00. dbt's own source freshness results also make a promise Late.

## 11. The report is one file with no network

A single HTML file with the data embedded, a strict Content-Security-Policy and no external requests. It works offline, from a CI artifact or an email, and on a phone.

## 12. YAML is read the way people write it

`on:` stays a key and `yes` stays a word (YAML 1.2 booleans only). Promiseline edits files as text, so comments and layout survive `approve`.

## 13. Small dependencies, no tracking

Python 3.10+ and PyYAML. The MCP server is an optional extra. No telemetry, and dbt's own anonymous stats are turned off when Promiseline runs `dbt parse`.

## 14. Scan drafts at most five

A first review should take minutes. Scan ranks the tables people most likely rely on (exposures, marts, money columns, tests) and drafts from what the project already has: relationships, accepted values, unique keys and measures.

## 15. The demo plays its owners with a script

The demo needs approved promises to show anything. A script plays made-up owners (Dana Lee, Ari Chen, Mo Patel) and approves in their commits, and every demo page says so.

## 16. Name and trademarks

The product name doesn't include "dbt". dbt is written in lowercase, with ™ on first mention, the dbt Labs trademark notice, and no dbt logo.
