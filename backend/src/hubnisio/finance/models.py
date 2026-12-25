"""Finance tables (ADR-0007): provider connections, accounts, raw payloads, bank facts, and
the user layer.

Only the sync writes `transactions` and `balance_snapshots`, and an investment account's
`fills` and snapshots (ADR-0008). Everything people, rules or the
AI decide about a transaction (category, counterparty, notes, tags, transfer links) lives in
the user-layer tables at the end of this module, so a sync never overwrites it.
"""

import enum
import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    Enum,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    SmallInteger,
    String,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.orm import Mapped, mapped_column

# Finance foreign keys point at core tables (users). SQLAlchemy resolves them only
# if core's models are loaded too, which a process using only finance code (the worker) wouldn't.
from hubnisio.core import models as core_models  # noqa: F401
from hubnisio.core.db import Base

SCHEMA = "finance"
# Signed amounts; 4 decimal places leaves room for currencies and FX beyond cents.
Money = Numeric(19, 4)


def _enum(python_enum: type[enum.StrEnum], name: str) -> Enum:
    return Enum(
        python_enum,
        name=name,
        schema=SCHEMA,
        values_callable=lambda members: [member.value for member in members],
    )


class ProviderName(enum.StrEnum):
    ENABLE_BANKING = "enable_banking"
    TRADING212 = "trading212"  # its own API, with a read-only key (ADR-0008)


class ConnectionStatus(enum.StrEnum):
    PENDING = "pending"  # authorization started; waiting for the bank to redirect back
    ACTIVE = "active"
    EXPIRED = "expired"  # consent ran out or the bank ended it; needs re-linking
    REVOKED = "revoked"  # closed by the user
    FAILED = "failed"  # authorization didn't complete


class TransactionStatus(enum.StrEnum):
    BOOKED = "booked"
    PENDING = "pending"


class SyncStatus(enum.StrEnum):
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    FAILED = "failed"


class CategoryKind(enum.StrEnum):
    EXPENSE = "expense"
    INCOME = "income"


class TransactionKind(enum.StrEnum):
    """What a transaction is. Derived from its category's kind, else its sign, unless it's a
    transfer or overridden."""

    EXPENSE = "expense"
    INCOME = "income"
    TRANSFER = "transfer"  # between the user's own accounts: not income or spending


class Source(enum.StrEnum):
    """Who decided something in the user layer. Precedence (ADR-0007): manual > rule >
    counterparty (a merchant's default category) > ai."""

    MANUAL = "manual"
    RULE = "rule"
    COUNTERPARTY = "counterparty"
    AI = "ai"
    BANK = "bank"  # taken from the bank's data, e.g. its merchant name
    AUTO = "auto"  # found by the hub's own matching, e.g. a transfer pair


class RuleMatch(enum.StrEnum):
    ALL = "all"
    ANY = "any"


class Overspend(enum.StrEnum):
    """What overspending a budget does to the next month (ADR-0007, "Budgets")."""

    FORGIVE = "forgive"  # the next month starts fresh
    CARRY = "carry"  # the overspend is taken from the next month


class Cadence(enum.StrEnum):
    WEEKLY = "weekly"
    MONTHLY = "monthly"
    QUARTERLY = "quarterly"
    YEARLY = "yearly"


class RecurringStatus(enum.StrEnum):
    ACTIVE = "active"  # the next payment isn't late yet
    DORMANT = "dormant"  # a payment is late
    CANCELLED = "cancelled"  # three missed in a row, or the user said it stopped


class JointStatus(enum.StrEnum):
    """Where sharing an account two people both linked stands (finance/joint.py)."""

    ASKED = "asked"  # the first owner hasn't answered
    AGREED = "agreed"  # they agreed; the newcomer hasn't joined
    DECLINED = "declined"  # either said no: each keeps their own copy


class JointStep(enum.StrEnum):
    """Where a request stands, as one of its two people sees it."""

    CONFIRM = "confirm"  # the first owner is asked
    WAITING = "waiting"  # the newcomer, until they answer
    JOIN = "join"  # they agreed: the newcomer is asked


class Review(enum.StrEnum):
    """What the user made of a detected series. Only confirmed ones count (ADR-0007)."""

    SUGGESTED = "suggested"
    CONFIRMED = "confirmed"
    DISMISSED = "dismissed"  # not recurring: never suggested again


class SplitMethod(enum.StrEnum):
    EQUAL = "equal"
    AMOUNTS = "amounts"  # the user takes what's left
    PARTS = "parts"


class SettlementMethod(enum.StrEnum):
    CASH = "cash"
    WRITE_OFF = "write_off"
    BANK = "bank"


class FxSource(enum.StrEnum):
    ECB = "ecb"  # ECB euro foreign exchange reference rates
    CURRENCY_API = "currency_api"  # fawazahmed0's currency-api, for currencies the ECB lacks


class PriceSource(enum.StrEnum):
    """Where an instrument's price on a day came from, in order of precedence (ADR-0008)."""

    YAHOO = "yahoo"  # the daily source: Yahoo Finance's close
    TRADING212 = "trading212"  # a position's current price at a sync
    FILL = "fill"  # an order fill's price


class Connection(Base):
    """One provider consent, owned by the user who gave it (PSD2 consent is personal). For
    Trading 212, the member's API key."""

    __tablename__ = "connections"
    __table_args__ = {"schema": SCHEMA}  # noqa: RUF012

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid7)
    # Null once they're removed, if an account they shared was fetched through it.
    user_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("core.users.id", ondelete="CASCADE")
    )
    provider: Mapped[ProviderName] = mapped_column(_enum(ProviderName, "provider"))
    institution_name: Mapped[str] = mapped_column(String(100))
    institution_country: Mapped[str | None] = mapped_column(String(2))  # null: not a bank
    status: Mapped[ConnectionStatus] = mapped_column(_enum(ConnectionStatus, "connection_status"))
    # Encrypted with core.crypto; null until authorization completes.
    session_id_encrypted: Mapped[str | None] = mapped_column(Text)
    # SHA-256 of the `state` sent to the bank; lets the callback (even reloaded) find this row.
    auth_state_hash: Mapped[str | None] = mapped_column(String(64), unique=True)
    valid_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Trading 212: the API key and secret, encrypted (finance/keys.py).
    key_encrypted: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    last_synced_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class BankApp(Base):
    """A person's own application at Enable Banking, which signs their requests (ADR-0011)."""

    __tablename__ = "bank_apps"
    __table_args__ = {"schema": SCHEMA}  # noqa: RUF012

    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("core.users.id", ondelete="CASCADE"), primary_key=True
    )
    app_id: Mapped[str] = mapped_column(String(64))
    # The private key (PEM), encrypted and bound to the person and the application.
    key_encrypted: Mapped[str] = mapped_column(Text)
    saved_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class Account(Base):
    """A real bank or broker account, stored once however many of its owners' connections
    reach it. Who sees it, and each owner's settings for it, are in `account_owners`."""

    __tablename__ = "accounts"
    __table_args__ = (
        # Not unique: two people who don't share a joint account each have their own copy.
        # Linking matches within the owner's accounts, one link at a time (finance/linking.py).
        Index("ix_accounts_identification_hash", "identification_hash"),
        Index("ix_accounts_iban", "iban"),
        {"schema": SCHEMA},
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid7)
    # Enable Banking's identification_hash: stable across sessions, unlike account UIDs.
    # Trading 212's is `trading212:<account id>`.
    identification_hash: Mapped[str | None] = mapped_column(Text)
    iban: Mapped[str | None] = mapped_column(String(34))
    institution_name: Mapped[str] = mapped_column(String(100))
    holder_name: Mapped[str | None] = mapped_column(Text)
    product: Mapped[str | None] = mapped_column(Text)
    currency: Mapped[str] = mapped_column(String(3))
    cash_account_type: Mapped[str | None] = mapped_column(String(4))  # CACC, CARD, SVGS, ...
    display_name: Mapped[str | None] = mapped_column(String(100))
    # A broker account (ADR-0008): its balance is its value, cash plus holdings at market value.
    is_investment: Mapped[bool] = mapped_column(Boolean, server_default=text("false"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class AccountOwner(Base):
    """Who owns an account, and so sees it, with that owner's own settings for it (ADR-0011).
    A joint account has two owners."""

    __tablename__ = "account_owners"
    __table_args__ = {"schema": SCHEMA}  # noqa: RUF012

    account_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("finance.accounts.id", ondelete="CASCADE"), primary_key=True
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("core.users.id", ondelete="CASCADE"), primary_key=True, index=True
    )
    include_in_net_worth: Mapped[bool] = mapped_column(Boolean, server_default=text("true"))
    # Retired by this owner: out of their lists, net worth and sync; its history still counts.
    hidden_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # A shared pot: this owner counts what they move into it as spending, in this expense
    # category (uncategorized without one), and not its own balance and spending.
    is_pot: Mapped[bool] = mapped_column(Boolean, server_default=text("false"))
    pot_category_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("finance.categories.id", ondelete="SET NULL")
    )
    # Where it comes in this owner's lists, from 0, their main account; last without one.
    position: Mapped[int | None] = mapped_column(Integer)


class JointRequest(Base):
    """A newcomer's copy of an account somebody else already has, and whether the two agreed to
    share it (finance/joint.py). Joining deletes the copy, and this with it."""

    __tablename__ = "joint_requests"
    __table_args__ = {"schema": SCHEMA}  # noqa: RUF012

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid7)
    account_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("finance.accounts.id", ondelete="CASCADE"), unique=True
    )
    target_account_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("finance.accounts.id", ondelete="CASCADE"), index=True
    )
    status: Mapped[JointStatus] = mapped_column(
        _enum(JointStatus, "joint_status"), server_default=JointStatus.ASKED
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    answered_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class ProviderAccount(Base):
    """How a connection refers to an account. UIDs change with every new session."""

    __tablename__ = "provider_accounts"
    __table_args__ = (
        UniqueConstraint(
            "connection_id", "account_id", name="uq_provider_accounts_connection_id_account_id"
        ),
        {"schema": SCHEMA},
    )

    connection_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("finance.connections.id", ondelete="CASCADE"), primary_key=True
    )
    provider_account_uid: Mapped[str] = mapped_column(Text, primary_key=True)
    account_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("finance.accounts.id", ondelete="CASCADE")
    )


class SyncRun(Base):
    """One fetch of one account through one connection."""

    __tablename__ = "sync_runs"
    __table_args__ = {"schema": SCHEMA}  # noqa: RUF012

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid7)
    # Connections are never deleted while their data exists: closing one marks it revoked.
    connection_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("finance.connections.id"))
    account_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("finance.accounts.id", ondelete="CASCADE")
    )
    trigger: Mapped[str] = mapped_column(String(16))  # initial, scheduled, user
    strategy: Mapped[str] = mapped_column(String(16))  # default, longest
    date_from: Mapped[date | None] = mapped_column(Date)
    date_to: Mapped[date | None] = mapped_column(Date)
    status: Mapped[SyncStatus] = mapped_column(_enum(SyncStatus, "sync_status"))
    error_code: Mapped[str | None] = mapped_column(String(64))
    transactions_seen: Mapped[int] = mapped_column(Integer, server_default=text("0"))
    transactions_added: Mapped[int] = mapped_column(Integer, server_default=text("0"))
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class ProviderPayload(Base):
    """Every provider response, append-only. Normalization can be re-run from these rows."""

    __tablename__ = "provider_payloads"
    __table_args__ = (
        Index("ix_provider_payloads_account_id_fetched_at", "account_id", "fetched_at"),
        {"schema": SCHEMA},
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid7)
    connection_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("finance.connections.id"))
    account_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("finance.accounts.id", ondelete="CASCADE")
    )
    sync_run_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("finance.sync_runs.id"))
    # session, balances, transactions; summary, positions, orders, … for Trading 212
    kind: Mapped[str] = mapped_column(String(32))
    request: Mapped[dict[str, Any]] = mapped_column(JSONB)
    response: Mapped[dict[str, Any]] = mapped_column(JSONB)
    fetched_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class Transaction(Base):
    """A transaction as the bank reports it. Identity rules are in ADR-0007."""

    __tablename__ = "transactions"
    __table_args__ = (
        # Booked with a bank reference: the reference is the identity.
        Index(
            "uq_transactions_account_id_entry_reference",
            "account_id",
            "entry_reference",
            unique=True,
            postgresql_where=text("status = 'booked' AND entry_reference IS NOT NULL"),
        ),
        # Booked without one: fingerprint plus an index that tells identical twins apart.
        Index(
            "uq_transactions_account_id_fingerprint",
            "account_id",
            "fingerprint",
            "occurrence_index",
            unique=True,
            postgresql_where=text("status = 'booked' AND entry_reference IS NULL"),
        ),
        Index("ix_transactions_account_id_occurred_on", "account_id", "occurred_on", "id"),
        {"schema": SCHEMA},
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid7)
    account_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("finance.accounts.id", ondelete="CASCADE")
    )
    status: Mapped[TransactionStatus] = mapped_column(
        _enum(TransactionStatus, "transaction_status")
    )
    # Null when the bank sends none, or sends the same one twice in a fetch.
    entry_reference: Mapped[str | None] = mapped_column(Text)
    fingerprint: Mapped[str] = mapped_column(String(64))
    occurrence_index: Mapped[int] = mapped_column(SmallInteger)
    amount: Mapped[Decimal] = mapped_column(Money)  # negative = money out
    currency: Mapped[str] = mapped_column(String(3))
    # The original-currency amount of a cross-currency payment, when the bank gives it.
    original_amount: Mapped[Decimal | None] = mapped_column(Money)
    original_currency: Mapped[str | None] = mapped_column(String(3))
    # Booking date, else transaction date, else value date: the date lists and reports use.
    occurred_on: Mapped[date] = mapped_column(Date)
    booking_date: Mapped[date | None] = mapped_column(Date)
    value_date: Mapped[date | None] = mapped_column(Date)
    transaction_date: Mapped[date | None] = mapped_column(Date)
    counterparty_name: Mapped[str | None] = mapped_column(Text)
    counterparty_iban: Mapped[str | None] = mapped_column(String(34))
    description: Mapped[str | None] = mapped_column(Text)
    reference: Mapped[str | None] = mapped_column(Text)
    mcc: Mapped[str | None] = mapped_column(String(4))
    bank_transaction_code: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    balance_after: Mapped[Decimal | None] = mapped_column(Money)
    # The latest payload that reported this transaction.
    payload_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("finance.provider_payloads.id"))
    first_seen_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    last_seen_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )


class BalanceSnapshot(Base):
    """A bank-reported balance at one sync: the source of truth for balances."""

    __tablename__ = "balance_snapshots"
    __table_args__ = (
        Index("ix_balance_snapshots_account_id_fetched_at", "account_id", "fetched_at"),
        {"schema": SCHEMA},
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid7)
    account_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("finance.accounts.id", ondelete="CASCADE")
    )
    sync_run_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("finance.sync_runs.id", ondelete="SET NULL")
    )
    balance_type: Mapped[str] = mapped_column(String(4))  # CLBD, ITAV, ...; TVAL for a broker
    amount: Mapped[Decimal] = mapped_column(Money)
    currency: Mapped[str] = mapped_column(String(3))
    reference_date: Mapped[date | None] = mapped_column(Date)
    last_change_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    fetched_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class FxRate(Base):
    """Public reference data, so global (no owner): how many units of a currency one euro
    bought on a day. A euro amount is the amount divided by the rate (finance/fx/convert.py)."""

    __tablename__ = "fx_rates"
    __table_args__ = (
        CheckConstraint("rate > 0", name="rate_positive"),  # the rate is a divisor
        {"schema": SCHEMA},
    )

    quote_currency: Mapped[str] = mapped_column(String(3), primary_key=True)
    on: Mapped[date] = mapped_column(Date, primary_key=True)
    rate: Mapped[Decimal] = mapped_column(Numeric(20, 10))  # units of quote_currency per 1 EUR
    source: Mapped[FxSource] = mapped_column(_enum(FxSource, "fx_source"))
    fetched_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


# Investments (ADR-0008): bank facts too, written only by the sync.

Quantity = Numeric(24, 10)  # shares, fractional ones included; and prices per share


class Instrument(Base):
    """Public reference data, so global like `fx_rates`: a tradable instrument as Trading 212
    names it. The sync fills it from positions and orders, and the type from the instrument
    list when the key may read it."""

    __tablename__ = "instruments"
    __table_args__ = {"schema": SCHEMA}  # noqa: RUF012

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid7)
    ticker: Mapped[str] = mapped_column(String(40), unique=True)  # e.g. AAPL_US_EQ
    isin: Mapped[str | None] = mapped_column(String(12))
    name: Mapped[str | None] = mapped_column(Text)
    currency: Mapped[str | None] = mapped_column(String(3))  # its prices'; GBX is pence
    type: Mapped[str | None] = mapped_column(String(32))  # STOCK, ETF, …
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    # The daily price source's symbol (finance/prices): found from the ISIN and ticker, or set
    # by hand when they don't map. The sync never touches these.
    price_symbol: Mapped[str | None] = mapped_column(String(32))
    price_symbol_by_hand: Mapped[bool] = mapped_column(Boolean, server_default=text("false"))


class InstrumentPrice(Base):
    """Public data, so global like `fx_rates`: an instrument's price on a day, per share in its
    currency (GBX is pence). One row per day: the daily source's close, else the latest sync's
    price, else the latest fill's (finance/prices/store.py)."""

    __tablename__ = "instrument_prices"
    __table_args__ = (
        CheckConstraint("price > 0", name="price_positive"),
        {"schema": SCHEMA},
    )

    instrument_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("finance.instruments.id", ondelete="CASCADE"), primary_key=True
    )
    on: Mapped[date] = mapped_column(Date, primary_key=True)
    price: Mapped[Decimal] = mapped_column(Quantity)
    source: Mapped[PriceSource] = mapped_column(_enum(PriceSource, "price_source"))
    fetched_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class Fill(Base):
    """One execution of an order: a trade, or a corporate action such as a split. Trades
    aren't transactions: a buy moves cash into a holding inside the account. Amounts are in
    `currency`, the account's; prices in the instrument's. Signs are as Trading 212 sends."""

    __tablename__ = "fills"
    __table_args__ = (
        UniqueConstraint("account_id", "fill_id", name="uq_fills_account_id_fill_id"),
        Index("ix_fills_account_id_filled_at", "account_id", "filled_at"),
        {"schema": SCHEMA},
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid7)
    account_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("finance.accounts.id", ondelete="CASCADE")
    )
    instrument_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("finance.instruments.id"), index=True
    )
    fill_id: Mapped[int] = mapped_column(BigInteger)  # Trading 212's: the identity
    order_id: Mapped[int | None] = mapped_column(BigInteger)
    side: Mapped[str] = mapped_column(String(4))  # BUY, SELL
    fill_type: Mapped[str] = mapped_column(String(32))  # TRADE, STOCK_SPLIT, SPIN_OFF, …
    order_type: Mapped[str | None] = mapped_column(String(16))  # MARKET, LIMIT, …
    initiated_from: Mapped[str | None] = mapped_column(String(32))  # WEB, AUTOINVEST, …
    filled_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    quantity: Mapped[Decimal] = mapped_column(Quantity)
    price: Mapped[Decimal] = mapped_column(Quantity)
    currency: Mapped[str | None] = mapped_column(String(3))
    fx_rate: Mapped[Decimal | None] = mapped_column(Numeric(20, 10))
    net_value: Mapped[Decimal | None] = mapped_column(Money)
    realised_result: Mapped[Decimal | None] = mapped_column(Money)
    # Commission, currency conversion fee, stamp duty, …: [{name, amount, currency, charged_at}],
    # amounts as decimal strings.
    taxes: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, server_default=text("'[]'"))
    # The latest payload that reported this fill.
    payload_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("finance.provider_payloads.id"))
    first_seen_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    last_seen_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )


class PortfolioSnapshot(Base):
    """An investment account at one sync: the summary's cash and totals, and the positions
    (`holding_snapshots`) read with it. The latest is the anchor for quantities and cash, as a
    bank balance is for a bank account. Amounts are in `currency`, the account's."""

    __tablename__ = "portfolio_snapshots"
    __table_args__ = (
        Index("ix_portfolio_snapshots_account_id_fetched_at", "account_id", "fetched_at"),
        {"schema": SCHEMA},
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid7)
    account_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("finance.accounts.id", ondelete="CASCADE")
    )
    sync_run_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("finance.sync_runs.id", ondelete="SET NULL")
    )
    currency: Mapped[str] = mapped_column(String(3))
    total_value: Mapped[Decimal] = mapped_column(Money)  # cash plus holdings at market value
    cash: Mapped[Decimal] = mapped_column(Money)  # available to trade
    cash_in_pies: Mapped[Decimal] = mapped_column(Money)
    cash_reserved: Mapped[Decimal] = mapped_column(Money)  # for orders not yet filled
    investments_value: Mapped[Decimal | None] = mapped_column(Money)
    investments_cost: Mapped[Decimal | None] = mapped_column(Money)
    realised_result: Mapped[Decimal | None] = mapped_column(Money)
    unrealised_result: Mapped[Decimal | None] = mapped_column(Money)
    fetched_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))  # the positions'


class HoldingSnapshot(Base):
    """One position in a portfolio snapshot. Prices are per share in the instrument's
    currency; value, cost and results in `currency`, the account's."""

    __tablename__ = "holding_snapshots"
    __table_args__ = {"schema": SCHEMA}  # noqa: RUF012

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid7)
    account_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("finance.accounts.id", ondelete="CASCADE")
    )
    portfolio_snapshot_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("finance.portfolio_snapshots.id", ondelete="CASCADE"), index=True
    )
    instrument_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("finance.instruments.id"), index=True
    )
    quantity: Mapped[Decimal] = mapped_column(Quantity)
    quantity_in_pies: Mapped[Decimal | None] = mapped_column(Quantity)
    average_price: Mapped[Decimal | None] = mapped_column(Quantity)
    current_price: Mapped[Decimal | None] = mapped_column(Quantity)
    currency: Mapped[str | None] = mapped_column(String(3))
    value: Mapped[Decimal | None] = mapped_column(Money)
    cost: Mapped[Decimal | None] = mapped_column(Money)
    unrealised_result: Mapped[Decimal | None] = mapped_column(Money)
    fx_impact: Mapped[Decimal | None] = mapped_column(Money)  # the result's part due to FX
    opened_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


# User layer: written by people, rules, matching and (later) the AI; never by the sync.


class Category(Base):
    """Two levels: groups (no parent) and the categories within them."""

    __tablename__ = "categories"
    __table_args__ = (
        Index("ix_categories_user_id_parent_id", "user_id", "parent_id"),
        {"schema": SCHEMA},
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid7)
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("core.users.id", ondelete="CASCADE"))
    parent_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("finance.categories.id", ondelete="CASCADE")
    )
    name: Mapped[str] = mapped_column(String(60))
    kind: Mapped[CategoryKind] = mapped_column(_enum(CategoryKind, "category_kind"))
    position: Mapped[int] = mapped_column(SmallInteger, server_default=text("0"))
    archived_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class Counterparty(Base):
    """A merchant, employer or person, under a clean name."""

    __tablename__ = "counterparties"
    __table_args__ = {"schema": SCHEMA}  # noqa: RUF012

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid7)
    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("core.users.id", ondelete="CASCADE"), index=True
    )
    name: Mapped[str] = mapped_column(String(100))
    default_category_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("finance.categories.id", ondelete="SET NULL")
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class CounterpartyAlias(Base):
    """A name the bank uses (as a match key) and the counterparty it means."""

    __tablename__ = "counterparty_aliases"
    __table_args__ = {"schema": SCHEMA}  # noqa: RUF012

    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("core.users.id", ondelete="CASCADE"), primary_key=True
    )
    alias_key: Mapped[str] = mapped_column(Text, primary_key=True)
    counterparty_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("finance.counterparties.id", ondelete="CASCADE"), index=True
    )


class TransactionAnnotation(Base):
    """Everything one user decided about a transaction that isn't its category. Each owner of
    a joint account has their own."""

    __tablename__ = "transaction_annotations"
    __table_args__ = {"schema": SCHEMA}  # noqa: RUF012

    transaction_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("finance.transactions.id", ondelete="CASCADE"), primary_key=True
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("core.users.id", ondelete="CASCADE"), primary_key=True
    )
    counterparty_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("finance.counterparties.id", ondelete="SET NULL"), index=True
    )
    counterparty_source: Mapped[Source | None] = mapped_column(_enum(Source, "source"))
    # Overrides the kind the sign implies, e.g. a deposit to a broker the hub doesn't sync yet.
    kind_override: Mapped[TransactionKind | None] = mapped_column(
        _enum(TransactionKind, "transaction_kind")
    )
    kind_source: Mapped[Source | None] = mapped_column(_enum(Source, "source"))
    note: Mapped[str | None] = mapped_column(Text)
    tags: Mapped[list[str]] = mapped_column(ARRAY(Text), server_default=text("'{}'"))
    # Recomputed by every rules run; kept apart so a run never touches tags added by hand.
    rule_tags: Mapped[list[str]] = mapped_column(ARRAY(Text), server_default=text("'{}'"))
    # The user removed its split: no rule splits it again.
    unsplit: Mapped[bool] = mapped_column(Boolean, server_default=text("false"))
    # The recurring series it belongs to, found by detection (finance/recurring).
    recurring_series_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("finance.recurring_series.id", ondelete="SET NULL"), index=True
    )
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class Rule(Base):
    """Ordered conditions and actions; the format is defined in categorize/rules.py."""

    __tablename__ = "rules"
    __table_args__ = {"schema": SCHEMA}  # noqa: RUF012

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid7)
    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("core.users.id", ondelete="CASCADE"), index=True
    )
    name: Mapped[str] = mapped_column(String(100))
    position: Mapped[int] = mapped_column(Integer)
    enabled: Mapped[bool] = mapped_column(Boolean, server_default=text("true"))
    match: Mapped[RuleMatch] = mapped_column(_enum(RuleMatch, "rule_match"))
    conditions: Mapped[list[dict[str, Any]]] = mapped_column(JSONB)
    actions: Mapped[list[dict[str, Any]]] = mapped_column(JSONB)
    stop_processing: Mapped[bool] = mapped_column(Boolean, server_default=text("false"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class CategoryAssignment(Base):
    """A user's category for a transaction. One row per transaction and user for now; the table
    allows several, so splits can come later without a schema change (ADR-0007)."""

    __tablename__ = "category_assignments"
    __table_args__ = {"schema": SCHEMA}  # noqa: RUF012

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid7)
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("core.users.id", ondelete="CASCADE"))
    transaction_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("finance.transactions.id", ondelete="CASCADE"), index=True
    )
    category_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("finance.categories.id", ondelete="CASCADE"), index=True
    )
    amount: Mapped[Decimal | None] = mapped_column(Money)  # null: the whole transaction
    source: Mapped[Source] = mapped_column(_enum(Source, "source"))
    rule_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("finance.rules.id", ondelete="SET NULL")
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class Transfer(Base):
    """Money moving between two of a user's accounts: not income, not spending."""

    __tablename__ = "transfers"
    __table_args__ = (
        # Per user: each owner of a joint account pairs its side with their own account.
        UniqueConstraint("user_id", "outgoing_id", name="uq_transfers_user_id_outgoing_id"),
        UniqueConstraint("user_id", "incoming_id", name="uq_transfers_user_id_incoming_id"),
        {"schema": SCHEMA},
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid7)
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("core.users.id", ondelete="CASCADE"))
    outgoing_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("finance.transactions.id", ondelete="CASCADE"), index=True
    )
    incoming_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("finance.transactions.id", ondelete="CASCADE"), index=True
    )
    source: Mapped[Source] = mapped_column(_enum(Source, "source"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class TransferDismissal(Base):
    """A pair the user unlinked: transfer matching never links it again."""

    __tablename__ = "transfer_dismissals"
    __table_args__ = {"schema": SCHEMA}  # noqa: RUF012

    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("core.users.id", ondelete="CASCADE"), primary_key=True
    )
    outgoing_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("finance.transactions.id", ondelete="CASCADE"), primary_key=True
    )
    incoming_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("finance.transactions.id", ondelete="CASCADE"), primary_key=True
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class Budget(Base):
    """A monthly limit on an expense category or group, or on all spending when `category_id`
    is null (ADR-0007, "Budgets"). Its amounts are in `budget_limits`; what's spent is computed
    on read (finance/budgets.py)."""

    __tablename__ = "budgets"
    __table_args__ = (
        # One overall budget per user; a plain unique treats the nulls as distinct.
        Index(
            "uq_budgets_user_id_overall",
            "user_id",
            unique=True,
            postgresql_where=text("category_id IS NULL"),
        ),
        {"schema": SCHEMA},
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid7)
    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("core.users.id", ondelete="CASCADE"), index=True
    )
    category_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("finance.categories.id", ondelete="CASCADE"), unique=True
    )
    # Whether money left over carries into the next month.
    rollover: Mapped[bool] = mapped_column(Boolean, server_default=text("false"))
    overspend: Mapped[Overspend] = mapped_column(
        _enum(Overspend, "overspend"), server_default=Overspend.FORGIVE
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class BudgetLimit(Base):
    """A budget's amount in euros from a month on, until its next row: changing a budget
    "from this month" keeps past months as they were."""

    __tablename__ = "budget_limits"
    __table_args__ = (
        CheckConstraint("amount >= 0", name="amount_not_negative"),
        CheckConstraint("extract(day from starts_on) = 1", name="starts_on_first_of_month"),
        {"schema": SCHEMA},
    )

    budget_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("finance.budgets.id", ondelete="CASCADE"), primary_key=True
    )
    starts_on: Mapped[date] = mapped_column(Date, primary_key=True)
    amount: Mapped[Decimal] = mapped_column(Money)


class RecurringSeries(Base):
    """Payments (or income) that repeat on a cadence, found by detection (ADR-0007). Detection
    rewrites everything but the user's choices: `review`, `custom_name`, `cancelled_on`."""

    __tablename__ = "recurring_series"
    __table_args__ = {"schema": SCHEMA}  # noqa: RUF012

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid7)
    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("core.users.id", ondelete="CASCADE"), index=True
    )
    # One account's payments, as this user sees them.
    account_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("finance.accounts.id", ondelete="CASCADE"), index=True
    )
    counterparty_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("finance.counterparties.id", ondelete="SET NULL")
    )
    match_key: Mapped[str] = mapped_column(Text)  # what its transactions were grouped by
    name: Mapped[str] = mapped_column(String(100))
    custom_name: Mapped[str | None] = mapped_column(String(100))
    cadence: Mapped[Cadence] = mapped_column(_enum(Cadence, "cadence"))
    kind: Mapped[TransactionKind] = mapped_column(_enum(TransactionKind, "transaction_kind"))
    expected_amount: Mapped[Decimal] = mapped_column(Money)  # signed, like transactions
    currency: Mapped[str] = mapped_column(String(3))
    amount_varies: Mapped[bool] = mapped_column(Boolean, server_default=text("false"))
    occurrences: Mapped[int] = mapped_column(Integer)
    first_seen_on: Mapped[date] = mapped_column(Date)
    last_seen_on: Mapped[date] = mapped_column(Date)
    next_expected_on: Mapped[date] = mapped_column(Date)
    # The latest price change: the amount before it, and when the new one first appeared.
    previous_amount: Mapped[Decimal | None] = mapped_column(Money)
    amount_changed_on: Mapped[date | None] = mapped_column(Date)
    status: Mapped[RecurringStatus] = mapped_column(_enum(RecurringStatus, "recurring_status"))
    review: Mapped[Review] = mapped_column(
        _enum(Review, "recurring_review"), server_default=Review.SUGGESTED
    )
    cancelled_on: Mapped[date | None] = mapped_column(Date)  # set by the user
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class Person(Base):
    """Somebody the user splits payments with (ADR-0012): a name in their hub, not a user."""

    __tablename__ = "people"
    __table_args__ = (
        UniqueConstraint("user_id", "name", name="uq_people_user_id_name"),
        {"schema": SCHEMA},
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid7)
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("core.users.id", ondelete="CASCADE"))
    name: Mapped[str] = mapped_column(String(60))
    archived_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class Split(Base):
    """A payment the user made for others too. The user's own part is what the shares leave.
    It keeps what the payment was, so the debts outlive it if its account goes.

    With `paid_by`, somebody else paid instead: it's entered by hand, in euros, `total` is the
    user's part, and the one share is that same amount, which the user owes them."""

    __tablename__ = "splits"
    __table_args__ = (
        UniqueConstraint("user_id", "transaction_id", name="uq_splits_user_id_transaction_id"),
        CheckConstraint("total > 0", name="ck_splits_total"),
        CheckConstraint(
            "paid_by IS NULL OR (transaction_id IS NULL AND refund_of IS NULL"
            " AND currency = 'EUR')",
            name="ck_splits_paid_by",
        ),
        {"schema": SCHEMA},
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid7)
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("core.users.id", ondelete="CASCADE"))
    # Null once the payment is gone.
    transaction_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("finance.transactions.id", ondelete="SET NULL"), index=True
    )
    title: Mapped[str] = mapped_column(String(200))
    on: Mapped[date] = mapped_column(Date)
    total: Mapped[Decimal] = mapped_column(Money)
    currency: Mapped[str] = mapped_column(String(3))
    method: Mapped[SplitMethod] = mapped_column(_enum(SplitMethod, "split_method"))
    own_parts: Mapped[int] = mapped_column(Integer, server_default=text("1"))
    # Set on money back for a split payment: its shares lower what each person owes.
    refund_of: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("finance.splits.id", ondelete="CASCADE"), index=True
    )
    paid_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("finance.people.id", ondelete="CASCADE"), index=True
    )
    # The rule that made it, until the user changes it by hand.
    rule_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("finance.rules.id", ondelete="SET NULL")
    )
    # Only what somebody else paid has its own: a payment's is its transaction's.
    category_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("finance.categories.id", ondelete="SET NULL")
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class SplitShare(Base):
    """What one person owes the user of a split, in the payment's currency."""

    __tablename__ = "split_shares"
    __table_args__ = (
        CheckConstraint("amount > 0", name="ck_split_shares_amount"),
        {"schema": SCHEMA},
    )

    split_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("finance.splits.id", ondelete="CASCADE"), primary_key=True
    )
    # A person with history can't be deleted: past spending would change.
    person_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("finance.people.id", ondelete="CASCADE"), primary_key=True, index=True
    )
    amount: Mapped[Decimal] = mapped_column(Money)
    parts: Mapped[int] = mapped_column(Integer, server_default=text("1"))


class SplitGroup(Base):
    """People the user often splits with, and how: only a shortcut, nothing depends on it."""

    __tablename__ = "split_groups"
    __table_args__ = (
        UniqueConstraint("user_id", "name", name="uq_split_groups_user_id_name"),
        {"schema": SCHEMA},
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid7)
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("core.users.id", ondelete="CASCADE"))
    name: Mapped[str] = mapped_column(String(60))
    own_parts: Mapped[int] = mapped_column(Integer, server_default=text("1"))


class SplitGroupMember(Base):
    __tablename__ = "split_group_members"
    __table_args__ = ({"schema": SCHEMA},)

    group_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("finance.split_groups.id", ondelete="CASCADE"), primary_key=True
    )
    person_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("finance.people.id", ondelete="CASCADE"), primary_key=True, index=True
    )
    parts: Mapped[int] = mapped_column(Integer, server_default=text("1"))


class Settlement(Base):
    """What lowers a debt, in euros. Positive: the person owes less. A write-off is spending on
    its day, in its category."""

    __tablename__ = "settlements"
    __table_args__ = (
        CheckConstraint("amount <> 0", name="ck_settlements_amount"),
        UniqueConstraint(
            "transaction_id", "person_id", name="uq_settlements_transaction_id_person_id"
        ),
        Index("ix_settlements_user_id_on", "user_id", "on"),
        {"schema": SCHEMA},
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid7)
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("core.users.id", ondelete="CASCADE"))
    person_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("finance.people.id", ondelete="CASCADE"), index=True
    )
    method: Mapped[SettlementMethod] = mapped_column(_enum(SettlementMethod, "settlement_method"))
    amount: Mapped[Decimal] = mapped_column(Money)
    on: Mapped[date] = mapped_column(Date)
    category_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("finance.categories.id", ondelete="SET NULL")
    )
    # A bank payment's: null once the payment is gone.
    transaction_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("finance.transactions.id", ondelete="SET NULL")
    )
    # How much of the payment it is, in its currency and with its sign.
    transaction_amount: Mapped[Decimal | None] = mapped_column(Money)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class PersonName(Base):
    """A sender's name, as `splits_match.sender_key` reads it, that was once a person's."""

    __tablename__ = "person_names"
    __table_args__ = ({"schema": SCHEMA},)

    person_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("finance.people.id", ondelete="CASCADE"), primary_key=True
    )
    name: Mapped[str] = mapped_column(String(200), primary_key=True)


class SettlementDismissal(Base):
    """A payment the user said isn't a person paying them back: never suggested again."""

    __tablename__ = "settlement_dismissals"
    __table_args__ = ({"schema": SCHEMA},)

    transaction_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("finance.transactions.id", ondelete="CASCADE"), primary_key=True
    )
    person_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("finance.people.id", ondelete="CASCADE"), primary_key=True, index=True
    )
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("core.users.id", ondelete="CASCADE"))
