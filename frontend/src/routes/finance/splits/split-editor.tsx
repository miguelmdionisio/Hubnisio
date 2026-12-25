import { Minus, Plus } from 'lucide-react';
import { type FormEvent, type ReactNode, useState } from 'react';
import type { SplitGroupOut, SplitMethod, TransactionOut } from '@/api/types.gen';
import { Chip, nameStyle } from '@/components/category-chip';
import { ConfirmButton } from '@/components/confirm-button';
import { Pill } from '@/components/pills';
import { Segmented } from '@/components/segmented';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { Label } from '@/components/ui/label';
import { SheetDescription, SheetTitle } from '@/components/ui/sheet';
import { Switch } from '@/components/ui/switch';
import { formatMoney } from '@/lib/format';
import { cn } from '@/lib/utils';
import { type Draft, divide, toCents } from './divide';
import { isEven } from './groups';
import { useSplitEdits, useSplits } from './use-splits';

const METHODS: { value: SplitMethod; label: string }[] = [
  { value: 'equal', label: 'Equally' },
  { value: 'amounts', label: 'Amounts' },
  { value: 'parts', label: 'Parts' },
];
const MAX_PARTS = 99;

/** Who a payment was for and how it divides, in the payment's own sheet. */
export function SplitEditor({
  transaction,
  title,
  onDone,
}: {
  transaction: TransactionOut;
  title: string;
  onDone: () => void;
}) {
  const { split } = transaction;
  const splits = useSplits();
  const edits = useSplitEdits();
  const [method, setMethod] = useState<SplitMethod>(split?.method ?? 'equal');
  const [ownParts, setOwnParts] = useState(split?.own_parts ?? 1);
  const [others, setOthers] = useState<Draft[]>(
    () =>
      split?.shares.map((share) => ({
        personId: share.person_id,
        amount: Number(share.amount).toFixed(2),
        parts: share.parts,
      })) ?? [],
  );

  const [always, setAlways] = useState(false);
  const merchant = transaction.counterparty?.name;
  const canRepeat = merchant !== undefined && method !== 'amounts';

  const total = Math.round(-Number(transaction.amount) * 100);
  const money = (cents: number) => formatMoney(cents / 100, transaction.currency);
  const { own, shares } = divide(total, method, ownParts, others);
  const wrong = method === 'amounts' && others.some((other) => !toCents(other.amount));
  const valid = others.length > 0 && own >= 0 && !wrong && shares.every((share) => share > 0);
  const busy = edits.split.isPending || edits.unsplit.isPending;

  const chosen = new Set(others.map((other) => other.personId));
  const people = (splits.data?.people ?? []).filter(
    (person) => !person.archived || chosen.has(person.id),
  );
  const names = new Map(people.map((person) => [person.id, person.name]));
  const join = (personId: string) =>
    setOthers((now) => [...now, { personId, amount: '', parts: 1 }]);
  const pickGroup = (group: SplitGroupOut) => {
    setMethod(isEven(group) ? 'equal' : 'parts');
    setOwnParts(group.own_parts);
    setOthers(
      group.members.map(({ person_id, parts }) => ({ personId: person_id, parts, amount: '' })),
    );
  };
  const change = (personId: string, to: Partial<Draft>) =>
    setOthers((now) =>
      now.map((other) => (other.personId === personId ? { ...other, ...to } : other)),
    );

  const save = () =>
    edits.split.mutate(
      {
        path: { transaction_id: transaction.id },
        body: {
          method,
          own_parts: ownParts,
          always: always && canRepeat,
          shares: others.map((other) => ({
            person_id: other.personId,
            parts: other.parts,
            amount: method === 'amounts' ? ((toCents(other.amount) ?? 0) / 100).toFixed(2) : null,
          })),
        },
      },
      { onSuccess: onDone },
    );

  return (
    <div className="space-y-5 px-[22px] pt-6 pb-6 text-sm">
      <div>
        <SheetTitle className="truncate pr-8 text-[17px] font-[650]">Split {title}</SheetTitle>
        <SheetDescription className="text-muted-foreground tabular-nums">
          {money(total)}
        </SheetDescription>
      </div>

      {!!splits.data?.groups.length && (
        <section aria-label="Groups" className="space-y-2">
          <h3 className="text-[13px] font-[650] text-muted-foreground">Groups</h3>
          <div className="flex flex-wrap gap-2">
            {splits.data.groups.map((group) => (
              <Pill key={group.id} onClick={() => pickGroup(group)}>
                {group.name}
              </Pill>
            ))}
          </div>
        </section>
      )}

      <section aria-label="With" className="space-y-2">
        <h3 className="text-[13px] font-[650] text-muted-foreground">With</h3>
        <div className="flex flex-wrap gap-2">
          {people.map((person) => (
            <Pill
              key={person.id}
              on={chosen.has(person.id)}
              aria-pressed={chosen.has(person.id)}
              onClick={() =>
                chosen.has(person.id)
                  ? setOthers((now) => now.filter((other) => other.personId !== person.id))
                  : join(person.id)
              }
            >
              {person.name}
            </Pill>
          ))}
          {splits.isSuccess && <NewPerson start={people.length === 0} onAdded={join} />}
        </div>
      </section>

      {others.length > 0 && (
        <>
          <Segmented label="How" options={METHODS} value={method} onChange={setMethod} />
          <ul className="space-y-1 rounded-2xl bg-surface px-3.5 py-1.5">
            <ShareRow name="You">
              {method === 'parts' && (
                <Stepper name="you" value={ownParts} min={0} onChange={setOwnParts} />
              )}
              <Amount bad={own < 0}>{own < 0 ? `−${money(-own)}` : money(own)}</Amount>
            </ShareRow>
            {others.map((other, index) => {
              const name = names.get(other.personId) ?? '…';
              return (
                <ShareRow key={other.personId} name={name}>
                  {method === 'parts' && (
                    <Stepper
                      name={name}
                      value={other.parts}
                      min={1}
                      onChange={(parts) => change(other.personId, { parts })}
                    />
                  )}
                  {method === 'amounts' ? (
                    <Input
                      aria-label={`${name}'s part`}
                      inputMode="decimal"
                      placeholder="0.00"
                      value={other.amount}
                      onChange={(event) => change(other.personId, { amount: event.target.value })}
                      className="w-28 text-right tabular-nums"
                    />
                  ) : (
                    <Amount>{money(shares[index] ?? 0)}</Amount>
                  )}
                </ShareRow>
              );
            })}
          </ul>
          {canRepeat && (
            <Label className="min-h-11 justify-between gap-3 text-sm font-semibold">
              <span className="min-w-0">
                Always split like this
                <span className="block truncate font-normal text-muted-foreground">
                  {merchant}, from today
                </span>
              </span>
              <Switch checked={always} onCheckedChange={setAlways} />
            </Label>
          )}
        </>
      )}

      <div className="flex flex-wrap gap-2">
        <Button disabled={!valid || busy} onClick={save}>
          Save split
        </Button>
        <Button variant="ghost" onClick={onDone}>
          Cancel
        </Button>
        {split && (
          <ConfirmButton
            label="Remove split"
            question="Remove it?"
            className="ml-auto"
            disabled={busy}
            onConfirm={() =>
              edits.unsplit.mutate({ path: { split_id: split.id } }, { onSuccess: onDone })
            }
          />
        )}
      </div>
    </div>
  );
}

export function ShareRow({ name, children }: { name: string; children: ReactNode }) {
  return (
    <li className="flex min-h-12 items-center gap-3">
      <Chip style={nameStyle(name)} letter={name} size="sm" />
      <span className="min-w-0 flex-1 truncate font-semibold">{name}</span>
      {children}
    </li>
  );
}

function Amount({ bad, children }: { bad?: boolean; children: ReactNode }) {
  return (
    <span className={cn('min-w-20 text-right font-[650] tabular-nums', bad && 'text-destructive')}>
      {children}
    </span>
  );
}

export function Stepper({
  name,
  value,
  min,
  onChange,
}: {
  name: string;
  value: number;
  min: number;
  onChange: (value: number) => void;
}) {
  return (
    <span className="flex items-center gap-1 tabular-nums">
      <Button
        type="button"
        size="icon"
        variant="ghost"
        aria-label={`One part less for ${name}`}
        disabled={value <= min}
        onClick={() => onChange(value - 1)}
      >
        <Minus aria-hidden />
      </Button>
      <output aria-label={`Parts for ${name}`} className="w-5 text-center font-semibold">
        {value}
      </output>
      <Button
        type="button"
        size="icon"
        variant="ghost"
        aria-label={`One part more for ${name}`}
        disabled={value >= MAX_PARTS}
        onClick={() => onChange(value + 1)}
      >
        <Plus aria-hidden />
      </Button>
    </span>
  );
}

/** "New", then a name: the person is added at once. */
export function NewPerson({
  start = false,
  onAdded,
}: {
  start?: boolean; // with the name field open: there's nobody to pick
  onAdded?: (personId: string) => void;
}) {
  const { addPerson } = useSplitEdits();
  const [open, setOpen] = useState(start);
  const [name, setName] = useState('');
  if (!open) {
    return (
      <Pill onClick={() => setOpen(true)}>
        <Plus aria-hidden />
        New
      </Pill>
    );
  }
  const add = (event: FormEvent) => {
    event.preventDefault();
    if (!name.trim()) return;
    addPerson.mutate(
      { body: { name: name.trim() } },
      {
        onSuccess: (person) => {
          setName('');
          setOpen(false);
          onAdded?.(person.id);
        },
      },
    );
  };
  return (
    <form onSubmit={add} className="flex w-full gap-2">
      <Input
        aria-label="Name"
        placeholder="Name"
        maxLength={60}
        value={name}
        onChange={(event) => setName(event.target.value)}
      />
      <Button type="submit" disabled={!name.trim() || addPerson.isPending}>
        Add
      </Button>
    </form>
  );
}
