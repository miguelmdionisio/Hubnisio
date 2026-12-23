import { cleanup, fireEvent, screen, waitFor } from '@testing-library/react';
import { afterEach, expect, test, vi } from 'vitest';
import { fromBase64Url, toBase64Url } from '@/lib/passkeys';
import { mockApi, renderAt } from '@/test/render';
import { inApp } from './login';

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

const bytes = (text: string) => new TextEncoder().encode(text).buffer;

function PublicKeyCredential() {}

/** A browser whose authenticator answers every ceremony. */
function stubPasskeys() {
  const credential = {
    id: 'abc',
    rawId: bytes('abc'),
    type: 'public-key',
    response: {
      clientDataJSON: bytes('{}'),
      attestationObject: bytes('att'),
      authenticatorData: bytes('data'),
      signature: bytes('sig'),
    },
  };
  const create = vi.fn(async () => credential);
  const get = vi.fn(async () => credential);
  vi.stubGlobal('PublicKeyCredential', PublicKeyCredential);
  vi.stubGlobal('navigator', { ...navigator, credentials: { create, get } });
  return { create, get };
}

const ceremony = {
  challenge_id: 'c1',
  options: { challenge: toBase64Url(bytes('challenge')), user: { id: 'AQ', name: 'a' } },
};
const signedOut = () => Response.json({ detail: 'Sign in first.' }, { status: 401 });

test('base64url round trip', () => {
  expect(toBase64Url(fromBase64Url('-_8').buffer)).toBe('-_8');
});

test('a refused page goes to sign-in, and signing in comes back', async () => {
  const passkeys = stubPasskeys();
  let signedIn = false;
  const calls = mockApi({
    'GET /api/push': () => (signedIn ? { public_key: 'k', devices: 0, alerts: [] } : signedOut()),
    'POST /api/auth/login/options': () => ceremony,
    'POST /api/auth/login/verify': () => {
      signedIn = true;
      return new Response(null, { status: 204 });
    },
  });

  const { router } = renderAt('/settings/notifications');
  fireEvent.click(await screen.findByRole('button', { name: 'Sign in with passkey' }));

  await waitFor(() => expect(router.state.location.pathname).toBe('/settings/notifications'));
  expect(passkeys.get).toHaveBeenCalledOnce();
  expect(calls.find((call) => call.path.endsWith('/verify'))?.body).toMatchObject({
    challenge_id: 'c1',
    credential: { rawId: toBase64Url(bytes('abc')) },
  });
});

test("a bank's answer survives signing in", async () => {
  stubPasskeys();
  let signedIn = false;
  const calls = mockApi({
    'POST /api/finance/connections/complete': () =>
      signedIn ? { id: 'c1' } : Response.json({ detail: 'Sign in.' }, { status: 401 }),
    'POST /api/auth/login/options': () => ceremony,
    'POST /api/auth/login/verify': () => {
      signedIn = true;
      return new Response(null, { status: 204 });
    },
  });

  const { router } = renderAt('/finance/connections/callback?code=one-time&state=s1');
  fireEvent.click(await screen.findByRole('button', { name: 'Sign in with passkey' }));

  await waitFor(() => expect(router.state.location.pathname).toBe('/finance/connections/callback'));
  await waitFor(() => {
    const sent = calls.filter((call) => call.path.endsWith('/complete'));
    expect(sent.at(-1)?.body).toEqual({ code: 'one-time', state: 's1' });
    expect(sent.length).toBeGreaterThan(1);
  });
});

test('the sign-in page never leads to another site', () => {
  for (const next of ['//evil.example', '/\\evil.example', 'https://evil.example', '/\t/evil']) {
    expect(inApp(next)).toBe('/');
  }
  expect(inApp('/finance/budgets')).toBe('/finance/budgets');
});

test('an enrolment link makes a passkey and sends the token in the body only', async () => {
  const passkeys = stubPasskeys();
  const calls = mockApi({
    'POST /api/auth/enrol/options': () => ceremony,
    'POST /api/auth/enrol/verify': () => new Response(null, { status: 204 }),
  });

  const { router } = renderAt('/enrol#secret-token');
  fireEvent.click(await screen.findByRole('button', { name: 'Create passkey' }));

  await waitFor(() => expect(router.state.location.pathname).toBe('/'));
  expect(passkeys.create).toHaveBeenCalledOnce();
  expect(calls[0]?.body).toEqual({ token: 'secret-token' });
});

test('a first sign-in goes to the setup, a later one to the overview', async () => {
  for (const [linked, path] of [
    [false, '/setup'],
    [true, '/'],
  ] as const) {
    stubPasskeys();
    mockApi({
      'POST /api/auth/enrol/options': () => ceremony,
      'POST /api/auth/enrol/verify': () => new Response(null, { status: 204 }),
      'GET /api/finance/connections': () => [],
      'GET /api/health/connection': () => ({ linked }),
    });
    const { router } = renderAt('/enrol#secret-token');
    fireEvent.click(await screen.findByRole('button', { name: 'Create passkey' }));
    await waitFor(() => expect(router.state.location.pathname).toBe(path));
    cleanup();
  }
});

test('a change the hub wants confirmed asks for the passkey and is sent again', async () => {
  const passkeys = stubPasskeys();
  let confirmed = false;
  const calls = mockApi({
    'GET /api/auth/me': () => ({ name: 'Ana', email: 'a@example.com', signed_in: true }),
    'GET /api/auth/sessions': () => [],
    'GET /api/auth/passkeys': () =>
      ['1', '2'].map((id) => ({
        id,
        name: `Passkey ${id}`,
        created_at: '2026-12-01T10:00:00Z',
        last_used_at: null,
      })),
    'DELETE /api/auth/passkeys/1': () =>
      confirmed
        ? new Response(null, { status: 204 })
        : Response.json(
            { detail: 'Confirm it is you.' },
            { status: 403, headers: { 'X-Hubnisio-Reauth': 'required' } },
          ),
    'POST /api/auth/reauth/options': () => ceremony,
    'POST /api/auth/reauth/verify': () => {
      confirmed = true;
      return new Response(null, { status: 204 });
    },
  });

  renderAt('/settings/security');
  fireEvent.click((await screen.findAllByRole('button', { name: 'Remove' }))[0] as HTMLElement);
  fireEvent.click(await screen.findByRole('button', { name: 'Use passkey' }));

  await waitFor(() => expect(calls.filter((call) => call.method === 'DELETE')).toHaveLength(2));
  expect(passkeys.get).toHaveBeenCalledOnce();
});
