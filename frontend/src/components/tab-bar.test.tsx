import { act, screen, waitFor, within } from '@testing-library/react';
import { expect, test } from 'vitest';
import { mockApi, renderAt, touch } from '@/test/render';

/** jsdom lays nothing out: give each choice a 60px column, 0 to 60, 60 to 120 and so on. */
function layOut(choices: HTMLElement[]) {
  choices.forEach((choice, index) => {
    choice.getBoundingClientRect = () => new DOMRect(index * 60, 700, 60, 50);
  });
}

async function tabs() {
  const router = renderAt('/finance/budgets');
  const bar = await screen.findByRole('navigation', { name: 'Tabs' });
  const links = within(bar).getAllByRole('link');
  layOut(links);
  return { router, bar, links, highlight: within(bar).getByTestId('tab-highlight') };
}

/** Where the highlight sits on a tab: past the tabs before it, each as wide as its label asks. */
const WIDTHS = ['Overview', 'Spending', 'Transactions', 'Budgets', 'More'].map(
  (label) => label.length + 11,
);
const lit = (index: number) => {
  const before = WIDTHS.slice(0, index).reduce((total, width) => total + width, 0);
  return `translateX(${(100 * before) / (WIDTHS[index] as number)}%)`;
};

test('sliding a finger along the tab bar moves the highlight and opens the tab it ends on', async () => {
  mockApi({});
  const { bar, links, highlight } = await tabs();
  const from = links.findIndex((link) => link.getAttribute('aria-current') === 'page');
  expect(highlight.style.transform).toBe(lit(from));

  touch(links[0] as HTMLElement, 'touchstart', [{ x: 30, y: 720 }]);
  touch(links[0] as HTMLElement, 'touchmove', [{ x: 90, y: 722 }]);
  expect(highlight.style.transform).toBe(lit(1));
  touch(links[0] as HTMLElement, 'touchmove', [{ x: 150, y: 722 }]);
  expect(highlight.style.transform).toBe(lit(2));
  expect(bar.dataset.sliding).toBe('true');
  touch(links[0] as HTMLElement, 'touchend', [{ x: 150, y: 722 }]);

  await waitFor(() => expect(links[2]?.getAttribute('aria-current')).toBe('page'));
  expect(highlight.style.transform).toBe(lit(2));
  expect(bar.dataset.sliding).toBeUndefined();
});

test('a finger that strays off the tab bar opens nothing, and a tap still does', async () => {
  mockApi({});
  const { links, highlight } = await tabs();
  const from = links.findIndex((link) => link.getAttribute('aria-current') === 'page');
  const start = links[0] as HTMLElement;

  touch(start, 'touchstart', [{ x: 30, y: 720 }]);
  touch(start, 'touchmove', [{ x: 90, y: 720 }]);
  touch(start, 'touchmove', [{ x: 90, y: 500 }]);
  touch(start, 'touchend', [{ x: 90, y: 500 }]);
  expect(highlight.style.transform).toBe(lit(from));
  expect(links[from]?.getAttribute('aria-current')).toBe('page');

  touch(start, 'touchstart', [{ x: 30, y: 720 }]);
  touch(start, 'touchend', [{ x: 30, y: 720 }]);
  act(() => start.click());
  await waitFor(() => expect(start.getAttribute('aria-current')).toBe('page'));
});
