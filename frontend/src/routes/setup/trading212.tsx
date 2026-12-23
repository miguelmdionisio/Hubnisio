import { useMutation, useQueryClient } from '@tanstack/react-query';
import { Link } from '@tanstack/react-router';
import { useState } from 'react';
import { linkTrading212Mutation, listConnectionsQueryKey } from '@/api/@tanstack/react-query.gen';
import { KeyField, KeyForm } from '@/components/key-form';
import { Button } from '@/components/ui/button';
import { describeSyncError, useConnections } from '@/routes/finance/use-connections';
import { Done, Fields, Guide, Step, Working } from './guide';

const POLL_AFTER_SAVE_MS = 5 * 60_000;

/** Steps from Trading 212's help centre ("Trading 212 API key"), read in December 2026. */
export function Trading212Guide() {
  const queryClient = useQueryClient();
  const [pollUntil, setPollUntil] = useState(0);
  const [key, setKey] = useState('');
  const [secret, setSecret] = useState('');
  const [replacing, setReplacing] = useState(false);
  const connections = useConnections(pollUntil);
  const linked = connections.data?.find((one) => one.provider === 'trading212');
  const works = linked?.status === 'active' && !replacing;
  const save = useMutation({
    ...linkTrading212Mutation(),
    onSuccess: async () => {
      // The key doesn't outlive the form.
      setKey('');
      setSecret('');
      setPollUntil(Date.now() + POLL_AFTER_SAVE_MS);
      await queryClient.invalidateQueries({ queryKey: listConnectionsQueryKey() });
      setReplacing(false);
    },
  });
  return (
    <Guide title="Link Trading 212">
      <Step number={1} title="Make a key in Trading 212">
        <p>
          In its app, open the ☰ menu, then Settings, API (Beta), Generate API key. This works for
          Invest and Stocks ISA accounts.
        </p>
        <Fields
          items={[
            ['Permissions', 'Only Account data, History, Portfolio and Metadata'],
            ['IP access', 'Unrestricted'],
          ]}
        />
        <p>Leave out everything about orders, so the key can read but never trade.</p>
      </Step>
      <Step number={2} title="Paste it here">
        {works ? (
          <div className="flex flex-wrap items-center justify-between gap-2">
            <Done>Linked</Done>
            <Button variant="ghost" onClick={() => setReplacing(true)}>
              New key
            </Button>
          </div>
        ) : (
          <>
            <p>Trading 212 shows the secret only once.</p>
            <KeyForm
              label="Trading 212 key"
              error={save.error}
              pending={save.isPending}
              onSave={() => save.mutate({ body: { key, secret } })}
            >
              <KeyField label="API key" value={key} onChange={setKey} />
              <KeyField label="API secret" value={secret} onChange={setSecret} />
            </KeyForm>
          </>
        )}
      </Step>
      {works && linked && (
        <Step number={3} title="Your history">
          {linked.last_error && !linked.syncing ? (
            <p className="text-destructive">
              The last sync failed: {describeSyncError(linked.last_error, 'trading212')}.
            </p>
          ) : linked.last_synced_at ? (
            <>
              <Done>It’s in</Done>
              <Button asChild>
                <Link to="/finance/investments">See investments</Link>
              </Button>
            </>
          ) : (
            <Working>Fetching it. You can leave this page.</Working>
          )}
        </Step>
      )}
    </Guide>
  );
}
