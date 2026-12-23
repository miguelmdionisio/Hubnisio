import { useMutation, useQueryClient } from '@tanstack/react-query';
import { Link, useNavigate } from '@tanstack/react-router';
import { Landmark, LoaderCircle, RefreshCw, TrendingUp } from 'lucide-react';
import { useState } from 'react';
import {
  deleteConnectionMutation,
  listConnectionsQueryKey,
  syncConnectionMutation,
} from '@/api/@tanstack/react-query.gen';
import type { ConnectionOut } from '@/api/types.gen';
import { PageHeader } from '@/components/app-shell';
import { Alert, AlertDescription, AlertTitle } from '@/components/ui/alert';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import {
  Card,
  CardAction,
  CardContent,
  CardDescription,
  CardFooter,
  CardHeader,
  CardTitle,
} from '@/components/ui/card';
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog';
import { Skeleton } from '@/components/ui/skeleton';
import { errorMessage } from '@/lib/errors';
import { formatRelative } from '@/lib/format';
import { BankPicker } from './bank-picker';
import { BankKeyRow, useBankApp } from './keys';
import { describeSyncError, useConnections, useStartConnection } from './use-connections';

// Consent has to be renewed at the bank; warn this many days ahead.
const RENEWAL_WARNING_DAYS = 14;

export function ConnectionsPage() {
  const [pollUntil, setPollUntil] = useState(0);
  const [linking, setLinking] = useState(false);
  const navigate = useNavigate();
  const bankApp = useBankApp();
  const connections = useConnections(pollUntil);
  // Asking a bank takes the person's own key: the guide starts there.
  const linkBank = () => {
    if (bankApp.data?.app_id === null) void navigate({ to: '/setup/banks' });
    else setLinking(true);
  };

  return (
    <>
      <PageHeader
        title="Bank connections"
        actions={<Button onClick={linkBank}>Link a bank</Button>}
      />
      {connections.isPending && <Skeleton className="h-36 w-full max-w-xl" />}
      {connections.isError && (
        <Alert variant="destructive">
          <AlertTitle>Couldn't load connections</AlertTitle>
          <AlertDescription>{errorMessage(connections.error)}</AlertDescription>
        </Alert>
      )}
      {connections.data?.length === 0 && (
        <Card className="max-w-xl">
          <CardHeader>
            <CardTitle>No banks linked yet</CardTitle>
            <CardDescription>
              Link a bank to bring in its accounts, balances and transactions. On the first sync the
              hub fetches as much history as the bank allows.
            </CardDescription>
          </CardHeader>
          <CardFooter>
            <Button onClick={linkBank}>Link a bank</Button>
          </CardFooter>
        </Card>
      )}
      <div className="grid gap-4 xl:grid-cols-2">
        {connections.data?.map((connection) => (
          <ConnectionCard
            key={connection.id}
            connection={connection}
            onSyncQueued={() => setPollUntil(Date.now() + 60_000)}
          />
        ))}
      </div>
      <BankKeyRow />
      {connections.data && !connections.data.some((one) => one.provider === 'trading212') && (
        <Button className="mt-2" variant="secondary" asChild>
          <Link to="/setup/trading212">
            <TrendingUp aria-hidden />
            Link Trading 212
          </Link>
        </Button>
      )}
      <LinkBankDialog open={linking} onOpenChange={setLinking} />
    </>
  );
}

function ConnectionCard({
  connection,
  onSyncQueued,
}: {
  connection: ConnectionOut;
  onSyncQueued: () => void;
}) {
  const queryClient = useQueryClient();
  const [confirming, setConfirming] = useState(false);
  const sync = useMutation({ ...syncConnectionMutation(), onSuccess: onSyncQueued });
  const relink = useStartConnection();
  const disconnect = useMutation({
    ...deleteConnectionMutation(),
    onSuccess: () => {
      setConfirming(false);
      queryClient.invalidateQueries({ queryKey: listConnectionsQueryKey() });
    },
  });

  const broker = connection.provider === 'trading212';
  const country = connection.institution_country;
  const expired = connection.status === 'expired';
  const expiresSoon =
    !expired && connection.days_left !== null && connection.days_left <= RENEWAL_WARNING_DAYS;
  const accounts = connection.account_ids.length;
  const Icon = broker ? TrendingUp : Landmark;

  return (
    <Card>
      <CardHeader>
        <CardTitle className="flex items-center gap-2">
          <Icon className="size-4 text-muted-foreground" aria-hidden />
          {connection.institution_name}
        </CardTitle>
        <CardDescription>
          {accounts} {accounts === 1 ? 'account' : 'accounts'}
          {connection.days_left !== null &&
            !expired &&
            ` · consent valid for ${connection.days_left} more days`}
        </CardDescription>
        <CardAction>
          {expired ? (
            <Badge variant="destructive">Needs linking again</Badge>
          ) : connection.syncing ? (
            <Badge variant="secondary">
              <LoaderCircle className="animate-spin" aria-hidden />
              Syncing
            </Badge>
          ) : (
            <Badge variant="outline">Active</Badge>
          )}
        </CardAction>
      </CardHeader>
      <CardContent className="space-y-1 text-sm">
        <p className="text-muted-foreground">
          {connection.last_synced_at
            ? `Last synced ${formatRelative(connection.last_synced_at)}.`
            : 'Not synced yet.'}
        </p>
        {!broker && accounts === 0 && !expired && <NoAccounts />}
        {connection.last_error && (
          <p className="text-destructive">
            The last sync failed: {describeSyncError(connection.last_error, connection.provider)}.
          </p>
        )}
        {expired &&
          (broker ? (
            <p>Trading 212 rejected the API key. Save a new one to keep syncing.</p>
          ) : (
            <p>The bank ended this consent. Link again to keep syncing.</p>
          ))}
        {expiresSoon && (
          <p className="text-destructive">
            The consent ends in {connection.days_left} days. Link again to renew it.
          </p>
        )}
        {sync.data?.queued === false && <p>A sync is already waiting to run.</p>}
        {(sync.isError || relink.isError || disconnect.isError) && (
          <p className="text-destructive">
            {errorMessage(sync.error ?? relink.error ?? disconnect.error)}
          </p>
        )}
      </CardContent>
      <CardFooter className="gap-2">
        {(expired || expiresSoon || accounts === 0) && !broker && country && (
          <Button
            disabled={relink.isPending}
            onClick={() =>
              relink.mutate({ body: { institution_name: connection.institution_name, country } })
            }
          >
            Link again
          </Button>
        )}
        {broker && (
          <Button variant={expired ? 'default' : 'outline'} asChild>
            <Link to="/setup/trading212">New key</Link>
          </Button>
        )}
        {!expired && (
          <Button
            variant="outline"
            disabled={connection.syncing || sync.isPending}
            onClick={() => sync.mutate({ path: { connection_id: connection.id } })}
          >
            <RefreshCw aria-hidden />
            Sync now
          </Button>
        )}
        <Button variant="ghost" onClick={() => setConfirming(true)}>
          Disconnect
        </Button>
      </CardFooter>

      <Dialog open={confirming} onOpenChange={setConfirming}>
        <DialogContent>
          <DialogHeader>
            <DialogTitle>Disconnect {connection.institution_name}?</DialogTitle>
            <DialogDescription>
              {broker
                ? 'The hub stops syncing. The account and the history already fetched stay. Delete the API key in Trading 212 too.'
                : 'The hub stops syncing and asks the bank to end the consent. The accounts and the history already fetched stay.'}
            </DialogDescription>
          </DialogHeader>
          <DialogFooter>
            <Button variant="outline" onClick={() => setConfirming(false)}>
              Cancel
            </Button>
            <Button
              variant="destructive"
              disabled={disconnect.isPending}
              onClick={() => disconnect.mutate({ path: { connection_id: connection.id } })}
            >
              Disconnect
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </Card>
  );
}

function LinkBankDialog({
  open,
  onOpenChange,
}: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
}) {
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent>
        <DialogHeader>
          <DialogTitle>Link a bank</DialogTitle>
          <DialogDescription>
            You'll approve access in your bank's app, then come back here.
          </DialogDescription>
        </DialogHeader>
        <BankPicker />
      </DialogContent>
    </Dialog>
  );
}

/** Enable Banking leaves out the accounts that weren't added to the person's application. */
export function NoAccounts() {
  return (
    <p className="text-destructive">
      No accounts came through. Add them to your application at Enable Banking (
      <Link to="/setup/banks" className="underline underline-offset-4">
        step 3
      </Link>
      ), then link this bank again.
    </p>
  );
}
