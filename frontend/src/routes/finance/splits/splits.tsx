import { Link } from '@tanstack/react-router';
import { useState } from 'react';
import type { SplitPersonOut } from '@/api/types.gen';
import { PageHeader } from '@/components/app-shell';
import { Chip, nameStyle } from '@/components/category-chip';
import { Headline } from '@/components/headline';
import { Pill } from '@/components/pills';
import { Button } from '@/components/ui/button';
import { formatMoney } from '@/lib/format';
import { cn } from '@/lib/utils';
import { QueryView } from '@/routes/overview/panel';
import { SectionTitle } from '../spending/parts';
import { ListPanel, rowClass } from '../transaction-rows';
import { Groups } from './groups';
import { Suggestion } from './money-back';
import { PaidByOtherSheet } from './paid-by-other';
import { NewPerson } from './split-editor';
import { useSplits } from './use-splits';

export const eur = (amount: string | number) => formatMoney(Math.abs(Number(amount)), 'EUR');

/** Which way a balance goes, in words: the amount shows without its sign. */
export function balanceLabel(balance: string | number, name?: string): string {
  const amount = Number(balance);
  if (amount === 0) return 'Settled up';
  if (name) return amount > 0 ? 'Owes you' : 'You owe';
  return amount > 0 ? 'Owed to you' : 'You owe';
}

/** Who owes what: the net, then each person, the largest balance first. */
export function SplitsPage() {
  const splits = useSplits();
  const [entering, setEntering] = useState(false);
  return (
    <>
      <PageHeader title="Splits" />
      <QueryView query={splits} skeleton="h-72 max-w-3xl">
        {(data) => {
          const sorted = [...data.people].sort(
            (a, b) => Math.abs(Number(b.balance)) - Math.abs(Number(a.balance)),
          );
          const people = sorted.filter((person) => !person.archived || Number(person.balance));
          const archived = sorted.filter((person) => !people.includes(person));
          const both = Number(data.owed_to_you) > 0 && Number(data.you_owe) > 0;
          return (
            <div className="max-w-3xl">
              {data.people.length > 0 && (
                <Headline name={balanceLabel(data.net)} amounts={[eur(data.net)]}>
                  {both && `${eur(data.owed_to_you)} owed to you · you owe ${eur(data.you_owe)}`}
                </Headline>
              )}
              <Suggestion />
              {data.people.every((person) => person.entries === 0) && (
                <div className="py-7 text-center">
                  <Button asChild>
                    <Link to="/finance/transactions" search={{ kind: 'expense' }}>
                      Split a payment
                    </Link>
                  </Button>
                </div>
              )}
              {people.length > 0 && <People title="People" people={people} />}
              <div className="mt-3 flex flex-wrap items-center gap-2">
                {data.people.length > 0 && <NewPerson />}
                <Pill onClick={() => setEntering(true)}>Somebody else paid</Pill>
              </div>
              {data.people.length > 0 && <Groups groups={data.groups} />}
              {entering && <PaidByOtherSheet onClose={() => setEntering(false)} />}
              {archived.length > 0 && <People title="Archived" people={archived} />}
            </div>
          );
        }}
      </QueryView>
    </>
  );
}

function People({ title, people }: { title: string; people: SplitPersonOut[] }) {
  return (
    <section aria-label={title}>
      <SectionTitle>{title}</SectionTitle>
      <ListPanel>
        <ul>
          {people.map((person) => (
            <li key={person.id}>
              <Link to="/finance/splits/$id" params={{ id: person.id }} className={rowClass}>
                <Chip style={nameStyle(person.name)} letter={person.name} />
                <span className="truncate text-[15px] font-semibold">{person.name}</span>
                <span className="text-right text-[15px] font-[650] tabular-nums">
                  {Number(person.balance) !== 0 && eur(person.balance)}
                  <span
                    className={cn(
                      'block text-[13px] font-medium text-muted-foreground',
                      Number(person.balance) > 0 && 'text-good',
                    )}
                  >
                    {balanceLabel(person.balance, person.name)}
                  </span>
                </span>
              </Link>
            </li>
          ))}
        </ul>
      </ListPanel>
    </section>
  );
}
