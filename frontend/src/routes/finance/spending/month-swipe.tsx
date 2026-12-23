import { type ReactNode, useEffect, useRef, useState } from 'react';
import { formatShortMonth } from '@/lib/format';
import { currentMonth, monthStart, shiftMonth } from '@/lib/months';
import { useSideSwipe } from '@/lib/side-swipe';
import { reducedMotion } from '@/lib/transitions';
import { cn } from '@/lib/utils';

const COMMIT = 80; // px to go to the other month
const LEAVE = 150; // ms
const EASE = 'cubic-bezier(0.2, 0.9, 0.3, 1)';

/**
 * Swipe the month's figures sideways to change month, like a calendar: right for the month
 * before, left for the one after, never past this month. The month it would go to shows in the
 * gap, in the accent once letting go goes there.
 */
export function MonthSwipe({
  month,
  onChange,
  onPeek,
  children,
}: {
  month: string;
  onChange: (month: string) => void;
  /** A swipe towards this month has begun: the time to fetch it. */
  onPeek: (month: string) => void;
  children: ReactNode;
}) {
  const frame = useRef<HTMLDivElement>(null);
  const pane = useRef<HTMLDivElement>(null);
  const timer = useRef<ReturnType<typeof setTimeout> | undefined>(undefined);
  const [peek, setPeek] = useState<{ step: -1 | 1; ready: boolean } | null>(null);
  useEffect(() => () => clearTimeout(timer.current), []);

  const canGo = (step: -1 | 1) => step === -1 || month < currentMonth();
  const place = (x: number, opacity: number, ms: number) => {
    if (!pane.current) return;
    const { style } = pane.current;
    style.transition = ms ? `transform ${ms}ms ${EASE}, opacity ${ms}ms` : 'none';
    style.transform = `translateX(${x}px)`;
    style.opacity = String(opacity);
  };
  const settle = () => {
    place(0, 1, 280);
    setPeek(null);
  };
  const go = (step: -1 | 1) => {
    const width = frame.current?.offsetWidth ?? 0;
    const arrive = () => {
      timer.current = undefined;
      onChange(shiftMonth(month, step));
      setPeek(null);
      if (reducedMotion()) return place(0, 1, 0);
      // The new month comes in from the side it was waiting on.
      place(step * width * 0.4, 0, 0);
      void pane.current?.offsetWidth; // so the next line glides from there
      place(0, 1, 280);
    };
    if (reducedMotion()) return arrive();
    place(-step * width, 0, LEAVE);
    timer.current = setTimeout(arrive, LEAVE);
  };

  useSideSwipe(frame, {
    onMove: (dx) => {
      if (timer.current) return; // still leaving
      const step = dx > 0 ? -1 : 1;
      if (!canGo(step)) {
        place(dx * 0.2, 1, 0); // this month is the last: it gives a little, no more
        setPeek(null);
        return;
      }
      if (peek?.step !== step) onPeek(shiftMonth(month, step));
      const ready = Math.abs(dx) >= COMMIT;
      if (peek?.step !== step || peek.ready !== ready) setPeek({ step, ready });
      place(dx, 1, 0);
    },
    onEnd: (dx, flicked) => {
      if (timer.current) return;
      const step = dx > 0 ? -1 : 1;
      if (canGo(step) && (flicked || Math.abs(dx) >= COMMIT)) go(step);
      else settle();
    },
    onCancel: settle,
  });

  return (
    <div ref={frame} className="relative -mx-4 touch-pan-y overflow-x-clip px-4 md:mx-0 md:px-0">
      {peek && (
        <span
          aria-hidden
          className={cn(
            'absolute top-6 text-sm font-semibold transition-colors',
            peek.step === -1 ? 'left-4' : 'right-4',
            peek.ready ? 'text-primary' : 'text-faint',
          )}
        >
          {formatShortMonth(monthStart(shiftMonth(month, peek.step)))}
        </span>
      )}
      {/* On the ground's colour, so it covers the month's name until it moves off it. */}
      <div
        ref={pane}
        // No transform at rest: it would hold on to anything fixed inside.
        onTransitionEnd={(event) => {
          if (event.target === event.currentTarget && !peek && !timer.current) {
            event.currentTarget.style.transform = '';
          }
        }}
        className="relative bg-background"
      >
        {children}
      </div>
    </div>
  );
}
