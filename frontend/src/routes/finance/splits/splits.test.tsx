import { cleanup, fireEvent, screen, waitFor, within } from '@testing-library/react';
import { afterEach, expect, test, vi } from 'vitest';
import type { SplitEntryOut, SplitPersonOut, TransactionOut } from '@/api/types.gen';
import { account, categories, spendingMonth, transaction } from '@/test/fixtures';
import { mockApi, renderAt } from '@/test/render';
import { type Draft, divide, toCents } from './divide';
import { summaryOf } from './summary';

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

const person = (id: string, name: string, extra: Partial<SplitPersonOut> = {}): SplitPersonOut => ({
  id,
  name,
  archived: false,
  balance: '0',
  entries: 0,
  unconverted: 0,
  ...extra,
});
const ana = person('ana', 'Ana', { balance: '33.33', entries: 1 });
const rui = person('rui', 'Rui', { balance: '-5.00', entries: 2 });
const overview = (...people: SplitPersonOut[]) => ({
  net: '28.33',
  owed_to_you: '33.33',
  you_owe: '5.00',
  people,
  groups: [],
});
const isDisabled = (button: HTMLElement) => (button as HTMLButtonElement).disabled;
const draft = (parts = 1, amount = ''): Draft => ({ personId: 'x', parts, amount });

test('the editor divides as the server does', () => {
  expect(divide(1000, 'equal', 1, [draft(), draft()])).toEqual({ own: 334, shares: [333, 333] });
  expect(divide(1000, 'parts', 2, [draft(1)])).toEqual({ own: 667, shares: [333] });
  expect(divide(1000, 'parts', 0, [draft(), draft(), draft()])).toEqual({
    own: 0,
    shares: [334, 333, 333],
  });
  expect(divide(1000, 'amounts', 1, [draft(1, '10,50')])).toEqual({ own: -50, shares: [1050] });
  expect([toCents('12,5'), toCents('0.29'), toCents('1.234'), toCents('x'), toCents('')]).toEqual([
    1250,
    29,
    null,
    null,
    null,
  ]);
});

function transactionsApi(item: TransactionOut, shared: string[] = []) {
  return {
    'GET /api/finance/accounts': () => [{ ...account, shared_with: shared }],
    'GET /api/finance/categories': () => categories,
    'GET /api/finance/transactions': () => ({ items: [item], next_cursor: null }),
    'GET /api/finance/splits': () => overview(ana, rui),
  };
}
const dinner = transaction('t1', { amount: '-100.0000', counterparty_name: 'TASCA' });

test('a payment is split from its sheet', async () => {
  const calls = mockApi({
    ...transactionsApi(dinner),
    'PUT /api/finance/transactions/t1/split': () => dinner,
  });
  renderAt('/finance/transactions');
  fireEvent.click(await screen.findByRole('button', { name: /TASCA/ }));
  fireEvent.click(await screen.findByRole('button', { name: 'Split' }));
  const save = screen.getByRole('button', { name: 'Save split' });
  expect(isDisabled(save)).toBe(true);
  fireEvent.click(await screen.findByRole('button', { name: 'Ana' }));
  fireEvent.click(screen.getByRole('button', { name: 'Rui' }));
  expect(screen.getByText('€33.34')).toBeTruthy();
  expect(screen.getAllByText('€33.33')).toHaveLength(2);

  // By amounts, the rest is the user's, and it can't go under zero.
  fireEvent.click(screen.getByRole('button', { name: 'Amounts' }));
  expect(isDisabled(save)).toBe(true);
  fireEvent.change(screen.getByLabelText("Ana's part"), { target: { value: '80' } });
  fireEvent.change(screen.getByLabelText("Rui's part"), { target: { value: '30' } });
  expect(screen.getByText('−€10.00')).toBeTruthy();
  expect(isDisabled(save)).toBe(true);
  fireEvent.change(screen.getByLabelText("Rui's part"), { target: { value: '12,50' } });
  expect(screen.getByText('€7.50')).toBeTruthy();
  fireEvent.click(save);
  await waitFor(() => expect(calls.some((call) => call.method === 'PUT')).toBe(true));
  expect(calls.find((call) => call.method === 'PUT')?.body).toEqual({
    method: 'amounts',
    own_parts: 1,
    always: false,
    shares: [
      { person_id: 'ana', parts: 1, amount: '80.00' },
      { person_id: 'rui', parts: 1, amount: '12.50' },
    ],
  });
});

test('a split payment shows whose it is, and your part in the list', async () => {
  const split = transaction('t1', {
    amount: '-100.0000',
    counterparty_name: 'TASCA',
    own_amount: '-60.0000',
    split: {
      id: 's1',
      method: 'amounts',
      own_parts: 1,
      refund_of: null,
      rule_id: null,
      shares: [{ person_id: 'ana', name: 'Ana', amount: '40.0000', parts: 1 }],
    },
  });
  mockApi(transactionsApi(split));
  renderAt('/finance/transactions');
  const row = await screen.findByRole('button', { name: /TASCA/ });
  expect(within(row).getByText('−€100.00')).toBeTruthy();
  expect(within(row).getByText('yours €60.00')).toBeTruthy();
  fireEvent.click(row);
  const parts = await screen.findByRole('region', { name: 'Split' });
  expect(within(parts).getByText('€40.00')).toBeTruthy();
  fireEvent.click(within(parts).getByRole('button', { name: 'Edit split' }));
  expect(((await screen.findByLabelText("Ana's part")) as HTMLInputElement).value).toBe('40.00');
  expect(screen.getByRole('button', { name: 'Remove split' })).toBeTruthy();
});

test("a joint account's payment can't be split", async () => {
  mockApi(transactionsApi(dinner, ['Rui']));
  renderAt('/finance/transactions');
  fireEvent.click(await screen.findByRole('button', { name: /TASCA/ }));
  await screen.findByRole('dialog');
  expect(screen.queryByRole('button', { name: 'Split' })).toBeNull();
});

test('Splits lists who owes what', async () => {
  mockApi({ 'GET /api/finance/splits': () => overview(rui, ana) });
  renderAt('/finance/splits');
  expect(await screen.findByText('Owed to you')).toBeTruthy();
  expect(screen.getByText('€28.33')).toBeTruthy();
  const people = within(screen.getByRole('region', { name: 'People' })).getAllByRole('link');
  expect(people.map((link) => link.textContent)).toEqual([
    'AAna€33.33Owes you',
    'RRui€5.00You owe',
  ]);
});

test('without splits there is one thing to do', async () => {
  mockApi({
    'GET /api/finance/splits': () => ({
      net: '0',
      owed_to_you: '0',
      you_owe: '0',
      people: [],
      groups: [],
    }),
  });
  renderAt('/finance/splits');
  const link = await screen.findByRole('link', { name: 'Split a payment' });
  expect(link.getAttribute('href')).toContain('/finance/transactions');
  expect(screen.queryByText('Settled up')).toBeNull();
});

const history = {
  person: ana,
  entries: [
    {
      on: '2026-10-14',
      amount: '33.33',
      title: 'TASCA',
      split_id: 's1',
      transaction_id: null,
      total: '100.0000',
      currency: 'EUR',
      settlement_id: null,
      method: null,
      refund: false,
      paid_by_them: false,
      category_id: null,
    },
    {
      on: '2026-10-10',
      amount: '-20.00',
      title: null,
      split_id: null,
      transaction_id: null,
      total: null,
      currency: null,
      settlement_id: 'c1',
      method: 'cash',
      refund: false,
      paid_by_them: false,
      category_id: null,
    },
  ],
};

test('a person settles in cash, and it can be undone', async () => {
  const calls = mockApi({
    'GET /api/finance/splits/people/ana': () => history,
    'GET /api/finance/categories': () => categories,
    'POST /api/finance/splits/people/ana/settlements': () => ana,
    'DELETE /api/finance/splits/settlements/c1': () => new Response(null, { status: 204 }),
  });
  renderAt('/finance/splits/ana');
  expect(await screen.findByText('of €100.00 · payment missing')).toBeTruthy();
  const actions = screen.getAllByRole('button', { name: 'Paid in cash' });
  fireEvent.click(actions[0] as HTMLElement);
  expect(((await screen.findByLabelText('Amount in euros')) as HTMLInputElement).value).toBe(
    '33.33',
  );
  fireEvent.change(screen.getByLabelText('Amount in euros'), { target: { value: '13' } });
  fireEvent.change(screen.getByLabelText('Day'), { target: { value: '2026-10-20' } });
  fireEvent.click(screen.getByRole('button', { name: 'Save' }));
  await waitFor(() => expect(calls.some((call) => call.method === 'POST')).toBe(true));
  expect(calls.find((call) => call.method === 'POST')?.body).toEqual({
    method: 'cash',
    amount: '13.00',
    on: '2026-10-20',
    category_id: null,
  });

  fireEvent.click(await screen.findByRole('button', { name: /−€20.00/ }));
  fireEvent.click(await screen.findByRole('button', { name: 'Undo' }));
  await waitFor(() => expect(calls.some((call) => call.method === 'DELETE')).toBe(true));
});

test('a write-off needs a category and no more than the debt', async () => {
  mockApi({
    'GET /api/finance/splits/people/ana': () => history,
    'GET /api/finance/categories': () => categories,
  });
  renderAt('/finance/splits/ana');
  fireEvent.click(await screen.findByText('Write off'));
  const amount = await screen.findByLabelText('Amount in euros');
  const save = amount.closest('form')?.querySelector('[type=submit]') as HTMLElement;
  expect(isDisabled(save)).toBe(true);
  fireEvent.click(screen.getByText('Pick a category'));
  fireEvent.click(await screen.findByRole('option', { name: 'Groceries' }));
  await waitFor(() => expect(isDisabled(save)).toBe(false));
  fireEvent.change(amount, { target: { value: '34' } });
  expect(isDisabled(save)).toBe(true);
});

const fromAna = transaction('t2', {
  amount: '50.0000',
  counterparty_name: 'ANA SILVA',
  kind: 'income',
});

test('money in settles what they owe, and the rest stays income', async () => {
  const calls = mockApi({
    ...transactionsApi(fromAna),
    'GET /api/finance/transactions/t2/refundable': () => [],
    'POST /api/finance/transactions/t2/settlements': () => fromAna,
  });
  renderAt('/finance/transactions');
  fireEvent.click(await screen.findByRole('button', { name: /ANA SILVA/ }));
  fireEvent.click(await screen.findByRole('button', { name: 'Money back' }));
  expect(screen.queryByRole('button', { name: 'Split' })).toBeNull();
  fireEvent.click(await screen.findByRole('button', { name: 'Ana' }));
  const amount = screen.getByLabelText('Amount') as HTMLInputElement;
  expect(amount.value).toBe('33.33');
  const save = screen.getByRole('button', { name: 'Save' });
  fireEvent.change(amount, { target: { value: '50.01' } });
  expect(isDisabled(save)).toBe(true);
  // Rui is owed, so money from Rui starts at all of it.
  fireEvent.click(screen.getByRole('button', { name: 'Rui' }));
  expect(amount.value).toBe('50.00');
  fireEvent.change(amount, { target: { value: '20' } });
  fireEvent.click(save);
  await waitFor(() => expect(calls.some((call) => call.method === 'POST')).toBe(true));
  expect(calls.find((call) => call.method === 'POST')?.body).toEqual({
    person_id: 'rui',
    amount: '20.00',
  });
});

test('money in can be a refund of a split payment', async () => {
  const calls = mockApi({
    ...transactionsApi(fromAna),
    'GET /api/finance/transactions/t2/refundable': () => [
      {
        split_id: 's1',
        title: 'TASCA',
        on: '2026-10-01',
        total: '100.0000',
        currency: 'EUR',
        left: '100.0000',
      },
    ],
    'PUT /api/finance/transactions/t2/refund': () => fromAna,
  });
  renderAt('/finance/transactions');
  fireEvent.click(await screen.findByRole('button', { name: /ANA SILVA/ }));
  fireEvent.click(await screen.findByRole('button', { name: 'Money back' }));
  fireEvent.click(await screen.findByRole('button', { name: /TASCA/ }));
  await waitFor(() => expect(calls.some((call) => call.method === 'PUT')).toBe(true));
  expect(calls.find((call) => call.method === 'PUT')?.body).toEqual({ split_id: 's1' });
});

test('a payment that settled shows with whom, and can be undone', async () => {
  const settled = transaction('t2', {
    amount: '50.0000',
    counterparty_name: 'ANA SILVA',
    kind: 'transfer',
    own_amount: '0',
    settles: [{ id: 'c1', person_id: 'ana', name: 'Ana', amount: '50.0000' }],
  });
  const calls = mockApi({
    ...transactionsApi(settled),
    'DELETE /api/finance/splits/settlements/c1': () => new Response(null, { status: 204 }),
  });
  renderAt('/finance/transactions');
  const row = await screen.findByRole('button', { name: /ANA SILVA/ });
  expect(within(row).getByText('Money back from Ana')).toBeTruthy();
  fireEvent.click(row);
  const back = await screen.findByRole('region', { name: 'Money back from' });
  expect(within(back).queryByText('Left over')).toBeNull();
  // Neither income nor spending: nothing to categorize.
  expect(screen.queryByRole('region', { name: 'Category' })).toBeNull();
  fireEvent.click(within(back).getByRole('button', { name: 'Undo Ana' }));
  await waitFor(() => expect(calls.some((call) => call.method === 'DELETE')).toBe(true));
});

test('a suggestion is confirmed or refused, one at a time', async () => {
  let left = [
    { transaction: fromAna, person_id: 'ana', name: 'Ana' },
    { transaction: { ...fromAna, id: 't3' }, person_id: 'ana', name: 'Ana' },
  ];
  const calls = mockApi({
    'GET /api/finance/splits': () => overview(ana, rui),
    'GET /api/finance/splits/suggestions': () => left,
    'POST /api/finance/splits/dismissals': () => {
      left = left.slice(1);
      return new Response(null, { status: 204 });
    },
    'POST /api/finance/transactions/t3/settlements': () => {
      left = [];
      return fromAna;
    },
  });
  renderAt('/finance/splits');
  expect(await screen.findByText('Ana paid back €50.00?')).toBeTruthy();
  expect(screen.getByText(/1 of 2/)).toBeTruthy();
  fireEvent.click(screen.getByRole('button', { name: 'Not Ana' }));
  await waitFor(() => expect(screen.queryByText(/1 of 2/)).toBeNull());
  await waitFor(() =>
    expect(isDisabled(screen.getByRole('button', { name: 'Yes, from Ana' }))).toBe(false),
  );
  fireEvent.click(screen.getByRole('button', { name: 'Yes, from Ana' }));
  await waitFor(() => expect(screen.queryByRole('region', { name: 'Suggested' })).toBeNull());
  expect(calls.filter((call) => call.method === 'POST').map((call) => call.body)).toEqual([
    { transaction_id: 't2', person_id: 'ana' },
    { person_id: 'ana', amount: '33.33' },
  ]);
});

test("a person's payment is found and linked", async () => {
  const calls = mockApi({
    'GET /api/finance/splits/people/ana': () => history,
    'GET /api/finance/splits/people/ana/payments': () => [fromAna],
    'GET /api/finance/categories': () => categories,
    'POST /api/finance/transactions/t2/settlements': () => fromAna,
  });
  const { queryClient } = renderAt('/finance/splits/ana');
  fireEvent.click(await screen.findByRole('button', { name: 'Find payment' }));
  fireEvent.click(await screen.findByRole('button', { name: /ANA SILVA/ }));
  await waitFor(() => expect(calls.some((call) => call.method === 'POST')).toBe(true));
  expect(calls.find((call) => call.method === 'POST')?.body).toEqual({
    person_id: 'ana',
    amount: '33.33',
  });
  // Linked, the sheet closes and the page asks again; nothing is left running after the test.
  await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull());
  await waitFor(() => expect(queryClient.isFetching()).toBe(0));
});

const house = {
  id: 'g1',
  name: 'House',
  own_parts: 2,
  members: [{ person_id: 'ana', name: 'Ana', parts: 1 }],
};

test('a group fills in the split', async () => {
  const calls = mockApi({
    ...transactionsApi(dinner),
    'GET /api/finance/splits': () => ({ ...overview(ana, rui), groups: [house] }),
    'PUT /api/finance/transactions/t1/split': () => dinner,
  });
  renderAt('/finance/transactions');
  fireEvent.click(await screen.findByRole('button', { name: /TASCA/ }));
  fireEvent.click(await screen.findByRole('button', { name: 'Split' }));
  fireEvent.click(await screen.findByRole('button', { name: 'House' }));
  expect(screen.getByText('€66.67')).toBeTruthy();
  expect(screen.getByText('€33.33')).toBeTruthy();
  fireEvent.click(screen.getByRole('button', { name: 'Save split' }));
  await waitFor(() => expect(calls.some((call) => call.method === 'PUT')).toBe(true));
  expect(calls.find((call) => call.method === 'PUT')?.body).toEqual({
    method: 'parts',
    own_parts: 2,
    always: false,
    shares: [{ person_id: 'ana', parts: 1, amount: null }],
  });
});

test('a group is saved with its parts', async () => {
  const calls = mockApi({
    'GET /api/finance/splits': () => ({ ...overview(ana, rui), groups: [house] }),
    'POST /api/finance/splits/groups': () => house,
  });
  renderAt('/finance/splits');
  expect(await screen.findByText('You 2, Ana 1')).toBeTruthy();
  fireEvent.click(screen.getByRole('button', { name: 'New group' }));
  const sheet = within(await screen.findByRole('dialog'));
  fireEvent.click(await sheet.findByRole('button', { name: 'Rui' }));
  fireEvent.click(sheet.getByRole('button', { name: 'One part more for Rui' }));
  fireEvent.change(sheet.getByLabelText('Group name'), { target: { value: 'Trip' } });
  fireEvent.click(sheet.getByRole('button', { name: 'Save' }));
  await waitFor(() => expect(calls.some((call) => call.method === 'POST')).toBe(true));
  expect(calls.find((call) => call.method === 'POST')?.body).toEqual({
    name: 'Trip',
    own_parts: 1,
    members: [{ person_id: 'rui', parts: 2 }],
  });
});

test('what somebody else paid is entered with a category', async () => {
  const calls = mockApi({
    'GET /api/finance/splits': () => overview(ana, rui),
    'GET /api/finance/categories': () => categories,
    'POST /api/finance/splits/paid-by-others': () => rui,
  });
  renderAt('/finance/splits');
  fireEvent.click(await screen.findByRole('button', { name: 'Somebody else paid' }));
  const sheet = within(await screen.findByRole('dialog'));
  fireEvent.click(await sheet.findByRole('button', { name: 'Rui' }));
  fireEvent.change(sheet.getByLabelText('What for'), { target: { value: 'Taxi' } });
  fireEvent.change(sheet.getByLabelText('Your part in euros'), { target: { value: '8,50' } });
  fireEvent.change(sheet.getByLabelText('Day'), { target: { value: '2026-10-08' } });
  const save = sheet.getByRole('button', { name: 'Save' });
  expect(isDisabled(save)).toBe(true);
  fireEvent.click(sheet.getByText('Pick a category'));
  fireEvent.click(await screen.findByRole('option', { name: 'Groceries' }));
  await waitFor(() => expect(isDisabled(save)).toBe(false));
  fireEvent.click(save);
  await waitFor(() => expect(calls.some((call) => call.method === 'POST')).toBe(true));
  expect(calls.find((call) => call.method === 'POST')?.body).toMatchObject({
    person_id: 'rui',
    title: 'Taxi',
    on: '2026-10-08',
    amount: '8.50',
  });
});

test('the summary has what a debt is made of since the two were even', () => {
  const entry = (on: string, amount: string, title: string | null = null): SplitEntryOut => ({
    on,
    amount,
    title,
    split_id: null,
    transaction_id: null,
    refund: false,
    paid_by_them: false,
    total: null,
    currency: null,
    settlement_id: null,
    method: null,
    category_id: null,
  });
  const entries = [
    entry('2026-10-14', '33.33', 'TASCA'),
    entry('2026-10-10', '-10.00'),
    entry('2026-10-09', '30.00', 'Concert'),
    entry('2026-10-02', '-5.00'),
    entry('2026-10-01', '5.00', 'Old'),
  ];
  expect(summaryOf({ ...ana, balance: '53.33' }, entries)).toBe(
    'Ana, you owe me €53.33:\n9 Oct 2026  Concert  €30.00\n10 Oct 2026  Paid back  −€10.00\n14 Oct 2026  TASCA  €33.33',
  );
  expect(summaryOf({ ...ana, balance: '-8.50' }, [entry('2026-10-08', '-8.50', 'Taxi')])).toBe(
    'Ana, I owe you €8.50:\n8 Oct 2026  Taxi  €8.50',
  );
});

test("a category's page lists what others paid", async () => {
  const calls = mockApi({
    'GET /api/finance/categories': () => categories,
    'GET /api/finance/transactions': () => ({ items: [], next_cursor: null }),
    'GET /api/finance/insights/spending/month': () => spendingMonth(),
    'GET /api/finance/splits/other-spending': () => [
      {
        id: 'o1',
        on: '2026-10-08',
        title: 'Taxi',
        person_id: 'ana',
        person: 'Ana',
        category_id: 'c1',
        amount: '8.50',
      },
    ],
  });
  renderAt('/finance/spending/category/c1?month=2026-10');
  const others = within(await screen.findByRole('region', { name: 'Through others' }));
  expect(others.getByText('−€8.50')).toBeTruthy();
  expect(others.getByText(/Ana paid/)).toBeTruthy();
  const asked = calls.find((call) => call.path.endsWith('other-spending'))?.search;
  expect([asked?.get('date_from'), asked?.get('date_to'), asked?.get('category_id')]).toEqual([
    '2026-10-01',
    '2026-10-31',
    'c1',
  ]);
});

test('a split can be made for all of a merchant from now on', async () => {
  const calls = mockApi({
    ...transactionsApi({
      ...dinner,
      counterparty: { id: 'm1', name: 'Tasca do Zé', source: 'bank' },
    }),
    'GET /api/finance/splits': () => overview(ana, rui),
    'PUT /api/finance/transactions/t1/split': () => dinner,
  });
  renderAt('/finance/transactions');
  fireEvent.click(await screen.findByRole('button', { name: /Tasca do Zé/ }));
  fireEvent.click(await screen.findByRole('button', { name: 'Split' }));
  fireEvent.click(await screen.findByRole('button', { name: 'Ana' }));
  fireEvent.click(screen.getByRole('switch', { name: /Always split like this/ }));
  // Fixed amounts can't repeat.
  fireEvent.click(screen.getByRole('button', { name: 'Amounts' }));
  expect(screen.queryByRole('switch', { name: /Always/ })).toBeNull();
  fireEvent.click(screen.getByRole('button', { name: 'Equally' }));
  fireEvent.click(screen.getByRole('button', { name: 'Save split' }));
  await waitFor(() => expect(calls.some((call) => call.method === 'PUT')).toBe(true));
  expect(calls.find((call) => call.method === 'PUT')?.body).toMatchObject({ always: true });
});

test('a rule says who it splits with', async () => {
  mockApi({
    'GET /api/finance/splits': () => overview(ana, rui),
    'GET /api/finance/rules': () => [
      {
        id: 'r1',
        position: 1,
        name: 'Split Netflix',
        enabled: true,
        match: 'all',
        conditions: [{ field: 'counterparty', op: 'equals', value: 'Netflix' }],
        actions: [
          {
            type: 'split',
            method: 'equal',
            own_parts: 1,
            shares: [
              { person_id: 'ana', parts: 1 },
              { person_id: 'rui', parts: 1 },
            ],
            from_day: '2026-12-25',
          },
        ],
        stop_processing: false,
      },
    ],
  });
  renderAt('/finance/rules');
  expect(await screen.findByText(/split equally with Ana and Rui/)).toBeTruthy();
});

test('a group is deleted on the second tap, and the focus goes back to its row', async () => {
  const calls = mockApi({
    'GET /api/finance/splits': () => ({ ...overview(ana, rui), groups: [house] }),
    'DELETE /api/finance/splits/groups/g1': () => new Response(null, { status: 204 }),
  });
  renderAt('/finance/splits');
  const row = await screen.findByRole('button', { name: /House/ });
  row.focus();
  fireEvent.click(row);
  fireEvent.click(await screen.findByRole('button', { name: 'Delete' }));
  expect(calls.some((call) => call.method === 'DELETE')).toBe(false);
  fireEvent.click(screen.getByRole('button', { name: 'Delete it?' }));
  await waitFor(() => expect(calls.some((call) => call.method === 'DELETE')).toBe(true));
  await waitFor(() => expect(document.activeElement).toBe(row));
});
