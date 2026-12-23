import { type FormEvent, type ReactNode, useId } from 'react';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { Label } from '@/components/ui/label';
import { errorMessage } from '@/lib/errors';

/** A form for a key to somebody else's service: tried there when saved, and never shown again. */
export function KeyForm({
  label,
  children,
  error,
  pending,
  onSave,
}: {
  label: string;
  children: ReactNode;
  error: unknown;
  pending: boolean;
  onSave: () => void;
}) {
  const submit = (event: FormEvent) => {
    event.preventDefault();
    onSave();
  };
  return (
    <form aria-label={label} onSubmit={submit} className="grid gap-4" autoComplete="off">
      {children}
      {Boolean(error) && (
        <p role="alert" className="text-[13px] break-words text-destructive">
          {errorMessage(error)}
        </p>
      )}
      <Button type="submit" className="w-fit" disabled={pending}>
        {pending ? 'Checking the key…' : 'Check and save'}
      </Button>
    </form>
  );
}

export function KeyField({
  label,
  value,
  onChange,
  type = 'password',
}: {
  label: string;
  value: string;
  onChange: (value: string) => void;
  type?: 'password' | 'text' | 'date';
}) {
  const id = useId();
  return (
    <div className="grid gap-1.5">
      <Label htmlFor={id}>{label}</Label>
      <Input
        id={id}
        type={type}
        value={value}
        onChange={(event) => onChange(event.target.value)}
        autoComplete="off"
        autoCapitalize="none"
        spellCheck={false}
        required
      />
    </div>
  );
}
