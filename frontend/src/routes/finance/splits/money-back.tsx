import { useQuery } from '@tanstack/react-query';
import { Check, HandCoins, X } from 'lucide-react';
import { type FormEvent, useState } from 'react';
import {
  findPersonPaymentsOptions,
  listRefundableSplitsOptions,
  listSettlementSuggestionsOptions,
} from '@/api/@tanstack/react-query.gen';
import type { SplitPersonOut, TransactionOut } from '@/api/types.gen';
import { Chip, nameStyle } from '@/components/category-chip';
import { DetailSheet } from '@/components/detail-sheet';
import { Pill } from '@/components/pills';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { Label } from '@/components/ui/label';
import { SheetDescription, SheetTitle } from '@/components/ui/sheet';
import { Skeleton } from '@/components/ui/skeleton';
import { formatDate, formatMoney } from '@/lib/format';
import { MoneyRow } from '../money-row';
import { ListPanel } from '../transaction-rows';
import { signedMoney, transactionTitle } from '../transaction-sheet';
import { toCents } from './divide';
import { NewPerson } from './split-editor';
import { balanceLabel, eur } from './splits';
import { useSplitEdits, useSplits } from './use-splits';

const inCents = (amount: string | number) => Math.round(Math.abs(Number(amount)) * 100);

/** What's left of a payment to settle with, in cents. */
function leftOf(transaction: TransactionOut): number {
  const settled = transaction.settles.reduce((sum, one) => sum + inCents(one.amount), 0);
  return inCents(transaction.amount) - settled;
}

/** What to settle at first: the debt this payment lowers, and no more than the payment. A debt
 * is in euros, so a payment in another currency starts at all of it. */
function firstAmount(transaction: TransactionOut, person: SplitPersonOut | undefined): number {
  const left = leftOf(transaction);
  const owed = Number(person?.balance ?? 0) * Math.sign(Number(transaction.amount));
  return transaction.currency === 'EUR' && owed > 0 ? Math.min(left, inCents(owed)) : left;
}

/** Who a payment settled with, each with Undo. */
export function Settles({
  transaction,
  onAdd,
}: {
  transaction: TransactionOut;
  onAdd: () => void;
}) {
  const { undoSettlement } = useSplitEdits();
  const left = leftOf(transaction);
  const title = Number(transaction.amount) > 0 ? 'Money back from' : 'Paid back to';
  return (
    <section aria-label={title} className="mt-5">
      <h3 className="mb-1.5 text-[13px] font-[650] text-muted-foreground">{title}</h3>
      <ul className="rounded-2xl bg-surface px-3.5 py-1">
        {transaction.settles.map((one) => (
          <li key={one.id} className="flex min-h-11 items-center gap-3">
            <Chip style={nameStyle(one.name)} letter={one.name} size="sm" />
            <span className="min-w-0 flex-1 truncate font-semibold">{one.name}</span>
            <span className="font-semibold tabular-nums">
              {formatMoney(one.amount, transaction.currency)}
            </span>
            <button
              type="button"
              aria-label={`Undo ${one.name}`}
              disabled={undoSettlement.isPending}
              onClick={() => undoSettlement.mutate({ path: { settlement_id: one.id } })}
              className="tap-area text-[13px] font-semibold text-primary [--tap-x:12px] [--tap-y:14px]"
            >
              Undo
            </button>
          </li>
        ))}
        {left > 0 && (
          <li className="flex min-h-11 items-center gap-3">
            <span className="flex-1 text-muted-foreground">Left over</span>
            <span className="tabular-nums">{formatMoney(left / 100, transaction.currency)}</span>
            <button
              type="button"
              onClick={onAdd}
              className="tap-area text-[13px] font-semibold text-primary [--tap-x:12px] [--tap-y:14px]"
            >
              Add
            </button>
          </li>
        )}
      </ul>
    </section>
  );
}

/** Who a payment settles with and how much of it, or which split payment it refunds, in the
 * payment's own sheet. */
export function SettleEditor({
  transaction,
  title,
  onDone,
}: {
  transaction: TransactionOut;
  title: string;
  onDone: () => void;
}) {
  const splits = useSplits();
  const { settleWith, refund } = useSplitEdits();
  const moneyIn = Number(transaction.amount) > 0;
  const refundable = useQuery({
    ...listRefundableSplitsOptions({ path: { transaction_id: transaction.id } }),
    enabled: moneyIn && transaction.settles.length === 0,
  });
  const [personId, setPersonId] = useState<string | null>(null);
  const [amount, setAmount] = useState('');
  const settled = new Set(transaction.settles.map((one) => one.person_id));
  const all = splits.data?.people ?? [];
  const people = all.filter((one) => !one.archived && !settled.has(one.id));
  const person = all.find((one) => one.id === personId);
  const cents = toCents(amount) ?? 0;
  const left = leftOf(transaction);
  const valid = personId !== null && cents > 0 && cents <= left;
  const pick = (id: string) => {
    const found = all.find((one) => one.id === id);
    setPersonId(id);
    setAmount((firstAmount(transaction, found) / 100).toFixed(2));
  };
  const path = { transaction_id: transaction.id };
  const save = (event: FormEvent) => {
    event.preventDefault();
    if (!valid) return;
    settleWith.mutate(
      { path, body: { person_id: personId, amount: (cents / 100).toFixed(2) } },
      { onSuccess: onDone },
    );
  };
  const refunds = transaction.settles.length === 0 ? (refundable.data ?? []) : [];
  return (
    <div className="space-y-5 px-[22px] pt-6 pb-6 text-sm">
      <div>
        <SheetTitle className="pr-8 text-[17px] font-[650]">
          {moneyIn ? 'Money back from' : 'Paid back to'}
        </SheetTitle>
        <SheetDescription className="truncate text-muted-foreground tabular-nums">
          {title} · {signedMoney(transaction)}
        </SheetDescription>
      </div>
      <section aria-label="Who" className="flex flex-wrap gap-2">
        {people.map((one) => (
          <Pill
            key={one.id}
            on={one.id === personId}
            aria-pressed={one.id === personId}
            onClick={() => pick(one.id)}
          >
            {one.name}
          </Pill>
        ))}
        {splits.isSuccess && <NewPerson start={people.length === 0} onAdded={pick} />}
      </section>
      <form onSubmit={save} className="space-y-4">
        {personId && (
          <div className="space-y-1.5">
            <div className="flex items-baseline justify-between">
              <Label htmlFor="settle-part">Amount</Label>
              {person && Number(person.balance) !== 0 && (
                <span className="text-xs text-muted-foreground tabular-nums">
                  {balanceLabel(person.balance, person.name)} {eur(person.balance)}
                </span>
              )}
            </div>
            <Input
              id="settle-part"
              inputMode="decimal"
              value={amount}
              aria-invalid={cents > left}
              onChange={(event) => setAmount(event.target.value)}
            />
            {cents > left && (
              <p className="text-destructive">
                Up to {formatMoney(left / 100, transaction.currency)}
              </p>
            )}
          </div>
        )}
        <div className="flex gap-2">
          <Button type="submit" disabled={!valid || settleWith.isPending}>
            Save
          </Button>
          <Button type="button" variant="ghost" onClick={onDone}>
            Cancel
          </Button>
        </div>
      </form>
      {refunds.length > 0 && (
        <section aria-label="Refund of">
          <h3 className="mb-1.5 text-[13px] font-[650] text-muted-foreground">
            Or a refund of a split payment
          </h3>
          <ListPanel>
            <ul>
              {refunds.map((one) => (
                <li key={one.split_id}>
                  <MoneyRow
                    chip={<Chip style={nameStyle(one.title)} letter={one.title} />}
                    title={one.title}
                    sub={formatDate(one.on)}
                    value={formatMoney(one.total, one.currency)}
                    onClick={() =>
                      !refund.isPending &&
                      refund.mutate(
                        { path, body: { split_id: one.split_id } },
                        { onSuccess: onDone },
                      )
                    }
                  />
                </li>
              ))}
            </ul>
          </ListPanel>
        </section>
      )}
    </div>
  );
}

/** Money in that looks like somebody paying back, one at a time. */
export function Suggestion() {
  const { data } = useQuery(listSettlementSuggestionsOptions());
  const splits = useSplits();
  const { settleWith, dismiss } = useSplitEdits();
  const [first] = data ?? [];
  if (!data || !first) return null;
  const { transaction, person_id, name } = first;
  const busy = settleWith.isPending || dismiss.isPending || !splits.isSuccess;
  const person = splits.data?.people.find((one) => one.id === person_id);
  return (
    <section
      aria-label="Suggested"
      className="mt-5 flex items-center gap-3.5 rounded-[18px] bg-primary-soft px-4.5 py-2.5"
    >
      <Chip style={nameStyle(name)} letter={name} />
      <div className="min-w-0 flex-1">
        <p className="truncate text-[15px] font-semibold">
          {name} paid back {formatMoney(transaction.amount, transaction.currency)}?
        </p>
        <p className="truncate text-[13px]">{transactionTitle(transaction)}</p>
        <p className="truncate text-[13px] tabular-nums">
          {formatDate(transaction.occurred_on)}
          {data.length > 1 && ` · 1 of ${data.length}`}
        </p>
      </div>
      <Button
        size="icon"
        variant="ghost"
        aria-label={`Not ${name}`}
        disabled={busy}
        onClick={() => dismiss.mutate({ body: { transaction_id: transaction.id, person_id } })}
      >
        <X aria-hidden />
      </Button>
      <Button
        size="icon"
        aria-label={`Yes, from ${name}`}
        disabled={busy}
        onClick={() =>
          settleWith.mutate({
            path: { transaction_id: transaction.id },
            body: { person_id, amount: (firstAmount(transaction, person) / 100).toFixed(2) },
          })
        }
      >
        <Check aria-hidden />
      </Button>
    </section>
  );
}

/** Bank payments that could settle with a person: a tap settles what the debt allows. */
export function FindPayment({ person, onClose }: { person: SplitPersonOut; onClose: () => void }) {
  const payments = useQuery(findPersonPaymentsOptions({ path: { person_id: person.id } }));
  const { settleWith } = useSplitEdits();
  const owes = Number(person.balance) > 0;
  return (
    <DetailSheet
      open
      title={owes ? `Money back from ${person.name}` : `Paid back to ${person.name}`}
      description={`${balanceLabel(person.balance, person.name)} ${eur(person.balance)}`}
      onClose={onClose}
    >
      {payments.isPending && <Skeleton className="h-40 w-full rounded-[18px]" />}
      {payments.isError && <p className="text-destructive">Couldn't load the payments.</p>}
      {payments.data?.length === 0 && (
        <p className="py-7 text-center text-muted-foreground">No payments to link</p>
      )}
      {!!payments.data?.length && (
        <ListPanel>
          <ul>
            {payments.data.map((one) => (
              <li key={one.id}>
                <MoneyRow
                  chip={
                    <Chip style={nameStyle(transactionTitle(one))} letter={transactionTitle(one)} />
                  }
                  title={transactionTitle(one)}
                  sub={formatDate(one.occurred_on)}
                  value={signedMoney(one)}
                  onClick={() =>
                    !settleWith.isPending &&
                    settleWith.mutate(
                      {
                        path: { transaction_id: one.id },
                        body: {
                          person_id: person.id,
                          amount: (firstAmount(one, person) / 100).toFixed(2),
                        },
                      },
                      { onSuccess: onClose },
                    )
                  }
                />
              </li>
            ))}
          </ul>
        </ListPanel>
      )}
    </DetailSheet>
  );
}

export function SettleButton({ moneyIn, onClick }: { moneyIn: boolean; onClick: () => void }) {
  return (
    <Button variant="secondary" className="flex-1" onClick={onClick}>
      <HandCoins aria-hidden />
      {moneyIn ? 'Money back' : 'Pays a debt'}
    </Button>
  );
}
