import { useState } from 'react';
import { Button } from '@/components/ui/button';

export function CopyButton({ text, label = 'Copy' }: { text: string; label?: string }) {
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
    <Button type="button" onClick={() => void copy()}>
      {copied === text ? 'Copied' : label}
    </Button>
  );
}
