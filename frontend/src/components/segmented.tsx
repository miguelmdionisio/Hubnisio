import type { LucideIcon } from 'lucide-react';
import { useLayoutEffect, useRef, useState } from 'react';
import { SLIDE_ITEM, useSlideAlong } from '@/lib/slide-along';
import { cn } from '@/lib/utils';

export type SegmentedOption<T extends string> = {
  value: T;
  label: string;
  /** Shown instead of the label, which then names the button for screen readers. */
  icon?: LucideIcon;
  title?: string;
};

/**
 * A pill of mutually exclusive buttons, such as the theme. The chosen one's fill glides from one
 * to the next, and follows a finger sliding along.
 */
export function Segmented<T extends string>({
  label,
  options,
  value,
  onChange,
  className,
}: {
  label: string;
  options: SegmentedOption<T>[];
  value: T;
  onChange: (value: T) => void;
  className?: string;
}) {
  const track = useRef<HTMLFieldSetElement>(null);
  const thumb = useRef<HTMLSpanElement>(null);
  const [aimed, setAimed] = useState<number | null>(null);
  const chosen = options.findIndex((option) => option.value === value);
  const lit = aimed ?? chosen;

  // The fill sits under the lit button, whose width depends on its label. The first placing, and
  // one after a resize, don't glide. No list of dependencies: any render may move the buttons.
  useLayoutEffect(() => {
    const place = (glide: boolean) => {
      const fill = thumb.current;
      const button = track.current?.querySelectorAll<HTMLElement>(`[${SLIDE_ITEM}]`)[lit];
      if (!fill) return;
      fill.dataset.glide = String(glide && fill.style.width !== '');
      fill.style.opacity = button ? '1' : '0';
      if (!button) return;
      fill.style.width = `${button.offsetWidth}px`;
      fill.style.transform = `translateX(${button.offsetLeft}px)`;
    };
    place(true);
    if (typeof ResizeObserver === 'undefined' || !track.current) return;
    let first = true; // it reports once on its own, when nothing has changed yet
    const observer = new ResizeObserver(() => {
      if (!first || thumb.current?.style.width === '0px') place(false);
      first = false;
    });
    observer.observe(track.current);
    return () => observer.disconnect();
  });

  useSlideAlong(track, {
    onAim: setAimed,
    onChoose: (index) => {
      const option = options[index];
      if (option && option.value !== value) onChange(option.value);
    },
  });

  return (
    <fieldset
      ref={track}
      aria-label={label}
      data-sliding={aimed !== null || undefined}
      className={cn(
        'relative inline-flex shrink-0 touch-pan-y rounded-full bg-surface p-[3px] text-[13px]',
        className,
      )}
    >
      <span
        ref={thumb}
        aria-hidden
        className="segment-fill absolute top-[3px] left-0 h-7 rounded-full bg-surface-2"
      />
      {options.map((option, index) => {
        const on = option.value === value;
        const Icon = option.icon;
        return (
          <button
            key={option.value}
            type="button"
            aria-pressed={on}
            aria-label={Icon ? option.label : undefined}
            title={option.title ?? (Icon ? option.label : undefined)}
            onClick={() => onChange(option.value)}
            {...{ [SLIDE_ITEM]: '' }}
            className={cn(
              'tap-area relative grid h-7 place-items-center rounded-full [--tap-x:0px] font-medium text-muted-foreground transition-colors hover:text-foreground focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-ring',
              Icon ? 'w-11 md:w-8' : 'min-w-11 px-3 md:min-w-0',
              on && 'font-semibold',
              index === lit && 'text-foreground',
            )}
          >
            {Icon ? <Icon className="size-3.5" aria-hidden /> : option.label}
          </button>
        );
      })}
    </fieldset>
  );
}
