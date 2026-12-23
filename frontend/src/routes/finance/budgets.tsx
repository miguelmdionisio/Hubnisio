import { useQuery, useQueryClient } from '@tanstack/react-query';
import { useNavigate, useSearch } from '@tanstack/react-router';
import { ChevronLeft, ChevronRight, Plus } from 'lucide-react';
import { useState } from 'react';
import { getSpendingMonthOptions, listBudgetsOptions } from '@/api/@tanstack/react-query.gen';
import type { BudgetOut, BudgetsOut } from '@/api/types.gen';
import { PageHeader } from '@/components/app-shell';
import { BudgetBar, monthPace } from '@/components/budget-bar';
import { useCategoryStyles } from '@/components/category-chip';
import { Headline } from '@/components/headline';
import { pillClass } from '@/components/pills';
import { Alert, AlertDescription, AlertTitle } from '@/components/ui/alert';
import { Button } from '@/components/ui/button';
import { Skeleton } from '@/components/ui/skeleton';
import { errorMessage } from '@/lib/errors';
import { formatMoney, formatMonth, formatWholeMoney, LOCALE } from '@/lib/format';
import { currentMonth, isMonth, monthStart, shiftMonth } from '@/lib/months';
import { cn } from '@/lib/utils';
import { BudgetSheet, type BudgetTarget } from './budget-sheet';
import { MonthSwipe } from './spending/month-swipe';
import { RankList, SectionTitle } from './spending/parts';

export type BudgetSearch = { month?: string }; // "YYYY-MM"; the current month when absent

export function validateBudgetSearch(search: Record<string, unknown>): BudgetSearch {
  return { month: isMonth(search.month) ? search.month : undefined };
}

const eur = (amount: string) => formatMoney(amount, 'EUR');
const whole = (amount: number) => formatWholeMoney(amount, 'EUR');

/** "December", with the year when it isn't this one. */
function monthLabel(month: string): string {
  if (month.slice(0, 4) !== currentMonth().slice(0, 4)) return formatMonth(month);
  return new Intl.DateTimeFormat(LOCALE, { month: 'long' }).format(
    new Date(`${monthStart(month)}T00:00`),
  );
}

function daysLeft(today = new Date()): string {
  const days = new Date(today.getFullYear(), today.getMonth() + 1, 0).getDate() - today.getDate();
  if (days === 0) return 'last day';
  return `${days} ${days === 1 ? 'day' : 'days'} to go`;
}

/** Every category and group with a budget, nested ones too. */
function budgetedIds(budgets: BudgetOut[]): Set<string> {
  const ids = new Set<string>();
  const collect = (list: BudgetOut[]) => {
    for (const budget of list) {
      ids.add(budget.category_id);
      collect(budget.children);
    }
  };
  collect(budgets);
  return ids;
}

export function BudgetsPage() {
  const search = useSearch({ from: '/finance/budgets' });
  const navigate = useNavigate({ from: '/finance/budgets' });
  const queryClient = useQueryClient();
  const month = search.month ?? currentMonth();
  const goTo = (to: string) =>
    navigate({ search: { month: to === currentMonth() ? undefined : to } });

  const options = (of: string) => listBudgetsOptions({ query: { month: monthStart(of) } });
  const budgets = useQuery(options(month));
  const [target, setTarget] = useState<BudgetTarget | null>(null);

  return (
    <>
      <PageHeader
        title="Budgets"
        actions={
          <Button
            size="icon"
            variant="secondary"
            aria-label="Add budget"
            onClick={() => setTarget({ type: 'new' })}
          >
            <Plus aria-hidden />
          </Button>
        }
      />

      <div className="max-w-3xl">
        <MonthSwipe
          month={month}
          onPeek={(to) => void queryClient.prefetchQuery(options(to))}
          onChange={goTo}
        >
          <div className="relative">
            {budgets.isPending && <Skeleton className="h-64 w-full rounded-[18px]" />}
            {budgets.isError && (
              <Alert variant="destructive" className="mt-14">
                <AlertTitle>Couldn't load budgets</AlertTitle>
                <AlertDescription>{errorMessage(budgets.error)}</AlertDescription>
              </Alert>
            )}
            {budgets.isSuccess && <MonthFigure data={budgets.data} month={month} />}
            <Button
              variant="ghost"
              size="icon"
              aria-label="Previous month"
              className="absolute top-10 left-0 text-muted-foreground md:right-10 md:left-auto"
              onClick={() => goTo(shiftMonth(month, -1))}
            >
              <ChevronLeft aria-hidden />
            </Button>
            <Button
              variant="ghost"
              size="icon"
              aria-label="Next month"
              className="absolute top-10 right-0 text-muted-foreground"
              onClick={() => goTo(shiftMonth(month, 1))}
            >
              <ChevronRight aria-hidden />
            </Button>
          </div>
        </MonthSwipe>
        {month !== currentMonth() && (
          <p className="flex justify-center md:justify-start">
            <button type="button" className={pillClass} onClick={() => goTo(currentMonth())}>
              This month
            </button>
          </p>
        )}
        {budgets.isSuccess && (
          <>
            <BudgetList data={budgets.data} month={month} onOpen={setTarget} />
            <Unbudgeted data={budgets.data} month={month} />
          </>
        )}
      </div>

      <BudgetSheet
        target={target}
        month={month}
        budgeted={budgetedIds(budgets.data?.budgets ?? [])}
        onClose={() => setTarget(null)}
      />
    </>
  );
}

/**
 * What's left of the month, and one bar of where it went, a category a colour. It's of the cap
 * on all spending when there is one, else of the category budgets together.
 */
function MonthFigure({ data, month }: { data: BudgetsOut; month: string }) {
  const styleOf = useCategoryStyles();
  const now = month === currentMonth();
  if (!data.overall && data.budgets.length === 0) {
    return (
      <Headline name="No budgets" detail={monthLabel(month)} amounts={['—']}>
        Add one to see what's left of it
      </Headline>
    );
  }
  const total = Number(data.overall?.available ?? data.total_available);
  const spent = Number(data.overall?.spent ?? data.total_spent);
  const left = total - spent;
  const parts = data.budgets.map((budget) => ({
    key: budget.category_id,
    amount: Math.max(0, Number(budget.spent)),
    color: styleOf(budget.category_id).color,
  }));
  const rest = data.overall ? spent - parts.reduce((sum, part) => sum + part.amount, 0) : 0;
  if (rest > 0) parts.push({ key: 'rest', amount: rest, color: 'var(--cat-grey)' });
  // Over budget, the bar is what was spent and the mark falls short of its end.
  const scale = Math.max(
    total,
    parts.reduce((sum, part) => sum + part.amount, 0),
    1,
  );
  const pace = (Math.max(0, total) / scale) * monthPace() * 100;
  return (
    <>
      <Headline
        name={left < 0 ? 'Over' : 'Left'}
        detail={monthLabel(month)}
        amounts={[whole(Math.abs(left))]}
        bad={left < 0}
      >
        of {whole(total)}
        {now && ` · ${daysLeft()}`}
      </Headline>
      <div className={cn('relative mt-2', now ? 'mb-9' : 'mb-5')}>
        <div
          role="img"
          aria-label={`${eur(String(spent))} spent of ${eur(String(total))}`}
          className="flex h-7 gap-[3px] overflow-hidden rounded-[9px] bg-track"
        >
          {parts
            .filter((part) => part.amount > 0)
            .map((part) => (
              <span
                key={part.key}
                style={{ width: `${(part.amount / scale) * 100}%`, background: part.color }}
              />
            ))}
        </div>
        {now && (
          <span aria-hidden className="absolute -top-1 -bottom-1" style={{ left: `${pace}%` }}>
            <span className="block h-full w-0.5 -translate-x-1/2 rounded-full bg-foreground" />
            <span
              className={cn(
                'absolute top-10 text-xs font-semibold text-muted-foreground',
                pace < 8 ? 'left-0' : pace > 92 ? 'right-0' : '-translate-x-1/2',
              )}
            >
              Today
            </span>
          </span>
        )}
      </div>
      {data.unconverted > 0 && (
        <p className="mb-4 text-xs text-muted-foreground">
          {data.unconverted} {data.unconverted === 1 ? 'transaction' : 'transactions'} left out: no
          exchange rate
        </p>
      )}
    </>
  );
}

/** The cap on all spending, then each budget with the ones nested in it. */
function BudgetList({
  data,
  month,
  onOpen,
}: {
  data: BudgetsOut;
  month: string;
  onOpen: (target: BudgetTarget) => void;
}) {
  const styleOf = useCategoryStyles();
  const pace = month === currentMonth() ? monthPace() : undefined;
  const rows = (budgets: BudgetOut[], nested: boolean) =>
    budgets.map((budget) => (
      <li key={budget.category_id}>
        <BudgetRow
          name={budget.name}
          budget={budget}
          color={styleOf(budget.category_id).color}
          pace={pace}
          onOpen={() => onOpen({ type: 'edit', budget })}
        />
        {budget.children.length > 0 && (
          <ul className={nested ? undefined : 'pl-5'}>{rows(budget.children, true)}</ul>
        )}
      </li>
    ));
  const { overall } = data;
  return (
    <>
      <ul>
        {overall && (
          <li>
            <BudgetRow
              name="All spending"
              budget={overall}
              pace={pace}
              onOpen={() => onOpen({ type: 'overall', budget: overall })}
            />
          </li>
        )}
        {rows(data.budgets, false)}
      </ul>
      {!overall && (
        <button
          type="button"
          className={cn(pillClass, 'mt-3')}
          onClick={() => onOpen({ type: 'overall', budget: null })}
        >
          Set a monthly cap
        </button>
      )}
    </>
  );
}

function BudgetRow({
  name,
  budget,
  color,
  pace,
  onOpen,
}: {
  name: string;
  budget: Pick<BudgetOut, 'spent' | 'available' | 'remaining'>;
  color?: string;
  pace?: number;
  onOpen: () => void;
}) {
  const remaining = Number(budget.remaining);
  const over = remaining < 0;
  return (
    <button
      type="button"
      aria-label={`${name}, ${whole(Math.abs(remaining))} ${over ? 'over' : 'left'} of ${eur(budget.available)}`}
      className="-mx-3 block w-[calc(100%+1.5rem)] rounded-xl px-3 py-[11px] text-left hover:bg-surface"
      onClick={onOpen}
    >
      <span className="mb-2 flex justify-between gap-2.5 tabular-nums">
        <b className="truncate font-semibold">{name}</b>
        <span className="flex shrink-0 gap-3 text-muted-foreground">
          <span className="hidden md:inline">
            {eur(budget.spent)} of {eur(budget.available)}
          </span>
          <span className={cn(over && 'font-semibold text-destructive')}>
            {whole(Math.abs(remaining))} {over ? 'over' : 'left'}
          </span>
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
    </button>
  );
}

/** Where the money no budget covers went, uncategorized too. */
function Unbudgeted({ data, month }: { data: BudgetsOut; month: string }) {
  const amount = Number(data.unbudgeted) + Number(data.uncategorized);
  const spending = useQuery({
    ...getSpendingMonthOptions({ query: { month: monthStart(month) } }),
    enabled: amount !== 0 && month <= currentMonth(),
  });
  if (amount === 0) return null;
  const budgeted = budgetedIds(data.budgets);
  const ranks = (spending.data?.categories ?? []).filter(
    ({ id, parent_id }) => !(id && budgeted.has(id)) && !(parent_id && budgeted.has(parent_id)),
  );
  return (
    <section aria-label="Outside your budgets">
      <SectionTitle
        action={<span className="text-muted-foreground tabular-nums">{eur(String(amount))}</span>}
      >
        Outside your budgets
      </SectionTitle>
      {ranks.length > 0 && <RankList ranks={ranks} by="category" search={{ month }} />}
    </section>
  );
}
