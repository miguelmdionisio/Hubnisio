import { type QueryClient, useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { useEffect, useRef } from 'react';
import {
  listAccountsQueryKey,
  listConnectionsOptions,
  listConnectionsQueryKey,
  listTransactionsInfiniteQueryKey,
  listTransactionsQueryKey,
  startConnectionMutation,
} from '@/api/@tanstack/react-query.gen';
import { syncBanks } from '@/api/sdk.gen';
import type { ConnectionOut, ProviderName } from '@/api/types.gen';
import { formatRelative } from '@/lib/format';

const POLL_MS = 3000;
/** How long a queued sync may take to start before the polling gives up on it. */
const QUEUED_MS = 15_000;
let queuedUntil = 0;

/**
 * Ask the banks for what's new, now that the user is looking: on opening the app and on pull to
 * refresh. The API decides which banks are worth it, within their limits. Never fails: the page
 * then shows what the hub already has.
 */
export async function syncBanksNow(queryClient: QueryClient) {
  const { data } = await syncBanks().catch(() => ({ data: undefined }));
  if (!data?.queued) return;
  queuedUntil = Date.now() + QUEUED_MS;
  await queryClient.invalidateQueries({ queryKey: listConnectionsQueryKey() });
}

/** Sync when the page opens, and when the app comes back to it. */
export function useSyncOnOpen() {
  const queryClient = useQueryClient();
  useEffect(() => {
    const sync = () => {
      if (document.visibilityState === 'visible') void syncBanksNow(queryClient);
    };
    sync();
    document.addEventListener('visibilitychange', sync);
    return () => document.removeEventListener('visibilitychange', sync);
  }, [queryClient]);
}

/**
 * The user's bank connections. Polls while a sync is running, or until `pollUntil` (a
 * timestamp: a sync was just queued and hasn't started), and refreshes accounts and
 * transactions whenever a sync finishes.
 */
export function useConnections(pollUntil = 0) {
  const queryClient = useQueryClient();
  const query = useQuery({
    ...listConnectionsOptions(),
    refetchInterval: (current) =>
      current.state.data?.some((connection) => connection.syncing) ||
      Date.now() < Math.max(pollUntil, queuedUntil)
        ? POLL_MS
        : false,
  });

  const syncedAt = query.data
    ?.map((connection) => `${connection.id}:${connection.last_synced_at}`)
    .join(',');
  const previous = useRef(syncedAt);
  useEffect(() => {
    if (syncedAt === undefined) return;
    if (previous.current !== undefined && previous.current !== syncedAt) {
      queryClient.invalidateQueries({ queryKey: listAccountsQueryKey() });
      queryClient.invalidateQueries({ queryKey: listTransactionsInfiniteQueryKey() });
      queryClient.invalidateQueries({ queryKey: listTransactionsQueryKey() });
      queryClient.invalidateQueries({ queryKey: [{ _id: 'getSpendingMonth' }] });
    }
    previous.current = syncedAt;
  }, [syncedAt, queryClient]);

  return query;
}

/** Start linking a bank: on success the browser leaves for the bank's authorization page. */
export function useStartConnection() {
  return useMutation({
    ...startConnectionMutation(),
    onSuccess: (started) => window.location.assign(started.url),
  });
}

/** What a sync error code means, in words. */
export function describeSyncError(code: string, provider: ProviderName = 'enable_banking'): string {
  switch (code) {
    case 'ASPSP_RATE_LIMIT_EXCEEDED':
      return "the bank's daily limit on automatic syncs was reached; it retries in a few hours";
    case 'EXPIRED_SESSION':
    case 'CLOSED_SESSION':
    case 'REVOKED_SESSION':
      return 'the bank ended the consent';
    case 'KEY_REJECTED':
      return 'Trading 212 rejected the API key';
    case 'MISSING_PERMISSION':
      return 'the API key lacks a permission (it needs account data, history and portfolio)';
    case 'RATE_LIMITED':
      return "Trading 212's rate limit was reached; it retries in a few minutes";
    case 'WRONG_ACCOUNT':
      return 'the API key is for another Trading 212 account';
    case 'NETWORK':
      return provider === 'trading212'
        ? "Trading 212 couldn't be reached"
        : "Enable Banking couldn't be reached";
    case 'APPLY_FAILED':
    case 'UNEXPECTED_RESPONSE':
      return "the hub couldn't read the bank's data";
    default:
      return code;
  }
}

/** Syncs run several times a day; a day and a bit without one means something is off. */
const STALE_MS = 26 * 3_600_000;

/** Where a connection's sync stands, in words, and whether it needs a look. */
export function syncState(connection: ConnectionOut): { text: string; attention: boolean } {
  if (connection.status !== 'active') return { text: 'needs reconnecting', attention: true };
  if (connection.syncing) return { text: 'is syncing now', attention: false };
  if (connection.last_error) return { text: 'failed its last sync', attention: true };
  if (!connection.last_synced_at) return { text: "hasn't synced yet", attention: false };
  const stale = Date.now() - Date.parse(connection.last_synced_at) > STALE_MS;
  return {
    text: `synced ${formatRelative(connection.last_synced_at)}`,
    attention: stale,
  };
}
