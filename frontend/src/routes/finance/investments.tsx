import { keepPreviousData, type UseQueryResult, useQuery } from '@tanstack/react-query';
import { Link } from '@tanstack/react-router';
import { Coins } from 'lucide-react';
import { type ReactNode, useState } from 'react';
import {
  Area,
  AreaChart,
  Bar,
  BarChart,
  CartesianGrid,
  ComposedChart,
  Line,
  XAxis,
  YAxis,
} from 'recharts';
import {
  getInvestmentReturnsOptions,
  getInvestmentsOptions,
} from '@/api/@tanstack/react-query.gen';
import type {
  Holding,
  InvestmentAccount,
  InvestmentCheck,
  InvestmentReturns,
  InvestmentReturnsOut,
  ReturnGap,
} from '@/api/types.gen';
import { PageHeader } from '@/components/app-shell';
import { Chip, hueAt, nameStyle } from '@/components/category-chip';
import { DetailSheet, Facts } from '@/components/detail-sheet';
import { Headline } from '@/components/headline';
import { Segmented } from '@/components/segmented';
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card';
import {
  type ChartConfig,
  ChartContainer,
  ChartLegend,
  ChartLegendContent,
  ChartTooltip,
  ChartTooltipContent,
} from '@/components/ui/chart';
import { Skeleton } from '@/components/ui/skeleton';
import {
  formatCompactMoney,
  formatDate,
  formatMoney,
  formatMonth,
  formatMonthName,
  formatPercent,
  formatQuantity,
  formatRelative,
  formatShortMonth,
} from '@/lib/format';
import { cn } from '@/lib/utils';
import { axisTicks } from '../overview/chart-data';
import { Note, QueryView } from '../overview/panel';
import { MoneyRow } from './money-row';
import { ListPanel, rowClass } from './transaction-rows';

const MONTHS = 12;

const incomeConfig = {
  dividends: { label: 'Dividends', color: 'var(--chart-2)' },
  interest: { label: 'Interest', color: 'var(--chart-4)' },
} satisfies ChartConfig;

const valueConfig = {
  value: { label: 'Value', color: 'var(--chart-1)' },
  net_deposits: { label: 'Net deposits', color: 'var(--chart-3)' },
} satisfies ChartConfig;

type Period = '1m' | '3m' | 'ytd' | '1y' | 'all';

const PERIODS: { value: Period; label: string; said: string }[] = [
  { value: '1m', label: '1M', said: 'in a month' },
  { value: '3m', label: '3M', said: 'in 3 months' },
  { value: 'ytd', label: 'YTD', said: 'this year' },
  { value: '1y', label: '1Y', said: 'in a year' },
  { value: 'all', label: 'All', said: 'all time' },
];

/** The period's first day; none for all time, which starts at the account's first movement. */
function periodStart(period: Period, today = new Date()): string | undefined {
  const [year, month, day] = [today.getFullYear(), today.getMonth(), today.getDate()];
  const starts: Record<Period, Date | undefined> = {
    '1m': new Date(year, month - 1, day + 1),
    '3m': new Date(year, month - 3, day + 1),
    ytd: new Date(year, 0, 1),
    '1y': new Date(year - 1, month, day + 1),
    all: undefined,
  };
  const start = starts[period];
  if (!start) return undefined;
  const pad = (part: number) => String(part).padStart(2, '0');
  return `${start.getFullYear()}-${pad(start.getMonth() + 1)}-${pad(start.getDate())}`;
}

/** Investment accounts as of their latest sync (ADR-0008): value, holdings, returns, income. */
export function InvestmentsPage() {
  const investments = useQuery(getInvestmentsOptions({ query: { months: MONTHS } }));
  const [period, setPeriod] = useState<Period>('1y');
  const returns = useQuery({
    ...getInvestmentReturnsOptions({ query: { date_from: periodStart(period) } }),
    placeholderData: keepPreviousData,
  });
  return (
    <>
      <PageHeader title="Investments" />
      <QueryView query={investments} skeleton="h-72">
        {(data) =>
          data.accounts.length === 0 ? (
            <Card className="max-w-xl">
              <CardHeader>
                <CardTitle>No investment accounts</CardTitle>
                <CardDescription>
                  A Trading 212 account appears here once it's linked, on{' '}
                  <Link to="/finance/connections" className="underline underline-offset-4">
                    Bank connections
                  </Link>
                  .
                </CardDescription>
              </CardHeader>
            </Card>
          ) : (
            <div className="max-w-3xl space-y-12">
              {data.accounts.map((account) => (
                <AccountSection
                  key={account.id}
                  account={account}
                  months={data.months}
                  returns={returns}
                  period={period}
                  onPeriod={setPeriod}
                />
              ))}
            </div>
          )
        }
      </QueryView>
    </>
  );
}

function AccountSection({
  account,
  months,
  returns,
  period,
  onPeriod,
}: {
  account: InvestmentAccount;
  months: string[];
  returns: UseQueryResult<InvestmentReturnsOut, unknown>;
  period: Period;
  onPeriod: (period: Period) => void;
}) {
  const money = (amount: string) => formatMoney(amount, account.currency);
  const shown = returns.data?.accounts.find((other) => other.id === account.id);
  return (
    <section aria-label={account.name} className="space-y-7">
      {account.as_of === null ? (
        <Card size="sm" className="max-w-xl">
          <CardHeader>
            <CardTitle>No holdings yet</CardTitle>
            <CardDescription>
              They're read at the next sync.{' '}
              <Link to="/finance/connections" className="underline underline-offset-4">
                Sync it now
              </Link>
            </CardDescription>
          </CardHeader>
        </Card>
      ) : (
        <>
          <div>
            <Headline
              name={account.name}
              detail={formatRelative(account.as_of)}
              amounts={[account.value === null ? '—' : money(account.value)]}
            >
              <PeriodResult returns={shown} period={period} />
            </Headline>
            {shown ? <ValueTrend returns={shown} /> : <Skeleton className="h-52 w-full" />}
            <div className="mt-3 flex justify-center md:justify-start">
              <Segmented label="Period" value={period} onChange={onPeriod} options={PERIODS} />
            </div>
          </div>
          <Holdings account={account} money={money} />
          <ReturnsCard id={account.id} query={returns} />
        </>
      )}
      {account.check && account.value !== null && (
        <CheckCard check={account.check} value={account.value} money={money} />
      )}
      <IncomeCard account={account} months={months} />
    </section>
  );
}

/** "+€812.80 · 9.5% in a year": the result over the period and what the money earned. */
function PeriodResult({ returns, period }: { returns?: InvestmentReturns; period: Period }) {
  const total = returns?.breakdown?.total;
  if (!returns || total === undefined) return <>Cash and holdings</>;
  const rate = returns.money_weighted;
  return (
    <>
      <span className={cn('font-semibold', toneClass(total))}>
        {signed(total, (amount) => formatMoney(amount, returns.currency))}
        {rate !== null && ` · ${formatPercent(rate, true)}`}
      </span>
      {PERIODS.find((option) => option.value === period)?.said}
    </>
  );
}

const trendConfig = { value: { label: 'Value', color: 'var(--primary)' } } satisfies ChartConfig;

/** The account's value each day of the period, in the colour of its result. */
function ValueTrend({ returns }: { returns: InvestmentReturns }) {
  const points = returns.points
    .filter((point) => point.value !== null)
    .map((point) => ({ on: point.on, value: Number(point.value) }));
  if (points.length < 2) return null;
  const color = Number(returns.breakdown?.total ?? 0) < 0 ? 'var(--destructive)' : 'var(--good)';
  return (
    <ChartContainer config={trendConfig} className="aspect-auto h-52 w-full">
      <AreaChart data={points} margin={{ top: 8, right: 0, bottom: 0, left: 0 }}>
        <XAxis dataKey="on" hide />
        <YAxis
          orientation="right"
          width={52}
          domain={['auto', 'auto']}
          tickLine={false}
          axisLine={false}
          tickCount={3}
          tickFormatter={(value) => formatCompactMoney(value, returns.currency)}
        />
        <ChartTooltip
          content={
            <ChartTooltipContent
              hideIndicator
              valueFormatter={(value) => formatMoney(Number(value), returns.currency)}
              labelFormatter={(_, payload) => formatDate(String(payload[0]?.payload.on))}
            />
          }
        />
        <Area
          dataKey="value"
          type="monotone"
          stroke={color}
          fill={color}
          fillOpacity={0.12}
          strokeWidth={2.4}
          dot={false}
          isAnimationActive={false}
        />
      </AreaChart>
    </ChartContainer>
  );
}

/** What the account is made of: a bar of its shares, then each holding and the cash. */
function Holdings({
  account,
  money,
}: {
  account: InvestmentAccount;
  money: (amount: string) => string;
}) {
  const [openTicker, setOpenTicker] = useState<string | null>(null);
  const opened = account.holdings.find((holding) => holding.ticker === openTicker);
  const parts = [
    ...account.holdings.map((holding, index) => ({
      key: holding.ticker,
      amount: Number(holding.value ?? 0),
      color: nameStyle(holding.name, hueAt(index)).color,
    })),
    { key: 'cash', amount: Number(account.cash ?? 0), color: 'var(--cat-grey)' },
  ].filter((part) => part.amount > 0);
  return (
    <section aria-label="Holdings">
      <h2 className="mb-3 text-base font-bold">Holdings</h2>
      <div aria-hidden className="mb-3 flex h-3 gap-[3px] overflow-hidden rounded-full">
        {parts.map((part) => (
          <span key={part.key} style={{ flex: part.amount, background: part.color }} />
        ))}
      </div>
      <ListPanel>
        <ul>
          {account.holdings.map((holding, index) => (
            <li key={holding.ticker}>
              <MoneyRow
                chip={<Chip style={nameStyle(holding.name, hueAt(index))} letter={holding.name} />}
                title={holding.name}
                sub={
                  <>
                    {sharesOf(holding)}
                    <span className="hidden md:inline">
                      {holding.current_price !== null && ` · ${priceOf(holding)} each`}
                      {holding.weight !== null && ` · ${formatPercent(holding.weight)}`}
                    </span>
                  </>
                }
                value={holding.value === null ? '—' : money(holding.value)}
                note={gainOf(holding, money)}
                tone={toneOf(holding.result)}
                onClick={() => setOpenTicker(holding.ticker)}
              />
            </li>
          ))}
          {account.cash !== null && (
            <li className={cn(rowClass, 'hover:bg-transparent')}>
              <Chip style={{ name: 'Cash', icon: Coins, color: 'var(--cat-grey)' }} />
              <span className="text-[15px] font-semibold">Cash</span>
              <span className="text-[15px] font-[650] tabular-nums">{money(account.cash)}</span>
            </li>
          )}
        </ul>
      </ListPanel>
      <div className="mt-4 px-3 text-sm">
        <Facts
          items={[
            ['Holdings cost', account.cost === null ? null : money(account.cost)],
            [
              'Result on them',
              account.result === null ? null : (
                <span key="result" className={toneClass(account.result)}>
                  {signed(account.result, money)}
                </span>
              ),
            ],
            [
              'Realised on sales',
              account.realised_result === null ? null : signed(account.realised_result, money),
            ],
          ]}
        />
      </div>
      <DetailSheet
        open={opened !== undefined}
        title={opened?.name}
        description={
          opened &&
          [opened.ticker, opened.type && typeLabel(opened.type)].filter(Boolean).join(' · ')
        }
        onClose={() => setOpenTicker(null)}
      >
        {opened && (
          <Facts
            items={[
              ['Value', opened.value === null ? '—' : money(opened.value)],
              ['Quantity', formatQuantity(opened.quantity)],
              ['Price', priceOf(opened)],
              ['Cost', opened.cost === null ? '—' : money(opened.cost)],
              [
                'Result',
                opened.result === null ? (
                  '—'
                ) : (
                  <span key="result" className={toneClass(opened.result)}>
                    {signed(opened.result, money)}
                  </span>
                ),
              ],
              ['Weight', opened.weight === null ? '—' : formatPercent(opened.weight)],
            ]}
          />
        )}
      </DetailSheet>
    </section>
  );
}

function sharesOf(holding: Holding): string {
  return `${formatQuantity(holding.quantity)} ${Number(holding.quantity) === 1 ? 'share' : 'shares'}`;
}

/** In the instrument's own currency, when it's known. */
function priceOf(holding: Holding): string {
  if (holding.current_price === null) return '—';
  return holding.instrument_currency
    ? formatMoney(holding.current_price, holding.instrument_currency)
    : formatQuantity(holding.current_price);
}

/** The result as a share of the cost; the amount when there's no cost to compare with. */
function gainOf(holding: Holding, money: (amount: string) => string): string | undefined {
  if (holding.result === null) return undefined;
  const cost = Number(holding.cost ?? 0);
  return cost > 0
    ? formatPercent(Number(holding.result) / cost, true)
    : signed(holding.result, money);
}

function toneOf(amount: string | null): 'good' | 'bad' | undefined {
  if (amount === null || Number(amount) === 0) return undefined;
  return Number(amount) > 0 ? 'good' : 'bad';
}

/** The value rebuilt from trades and daily prices, which net worth uses, against Trading 212's
 * own; and what the history doesn't explain. Shown whatever it says, never hidden. */
function CheckCard({
  check,
  value,
  money,
}: {
  check: InvestmentCheck;
  value: string;
  money: (amount: string) => string;
}) {
  const unexplained = Number(check.unexplained_cash) !== 0 || check.unexplained.length > 0;
  const matches =
    check.difference !== null &&
    Number(check.difference) === 0 &&
    !unexplained &&
    check.unpriced.length === 0;
  return (
    <Card size="sm">
      <CardHeader>
        <CardTitle>
          <h3>Check against Trading 212</h3>
        </CardTitle>
        <CardDescription>
          Net worth values the account from its trades and daily prices. On {formatDate(check.on)},
          the day of the latest sync:
        </CardDescription>
      </CardHeader>
      <CardContent className="space-y-2">
        <dl className="grid grid-cols-3 gap-4 text-sm">
          <div>
            <dt className="text-muted-foreground">Rebuilt</dt>
            <dd className="font-semibold tabular-nums">
              {check.rebuilt_value === null ? '—' : money(check.rebuilt_value)}
            </dd>
          </div>
          <div>
            <dt className="text-muted-foreground">Trading 212</dt>
            <dd className="font-semibold tabular-nums">{money(value)}</dd>
          </div>
          <div>
            <dt className="text-muted-foreground">Difference</dt>
            <dd className="font-semibold tabular-nums">
              {check.difference === null ? '—' : signed(check.difference, money)}
            </dd>
          </div>
        </dl>
        {matches && <Note>They match to the cent.</Note>}
        {check.rebuilt_value === null && <Note>No exchange rate for that day yet.</Note>}
        {check.unpriced.length > 0 && (
          <Note>Left out, with no price for that day: {check.unpriced.join(', ')}.</Note>
        )}
        {unexplained && (
          <Note>
            Trading 212 has{' '}
            {[
              ...(Number(check.unexplained_cash) !== 0
                ? [`${difference(check.unexplained_cash, money)} cash`]
                : []),
              ...check.unexplained.map(
                (item) => `${difference(item.quantity, formatQuantity)} shares of ${item.name}`,
              ),
            ].join(' and ')}{' '}
            than the trades and cash movements add up to: something the history doesn't show, such
            as a corporate action, so earlier days are off by that much.
          </Note>
        )}
      </CardContent>
    </Card>
  );
}

const GAPS: Record<ReturnGap, string> = {
  no_money: 'Nothing was invested in this period.',
  no_value: "No exchange rate for the account's currency at the period's start or end.",
  no_solution: "No single rate fits this period's money in and out.",
};

/** The account's result over a period, broken down; both returns; and its value against what
 * went in (ADR-0008, "Returns"). */
function ReturnsCard({
  id,
  query,
}: {
  id: string;
  query: UseQueryResult<InvestmentReturnsOut, unknown>;
}) {
  const shown = query.data?.accounts.find((account) => account.id === id);
  return (
    <Card size="sm">
      <CardHeader>
        <CardTitle>
          <h3>Returns</h3>
        </CardTitle>
        <CardDescription>
          {shown?.date_from && shown.date_to
            ? `${formatDate(shown.date_from)} to ${formatDate(shown.date_to)}`
            : 'Over the period'}
        </CardDescription>
      </CardHeader>
      <CardContent>
        <QueryView query={query} skeleton="h-72">
          {() =>
            shown?.date_from ? (
              <Returns returns={shown} />
            ) : (
              <Note>Returns show once the account's history is read.</Note>
            )
          }
        </QueryView>
      </CardContent>
    </Card>
  );
}

function Returns({ returns }: { returns: InvestmentReturns }) {
  const money = (amount: string) => formatMoney(amount, returns.currency);
  const { breakdown, start_value: start, end_value: end } = returns;
  return (
    <div className="space-y-6">
      <div className="grid gap-4 sm:grid-cols-2">
        <ReturnFigure
          title="Time-weighted return"
          rate={returns.time_weighted}
          annual={returns.time_weighted_annual}
          gap={returns.time_weighted_gap}
          explanation="How the investments did, whatever the timing of deposits and withdrawals."
        />
        <ReturnFigure
          title="Money-weighted return"
          rate={returns.money_weighted}
          annual={returns.money_weighted_annual}
          gap={returns.money_weighted_gap}
          explanation="What your money earned, given when it went in and came out."
        />
      </div>
      {breakdown && start !== null && end !== null && (
        <dl className="grid max-w-md grid-cols-[1fr_auto] gap-x-6 gap-y-1 text-sm">
          <BreakdownLine label="Value at the start">{money(start)}</BreakdownLine>
          <BreakdownLine label="Net deposits">{signed(returns.net_deposits, money)}</BreakdownLine>
          <BreakdownLine label="Result" strong tone={breakdown.total}>
            {signed(breakdown.total, money)}
          </BreakdownLine>
          <Part label="Price movements, realised" amount={breakdown.realised} money={money} />
          <Part label="Price movements, unrealised" amount={breakdown.unrealised} money={money} />
          <Part label="Dividends" amount={breakdown.dividends} money={money} />
          <Part label="Interest" amount={breakdown.interest} money={money} />
          <Part label="Fees and taxes" amount={breakdown.fees} money={money} />
          {Number(breakdown.other) !== 0 && (
            <Part label="Other cash movements" amount={breakdown.other} money={money} />
          )}
          <BreakdownLine label="Value at the end" strong>
            {money(end)}
          </BreakdownLine>
        </dl>
      )}
      <ValueChart returns={returns} />
      {returns.unpriced > 0 && (
        <Note>
          {returns.unpriced === 1
            ? '1 holding-day has no price and is left out of the value'
            : `${returns.unpriced} holding-days have no price and are left out of the value`}
          , so these figures are off by what they were worth.
        </Note>
      )}
      {returns.unconverted > 0 && (
        <Note>
          {returns.unconverted === 1
            ? "1 day has no exchange rate for the account's currency and is left out."
            : `${returns.unconverted} days have no exchange rate for the account's currency and are left out.`}
        </Note>
      )}
    </div>
  );
}

function ReturnFigure({
  title,
  rate,
  annual,
  gap,
  explanation,
}: {
  title: string;
  rate: string | null;
  annual: string | null;
  gap: ReturnGap | null;
  explanation: string;
}) {
  return (
    <div className="space-y-1">
      <h4 className="text-sm text-muted-foreground" title={explanation}>
        {title}
      </h4>
      <p className={cn('text-2xl font-semibold tabular-nums', toneClass(rate))}>
        {rate === null ? '—' : formatPercent(rate, true)}
        {annual !== null && annual !== rate && (
          <span className="ml-2 text-sm font-normal">{formatPercent(annual, true)} a year</span>
        )}
      </p>
      {rate === null && gap && <Note>{GAPS[gap]}</Note>}
    </div>
  );
}

/** A line of the breakdown. */
function BreakdownLine({
  label,
  strong,
  tone,
  children,
}: {
  label: string;
  strong?: boolean;
  tone?: string;
  children: ReactNode;
}) {
  return (
    <>
      <dt className={strong ? 'font-medium' : 'text-muted-foreground'}>{label}</dt>
      <dd className={cn('text-right tabular-nums', strong && 'font-semibold', toneClass(tone))}>
        {children}
      </dd>
    </>
  );
}

/** A part of the result, indented under it. */
function Part({
  label,
  amount,
  money,
}: {
  label: string;
  amount: string;
  money: (amount: string) => string;
}) {
  return (
    <>
      <dt className="pl-4 text-muted-foreground">{label}</dt>
      <dd className="text-right text-muted-foreground tabular-nums">{signed(amount, money)}</dd>
    </>
  );
}

/** The value each day against the net deposits since the account opened: the gap between
 * them is what the money earned. */
function ValueChart({ returns }: { returns: InvestmentReturns }) {
  if (returns.points.length < 2) return null;
  const points = returns.points.map((point) => ({
    on: point.on,
    value: point.value === null ? null : Number(point.value),
    net_deposits: Number(point.net_deposits),
  }));
  return (
    <figure className="space-y-2">
      <figcaption className="text-sm font-medium">Value against net deposits</figcaption>
      <ChartContainer config={valueConfig} className="aspect-auto h-64 w-full">
        <ComposedChart data={points}>
          <CartesianGrid vertical={false} />
          <XAxis
            dataKey="on"
            ticks={axisTicks(returns.points).slice(1, -1)}
            interval={0}
            tickLine={false}
            axisLine={false}
            tickMargin={8}
            tickFormatter={(value) => formatShortMonth(String(value))}
          />
          <YAxis
            width={52}
            domain={['auto', 'auto']}
            tickLine={false}
            axisLine={false}
            tickFormatter={(value) => formatCompactMoney(value, returns.currency)}
          />
          <ChartTooltip
            content={
              <ChartTooltipContent
                valueFormatter={(value) => formatMoney(Number(value), returns.currency)}
                labelFormatter={(_, payload) => formatDate(String(payload[0]?.payload.on))}
              />
            }
          />
          <ChartLegend content={<ChartLegendContent />} />
          <Area
            dataKey="value"
            type="monotone"
            stroke="var(--color-value)"
            fill="var(--color-value)"
            fillOpacity={0.15}
            strokeWidth={2}
            dot={false}
            isAnimationActive={false}
          />
          <Line
            dataKey="net_deposits"
            type="stepAfter"
            stroke="var(--color-net_deposits)"
            strokeWidth={2}
            strokeDasharray="4 3"
            dot={false}
            isAnimationActive={false}
          />
        </ComposedChart>
      </ChartContainer>
    </figure>
  );
}

function IncomeCard({ account, months }: { account: InvestmentAccount; months: string[] }) {
  const rows = months.map((month, index) => ({
    month,
    label: formatMonthName(month),
    dividends: Number(account.dividends[index] ?? 0),
    interest: Number(account.interest[index] ?? 0),
  }));
  const total = rows.reduce((sum, row) => sum + row.dividends + row.interest, 0);
  return (
    <Card size="sm">
      <CardHeader>
        <CardTitle>
          <h3>Dividends and interest</h3>
        </CardTitle>
        <CardDescription>
          Per month, the last {months.length} months: {formatMoney(total, account.currency)} in all
        </CardDescription>
      </CardHeader>
      <CardContent>
        {total === 0 ? (
          <Note>Nothing paid in these months.</Note>
        ) : (
          <ChartContainer config={incomeConfig} className="aspect-auto h-60 w-full">
            <BarChart data={rows}>
              <CartesianGrid vertical={false} />
              <XAxis dataKey="label" tickLine={false} axisLine={false} />
              <YAxis
                width={52}
                tickLine={false}
                axisLine={false}
                tickFormatter={(value) => formatCompactMoney(value, account.currency)}
              />
              <ChartTooltip
                content={
                  <ChartTooltipContent
                    valueFormatter={(value) => formatMoney(Number(value), account.currency)}
                    labelFormatter={(_, payload) => formatMonth(String(payload[0]?.payload.month))}
                  />
                }
              />
              <ChartLegend content={<ChartLegendContent />} />
              <Bar
                dataKey="dividends"
                stackId="income"
                fill="var(--color-dividends)"
                isAnimationActive={false}
              />
              <Bar
                dataKey="interest"
                stackId="income"
                fill="var(--color-interest)"
                radius={[3, 3, 0, 0]}
                isAnimationActive={false}
              />
            </BarChart>
          </ChartContainer>
        )}
      </CardContent>
    </Card>
  );
}

const TYPE_LABELS: Record<string, string> = { ETF: 'ETF', STOCK: 'Stock' };

function typeLabel(type: string): string {
  return TYPE_LABELS[type] ?? type.charAt(0) + type.slice(1).toLowerCase();
}

/** "5 more" or "5 less", for what the history doesn't explain. */
function difference(amount: string, format: (amount: string) => string): string {
  const absolute = format(String(Math.abs(Number(amount))));
  return Number(amount) > 0 ? `${absolute} more` : `${absolute} less`;
}

function signed(amount: string, money: (amount: string) => string): string {
  return Number(amount) > 0 ? `+${money(amount)}` : money(amount);
}

function toneClass(amount: string | null | undefined): string | undefined {
  if (amount === null || amount === undefined) return undefined;
  if (Number(amount) > 0) return 'text-good';
  if (Number(amount) < 0) return 'text-destructive';
  return undefined;
}
