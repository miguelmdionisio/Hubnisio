import { useQuery } from '@tanstack/react-query';
import { Link, useCanGoBack, useNavigate, useParams, useRouter } from '@tanstack/react-router';
import { ArrowLeft, Banknote, CircleSlash, Landmark, Pencil } from 'lucide-react';
import { type FormEvent, useState } from 'react';
import { getSplitPersonOptions } from '@/api/@tanstack/react-query.gen';
import type { SettlementMethod, SplitEntryOut, SplitPersonOut } from '@/api/types.gen';
import { PageHeader } from '@/components/app-shell';
import { Chip, nameStyle, useCategoryStyles } from '@/components/category-chip';
import { ConfirmButton } from '@/components/confirm-button';
import { CopyButton } from '@/components/copy-button';
import { DetailSheet, Facts } from '@/components/detail-sheet';
import { Headline } from '@/components/headline';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { Label } from '@/components/ui/label';
import { formatDate, formatMoney, today } from '@/lib/format';
import { QueryView } from '@/routes/overview/panel';
import { CategoryPicker, categoryNames, useCategories } from '../category-picker';
import { MoneyRow } from '../money-row';
import { dayHeading, ListPanel } from '../transaction-rows';
import { toCents } from './divide';
import { FindPayment } from './money-back';
import { PaidByOtherSheet } from './paid-by-other';
import { balanceLabel, eur } from './splits';
import { summaryOf } from './summary';
import { useSplitEdits } from './use-splits';

/** "+€5.00": how an entry moved what they owe. Null without an exchange rate. */
const moved = (amount: string | null) =>
  amount === null ? '—' : `${Number(amount) < 0 ? '−' : '+'}${eur(amount)}`;

function entryTitle(entry: SplitEntryOut): string {
  if (entry.title) return entry.refund ? `Refund, ${entry.title}` : entry.title;
  if (entry.method === 'write_off') return 'Written off';
  if (entry.method === 'bank') return Number(entry.amount) > 0 ? 'You paid back' : 'Paid you back';
  return Number(entry.amount) > 0 ? 'You paid in cash' : 'Paid in cash';
}

/** One person: the balance, ways to settle it, and everything split and settled. */
export function SplitPersonPage() {
  const { id } = useParams({ from: '/finance/splits/$id' });
  const detail = useQuery(getSplitPersonOptions({ path: { person_id: id } }));
  const canGoBack = useCanGoBack();
  const router = useRouter();
  const navigate = useNavigate();
  const [settling, setSettling] = useState<SettlementMethod | null>(null);
  const [finding, setFinding] = useState(false);
  const [editing, setEditing] = useState(false);
  const [open, setOpen] = useState<SplitEntryOut | null>(null);
  const person = detail.data?.person;
  const leave = () =>
    canGoBack ? router.history.back() : navigate({ to: '/finance/splits', replace: true });

  return (
    <>
      <PageHeader
        title={person?.name ?? 'Splits'}
        leading={
          <button
            type="button"
            aria-label="Back"
            onClick={leave}
            className="tap-area -ml-1.5 grid size-9 shrink-0 place-items-center rounded-full text-muted-foreground hover:bg-surface hover:text-foreground"
          >
            <ArrowLeft className="size-5" aria-hidden />
          </button>
        }
        actions={
          person && (
            <Button
              size="icon"
              variant="ghost"
              aria-label={`Edit ${person.name}`}
              onClick={() => setEditing(true)}
            >
              <Pencil aria-hidden />
            </Button>
          )
        }
      />
      <QueryView query={detail} skeleton="h-72 max-w-3xl">
        {(data) => (
          <div className="max-w-3xl">
            <Headline
              name={balanceLabel(data.person.balance, data.person.name)}
              amounts={[eur(data.person.balance)]}
            >
              {data.person.unconverted > 0 && `${data.person.unconverted} without a rate`}
            </Headline>
            {Number(data.person.balance) !== 0 && (
              <div className="flex flex-wrap justify-center gap-2 md:justify-start">
                <Button onClick={() => setSettling('cash')}>
                  {Number(data.person.balance) > 0 ? 'Paid in cash' : 'I paid in cash'}
                </Button>
                <Button variant="secondary" onClick={() => setFinding(true)}>
                  Find payment
                </Button>
                <CopyButton
                  variant="secondary"
                  label="Copy summary"
                  text={summaryOf(data.person, data.entries)}
                />
                {Number(data.person.balance) > 0 && (
                  <Button variant="secondary" onClick={() => setSettling('write_off')}>
                    Write off
                  </Button>
                )}
              </div>
            )}
            <History entries={data.entries} onOpen={setOpen} />
            {settling && (
              <SettleSheet
                person={data.person}
                method={settling}
                onClose={() => setSettling(null)}
              />
            )}
            {finding && <FindPayment person={data.person} onClose={() => setFinding(false)} />}
            {editing && (
              <EditSheet
                person={data.person}
                onClose={() => setEditing(false)}
                onDeleted={() => navigate({ to: '/finance/splits', replace: true })}
              />
            )}
            {open?.paid_by_them ? (
              <PaidByOtherSheet entry={open} personId={id} onClose={() => setOpen(null)} />
            ) : (
              open && (
                <EntrySheet entry={open} name={data.person.name} onClose={() => setOpen(null)} />
              )
            )}
          </div>
        )}
      </QueryView>
    </>
  );
}

function History({
  entries,
  onOpen,
}: {
  entries: SplitEntryOut[];
  onOpen: (entry: SplitEntryOut) => void;
}) {
  if (entries.length === 0) {
    return <p className="py-7 text-center text-muted-foreground">Nothing split yet</p>;
  }
  const days = new Map<string, SplitEntryOut[]>();
  for (const entry of entries) days.set(entry.on, [...(days.get(entry.on) ?? []), entry]);
  return [...days].map(([day, list]) => (
    <section key={day} aria-label={dayHeading(day)}>
      <h2 className="mt-[18px] mb-1.5 text-[13px] font-[650] text-muted-foreground">
        {dayHeading(day)}
      </h2>
      <ListPanel>
        <ul>
          {list.map((entry) => (
            <li key={entry.split_id ?? entry.settlement_id}>
              <MoneyRow
                chip={
                  entry.title ? (
                    <Chip style={nameStyle(entry.title)} letter={entry.title} />
                  ) : (
                    <span
                      aria-hidden
                      className="grid size-10 place-items-center rounded-full bg-surface-2 text-muted-foreground [&>svg]:size-[18px]"
                    >
                      {entry.method === 'cash' ? (
                        <Banknote />
                      ) : entry.method === 'bank' ? (
                        <Landmark />
                      ) : (
                        <CircleSlash />
                      )}
                    </span>
                  )
                }
                title={entryTitle(entry)}
                sub={
                  entry.paid_by_them
                    ? 'They paid'
                    : entry.total && entry.currency
                      ? `of ${formatMoney(entry.total, entry.currency)}${entry.transaction_id ? '' : ' · payment missing'}`
                      : entry.method === 'bank' && !entry.transaction_id
                        ? 'payment missing'
                        : undefined
                }
                value={moved(entry.amount)}
                onClick={() => onOpen(entry)}
              />
            </li>
          ))}
        </ul>
      </ListPanel>
    </section>
  ));
}

function EntrySheet({
  entry,
  name,
  onClose,
}: {
  entry: SplitEntryOut;
  name: string;
  onClose: () => void;
}) {
  const { unsplit, undoSettlement } = useSplitEdits();
  const styleOf = useCategoryStyles();
  const { split_id: splitId, settlement_id: settlementId } = entry;
  return (
    <DetailSheet
      open
      title={entryTitle(entry)}
      description={formatDate(entry.on)}
      onClose={onClose}
    >
      <Facts
        items={[
          [splitId ? `${name}'s part` : 'Amount', entry.amount === null ? '—' : eur(entry.amount)],
          [
            'Whole payment',
            entry.total && entry.currency ? formatMoney(entry.total, entry.currency) : null,
          ],
          [
            'Payment',
            (splitId || entry.method === 'bank') && !entry.transaction_id ? 'Missing' : null,
          ],
          ['Category', entry.category_id ? styleOf(entry.category_id).name : null],
        ]}
      />
      <div className="flex flex-wrap gap-2">
        {entry.transaction_id && (
          <Button asChild variant="secondary">
            <Link to="/finance/transactions" search={{ from: entry.on, to: entry.on }}>
              See payment
            </Link>
          </Button>
        )}
        {splitId && (
          <ConfirmButton
            label={entry.refund ? 'Undo refund' : 'Remove split'}
            question={entry.refund ? 'Undo it?' : 'Remove it?'}
            disabled={unsplit.isPending}
            onConfirm={() =>
              unsplit.mutate({ path: { split_id: splitId } }, { onSuccess: onClose })
            }
          />
        )}
        {settlementId && (
          <Button
            variant="ghost"
            className="text-destructive"
            disabled={undoSettlement.isPending}
            onClick={() =>
              undoSettlement.mutate(
                { path: { settlement_id: settlementId } },
                { onSuccess: onClose },
              )
            }
          >
            Undo
          </Button>
        )}
      </div>
    </DetailSheet>
  );
}

/** Cash paid back, or a debt written off: how much, when, and a write-off's category. */
function SettleSheet({
  person,
  method,
  onClose,
}: {
  person: SplitPersonOut;
  method: SettlementMethod;
  onClose: () => void;
}) {
  const { settle } = useSplitEdits();
  const categories = useCategories();
  const balance = Number(person.balance);
  const [amount, setAmount] = useState(Math.abs(balance).toFixed(2));
  const [on, setOn] = useState(today);
  const [categoryId, setCategoryId] = useState<string | null>(null);
  const cents = toCents(amount) ?? 0;
  const writeOff = method === 'write_off';
  const valid =
    cents > 0 && on && (!writeOff || (categoryId && cents <= Math.round(balance * 100)));
  const save = (event: FormEvent) => {
    event.preventDefault();
    if (!valid) return;
    const signed = (balance < 0 ? -cents : cents) / 100;
    settle.mutate(
      {
        path: { person_id: person.id },
        body: { method, amount: signed.toFixed(2), on, category_id: writeOff ? categoryId : null },
      },
      { onSuccess: onClose },
    );
  };
  return (
    <DetailSheet
      open
      title={writeOff ? 'Write off' : balance > 0 ? 'Paid in cash' : 'I paid in cash'}
      description={`${person.name} · ${balanceLabel(person.balance, person.name).toLowerCase()} ${eur(balance)}`}
      onClose={onClose}
    >
      <form onSubmit={save} className="space-y-4">
        <div className="space-y-1.5">
          <Label htmlFor="settle-amount">Amount in euros</Label>
          <Input
            id="settle-amount"
            inputMode="decimal"
            value={amount}
            onChange={(event) => setAmount(event.target.value)}
          />
        </div>
        <div className="space-y-1.5">
          <Label htmlFor="settle-day">Day</Label>
          <Input
            id="settle-day"
            type="date"
            value={on}
            onChange={(event) => setOn(event.target.value)}
          />
        </div>
        {writeOff && (
          <div className="space-y-1.5">
            <Label asChild>
              <span>Counts as spending in</span>
            </Label>
            <CategoryPicker
              value={categoryId}
              onChange={setCategoryId}
              noneLabel={null}
              kind="expense"
              label="Category"
              className="h-10 w-full max-w-none bg-surface"
            >
              {(categoryId && categoryNames(categories.data).get(categoryId)) || 'Pick a category'}
            </CategoryPicker>
          </div>
        )}
        <Button type="submit" disabled={!valid || settle.isPending}>
          {writeOff ? 'Write off' : 'Save'}
        </Button>
      </form>
    </DetailSheet>
  );
}

function EditSheet({
  person,
  onClose,
  onDeleted,
}: {
  person: SplitPersonOut;
  onClose: () => void;
  onDeleted: () => void;
}) {
  const { updatePerson, deletePerson } = useSplitEdits();
  const [name, setName] = useState(person.name);
  const path = { person_id: person.id };
  const busy = updatePerson.isPending || deletePerson.isPending;
  const rename = (event: FormEvent) => {
    event.preventDefault();
    updatePerson.mutate({ path, body: { name: name.trim() } }, { onSuccess: onClose });
  };
  return (
    <DetailSheet
      open
      title={person.name}
      description={person.archived ? 'Archived' : balanceLabel(person.balance, person.name)}
      onClose={onClose}
    >
      <form onSubmit={rename} className="flex gap-2">
        <Input
          aria-label="Name"
          maxLength={60}
          value={name}
          onChange={(event) => setName(event.target.value)}
        />
        <Button type="submit" disabled={busy || !name.trim() || name.trim() === person.name}>
          Rename
        </Button>
      </form>
      <div className="flex flex-wrap gap-2">
        <Button
          variant="secondary"
          disabled={busy}
          onClick={() =>
            updatePerson.mutate(
              { path, body: { archived: !person.archived } },
              { onSuccess: onClose },
            )
          }
        >
          {person.archived ? 'Bring back' : 'Archive'}
        </Button>
        {person.entries === 0 && (
          <Button
            variant="ghost"
            className="text-destructive"
            disabled={busy}
            onClick={() => deletePerson.mutate({ path }, { onSuccess: onDeleted })}
          >
            Delete
          </Button>
        )}
      </div>
    </DetailSheet>
  );
}
