import { useQueryClient } from '@tanstack/react-query';
import { useEffect, useRef, useState } from 'react';
import { cn } from '@/lib/utils';

/** How far the page must come down before it refreshes; it doesn't wait for the finger to lift. */
const THRESHOLD = 72; // px
/** How far down the page rests while it refreshes. */
const REST = 56; // px
/** The spinner shows at least this long, so a quick refresh is still seen to happen. */
const MIN_SHOWN = 600; // ms
/** A tap that wavers less than this stays a tap; iOS starts scrolling at about 10. */
const SLOP = 4; // px
const SPOKES = 8;

/** iOS's rubber band: the page follows the finger less and less, and never past the screen. */
export function rubberBand(distance: number, height: number): number {
  if (distance <= 0 || height <= 0) return 0;
  return (distance * height * 0.55) / (height + 0.55 * distance);
}

/**
 * Pull the page down to refetch its data (M9 P4), the way iPhone apps do it: the page itself
 * comes down under the finger, the spinner fills in above it, and the page rests open until the
 * data is there. It refetches what the page shows, after `before` (Finance asks the banks for
 * what's new, which then arrives by itself). Touch only; nothing happens while a sheet or dialog is open (they lock the page).
 */
export function PullToRefresh({ before }: { before?: () => Promise<unknown> }) {
  const queryClient = useQueryClient();
  const [progress, setProgress] = useState(0); // 0 to 1: how much of the spinner is drawn
  const [refreshing, setRefreshing] = useState(false);
  const spinner = useRef<HTMLDivElement>(null);

  useEffect(() => {
    const s = { startX: 0, startY: 0, active: false, pulling: false, refreshing: false };
    let mounted = true;
    const locked = () =>
      document.body.hasAttribute('data-scroll-locked') ||
      document.body.style.pointerEvents === 'none';

    // `top`, not a transform: a transform would carry the page's fixed bars along.
    const moveTo = (y: number, settle: boolean) => {
      const page = document.getElementById('main');
      if (page) {
        page.style.position = 'relative';
        page.style.transition = settle ? 'top 0.35s cubic-bezier(0.2, 0.9, 0.3, 1)' : 'none';
        page.style.top = `${y}px`;
      }
      if (spinner.current) {
        spinner.current.style.transition = settle
          ? 'transform 0.35s cubic-bezier(0.2, 0.9, 0.3, 1), opacity 0.2s'
          : 'none';
        spinner.current.style.transform = `translateY(${y / 2}px)`;
        spinner.current.style.opacity = y > 0 ? '1' : '0';
      }
    };

    const refresh = () => {
      s.refreshing = true;
      setRefreshing(true);
      void Promise.allSettled([
        Promise.resolve(before?.()).then(() => queryClient.refetchQueries({ type: 'active' })),
        new Promise((resolve) => setTimeout(resolve, MIN_SHOWN)),
      ]).then(() => {
        if (!mounted) return;
        s.refreshing = false;
        setRefreshing(false);
        // Still held down: it closes when the finger lifts.
        if (!s.pulling) {
          moveTo(0, true);
          setProgress(0);
        }
      });
    };

    const onStart = (event: TouchEvent) => {
      const touch = event.touches[0];
      // A second finger, or a page that is refreshing or bouncing, is left alone.
      if (s.pulling) return;
      s.active =
        !!touch && event.touches.length === 1 && window.scrollY === 0 && !s.refreshing && !locked();
      if (touch) {
        s.startY = touch.clientY;
        s.startX = touch.clientX;
      }
    };
    const onMove = (event: TouchEvent) => {
      const touch = event.touches[0];
      if (!s.active || !touch) return;
      const dy = touch.clientY - s.startY;
      if (!s.pulling) {
        const dx = touch.clientX - s.startX;
        if (Math.abs(dy) < SLOP && Math.abs(dx) < SLOP) return;
        // Taken early, or iOS starts its own bounce, which can't be stopped.
        if (dy <= 0 || Math.abs(dx) > dy || window.scrollY !== 0 || !event.cancelable) {
          s.active = false;
          return;
        }
        s.pulling = true;
      }
      event.preventDefault();
      const pull = rubberBand(dy, window.innerHeight);
      moveTo(pull, false);
      if (s.refreshing) return;
      setProgress(Math.min(1, pull / THRESHOLD));
      if (pull >= THRESHOLD) refresh();
    };
    const onEnd = () => {
      s.active = false;
      if (!s.pulling) return;
      s.pulling = false;
      moveTo(s.refreshing ? REST : 0, true);
      if (!s.refreshing) setProgress(0);
    };

    document.addEventListener('touchstart', onStart, { passive: true });
    document.addEventListener('touchmove', onMove, { passive: false });
    document.addEventListener('touchend', onEnd);
    document.addEventListener('touchcancel', onEnd);
    return () => {
      mounted = false;
      document.removeEventListener('touchstart', onStart);
      document.removeEventListener('touchmove', onMove);
      document.removeEventListener('touchend', onEnd);
      document.removeEventListener('touchcancel', onEnd);
    };
  }, [queryClient, before]);

  return (
    <div
      ref={spinner}
      // Above the header, whose empty top (the notch's room) comes down with the page.
      className="pointer-events-none fixed inset-x-0 top-[calc(env(safe-area-inset-top)-0.75rem)] z-[21] flex justify-center opacity-0"
    >
      {refreshing && (
        <span role="status" className="sr-only">
          Refreshing
        </span>
      )}
      <svg
        viewBox="0 0 24 24"
        className={cn('size-6 text-muted-foreground', refreshing && 'spinner-turning')}
        aria-hidden
      >
        {Array.from({ length: SPOKES }, (_, i) => (
          <line
            // biome-ignore lint/suspicious/noArrayIndexKey: eight fixed spokes
            key={i}
            x1="12"
            y1="2.5"
            x2="12"
            y2="7.5"
            stroke="currentColor"
            strokeWidth="2.4"
            strokeLinecap="round"
            transform={`rotate(${(i * 360) / SPOKES} 12 12)`}
            // Drawn one by one while pulling; a fading trail while turning.
            opacity={refreshing ? (i + 1) / SPOKES : progress * SPOKES > i ? 0.9 : 0}
          />
        ))}
      </svg>
    </div>
  );
}
