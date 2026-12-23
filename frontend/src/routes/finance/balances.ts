import type { AccountOut } from '@/api/types.gen';

/** What a bank's balance type says, in a word. */
export const BALANCE_LABELS: Record<string, string> = {
  ITAV: 'available',
  CLAV: 'available',
  ITBD: 'booked',
  CLBD: 'booked',
  TVAL: 'value', // a broker's: cash plus holdings at market value
};

/** Whether an account's balance is part of the user's own money: not a pot's, nor left out. */
export function countsInTotal(account: AccountOut): boolean {
  return account.include_in_net_worth && !account.is_pot;
}

/** One total per currency, over the accounts that count. */
export function accountTotals(accounts: AccountOut[]): [currency: string, amount: number][] {
  const totals = new Map<string, number>();
  for (const account of accounts) {
    if (!countsInTotal(account) || !account.balance) continue;
    const { currency, amount } = account.balance;
    totals.set(currency, (totals.get(currency) ?? 0) + Number(amount));
  }
  return [...totals];
}
