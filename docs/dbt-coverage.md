# What dbt already does, and what Promiseline adds

Promiseline is built on dbt™, not next to it. Where dbt already has something, Promiseline uses it. It adds only what a promise needs and dbt doesn't have: the sentence people rely on, who decided it, the checks along its whole path, and one status for it.

| Need | dbt already has | What Promiseline does |
|---|---|---|
| Unique, not null, accepted values, relationships | Generic tests in dbt Core | Reuses them. `has_match` calls dbt's `relationships` test and `only_values` calls `accepted_values`. A check can also point to a test you already have with `test:`. |
| The same rows before and after a step | Not in dbt Core (packages such as dbt_utils have row-count comparisons) | `same_rows`, written as a plain singular test, so no package is needed. |
| Totals that add up across steps | Not in dbt Core (packages such as audit_helper compare relations) | `same_total`. |
| A table that's never empty | Not in dbt Core | `never_empty`. |
| Data that arrives in time | `dbt source freshness` for sources | Reads dbt's own freshness results, and adds a `deadline` for the table people rely on: rebuilt by 07:00, every day. |
| What a change affects | Lineage in the manifest, `dbt ls --select model+` | Maps the lineage to promises: which promises, owners and dashboards a change reaches. |
| Owners | Groups, `meta.owner`, exposure owners | Shows them. A promise's `owner` is the person who decides what it means, who may not be the person who writes the SQL. |
| Column types and constraints | Model contracts | Works alongside them. Contracts check shape at build time; promises check meaning across steps, every run. |
| Logic on fixed inputs | Unit tests | Works alongside them. Unit tests check the SQL; promises check the real data. |
| Tests that ran, failed or were reused | `run_results.json` | Reads it. One status per promise, and when a result was reused, when the check last actually ran. |
| AI agents reading the project | The dbt MCP server: models, lineage, metrics | Adds the rules people approved (`for_ai`), who owns each promise, and drafting without approving. |

## What Promiseline doesn't do

- Run queries or read table rows. dbt runs every check, in your warehouse.
- Replace dbt's tests. Promiseline's checks are dbt tests.
- Host anything. Everything runs on your machine or in your CI.
