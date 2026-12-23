import { cleanup, fireEvent, screen, waitFor, within } from '@testing-library/react';
import { afterEach, expect, test, vi } from 'vitest';
import type { PersonOut } from '@/api/types.gen';
import { mockApi, renderAt } from '@/test/render';

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

const person = (over: Partial<PersonOut>): PersonOut => ({
  id: 'ana',
  name: 'Ana',
  email: 'ana@example.com',
  is_admin: false,
  is_you: false,
  last_sign_in: new Date().toISOString(),
  link_expires_at: null,
  ...over,
});
const ana = person({ is_admin: true, is_you: true });
const rui = person({ id: 'rui', name: 'Rui', email: 'rui@example.com' });
const inAnHour = () => new Date(Date.now() + 3_600_000).toISOString();

test('adds somebody and shows their link once', async () => {
  const writeText = vi.fn(async () => {});
  vi.stubGlobal('navigator', Object.assign(navigator, { clipboard: { writeText } }));
  let people = [ana];
  const calls = mockApi({
    'GET /api/people': () => people,
    'POST /api/people': () => {
      people = [ana, { ...rui, last_sign_in: null, link_expires_at: inAnHour() }];
      return Response.json(
        { url: 'https://hub.test/enrol#abc', expires_at: inAnHour() },
        { status: 201 },
      );
    },
  });
  renderAt('/settings/people');

  // Nothing to change about yourself here.
  await screen.findByText('ana@example.com');
  expect(screen.queryByRole('button', { name: 'Change Ana' })).toBeNull();

  fireEvent.click(screen.getByRole('button', { name: 'Add' }));
  fireEvent.change(await screen.findByLabelText('Name'), { target: { value: 'Rui' } });
  fireEvent.change(screen.getByLabelText('Email'), { target: { value: 'rui@example.com' } });
  fireEvent.click(screen.getByRole('button', { name: 'Add and make link' }));

  await screen.findByRole('dialog', { name: 'A link for Rui' });
  fireEvent.click(screen.getByRole('button', { name: 'Copy link' }));
  await screen.findByRole('button', { name: 'Copied' });
  expect(writeText).toHaveBeenCalledWith('https://hub.test/enrol#abc');
  expect(calls.find((call) => call.method === 'POST')?.body).toEqual({
    name: 'Rui',
    email: 'rui@example.com',
  });
  expect(screen.getByText(/Not signed in yet; link works until/)).toBeDefined();
});

test('a lost device signs out everywhere, and only for somebody who has signed in', async () => {
  const eva = person({ id: 'eva', name: 'Eva', last_sign_in: null });
  const calls = mockApi({
    'GET /api/people': () => [ana, rui, eva],
    'POST /api/people/rui/link': () => ({
      url: 'https://hub.test/enrol#x',
      expires_at: inAnHour(),
    }),
  });
  renderAt('/settings/people');

  fireEvent.click(await screen.findByRole('button', { name: 'Change Eva' }));
  const evas = await screen.findByRole('dialog', { name: 'Eva' });
  expect(within(evas).queryByRole('button', { name: /Lost a device/ })).toBeNull();
  fireEvent.click(within(evas).getByRole('button', { name: 'Close' }));

  fireEvent.click(await screen.findByRole('button', { name: 'Change Rui' }));
  fireEvent.click(await screen.findByRole('button', { name: /Lost a device/ }));
  await screen.findByRole('dialog', { name: 'A link for Rui' });
  expect(calls.find((call) => call.method === 'POST')?.body).toEqual({ reset: true });
});

test('removing somebody says what goes, and asks first', async () => {
  let people = [ana, rui];
  const calls = mockApi({
    'GET /api/people': () => people,
    'DELETE /api/people/rui': () => {
      people = [ana];
      return new Response(null, { status: 204 });
    },
  });
  renderAt('/settings/people');

  fireEvent.click(await screen.findByRole('button', { name: 'Change Rui' }));
  fireEvent.click(await screen.findByRole('button', { name: 'Remove' }));
  await screen.findByRole('dialog', { name: 'Remove Rui?' });
  expect(screen.getByText(/deletes their accounts/)).toBeDefined();
  expect(calls.some((call) => call.method === 'DELETE')).toBe(false);
  fireEvent.click(screen.getByRole('button', { name: 'Remove and delete their data' }));

  await waitFor(() => expect(screen.queryByText('rui@example.com')).toBeNull());
});

test('only the administrator sees the way to it', async () => {
  let admin = false;
  mockApi({
    'GET /api/auth/me': () => ({
      name: 'Ana',
      email: 'ana@example.com',
      signed_in: true,
      is_admin: admin,
    }),
    'GET /api/auth/passkeys': () => [],
    'GET /api/auth/sessions': () => [],
  });
  renderAt('/settings/security');
  await screen.findByRole('button', { name: 'Sign out' });
  expect(screen.queryByRole('link', { name: 'People' })).toBeNull();
  cleanup();

  admin = true;
  renderAt('/settings/security');
  expect(await screen.findByRole('link', { name: 'People' })).toBeDefined();
});
