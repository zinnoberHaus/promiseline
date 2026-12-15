# Promiseline context for `orders`

dbt project `jaffle_shop`. Latest dbt run seen: 2026-12-15T17:06:41.605265Z.

Approved promises that pass through `orders` (follow their rules for AI):

1. "Every payment shows up in the order totals finance reports." (payments_reach_order_totals) is BROKEN: Broken at orders.
   Order totals add up to everything customers paid. This check failed (1 row returned).
   `orders` is the table or dashboard people rely on.
   Owner: finance@example.com. Approved by Dana Lee on 2026-12-15 (confirmed by their Git commit d14c328).
   Because: Payments without a matching order were once dropped, and nobody noticed for weeks.
   Line: raw_payments -> stg_payments -> orders [BROKEN HERE]
   Check here: Order totals add up to everything customers paid. (fail)
   Rules for AI:
   - Quote order totals only while this promise is kept.
   - Ask the owner before changing any step on this path.

2. "Every order belongs to a customer we know." (every_order_has_a_customer) is UNCHECKED: Unchecked: nobody checks stg_orders.
   Every check that ran passed, but nothing checks stg_orders. Add a check there, or the promise can break there unseen.
   `orders` is the table or dashboard people rely on.
   Owner: sales@example.com. Approved by Mo Patel on 2026-12-15 (confirmed by their Git commit f49699a).
   Because: Revenue per customer is how account managers are paid; orphan orders would pay nobody.
   Line: raw_orders -> stg_orders [nobody checks this step] -> orders
   Check here: Every order has a matching customer. (pass)
   Rules for AI:
   - Don't count orders without a customer as real orders.

3. "Every order has a known status, from placed to returned." (order_status_is_known) is KEPT: Kept.
   `orders` is the table or dashboard people rely on.
   Owner: ops@example.com. Approved by Ari Chen on 2026-12-15 (confirmed by their Git commit 2048522).
   Because: Fulfilment reports group orders by status; an unknown status silently drops out of every count.
   Line: raw_orders -> stg_orders -> orders
   Check here: Every order in the final table has a status from the agreed list. (pass)
   Rules for AI:
   - Treat a status outside the agreed list as a data problem, not a new category.

Drafts and unapproved promises here (not approved by their owner; don't rely on them):
- "Each order appears exactly once in orders." (one_row_per_order): Draft, needs an owner.

Rules: never mark a promise approved or write an `approved:` block; only its owner can. You may draft a new promise with `status: draft`.
