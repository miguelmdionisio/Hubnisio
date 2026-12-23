import { cleanup, fireEvent, screen, waitFor, within } from '@testing-library/react';
import { afterEach, expect, test, vi } from 'vitest';
import type { RecurringOut, UpcomingPayment } from '@/api/types.gen';
import { formatDate } from '@/lib/format';
import { recurring } from '@/test/fixtures';
import { mockApi, renderAt } from '@/test/render';

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

// Days of this month and the ones around it, so the sections don't depend on today.
const now = new Date();
const dayOf = (monthsAway: number, day: number) => {
  const date = new Date(now.getFullYear(), now.getMonth() + monthsAway, day);
  const pad = (part: number) => String(part).padStart(2, '0');
  return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())}`;
};
const lastDay = new Date(now.getFullYear(), now.getMonth() + 1, 0).getDate();

const netflix = recurring('s-netflix', 'Netflix', {
  counterparty_id: 'cp-netflix',
  expected_amount: '-12.99',
  previous_amount: '-10.99',
  amount_changed_on: '2026-03-05',
});
const gym = recurring('s-gym', 'Gym', { expected_amount: '-30.00', amount_varies: true });
const spotify = recurring('s-spotify', 'Spotify', {
  review: 'confirmed',
  expected_amount: '-11.00',
  previous_amount: '-10.00',
  last_seen_on: dayOf(-1, 28),
  next_expected_on: dayOf(0, lastDay),
});
const rent = recurring('s-rent', 'Rent', {
  review: 'confirmed',
  last_seen_on: dayOf(0, 1),
  next_expected_on: dayOf(1, 1),
});
const insurance = recurring('s-insurance', 'Insurance', {
  review: 'confirmed',
  cadence: 'yearly',
  last_seen_on: dayOf(-9, 1),
  next_expected_on: dayOf(3, 1),
});
const magazine = recurring('s-magazine', 'Magazine', { review: 'confirmed', status: 'cancelled' });
const phone = recurring('s-phone', 'Phone', { review: 'confirmed', status: 'dormant' });
const salary = recurring('s-salary', 'Salary', {
  review: 'confirmed',
  kind: 'income',
  expected_amount: '1500.00',
  previous_amount: '1400.00',
  next_expected_on: dayOf(0, lastDay),
});
const parking = recurring('s-parking', 'Parking', { review: 'dismissed' });
const all = [netflix, gym, spotify, rent, insurance, magazine, phone, salary, parking];

const payment = (
  series: RecurringOut,
  on: string,
  amount_eur: string | null = series.expected_amount,
): UpcomingPayment => ({
  series_id: series.id,
  name: series.name,
  on,
  kind: series.kind,
  amount: series.expected_amount,
  currency: series.currency,
  amount_eur,
});
const upcoming = [
  payment(spotify, dayOf(0, lastDay)),
  payment(salary, dayOf(0, lastDay)),
  payment(rent, dayOf(1, 1)),
];

function api(overrides: Record<string, (request: Request) => unknown> = {}) {
  return mockApi({
    'GET /api/finance/recurring': () => all,
    'GET /api/finance/recurring/upcoming': () => upcoming,
    ...overrides,
  });
}

const section = async (name: string) => within(await screen.findByRole('region', { name }));
/** Opens a payment's sheet from its row. */
const open = async (where: string, name: string) => {
  fireEvent.click((await section(where)).getByRole('button', { name: new RegExp(`^.?${name}`) }));
  return within(await screen.findByRole('dialog'));
};

const patches = (calls: ReturnType<typeof api>) =>
  calls
    .filter((call) => call.method === 'PATCH')
    .map((call) => [call.path.split('/').pop(), call.body]);

const ok = (series: RecurringOut) => () => series;

test('opens on what is still due this month, each payment in one section', async () => {
  api();

  renderAt('/finance/recurring');

  expect(await screen.findByRole('heading', { name: /^Still due\s*· / })).toBeDefined();
  // Spotify only: the salary is money in, and the rent's next is next month.
  expect(screen.getByText('€11.00', { selector: 'strong' })).toBeDefined();
  expect(screen.getByText('1 to come · 1 paid')).toBeDefined();
  expect((await section('Coming up')).getAllByRole('button')).toHaveLength(1);
  expect((await section('Coming up')).getByText('Spotify')).toBeDefined();
  expect((await section('Coming up')).getByText('Up 10%').className).toContain('text-destructive');
  expect((await section('Paid this month')).getByText('Rent')).toBeDefined();
  expect((await section('Later')).getByText('Insurance')).toBeDefined();
  expect((await section('Later')).getByText(/· yearly$/)).toBeDefined();
  expect((await section('Late')).getByText('Phone')).toBeDefined();
  expect((await section('Stopped')).getByText('Magazine')).toBeDefined();
  // Being paid more is not bad news.
  const income = await section('Money in');
  expect(income.getByText('+€1,500.00')).toBeDefined();
  expect(income.getByText('Up 7%').className).not.toContain('text-destructive');
});

test('a payment due twice counts twice, and one without a rate is said', async () => {
  const weekly = recurring('s-weekly', 'Pool', {
    review: 'confirmed',
    cadence: 'weekly',
    next_expected_on: dayOf(0, lastDay),
  });
  const abroad = recurring('s-abroad', 'Abroad', {
    review: 'confirmed',
    currency: 'XTS',
    next_expected_on: dayOf(0, lastDay),
  });
  api({
    'GET /api/finance/recurring': () => [weekly, abroad],
    'GET /api/finance/recurring/upcoming': () => [
      payment(weekly, dayOf(0, lastDay)),
      payment(weekly, dayOf(0, lastDay)),
      payment(abroad, dayOf(0, lastDay), null),
    ],
  });

  renderAt('/finance/recurring');

  expect(await screen.findByText('€19.98')).toBeDefined();
  expect(screen.getByText('3 to come · 0 paid · 1 without a rate')).toBeDefined();
});

test("a payment's sheet shows its dates, price change and payments", async () => {
  api();

  renderAt('/finance/recurring');

  const sheet = await open('Suggested', 'Netflix');
  const fact = (label: string) => sheet.getByText(label).nextElementSibling?.textContent;
  expect(sheet.getByText('€12.99 · monthly')).toBeDefined();
  expect(fact('Account')).toBe('Conta à Ordem');
  expect(fact('Next expected')).toBe(formatDate('2026-10-05'));
  expect(fact('Last seen')).toBe(formatDate('2026-09-05'));
  expect(fact('Times seen')).toBe('6');
  expect(fact('Before')).toBe('€10.99');
  expect(fact('Price')).toBe('Up 18% since Mar 2026');
  expect(sheet.getByRole('link', { name: 'See payments' }).getAttribute('href')).toBe(
    '/finance/transactions?counterparty=cp-netflix',
  );
});

test('asks about one suggestion at a time', async () => {
  let rows = all;
  const calls = api({
    'GET /api/finance/recurring': () => rows,
    'PATCH /api/finance/recurring/s-netflix': () => {
      rows = rows.map((row) => (row === netflix ? { ...row, review: 'confirmed' } : row));
      return rows[0];
    },
    'PATCH /api/finance/recurring/s-gym': () => {
      rows = rows.map((row) => (row === gym ? { ...row, review: 'dismissed' } : row));
      return rows[1];
    },
  });

  renderAt('/finance/recurring');
  expect((await section('Suggested')).getByText('€12.99 · monthly? · 1 of 2')).toBeDefined();
  expect(screen.queryByRole('button', { name: 'Confirm Gym' })).toBeNull();
  fireEvent.click(screen.getByRole('button', { name: 'Confirm Netflix' }));

  // Amounts that vary say so.
  expect(await screen.findByText('≈ €30.00 · monthly?')).toBeDefined();
  fireEvent.click(screen.getByRole('button', { name: 'Dismiss Gym' }));
  await waitFor(() => expect(screen.queryByRole('region', { name: 'Suggested' })).toBeNull());
  expect(patches(calls)).toEqual([
    ['s-netflix', { review: 'confirmed' }],
    ['s-gym', { review: 'dismissed' }],
  ]);
});

test('marks a confirmed payment as stopped, and undoes it', async () => {
  const calls = api({
    'PATCH /api/finance/recurring/s-spotify': ok(spotify),
    'PATCH /api/finance/recurring/s-magazine': ok(magazine),
  });

  renderAt('/finance/recurring');
  fireEvent.click(
    (await open('Coming up', 'Spotify')).getByRole('button', { name: 'Mark stopped' }),
  );
  await waitFor(() => expect(patches(calls)).toEqual([['s-spotify', { cancelled: true }]]));
  await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull());

  fireEvent.click(
    (await open('Stopped', 'Magazine')).getByRole('button', { name: 'Undo stopped' }),
  );
  await waitFor(() => expect(patches(calls).at(-1)).toEqual(['s-magazine', { cancelled: false }]));
});

test('restores a dismissed payment to the suggestions', async () => {
  const calls = api({ 'PATCH /api/finance/recurring/s-parking': ok(parking) });

  renderAt('/finance/recurring');
  fireEvent.click(await screen.findByRole('button', { name: 'Dismissed (1)' }));
  fireEvent.click(screen.getByRole('button', { name: /Parking/ }));
  fireEvent.click(await screen.findByRole('button', { name: 'Restore' }));

  await waitFor(() => expect(patches(calls)).toEqual([['s-parking', { review: 'suggested' }]]));
});

test('renames a payment, and resets the name when emptied', async () => {
  const calls = api({ 'PATCH /api/finance/recurring/s-spotify': ok(spotify) });
  const rename = async (name: string) => {
    fireEvent.click((await open('Coming up', 'Spotify')).getByRole('button', { name: 'Rename' }));
    const dialog = await screen.findByRole('dialog', { name: 'Rename payment' });
    const input = within(dialog).getByLabelText('Name') as HTMLInputElement;
    expect(input.value).toBe('Spotify');
    const save = within(dialog).getByRole('button', { name: 'Rename' });
    expect(save.hasAttribute('disabled')).toBe(true);
    fireEvent.change(input, { target: { value: name } });
    fireEvent.click(save);
    await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull());
  };

  renderAt('/finance/recurring');
  await rename(' Music ');
  expect(patches(calls)).toEqual([['s-spotify', { name: 'Music' }]]);
  await rename('');
  expect(patches(calls).at(-1)).toEqual(['s-spotify', { name: '' }]);
});

test('says when nothing repeats yet', async () => {
  api({
    'GET /api/finance/recurring': () => [],
    'GET /api/finance/recurring/upcoming': () => [],
  });

  renderAt('/finance/recurring');

  expect(await screen.findByText('No repeating payments found yet')).toBeDefined();
});

test('shows why a change failed', async () => {
  api({
    'PATCH /api/finance/recurring/s-netflix': () =>
      Response.json({ detail: 'That payment is gone.' }, { status: 404 }),
  });

  renderAt('/finance/recurring');
  fireEvent.click(await screen.findByRole('button', { name: 'Confirm Netflix' }));

  expect(await screen.findByText('That payment is gone.')).toBeDefined();
});
