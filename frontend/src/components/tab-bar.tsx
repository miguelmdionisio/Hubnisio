import { Link, useNavigate, useRouterState } from '@tanstack/react-router';
import { Ellipsis } from 'lucide-react';
import { useRef, useState } from 'react';
import { SLIDE_ITEM, useSlideAlong } from '@/lib/slide-along';
import { cn } from '@/lib/utils';
import { type Domain, navItems } from './domains';

/**
 * The phone's navigation: the domain's main pages, then More for the rest. It floats above the
 * page; the highlight glides to the current tab, and follows a finger sliding along the bar,
 * which opens the tab it's lifted on.
 */
export function TabBar({ domain }: { domain: Domain }) {
  const pathname = useRouterState({ select: (state) => state.location.pathname });
  const navigate = useNavigate();
  const bar = useRef<HTMLElement>(null);
  const [aimed, setAimed] = useState<number | null>(null);
  const items = navItems(domain);
  const tabs = domain.tabs.flatMap((to) => items.filter((item) => item.to === to));
  const found = tabs.findIndex((tab) =>
    tab.to === domain.home ? pathname === tab.to : pathname.startsWith(tab.to),
  );
  const current = found === -1 ? tabs.length : found;
  const lit = aimed ?? current;

  useSlideAlong(
    bar,
    {
      onAim: setAimed,
      onChoose: (index) => {
        const to = tabs[index]?.to ?? domain.more;
        if (to !== pathname) void navigate({ to });
      },
    },
    { own: true },
  );

  const tabClass = (index: number) =>
    cn(
      // `relative`: above the highlight, which is positioned and would cover it.
      'tap-area relative flex min-w-0 flex-col items-center gap-[3px] rounded-full pt-[7px] pb-1.5 [--tap-x:0px] [--tap-y:6px] text-[10.5px] font-medium transition-colors duration-150 [&>svg]:size-[22px] focus-visible:outline-2 focus-visible:-outline-offset-2 focus-visible:outline-ring',
      lit === index ? 'text-primary' : 'text-muted-foreground',
    );
  return (
    <nav
      ref={bar}
      aria-label="Tabs"
      data-sliding={aimed !== null || undefined}
      className="tab-bar fixed inset-x-2.5 bottom-[max(0.75rem,calc(env(safe-area-inset-bottom)-0.75rem))] z-30 touch-none rounded-full bg-popover p-1 shadow-pop md:hidden"
    >
      <div
        className="relative grid"
        style={{ gridTemplateColumns: `repeat(${tabs.length + 1}, minmax(0, 1fr))` }}
      >
        <span
          data-testid="tab-highlight"
          aria-hidden
          className="tab-highlight absolute inset-y-0 left-0 rounded-full bg-primary-soft"
          style={{
            width: `${100 / (tabs.length + 1)}%`,
            transform: `translateX(${lit * 100}%)`,
          }}
        />
        {tabs.map((tab, index) => (
          <Link
            key={tab.to}
            to={tab.to}
            activeOptions={{ exact: tab.to === domain.home }}
            draggable={false}
            className={tabClass(index)}
            {...{ [SLIDE_ITEM]: '' }}
          >
            <tab.icon aria-hidden />
            {tab.label}
          </Link>
        ))}
        <Link
          to={domain.more}
          draggable={false}
          className={tabClass(tabs.length)}
          aria-current={found === -1 ? 'page' : undefined}
          {...{ [SLIDE_ITEM]: '' }}
        >
          <Ellipsis aria-hidden />
          More
        </Link>
      </div>
    </nav>
  );
}
