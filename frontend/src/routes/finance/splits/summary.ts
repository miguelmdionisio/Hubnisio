import type { SplitEntryOut, SplitPersonOut } from '@/api/types.gen';
import { formatDate, formatMoney } from '@/lib/format';

const cents = (amount: string | null) => Math.round(Number(amount ?? 0) * 100);

function label(entry: SplitEntryOut): string {
  if (entry.title) return entry.refund ? `Refund, ${entry.title}` : entry.title;
  return cents(entry.amount) < 0 ? 'Paid back' : 'I paid';
}

/**
 * A message with what a person owes, or is owed, and what it's made of: everything since the two
 * were last even. Amounts are from the reader's side of the debt: a minus lowers it.
 */
export function summaryOf(person: SplitPersonOut, entries: SplitEntryOut[]): string {
  const balance = cents(person.balance);
  const since: SplitEntryOut[] = [];
  let left = balance;
  for (const entry of entries) {
    if (left === 0) break;
    since.push(entry);
    left -= cents(entry.amount);
  }
  const eur = (amount: number) => formatMoney(Math.abs(amount) / 100, 'EUR');
  const lines = since
    .reverse()
    .filter((entry) => cents(entry.amount) !== 0)
    .map((entry) => {
      const amount = cents(entry.amount) * Math.sign(balance);
      return `${formatDate(entry.on)}  ${label(entry)}  ${amount < 0 ? '−' : ''}${eur(amount)}`;
    });
  const first = balance > 0 ? `you owe me ${eur(balance)}` : `I owe you ${eur(balance)}`;
  return [`${person.name}, ${first}:`, ...lines].join('\n');
}
