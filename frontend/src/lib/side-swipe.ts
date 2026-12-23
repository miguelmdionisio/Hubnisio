import { type RefObject, useEffect, useRef } from 'react';

const SLOP = 6; // px before a touch is read as sideways or not; iOS starts scrolling at about 10
const EDGE = 24; // px at the left edge that belong to the swipe back (edge-swipe-back.tsx)
const FLICK = 0.5; // px per ms: a quick flick counts without going the whole way
const FLICK_MIN = 30; // px a flick still has to cover

export type SideSwipe = {
  /** The finger went sideways: the swipe is on. */
  onBegin?: () => void;
  /** How far sideways, in px; negative to the left. */
  onMove: (dx: number) => void;
  /** Let go. `flicked`: it was quick enough to count, however short. */
  onEnd: (dx: number, flicked: boolean) => void;
  onCancel: () => void;
};

/**
 * A finger moving sideways over an element. Up and down stays the page's; once it's sideways the
 * page neither scrolls nor pulls down, elements around this one don't see it, and lifting the
 * finger isn't a click. The element needs `touch-pan-y`.
 */
export function useSideSwipe(target: RefObject<HTMLElement | null>, handlers: SideSwipe) {
  const latest = useRef(handlers);
  latest.current = handlers;

  useEffect(() => {
    const element = target.current;
    if (!element) return;
    let start: { x: number; y: number } | null = null;
    let on = false;
    let last = { x: 0, at: 0 };
    let speed = 0;

    const onStart = (event: TouchEvent) => {
      const touch = event.touches[0];
      if (on) latest.current.onCancel(); // a second finger
      on = false;
      speed = 0;
      start =
        touch && event.touches.length === 1 && touch.clientX > EDGE
          ? { x: touch.clientX, y: touch.clientY }
          : null;
    };
    const onMove = (event: TouchEvent) => {
      const touch = event.touches[0];
      if (!start || !touch) return;
      const dx = touch.clientX - start.x;
      const dy = touch.clientY - start.y;
      if (!on) {
        if (Math.abs(dx) < SLOP && Math.abs(dy) < SLOP) return;
        if (Math.abs(dy) >= Math.abs(dx) || !event.cancelable) {
          start = null;
          return;
        }
        on = true;
        last = { x: touch.clientX, at: event.timeStamp };
        latest.current.onBegin?.();
      }
      event.preventDefault();
      event.stopPropagation();
      const passed = event.timeStamp - last.at;
      if (passed > 0) speed = (touch.clientX - last.x) / passed;
      last = { x: touch.clientX, at: event.timeStamp };
      latest.current.onMove(dx);
    };
    const onEnd = (event: TouchEvent) => {
      if (on && start) {
        if (event.cancelable) event.preventDefault(); // no click on top of it
        const dx = last.x - start.x;
        // Held still before letting go: no flick any more.
        const quick = event.timeStamp - last.at < 80 && Math.abs(speed) > FLICK;
        latest.current.onEnd(
          dx,
          quick && Math.sign(speed) === Math.sign(dx) && Math.abs(dx) > FLICK_MIN,
        );
      }
      on = false;
      start = null;
    };
    const onCancel = () => {
      if (on) latest.current.onCancel();
      on = false;
      start = null;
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
  }, [target]);
}
