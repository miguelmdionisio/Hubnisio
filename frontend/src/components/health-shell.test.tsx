import { cleanup, fireEvent, screen, waitFor, within } from '@testing-library/react';
import { afterEach, expect, test, vi } from 'vitest';
import { HEALTH_PAGES } from '@/test/health/pages';
import { today } from '@/test/health/today';
import { mockApi, renderAt } from '@/test/render';

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  localStorage.clear();
  sessionStorage.clear();
  document.documentElement.classList.add('dark');
  delete document.documentElement.dataset.domain;
});

test('the Health sidebar lists its pages in groups', async () => {
  const calls = mockApi({ 'GET /api/health/today': () => today() });

  renderAt('/health');

  const sidebar = within(await screen.findByRole('navigation', { name: 'Health' }));
  const domains = within(screen.getByRole('group', { name: 'Domain' }));
  expect(domains.getByRole('button', { name: 'Health' }).getAttribute('aria-pressed')).toBe('true');
  expect(sidebar.getAllByRole('link').map((link) => link.textContent)).toEqual(
    HEALTH_PAGES.map((page) => page.title),
  );
  expect(sidebar.getByText('Analyse')).toBeDefined();
  expect(sidebar.getByText('Sources')).toBeDefined();
  expect(sidebar.getByRole('link', { name: 'Today' }).getAttribute('aria-current')).toBe('page');
  expect(sidebar.getByRole('link', { name: 'Training' }).getAttribute('aria-current')).toBeNull();
  // No Finance bank sync: Today's own call and Garmin's freshness.
  await screen.findByText('Recent activities');
  expect(new Set(calls.map((call) => call.path))).toEqual(
    new Set(['/api/health/today', '/api/health/connection']),
  );
});

test('the Health tab bar holds four pages and More', async () => {
  mockApi({});

  renderAt('/health/recovery');

  const tabs = within(await screen.findByRole('navigation', { name: 'Tabs' }));
  expect(tabs.getAllByRole('link').map((link) => link.textContent)).toEqual([
    'Today',
    'Activities',
    'Sleep',
    'Recovery',
    'More',
  ]);
  expect(tabs.getByRole('link', { name: 'Recovery' }).getAttribute('aria-current')).toBe('page');
});

const page = (name: string) => screen.findByRole('heading', { name });

test('the sidebar switches between Finance and Health', async () => {
  mockApi({ 'GET /api/health/today': () => today() });

  renderAt('/health');

  await page('Today');
  const domains = within(screen.getByRole('group', { name: 'Domain' }));
  fireEvent.click(domains.getByRole('button', { name: 'Finance' }));
  await page('Overview');
  expect(screen.getByRole('navigation', { name: 'Finance' })).toBeDefined();

  fireEvent.click(domains.getByRole('button', { name: 'Health' }));
  await page('Today');
  expect(screen.getByRole('navigation', { name: 'Health' })).toBeDefined();
});

test('the button beside the tabs switches to the page last open there', async () => {
  mockApi({});

  const { router } = renderAt('/finance/budgets?month=2026-09');

  await page('Budgets');
  const left = router.state.location.href;
  fireEvent.click(screen.getByRole('button', { name: 'Go to Health' }));
  await waitFor(() => expect(router.state.location.pathname).toBe('/health'));
  fireEvent.click(await screen.findByRole('button', { name: 'Go to Finance' }));
  await page('Budgets');
  expect(router.state.location.href).toBe(left);
});

test('coming back to a detail page, Back still opens its list', async () => {
  mockApi({});

  const { router } = renderAt('/health/activities');
  await page('Activities');
  await router.navigate({ to: '/health/activities/$id', params: { id: '42' } });
  await screen.findByRole('button', { name: 'Back to activities' });

  fireEvent.click(screen.getByRole('button', { name: 'Go to Finance' }));
  await page('Overview');
  fireEvent.click(screen.getByRole('button', { name: 'Go to Health' }));
  fireEvent.click(await screen.findByRole('button', { name: 'Back to activities' }));
  await waitFor(() => expect(router.state.location.pathname).toBe('/health/activities'));
});

test('settings keep the domain they were opened from', async () => {
  mockApi({});

  const { router } = renderAt('/health/more');
  await page('More');
  await router.navigate({ to: '/settings/security' });
  await page('Security');

  expect(screen.getByRole('navigation', { name: 'Health' })).toBeDefined();
  expect(document.documentElement.dataset.domain).toBe('health');
});

test("a bank's one-time code and a signed-out member's pages aren't kept", async () => {
  mockApi({});

  const { router } = renderAt('/finance/budgets');
  await page('Budgets');
  await router.navigate({ href: '/finance/connections/callback?code=secret&state=s' });
  await waitFor(() => expect(router.state.location.pathname).toContain('callback'));
  expect(JSON.stringify(sessionStorage)).toContain('budgets');
  expect(JSON.stringify(sessionStorage)).not.toContain('secret');

  await router.navigate({ to: '/login' });
  await waitFor(() => expect(sessionStorage.length).toBe(0));
});

// Pages with their own tests are left out as their slices fill them.
const FILLED = new Set([
  'Activities',
  'Body',
  'Garmin',
  'Performance',
  'Recovery',
  'Sleep',
  'Today',
  'Training',
]);
test.each(HEALTH_PAGES.filter((page) => !FILLED.has(page.title)))(
  '$title renders its title and an honest gap',
  async ({ to, title }) => {
    mockApi({});

    renderAt(to);

    expect(await screen.findByRole('heading', { name: title })).toBeDefined();
    expect(screen.getByText('No data yet')).toBeDefined();
    expect(screen.queryByText(/Synced/)).toBeNull();
  },
);

test('More lists the pages the tabs leave out', async () => {
  mockApi({});

  renderAt('/health/more');

  expect(await screen.findByRole('heading', { name: 'More' })).toBeDefined();
  const main = within(screen.getByRole('main'));
  for (const name of ['Training', 'Performance', 'Body', 'Garmin']) {
    expect(main.getByRole('link', { name })).toBeDefined();
  }
  for (const name of ['Today', 'Activities', 'Sleep', 'Recovery']) {
    expect(main.queryByRole('link', { name })).toBeNull();
  }
});

test('the accent follows the domain', async () => {
  mockApi({ 'GET /api/health/today': () => today() });

  const { router } = renderAt('/health');
  await screen.findByRole('heading', { name: 'Today' });
  expect(document.documentElement.dataset.domain).toBe('health');

  await router.navigate({ to: '/finance/rules' });
  await screen.findByRole('heading', { name: 'Rules' });
  await waitFor(() => expect(document.documentElement.dataset.domain).toBe('finance'));
});

test('search lists Health pages', async () => {
  mockApi({});

  renderAt('/');

  await screen.findByRole('heading', { name: 'Overview' });
  fireEvent.keyDown(window, { key: 'k', ctrlKey: true });
  const search = await screen.findByRole('dialog', { name: 'Search' });
  fireEvent.click(within(search).getByRole('option', { name: 'Garmin' }));
  expect(await screen.findByRole('heading', { name: 'Garmin' })).toBeDefined();
});
