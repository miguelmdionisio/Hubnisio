import { cleanup, fireEvent, screen, waitFor, within } from '@testing-library/react';
import { afterEach, expect, test, vi } from 'vitest';
import { account, categories, transaction } from '@/test/fixtures';
import { type ApiCall, mockApi, renderAt, touch } from '@/test/render';

/** The table's own request for a page, not the review queue's (which asks for 200 at a time). */
const tablePage = (call: ApiCall) =>
  call.path === '/api/finance/transactions' && call.search.get('limit') === '50';

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

const continente = transaction('t1', {
  counterparty_name: 'CONTINENTE',
  counterparty: { id: 'm1', name: 'Continente', source: 'bank' },
  description: 'COMPRA 4450 CONTINENTE',
});
const transfer = transaction('t2', {
  amount: '-200.0000',
  kind: 'transfer',
  kind_source: 'auto',
  description: 'TRF REVOLUT',
  transfer: {
    id: 'x1',
    other_transaction_id: 't9',
    other_account_id: 'a2',
    other_account_name: 'Revolut ••9659',
    source: 'auto',
  },
});
const salary = transaction('t3', {
  amount: '2100.0000',
  kind: 'income',
  description: 'SALARIO',
  category: { id: 'c-salary', name: 'Salary', group_name: 'Income', source: 'rule' },
});

function api(overrides: Record<string, (request: Request) => unknown> = {}) {
  return mockApi({
    'GET /api/finance/accounts': () => [account],
    'GET /api/finance/categories': () => categories,
    'GET /api/finance/transactions': () => ({
      items: [continente, transfer, salary],
      next_cursor: null,
    }),
    ...overrides,
  });
}

test('shows each transaction’s category, merchant and transfers', async () => {
  api();

  renderAt('/finance/transactions');

  expect(await screen.findByText('Continente')).toBeDefined(); // the merchant, not the raw name
  expect(screen.getByText('Uncategorized')).toBeDefined();
  expect(screen.getByText('To Revolut ••9659')).toBeDefined();
  expect(screen.getByText('Salary').getAttribute('title')).toBe('set by a rule');
});

test('one click in the sheet sets a category, then offers it for the whole merchant', async () => {
  const calls = api({
    'PATCH /api/finance/transactions/t1': () => ({
      transaction: {
        ...continente,
        category: { id: 'c-groceries', name: 'Groceries', group_name: 'Food', source: 'manual' },
      },
      offer: {
        counterparty_id: 'm1',
        counterparty_name: 'Continente',
        category_id: 'c-groceries',
        other_transactions: 4,
      },
    }),
    'PATCH /api/finance/counterparties/m1': () => ({
      id: 'm1',
      name: 'Continente',
      default_category_id: 'c-groceries',
      transactions: 5,
      aliases: ['continente'],
    }),
  });

  renderAt('/finance/transactions');
  fireEvent.click(await screen.findByRole('button', { name: /Continente/ }));
  const panel = within(await screen.findByRole('dialog'));
  expect(panel.queryByText('Old stuff')).toBeNull(); // archived
  fireEvent.click(panel.getByRole('button', { name: 'Groceries' }));

  await waitFor(() =>
    expect(calls.find((call) => call.method === 'PATCH')?.body).toEqual({
      category_id: 'c-groceries',
    }),
  );
  expect(await screen.findByText(/everything from Continente/)).toBeDefined();
  fireEvent.click(screen.getByRole('button', { name: 'Apply to all' }));
  await waitFor(() =>
    expect(calls.find((call) => call.path.endsWith('/counterparties/m1'))?.body).toEqual({
      default_category_id: 'c-groceries',
    }),
  );
});

test('the details panel saves a note', async () => {
  const calls = api({
    'PATCH /api/finance/transactions/t1': () => ({
      transaction: { ...continente, note: 'Jantar' },
      offer: null,
    }),
  });

  renderAt('/finance/transactions');
  fireEvent.click(await screen.findByRole('button', { name: /Continente/ }));
  const panel = await screen.findByRole('dialog');
  expect(within(panel).getByText('COMPRA 4450 CONTINENTE')).toBeDefined(); // bank data
  fireEvent.change(within(panel).getByLabelText('Note'), { target: { value: ' Jantar ' } });
  fireEvent.click(within(panel).getByRole('button', { name: 'Save note' }));

  await waitFor(() =>
    expect(calls.find((call) => call.method === 'PATCH')?.body).toEqual({ note: 'Jantar' }),
  );
});

test('kind and category filters come from the URL', async () => {
  const calls = api();

  renderAt('/finance/transactions?kind=expense&category=uncategorized');

  await screen.findByText('Continente');
  const query = calls.find(tablePage)?.search;
  expect(query?.get('kind')).toBe('expense');
  expect(query?.get('uncategorized')).toBe('true');
  expect(query?.get('category_id')).toBeNull();
});

test('the sheet shows who set the category, approves a suggestion, and links the merchant', async () => {
  const suggested = transaction('t4', {
    counterparty_name: 'PINGO',
    counterparty: { id: 'm2', name: 'Pingo Doce', source: 'bank' },
    category: { id: 'c-groceries', name: 'Groceries', group_name: 'Food', source: 'ai' },
  });
  const calls = api({
    'GET /api/finance/transactions': () => ({ items: [suggested], next_cursor: null }),
    'POST /api/finance/transactions/approve-suggestions': () => ({ approved: 1 }),
  });

  renderAt('/finance/transactions');
  fireEvent.click(await screen.findByRole('button', { name: /Pingo Doce/ }));
  const panel = within(await screen.findByRole('dialog'));
  expect(panel.getByText('AI suggestion')).toBeDefined();
  expect(panel.getByRole('button', { name: 'Groceries' }).getAttribute('aria-pressed')).toBe(
    'true',
  );
  expect(panel.getByRole('link', { name: 'All from Pingo Doce' }).getAttribute('href')).toBe(
    '/finance/spending/merchant/m2',
  );

  fireEvent.click(panel.getByRole('button', { name: 'Approve' }));
  await waitFor(() =>
    expect(calls.find((call) => call.path.endsWith('/approve-suggestions'))?.body).toEqual({
      transaction_ids: ['t4'],
    }),
  );
});

test('on the phone the sheet drags down to close, and springs back from a short pull', async () => {
  api();

  renderAt('/finance/transactions');
  fireEvent.click(await screen.findByRole('button', { name: /Continente/ }));
  const panel = await screen.findByRole('dialog');
  const handle = panel.querySelector('[data-sheet-handle]');
  if (!handle) throw new Error('No handle');

  const drag = (to: number) => {
    touch(handle, 'touchstart', [{ x: 100, y: 100 }]);
    touch(handle, 'touchmove', [{ x: 100, y: 100 + to }]);
    touch(handle, 'touchend', [{ x: 100, y: 100 + to }]);
  };
  drag(20);
  expect(screen.getByRole('dialog')).toBeDefined();
  drag(200);
  await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull());
});

/** Swipe a row sideways, by `dx`. */
function swipe(row: HTMLElement, dx: number) {
  touch(row, 'touchstart', [{ x: 200, y: 300 }]);
  touch(row, 'touchmove', [{ x: 200 + dx / 2, y: 302 }]);
  touch(row, 'touchmove', [{ x: 200 + dx, y: 302 }]);
  touch(row, 'touchend', [{ x: 200 + dx, y: 302 }]);
}

test('swiping a transaction left goes straight to its category; one tap sets it', async () => {
  const calls = api({
    'PATCH /api/finance/transactions/t1': () => ({ transaction: continente, offer: null }),
  });
  renderAt('/finance/transactions');
  const row = await screen.findByRole('button', { name: /Continente/ });

  swipe(row, -20); // too short, however quick
  swipe(row, 150); // nothing to approve
  swipe(screen.getByRole('button', { name: /To Revolut/ }), -150); // a transfer has none
  expect(screen.queryByRole('dialog')).toBeNull();

  swipe(row, -150);
  const sheet = within(await screen.findByRole('dialog', { name: 'Continente' }));
  expect(sheet.queryByText('From the bank')).toBeNull(); // only the categories
  fireEvent.click(sheet.getByRole('button', { name: 'Groceries' }));

  await waitFor(() =>
    expect(calls.find((call) => call.method === 'PATCH')?.body).toEqual({
      category_id: 'c-groceries',
    }),
  );
  await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull());
  expect(calls.filter((call) => call.method !== 'GET')).toHaveLength(1);
});

test('swiping a transaction right approves its AI suggestion', async () => {
  const suggested = transaction('t1', {
    counterparty_name: 'Mercado',
    category: { id: 'c-groceries', name: 'Groceries', group_name: 'Food', source: 'ai' },
  });
  const calls = api({
    'GET /api/finance/transactions': () => ({ items: [suggested], next_cursor: null }),
    'POST /api/finance/transactions/approve-suggestions': () => ({ approved: 1 }),
  });
  renderAt('/finance/transactions');

  swipe(await screen.findByRole('button', { name: /Mercado/ }), 150);

  await waitFor(() =>
    expect(calls.filter((call) => call.method === 'POST').map((call) => call.body)).toEqual([
      { transaction_ids: ['t1'] },
    ]),
  );
});
