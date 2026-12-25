import { useEffect, useState } from 'react';
import { Button } from '@/components/ui/button';
import { cn } from '@/lib/utils';

const ASKS_FOR_MS = 4000;

/** For what can't be undone: the first tap asks, the second does it. */
export function ConfirmButton({
  label,
  question,
  disabled,
  onConfirm,
  className,
}: {
  label: string;
  question: string; // "Remove it?", in place of the label once tapped
  disabled?: boolean;
  onConfirm: () => void;
  className?: string;
}) {
  const [asking, setAsking] = useState(false);
  useEffect(() => {
    if (!asking) return;
    const timer = setTimeout(() => setAsking(false), ASKS_FOR_MS);
    return () => clearTimeout(timer);
  }, [asking]);
  return (
    <Button
      type="button"
      variant={asking ? 'destructive' : 'ghost'}
      className={cn(!asking && 'text-destructive', className)}
      disabled={disabled}
      onBlur={() => setAsking(false)}
      onClick={() => (asking ? onConfirm() : setAsking(true))}
    >
      <span aria-live="polite">{asking ? question : label}</span>
    </Button>
  );
}
