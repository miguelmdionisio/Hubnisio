import { useQueryClient } from '@tanstack/react-query';
import { useNavigate, useRouterState } from '@tanstack/react-router';
import { useState } from 'react';
import { getEnrolOptions, verifyEnrol } from '@/api/sdk.gen';
import { Button } from '@/components/ui/button';
import { errorMessage } from '@/lib/errors';
import { createPasskey, passkeyError, passkeysSupported } from '@/lib/passkeys';
import { nothingLinked } from '../setup/setup';
import { AuthFrame } from './frame';

/**
 * Where `cli enrol-link` points. The token follows "#", which the browser never sends to a
 * server, so it stays out of logs.
 */
export function EnrolPage() {
  const token = useRouterState({ select: (state) => state.location.hash });
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string>();

  const enrol = async () => {
    setBusy(true);
    setError(undefined);
    try {
      const { data } = await getEnrolOptions({ body: { token }, throwOnError: true });
      const credential = await createPasskey(data.options);
      await verifyEnrol({
        body: { token, challenge_id: data.challenge_id, credential },
        throwOnError: true,
      });
      queryClient.clear();
      // Replaced, so the used link doesn't stay in the history.
      await navigate({
        to: (await nothingLinked(queryClient)) ? '/setup' : '/',
        replace: true,
      });
    } catch (caught) {
      setError(passkeyError(caught, errorMessage));
      setBusy(false);
    }
  };

  return (
    <AuthFrame title="Add a passkey">
      {!token ? (
        <p className="text-sm text-muted-foreground">Open the whole link from the hub.</p>
      ) : passkeysSupported() ? (
        <Button className="w-full" onClick={() => void enrol()} disabled={busy}>
          Create passkey
        </Button>
      ) : (
        <p className="text-sm text-muted-foreground">This browser doesn’t support passkeys.</p>
      )}
      {error && (
        <p role="alert" className="text-[13px] text-destructive">
          {error}
        </p>
      )}
    </AuthFrame>
  );
}
