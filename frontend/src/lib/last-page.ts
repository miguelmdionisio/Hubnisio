import { type Domain, domainForPath } from '@/components/domains';
import { isDetailPage } from './transitions';

/**
 * The page last open in each domain, so switching comes back to it (M11 S1). Kept for the
 * browser tab, or until the installed app closes; signing out forgets it.
 */
const KEY = 'hubnisio:last-pages';

/** `list`: the page a detail page was opened from, for its Back button after a switch. */
type LastPage = { href: string; list?: string };
type Remembered = { current?: Domain['id']; pages: Partial<Record<Domain['id'], LastPage>> };

// The bank sends people here with a one-time code in the address: never kept.
const CALLBACK = '/finance/connections/callback';

function read(): Remembered {
  try {
    const stored: unknown = JSON.parse(sessionStorage.getItem(KEY) ?? 'null');
    if (stored && typeof stored === 'object' && 'pages' in stored) return stored as Remembered;
  } catch {
    // No storage, or not ours: start empty.
  }
  return { pages: {} };
}

/** Note the page that's open. Settings and setup belong to no domain and aren't kept. */
export function rememberPage(pathname: string, href: string) {
  const domain = domainForPath(pathname);
  if (!domain || pathname.startsWith(CALLBACK)) return;
  const { pages } = read();
  const before = pages[domain.id];
  if (isDetailPage(pathname)) {
    pages[domain.id] = { href, list: before?.list };
  } else {
    pages[domain.id] = { href, list: href };
  }
  try {
    sessionStorage.setItem(KEY, JSON.stringify({ current: domain.id, pages }));
  } catch {
    // Without storage a switch opens the domain's first page.
  }
}

/** The domain last open: whose shell the settings pages keep. */
export function lastDomainId(): Domain['id'] | undefined {
  return read().current;
}

/** The addresses to open, in order, to return to a domain: a detail page comes after its list. */
export function wayBackTo(domain: Domain): string[] {
  const last = read().pages[domain.id];
  if (!last) return [domain.home];
  return last.list && last.list !== last.href ? [last.list, last.href] : [last.href];
}

export function forgetPages() {
  try {
    sessionStorage.removeItem(KEY);
  } catch {
    // Nothing was kept.
  }
}
