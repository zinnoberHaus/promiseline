# Promiseline

Write down what your data must always do, in plain English, and who decided it. Promiseline turns each promise into ordinary dbt™ tests at every step the data passes through, shows the steps nobody checks, and gives AI agents the rules people approved.

```yaml
promise: Every payment shows up in the order totals finance reports.
owner: finance@example.com
starts_at: raw_payments
ends_at: orders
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
```

**[See the demo →](https://promiseline-demo.vercel.app)** On dbt's sample project, one payment for an order that doesn't exist leaves all 20 of the project's own tests passing. Promiseline reports the promise **Broken at orders**.

- **Works with the dbt project you have.** Checks become `.sql` files in `tests/promiseline/` that run with `dbt build`, like any other test. Uninstall Promiseline and they keep working.
- **People approve, not AI.** Anyone, or any AI agent, can draft a promise. It counts only after its owner approves it in their own Git commit or pull request review. Promiseline checks the history and ignores approvals written by anyone else or made with an AI agent.
- **Nothing leaves your machine.** Promiseline reads dbt's artifacts in `target/`. It never connects to your warehouse, never reads table rows, and has no usage tracking.
- **Readable on a phone.** The report is one HTML file. Each promise shows its line, from where the data comes in to the table people rely on, and marks where it broke or what nobody checks.

Promiseline is an independent open-source project (Apache-2.0). It isn't affiliated with or endorsed by dbt Labs.

## Contents

- [Install](#install)
- [Five minutes on your project](#five-minutes-on-your-project)
- [The promise file](#the-promise-file)
- [Checks](#checks)
- [Kept, Broken, Late, Unchecked](#kept-broken-late-unchecked)
- [How approvals work](#how-approvals-work)
- [In CI](#in-ci)
- [AI agents](#ai-agents)
- [Commands](#commands)
- [Privacy](#privacy)
- [Removing Promiseline](#removing-promiseline)
- [dbt versions](#dbt-versions)
- [Design notes](#design-notes)
- [Development](#development)
- [Trademarks](#trademarks)

## Install

Promiseline needs Python 3.10+ and a dbt project. It isn't on PyPI yet, so install it from GitHub:

```sh
pipx install git+https://github.com/zinnoberHaus/promiseline
# or
uv tool install git+https://github.com/zinnoberHaus/promiseline
```

For the MCP server for AI agents, add the `mcp` extra:

```sh
pipx install "promiseline[mcp] @ git+https://github.com/zinnoberHaus/promiseline"
```

## Five minutes on your project

```sh
cd your-dbt-project
dbt build            # or dbt parse: Promiseline reads what dbt writes to target/
promiseline
```

The first run drafts up to five promises from what the project already has: its tests, its relationships, its accepted values, and the columns that look like money. It writes them to `promises/` and opens the report. Drafts count for nothing yet.

Then, for each draft:

1. **Edit it.** Make the sentence say what people actually rely on. Put the email of the person who decides in `owner`.
2. **The owner approves it.** In their own terminal, the owner runs:
   ```sh
   promiseline approve payments_reach_order_totals
   ```
   They read the promise, keep or rewrite the sentence, say why it exists, and type its id back. Promiseline records who, when and why, writes the dbt tests, and commits both as them. Owners who don't use a terminal can approve the pull request instead (see [How approvals work](#how-approvals-work)).
3. **Run dbt.** `dbt build` runs the new tests with the rest.
4. **Look.** `promiseline` (or `promiseline status`) shows each promise Kept, Broken, Late or Unchecked.

## The promise file

One promise per file, in `promises/<id>.yml`. Print a complete example with `promiseline example`.

| Field | | What it says |
|---|---|---|
| `promise` | required | The sentence, in plain English. |
| `id` | required | Lowercase letters, digits and underscores. Also the file name. |
| `status` | required | `draft`, `approved` or `retired`. Only the owner's approval makes `approved` count. |
| `owner` | required to approve | The email of the person who decides. Not necessarily the person who writes the SQL. |
| `because` | required to approve | Why the promise exists. |
| `starts_at` | required | Where the data comes in: a source (`stripe.payments`), seed or model. |
| `ends_at` | required | The table, or dbt exposure (dashboard), that people rely on. |
| `checks` | required | The checks along the way, below. |
| `deadline` | optional | `07:00 America/New_York`: the end table must be rebuilt between local midnight and then. |
| `if_broken` | optional | `level: error` or `warn` (the dbt test severity), and `tell:` who to tell. |
| `for_ai` | optional | Rules AI agents follow while this promise is in force. |
| `approved` | written by `approve` | `by` and `on`. Never write it by hand: it counts only when the owner's commit added it. |
| `drafted_by` | written by drafts | Who drafted it: `promiseline scan`, or an AI agent. |

Promiseline draws the promise's **line** from dbt's lineage: every step between `starts_at` and `ends_at`. A step on the line with no check is shown dashed: nobody checks it.

Changing what a promise means (the sentence, owner, steps, checks or rules) voids its approval until the owner approves it again. Comments and formatting don't.

## Checks

Each check sits at one step on the line (`at:`) and says in plain words what it checks (`say:`). Promiseline writes each one as a singular dbt test in `tests/promiseline/`, using only dbt's own macros.

| `check:` | Fails when | Settings |
|---|---|---|
| `same_rows` | This step has a different number of rows than `as`. | `as`: the step to compare with. `key`: also fail on duplicate keys. |
| `same_total` | The sum of `of` here differs from the sum in `as`. | `of`: the column. `as`: a step, or `step.column`. `tolerance`: an allowed difference. |
| `has_match` | A value in `column` has no match in `in`. Uses dbt's `relationships` test. | `column`, `in`: a step, or `step.column`. |
| `only_values` | `column` has a value that isn't listed. Uses dbt's `accepted_values` test. | `column`, `values`, `quote`. |
| `never_empty` | The step has no rows. | |
| `arrives_by` | The newest row is older than `within`. | `field`: defaults to the source's `loaded_at_field`. `within`: e.g. `26 hours`. |

A check can also point to a dbt test the project already has, instead of `check:`:

```yaml
  - at: orders
    say: Every order has one row.
    test: unique_orders_order_id
```

## Kept, Broken, Late, Unchecked

After each dbt run, Promiseline reads `target/run_results.json` and gives every approved promise one status:

- **Broken**: a check failed, or a step on the line didn't build. The report shows where: the first step on the line where it failed.
- **Late**: the end table wasn't rebuilt between local midnight and the `deadline`, or dbt's source freshness says a source on the line is late.
- **Unchecked**: everything that ran passed, but a step on the line has no check, or a check didn't run (not generated yet, out of date, or skipped by dbt).
- **Kept**: every check ran and passed, and it arrived on time.

Drafts, and approvals that don't count, are shown but never counted. The report's top strip shows how many promises are kept, problems caught (an estimate, from the runs this machine has seen) and steps nobody checks. Click or tap any of them for how it's counted.

When dbt reuses an earlier result instead of running a test, or skips it, the report says when the check last actually ran. Promiseline keeps a short history of runs in `.promiseline/runs.jsonl` (the last 60) for this. It's ignored by Git and never leaves the machine.

## How approvals work

A promise counts only when its approval was added by its owner. Promiseline checks this in the file's Git history, not in the file:

1. It finds the commit where the file first reached its current approved content.
2. That commit's author must be the owner (`owner:`, or one of their other emails in `promiseline.yml`).
3. The commit must not be made with an AI agent (no `Co-authored-by:` trailer from Claude Code, Copilot, Cursor, Codex, Gemini, Aider, Amp and others) or by a bot account.
4. The approval must be committed: an approval that only exists on your disk doesn't count.

`promiseline approve` refuses to run inside an AI agent's session or from a script, and only runs for the owner.

**Approving without a terminal.** With `--github` (on `status`, `generate`, `verify` and `report`, with a `GITHUB_TOKEN`), an approving review by the owner on the pull request that added the approval also counts. Map owners to GitHub logins in `promiseline.yml`:

```yaml
people:
  - name: Dana Lee
    emails: [finance@example.com, dana@home.example]
    github: danalee
require_signed: false   # true: the approving commit must also carry a trusted signature
```

**What this does and doesn't prove.** A Git author email is easy to set to anything, so on its own this stops accidents and honest mistakes, not a determined colleague. Where that matters, protect `main` with required reviews and use `--github`, or set `require_signed: true` with commit signing. The agent-session check is a guardrail for well-behaved tools, not security.

## In CI

```yaml
# .github/workflows/promises.yml
on: pull_request
jobs:
  promises:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
        with: { fetch-depth: 0 }   # approvals are read from Git history
      - uses: actions/setup-python@v5
        with: { python-version: "3.12" }
      - run: pip install dbt-duckdb git+https://github.com/zinnoberHaus/promiseline   # your dbt adapter
      - run: dbt parse
      - run: promiseline verify --github
        env: { GITHUB_TOKEN: "${{ secrets.GITHUB_TOKEN }}" }
```

`verify` fails when an approval wasn't made by its owner, or when `tests/promiseline/` doesn't match the approved promises. After `dbt build`, `promiseline status --fail-on broken,late` fails the job when a promise is broken or late.

## AI agents

Agents get the approved promises, follow their `for_ai` rules, and can draft promises, never approve them.

**MCP server** (stdio, needs the `mcp` extra). For Claude Code:

```sh
claude mcp add promiseline -- promiseline mcp --project-dir /path/to/your/dbt/project
```

Other MCP clients take the same command: `promiseline mcp --project-dir <path>`. The tools:

| Tool | Does |
|---|---|
| `promises_for(table)` | The promises touching a table, their status, owner and `for_ai` rules. |
| `list_promises()` | Every promise and its status. |
| `get_promise(id)` | One promise in full. |
| `what_breaks_if_changed(step)` | The promises, owners and dashboards downstream of a step. |
| `who_owns(step)` | The owners of the promises on a step, and owners recorded in dbt. |
| `draft_promise(...)` | Writes a new draft. It can't approve, and can't change a promise that isn't a draft. |

**Skill file.** `promiseline skill` prints a short skill that tells agents to read the promises before changing a model or quoting a number. `promiseline skill --install .claude/skills` installs it for Claude Code. In a dbt v2 project or package, `promiseline skill --install skills` puts it in `skills/promiseline/SKILL.md`.

**Without MCP.** `promiseline context orders` prints the same context as Markdown, for any agent that can run a command.

**Agents Schema.** `promiseline agents-schema --out <folder>` writes each approved promise as a skill file with `uses: tables` front matter, for tools that load skills by the tables they touch. Run it again after each dbt run.

## Commands

| Command | Does |
|---|---|
| `promiseline` | Drafts promises if there are none, checks them, opens the report. |
| `promiseline scan` | Drafts up to five promises from the project. `--dry-run` prints them. Never touches approved ones. |
| `promiseline approve <id>` | The owner approves a promise. |
| `promiseline generate` | Writes the dbt tests for approved promises. `--check` only checks they're up to date. |
| `promiseline status` | Kept, Broken, Late or Unchecked. `--json`, `--fail-on broken,late`. |
| `promiseline report` | Writes the HTML report (default `target/promiseline/index.html`). |
| `promiseline context <table>` | The approved promises on a table, for an AI agent. |
| `promiseline verify` | For CI: approvals were made by their owners, and the tests match. |
| `promiseline mcp` | The MCP server for AI agents. |
| `promiseline agents-schema` | Writes Agents Schema skill files. |
| `promiseline skill` | Prints or installs the skill file. |
| `promiseline example` | Prints an example promise. |

Commands that read a dbt project take `--project-dir` and `--target-path`.

## Privacy

- Promiseline reads your promise files and dbt's artifacts in `target/` (`manifest.json`, `run_results.json`, `sources.json`, `catalog.json`). It never connects to your warehouse and never reads table rows.
- It sends nothing anywhere, and there's no usage tracking. The only network call is the optional `--github` check, which asks GitHub's API about pull request reviews with your token.
- When it runs `dbt parse` for you, it turns dbt's own anonymous usage stats off for that run.
- The report is one self-contained HTML file with no external requests. It holds your promises, step names and check SQL, so share it like you'd share your dbt code.

## Removing Promiseline

1. Delete `promises/`, `promiseline.yml` and `.promiseline/`.
2. Delete `tests/promiseline/`, or keep it: the tests in it are ordinary dbt tests that need nothing from Promiseline.
3. `pipx uninstall promiseline`.

Your project is a normal dbt project again. Promiseline never edits your models, `dbt_project.yml` or `packages.yml`.

## dbt versions

Promiseline reads dbt's artifacts instead of importing dbt. It's built for manifest v12 and run results v6, which dbt Core 1.8 and later write, and dbt v2 writes the same formats. If something doesn't read right on your version, please open an issue. Generated tests use only dbt's built-in macros (`ref`, `source`, `config`, `dbt.dateadd`, and the `relationships` and `accepted_values` tests), so they run on any adapter.

## Design notes

[docs/decisions.md](docs/decisions.md) records the choices behind Promiseline and why. [docs/dbt-coverage.md](docs/dbt-coverage.md) compares what dbt already does with what Promiseline adds.

## Development

```sh
uv venv && uv pip install -e ".[dev,mcp]"
.venv/bin/pytest           # unit tests
.venv/bin/ruff check src tests scripts
```

The end-to-end check runs Promiseline on dbt's sample project ([jaffle_shop_duckdb](https://github.com/dbt-labs/jaffle_shop_duckdb)) and asserts every "Done means" condition, including the broken payment. It also builds the demo in `site/`:

```sh
uv pip install dbt-duckdb
.venv/bin/python scripts/sample_project.py --dbt .venv/bin/dbt --reports site
```

## Trademarks

dbt™ is the emerging industry standard platform for analytics engineering in the modern data stack. It is used by thousands of companies including JetBlue, HubSpot, and Cisco, as well as data teams at startup and growth stage companies. The dbt Community is one of the most active developer Slack communities and hosts Meetups on five continents. dbt, dbt Core, and dbt Cloud are trademarks of dbt Labs, LLC.

Promiseline isn't affiliated with or endorsed by dbt Labs.

## License

Apache-2.0. See [LICENSE](LICENSE).
