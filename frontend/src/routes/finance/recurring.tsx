import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Link } from '@tanstack/react-router';
import { Check, ChevronDown, ChevronRight, X } from 'lucide-react';
import { type FormEvent, type ReactNode, useState } from 'react';
import { Bar, BarChart, Cell, XAxis } from 'recharts';
import { toast } from 'sonner';
import {
  listRecurringOptions,
  listRecurringQueryKey,
  listUpcomingPaymentsOptions,
  listUpcomingPaymentsQueryKey,
  updateRecurringMutation,
} from '@/api/@tanstack/react-query.gen';
import type { Cadence, RecurringOut, RecurringUpdate, UpcomingPayment } from '@/api/types.gen';
import { PageHeader } from '@/components/app-shell';
import { Chip, nameStyle } from '@/components/category-chip';
import { DetailSheet, Facts } from '@/components/detail-sheet';
import { Headline } from '@/components/headline';
import { Alert, AlertDescription, AlertTitle } from '@/components/ui/alert';
import { Button } from '@/components/ui/button';
import { ChartContainer } from '@/components/ui/chart';
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog';
import { Input } from '@/components/ui/input';
import { Label } from '@/components/ui/label';
import { Skeleton } from '@/components/ui/skeleton';
import { errorMessage } from '@/lib/errors';
import {
  formatDate,
  formatDay,
  formatMoney,
  formatShortMonth,
  LOCALE,
  parseDate,
} from '@/lib/format';
import { currentMonth } from '@/lib/months';
import { MoneyRow } from './money-row';
import { SectionTitle } from './spending/parts';
import { ListPanel } from './transaction-rows';

const CADENCES: Record<Cadence, string> = {
  weekly: 'Weekly',
  monthly: 'Monthly',
  quarterly: 'Quarterly',
  yearly: 'Yearly',
};

/** Past the month's end, so a payment made this month finds its euro amount in its next one. */
const DAYS_AHEAD = 62;

const inMonth = (day: string) => day.slice(0, 7) === currentMonth();

function useRecurringEdits() {
  const queryClient = useQueryClient();
  return useMutation({
    ...updateRecurringMutation(),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: listRecurringQueryKey() });
      queryClient.invalidateQueries({ queryKey: listUpcomingPaymentsQueryKey() });
    },
    onError: (error) => toast.error(errorMessage(error)),
  });
}

export function RecurringPage() {
  const series = useQuery(listRecurringOptions());
  const upcoming = useQuery(listUpcomingPaymentsOptions({ query: { days: DAYS_AHEAD } }));
  const update = useRecurringEdits();
  const [openId, setOpenId] = useState<string | null>(null);
  const [renaming, setRenaming] = useState<RecurringOut | null>(null);

  const change = (row: RecurringOut, body: RecurringUpdate, onDone?: () => void) =>
    update.mutate({ path: { series_id: row.id }, body }, { onSuccess: onDone });
  const opened = series.data?.find((row) => row.id === openId);

  return (
    <>
      <PageHeader title="Recurring" />
      {(series.isPending || upcoming.isPending) && (
        <Skeleton className="h-72 w-full max-w-3xl rounded-[18px]" />
      )}
      {(series.isError || upcoming.isError) && (
        <Alert variant="destructive">
          <AlertTitle>Couldn't load recurring payments</AlertTitle>
          <AlertDescription>{errorMessage(series.error ?? upcoming.error)}</AlertDescription>
        </Alert>
      )}
      {series.isSuccess && upcoming.isSuccess && (
        <div className="max-w-3xl">
          <Payments
            series={series.data}
            upcoming={upcoming.data}
            disabled={update.isPending}
            onOpen={(row) => setOpenId(row.id)}
            onChange={change}
          />
        </div>
      )}
      <SeriesSheet
        series={opened}
        disabled={update.isPending}
        onClose={() => setOpenId(null)}
        onRename={(row) => {
          setOpenId(null);
          setRenaming(row);
        }}
        onChange={(row, body) => change(row, body, () => setOpenId(null))}
      />
      {renaming && (
        <RenameDialog
          series={renaming}
          pending={update.isPending}
          onClose={() => setRenaming(null)}
          onSave={(name) => change(renaming, { name }, () => setRenaming(null))}
        />
      )}
    </>
  );
}

/** Each confirmed payment in one place: where it stands this month. */
function sortOut(series: RecurringOut[]) {
  const confirmed = series.filter((row) => row.review === 'confirmed');
  const running = confirmed.filter((row) => row.status !== 'cancelled');
  const spending = running.filter((row) => row.kind !== 'income');
  const active = spending.filter((row) => row.status !== 'dormant');
  // Due up to the month's end, a day or two late included.
  const due = active.filter((row) => row.next_expected_on.slice(0, 7) <= currentMonth());
  const notDue = active.filter((row) => !due.includes(row));
  const byDate = (rows: RecurringOut[], day: 'next_expected_on' | 'last_seen_on') =>
    [...rows].sort((a, b) => a[day].localeCompare(b[day]));
  return {
    suggested: series.filter((row) => row.review === 'suggested'),
    due: byDate(due, 'next_expected_on'),
    late: spending.filter((row) => row.status === 'dormant'),
    paid: byDate(
      notDue.filter((row) => inMonth(row.last_seen_on)),
      'last_seen_on',
    ).reverse(),
    later: byDate(
      notDue.filter((row) => !inMonth(row.last_seen_on)),
      'next_expected_on',
    ),
    income: running.filter((row) => row.kind === 'income'),
    stopped: confirmed.filter((row) => row.status === 'cancelled'),
    dismissed: series.filter((row) => row.review === 'dismissed'),
  };
}

function Payments({
  series,
  upcoming,
  disabled,
  onOpen,
  onChange,
}: {
  series: RecurringOut[];
  upcoming: UpcomingPayment[];
  disabled: boolean;
  onOpen: (series: RecurringOut) => void;
  onChange: (series: RecurringOut, body: RecurringUpdate) => void;
}) {
  const [dismissedOpen, setDismissedOpen] = useState(false);
  const groups = sortOut(series);
  const month = new Intl.DateTimeFormat(LOCALE, { month: 'long' }).format(new Date());
  // A weekly payment is due more than once.
  const due = upcoming.filter(
    (payment) => payment.kind !== 'income' && payment.on.slice(0, 7) <= currentMonth(),
  );
  const total = due.reduce((sum, payment) => sum + Math.abs(Number(payment.amount_eur ?? 0)), 0);
  const unconverted = due.filter((payment) => payment.amount_eur === null).length;
  const euros = (row: RecurringOut) =>
    row.currency === 'EUR'
      ? Number(row.expected_amount)
      : Number(upcoming.find((payment) => payment.series_id === row.id)?.amount_eur ?? 0);

  const section = (
    title: string,
    rows: RecurringOut[],
    sub: (row: RecurringOut) => string,
    note?: (row: RecurringOut) => ReactNode,
  ) =>
    rows.length > 0 && (
      <section aria-label={title}>
        <SectionTitle>{title}</SectionTitle>
        <SeriesList rows={rows} sub={sub} note={note} onOpen={onOpen} />
      </section>
    );
  const day = (on: string) =>
    on.slice(0, 4) === currentMonth().slice(0, 4) ? formatDay(on) : formatDate(on);
  const next = (row: RecurringOut) =>
    `${day(row.next_expected_on)}${row.cadence === 'monthly' ? '' : ` · ${CADENCES[row.cadence].toLowerCase()}`}`;
  const [suggestion] = groups.suggested;

  return (
    <>
      <Headline name="Still due" detail={month} amounts={[formatMoney(total, 'EUR')]}>
        {due.length} to come · {groups.paid.length} paid
        {unconverted > 0 && ` · ${unconverted} without a rate`}
      </Headline>
      {(due.length > 0 || groups.paid.length > 0) && (
        <MonthBars
          paid={groups.paid.map((row) => [row.last_seen_on, Math.abs(euros(row))])}
          due={due.map((payment) => [payment.on, Math.abs(Number(payment.amount_eur ?? 0))])}
        />
      )}
      {suggestion && (
        <section
          aria-label="Suggested"
          className="mt-5 flex items-center gap-3.5 rounded-[18px] bg-primary-soft px-4.5 py-2.5"
        >
          <button
            type="button"
            className="flex min-w-0 flex-1 items-center gap-3.5 text-left"
            onClick={() => onOpen(suggestion)}
          >
            <Chip style={nameStyle(suggestion.name)} letter={suggestion.name} />
            <span className="min-w-0">
              <span className="block truncate text-[15px] font-semibold">{suggestion.name}</span>
              <span className="block text-[13px] tabular-nums">
                {amountOf(suggestion)} · {CADENCES[suggestion.cadence].toLowerCase()}?
                {groups.suggested.length > 1 && ` · 1 of ${groups.suggested.length}`}
              </span>
            </span>
          </button>
          <Button
            size="icon"
            variant="ghost"
            disabled={disabled}
            aria-label={`Dismiss ${suggestion.name}`}
            onClick={() => onChange(suggestion, { review: 'dismissed' })}
          >
            <X aria-hidden />
          </Button>
          <Button
            size="icon"
            disabled={disabled}
            aria-label={`Confirm ${suggestion.name}`}
            onClick={() => onChange(suggestion, { review: 'confirmed' })}
          >
            <Check aria-hidden />
          </Button>
        </section>
      )}
      {series.length === 0 && (
        <p className="py-7 text-center text-muted-foreground">No repeating payments found yet</p>
      )}
      {section('Coming up', groups.due, next, shortChange)}
      {section('Late', groups.late, (row) => `Expected ${day(row.next_expected_on)}`)}
      {section('Paid this month', groups.paid, (row) => day(row.last_seen_on), shortChange)}
      {section('Later', groups.later, next, shortChange)}
      {section('Money in', groups.income, next, shortChange)}
      {section('Stopped', groups.stopped, (row) => `Last seen ${day(row.last_seen_on)}`)}
      {groups.dismissed.length > 0 && (
        <section className="mt-7">
          <Button
            variant="ghost"
            aria-expanded={dismissedOpen}
            onClick={() => setDismissedOpen(!dismissedOpen)}
          >
            {dismissedOpen ? <ChevronDown aria-hidden /> : <ChevronRight aria-hidden />}
            Dismissed ({groups.dismissed.length})
          </Button>
          {dismissedOpen && (
            <SeriesList
              rows={groups.dismissed}
              sub={(row) => CADENCES[row.cadence]}
              onOpen={onOpen}
            />
          )}
        </section>
      )}
    </>
  );
}

/** The usual amount, without its sign: the section says which way it goes. */
function amountOf(series: RecurringOut): string {
  const amount = formatMoney(Math.abs(Number(series.expected_amount)), series.currency);
  return `${series.amount_varies ? '≈ ' : ''}${series.kind === 'income' ? '+' : ''}${amount}`;
}

function SeriesList({
  rows,
  sub,
  note,
  onOpen,
}: {
  rows: RecurringOut[];
  sub: (row: RecurringOut) => string;
  note?: (row: RecurringOut) => ReactNode;
  onOpen: (series: RecurringOut) => void;
}) {
  return (
    <ListPanel>
      <ul>
        {rows.map((row) => (
          <li key={row.id}>
            <MoneyRow
              chip={<Chip style={nameStyle(row.name)} letter={row.name} />}
              title={row.name}
              sub={sub(row)}
              value={amountOf(row)}
              note={note?.(row)}
              tone={priceChange(row)?.worse ? 'bad' : undefined}
              onClick={() => onOpen(row)}
            />
          </li>
        ))}
      </ul>
    </ListPanel>
  );
}

/** The month by day: what was paid in grey, what's to come in the accent. */
function MonthBars({ paid, due }: { paid: [string, number][]; due: [string, number][] }) {
  const now = new Date();
  const today = now.getDate();
  const last = new Date(now.getFullYear(), now.getMonth() + 1, 0).getDate();
  const days = Array.from({ length: last }, (_, index) => ({ n: index + 1, paid: 0, due: 0 }));
  const add = (rows: [string, number][], key: 'paid' | 'due') => {
    for (const [on, amount] of rows) {
      // Expected before this month and still to come: it's due now.
      const slot = days[(inMonth(on) ? parseDate(on).getDate() : today) - 1];
      if (slot) slot[key] += amount;
    }
  };
  add(paid, 'paid');
  add(due, 'due');
  const rows = days.map((day) => ({ ...day, amount: day.paid + day.due }));
  const labelled = (n: number) =>
    n === today ||
    ((n % 7 === 1 || n === last) && Math.abs(n - today) > 3 && (n === last || last - n > 2));
  return (
    <ChartContainer
      config={{ amount: { label: 'Amount', color: 'var(--primary)' } }}
      className="aspect-auto h-36 w-full"
      aria-hidden
    >
      <BarChart data={rows} margin={{ top: 8, right: 0, bottom: 0, left: 0 }}>
        <XAxis
          dataKey="n"
          interval={0}
          tickLine={false}
          axisLine={false}
          height={22}
          tick={({ x, y, payload }: DayTick) => {
            const n = payload?.value ?? 0;
            if (!labelled(n)) return <g />;
            const isToday = n === today;
            return (
              <text
                x={x}
                y={Number(y ?? 0) + 10}
                textAnchor={n < 3 ? 'start' : n > last - 2 ? 'end' : 'middle'}
                fontSize={12}
                fill={isToday ? 'var(--foreground)' : 'var(--faint)'}
                fontWeight={isToday ? 700 : 500}
              >
                {isToday ? 'Today' : n}
              </text>
            );
          }}
        />
        <Bar dataKey="amount" radius={3} maxBarSize={22} minPointSize={3} isAnimationActive={false}>
          {rows.map((row) => (
            <Cell
              key={row.n}
              fill={row.due > 0 ? 'var(--primary)' : row.paid > 0 ? 'var(--faint)' : 'var(--track)'}
            />
          ))}
        </Bar>
      </BarChart>
    </ChartContainer>
  );
}

type DayTick = { x?: number | string; y?: number | string; payload?: { value: number } };

/** How the latest price compares with the one before. */
function priceChange(series: RecurringOut) {
  if (series.previous_amount === null) return null;
  const before = Math.abs(Number(series.previous_amount));
  const now = Math.abs(Number(series.expected_amount));
  if (before === 0 || before === now) return null;
  const up = now > before;
  const percent = Math.max(1, Math.round((Math.abs(now - before) / before) * 100));
  return {
    text: `${up ? 'Up' : 'Down'} ${percent}%`,
    // Paying more is bad news, getting paid less too.
    worse: up !== (series.kind === 'income'),
  };
}

const shortChange = (series: RecurringOut) => priceChange(series)?.text;

function SeriesSheet({
  series,
  disabled,
  onClose,
  onRename,
  onChange,
}: {
  series: RecurringOut | undefined;
  disabled: boolean;
  onClose: () => void;
  onRename: (series: RecurringOut) => void;
  onChange: (series: RecurringOut, body: RecurringUpdate) => void;
}) {
  const change = series && priceChange(series);
  return (
    <DetailSheet
      open={series !== undefined}
      title={series?.name}
      description={series && `${amountOf(series)} · ${CADENCES[series.cadence].toLowerCase()}`}
      onClose={onClose}
    >
      {series && (
        <>
          <Facts
            items={[
              ['Account', series.account_name],
              [
                'Next expected',
                series.status === 'cancelled' ? null : formatDate(series.next_expected_on),
              ],
              ['Last seen', formatDate(series.last_seen_on)],
              ['Times seen', series.occurrences],
              [
                'Before',
                change && series.previous_amount !== null
                  ? formatMoney(Math.abs(Number(series.previous_amount)), series.currency)
                  : null,
              ],
              [
                'Price',
                change ? (
                  <span key="price" className={change.worse ? 'text-destructive' : undefined}>
                    {change.text}
                    {series.amount_changed_on &&
                      ` since ${formatShortMonth(series.amount_changed_on)}`}
                  </span>
                ) : null,
              ],
            ]}
          />
          <div className="grid gap-2">
            {actionsFor(series).map((action, index) => (
              <Button
                key={action.label}
                variant={index === 0 && series.review === 'suggested' ? 'default' : 'secondary'}
                disabled={disabled}
                onClick={() => onChange(series, action.body)}
              >
                {action.label}
              </Button>
            ))}
            <Button variant="secondary" onClick={() => onRename(series)}>
              Rename
            </Button>
            {series.counterparty_id && (
              <Button variant="secondary" asChild>
                <Link to="/finance/transactions" search={{ counterparty: series.counterparty_id }}>
                  See payments
                </Link>
              </Button>
            )}
          </div>
        </>
      )}
    </DetailSheet>
  );
}

function actionsFor(series: RecurringOut): { label: string; body: RecurringUpdate }[] {
  const dismiss = { label: 'Dismiss', body: { review: 'dismissed' } } as const;
  switch (series.review) {
    case 'suggested':
      return [{ label: 'Confirm', body: { review: 'confirmed' } }, dismiss];
    case 'confirmed':
      return [
        series.status === 'cancelled'
          ? { label: 'Undo stopped', body: { cancelled: false } }
          : { label: 'Mark stopped', body: { cancelled: true } },
        dismiss,
      ];
    case 'dismissed':
      return [{ label: 'Restore', body: { review: 'suggested' } }];
  }
}

function RenameDialog({
  series,
  pending,
  onClose,
  onSave,
}: {
  series: RecurringOut;
  pending: boolean;
  onClose: () => void;
  onSave: (name: string) => void;
}) {
  const [name, setName] = useState(series.name);
  const submit = (event: FormEvent) => {
    event.preventDefault();
    if (name.trim() !== series.name) onSave(name.trim());
  };
  return (
    <Dialog open onOpenChange={(open) => !open && onClose()}>
      <DialogContent className="sm:max-w-sm">
        <form onSubmit={submit} className="space-y-4">
          <DialogHeader>
            <DialogTitle>Rename payment</DialogTitle>
            <DialogDescription>Leave it empty to use the name that was detected.</DialogDescription>
          </DialogHeader>
          <div className="space-y-2">
            <Label htmlFor="recurring-name">Name</Label>
            <Input
              id="recurring-name"
              value={name}
              autoFocus
              onChange={(event) => setName(event.target.value)}
            />
          </div>
          <DialogFooter>
            <Button type="button" variant="outline" onClick={onClose}>
              Cancel
            </Button>
            <Button type="submit" disabled={pending || name.trim() === series.name}>
              Rename
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  );
}
