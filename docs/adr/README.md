# Architecture Decision Records

Each significant design decision gets a short record here: the context, the options, what was chosen and why. Records are numbered and never deleted; a changed decision gets a new ADR that supersedes the old one.

| ADR | Title | Status |
|-----|-------|--------|
| [0001](0001-modular-monolith.md) | Modular monolith with one Postgres schema per domain | Accepted |
| [0002](0002-tech-stack.md) | Tech stack | Accepted |
| [0003](0003-financial-data-sources.md) | Financial data sources | Accepted |
| [0004](0004-hosting-and-security.md) | Hosting and security | Accepted |
| [0005](0005-household-data-model.md) | Household data model | Superseded by ADR-0011 |
| [0006](0006-ai-access.md) | AI access to hub data | Accepted |
| [0007](0007-finance-domain-model.md) | Finance domain model | Accepted |
| [0008](0008-investments.md) | Investments (Trading 212) | Accepted; key files replaced by ADR-0011 |
| [0009](0009-health-garmin.md) | Health from Garmin | Accepted; key files replaced by ADR-0011 |
| [0010](0010-oracle-free-server.md) | Host on an Oracle Cloud free server | Accepted |
| [0011](0011-independent-users.md) | Independent users instead of households | Accepted |
| [0012](0012-splits.md) | Splits count only your part | Accepted |

Statuses: **Proposed** (written, awaiting sign-off), **Accepted**, **Deprecated**, **Superseded by ADR-XXXX**.
