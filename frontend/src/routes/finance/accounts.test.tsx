import { cleanup, fireEvent, screen, waitFor, within } from '@testing-library/react';
import { afterEach, expect, test, vi } from 'vitest';
import type { AccountOut } from '@/api/types.gen';
import { categories, netWorth } from '@/test/fixtures';
import { mockApi, renderAt } from '@/test/render';

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

function account(id: string, overrides: Partial<AccountOut>): AccountOut {
  return {
    id,
    name: 'Conta à Ordem',
    institution_name: 'Banco BPI',
    iban_masked: 'PT50 •••• 0154',
    currency: 'EUR',
    cash_account_type: 'CACC',
    include_in_net_worth: true,
    hidden_at: null,
    is_pot: false,
    pot_category_id: null,
    is_investment: false,
    transaction_count: 0,
    shared_with: [],
    balance: {
      balance_type: 'ITAV',
      amount: '90.0000',
      currency: 'EUR',
      fetched_at: new Date().toISOString(),
    },
    ...overrides,
  };
}

const HIDDEN_AT = new Date().toISOString();

/** Opens an account's sheet from its row. */
async function openAccount(name: string) {
  const list = await screen.findByRole('region', { name: 'Banks' });
  fireEvent.click(within(list).getByText(name));
  return within(await screen.findByRole('dialog'));
}

test('shows balances and a total, and changes an account', async () => {
  const calls = mockApi({
    'GET /api/finance/accounts': () => [
      account('a1', {}),
      account('a2', {
        name: 'Conta do Rui',
        balance: { balance_type: 'CLBD', amount: '10.0000', currency: 'EUR', fetched_at: '' },
      }),
      account('a3', { name: 'Poupança', include_in_net_worth: false }),
    ],
    'PATCH /api/finance/accounts/a1': () => account('a1', { include_in_net_worth: false }),
  });

  renderAt('/finance/accounts');

  expect(await screen.findAllByText('Conta à Ordem')).toHaveLength(1);
  expect(screen.getByText(/^€100\.00$/)).toBeDefined(); // a1 + a2; a3 is left out of net worth
  expect(screen.queryByRole('button', { name: /Hidden accounts/ })).toBeNull();

  expect(screen.getAllByText('Not in totals')).toHaveLength(1);
  const sheet = await openAccount('Conta à Ordem');
  fireEvent.click(sheet.getByRole('switch', { name: 'Count Conta à Ordem in net worth' }));
  await waitFor(() =>
    expect(calls.find((call) => call.method === 'PATCH')?.body).toEqual({
      include_in_net_worth: false,
    }),
  );
});

test('hiding an account moves it to the collapsed hidden section, and unhiding brings it back', async () => {
  let hidden = false;
  const calls = mockApi({
    'GET /api/finance/accounts': () => [
      account('a1', {}),
      account('a3', { name: 'Poupança', hidden_at: hidden ? HIDDEN_AT : null }),
    ],
    'PATCH /api/finance/accounts/a3': async (request) => {
      hidden = (await request.json()).hidden;
      return account('a3', { name: 'Poupança', hidden_at: hidden ? HIDDEN_AT : null });
    },
  });

  renderAt('/finance/accounts');

  fireEvent.click((await openAccount('Poupança')).getByRole('button', { name: 'Hide' }));
  expect(await screen.findByText(/Its past transactions still count/)).toBeDefined();
  fireEvent.click(screen.getByRole('button', { name: 'Hide account' }));
  await waitFor(() =>
    expect(calls.find((call) => call.method === 'PATCH')?.body).toEqual({ hidden: true }),
  );
  expect(
    calls.find((call) => call.path === '/api/finance/accounts')?.search.get('include_hidden'),
  ).toBe('true');

  const section = await screen.findByRole('button', { name: 'Hidden accounts (1)' });
  expect(screen.queryByText('Poupança')).toBeNull(); // collapsed
  fireEvent.click(section);
  fireEvent.click(await screen.findByRole('button', { name: 'Unhide Poupança' }));
  await waitFor(() =>
    expect(calls.filter((call) => call.method === 'PATCH').at(-1)?.body).toEqual({
      hidden: false,
    }),
  );
  await waitFor(() => expect(screen.queryByRole('button', { name: /Hidden accounts/ })).toBeNull());
  expect(screen.getByText('Poupança')).toBeDefined();
});

test('deleting an account with transactions states what goes and asks for its name', async () => {
  let deleted = false;
  const calls = mockApi({
    'GET /api/finance/accounts': () => [
      account('a1', {}),
      ...(deleted
        ? []
        : [account('a3', { name: 'Poupança', hidden_at: HIDDEN_AT, transaction_count: 3 })]),
    ],
    'DELETE /api/finance/accounts/a3': (request) => {
      if (new URL(request.url).searchParams.get('confirm') !== 'true') {
        return Response.json(
          { detail: 'This account has transactions.', transaction_count: 3, transfer_count: 2 },
          { status: 409 },
        );
      }
      deleted = true;
      return new Response(null, { status: 204 });
    },
  });

  renderAt('/finance/accounts');

  fireEvent.click(await screen.findByRole('button', { name: 'Hidden accounts (1)' }));
  fireEvent.click(await screen.findByRole('button', { name: 'Delete Poupança' }));
  expect(await screen.findByText(/Its 3 transactions go with it/)).toBeDefined();
  expect(await screen.findByText(/2 transfers with your other accounts stay marked/)).toBeDefined();
  expect(screen.getByText(/linking the bank again brings it back/)).toBeDefined();

  const confirm = screen.getByRole('button', { name: 'Delete account' });
  expect(confirm).toHaveProperty('disabled', true);
  fireEvent.change(screen.getByLabelText(/to confirm/), { target: { value: 'Poupanç' } });
  expect(confirm).toHaveProperty('disabled', true);
  fireEvent.change(screen.getByLabelText(/to confirm/), { target: { value: 'Poupança' } });
  expect(confirm).toHaveProperty('disabled', false);
  fireEvent.click(confirm);

  await waitFor(() => expect(deleted).toBe(true));
  expect(await screen.findByText('Deleted Poupança.')).toBeDefined();
  await waitFor(() => expect(screen.queryByRole('button', { name: /Hidden accounts/ })).toBeNull());
  const deletes = calls.filter((call) => call.method === 'DELETE');
  expect(deletes.filter((call) => call.search.get('confirm') === 'true')).toHaveLength(1);
});

test('an account without transactions deletes without typing its name', async () => {
  const calls = mockApi({
    'GET /api/finance/accounts': () => [
      account('a3', { name: 'MAD', hidden_at: HIDDEN_AT, transaction_count: 0 }),
    ],
    'DELETE /api/finance/accounts/a3': () => new Response(null, { status: 204 }),
  });

  renderAt('/finance/accounts');

  fireEvent.click(await screen.findByRole('button', { name: 'Hidden accounts (1)' }));
  fireEvent.click(await screen.findByRole('button', { name: 'Delete MAD' }));
  expect(await screen.findByText('It has no transactions.')).toBeDefined();
  expect(screen.queryByLabelText(/to confirm/)).toBeNull();
  fireEvent.click(screen.getByRole('button', { name: 'Delete account' }));

  await waitFor(() =>
    expect(
      calls.filter((call) => call.method === 'DELETE').map((call) => call.search.get('confirm')),
    ).toEqual(['true']),
  );
});

test('an empty list points to linking a bank', async () => {
  mockApi({ 'GET /api/finance/accounts': () => [] });

  renderAt('/finance/accounts');

  expect(await screen.findByText('No accounts yet')).toBeDefined();
});

test('a shared pot shows its balance with a badge, and takes a category for contributions', async () => {
  const calls = mockApi({
    'GET /api/finance/accounts': () => [
      account('a1', {}),
      account('a2', { name: 'Conta conjunta', is_pot: true }),
    ],
    'GET /api/finance/categories': () => [
      ...categories,
      { ...categories[0], id: 'g-income', name: 'Income', kind: 'income', children: [] },
    ],
    'PATCH /api/finance/accounts/a1': () => account('a1', { is_pot: true }),
    'PATCH /api/finance/accounts/a2': () =>
      account('a2', { name: 'Conta conjunta', is_pot: true, pot_category_id: 'c-groceries' }),
  });

  renderAt('/finance/accounts');

  expect(await screen.findAllByText('Not in totals')).toHaveLength(1);
  expect(screen.getAllByText(/^€90\.00$/)).toHaveLength(3); // both balances, and the total without the pot's
  await openAccount('Conta conjunta');
  const potSwitch = screen.getByRole('switch', { name: 'Conta conjunta is a shared pot' });
  expect(potSwitch.getAttribute('aria-checked')).toBe('true');

  fireEvent.click(screen.getByRole('button', { name: 'Uncategorized' }));
  const list = await screen.findByRole('listbox');
  expect(within(list).queryByText('Income (general)')).toBeNull(); // contributions are spending
  fireEvent.click(within(list).getByText('Groceries'));
  await waitFor(() =>
    expect(calls.find((call) => call.path.endsWith('/a2'))?.body).toEqual({
      pot_category_id: 'c-groceries',
    }),
  );

  fireEvent.click(screen.getByRole('button', { name: 'Close' }));
  await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull());
  await openAccount('Conta à Ordem');
  fireEvent.click(screen.getByRole('switch', { name: 'Conta à Ordem is a shared pot' }));
  await waitFor(() =>
    expect(calls.find((call) => call.path.endsWith('/a1'))?.body).toEqual({ is_pot: true }),
  );
});

test('an investment account shows its value, outside the total until counted', async () => {
  mockApi({
    'GET /api/finance/accounts': () => [
      account('a1', {}),
      account('a9', {
        name: 'Trading 212 EUR',
        institution_name: 'Trading 212',
        iban_masked: null,
        cash_account_type: null,
        is_investment: true,
        include_in_net_worth: false,
        balance: {
          balance_type: 'TVAL',
          amount: '1234.5600',
          currency: 'EUR',
          fetched_at: new Date().toISOString(),
        },
      }),
    ],
  });

  renderAt('/finance/accounts');

  const investments = within(await screen.findByRole('region', { name: 'Investments' }));
  expect(investments.getByText('€1,234.56')).toBeDefined();
  expect(investments.getByText('Not in totals')).toBeDefined();
  const banks = within(screen.getByRole('region', { name: 'Banks' }));
  expect(banks.getAllByText('€90.00')).toHaveLength(2); // the account, and the group's total
  fireEvent.click(investments.getByText('Trading 212 EUR'));
  expect(await screen.findByText('Balance, value')).toBeDefined();
});

test('shows net worth with its change over 30 days, above the accounts', async () => {
  mockApi({
    'GET /api/finance/accounts': () => [],
    'GET /api/finance/categories': () => categories,
    'GET /api/finance/insights/net-worth': () =>
      netWorth(
        [
          ['2026-09-01', '10000.00'],
          ['2026-09-22', '10100.00'],
          ['2026-10-22', '10220.00'],
        ],
        { unpriced: 3 },
      ),
  });

  renderAt('/finance/accounts');

  const section = within(await screen.findByRole('region', { name: 'Net worth' }));
  expect(await section.findByText('€10,220.00')).toBeDefined();
  expect(section.getByText('+€120.00')).toBeDefined();
  expect(section.getByText('in 30 days')).toBeDefined();
  expect(section.getByText('3 without a price')).toBeDefined();
});

const ASK = { id: 'j1', step: 'confirm', account_id: 'a1', account_name: 'Conta', person: 'Rui' };

test("somebody else's link of an account is confirmed or kept separate", async () => {
  let requests: unknown[] = [ASK];
  const calls = mockApi({
    'GET /api/finance/accounts': () => [account('a1', { name: 'Conta' })],
    'GET /api/finance/joint-requests': () => requests,
    'POST /api/finance/joint-requests/j1/agree': () => {
      requests = [];
      return new Response(null, { status: 204 });
    },
    'POST /api/finance/joint-requests/j1/decline': () => {
      requests = [];
      return new Response(null, { status: 204 });
    },
  });
  renderAt('/finance/accounts');

  expect(await screen.findByRole('heading', { name: 'Rui linked Conta too' })).toBeDefined();
  fireEvent.click(screen.getByRole('button', { name: 'Keep separate' }));
  // Taken back from the toast, once the card is gone.
  fireEvent.click(await screen.findByRole('button', { name: 'Share it after all' }));
  await waitFor(() => expect(calls.some((call) => call.path.endsWith('/j1/agree'))).toBe(true));
  expect(screen.queryByRole('heading', { name: 'Rui linked Conta too' })).toBeNull();
});

test('the newcomer waits, then joins and picks how it counts', async () => {
  let step = 'waiting';
  const calls = mockApi({
    'GET /api/finance/accounts': () => [account('a1', { name: 'Conta' })],
    'GET /api/finance/joint-requests': () => [
      { ...ASK, step, person: step === 'waiting' ? null : 'Ana' },
    ],
    'POST /api/finance/joint-requests/j1/join': () => account('a9', {}),
  });
  const first = renderAt('/finance/accounts');
  expect(await screen.findByText(/waiting for its other owner to confirm/)).toBeDefined();
  expect(screen.queryByRole('button', { name: 'Keep separate' })).toBeNull();
  first.unmount();

  step = 'join';
  renderAt('/finance/accounts');
  await screen.findByRole('heading', { name: 'Share Conta with Ana?' });
  expect(screen.getByRole('button', { name: 'What I put in' }).ariaPressed).toBe('true');
  fireEvent.click(screen.getByRole('button', { name: 'In full' }));
  fireEvent.click(screen.getByRole('button', { name: 'Share it' }));
  await waitFor(() =>
    expect(calls.find((call) => call.method === 'POST')?.body).toEqual({
      is_pot: false,
      pot_category_id: null,
    }),
  );
});

test('a joint account names its other owner, and is left rather than deleted', async () => {
  const calls = mockApi({
    'GET /api/finance/accounts': () => [
      account('a1', { name: 'Conta', shared_with: ['Rui'] }),
      account('a2', { name: 'Antiga', shared_with: ['Rui'], hidden_at: HIDDEN_AT }),
    ],
    'PATCH /api/finance/accounts/a1': () => account('a1', { is_pot: true }),
    'DELETE /api/finance/accounts/a2': () => new Response(null, { status: 204 }),
  });
  renderAt('/finance/accounts');

  expect(await screen.findByText('Banco BPI · with Rui')).toBeDefined();
  await openAccount('Conta');
  expect(screen.queryByRole('switch', { name: /shared pot/ })).toBeNull();
  fireEvent.click(screen.getByRole('button', { name: 'What I put in' }));
  await waitFor(() =>
    expect(calls.find((call) => call.method === 'PATCH')?.body).toEqual({ is_pot: true }),
  );

  fireEvent.click(screen.getByRole('button', { name: 'Close' }));
  fireEvent.click(await screen.findByRole('button', { name: /Hidden accounts/ }));
  fireEvent.click(screen.getByRole('button', { name: 'Leave Antiga' }));
  const dialog = await screen.findByRole('dialog', { name: 'Leave Antiga?' });
  expect(within(dialog).getByText(/It stays with Rui/)).toBeDefined();
  fireEvent.click(within(dialog).getByRole('button', { name: 'Leave account' }));
  await waitFor(() => expect(calls.some((call) => call.method === 'DELETE')).toBe(true));
});

test("the order is the user's: the second account can become the main one", async () => {
  let order = ['a1', 'a2', 'a3'];
  const calls = mockApi({
    'GET /api/finance/accounts': () => order.map((id) => account(id, { name: `Conta ${id}` })),
    'PUT /api/finance/accounts/order': async (request) => {
      order = (await request.json()).account_ids;
      return new Response(null, { status: 204 });
    },
  });

  renderAt('/finance/accounts');

  const main = await openAccount('Conta a1');
  expect(main.queryByRole('button', { name: /Make main|Move up/ })).toBeNull();
  fireEvent.click(main.getByRole('button', { name: 'Close' }));
  await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull());
  const second = await openAccount('Conta a2');
  fireEvent.click(second.getByRole('button', { name: 'Make main' }));

  await waitFor(() => expect(second.queryByRole('button', { name: 'Make main' })).toBeNull());
  expect(calls.find((call) => call.method === 'PUT')?.body).toEqual({
    account_ids: ['a2', 'a1', 'a3'],
  });
});
