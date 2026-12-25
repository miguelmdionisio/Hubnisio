# ADR-0012: Splits count only your part

**Status:** Accepted
**Date:** 2026-12-25
**Deciders:** Miguel Dionísio

Builds on [ADR-0007](0007-finance-domain-model.md) ("Repayments and refunds", option B) and [ADR-0011](0011-independent-users.md).

## Context

- The user pays for others and is paid back, and wants that connected to the bank's transactions, as in Splitwise.
- Today money back lowers its category in the month it arrives. The month of the payment stays too high, a later one too low, and nothing says who still owes what.
- Payments made by somebody else for the user don't appear at all.

## Decision

- **Only the user's part of a payment is spending,** on the day of the payment. The rest is money owed.
- **Settling is neither income nor spending,** whether by bank, partly by bank, or in cash. A write-off becomes spending on the day it's made.
- **What somebody else paid counts too,** by the user's part, without a bank transaction.
- **Splits are one user's own records.** People are names, not hub users.
- **Bank facts stay untouched.** Splits and settlements are user-layer tables, and totals are computed on read.
- **Money owed stays out of net worth,** shown on its own.

## Options Considered

| Option | Why (not) |
|---|---|
| **Own part at payment, with a balance per person (chosen)** | Right month and right amount from day one, and shows who owes what |
| Option B of ADR-0007: link each repayment to its payment | Fixes the month only once the money arrives, and can't hold what the user owes others |
| Keep lowering the category | No work, but no balances and distorted months. Stays for repayments nobody split |
| Sync with Splitwise | Sends payments to an outside service |
| Splits shared between hub users from the start | More useful to a couple, but friends aren't users and both must agree first. Can be added on top |

## Consequences

- **Easier:** budgets and Spending show what things cost the user.
- **Harder:** spending no longer equals what left the bank. The difference is always the change in what's owed, and a test holds it to the cent.
- **Harder:** the rule lives in the app's sums and in the `analytics` views, and both must change together.
- **Replaces** option B in ADR-0007, which won't be built.

Plan: [M11](../design/m11-splits.md).
