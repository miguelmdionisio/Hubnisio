import { cleanup, fireEvent, screen, waitFor, within } from '@testing-library/react';
import { afterEach, expect, test, vi } from 'vitest';
import { connection } from '@/test/fixtures';
import { mockApi, renderAt } from '@/test/render';

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

const REDIRECT = 'https://hub.test/finance/connections/callback';
const app = (appId: string | null) => ({
  app_id: appId,
  saved_at: appId && new Date().toISOString(),
  redirect_url: REDIRECT,
});
const pem = (name: string) => {
  const file = new File(['PEM TEXT'], name);
  // jsdom's File can't be read as text.
  return Object.assign(file, { text: async () => 'PEM TEXT' });
};

test('linking a bank asks for the key first, reads its file, then shows the banks', async () => {
  let saved: string | null = null;
  const calls = mockApi({
    'GET /api/finance/connections': () => [],
    'GET /api/finance/bank-app': () => app(saved),
    'PUT /api/finance/bank-app': () => {
      saved = 'app-1234';
      return new Response(null, { status: 204 });
    },
    'GET /api/finance/banks': () => [{ name: 'Banco BPI', country: 'PT', logo: null, beta: false }],
  });
  renderAt('/finance/connections');

  await screen.findByText('None yet: banks need one');
  fireEvent.click(screen.getAllByRole('button', { name: 'Link a bank' })[0] as HTMLElement);
  await screen.findByRole('dialog', { name: 'Enable Banking key' });
  expect(screen.getByText(REDIRECT)).toBeDefined();
  // A browser's second download of the same file is still that application.
  fireEvent.change(screen.getByLabelText('Key file'), {
    target: { files: [pem('app-1234 (1).pem')] },
  });
  await waitFor(() =>
    expect((screen.getByLabelText('Application ID') as HTMLInputElement).value).toBe('app-1234'),
  );
  fireEvent.submit(screen.getByLabelText('Application ID'));

  await screen.findByRole('dialog', { name: 'Link a bank' });
  await screen.findByText('Banco BPI');
  expect(calls.find((call) => call.method === 'PUT')?.body).toEqual({
    app_id: 'app-1234',
    private_key: 'PEM TEXT',
  });
});

test('another application warns, and a refused key says why and stays open', async () => {
  mockApi({
    'GET /api/finance/connections': () => [connection({})],
    'GET /api/finance/bank-app': () => app('app-1234'),
    'PUT /api/finance/bank-app': () =>
      Response.json({ detail: 'Enable Banking refused this key.' }, { status: 400 }),
  });
  renderAt('/finance/connections');

  fireEvent.click(await screen.findByRole('button', { name: 'Replace' }));
  fireEvent.change(await screen.findByLabelText('Application ID'), {
    target: { value: 'app-9999' },
  });
  expect(screen.getByText(/link your banks again/)).toBeDefined();
  fireEvent.submit(screen.getByLabelText('Application ID'));

  expect((await screen.findByRole('alert')).textContent).toBe('Enable Banking refused this key.');
});

test('a rejected Trading 212 key is replaced from its card, and leaves the form', async () => {
  const calls = mockApi({
    'GET /api/finance/connections': () => [
      connection({
        provider: 'trading212',
        institution_name: 'Trading 212',
        institution_country: null,
        valid_until: null,
        days_left: null,
        status: 'expired',
      }),
    ],
    'GET /api/finance/bank-app': () => app(null),
    'POST /api/finance/trading212': () => new Response(null, { status: 204 }),
  });
  renderAt('/finance/connections');

  const card = (await screen.findByText('Trading 212')).closest('[data-slot="card"]');
  fireEvent.click(within(card as HTMLElement).getByRole('button', { name: 'New key' }));
  const secret = (await screen.findByLabelText('API secret')) as HTMLInputElement;
  expect(secret.type).toBe('password');
  fireEvent.change(screen.getByLabelText('API key'), { target: { value: 'k' } });
  fireEvent.change(secret, { target: { value: 's' } });
  fireEvent.submit(secret);

  await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull());
  expect(calls.find((call) => call.method === 'POST')?.body).toEqual({ key: 'k', secret: 's' });
  fireEvent.click(screen.getByRole('button', { name: 'New key' }));
  expect(((await screen.findByLabelText('API secret')) as HTMLInputElement).value).toBe('');
});
