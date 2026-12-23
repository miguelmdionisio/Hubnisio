# ADR-0011: Independent users instead of households

**Status:** Accepted
**Date:** 2026-12-23
**Deciders:** Miguel Dionísio

Supersedes [ADR-0005](0005-household-data-model.md), replaces "only over Tailscale" in [ADR-0010](0010-oracle-free-server.md), and replaces the key-file parts of [ADR-0008](0008-investments.md) and [ADR-0009](0009-health-garmin.md).

## Context

- ADR-0005 modelled a household so that a partner could join and share accounts. The user no longer wants a household: each person should have their own, separate hub.
- One thing is still shared: the joint Revolut account, which the user's girlfriend will also link.
- Installing Tailscale is too much to ask of a guest.
- Passkey login exists (M5 S1), but people are added on the command line, and bank, Trading 212 and Garmin keys are files the administrator places on the server.
- Enable Banking's free mode returns only accounts listed in an application's Control Panel, and its docs describe listing "own accounts".

## Decision

- **Users instead of households.** Households, memberships and account visibility are removed.
- **Bank data belongs to an account's owners; decisions about it belong to each user.** A joint account is stored once and shared only after both owners agree. Each keeps their own categories, notes and budgets, and chooses how the account counts in their totals.
- **An administrator adds people and can't see their data** in the app. Each person sets up their own sign-in from a one-time link.
- **Passkeys stay the only sign-in,** provided Face ID works in the installed web app on the iPhone. If not, a password with an authenticator-app code.
- **Each person brings their own provider keys,** an Enable Banking application included, entered in the app and stored encrypted.
- **Open to the internet through Tailscale Funnel,** after the penetration test passes. Visitors install nothing, the traffic is decrypted only on our server, and its address stays hidden. SSH and everything else stay on Tailscale.

## Options Considered

| Option | Why (not) |
|---|---|
| **Account owners for bank data, `user_id` for the rest (chosen)** | Two simple rules, and a joint account exists once |
| `user_id` on every record | Simplest, but a joint account is stored twice and nothing connects the copies |
| Keep households, one person in each | No migration, but dead concepts stay in every query, page and test |
| A database or stack per person | Strongest separation, but several times the memory and upkeep on a small free server |
| One Enable Banking application for everyone | Easier for guests, but the docs don't confirm that other people's accounts are allowed |
| Tailscale for everyone | Safest, but every guest has to install and join it |
| Own domain with an open port | No beta service or bandwidth limit, but shows the server's address and costs a domain. The fallback |
| Cloudflare Tunnel | Nothing to install and no open port, but Cloudflare would decrypt the bank and health data |

## Consequences

- **Easier:** adding a person needs no server access, and guests only open a web address.
- **Harder:** the sign-in page faces the internet, so a flaw in the app matters more.
- **Harder:** categorization runs once per owner, and couples categorize a joint account separately.
- **Harder:** provider keys now sit in the database and its backups, encrypted. The encryption key stays outside both.

Plan: [M10](../design/m10-independent-users.md).
