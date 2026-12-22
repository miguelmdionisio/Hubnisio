/**
 * WebAuthn in the browser: the hub sends options as JSON (binary as base64url) and wants the
 * answer the same way. Written out because Safari's own JSON helpers are recent.
 */
import { getReauthOptions, verifyReauth } from '@/api/sdk.gen';

type Json = Record<string, unknown>;
type Descriptor = { id: string; type: 'public-key'; transports?: AuthenticatorTransport[] };

export function fromBase64Url(text: string): Uint8Array<ArrayBuffer> {
  const binary = atob(text.replaceAll('-', '+').replaceAll('_', '/'));
  return Uint8Array.from(binary, (char) => char.charCodeAt(0));
}

export function toBase64Url(buffer: ArrayBuffer): string {
  const binary = String.fromCharCode(...new Uint8Array(buffer));
  return btoa(binary).replaceAll('+', '-').replaceAll('/', '_').replaceAll('=', '');
}

const descriptors = (list: unknown) =>
  (list as Descriptor[] | undefined)?.map((item) => ({ ...item, id: fromBase64Url(item.id) }));

export const passkeysSupported = () => Boolean(window.PublicKeyCredential);

/** Make a new passkey on this device. */
export async function createPasskey(options: Json): Promise<Json> {
  const json = options as unknown as Omit<PublicKeyCredentialCreationOptions, 'challenge'> & {
    challenge: string;
    user: { id: string; name: string; displayName: string };
    excludeCredentials?: Descriptor[];
  };
  const credential = (await navigator.credentials.create({
    publicKey: {
      ...json,
      challenge: fromBase64Url(json.challenge),
      user: { ...json.user, id: fromBase64Url(json.user.id) },
      excludeCredentials: descriptors(json.excludeCredentials),
    },
  })) as PublicKeyCredential;
  const response = credential.response as AuthenticatorAttestationResponse;
  return {
    id: credential.id,
    rawId: toBase64Url(credential.rawId),
    type: credential.type,
    response: {
      clientDataJSON: toBase64Url(response.clientDataJSON),
      attestationObject: toBase64Url(response.attestationObject),
    },
  };
}

/** Sign the hub's challenge with a passkey of this device. */
export async function getPasskey(options: Json): Promise<Json> {
  const json = options as unknown as Omit<PublicKeyCredentialRequestOptions, 'challenge'> & {
    challenge: string;
    allowCredentials?: Descriptor[];
  };
  const credential = (await navigator.credentials.get({
    publicKey: {
      ...json,
      challenge: fromBase64Url(json.challenge),
      allowCredentials: descriptors(json.allowCredentials),
    },
  })) as PublicKeyCredential;
  const response = credential.response as AuthenticatorAssertionResponse;
  return {
    id: credential.id,
    rawId: toBase64Url(credential.rawId),
    type: credential.type,
    response: {
      clientDataJSON: toBase64Url(response.clientDataJSON),
      authenticatorData: toBase64Url(response.authenticatorData),
      signature: toBase64Url(response.signature),
    },
  };
}

/** Confirm it's still the member at this device. */
export async function confirmPasskey(): Promise<void> {
  const { data } = await getReauthOptions({ throwOnError: true });
  const credential = await getPasskey(data.options);
  await verifyReauth({
    body: { challenge_id: data.challenge_id, credential },
    throwOnError: true,
  });
}

/** A readable message for a ceremony the browser gave up on. */
export function passkeyError(error: unknown, fallback: (error: unknown) => string): string {
  if (error instanceof DOMException) {
    return error.name === 'InvalidStateError'
      ? 'This device already has a passkey for the hub.'
      : 'The passkey was cancelled.';
  }
  return fallback(error);
}
