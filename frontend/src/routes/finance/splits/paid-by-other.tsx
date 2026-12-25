import { useQuery } from '@tanstack/react-query';
import { useNavigate } from '@tanstack/react-router';
import { type FormEvent, useState } from 'react';
import { listOtherSpendingOptions } from '@/api/@tanstack/react-query.gen';
import type { SplitEntryOut } from '@/api/types.gen';
import { Chip, nameStyle, useCategoryStyles } from '@/components/category-chip';
import { ConfirmButton } from '@/components/confirm-button';
import { DetailSheet } from '@/components/detail-sheet';
import { Pill } from '@/components/pills';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { Label } from '@/components/ui/label';
import { formatDay, today } from '@/lib/format';
import { CategoryPicker, categoryNames, useCategories } from '../category-picker';
import { MoneyRow } from '../money-row';
import { SectionTitle } from '../spending/parts';
import { ListPanel } from '../transaction-rows';
import { toCents } from './divide';
import { NewPerson } from './split-editor';
import { eur } from './splits';
import { useSplitEdits, useSplits } from './use-splits';

/** What somebody else paid: who, what for, the user's part, when and in which category. */
export function PaidByOtherSheet({
  entry,
  personId: from,
  onClose,
}: {
  entry?: SplitEntryOut; // to change one, else a new one
  personId?: string;
  onClose: () => void;
}) {
  const splits = useSplits();
  const categories = useCategories();
  const { addPaidByOther, updatePaidByOther, unsplit } = useSplitEdits();
  const [personId, setPersonId] = useState(from ?? null);
  const [title, setTitle] = useState(entry?.title ?? '');
  const [amount, setAmount] = useState(entry?.total ? Number(entry.total).toFixed(2) : '');
  const [on, setOn] = useState(entry?.on ?? today());
  const [categoryId, setCategoryId] = useState(entry?.category_id ?? null);
  const people = (splits.data?.people ?? []).filter((one) => !one.archived || one.id === from);
  const cents = toCents(amount) ?? 0;
  const splitId = entry?.split_id;
  const busy = addPaidByOther.isPending || updatePaidByOther.isPending || unsplit.isPending;
  const save = (event: FormEvent) => {
    event.preventDefault();
    if (!personId || !categoryId || !title.trim() || !on || cents <= 0) return;
    const body = {
      person_id: personId,
      title: title.trim(),
      on,
      amount: (cents / 100).toFixed(2),
      category_id: categoryId,
    };
    const done = { onSuccess: onClose };
    if (splitId) updatePaidByOther.mutate({ path: { split_id: splitId }, body }, done);
    else addPaidByOther.mutate({ body }, done);
  };
  return (
    <DetailSheet
      open
      title={entry?.title ?? 'Somebody else paid'}
      description="Spending with no payment of yours"
      onClose={onClose}
    >
      <section aria-label="Who paid" className="space-y-2">
        <h3 className="text-[13px] font-[650] text-muted-foreground">Who paid</h3>
        <div className="flex flex-wrap gap-2">
          {people.map((one) => (
            <Pill
              key={one.id}
              on={one.id === personId}
              aria-pressed={one.id === personId}
              onClick={() => setPersonId(one.id)}
            >
              {one.name}
            </Pill>
          ))}
          {splits.isSuccess && <NewPerson start={people.length === 0} onAdded={setPersonId} />}
        </div>
      </section>
      <form onSubmit={save} className="space-y-4">
        <div className="space-y-1.5">
          <Label htmlFor="paid-for">What for</Label>
          <Input
            id="paid-for"
            maxLength={200}
            value={title}
            onChange={(event) => setTitle(event.target.value)}
          />
        </div>
        <div className="space-y-1.5">
          <Label htmlFor="paid-part">Your part in euros</Label>
          <Input
            id="paid-part"
            inputMode="decimal"
            placeholder="0.00"
            value={amount}
            onChange={(event) => setAmount(event.target.value)}
          />
        </div>
        <div className="space-y-1.5">
          <Label htmlFor="paid-day">Day</Label>
          <Input
            id="paid-day"
            type="date"
            value={on}
            onChange={(event) => setOn(event.target.value)}
          />
        </div>
        <div className="space-y-1.5">
          <Label asChild>
            <span>Category</span>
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
        <div className="flex flex-wrap gap-2">
          <Button
            type="submit"
            disabled={busy || !personId || !categoryId || !title.trim() || !on || cents <= 0}
          >
            Save
          </Button>
          {splitId && (
            <ConfirmButton
              label="Remove"
              question="Remove it?"
              className="ml-auto"
              disabled={busy}
              onConfirm={() =>
                unsplit.mutate({ path: { split_id: splitId } }, { onSuccess: onClose })
              }
            />
          )}
        </div>
      </form>
    </DetailSheet>
  );
}

/** Spending without a bank payment, so a page's rows add up to its total. A row opens the
 * person it's with. Only for all accounts: it belongs to none. */
export function OtherSpending({
  from,
  to,
  categoryId,
}: {
  from: string;
  to: string;
  categoryId?: string;
}) {
  const navigate = useNavigate();
  const styleOf = useCategoryStyles();
  const { data } = useQuery(
    listOtherSpendingOptions({ query: { date_from: from, date_to: to, category_id: categoryId } }),
  );
  if (!data?.length) return null;
  return (
    <section aria-label="Through others">
      <SectionTitle>Through others</SectionTitle>
      <ListPanel>
        <ul>
          {data.map((one) => (
            <li key={one.id}>
              <MoneyRow
                chip={
                  one.category_id ? (
                    <Chip style={styleOf(one.category_id)} letter={one.title ?? one.person} />
                  ) : (
                    <Chip style={nameStyle(one.person)} letter={one.person} />
                  )
                }
                title={one.title ?? 'Written off'}
                sub={`${formatDay(one.on)} · ${one.title ? `${one.person} paid` : one.person}`}
                value={`−${eur(one.amount)}`}
                onClick={() =>
                  navigate({ to: '/finance/splits/$id', params: { id: one.person_id } })
                }
              />
            </li>
          ))}
        </ul>
      </ListPanel>
    </section>
  );
}
