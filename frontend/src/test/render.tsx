import { QueryClientProvider } from '@tanstack/react-query';
import { createMemoryHistory, RouterProvider } from '@tanstack/react-router';
import { act, fireEvent, render, screen } from '@testing-library/react';
import { StrictMode } from 'react';
import { vi } from 'vitest';
import { client } from '@/api/client.gen';
import { createQueryClient } from '@/lib/query-client';
import { noteQuerySuccess } from '@/lib/reachability';
import { createAppRouter } from '@/router';

/** Render the whole app at `path`, in strict mode like the real entrypoint. */
export function renderAt(path: string) {
  // Node's fetch can't resolve the relative URLs a browser would.
  client.setConfig({ baseUrl: 'http://localhost' });
  noteQuerySuccess(); // a test that couldn't reach the API doesn't leak into the next
  const queryClient = createQueryClient({ retry: false });
  const router = createAppRouter(createMemoryHistory({ initialEntries: [path] }));
  const view = render(
    <StrictMode>
      <QueryClientProvider client={queryClient}>
        <RouterProvider router={router} />
      </QueryClientProvider>
    </StrictMode>,
  );
  return { router, queryClient, ...view };
}

export type ApiCall = { method: string; path: string; search: URLSearchParams; body: unknown };
type Handler = (request: Request) => unknown;

/** Stub fetch with handlers keyed by "METHOD /path". Returns the list of calls made. */
export function mockApi(handlers: Record<string, Handler>): ApiCall[] {
  const calls: ApiCall[] = [];
  vi.stubGlobal(
    'fetch',
    vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const request = input instanceof Request ? input : new Request(input, init);
      const url = new URL(request.url);
      // The shell asks who's signed in on every page: only a test about that wants to know.
      if (url.pathname === '/api/auth/me' && !handlers['GET /api/auth/me']) {
        return Response.json({ detail: 'Not mocked' }, { status: 404 });
      }
      const text = await request.clone().text();
      calls.push({
        method: request.method,
        path: url.pathname,
        search: url.searchParams,
        body: text ? JSON.parse(text) : undefined,
      });
      const handler = handlers[`${request.method} ${url.pathname}`];
      if (!handler) return Response.json({ detail: 'Not mocked' }, { status: 404 });
      const result = await handler(request);
      return result instanceof Response ? result : Response.json(result);
    }),
  );
  return calls;
}

/** Pick an option in a Radix select by keyboard: jsdom can't fake the pointer events it opens on. */
export async function chooseOption(trigger: HTMLElement, option: string | RegExp) {
  fireEvent.keyDown(trigger, { key: 'Enter' });
  fireEvent.keyDown(await screen.findByRole('option', { name: option }), { key: 'Enter' });
}

/**
 * Fire a touch event with the given finger positions. jsdom's TouchEvent drops plain objects
 * from `touches`, so the lists are set on the event directly.
 */
export function touch(
  target: EventTarget,
  type: 'touchstart' | 'touchmove' | 'touchend',
  points: { x: number; y: number }[],
) {
  const event = new Event(type, { bubbles: true, cancelable: true });
  const list = points.map((point) => ({ clientX: point.x, clientY: point.y }));
  Object.defineProperty(event, 'touches', { value: type === 'touchend' ? [] : list });
  Object.defineProperty(event, 'changedTouches', { value: list });
  act(() => {
    target.dispatchEvent(event);
  });
}
