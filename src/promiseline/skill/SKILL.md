---
name: promiseline
description: Read a dbt project's approved data promises before you write or change a model, or answer a question from a table. Use in any dbt project that has a promises/ folder.
---

# Promiseline: the promises people approved

A dbt project with a `promises/` folder has written down what its data must always do, in plain English, and who decided it. Each file is one promise: the sentence, the owner, why it exists, the steps its data passes through, the checks, and `for_ai` rules for you.

## Before you change a model, or answer a question from a table

1. Get the promises that touch it:
   - MCP: call `promises_for` with the table name.
   - Shell: `promiseline context <table>`
2. Follow every `for_ai` rule of each **approved** promise on that table.
3. Say so when a promise is not kept: if it's Broken, Late or Unchecked, tell the person before you quote numbers that depend on it.
4. Before changing a step on a promise's line, ask that promise's owner (the person named in `owner`), unless the person you're working with is that owner.

## What you may and may not do

- You may **draft** a promise: create `promises/<id>.yml` with `status: draft`, or call the MCP tool `draft_promise`. Base drafts on what the project already shows (tests, names, descriptions) and say what you drafted from.
- You must **never approve** a promise. Don't set `status: approved`, don't write or edit an `approved:` block, and don't run `promiseline approve`. Only the owner approves, in their own Git commit or pull request review. An approval made by an agent doesn't count, and Promiseline will show it as not approved.
- Don't edit an approved promise's sentence, checks or rules. Propose the change as a draft or in your reply.
- Don't edit files in `tests/promiseline/`. They're generated from approved promises (`promiseline generate`).
- Drafts and unapproved promises are not rules yet. Don't rely on them.

## Reading a promise file

```yaml
promise: Every payment shows up in the order totals finance reports.
id: payments_reach_order_totals
status: approved            # draft, approved or retired
owner: finance@example.com  # the person who decides
approved:
  by: Dana Lee
  on: 2026-12-15
because: Payments without a matching order were once dropped, and nobody noticed for weeks.
starts_at: raw_payments     # where the data comes in
ends_at: orders             # the table or dashboard people rely on
checks:
  - at: orders
    say: Order totals add up to everything customers paid.
    check: same_total
    of: amount
    as: stg_payments
for_ai:
  - Quote order totals only while this promise is kept.
```

Checks: `same_rows`, `same_total`, `has_match`, `only_values`, `never_empty`, `arrives_by`, or `test:` naming an existing dbt test.
