import { useState } from 'react';
import { Button } from '@/components/ui/button';

export function CopyButton({
  text,
  label = 'Copy',
  variant,
}: {
  text: string;
  label?: string;
  variant?: 'secondary';
}) {
  const [copied, setCopied] = useState<string>();
  const copy = async () => {
    try {
      await navigator.clipboard.writeText(text);
      setCopied(text);
    } catch {
      // Not allowed here: the text beside it can still be copied by hand.
    }
  };
  return (
    <Button type="button" variant={variant} onClick={() => void copy()}>
      {copied === text ? 'Copied' : label}
    </Button>
  );
}
