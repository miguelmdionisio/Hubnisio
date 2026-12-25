import { useQuery, useQueryClient } from '@tanstack/react-query';
import { Link } from '@tanstack/react-router';
import { ChevronRight } from 'lucide-react';
import { type ReactNode, useEffect, useRef, useState } from 'react';
import {
  getNetWorthOptions,
  getSpendingMonthOptions,
  listBudgetsOptions,
  listTransactionsOptions,
  listUpcomingPaymentsOptions,
} from '@/api/@tanstack/react-query.gen';
import type { AccountOut, BudgetOut, BudgetsOut, UpcomingPayment } from '@/api/types.gen';
import { PageHeader } from '@/components/app-shell';
import { BudgetBar, monthPace } from '@/components/budget-bar';
import { Chip, useCategoryStyles } from '@/components/category-chip';
import { pillClass } from '@/components/pills';
import { Skeleton } from '@/components/ui/skeleton';
import { errorMessage } from '@/lib/errors';
import {
  formatMoney,
  formatMonthName,
  formatRelative,
  formatWholeMoney,
  parseDate,
} from '@/lib/format';
import { currentMonth, monthStart } from '@/lib/months';
import { cn } from '@/lib/utils';
import { accountTotals, BALANCE_LABELS, countsInTotal } from './finance/balances';
import { DayBars } from './finance/spending/charts';
import { balanceLabel } from './finance/splits/splits';
import { useSplits } from './finance/splits/use-splits';
import { TransactionDays } from './finance/transaction-rows';
import { useAccounts } from './finance/use-accounts';
import { useConnections, useSyncOnOpen } from './finance/use-connections';
import { AccountPager, type AccountSlide, showSlide } from './overview/account-pager';
import { netWorthChange } from './overview/chart-data';
import { QueryView } from './overview/panel';
import { SyncStatus } from './overview/sync-status';

const eur = (amount: string | number) => formatMoney(amount, 'EUR');
const whole = (amount: string | number) => formatWholeMoney(amount, 'EUR');
const DUE_DAYS = 7;
const COMING_UP_DAYS = 30;
const REVIEW_LIMIT = 200;
const LATEST = 5;

/** What the page remembers about the account shown, until the app has been left for a while. */
const SHOWN_KEY = ['overview-account'];
const ALL = 'all';

/** How much money there is, account by account, then what happened in the one shown. */
export function HomePage() {
  useSyncOnOpen();
  const queryClient = useQueryClient();
  const accounts = useAccounts();
  const { data: connections } = useConnections();
  const pager = useRef<HTMLElement>(null);
  const [shown, setShown] = useState(() => queryClient.getQueryData<string>(SHOWN_KEY));

  const banks = accounts.listed.filter((account) => !account.is_investment);
  const syncing = new Set(
    connections?.filter((connection) => connection.syncing).flatMap((c) => c.account_ids),
  );
  const slides = banks.map((account) => accountSlide(account, syncing.has(account.id)));
  if (banks.length > 0) slides.push(allSlide(banks));
  const index = Math.max(
    slides.findIndex((slide) => slide.id === shown),
    0,
  );
  const account = banks[index]; // none on "All accounts"

  const show = (to: number) => {
    const id = slides[to]?.id;
    setShown(id);
    queryClient.setQueryData(SHOWN_KEY, id);
  };
  const jump = (to: number) => {
    showSlide(pager.current, to);
    show(to);
  };

  // The accounts a swipe away, so their figures are there when they come.
  const near = [banks[index - 1]?.id, banks[index + 1]?.id].filter(Boolean).join();
  useEffect(() => {
    for (const id of near ? near.split(',') : []) {
      void queryClient.prefetchQuery(latestOptions(id));
      void queryClient.prefetchQuery(spentOptions(id));
    }
  }, [near, queryClient]);

  return (
    <>
      <PageHeader title="Overview" />
      {accounts.isPending ? (
        <Skeleton className="h-[134px] w-full" />
      ) : accounts.isError ? (
        <p className="text-[13px] text-muted-foreground">{errorMessage(accounts.error)}</p>
      ) : (
        slides.length > 0 && (
          <AccountPager pager={pager} slides={slides} index={index} onChange={show} />
        )
      )}
      <SyncStatus />
      {!accounts.isPending && (
        <>
          {!account && <Everything accounts={banks} onOpen={jump} />}
          <div className="grid gap-x-10 md:grid-cols-[1.2fr_1fr]">
            <Latest accountId={account?.id} />
            <Spent accountId={account?.id} />
          </div>
        </>
      )}
      <div className="grid gap-x-10 md:grid-cols-[1.2fr_1fr]">
        <Budgets />
        <ComingUp />
        <Owed />
      </div>
    </>
  );
}

const latestOptions = (accountId?: string) =>
  listTransactionsOptions({ query: { account_id: accountId, limit: LATEST } });
const spentOptions = (accountId?: string) =>
  getSpendingMonthOptions({
    query: { month: monthStart(currentMonth()), account_id: accountId },
  });

function accountSlide(account: AccountOut, syncing: boolean): AccountSlide {
  const { balance } = account;
  const kind = balance && BALANCE_LABELS[balance.balance_type];
  return {
    id: account.id,
    name: account.name,
    detail:
      account.shared_with.length > 0
        ? `with ${account.shared_with.join(' and ')}`
        : account.institution_name,
    amounts: [balance ? formatMoney(balance.amount, balance.currency) : '—'],
    note: syncing
      ? 'Updating…'
      : balance
        ? `${kind ? `${kind[0]?.toUpperCase()}${kind.slice(1)}, updated` : 'Updated'} ${formatRelative(balance.fetched_at)}`
        : 'Not synced yet',
  };
}

function allSlide(banks: AccountOut[]): AccountSlide {
  const counted = banks.filter(countsInTotal);
  const totals = accountTotals(banks);
  return {
    id: ALL,
    name: 'All accounts',
    detail: `${counted.length} account${counted.length === 1 ? '' : 's'}`,
    amounts:
      totals.length > 0 ? totals.map(([currency, sum]) => formatMoney(sum, currency)) : ['—'],
    note: counted.length < banks.length ? 'Those in your net worth' : 'Total',
  };
}

/** Under "All accounts": each balance, and net worth with the investments. */
function Everything({
  accounts,
  onOpen,
}: {
  accounts: AccountOut[];
  onOpen: (index: number) => void;
}) {
  const netWorth = useQuery(getNetWorthOptions());
  const row =
    '-mx-3 flex w-[calc(100%+1.5rem)] items-center gap-3 rounded-xl px-3 py-[11px] text-left tabular-nums hover:bg-surface';
  return (
    <section aria-label="Balances" className="mt-5">
      <ul>
        {accounts.map((account, index) => (
          <li key={account.id}>
            <button type="button" className={row} onClick={() => onOpen(index)}>
              <span className="min-w-0 flex-1 truncate font-semibold">
                {account.name}
                <span className="font-normal text-muted-foreground">
                  {' '}
                  · {account.institution_name}
                </span>
              </span>
              <span className="font-[650]">
                {account.balance
                  ? formatMoney(account.balance.amount, account.balance.currency)
                  : '—'}
              </span>
            </button>
          </li>
        ))}
        <li className="border-t">
          <Link to="/finance/accounts" className={row}>
            <span className="min-w-0 flex-1 font-semibold">Net worth</span>
            {netWorth.isPending ? (
              <Skeleton className="h-10 w-24" />
            ) : netWorth.isError ? (
              <span title={errorMessage(netWorth.error)}>—</span>
            ) : (
              <span className="text-right font-[650]">
                {eur(netWorth.data.total)}
                <NetWorthDelta points={netWorth.data.points} />
              </span>
            )}
          </Link>
        </li>
      </ul>
    </section>
  );
}

function Latest({ accountId }: { accountId?: string }) {
  const latest = useQuery(latestOptions(accountId));
  return (
    <section aria-labelledby="latest" className="min-w-0">
      <SectionTitle
        id="latest"
        link={
          <Link to="/finance/transactions" search={{ account: accountId }} className={linkClass}>
            See all
            <ChevronRight className="size-4" aria-hidden />
          </Link>
        }
      >
        Latest
      </SectionTitle>
      <QueryView query={latest} skeleton="h-[340px]">
        {(data) => <TransactionDays items={data.items} pending={false} showAccount={!accountId} />}
      </QueryView>
      <ToReview />
    </section>
  );
}

function Spent({ accountId }: { accountId?: string }) {
  const spending = useQuery(spentOptions(accountId));
  return (
    <section aria-labelledby="spent" className="min-w-0">
      <SectionTitle
        id="spent"
        link={
          <Link to="/finance/spending" search={{ account: accountId }} className={linkClass}>
            Spending
            <ChevronRight className="size-4" aria-hidden />
          </Link>
        }
      >
        Spent this month
      </SectionTitle>
      <QueryView query={spending} skeleton="h-[222px]">
        {(data) => (
          <>
            <Figure>{whole(data.total)}</Figure>
            <Delta
              amount={Number(data.total) - Number(data.previous_to_date)}
              against={formatMonthName(data.previous.month)}
            />
            <DayBars days={data.days} average={data.daily_average} height={150} narrow />
          </>
        )}
      </QueryView>
    </section>
  );
}

function Budgets() {
  const budgets = useQuery(listBudgetsOptions({ query: { month: monthStart(currentMonth()) } }));
  return (
    <section aria-labelledby="budgets" className="min-w-0">
      <SectionTitle
        id="budgets"
        link={
          <Link to="/finance/budgets" className={linkClass}>
            Budgets
            <ChevronRight className="size-4" aria-hidden />
          </Link>
        }
      >
        Left to spend
      </SectionTitle>
      <QueryView query={budgets} skeleton="h-[160px]">
        {(data) => (
          <>
            <LeftToSpend data={data} />
            <BudgetRows data={data} />
          </>
        )}
      </QueryView>
    </section>
  );
}

/** What others owe, once a payment has been split. */
function Owed() {
  const { data } = useSplits();
  if (!data?.people.some((person) => person.entries > 0)) return null;
  const open = data.people.filter((person) => Number(person.balance) !== 0).length;
  return (
    <section aria-labelledby="owed" className="min-w-0">
      <SectionTitle
        id="owed"
        link={
          <Link to="/finance/splits" className={linkClass}>
            Splits
            <ChevronRight className="size-4" aria-hidden />
          </Link>
        }
      >
        {balanceLabel(data.net)}
      </SectionTitle>
      <Figure>{eur(Math.abs(Number(data.net)))}</Figure>
      {open > 0 && (
        <Sub>
          {open} {open === 1 ? 'person' : 'people'}
        </Sub>
      )}
    </section>
  );
}

function ComingUp() {
  const upcoming = useQuery(listUpcomingPaymentsOptions({ query: { days: COMING_UP_DAYS } }));
  return (
    <section aria-labelledby="coming-up" className="min-w-0">
      <SectionTitle
        id="coming-up"
        link={
          <Link to="/finance/recurring" className={linkClass}>
            See all
            <ChevronRight className="size-4" aria-hidden />
          </Link>
        }
      >
        Coming up
      </SectionTitle>
      <QueryView query={upcoming} skeleton="h-[260px]">
        {(data) => {
          const payments = data.filter((payment) => payment.kind === 'expense');
          return (
            <>
              <DueSoon payments={payments} />
              <Payments payments={payments} />
            </>
          );
        }}
      </QueryView>
    </section>
  );
}

const linkClass =
  'tap-area ml-auto flex items-center gap-0.5 text-[13.5px] font-semibold text-primary [--tap-y:12px]';

function SectionTitle({
  id,
  link,
  children,
}: {
  id: string;
  link: ReactNode;
  children: ReactNode;
}) {
  return (
    <div className="mt-7 mb-2 flex items-center">
      <h2 id={id} className="text-base font-bold">
        {children}
      </h2>
      {link}
    </div>
  );
}

function Figure({ className, children }: { className?: string; children: ReactNode }) {
  return (
    <strong className={cn('block text-2xl font-bold tracking-[-0.02em] tabular-nums', className)}>
      {children}
    </strong>
  );
}

function Sub({ className, children }: { className?: string; children: ReactNode }) {
  return (
    <span className={cn('block text-[13px] font-semibold text-muted-foreground', className)}>
      {children}
    </span>
  );
}

function Delta({ amount, against }: { amount: number; against: string }) {
  return (
    <Sub className={amount > 0 ? 'text-destructive' : 'text-good'}>
      {amount > 0 ? '+' : '−'}
      {whole(Math.abs(amount))} vs {against}
    </Sub>
  );
}

function daysLeft(today = new Date()): number {
  return new Date(today.getFullYear(), today.getMonth() + 1, 0).getDate() - today.getDate();
}

/** What's left of the overall budget, else of the category budgets. */
function LeftToSpend({ data }: { data: BudgetsOut }) {
  const figures = data.overall
    ? { spent: data.overall.spent, available: data.overall.available }
    : data.budgets.length > 0
      ? { spent: data.total_spent, available: data.total_available }
      : null;
  if (!figures) return null; // the rows offer to set one
  const left = Number(figures.available) - Number(figures.spent);
  const days = daysLeft();
  return (
    <>
      <Figure className={cn(left < 0 && 'text-destructive')}>
        {left < 0 ? `${whole(-left)} over` : whole(left)}
      </Figure>
      <Sub className="mb-1">
        {days} day{days === 1 ? '' : 's'} left
      </Sub>
    </>
  );
}

function paymentEur(payment: UpcomingPayment): number {
  return Number(payment.amount_eur ?? 0);
}

function DueSoon({ payments }: { payments: UpcomingPayment[] }) {
  const limit = new Date();
  limit.setDate(limit.getDate() + DUE_DAYS);
  const due = payments.filter((payment) => parseDate(payment.on) <= limit);
  const total = due.reduce((sum, payment) => sum + Math.abs(paymentEur(payment)), 0);
  if (payments.length === 0) return null;
  return (
    <>
      <Figure>{eur(total)}</Figure>
      <Sub className="mb-1">
        {due.length === 0 ? 'Nothing due' : `${due.length} bill${due.length === 1 ? '' : 's'}`} in{' '}
        {DUE_DAYS} days
      </Sub>
    </>
  );
}

function NetWorthDelta({ points }: { points: Parameters<typeof netWorthChange>[0] }) {
  const change = netWorthChange(points);
  if (!change) return null;
  return (
    <Sub className={cn(change.amount > 0 && 'text-good', change.amount < 0 && 'text-destructive')}>
      <span title={`${change.days} days`}>
        {change.amount > 0 ? '+' : change.amount < 0 ? '−' : ''}
        {whole(Math.abs(change.amount))}
      </span>
    </Sub>
  );
}

/** The overall budget, then each budget, with a tick where the month has got to. */
function BudgetRows({ data }: { data: BudgetsOut }) {
  const styleOf = useCategoryStyles();
  if (!data.overall && data.budgets.length === 0) {
    return (
      <Link to="/finance/budgets" className={cn(pillClass, 'mt-2')}>
        Set a budget
      </Link>
    );
  }
  const pace = monthPace();
  const row = (
    name: string,
    budget: BudgetOut | NonNullable<BudgetsOut['overall']>,
    color?: string,
  ) => {
    const remaining = Number(budget.remaining);
    const over = remaining < 0;
    return (
      <>
        <span className="mb-2 flex justify-between gap-2.5 text-sm tabular-nums">
          <b className="truncate font-semibold">{name}</b>
          <span
            className={cn(
              'shrink-0 text-muted-foreground',
              over && 'font-semibold text-destructive',
            )}
          >
            {over ? `${whole(-remaining)} over` : `${whole(remaining)} left`}
          </span>
        </span>
        <BudgetBar
          label={name}
          spent={budget.spent}
          available={budget.available}
          over={over}
          color={color}
          pace={pace}
        />
      </>
    );
  };
  const rowClass = '-mx-3 block rounded-xl px-3 py-[11px] hover:bg-surface';
  return (
    <ul>
      {data.overall && (
        <li>
          <Link to="/finance/budgets" className={rowClass}>
            {row('All spending', data.overall)}
          </Link>
        </li>
      )}
      {data.budgets.slice(0, 6).map((budget) => (
        <li key={budget.category_id}>
          <Link
            to="/finance/spending/category/$id"
            params={{ id: budget.category_id }}
            className={rowClass}
          >
            {row(budget.name, budget, styleOf(budget.category_id).color)}
          </Link>
        </li>
      ))}
    </ul>
  );
}

const shortDate = (isoDate: string) =>
  new Intl.DateTimeFormat('en-GB', { day: 'numeric', month: 'short' }).format(parseDate(isoDate));

/** The next confirmed payments. */
function Payments({ payments }: { payments: UpcomingPayment[] }) {
  if (payments.length === 0) {
    return (
      <Link to="/finance/recurring" className={cn(pillClass, 'mt-2')}>
        Confirm recurring payments
      </Link>
    );
  }
  return (
    <ul>
      {payments.slice(0, 4).map((payment) => (
        <li
          key={`${payment.series_id}-${payment.on}`}
          className="grid grid-cols-[auto_minmax(0,1fr)_auto] items-center gap-3.5 border-b py-2.5 tabular-nums last:border-0"
        >
          <Chip letter={payment.name} size="sm" />
          <span className="min-w-0">
            <span className="block truncate font-semibold">{payment.name}</span>
            <span className="block text-[13px] text-muted-foreground">{shortDate(payment.on)}</span>
          </span>
          <span className="font-[650]">
            {payment.amount_eur !== null
              ? `−${eur(Math.abs(Number(payment.amount_eur)))}`
              : formatMoney(payment.amount, payment.currency)}
          </span>
        </li>
      ))}
    </ul>
  );
}

/** What still needs a look: uncategorized this month, and AI suggestions. */
function ToReview() {
  const from = monthStart(currentMonth());
  const uncategorized = useQuery(
    listTransactionsOptions({
      query: { uncategorized: true, date_from: from, limit: REVIEW_LIMIT },
    }),
  );
  const suggested = useQuery(
    listTransactionsOptions({ query: { source: 'ai', limit: REVIEW_LIMIT } }),
  );
  const count = (page: typeof uncategorized.data) =>
    page ? (page.next_cursor ? `${REVIEW_LIMIT}+` : String(page.items.length)) : '0';
  const open = uncategorized.data?.items.length ?? 0;
  const ai = suggested.data?.items.length ?? 0;
  // Its room is kept while it loads, so nothing below it moves later (M9 P5).
  if (uncategorized.isPending || suggested.isPending) {
    return <Skeleton className="mt-3 h-[34px] w-44 rounded-full md:h-9" />;
  }
  if (open === 0 && ai === 0) return null;
  return (
    <Link
      to="/finance/transactions"
      search={{ view: 'review' }}
      className={cn(pillClass, 'mt-3 bg-primary-soft text-primary hover:bg-primary-soft')}
      title={`${count(uncategorized.data)} uncategorized this month · ${count(suggested.data)} suggested by AI`}
    >
      {open > 0 && `${count(uncategorized.data)} uncategorized`}
      {open > 0 && ai > 0 && ' · '}
      {ai > 0 && `${count(suggested.data)} suggested`}
    </Link>
  );
}
