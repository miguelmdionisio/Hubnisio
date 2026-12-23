import { type RefObject, useLayoutEffect } from 'react';
import { useIsDesktop } from '@/lib/media';
import { cn } from '@/lib/utils';

export type AccountSlide = {
  id: string;
  name: string;
  detail: string; // the bank, or who it's shared with
  amounts: string[]; // formatted; more than one when "All accounts" spans currencies
  note: string; // how fresh the balance is
};

/** Bring the phone's pager to one slide, at once. Does nothing on the desktop, which has none. */
export function showSlide(pager: HTMLElement | null, index: number) {
  if (pager) pager.scrollLeft = index * pager.clientWidth;
}

/**
 * How much money there is, one account at a time: on the phone a swipe goes to the next
 * account, on the desktop they sit side by side. The rest of the page follows the one shown.
 */
export function AccountPager({
  pager,
  slides,
  index,
  onChange,
}: {
  pager: RefObject<HTMLElement | null>;
  slides: AccountSlide[];
  index: number;
  onChange: (index: number) => void; // the phone's pager has already moved there
}) {
  const desktop = useIsDesktop();
  // Where it was when the page was left, and again if the accounts change under it. A swipe
  // changes `index` too, but has moved the pager already: following it would fight the finger.
  // biome-ignore lint/correctness/useExhaustiveDependencies: see above
  useLayoutEffect(() => showSlide(pager.current, index), [desktop, slides.length]);

  if (desktop) {
    return (
      <fieldset className="grid grid-cols-[repeat(auto-fit,minmax(170px,1fr))] gap-1">
        <legend className="sr-only">Accounts</legend>
        {slides.map((slide, i) => (
          <button
            key={slide.id}
            type="button"
            aria-pressed={i === index}
            onClick={() => onChange(i)}
            className={cn(
              'min-w-0 rounded-xl px-3.5 py-3 text-left transition-colors hover:bg-surface',
              i === index && 'bg-surface',
            )}
          >
            <span className="block truncate text-[13px] font-semibold text-muted-foreground">
              {slide.name}
            </span>
            {slide.amounts.map((amount) => (
              <strong
                key={amount}
                className={cn(
                  'block font-bold tracking-[-0.02em] tabular-nums',
                  i === index ? 'text-3xl' : 'text-xl leading-9 text-muted-foreground',
                )}
              >
                {amount}
              </strong>
            ))}
            <span className="block truncate text-[13px] text-muted-foreground">{slide.note}</span>
          </button>
        ))}
      </fieldset>
    );
  }

  const move = (to: number) => {
    if (!slides[to]) return;
    showSlide(pager.current, to);
    onChange(to);
  };
  return (
    <div>
      <section
        ref={pager}
        aria-label="Accounts"
        // biome-ignore lint/a11y/noNoninteractiveTabindex: it scrolls, so the keyboard needs it
        tabIndex={0}
        onKeyDown={(event) => {
          if (event.key !== 'ArrowRight' && event.key !== 'ArrowLeft') return;
          event.preventDefault();
          move(index + (event.key === 'ArrowRight' ? 1 : -1));
        }}
        onScroll={({ currentTarget }) => {
          const at = Math.round(currentTarget.scrollLeft / (currentTarget.clientWidth || 1));
          if (at !== index && slides[at]) onChange(at);
        }}
        className="-mx-4 flex snap-x snap-mandatory overflow-x-auto overscroll-x-contain [scrollbar-width:none] [&::-webkit-scrollbar]:hidden"
      >
        {slides.map((slide) => (
          <div
            key={slide.id}
            className="w-full shrink-0 snap-center snap-always px-4 pt-3 pb-4 text-center"
          >
            <h2 className="truncate text-[15px] font-semibold">
              {slide.name}
              <span className="font-normal text-muted-foreground"> · {slide.detail}</span>
            </h2>
            {slide.amounts.map((amount) => (
              <strong
                key={amount}
                className="block py-1 text-[44px] leading-[1.15] font-bold tracking-[-0.03em] tabular-nums"
              >
                {amount}
              </strong>
            ))}
            <p className="text-[13px] text-muted-foreground">{slide.note}</p>
          </div>
        ))}
      </section>
      <div aria-hidden className="flex justify-center gap-1.5">
        {slides.map((slide, i) => (
          <i
            key={slide.id}
            className={cn(
              'size-1.5 rounded-full transition-colors',
              i === index ? 'bg-foreground' : 'bg-surface-2',
            )}
          />
        ))}
      </div>
    </div>
  );
}
