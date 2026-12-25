import type { SplitMethod } from '@/api/types.gen';

/** One of the others in the editor: what's typed for them, whichever way it's divided. */
export type Draft = { personId: string; amount: string; parts: number };

/** "12,50" or "12.50" in cents; null when it isn't an amount. */
export function toCents(text: string): number | null {
  const value = text.trim().replace(',', '.');
  return /^\d{1,12}(\.\d{0,2})?$/.test(value) ? Math.round(Number(value) * 100) : null;
}

/**
 * What each of the others owes of `total`, in cents, as the server works it out
 * (`finance/splits.py`): the cents that don't divide are the user's, unless they have no part.
 * `own` is negative when the amounts add up to more than the payment.
 */
export function divide(total: number, method: SplitMethod, ownParts: number, others: Draft[]) {
  let shares: number[];
  if (method === 'amounts') {
    shares = others.map((other) => toCents(other.amount) ?? 0);
  } else {
    const own = method === 'equal' ? 1 : ownParts;
    const parts = others.map((other) => (method === 'equal' ? 1 : other.parts));
    const whole = own + parts.reduce((sum, n) => sum + n, 0);
    shares = parts.map((n) => Math.floor((total * n) / whole));
    if (own === 0) {
      const left = total - shares.reduce((sum, n) => sum + n, 0);
      shares = shares.map((share, index) => share + (index < left ? 1 : 0));
    }
  }
  return { own: total - shares.reduce((sum, n) => sum + n, 0), shares };
}
