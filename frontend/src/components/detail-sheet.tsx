import { type ReactNode, useRef } from 'react';
import { Sheet, SheetContent, SheetDescription, SheetTitle } from '@/components/ui/sheet';
import { useIsDesktop } from '@/lib/media';
import { cn } from '@/lib/utils';

/** Where the focus goes: into the sheet itself, then back to what opened it. A ring on the first
 * action would look like a choice, and a field would open the phone's keyboard over the sheet. */
export function useSheetFocus() {
  const opener = useRef<Element | null>(null);
  return {
    onOpenAutoFocus: (event: Event) => {
      event.preventDefault();
      opener.current = document.activeElement;
      (event.currentTarget as HTMLElement | null)?.focus();
    },
    onCloseAutoFocus: (event: Event) => {
      event.preventDefault();
      const from = opener.current;
      if (from instanceof HTMLElement && from.isConnected) from.focus({ preventScroll: true });
    },
  };
}

/** The sheet's edge, shape and focus: from the bottom on the phone, at the side on the desktop. */
export function useSheetSide() {
  const desktop = useIsDesktop();
  const focus = useSheetFocus();
  return {
    side: desktop ? ('right' as const) : ('bottom' as const),
    ...focus,
    className: cn(
      'overflow-y-auto bg-background shadow-pop outline-none',
      desktop
        ? 'w-full sm:max-w-[400px]'
        : 'max-h-[88dvh] rounded-t-[22px] border-0 pb-[env(safe-area-inset-bottom)]',
    ),
  };
}

/** What a tapped row opens: its name, a line under it, then facts and actions. */
export function DetailSheet({
  open,
  title,
  description,
  onClose,
  children,
}: {
  open: boolean;
  title: ReactNode;
  description: ReactNode;
  onClose: () => void;
  children: ReactNode;
}) {
  const { className, ...sheet } = useSheetSide();
  return (
    <Sheet open={open} onOpenChange={(next) => !next && onClose()}>
      <SheetContent {...sheet} className={cn('gap-0', className)}>
        <div className="space-y-5 px-[22px] pt-6 pb-6 text-sm">
          <div>
            <SheetTitle className="pr-8 text-[17px] font-[650]">{title}</SheetTitle>
            <SheetDescription className="text-muted-foreground tabular-nums">
              {description}
            </SheetDescription>
          </div>
          {children}
        </div>
      </SheetContent>
    </Sheet>
  );
}

/** Label and value, one per line; the ones without a value are left out. */
export function Facts({ items }: { items: [label: string, value: ReactNode][] }) {
  return (
    <dl className="space-y-2.5">
      {items
        .filter(([, value]) => value !== null && value !== undefined)
        .map(([label, value]) => (
          <div key={label} className="flex justify-between gap-4">
            <dt className="text-muted-foreground">{label}</dt>
            <dd className="min-w-0 text-right font-semibold tabular-nums">{value}</dd>
          </div>
        ))}
    </dl>
  );
}
