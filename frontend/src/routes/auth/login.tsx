import { useQueryClient } from '@tanstack/react-query';
import { useRouter, useSearch } from '@tanstack/react-router';
import { useState } from 'react';
import { getLoginOptions, verifyLogin } from '@/api/sdk.gen';
import { Button } from '@/components/ui/button';
import { errorMessage } from '@/lib/errors';
import { getPasskey, passkeyError, passkeysSupported } from '@/lib/passkeys';
import { AuthFrame } from './frame';

export type LoginSearch = { next?: string };

export function validateLoginSearch(search: Record<string, unknown>): LoginSearch {
  return typeof search.next === 'string' ? { next: search.next } : {};
}

/**
 * Only a path inside the app, never another site. Checked where it's used: the router keeps the
 * raw parameter beside the validated one.
 */
export function inApp(path: string | undefined): string {
  return path && /^\/(?![/\\])[^\t\n\r]*$/.test(path) ? path : '/';
}

export function LoginPage() {
  const { next } = useSearch({ from: '/login' });
  const router = useRouter();
  const queryClient = useQueryClient();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string>();

  const signIn = async () => {
    setBusy(true);
    setError(undefined);
    try {
      const { data } = await getLoginOptions({ throwOnError: true });
      const credential = await getPasskey(data.options);
      await verifyLogin({
        body: { challenge_id: data.challenge_id, credential },
        throwOnError: true,
      });
      queryClient.clear();
      // The history takes a whole address: what follows "?" matters when a bank sent us here.
      router.history.replace(inApp(next));
    } catch (caught) {
      setError(passkeyError(caught, errorMessage));
      setBusy(false);
    }
  };

  return (
    <AuthFrame title="Hubnisio">
      {passkeysSupported() ? (
        <Button className="w-full" onClick={() => void signIn()} disabled={busy}>
          Sign in with passkey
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
