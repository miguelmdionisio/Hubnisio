# M11: Splits and the domain switch (plan)

Drafted and approved by the user on 2026-12-25. The mechanics, the four limits below and the switch beside the tabs were chosen from the [mock](m11-mock/index.html) (made-up data). The decision is [ADR-0012](../adr/0012-splits.md).

Two things: splitting payments with other people, connected to the bank's transactions, and a one-tap switch between Finance and Health.

## Decisions

| | Decision |
|---|---|
| Spending | Only the user's own part counts, on the day of the payment |
| Money back | Neither income nor negative spending: it lowers what the person owes |
| Privacy | Splits belong to one user. People are names in their hub, not accounts. Sharing with another hub user comes later, and needs both to agree |
| Net worth | What's owed is shown on its own, never added |
| Joint accounts and pots | Their payments can't be split, nor used to settle, for now |
| AI | Sees the user's part of a payment, not people or balances |
| Switch, phone | A round button beside the tab bar, showing the other domain's mark |
| Switch, desktop | Finance and Health side by side at the top of the sidebar |

## Mechanics

### Sums

- **Own part** of a transaction = its amount, less what others owe on it, less what it settles. Spending, budgets and income use the own part. The bank's row never changes.
- **Balance** with a person = their parts of what the user paid, less the user's parts of what they paid, less what they paid back, plus what the user paid back to them. Above zero they owe the user.
- **Check, to the cent,** over the accounts that count and without transfers: change in the bank = income − spending − change in what's owed, once cash repayments are left out. This is a test, not just a note.
- Everything is computed on read, like the other insights.

### Splitting a payment

- Any booked payment out that isn't a transfer, from an account the user owns alone. Automatic transfer matching skips payments that are split or settle something.
- Equally, by amounts, or by parts. With amounts, the user takes what's left. Leftover cents go to whoever paid. The parts can't exceed the payment; the user's own part may be zero.
- Amounts are in the payment's currency. Their euro value uses that day's rate, so a debt doesn't move with the exchange rate. Without a rate it's counted as unconverted, as today.
- **Refund of a split payment:** the money in is linked to the split and shared in the same proportions. Somebody who had already paid gets credit.
- **The payment disappears** (its account is deleted, or a renormalize drops it): the debts stay, the user's part stops counting as its transaction does, and the split says its payment is missing. Joining a joint account moves splits along with the other decisions (`joint._move`).

### Somebody else paid

- Entered by hand: who, what for, day, category and the user's part, in euros. It counts as spending that day, with no bank row.
- Paying them back is linked as a settlement, so it doesn't count again.
- These entries have no account: they show under all accounts, not when one is picked.

### Settling

- A settlement is all or part of a bank payment, cash, or a write-off. If Ana sends €50 and owes €20, the user can settle €20 and leave €30 to its category.
- It may name the split it's for. Anything else covers the oldest debts first. Paying more than the debt leaves credit.
- **Write-off:** what's left becomes the user's spending on the day it's written off, in a category they confirm, so past months don't move.
- **Cash:** the hub doesn't track cash, and a withdrawal already counts as spending. So cash the user paid for others is entered by splitting the withdrawal, and cash they pay back can settle from one.

### Matching money back

- After a sync, unlinked money in is compared with what people owe: a remembered sender name, and an amount equal to a balance, one part, or a few parts together.
- One clear match gives a suggestion; several give none. Nothing settles without a tap. "Not this" is remembered.
- Confirming remembers the sender's name for that person. BPI sends no separate name, so there it's the description, or the amount alone.

### What stays as it is

- Money in with an expense category still lowers that category (ADR-0007), for repayments nobody split.
- One category per payment. Splitting one payment across categories is separate and not in M11.

## Data

All in `finance`, all with `user_id` and a cascade from `core.users`. Every join to a transaction also matches `user_id`.

| Table | Holds |
|---|---|
| `people` | Name, colour, archived |
| `person_names` | Sender names remembered for a person |
| `splits` | The transaction (unique per user), or who else paid with title, day, total and category; how it was divided; `refund_of`; who set it (user or rule) |
| `split_shares` | Each other person's amount. The user's is the rest |
| `settlements` | Person, amount and direction, day, bank / cash / write-off, the transaction and split if any, category for a write-off |
| `settlement_dismissals` | Suggestions the user refused |
| `split_groups`, `split_group_members` | A saved set of people, and each one's parts |

A person with a balance can't be deleted, only archived.

**Where it touches today's code**
- `insights/spending.py`: `_grouped_rows` uses the own part and adds what others paid and write-offs. `monthly_sums`, `daily_rows`, budgets and the budget alerts follow.
- `transactions_api.py`: rows gain the own part, the split and what they settle. Money in that settles in full is neither income nor spending in the kind filter, and leaves the review queue.
- `categorize/transfers.py`, `joint.py`, `ingest/renormalize.py`, `leaving.py`: as above.
- Net worth, investments, recurring detection and Coming up keep the bank's amounts.
- `analytics` views: `transactions` gains the own part at the end; a new view holds the day, category and amount of what others paid and write-offs, without titles or people. The bank's own descriptions can still name people, as they do today.

## Screens

As in the mock, in DESIGN.md's look.

- **Overview:** a tile "Owed to you" / "You owe", only once there's a split. Opens Splits.
- **Splits** (`/finance/splits`; sidebar after Budgets, More on the phone): the net figure, the suggestion, people by balance, groups, "Someone else paid".
- **Person** (`/finance/splits/$id`): balance, history by day, paid in cash, find payment, copy summary, write off.
- **Transaction sheet:** money out has Split, or its parts with Edit. Money in has "Money back from", or what it settles with Undo.
- **Split editor:** a sheet: people, how, amounts, "Always split like this" (S5).
- **Transactions and Spending:** a split row shows the bank's amount with "yours €20.00" under it. Category pages also list what others paid, so rows add up to the total.
- **Empty state:** Splits with no people shows one button, "Split a payment", which opens Transactions.

### The switch

- **Phone:** the button sits right of the tab bar, on every page. One tap opens the other domain on the page last left there, or its first page. It isn't part of the bar's slide gesture. With a third domain it opens a small set of marks instead.
- **Desktop:** a two-part control replaces the menu. A menu returns only when the names no longer fit.
- The Domains group leaves More.
- Settings pages keep the domain they were opened from; today they always turn to Finance.
- **Risk:** five tabs get narrower and "Transactions" barely fits. S1 checks it at 375px and 393px in WebKit with the real font. If it doesn't fit, the marks go in the header, the mock's other version.

## Slices

One at a time, each committed and pushed once its checks pass. Every new route joins `tests/test_isolation.py`, every new table `tests/test_people.py`, and every view change `tests/test_analytics.py`.

### S1: The domain switch

- The button, the sidebar control, the remembered page, and More without Domains. Frontend only. `navigation.md` and DESIGN.md updated.
- **Done when:** one tap switches from any page and back to the same page, targets are 44px, labels fit at 375px, and the user has tried it on the iPhone.
- **Built** on 2026-12-25; the user's try on the iPhone is left.
  - "Transactions" didn't fit five equal tabs at 375px, so a tab is now as wide as its label asks. Measured in WebKit at 375px and 393px.
  - The last pages are kept for the browser tab, or until the installed app closes, and signing out forgets them. A bank's return address, which holds a one-time code, is never kept.
  - Coming back to a detail page, its Back button still opens its list.

### S2: People, splits and your part

- Migration 0032: `people`, `splits`, `split_shares`, `settlements`. The API, the sums, the analytics views, the split editor, Splits and Person pages, cash and write-off, the Overview tile.
- **Done when:** the bank check above holds to the cent on made-up data; budgets, Spending and the AI tools agree; and with no splits every total is the same before and after, on a copy of the live database.
- **Built** on 2026-12-25 (migration 0032), live the same day. Before it, a dump of the server was restored into a throwaway container there (all 58 tables equal), updated, and its totals compared.
  - Checked on a restored copy of the PC's fallback database: 2,354 transactions, and every monthly, daily and AI-view total is the same before and after, going down to 0031 and up again too.
  - The tables hold only what S2 uses. Who else paid, `refund_of`, a settlement's payment and the split it's for come with S3 and S4. People have no colour of their own: it follows from the name, as for merchants.
  - Shares are in the payment's currency, balances and settlements in euros, each share rounded to the cent.
  - A person can be deleted only without any history; else they're archived. A category a write-off uses can't be deleted.
  - Removing a split leaves what was already settled as credit.
  - A write-off counts in its category's total, but the category page doesn't list it yet: that comes with S4's rows.
  - `analytics.other_spending` holds write-offs without names; `transactions` gained `own_amount` and `own_eur_amount`.

### S3: Money back

- Linking bank payments in both directions, partial amounts, credit, refunds of split payments, undo, remembered names, suggestions and refusals (migration 0033).
- **Done when:** a repayment changes neither spending nor income, an ambiguous match suggests nothing, and a refused one doesn't return.
- **Built** on 2026-12-25 (migration 0033), live the same day, rehearsed on a restored dump of the server first: every total equal.
  - A bank payment can settle with several people, once each. What's left of it stays income or spending; one that settles in full counts as neither, takes no category and leaves the review.
  - A settlement doesn't name the split it's for: what comes back covers the oldest debts first.
  - Suggestions look at euro payments of the last 60 days that match the whole debt, one part or up to three parts together. A payment with a category or kind set by hand isn't suggested. "Find payment" looks a year back.
  - Undoing a link forgets the sender's name, unless another payment of theirs has it.
  - A refund takes the payment's category if it has none. It keeps it when undone.
  - Changing or undoing a split shares its refunds again; once all of it came back nobody owes a cent.

### S4: Somebody else paid, and groups

- The entry sheet, these entries in Spending and category pages, saved groups with their parts, copy summary (migration 0034).
- **Done when:** a category page's rows add up to its total with such entries in it, and paying them back doesn't count twice.
- **As built:** these entries are always in euros and need a category. They belong to no account, so they show under all accounts and not when one is picked. A summary covers what happened since the two were last even. Archived people drop out of their groups.

### S5: Automatic splits and alerts

- A split action for rules, from "Always split like this". It covers payments from that day on, never the past, and a split by hand wins.
- An alert when money in may settle a debt, without naming the person.
- A critique pass at desktop and iPhone size, and a security review of the milestone.
- **Done when:** a new payment matching the rule arrives split, an edited one stays edited, and the review's findings are fixed.
- **As built:** the rule is by merchant and money out, last in order, and shows on the Rules page. Fixed amounts can't repeat. A rule with an archived person splits nothing. The day it starts resets when its conditions change or it's turned back on. The review found three ways the totals could go wrong, all fixed: a rule or category turning a split payment into income or a transfer, a tiny refund left without shares, and a relinked account's payments losing their splits. Of a repayment that settled only part of a payment, the link isn't restored after relinking.
- **Critique, left:** the signs in a person's history have no key, and its icons are coloured by title, not category.

## Before going live

- The live hub is on the server and its backups aren't finished (M5 S7). S2 is the first migration here, so a working backup, or a dump taken and restored as a test, comes first.
- M5's penetration test (S6) then covers these routes too. If it runs first, the new routes need their own check before Funnel opens.

## Not in M11

- Shared splits between two hub users.
- Splitting joint-account payments.
- Working out who pays whom inside a group: the hub knows only the user's side.
- Receipts split by item, payment requests, importing from Splitwise.
