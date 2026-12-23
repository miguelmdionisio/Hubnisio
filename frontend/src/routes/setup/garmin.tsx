import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Link } from '@tanstack/react-router';
import { useState } from 'react';
import {
  getHealthConnectionOptions,
  getHealthConnectionQueryKey,
  linkGarminMutation,
} from '@/api/@tanstack/react-query.gen';
import { KeyField, KeyForm } from '@/components/key-form';
import { Button } from '@/components/ui/button';
import { daysUntil } from '@/routes/health/garmin/garmin';
import { Done, External, Fields, Guide, Step, Working } from './guide';

const POLL_MS = 4_000;
const POLL_AFTER_SAVE_MS = 60_000;

/** Steps from Garmin's personal API FAQ and guides to it, read in December 2026. */
export function GarminGuide() {
  const queryClient = useQueryClient();
  const [pollUntil, setPollUntil] = useState(0);
  const [key, setKey] = useState('');
  const [expiresOn, setExpiresOn] = useState('');
  const [replacing, setReplacing] = useState(false);
  const connection = useQuery({
    ...getHealthConnectionOptions(),
    refetchInterval: (query) =>
      query.state.data?.syncing || Date.now() < pollUntil ? POLL_MS : false,
  });
  const data = connection.data;
  const lapsed = data?.key_expires_on ? daysUntil(data.key_expires_on) < 0 : false;
  const works = data?.status === 'active' && !lapsed && !replacing;
  const save = useMutation({
    ...linkGarminMutation(),
    onSuccess: async () => {
      // The key doesn't outlive the form.
      setKey('');
      setExpiresOn('');
      setPollUntil(Date.now() + POLL_AFTER_SAVE_MS);
      await queryClient.invalidateQueries({ queryKey: getHealthConnectionQueryKey() });
      setReplacing(false);
    },
  });
  return (
    <Guide title="Link Garmin">
      <Step number={1} title="Make a key at Garmin">
        <p>
          Sign in at <External href="https://connect.garmin.com/">connect.garmin.com</External> in a
          browser, not the app. Open Settings and choose Personal API Key, near the end of the list.
        </p>
        <Fields items={[['Expires after', 'One year, the longest there is']]} />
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
            <p>Garmin shows the key only once.</p>
            <KeyForm
              label="Garmin key"
              error={save.error}
              pending={save.isPending}
              onSave={() => save.mutate({ body: { key, key_expires_on: expiresOn } })}
            >
              <KeyField label="API key" value={key} onChange={setKey} />
              <KeyField label="Expires on" type="date" value={expiresOn} onChange={setExpiresOn} />
            </KeyForm>
          </>
        )}
      </Step>
      {works && (
        <Step number={3} title="Your history">
          {data?.last_synced_at ? (
            <>
              <Done>It’s in</Done>
              <Button asChild>
                <Link to="/health">See Health</Link>
              </Button>
            </>
          ) : data?.last_run?.status === 'failed' && !data.syncing ? (
            <>
              <p className="text-destructive">
                The first sync stopped at {data.first_sync_percent ?? 0}%. It carries on from there.
              </p>
              <Button variant="outline" asChild>
                <Link to="/health/garmin">Sync again</Link>
              </Button>
            </>
          ) : (
            <Working>
              Reading the past two years: {data?.first_sync_percent ?? 0}%. It takes a while; you
              can leave this page.
            </Working>
          )}
        </Step>
      )}
    </Guide>
  );
}
