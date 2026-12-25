import { useQuery, useQueryClient } from '@tanstack/react-query';
import { Link, Outlet, useRouter, useRouterState } from '@tanstack/react-router';
import { Search, Shield, Users, WifiOff } from 'lucide-react';
import { type ReactNode, useCallback, useEffect, useLayoutEffect, useRef } from 'react';
import { getMeOptions } from '@/api/@tanstack/react-query.gen';
import { Toaster } from '@/components/ui/sonner';
import { handleSignedOut } from '@/lib/auth';
import { forgetPages, lastDomainId, rememberPage, wayBackTo } from '@/lib/last-page';
import { useHubUnreachable } from '@/lib/reachability';
import { ThemeProvider } from '@/lib/theme';
import { slideFor } from '@/lib/transitions';
import { cn } from '@/lib/utils';
import { syncBanksNow } from '@/routes/finance/use-connections';
import { DOMAINS, type Domain, domainForPath, FINANCE, HEALTH } from './domains';
import { EdgeSwipeBack } from './edge-swipe-back';
import { HealthFreshness } from './health-freshness';
import { PullToRefresh } from './pull-to-refresh';
import { ReauthDialog } from './reauth-dialog';
import { SearchProvider, useOpenSearch } from './search';
import { SyncFreshness } from './sync-freshness';
import { TabBar } from './tab-bar';
import { ThemeSwitch } from './theme-switch';

/** Pages shown before the member is known. */
const SIGNED_OUT_PAGES = new Set(['/login', '/enrol']);

export function AppShell() {
  const pathname = useRouterState({ select: (state) => state.location.pathname });
  useSignInWhenRefused();
  const signedOut = SIGNED_OUT_PAGES.has(pathname);
  useEffect(() => {
    if (signedOut) forgetPages(); // whoever signs in next starts at the front
  }, [signedOut]);
  if (signedOut) {
    return (
      <ThemeProvider>
        <Outlet />
      </ThemeProvider>
    );
  }
  return (
    <ThemeProvider>
      <SearchProvider>
        <Shell />
      </SearchProvider>
    </ThemeProvider>
  );
}

/** A 401 from any call: the session ended, so the data goes and the sign-in page comes. */
function useSignInWhenRefused() {
  const router = useRouter();
  const queryClient = useQueryClient();
  useEffect(() => {
    handleSignedOut(() => {
      // The whole address: a bank's one-time code comes back in it, perhaps to a browser that
      // isn't signed in (an iPhone opens Safari, not the installed app).
      const { pathname, href } = router.state.location;
      if (SIGNED_OUT_PAGES.has(pathname)) return;
      queryClient.clear();
      void router.navigate({ to: '/login', search: { next: href }, replace: true });
    });
    return () => handleSignedOut(undefined);
  }, [router, queryClient]);
}

/** Desktop: one sidebar (docs/design/navigation.md, B1). Below `md`: a tab bar at the bottom. */
function Shell() {
  const domain = useCurrentDomain();
  // On <html>, so portals (menus, the command menu, toasts) take the accent too.
  useLayoutEffect(() => {
    document.documentElement.dataset.domain = domain.id;
  }, [domain.id]);
  const { pathname, href } = useRouterState({ select: (state) => state.location });
  useLayoutEffect(() => rememberPage(pathname, href), [pathname, href]);
  useDetailPageOpensAtTop();
  const queryClient = useQueryClient();
  const syncBeforeRefresh = useCallback(() => syncBanksNow(queryClient), [queryClient]);
  return (
    <div className="min-h-dvh bg-background text-foreground md:flex">
      <a
        href="#main"
        className="sr-only z-50 rounded-lg bg-background px-3 py-2 text-sm font-medium shadow-pop focus:not-sr-only focus:fixed focus:top-2 focus:left-2"
      >
        Skip to content
      </a>
      <Sidebar domain={domain} />
      <main
        id="main"
        tabIndex={-1}
        className="min-w-0 flex-1 px-4 pb-[calc(6rem+env(safe-area-inset-bottom))] outline-none md:px-7 md:pb-12"
      >
        <Outlet />
      </main>
      <TabBar domain={domain} />
      <Unreachable />
      <PullToRefresh before={domain === FINANCE ? syncBeforeRefresh : undefined} />
      <ReauthDialog />
      <EdgeSwipeBack />
      <Toaster />
    </div>
  );
}

/**
 * When the hub doesn't answer: on the phone that's the PC or the stack being off. The app's shell
 * still opens (it's kept on the phone); its data never is.
 */
function Unreachable() {
  const unreachable = useHubUnreachable();
  const queryClient = useQueryClient();
  if (!unreachable) return null;
  return (
    <div
      role="status"
      className="fixed inset-x-3 bottom-[calc(4.75rem+env(safe-area-inset-bottom))] z-40 flex items-center gap-3 rounded-2xl bg-popover px-4 py-2 text-sm shadow-pop md:right-6 md:bottom-6 md:left-auto md:w-[420px]"
    >
      <WifiOff className="size-4 shrink-0 text-muted-foreground" aria-hidden />
      <p className="min-w-0 flex-1">
        <span className="font-semibold">Can't reach the hub.</span>{' '}
        <span className="text-muted-foreground">It answers while the PC and its stack run.</span>
      </p>
      <button
        type="button"
        onClick={() => void queryClient.refetchQueries({ type: 'active' })}
        className="min-h-11 shrink-0 rounded-full px-3 font-semibold text-primary"
      >
        Try again
      </button>
    </div>
  );
}

/**
 * A detail page that slides in opens at its top. The router resets the scroll itself, but WebKit
 * loses that inside a view transition (M9 P5). Going back keeps the router's restored position.
 */
function useDetailPageOpensAtTop() {
  const pathname = useRouterState({ select: (state) => state.location.pathname });
  const previous = useRef(pathname);
  useLayoutEffect(() => {
    if (slideFor(previous.current, pathname) === 'slide-forward') window.scrollTo(0, 0);
    previous.current = pathname;
  }, [pathname]);
}

/** The domain the current URL belongs to; on settings and setup, the one they were opened from. */
export function useCurrentDomain(): Domain {
  const own = domainForPath(useRouterState({ select: (state) => state.location.pathname }));
  if (own) return own;
  const last = lastDomainId();
  return DOMAINS.find((domain) => domain.id === last) ?? FINANCE;
}

/** Whether to show the way to the People page. The API decides who may use it. */
export function useIsAdmin(): boolean {
  return useQuery(getMeOptions()).data?.is_admin ?? false;
}

function Sidebar({ domain }: { domain: Domain }) {
  const openSearch = useOpenSearch();
  const isAdmin = useIsAdmin();
  return (
    <aside className="sticky top-0 hidden h-dvh w-[200px] shrink-0 flex-col overflow-y-auto border-r bg-sidebar px-2 py-3 text-[13.5px] text-sidebar-foreground md:flex">
      <DomainSwitch domain={domain} />
      <nav aria-label={domain.name} className="flex flex-col gap-px">
        {domain.groups.map((group) => (
          <div key={group.label ?? ''} className="flex flex-col gap-px">
            {group.label && (
              <p className="px-[9px] pt-3.5 pb-1 text-[11.5px] font-semibold text-faint">
                {group.label}
              </p>
            )}
            {group.items.map((item) => (
              <Link
                key={item.to}
                to={item.to}
                activeOptions={{ exact: item.to === domain.home }}
                className="flex items-center gap-2.5 rounded-lg px-[9px] py-[7px] transition-colors hover:text-sidebar-accent-foreground"
                activeProps={{
                  className:
                    'bg-sidebar-accent font-semibold text-sidebar-accent-foreground [&>svg]:text-sidebar-primary',
                }}
              >
                <item.icon className="size-4" aria-hidden />
                {item.label}
              </Link>
            ))}
          </div>
        ))}
      </nav>
      <div className="mt-auto flex flex-col gap-1 pt-4">
        <ThemeSwitch className="mx-[5px] self-start" />
        <Link
          to="/settings/security"
          className="flex items-center gap-2.5 rounded-lg px-[9px] py-[7px] transition-colors hover:text-sidebar-accent-foreground"
        >
          <Shield className="size-4" aria-hidden />
          Security
        </Link>
        {isAdmin && (
          <Link
            to="/settings/people"
            className="flex items-center gap-2.5 rounded-lg px-[9px] py-[7px] transition-colors hover:text-sidebar-accent-foreground"
          >
            <Users className="size-4" aria-hidden />
            People
          </Link>
        )}
        <button
          type="button"
          onClick={openSearch}
          className="flex items-center gap-2.5 rounded-lg px-[9px] py-[7px] text-left transition-colors hover:text-sidebar-accent-foreground"
        >
          <Search className="size-4" aria-hidden />
          Search
          <kbd className="ml-auto rounded border px-1 text-[10.5px] font-semibold">Ctrl K</kbd>
        </button>
      </div>
    </aside>
  );
}

/** A domain's round mark, in its own accent whichever domain is open. */
export function DomainMark({ domain, className }: { domain: Domain; className?: string }) {
  return (
    <b
      className={cn(
        'grid size-[22px] shrink-0 place-items-center rounded-full text-xs text-on-domain',
        className,
      )}
      style={{ background: `var(--domain-${domain.id})` }}
      aria-hidden
    >
      {domain.mark}
    </b>
  );
}

/** Opens another domain on the page last left there, else on its first page. */
export function useSwitchDomain(): (domain: Domain) => void {
  const router = useRouter();
  return (domain) => {
    for (const href of wayBackTo(domain)) router.history.push(href);
  };
}

/** Desktop: the domains side by side, one click each. */
function DomainSwitch({ domain }: { domain: Domain }) {
  const switchTo = useSwitchDomain();
  return (
    <fieldset
      aria-label="Domain"
      className="mb-2.5 grid shrink-0 grid-cols-2 rounded-full bg-surface p-[3px] text-[13px]"
    >
      {DOMAINS.map((option) => {
        const on = option.id === domain.id;
        return (
          <button
            key={option.id}
            type="button"
            aria-pressed={on}
            onClick={() => !on && switchTo(option)}
            className={cn(
              'tap-area flex h-8 min-w-0 items-center justify-center gap-1.5 rounded-full font-medium transition-colors [--tap-x:0px] focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-ring',
              on
                ? 'bg-surface-2 font-semibold text-foreground'
                : 'text-muted-foreground hover:text-foreground',
            )}
          >
            <DomainMark domain={option} className="size-[18px] text-[10.5px]" />
            {option.name}
          </button>
        );
      })}
    </fieldset>
  );
}

/** Search on the phone, where there's no Ctrl K: last in the header's top row, before any actions. */
function PhoneSearch() {
  const openSearch = useOpenSearch();
  return (
    <button
      type="button"
      aria-label="Search"
      onClick={openSearch}
      className="tap-area -mr-1.5 grid size-9 shrink-0 place-items-center rounded-full text-muted-foreground md:hidden"
    >
      <Search className="size-5" aria-hidden />
    </button>
  );
}

/**
 * Every page's header: its title, how fresh the data is, then the page's own actions.
 * `leading` comes before the title: a drill-down's back button and chip.
 */
export function PageHeader({
  title,
  leading,
  actions,
}: {
  title: string;
  leading?: ReactNode; // before the title: a back button, a chip
  actions?: ReactNode;
}) {
  const domain = useCurrentDomain();
  return (
    // Installed on the iPhone the status bar sits over the page: the header pads for the notch.
    // Solid on the phone: seen through a blur, what scrolls by smears behind the clock.
    <header className="sticky top-0 z-20 -mx-4 mb-5 flex min-h-[58px] flex-wrap items-center gap-x-3 gap-y-2 bg-background px-4 pt-[calc(0.625rem+env(safe-area-inset-top))] pb-2.5 md:-mx-7 md:border-b md:bg-background/88 md:px-7 md:backdrop-blur-md">
      {leading && <div className="-mr-0.5 flex items-center gap-2">{leading}</div>}
      <h1 className="min-w-0 truncate text-2xl font-bold tracking-[-0.02em] md:text-lg md:tracking-normal">
        {title}
      </h1>
      <div className="flex-1" />
      {domain === FINANCE && <SyncFreshness className="hidden md:flex" />}
      {/* Health's at every width: one watch, and the phone is where Today is read. */}
      {domain === HEALTH && <HealthFreshness />}
      <PhoneSearch />
      {actions && <div className="flex flex-wrap items-center gap-2">{actions}</div>}
    </header>
  );
}
