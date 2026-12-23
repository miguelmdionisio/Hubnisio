import { cleanup, fireEvent, screen, waitFor } from '@testing-library/react';
import { afterEach, expect, test, vi } from 'vitest';
import { connection } from '@/test/fixtures';
import { connection as garmin } from '@/test/health/garmin';
import { chooseOption, mockApi, renderAt } from '@/test/render';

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
const pem = (name: string) =>
  // jsdom's File can't be read as text.
  Object.assign(new File(['PEM TEXT'], name), { text: async () => 'PEM TEXT' });
const broker = {
  provider: 'trading212' as const,
  institution_name: 'Trading 212',
  institution_country: null,
  valid_until: null,
  days_left: null,
};
const saved = () => new Response(null, { status: 204 });

test('three cards say what is linked, and nothing has to be', async () => {
  mockApi({
    'GET /api/finance/connections': () => [connection({}), connection({ id: 'c2' })],
    'GET /api/health/connection': () => ({ linked: false }),
  });
  renderAt('/setup');

  expect((await screen.findByRole('link', { name: /Banks/ })).textContent).toContain(
    '2 banks linked',
  );
  expect(screen.getByRole('link', { name: /Garmin.*Training/ })).toBeDefined();
  expect(screen.getByRole('link', { name: /Trading 212.*Investments/ })).toBeDefined();
  expect(screen.getByRole('link', { name: 'Done' })).toBeDefined();
  cleanup();

  mockApi({
    'GET /api/finance/connections': () => [],
    'GET /api/health/connection': () => ({ linked: false }),
  });
  renderAt('/setup');
  expect((await screen.findByRole('link', { name: 'Not now' })).getAttribute('href')).toBe('/');
});

test('banks: the key is read from its file, then banks of any covered country show', async () => {
  let current: string | null = null;
  const calls = mockApi({
    'GET /api/finance/connections': () => [connection({ institution_country: 'PT' })],
    'GET /api/finance/bank-app': () => app(current),
    'PUT /api/finance/bank-app': () => {
      current = 'app-1234';
      return saved();
    },
    'GET /api/finance/bank-countries': () => ['DE', 'PT'],
    'GET /api/finance/banks': (request) => {
      const country = new URL(request.url).searchParams.get('country');
      return [{ name: `Bank of ${country}`, country, logo: null, beta: false }];
    },
  });
  renderAt('/setup/banks');

  const redirect = (await screen.findByLabelText('Redirect URL')) as HTMLInputElement;
  await waitFor(() => expect(redirect.value).toBe(REDIRECT));
  expect(screen.getByText('Once your key is saved.')).toBeDefined();
  // A browser's second download of the same file is still that application.
  fireEvent.change(await screen.findByLabelText('Key file'), {
    target: { files: [pem('app-1234 (1).pem')] },
  });
  const id = screen.getByLabelText('Application ID') as HTMLInputElement;
  await waitFor(() => expect(id.value).toBe('app-1234'));
  fireEvent.submit(id);

  // Where the other bank is.
  await screen.findByText('Bank of PT');
  expect(calls.find((call) => call.method === 'PUT')?.body).toEqual({
    app_id: 'app-1234',
    private_key: 'PEM TEXT',
  });
  expect(screen.queryByLabelText('Key file')).toBeNull();
  await chooseOption(screen.getByRole('combobox', { name: 'Country' }), 'Germany');
  await screen.findByText('Bank of DE');
});

test('banks: another application warns, and a refused key says why and stays', async () => {
  mockApi({
    'GET /api/finance/connections': () => [connection({})],
    'GET /api/finance/bank-app': () => app('app-1234'),
    'PUT /api/finance/bank-app': () =>
      Response.json({ detail: 'This application isn’t active yet.' }, { status: 400 }),
    'GET /api/finance/bank-countries': () => ['PT'],
    'GET /api/finance/banks': () => [],
  });
  renderAt('/setup/banks');

  fireEvent.click(await screen.findByRole('button', { name: 'Replace' }));
  const id = await screen.findByLabelText('Application ID');
  fireEvent.change(id, { target: { value: 'app-9999' } });
  expect(screen.getByText(/link your banks again/)).toBeDefined();
  fireEvent.submit(id);

  expect((await screen.findByRole('alert')).textContent).toBe('This application isn’t active yet.');
  expect((id as HTMLInputElement).value).toBe('app-9999');
});

test('Trading 212: a rejected key is replaced, leaves the form, and the sync shows', async () => {
  let status: 'expired' | 'active' = 'expired';
  const calls = mockApi({
    'GET /api/finance/connections': () => [
      connection({ ...broker, status, last_synced_at: null, last_error: null }),
    ],
    'POST /api/finance/trading212': () => {
      status = 'active';
      return saved();
    },
  });
  renderAt('/setup/trading212');

  const secret = (await screen.findByLabelText('API secret')) as HTMLInputElement;
  expect(secret.type).toBe('password');
  fireEvent.change(screen.getByLabelText('API key'), { target: { value: 'k' } });
  fireEvent.change(secret, { target: { value: 's' } });
  fireEvent.submit(secret);

  expect(await screen.findByText(/Fetching it/)).toBeDefined();
  expect(calls.find((call) => call.method === 'POST')?.body).toEqual({ key: 'k', secret: 's' });
  fireEvent.click(screen.getByRole('button', { name: 'New key' }));
  expect(((await screen.findByLabelText('API secret')) as HTMLInputElement).value).toBe('');
});

test('Garmin: takes a key and its expiry date, then shows how far the first sync is', async () => {
  let linked = false;
  const calls = mockApi({
    'GET /api/health/connection': () =>
      linked
        ? garmin({ last_synced_at: null, last_run: null, syncing: true, first_sync_percent: 34 })
        : { linked },
    'PUT /api/health/connection': () => {
      linked = true;
      return saved();
    },
  });
  renderAt('/setup/garmin');

  const key = await screen.findByLabelText('API key');
  fireEvent.change(key, { target: { value: 'k' } });
  fireEvent.change(screen.getByLabelText('Expires on'), { target: { value: '2027-11-01' } });
  fireEvent.submit(key);

  expect(await screen.findByText(/past two years: 34%/)).toBeDefined();
  expect(calls.find((call) => call.method === 'PUT')?.body).toEqual({
    key: 'k',
    key_expires_on: '2027-11-01',
  });
});
