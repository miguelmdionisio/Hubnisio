/**
 * What every API call needs for passkey login (M5): a 401 sends the app to the sign-in page, and
 * a request the hub wants confirmed (passkey changes, linking a bank, deleting an account) asks
 * for the passkey and is then sent again.
 */
import { client } from '@/api/client.gen';

const REAUTH_HEADER = 'x-hubnisio-reauth';

type Listener = () => void;
let onSignedOut: Listener | undefined;
let confirm: (() => Promise<boolean>) | undefined;

/** The app shell's: go to the sign-in page. */
export function handleSignedOut(listener: Listener | undefined) {
  onSignedOut = listener;
}

/** The "Confirm it's you" dialog's: ask for the passkey; false when the member gives up. */
export function handleReauth(listener: (() => Promise<boolean>) | undefined) {
  confirm = listener;
}

async function authFetch(input: RequestInfo | URL, init?: RequestInit): Promise<Response> {
  const request = new Request(input, init);
  // A body can be read once: keep a copy to send again.
  const again = request.clone();
  const response = await fetch(request);
  if (response.status === 401) onSignedOut?.();
  if (response.status === 403 && response.headers.has(REAUTH_HEADER) && (await confirm?.())) {
    return fetch(again);
  }
  return response;
}

client.setConfig({ fetch: authFetch as typeof fetch });
