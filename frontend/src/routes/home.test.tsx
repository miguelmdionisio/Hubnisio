import { act, cleanup, fireEvent, screen, waitFor, within } from '@testing-library/react';
import { afterEach, expect, test, vi } from 'vitest';
import type { ConnectionOut } from '@/api/types.gen';
import { currentMonth, monthStart } from '@/lib/months';
import {
  account,
  budget,
  budgetsOut,
  categories,
  netWorth,
  overallBudget,
  spendingMonth,
  transaction,
  upcomingPayment,
} from '@/test/fixtures';
import { mockApi, renderAt } from '@/test/render';

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  localStorage.clear();
});

const budgets = budgetsOut(
  [
    budget('c-food', 'Food', {
      limit: '500.00',
      available: '550.00',
      spent: '450.00',
      remaining: '100.00',
    }),
    budget('c-transport', 'Transport', {
      limit: '70.00',
      available: '70.00',
      spent: '40.00',
      remaining: '30.00',
    }),
    budget('c-fun', 'Fun', {
      limit: '50.00',
      available: '50.00',
      spent: '60.00',
      remaining: '-10.00',
    }),
  ],
  { total_available: '670.00', total_spent: '550.00' },
);

/** A day `days` from today, as the API writes dates. */
function inDays(days: number): string {
  const date = new Date();
  date.setDate(date.getDate() + days);
  return `${date.getFullYear()}-${String(date.getMonth() + 1).padStart(2, '0')}-${String(date.getDate()).padStart(2, '0')}`;
}

const accounts = [
  { ...account, id: 'a1', name: 'Main', balance: balance('1500.50', 'ITAV') },
  { ...account, id: 'a2', name: 'Everyday', balance: balance('80.00', 'ITBD') },
  {
    ...account,
    id: 'a3',
    name: 'Joint',
    is_pot: true,
    shared_with: ['Rui'],
    balance: balance('400.00', 'ITAV'),
  },
  {
    ...account,
    id: 'a4',
    name: 'Broker',
    is_investment: true,
    balance: balance('9000.00', 'TVAL'),
  },
];

function balance(amount: string, balance_type: string) {
  return {
    amount,
    currency: 'EUR',
    balance_type,
    fetched_at: new Date(Date.now() - 120 * 60_000).toISOString(),
  };
}

/** The phone's pager, given a width (jsdom lays nothing out), and a way to swipe it. */
async function phonePager() {
  const pager = await screen.findByRole('region', { name: 'Accounts' });
  Object.defineProperty(pager, 'clientWidth', { value: 375 });
  return {
    pager,
    swipeTo: (index: number) => {
      pager.scrollLeft = index * 375;
      fireEvent.scroll(pager);
    },
  };
}

function onDesktop() {
  const original = window.matchMedia;
  vi.stubGlobal('matchMedia', (query: string) => ({ ...original(query), matches: true }));
}

function api(overrides: Record<string, (request: Request) => unknown> = {}) {
  return mockApi({
    'GET /api/finance/accounts': () => accounts,
    'POST /api/finance/sync': () => ({ queued: 0 }),
    'GET /api/finance/connections': () => [
      connection({ id: 'c-bpi', institution_name: 'Banco BPI', minutesAgo: 120 }),
      connection({ id: 'c-revolut', institution_name: 'Revolut', minutesAgo: 30 }),
    ],
    // 120 more than 30 days before the last day.
    'GET /api/finance/insights/net-worth': () =>
      netWorth([
        ['2026-09-01', '10000.00'],
        ['2026-09-22', '10100.00'],
        ['2026-10-01', '10180.00'],
        ['2026-10-22', '10220.00'],
      ]),
    // €100 spent, €150 by this day of the month before.
    'GET /api/finance/insights/spending/month': () => spendingMonth(),
    'GET /api/finance/budgets': () => budgets,
    'GET /api/finance/categories': () => categories,
    'GET /api/finance/transactions': (request) =>
      new URL(request.url).searchParams.get('source') === 'ai'
        ? { items: [transaction('t9')], next_cursor: null }
        : { items: [transaction('t1'), transaction('t2'), transaction('t3')], next_cursor: null },
    'GET /api/finance/recurring/upcoming': () => [
      upcomingPayment('s-netflix', 'Netflix', inDays(2), '-12.99'),
      upcomingPayment('s-salary', 'Salary', inDays(3), '1500.00', { kind: 'income' }),
      upcomingPayment('s-gym', 'Gym', inDays(6), '-30.00'),
      upcomingPayment('s-insurance', 'Insurance', inDays(20), '-80.00'),
      upcomingPayment('s-cloud', 'Cloud storage', inDays(25), '-5.00', {
        currency: 'USD',
        amount_eur: null,
      }),
    ],
    ...overrides,
  });
}

function connection({
  minutesAgo = 5,
  ...overrides
}: Partial<ConnectionOut> & { minutesAgo?: number }): ConnectionOut {
  return {
    id: 'c1',
    provider: 'enable_banking',
    institution_name: 'Banco BPI',
    institution_country: 'PT',
    status: 'active',
    valid_until: '2027-04-20T12:00:00Z',
    days_left: 170,
    last_synced_at: new Date(Date.now() - minutesAgo * 60_000).toISOString(),
    syncing: false,
    last_error: null,
    account_ids: ['a1'],
    ...overrides,
  };
}

/** The queries inside one section, found by its heading. */
async function section(title: string) {
  const heading = await screen.findByRole('heading', { name: title });
  return within(heading.closest('section') as HTMLElement);
}

test('opens on the main account: its balance, and how fresh it is', async () => {
  api();

  renderAt('/');

  const { pager } = await phonePager();
  const [main] = pager.children;
  expect(main?.textContent).toContain('€1,500.50');
  expect(main?.textContent).toContain('Available, updated 2 hours ago');
  // The banks' accounts, then all of them; the broker's is in net worth.
  expect(within(pager).getAllByRole('heading')).toHaveLength(4);
  expect(within(pager).queryByText(/Broker/)).toBeNull();
  // Nothing is wrong, so nothing is said about the connections.
  expect(screen.queryByRole('link', { name: 'Check bank connections' })).toBeNull();
});

test('swiping to an account takes the rest of the page with it', async () => {
  const calls = api();

  renderAt('/');

  const { swipeTo } = await phonePager();
  const latest = await section('Latest');
  expect(latest.getByRole('link', { name: 'See all' }).getAttribute('href')).toBe(
    '/finance/transactions?account=a1',
  );
  swipeTo(1);

  await waitFor(() =>
    expect(latest.getByRole('link', { name: 'See all' }).getAttribute('href')).toBe(
      '/finance/transactions?account=a2',
    ),
  );
  expect(
    (await section('Spent this month'))
      .getByRole('link', { name: 'Spending' })
      .getAttribute('href'),
  ).toBe('/finance/spending?account=a2');
  for (const path of ['/api/finance/transactions', '/api/finance/insights/spending/month']) {
    await waitFor(() =>
      expect(
        calls.some((call) => call.path === path && call.search.get('account_id') === 'a2'),
      ).toBe(true),
    );
  }
});

test('the last swipe has every balance, their total without the pot, and net worth', async () => {
  api();

  renderAt('/');

  const { pager, swipeTo } = await phonePager();
  expect(pager.children[3]?.textContent).toContain('€1,580.50');
  swipeTo(3);

  const all = within(await screen.findByRole('region', { name: 'Balances' }));
  expect(all.getAllByRole('button').map((row) => row.textContent)).toEqual([
    expect.stringContaining('€1,500.50'),
    expect.stringContaining('€80.00'),
    expect.stringContaining('€400.00'),
  ]);
  const worth = all.getByRole('link', { name: /Net worth/ });
  await waitFor(() => expect(worth.textContent).toContain('€10,220.00'));
  expect(worth.textContent).toContain('+€120');
  expect(worth.getAttribute('href')).toBe('/finance/accounts');

  // A balance goes to its account.
  fireEvent.click(all.getByRole('button', { name: /Everyday/ }));
  expect(pager.scrollLeft).toBe(375);
  expect(screen.queryByRole('region', { name: 'Balances' })).toBeNull();
});

test('arrow keys move between accounts, and the page remembers which', async () => {
  api();

  const { router } = renderAt('/');

  const { pager } = await phonePager();
  fireEvent.keyDown(pager, { key: 'ArrowRight' });
  expect(pager.scrollLeft).toBe(375);
  await act(() => router.navigate({ to: '/finance/budgets' }));
  await act(() => router.navigate({ to: '/' }));

  const latest = await section('Latest');
  expect(latest.getByRole('link', { name: 'See all' }).getAttribute('href')).toBe(
    '/finance/transactions?account=a2',
  );
});

test('on the desktop the accounts sit side by side', async () => {
  onDesktop();
  api();

  renderAt('/');

  const main = await screen.findByRole('button', { name: /Main/ });
  expect(main.getAttribute('aria-pressed')).toBe('true');
  fireEvent.click(screen.getByRole('button', { name: /Everyday/ }));
  expect(main.getAttribute('aria-pressed')).toBe('false');
  const latest = await section('Latest');
  expect(latest.getByRole('link', { name: 'See all' }).getAttribute('href')).toBe(
    '/finance/transactions?account=a2',
  );
});

test('opening the page asks the banks for what is new, and shows an account updating', async () => {
  let queued = false;
  const calls = api({
    'POST /api/finance/sync': () => {
      queued = true;
      return { queued: 1 };
    },
    'GET /api/finance/connections': () => [connection({ syncing: queued, account_ids: ['a1'] })],
  });

  renderAt('/');

  const { pager } = await phonePager();
  await waitFor(() => expect(pager.children[0]?.textContent).toContain('Updating…'));
  expect(pager.children[1]?.textContent).not.toContain('Updating…');
  const syncs = () => calls.filter((call) => call.path === '/api/finance/sync').length;
  const before = syncs();
  fireEvent(document, new Event('visibilitychange'));
  await waitFor(() => expect(syncs()).toBe(before + 1));
});

test('flags a bank that needs a look, and links to the connections', async () => {
  api({
    'GET /api/finance/connections': () => [
      connection({ id: 'c-bpi', institution_name: 'Banco BPI', minutesAgo: 3 * 24 * 60 }),
      connection({ id: 'c-revolut', institution_name: 'Revolut', status: 'expired' }),
      connection({ id: 'c-t212', institution_name: 'Trading 212', last_error: 'HTTP_500' }),
    ],
  });

  renderAt('/');

  const stale = await screen.findByText('Banco BPI synced 3 days ago');
  expect(stale.className).toContain('text-destructive');
  expect(screen.getByText('Revolut needs reconnecting')).toBeDefined();
  expect(screen.getByText('Trading 212 failed its last sync')).toBeDefined();
  expect(screen.getByRole('link', { name: 'Check bank connections' }).getAttribute('href')).toBe(
    '/finance/connections',
  );
});

test('says what was spent against the month before, what is left, and what is due', async () => {
  api();

  renderAt('/');

  const spent = await section('Spent this month');
  expect(await spent.findByText('€100')).toBeDefined();
  expect(spent.getByText('−€50 vs Aug')).toBeDefined();
  // 670 available, 550 spent
  expect(await (await section('Left to spend')).findByText('€120')).toBeDefined();
  const due = await section('Coming up');
  expect(await due.findByText('€42.99')).toBeDefined();
  expect(due.getByText('2 bills in 7 days')).toBeDefined();
});

test('left to spend counts the overall budget, and says when it is over', async () => {
  api({
    'GET /api/finance/budgets': () =>
      budgetsOut([], { overall: overallBudget({ spent: '2100.00', remaining: '-100.00' }) }),
  });

  renderAt('/');

  const left = await section('Left to spend');
  expect((await left.findAllByText('€100 over')).length).toBeGreaterThan(0);
});

test('without budgets, offers to set one', async () => {
  api({ 'GET /api/finance/budgets': () => budgetsOut([]) });

  renderAt('/');

  expect(
    await (await section('Left to spend')).findByRole('link', { name: 'Set a budget' }),
  ).toBeDefined();
});

test('with no account yet, says how to link one', async () => {
  api({
    'GET /api/finance/accounts': () => [],
    'GET /api/finance/connections': () => [],
  });

  renderAt('/');

  expect((await screen.findByRole('link', { name: 'Set up' })).getAttribute('href')).toBe('/setup');
  expect(screen.queryByRole('region', { name: 'Accounts' })).toBeNull();
});

test('lists the overall budget first, then each budget with what is left or over', async () => {
  api({
    'GET /api/finance/budgets': () => ({
      ...budgets,
      overall: overallBudget({ spent: '550.00', remaining: '1450.00' }),
    }),
  });

  renderAt('/');

  const list = await section('Left to spend');
  const rows = await list.findAllByRole('link', { name: /left|over/ });
  expect(rows.map((row) => row.textContent)).toEqual([
    'All spending€1,450 left',
    'Food€100 left',
    'Transport€30 left',
    'Fun€10 over',
  ]);
  expect(rows[1]?.getAttribute('href')).toBe('/finance/spending/category/c-food');
  expect(list.getByRole('progressbar', { name: 'Fun spent' }).getAttribute('aria-valuetext')).toBe(
    '€60.00 of €50.00, over budget',
  );
});

test('lists the expense payments coming up', async () => {
  api();

  renderAt('/');

  const list = await section('Coming up');
  await list.findByText('Netflix');
  expect(list.queryByText('Salary')).toBeNull();
  expect(list.getByText('−€12.99')).toBeDefined();
  expect(list.getAllByRole('listitem')).toHaveLength(4);
});

test('offers to confirm recurring payments when none is coming up', async () => {
  api({ 'GET /api/finance/recurring/upcoming': () => [] });

  renderAt('/');

  expect(
    await (await section('Coming up')).findByRole('link', { name: 'Confirm recurring payments' }),
  ).toBeDefined();
});

test('links what still needs a category, and the AI suggestions, to the review', async () => {
  const calls = api();

  renderAt('/');

  const review = await screen.findByRole('link', { name: '3 uncategorized · 1 suggested' });
  expect(review.getAttribute('href')).toBe('/finance/transactions?view=review');
  const uncategorized = calls.find((call) => call.search.get('uncategorized') === 'true');
  expect(uncategorized?.search.get('date_from')).toBe(monthStart(currentMonth()));
});

test('says over 200 when there are more than a page of them', async () => {
  api({
    'GET /api/finance/transactions': () => ({ items: [transaction('t1')], next_cursor: 'c2' }),
  });

  renderAt('/');

  expect(
    await screen.findByRole('link', { name: '200+ uncategorized · 200+ suggested' }),
  ).toBeDefined();
});

test('charts what was spent each day', async () => {
  api();

  renderAt('/');

  const spent = await section('Spent this month');
  expect(await spent.findByText(/3 Sept?: €60\.00/)).toBeDefined();
  expect(spent.getByRole('link', { name: 'Spending' }).getAttribute('href')).toBe(
    '/finance/spending?account=a1',
  );
});

test('says so when the API is unreachable', async () => {
  vi.stubGlobal(
    'fetch',
    vi.fn(async () => {
      throw new TypeError('Failed to fetch');
    }),
  );

  renderAt('/');

  await waitFor(() =>
    expect(screen.getAllByText("Can't reach the hub's API.").length).toBeGreaterThan(2),
  );
});

test('one section failing leaves the others alone', async () => {
  api({
    'GET /api/finance/insights/spending/month': () =>
      Response.json({ detail: 'Spending is broken.' }, { status: 500 }),
  });

  renderAt('/');

  expect(await (await section('Spent this month')).findByText('Spending is broken.')).toBeDefined();
  expect(await (await section('Left to spend')).findByText('Food')).toBeDefined();
});
