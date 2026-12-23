import type { ReactNode } from 'react';
import { cn } from '@/lib/utils';

/**
 * The figure a page opens on: its name, the amount, and one line. Centred on the phone, as
 * Overview's balance; at the left on the desktop, where the page is wide.
 */
export function Headline({
  name,
  detail,
  amounts,
  bad,
  className,
  children,
}: {
  name?: string;
  detail?: string;
  amounts: string[]; // one per currency
  bad?: boolean;
  className?: string;
  children?: ReactNode;
}) {
  return (
    <div className={cn('pt-3 pb-4 text-center md:text-left', className)}>
      {name && (
        <h2 className="truncate text-[15px] font-semibold">
          {name}
          {detail && <span className="font-normal text-muted-foreground"> · {detail}</span>}
        </h2>
      )}
      {amounts.map((amount) => (
        <strong
          key={amount}
          className={cn(
            'block py-1 text-[44px] leading-[1.15] font-bold tracking-[-0.03em] tabular-nums',
            bad && 'text-destructive',
          )}
        >
          {amount}
        </strong>
      ))}
      {children && (
        <div className="flex flex-wrap items-center justify-center gap-x-1.5 gap-y-1 text-[13px] text-muted-foreground tabular-nums md:justify-start">
          {children}
        </div>
      )}
    </div>
  );
}
