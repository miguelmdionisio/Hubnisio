import type { ReactNode } from 'react';
import { cn } from '@/lib/utils';
import { rowClass } from './transaction-rows';

/** A row that opens its details: chip, name and a line, and an amount with a line. */
export function MoneyRow({
  chip,
  title,
  sub,
  value,
  note,
  tone,
  onClick,
}: {
  chip: ReactNode;
  title: string;
  sub?: ReactNode;
  value: ReactNode;
  note?: ReactNode;
  tone?: 'good' | 'bad';
  onClick: () => void;
}) {
  return (
    <button type="button" className={rowClass} onClick={onClick}>
      {chip}
      <span className="min-w-0">
        <span className="block truncate text-[15px] font-semibold">{title}</span>
        {sub && <span className="block truncate text-[13px] text-muted-foreground">{sub}</span>}
      </span>
      <span className="text-right text-[15px] font-[650] tabular-nums">
        {value}
        {note && (
          <span
            className={cn(
              'block text-[13px] font-medium text-muted-foreground',
              tone === 'good' && 'text-good',
              tone === 'bad' && 'text-destructive',
            )}
          >
            {note}
          </span>
        )}
      </span>
    </button>
  );
}
