import { useEffect, useRef, useState } from 'react';
import { Button } from '@/components/ui/button';
import { Dialog, DialogContent, DialogDescription, DialogTitle } from '@/components/ui/dialog';
import { handleReauth } from '@/lib/auth';
import { errorMessage } from '@/lib/errors';
import { confirmPasskey, passkeyError } from '@/lib/passkeys';

/**
 * "Confirm it's you", shown when the hub wants the passkey again. The button gives Safari the
 * tap it needs before it will show Face ID.
 */
export function ReauthDialog() {
  const [open, setOpen] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string>();
  const answer = useRef<(confirmed: boolean) => void>(undefined);

  useEffect(() => {
    handleReauth(
      () =>
        new Promise((resolve) => {
          answer.current?.(false);
          answer.current = resolve;
          setError(undefined);
          setOpen(true);
        }),
    );
    return () => handleReauth(undefined);
  }, []);

  const finish = (confirmed: boolean) => {
    setOpen(false);
    answer.current?.(confirmed);
    answer.current = undefined;
  };

  const confirm = async () => {
    setBusy(true);
    setError(undefined);
    try {
      await confirmPasskey();
      finish(true);
    } catch (caught) {
      setError(passkeyError(caught, errorMessage));
    } finally {
      setBusy(false);
    }
  };

  return (
    <Dialog open={open} onOpenChange={(next) => !next && finish(false)}>
      <DialogContent>
        <DialogTitle>Confirm it’s you</DialogTitle>
        <DialogDescription>This needs your passkey again.</DialogDescription>
        {error && (
          <p role="alert" className="text-[13px] text-destructive">
            {error}
          </p>
        )}
        <Button onClick={() => void confirm()} disabled={busy}>
          Use passkey
        </Button>
      </DialogContent>
    </Dialog>
  );
}
