import { type RefObject, useEffect, useRef } from 'react';

const SLOP = 6; // px before a touch counts as a slide, not a tap
const STRAY = 90; // px above or below the control where letting go chooses nothing

/** Marks the choices inside a control the finger can slide along. */
export const SLIDE_ITEM = 'data-slide-item';

function nearest(items: Element[], x: number): number {
  let best = 0;
  let distance = Number.POSITIVE_INFINITY;
  items.forEach((item, index) => {
    const box = item.getBoundingClientRect();
    const away = Math.abs(x - (box.left + box.width / 2));
    if (away < distance) {
      best = index;
      distance = away;
    }
  });
  return best;
}

/**
 * Slide a finger along a row of choices, as on an iPhone's own tab bar: `onAim` says which one
 * it's over (null: none any more), `onChoose` which one it was lifted on. A tap stays a tap, so
 * the choices keep their own clicks. `own`: every touch that starts here belongs to the control,
 * so it never scrolls the page, pulls it down or swipes back.
 */
export function useSlideAlong(
  control: RefObject<HTMLElement | null>,
  handlers: { onAim: (index: number | null) => void; onChoose: (index: number) => void },
  { own = false }: { own?: boolean } = {},
) {
  const latest = useRef(handlers);
  latest.current = handlers;

  useEffect(() => {
    const element = control.current;
    if (!element) return;
    let start: { x: number; y: number } | null = null;
    let sliding = false;
    let aimed: number | null = null;
    const items = () => [...element.querySelectorAll(`[${SLIDE_ITEM}]`)];
    const aim = (index: number | null) => {
      if (index === aimed) return;
      aimed = index;
      latest.current.onAim(index);
    };

    const onStart = (event: TouchEvent) => {
      if (own) event.stopPropagation();
      const touch = event.touches[0];
      sliding = false;
      aim(null);
      start = touch && event.touches.length === 1 ? { x: touch.clientX, y: touch.clientY } : null;
    };
    const onMove = (event: TouchEvent) => {
      const touch = event.touches[0];
      if (!start || !touch) return;
      const dx = Math.abs(touch.clientX - start.x);
      const dy = Math.abs(touch.clientY - start.y);
      if (!sliding) {
        if (dx < SLOP && dy < SLOP) return;
        if (dy > dx) {
          // Up or down: the page's to scroll, unless the control keeps its touches.
          if (!own) start = null;
          return;
        }
        sliding = true;
      }
      if (event.cancelable) event.preventDefault();
      event.stopPropagation();
      aim(dy > STRAY ? null : nearest(items(), touch.clientX));
    };
    const onEnd = (event: TouchEvent) => {
      const chosen = sliding ? aimed : null;
      if (sliding && event.cancelable) event.preventDefault(); // no click on top of it
      start = null;
      sliding = false;
      if (chosen !== null) latest.current.onChoose(chosen);
      aim(null);
    };
    const onCancel = () => {
      start = null;
      sliding = false;
      aim(null);
    };

    element.addEventListener('touchstart', onStart, { passive: true });
    element.addEventListener('touchmove', onMove, { passive: false });
    element.addEventListener('touchend', onEnd, { passive: false });
    element.addEventListener('touchcancel', onCancel);
    return () => {
      element.removeEventListener('touchstart', onStart);
      element.removeEventListener('touchmove', onMove);
      element.removeEventListener('touchend', onEnd);
      element.removeEventListener('touchcancel', onCancel);
    };
  }, [control, own]);
}
