import type { LucideIcon } from 'lucide-react';
import { type ReactNode, useRef, useState } from 'react';
import { useSideSwipe } from '@/lib/side-swipe';
import { cn } from '@/lib/utils';

export type SwipeAction = { label: string; icon: LucideIcon; tone: string; run: () => void };

const COMMIT = 76; // px for the action to happen on letting go

/** How far the row moves: with the finger up to the mark, then held back; hardly, with no action. */
function reach(dx: number, action: SwipeAction | undefined): number {
  const far = Math.abs(dx);
  const x = !action ? far * 0.12 : far <= COMMIT ? far : COMMIT + (far - COMMIT) * 0.35;
  return Math.sign(dx) * x;
}

/**
 * A row to swipe sideways on a touch screen: `left` happens on swiping it to the left, `right`
 * to the right. The action shows behind the row and fills in once letting go does it. A
 * shortcut only: whatever it does must also be reachable by tapping.
 */
export function SwipeRow({
  left,
  right,
  children,
}: {
  left?: SwipeAction;
  right?: SwipeAction;
  children: ReactNode;
}) {
  const frame = useRef<HTMLDivElement>(null);
  const row = useRef<HTMLDivElement>(null);
  const [shown, setShown] = useState<{ side: 'left' | 'right'; ready: boolean } | null>(null);

  const place = (x: number, glide: boolean) => {
    if (!row.current) return;
    row.current.style.transition = glide
      ? 'transform 0.28s cubic-bezier(0.2, 0.9, 0.3, 1)'
      : 'none';
    row.current.style.transform = `translateX(${x}px)`;
  };
  const actionFor = (dx: number) => (dx < 0 ? left : right);

  useSideSwipe(frame, {
    onMove: (dx) => {
      const side = dx < 0 ? 'left' : 'right';
      const ready = Math.abs(dx) >= COMMIT;
      if (shown?.side !== side || shown.ready !== ready) setShown({ side, ready });
      place(reach(dx, actionFor(dx)), false);
    },
    onEnd: (dx, flicked) => {
      place(0, true);
      // Too little to glide back: nothing would say it's over.
      setShown((now) => (now && Math.abs(dx) > 8 ? { ...now, ready: false } : null));
      if (flicked || Math.abs(dx) >= COMMIT) actionFor(dx)?.run();
    },
    onCancel: () => place(0, true),
  });

  const action = shown && (shown.side === 'left' ? left : right);
  return (
    <div
      ref={frame}
      data-swiping={shown !== null || undefined}
      className={cn('relative touch-pan-y rounded-[14px]', shown && 'overflow-hidden')}
    >
      {action && (
        <div
          aria-hidden
          className={cn(
            'absolute inset-0 flex items-center text-[11.5px] font-semibold transition-colors duration-150',
            shown.side === 'left' ? 'justify-end' : 'justify-start',
            shown.ready ? action.tone : 'bg-surface-2 text-muted-foreground',
          )}
        >
          {/* As wide as the row uncovers at the mark, so nothing is cut off. */}
          <span className="flex w-[76px] flex-col items-center gap-0.5">
            <action.icon className="size-[18px]" />
            {action.label}
          </span>
        </div>
      )}
      <div
        ref={row}
        // Back in place: the action behind it goes, and the row is plain again.
        onTransitionEnd={(event) => {
          if (event.target !== row.current || event.propertyName !== 'transform') return;
          event.currentTarget.style.transform = '';
          setShown(null);
        }}
        className={cn('relative', shown && 'bg-surface')}
      >
        {children}
      </div>
    </div>
  );
}
